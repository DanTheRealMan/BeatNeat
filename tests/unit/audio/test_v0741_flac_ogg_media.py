"""0.7.41: FLAC and Ogg Vorbis read, write, artwork and integrity through the format registry.

Synthetic fixtures only: the FLAC builder writes decodable verbatim frames with a correct
STREAMINFO MD5; the Ogg builder writes exact pages and Vorbis headers around placeholder audio.
"""

from __future__ import annotations

import base64
import shutil
import struct
import subprocess  # nosec B404
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.audio.decode_verify import verify_file
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.flac_media import (
    audit_flac_structure,
    flac_audio_payload_digest,
    read_flac_layout,
)
from beatneat.audio.formats import (
    FLAC as FLAC_FORMAT,
)
from beatneat.audio.formats import (
    MEDIA_FORMATS,
    OGG_VORBIS,
    SUPPORTED_MEDIA_SUFFIXES,
    file_dialog_filter,
    media_backend,
    media_format_for_path,
)
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    replace_artwork_in_staged_copy,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import (
    inspect_media,
    is_hidden_or_staging_name,
    is_library_media_path,
    media_audio_payload_digest,
    read_media_compilation_flag,
    read_media_embedded_front_cover,
)
from beatneat.audio.ogg_media import (
    audit_ogg_structure,
    iter_pages,
    ogg_audio_payload_digest,
)
from beatneat.audio.synthetic_media import (
    flac_bytes,
    ogg_vorbis_bytes,
    write_flac,
    write_ogg_opus,
    write_ogg_vorbis,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_JPEG = b"\xff\xd8\xff\xe0" + b"synthetic-jpeg-cover" * 4
_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 " + b"\x00" * 16

_PICARD_COMMENTS = {
    "TITLE": "Old Title",
    "ARTIST": "Old Artist",
    "ALBUMARTIST": "Old Album Artist",
    "ALBUM ARTIST": "Old Album Artist",
    "ALBUM": "Old Album",
    "TRACKNUMBER": "3",
    "TRACKTOTAL": "12",
    "TOTALTRACKS": "12",
    "DISCNUMBER": "1",
    "DISCTOTAL": "2",
    "TOTALDISCS": "2",
    "DATE": "1999-05-01",
    "YEAR": "1999",
    "GENRE": "Pop",
    "COMPOSER": "Old Composer",
    "ORGANIZATION": "Old Label",
    "MUSICBRAINZ_TRACKID": "11111111-2222-4333-8444-555555555555",
    "REPLAYGAIN_TRACK_GAIN": "-6.10 dB",
    "COMPILATION": "1",
}


def _values(**changes: object) -> ManagedID3Values:
    values: dict[str, object] = {
        "title": "New Title",
        "artist": "New Artist",
        "album_artist": "New Album Artist",
        "album": "New Album",
        "track_number": 4,
        "track_total": 11,
        "disc_number": 2,
        "disc_total": 2,
        "date": "2001-02-03",
        "genre": "Rock",
    }
    values.update(changes)
    return ManagedID3Values(**values)  # type: ignore[arg-type]


def _record(path: Path, tmp_path: Path) -> InventoryRecord:
    identity = path.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return record


# ---------------------------------------------------------------------------------------------
# Registry


def test_registry_names_every_supported_extension_once() -> None:
    suffixes = [suffix for media_format in MEDIA_FORMATS for suffix in media_format.suffixes]
    assert len(suffixes) == len(set(suffixes))
    assert {".mp3", ".m4a", ".mp4", ".flac", ".ogg"} <= SUPPORTED_MEDIA_SUFFIXES
    assert media_format_for_path(Path("x/Song.FLAC")) is FLAC_FORMAT
    assert media_format_for_path("song.ogg") is OGG_VORBIS
    assert media_format_for_path("song.shn") is None
    assert media_format_for_path("song.shn") is None
    for media_format in MEDIA_FORMATS:
        if media_format.backend_module is not None:
            assert media_backend(media_format) is media_backend(media_format)
    with pytest.raises(ValueError, match="ID3"):
        media_backend(media_format_for_path("a.mp3"))  # type: ignore[arg-type]


def test_file_dialog_and_staging_names_cover_the_new_extensions() -> None:
    dialog = file_dialog_filter()
    for pattern in ("*.flac", "*.FLAC", "*.ogg", "*.OGG", "*.mp3", "*.m4a"):
        assert pattern in dialog
    hex_id = "0123456789abcdef0123456789abcdef"
    assert is_hidden_or_staging_name(f"Song.{hex_id}.stage.flac")
    assert is_hidden_or_staging_name(f"Song.{hex_id}.undo-stage.OGG")
    assert is_library_media_path("Artist - Song.flac")
    assert not is_library_media_path(".Artist - Song.flac")
    assert not is_library_media_path("Artist - Song.shn")


def test_artwork_policy_keeps_webp_for_mp3_only() -> None:
    for media_format in MEDIA_FORMATS:
        if media_format.key == "webm":
            # 0.8.62: WebM has no attachments, so it holds no cover at all.
            assert not media_format.artwork_mime_types
            continue
        assert media_format.accepts_artwork("image/jpeg")
        assert media_format.accepts_artwork("image/png")
        assert media_format.accepts_artwork("image/webp") is (media_format.key == "mp3")


# ---------------------------------------------------------------------------------------------
# FLAC


def test_flac_inspection_reads_vorbis_comments_aliases_and_technical_details(
    tmp_path: Path,
) -> None:
    path = write_flac(
        tmp_path / "song.flac",
        comments={**_PICARD_COMMENTS, "ALBUMARTIST": [], "TRACKNUMBER": "03/12"},
        seconds=2.0,
        sample_rate=44_100,
        channels=2,
        picture=(_PNG, "image/png"),
    )

    result = inspect_media(path)

    assert result.status == "ok"
    metadata = result.metadata
    assert metadata.title == "Old Title"
    assert metadata.artists == ("Old Artist",)
    assert metadata.album_artist == "Old Album Artist"  # from "ALBUM ARTIST"
    assert (metadata.track_number, metadata.track_total) == (3, 12)
    assert (metadata.disc_number, metadata.disc_total) == (1, 2)
    assert (metadata.date, metadata.year) == ("1999-05-01", 1999)
    assert metadata.publisher == "Old Label"  # from ORGANIZATION
    assert metadata.composer == "Old Composer"
    assert metadata.artwork_count == 1
    technical = result.technical
    assert technical.duration_seconds == pytest.approx(2.0)
    assert (technical.sample_rate, technical.channels) == (44_100, 2)
    assert technical.bitrate and technical.bitrate > 1_000_000
    assert read_media_compilation_flag(path) is True
    cover = read_media_embedded_front_cover(path)
    assert cover is not None and cover.data == _PNG and cover.mime_type == "image/png"


def test_flac_without_comments_is_no_tags_and_garbage_is_an_error(tmp_path: Path) -> None:
    assert inspect_media(write_flac(tmp_path / "bare.flac")).status == "no_tags"
    garbage = tmp_path / "garbage.flac"
    garbage.write_bytes(b"\xff\xfb\x90\x64" + b"not flac" * 64)
    assert inspect_media(garbage).status == "error"
    zeros = tmp_path / "zeros.flac"
    zeros.write_bytes(b"\x00" * 4096)
    result = inspect_media(zeros)
    assert result.status == "error"
    assert result.error_message is not None and "zero-filled" in result.error_message


def test_flac_stage_writes_managed_fields_keeps_aliases_and_unmanaged_and_audio(
    tmp_path: Path,
) -> None:
    source = write_flac(
        tmp_path / "source.flac",
        comments=_PICARD_COMMENTS,
        seconds=2.0,
        picture=(_PNG, "image/png"),
    )
    original = source.read_bytes()
    staged = tmp_path / "staged.flac"
    before = flac_audio_payload_digest(source)

    stage_id3_copy(source, staged, _values(publisher="New Label"))

    assert source.read_bytes() == original
    assert flac_audio_payload_digest(staged) == before
    tags = FLAC(staged).tags
    assert tags is not None
    assert tags["TITLE"] == ["New Title"]
    assert tags["ARTIST"] == ["New Artist"]
    assert tags["ALBUMARTIST"] == ["New Album Artist"]
    assert tags["ALBUM ARTIST"] == ["New Album Artist"]
    assert (tags["TRACKNUMBER"], tags["TRACKTOTAL"], tags["TOTALTRACKS"]) == (
        ["4"],
        ["11"],
        ["11"],
    )
    assert (tags["DISCNUMBER"], tags["DISCTOTAL"], tags["TOTALDISCS"]) == (["2"], ["2"], ["2"])
    assert (tags["DATE"], tags["YEAR"]) == (["2001-02-03"], ["2001"])
    assert tags["LABEL"] == ["New Label"]
    assert tags["ORGANIZATION"] == ["New Label"]
    # Unmanaged and ``None``-preserved fields are untouched.
    assert tags["COMPOSER"] == ["Old Composer"]
    assert tags["MUSICBRAINZ_TRACKID"] == ["11111111-2222-4333-8444-555555555555"]
    assert tags["REPLAYGAIN_TRACK_GAIN"] == ["-6.10 dB"]
    assert len(FLAC(staged).pictures) == 1
    assert FLAC(staged).info.md5_signature == FLAC(source).info.md5_signature


def test_flac_stage_removes_cleared_fields_and_creates_missing_comments(tmp_path: Path) -> None:
    source = write_flac(tmp_path / "bare.flac")
    staged = tmp_path / "staged.flac"

    stage_id3_copy(
        source,
        staged,
        _values(track_total=None, disc_number=None, disc_total=None, date=None, genre=None),
    )

    metadata = inspect_media(staged).metadata
    assert metadata.title == "New Title"
    assert (metadata.track_number, metadata.track_total) == (4, None)
    assert metadata.disc_number is None and metadata.date is None and metadata.genre is None


def test_flac_stage_refuses_mislabeled_bytes_and_removes_the_partial_copy(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mislabeled.flac"
    source.write_bytes(b"\xff\xfb\x90\x64" + b"mpeg-audio" * 64)
    staged = tmp_path / "staged.flac"

    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, staged, _values())

    assert not staged.exists()


def test_flac_stage_refuses_a_single_rewrite_cover(tmp_path: Path) -> None:
    source = write_flac(tmp_path / "source.flac")
    with pytest.raises(ID3WriteError, match="MP3 files only"):
        stage_id3_copy(
            source,
            tmp_path / "staged.flac",
            _values(),
            artwork=EmbeddedArtwork(_PNG, "image/png"),
        )


def test_flac_payload_digest_ignores_tags_and_detects_audio_changes(tmp_path: Path) -> None:
    plain = write_flac(tmp_path / "plain.flac", comments={"TITLE": "A"})
    tagged = write_flac(
        tmp_path / "tagged.flac",
        comments={"TITLE": "A much longer title", "ARTIST": "Someone"},
        picture=(_PNG, "image/png"),
        padding=4096,
    )
    assert flac_audio_payload_digest(plain) == flac_audio_payload_digest(tagged)
    assert media_audio_payload_digest(plain) == media_audio_payload_digest(tagged)
    damaged = tmp_path / "damaged.flac"
    data = bytearray(plain.read_bytes())
    data[-40] ^= 0x01
    damaged.write_bytes(bytes(data))
    assert flac_audio_payload_digest(damaged) != flac_audio_payload_digest(plain)


def test_flac_artwork_replacement_leaves_exactly_one_front_cover(tmp_path: Path) -> None:
    source = write_flac(
        tmp_path / "source.flac",
        comments={
            "TITLE": "Song",
            "METADATA_BLOCK_PICTURE": base64.b64encode(
                FLAC(write_flac(tmp_path / "p.flac", picture=(_JPEG, "image/jpeg")))
                .pictures[0]
                .write()
            ).decode(),
        },
        picture=(_JPEG, "image/jpeg"),
    )
    staged = tmp_path / "staged.flac"
    before = flac_audio_payload_digest(source)

    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))

    audio = FLAC(staged)
    assert len(audio.pictures) == 1
    picture = audio.pictures[0]
    assert (picture.type, picture.mime, picture.desc, picture.data) == (
        3,
        "image/png",
        "Front cover",
        _PNG,
    )
    assert (picture.width, picture.height) == (1, 1)
    assert "METADATA_BLOCK_PICTURE" not in (audio.tags or {})
    assert flac_audio_payload_digest(staged) == before
    assert inspect_media(staged).metadata.artwork_count == 1


def test_flac_artwork_replacement_in_a_neutral_stage_uses_the_reviewed_suffix(
    tmp_path: Path,
) -> None:
    staged = tmp_path / ".song.0123.stage"
    staged.write_bytes(flac_bytes(comments={"TITLE": "Song"}))

    replace_artwork_in_staged_copy(
        staged, EmbeddedArtwork(_PNG, "image/png"), expected_media_suffix=".flac"
    )

    assert FLAC(staged).pictures[0].data == _PNG
    with pytest.raises(ID3WriteError, match="JPEG or PNG"):
        replace_artwork_in_staged_copy(
            staged, EmbeddedArtwork(_WEBP, "image/webp"), expected_media_suffix=".flac"
        )


def test_flac_structure_audit_passes_a_complete_stream(tmp_path: Path) -> None:
    path = write_flac(tmp_path / "ok.flac", seconds=1.5, comments={"TITLE": "x"})
    with path.open("rb") as handle:
        audit = audit_flac_structure(handle, path.stat().st_size)
    assert audit.findings == ()
    assert audit.frames_confirmed == 2


def test_flac_structure_audit_names_a_truncated_copy(tmp_path: Path) -> None:
    data = flac_bytes(seconds=1.5)
    cut = tmp_path / "cut.flac"
    cut.write_bytes(data[:-300])
    with cut.open("rb") as handle:
        audit = audit_flac_structure(handle, cut.stat().st_size)
    assert [finding.code for finding in audit.findings] == ["flac_truncated"]
    assert audit.findings[0].severity == "fail"

    # A copy that stops exactly at a frame boundary is still incomplete.
    with (tmp_path / "ok.flac").open("wb") as stream:
        stream.write(data)
    with (tmp_path / "ok.flac").open("rb") as handle:
        layout = read_flac_layout(handle, len(data))
    # 1.5 s at 8 kHz is 11 full 1,024-sample frames (6-byte header, 1 + 2,048-byte verbatim
    # subframe, CRC-16) and a short twelfth; keep only the full ones.
    full_frame = 6 + 1 + 1024 * 2 + 2
    boundary = tmp_path / "boundary.flac"
    boundary.write_bytes(data[: layout.audio_offset + 11 * full_frame])
    with boundary.open("rb") as handle:
        audit = audit_flac_structure(handle, boundary.stat().st_size)
    assert audit.findings[0].code == "flac_truncated"
    assert "missing" in audit.findings[0].summary


def test_flac_structure_audit_rejects_a_damaged_first_frame_and_foreign_bytes(
    tmp_path: Path,
) -> None:
    data = bytearray(flac_bytes())
    with (tmp_path / "x.flac").open("wb") as stream:
        stream.write(data)
    with (tmp_path / "x.flac").open("rb") as handle:
        layout = read_flac_layout(handle, len(data))
    data[layout.audio_offset + 4] ^= 0xFF  # breaks the header CRC-8
    damaged = tmp_path / "damaged.flac"
    damaged.write_bytes(bytes(data))
    with damaged.open("rb") as handle:
        audit = audit_flac_structure(handle, len(data))
    assert [finding.code for finding in audit.findings] == ["flac_structure_invalid"]

    foreign = tmp_path / "foreign.flac"
    foreign.write_bytes(b"RIFF" + b"\x00" * 200)
    with foreign.open("rb") as handle:
        audit = audit_flac_structure(handle, foreign.stat().st_size)
    assert [finding.code for finding in audit.findings] == ["flac_structure_invalid"]


def test_integrity_audit_passes_a_healthy_flac_and_fails_a_truncated_one(tmp_path: Path) -> None:
    healthy = write_flac(
        tmp_path / "healthy.flac", seconds=12.0, sample_rate=44_100, comments={"TITLE": "x"}
    )
    result = inspect_audio_integrity(_record(healthy, tmp_path))
    assert result.state == "pass", result.findings

    truncated = tmp_path / "truncated.flac"
    truncated.write_bytes(healthy.read_bytes()[:-1000])
    (tmp_path / "db2").mkdir()
    result = inspect_audio_integrity(_record(truncated, tmp_path / "db2"))
    assert result.state == "fail"
    assert "flac_truncated" in [finding.code for finding in result.findings]


def test_integrity_audit_accepts_high_resolution_and_multichannel_flac(tmp_path: Path) -> None:
    path = write_flac(tmp_path / "hires.flac", seconds=11.0, sample_rate=96_000, channels=2)
    result = inspect_audio_integrity(_record(path, tmp_path))
    assert "unusual_sample_rate" not in [finding.code for finding in result.findings]


def test_flac_fixture_decodes_and_its_md5_survives_a_write(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required to decode the synthetic FLAC")
    source = write_flac(tmp_path / "source.flac", comments=_PICARD_COMMENTS, seconds=1.0)
    staged = tmp_path / "staged.flac"
    stage_id3_copy(source, staged, _values())
    expected = f"{FLAC(source).info.md5_signature:032x}"
    for path in (source, staged):
        decoded = subprocess.run(  # nosec B603
            [ffmpeg, "-v", "error", "-i", str(path), "-f", "hash", "-hash", "md5", "-"],
            check=True,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert decoded.stdout.strip() == f"MD5={expected}"


# ---------------------------------------------------------------------------------------------
# Ogg Vorbis


def test_opus_tags_cover_and_audio_headers_round_trip(tmp_path: Path) -> None:
    head = struct.pack("<8sBBHIhB", b"OpusHead", 1, 1, 312, 48_000, 384, 0)
    extra = b"\x01preserved binary comment data"
    source = write_ogg_opus(
        tmp_path / "song.opus",
        comments={
            "TITLE": "Old Title",
            "R128_TRACK_GAIN": "-191",
            "COMMENT": "Keep these bytes",
        },
        output_gain=384,
        comment_extra=extra,
    )
    original = source.read_bytes()
    assert is_library_media_path(source)
    before = inspect_media(source)
    assert before.status == "ok"
    assert before.metadata.title == "Old Title"
    assert before.technical.sample_rate == 48_000
    assert before.technical.channels == 1
    digest = media_audio_payload_digest(source)

    staged = tmp_path / "staged.opus"
    stage_id3_copy(source, staged, _values())
    replace_artwork_in_staged_copy(staged, EmbeddedArtwork(_PNG, "image/png"))
    assert inspect_media(staged).metadata.title == "New Title"
    tags = OggOpus(staged).tags
    assert tags["r128_track_gain"] == ["-191"]
    assert tags["comment"] == ["Keep these bytes"]
    assert media_audio_payload_digest(staged) == digest
    assert head in staged.read_bytes()
    assert extra in staged.read_bytes()
    cover = read_media_embedded_front_cover(staged)
    assert cover is not None and cover.data == _PNG
    assert source.read_bytes() == original


def test_opus_fingerprint_and_full_decode_survive_a_tag_write(tmp_path: Path) -> None:
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed for the synthetic Opus signal")
    source = tmp_path / "tone.opus"
    subprocess.run(  # nosec B603
        [
            ffmpeg,
            "-hide_banner",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=550:sample_rate=48000",
            "-t",
            "12",
            "-c:a",
            "libopus",
            str(source),
        ],
        check=True,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=30,
    )
    staged = tmp_path / "staged.opus"
    stage_id3_copy(source, staged, _values())
    fingerprints = ChromaprintAdapter(executable=fpcalc)
    original_fingerprint = fingerprints.fingerprint(source)
    assert original_fingerprint.fingerprint
    assert fingerprints.fingerprint(staged) == original_fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "opus"
    assert before.decoded_seconds == pytest.approx(12, abs=0.02)
    assert before.decoded_seconds == after.decoded_seconds


def test_opus_write_refuses_a_chained_stream(tmp_path: Path) -> None:
    first = write_ogg_opus(tmp_path / "first.opus", comments={"TITLE": "First stream"})
    same_file = first.read_bytes()
    first.write_bytes(same_file * 2)
    staged = tmp_path / "staged.opus"
    with pytest.raises(ID3WriteError, match="audio packets could not be verified"):
        stage_id3_copy(first, staged, _values())
    assert first.read_bytes() == same_file * 2
    assert not staged.exists()


def test_ogg_inspection_reads_comments_cover_and_technical_details(tmp_path: Path) -> None:
    picture = FLAC(write_flac(tmp_path / "p.flac", picture=(_PNG, "image/png"))).pictures[0]
    path = write_ogg_vorbis(
        tmp_path / "song.ogg",
        comments={
            **_PICARD_COMMENTS,
            "METADATA_BLOCK_PICTURE": base64.b64encode(picture.write()).decode(),
        },
        seconds=4.0,
    )

    result = inspect_media(path)

    assert result.status == "ok"
    assert result.metadata.title == "Old Title"
    assert (result.metadata.track_number, result.metadata.track_total) == (3, 12)
    assert result.metadata.artwork_count == 1
    assert result.technical.duration_seconds == pytest.approx(4.0)
    assert (result.technical.sample_rate, result.technical.channels) == (44_100, 2)
    assert result.technical.bitrate == 96_000
    assert read_media_compilation_flag(path) is True
    cover = read_media_embedded_front_cover(path)
    assert cover is not None and cover.data == _PNG


def test_ogg_stage_keeps_audio_packets_when_the_comment_pages_grow(tmp_path: Path) -> None:
    # The comment and setup packets nearly fill one page (255 x 255 bytes), so a longer title
    # adds a header page and every audio page after it is renumbered with a new CRC.
    comments = {**_PICARD_COMMENTS, "LYRICS": "la " * 21_300}
    source = write_ogg_vorbis(tmp_path / "source.ogg", comments=comments, audio_pages=6)
    with source.open("rb") as stream:
        assert len(list(iter_pages(stream, source.stat().st_size))) == 8
    staged = tmp_path / "staged.ogg"
    before = ogg_audio_payload_digest(source)
    long_title = ("A very long title " * 220).strip()

    stage_id3_copy(source, staged, _values(title=long_title, producer="New Producer"))

    assert ogg_audio_payload_digest(staged) == before
    with staged.open("rb") as stream:
        pages = list(iter_pages(stream, staged.stat().st_size))
    assert all(page.crc_valid for page in pages)
    assert len(pages) > 8  # header pages were added and the audio pages renumbered
    assert [page.sequence for page in pages] == list(range(len(pages)))
    tags = OggVorbis(staged).tags
    assert tags["TITLE"] == [long_title]
    assert tags["LYRICS"] == ["la " * 21_300]
    assert tags["PRODUCER"] == ["New Producer"]
    assert tags["MUSICBRAINZ_TRACKID"] == ["11111111-2222-4333-8444-555555555555"]
    assert OggVorbis(staged).info.length == pytest.approx(OggVorbis(source).info.length)


def test_ogg_payload_digest_detects_an_audio_packet_change(tmp_path: Path) -> None:
    source = write_ogg_vorbis(tmp_path / "a.ogg")
    data = bytearray(source.read_bytes())
    data[-10] ^= 0x01
    changed = tmp_path / "changed.ogg"
    changed.write_bytes(bytes(data))
    with pytest.raises(ID3WriteError):  # the page CRC no longer matches
        ogg_audio_payload_digest(changed)


def test_ogg_artwork_replacement_and_webp_refusal(tmp_path: Path) -> None:
    source = write_ogg_vorbis(
        tmp_path / "source.ogg",
        comments={"TITLE": "Song", "COVERART": base64.b64encode(_JPEG).decode()},
    )
    staged = tmp_path / "staged.ogg"

    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))

    tags = OggVorbis(staged).tags
    assert "COVERART" not in tags
    assert len(tags["METADATA_BLOCK_PICTURE"]) == 1
    cover = read_media_embedded_front_cover(staged)
    assert cover is not None and cover.data == _PNG
    with pytest.raises(ID3WriteError, match="JPEG or PNG"):
        stage_artwork_copy(source, tmp_path / "webp.ogg", EmbeddedArtwork(_WEBP, "image/webp"))
    assert not (tmp_path / "webp.ogg").exists()


def test_ogg_stage_refuses_a_non_vorbis_stream(tmp_path: Path) -> None:
    source = tmp_path / "opus.ogg"
    source.write_bytes(ogg_vorbis_bytes().replace(b"\x01vorbis", b"\x01opusxx", 1))
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "staged.ogg", _values())
    assert inspect_media(source).status == "error"


def test_ogg_audit_names_another_codec(tmp_path: Path) -> None:
    opus_head = b"OpusHead" + bytes([1, 2]) + bytes(9)
    data = ogg_vorbis_bytes()
    with (tmp_path / "vorbis.ogg").open("wb") as stream:
        stream.write(data)
    with (tmp_path / "vorbis.ogg").open("rb") as stream:
        first = next(iter_pages(stream, len(data)))
    opus = tmp_path / "opus.ogg"
    from beatneat.audio.synthetic_media import ogg_page

    opus.write_bytes(
        ogg_page(opus_head, bytes([len(opus_head)]), serial=1, sequence=0, granule=0, flags=0x02)
        + data[first.size :]
    )
    with opus.open("rb") as stream:
        findings = audit_ogg_structure(stream, opus.stat().st_size).findings
    assert [(item.code, item.severity) for item in findings] == [("ogg_unsupported_codec", "fail")]
    assert "Opus" in findings[0].summary


def test_ogg_structure_audit(tmp_path: Path) -> None:
    healthy = write_ogg_vorbis(tmp_path / "ok.ogg")
    with healthy.open("rb") as handle:
        assert audit_ogg_structure(handle, healthy.stat().st_size).findings == ()

    data = healthy.read_bytes()
    cut = tmp_path / "cut.ogg"
    cut.write_bytes(data[:-20])
    with cut.open("rb") as handle:
        codes = [item.code for item in audit_ogg_structure(handle, len(data) - 20).findings]
    assert codes == ["ogg_truncated"]

    unfinished = write_ogg_vorbis(tmp_path / "unfinished.ogg", end_of_stream=False)
    with unfinished.open("rb") as handle:
        findings = audit_ogg_structure(handle, unfinished.stat().st_size).findings
    assert [(item.code, item.severity) for item in findings] == [
        ("ogg_end_of_stream_missing", "attention")
    ]

    corrupt = bytearray(data)
    corrupt[40] ^= 0x01  # inside the identification header page
    damaged = tmp_path / "damaged.ogg"
    damaged.write_bytes(bytes(corrupt))
    with damaged.open("rb") as handle:
        codes = [item.code for item in audit_ogg_structure(handle, len(corrupt)).findings]
    assert codes == ["ogg_structure_invalid"]

    appended = tmp_path / "appended.ogg"
    appended.write_bytes(data + b"TAG" + b"\x00" * 125)
    with appended.open("rb") as handle:
        findings = audit_ogg_structure(handle, len(data) + 128).findings
    assert [item.code for item in findings] == ["ogg_trailing_bytes"]


def test_integrity_audit_runs_the_ogg_structure_check(tmp_path: Path) -> None:
    path = write_ogg_vorbis(tmp_path / "song.ogg", seconds=30.0)
    result = inspect_audio_integrity(_record(path, tmp_path))
    assert result.state == "pass", result.findings
    assert result.structural_frames_confirmed >= 3


def test_ogg_without_a_nominal_bitrate_reports_the_average(tmp_path: Path) -> None:
    path = write_ogg_vorbis(tmp_path / "vbr.ogg", nominal_bitrate=0, seconds=2.0)
    bitrate = inspect_media(path).technical.bitrate
    assert bitrate == int(path.stat().st_size * 8 / 2.0)


def test_ogg_with_stray_bytes_between_pages_is_attention_and_writes_fail_closed(
    tmp_path: Path,
) -> None:
    # Example: three FrostWire .ogg files carry 762 zero bytes after their comment pages.
    source = write_ogg_vorbis(
        tmp_path / "stray.ogg", comments={"TITLE": "Old Title"}, stray_after_comment=b"\x00" * 762
    )
    reference = write_ogg_vorbis(tmp_path / "clean.ogg", comments={"TITLE": "Old Title"})

    with source.open("rb") as stream:
        audit = audit_ogg_structure(stream, source.stat().st_size)
        resumed = list(iter_pages(stream, source.stat().st_size))
    assert [(item.code, item.severity) for item in audit.findings] == [
        ("ogg_stray_bytes", "attention")
    ]
    assert "762 bytes" in audit.findings[0].summary
    assert [page.gap for page in resumed] == [0, 0, 762, 0, 0, 0, 0]
    assert ogg_audio_payload_digest(source) == ogg_audio_payload_digest(reference)

    same_layout = tmp_path / "same-layout.ogg"
    stage_id3_copy(source, same_layout, _values())
    assert inspect_media(same_layout).metadata.title == "New Title"
    assert ogg_audio_payload_digest(same_layout) == ogg_audio_payload_digest(source)

    # A rewrite that needs another header page cannot renumber across the stray bytes: Mutagen
    # stops, and the staged copy is removed before anything is promoted.
    grown = tmp_path / "grown.ogg"
    large_cover = _JPEG[:4] + bytes(range(256)) * 400
    with pytest.raises(ID3WriteError):
        stage_artwork_copy(source, grown, EmbeddedArtwork(large_cover, "image/jpeg"))
    assert not grown.exists()

"""0.7.41: Monkey's Audio (APE) and MP2 read, write, artwork and integrity.

Synthetic fixtures only: the APE builder writes an exact version 3.99 container (descriptor,
header, seek table, WAV header) around placeholder frame data; the MP2 builder writes MPEG-1
Layer II (or Layer III) frames with silent bodies.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3

from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.application.truncated_frame_repair import locate_truncated_final_frame
from beatneat.audio.ape_media import (
    ape_audio_payload_digest,
    audit_ape_structure,
    read_ape_layout,
)
from beatneat.audio.formats import APE, MP2, media_format_for_path
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    mp3_audio_payload_digest,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_compilation_flag,
    read_media_embedded_front_cover,
)
from beatneat.audio.synthetic_media import ape_bytes, mpeg_frames, write_ape, write_mp2
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_JPEG = b"\xff\xd8\xff\xe0" + b"old-cover" * 8
_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 " + b"\x00" * 16
_APE_TAGS = {
    "Title": "Old Title",
    "Artist": "Old Artist",
    "AlbumArtist": "Old Album Artist",
    "Album": "Old Album",
    "Track": "3/12",
    "Disc": "1/2",
    "Year": "1999-05-01",
    "Genre": "Pop",
    "Composer": "Old Composer",
    "Publisher": "Old Label",
    "Compilation": "1",
    "MUSICBRAINZ_TRACKID": "11111111-2222-4333-8444-555555555555",
    "replaygain_track_gain": "-6.10 dB",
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
        "date": "2001",
        "genre": "Rock",
    }
    values.update(changes)
    return ManagedID3Values(**values)  # type: ignore[arg-type]


def _record(path: Path, database: Path) -> InventoryRecord:
    database.mkdir(parents=True, exist_ok=True)
    identity = path.stat()
    session_factory = create_session_factory(create_database(database / "inventory.sqlite3"))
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
# APE


def test_registry_maps_ape_and_mp2() -> None:
    assert media_format_for_path("Album.APE") is APE
    assert media_format_for_path("song.mp2") is MP2
    assert MP2.mpeg_layers == {2, 3}
    assert APE.lossless and not MP2.lossless


def test_ape_inspection_reads_items_aliases_cover_and_technical_details(tmp_path: Path) -> None:
    path = write_ape(tmp_path / "song.ape", tags=_APE_TAGS, cover=(_PNG, "cover.png"))

    result = inspect_media(path)

    assert result.status == "ok"
    metadata = result.metadata
    assert (metadata.title, metadata.artists, metadata.album) == (
        "Old Title",
        ("Old Artist",),
        "Old Album",
    )
    assert metadata.album_artist == "Old Album Artist"
    assert (metadata.track_number, metadata.track_total) == (3, 12)
    assert (metadata.disc_number, metadata.disc_total) == (1, 2)
    assert (metadata.date, metadata.year) == ("1999-05-01", 1999)
    assert metadata.publisher == "Old Label"
    assert metadata.artwork_count == 1
    assert result.technical.duration_seconds == pytest.approx(3.0)
    assert (result.technical.sample_rate, result.technical.channels) == (44_100, 2)
    assert result.technical.bitrate is not None
    assert read_media_compilation_flag(path) is True
    cover = read_media_embedded_front_cover(path)
    assert cover is not None and cover.data == _PNG and cover.mime_type == "image/png"
    assert inspect_media(write_ape(tmp_path / "bare.ape")).status == "no_tags"


def test_ape_stage_writes_managed_items_keeps_aliases_unmanaged_and_id3v1(
    tmp_path: Path,
) -> None:
    source = write_ape(tmp_path / "source.ape", tags=_APE_TAGS, cover=(_JPEG, "c.jpg"), id3v1=True)
    original = source.read_bytes()
    trailer = original[-128:]
    staged = tmp_path / "staged.ape"
    before = ape_audio_payload_digest(source)

    stage_id3_copy(source, staged, _values(publisher="New Label", producer="New Producer"))

    assert source.read_bytes() == original
    assert ape_audio_payload_digest(staged) == before
    assert staged.read_bytes()[-128:] == trailer
    tags = APEv2(staged)
    assert str(tags["Title"]) == "New Title"
    assert str(tags["Album Artist"]) == "New Album Artist"
    assert str(tags["AlbumArtist"]) == "New Album Artist"
    assert (str(tags["Track"]), str(tags["Disc"]), str(tags["Year"])) == ("4/11", "2/2", "2001")
    assert (str(tags["Label"]), str(tags["Publisher"])) == ("New Label", "New Label")
    assert str(tags["Producer"]) == "New Producer"
    assert str(tags["Composer"]) == "Old Composer"
    assert str(tags["MUSICBRAINZ_TRACKID"]) == "11111111-2222-4333-8444-555555555555"
    assert str(tags["replaygain_track_gain"]) == "-6.10 dB"
    assert inspect_media(staged).metadata.artwork_count == 1


def test_ape_stage_creates_a_tag_before_an_existing_id3v1_trailer(tmp_path: Path) -> None:
    source = write_ape(tmp_path / "source.ape", id3v1=True)
    staged = tmp_path / "staged.ape"

    stage_id3_copy(source, staged, _values(track_total=None))

    data = staged.read_bytes()
    assert data[-128:].startswith(b"TAG")
    assert data[-160:-152] == b"APETAGEX"
    with staged.open("rb") as stream:
        layout = read_ape_layout(stream, len(data))
    assert layout.audio_end == len(ape_bytes())
    metadata = inspect_media(staged).metadata
    assert (metadata.title, metadata.track_number, metadata.track_total) == ("New Title", 4, None)


def test_ape_stage_refuses_mislabeled_bytes(tmp_path: Path) -> None:
    source = tmp_path / "mislabeled.ape"
    source.write_bytes(mpeg_frames(layer=3, frames=8))
    with pytest.raises(ID3WriteError):
        stage_id3_copy(source, tmp_path / "staged.ape", _values())
    assert not (tmp_path / "staged.ape").exists()
    assert inspect_media(source).status == "error"


def test_ape_artwork_replacement_replaces_the_front_cover_keeps_the_back_and_refuses_webp(
    tmp_path: Path,
) -> None:
    source = write_ape(tmp_path / "source.ape", tags={"Title": "Song"}, cover=(_JPEG, "front.jpg"))
    tags = APEv2(source)
    from mutagen.apev2 import BINARY, APEValue

    tags["Cover Art (Back)"] = APEValue(b"back.jpg\x00" + _JPEG, BINARY)
    tags.save(source)
    assert inspect_media(source).metadata.artwork_count == 2
    staged = tmp_path / "staged.ape"
    before = ape_audio_payload_digest(source)

    stage_artwork_copy(source, staged, EmbeddedArtwork(_PNG, "image/png"))

    # 0.7.54: the front cover is replaced and the back cover is kept exactly.
    assert inspect_media(staged).metadata.artwork_count == 2
    assert bytes(APEv2(staged)["Cover Art (Back)"].value) == b"back.jpg\x00" + _JPEG
    cover = read_media_embedded_front_cover(staged)
    assert cover is not None and cover.data == _PNG
    assert str(APEv2(staged)["Title"]) == "Song"
    assert ape_audio_payload_digest(staged) == before
    with pytest.raises(ID3WriteError, match="JPEG or PNG"):
        stage_artwork_copy(source, tmp_path / "webp.ape", EmbeddedArtwork(_WEBP, "image/webp"))


def test_ape_payload_digest_ignores_tags_and_detects_audio_changes(tmp_path: Path) -> None:
    plain = write_ape(tmp_path / "plain.ape")
    tagged = write_ape(tmp_path / "tagged.ape", tags=_APE_TAGS, cover=(_PNG, "c.png"), id3v1=True)
    assert media_audio_payload_digest(plain) == media_audio_payload_digest(tagged)
    data = bytearray(plain.read_bytes())
    data[-100] ^= 0x01
    changed = tmp_path / "changed.ape"
    changed.write_bytes(bytes(data))
    assert ape_audio_payload_digest(changed) != ape_audio_payload_digest(plain)


def test_ape_structure_audit(tmp_path: Path) -> None:
    healthy = write_ape(tmp_path / "ok.ape", tags={"Title": "x"})
    with healthy.open("rb") as handle:
        assert audit_ape_structure(handle, healthy.stat().st_size).findings == ()

    data = ape_bytes()
    cut = tmp_path / "cut.ape"
    cut.write_bytes(data[:-1000])
    with cut.open("rb") as handle:
        findings = audit_ape_structure(handle, len(data) - 1000).findings
    assert [item.code for item in findings] == ["ape_truncated"]
    assert "1,000 bytes shorter" in findings[0].summary

    broken = bytearray(data)
    broken[8:12] = (10).to_bytes(4, "little")  # descriptor bytes below the minimum
    damaged = tmp_path / "damaged.ape"
    damaged.write_bytes(bytes(broken))
    with damaged.open("rb") as handle:
        assert [item.code for item in audit_ape_structure(handle, len(broken)).findings] == [
            "ape_structure_invalid"
        ]

    foreign = tmp_path / "foreign.ape"
    foreign.write_bytes(b"RIFF" + b"\x00" * 300)
    with foreign.open("rb") as handle:
        assert [item.code for item in audit_ape_structure(handle, 304).findings] == [
            "ape_structure_invalid"
        ]


def test_ape_structure_audit_accepts_a_pre_398_header(tmp_path: Path) -> None:
    header = b"MAC " + (3970).to_bytes(2, "little") + (2000).to_bytes(2, "little")
    header += (0).to_bytes(2, "little") + (2).to_bytes(2, "little")
    header += (44_100).to_bytes(4, "little") + (24).to_bytes(4, "little")
    header += (0).to_bytes(4, "little") + (3).to_bytes(4, "little") + (100).to_bytes(4, "little")
    old = tmp_path / "old.ape"
    old.write_bytes(header + b"\x00" * 200)
    with old.open("rb") as handle:
        audit = audit_ape_structure(handle, old.stat().st_size)
    assert audit.findings == ()
    assert inspect_media(old).technical.channels == 2


def test_integrity_audit_runs_the_ape_structure_check(tmp_path: Path) -> None:
    healthy = write_ape(tmp_path / "ok.ape", seconds=20.0, frame_bytes=200_000)
    result = inspect_audio_integrity(_record(healthy, tmp_path / "a"))
    assert result.state == "pass", result.findings

    cut = tmp_path / "cut.ape"
    cut.write_bytes(healthy.read_bytes()[:-5000])
    result = inspect_audio_integrity(_record(cut, tmp_path / "b"))
    assert result.state == "fail"
    assert "ape_truncated" in [item.code for item in result.findings]


# ---------------------------------------------------------------------------------------------
# MP2


def test_layer_ii_mp2_is_inspected_and_written_through_the_id3_path(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "song.mp2", tags={"title": "Old", "MUSICBRAINZ": "keep"})
    original = source.read_bytes()
    result = inspect_media(source)
    assert result.status == "ok" and result.metadata.title == "Old"
    assert (result.technical.sample_rate, result.technical.bitrate) == (44_100, 128_000)
    staged = tmp_path / "staged.mp2"
    before = mp3_audio_payload_digest(source)

    stage_id3_copy(source, staged, _values())

    assert source.read_bytes() == original
    assert mp3_audio_payload_digest(staged) == before
    assert media_audio_payload_digest(staged) == before
    tags = ID3(staged)
    assert str(tags["TIT2"]) == "New Title"
    assert str(tags["TXXX:MUSICBRAINZ"]) == "keep"

    covered = tmp_path / "covered.mp2"
    stage_artwork_copy(source, covered, EmbeddedArtwork(_PNG, "image/png"))
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    with pytest.raises(ID3WriteError, match="Layer III"):
        stage_id3_copy(
            source,
            tmp_path / "combined.mp2",
            _values(),
            artwork=EmbeddedArtwork(_PNG, "image/png"),
        )


def test_layer_iii_mp2_like_production_is_written_as_mpeg_audio(tmp_path: Path) -> None:
    source = write_mp2(tmp_path / "song.mp2", layer=3, tags={"title": "Old"})
    staged = tmp_path / "staged.mp2"
    stage_id3_copy(source, staged, _values())
    assert inspect_media(staged).metadata.title == "New Title"


def test_mpeg_payload_checks_follow_the_extension(tmp_path: Path) -> None:
    aac = tmp_path / "aac.mp2"
    aac.write_bytes(b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"synthetic-aac" * 64)
    with pytest.raises(ID3WriteError, match="Layer II or III"):
        stage_id3_copy(aac, tmp_path / "aac-staged.mp2", _values())
    # An .mp3 still requires Layer III: Layer II frames behind an .mp3 name are refused.
    layer_ii_as_mp3 = write_mp2(tmp_path / "layer2.mp3")
    with pytest.raises(ID3WriteError, match="Layer III"):
        stage_id3_copy(layer_ii_as_mp3, tmp_path / "layer2-staged.mp3", _values())


def test_integrity_audit_walks_layer_ii_frames(tmp_path: Path) -> None:
    healthy = write_mp2(tmp_path / "ok.mp2", frames=500)
    result = inspect_audio_integrity(_record(healthy, tmp_path / "a"))
    assert result.state == "pass", result.findings
    assert result.structural_frames_confirmed >= 4

    cut = tmp_path / "cut.mp2"
    cut.write_bytes(healthy.read_bytes()[:-200])
    result = inspect_audio_integrity(_record(cut, tmp_path / "b"))
    assert [(item.code, item.severity) for item in result.findings] == [
        ("mp2_truncated_final_frame", "attention")
    ]
    # Repair Frames trims Layer III frames only.
    assert locate_truncated_final_frame(cut.read_bytes()) is None


def test_integrity_audit_treats_a_layer_iii_mp2_like_an_mp3(tmp_path: Path) -> None:
    cut = tmp_path / "cut.mp2"
    cut.write_bytes(mpeg_frames(layer=3, frames=500)[:-200])
    result = inspect_audio_integrity(_record(cut, tmp_path / "a"))
    assert "truncated_final_frame" in [item.code for item in result.findings]
    assert locate_truncated_final_frame(cut.read_bytes()) is not None


def test_repair_frames_trims_a_layer_iii_mp2_and_the_audit_then_passes(tmp_path: Path) -> None:
    from beatneat.application.truncated_frame_repair import repair_truncated_final_frame

    source = tmp_path / "library" / "cut.mp2"
    source.parent.mkdir()
    source.write_bytes(mpeg_frames(layer=3, frames=500)[:-200])

    result = repair_truncated_final_frame(
        source, backup_root=tmp_path / "backups", operation_id="0123456789abcdef" * 2
    )

    assert result.outcome == "repaired"
    assert not list(source.parent.glob(".*"))
    audit = inspect_audio_integrity(_record(source, tmp_path / "db"))
    assert "truncated_final_frame" not in [item.code for item in audit.findings]


@pytest.mark.parametrize("id3v1", [False, True])
@pytest.mark.parametrize("length", [130, 131, 132])
def test_an_ape_tag_of_131_bytes_is_not_taken_for_an_id3v1_trailer(
    tmp_path: Path, length: int, id3v1: bool
) -> None:
    """0.9.9: 128 bytes before the end of such a tag stands the "TAG" of its own "APETAGEX"."""

    album = "x" * (length - 93)  # beside the header, the footer, the title and the item's name
    source = write_ape(tmp_path / "song.ape", tags={"Title": "T", "Album": album}, id3v1=id3v1)
    audio = write_ape(tmp_path / "plain.ape").stat().st_size
    assert source.stat().st_size == audio + length + 128 * id3v1
    with source.open("rb") as stream:
        layout = read_ape_layout(stream, source.stat().st_size)
    assert (layout.audio_start, layout.audio_end, bool(layout.id3v1)) == (0, audio, id3v1)

    staged = stage_id3_copy(source, tmp_path / "staged.ape", _values())

    assert str(APEv2(staged)["Album"]) == "New Album"
    assert inspect_media(staged).metadata.album == "New Album"
    assert ape_audio_payload_digest(staged) == ape_audio_payload_digest(source)
    assert staged.read_bytes()[-128:].startswith(b"TAG") is id3v1

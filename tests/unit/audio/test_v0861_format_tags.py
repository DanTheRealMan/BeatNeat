"""Verified tag and cover writes for DSDIFF and WAV, on files this test generates."""

from __future__ import annotations

import base64
import shutil
import struct
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest
from mutagen.dsdiff import DSDIFF
from mutagen.wave import WAVE

from beatneat.application.write_readiness import media_write_refusal
from beatneat.audio.decode_verify import verify_file
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.formats import media_backend, media_format_for_path
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import (
    content_mismatch,
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
    sniff_container,
)
from beatneat.audio.synthetic_media import (
    DSD64_RATE,
    riff_info_list,
    write_dff,
    write_wav,
)
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.audio.tag_preservation import capture, compare
from beatneat.audio.unsupported_audio import unsupported_audio_format
from beatneat.audio.wav_media import info_text
from beatneat.domain.library import metadata_inspection_current
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.tag_editor import TagPatch
from beatneat.filesystem.discovery import discover_media_files

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_OLD = {"title": "Old Title", "artist": "Old Artist", "PRIVATE": "Retain this value"}
_NATIVE = {"artist": "Native Artist", "title": "Native Title"}


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="New Title",
        artist="Artist",
        album_artist="Artist",
        album="Album",
        track_number=1,
        track_total=2,
        disc_number=1,
        disc_total=1,
        date="2024-06-01",
        genre="Jazz",
    )


def _dff_spans(data: bytes) -> dict[bytes, tuple[int, int]]:
    """Each top-level chunk's start and end (with its pad byte)."""

    spans: dict[bytes, tuple[int, int]] = {}
    position = 16
    while position < len(data):
        name, length = struct.unpack_from(">4sQ", data, position)
        end = position + 12 + length + (length & 1)
        spans[name] = (position, end)
        position = end
    return spans


def _dff_chunks(data: bytes) -> dict[bytes, bytes]:
    return {name: data[start:end] for name, (start, end) in _dff_spans(data).items()}


# -- DSDIFF -------------------------------------------------------------------------------------


@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("tagged", [False, True])
def test_dff_discovery_and_verified_tag_and_cover_writes(
    tmp_path: Path, channels: int, tagged: bool
) -> None:
    source = write_dff(
        tmp_path / "song.DFF", channels=channels, tags=_OLD if tagged else None, native=_NATIVE
    )
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    supported = media_format_for_path(source)
    assert supported is not None and supported.key == "dff"
    assert unsupported_audio_format(source) is None
    assert sniff_container(source) == "dff" and content_mismatch(source) is None
    inspected = inspect_media(source)
    assert inspected.status == ("ok" if tagged else "no_tags")
    assert inspected.metadata.title == ("Old Title" if tagged else None)
    assert inspected.technical.sample_rate == DSD64_RATE
    assert inspected.technical.channels == channels
    assert inspected.technical.bitrate == DSD64_RATE * channels
    assert media_write_refusal(source) is None

    staged = stage_id3_copy(source, tmp_path / "staged.dff", _values())
    covered = stage_artwork_copy(
        staged, tmp_path / "covered.dff", EmbeddedArtwork(_PNG, "image/png")
    )
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    metadata = inspect_media(covered).metadata
    assert (metadata.title, metadata.album, metadata.date) == ("New Title", "Album", "2024-06-01")
    before, after = _dff_chunks(original), _dff_chunks(covered.read_bytes())
    # The sound data, its properties and the native edited-master chunk stay byte for byte.
    for name in (b"FVER", b"PROP", b"DIIN", b"DSD "):
        assert after[name] == before[name]
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(source)
    if tagged:
        assert DSDIFF(covered).tags["TXXX:PRIVATE"].text == ["Retain this value"]
    assert source.read_bytes() == original


def test_dff_tag_before_the_sound_data_is_resized_in_place(tmp_path: Path) -> None:
    source = write_dff(tmp_path / "song.dff", tags=_OLD)
    data = source.read_bytes()
    chunks = _dff_chunks(data)
    # Move the ID3 chunk in front of the sound data, as some taggers write it.
    (sound_start, _), (tag_start, _) = _dff_spans(data)[b"DSD "], _dff_spans(data)[b"ID3 "]
    body = data[12:sound_start] + chunks[b"ID3 "] + data[sound_start:tag_start]
    source.write_bytes(b"FRM8" + struct.pack(">Q", len(body)) + body)
    assert (
        _dff_spans(source.read_bytes())[b"ID3 "][1] == _dff_spans(source.read_bytes())[b"DSD "][0]
    )
    staged = stage_id3_copy(source, tmp_path / "staged.dff", _values())
    assert _dff_chunks(staged.read_bytes())[b"DSD "] == chunks[b"DSD "]
    assert media_audio_payload_digest(staged) == media_audio_payload_digest(source)
    assert inspect_media(staged).metadata.title == "New Title"


@pytest.mark.parametrize(
    "damage",
    ["truncated", "short_sound", "container_size", "duplicate_tag", "no_version"],
)
def test_dff_damaged_structure_is_refused_before_staging(tmp_path: Path, damage: str) -> None:
    source = write_dff(tmp_path / "song.dff", tags=_OLD)
    data = bytearray(source.read_bytes())
    if damage == "truncated":
        data = data[:-7]
    elif damage == "short_sound":
        sound = _dff_spans(bytes(data))[b"DSD "][0]
        length = struct.unpack_from(">Q", data, sound + 4)[0]
        struct.pack_into(">Q", data, sound + 4, length - 1)
    elif damage == "container_size":
        struct.pack_into(">Q", data, 4, len(data))
    elif damage == "duplicate_tag":
        data += _dff_chunks(bytes(data))[b"ID3 "]
        struct.pack_into(">Q", data, 4, len(data) - 12)
    else:
        data[16:20] = b"XVER"
    source.write_bytes(bytes(data))
    assert inspect_media(source).status == "error"
    refusal = media_write_refusal(source)
    assert refusal is not None and "DSDIFF" in refusal.message
    for stage in (
        lambda target: stage_id3_copy(source, target, _values()),
        lambda target: stage_artwork_copy(source, target, EmbeddedArtwork(_PNG, "image/png")),
    ):
        target = tmp_path / "staged.dff"
        with pytest.raises(ID3WriteError, match="DSDIFF"):
            stage(target)
        assert not target.exists()
    assert source.read_bytes() == bytes(data)


def test_dff_structure_audit_names_the_damage(tmp_path: Path) -> None:
    source = write_dff(tmp_path / "song.dff")
    audit = media_backend(media_format_for_path(source)).audit_structure  # type: ignore[arg-type]
    assert audit is not None
    with source.open("rb") as stream:
        assert audit(stream, source.stat().st_size).findings == ()
    source.write_bytes(source.read_bytes()[:-3])
    with source.open("rb") as stream:
        (finding,) = audit(stream, source.stat().st_size).findings
    assert (finding.code, finding.severity) == ("dff_structure_invalid", "fail")


def test_dff_dst_compressed_audio_is_read_and_stays_read_only(tmp_path: Path) -> None:
    source = write_dff(tmp_path / "song.dff", tags=_OLD, compression=b"DST ")
    original = source.read_bytes()
    assert inspect_media(source).metadata.title == "Old Title"
    refusal = media_write_refusal(source)
    assert refusal is not None and "DST-compressed" in refusal.message
    for stage in (
        lambda target: stage_id3_copy(source, target, _values()),
        lambda target: stage_artwork_copy(source, target, EmbeddedArtwork(_PNG, "image/png")),
    ):
        target = tmp_path / "staged.dff"
        with pytest.raises(ID3WriteError, match="DST-compressed"):
            stage(target)
        assert not target.exists()
    assert source.read_bytes() == original


def test_dff_fingerprint_and_full_decode_survive_tag_write(tmp_path: Path) -> None:
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic DSDIFF signal")
    source = write_dff(tmp_path / "song.dff", seconds=12, tags=_OLD)
    staged = stage_id3_copy(source, tmp_path / "staged.dff", _values())
    # fpcalc's own decoder does not open DSDIFF; the fingerprint comes from the ffmpeg decode
    # (the default fingerprint_decode_fallback).
    adapter = ChromaprintAdapter(executable=fpcalc, decode_fallback=True, ffmpeg_executable=ffmpeg)
    fingerprint = adapter.fingerprint_decoded(source)
    assert fingerprint.fingerprint and adapter.fingerprint_decoded(staged) == fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "dff"
    assert before.sample_rate == after.sample_rate == 176_400
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.04)


# -- WAV: the ID3 chunk and the RIFF INFO list ---------------------------------------------------

_INFO = {
    "INAM": "Info Title",
    "IART": "Info Artist",
    "ISFT": "Synthetic Recorder 1.0",
    "ICMT": "Keep this comment",
}
_FOREIGN = (b"xtra", b"odd")
_EMPTY = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)


def _riff_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    chunks: list[tuple[bytes, bytes]] = []
    position = 12
    while position < len(data):
        name, length = struct.unpack_from("<4sI", data, position)
        chunks.append((name, data[position + 8 : position + 8 + length]))
        position += 8 + length + (length & 1)
    return chunks


def _info(path: Path) -> list[tuple[str, str]]:
    """Every INFO entry as (identifier, text), in stored order."""

    entries: list[tuple[str, str]] = []
    for name, body in _riff_chunks(path.read_bytes()):
        if name == b"LIST" and body[:4] == b"INFO":
            position = 4
            while position < len(body):
                key, length = struct.unpack_from("<4sI", body, position)
                stored = body[position + 8 : position + 8 + length]
                entries.append((key.decode("ascii"), info_text(stored)))
                position += 8 + length + (length & 1)
    return entries


def _chunk(path: Path, wanted: bytes) -> bytes:
    return next(body for name, body in _riff_chunks(path.read_bytes()) if name == wanted)


@pytest.mark.parametrize("info", [False, True])
@pytest.mark.parametrize("tagged", [False, True])
def test_wav_tag_write_sets_the_id3_chunk_and_mirrors_the_riff_info_list(
    tmp_path: Path, info: bool, tagged: bool
) -> None:
    source = write_wav(
        tmp_path / "song.WAV",
        info=_INFO if info else None,
        tags=_OLD if tagged else None,
        chunks=[_FOREIGN],
    )
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    assert media_write_refusal(source) is None
    expected_title = "Old Title" if tagged else "Info Title" if info else None
    assert inspect_media(source).metadata.title == expected_title

    staged = stage_id3_copy(source, tmp_path / "staged.wav", _values())
    metadata = inspect_media(staged).metadata
    assert (metadata.title, metadata.artists, metadata.album) == ("New Title", ("Artist",), "Album")
    assert (metadata.track_number, metadata.track_total, metadata.date) == (1, 2, "2024-06-01")
    kept = [("ISFT", "Synthetic Recorder 1.0"), ("ICMT", "Keep this comment")] if info else []
    written = [
        ("INAM", "New Title"),
        ("IART", "Artist"),
        ("IPRD", "Album"),
        ("ICRD", "2024-06-01"),
        ("IGNR", "Jazz"),
        ("ITRK", "1/2"),
    ]
    entries = _info(staged)
    assert sorted(entries) == sorted(written + kept)
    # The texts the write does not manage keep their order; the managed ones keep their place.
    assert [entry for entry in entries if entry in kept] == kept
    if info:
        assert entries[:2] == written[:2]
    assert _chunk(staged, b"data") == _chunk(source, b"data")
    assert _chunk(staged, b"xtra") == b"odd"
    assert media_audio_payload_digest(staged) == media_audio_payload_digest(source)
    if tagged:
        assert WAVE(staged).tags["TXXX:PRIVATE"].text == ["Retain this value"]
    assert source.read_bytes() == original


def test_wav_reads_the_riff_info_list_where_the_id3_chunk_lacks_a_field(tmp_path: Path) -> None:
    only_info = write_wav(
        tmp_path / "info.wav",
        info={"INAM": "Info Title", "IART": "Info Artist", "IGNR": "Folk; Jazz", "IPRT": "3/9"},
    )
    result = inspect_media(only_info)
    assert result.status == "ok"
    metadata = result.metadata
    assert (metadata.title, metadata.artists, metadata.genres) == (
        "Info Title",
        ("Info Artist",),
        ("Folk", "Jazz"),
    )
    assert (metadata.track_number, metadata.track_total) == (3, 9)
    editable = read_editable_tags(only_info)
    assert editable["title"] == ("Info Title",) and editable["track_number"] == ("3",)
    both = write_wav(tmp_path / "both.wav", info={"INAM": "Info Title"}, tags={"title": "ID3"})
    assert inspect_media(both).metadata.title == "ID3"
    assert read_editable_tags(both)["title"] == ("ID3",)
    # A WAV row read before the INFO list was read is read again by the next scan.
    assert not metadata_inspection_current(4, "a.wav")
    assert metadata_inspection_current(4, "a.flac") and metadata_inspection_current(5, "a.wav")


def test_wav_patch_writes_only_its_fields_to_both_places(tmp_path: Path) -> None:
    from beatneat.audio.tag_editor import tag_patch_scope

    source = write_wav(
        tmp_path / "song.wav",
        info={"INAM": "Info Title", "IART": "Info Artist", "IPRD": "Info Album", "IPRT": "4"},
    )
    stage = tmp_path / "stage.wav"
    patch = TagPatch.from_mapping(
        {"title": ("New Title",), "album": (), "track_number": ("5",), "track_total": ()}
    )
    stage_id3_copy(source, stage, replace(_EMPTY, tag_patch=patch))
    assert _info(stage) == [("INAM", "New Title"), ("IART", "Info Artist"), ("IPRT", "5")]
    editable = read_editable_tags(stage)
    assert (editable["title"], editable["artist"], editable["album"]) == (
        ("New Title",),
        ("Info Artist",),
        (),
    )
    assert WAVE(stage).tags["TIT2"].text == ["New Title"]
    assert "TPE1" not in WAVE(stage).tags
    assert not compare(capture(source), capture(stage), tag_patch_scope(patch))


def test_wav_cover_write_keeps_the_riff_info_list_byte_for_byte(tmp_path: Path) -> None:
    source = write_wav(tmp_path / "song.wav", info=_INFO, tags=_OLD, chunks=[_FOREIGN])
    original = source.read_bytes()
    covered = stage_artwork_copy(source, tmp_path / "cover.wav", EmbeddedArtwork(_PNG, "image/png"))
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    assert inspect_media(covered).metadata.title == "Old Title"
    assert _chunk(covered, b"LIST") == _chunk(source, b"LIST")
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(source)
    assert source.read_bytes() == original


def test_wav_with_a_malformed_or_repeated_info_list_is_read_but_refused(tmp_path: Path) -> None:
    good = write_wav(tmp_path / "good.wav", info={"INAM": "Info Title"}, tags=_OLD)
    data = good.read_bytes()
    list_at = data.index(b"LIST")
    broken = bytearray(data)
    struct.pack_into("<I", broken, list_at + 16, 4_000)  # the INAM entry overruns its list
    repeated = data[:list_at] + riff_info_list({"INAM": "Second"}) + data[list_at:]
    repeated = b"RIFF" + struct.pack("<I", len(repeated) - 8) + repeated[8:]
    for name, content in (("malformed.wav", bytes(broken)), ("repeated.wav", repeated)):
        source = tmp_path / name
        source.write_bytes(content)
        assert inspect_media(source).metadata.title == "Old Title"
        refusal = media_write_refusal(source)
        assert refusal is not None and "RIFF INFO" in refusal.message
        target = tmp_path / f"staged-{name}"
        with pytest.raises(ID3WriteError, match="RIFF INFO"):
            stage_id3_copy(source, target, _values())
        assert not target.exists()
        assert source.read_bytes() == content


@pytest.mark.parametrize("damage", ["truncated", "partial_frame", "float"])
def test_wav_damaged_or_other_codec_is_refused_before_staging(tmp_path: Path, damage: str) -> None:
    source = write_wav(tmp_path / "song.wav", info=_INFO, tags=_OLD)
    data = bytearray(source.read_bytes())
    if damage == "truncated":
        data = data[:-9]
    elif damage == "partial_frame":
        data_at = data.index(b"data")
        length = struct.unpack_from("<I", data, data_at + 4)[0]
        struct.pack_into("<I", data, data_at + 4, length - 1)
    else:
        fmt_at = data.index(b"fmt ")
        struct.pack_into("<H", data, fmt_at + 8, 3)  # IEEE float samples
    source.write_bytes(bytes(data))
    refusal = media_write_refusal(source)
    assert refusal is not None and "WAV" in refusal.message
    for stage in (
        lambda target: stage_id3_copy(source, target, _values()),
        lambda target: stage_artwork_copy(source, target, EmbeddedArtwork(_PNG, "image/png")),
    ):
        target = tmp_path / "staged.wav"
        with pytest.raises(ID3WriteError, match="WAV"):
            stage(target)
        assert not target.exists()
    assert source.read_bytes() == bytes(data)


def test_wav_fingerprint_and_full_decode_survive_tag_write(tmp_path: Path) -> None:
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic WAV signal")
    source = write_wav(tmp_path / "song.wav", seconds=12, sample_rate=44_100, info=_INFO)
    staged = stage_id3_copy(source, tmp_path / "staged.wav", _values())
    adapter = ChromaprintAdapter(executable=fpcalc)
    fingerprint = adapter.fingerprint(source)
    assert fingerprint.fingerprint and adapter.fingerprint(staged) == fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "wav"
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.02)


# -- WAV: also write RIFF INFO (wav_riff_info_tags) ----------------------------------------------


def test_wav_write_with_riff_info_off_keeps_the_info_list_byte_for_byte(tmp_path: Path) -> None:
    source = write_wav(tmp_path / "song.wav", info=_INFO, tags=_OLD, chunks=[_FOREIGN])
    original = source.read_bytes()
    staged = stage_id3_copy(
        source,
        tmp_path / "staged.wav",
        replace(_values(), album=None, riff_info=False),
    )
    assert _chunk(staged, b"LIST") == _chunk(source, b"LIST")
    metadata = inspect_media(staged).metadata
    # The ID3 chunk's values are read first, so the new title shows over the INFO title.
    assert (metadata.title, metadata.artists, metadata.album) == ("New Title", ("Artist",), None)
    assert WAVE(staged).tags["TIT2"].text == ["New Title"]
    assert media_audio_payload_digest(staged) == media_audio_payload_digest(source)
    assert source.read_bytes() == original


def test_wav_riff_info_off_refuses_a_clear_the_info_list_would_undo(tmp_path: Path) -> None:
    source = write_wav(tmp_path / "song.wav", info=_INFO, tags=_OLD)
    original = source.read_bytes()
    target = tmp_path / "staged.wav"
    patch = TagPatch.from_mapping({"title": ()})
    with pytest.raises(ID3WriteError, match="RIFF INFO list still holds"):
        stage_id3_copy(source, target, replace(_EMPTY, tag_patch=patch, riff_info=False))
    assert not target.exists()
    assert source.read_bytes() == original
    cleared = stage_id3_copy(source, target, replace(_EMPTY, tag_patch=patch))
    assert inspect_media(cleared).metadata.title is None


def test_the_write_plan_binds_the_riff_info_choice(tmp_path: Path) -> None:
    from beatneat.application.mutation_plan import (
        SourceIdentity,
        bind_wav_riff_info,
        build_mutation_manifest,
        deserialize_mutation_manifest,
        serialize_mutation_manifest,
    )
    from beatneat.config import UserSettings

    off = UserSettings(wav_riff_info_tags=False)
    assert bind_wav_riff_info(_values(), Path("song.wav"), off).riff_info is False
    assert bind_wav_riff_info(_values(), Path("song.flac"), off).riff_info is True
    assert bind_wav_riff_info(_values(), Path("song.wav"), UserSettings()).riff_info is True
    utf8 = UserSettings(wav_riff_info_text="utf8")
    assert bind_wav_riff_info(_values(), Path("song.WAVE"), utf8).riff_info_text == "utf8"
    assert bind_wav_riff_info(_values(), Path("song.dff"), utf8).riff_info_text == (
        "windows_compatible"
    )
    library = tmp_path / "library"
    arguments = dict(
        decision_id="synthetic-confirmation",
        source=SourceIdentity(library / "song.wav", 42, 98765, "a" * 64),
        library_root=library,
        target_relative_path=PureWindowsPath("song.wav"),
        backup_root=tmp_path / "recovery",
    )
    kept = build_mutation_manifest(**arguments, managed_values=replace(_values(), riff_info=False))
    written = build_mutation_manifest(**arguments, managed_values=_values())
    document = serialize_mutation_manifest(kept)
    assert '"riff_info":false' in document.replace(" ", "")
    assert '"riff_info"' not in serialize_mutation_manifest(written)
    assert kept.manifest_id != written.manifest_id
    assert deserialize_mutation_manifest(document).managed_values.riff_info is False
    as_utf8 = build_mutation_manifest(
        **arguments, managed_values=replace(_values(), riff_info_text="utf8")
    )
    stored = serialize_mutation_manifest(as_utf8)
    assert deserialize_mutation_manifest(stored).managed_values.riff_info_text == "utf8"
    assert as_utf8.manifest_id not in {kept.manifest_id, written.manifest_id}
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(stored.replace('"utf8"', '"windows_compatible"'))
    with pytest.raises(ValueError, match="tampered"):
        deserialize_mutation_manifest(document.replace('"riff_info":false', '"riff_info":true'))


# -- review fixes: changed fields only, the text choice, raw entries, the preview refusal ---------


def _info_raw(path: Path) -> bytes:
    return _chunk(path, b"LIST")


def test_a_write_rewrites_only_the_info_fields_whose_value_changes(tmp_path: Path) -> None:
    source = write_wav(
        tmp_path / "song.wav",
        info={"INAM": "Info title", "IART": "Info artist", "ISFT": "Recorder"},
        tags={"title": "Id3 title", "artist": "Id3 artist"},
    )
    # A whole-file write that keeps the title and artist the file reads and sets a genre.
    values = ManagedID3Values(
        title="Id3 title",
        artist="Id3 artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre="Folk",
    )
    staged = stage_id3_copy(source, tmp_path / "staged.wav", values)
    assert _info(staged) == [
        ("INAM", "Info title"),
        ("IART", "Info artist"),
        ("ISFT", "Recorder"),
        ("IGNR", "Folk"),
    ]
    unchanged = stage_id3_copy(source, tmp_path / "unchanged.wav", replace(values, genre=None))
    assert _info_raw(unchanged) == _info_raw(source)


@pytest.mark.parametrize(
    ("choice", "text", "stored"),
    [
        ("windows_compatible", "Café", b"Caf\xe9\x00"),
        ("utf8", "Café", "Café".encode() + b"\x00"),
        ("windows_compatible", "Ελλάδα", "Ελλάδα".encode() + b"\x00"),
        # Its Windows-1252 bytes would read back as other UTF-8 text ("é").
        ("windows_compatible", "Ã©", "Ã©".encode() + b"\x00"),
    ],
)
def test_the_riff_info_text_choice_decides_how_a_text_is_stored(
    tmp_path: Path, choice: str, text: str, stored: bytes
) -> None:
    source = write_wav(tmp_path / "song.wav", info={"INAM": "Old"})
    patch = TagPatch.from_mapping({"title": (text,)})
    staged = stage_id3_copy(
        source, tmp_path / "staged.wav", replace(_EMPTY, tag_patch=patch, riff_info_text=choice)
    )
    body = _info_raw(staged)
    assert b"INAM" + len(stored).to_bytes(4, "little") + stored in body
    assert _info(staged) == [("INAM", text)]
    assert read_editable_tags(staged)["title"] == (text,)


def test_untouched_info_entries_keep_their_bytes_and_trailing_zeros(tmp_path: Path) -> None:
    from beatneat.audio.synthetic_media import riff_chunk

    entries = (
        b"ISFT"
        + struct.pack("<I", 3)
        + b"abc"
        + b"\x7f"  # a non-zero pad byte
        + b"INAM"
        + struct.pack("<I", 4)
        + b"Old\x00"
        + b"\x00\x00\x00"  # zero bytes some writers leave after the last entry
    )
    info = riff_chunk(b"LIST", b"INFO" + entries)
    data = bytearray(write_wav(tmp_path / "plain.wav").read_bytes())
    data_at = data.index(b"data")
    data[data_at:data_at] = info
    struct.pack_into("<I", data, 4, len(data) - 8)
    source = tmp_path / "song.wav"
    source.write_bytes(bytes(data))
    assert media_write_refusal(source) is None
    assert inspect_media(source).metadata.title == "Old"
    patch = TagPatch.from_mapping({"title": ("New",)})
    staged = stage_id3_copy(source, tmp_path / "staged.wav", replace(_EMPTY, tag_patch=patch))
    body = _info_raw(staged)
    assert body.startswith(b"INFO" + b"ISFT" + struct.pack("<I", 3) + b"abc\x7f")
    assert body.endswith(b"INAM" + struct.pack("<I", 4) + b"New\x00" + b"\x00\x00\x00")
    assert inspect_media(staged).metadata.title == "New"


def test_a_clear_the_kept_info_list_would_undo_is_refused_at_preview(tmp_path: Path) -> None:
    from beatneat.application.write_readiness import apply_write_refusal

    source = write_wav(tmp_path / "song.wav", info=_INFO, tags=_OLD)
    clear = replace(_EMPTY, tag_patch=TagPatch.from_mapping({"title": ()}), riff_info=False)
    refusal = apply_write_refusal(source, clear)
    assert refusal is not None and refusal.reason == "not_writable_staging"
    assert "RIFF INFO list still holds" in refusal.message
    assert apply_write_refusal(source, replace(clear, riff_info=True)) is None
    keep_title = replace(_EMPTY, tag_patch=TagPatch.from_mapping({"album": ()}), riff_info=False)
    assert apply_write_refusal(source, keep_title) is None


def test_a_dff_with_a_lower_case_tag_chunk_is_read_and_stays_read_only(tmp_path: Path) -> None:
    source = write_dff(tmp_path / "song.dff", tags=_OLD)
    data = bytearray(source.read_bytes())
    start, _end = _dff_spans(bytes(data))[b"ID3 "]
    data[start : start + 4] = b"id3 "
    source.write_bytes(bytes(data))
    inspected = inspect_media(source)
    assert inspected.status == "no_tags" and inspected.technical.sample_rate == DSD64_RATE
    refusal = media_write_refusal(source)
    assert refusal is not None and "'id3 '" in refusal.message
    target = tmp_path / "staged.dff"
    with pytest.raises(ID3WriteError, match="'id3 '"):
        stage_id3_copy(source, target, _values())
    assert not target.exists()
    assert source.read_bytes() == bytes(data)

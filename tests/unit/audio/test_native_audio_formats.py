"""Native container tests use only signals synthesized in this test's directory."""

from __future__ import annotations

import base64
import io
import math
import shutil
import struct
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.aiff import AIFF
from mutagen.apev2 import APEv2
from mutagen.dsf import DSF
from mutagen.id3 import ID3, TIT2, TXXX

from beatneat.application.duplicate_copies import (
    AuditSettings,
    DuplicateCopiesAuditor,
    load_rows,
)
from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.scan_service import ScanService
from beatneat.application.write_readiness import media_write_refusal
from beatneat.audio.decode_verify import verify_file
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.formats import MUSEPACK, media_backend, media_format_for_path
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.audio.synthetic_media import write_dff, write_wav
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_files

_RATE = 44_100
_EXTENDED_RATE = bytes.fromhex("400eac44000000000000")
_ANNOTATION = b"Retain this odd-length annotation"
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _aiff_chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack(">I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def _id3_tag() -> bytes:
    tags = ID3()
    tags.add(TIT2(encoding=1, text=["Old Title"]))
    tags.add(TXXX(encoding=1, desc="PRIVATE", text=["Retain this value"]))
    output = io.BytesIO()
    tags.save(output, v2_version=3)
    return output.getvalue()


def _aiff(path: Path, *, seconds: int = 1, tags: bool = True) -> Path:
    frames = _RATE * seconds
    little_endian = path.suffix.casefold() == ".aifc"
    endian = "<h" if little_endian else ">h"
    pcm = bytearray(frames * 2)
    for frame in range(frames):
        struct.pack_into(
            endian, pcm, frame * 2, int(12_000 * math.sin(frame / _RATE * math.tau * 440))
        )
    common = struct.pack(">HIH", 1, frames, 16) + _EXTENDED_RATE
    if little_endian:
        body = b"AIFC" + _aiff_chunk(b"FVER", bytes.fromhex("a2805140"))
        common += b"sowt\0\0"
    else:
        body = b"AIFF"
    body += _aiff_chunk(b"COMM", common)
    if tags:
        # An ID3 chunk before the samples tests preservation across a chunk resize.
        body += _aiff_chunk(b"ID3 ", _id3_tag())
    body += _aiff_chunk(b"ANNO", _ANNOTATION)
    body += _aiff_chunk(b"SSND", b"\0" * 8 + pcm)
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)
    return path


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


@pytest.mark.parametrize("suffix", [".aif", ".AIFF", ".aifc"])
@pytest.mark.parametrize("tagged", [False, True])
def test_aiff_discovery_and_verified_tag_write(tmp_path: Path, suffix: str, tagged: bool) -> None:
    source = _aiff(tmp_path / f"song{suffix}", tags=tagged)
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    supported = media_format_for_path(source)
    assert supported is not None and supported.key == "aiff"
    inspected = inspect_media(source)
    assert inspected.metadata.title == ("Old Title" if tagged else None)
    assert inspected.technical.sample_rate == _RATE
    assert media_write_refusal(source) is None
    digest = media_audio_payload_digest(source)
    staged = stage_id3_copy(source, tmp_path / f"stage{suffix}", _values())
    assert inspect_media(staged).metadata.title == "New Title"
    assert inspect_media(staged).metadata.date == "2024-06-01"
    assert media_audio_payload_digest(staged) == digest
    assert _ANNOTATION in staged.read_bytes()
    if tagged:
        assert AIFF(staged).tags["TXXX:PRIVATE"].text == ["Retain this value"]
    assert source.read_bytes() == original


def test_aiff_truncated_samples_refuse_before_staging(tmp_path: Path) -> None:
    source = _aiff(tmp_path / "song.aiff")
    source.write_bytes(source.read_bytes()[:-4])
    refusal = media_write_refusal(source)
    assert refusal is not None and "AIFF" in refusal.message
    staged = tmp_path / "staged.aiff"
    with pytest.raises(ID3WriteError, match="AIFF"):
        stage_id3_copy(source, staged, _values())
    assert not staged.exists()


def test_aiff_tags_are_added_to_the_inventory(tmp_path: Path) -> None:
    source = _aiff(tmp_path / "song.aiff")
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        scope = OperationScope(roots=(ScanRoot(tmp_path),))
        ScanService(factory, inspector=inspect_media).scan(scope)
        with factory() as session:
            row = InventoryRepository(session).get_by_path(source)
            assert row is not None and row.title == "Old Title"
    finally:
        engine.dispose()


def test_aiff_artwork_write_keeps_odd_chunks_and_existing_tags(tmp_path: Path) -> None:
    source = _aiff(tmp_path / "song.aiff")
    original = source.read_bytes()
    target = stage_artwork_copy(
        source, tmp_path / "staged.aiff", EmbeddedArtwork(_PNG, "image/png")
    )
    cover = read_media_embedded_front_cover(target)
    assert cover is not None and cover.data == _PNG
    assert media_audio_payload_digest(target) == media_audio_payload_digest(source)
    assert _ANNOTATION in target.read_bytes()
    assert inspect_media(target).metadata.title == "Old Title"
    assert source.read_bytes() == original


def test_aiff_fingerprint_and_full_decode_survive_tag_write(tmp_path: Path) -> None:
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic AIFF signal")
    source = _aiff(tmp_path / "song.aiff", seconds=12)
    staged = stage_id3_copy(source, tmp_path / "staged.aiff", _values())
    adapter = ChromaprintAdapter(executable=fpcalc)
    fingerprint = adapter.fingerprint(source)
    assert fingerprint.fingerprint
    assert adapter.fingerprint(staged) == fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "aiff"
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.02)


def _wavpack(path: Path, *, tagged: bool = False, legacy: bool = False, seconds: int = 1) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is needed to encode the synthetic WavPack signal")
    generated = path.with_suffix(".generated")
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={_RATE}:duration={seconds}",
            "-c:a",
            "wavpack",
            "-f",
            "wv",
            str(generated),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    generated.rename(path)
    if tagged:
        tags = APEv2()
        tags["Title"] = "Old Title"
        tags["PRIVATE"] = "Retain this value"
        tags.save(path)
    if legacy:
        with path.open("ab") as stream:
            stream.write(b"TAG" + b"Legacy values".ljust(125, b"\0"))
    return path


@pytest.mark.parametrize("tagged", [False, True])
def test_wavpack_discovery_and_verified_tag_and_cover_writes(tmp_path: Path, tagged: bool) -> None:
    source = _wavpack(tmp_path / "song.WV", tagged=tagged, legacy=tagged)
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    inspected = inspect_media(source)
    assert inspected.metadata.title == ("Old Title" if tagged else None)
    assert inspected.technical.sample_rate == _RATE
    assert media_write_refusal(source) is None
    digest = media_audio_payload_digest(source)
    staged = stage_id3_copy(source, tmp_path / "staged.wv", _values())
    assert inspect_media(staged).metadata.title == "New Title"
    covered = stage_artwork_copy(
        staged, tmp_path / "covered.wv", EmbeddedArtwork(_PNG, "image/png")
    )
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(staged) == digest
    if tagged:
        assert str(APEv2(covered)["PRIVATE"]) == "Retain this value"
        assert covered.read_bytes()[-128:] == original[-128:]
    assert source.read_bytes() == original


def test_wavpack_damaged_block_refuses_tag_writes(tmp_path: Path) -> None:
    source = _wavpack(tmp_path / "song.wv")
    original = source.read_bytes()
    source.write_bytes(original[:-10])
    refusal = media_write_refusal(source)
    assert refusal is not None and "WavPack" in refusal.message
    staged = tmp_path / "staged.wv"
    with pytest.raises(ID3WriteError, match="WavPack"):
        stage_id3_copy(source, staged, _values())
    assert not staged.exists()


def test_wavpack_hybrid_block_after_lossless_header_holds_path_changes(tmp_path: Path) -> None:
    # Model a mode transition in the block headers. The layout checks are independent of
    # whether a decoder can play the synthetic block data.
    blocks = bytearray((Path(__file__).parent / "fixtures" / "tone-hybrid.wv").read_bytes())
    flags = struct.unpack_from("<I", blocks, 24)[0]
    struct.pack_into("<I", blocks, 24, flags & ~8)
    source = tmp_path / "mixed.wv"
    source.write_bytes(blocks)
    refusal = wavpack_path_change_refusal(source, tmp_path / "moved.wv")
    assert refusal is not None and "correction file" in refusal
    assert media_write_refusal(source) is None
    digest = media_audio_payload_digest(source)
    staged = stage_id3_copy(source, tmp_path / "staged.wv", _values())
    assert media_audio_payload_digest(staged) == digest


def test_wavpack_rename_checks_correction_at_destination_after_review(tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = _wavpack(library / "song.wv", tagged=True)
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        root = ScanRoot(library)
        with factory.begin() as session:
            RootRepository(session).upsert_root(root, available=True)
        ScanService(factory, inspector=inspect_media).scan(OperationScope(roots=(root,)))
        service = FilenameRenameService(factory)
        preview = service.preview(
            (source,),
            naming_template="{title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backup",
        )
        (member,) = preview.plan.members
        sidecar = member.target_path.with_suffix(".wvc")
        sidecar.write_bytes(b"synthetic correction placeholder")
        with pytest.raises(FilenameRenameError, match="correction"):
            service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert source.is_file() and not member.target_path.exists()
        assert sidecar.read_bytes() == b"synthetic correction placeholder"
    finally:
        engine.dispose()


def test_duplicate_ranking_reads_wavpack_mode_and_rejects_unreadable_headers(
    tmp_path: Path,
) -> None:
    source = _wavpack(tmp_path / "lossless.wv", tagged=True)
    data = bytearray(source.read_bytes())
    flags = struct.unpack_from("<I", data, 24)[0]
    struct.pack_into("<I", data, 24, flags | 8)
    (tmp_path / "hybrid.wv").write_bytes(data)
    (tmp_path / "broken.wv").write_bytes(b"wvpk")
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        ScanService(factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        auditor = DuplicateCopiesAuditor(factory, AuditSettings())
        rows = {Path(row.path).name: row for row in load_rows(factory)}
        assert auditor.lossless(rows["lossless.wv"])
        assert not auditor.lossless(rows["hybrid.wv"])
        unreadable = replace(rows["lossless.wv"], path=str(tmp_path / "broken.wv"))
        assert not auditor.lossless(unreadable)
    finally:
        engine.dispose()


def test_wavpack_inventory_fingerprint_and_full_decode_survive_tag_write(tmp_path: Path) -> None:
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic WavPack signal")
    source = _wavpack(tmp_path / "song.wv", tagged=True, seconds=12)
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        scope = OperationScope(roots=(ScanRoot(tmp_path),))
        ScanService(factory, inspector=inspect_media).scan(scope)
        with factory() as session:
            row = InventoryRepository(session).get_by_path(source)
            assert row is not None and row.title == "Old Title"
    finally:
        engine.dispose()
    staged = stage_id3_copy(source, tmp_path / "staged.wv", _values())
    adapter = ChromaprintAdapter(executable=fpcalc)
    fingerprint = adapter.fingerprint(source)
    assert fingerprint.fingerprint
    assert adapter.fingerprint(staged) == fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "wavpack"
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.02)


@pytest.mark.parametrize("tagged", [False, True])
def test_musepack_sv8_verified_tag_and_cover_write(tmp_path: Path, tagged: bool) -> None:
    source = tmp_path / "song.MPC"
    frames = (Path(__file__).parent / "fixtures" / "tone-sv8.mpc").read_bytes()
    prefix = _id3_tag() if tagged else b""
    source.write_bytes(prefix + frames)
    if tagged:
        tags = APEv2()
        tags["Title"] = "Old Title"
        tags["PRIVATE"] = "Retain this value"
        tags.save(source)
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    assert inspect_media(source).metadata.title == ("Old Title" if tagged else None)
    assert inspect_media(source).technical.sample_rate == _RATE
    assert media_write_refusal(source) is None
    stage = stage_id3_copy(source, tmp_path / "staged.mpc", _values())
    covered = stage_artwork_copy(
        stage, tmp_path / "covered.mpc", EmbeddedArtwork(_PNG, "image/png")
    )
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    assert inspect_media(covered).metadata.title == "New Title"
    assert covered.read_bytes().startswith(prefix + frames)
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(source)
    if tagged:
        assert str(APEv2(covered)["PRIVATE"]) == "Retain this value"
    assert source.read_bytes() == original


def test_musepack_sv8_requires_intact_header_and_end_packet(tmp_path: Path) -> None:
    data = (Path(__file__).parent / "fixtures" / "tone-sv8.mpc").read_bytes()
    source = tmp_path / "song.mpc"
    for broken in (data[:-3], data[:7] + bytes([data[7] ^ 1]) + data[8:]):
        source.write_bytes(broken)
        refusal = media_write_refusal(source)
        assert refusal is not None and "Musepack" in refusal.message
        staged = tmp_path / "staged.mpc"
        with pytest.raises(ID3WriteError, match="Musepack"):
            stage_id3_copy(source, staged, _values())
        assert not staged.exists()


@pytest.mark.parametrize("fixture", ["tone-sv7.mpc", "tone-sv7-flush.mpc"])
def test_musepack_sv7_verified_tags_cover_and_exact_stream(tmp_path: Path, fixture: str) -> None:
    frames = (Path(__file__).parent / "fixtures" / fixture).read_bytes()
    source = tmp_path / "song.mp+"
    prefix = _id3_tag()
    source.write_bytes(prefix + frames)
    tags = APEv2()
    tags["PRIVATE"] = "Retain this value"
    tags.save(source)
    trailer = b"TAG" + b"Legacy values".ljust(125, b"\0")
    with source.open("ab") as stream:
        stream.write(trailer)
    original = source.read_bytes()

    assert media_write_refusal(source) is None
    staged = stage_id3_copy(source, tmp_path / "staged.mp+", _values())
    covered = stage_artwork_copy(
        staged, tmp_path / "covered.mp+", EmbeddedArtwork(_PNG, "image/png")
    )
    assert covered.read_bytes().startswith(prefix + frames)
    assert covered.read_bytes().endswith(trailer)
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(source)
    assert inspect_media(covered).metadata.title == "New Title"
    assert str(APEv2(covered)["PRIVATE"]) == "Retain this value"
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    assert source.read_bytes() == original


def test_musepack_sv7_unverified_boundary_keeps_reads_and_refuses_writes(tmp_path: Path) -> None:
    data = (Path(__file__).parent / "fixtures" / "tone-sv7-flush.mpc").read_bytes()
    source = tmp_path / "song.mpc"
    wrong_frames = data[:4] + (15).to_bytes(4, "little") + data[8:]
    changed_padding = data[:-4] + bytes([data[-4] ^ 1]) + data[-3:]
    for broken in (data[:-4], data + bytes(4), wrong_frames, changed_padding):
        source.write_bytes(broken)
        assert inspect_media(source).status == "no_tags"
        check_structure = media_backend(MUSEPACK).audit_structure
        assert check_structure is not None
        with source.open("rb") as stream:
            audit = check_structure(stream, len(broken))
        assert audit.frames_confirmed == 0
        assert [(finding.severity, finding.summary) for finding in audit.findings] == [
            (
                "attention",
                "The Musepack SV7 audio boundary could not be verified. "
                "The file stays read-only for tags and covers.",
            )
        ]
        refusal = media_write_refusal(source)
        assert refusal is not None and "SV7 audio boundary" in refusal.message
        staged = tmp_path / "staged.mpc"
        with pytest.raises(ID3WriteError, match="SV7 audio boundary"):
            stage_id3_copy(source, staged, _values())
        assert not staged.exists()


@pytest.mark.parametrize("version,suffix", [(7, ".mp+"), (8, ".mpc")])
def test_musepack_inventory_fingerprint_and_full_decode(
    tmp_path: Path,
    version: int,
    suffix: str,
) -> None:
    source = tmp_path / f"song{suffix}"
    shutil.copyfile(Path(__file__).parent / "fixtures" / f"tone-sv{version}.mpc", source)
    tags = APEv2()
    tags["Title"] = "Old Title"
    tags.save(source)
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        ScanService(factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        with factory() as session:
            row = InventoryRepository(session).get_by_path(source)
            assert row is not None and row.title == "Old Title"
    finally:
        engine.dispose()
    path = stage_id3_copy(source, tmp_path / f"staged{suffix}", _values())

    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic Musepack signal")
    adapter = ChromaprintAdapter(executable=fpcalc)
    fingerprint = adapter.fingerprint(source)
    assert fingerprint.fingerprint and adapter.fingerprint(path) == fingerprint
    before, after = (verify_file(file, ffmpeg=ffmpeg) for file in (source, path))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "musepack"
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.4)


def _dsf(
    path: Path, *, seconds: int = 1, order: int = 1, channels: int = 1, tagged: bool = True
) -> Path:
    # A 441 Hz first-order pulse-density modulated cycle at DSD64 is 6400 bits long.
    rate = 2_822_400
    period = rate // 441
    cycle = bytearray(period // 8)
    error = 0.0
    for index in range(period):
        error += 0.5 + 0.35 * math.sin(index / period * math.tau)
        if error >= 1:
            error -= 1
            within = index % 8
            cycle[index // 8] |= 1 << (within if order == 1 else 7 - within)
    count = rate * seconds
    per_channel = cycle * (count // period)
    payload = b"".join(
        bytes(per_channel[start : start + 4096]).ljust(4096, b"\0") * channels
        for start in range(0, len(per_channel), 4096)
    )
    info = struct.pack(
        "<4sQIIIIIIQII", b"fmt ", 52, 1, 0, channels, channels, rate, order, count, 4096, 0
    )
    data = struct.pack("<4sQ", b"data", 12 + len(payload)) + payload
    id3 = _id3_tag() if tagged else b""
    end = 28 + len(info) + len(data)
    header = struct.pack("<4sQQQ", b"DSD ", 28, end + len(id3), end if id3 else 0)
    path.write_bytes(header + info + data + id3)
    return path


@pytest.mark.parametrize("order,channels", [(1, 1), (8, 2)])
@pytest.mark.parametrize("tagged", [False, True])
def test_dsf_discovery_and_verified_tag_and_cover_writes(
    tmp_path: Path,
    order: int,
    channels: int,
    tagged: bool,
) -> None:
    source = _dsf(tmp_path / "song.DSF", order=order, channels=channels, tagged=tagged)
    original = source.read_bytes()
    assert list(discover_media_files(OperationScope(roots=(ScanRoot(tmp_path),)))) == [source]
    inspected = inspect_media(source)
    assert inspected.metadata.title == ("Old Title" if tagged else None)
    assert inspected.technical.sample_rate == 2_822_400
    assert inspected.technical.channels == channels
    assert inspected.technical.bitrate == 2_822_400 * channels
    assert media_write_refusal(source) is None
    staged = stage_id3_copy(source, tmp_path / "staged.dsf", _values())
    covered = stage_artwork_copy(
        staged, tmp_path / "covered.dsf", EmbeddedArtwork(_PNG, "image/png")
    )
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    assert inspect_media(covered).metadata.title == "New Title"
    encoded = covered.read_bytes()
    data_end = struct.unpack_from("<Q", encoded, 20)[0]
    assert encoded[28:data_end] == original[28:data_end]
    assert media_audio_payload_digest(covered) == media_audio_payload_digest(source)
    if tagged:
        assert DSF(covered).tags["TXXX:PRIVATE"].text == ["Retain this value"]
    assert source.read_bytes() == original


def test_dsf_rejects_a_tag_pointer_that_overlaps_the_audio(tmp_path: Path) -> None:
    source = _dsf(tmp_path / "song.dsf")
    data = bytearray(source.read_bytes())
    pointer = struct.unpack_from("<Q", data, 20)[0]
    struct.pack_into("<Q", data, 20, pointer - 2)
    source.write_bytes(data)
    refusal = media_write_refusal(source)
    assert refusal is not None and "DSF" in refusal.message
    staged = tmp_path / "staged.dsf"
    with pytest.raises(ID3WriteError, match="DSF"):
        stage_id3_copy(source, staged, _values())
    assert not staged.exists()


def test_dsf_inventory_fingerprint_and_full_decode_survive_tag_write(tmp_path: Path) -> None:
    source = _dsf(tmp_path / "song.dsf", seconds=12)
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        ScanService(factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(tmp_path),))
        )
        with factory() as session:
            row = InventoryRepository(session).get_by_path(source)
            assert row is not None and row.title == "Old Title"
    finally:
        engine.dispose()
    ffmpeg, fpcalc = shutil.which("ffmpeg"), shutil.which("fpcalc")
    if not ffmpeg or not fpcalc:
        pytest.skip("ffmpeg and Chromaprint are needed to verify the synthetic DSF signal")
    staged = stage_id3_copy(source, tmp_path / "staged.dsf", _values())
    adapter = ChromaprintAdapter(executable=fpcalc)
    fingerprint = adapter.fingerprint(source)
    assert fingerprint.fingerprint and adapter.fingerprint(staged) == fingerprint
    before, after = (verify_file(path, ffmpeg=ffmpeg) for path in (source, staged))
    assert before.status == after.status == "decoded"
    assert before.codec == after.codec == "dsf"
    # The tag write changes nothing about the decode. (ffmpeg 9.1 reports one decode error on
    # this synthetic stream that earlier builds did not, so the count is compared, not fixed.)
    # A broken generator that decodes with errors on both sides still fails.
    assert after.decode_errors == before.decode_errors <= 1
    assert before.sample_rate == after.sample_rate == 176_400
    assert before.decoded_seconds == after.decoded_seconds == pytest.approx(12, abs=0.04)


@pytest.mark.parametrize("suffix", [".aiff", ".wv", ".mpc", ".dsf", ".dff", ".wav"])
@pytest.mark.parametrize("write", ["classical", "ReplayGain"])
def test_native_format_refuses_unverified_specialized_writes(
    tmp_path: Path, suffix: str, write: str
) -> None:
    from beatneat.domain.classical_tags import ClassicalTags
    from beatneat.domain.loudness import LoudnessTags

    source = tmp_path / f"source{suffix}"
    if suffix == ".mpc":
        source.write_bytes((Path(__file__).parent / "fixtures" / "tone-sv8.mpc").read_bytes())
    elif suffix == ".dff":
        write_dff(source, tags={"title": "Old Title"})
    elif suffix == ".wav":
        write_wav(source, info={"INAM": "Old Title"}, tags={"title": "Old Title"})
    else:
        {".aiff": _aiff, ".wv": _wavpack, ".dsf": _dsf}[suffix](source)
    original = source.read_bytes()

    target = tmp_path / f"staged{suffix}"
    if write == "classical":
        values = replace(_values(), classical_tags=ClassicalTags("Invented Suite", "Adagio", 1))
    else:
        values = ManagedID3Values(
            title=None,
            artist=None,
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
            loudness_tags=LoudnessTags.measured(-14.0, 0.5, reference_lufs=-18),
        )
    with pytest.raises(ID3WriteError, match=f"does not support {write}"):
        stage_id3_copy(source, target, values)
    assert not target.exists()
    assert source.read_bytes() == original

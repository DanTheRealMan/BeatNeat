"""0.8.62 review: a bounded seek-index walk, the Clusters' stored positions after a re-layout,
the EBML header's length limits, bounded scans and deeper fuzzing. Synthetic files only, except
the pinned Matroska test files when ``MP3_CLEANER_MATROSKA_TEST_FILES`` names them."""

from __future__ import annotations

import io
import os
import random
import shutil
import tracemalloc
from pathlib import Path

import pytest

from beatneat.audio import ebml, matroska_media
from beatneat.audio import matroska_layout as ml
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.audio.synthetic_media import matroska_bytes, matroska_tag, write_matroska

_VALUES = ManagedID3Values(
    title="New Title",
    artist="New Artist",
    album_artist="New Album Artist",
    album="New Album",
    track_number=2,
    track_total=10,
    disc_number=1,
    disc_total=2,
    date="2026-05-04",
    genre="Jazz",
)


def _tags() -> list[bytes]:
    return [
        matroska_tag([("TITLE", "Old Album")], level=50),
        matroska_tag([("TITLE", "Old Title"), ("ARTIST", "Old Artist")], level=30),
    ]


def _stage(source: Path, values: ManagedID3Values = _VALUES) -> Path:
    destination = source.with_name(f".{source.stem}.0123456789abcdef.stage{source.suffix}")
    matroska_media.stage_matroska_metadata_copy(source, destination, values)
    return destination


def _nested_cue_points(levels: int, payload: bytes = b"") -> bytes:
    """A Cues element whose CuePoint holds a CuePoint, ``levels`` deep."""

    element = ebml.element(0xBB, ebml.element(0xB3, b"\x00") + payload)
    for _level in range(levels - 1):
        element = ebml.element(0xBB, element)
    return ebml.element(ml.CUES, element)


def _audit_codes(path: Path) -> set[tuple[str, str]]:
    with path.open("rb") as handle:
        audit = matroska_media.audit_matroska_structure(handle, path.stat().st_size)
    return {(item.code, item.severity) for item in audit.findings}


# -- M1: the seek index walk -------------------------------------------------------------------


@pytest.mark.parametrize("levels", [40, 6000])
def test_nested_cue_points_are_a_finding_and_a_refusal_never_a_crash(
    tmp_path: Path, levels: int
) -> None:
    path = write_matroska(
        tmp_path / "nested.mka", cues=False, tags=_tags(), tail=_nested_cue_points(levels)
    )
    if levels == 6000:
        assert 20_000 < path.stat().st_size < 60_000  # the reviewer's 25 KB case
    assert inspect_media(path).status == "ok"
    assert ("matroska_index_damaged", "attention") in _audit_codes(path)
    with pytest.raises(ID3WriteError, match="seek index"):
        matroska_media.require_matroska_writable(path)
    with pytest.raises(ID3WriteError):
        _stage(path)


def test_a_deep_index_in_a_large_file_stays_within_a_memory_bound(tmp_path: Path) -> None:
    payload = ebml.element(0x4DBC, bytes(8 * 1024 * 1024))
    path = write_matroska(tmp_path / "big.mka", cues=False, tail=_nested_cue_points(40, payload))
    assert path.stat().st_size > 8 * 1024 * 1024
    tracemalloc.start()
    try:
        with pytest.raises(ID3WriteError):
            matroska_media.require_matroska_writable(path)
        _codes = _audit_codes(path)
        _peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert ("matroska_index_damaged", "attention") in _codes
    assert _peak < 48 * 1024 * 1024  # it was 352 MB


# GitHub's hosted runner (2 physical cores, branch coverage) took over 180 s; here about 14 s.
@pytest.mark.timeout(600)
def test_a_large_valid_index_is_read_within_a_memory_bound(tmp_path: Path) -> None:
    plain = write_matroska(tmp_path / "plain.mka", cues=False)
    with plain.open("rb") as stream:
        layout = ml.read_layout(stream, plain.stat().st_size)
    first = layout.relative(layout.all(ml.CLUSTER)[0].start)
    point = ebml.master(
        0xBB,
        (
            ebml.element(0xB3, ebml.encode_uint(0)),
            ebml.master(
                0xB7, (ebml.element(0xF7, b"\x01"), ebml.element(0xF1, ebml.encode_uint(first)))
            ),
        ),
    )
    # 120,000 points (1.56 MB): the bounded reader peaks near 9 MB here. A larger index proves
    # no more and only slows the test past CI's time limit under tracemalloc.
    cues = ebml.element(ml.CUES, point * 120_000)
    path = write_matroska(tmp_path / "index.mka", cues=False, tail=cues)
    tracemalloc.start()
    try:
        matroska_media.require_matroska_writable(path)
        _peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(cues) > 1_500_000
    assert _peak < 16 * 1024 * 1024


def test_one_damaged_file_never_stops_an_audit_batch(tmp_path: Path) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    music = tmp_path / "music"
    good = write_matroska(music / "a good.mka", tags=_tags())
    bad = write_matroska(
        music / "b nested.mka", cues=False, tags=_tags(), tail=_nested_cue_points(6000)
    )
    other = write_matroska(music / "c good.mka", tags=_tags())
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        audited = service.integrity_audit([good, bad, other])
    finally:
        service.close()
    by_path = {Path(item["path"]).name: item for item in audited["results"]}
    assert set(by_path) == {"a good.mka", "b nested.mka", "c good.mka"}
    codes = {finding["code"] for finding in by_path["b nested.mka"]["findings"]}
    assert "matroska_index_damaged" in codes
    for name in ("a good.mka", "c good.mka"):
        assert not [
            finding
            for finding in by_path[name]["findings"]
            if finding["code"].startswith("matroska")
        ]


# -- M2: the Clusters' stored positions -----------------------------------------------------------


def _cluster_crcs_hold(path: Path) -> bool:
    data = path.read_bytes()
    with path.open("rb") as stream:
        layout = ml.read_layout(stream, len(data))
    for item in layout.all(ml.CLUSTER):
        body = data[item.data_start : item.end]
        if ebml.crc_holds(body, ebml.children(body)) is False:
            return False
    return True


@pytest.mark.parametrize("crc", [False, True])
def test_a_relayout_rewrites_each_moved_clusters_position(tmp_path: Path, crc: bool) -> None:
    source = write_matroska(
        tmp_path / "positions.mka", tags=_tags(), cluster_positions=True, crc=crc, clusters=4
    )
    audio, before = ml.audio_state(source)
    assert before == (True, True, True, True)
    staged = _stage(source)
    after_audio, after = ml.audio_state(staged)
    starts = [item.start for item in ml.iter_top_level(staged) if item.id == ml.CLUSTER]
    assert starts != [item.start for item in ml.iter_top_level(source) if item.id == ml.CLUSTER]
    assert after == (True, True, True, True)
    assert after_audio == audio
    assert _cluster_crcs_hold(staged)


def test_a_position_that_no_longer_fits_becomes_void(tmp_path: Path) -> None:
    source = write_matroska(tmp_path / "narrow.mka", tags=_tags(), crc=True, clusters=3)
    data = bytearray(source.read_bytes())
    # Re-store each Cluster's Timestamp as a one-byte Position of the right value where it fits:
    # the synthetic Clusters start below 64 KiB, so a two-byte position is written instead.
    with source.open("rb") as stream:
        layout = ml.read_layout(stream, len(data))
    clusters = [layout.relative(item.start) for item in layout.all(ml.CLUSTER)]
    assert all(value < 256 * 256 for value in clusters)
    narrow = write_matroska(
        tmp_path / "narrow2.mka", tags=_tags(), crc=True, clusters=3, cluster_positions=True
    )
    # Shrink every eight-byte Position to two bytes plus a Void of the six left over.
    raw = bytearray(narrow.read_bytes())
    marker = bytes((0xA7, 0x88))
    count = 0
    position = raw.find(marker)
    while position != -1:
        value = int.from_bytes(raw[position + 2 : position + 10], "big")
        raw[position : position + 10] = (
            bytes((0xA7, 0x82)) + value.to_bytes(2, "big") + ebml.void(6)
        )
        count += 1
        position = raw.find(marker, position + 10)
    assert count == 3
    narrowed = tmp_path / "narrowed.mka"
    narrowed.write_bytes(_recrc(bytes(raw)))
    assert ml.audio_state(narrowed)[1] == (True, True, True)
    # A 70 KB cover moves the Clusters past 64 KiB: two bytes no longer hold their place.
    from io import BytesIO

    from PIL import Image

    from beatneat.audio.id3_writer import EmbeddedArtwork

    noise = Image.frombytes("RGB", (160, 160), random.Random(7).randbytes(160 * 160 * 3))
    buffer = BytesIO()
    noise.save(buffer, format="PNG")
    assert len(buffer.getvalue()) > 66_000
    audio = ml.audio_state(narrowed)[0]
    matroska_media.replace_matroska_artwork_in_staged_copy(
        narrowed, EmbeddedArtwork(buffer.getvalue(), "image/png")
    )
    assert ml.audio_state(narrowed) == (audio, (None, None, None))
    assert _cluster_crcs_hold(narrowed)


def _recrc(data: bytes) -> bytes:
    """Recalculate every Cluster's CRC-32 of a file edited in place (no size changes)."""

    output = bytearray(data)
    with io.BytesIO(data) as stream:
        layout = ml.read_layout(stream, len(data))
    for item in layout.all(ml.CLUSTER):
        body = bytes(output[item.data_start : item.end])
        parts = ebml.children(body)
        if parts and parts[0].id == ebml.CRC32_ID:
            crc = parts[0]
            output[item.data_start + crc.data_start : item.data_start + crc.end] = ebml.crc32(
                body[crc.end :]
            )
    return bytes(output)


def test_the_verification_refuses_a_stale_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_matroska(
        tmp_path / "positions.mka", tags=_tags(), cluster_positions=True, clusters=3
    )
    monkeypatch.setattr(ml, "_cluster_patches", lambda *_args: [])
    destination = source.with_name(".positions.0123456789abcdef.stage.mka")
    with pytest.raises(ID3WriteError, match="stored position"):
        matroska_media.stage_matroska_metadata_copy(source, destination, _VALUES)
    assert not destination.exists()


def _pinned(name: str) -> Path:
    folder = os.environ.get("MP3_CLEANER_MATROSKA_TEST_FILES")
    path = Path(folder or "") / name
    if not folder or not path.is_file():
        pytest.skip("MP3_CLEANER_MATROSKA_TEST_FILES names no folder with the pinned files")
    return path


@pytest.mark.parametrize("name", ["matroska-test2.mkv", "matroska-test3.mkv"])
def test_a_relayout_of_a_real_file_keeps_its_cluster_positions(tmp_path: Path, name: str) -> None:
    """The Matroska project's files 2 and 3 store each Cluster's Position (and CRC-32
    elements). They hold video, so BeatNeat never writes them; the layout writer is driven
    directly here to move every Cluster."""

    source = _pinned(name)
    copy = tmp_path / name
    shutil.copyfile(source, copy)
    audio, positions = ml.audio_state(copy)
    assert positions and all(value is True for value in positions)
    file = matroska_media.read_file(copy)
    tags = file.layout.first(ml.TAGS)
    assert tags is not None and file.tags_stored is not None
    grown = ml.rebuild(
        ml.TAGS,
        [
            *(part for _id, part in ml.child_parts(file.tags_stored)),
            matroska_tag([("COMMENT", "x" * 20_000)], level=50),
        ],
        crc=file.tags_crc,
    )
    with copy.open("rb") as stream:
        before_cues = [
            ml.cue_digest(
                ml.read_element(stream, item, ml.MAX_OTHER_BYTES), file.layout.cluster_index()
            )
            for item in file.layout.all(ml.CUES)
        ]
        plan = ml.plan_relayout(file.layout, stream, ml.Change(replace={tags.start: grown}))
    assert plan.moved and plan.patches
    ml.apply_plan(copy, plan)
    after_audio, after_positions = ml.audio_state(copy)
    assert after_audio == audio
    assert after_positions == positions
    with copy.open("rb") as stream:
        layout = ml.read_layout(stream, copy.stat().st_size)
        ml.require_indexes(layout, stream)
        after_cues = [
            ml.cue_digest(ml.read_element(stream, item, ml.MAX_OTHER_BYTES), layout.cluster_index())
            for item in layout.all(ml.CUES)
        ]
    assert after_cues == before_cues
    tools = (
        os.environ.get("MP3_CLEANER_MKVTOOLNIX")
        or r"C:\mp3dev\test-tools\mkvtoolnix-104.0\mkvtoolnix"
    )
    mkvinfo = Path(tools) / "mkvinfo.exe"
    if mkvinfo.is_file():
        import subprocess

        checked = subprocess.run([str(mkvinfo), str(copy)], capture_output=True, check=False)
        assert checked.returncode == 0, checked.stdout[-2000:]


# -- low items: bounded scans, length limits, Duration, deeper fuzzing -----------------------------


class _CountingStream(io.BytesIO):
    reads = 0

    def read(self, size: int | None = -1, /) -> bytes:
        type(self).reads += 1
        return super().read(size)


def test_a_walk_of_many_small_elements_reads_by_windows(tmp_path: Path) -> None:
    padding = ebml.void(2) * 100_000  # 100,000 Void elements before the Clusters
    path = write_matroska(tmp_path / "voids.mka", tags=_tags(), void_after_tags=0)
    raw = bytearray(path.read_bytes())
    tracks = raw.index(ebml.encode_id(ml.TRACKS), raw.index(ebml.encode_id(ml.TRACKS)) + 1)
    rebuilt = bytes(raw[:tracks]) + padding + bytes(raw[tracks:])
    segment = rebuilt.index(ebml.encode_id(0x18538067))
    head = ebml.read_header(rebuilt, segment)
    assert head.size is not None
    fixed = (
        rebuilt[: segment + 4]
        + ebml.encode_size(head.size + len(padding), 8)
        + rebuilt[head.data_start :]
    )
    # The SeekHead's positions after the Voids are now off: a quick read of the front is enough.
    _CountingStream.reads = 0
    stream = _CountingStream(fixed)
    layout = ml.read_layout(stream, len(fixed), quick=True)
    assert sum(1 for item in layout.elements if item.id == ebml.VOID_ID) >= 100_000
    assert _CountingStream.reads < 40  # 200 KB of headers in 64 KiB windows, not 100,000 reads


def test_the_ebml_headers_size_limit_is_honoured(tmp_path: Path) -> None:
    raw = bytearray(matroska_bytes(tags=_tags()))
    limit = raw.index(bytes((0x42, 0xF3, 0x81, 0x08)))
    raw[limit + 3] = 0x04  # EBMLMaxSizeLength 4; the Segment's size takes eight bytes
    path = tmp_path / "limits.mka"
    path.write_bytes(bytes(raw))
    assert inspect_media(path).status == "error"
    with pytest.raises(ID3WriteError, match="EBML header allows"):
        matroska_media.require_matroska_writable(path)


@pytest.mark.parametrize("duration", [float("inf"), float("nan"), -5.0])
def test_an_impossible_duration_is_an_unknown_length(tmp_path: Path, duration: float) -> None:
    path = write_matroska(tmp_path / "length.mka", duration_ms=duration)
    assert inspect_media(path).technical.duration_seconds is None


def test_element_names_in_messages_are_plain_words() -> None:
    unknown = ml.TopElement(0x1F43B676, 0, 4, 10)
    assert unknown.name == "unknown"
    assert "0x" not in unknown.name


def test_mutated_headers_never_crash_and_never_slip_past(tmp_path: Path) -> None:
    """A deeper fuzz pass: sizes and IDs of element headers are the targets, as are random bytes
    and cut lengths. Reading, the audit and the writer's checks only ever refuse, and a write
    that succeeds keeps its audio digest and reads back."""

    original = matroska_bytes(
        tags=_tags(),
        crc=True,
        chapters=True,
        clusters=4,
        cluster_positions=True,
        attachments=[("notes.txt", "text/plain", b"liner notes")],
    )
    with io.BytesIO(original) as stream:
        layout = ml.read_layout(stream, len(original))
    headers = [item.start for item in layout.elements] + [layout.segment_start]
    rng = random.Random(86201)
    written = refused = 0
    for case in range(300):
        data = bytearray(original)
        kind = case % 4
        if kind == 0:
            data = data[: rng.randrange(1, len(data))]
        elif kind == 1:
            start = rng.choice(headers)
            for offset in range(rng.randrange(1, 4)):
                data[min(len(data) - 1, start + rng.randrange(0, 12) + offset)] = rng.randrange(256)
        else:
            for _flip in range(rng.randrange(1, 5)):
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
        path = tmp_path / f"fuzz{case}.mka"
        path.write_bytes(bytes(data))
        inspect_media(path)  # never raises
        with path.open("rb") as handle:
            matroska_media.audit_matroska_structure(handle, len(data))  # never raises
        try:
            audio = media_audio_payload_digest(path)
            staged = _stage(path)
        except ID3WriteError:
            refused += 1
            continue
        written += 1
        assert media_audio_payload_digest(staged) == audio
        assert inspect_media(staged).metadata.title == "New Title"
    assert written and refused

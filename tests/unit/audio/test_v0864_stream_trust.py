"""0.8.64: what the stream check may conclude, and from what (review T1008b).

Frames with impossible side information are no covered stream; nothing is compared with data from
before a run; a second stream's VBR header frame is metadata too; the file is read no further than
it was long, and a limit or a cancel that comes during the last read still counts. Synthetic
streams and local LAME encodes only.
"""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests.unit.audio.test_v0864_stream_limits import _dense_frame, _encode, needs_ffmpeg

from beatneat.audio import mpeg_stream_continuity as walk
from beatneat.audio.mpeg_header_repair import read_layout
from beatneat.domain.decode_verify import DecodeMeasurement, verdict

_VALID = _dense_frame(0, 8)


class _Observed(io.BytesIO):
    """Records the ranges asked for, and that the body was read (a clock or a cancel can follow)."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.ranges: list[tuple[int, int]] = []
        self.read_body = False

    def read(self, size: int | None = -1, /) -> bytes:
        assert size is not None and size >= 0
        start = self.tell()
        self.ranges.append((start, start + size))
        if size > 32:
            self.read_body = True
        return super().read(size)


@pytest.mark.parametrize("tags", [b"", b"ID3\x04\x00\x00\x00\x00\x00\x00", b"ID3\x04", b"TAG"])
def test_nothing_appended_after_the_file_was_opened_is_read(tags: bytes) -> None:
    source = _Observed(tags + _VALID * 40)
    found = walk.walk_stream(source, len(tags))
    assert found.state == "unwalkable"
    assert all(end <= len(tags) for _start, end in source.ranges), source.ranges


def test_a_deadline_passed_during_the_last_read_discards_the_walk() -> None:
    source = _Observed(_VALID * 100)
    found = walk.walk_stream(
        source, 2_400, clock=lambda: walk.MAX_WALK_SECONDS + 1 if source.read_body else 0.0
    )
    assert source.read_body and (found.state, found.frames) == ("too_slow", 0)


def test_a_cancel_during_the_last_read_publishes_nothing() -> None:
    source = _Observed(_VALID * 100)
    with pytest.raises(walk.WalkCancelled):
        walk.walk_stream(source, 2_400, is_cancelled=lambda: source.read_body)


def test_a_deadline_or_cancel_while_the_last_frames_are_walked_counts_too() -> None:
    calls = {"clock": 0, "cancel": 0}

    def late(name: str) -> int:
        calls[name] += 1
        return calls[name]

    # The checks before and after the only read pass; the one before the result does not.
    found = walk.walk_stream(
        io.BytesIO(_VALID * 100),
        2_400,
        clock=lambda: walk.MAX_WALK_SECONDS + 1 if late("clock") > 3 else 0.0,
    )
    assert (found.state, found.frames) == ("too_slow", 0)
    with pytest.raises(walk.WalkCancelled):
        walk.walk_stream(io.BytesIO(_VALID * 100), 2_400, is_cancelled=lambda: late("cancel") > 2)


def test_a_read_that_ends_before_the_file_does_is_not_a_walk() -> None:
    """The share answered with less than the size it gave (no error): not the whole file."""

    found = walk.walk_stream(io.BytesIO(_VALID * 60), 24 * 100)
    assert (found.state, found.frames, found.breaks) == ("unread", 0, 0)


def test_frames_with_impossible_side_information_are_not_covered() -> None:
    impossible = _dense_frame(0, 4_095)
    data = _VALID * 20 + impossible * 60 + _VALID * 20
    found = walk.walk_stream(io.BytesIO(data), len(data))
    assert found.breaks == 0 and found.invalid_frames == 60 and found.frames == 40
    assert found.state == "partial" and found.skipped_bytes == 60 * 24
    # A single one among thousands is enough: the walk concluded nothing there.
    data = _VALID * 5_000 + impossible + _VALID * 5_000
    found = walk.walk_stream(io.BytesIO(data), len(data))
    assert (found.state, found.invalid_frames, found.skipped_bytes) == ("partial", 1, 24)


def test_a_frame_that_reaches_back_before_its_run_is_no_baseline() -> None:
    """The first two frames after a span of junk point at data from before it; the third needs only
    the run's own, but what it would be compared with is not known."""

    reopened = _dense_frame(1, 16) + _dense_frame(2, 24) + _dense_frame(2, 8) + _VALID * 6
    data = _VALID * 8 + (bytes(4_000) + reopened) * 3
    found = walk.walk_stream(io.BytesIO(data), len(data))
    assert found.skipped_bytes == 12_000 and found.state == "partial"
    assert found.breaks == 0
    measured = DecodeMeasurement(
        status="decoded", codec="mp3", decoded_seconds=1.0, stream_breaks=found.breaks
    )
    assert not measured.glitches
    # Once a frame lies wholly in the run, the next ones are compared again.
    data += _dense_frame(2, 24) * 20
    again = walk.walk_stream(io.BytesIO(data), len(data))
    assert again.breaks == 20


@pytest.mark.parametrize(
    ("junk", "state", "headers"),
    [
        (b"", "checked", 0),
        (b"Not an MPEG frame, a stray tag. " * 40, "partial", 0),
        # A lone frame header in the span: a frame the walk did not follow may be there.
        (b"stray " * 100 + _VALID + b"stray " * 100, "partial", 1),
    ],
    ids=["nothing", "a stray tag", "a lone frame"],
)
def test_a_span_inside_the_stream_is_never_whole(junk: bytes, state: str, headers: int) -> None:
    data = _VALID * 5_000 + junk + _VALID * 5_000
    found = walk.walk_stream(io.BytesIO(data), len(data))
    assert found.state == state and found.skipped_bytes == len(junk)
    assert found.unwalked_headers == headers


@pytest.mark.parametrize(
    ("before", "after", "state"),
    [
        (b"", b"TAG" + b" " * 125, "checked"),
        (bytes(30_000), bytes(30_000), "checked"),  # zero padding
        (b"", b"LYRICSBEGINLYR00005Words000025LYRICS200" + b"TAG" + b" " * 125, "checked"),
        (b"junk " * 20, b"", "checked"),  # less than a frame's worth of anything
        (b"junk " * 2_000, b"", "partial"),
        (b"", b"junk " * 2_000, "partial"),
    ],
    ids=["ID3v1", "zeros", "Lyrics3", "a little", "much before", "much after"],
)
def test_tags_and_padding_at_the_ends_are_no_gap(before: bytes, after: bytes, state: str) -> None:
    data = before + _VALID * 20_000 + after
    found = walk.walk_stream(io.BytesIO(data), len(data))
    assert (found.state, found.frames) == (state, 20_000)


@needs_ffmpeg
@pytest.mark.parametrize("second_rate", [22_050, 44_100])
def test_a_later_streams_vbr_header_frame_is_metadata(tmp_path: Path, second_rate: int) -> None:
    first = _encode(tmp_path / "first.mp3", 44_100, 2, "-b:a", "128k")
    second = _encode(
        tmp_path / "second.mp3", second_rate, 1 if second_rate < 44_100 else 2, "-q:a", "4"
    )
    one, two = read_layout(first), read_layout(second)
    assert one is not None and two is not None
    assert b"Xing" in second[: two.frame_offsets[0]]
    for joined in (
        first + second,
        first + second[second.index(b"\xff\xfb" if second_rate == 44_100 else b"\xff\xf3") :],
    ):
        found = walk.walk_stream(io.BytesIO(joined), len(joined))
        assert found.breaks == 0
        assert found.frames == one.frame_count + two.frame_count


def test_walks_side_by_side_keep_their_own_counts() -> None:
    inputs = [
        _VALID * 22_000,
        _dense_frame(2, 24) * 31_000,
        _VALID * 12_000 + bytes(10_000) + _VALID * 17_000,
    ]
    with ThreadPoolExecutor(max_workers=2) as workers:
        clean, cut, partial = workers.map(walk.stream_continuity, inputs)
    assert clean is not None and cut is not None and partial is not None
    assert (clean.frames, clean.breaks, clean.state) == (22_000, 0, "checked")
    assert (cut.frames, cut.breaks, cut.state) == (31_000, 30_997, "checked")
    assert (partial.frames, partial.breaks, partial.state) == (29_000, 0, "partial")


@pytest.mark.parametrize("header", [b"\xff\xfb\x00\x00", b"\xff\xfb\xfc\x00"])
def test_reserved_headers_are_not_followed(header: bytes) -> None:
    source = _Observed(header * 85_000)
    found = walk.walk_stream(source, len(header) * 85_000)
    assert (found.state, found.frames) == ("unwalkable", 0)
    assert max(end - start for start, end in source.ranges) <= walk.CHUNK_BYTES


def test_the_longest_frame_makes_progress() -> None:
    # MPEG-2.5 Layer III, 160 kb/s, 8 kHz, padded: 1,441 bytes.
    frame = b"\xff\xe3\xea\x00" + bytes(1_437)
    source = _Observed(frame * 500)
    found = walk.walk_stream(source, len(frame) * 500)
    assert (found.frames, found.breaks, found.state) == (500, 0, "checked")
    assert max(end for _start, end in source.ranges) <= len(frame) * 500


@pytest.mark.parametrize(
    ("values", "excused"),
    [
        ({"stream_state": "checked"}, True),
        # A stray tag inside, without any frame header in it: no frame was left out.
        ({"stream_state": "partial"}, True),
        ({"stream_state": "partial", "stream_unwalked_headers": 1}, False),
        ({"stream_state": "partial", "stream_invalid_frames": 1}, False),
        ({"stream_state": "partial", "stream_unwalked_headers": None}, False),
        ({"stream_state": "too_large"}, False),
        ({"stream_state": None}, False),
    ],
)
def test_empty_checksums_excuse_only_a_stream_with_no_frame_left_out(
    values: dict[str, object], excused: bool
) -> None:
    base: dict[str, object] = {
        "status": "decoded",
        "codec": "mp3",
        "decoded_seconds": 120.0,
        "header_seconds": 120.0,
        "decode_errors": 4_600,
        "error_kinds": {"crc_mismatch": 4_600},
        "crc_frames": 4_600,
        "crc_placeholders": 4_600,
        "stream_unwalked_headers": 0,
    }
    measurement = DecodeMeasurement(**{**base, **values})  # type: ignore[arg-type]
    assert measurement.empty_checksums is excused
    assert verdict(measurement).verdict == ("verified" if excused else "damaged")

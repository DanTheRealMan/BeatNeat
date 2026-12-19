"""A header repair must not hide lost, overlapping or damaged MPEG data."""

from itertools import pairwise

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.mpeg_frame_damage import check_lengths
from beatneat.audio.synthetic_media import mpeg_frames

_FRAME = mpeg_frames(layer=3, frames=1)


@pytest.mark.parametrize(
    ("offset", "value", "kind"),
    [
        (0, b"\x11", "damaged_bytes"),
        (1, b"\xfd", "damaged_bytes"),
        (3, b"\xc4", "channel_change"),
        (4, b"\xff\x80", "overlap"),
        (6, bytes.fromhex("0fff00"), "side_info"),
        (8, bytes.fromhex("ff80"), "side_info"),
    ],
)
def test_a_damaged_frame_reports_its_position_and_duration_and_stays_untouched(
    offset: int, value: bytes, kind: str
) -> None:
    damaged = bytearray(_FRAME * 24)
    start = 9 * len(_FRAME) + offset
    damaged[start : start + len(value)] = value
    source = bytes(damaged)
    layout = mhr.read_layout(source)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    assert diagnosis.refusal == "damaged_audio_frames"
    hit = layout.document()["damage"][0]
    assert hit["frame"] == 10 and hit["kind"] == kind
    assert hit["offset"] == 9 * len(_FRAME) and hit["bytes"] == len(_FRAME)
    assert hit["start_seconds"] == pytest.approx(9 * 1_152 / 44_100, abs=1e-5)
    assert hit["duration_seconds"] == pytest.approx(1_152 / 44_100, abs=0.0001)
    assert "0:00.235" in hit["message"] and "26." in hit["message"]
    with pytest.raises(mhr.HeaderRepairError, match="complete copy"):
        mhr.rebuild(source, layout)


def test_never_remove_a_prefix_that_the_rest_of_the_stream_borrows_from() -> None:
    body = bytearray(_FRAME * 20)
    body[5] = 0x80  # main_data_begin = 1, before this stream
    source = _FRAME[:96] + body
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "damaged_audio_frames"
    assert any(hit["kind"] == "reservoir" for hit in layout.document()["damage"])


@pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
def test_header_only_repair_keeps_a_partly_overwritten_frame_and_its_neighbors() -> None:
    audio = fx.vbr_frames(8)
    layout = mhr.read_layout(audio)
    assert layout is not None
    at = layout.frame_offsets[56]
    damaged = audio[:at] + (bytes(range(1, 250)) * 2)[:300] + audio[at + 300 :]
    source = fx.tag_bytes() + damaged + fx.id3v1()
    for automatic in (True, False):
        stream = mhr.read_layout(source, retain_zero_gaps=automatic)
        assert stream is not None and stream.manual_repair is None
        assert mhr.diagnose(stream, mhr.reader_view(source)).repairable
        rebuilt = mhr.rebuild(source, stream)
        assert rebuilt.data.endswith(damaged + fx.id3v1())
        assert mhr.verify_rebuild(source, stream, rebuilt)["verified"]


def test_new_header_cannot_hide_a_second_stream_or_drop_a_gapless_frame() -> None:
    frames = _FRAME * 20
    second = fx.xing_frame(frames, frame_count=None, byte_count=None)
    for source in (frames + second + frames, _FRAME[:60] + second + frames):
        layout = mhr.read_layout(source)
        assert layout is not None
        assert mhr.diagnose(layout, mhr.reader_view(source)).refusal is not None
        with pytest.raises(mhr.HeaderRepairError):
            mhr.rebuild(source, layout)


def test_damage_report_is_bounded_without_treating_omissions_as_proof() -> None:
    damaged = bytearray(_FRAME)
    damaged[8:10] = b"\xff\x80"
    source = _FRAME * 5 + bytes(damaged) * 4096 + _FRAME * 5
    layout = mhr.read_layout(source)
    assert layout is not None
    assert layout.document()["damage_count"] == 4096
    assert len(layout.document()["damage"]) == 20
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "damaged_audio_frames"


def test_a_short_run_before_a_gap_is_not_junk_to_throw_away() -> None:
    source = _FRAME * 2 + b"broken" + _FRAME * 24
    layout = mhr.read_layout(source)
    assert layout is not None
    assert layout.frame_count == 26 and not layout.leading_junk
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "damaged_audio_frames"


@pytest.mark.parametrize(
    "middle", [bytes(417), b"\x11" + _FRAME[1:], b"junk"], ids=["zeros", "sync", "junk"]
)
@pytest.mark.parametrize("trailer", [b"", b"TAG" + bytes(125)], ids=["plain", "trailer"])
def test_one_intact_frame_after_damage_has_a_location_but_is_not_a_confirmed_run(
    middle: bytes, trailer: bytes
) -> None:
    source = _FRAME * 23 + middle + _FRAME + trailer
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "damaged_audio_frames"
    (hit,) = layout.document()["damage"]
    assert hit["frame"] == 24 and hit["bytes"] == len(middle)
    assert hit["offset"] == 23 * len(_FRAME)
    assert hit["estimated"] and "0:00.601" in hit["message"]


def _header_cases() -> dict[str, bytes]:
    """One VBR stream whose header needs a repair, damaged further on in each usual way."""

    frames = fx.vbr_frames(8)
    layout = mhr.read_layout(frames)
    assert layout is not None
    offsets = (*layout.frame_offsets, layout.frames_end)
    each = [frames[a:b] for a, b in pairwise(offsets)]

    # Five lost frames leave a trace only where the next one needed their spare bits, which is
    # another place in each encoder's stream. Take the first such place from the middle on.
    def leaves_a_trace(at: int) -> bool:
        cut = mhr.read_layout(b"".join(each[:at] + each[at + 5 :]), retain_zero_gaps=True)
        return cut is not None and bool(cut.damage)

    middle = next(at for at in range(len(each) // 2, len(each) - 5) if leaves_a_trace(at))
    uncounted = fx.xing_frame(frames, frame_count=0, byte_count=None)
    before, after = b"".join(each[:middle]), b"".join(each[middle:])
    return {
        "five frames lost": before + b"".join(each[middle + 5 :]),
        "five frames lost, uncounted header": uncounted + before + b"".join(each[middle + 5 :]),
        "junk behind the header": uncounted + b"\x55" * 100 + frames,
        "zeros behind the header": uncounted + bytes(100) + frames,
        "a cut-short frame behind the header": uncounted + each[40][120:] + b"".join(each[41:]),
        "junk in the middle": before + b"\x55" * 40 + after,
        "two frames, then junk": b"".join(each[:2]) + b"\x55" * 40 + b"".join(each[2:]),
    }


@pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
def test_damage_further_on_never_stops_an_automatic_header_repair() -> None:
    """Review of T1119c: of 102 files that 0.9.0 repaired with the same sound, 48 were refused."""

    for name, audio in _header_cases().items():
        source = fx.tag_bytes() + audio + fx.id3v1()
        stream = mhr.read_layout(source, retain_zero_gaps=True)
        assert stream is not None and stream.damage, name
        assert mhr.diagnose(stream, mhr.reader_view(source)).repairable, name
        rebuilt = mhr.rebuild(source, stream)
        assert mhr.verify_rebuild(source, stream, rebuilt)["verified"], name
        assert rebuilt.data.endswith(source[rebuilt.source_audio_from :]), name
        again = mhr.read_layout(rebuilt.data, retain_zero_gaps=True)
        assert again is not None and again.frame_count == stream.frame_count, name


def test_an_automatic_repair_leaves_a_damaged_file_with_a_right_header_alone() -> None:
    """Nothing to write is no refusal there: Full Auto and Apply go on with the tags."""

    damaged = bytearray(_FRAME * 24)
    damaged[9 * len(_FRAME) + 4 : 9 * len(_FRAME) + 6] = b"\xff\x80"
    source = bytes(damaged)
    asked = mhr.read_layout(source)
    automatic = mhr.read_layout(source, retain_zero_gaps=True)
    assert asked is not None and automatic is not None
    assert mhr.diagnose(asked, mhr.reader_view(source)).refusal == "damaged_audio_frames"
    unasked = mhr.diagnose(automatic, mhr.reader_view(source))
    assert unasked.refusal is None and not unasked.problems


@pytest.mark.parametrize("filler", [bytes(1), b"\x11"], ids=["zeros", "junk"])
@pytest.mark.parametrize("place", ["end", "middle"])
def test_a_header_whose_lost_frames_left_their_place_is_never_rewritten(
    filler: bytes, place: str
) -> None:
    """An unfinished download or lost disk blocks: the count is the only hint at lost audio."""

    frames = _FRAME * 200
    full = fx.xing_frame(frames, frame_count=None, byte_count=None) + frames
    hole = 60 * len(_FRAME) + 100
    at = len(full) - hole if place == "end" else 40 * len(_FRAME) + 37
    source = full[:at] + filler * hole + full[at + hole :]
    assert len(source) == len(full)
    for automatic in (True, False):
        layout = mhr.read_layout(source, retain_zero_gaps=automatic)
        assert layout is not None and layout.vbr is not None
        assert (layout.vbr.frames or 0) > layout.frame_count + 50
        refusal = mhr.diagnose(layout, mhr.reader_view(source)).refusal
        assert refusal in {"header_claims_longer_stream", "audio_missing"}, (automatic, refusal)


def test_a_wrong_count_without_lost_bytes_is_still_only_a_wrong_header() -> None:
    frames = _FRAME * 200
    source = fx.xing_frame(frames, frame_count=205, byte_count=None) + frames
    layout = mhr.read_layout(source, retain_zero_gaps=True)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).repairable


@pytest.mark.parametrize("tail", [bytes(300), b"LYRICSBEGIN" + b"x" * 200], ids=["zeros", "text"])
def test_bytes_behind_the_audio_do_not_make_a_known_length_unknown(tail: bytes) -> None:
    """A header that counts neither the gap nor what follows the audio still proves the gap."""

    frames = _FRAME * 60
    header = fx.xing_frame(frames, frame_count=None, byte_count=None)
    split = 30 * len(_FRAME)
    source = header + frames[:split] + bytes(3_000) + frames[split:] + tail
    layout = mhr.read_layout(source, retain_zero_gaps=True)
    assert layout is not None and layout.gap_bytes == 3_000 and layout.trailing_bytes
    assert check_lengths(layout).evidence == "matches"
    unsure = fx.xing_frame(frames, frame_count=None, byte_count=len(header + frames) + 3_000)
    layout = mhr.read_layout(unsure + source[len(header) :], retain_zero_gaps=True)
    assert layout is not None
    assert check_lengths(layout).evidence == "unknown"


def test_lame_padding_in_a_silent_first_frame_is_no_leftover_header() -> None:
    """LAME writes its name into the unused bytes of a silent frame; a header frame that was
    never filled in has empty side information."""

    unfilled = bytearray(_FRAME)
    unfilled[36:40] = b"LAME"
    silent = bytearray(unfilled)
    silent[20] = 0x40
    for first, leftover in ((bytes(unfilled), True), (bytes(silent), False)):
        layout = mhr.read_layout(first + _FRAME * 20)
        assert layout is not None and layout.lame_leftover is leftover

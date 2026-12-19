"""The MP3 duration header rebuild (0.8.x, part D1), on generated files: each kind of wrong header
the library's refused files showed is diagnosed and rebuilt, every audio frame stays byte for byte,
the decoded PCM is identical, readers take the frames' length, and the tags are kept."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio import tag_preservation
from beatneat.audio.mpeg_duration import parse_frame_header
from beatneat.audio.synthetic_media import mpeg_frames

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")


def _rebuilt(path: Path) -> tuple[mhr.MpegStreamLayout, mhr.Diagnosis, mhr.Rebuild, Path]:
    data = path.read_bytes()
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    rebuilt = mhr.rebuild(data, layout)
    check = mhr.verify_rebuild(data, layout, rebuilt)
    assert check["verified"], check
    target = path.with_name("repaired-" + path.name)
    target.write_bytes(rebuilt.data)
    return layout, diagnosis, rebuilt, target


def _same_tags(before: Path, after: Path, *fields: str) -> None:
    tag_preservation.require_preserved(
        tag_preservation.capture(before),
        tag_preservation.capture(after, ".mp3"),
        tag_preservation.WriteScope(frozenset(fields), "test"),
        label="repaired",
    )


@needs_lame
def test_a_vbr_stream_without_a_header_gets_one(tmp_path: Path) -> None:
    source = fx.no_header_mp3(tmp_path / "The Guess Who - Bus Rider.mp3")
    layout, diagnosis, rebuilt, target = _rebuilt(source)

    assert layout.vbr is None and layout.variable_bitrate
    assert "vbr_header_missing" in diagnosis.problems
    assert diagnosis.reader is not None and diagnosis.reader.seconds is not None
    assert rebuilt.header_kind == "Xing" and rebuilt.header_action == "inserted"
    assert rebuilt.header_frames == layout.frame_count
    after = mhr.reader_view(target.read_bytes())
    assert after.seconds is not None and abs(after.seconds - layout.seconds) < 0.05
    before_pcm, before_errors = fx.decode(source)
    after_pcm, after_errors = fx.decode(target)
    assert before_pcm == after_pcm and after_errors <= before_errors
    _same_tags(source, target)
    again = mhr.read_layout(target.read_bytes())
    assert again is not None
    assert mhr.diagnose(again, mhr.reader_view(target.read_bytes())).problems == ()


@needs_lame
def test_lames_unfilled_frame_is_kept_and_a_header_goes_in_front(tmp_path: Path) -> None:
    source = fx.leftover_mp3(tmp_path / "The Kinks - Lola (live).mp3")
    layout, diagnosis, rebuilt, target = _rebuilt(source)

    assert layout.lame_leftover
    assert 32 in layout.bitrates  # the reservation frame is audio to decoders
    assert diagnosis.reader is not None and diagnosis.reader.seconds is not None
    assert diagnosis.reader.seconds > layout.seconds * 2  # read at 32 kb/s
    assert "header_misread" in diagnosis.problems
    assert rebuilt.header_action == "inserted"
    assert fx.decode(source)[0] == fx.decode(target)[0]
    _same_tags(source, target)


@needs_lame
@pytest.mark.parametrize(
    ("make", "problem"),
    [(fx.zero_frames_mp3, "vbr_header_incomplete"), (fx.zero_bytes_mp3, "vbr_header_incomplete")],
)
def test_a_xing_header_without_a_count_is_replaced(tmp_path: Path, make, problem) -> None:  # type: ignore[no-untyped-def]
    source = make(tmp_path / "Dave Matthews Band - Satellite.mp3")
    layout, diagnosis, rebuilt, target = _rebuilt(source)

    assert layout.vbr is not None and layout.vbr.skipped_by_decoders
    assert problem in diagnosis.problems
    assert rebuilt.header_action == "replaced"
    reader = mhr.reader_view(target.read_bytes())
    assert reader.seconds is not None and reader.bitrate
    assert fx.decode(source)[0] == fx.decode(target)[0]
    _same_tags(source, target)


@needs_lame
def test_bytes_before_the_first_frame_are_left_out(tmp_path: Path) -> None:
    source = fx.junk_mp3(tmp_path / "05-Dan Fogelberg-Hard to Say.mp3")
    layout, _diagnosis, rebuilt, target = _rebuilt(source)

    assert layout.leading_junk == 127 * 12
    assert rebuilt.dropped_leading_bytes == 127 * 12
    assert fx.decode(source)[0] == fx.decode(target)[0]
    _same_tags(source, target)


@needs_lame
def test_a_long_tlen_alone_is_a_warning_not_a_repeated_tag_rewrite(tmp_path: Path) -> None:
    source = fx.tlen_mp3(tmp_path / "tlen.mp3")
    data = source.read_bytes()
    layout = mhr.read_layout(data)
    assert layout is not None and layout.tlen is not None
    assert layout.tlen.milliseconds == 999_999
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data), decoded_seconds=layout.seconds)
    assert not diagnosis.problems
    assert "May be missing audio" in " ".join(diagnosis.messages())
    rebuilt = mhr.rebuild(data, layout, decoded_seconds=layout.seconds)
    target = tmp_path / "repaired.mp3"
    target.write_bytes(rebuilt.data)

    assert rebuilt.tlen_before_ms == 999_999
    assert rebuilt.tlen_after_ms == 999_999
    after = mhr.read_layout(target.read_bytes())
    assert after is not None and after.tlen is not None
    assert after.tlen.milliseconds == 999_999
    _same_tags(source, target)
    assert fx.decode(source)[0] == fx.decode(target)[0]


@needs_lame
def test_a_longer_tlen_grows_a_tag_without_padding(tmp_path: Path) -> None:
    frames = fx.vbr_frames()
    tag = fx.tag_bytes(tlen="5", padding=0)
    source = fx.write(tmp_path / "tight.mp3", tag + frames)
    data = source.read_bytes()
    layout = mhr.read_layout(data)
    assert layout is not None and layout.tlen is not None and layout.tlen.patchable
    assert layout.tlen.frames_end == layout.audio_start  # no padding at all
    rebuilt = mhr.rebuild(data, layout, decoded_seconds=layout.seconds)
    target = tmp_path / "repaired.mp3"
    target.write_bytes(rebuilt.data)

    after = mhr.read_layout(rebuilt.data)
    assert after is not None and after.tlen is not None
    assert after.tlen.milliseconds == round(layout.seconds * 1000)
    assert after.audio_start > layout.audio_start  # the tag grew
    _same_tags(source, target, "key:ID3:TLEN")
    assert fx.decode(source)[0] == fx.decode(target)[0]


@needs_lame
def test_a_header_that_claims_a_longer_stream_is_refused(tmp_path: Path) -> None:
    source = fx.cut_short_mp3(tmp_path / "cut.mp3")
    data = source.read_bytes()
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))

    assert diagnosis.refusal == "header_claims_longer_stream"
    assert not diagnosis.repairable
    with pytest.raises(mhr.HeaderRepairError) as raised:
        mhr.rebuild(data, layout)
    assert raised.value.code == "header_claims_longer_stream"


@needs_lame
def test_a_correct_header_needs_nothing(tmp_path: Path) -> None:
    source = fx.no_header_mp3(tmp_path / "in.mp3")
    *_rest, target = _rebuilt(source)
    data = target.read_bytes()
    layout = mhr.read_layout(data)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(data)).problems == ()


def test_a_constant_bit_rate_stream_without_a_header_needs_nothing() -> None:
    data = mpeg_frames(layer=3, frames=200, kbps=128)
    layout = mhr.read_layout(data)
    assert layout is not None
    assert not layout.variable_bitrate and layout.frame_count == 200
    assert mhr.diagnose(layout, mhr.reader_view(data)).problems == ()


@pytest.mark.parametrize(
    ("prefix", "expected", "refusal"),
    [
        (b"stray bytes", True, None),
        (b"\x00" * 12, False, None),
        (b"ID3extra", True, "tag_block_before_audio"),
    ],
)
def test_leading_bytes_after_a_tag_are_diagnosed_safely(
    prefix: bytes, expected: bool, refusal: str | None
) -> None:
    data = fx.tag_bytes() + prefix + mpeg_frames(layer=3, frames=200, kbps=128)
    layout = mhr.read_layout(data)
    assert layout is not None
    reader = mhr.ReaderView(layout.seconds, 128_000, layout.sample_rate)

    diagnosis = mhr.diagnose(layout, reader)

    assert ("leading_junk" in diagnosis.problems) is expected
    assert diagnosis.refusal == refusal
    assert diagnosis.repairable is (expected and refusal is None)


@pytest.mark.parametrize(("includes_header", "difference"), [(True, 0), (False, 0), (True, -1000)])
def test_xing_byte_count_matches_complete_stream(includes_header: bool, difference: int) -> None:
    frames = mpeg_frames(layer=3, frames=200, kbps=128)
    xing = fx.xing_frame(frames, frame_count=None, byte_count=None)
    counted_bytes = len(frames) + (len(xing) if includes_header else 0)
    xing = fx.xing_frame(frames, frame_count=None, byte_count=counted_bytes + difference)
    layout = mhr.read_layout(xing + frames)
    assert layout is not None
    reader = mhr.ReaderView(layout.seconds, 128_000, layout.sample_rate)

    diagnosis = mhr.diagnose(layout, reader)

    assert diagnosis.problems == (("vbr_header_bytes_wrong",) if difference else ())
    assert diagnosis.repairable is bool(difference)


def test_the_new_header_reads_back_with_its_frames_and_seek_table() -> None:
    data = mpeg_frames(layer=3, frames=300, kbps=128)
    layout = mhr.read_layout(data)
    assert layout is not None
    rebuilt = mhr.rebuild(data, layout)
    assert rebuilt.header_kind == "Info"
    after = mhr.read_layout(rebuilt.data)
    assert after is not None and after.vbr is not None
    assert after.vbr.frames == 300 and after.vbr.kind == "Info"
    assert after.vbr.byte_count == len(rebuilt.data)
    table = mhr.seek_table([417 * index for index in range(300)], 417 * 300)
    assert len(table) == 100 and list(table) == sorted(table) and table[0] == 0


def test_the_lame_tag_crc_follows_a_patch_when_it_was_valid() -> None:
    data = mpeg_frames(layer=3, frames=10, kbps=128)
    frame = bytearray(417)  # MPEG-1 Layer III, 128 kb/s: room for Xing and a LAME tag
    frame[0:4] = data[0:4]
    frame[36:40] = b"Xing"
    frame[40:44] = (0x0F).to_bytes(4, "big")  # frames, bytes, seek table, quality
    lame = 36 + 8 + 4 + 4 + 100 + 4
    frame[lame : lame + 9] = b"LAME3.100"
    frame[lame + 34 : lame + 36] = mhr._crc16_arc(bytes(frame[: lame + 34])).to_bytes(2, "big")
    header = parse_frame_header(bytes(frame), 0)
    assert header is not None
    patched = mhr.patch_vbr_frame(bytes(frame), header, frames=10, total_bytes=999, toc=bytes(100))

    assert len(patched) == 417
    assert int.from_bytes(patched[44:48], "big") == 10
    assert int.from_bytes(patched[48:52], "big") == 999
    assert patched[lame : lame + 9] == b"LAME3.100"
    stored = int.from_bytes(patched[lame + 34 : lame + 36], "big")
    assert stored == mhr._crc16_arc(patched[: lame + 34])

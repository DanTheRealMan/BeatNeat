"""0.8.1: an MPEG Layer III stream inside a RIFF/WAVE container
under an .mp3 name ("Scorpians - Rock You Like A Hurricane.mp3", an ID3v2 tag inserted before the
RIFF header; ffmpeg refuses it) is detected, and remuxed losslessly into a plain MP3: the frames
and the tags copied byte for byte, the frame count, duration and a clean decode verified.
Generated samples only (ffmpeg's libmp3lame, or hand-made Layer III frames)."""

from __future__ import annotations

import io
import struct
import subprocess
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from mutagen.mp3 import MP3
from tests.unit.audio import riff_fixtures as rf

from beatneat.audio import riff_mp3
from beatneat.audio.mp2_conversion import MpegStreamFacts

needs_lame = pytest.mark.skipif(not rf.has_lame(), reason="ffmpeg with libmp3lame is not installed")
FRAME = rf.SYNTHETIC_FRAME_BYTES


def _layout(path: Path) -> riff_mp3.RiffMpegLayout:
    layout = riff_mp3.inspect_riff_mp3(path)
    assert layout is not None
    return layout


def test_a_plain_riff_wrapped_mp3_is_detected(tmp_path: Path) -> None:
    frames = rf.synthetic_frames(120)
    song = rf.write_riff_mp3(tmp_path / "song.mp3", frames)
    data = song.read_bytes()
    layout = _layout(song)

    assert layout.leading_id3v2 is None and layout.riff_offset == 0
    assert layout.format_tag == 0x0055 and layout.method == "data_chunk"
    assert layout.riff_chunks == ("fmt ", "fact", "data")
    assert layout.wave_format["sample_rate"] == 44_100 and layout.wave_format["channels"] == 2
    assert layout.data_chunk is not None
    assert layout.frames.offset == layout.data_chunk.offset
    assert data[layout.frames.offset : layout.frames.end] == frames
    assert layout.frame_count == 120 and layout.frames.size == 120 * FRAME
    assert (layout.first_frame.version, layout.first_frame.layer) == ("1", 3)
    assert layout.samples_per_frame == 1152
    assert layout.duration_seconds == pytest.approx(120 * 1152 / 44_100)
    assert layout.leading_junk_bytes == layout.trailing_bytes == layout.gap_bytes == 0
    assert not layout.trailing_id3v1 and layout.carried_id3v2 is None
    document = layout.document()
    assert document["riff"]["format_tag"] == "0x0055"
    assert document["riff"]["format"] == "MPEG Layer III"
    assert document["frames"]["count"] == 120
    assert riff_mp3.is_riff_wrapped_mp3(song)


def test_the_production_variant_id3_before_riff(tmp_path: Path) -> None:
    """Mutagen inserts the tag before the RIFF header, as an MP3 tagger did in production."""

    frames = rf.synthetic_frames(80)
    song = rf.write_riff_mp3(
        tmp_path / "Scorpians - Rock You Like A Hurricane.mp3", frames, leading_tag=True, id3v1=True
    )
    data = song.read_bytes()
    layout = _layout(song)

    assert data.startswith(b"ID3")
    assert layout.leading_id3v2 is not None and layout.leading_id3v2.offset == 0
    assert data[layout.riff_offset : layout.riff_offset + 4] == b"RIFF"
    assert layout.riff_offset >= layout.leading_id3v2.size
    assert layout.carried_id3v2_source == "before_riff"
    assert layout.trailing_id3v1 and data[-128:-125] == b"TAG"
    assert layout.riff_end == len(data) - 128  # the ID3v1 tag follows the RIFF
    assert layout.frame_count == 80
    assert data[layout.frames.offset : layout.frames.end] == frames


def test_an_id3_chunk_inside_the_riff_and_odd_chunks(tmp_path: Path) -> None:
    tag = rf.tag_bytes()
    padded = rf.write_riff_mp3(
        tmp_path / "padded.mp3",
        rf.synthetic_frames(30),
        id3_chunk=tag + b"\x00",  # an odd chunk
        odd_chunk=True,
        info={b"INAM": b"Rock You Like A Hurricane", b"IART": b"Scorpions"},
    )
    unpadded = rf.write_riff_mp3(
        tmp_path / "unpadded.mp3", rf.synthetic_frames(30), odd_chunk=True, pad_odd_chunk=False
    )
    layout = _layout(padded)
    other = _layout(unpadded)

    assert layout.riff_chunks == ("fmt ", "fact", "JUNK", "LIST", "data", "id3 ")
    assert layout.riff_info == {"INAM": "Rock You Like A Hurricane", "IART": "Scorpions"}
    assert layout.riff_id3_chunk is not None and layout.riff_id3_chunk.size == len(tag)
    assert padded.read_bytes()[layout.riff_id3_chunk.offset : layout.riff_id3_chunk.end] == tag
    assert layout.carried_id3v2_source == "riff_id3_chunk"
    assert layout.frame_count == 30 and layout.method == "data_chunk"
    assert layout.chunk_walk_complete
    assert other.riff_chunks == ("fmt ", "fact", "JUNK", "data") and other.frame_count == 30


def test_a_riff_size_larger_than_the_file(tmp_path: Path) -> None:
    frames = rf.synthetic_frames(50)
    song = rf.write_riff_mp3(
        tmp_path / "long.mp3", frames, riff_size_delta=100_000, data_size_delta=100_000
    )
    layout = _layout(song)

    assert layout.data_chunk_clamped
    assert layout.document()["riff"]["declared_end_past_file"] is True
    assert layout.riff_end == layout.size_bytes
    assert layout.frame_count == 50 and layout.trailing_bytes == 0


def test_a_data_chunk_too_small_uses_the_frame_scan(tmp_path: Path) -> None:
    frames = rf.synthetic_frames(50)
    song = rf.write_riff_mp3(tmp_path / "short.mp3", frames, data_size_delta=-1_000)
    layout = _layout(song)

    assert layout.method == "frame_scan"
    assert layout.frame_count == 50
    assert song.read_bytes()[layout.frames.offset : layout.frames.end] == frames


def test_garbage_before_the_first_frame_sync_in_the_data_chunk(tmp_path: Path) -> None:
    junk = b"\x00junk\xff\xfb\x00" * 12  # a stray sync pattern among the junk
    frames = rf.synthetic_frames(40)
    song = rf.write_riff_mp3(tmp_path / "junk.mp3", frames, junk=junk)
    layout = _layout(song)

    assert layout.data_chunk is not None
    assert layout.leading_junk_bytes == len(junk)
    assert layout.frames.offset == layout.data_chunk.offset + len(junk)
    assert layout.frame_count == 40


def test_an_interrupted_stream_is_a_gap_and_refuses_the_remux(tmp_path: Path) -> None:
    frames = rf.synthetic_frames(60)
    broken = frames[: 30 * FRAME] + bytes(1_000) + frames[30 * FRAME :]
    song = rf.write_riff_mp3(tmp_path / "gap.mp3", broken)
    layout = _layout(song)

    assert layout.gaps == 1 and layout.gap_bytes == 1_000 and layout.frame_count == 60
    with pytest.raises(riff_mp3.RemuxError) as raised:
        riff_mp3.remux_to_mp3(song, tmp_path / "staged.mp3", layout)
    assert raised.value.code == "frames_interrupted"
    assert not (tmp_path / "staged.mp3").exists()


def test_a_plain_mp3_and_a_pcm_wav_are_not_detected(tmp_path: Path) -> None:
    plain = tmp_path / "plain.mp3"
    plain.write_bytes(rf.synthetic_frames(40))
    tagged = tmp_path / "tagged.mp3"
    tagged.write_bytes(rf.synthetic_frames(40))
    rf.tags().save(tagged, v2_version=3)
    wav = tmp_path / "A Whiter Shade of Pale.mp3"
    wav.write_bytes(rf.pcm_wav())
    tagged_wav = tmp_path / "tagged wav.mp3"
    tagged_wav.write_bytes(rf.pcm_wav())
    rf.tags().save(tagged_wav, v2_version=3)
    no_frames = tmp_path / "no frames.mp3"
    no_frames.write_bytes(rf.riff_wave(bytes(8_000)))
    renamed = tmp_path / "song.wav"
    renamed.write_bytes(rf.riff_wave(rf.synthetic_frames(10)))

    for path in (plain, tagged, wav, tagged_wav, no_frames):
        assert riff_mp3.inspect_riff_mp3(path) is None, path.name
    assert riff_mp3.inspect_riff_mp3(tmp_path / "missing.mp3") is None
    # An MPEG WAVE under a .wav name has a layout but is no RIFF-wrapped MP3.
    assert riff_mp3.inspect_riff_mp3(renamed) is not None
    assert not riff_mp3.is_riff_wrapped_mp3(renamed)


def test_the_remux_copies_frames_and_tags_byte_for_byte(tmp_path: Path) -> None:
    frames = rf.synthetic_frames(90)
    song = rf.write_riff_mp3(tmp_path / "song.mp3", frames, leading_tag=True, id3v1=True)
    source = song.read_bytes()
    layout = _layout(song)
    assert layout.leading_id3v2 is not None
    staged = tmp_path / ".song.stage.mp3"

    result = riff_mp3.remux_to_mp3(song, staged, layout)
    output = staged.read_bytes()
    tag = source[: layout.leading_id3v2.size]

    assert song.read_bytes() == source  # the source is untouched
    assert output == tag + frames + source[-128:]
    assert result.frames_copied == 90 and result.frame_bytes == len(frames)
    assert result.size_bytes == len(output) and result.left_out_bytes == len(source) - len(output)
    assert result.id3v2_source == "before_riff" and result.id3v1_sha256 is not None
    tags = ID3(staged)
    assert str(tags["TIT2"].text[0]) == rf.TITLE
    assert tags.getall("APIC")[0].data == rf.cover()
    assert result.document()["id3v2"]["covers"] == 1
    # Mutagen reads the plain MP3's stream as the same frames.
    assert MP3(staged).info.length == pytest.approx(layout.duration_seconds, abs=0.03)

    # Without ffmpeg every check but the decode passes, and the result is not verified.
    report = riff_mp3.verify_remux(None, layout, result)
    assert report["ffmpeg"] == "unavailable" and report["verified"] is False
    assert report["checks"]["decodes_cleanly"] is False
    assert "FFmpeg is unavailable" in report["decode_errors"]
    others = {name: ok for name, ok in report["checks"].items() if "decode" not in name}
    assert all(others.values()), others

    with pytest.raises(riff_mp3.RemuxError) as raised:
        riff_mp3.remux_to_mp3(song, staged, layout)
    assert raised.value.code == "staging_occupied"
    assert staged.read_bytes() == output  # an occupied staging path is never touched


def test_the_id3_chunk_tag_moves_to_the_front(tmp_path: Path) -> None:
    tag = rf.tag_bytes()
    frames = rf.synthetic_frames(25)
    song = rf.write_riff_mp3(tmp_path / "chunk.mp3", frames, id3_chunk=tag)
    layout = _layout(song)

    result = riff_mp3.remux_to_mp3(song, tmp_path / "staged.mp3", layout)
    report = riff_mp3.verify_remux(None, layout, result)

    assert (tmp_path / "staged.mp3").read_bytes() == tag + frames
    assert result.id3v2_source == "riff_id3_chunk"
    assert report["checks"]["tags_equal"] and report["checks"]["plain_mpeg"]


def test_a_tampered_staged_file_fails_its_checks(tmp_path: Path) -> None:
    song = rf.write_riff_mp3(tmp_path / "song.mp3", rf.synthetic_frames(40), leading_tag=True)
    layout = _layout(song)
    staged = tmp_path / "staged.mp3"
    result = riff_mp3.remux_to_mp3(song, staged, layout)
    data = bytearray(staged.read_bytes())
    data[-FRAME:] = b""  # a frame lost
    staged.write_bytes(bytes(data))

    report = riff_mp3.verify_remux(None, layout, result)

    assert report["checks"]["frame_count_equal"] is False
    assert report["checks"]["frames_identical"] is False
    assert report["checks"]["duration_equal"] is False
    assert report["frames"] == {"source": 40, "copied": 40, "staged": 39}


@needs_lame
def test_a_real_lame_stream_remuxes_decodes_and_keeps_its_length(tmp_path: Path) -> None:
    frames = rf.lame_frames(tmp_path / "make", seconds=3.3)
    song = rf.write_riff_mp3(
        tmp_path / "Scorpians - Rock You Like A Hurricane.mp3",
        frames,
        leading_tag=True,
        id3v1=True,
        riff_size_delta=4_096,
    )
    assert rf.FFMPEG is not None
    # Whether ffmpeg opens the original is not asserted: ffmpeg 8.1 refused the RIFF behind the
    # ID3 tag (the production symptom), while 4.4 and 9.1 decode it. The remux verifies on every
    # build.
    layout = _layout(song)
    staged = tmp_path / "staged.mp3"

    result = riff_mp3.remux_to_mp3(song, staged, layout)
    report = riff_mp3.verify_remux(rf.FFMPEG, layout, result)

    assert layout.gapless.info_frame and layout.gapless.delay is not None
    assert report["verified"] is True, report
    assert all(report["checks"].values())
    assert report["frames"]["staged"] == report["frames"]["copied"] == layout.frame_count
    assert report["decoded_seconds"] == pytest.approx(3.3, abs=0.03)
    assert report["difference_ms"] <= report["tolerance_ms"]
    assert staged.read_bytes()[len(staged.read_bytes()) - 128 - len(frames) : -128] == frames
    decoded = subprocess.run(
        [rf.FFMPEG, "-nostdin", "-v", "error", "-i", str(staged), "-f", "null", "-"],
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert decoded.returncode == 0 and not decoded.stderr.strip()


def test_the_gapless_reading_of_a_lame_info_frame() -> None:
    # MPEG-1 Layer III stereo: the Info tag sits 36 bytes in; flags 0x0F; the LAME encoder string
    # after frames, bytes, TOC and quality; delay 576 and padding 1234 packed in 3 bytes.
    frame = bytearray(417)
    frame[0:4] = b"\xff\xfb\x90\x64"
    frame[36:40] = b"Info"
    frame[40:44] = struct.pack(">I", 0x0F)
    frame[44:48] = struct.pack(">I", 99)
    lame = 36 + 8 + 4 + 4 + 100 + 4
    frame[lame : lame + 9] = b"LAME3.100"
    frame[lame + 21 : lame + 24] = bytes([576 >> 4, ((576 & 0x0F) << 4) | (1234 >> 8), 1234 & 0xFF])
    stream = io.BytesIO(bytes(frame) + rf.synthetic_frames(99))
    window_facts = MpegStreamFacts("1", 3, 44_100, "joint_stereo", 128, 0)

    info = riff_mp3._gapless(stream, window_facts, 417)

    assert (info.info_frame, info.tag, info.encoder) == (True, "Info", "LAME3.100")
    assert (info.delay, info.padding, info.header_frames) == (576, 1234, 99)

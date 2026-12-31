"""Planning, writing and proving a trimmed copy (audio/audio_trim): MP3, FLAC, WAV and AIFF keep
exactly the planned samples and every tag, lose what was measured over the old audio, and
everything that cannot be exact is refused with nothing written."""

from __future__ import annotations

import io
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mutagen.aiff import AIFF
from mutagen.apev2 import APEv2
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    CHAP,
    COMM,
    ID3,
    MLLT,
    POPM,
    PRIV,
    RVA2,
    SYLT,
    TALB,
    TIT2,
    TLEN,
    TPE1,
    TSIZ,
    TXXX,
    USLT,
)
from mutagen.wave import WAVE
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx

from beatneat.audio import (
    audio_trim,
    mp3_frame_gain,
    mpeg_header_repair,
    quality_analysis,
    tag_preservation,
)
from beatneat.audio.audio_trim import AudioTrimError, plan_trim, write_trimmed
from beatneat.audio.mpeg_stream_continuity import stream_continuity
from beatneat.audio.trim_tags import last_lyric_time
from beatneat.domain.audio_trim import TrimRequest

needs_lame = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is not installed")
needs_ffmpeg = pytest.mark.skipif(fx.FFMPEG is None, reason="ffmpeg is not installed")


def _request(
    path: Path, total: int, keep_from: int, keep_to: int, rate: int = 44_100
) -> TrimRequest:
    found = path.stat()
    return TrimRequest(
        path=str(path),
        size_bytes=found.st_size,
        modified_time_ns=found.st_mtime_ns,
        sample_rate=rate,
        total_samples=total,
        keep_from=keep_from,
        keep_to=keep_to,
        start_reason="silence" if keep_from else None,
        end_reason="next_song" if keep_to < total else None,
    )


def _trim(path: Path, request: TrimRequest) -> tuple[Path, dict[str, Any]]:
    assert fx.FFMPEG is not None
    original = path.read_bytes()
    staged = path.with_name("staged" + path.suffix)
    details = write_trimmed(path, staged, request, ffmpeg=fx.FFMPEG)
    assert path.read_bytes() == original
    return staged, details


def _refusal(path: Path, request: TrimRequest) -> str:
    staged = path.with_name("staged" + path.suffix)
    with pytest.raises(AudioTrimError) as caught:
        write_trimmed(path, staged, request, ffmpeg=str(fx.FFMPEG))
    assert not staged.exists()
    assert str(caught.value).rstrip().endswith((".", "?")), str(caught.value)
    return caught.value.code


def _frames(version: int) -> ID3:
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Bus Rider"]))
    tag.add(TPE1(encoding=3, text=["The Guess Who"]))
    tag.add(TALB(encoding=3, text=["Share the Land"]))
    tag.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=dh.cover()))
    tag.add(APIC(encoding=3, mime="image/png", type=4, desc="back", data=dh.cover()))
    tag.add(POPM(email="player@example.com", rating=196, count=12))
    tag.add(COMM(encoding=0, lang="eng", desc="", text=["a note of the owner"]))
    tag.add(USLT(encoding=3, lang="eng", desc="", text="plain words\nwithout times"))
    tag.add(TXXX(encoding=3, desc="Acoustid Id", text=["aaaaaaaa-0000-4c2b-9d2e-000000000000"]))
    tag.add(TXXX(encoding=3, desc="MP3GAIN_UNDO", text=["+003,+003,N"]))
    # Measured over the whole audio:
    tag.add(TXXX(encoding=0, desc="replaygain_track_gain", text=["-7.10 dB"]))
    tag.add(TXXX(encoding=0, desc="REPLAYGAIN_ALBUM_PEAK", text=["0.988"]))
    tag.add(TXXX(encoding=0, desc="Acoustid Fingerprint", text=["AQADtEmS"]))
    tag.add(COMM(encoding=0, lang="eng", desc="iTunNORM", text=[" 00000317 00000317"]))
    tag.add(COMM(encoding=0, lang="eng", desc="iTunSMPB", text=[" 00000000 00000210 00000A2C"]))
    tag.add(PRIV(owner="AverageLevel", data=b"\x01\x02\x03\x04"))
    tag.add(PRIV(owner="PeakValue", data=b"\x05\x06\x07\x08"))
    tag.add(PRIV(owner="WM/Provider", data="AMG".encode("utf-16-le")))
    tag.add(TLEN(encoding=0, text=["4000"]))
    if version == 3:
        tag.add(TSIZ(encoding=0, text=["64000"]))
    else:
        tag.add(RVA2(desc="track", channel=1, gain=-7.0, peak=0.9))
        tag.add(RVA2(desc="my own", channel=1, gain=-2.0, peak=0.5))
    return tag


def _tagged_mp3(path: Path, audio: bytes, *, version: int = 3, tail: bytes = b"") -> Path:
    stream = io.BytesIO()
    _frames(version).save(stream, v2_version=version)
    path.write_bytes(stream.getvalue() + audio + tail)
    return path


_LOST = {
    "replaygain_track_gain",
    "REPLAYGAIN_ALBUM_PEAK",
    "Acoustid Fingerprint",
    "iTunNORM",
    "iTunSMPB",
    "AverageLevel",
    "PeakValue",
}


@needs_lame
@pytest.mark.parametrize("version", [3, 4])
def test_an_mp3_keeps_its_tags_and_loses_what_described_the_old_audio(
    tmp_path: Path, version: int
) -> None:
    song = _tagged_mp3(tmp_path / "song.mp3", fx.mp3("-b:a", "128k"), version=version)
    song.write_bytes(song.read_bytes() + dh.id3v1())
    before, _ = fx.pcm(song)
    total = len(before) // 8
    request = _request(song, total, 30_000, total - 20_000)
    plan = plan_trim(song, request)
    changes = {change.name: change for change in plan.tag_changes}
    assert changes["Length"].action == "set" and changes["Length"].value == "2866 ms"
    assert set(changes) >= {
        "Loudness values (ReplayGain)",
        "AcoustID fingerprint",
        "iTunes Sound Check value",
        "iTunes gapless playback value",
        "Windows Media Player volume values",
    }
    staged, details = _trim(song, request)
    assert fx.pcm(staged) == (fx.samples(before, 2, 30_000, total - 20_000), "")
    assert details["samples_identical"] is True and details["tags_preserved"] is True
    kept = tag_preservation.capture(staged)
    keys = {item.key for item in kept.items}
    assert not {key for key in keys if any(name in key for name in _LOST)}
    assert keys >= {
        "ID3:TIT2",
        "ID3:POPM:player@example.com",
        "ID3:COMM::eng",
        "ID3:USLT::eng",
        "ID3:TXXX:Acoustid Id",
        "ID3:TXXX:MP3GAIN_UNDO",
    }
    tags = ID3(staged)
    assert tags["TLEN"].text == ["2866"]
    assert [picture.type for picture in tags.getall("APIC")] == [3, 4]
    assert [frame.owner for frame in tags.getall("PRIV")] == ["WM/Provider"]
    if version == 4:
        assert [frame.desc for frame in tags.getall("RVA2")] == ["my own"]
    assert staged.read_bytes()[-128:] == dh.id3v1()
    assert abs(plan.estimated_bytes - staged.stat().st_size) < 8_192


@needs_lame
def test_an_mp3_without_such_values_keeps_its_tag_bytes(tmp_path: Path) -> None:
    tag = dh.tag_bytes()
    song = tmp_path / "song.mp3"
    song.write_bytes(tag + fx.mp3("-q:a", "2") + dh.id3v1())
    total = len(fx.pcm(song)[0]) // 8
    request = _request(song, total, 0, 99_000)
    assert plan_trim(song, request).tag_changes == ()
    staged, _ = _trim(song, request)
    assert staged.read_bytes().startswith(tag) and staged.read_bytes().endswith(dh.id3v1())


@needs_lame
def test_values_in_an_ape_tag_after_the_music(tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(dh.tag_bytes() + fx.mp3("-b:a", "128k"))
    ape = APEv2()
    ape["MP3GAIN_MINMAX"] = "120,188"
    ape["MP3GAIN_UNDO"] = "+002,+002,N"
    ape["REPLAYGAIN_TRACK_GAIN"] = "-3.1 dB"
    ape["Mood"] = "bright"
    ape.save(song)
    song.write_bytes(song.read_bytes() + dh.id3v1())
    total = len(fx.pcm(song)[0]) // 8
    staged, _ = _trim(song, _request(song, total, 10_000, total))
    assert {str(key) for key in APEv2(staged)} == {"MP3GAIN_UNDO", "Mood"}
    assert staged.read_bytes()[-128:] == dh.id3v1()
    layout = mpeg_header_repair.read_layout(staged.read_bytes())
    assert layout is not None and layout.complete_stream


@needs_lame
def test_the_loudness_in_the_mp3_header_goes_too(tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(fx.with_lame_tag(fx.mp3("-q:a", "2")))
    total = len(fx.pcm(song)[0]) // 8
    request = _request(song, total, 5_000, total)
    assert [change.name for change in plan_trim(song, request).tag_changes] == [
        "Loudness in the MP3 header"
    ]
    staged, _ = _trim(song, request)
    at = staged.read_bytes().index(b"LAME3.100")
    assert not any(staged.read_bytes()[at + 11 : at + 19])


@needs_lame
@pytest.mark.parametrize(
    ("arguments", "header"),
    [(("-b:a", "128k"), True), (("-q:a", "2"), True), (("-q:a", "4"), False)],
    ids=["cbr", "vbr", "no-header"],
)
def test_the_other_mp3_tools_find_a_healthy_file(
    tmp_path: Path, arguments: tuple[str, ...], header: bool
) -> None:
    """The duration-header check finds nothing to repair, the volume tool accepts the header's
    checksums and changes the file without loss, and a second trim is exact too."""

    song = _tagged_mp3(tmp_path / "song.mp3", fx.mp3(*arguments, header=header))
    before, _ = fx.pcm(song)
    total = len(before) // 8
    staged, _ = _trim(song, _request(song, total, 30_000, total - 20_000))
    data = staged.read_bytes()
    layout = mpeg_header_repair.read_layout(data)
    assert layout is not None
    found = mpeg_header_repair.diagnose(layout, mpeg_header_repair.reader_view(data))
    assert (found.problems, found.refusal) == ((), None)
    assert quality_analysis.read_header(staged).encoder == (
        quality_analysis.read_header(song).encoder if header else None
    )

    louder = tmp_path / "louder.mp3"
    proof = mp3_frame_gain.stage_mp3_frame_gain(
        staged, louder, mp3_frame_gain.plan_mp3_frame_gain(staged, -1), ffmpeg=str(fx.FFMPEG)
    )
    assert proof.sample_frames == total - 50_000

    kept = total - 50_000
    once = staged.rename(tmp_path / "once.mp3")
    again, _ = _trim(once, _request(once, kept, 5_000, kept - 7_000))
    assert fx.pcm(again)[0] == fx.samples(before, 2, 35_000, total - 27_000)


def _flac(path: Path, bits: int, channels: int = 2) -> Path:
    path.write_bytes(
        fx.encoded(
            ".flac",
            (
                "-c:a",
                "flac",
                "-sample_fmt",
                "s16" if bits == 16 else "s32",
                *(() if bits == 16 else ("-bits_per_raw_sample", "24")),
            ),
            channels=channels,
            sample_rate=48_000,
            seconds=22.0,
        )
    )
    audio: Any = FLAC(path)
    audio["title"] = ["Bus Rider"]
    audio["ARTIST"] = ["The Guess Who", "A Guest"]
    audio["replaygain_track_gain"] = ["-7.10 dB"]
    audio["MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP"] = ["0" * 64]
    audio["BEATNEAT_REPLAYGAIN_ALBUM_MEMBERSHIP"] = ["0" * 64]
    audio["ACOUSTID_FINGERPRINT"] = ["AQADtEmS"]
    audio["FMPS_Rating"] = ["0.8"]
    picture = Picture()
    picture.type, picture.mime, picture.desc, picture.data = 3, "image/png", "front", dh.cover()
    audio.add_picture(picture)
    audio.save()
    return path


def _with_blocks(path: Path, *blocks: tuple[int, bytes]) -> None:
    """Insert raw metadata blocks after STREAMINFO."""

    data = path.read_bytes()
    extra = b"".join(bytes((code,)) + len(body).to_bytes(3, "big") + body for code, body in blocks)
    path.write_bytes(data[:42] + extra + data[42:])


@needs_ffmpeg
@pytest.mark.parametrize(("bits", "channels"), [(16, 2), (24, 2), (16, 1)])
def test_a_flac_is_cut_to_the_sample_and_keeps_its_blocks(
    tmp_path: Path, bits: int, channels: int
) -> None:
    song = _flac(tmp_path / "song.flac", bits, channels)
    _with_blocks(
        song, (3, struct.pack(">QQH", 0, 0, 4096)), (2, b"TEST" + b"an application's own data")
    )
    sample_format = "s16le" if bits == 16 else "s24le"
    before = fx.pcm_exact(song, sample_format)
    width = bits // 8
    total = len(before) // (width * channels)
    assert total == 22 * 48_000
    request = _request(song, total, 12_345, total - 54_321, rate=48_000)
    staged, details = _trim(song, request)
    kept = fx.samples(before, channels, 12_345, total - 54_321, width)
    assert fx.pcm_exact(staged, sample_format) == kept
    assert details["samples_identical"] is True
    audio: Any = FLAC(staged)
    assert audio.info.bits_per_sample == bits and audio.info.channels == channels
    assert audio.info.total_samples == request.kept_samples
    assert audio["title"] == ["Bus Rider"] and audio["artist"] == ["The Guess Who", "A Guest"]
    assert audio["fmps_rating"] == ["0.8"]
    assert not {"replaygain_track_gain", "acoustid_fingerprint"} & set(audio.tags.keys())
    assert not [key for key, _value in audio.tags if "MEMBERSHIP" in key.upper()]
    assert [(p.type, p.desc, p.data) for p in audio.pictures] == [(3, "front", dh.cover())]
    assert [block.data for block in audio.metadata_blocks if block.code == 2] == [
        b"TEST" + b"an application's own data"
    ]
    # The seek table is the new file's own: a point every ten seconds that starts a frame.
    points = audio.seektable.seekpoints
    assert [point.first_sample // 48_000 for point in points] == [0, 10, 20]
    data = staged.read_bytes()
    with staged.open("rb") as stream:
        from beatneat.audio.flac_media import parse_frame_header, read_flac_layout

        start = read_flac_layout(stream, len(data)).audio_offset
    for point in points:
        header = parse_frame_header(data, start + point.byte_offset)
        assert header is not None and header.blocksize == point.num_samples
        assert header.number * header.blocksize == point.first_sample
    assert (
        subprocess.run(
            [str(fx.FFMPEG), "-v", "error", "-ss", "15", "-i", str(staged), "-f", "null", "-"],
            capture_output=True,
            check=True,
            timeout=60,
        ).stderr
        == b""
    )


def _plain(path: Path, codec: str, *, rate: int = 44_100) -> Path:
    path.write_bytes(
        fx.encoded(path.suffix, ("-c:a", codec, "-bitexact"), sample_rate=rate, seconds=3.0)
    )
    return path


@needs_ffmpeg
@pytest.mark.parametrize(
    ("name", "codec"),
    [
        ("song.wav", "pcm_s16le"),
        ("song.wav", "pcm_s24le"),
        ("song.wav", "pcm_u8"),
        ("song.aiff", "pcm_s16be"),
        ("song.aif", "pcm_s24be"),
    ],
)
def test_a_wav_or_aiff_keeps_its_other_chunks(tmp_path: Path, name: str, codec: str) -> None:
    song = _plain(tmp_path / name, codec)
    loader: Any = WAVE if name.endswith("wav") else AIFF
    audio = loader(song)
    audio.add_tags()
    for frame in _frames(3).values():
        audio.tags.add(frame)
    audio.save(v2_version=3)
    _append_chunk(song, b"note", b"a chunk nobody knows")
    if name.endswith("wav"):
        _append_chunk(song, b"LIST", b"INFOISFT\x06\x00\x00\x00Tool 1")
    before = fx.pcm_exact(song, "s32le")
    total = len(before) // 8
    request = _request(song, total, 777, total - 1_001)
    staged, _ = _trim(song, request)
    assert fx.pcm_exact(staged, "s32le") == fx.samples(before, 2, 777, total - 1_001)
    assert b"a chunk nobody knows" in staged.read_bytes()
    tags = loader(staged).tags
    assert tags["TIT2"].text == ["Bus Rider"] and len(tags.getall("APIC")) == 2
    assert tags["TLEN"].text == [str(round(request.kept_samples / 44.1))]
    assert not [key for key in tags if any(lost in key for lost in _LOST)]


def _append_chunk(path: Path, name: bytes, body: bytes) -> None:
    order = "<" if path.suffix == ".wav" else ">"
    data = bytearray(path.read_bytes())
    data += struct.pack(f"{order}4sI", name, len(body)) + body + b"\0" * (len(body) & 1)
    data[4:8] = struct.pack(f"{order}I", len(data) - 8)
    path.write_bytes(data)


@needs_ffmpeg
def test_a_wav_with_a_sample_count_gets_the_new_one(tmp_path: Path) -> None:
    song = _plain(tmp_path / "song.wav", "pcm_s16le")
    total = len(fx.pcm_exact(song, "s16le")) // 4
    _append_chunk(song, b"fact", struct.pack("<I", total))
    staged, _ = _trim(song, _request(song, total, 0, 60_000))
    data = staged.read_bytes()
    assert struct.unpack_from("<I", data, data.index(b"fact") + 8)[0] == 60_000


@needs_ffmpeg
@pytest.mark.parametrize("name", [b"cue ", b"smpl", b"bext"])
def test_a_wav_that_names_places_in_its_audio_is_refused(tmp_path: Path, name: bytes) -> None:
    song = _plain(tmp_path / "song.wav", "pcm_s16le")
    _append_chunk(song, name, bytes(36))
    assert _refusal(song, _request(song, 132_300, 0, 100_000)) == "positions_in_audio"


@needs_lame
@pytest.mark.parametrize(
    ("frame", "code"),
    [
        (
            CHAP(element_id="c1", start_time=0, end_time=1000, sub_frames=[TIT2(text=["x"])]),
            "chapters",
        ),
        (TXXX(encoding=3, desc="CUESHEET", text=["INDEX 01 00:00:00"]), "cue_sheet"),
        (
            USLT(encoding=3, lang="eng", desc="", text="[00:01.20]a line\n[00:02.00]b"),
            "timed_lyrics",
        ),
        (
            SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=[("a", 1200)]),
            "timed_lyrics",
        ),
    ],
    ids=["chapters", "cue-sheet", "lrc-in-tag", "synchronized"],
)
def test_times_inside_the_audio_are_refused(tmp_path: Path, frame: Any, code: str) -> None:
    tag = ID3()
    tag.add(frame)
    stream = io.BytesIO()
    tag.save(stream)
    song = tmp_path / "song.mp3"
    song.write_bytes(stream.getvalue() + fx.mp3("-b:a", "128k"))
    total = len(fx.pcm(song)[0]) // 8
    assert _refusal(song, _request(song, total, 20_000, total)) == code
    end_only = _request(song, total, 0, total - 20_000)
    if code == "timed_lyrics":
        # The start stays, so every line is still sung at its time.
        assert plan_trim(song, end_only).notes == (
            "The synchronized lyrics still fit: the start is not cut.",
        )
        assert _refusal(song, _request(song, total, 0, 50_000)) == code
        _trim(song, end_only)
    else:
        assert _refusal(song, end_only) == code


@needs_ffmpeg
def test_a_flac_with_a_cue_sheet_chapters_or_foreign_headers_is_refused(tmp_path: Path) -> None:
    song = _flac(tmp_path / "song.flac", 16)
    total = 22 * 48_000
    plain = song.read_bytes()
    cue = bytes(128) + struct.pack(">QB", 0, 0) + bytes(258) + b"\x01"
    cue += struct.pack(">QB12sB", 0, 170, bytes(12), 0) + bytes(13) + b"\x00"
    for block, code in (((5, cue), "cue_sheet"), ((2, b"riffRIFF...."), "foreign_headers")):
        song.write_bytes(plain)
        _with_blocks(song, block)
        assert _refusal(song, _request(song, total, 0, total - 1, rate=48_000)) == code
    song.write_bytes(plain)
    audio: Any = FLAC(song)
    audio["CHAPTER001"] = ["00:00:01.000"]
    audio.save()
    assert _refusal(song, _request(song, total, 0, total - 1, rate=48_000)) == "chapters"


@needs_ffmpeg
def test_a_damaged_file_is_refused(tmp_path: Path) -> None:
    flac = _flac(tmp_path / "song.flac", 16)
    total = 22 * 48_000
    data = bytearray(flac.read_bytes())
    data[len(data) // 2] ^= 0x55
    flac.write_bytes(data)
    assert _refusal(flac, _request(flac, total, 1_000, total, rate=48_000)) == "damaged"
    flac.write_bytes(bytes(data[: len(data) * 2 // 3]))
    assert _refusal(flac, _request(flac, total, 1_000, total, rate=48_000)) == "damaged"


@needs_lame
def test_an_mp3_with_missing_frames_is_refused(tmp_path: Path) -> None:
    from beatneat.audio.mp3_trim import read_stream

    whole = fx.mp3("-b:a", "128k", header=False)
    frames = fx.frame_bytes(whole, read_stream(whole))
    song = tmp_path / "song.mp3"
    song.write_bytes(b"".join(frame for number, frame in enumerate(frames) if number % 9 != 5))
    found = stream_continuity(song.read_bytes())
    assert found is not None and found.breaks
    total = len(fx.pcm(song)[0]) // 8
    assert _refusal(song, _request(song, total, 20_000, total)) == "damaged"


@needs_lame
def test_other_formats_lengths_and_tiny_rests_are_refused(tmp_path: Path) -> None:
    song = tmp_path / "song.m4a"
    song.write_bytes(b"not read at all" * 10)
    assert _refusal(song, _request(song, 200_000, 1, 200_000)) == "unsupported_format"
    mp3 = tmp_path / "song.mp3"
    mp3.write_bytes(fx.mp3("-b:a", "128k"))
    total = len(fx.pcm(mp3)[0]) // 8
    assert _refusal(mp3, _request(mp3, total + 1, 1_000, total)) == "plan_mismatch"
    assert _refusal(mp3, _request(mp3, total, 1_000, total, rate=48_000)) == "plan_mismatch"
    assert _refusal(mp3, _request(mp3, total, 1_000, 40_000)) == "too_short"


@needs_lame
def test_a_staged_copy_that_fails_its_proof_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(fx.mp3("-b:a", "128k"))
    total = len(fx.pcm(song)[0]) // 8
    build = audio_trim.mp3_trim.build_cut

    def one_frame_off(data: bytes, stream: Any, cut: Any) -> bytes:
        # A wrong header: the delay is one sample too small.
        audio = bytearray(build(data, stream, cut))
        at = audio.index(b"Lav") + 21
        value = int.from_bytes(audio[at : at + 3], "big") - 4096 + 1
        audio[at : at + 3] = value.to_bytes(3, "big")
        return bytes(audio)

    monkeypatch.setattr(audio_trim.mp3_trim, "build_cut", one_frame_off)
    assert _refusal(song, _request(song, total, 30_000, total)) == "samples_differ"


def test_lyric_times() -> None:
    assert last_lyric_time("[ar:Someone]\n[00:12.50]one\n[01:02:3]two <01:03.25>word") == 63.25
    assert last_lyric_time("[Chorus] at 10:30 we met") is None


def test_a_seek_table_frame_is_a_stale_value() -> None:
    from beatneat.audio.trim_tags import stale_value

    assert stale_value(f"ID3:{MLLT.__name__}") == "Seek table inside the tag"
    assert stale_value("ID3:TBPM") is None and stale_value("FLAC:VORBIS:BPM") is None

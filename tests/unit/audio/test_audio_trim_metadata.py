"""What the trim does with metadata other programs wrote and the usual readers lose or misread
(audio/audio_trim): it stays byte for byte, or the file is refused with the reason. The files are
built and compared as raw bytes, so a reader's own losses cannot hide here."""

from __future__ import annotations

import io
import struct
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, GEOB, ID3, PRIV, TIT2, TXXX
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx

from beatneat.application.audio_trim import FolderNotes, preview_item
from beatneat.audio.audio_trim import AudioTrimError, plan_trim, write_trimmed
from beatneat.audio.flac_rebuild import (
    carry_flac_metadata,
    inspect_flac_source,
    rebuild_flac,
)
from beatneat.domain.audio_trim import TrimRequest

needs_lame = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is not installed")
needs_ffmpeg = pytest.mark.skipif(fx.FFMPEG is None, reason="ffmpeg is not installed")
pytestmark = needs_ffmpeg
KEEP = (10_000, 170_000)
TOTAL = 176_400


def _request(path: Path, total: int = TOTAL) -> TrimRequest:
    found = path.stat()
    return TrimRequest(
        path=str(path),
        size_bytes=found.st_size,
        modified_time_ns=found.st_mtime_ns,
        sample_rate=44_100,
        total_samples=total,
        keep_from=KEEP[0],
        keep_to=KEEP[1],
        start_reason="silence",
        end_reason="next_song",
    )


def _trim(path: Path) -> tuple[bytes, dict[str, Any]]:
    staged = path.with_name("staged" + path.suffix)
    details = write_trimmed(path, staged, _request(path), ffmpeg=str(fx.FFMPEG))
    return staged.read_bytes(), details


def _refusal(path: Path) -> AudioTrimError:
    with pytest.raises(AudioTrimError) as caught:
        plan_trim(path, _request(path))
    return caught.value


# -- FLAC ------------------------------------------------------------------------------------------


def _blocks(data: bytes) -> list[tuple[int, bytes]]:
    found, position, last = [], 4, False
    while not last:
        last = bool(data[position] & 0x80)
        size = int.from_bytes(data[position + 1 : position + 4], "big")
        found.append((data[position] & 0x7F, data[position + 4 : position + 4 + size]))
        position += 4 + size
    return found


def _flac(path: Path, *blocks: tuple[int, bytes]) -> Path:
    data = fx.encoded(".flac", ("-c:a", "flac", "-bitexact"))
    own = _blocks(data)
    start = 4 + sum(4 + len(content) for _code, content in own)
    chain = [own[0], *blocks]
    head = b"".join(
        bytes((code | (0x80 if number == len(chain) else 0),))
        + len(content).to_bytes(3, "big")
        + content
        for number, (code, content) in enumerate(chain, start=1)
    )
    path.write_bytes(b"fLaC" + head + data[start:])
    return path


def _comments(*entries: bytes, vendor: bytes = b"a vendor") -> bytes:
    def sized(text: bytes) -> bytes:
        return struct.pack("<I", len(text)) + text

    return sized(vendor) + struct.pack("<I", len(entries)) + b"".join(map(sized, entries))


def _picture(data: bytes, *, mime: bytes = b"image/png", kind: int = 3, tail: bytes = b"") -> bytes:
    return (
        struct.pack(">II", kind, len(mime))
        + mime
        + struct.pack(">I", 5)
        + b"front"
        + struct.pack(">IIIII", 4, 4, 24, 0, len(data))
        + data
        + tail
    )


ODD_COMMENTS = (
    b"TITLE=Caf\xe9",  # Latin-1, as some old rippers wrote it
    b"=a comment without a name",
    b"no equals sign here",
    b"title=a second title",
    b"MY\xffNAME=kept too",
)


def test_odd_flac_comments_and_pictures_stay_byte_for_byte(tmp_path: Path) -> None:
    blocks = [
        (4, _comments(*ODD_COMMENTS, vendor=b"vend\xf6r")),
        (6, _picture(dh.cover())),
        (6, _picture(dh.cover(), mime=b"image/jp\xe9g", kind=4)),
        (2, b"ATCH" + bytes(range(40))),
        (50, b"a block of the future"),
    ]
    path = _flac(tmp_path / "Song.flac", *blocks)
    new, _ = _trim(path)
    assert [block for block in _blocks(new) if block[0] not in {0, 1}] == blocks


def test_a_flac_loses_only_the_named_comments(tmp_path: Path) -> None:
    seek = struct.pack(">QQH", 0, 0, 4_608)
    measured = (b"REPLAYGAIN_TRACK_GAIN=-7.1 dB", b"replaygain_track_peak=0.9")
    path = _flac(
        tmp_path / "Song.flac",
        (3, seek),
        (4, _comments(measured[0], *ODD_COMMENTS, measured[1], vendor=b"vend\xf6r")),
        (6, _picture(dh.cover())),
    )
    new, details = _trim(path)
    (change,) = details["plan"]["tag_changes"]
    assert change["name"] == "Loudness values (ReplayGain)" and len(change["fields"]) == 2
    kept = [block for block in _blocks(new) if block[0] not in {0, 1}]
    assert [code for code, _ in kept] == [3, 4, 6]
    # The one seek point names the first frame, which holds the encoder's fixed frame size: 4,608
    # samples with older ffmpeg, 4,096 with ffmpeg 9.1. Without a size of our own, 9.1 took the
    # trim filter's 240, and the file grew.
    smallest, largest = struct.unpack(">HH", _blocks(new)[0][1][:4])
    assert smallest == largest >= 4_096
    assert kept[0][1][:18] == seek[:16] + struct.pack(">H", smallest)
    assert kept[1:] == [
        (4, _comments(*ODD_COMMENTS, vendor=b"vend\xf6r")),
        (6, _picture(dh.cover())),
    ]


def test_a_flac_with_a_picture_of_the_wrong_size_is_refused(tmp_path: Path) -> None:
    longer = (6, _picture(dh.cover(), tail=b"bytes after the picture"))
    found = _refusal(_flac(tmp_path / "Song.flac", longer, (4, _comments(b"TITLE=a"))))
    assert found.code == "picture_damaged" and "Replace the cover" in str(found)


def test_the_flac_rebuild_keeps_them_too(tmp_path: Path) -> None:
    blocks = [
        (4, _comments(*ODD_COMMENTS, vendor=b"vend\xf6r")),
        (6, _picture(dh.cover())),
    ]
    source = _flac(tmp_path / "Song.flac", *blocks)
    staged = tmp_path / "staged.flac"
    staged.write_bytes(fx.encoded(".flac", ("-c:a", "flac", "-bitexact")))
    assert carry_flac_metadata(source, staged) == {"vorbis_comment": 1, "picture": 1}
    kept = [block for block in _blocks(staged.read_bytes()) if block[0] not in {0, 1}]
    assert kept == blocks


# -- an APEv2 tag after an MP3's music -----------------------------------------------------------


_IMAGE = b"\x89PNG" + bytes(range(200))
_ODD_SIZES: dict[str, tuple[tuple[int, bytes], tuple[int, bytes]]] = {
    # the block as another program wrote it, and as every reader can take it
    "bytes after the picture": ((6, _picture(_IMAGE, tail=b"extra")), (6, _picture(_IMAGE))),
    "a picture cut short": ((6, _picture(_IMAGE)[:-20]), (6, _picture(_IMAGE[:-20]))),
    "a byte after the comments": (
        (4, _comments(b"TITLE=T", b"caf\xe9") + b"\x01"),
        (4, _comments(b"TITLE=T", b"caf\xe9")),
    ),
}


def _damaged_frame(path: Path) -> Path:
    data = path.read_bytes()
    path.write_bytes(data[:-30_000] + bytes(200) + data[-29_800:])
    return path


@pytest.mark.parametrize("last", [True, False])
@pytest.mark.parametrize("odd", sorted(_ODD_SIZES))
def test_a_flac_is_rebuilt_although_a_block_has_a_wrong_size(
    tmp_path: Path, odd: str, last: bool
) -> None:
    """Copied as it is, such a block makes the next one unreadable for most programs."""

    from mutagen.flac import FLAC

    written, whole = _ODD_SIZES[odd]
    more = [] if last else [(2, b"ATCHsome data"), (6, _picture(_IMAGE, kind=4))]
    song = _damaged_frame(_flac(tmp_path / "Song.flac", written, *more))
    facts = inspect_flac_source(song, ffmpeg=str(fx.FFMPEG))
    result = rebuild_flac(
        song, tmp_path / "staged.flac", facts, ffmpeg=str(fx.FFMPEG), compression_level=5
    )
    blocks = _blocks(result.staged.read_bytes())
    assert [block for block in blocks if block[0] not in (0, 1, 3)] == [whole, *more]
    assert fx.pcm(result.staged)[0] == fx.pcm(song)[0]
    read = FLAC(result.staged)
    images = [bytes(picture.data) for picture in read.pictures]
    expected = [_IMAGE[:-20] if "short" in odd else _IMAGE] if whole[0] == 6 else []
    assert images == expected + ([] if last else [_IMAGE])


def test_a_stray_padding_block_next_to_an_odd_block_is_repaired_too(tmp_path: Path) -> None:
    written, whole = _ODD_SIZES["a byte after the comments"]
    song = _flac(tmp_path / "Song.flac", written)
    data = song.read_bytes()
    start = 4 + sum(4 + len(content) for _code, content in _blocks(data))
    song.write_bytes(data[:start] + b"\x81\x00\x00\x20" + bytes(32) + data[start:])
    facts = inspect_flac_source(song, ffmpeg=str(fx.FFMPEG))
    assert facts.needs_rebuild and facts.method == "re_encode"
    result = rebuild_flac(
        song, tmp_path / "staged.flac", facts, ffmpeg=str(fx.FFMPEG), compression_level=5
    )
    assert whole in _blocks(result.staged.read_bytes())


@pytest.mark.parametrize(
    ("block", "words"),
    [
        ((4, b"\xff\xff\x00\x00abc"), "comment"),
        ((4, _comments(b"TITLE=T")[:-3]), "comment"),
        ((6, b"\x00\x00"), "picture"),
        ((6, _picture(_IMAGE)[:30]), "picture"),
    ],
)
def test_the_flac_repair_refuses_unreadable_tags_in_its_preview(
    tmp_path: Path, block: tuple[int, bytes], words: str
) -> None:
    from tests.unit.automation.test_v08xd_audio_repairs import _service

    music = tmp_path / "Music"
    music.mkdir()
    song = _damaged_frame(_flac(music / "Song.flac", block))
    service = _service(tmp_path)
    try:
        (item,) = service.preview_flac_rebuild([song])["items"]
    finally:
        service.close()
    assert item["status"] == "refused" and item["reason"] in {"tags_damaged", "picture_damaged"}
    assert words in item["error"] and "bytes, read" not in item["error"]


def test_a_flac_with_a_byte_after_the_comments_is_trimmed(tmp_path: Path) -> None:
    gain = b"REPLAYGAIN_TRACK_GAIN=-1 dB"
    odd = (4, _comments(b"TITLE=T", b"caf\xe9", gain) + b"\x01")
    song = _flac(tmp_path / "Song.flac", odd)
    assert preview_item(_request(song), song, FolderNotes())["status"] == "ready"
    staged, _details = _trim(song)
    blocks = [block for block in _blocks(staged) if block[0] not in (0, 1, 3)]
    assert blocks == [(4, _comments(b"TITLE=T", b"caf\xe9"))]
    # With a block after it, BeatNeat's own tag reader cannot read the file: nothing is guessed.
    song = _flac(tmp_path / "More.flac", odd, (6, _picture(_IMAGE)))
    item = preview_item(_request(song), song, FolderNotes())
    assert item["status"] == "refused" and item["reason"] == "tags_unreadable"
    assert item["error"].endswith("a part of them is damaged or of an unknown kind.")


def test_a_flac_with_unreadable_comments_is_refused_in_the_preview(tmp_path: Path) -> None:
    song = _flac(tmp_path / "Song.flac", (4, _comments(b"TITLE=T")[:-3]))
    item = preview_item(_request(song), song, FolderNotes())
    assert item["status"] == "refused"
    assert "comment" in item["error"] and "bytes, read" not in item["error"]


def _ape(*items: tuple[bytes, bytes, int], header: bool = True) -> bytes:
    body = b"".join(
        struct.pack("<II", len(value), flags) + key + b"\0" + value for key, value, flags in items
    )

    def edge(flags: int) -> bytes:
        return (
            b"APETAGEX" + struct.pack("<IIII", 2_000, len(body) + 32, len(items), flags) + bytes(8)
        )

    return (edge(0xA000_0000) if header else b"") + body + edge(0x8000_0000 if header else 0)


@needs_lame
def test_an_ape_tag_keeps_names_that_differ_only_in_case(tmp_path: Path) -> None:
    kept = (
        (b"Title", "Café".encode(), 0),
        (b"Artist", b"One\0Two", 0),
        (b"ARTIST", b"Three", 0),
        (b"Cover Art (Front)", b"cover.png\0" + dh.cover(), 2),
        (b"My key", b"read only", 1),
    )
    gone = ((b"REPLAYGAIN_TRACK_GAIN", b"-1.0 dB", 0), (b"replaygain_track_gain", b"-2.0 dB", 0))
    old = b"TAG" + b"Old title".ljust(125, b"\0")
    path = tmp_path / "Song.mp3"
    path.write_bytes(fx.mp3("-q:a", "2") + _ape(gone[0], *kept[:3], gone[1], *kept[3:]) + old)
    request = _request(path, _length(path))
    staged = tmp_path / "staged.mp3"
    details = write_trimmed(path, staged, request, ffmpeg=str(fx.FFMPEG))
    assert [change["name"] for change in details["plan"]["tag_changes"]] == [
        "Loudness values (ReplayGain)"
    ]
    assert staged.read_bytes().endswith(_ape(*kept) + old)
    path.write_bytes(fx.mp3("-q:a", "2") + _ape(*gone) + old)
    staged.unlink()
    write_trimmed(path, staged, _request(path, _length(path)), ffmpeg=str(fx.FFMPEG))
    assert b"APETAGEX" not in staged.read_bytes() and staged.read_bytes().endswith(old)


@needs_lame
def test_a_damaged_ape_tag_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "Song.mp3"
    for item in ((b"Title", b"Caf\xe9", 0), (b"REPLAYGAIN_TRACK_GAIN", b"-1.0 dB", 0)):
        whole = _ape((b"REPLAYGAIN_TRACK_GAIN", b"-1.0 dB", 0), item)
        path.write_bytes(fx.mp3("-q:a", "2") + whole)
        if item[0] == b"Title":  # text that is not UTF-8
            assert _refusal_of_mp3(path).code == "tags_unreadable"
            continue
        broken = bytearray(path.read_bytes())
        broken[-16] = 1  # the footer counts one item, the tag holds two
        path.write_bytes(bytes(broken))
        found = _refusal_of_mp3(path)
        assert found.code == "tags_unreadable" and "damaged" in str(found)


def _length(path: Path) -> int:
    return len(fx.pcm(path)[0]) // 8


# -- WAV and AIFF chunks ---------------------------------------------------------------------------


def _chunks(data: bytes, order: str) -> list[tuple[bytes, bytes]]:
    found, position = [], 12
    while position < len(data):
        name, size = struct.unpack(f"{order}4sI", data[position : position + 8])
        found.append((name, data[position + 8 : position + 8 + size]))
        position += 8 + size + (size & 1)
    return found


def _with_chunks(path: Path, *extra: tuple[bytes, bytes]) -> Path:
    wav = path.suffix == ".wav"
    codec = "pcm_s16le" if wav else "pcm_s16be"
    data, order = fx.encoded(path.suffix, ("-c:a", codec, "-bitexact")), "<" if wav else ">"
    for name, content in extra:
        data += name + struct.pack(f"{order}I", len(content)) + content + bytes(len(content) & 1)
    path.write_bytes(data[:4] + struct.pack(f"{order}I", len(data) - 8) + data[8:])
    return path


@pytest.mark.parametrize("suffix", [".wav", ".aiff"])
def test_a_chunk_that_means_something_only_in_the_other_format_stays(
    tmp_path: Path, suffix: str
) -> None:
    foreign = (
        ((b"COMM", b"my own comment chunk"), (b"SSND", b"my own sound notes"))
        if suffix == ".wav"
        else ((b"data", b"my own data chunk"), (b"fact", b"my own fact chunk"))
    )
    path = _with_chunks(tmp_path / f"Song{suffix}", *foreign)
    new, _ = _trim(path)
    assert _chunks(new, "<" if suffix == ".wav" else ">")[-2:] == list(foreign)


@pytest.mark.parametrize(
    ("chunk", "words"),
    [
        ((b"cart", b"0101" + bytes(2_044)), "timers"),
        ((b"LIST", b"adtllabl" + struct.pack("<II", 6, 1) + b"a\0"), "labels"),
    ],
)
def test_a_wav_with_timers_or_labels_is_refused(
    tmp_path: Path, chunk: tuple[bytes, bytes], words: str
) -> None:
    found = _refusal(_with_chunks(tmp_path / "Song.wav", chunk))
    assert found.code == "positions_in_audio" and words in str(found)


# -- what DJ programs keep in a song ---------------------------------------------------------------


@needs_lame
@pytest.mark.parametrize(
    ("frame", "words"),
    [
        (GEOB(encoding=0, mime="a/b", desc="Serato Markers2", data=b"\1\1AQ"), "Serato"),
        (GEOB(encoding=0, mime="a/b", desc="Serato BeatGrid", data=b"\1\0"), "Serato"),
        (PRIV(owner="TRAKTOR4", data=b"DMRT" + bytes(60)), "Traktor"),
        (GEOB(encoding=0, mime="a/b", desc="CuePoints", data=b"{}"), "cue points"),
        (TXXX(encoding=3, desc="SERATO_MARKERS_V2", text=["AAAA"]), "Serato"),
        (TXXX(encoding=3, desc="CUE", text=["FILE a\nINDEX 01 00:01:00"]), "cue sheet"),
    ],
)
def test_cue_points_and_beat_grids_are_refused(tmp_path: Path, frame: Any, words: str) -> None:
    tag, stream = ID3(), io.BytesIO()
    tag.add(TIT2(encoding=3, text=["Title"]))
    tag.add(frame)
    tag.save(stream)
    path = tmp_path / "Song.mp3"
    path.write_bytes(stream.getvalue() + fx.mp3("-q:a", "2"))
    found = _refusal_of_mp3(path)
    assert found.code in {"cue_points", "cue_sheet"} and words in str(found)
    assert "after the cut they would point to the wrong moment" in str(found)


def _refusal_of_mp3(path: Path) -> AudioTrimError:
    with pytest.raises(AudioTrimError) as caught:
        plan_trim(path, _request(path, _length(path)))
    return caught.value


@pytest.mark.parametrize("name", [b"SERATO_MARKERS_V2", b"serato_beatgrid", b"TRAKTOR4"])
def test_cue_points_in_flac_comments_are_refused(tmp_path: Path, name: bytes) -> None:
    path = _flac(tmp_path / "Song.flac", (4, _comments(b"TITLE=a", name + b"=AAAA")))
    assert _refusal(path).code == "cue_points"


# -- words -----------------------------------------------------------------------------------------


def _with_cover(audio: bytes, mime: str, data: bytes, kind: int = 3) -> bytes:
    tag, stream = ID3(), io.BytesIO()
    tag.add(APIC(encoding=0, mime=mime, type=kind, desc="", data=data))
    tag.save(stream)
    return stream.getvalue() + audio


@needs_lame
def test_a_cover_of_another_picture_type_is_not_damaged_audio(tmp_path: Path) -> None:
    """The tag says PNG and the picture is a JPEG: ffmpeg's picture reader complains."""

    path = tmp_path / "Song.mp3"
    path.write_bytes(_with_cover(fx.mp3("-q:a", "2"), "image/png", b"\xff\xd8\xff\xe0" + bytes(90)))
    complaints = fx.pcm(path)[1]
    assert "png" in complaints
    new = tmp_path / "staged.mp3"
    write_trimmed(path, new, _request(path, _length(path)), ffmpeg=str(fx.FFMPEG))
    assert new.read_bytes()[:160] == path.read_bytes()[:160]


def test_a_broken_picture_in_a_flac_is_not_damaged_audio(tmp_path: Path) -> None:
    broken = (6, _picture(dh.cover()[:30] + bytes(60), kind=99))
    path = _flac(tmp_path / "Song.flac", broken)
    assert fx.pcm(path)[1], "ffmpeg complains about this picture"
    new, _ = _trim(path)
    assert broken in _blocks(new)


@needs_lame
@pytest.mark.parametrize("header", [True, False], ids=["gapless", "no-header"])
@pytest.mark.parametrize("keep_from", [600, 3_360, 20_000])
def test_how_much_more_a_player_without_gapless_playback_plays(
    tmp_path: Path, header: bool, keep_from: int
) -> None:
    """Windows' decoder plays an "Info" header frame as if it were music. A file that had one
    played that silence before too; for a file without one it is new."""

    path = tmp_path / "Song.mp3"
    path.write_bytes(fx.mp3("-b:a", "128k", header=header))
    total = _length(path)
    found = path.stat()
    request = TrimRequest(
        path=str(path),
        size_bytes=found.st_size,
        modified_time_ns=found.st_mtime_ns,
        sample_rate=44_100,
        total_samples=total,
        keep_from=keep_from,
        keep_to=total,
        start_reason="silence",
        end_reason=None,
    )
    item = preview_item(request, path, FolderNotes())
    staged = tmp_path / "staged.mp3"
    write_trimmed(path, staged, request, ffmpeg=str(fx.FFMPEG))
    before, after = (_starts(found, tmp_path, plays_header=not header) for found in (path, staged))
    reference = fx.pcm(path)[0]
    was = _where(before, fx.samples(reference, 2, 30_000, 34_000)) - 30_000
    now = _where(after, fx.samples(reference, 2, 30_000, 34_000)) - (30_000 - keep_from)
    more = (now - was) * 1000 / 44_100
    said = item["header_ignored"]
    assert said["silence_before_ms"] + said["old_audio_before_ms"] == pytest.approx(more, abs=0.2)
    assert f"{more:.0f} ms more at the start" in said["message"]


def _starts(path: Path, folder: Path, *, plays_header: bool) -> bytes:
    """What a player plays that skips nothing, with or without the header frame."""

    data = path.read_bytes()
    for marker in (b"Info", b"Xing") if plays_header else ():
        if marker in data[:200]:
            data = data.replace(marker, bytes(4), 1)
    plain = folder / "plain.mp3"
    plain.write_bytes(data)
    return fx.pcm(plain, "-flags2", "+skip_manual")[0]


def _where(played: bytes, wanted: bytes) -> int:
    """The sample at which ``wanted`` starts in ``played``."""

    found = played.find(wanted[:64])
    assert found >= 0 and found % 8 == 0
    return found // 8

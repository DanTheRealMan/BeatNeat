"""0.9.10: a header repair never hides audio. An MP3 can hold frames of two formats, such as a
short mono piece before a stereo song. A header that counts only the first ones tells players to
stop there, so nobody but the listener may choose that."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import _EXECUTE, _PREVIEW, _UNDO, _args, _confirmed
from tests.unit.automation.test_repair_files import opened as opened
from tests.unit.automation.test_v08xd_audio_repairs import _store_audit

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.automation import apply_repairs
from beatneat.automation.service import AutomationService, _FullAutoExpectedOutcome
from beatneat.ui.repair_files_tool import RepairFilesTool

pytestmark = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is missing")


def _piece(folder: Path, seconds: float, rate: int = 48_000, channels: int = 1) -> bytes:
    target = folder / "piece.mp3"
    made = ["-f", "lavfi", "-i", f"sine=frequency=700:sample_rate={rate}:duration={seconds}"]
    kept = ["-ac", str(channels), "-c:a", "libmp3lame", "-b:a", "96k", "-write_xing", "0"]
    subprocess.run(
        [str(fx.FFMPEG), "-v", "error", "-y", *made, *kept, "-id3v2_version", "0", str(target)],
        check=True,
        timeout=60,
    )
    data = target.read_bytes()
    target.unlink()
    return data


def _song(tmp_path: Path, front: float = 0.0, tail: float = 0.0) -> Path:
    data = fx.vbr_frames()
    if front:
        data = _piece(tmp_path, front) + data
    if tail:
        data += _piece(tmp_path, tail)
    return fx.write(tmp_path / "Music" / "Song.mp3", fx.tag_bytes() + data + fx.id3v1())


@pytest.mark.parametrize(("front", "tail"), [(0.3, 0.0), (0.0, 2.0)], ids=["front", "tail"])
def test_a_repair_that_would_hide_audio_waits_for_the_listener(
    tmp_path: Path, opened: Callable[..., AutomationService], front: float, tail: float
) -> None:
    song = _song(tmp_path, front, tail)
    original = song.read_bytes()
    service = opened()
    (item,) = service.invoke(_PREVIEW, _args(song))["items"]
    assert item["status"] == "needs_choice" and item["reason"] == "may_lose_audio"
    (step,) = [step for step in item["repairs"] if step["kind"] == "duration_header"]
    assert step["plan"]["other_audio_seconds"] >= (3 if front else 1.9)
    assert any("in another format" in message for message in step["messages"])
    # On the page it starts without a tick and says what would happen.
    tool = RepairFilesTool((song,), 1, service_factory=lambda: service, blocker=lambda _f: None)
    query = {"scope": "selected", "duration_header": True, "final_frames": True}
    (row,) = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    assert row.needs_choice
    assert "in another format" in tool.why(row).text
    assert "without changing the sound" in tool.why(row).text
    # The listener may still choose it. The bytes of the audio stay, and Undo gives all back.
    result = service.invoke(_EXECUTE, _confirmed(service, song, accept_possible_loss=[str(song)]))
    assert result["repaired_count"] == 1
    service.invoke(_UNDO, result["undo"]["arguments"])
    assert song.read_bytes() == original


def test_apply_never_makes_that_choice_by_itself(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    song = _song(tmp_path, front=0.3)
    original = song.read_bytes()
    service = opened()
    told: dict[str, Any] = service._audio_repairs().repair_duration_header_before_write(song)
    assert (told["status"], told["reason"]) == ("refused", "header_claims_shorter_stream")
    assert song.read_bytes() == original


# What stands behind the song: (seconds, sample rate, channels) of each piece. The first piece
# alone is too short to matter; the others are of other formats.
_SHAPES = {
    "a short mono piece and three stereo seconds": [(0.3, 48_000, 1), (3.0, 32_000, 2)],
    "four short pieces": [(0.2, rate, 1) for rate in (48_000, 32_000, 48_000, 32_000)],
}


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("where", ["behind", "in front"])
def test_pieces_of_several_formats_are_all_counted_on_every_way(
    tmp_path: Path, opened: Callable[..., AutomationService], shape: str, where: str
) -> None:
    """Only the first format of a damaged stretch was counted, so three seconds stayed unseen."""

    pieces = b"".join(_piece(tmp_path, *piece) for piece in _SHAPES[shape])
    data = fx.vbr_frames()
    data = pieces + data if where == "in front" else data + pieces
    song = fx.write(tmp_path / "Music" / "Song.mp3", fx.tag_bytes() + data + fx.id3v1())
    original = song.read_bytes()
    service = opened(duration_header_handling="repair")
    problem = {"code": "duration_header_wrong", "severity": "fail", "message": "Too short."}
    _store_audit(service, song, [problem])

    # Apply plans no repair, Full Auto holds the file, and the older operation asks too.
    (plan,) = apply_repairs.plan_paths(service, [song]).values()
    assert not plan.steps
    with pytest.raises(_FullAutoExpectedOutcome):
        service._full_auto_repairs_before_write(song)
    assert song.read_bytes() == original
    older = service.invoke("audio.repair_duration_header.preview", _args(song))
    assert older["items"][0]["status"] == "needs_choice" and not older["confirmation_id"]

    (item,) = service.invoke(_PREVIEW, _args(song))["items"]
    assert item["status"] == "needs_choice" and item["reason"] == "may_lose_audio"
    (step,) = [step for step in item["repairs"] if step["kind"] == "duration_header"]
    # Everything that the new header would not count, whichever part of the file that is.
    counted = step["reader_after"]["seconds"]
    everything = 4.0 + sum(seconds for seconds, _rate, _channels in _SHAPES[shape])
    assert step["plan"]["other_audio_seconds"] == pytest.approx(everything - counted, abs=0.4)

    # The page starts it without a tick, and its question marks it when the person ticks it.
    tool = RepairFilesTool((song,), 1, service_factory=lambda: service, blocker=lambda _f: None)
    query = {"scope": "selected", "duration_header": True, "final_frames": True}
    (row,) = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    assert row.needs_choice and "in another format" in tool.why(row).text
    asked = tool.preview(service, (row,), query=query).spec
    marked = "(may be missing audio)"
    assert asked.rows and all(marked in change.field for change in asked.rows), asked.rows


def test_bytes_that_only_look_like_a_frame_are_no_audio() -> None:
    song = fx.vbr_frames()
    layout = mhr.read_layout(song)
    assert layout is not None
    frame = song[: 4 + 100]
    header = frame[:4]
    for between in (header * 200, (header + bytes(200)) * 200, bytes(5000), b"\xff" * 5000):
        assert mhr._seconds_between(between, 0, len(between)) == 0.0


def test_an_ordinary_song_has_no_other_audio() -> None:
    for data in (fx.vbr_frames(), fx.cbr_frames(), fx.lame_leftover_frame(fx.cbr_frames())):
        layout = mhr.read_layout(data)
        if layout is not None:
            assert mhr.other_audio_seconds(data, layout) == 0.0

"""0.9.11: each goal of the Sound workshop through the window with real, made-up songs. The program
is killed in the middle of the write, Home continues it, and Undo puts everything back. The page's
numbers are those of the files each time."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject
from tests.ui.measuring_pages import listed, settle
from tests.ui.sound_pages import chip_counts, open_shop, steps_page, workshop
from tests.ui.sound_window_child import check_songs, cut_songs
from tests.ui.test_audio_trim_page import _idle, _said
from tests.unit.automation.conversion_kill_child import REACHED
from tests.unit.automation.sound_kill_child import STEPS, adds_sound
from tests.unit.automation.test_v0911_sound_goes_on import GOALS, Shelf, _shelf, tones

from beatneat.application.home_status import read_home_runtime
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.domain.sound_chain import SoundPage
from beatneat.domain.sound_plan import SongPlan
from beatneat.ui.home_run_controls import HomeRunControls
from beatneat.ui.sound_trim import SoundTrim
from beatneat.ui.sound_workshop import SoundWorkshop

__all__ = ["tones"]

# Each goal is killed at another step of its second song.
_KILLED_AT = {
    "copies for the car": "the new file is in its place",
    "another format": "the new sound is made",
    "same loudness in place": "the original is away",
    "cut silence and save as FLAC": "the original is half copied",
    "enhanced copies": "its end is noted",
    "enhanced in place": "the new file is in its place",
}


@pytest.fixture
def _marks(name: str) -> Iterator[None]:
    """This process says the same of the songs as the one that is killed."""

    real = SongPlan.mark
    if GOALS[name].adds:
        adds_sound()
    yield
    SongPlan.mark = real  # type: ignore[method-assign]


def _killed_window(shelf: Shelf, asked: str, folder: str, step: str) -> None:
    child = [sys.executable, "-m", "tests.ui.sound_window_child", str(shelf.root)]
    adds = "adds" if shelf.goal.adds else ""
    end = subprocess.run(
        [*child, str(shelf.music), asked, folder, step, adds],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=170,
        check=False,
    )
    assert REACHED in end.stdout, (step, end.returncode, end.stdout[-800:], end.stderr[-2500:])


def _home_continues(qtbot: Any, service: AutomationService, database: Path) -> dict[str, Any]:
    """Press Continue beside the run on Home, and wait for its end."""

    home = read_home_runtime(service.session_factory, UserSettings(), database)
    (card,) = (card for card in home.runs if card.operation == "library.sound.execute")
    assert card.can_continue and card.status == "interrupted"
    window: Any = QObject()
    window._create_ui_automation_service = lambda: service
    window.writer_lease_controller = SimpleNamespace(connect_tool_server=lambda: None)
    controls = HomeRunControls(window)
    assert controls.continue_(card)
    (follower,) = controls.followers()
    qtbot.waitUntil(lambda: follower.run.get("status") == "completed", timeout=60_000)
    done: dict[str, Any] = service.get_operation_run(str(follower.run["run_id"]))
    return done


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("_marks")
@pytest.mark.parametrize("name", GOALS)
def test_each_goal_through_the_window_survives_a_kill(
    qtbot: Any,
    tmp_path: Path,
    tones: list[bytes],
    name: str,
) -> None:
    goal, step = GOALS[name], _KILLED_AT[name]
    assert step in STEPS
    shelf = _shelf(tmp_path, tones, goal, plan=False)
    chain: dict[str, Any] = {"steps": list(goal.steps), "place": goal.place}
    if goal.place == "export_only":
        chain["by_album"] = True
    folder = str(shelf.car) if goal.place in {"export_only", "mirror_tree"} else ""
    _killed_window(shelf, json.dumps(chain), folder, step)
    assert shelf.originals_are_there()

    with closing(AutomationService.open(shelf.paths)) as service:
        recover_media_transactions(service.session_factory)
        assert shelf.originals_are_there()
        done = _home_continues(qtbot, service, shelf.paths.database_path)
        assert done["result"]["counts"] == {"written": 3, "failed": 0, "left": 0}
        made = Counter(Path(path).suffix for path in shelf.new_files())
        assert made[goal.suffix] == 3 and shelf.originals_are_there()

        page = steps_page(qtbot, service, session_factory=service.session_factory)  # type: ignore[arg-type]
        page.show()
        page.open_selection((), UserSettings(), selection_count=0)
        settle(qtbot, page)
        page.open_latest()
        settle(qtbot, page, lambda: page.has_readings)
        assert {key: n for key, n in chip_counts(page).items() if n} == {"unneeded": 3}
        page.group_chips.buttons["unneeded"].click()
        settle(qtbot, page)
        assert [row[2] for row in listed(page)] == ["It is written."] * 3

        back = service.invoke("library.sound.undo", {"run_id": done["run_id"]})
        ended = service.get_operation_run(back["run_id"], wait_seconds=60)
        assert ended["result"]["undone_count"] == 3, ended["result"]["items"]
        assert (shelf.files(shelf.music), shelf.files(shelf.car)) == (shelf.before, {})
        page.open_latest()
        settle(qtbot, page, lambda: chip_counts(page)["held"] == 3)
        assert {key: n for key, n in chip_counts(page).items() if n} == {"held": 3}


@pytest.mark.allow_loopback
def test_the_same_loudness_in_place_is_whole_after_a_kill(
    qtbot: Any, tmp_path: Path, tones: list[bytes]
) -> None:
    """The goal of the front page writes loudness tags on the page for leveling. That run does not
    go on; another check has the songs that are left."""

    shelf = _shelf(tmp_path, tones, GOALS["same loudness in place"], plan=False)
    _as_flac(shelf)
    _killed_window(shelf, "even", "", "the original is away")
    assert shelf.originals_are_there()

    with closing(AutomationService.open(shelf.paths)) as service:
        recover_media_transactions(service.session_factory)
        now = shelf.files(shelf.music)
        assert set(now) == set(shelf.before) and shelf.originals_are_there()
        first = [name for name in now if now[name] != shelf.before[name]]
        assert len(first) == 1
        shop = _shop(qtbot, service)
        shop.head.goal_cards["even"].click()
        page = check_songs(qtbot, shop, shelf.music)
        counted = {key: n for key, n in chip_counts(page).items() if n}
        assert counted[page.ready_group] == 2 and sum(counted.values()) == 3, counted
        page.bar.apply_button.click()
        settle(qtbot, page, lambda: chip_counts(page)["written"] == 2)
        now = shelf.files(shelf.music)
        assert all(
            now[name] != data for name, data in shelf.before.items() if name.endswith(".flac")
        )
        assert set(now) == set(shelf.before) and shelf.originals_are_there()
        page.bar.undo_button.click()
        settle(qtbot, page, lambda: not chip_counts(page)["written"])
        now = shelf.files(shelf.music)
        assert [name for name in now if now[name] != shelf.before[name]] == first
        (entry,) = _undoable(service)
        service.invoke("library.leveling.undo", {"operation_id": entry})
        assert shelf.files(shelf.music) == shelf.before


@pytest.mark.allow_loopback
@pytest.mark.parametrize("step", ["the song is away", "the cut song is in its place"])
def test_cut_silence_is_whole_after_a_kill(
    qtbot: Any, tmp_path: Path, tones: list[bytes], step: str
) -> None:
    shelf = _shelf(tmp_path, tones, GOALS["cut silence and save as FLAC"], plan=False)
    _killed_window(shelf, "silence", "", step)
    assert shelf.originals_are_there()

    with closing(AutomationService.open(shelf.paths)) as service:
        recover_media_transactions(service.session_factory)
        now = shelf.files(shelf.music)
        assert set(now) == set(shelf.before) and shelf.originals_are_there()
        done = 1 if step == "the song is away" else 2
        assert sum(now[name] != shelf.before[name] for name in now) == done
        shop = _shop(qtbot, service)
        shop.head.goal_cards["silence"].click()
        assert isinstance(shop.page, SoundTrim)
        page = shop.page
        qtbot.waitUntil(lambda: _idle(page) and page.stopped_text.isVisible(), timeout=60_000)
        songs = f"{done} song was trimmed" if done == 1 else f"{done} songs were trimmed"
        assert songs in page.stopped_text.text(), page.stopped_text.text()

        cut_songs(qtbot, shop, shelf.music, at_apply=lambda: None)
        now = shelf.files(shelf.music)
        assert set(now) == set(shelf.before) and shelf.originals_are_there()
        assert sum(now[name] != shelf.before[name] for name in now) == 3, _said(page)
        entries = service.lossless_repairs_journal()["entries"]
        cut = [entry["id"] for entry in entries if entry["state"] == "REPAIRED"]
        assert len(cut) == 3
        service.invoke("audio.trim.undo", {"repair_ids": cut})
        assert shelf.files(shelf.music) == shelf.before


def _shop(qtbot: Any, service: AutomationService) -> SoundWorkshop:
    every = (SoundPage.STEPS, SoundPage.LEVELING, SoundPage.TRIM)
    shop = workshop(qtbot, service, kinds=every, session_factory=service.session_factory)  # type: ignore[arg-type]
    open_shop(qtbot, shop)
    return shop


def _as_flac(shelf: Shelf) -> None:
    """The same songs as FLAC files: a WAV file has no loudness tags."""

    ffmpeg = FfmpegCodec().availability().ffmpeg
    for song in sorted(shelf.music.rglob("*.wav")):
        made = song.with_suffix(".flac")
        subprocess.run([str(ffmpeg), "-v", "error", "-i", str(song), str(made)], check=True)
        song.unlink()
    next(shelf.music.rglob("*.cue")).unlink()
    with closing(AutomationService.open(shelf.paths)) as service:
        service.invoke("library.scan", {"roots": [str(shelf.music)]})
    shelf.before = shelf.files(shelf.music)


def _undoable(service: AutomationService) -> list[str]:
    """The songs that the journal has as written."""

    journal = RepairJournal(service.session_factory, FORMAT_CONVERSION_SPEC)
    return [entry.entry_id for entry in journal.list_recent(states=["COMMITTED"])]

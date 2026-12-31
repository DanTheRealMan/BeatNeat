"""0.8.65: the check before a removal's confirmation reads nothing on the window's thread.

A slow or sleeping backup disk (a NAS share) or a busy database held the window between the
click on a duplicate removal and its confirmation. Now the plan, with the free space of the backup
disk, is made in the background; the page says so meanwhile, and the confirmation follows.
Invented files only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    said,
    seed_look_alikes,
)
from tests.ui.test_v0774_background_startup import _backup_folder, _QueueReads, _window

from beatneat.application import recovery_capacity
from beatneat.automation.service import AutomationService

_WAIT_MS = 10_000


def _held_plan(monkeypatch: pytest.MonkeyPatch) -> tuple[list[threading.Thread], threading.Event]:
    """0.9.10: a removal is planned by the shared removal, which reads the backup disk too. It
    answers only once ``release`` is set."""

    threads: list[threading.Thread] = []
    release = threading.Event()
    real = AutomationService._recovery_capacity

    def held(self: AutomationService, *args: Any, **options: Any) -> Any:
        threads.append(threading.current_thread())
        assert release.wait(_WAIT_MS / 1000)
        return real(self, *args, **options)

    monkeypatch.setattr(AutomationService, "_recovery_capacity", held)
    return threads, release


def _removal_ready(window: Any, qtbot: Any, factory: Any, folder: Path) -> Any:
    """The Fingerprint look-alikes page with one copy marked, on its way to the recovery folder."""

    song = folder / "Lantern Song copy.mp3"
    seed_look_alikes(factory, [[folder / "Lantern Song.mp3", song]])
    # The shared removal reads the saved settings.
    keep_settings(window, backup_directory=str(window._user_settings.backup_directory))
    window.backup_controls.ensure_removal_location = lambda _paths: True
    page = check_look_alikes(window, qtbot)
    page.open_group(page.model.listed()[0])
    page.choose(song, False)
    assert page.marked_copies() == (song,)
    return page


def test_a_removal_reads_the_backup_disk_off_the_windows_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, factory = _window(qtbot, tmp_path, backup_directory=str(root))
    threads, release = _held_plan(monkeypatch)
    page = _removal_ready(window, qtbot, factory, tmp_path / "Copies")
    asked = answer(monkeypatch, yes=False)

    page.bar.apply_button.click()

    # Before, the disk was read on the window's thread, before anything was shown.
    qtbot.waitUntil(lambda: bool(threads), timeout=_WAIT_MS)
    assert threads[0] is not threading.main_thread()
    assert asked == []
    assert "Checking the marked copies" in page.run.title
    # A second click while it reads starts nothing: the button is off.
    assert not page.bar.apply_button.isEnabled()
    window.look_alikes_controller.remove_marked()
    release.set()
    qtbot.waitUntil(lambda: bool(asked), timeout=_WAIT_MS)
    assert len(threads) == 1 and len(asked) == 1
    assert "Lantern Song copy.mp3" in asked[0]


def test_a_backup_disk_that_cannot_be_read_blocks_the_removal_as_before(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, factory = _window(qtbot, tmp_path, backup_directory=str(root))
    page = _removal_ready(window, qtbot, factory, tmp_path / "Copies")
    marked = page.marked_copies()

    def unreadable(_root: Path) -> Any:
        raise OSError("The backup share did not answer")

    monkeypatch.setattr(recovery_capacity, "_disk_usage", unreadable)
    asked = answer(monkeypatch)

    page.bar.apply_button.click()

    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT_MS)
    assert "did not answer" in said(page) and "Nothing was moved" in said(page)
    assert page.outcome.tone == "danger"
    assert asked == [] and page.marked_copies() == marked and marked[0].exists()


@pytest.mark.parametrize("in_the_background", [True, False])
def test_a_check_that_cannot_be_judged_is_refused_in_words_and_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_the_background: bool
) -> None:
    """An error while judging what the check read is a refusal in words, on both paths (read in
    the background, or at once), and the page no longer says it is checking."""

    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, factory = _window(qtbot, tmp_path, backup_directory=str(root))
    monkeypatch.setattr(window, "_defer_startup_work", in_the_background)
    page = _removal_ready(window, qtbot, factory, tmp_path / "Copies")

    def unjudgeable(*_args: object, **_options: object) -> Any:
        raise ValueError("Minimum free disk percentage must be between 0 and 50.")

    monkeypatch.setattr(AutomationService, "_recovery_capacity", unjudgeable)
    asked = answer(monkeypatch)

    page.bar.apply_button.click()

    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=_WAIT_MS)
    assert "Minimum free disk percentage must be between 0 and 50." in said(page)
    assert asked == [] and page.marked_copies()

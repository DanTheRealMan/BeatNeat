"""0.8.65: the check before a removal's confirmation reads nothing on the window's thread.

``backup_controls._early_recovery_capacity`` read the write journals and the backup disk's free
space on the GUI thread, so a slow or sleeping backup disk (a NAS share) or a busy database held
the window between the click on a duplicate removal and its confirmation. Now the files' sizes,
the journals and the disk's free space are read in the background; the status line says so
meanwhile, and the confirmation follows. Invented files only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.test_v0774_background_startup import _backup_folder, _QueueReads, _window

from beatneat.ui import backup_controls
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 10_000


def _held_disk(monkeypatch: pytest.MonkeyPatch) -> tuple[list[threading.Thread], threading.Event]:
    """The backup disk answers only once ``release`` is set; each read's thread is kept."""

    threads: list[threading.Thread] = []
    release = threading.Event()

    def disk_space(_root: Path) -> tuple[int, int]:
        threads.append(threading.current_thread())
        assert release.wait(_WAIT_MS / 1000)
        return (1_000_000, 900_000)

    monkeypatch.setattr(backup_controls, "recovery_disk_space", disk_space)
    return threads, release


def _removal_ready(window: Any, song: Path, previews: list[str]) -> Any:
    """The duplicate member ``song`` selected for a removal into the recovery folder."""

    window.lazy_pages.ensure(Workspace.DUPLICATES)
    controller = window.look_alikes_controller
    controller._show_look_alikes_tool(True)  # the Fingerprint look-alikes tool
    controller._selected_duplicate_member_path = lambda: song
    controller._selected_duplicate_group = lambda: SimpleNamespace(fingerprint_digest="a" * 64)
    controller._removal_destination = lambda _path: "managed_recovery"
    window.backup_controls.ensure_removal_location = lambda _paths: True
    controller._show_removal_preview = lambda _title, message, *_actions: previews.append(message)
    return controller


def test_a_removal_reads_the_backup_disk_off_the_windows_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    song = tmp_path / "Copies" / "Lantern Song copy.mp3"
    song.parent.mkdir()
    song.write_bytes(b"audio" * 20)
    threads, release = _held_disk(monkeypatch)
    previews: list[str] = []
    controller = _removal_ready(window, song, previews)

    controller._recycle_selected_duplicate_member()

    # Before, the disk was read here, on the window's thread, before anything was shown.
    qtbot.waitUntil(lambda: bool(threads), timeout=_WAIT_MS)
    assert threads[0] is not threading.main_thread()
    assert previews == []
    assert controller.duplicate_status_label.text() == (
        "Checking the recovery folder's free space…"
    )
    # A second click while it reads starts nothing.
    controller._recycle_selected_duplicate_member()
    assert controller.duplicate_status_label.text().startswith("Still checking the recovery folder")
    release.set()
    qtbot.waitUntil(lambda: bool(previews), timeout=_WAIT_MS)
    assert len(threads) == 1
    assert str(song) in previews[0]
    assert "verified recovery folder" in previews[0]


def test_a_backup_disk_that_cannot_be_read_blocks_the_removal_as_before(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    song = tmp_path / "Lantern Song copy.mp3"
    song.write_bytes(b"audio")
    threads: list[threading.Thread] = []

    def unreadable(_root: Path) -> tuple[int, int]:
        threads.append(threading.current_thread())
        raise OSError("The backup share did not answer")

    monkeypatch.setattr(backup_controls, "recovery_disk_space", unreadable)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "beatneat.ui.look_alikes_controller.QMessageBox.warning",
        lambda _parent, title, message: warnings.append((title, message)),
    )
    previews: list[str] = []
    controller = _removal_ready(window, song, previews)

    controller._recycle_selected_duplicate_member()

    qtbot.waitUntil(lambda: bool(warnings), timeout=_WAIT_MS)
    assert threads[0] is not threading.main_thread()
    assert warnings[0][0] == "Recovery capacity could not be verified"
    assert "did not answer" in warnings[0][1]
    assert previews == []


def test_a_check_that_is_still_reading_when_the_window_closes_is_not_answered(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    song = tmp_path / "Lantern Song copy.mp3"
    song.write_bytes(b"audio")
    threads, release = _held_disk(monkeypatch)
    answers: list[object] = []
    controls = window.backup_controls

    assert controls.early_recovery_capacity_later(
        root, (song,), lambda capacity, problem: answers.append((capacity, problem))
    )
    qtbot.waitUntil(lambda: bool(threads), timeout=_WAIT_MS)
    controls.shutdown()
    release.set()
    qtbot.waitUntil(lambda: not controls.early_capacity_reading, timeout=_WAIT_MS)
    assert answers == []


@pytest.mark.parametrize("in_the_background", [True, False])
def test_a_check_that_cannot_be_judged_is_refused_in_words_and_says_so(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_the_background: bool
) -> None:
    """An error while judging what the check read is the refusal 0.8.64 gave, on both paths
    (read in the background, or at once), and the status line no longer says it is checking.
    Before, it escaped: nothing was recorded and the line kept "Checking the recovery folder's
    free space…"."""

    _QueueReads([]).install(monkeypatch)
    root = _backup_folder(tmp_path)
    window, _factory = _window(qtbot, tmp_path, backup_directory=str(root))
    monkeypatch.setattr(window, "_defer_startup_work", in_the_background)
    song = tmp_path / "Lantern Song copy.mp3"
    song.write_bytes(b"audio")
    monkeypatch.setattr(backup_controls, "recovery_disk_space", lambda _root: (1_000_000, 900_000))

    def unjudgeable(*_args: object, **_options: object) -> Any:
        raise ValueError("Minimum free disk percentage must be between 0 and 50.")

    monkeypatch.setattr(backup_controls, "evaluate_recovery_capacity", unjudgeable)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "beatneat.ui.look_alikes_controller.QMessageBox.warning",
        lambda _parent, title, message: warnings.append((title, message)),
    )
    previews: list[str] = []
    controller = _removal_ready(window, song, previews)

    controller._recycle_selected_duplicate_member()

    qtbot.waitUntil(lambda: bool(warnings), timeout=_WAIT_MS)
    assert warnings[0] == (
        "Recovery capacity could not be verified",
        "Minimum free disk percentage must be between 0 and 50.",
    )
    assert "Checking the recovery folder" not in controller.duplicate_status_label.text()
    assert previews == []

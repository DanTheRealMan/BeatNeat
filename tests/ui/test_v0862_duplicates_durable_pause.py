"""0.8.62: Pause keeps a removal's, a swap batch's and a coverage check's progress on disk.

Every long job has Start, Pause, Continue and Cancel; Pause holds at the next
safe point, keeps the progress on disk and survives closing the window or restarting the
computer; Start then offers "Continue from N of M" or "Start over"; Cancel discards the progress;
a write job never renews its confirmation silently. For the Recycle Bin moves of Library rows,
Auto Deduplicate, the Unreadable files removal, Past removals' swaps and the coverage check:

* a Pause after k of n items keeps exactly the n - k items left, in order, on disk;
* a new window on the same database (a restart) shows the job paused at "k of n";
* Continue does exactly the items left, and a write job previews them and asks for the
  confirmation again first (declining keeps it paused);
* Cancel removes the checkpoint; a finished job leaves none; closing the window keeps it like a
  Pause.

Fake services and workers, synthetic paths, temporary databases; no sleeps.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QThread
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMessageBox, QWidget
from tests.ui.look_alikes_pages import said

from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.application.look_alikes import ChosenFile, ChosenGroup
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import duplicate_swaps_dialog as swaps_module
from beatneat.ui import library_delete_controller as delete_module
from beatneat.ui import scan_controller as scan_module
from beatneat.ui import unreadable_files_dialog as unreadable_module
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.job_choices import answer_with
from beatneat.ui.look_alikes_controller import Removed
from beatneat.ui.main_window import MainWindow


class _Running(QThread):
    def isRunning(self) -> bool:
        return True


class _Windows:
    """Windows on one temporary database: each new one is a restart."""

    def __init__(self, qtbot: Any, folder: Path) -> None:
        self.qtbot = qtbot
        self.database = folder / "inventory.sqlite3"
        create_database(self.database).dispose()
        self.opened: list[MainWindow] = []

    def open(self) -> MainWindow:
        window = MainWindow(create_session_factory(create_database(self.database)))
        self.qtbot.addWidget(window)
        self.opened.append(window)
        return window

    def store(self) -> JobCheckpointStore:
        return JobCheckpointStore.beside(self.database.resolve())


@pytest.fixture
def windows(qtbot: Any, tmp_path: Path) -> Iterator[_Windows]:
    made = _Windows(qtbot, tmp_path)
    try:
        yield made
    finally:
        for window in made.opened:
            window.close()


def _files(tmp_path: Path, count: int, stem: str = "Song") -> list[Path]:
    return [tmp_path / "Music" / f"{stem} {index}.mp3" for index in range(1, count + 1)]


# -- Recycle Bin moves of Library rows --------------------------------------------------------


def _end_removal(window: MainWindow, paths: list[Path], *, completed: int) -> None:
    """The removal's worker returns after ``completed`` files (its Pause or a close was asked)."""

    controller = window.library_delete_controller
    controller._library_delete_phase = "execute"
    controller._library_delete_paths = tuple(paths)
    controller._library_delete_result = {
        "completed_count": completed,
        "failed_count": 0,
        "completed": [],
        "failed": [],
        "remaining": [str(path) for path in paths[completed:]],
    }
    controller._library_delete_error = None
    controller._on_library_delete_thread_finished()


def _pause_removal(window: MainWindow, paths: list[Path], *, completed: int) -> None:
    job = window.library_delete_controller.job
    job.begin(len(paths))
    job.advance(completed, len(paths))
    job.busy = lambda: True
    job.cancellation = ScanCancellationToken()
    assert job.pause()
    job.busy = None
    _end_removal(window, paths, completed=completed)


def _allow_removal(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    controller = window.library_delete_controller
    monkeypatch.setattr(window.track_menu_controller, "change_blocker", lambda _changes: None)
    monkeypatch.setattr(window.track_menu_controller, "server_change_blocker", lambda _c: None)
    monkeypatch.setattr(window.backup_controls, "ensure_removal_location", lambda _paths: True)
    started: list[tuple[str, Any]] = []

    def run(phase: str, action: Any) -> None:
        controller._library_delete_phase = phase
        started.append((phase, action))

    monkeypatch.setattr(controller, "_run_library_delete_worker", run)
    return started


def _preview_of(paths: tuple[Path, ...]) -> dict[str, Any]:
    return {
        "file_count": len(paths),
        "total_bytes": 10 * len(paths),
        "removal_destinations": {},
        "recovery_root": None,
        "members": [{"path": str(path), "size_bytes": 10, "modified_time_ns": 1} for path in paths],
        "confirmation_id": "c" * 64,
    }


def test_a_paused_removal_survives_a_restart_and_continue_asks_again_for_the_files_left(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    paths = _files(tmp_path, 4)
    first = windows.open()
    _pause_removal(first, paths, completed=2)
    saved = windows.store().load("library_delete")
    assert saved is not None and saved.remaining == tuple(str(path) for path in paths[2:])
    assert (saved.done, saved.total) == (2, 4)

    # A restart: the removal is paused at 2 of 4.
    again = windows.open()
    controller = again.library_delete_controller
    job = controller.job
    assert job.state == "stopped" and job.can_continue() and job.can_cancel()
    assert "2 of 4 files done" in job.line()
    started = _allow_removal(again, monkeypatch)
    asked: list[Any] = []
    answers = iter([False, True])
    monkeypatch.setattr(
        delete_module,
        "confirm_write",
        lambda _parent, spec, **_options: asked.append(spec) or next(answers),
    )

    # Continue previews exactly the files left ...
    assert job.continue_()
    assert started[-1][0] == "preview"
    assert controller._library_delete_paths == tuple(paths[2:])
    controller._library_delete_result = _preview_of(tuple(paths[2:]))
    controller._on_library_delete_thread_finished()
    # ... and asks again; declining keeps it paused, on disk too.
    words = asked[0].plain_text()
    assert all(path.name in words for path in paths[2:])
    assert not any(path.name in words for path in paths[:2])
    assert job.state == "stopped" and job.can_continue()
    assert windows.store().load("library_delete") is not None

    assert job.continue_()
    controller._library_delete_result = _preview_of(tuple(paths[2:]))
    controller._on_library_delete_thread_finished()
    assert len(asked) == 2
    qtbot.waitUntil(lambda: started[-1][0] == "execute", timeout=5_000)
    assert controller._library_delete_paths == tuple(paths[2:])
    # The rest finishes: nothing is left for another restart.
    job.cancellation = None
    _end_removal(again, list(paths[2:]), completed=2)
    assert windows.store().load("library_delete") is None


def test_cancel_of_a_restored_removal_removes_its_checkpoint(
    windows: _Windows, tmp_path: Path
) -> None:
    paths = _files(tmp_path, 3)
    _pause_removal(windows.open(), paths, completed=1)

    again = windows.open()
    job = again.library_delete_controller.job
    assert job.can_cancel() and job.cancel()
    assert job.state == "idle" and not job.can_continue()
    assert windows.store().load("library_delete") is None
    assert windows.open().library_delete_controller.job.state == "idle"


def test_closing_the_window_during_a_removal_keeps_the_files_left(
    windows: _Windows, tmp_path: Path
) -> None:
    paths = _files(tmp_path, 4)
    window = windows.open()
    job = window.library_delete_controller.job
    job.begin(len(paths))
    job.advance(1, len(paths))
    token = ScanCancellationToken()
    job.cancellation = token
    job.thread = _Running()
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted() and token.is_cancelled()
    job.thread = None
    window._close_after_scan = False
    _end_removal(window, paths, completed=1)

    saved = windows.store().load("library_delete")
    assert saved is not None and saved.remaining == tuple(str(path) for path in paths[1:])
    assert windows.open().library_delete_controller.job.state == "stopped"


# -- Auto Deduplicate -----------------------------------------------------------------------------


def _groups(tmp_path: Path) -> tuple[ChosenGroup, ...]:
    return tuple(
        ChosenGroup(
            letter * 64,
            180_000,
            (ChosenFile(tmp_path / "Main" / f"{letter} keep.mp3", 1, 1),),
            (ChosenFile(tmp_path / "Copies" / f"{letter} copy.mp3", 1, 1),),
        )
        for letter in "abc"
    )


def _pause_dedupe(window: MainWindow, groups: tuple[ChosenGroup, ...]) -> None:
    controller = window.look_alikes_controller
    controller.open_tool()
    job = controller.dedupe_job
    job.begin(len(groups))
    job.advance(1, len(groups))
    job.busy = lambda: True
    assert job.pause()
    job.busy = None
    controller._on_auto_deduplicate_finished(Removed({}, left=groups[1:]))


class _RemovalService:
    """The preview of the shared removal, for groups that are all as they were."""

    def preview_duplicate_copies_removal(
        self, *, paths: Any, chosen: tuple[ChosenGroup, ...], **_options: Any
    ) -> dict[str, Any]:
        assert not paths
        gone = {group.key: [str(file.path) for file in group.goes] for group in chosen}
        return {
            "confirmation_id": "c" * 64,
            "groups": [
                {
                    "group_id": key,
                    "refusal_detail": {"chosen": key},
                    "remove_paths": listed,
                    "members": [],
                }
                for key, listed in gone.items()
            ],
            "removal_destinations": {
                path: "managed_recovery" for listed in gone.values() for path in listed
            },
            "recovery_capacity": {"allowed": True},
        }


def test_a_paused_auto_deduplicate_survives_a_restart_and_continue_confirms_the_groups_left(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    groups = _groups(tmp_path)
    _pause_dedupe(windows.open(), groups)
    saved = windows.store().load("auto_deduplicate")
    assert saved is not None and saved.remaining == tuple(group.key for group in groups[1:])
    assert (saved.done, saved.total) == (1, 3)

    again = windows.open()
    controller = again.look_alikes_controller
    job = controller.dedupe_job
    assert job.state == "stopped" and job.can_continue()
    assert "1 of 3 groups done" in job.line()
    started: list[Any] = []
    monkeypatch.setattr(again, "_create_ui_automation_service", _RemovalService)
    monkeypatch.setattr(
        controller, "_start_auto_deduplicate", lambda run, *_plan: started.append(run)
    )
    monkeypatch.setattr(controller, "_duplicate_write_refusal", lambda *_a, **_k: None)
    asked: list[str] = []
    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])

    def question(_parent: QWidget, _title: str, text: str, *_args: Any) -> Any:
        asked.append(text)
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", question)

    # Continue asks again about the groups left; nothing starts until they are confirmed.
    job.continue_()
    assert again.tools_workspace.pages.currentWidget() is controller.page
    qtbot.waitUntil(lambda: "Still paused" in said(controller.page), timeout=5_000)
    assert len(asked) == 1 and not started
    assert job.state == "stopped" and windows.store().load("auto_deduplicate") is not None
    for group in groups[1:]:
        assert group.goes[0].path.name in asked[0] and group.stays[0].path.name in asked[0]
    assert groups[0].goes[0].path.name not in asked[0]

    job.continue_()
    qtbot.waitUntil(lambda: bool(started), timeout=5_000)
    assert len(asked) == 2
    (run,) = started
    assert run.groups == groups[1:] and run.carried


def test_a_pause_that_an_older_version_kept_says_so_and_ends(
    windows: _Windows, tmp_path: Path, qtbot: Any
) -> None:
    window = windows.open()
    _pause_dedupe(window, _groups(tmp_path))
    controller = window.look_alikes_controller
    plan = {"digest": "a" * 64, "keep": "a.mp3", "score": 90, "remove": ["b.mp3"], "tied": False}
    controller.dedupe_durable.keep(
        ["a" * 64], details={"plans": [plan], "destinations": {"b.mp3": "managed_recovery"}}
    )
    again = windows.open()
    controller = again.look_alikes_controller
    assert controller.dedupe_job.can_continue()
    controller.dedupe_job.continue_()
    qtbot.waitUntil(lambda: bool(said(controller.page)), timeout=5_000)
    assert "Check again" in said(controller.page)
    assert windows.store().load("auto_deduplicate") is None
    assert not controller.dedupe_job.can_continue()


def test_auto_deduplicate_cancel_and_completion_leave_no_checkpoint(
    windows: _Windows, tmp_path: Path
) -> None:
    groups = _groups(tmp_path)
    _pause_dedupe(windows.open(), groups)
    again = windows.open()
    job = again.look_alikes_controller.dedupe_job
    assert job.cancel()
    assert windows.store().load("auto_deduplicate") is None

    third = windows.open()
    _pause_dedupe(third, groups)
    assert windows.store().load("auto_deduplicate") is not None
    controller = third.look_alikes_controller
    controller.dedupe_job.begin(2, carried=True)
    controller._on_auto_deduplicate_finished(Removed({}))
    assert windows.store().load("auto_deduplicate") is None


# -- The Unreadable files removal ----------------------------------------------------------------


class _UnreadableService:
    """A stand-in service: the removal holds after its first file until ``gate`` opens, then
    stops when asked (``is_cancelled``) or goes on."""

    def __init__(self, paths: list[Path], *, after_gate: int | None = None) -> None:
        self.paths = paths
        self.items = [
            {
                "path": str(path),
                "kind": "drm_protected",
                "status": "removable",
                "copy": str(path.with_name(f"{path.stem} copy.mp3")),
                "copies": [],
                "name_agrees": True,
            }
            for path in paths
        ]
        self.gate = threading.Event()
        self.holding = threading.Event()
        self.after_gate = after_gate
        self.previewed: list[list[Path]] = []
        self.executed: list[list[Path]] = []

    def list_unreadable_files(self, **_kwargs: Any) -> dict[str, Any]:
        return {"count": len(self.items), "items": self.items, "removable_count": len(self.items)}

    def preview_unreadable_recycle(self, paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        self.previewed.append(list(paths))
        return {
            "items": [
                {**item, "status": "ready"}
                for item in self.items
                if Path(item["path"]) in set(paths)
            ],
            "companions": [],
            "confirmation_id": "c" * 64,
        }

    def execute_unreadable_recycle(
        self, paths: list[Path], *, is_cancelled: Any, progress: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        self.executed.append(list(paths))
        progress(1, len(paths), "Moving to recoverable storage")
        self.holding.set()
        assert self.gate.wait(10)
        done = 1 if self.after_gate is None else self.after_gate
        stopped = bool(is_cancelled()) and done < len(paths)
        if not stopped:
            done = len(paths)
        return {
            "removed_count": done,
            "removed": [],
            "kept": [],
            "failed": [],
            "companion_completed": [],
            "companion_failed": [],
            "stopped": stopped,
            "remaining": [str(path) for path in paths[done:]] if stopped else [],
        }


def _unreadable_window(
    windows: _Windows, monkeypatch: pytest.MonkeyPatch, service: _UnreadableService
) -> tuple[MainWindow, list[Any]]:
    window = windows.open()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    monkeypatch.setattr(window.backup_controls, "ensure_removal_location", lambda _paths: True)
    asked: list[Any] = []
    monkeypatch.setattr(
        unreadable_module,
        "confirm_write",
        lambda _parent, spec, **_options: asked.append(spec) or True,
    )
    return window, asked


def test_a_paused_unreadable_removal_survives_a_restart_and_continue_asks_again(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    paths = _files(tmp_path, 3, "Unreadable")
    service = _UnreadableService(paths)
    window, asked = _unreadable_window(windows, monkeypatch, service)
    writes = window.shell.unreadable_removal
    window.shell.open_unreadable_files()
    dialog = window.shell._unreadable_dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 3, timeout=5_000)
    dialog.remove_files()
    qtbot.waitUntil(service.holding.is_set, timeout=5_000)
    assert len(asked) == 1 and writes.job.state == "running"
    qtbot.waitUntil(lambda: writes.job.progress.done == 1, timeout=5_000)
    assert "1 of 3 files done" in writes.job.line()
    assert writes.job.pause()
    service.gate.set()
    qtbot.waitUntil(lambda: writes.job.state == "stopped", timeout=5_000)
    saved = windows.store().load("unreadable_removal")
    assert saved is not None and saved.remaining == tuple(str(path) for path in paths[1:])

    # A restart: the job is paused at 1 of 3 although no list is open.
    second = _UnreadableService(paths)
    second.gate.set()
    again, asked_again = _unreadable_window(windows, monkeypatch, second)
    job = again.shell.unreadable_removal.job
    assert job in again.tool_jobs()
    assert job.state == "stopped" and job.can_continue()
    assert "1 of 3 files done" in job.line()
    job.continue_()
    # Continue opens the list, checks exactly the files left and asks again first.
    qtbot.waitUntil(lambda: bool(second.executed), timeout=5_000)
    assert second.previewed == [paths[1:]]
    assert len(asked_again) == 1
    assert second.executed == [paths[1:]]
    qtbot.waitUntil(lambda: job.state == "finished", timeout=5_000)
    assert windows.store().load("unreadable_removal") is None


def test_closing_the_window_during_an_unreadable_removal_keeps_the_exact_files_left(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    paths = _files(tmp_path, 4, "Unreadable")
    # It removes a second file after the close, before it reaches its next check.
    service = _UnreadableService(paths, after_gate=2)
    window, _asked = _unreadable_window(windows, monkeypatch, service)
    window.shell.open_unreadable_files()
    dialog = window.shell._unreadable_dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 4, timeout=5_000)
    dialog.remove_files()
    qtbot.waitUntil(service.holding.is_set, timeout=5_000)
    qtbot.waitUntil(lambda: window.shell.unreadable_removal.job.progress.done == 1, timeout=5_000)
    window.close()
    # At once: what it had not reported done.
    kept = windows.store().load("unreadable_removal")
    assert kept is not None and kept.remaining == tuple(str(path) for path in paths[1:])
    service.gate.set()
    # Then the removal's own thread keeps exactly the files it did not reach.
    qtbot.waitUntil(
        lambda: (
            (saved := windows.store().load("unreadable_removal")) is not None
            and saved.remaining == tuple(str(path) for path in paths[2:])
        ),
        timeout=10_000,
    )


def test_cancel_of_a_paused_unreadable_removal_removes_its_checkpoint(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    paths = _files(tmp_path, 3, "Unreadable")
    service = _UnreadableService(paths)
    window, _asked = _unreadable_window(windows, monkeypatch, service)
    writes = window.shell.unreadable_removal
    window.shell.open_unreadable_files()
    dialog = window.shell._unreadable_dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 3, timeout=5_000)
    dialog.remove_files()
    qtbot.waitUntil(service.holding.is_set, timeout=5_000)
    assert writes.job.pause()
    service.gate.set()
    qtbot.waitUntil(lambda: writes.job.state == "stopped", timeout=5_000)
    assert windows.store().load("unreadable_removal") is not None
    assert writes.job.cancel()
    assert windows.store().load("unreadable_removal") is None


# -- Past removals' swaps ----------------------------------------------------------------------


class _SwapsService:
    """A stand-in service for Past removals to review: the carry-out holds after its first swap
    until ``gate`` opens, then stops when asked."""

    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self.gate = threading.Event()
        self.holding = threading.Event()
        self.previewed: list[dict[str, Any]] = []
        self.executed: list[dict[str, Any]] = []

    def _proposal(self, key: str) -> dict[str, Any]:
        return {
            "key": key,
            "state": "approved",
            "verdict": "swap",
            "keep": [{"path": f"D:\\Music\\{key} better.mp3", "restored": True}],
            "recycle": [{"path": f"D:\\Music\\{key} worse.mp3"}],
            "reason": "The removed copy is better.",
        }

    def duplicates_reaudit_proposals(self, **_kwargs: Any) -> dict[str, Any]:
        return {
            "total": len(self.keys),
            "proposals": [self._proposal(key) for key in self.keys],
            "counts": {"approved": {"swap": len(self.keys)}},
            "next_offset": None,
        }

    def preview_duplicates_reaudit(self, **kwargs: Any) -> dict[str, Any]:
        self.previewed.append(kwargs)
        keys = list(kwargs.get("group_keys") or self.keys)
        return {
            "items": [self._proposal(key) for key in keys],
            "group_keys": keys,
            "confirmation_id": "c" * 64,
            "files_restored": len(keys),
            "files_removed": len(keys),
        }

    def execute_duplicates_reaudit(self, **kwargs: Any) -> dict[str, Any]:
        self.executed.append(kwargs)
        keys = list(kwargs["group_keys"])
        kwargs["progress"](1, len(keys), f"D:\\Music\\{keys[0]} better.mp3")
        self.holding.set()
        assert self.gate.wait(10)
        stopped = bool(kwargs["is_cancelled"]()) and len(keys) > 1
        done = keys[:1] if stopped else keys
        return {
            "status": "stopped" if stopped else "completed",
            "items": [{"key": key, "restored": [{}], "restore_failed": []} for key in done],
            "not_approved": [],
            "files_restored": len(done),
            "files_removed": len(done),
            "files_repaired": 0,
        }


def test_paused_swaps_survive_a_restart_and_continue_confirms_the_swaps_left(
    windows: _Windows, monkeypatch: pytest.MonkeyPatch, qtbot: Any
) -> None:
    keys = ["run:one", "run:two", "run:three"]
    service = _SwapsService(keys)
    window = windows.open()
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    asked: list[Any] = []
    monkeypatch.setattr(
        swaps_module, "confirm_write", lambda _p, spec, **_options: asked.append(spec) or True
    )
    window.shell.open_duplicate_swaps()
    dialog = window.shell._swaps_dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 3, timeout=5_000)
    qtbot.waitUntil(lambda: dialog.apply_button.isEnabled(), timeout=5_000)
    dialog.carry_out()
    qtbot.waitUntil(service.holding.is_set, timeout=5_000)
    writes = window.shell.duplicate_swaps_job
    assert len(asked) == 1 and writes.job.state == "running"
    qtbot.waitUntil(lambda: writes.job.progress.done == 1, timeout=5_000)
    assert "1 of 3 swaps done" in writes.job.line()
    assert writes.job.pause()
    service.gate.set()
    qtbot.waitUntil(lambda: writes.job.state == "stopped", timeout=5_000)
    saved = windows.store().load("duplicate_swaps")
    assert saved is not None and saved.remaining == ("run:two", "run:three")

    second = _SwapsService(keys)
    second.gate.set()
    again = windows.open()
    monkeypatch.setattr(again, "_create_ui_automation_service", lambda: second)
    asked.clear()
    job = again.shell.duplicate_swaps_job.job
    assert job.state == "stopped" and "1 of 3 swaps done" in job.line()
    job.continue_()
    qtbot.waitUntil(lambda: bool(second.executed), timeout=5_000)
    assert [call["group_keys"] for call in second.previewed] == [["run:two", "run:three"]]
    assert second.previewed[0]["approved"] is True
    assert len(asked) == 1
    assert second.executed[0]["group_keys"] == ["run:two", "run:three"]
    qtbot.waitUntil(lambda: job.state == "finished", timeout=5_000)
    assert windows.store().load("duplicate_swaps") is None


# -- The coverage check ---------------------------------------------------------------------------


def test_a_paused_coverage_check_survives_a_restart_and_continue_walks_only_the_rest(
    windows: _Windows, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = windows.open()
    scan = window.scan_controller
    job = scan.coverage_job
    assert job.controls.keeps_on_pause
    walk = {
        "version": 1,
        "roots": [{"path": str(tmp_path / "Music"), "recursive": True}],
        "root_index": 0,
        "pending": [str(tmp_path / "Music" / "B"), str(tmp_path / "Music" / "C")],
        "walked": ["a", "b"],
        "supported": 7,
    }
    job.begin(None)
    job.advance(7)
    job.busy = lambda: True
    assert job.pause()
    job.busy = None
    scan._show_library_coverage_audit(
        {"status": "paused", "complete": False, "walk": walk, "summary": "Paused"}
    )
    assert job.state == "stopped"
    saved = windows.store().load("library_coverage")
    assert saved is not None and list(saved.remaining) == walk["pending"]

    again = windows.open()
    coverage = again.scan_controller
    restored = coverage.coverage_job
    assert restored.state == "stopped" and restored.can_continue()
    assert "7 files" in restored.line()
    resumed: list[Any] = []
    monkeypatch.setattr(
        scan_module,
        "audit_library_coverage",
        lambda *_args, **kwargs: (
            resumed.append(kwargs.get("resume"))
            or {"status": "completed", "complete": True, "summary": "Done", "next_steps": []}
        ),
    )
    monkeypatch.setattr(again, "ask_coverage_audit", lambda _parent, _result: "close")
    works: list[Any] = []
    monkeypatch.setattr(
        coverage._library_coverage_runner,
        "start",
        lambda phase, work: works.append((phase, work)) or True,
    )
    # Start on the paused check asks first; Continue goes on from where it paused.
    with answer_with(start="continue") as asked:
        coverage.toggle_library_coverage_audit()
    assert asked and asked[-1].continue_label.startswith("Continue from 7")
    assert restored.state == "running" and restored.progress.done == 7
    ((phase, work),) = works
    assert phase == "audit"
    result = work(lambda *_args: None)
    assert resumed == [walk]
    coverage._show_library_coverage_audit(result)
    assert windows.store().load("library_coverage") is None
    assert restored.state == "finished"


def test_cancel_of_a_paused_coverage_check_forgets_it(windows: _Windows, tmp_path: Path) -> None:
    window = windows.open()
    scan = window.scan_controller
    job = scan.coverage_job
    walk = {
        "version": 1,
        "roots": [{"path": str(tmp_path / "Music"), "recursive": True}],
        "root_index": 0,
        "pending": [str(tmp_path / "Music")],
        "walked": [],
        "supported": 0,
    }
    job.begin(None)
    job.busy = lambda: True
    assert job.pause()
    job.busy = None
    scan._show_library_coverage_audit({"status": "paused", "walk": walk, "summary": "Paused"})
    assert windows.store().load("library_coverage") is not None
    restored = windows.open().scan_controller.coverage_job
    assert restored.cancel()
    assert windows.store().load("library_coverage") is None

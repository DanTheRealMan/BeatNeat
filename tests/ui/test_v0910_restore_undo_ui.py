"""0.9.10: Compare with backup copies undoes its restore on the page. A fake service; no files."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.ui.tool_pages import audit, idle, log, open_page, run_menu_action

from beatneat.application.playlist_file_updates import LEAVE_PLAYLISTS_UNCHANGED
from beatneat.ui.backup_compare_tool import BackupCompareTool
from beatneat.ui.tool_server_service import _SUBMIT_RUNS
from beatneat.ui.tool_steps import PAGE_STEP_NAMES

RUN = "a" * 32
SONG, KEPT = "C:/Music/Copies/Amber Road.mp3", "C:/Music/Main/Amber Road.mp3"


class _Service:
    """The comparison, one restore, and its Undo."""

    def __init__(self) -> None:
        self.back = False
        self.plan: dict[str, Any] = {
            "restore_run_id": RUN,
            "confirmation_id": "c" * 64,
            "undoable": [{"path": SONG, "kept_path": KEPT}],
            "companions": [],
            "refused": [{"path": "C:/Music/Cobalt Hill.mp3", "message": "The file changed."}],
            "only_copy_count": 0,
            "gives_back": {"ratings": [{"path": KEPT}], "tags": [{"path": KEPT}]},
            "notes": [],
            "playlist_edits": [
                {
                    "original": {"identity": {"path": "C:/Music/Mix.m3u8"}},
                    "entries": [{"line": 2, "before": "Copies/A.mp3", "after": "Main/A.mp3"}],
                }
            ],
            "synchronize_plex": True,
        }
        self.execute_recovery_restore_undo = Mock(side_effect=self._undo)
        self.preview_recovery_restore_undo = Mock(side_effect=lambda **_options: self.plan)
        self.submit_operation_run = Mock(return_value={"run_id": "d" * 32})
        self.operation_runs = SimpleNamespace(background=False)

    def backup_compare_audit(self, **_options: Any) -> dict[str, Any]:
        row = {
            "index": 0,
            "library_path": SONG,
            "class": "unexpected",
            "kind": "missing",
            "removal": {"id": "one"},
            "recovery": "present",
            "restore_operation_id": "removal",
        }
        return {"rows": [] if self.back else [row], "listed": 1}

    def preview_recovery_restore(self, **_options: Any) -> dict[str, Any]:
        return {
            "restorable": [{"operation_id": "removal", "path": SONG}],
            "refused": [],
            "confirmation_id": "r",
        }

    def execute_recovery_restore(self, **_options: Any) -> dict[str, Any]:
        self.back = True
        return {
            "restored": [{"operation_id": "removal", "path": SONG}],
            "restored_count": 1,
            "failed": [],
            "undo": {"available": True, "restore_run_id": RUN},
        }

    def _undo(self, **_options: Any) -> dict[str, Any]:
        self.back = False
        return {
            "status": "completed",
            "moved_to_recovery": [{"path": SONG}],
            "companions_moved": [],
            "failed": [],
            "refused": self.plan["refused"],
            "problems": [],
        }


def _again(service: _Service, files: Any, *_args: Any) -> list[Any]:
    return [] if service.back else list(files)


def _restored(qtbot: Any, service: _Service, **options: Any) -> tuple[Any, list[Any]]:
    page, specs = open_page(qtbot, service, BackupCompareTool(_again), **options)
    assert tuple(page.steps.names) == tuple(PAGE_STEP_NAMES)
    audit(qtbot, page, 1)
    page.apply_button.click()
    idle(qtbot, page, lambda: service.back and not page.rows)
    assert not specs[0].no_undo and "Undo moves the restored files back" in specs[0].reversibility
    return page, specs


def test_the_page_reviews_and_confirms_the_undo_of_its_restore(qtbot: Any) -> None:
    service = _Service()
    page, specs = _restored(qtbot, service)

    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2 and len(page.rows) == 1)

    review = specs[1]
    assert review.title == "Undo the restore of 1 file" and review.kind == "remove"
    assert [row.track for row in review.rows] == [
        "Amber Road.mp3",
        "Amber Road.mp3",
        "Amber Road.mp3",
        "Mix.m3u8",
    ]
    assert review.problems == ("Cobalt Hill.mp3 stays. The file changed.",)
    service.preview_recovery_restore_undo.assert_called_once()
    asked = service.preview_recovery_restore_undo.call_args.kwargs
    assert asked["restore_run_id"] == RUN
    confirmed = service.execute_recovery_restore_undo.call_args.kwargs
    assert confirmed["confirmation_id"] == "c" * 64 and confirmed["synchronize_plex"] is True
    assert "Moved 1 restored file back to the recovery folder" in log(page)
    assert "C:/Music/Cobalt Hill.mp3: The file changed." in log(page)
    assert not page.undo_button.isEnabled()


def test_a_declined_undo_changes_nothing_and_stays_available(qtbot: Any) -> None:
    service = _Service()
    page, specs = _restored(qtbot, service, confirm=lambda spec: spec.kind != "remove")

    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)

    service.execute_recovery_restore_undo.assert_not_called()
    assert service.back and page.undo_button.isEnabled()


def test_an_undo_that_is_not_possible_says_why(qtbot: Any) -> None:
    service = _Service()
    page, specs = _restored(qtbot, service)
    service.plan = {**service.plan, "undoable": [], "confirmation_id": None}

    page.undo_button.click()
    idle(qtbot, page, lambda: "The file changed" in page.message_label.text())

    assert len(specs) == 1 and service.back
    assert "This restore can't be undone now." in page.message_label.text()


def test_the_latest_restore_can_be_undone_after_the_page_was_closed(qtbot: Any) -> None:
    service = _Service()
    service.back = True
    page, specs = open_page(qtbot, service, BackupCompareTool())

    run_menu_action(qtbot, page, "undo_latest")
    idle(qtbot, page, lambda: service.submit_operation_run.called)

    assert len(specs) == 1
    assert "restore_run_id" not in service.preview_recovery_restore_undo.call_args.kwargs
    # A job of its own, so Activity shows its progress and can stop it between songs.
    service.execute_recovery_restore_undo.assert_not_called()
    (operation, arguments), options = service.submit_operation_run.call_args
    assert operation == "library.recovery.restore.undo.execute" and options == {
        "transport": "desktop"
    }
    assert arguments == {
        "restore_run_id": RUN,
        "confirmation_id": "c" * 64,
        "synchronize_plex": True,
    }
    assert operation in _SUBMIT_RUNS  # also while the background server writes
    idle(qtbot, page, lambda: "you can also stop it" in page.message_label.text())


def test_an_undo_job_that_did_not_start_says_the_files_stay() -> None:
    service = _Service()
    service.submit_operation_run.return_value = {}
    tool = BackupCompareTool()
    planned = tool.run_action(service, "undo_latest", (), {})

    outcome = tool.apply_action(service, "undo_latest", planned, Mock())

    assert "could not start" in outcome.message and "stay in the Library" in outcome.message


def test_a_move_that_finishes_at_the_next_start_is_said(qtbot: Any) -> None:
    service = _Service()
    page, _specs = _restored(qtbot, service)
    service.execute_recovery_restore_undo.side_effect = lambda **_options: {
        "status": "partial",
        "moved_to_recovery": [],
        "unfinished": [{"path": SONG, "message": "It finishes at the next start of BeatNeat."}],
        "failed": [],
        "refused": [],
        "problems": [],
    }

    page.undo_button.click()
    idle(qtbot, page, lambda: "next start" in log(page))

    assert "1 file left the Library. BeatNeat finishes its record at the next start." in log(page)
    assert f"{SONG}: It finishes at the next start of BeatNeat." in log(page)


@pytest.mark.parametrize("by_server", [False, True])
def test_songs_that_waited_and_who_must_restart_are_said(qtbot: Any, by_server: bool) -> None:
    service = _Service()
    service.writes_via_server = by_server  # type: ignore[attr-defined]
    page, _specs = _restored(qtbot, service)
    service.execute_recovery_restore_undo.side_effect = lambda **_options: {
        "status": "partial",
        "moved_to_recovery": [],
        "unfinished": [{"path": SONG, "message": "It finishes at the next start."}],
        "failed": [],
        "refused": [],
        "remaining_count": 41,
        "problems": [],
    }

    page.undo_button.click()
    idle(qtbot, page, lambda: "waited" in log(page))

    said = log(page)
    assert (
        "41 more files waited and are still in the Library. Undo again after the restart." in said
    )
    assert ("Restart the background server, not this window," in said) is by_server
    assert ("BeatNeat finishes its record at the next start." in said) is not by_server


def test_a_stopped_undo_says_once_that_files_are_left() -> None:
    from beatneat.ui.backup_compare_tool import _undo_outcome

    said = _undo_outcome({"status": "stopped", "remaining_count": 3}).message

    assert "Undo again for the files that are left." in said and "waited" not in said


@pytest.mark.parametrize("exception", [None, "e" * 64])
def test_unreadable_playlists_and_only_copies_are_said_before_the_undo(
    exception: str | None,
) -> None:
    service = _Service()
    service.plan["only_copy_count"] = 1
    if exception:
        service.plan["playlist_exception_confirmation_id"] = exception
        service.plan["playlist_problems"] = [
            {"path": "C:/Music/Broken.m3u8", "reason": "It can't be read."}
        ]
    planned = BackupCompareTool().run_action(service, "undo_latest", (), {})

    assert planned.spec is not None
    assert "no other copy in the Library" in planned.spec.problems[0]
    assert planned.spec.required_acknowledgement == (LEAVE_PLAYLISTS_UNCHANGED if exception else "")
    assert planned.context.get("playlist_exception_confirmation_id") == exception

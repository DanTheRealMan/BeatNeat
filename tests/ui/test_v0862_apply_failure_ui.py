"""0.8.62: a stopped Apply explains itself in the desktop's banner, Activity and Recent jobs.

Production, 2026-11-29: the notice said "Tag and path transaction failed - No MP3 was changed,
or a committed write requires recovery. Bulk Apply failed and every completed file was restored
from its verified backup." Recent jobs showed only an Error. Now each surface says which file
(by its path inside the library), why, exactly what happened and what to do, and the banner's
Show in Review selects exactly the files it names.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from PySide6.QtCore import QItemSelectionModel

from beatneat.application.apply_failure_text import bulk_failure_message, file_failure_message
from beatneat.application.write_readiness import WriteRefusal, WriteRefusedError
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.main_window import MainWindow
from beatneat.ui.recovery_recheck import RecoveryRecheckRefused
from beatneat.ui.review_apply_controller import _RecordingRefused

NAME = "Library\\Some Artist and Another\\Some Album 1989\\03 A Song.mp3"


def _window(qtbot: object, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory, user_settings=UserSettings(online_lookup_enabled=False))
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _start(window: MainWindow, *, files: int) -> None:
    controller = window.review_apply_controller
    controller._file_workflow_operation_id = uuid4().hex
    controller._file_workflow_scope = f"{files} selected Review files"
    window._record_workflow_activity(
        operation_kind="bulk_apply",
        event_type="STARTED",
        source_path=controller._file_workflow_scope,
        message=f"Preparing one exact Bulk Apply for {files} approved files.",
        operation_id=controller._file_workflow_operation_id,
    )
    controller._file_mutation_action = "bulk_apply"


def test_a_stopped_bulk_apply_says_exactly_what_happened_and_offers_show_in_review(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    _start(window, files=29)
    failing = tmp_path / "Library" / "03 A Song.mp3"
    window.review_apply_controller._failed_apply_paths = (failing,)
    message = bulk_failure_message(
        position=1,
        total=29,
        name=NAME,
        reason="its change no longer matches its approval (its approval writes no genre, but "
        'this Apply would write "BadMusic" as the genre)',
        completed=0,
        compensated=True,
        step="Approve it again in Review.",
    )
    revealed: list[tuple[Path, ...]] = []
    monkeypatch.setattr(window.library_page, "show_paths_in_review", revealed.append)

    window.review_apply_controller._on_file_mutation_failed(message)

    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None and banner.title() == "Bulk Apply stopped"
    # One statement of what happened, never "nothing changed, or a write needs recovery".
    assert banner.text() == message and message.startswith("Nothing was written: Bulk Apply")
    assert "or a committed write requires recovery" not in banner.text()
    (button,) = banner.action_buttons()
    assert button.text() == "Show in Review" and button.objectName() == "applyFailureShowInReview"
    button.click()
    assert revealed == [(failing,)]
    assert window.review_page.review_action_status.text() == (
        "Bulk Apply stopped · the reason is in Activity"
    )
    assert window.review_page.review_action_status.toolTip() == message
    latest = WorkflowActivityEventStore(window._session_factory).list_recent(limit=1)[0]
    assert (latest.event_type, latest.message) == ("FAILED", message)

    # Recent jobs: the row counts the error and its reason shows under the table.
    controller = window.job_surface_controller
    controller.refresh_job_drawer()
    row = next(
        index
        for index in range(controller.job_model.rowCount())
        if controller.job_model.item(index, 0).text().startswith("Bulk Apply")
    )
    assert controller.job_model.item(row, 3).text() == "1"
    assert controller.job_model.item(row, 1).toolTip() == message
    controller.job_table.selectionModel().select(
        controller.job_model.index(row, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert controller.job_detail_label.text() == message
    assert not controller.job_detail_label.isHidden()
    controller.job_table.clearSelection()
    assert controller.job_detail_label.isHidden()


def test_an_unexplained_failure_keeps_the_careful_wording(qtbot: object, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    _start(window, files=2)

    window.review_apply_controller._on_file_mutation_failed("database is locked")

    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None and banner.title() == "Bulk Apply stopped"
    assert banner.text() == (
        "database is locked\n\nCheck Activity to see which files changed before you try again."
    )


@pytest.mark.parametrize("unrelated", [False, True])
def test_a_stale_recording_recheck_cannot_hide_another_failure(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unrelated: bool
) -> None:
    window = _window(qtbot, tmp_path)
    _start(window, files=2)
    controller = window.review_apply_controller

    def refuse(*_args: object) -> None:
        if unrelated:
            raise OSError("unrelated disk error")
        raise WriteRefusedError(tmp_path / "Song.mp3", WriteRefusal("source_changed", "Changed."))

    monkeypatch.setattr("beatneat.ui.review_apply_controller.recheck_confirmed_recordings", refuse)
    check = controller._recovery_recheck(
        tmp_path,
        planned_file_count=2,
        planned_bytes=100,
        confirmed=None,
        reservation=None,
        paths=(),
        manifests=(),
    )
    if unrelated:
        with pytest.raises(RecoveryRecheckRefused) as failed:
            check()
        message = str(failed.value)
    else:
        with pytest.raises(_RecordingRefused, match=r"Song\.mp3") as refusal:
            check()
        _start(window, files=2)
        current = controller._file_workflow_operation_id
        controller._on_file_mutation_finished(refusal.value.blocked)
        assert current and controller._file_workflow_operation_id == current
        message = "unrelated disk error"
    controller._on_file_mutation_failed(message)
    banner = window.banners.banner("problem:Bulk Apply stopped")
    assert banner is not None and "unrelated disk error" in banner.text()
    latest = WorkflowActivityEventStore(window._session_factory).list_recent(limit=1)[0]
    assert latest.event_type == "FAILED"


class _Failure(OSError):
    pass


# T0998 finding 3: "Apply stopped" and "Bulk Apply stopped" say nothing "failed", so the banner
# took the warning tone from its title's words: Needs you did not count it as a failure and the
# failure corner message never showed, even for a write that needs recovery.
STOPPED = {
    "nothing written": (
        "bulk_apply",
        "Bulk Apply stopped",
        bulk_failure_message(
            position=1,
            total=29,
            name=NAME,
            reason="its change no longer matches its approval",
            completed=0,
            compensated=True,
            step="Approve it again in Review.",
        ),
    ),
    "batch needs recovery": (
        "bulk_apply",
        "Bulk Apply stopped",
        bulk_failure_message(
            position=3,
            total=32,
            name=NAME,
            reason="the file system refused a step of the write",
            completed=2,
            compensated=False,
            step="Restart BeatNeat to run recovery.",
        ),
    ),
    "one file needs recovery": (
        "apply",
        "Apply stopped",
        file_failure_message(
            _Failure("synthetic promotion failure"), name="03 A Song.mp3", recovery_required=True
        ),
    ),
    "unexplained": ("bulk_apply", "Bulk Apply stopped", "database is locked"),
}


@pytest.mark.parametrize("case", STOPPED, ids=list(STOPPED))
def test_every_stopped_apply_is_a_failure_in_needs_you(
    qtbot: object, tmp_path: Path, case: str
) -> None:
    action, title, message = STOPPED[case]
    window = _window(qtbot, tmp_path)
    _start(window, files=2)
    window.review_apply_controller._file_mutation_action = action
    reported: list[tuple[object, ...]] = []
    window.needs_you.failures_appeared.connect(reported.append)

    window.review_apply_controller._on_file_mutation_failed(message)

    banner = window.banners.banner(f"problem:{title}")
    assert banner is not None and banner.title() == title
    assert banner.tone == "danger"  # the outcome decides, not the title's words
    assert title in window.needs_you.failure_items().values()
    assert [item.title for items in reported for item in items] == [title]


def test_home_s_row_for_a_stopped_apply_carries_show_in_review_at_once(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """T0998 finding 5: the banner was published first and gained Show in Review afterwards, in
    place, so Home's Configuration and health row (a copy of the banner's first action) had no
    button until the next status refresh."""

    window = _window(qtbot, tmp_path)
    _start(window, files=29)
    failing = tmp_path / "Library" / "03 A Song.mp3"
    window.review_apply_controller._failed_apply_paths = (failing,)
    message = STOPPED["nothing written"][2]
    revealed: list[tuple[Path, ...]] = []
    monkeypatch.setattr(window.library_page, "show_paths_in_review", revealed.append)

    window.review_apply_controller._on_file_mutation_failed(message)

    (row,) = (row for row in window.needs_you.rows() if row.label == "Bulk Apply stopped")
    assert row.action == "Show in Review"
    assert row.banner == "problem:Bulk Apply stopped" and row.destination.endswith(row.banner)
    assert row.failing

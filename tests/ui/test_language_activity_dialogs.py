"""Activity uses stable IDs and verified receipts in every draft."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_sidecar_settlement import _entry, _preview

from beatneat.application.saved_covers import SavedCover
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import activity_wiring
from beatneat.ui.activity_jobs import blocked_words
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace
from beatneat.ui.album_picture_undo import picture_review
from beatneat.ui.plex_nfo_dialog import sidecar_undo_spec
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.shell_wiring import ShellWiring
from beatneat.ui.sidecar_settlement_dialog import SidecarSettlementDialog, checked_preview


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_a_cover_completion_cannot_replace_another_notice_with_the_same_text(
    qtbot: Any, lang: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with using_catalog(load_catalog(lang)):
        page = ActivityWorkspace(QWidget(), ActivityCallbacks(*(Mock() for _ in range(8))))
        qtbot.addWidget(page)
        controller = Mock()
        controller.workspace = page
        controller._closed = controller._covers_runner.busy = False
        window = controller._window
        window.shell.undo_blocked_reason.return_value = ""
        window.writer_lease_controller.tool_server_connected.return_value = False
        window.writer_lease_controller.server_click.return_value = False
        window.artwork_apply_controller.window_writes.return_value = True
        saved = SavedCover("decision", 12, Path("Example/song.mp3"), "candidate", "b" * 64, {})
        controller._owed_covers = (saved,)
        monkeypatch.setattr(activity_wiring, "confirm_write", lambda *_: True)

        activity_wiring.ActivityController.write_saved_covers(controller)
        running = page.status_label.text()
        assert running
        page.show_notice(running)
        activity_wiring.ActivityController.local_covers_finished(controller, (saved,), "old result")
        assert not controller._local_cover_ids
        assert page.status_label.text() == running and "confirmed cover" not in running

        activity_wiring.ActivityController.write_saved_covers(controller)
        activity_wiring.ActivityController.local_covers_finished(controller, (saved,), "new result")
        assert page.status_label.text() == "new result"


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_busy_reasons_name_the_correct_operation(lang: str) -> None:
    shell = Mock()
    window = shell._window
    for safe, busy, writing in ((True, False, False), (False, True, False), (False, False, True)):
        window._safe_mode = safe
        window._has_active_job.return_value = busy
        window.tools_workspace.writing = writing
        english = ShellWiring.undo_blocked_reason(shell)
        with using_catalog(load_catalog(lang)):
            assert ShellWiring.undo_blocked_reason(shell) == english
            undo = blocked_words(english)
            covers = blocked_words(english, covers=True)
            assert undo and undo != english
            assert covers and covers != undo and "Writing the covers" not in covers
    window.tools_workspace.writing = False
    assert ShellWiring.undo_blocked_reason(shell) == ""


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_sidecar_comparison_keeps_verified_choices_and_times(qtbot: Any, lang: str) -> None:
    original = _preview()
    compared = deepcopy(original)
    compared["current"]["size_bytes"] = 12345
    compared["earlier"]["size_bytes"] = 1
    with using_catalog(load_catalog(lang)):
        preview = checked_preview(_entry(), compared)
        dialog = SidecarSettlementDialog(None, preview)
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() != "Settle this"
        assert dialog.keep_button.text() != original["choices"][0]["label"]
        assert dialog.restore_button.text() != original["choices"][1]["label"]
        labels = "\n".join(label.text() for label in dialog.findChildren(QLabel))
        assert QLocale(lang).toString(12.3, "f", 1) + " KB" in labels
        assert "1 bytes" not in labels and "folder.jpg" in labels
        assert original["target"] in labels and original["recovery_folder"] in labels
        assert dialog.details.toPlainText() == original["details"]
        assert original["choices"] == preview["choices"]
        dialog.restore_button.click()
        assert dialog.choice == "restore"
        forged = deepcopy(preview)
        forged["choices"][0]["label"] = dialog.keep_button.text()
        with pytest.raises(ValueError):
            checked_preview(_entry(), forged)
        undo = sidecar_undo_spec("Example {n}")
        assert undo.scope == "Example {n}" and "sidecar write" not in undo.confirm_label


def test_sidecar_one_byte(qtbot: Any) -> None:
    preview = _preview()
    preview["current"]["size_bytes"] = 1
    dialog = SidecarSettlementDialog(None, checked_preview(_entry(), preview))
    qtbot.addWidget(dialog)
    labels = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "1 byte · " in labels and "2.05 KB · " in labels


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_picture_and_trim_results_use_receipt_ids_and_preserve_errors(lang: str) -> None:
    expected = {"one": "Example/Album {n}/folder.jpg"}
    data = {
        "group_id": "group",
        "confirmation_id": "confirmation",
        "count": 1,
        "total": 1,
        "items": [{"operation_id": "one", "target": expected["one"], "album": "Album {n}"}],
        "skipped": [],
        "status": "ready",
    }
    receipt = {
        "group_id": "group",
        "status": "undone",
        "operation_ids": ["one"],
        "done_count": 1,
        "total": 1,
        "problems": [],
    }
    with using_catalog(load_catalog(lang)):
        review = picture_review("group", expected, data)
        assert review.confirmation == "confirmation" and review.operations == ("one",)
        assert review.spec.rows[0].track == "Album {n}"
        assert review.spec.rows[0].tooltip == expected["one"]
        assert review.spec.title != "Undo 1 picture"
        assert "Undid" not in review.result(receipt)
        with pytest.raises(ValueError):
            review.result({**receipt, "operation_ids": ["wrong"]})
        result = undo_result(
            {"results": [{"state": "UNDONE"}, {"state": "other", "error": "x {n}."}]}
        )
        assert (result.back, result.left) == (1, 1)
        assert "x {n}." in result.words and "1 song" not in result.words


def test_day_headings_keep_identity_when_accessibility_name_changes(qtbot: Any) -> None:
    from datetime import UTC, datetime

    from beatneat.application.activity_feed import ActivityEntry

    now = datetime.now(UTC)
    entry = ActivityEntry("file", "write", (), "Title", "Detail", now, now)
    with using_catalog(load_catalog("fr")):
        page = ActivityWorkspace(QWidget(), ActivityCallbacks(*(Mock() for _ in range(8))))
        qtbot.addWidget(page)
        page.set_feed([entry], now, total_rows=1)
        heading = page.findChild(QLabel, "activityDayHeading")
        heading.setAccessibleName("Reader detail")
        page.set_feed([entry], now, total_rows=1, in_place=True)
        assert heading.parentWidget().layout().indexOf(heading) >= 0


@pytest.mark.parametrize("lang", ["en", "de", "fr", "es"])
def test_strip_retry_leaves_an_unrelated_identical_status_alone(qtbot: Any, lang: str) -> None:
    from beatneat.ui.activity_strip import StripStatusLabel
    from beatneat.ui.table_widgets import LAYOUT_SAVE_NOTICE

    with using_catalog(load_catalog(lang)):
        label = StripStatusLabel("running")
        qtbot.addWidget(label)
        label.layout_save_changed(True)
        failure = label.text()
        assert (failure == LAYOUT_SAVE_NOTICE) == (lang == "en")
        label.setText(failure)
        label.layout_save_changed(False)
        assert label.text() == failure
        label.layout_save_changed(True)
        label.layout_save_changed(False)
        assert label.text() != failure and (label.text() == "List layouts saved.") == (lang == "en")
        label.layout_save_changed(True)
        label.clear()
        label.layout_save_changed(False)
        assert label.text() == ""


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_strip_names_recovered_work_and_waiting_jobs_without_changing_close(lang: str) -> None:
    from beatneat.ui.main_window import MainWindow

    window = Mock()
    window._user_settings.automatic_fingerprinting = False
    with using_catalog(load_catalog(lang)):
        MainWindow.resume_recovered_jobs(window, 12345)
        line = window.status_label.setText.call_args.args[0]
        assert "Recovered" not in line and QLocale(lang).toString(12345) in line

        job, event = Mock(), Mock()
        job.closing_status = "Cancelling before exit..."
        job.leave_unconfirmed_preview.return_value = False
        job.running.return_value = True
        job.cancels_on_close = True
        assert MainWindow._refuse_close_for(window, job, event)
        event.ignore.assert_called_once()
        job.request_cancel.assert_called_once()
        assert window.status_label.setText.call_args.args[0] != job.closing_status
        job.closing_status = "Externally supplied {n}"
        assert MainWindow._refuse_close_for(window, job, event)
        assert window.status_label.setText.call_args.args[0] == job.closing_status


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
@pytest.mark.parametrize(
    ("source", "undo"),
    [
        ("tag-editor", "library.tags.undo"),
        ("mood-tags", "library.mood.batch.undo"),
        ("tempo-key-tags", "library.tempo_key.batch.undo"),
    ],
)
def test_history_shows_partial_undo_in_the_selected_language(
    lang: str, source: str, undo: str
) -> None:
    from datetime import UTC, datetime, timedelta

    from beatneat.application.activity_feed import (
        _ChunkRuns,
        _fold_chunk_runs,
        entry_for_change,
    )
    from beatneat.application.home_overview import RecentChange
    from beatneat.db.bulk_write_runs import FILE_RUNS, FillGroup
    from beatneat.domain.identification import TAG_EDITOR_WRITE_PROVIDER
    from beatneat.ui import review_messages as msg
    from beatneat.ui.activity_labels import entry_words

    now = datetime.now(UTC)
    entries = []
    for operation, done in (("first", False), ("second", True)):
        change = RecentChange(
            "tags",
            False,
            "file",
            (operation,),
            1,
            0,
            now,
            now,
            undone=done,
            source=source,
        )
        entries.append(entry_for_change(change))
        now += timedelta(seconds=1)
    groups = {"first": "run", "second": "run"}
    editor = source == TAG_EDITOR_WRITE_PROVIDER
    fill = FillGroup(2, True, 1) if editor else FillGroup(2, True, 1, source)
    assert fill.provider in FILE_RUNS
    with using_catalog(load_catalog(lang)):
        for fills in ({}, {"run": fill}) if editor else ({"run": fill},):
            (entry,) = _fold_chunk_runs(entries, _ChunkRuns(of=groups, fills=fills))
            words = " ".join(entry_words(entry))
            assert msg.ACTIVITY_GROUP_BACK(n=1) in words
            assert msg.HOME_LATER_UNDONE() not in words
            assert entry.undo_operation == undo


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_grouped_review_undo_progress_and_refusal_stay_visible(lang: str) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime

    from beatneat.application.activity_feed import (
        _review_undo_rows,
        entry_document,
        entry_for_change,
    )
    from beatneat.application.home_overview import RecentChange
    from beatneat.ui.activity_labels import entry_words

    now = datetime.now(UTC)
    original = entry_for_change(RecentChange("tags", False, "file", ("a", "b"), 2, 0, now, now))
    row = replace(original, batch_undo_operation_id="activity-group")
    (partial,) = _review_undo_rows(Mock(), [row], Mock(put_back={"a"}, backups={}))
    (complete,) = _review_undo_rows(Mock(), [row], Mock(put_back={"a", "b"}, backups={}))
    recorded = entry_document(complete)
    assert "1 already put back" in partial.title
    assert complete.batch_undo_blocked is not None
    with using_catalog(load_catalog(lang)):
        title, detail = entry_words(partial)
        assert "1" in title and "already put back" not in title
        assert entry_words(complete)[1] != detail
        assert complete.batch_undo_blocked not in entry_words(complete)[1]
        assert entry_document(complete) == recorded

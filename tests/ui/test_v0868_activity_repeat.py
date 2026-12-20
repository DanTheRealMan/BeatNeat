"""0.8.68 (T0868-REPEATS): opening Activity again repeats no work that nothing asked for.

Opened again, Activity took 1.4 to 2 times as long in 0.8.67 as in 0.8.66. The page itself cost
the same. Its visit also reads the journal behind it on a worker thread, and that read began at
the moment the window drew the page: both run Python, so the drawing waited for the interpreter
lock (35 ms instead of 15). And when the journal arrived, the window built every row of its
tables again, the same rows as before.

These tests count the work, not the time: whether the read begins before the window has drawn,
and how many rows are built again. Everything here is synthetic.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import beatneat.ui.history_controller as history_module
from beatneat.application import gui_yield
from beatneat.application.recovery_attention import RecoveryAttentionReport
from beatneat.config import UserSettings
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEvent
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEvent
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEvent
from beatneat.db.filename_rename_repository import FilenameRenameEvent
from beatneat.db.review_repository import ReviewDecisionRecord
from beatneat.db.workflow_activity_repository import WorkflowActivityEvent
from beatneat.ui.main_window import MainWindow

_WAIT_MS = 30_000
_AT = datetime(2026, 12, 14, 8, 0, tzinfo=UTC)
_MODELS = {
    "operations": "operation_history_model",
    "artwork": "artwork_transaction_model",
    "files": "file_transaction_model",
    "filenames": "filename_transaction_model",
    "bulk": "bulk_file_transaction_model",
    "decisions": "review_history_model",
}


def _decision(index: int) -> ReviewDecisionRecord:
    return ReviewDecisionRecord(
        id=f"decision-{index}",
        batch_id=f"batch-{index}",
        inventory_record_id=index,
        candidate_id=f"candidate-{index}",
        path=Path(f"song-{index}.mp3"),
        decision="approved",
        reason=None,
        provider="Synthetic",
        provider_recording_id=None,
        provider_release_id=None,
        proposed_title=f"Title {index}",
        proposed_artist="Synthetic artist",
        proposed_album=None,
        confidence_score=0.9,
        decided_at=_AT,
    )


class _Journal:
    """What each part of the journal reads: one row a table, replaced by a test as it likes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reads: list[str] = []
        event: dict[str, Any] = {
            "sequence": 1,
            "operation_id": "operation-1",
            "event_index": 0,
            "parent_operation_id": None,
            "occurred_at": _AT,
        }
        self.parts: dict[str, Any] = {
            "recovery": RecoveryAttentionReport(()),
            "operations": (
                (),
                (
                    WorkflowActivityEvent(
                        sequence=1,
                        operation_id="operation-1",
                        event_index=0,
                        operation_kind="research",
                        event_type="COMPLETED",  # type: ignore[arg-type]
                        source_path="song-1.mp3",
                        message="Synthetic",
                        occurred_at=_AT,
                    ),
                ),
            ),
            "artwork": (
                ArtworkTransactionEvent(
                    **event,
                    transaction_kind="artwork_apply",  # type: ignore[arg-type]
                    event_type="COMMITTED",
                    payload={"source_path": "song-1.mp3"},
                ),
            ),
            "files": (
                FileTransactionEvent(
                    **event,
                    transaction_kind="file_apply",  # type: ignore[arg-type]
                    event_type="COMMITTED",
                    payload={"source": "song-1.mp3", "target": "song-1.mp3"},
                ),
            ),
            "filenames": (
                (
                    FilenameRenameEvent(
                        **event,
                        transaction_kind="filename_apply",  # type: ignore[arg-type]
                        event_type="COMMITTED",
                        payload={"member_count": 1},
                    ),
                ),
                False,
            ),
            "bulk": (
                BulkFileTransactionEvent(
                    **event,
                    transaction_kind="bulk_apply",  # type: ignore[arg-type]
                    event_type="COMMITTED",
                    payload={"member_count": 2, "album_review": True},
                ),
            ),
            "decisions": history_module._DecisionHistoryPage(
                offset=0,
                snapshot_total=1,
                snapshot_max_sequence=1,
                newer_count=0,
                decisions=(_decision(1),),
            ),
        }
        for part, name in (
            ("recovery", "_read_recovery_attention"),
            ("operations", "_read_operation_events"),
            ("artwork", "_read_artwork_events"),
            ("files", "_read_file_events"),
            ("filenames", "_read_filename_events"),
            ("bulk", "_read_bulk_events"),
            ("decisions", "_read_decision_page"),
        ):
            monkeypatch.setattr(history_module, name, self._reader(part))

    def _reader(self, part: str) -> Any:
        def read(_read: object) -> Any:
            self.reads.append(part)
            return self.parts[part]

        return read


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> _Journal:
    return _Journal(monkeypatch)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, journal: _Journal) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    window.history_controller.reload_all_history()
    _settled(qtbot, window)
    assert {part: _rows(window, part) for part in _MODELS} == dict.fromkeys(_MODELS, 1)
    journal.reads.clear()
    return window


def _settled(qtbot: Any, window: MainWindow) -> None:
    history = window.history_controller
    qtbot.waitUntil(
        lambda: not history._history_runner.busy and not history._history_parts_wanted,
        timeout=_WAIT_MS,
    )
    qtbot.wait(20)


def _model(window: MainWindow, part: str) -> Any:
    return getattr(window.history_controller, _MODELS[part])


def _rows(window: MainWindow, part: str) -> int:
    return int(_model(window, part).rowCount())


def _count_built_rows(window: MainWindow) -> dict[str, int]:
    built: dict[str, int] = {}

    def follow(part: str) -> None:
        _model(window, part).rowsInserted.connect(
            lambda _parent, first, last: built.__setitem__(
                part, built.get(part, 0) + last - first + 1
            )
        )

    for part in _MODELS:
        follow(part)
    return built


@pytest.fixture
def busy_window() -> Iterator[None]:
    """The window's thread handles events and has not drawn the page yet."""

    gui_yield.track(threading.get_ident())
    gui_yield.set_gui_busy(True)
    try:
        yield
    finally:
        gui_yield.stop_tracking()


def test_the_journal_is_read_once_the_window_has_drawn_the_page(
    qtbot: Any,
    window: MainWindow,
    journal: _Journal,
    busy_window: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gui_yield, "MAX_DRAWING_SECONDS", 30.0, raising=False)

    window.history_controller.reload_all_history()
    time.sleep(0.3)  # the window still draws; the worker has long started
    assert journal.reads == []

    gui_yield.set_gui_busy(False)
    _settled(qtbot, window)
    assert sorted(journal.reads) == sorted(("recovery", *_MODELS))


def test_a_window_that_stays_busy_still_gets_its_journal(
    qtbot: Any,
    window: MainWindow,
    journal: _Journal,
    busy_window: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gui_yield, "MAX_DRAWING_SECONDS", 0.05, raising=False)

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert sorted(journal.reads) == sorted(("recovery", *_MODELS))


def test_an_unchanged_journal_builds_no_row_again(
    qtbot: Any, window: MainWindow, journal: _Journal
) -> None:
    built = _count_built_rows(window)

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert sorted(journal.reads) == sorted(("recovery", *_MODELS))  # read again, as before
    assert built == {}


def test_a_changed_table_is_built_and_the_others_stay(
    qtbot: Any, window: MainWindow, journal: _Journal
) -> None:
    first = journal.parts["files"][0]
    journal.parts["files"] = (replace(first, sequence=2, event_type="RECOVERY_REQUIRED"), first)
    built = _count_built_rows(window)

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert built == {"files": 2}
    assert _model(window, "files").item(0, 0).text() == "RECOVERY REQUIRED"
    assert window.history_controller.file_transaction_status.text() == (
        "Latest 2 managed tag/path transaction events · 1 requires attention"
    )


def test_a_table_that_was_emptied_shows_its_rows_when_they_come_back(
    qtbot: Any, window: MainWindow, journal: _Journal
) -> None:
    events = journal.parts["artwork"]
    for shown, text in (
        ((), "No artwork transactions recorded"),
        (events, "Latest 1 artwork transaction event"),
    ):
        journal.parts["artwork"] = shown
        window.history_controller.reload_all_history()
        _settled(qtbot, window)
        assert _rows(window, "artwork") == len(shown)
        assert window.history_controller.artwork_transaction_status.text() == text


def test_the_undo_date_of_an_album_follows_the_retention_setting(
    qtbot: Any, window: MainWindow
) -> None:
    before = _model(window, "bulk").item(0, 6).text()
    settings = window._user_settings
    window._user_settings = settings.model_copy(
        update={"backup_retention_days": settings.backup_retention_days + 5}
    )

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert _model(window, "bulk").item(0, 6).text() != before


def test_newer_decisions_are_named_although_the_page_shows_the_same_rows(
    qtbot: Any, window: MainWindow, journal: _Journal
) -> None:
    built = _count_built_rows(window)
    journal.parts["decisions"] = replace(journal.parts["decisions"], newer_count=3)

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert built == {}
    assert window.history_controller.review_history_status.text() == (
        "1-1 of 1 decision · 3 newer; return to first page to refresh"
    )


def test_the_undo_button_of_renames_follows_although_the_rows_stay(
    qtbot: Any, window: MainWindow, journal: _Journal
) -> None:
    button = window.history_controller.undo_filename_transaction_button
    assert not button.isEnabled()
    journal.parts["filenames"] = (journal.parts["filenames"][0], True)
    built = _count_built_rows(window)

    window.history_controller.reload_all_history()
    _settled(qtbot, window)

    assert built == {}
    assert button.isEnabled()


def test_one_event_and_multiple_recovery_notices(window: MainWindow, journal: _Journal) -> None:
    history = window.history_controller
    assert [
        status.text()
        for status in (
            history.artwork_transaction_status,
            history.file_transaction_status,
            history.filename_transaction_status,
            history.bulk_file_transaction_status,
        )
    ] == [
        "Latest 1 artwork transaction event",
        "Latest 1 managed tag/path transaction event",
        "Latest 1 filename transaction event",
        "Latest 1 Bulk Apply/Undo transaction event",
    ]
    events = tuple(
        replace(journal.parts["files"][0], sequence=n, event_type="RECOVERY_REQUIRED")
        for n in (1, 2)
    )
    history._render_file_transaction_history(events)
    assert history.file_transaction_status.text().endswith(" · 2 require attention")


def test_one_blocked_reconciliation_and_one_item_needing_review(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.recovery_attention import (
        RecoveryAttentionService,
        RecoveryReconciliationItem,
        RecoveryReconciliationResult,
    )

    result = RecoveryReconciliationResult(
        (
            RecoveryReconciliationItem("a", "file", "blocked", "example"),
            RecoveryReconciliationItem("b", "file", "review_required", "example"),
        )
    )
    monkeypatch.setattr(
        RecoveryAttentionService, "reconcile_inventory", lambda *_args, **_kwargs: result
    )
    warnings = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, text: warnings.append(text)
    )
    window.history_controller._reconcile_recovery_attention(("a", "b"))
    assert warnings == [
        "Reconciled 0 items; 1 remains blocked; 1 requires Review. No media write was attempted."
    ]

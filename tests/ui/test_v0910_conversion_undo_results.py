"""A settled failed write is not an Undo. A stopped selection still has work left."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock, Mock

import pytest
from tests.ui.test_v0859_activity_conversion_undo import (
    CONVERT_RUN,
    CONVERTED,
    FIRST,
    _row,
    _seed,
    _write,
)
from tests.ui.test_v0859_activity_conversion_undo import session_factory as session_factory

from beatneat.application.format_conversion_transactions import INTERRUPTED, was_interrupted
from beatneat.automation import format_conversion_operations as ops
from beatneat.db.plex_repair_journal import NewJournalEvent
from beatneat.ui import format_conversion_page as ui
from beatneat.ui.activity_wiring import ActivityController
from beatneat.ui.home_activity import row_detail, state_word, verified


@pytest.mark.parametrize("state", ["UNDONE", "FAILED", "lost"])
def test_cancel_between_files_reports_only_real_undos(state):
    rows = [
        ui.FileRow(f"{i}.flac", f"{i}.mp3", "done", operation=str(i), item={"retire_source": True})
        for i in range(3)
    ]
    page = Mock(_closed=False, _rows=rows, _work=Mock(busy=False))
    page._runs_now.return_value = page._paused.return_value = False
    page._confirm.return_value = True
    ui.FormatConversionPage._undo(page, rows)
    service = Mock()
    message = "BeatNeat did not change the original."
    page._journal.return_value = {
        "files": [{"scope": "2.flac", "id": "2", "state": "FAILED", "message": message}]
    }

    def request(*args):
        page._step.asked = lambda: True
        if state == "lost":
            raise ValueError("Stopped")
        return {"state": state, "message": message}

    service.invoke = request
    result = page._followed.call_args.args[1](service, lambda *_: None)
    ui.FormatConversionPage._undone(page, result)
    said, tone, _ = page.say.call_args.args
    assert tone != "ok"
    assert "2 files are still converted" in said
    assert ("1 conversion undone" in said) == (state == "UNDONE")
    assert page._rows[-1].state == ("undone" if state == "UNDONE" else "failed")
    assert [row.operation for row in page._rows] == ["0", "1", ""]


def test_home_and_activity_report_a_partial_conversion_undo(session_factory):
    journal = _seed(session_factory)
    path = "Second.wav"
    other = "e" * 32
    _write(journal, other, CONVERT_RUN, path, "Second.flac", leveling=False)
    journal.append_many(
        (
            NewJournalEvent(other, "UNDO_STARTED", CONVERT_RUN, path, "Started", None),
            NewJournalEvent(other, "UNDONE", CONVERT_RUN, path, "Back", None),
        )
    )
    from beatneat.application.activity_feed import read_home_activity

    row = _row(session_factory, CONVERT_RUN)
    home = next(item for item in read_home_activity(session_factory).entries if item.key == row.key)
    assert not verified(home) and home.outcome == row.outcome
    assert not verified(row)
    # The conversion itself ended: the row stays among the changes of files.
    assert row.outcome == "done" and row.count == 1 and "file_changes" in row.filters
    assert state_word(row) == ""
    assert "1 undone since" in row_detail(row)
    controller = Mock(_closed=False, _undo_entry=replace(row, undo_operation_id=CONVERTED))
    controller._plex_after.return_value = ("", None)
    ActivityController._on_tool_undone(
        controller, "library.convert_formats.undo", {"state": "FAILED", "message": "Stopped"}
    )
    controller._window.tools_wiring.undone_in_activity.assert_not_called()
    controller._window.shell.announce.assert_not_called()


def _entry(state):
    now = datetime.now(UTC)
    return ops.JournalEntry(
        FIRST,
        CONVERT_RUN,
        "Song.wav",
        state,
        "Stopped",
        now,
        now,
        {"target": "Song.flac", "retire_source": False, "enter_library": False},
        {},
        4,
    )


@pytest.mark.parametrize("state", ["UNDONE", "FAILED", "UNDO_FAILED"])
def test_service_reports_only_actual_undos(state, monkeypatch):
    transaction = Mock()
    transaction.journal.entry.return_value = _entry("STAGED")
    transaction.undo.return_value = _entry(state)
    transaction.playlists.swaps.return_value.edits = ()
    monkeypatch.setattr(ops, "FormatConversionTransactions", lambda _: transaction)
    operation = ops.FormatConversionOperations(MagicMock())
    result = operation.undo(FIRST)
    assert result["undone_count"] == int(state == "UNDONE")
    assert result["complete"] == (state == "UNDONE")
    transaction.journal.entry.return_value = _entry("UNDONE")
    assert operation.undo(FIRST)["undone_count"] == 0
    transaction.undo.assert_called_once()


def test_retry_follows_the_journal_code_and_reads_older_receipts():
    old = replace(_entry("FAILED"), message=INTERRUPTED)
    assert was_interrupted(old)
    assert not was_interrupted(replace(old, outcome={"settlement": "cancelled"}))
    assert not was_interrupted(replace(old, outcome={"settlement": None}))
    assert was_interrupted(replace(_entry("FAILED"), outcome={"settlement": "interrupted"}))

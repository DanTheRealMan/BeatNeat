"""0.9.9: what Activity and the two tools say about a file that stopped in the middle of its
conversion, or of its Undo: never "Converted" or "running", with the full path of the original."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QPlainTextEdit

from beatneat.application import activity_feed
from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.format_conversion_transactions import NEW_STAYS, SONG_AWAY
from beatneat.db import format_conversion_repository
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.ui.audio_leveling_page import AudioLevelingPage
from beatneat.ui.format_conversion_page import FormatConversionPage

ENTRY, RUN = "e" * 32, "d" * 32
SOURCE = "M:\\Music\\Paper Boats\\Paper Boats.wav"
# Longer than the 160 characters of a short sentence.
BACKUP = "R:\\" + "Recovery of many conversions\\" * 6 + "Paper Boats.wav"
TOLD = f'Neither file is at its place. The original is at "{BACKUP}". Copy it back yourself.'


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _write(factory: SessionFactory, *states: str, away: bool = False) -> None:
    started = {"target": SOURCE.replace(".wav", ".flac"), "backup": BACKUP}
    events = [NewJournalEvent(ENTRY, "STARTED", RUN, SOURCE, "Started.", started)]
    for state in states:
        stopped = state in {"RECOVERY_REQUIRED", "UNDO_FAILED"}
        details = {SONG_AWAY: True} if away and state == states[-1] else None
        message = TOLD if stopped else f"{state.capitalize()}."
        events.append(NewJournalEvent(ENTRY, state, RUN, SOURCE, message, details))
    RepairJournal(factory, FORMAT_CONVERSION_SPEC).append_many(tuple(events))


_UNDO = ("STAGED", "COMMITTED", "UNDO_STARTED")


@pytest.mark.parametrize(
    ("states", "away"),
    [
        (("STAGED",), False),
        (("STAGED", "RECOVERY_REQUIRED"), False),
        ((*_UNDO, "UNDO_FAILED"), True),
        (_UNDO, False),
    ],
    ids=["the drive is away", "a file is in the way", "the Undo failed", "the Undo waits"],
)
def test_a_file_that_stopped_in_the_middle_says_where_its_original_is(
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    states: tuple[str, ...],
    away: bool,
) -> None:
    _write(session_factory, *states, away=away)
    monkeypatch.setattr(activity_feed, "_UNDO_TAKES", timedelta(0))

    (entry,) = read_activity(session_factory).entries

    assert (entry.title, entry.outcome) == ("Conversion to FLAC was interrupted", "interrupted")
    assert f'"{BACKUP}"' in entry.tracks[0].detail
    detail = read_activity_detail(session_factory, entry)
    assert f'"{BACKUP}"' in detail.tracks[0].detail
    assert [item.operation_id for item in detail.undo_items] == [ENTRY]


def test_a_file_that_is_being_written_is_running(
    session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(session_factory, "STAGED")
    monkeypatch.setattr(
        format_conversion_repository, "active_runs", lambda _factory, runs: frozenset(runs)
    )
    (entry,) = read_activity(session_factory).entries
    assert (entry.title, entry.outcome) == ("Conversion to FLAC running", "running")
    assert entry.tracks[0].detail == "Staged"
    assert not read_activity_detail(session_factory, entry).undo_items


@pytest.mark.parametrize("states", [_UNDO, (*_UNDO, "UNDO_FAILED")], ids=["at work", "refused"])
def test_a_file_whose_new_copy_is_still_there_reads_converted(
    session_factory: SessionFactory, states: tuple[str, ...]
) -> None:
    _write(session_factory, *states)
    (entry,) = read_activity(session_factory).entries
    assert (entry.title, entry.outcome) == ("Converted 1 file to FLAC", "done")
    assert entry.at <= datetime.now(UTC)


def _item(state: str, message: str) -> dict[str, Any]:
    return {
        "id": ENTRY,
        "operation_id": ENTRY,
        "scope": SOURCE,
        "state": state,
        "message": message,
    }


def _shown(page: Any) -> tuple[str, ...]:
    model = page.receipts.model()
    return tuple(str(model.index(0, column).data()) for column in range(model.columnCount()))


@pytest.mark.parametrize("make", [FormatConversionPage, AudioLevelingPage])
@pytest.mark.parametrize("state", ["STAGED", "RECOVERY_REQUIRED", "UNDO_STARTED", "UNDO_FAILED"])
def test_the_page_offers_undo_for_a_file_that_stopped_in_the_middle(
    qtbot: Any, make: Callable[..., Any], state: str
) -> None:
    module = __import__(make.__module__, fromlist=["_receipt_row"])
    page = make(lambda: SimpleNamespace(), confirm=lambda *_: True)
    qtbot.addWidget(page)
    page.pages.setCurrentIndex(4)
    items = [_item(state, TOLD)]
    run = {"status": "completed", "run_id": RUN, "result": {"items": items, "total": 1}}
    with qtbot.waitSignal(page.wrote, raising=False, timeout=100):
        page._finished("run", (None, run, [module._receipt_row(items[0])]))
    assert BACKUP in " ".join(_shown(page)) and "Recovery needed" in _shown(page)
    assert "0" in page.status.text()  # nothing of it counts as converted
    assert page._undo_ids == (ENTRY,)

    # An Undo that stops again says so in the row, and it can be tried again.
    page._pending_undo = 0
    page._finished("undo", (None, _item("UNDO_FAILED", TOLD) | {"undo_row": 0}, []))
    assert "Recovery needed" in _shown(page) and page._undo_ids == (ENTRY,)

    # A conversion that never got into place is taken back; an Undo is done.
    for done in ("FAILED", "UNDONE"):
        page._undo_ids, page._pending_undo = (ENTRY,), 0
        with qtbot.waitSignal(page.wrote):
            page._finished("undo", (None, _item(done, "It is back.") | {"undo_row": 0}, []))
        assert "It is back." in _shown(page) and page._undo_ids == (None,)
    page.shutdown()


_DOUBT = "1 file may have changed and could not be put back. Look in Activity."
_FINE = "01 Paper Boats.flac"


def _ended(qtbot: Any, make: Callable[..., Any], item: dict[str, Any]) -> Any:
    """The page after a run that wrote one file and ended with ``item`` for the other."""

    module = __import__(make.__module__, fromlist=["_receipt_row"])
    page = make(lambda: SimpleNamespace(), confirm=lambda *_: True)
    qtbot.addWidget(page)
    page.pages.setCurrentIndex(4)
    items = [_item("COMMITTED", "Done.") | {"scope": _FINE}, item]
    run = {"status": "completed", "run_id": RUN, "result": {"items": items, "total": 2}}
    page._finished("run", (None, run, [module._receipt_row(one) for one in items]))
    return page


_PAGES = pytest.mark.parametrize("make", [FormatConversionPage, AudioLevelingPage])


@_PAGES
@pytest.mark.parametrize("state", ["FAILED", "UNDONE"])
def test_a_file_that_was_not_written_was_left_out(
    qtbot: Any, make: Callable[..., Any], state: str
) -> None:
    page = _ended(qtbot, make, _item(state, "It is in use."))
    said = page.status.text()
    assert "· 1 " in said and "1 left out" in said
    assert _DOUBT not in said
    page.shutdown()


@_PAGES
@pytest.mark.parametrize("state", ["STAGED", "RECOVERY_REQUIRED"])
def test_a_file_that_broke_off_is_in_doubt_and_not_left_out(
    qtbot: Any, make: Callable[..., Any], state: str
) -> None:
    page = _ended(qtbot, make, _item(state, TOLD))
    said = page.status.text()
    assert "· 1 " in said and "0 left out" in said
    assert said.endswith(_DOUBT)
    page.shutdown()


@_PAGES
def test_a_file_whose_new_version_stays_is_not_in_doubt(
    qtbot: Any, make: Callable[..., Any]
) -> None:
    stays = _item("RECOVERY_REQUIRED", "The new version was changed since.")
    page = _ended(qtbot, make, stays | {"outcome": {NEW_STAYS: True}})
    said = page.status.text()
    assert "· 2 " in said and "0 left out" in said
    assert _DOUBT not in said
    page.shutdown()


def test_leveling_shows_where_the_original_of_a_file_in_doubt_is(qtbot: Any) -> None:
    page = _ended(qtbot, AudioLevelingPage, _item("RECOVERY_REQUIRED", TOLD))
    details = page.findChildren(QPlainTextEdit, "toolRunDetails")
    assert any(BACKUP in one.toPlainText() for one in details)
    page.shutdown()

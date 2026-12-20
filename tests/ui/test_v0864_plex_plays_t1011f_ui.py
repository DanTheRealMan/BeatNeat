"""0.8.64 (review T1011f): the Library list and Owned and played after the review's fixes.

* **A row added above a deep list keeps the list's depth.** When another writer adds a row above
  the bounded read (or moves one up from below), the view keeps every row it had, in the list's
  order now, with the new rows read by id: it no longer drops back to its first page, and it
  never reads every row above again.
* **The Library's Plex filter says when Plex's plays can't be read** (the plays cache is
  unreadable), instead of listing no tracks as if none matched.
* **Owned and played**: Cancel beside Read all plays again while one runs here; the lines say
  when the plays cache or the record of full re-reads can't be read, when a full re-read can't
  finish on this server and why, and when one was cancelled.

Synthetic Library rows, a synthetic plays cache and a fake control; offscreen Qt.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from sqlalchemy import select
from tests.ui.test_v0864_plex_plays_delta_ui import _items, _played, _rename
from tests.unit.db.test_library_plex_facet import _library, _publish

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.db.repositories import InventoryRepository
from beatneat.ui import job_choices
from beatneat.ui.genres_extras import OwnedPlayedView, read_all_again_text
from beatneat.ui.inventory_table_model import PLEX_FILTER_UNREADABLE, InventoryTableModel

CORRUPT = b"synthetic non-SQLite bytes"
WAIT = 10_000


def _settle(model: InventoryTableModel, qtbot: Any) -> None:
    qtbot.waitUntil(lambda: not model.fetching and not model.reloading, timeout=WAIT)


def _fetch(model: InventoryTableModel, qtbot: Any, background: bool) -> None:
    model.fetchMore()
    if background:
        _settle(model, qtbot)


def _ids(factory: Any) -> list[int]:
    with factory() as session:
        return [
            int(value)
            for value in session.scalars(
                select(InventoryRecordModel.id).order_by(InventoryRecordModel.filename)
            )
        ]


def _shown_ids(model: InventoryTableModel) -> list[int]:
    return [model.record_at(index).id for index in range(model.rowCount())]


# ---- a row added above keeps the depth ----------------------------------------------------------
# The T1011f probe (Claude reviewer), on both read modes, with the rows checked too.
@pytest.mark.parametrize("background", [False, True])
def test_a_row_added_above_keeps_the_depth_the_view_had(
    tmp_path: Path, qtbot: Any, background: bool
) -> None:
    factory, paths = _library(tmp_path, tuple(f"t{i:04d}.mp3" for i in range(400)))
    model = InventoryTableModel(factory, page_size=50)
    model.set_background_reads(lambda: background)
    for _ in range(5):
        _fetch(model, qtbot, background)
    assert model.rowCount() == 300
    reloads = model.shown_reloads
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=paths[0].with_name("a-new.mp3"), size_bytes=1, modified_time_ns=1, status="ok"
        )
    _fetch(model, qtbot, background)
    shown = [normalize_path(model.record_at(i).path) for i in range(model.rowCount())]
    assert len(shown) >= 300, (len(shown), model.total_rows, model.shown_reloads)
    # Every row it had, the new one first, then the next page: in the list's order now.
    assert _shown_ids(model) == _ids(factory)[: model.rowCount()]
    assert shown[0] == normalize_path(paths[0].with_name("a-new.mp3"))
    assert model.rowCount() == 350 and model.total_rows == 401
    # One bounded read shown, not a read from the first page.
    assert model.shown_reloads == reloads + 1
    while model.canFetchMore():
        _fetch(model, qtbot, background)
    assert _shown_ids(model) == _ids(factory) and model.rowCount() == 401


def test_a_row_moved_up_from_below_keeps_the_depth(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, tuple(f"t{i:04d}.mp3" for i in range(400)))
    model = InventoryTableModel(factory, page_size=50)
    for _ in range(5):
        model.fetchMore()
    _rename(factory, paths[390], paths[390].with_name("t0100a.mp3"))
    model.fetchMore()
    assert model.rowCount() == 350
    assert _shown_ids(model) == _ids(factory)[:350]
    while model.canFetchMore():
        model.fetchMore()
    assert _shown_ids(model) == _ids(factory) and model.total_rows == 400


# ---- the Library's Plex filter when the cache can't be read -------------------------------------
@pytest.mark.parametrize("background", [False, True])
def test_the_plex_filter_says_the_plays_cannot_be_read(
    tmp_path: Path, qtbot: Any, background: bool
) -> None:
    factory, paths = _library(tmp_path, ("a.mp3", "b.mp3", "c.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, _items(paths[:2]), [])
    store = PlexPlaysStore(cache)
    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    model = InventoryTableModel(factory, page_size=10)
    model.set_background_reads(lambda: background)
    assert model.read_problem == ""
    model.set_filter(_played(cache))
    if background:
        _settle(model, qtbot)
    # Not "no tracks match": the plays can't be read, so nothing is listed and it says why.
    assert model.read_problem == PLEX_FILTER_UNREADABLE
    assert "couldn't be read" in model.read_problem
    assert model.rowCount() == 0 and model.total_rows == 0 and not model.canFetchMore()
    store.path.write_bytes(original)
    model.reload()
    if background:
        _settle(model, qtbot)
    assert model.read_problem == "" and model.total_rows == 2


# ---- Owned and played ---------------------------------------------------------------------------
class _Control:
    """Owned and played's control: a status document as given, and the calls made."""

    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document
        self.calls: list[str] = []

    def status(self) -> Mapping[str, Any]:
        self.calls.append("status")
        return dict(self.document)

    def read_now(self) -> Mapping[str, Any]:
        self.calls.append("read")
        return {"status": "started", "plays": self.status()}

    def read_all_again(self) -> Mapping[str, Any]:
        self.calls.append("again")
        return {"status": "started", "plays": self.status()}

    def cancel(self) -> Mapping[str, Any]:
        self.calls.append("cancel")
        self.document = {
            **self.document,
            "reading": False,
            "progress": {},
            "read_all_again": {"schedule": "weekly", "paused": False},
        }
        return {
            "status": "cancelling",
            "message": "Read all plays again stops after the page it is reading.",
            "plays": self.status(),
        }

    def pause(self) -> Mapping[str, Any]:
        self.calls.append("pause")
        self.document = _status(read_all_again={"schedule": "weekly", "paused": True})
        return {"status": "paused", "plays": self.status()}

    def continue_read(self) -> Mapping[str, Any]:
        self.calls.append("continue")
        self.document = _status(reading=True, progress={"again": True})
        return {"status": "started", "plays": self.status()}


def _status(**more: Any) -> dict[str, Any]:
    return {
        "configured": True,
        "reading": False,
        "reading_elsewhere": False,
        "progress": {},
        "read_at": "2026-12-04T09:00:00+00:00",
        "read_ago": "3 h ago",
        "read_key": "k1",
        "accounts": [],
        "default_account": "",
        "last_attempt": None,
        "cache_unreadable": False,
        **more,
    }


def _owned(qtbot: Any, control: _Control) -> OwnedPlayedView:
    view = OwnedPlayedView(control, background=lambda: False)
    qtbot.addWidget(view)
    view.resize(1200, 600)
    view.show()
    qtbot.waitExposed(view)
    return view


def test_cancel_shows_beside_read_all_plays_again_while_one_runs(qtbot: Any) -> None:
    control = _Control(_status())
    view = _owned(qtbot, control)
    cancel = view.cancel_button
    assert cancel.text() == "Cancel" and cancel.objectName() == "genresPlexReadAllCancelButton"
    assert cancel.accessibleName() == "Cancel Read all plays again"
    row = view.controls.layout()
    order = [row.itemAt(index).widget() for index in range(row.count())]
    assert order.index(cancel) == order.index(view.continue_button) + 1
    assert not cancel.isVisibleTo(view)
    # A daily read runs: no Cancel.
    control.document = _status(reading=True, progress={"tracks": 10, "again": False})
    view.refresh_status()
    assert not cancel.isVisibleTo(view)
    # A Read all plays again runs here: Cancel, enabled.
    control.document = _status(reading=True, progress={"tracks": 10, "again": True})
    view.refresh_status()
    assert cancel.isVisibleTo(view) and cancel.isEnabled()
    # Review T1011g: Cancel asks first (answered here without a dialog).
    with job_choices.answer_with(cancel=True):
        qtbot.mouseClick(cancel, Qt.MouseButton.LeftButton)
    assert "cancel" in control.calls
    assert "stops after the page" in view.freshness.text()
    # It ended: Cancel goes.
    view.refresh_status()
    assert not cancel.isVisibleTo(view)


def test_pause_continue_and_confirmed_cancel_of_a_paused_read(qtbot: Any) -> None:
    control = _Control(_status(reading=True, progress={"again": True}))
    view = _owned(qtbot, control)
    click = Qt.MouseButton.LeftButton
    assert view.pause_button.isVisibleTo(view) and not view.continue_button.isVisibleTo(view)
    qtbot.mouseClick(view.pause_button, click)
    assert control.calls.count("pause") == 1
    assert view.continue_button.isVisibleTo(view) and view.continue_button.isEnabled()
    assert "Continue starts from the beginning" in view.again_status.text()
    with job_choices.answer_with(cancel=False):
        qtbot.mouseClick(view.cancel_button, click)
    assert "cancel" not in control.calls
    qtbot.mouseClick(view.continue_button, click)
    assert control.calls.count("continue") == 1
    assert view.pause_button.isVisibleTo(view) and not view.continue_button.isVisibleTo(view)
    qtbot.mouseClick(view.pause_button, click)
    with job_choices.answer_with(cancel=True):
        qtbot.mouseClick(view.cancel_button, click)
    assert control.calls.count("cancel") == 1
    assert not view.continue_button.isVisibleTo(view)
    assert view.again_button.isVisibleTo(view)


def test_the_lines_say_the_plays_cache_cannot_be_read(qtbot: Any) -> None:
    control = _Control(
        _status(
            cache_unreadable=True,
            read_at=None,
            read_ago=None,
            due=None,
            last_attempt={
                "status": "failed",
                "message": "The Plex plays cache couldn't be read.",
            },
            read_all_again={
                "schedule": "monthly",
                "last": None,
                "replaced_at": None,
                "next_night": None,
                "record_unreadable": True,
            },
        )
    )
    view = _owned(qtbot, control)
    text = view.freshness.text()
    # Review T1011g: the played-in branch's wording.
    assert text.startswith("Plex's plays couldn't be read just now.")
    assert "not been read yet" not in text
    assert "The last read failed: The Plex plays cache couldn't be read." in text
    assert view.again_status.text() == "The record of full re-reads couldn't be read."


def test_the_line_says_a_full_reread_cannot_finish_on_this_server() -> None:
    reason = "Plex's answer didn't show that it listed its whole play history."
    document = {
        "schedule": "monthly",
        "last": {
            "result": "kept",
            "message": f"Read all plays again kept the plays already read: {reason}",
            "dropped": 0,
            "automatic": True,
            "finished_at": "2026-12-01T09:00:00+00:00",
            "ago": "4 days ago",
            "cannot_finish": True,
        },
        "replaced_at": None,
        "next_night": "2027-01-01",
        "record_unreadable": False,
    }
    assert read_all_again_text(document, today=date(2026, 12, 5)) == (
        f"Full re-read 4 days ago can't finish on this server: {reason} "
        "It tries again early on Jan 1."
    )
    cancelled = {
        **document,
        "last": {**document["last"], "result": "cancelled", "cannot_finish": False},
        "next_night": "2026-12-06",
    }
    assert read_all_again_text(cancelled, today=date(2026, 12, 5)) == (
        "Full re-read 4 days ago was cancelled. Next: early on Dec 6."
    )
    unreadable = {"schedule": "manual", "last": None, "record_unreadable": True}
    assert read_all_again_text(unreadable, today=date(2026, 12, 5)) == (
        "The record of full re-reads couldn't be read. Only when you choose it."
    )


def test_the_freshness_line_says_a_full_reread_was_cancelled(qtbot: Any) -> None:
    control = _Control(
        _status(
            last_attempt={
                "status": "cancelled",
                "message": "Read all plays again was cancelled. The plays already read stay.",
            }
        )
    )
    view = _owned(qtbot, control)
    assert view.freshness.text() == (
        "Plex plays read 3 h ago. Read all plays again was cancelled. The plays already read stay."
    )

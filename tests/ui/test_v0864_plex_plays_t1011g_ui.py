"""0.8.64 (review T1011g): Owned and played and the Library page after the review's Lows.

* **Cancel asks first**. Owned and played's Cancel of Read all plays again asks before it
  cancels; "Keep reading" is the default answer. The operation, HTTP and MCP stay direct.
* **The lines** use the one wording for an unreadable cache ("Plex's plays couldn't be read
  just now.") and say when a damaged cache was set aside and will be read again.
* **The Library page**: Export of a Plex filter that can't be read says "Export failed: Plex's
  plays couldn't be read just now.", and an Analytics album or artist count that can't be read
  says it couldn't count instead of " · …" for good.

A fake control, synthetic Library rows and synthetic non-SQLite bytes; offscreen Qt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from tests.ui.test_v0864_plex_plays_t1011f_ui import _Control, _owned, _status
from tests.unit.db.test_library_plex_facet import _key, _library, _publish

from beatneat.db.plex_plays import PlexPlaysItem, PlexPlaysStore
from beatneat.domain.library import InventoryFilter, LibraryBrowse, LibraryPlexSource
from beatneat.ui import job_choices

CORRUPT = b"synthetic non-SQLite bytes"


def test_owned_and_played_shows_the_servers_full_read_and_its_controls(qtbot: Any) -> None:
    control = _Control(
        _status(
            reading=True,
            reading_on_server=True,
            progress={"tracks": 10, "again": True},
        )
    )
    view = _owned(qtbot, control)
    assert "automation server is reading all plays from Plex again" in view.freshness.text()
    for button in (view.read_button, view.again_button):
        assert not button.isEnabled()
        assert "current Plex plays read" in button.toolTip()
        assert button.toolTip() in view.freshness.text()
    assert view.pause_button.isEnabled() and view.cancel_button.isEnabled()
    view.pause_button.click()
    assert "pause" in control.calls
    assert view.continue_button.isEnabled()


# ---- G3: Cancel asks first -----------------------------------------------------------------------
def test_cancel_of_read_all_plays_again_asks_first(qtbot: Any) -> None:
    control = _Control(_status(reading=True, progress={"tracks": 10, "again": True}))
    view = _owned(qtbot, control)
    cancel = view.cancel_button
    assert cancel.isVisibleTo(view) and cancel.isEnabled()
    with job_choices.answer_with(cancel=False) as asked:
        qtbot.mouseClick(cancel, Qt.MouseButton.LeftButton)
    # Kept: nothing cancelled, Cancel still there.
    assert "cancel" not in control.calls
    assert cancel.isVisibleTo(view) and cancel.isEnabled()
    (question,) = asked
    assert isinstance(question, job_choices.CancelQuestion)
    assert question.title == "Cancel Read all plays again?"
    assert question.text == "The published plays stay."
    assert "ends after the current page" in question.detail
    assert "begins with the first page" in question.detail
    assert question.confirm == "Cancel Read all plays again"
    assert question.keep == "Keep reading"
    with job_choices.answer_with(cancel=True) as asked:
        qtbot.mouseClick(cancel, Qt.MouseButton.LeftButton)
    assert len(asked) == 1 and "cancel" in control.calls
    assert "stops after the page" in view.freshness.text()


# ---- the lines -----------------------------------------------------------------------------------
def test_the_line_uses_the_one_wording_for_an_unreadable_cache(qtbot: Any) -> None:
    control = _Control(
        _status(
            cache_unreadable=True,
            read_at=None,
            read_ago=None,
            due=None,
            last_attempt=None,
        )
    )
    view = _owned(qtbot, control)
    assert view.freshness.text() == "Plex's plays couldn't be read just now."


def test_the_line_says_a_damaged_cache_was_set_aside(qtbot: Any) -> None:
    control = _Control(
        _status(
            read_at=None,
            read_ago=None,
            read_key=None,
            cache_set_aside={
                "file": "plex-plays-v1.sqlite3.damaged-20270110T090000Z",
                "set_aside_at": "2027-01-10T09:00:00+00:00",
            },
        )
    )
    view = _owned(qtbot, control)
    text = view.freshness.text()
    assert text == (
        "The Plex plays cache was damaged, so it was set aside. Plex's plays will be read "
        "again at the next read."
    )
    assert "not been read yet" not in text


# ---- the Library page ----------------------------------------------------------------------------
def _unreadable_filter(tmp_path: Path) -> tuple[Any, InventoryFilter]:
    factory, paths = _library(tmp_path, ("one.mp3", "two.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, [PlexPlaysItem("1", 0, _key(paths[0]), 3)], [])
    PlexPlaysStore(cache).path.write_bytes(CORRUPT)
    browse = LibraryBrowse(plex="played", plex_source=LibraryPlexSource(cache, "known"))
    return factory, InventoryFilter(browse=browse)


def test_the_level_count_says_it_could_not_count(tmp_path: Path, qapp: Any) -> None:
    from beatneat.ui.library_page import LibraryPage, level_count_text

    factory, inventory_filter = _unreadable_filter(tmp_path)
    level = LibraryPage._read_level_count(factory, inventory_filter, "albums")
    assert isinstance(level, str)
    assert level_count_text(None, "album", "albums") == " · …"
    assert level_count_text(2, "album", "albums") == " · 2 albums"
    assert level_count_text(level, "album", "albums") == " · albums couldn't be counted"


def test_export_failed_says_why_for_a_plex_filter(qapp: Any) -> None:
    from beatneat.application.library_export import (
        LibraryExportError,
        LibraryExportPlexUnreadable,
    )
    from beatneat.ui.library_page import export_failed_text

    unread = LibraryExportPlexUnreadable("Plex's plays couldn't be read just now. Try later.")
    assert export_failed_text(unread) == "Export failed: Plex's plays couldn't be read just now."
    assert export_failed_text(LibraryExportError("The destination exists.")) == "Export failed"
    assert export_failed_text(OSError("disk full")) == "Export failed"


def test_owned_and_played_explains_a_held_plex_read(qtbot: Any, monkeypatch: Any) -> None:
    from threading import Event

    started, release = Event(), Event()
    control = _Control(_status())
    view = _owned(qtbot, control)
    view._background = lambda: True

    def held() -> Any:
        started.set()
        if not release.wait(5):
            raise RuntimeError("The synthetic Plex plays read did not finish.")
        return {"status": "finished", "plays": _status()}

    monkeypatch.setattr(control, "read_now", held)
    view.read_button.click()
    try:
        qtbot.waitUntil(started.is_set)
        assert not view.read_button.isEnabled()
        assert "the Plex plays request" in view.read_button.toolTip()
        for action in (view.read_now, view.read_all_again, view.cancel_read_all_again):
            action()
            assert "the Plex plays request" in view.freshness.text()
    finally:
        release.set()
        qtbot.waitUntil(view.read_button.isEnabled)

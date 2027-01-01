"""Sync to Plex on the redesigned page: compare, tick the changes, update, what needs you."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton, QStyle, QStyleOptionViewItem

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.sync_tracks import ListedTracks
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import review_messages as msg
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_controller import (
    _CHECK_CHANGED_MARKER,
    _failure_notice,
    _SyncService,
    plex_failure_reason,
)
from beatneat.ui.plex_sync_form import FOLDERS, LIBRARY, TRACKS, PlexSyncForm
from beatneat.ui.plex_sync_rows import ALL, KEPT, NEW, needs_review, sync_review
from beatneat.ui.plex_sync_table import AFTER, FIELD, IN_FILE, IN_PLEX, TICK, TRACK
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.write_confirmation import WriteConfirmationSpec

WAIT_MS = 20_000
_FOLDER = Path("C:/Synthetic/Music/Paper Moons")


def _path(name: str) -> str:
    return str(_FOLDER / f"{name}.mp3")


def _item(name: str, differences: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    return {
        "source_path": _path(name),
        "status": "different" if differences else "synchronized",
        "differences": differences or {},
        "expected": {"title": name, "artist": "Mara Quill", "album": "Paper Moons"},
        **more,
    }


def _result(
    *items: dict[str, Any], confirmation: str = "whole", scope: Any = None, **more: Any
) -> dict[str, Any]:
    return {
        "confirmation_id": confirmation,
        "preview": {
            "sources": [{"path": item["source_path"]} for item in items],
            "comparisons": list(items),
            "refresh_metadata": True,
            **(scope or {}),
        },
        **more,
    }


_LANTERN = _item("Lantern Song", {"title": ("Lantern Song", "Lantern"), "date": ("1994", None)})
_CINDER = _item("Cinder", {"artwork": ("present", "present · different Plex image")})
_PIER = _item("Pier", status="not_in_plex", plex_match="none")
_WHARF = _item("Wharf", preserved_plex_fields={"date": "1990"})
_COVER = "The file's cover, for the whole album"


# What a comparison lists --------------------------------------------------------------------------


def test_every_change_says_the_field_and_its_values_now_and_after() -> None:
    review = sync_review(_result(_LANTERN, _CINDER, _PIER, _WHARF))

    words = [
        (row.title, row.where, row.label, row.file_value, row.plex_value, row.after)
        for row in review.rows
        if not row.left_out
    ]
    where = "Mara Quill · Paper Moons"
    assert words == [
        ("Lantern Song", where, "Title", "Lantern Song", "Lantern", "Lantern Song"),
        ("Lantern Song", where, "Date", "1994", "(empty)", "1994"),
        ("Cinder", where, "Cover", "Cover in the file", "Another picture", _COVER),
        ("Pier", where, "Not in Plex yet", "", "Not listed", "Scan folder, then update"),
    ]
    assert {key: len(rows) for key, rows in review.chips.items()} == {
        ALL: 4,
        "title": 1,
        "date": 1,
        "artwork": 1,
        NEW: 1,
        KEPT: 1,
    }
    assert review.changing == {0, 1, 2}
    assert review.compared == 4


def test_a_blank_tag_stays_in_plex_unless_the_setting_clears_it() -> None:
    [kept] = sync_review(_result(_WHARF)).rows
    assert kept.left_out == "Kept: blank in your file"
    assert (kept.file_value, kept.plex_value, kept.after) == ("(empty)", "1990", "")
    assert not sync_review(_result(_WHARF)).changes_plex

    review = _item("Gull", {"date": (None, "1990")}, plex_import_suggestions={"date": "1990"})
    assert sync_review(_result(review)).rows[0].left_out
    cleared = _result(
        _item("Gull", {"date": (None, "1990")}), scope={"empty_field_policy": "clear_plex"}
    )
    [row] = sync_review(cleared).rows
    assert (row.left_out, row.after) == ("", "(empty)")


def test_updates_that_are_off_in_settings_are_listed_but_not_sent() -> None:
    review = sync_review(_result(_LANTERN, scope={"refresh_metadata": False}))

    assert not review.changes_plex
    assert {row.left_out for row in review.rows} == {"Kept: tag updates are off"}


def test_a_split_album_is_a_change_and_another_plex_artist_is_not() -> None:
    """0.9.8: the tags match, but the sync would merge an album. 0.9.10: an artist that Plex names
    itself is listed; a sync can't change it (from an older server too)."""

    result = _result(
        _item("Cinder"),
        _item("Pier"),
        album_split_merges=[
            {
                "album": "Paper Moons",
                "album_artist": "Mara Quill",
                "plex_album_count": 2,
                "paths": [_path("Cinder"), _path("Pier")],
            }
        ],
        artist_container_checks=[
            {
                "plex_artist": "Example Stranger",
                "expected_album_artist": "Mara Quill",
                "paths": [_path("Pier")],
            }
        ],
    )
    review = sync_review(result)

    split, artist = review.rows
    assert (split.title, split.where) == ("Paper Moons", "Mara Quill · 2 tracks")
    assert (split.label, split.plex_value, split.after) == ("Split album", "2 albums", "One album")
    assert (artist.title, artist.where) == ("Mara Quill", "1 track")
    assert (artist.file_value, artist.plex_value) == ("Mara Quill", "Example Stranger")
    assert artist.left_out == "Needs Plex artist items"
    assert review.sent == (split,) and review.changing == {0, 1}


# The page -----------------------------------------------------------------------------------------


class _Job:
    """The window's sync job as the page sees it."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def can_pause(self) -> bool:
        return True

    can_cancel = can_continue = can_pause

    def pause(self) -> bool:
        self.calls.append("pause")
        return True

    def cancel(self) -> bool:
        self.calls.append("cancel")
        return True

    def continue_(self) -> bool:
        self.calls.append("continue")
        return True


class _Controller:
    def __init__(self) -> None:
        self.sync_job = _Job()
        self.compared: list[tuple[bool, tuple[Path, ...], int | None, bool]] = []
        self.applied: list[list[str]] = []
        self.owned = self.left = False
        self.setup = self.problem = ""
        self.selected = 0

    def owns_tool_job(self, _form: object) -> bool:
        return self.owned

    def clear_tool_preview(self, _form: object) -> None: ...

    def setup_reason(self) -> str:
        return self.setup

    def connection_problem(self) -> str:
        return self.problem

    def selected_track_count(self) -> int:
        return self.selected

    def leave_tool_plan(self, _form: object) -> None:
        self.left = True

    def preview_tool_scope(
        self,
        _form: object,
        folders: bool,
        roots: tuple[Path, ...],
        *,
        tracks: int | None = None,
        look_only: bool = False,
    ) -> None:
        self.compared.append((folders, roots, tracks, look_only))

    def apply_tool_preview(self, form: PlexSyncForm) -> None:
        assert form.review is not None
        chosen = sorted(form.table.rows.chosen)
        self.applied.append([Path(form.review.tracks[index].path).stem for index in chosen])


def _page(qtbot: Any, *, tracks: int = 4, **options: Any) -> tuple[PlexSyncForm, _Controller]:
    controller = _Controller()
    controller.selected = tracks
    page = PlexSyncForm(controller, **options)  # type: ignore[arg-type]
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.set_scope(tracks, ())
    page.show()
    return page, controller


def _shown(page: PlexSyncForm) -> list[tuple[str, ...]]:
    model = page.table.model()
    columns = (TRACK, FIELD, IN_FILE, IN_PLEX, AFTER)
    return [
        tuple(model.index(row, column).data() for column in columns)
        for row in range(model.rowCount())
    ]


def _why(page: PlexSyncForm) -> list[str]:
    """What the bar says, sentence by sentence of the page's own texts."""

    said, found = page.bar.why_label.text(), []
    texts = [
        message(**({"n": count} if message.plural else {}))
        for message in (
            msg.PLEX_SYNC_MERGES_TICKED,
            msg.PLEX_SYNC_MERGES_UNTICKED,
            msg.PLEX_SYNC_MERGES_OTHERS,
            msg.PLEX_SYNC_PARTED,
            msg.PLEX_SYNC_CHOOSE_TRACKS,
            msg.PLEX_SYNC_NO_FOLDER_SCAN,
            msg.PLEX_SYNC_SOME_FOLDERS,
            msg.PLEX_SYNC_SENDS_NOTHING,
            msg.PLEX_SYNC_SENDS,
            msg.PLEX_SYNC_WAITS,
            msg.PLEX_SYNC_BAR_NO_UNDO,
        )
        for count in ((1, 2, 3) if message.plural else (0,))
    ]
    while said:
        [text] = [text for text in texts if said.startswith(text)]
        found.append(text)
        said = said[len(text) :].strip()
    return found


def _tick(page: PlexSyncForm, row: int) -> Any:
    return page.table.model().index(row, TICK).data(Qt.ItemDataRole.CheckStateRole)


def test_with_nothing_selected_no_scope_is_chosen(qtbot: Any) -> None:
    page, controller = _page(qtbot, tracks=0)
    roots = (Path("C:/Synthetic/Music"), Path("C:/Synthetic/More"))
    page.set_scope(0, roots[:1], roots)

    assert page.scope_cards.value() == ""
    assert page.scope_cards.cards[TRACKS].isEnabled(), "it leads to Library"
    assert not page.compare_button.isEnabled()
    assert page.coverage.text() == msg.PLEX_SYNC_CHOOSE()
    page.compare()  # as Try again and Library's menu do, past the button that is off
    assert controller.compared == []
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_CHOOSE()

    page.scope_cards.cards[FOLDERS].button.click()
    assert not page.outcome.isVisible()
    page.compare_button.click()
    page.scope_cards.cards[LIBRARY].button.click()
    page.compare_button.click()
    assert controller.compared == [(True, roots[:1], None, False), (True, roots, None, False)]


def test_the_folder_cards_count_their_tracks_and_have_no_limit(qtbot: Any) -> None:
    roots = (Path("C:/Synthetic/Music"), Path("C:/Synthetic/More"))
    counts = {roots[:1]: 2410, roots: 100_001}
    page, _controller = _page(qtbot, tracks=0, count_tracks=lambda wanted: counts[wanted])
    page.set_scope(0, roots[:1], roots)
    qtbot.waitUntil(
        lambda: page.scope_cards.cards[LIBRARY].note.text() == "100,001 · Music, More",
        timeout=WAIT_MS,
    )
    page.scope_cards.cards[FOLDERS].button.click()
    assert page.compare_button.text() == "Compare 2,410 tracks"
    assert page.compare_button.isEnabled()

    page.scope_cards.cards[LIBRARY].button.click()
    assert page.compare_button.text() == "Compare 100,001 tracks"
    assert page.compare_button.isEnabled(), "0.9.10: more than 100,000 are compared in parts"


def test_a_comparison_lists_ticks_and_counts_its_changes(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    assert page.steps.current == PAGE_SCOPE and not page.apply_button.isEnabled()

    page.begin("preview")
    assert page.steps.current == PAGE_CHECK and page.run_line.isVisible()
    page.show_comparison(sync_review(_result(_LANTERN, _CINDER, _PIER, _WHARF)))

    assert page.steps.current == PAGE_REVIEW and not page.run_line.isVisible()
    assert page.summary.headline_label.text() == "3 tracks would change in Plex"
    assert [row[:2] for row in _shown(page)] == [
        ("Lantern Song", "Title"),
        ("Lantern Song", "Date"),
        ("Cinder", "Cover"),
        ("Pier", "Not in Plex yet"),
    ]
    assert page.bar.selection_label.text() == "3 of 3 tracks chosen"
    page.bar.all_button.click()
    assert page.bar.selection_label.text() == "0 of 3 tracks chosen"
    page.bar.all_button.click()
    assert page.bar.selection_label.text() == "3 of 3 tracks chosen"
    assert page.apply_button.text() == "Update Plex for 3 tracks…"
    assert "1 track waits until Plex has scanned its folder." in page.bar.why_label.text()
    page.chips.buttons[KEPT].click()
    assert [row[0] for row in _shown(page)] == ["Wharf"]
    assert _tick(page, 0) is None, "a value that stays has no tick"
    page.chips.buttons[""].click()
    page.search.setText("cind")
    qtbot.waitUntil(lambda: len(_shown(page)) == 1, timeout=WAIT_MS)


def test_a_tick_takes_only_its_change(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    page.show_comparison(sync_review(_result(_LANTERN, _CINDER, _PIER)))

    page.apply_button.click()
    assert controller.applied == [["Lantern Song", "Cinder", "Pier"]]
    assert page.everything_chosen()

    model = page.table.model()
    model.setData(model.index(0, TICK), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert _tick(page, 1) == Qt.CheckState.Checked, "the other change of the same track"
    page.apply_button.click()
    assert (
        controller.applied[1] == ["Lantern Song", "Cinder", "Pier"] and not page.everything_chosen()
    )

    page.bar.all_button.click()  # all again
    page.bar.all_button.click()  # none
    assert not page.apply_button.isEnabled()
    assert _why(page) == [msg.PLEX_SYNC_CHOOSE_TRACKS(), msg.PLEX_SYNC_BAR_NO_UNDO()]


def test_the_detail_pane_says_why_with_all_changes_of_the_track(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    item = {**_LANTERN, "rating_key": "4711", "plex_path": "/music/Lantern Song.mp3"}
    page.show_comparison(sync_review(_result(item, _WHARF)))

    why = page.why.why
    assert why is not None
    assert (why.title, why.path) == ("Lantern Song", _path("Lantern Song"))
    assert why.text == msg.PLEX_SYNC_WHY_FIELD()
    assert [(name, change.now, change.after) for name, change in why.changes] == [
        ("Title", "Lantern", "Lantern Song"),
        ("Date", "(empty)", "1994"),
    ]
    assert not why.note
    assert ("Plex item number", "4711") in why.technical

    page.chips.buttons[KEPT].click()
    assert page.why.why is not None and page.why.why.text == msg.PLEX_SYNC_WHY_KEPT()


def test_plex_already_matches_only_when_a_sync_would_do_nothing(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    matches = "Plex already matches your 1 track. There is nothing to send."

    page.show_comparison(sync_review(_result(_item("Cinder"))))
    assert page.summary.headline_label.text() == matches
    assert not page.apply_button.isEnabled()

    # A folder comparison always has Plex scan its folders: the button stays on.
    scans = _result(_item("Cinder"), scope={"target_directories": ["/music/Paper Moons"]})
    page.show_comparison(sync_review(scans))
    assert page.summary.headline_label.text() != matches
    assert page.apply_button.isEnabled()
    assert page.apply_button.text() == "Scan 1 folder in Plex…"

    split = {"album": "Paper Moons", "plex_album_count": 2, "paths": [_path("Cinder")]}
    page.show_comparison(sync_review(_result(_item("Cinder"), album_split_merges=[split])))
    assert page.summary.headline_label.text() == "1 change in 1 track"
    page.bar.all_button.click()  # a merge never starts ticked
    assert page.apply_button.isEnabled()

    off = _result(_LANTERN, scope={"refresh_metadata": False})
    page.show_comparison(sync_review(off))
    assert page.summary.headline_label.text() == msg.PLEX_SYNC_NOTHING_SENT()
    assert not page.apply_button.isEnabled()


def test_the_page_works_with_the_keyboard_alone(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow, timeout=WAIT_MS)
    page.compare_button.setFocus()
    qtbot.keyClick(page.compare_button, Qt.Key.Key_Return)
    assert controller.compared == [(False, (), 4, False)]
    page.begin("preview")
    page.compare_button.setFocus()
    page.show_comparison(sync_review(_result(_LANTERN, _CINDER)))

    for ticked in (Qt.CheckState.Unchecked, Qt.CheckState.Checked):
        qtbot.keyClick(page.bar.all_button, Qt.Key.Key_Space)
        assert _tick(page, 0) == _tick(page, 1) == ticked
    page.table.setFocus()
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert _tick(page, 0) == Qt.CheckState.Unchecked
    qtbot.keyClick(page.table, Qt.Key.Key_Down)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert _tick(page, 0) == _tick(page, 1) == Qt.CheckState.Unchecked
    page.apply_button.setFocus()
    qtbot.keyClick(page.apply_button, Qt.Key.Key_Return)
    assert controller.applied == [["Cinder"]]
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    page.begin("preview")
    qtbot.keyClick(page.table, Qt.Key.Key_Escape)
    assert left == [], "Escape never leaves a running comparison"
    page.show_result("")
    qtbot.keyClick(page.table, Qt.Key.Key_Escape)
    assert left == [True]


def test_a_paused_comparison_goes_on_or_ends(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.ui import plex_sync_form

    page, controller = _page(qtbot)
    page.begin("preview")
    page.progress("Compared current media and Plex metadata · 14/24", 14, 24)
    assert page.run_line.progress_bar.value() == 14
    page.run_line.pause_button.click()
    assert controller.sync_job.calls == ["pause"]

    controller.owned = True  # the controller kept what is left
    page.show_result("Paused", ending="paused")
    assert page.steps.current == PAGE_CHECK and page.run_line.isVisible()
    assert not page.compare_button.isVisible()
    page.run_line.continue_button.click()
    assert controller.sync_job.calls == ["pause", "continue"]

    asked: list[bool] = []
    monkeypatch.setattr(
        plex_sync_form, "cancel_after_asking", lambda _page, _job, **_kwargs: asked.append(True)
    )
    page.run_line.cancel_button.click()
    assert asked == [True]
    controller.owned = False
    page.show_cancelled()
    assert page.steps.current == PAGE_SCOPE and not page.run_line.isVisible()
    assert page.outcome.message_label.text() == "Cancelled. Nothing was sent to Plex."


def test_a_failure_says_so_in_red_with_try_again_and_its_details(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    page.begin("preview")
    page.show_result(msg.SYNC_DIALOG_COMPARE_STOPPED(), ending="failed", detail="Timed out (10 s)")

    assert page.outcome.tone == "danger" and page.steps.stopped
    assert page.steps.current == PAGE_CHECK
    assert "Timed out (10 s)" in page.log.toPlainText()
    page.outcome.log_button.click()
    assert page.log.isVisible()
    page.outcome.buttons[0].click()
    assert len(controller.compared) == 1


def test_a_missing_setup_is_said_at_once_with_its_settings(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    controller.setup = "Test the connection and select a Plex music library."
    page.set_scope(4, ())

    assert page.outcome.message_label.text() == controller.setup
    assert not page.compare_button.isEnabled()
    opened: list[bool] = []
    page.settings_requested.connect(lambda: opened.append(True))
    page.outcome.buttons[0].click()
    assert opened == [True]

    controller.setup = ""
    page.hide()
    page.show()
    assert page.outcome.isHidden() and page.compare_button.isEnabled()


def test_done_counts_what_plex_shows_and_lists_what_needs_you(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    page.show_comparison(sync_review(_result(_LANTERN, _CINDER, _PIER)))
    page.begin("execute")
    assert page.writing and page.steps.current == PAGE_APPLY
    reason = "Plex has not found this file yet."
    result = {
        "track_count": 3,
        "attention_count": 1,
        "attention_items": [{"path": _path("Pier"), "message": reason}],
        "failed_count": 0,
    }
    page.show_result("Plex Sync finished", verified=True, ending="done", result=result)

    assert page.steps.current == PAGE_DONE and not page.writing
    text = page.outcome.message_label.text()
    # Counts and one attention item give no evidence about the other two tracks.
    assert "Plex shows" not in text and "Read back from Plex at" not in text
    assert "Compare again" in text
    assert "1 needs you." in text and msg.PLEX_SYNC_DONE_KEPT() in text
    assert page.summary.headline_label.text() == "3 results need you"
    assert page.table.model().rowCount() == 3
    assert {row[:2] for row in _shown(page)[1:]} == {
        ("Cinder", msg.PLEX_SYNC_UNREAD()),
        ("Lantern Song", msg.PLEX_SYNC_UNREAD()),
    }
    assert page.table.model().index(0, TRACK).data() == "Pier"
    assert page.table.model().index(0, AFTER).data() == reason
    assert page.why.why is not None and page.why.why.text == reason
    assert not page.apply_button.isEnabled()

    page.show_comparison(sync_review(_result(_LANTERN)))
    page.begin("execute")
    page.show_result(
        "Verified",
        verified=True,
        ending="done",
        result={
            "track_count": 1,
            "attention_count": 0,
            "failed_count": 0,
            "verification": {"items": [_item("Lantern Song")]},
        },
    )
    assert page.outcome.tone == "ok"
    assert page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE(n=1))
    assert [row.kind for row in page.review.rows] == ["sent"]


def test_the_confirmation_lists_every_change_and_limits_undo() -> None:
    folders = {"target_directories": ["/music/Paper Moons"]}
    split = {"album": "Paper Moons", "plex_album_count": 2, "paths": [_path("Cinder")]}
    review = sync_review(
        _result(_LANTERN, _CINDER, _PIER, scope=folders, album_split_merges=[split])
    )
    spec = sync_confirmation(review)

    assert spec.title == "Update Plex for 3 tracks" and spec.button_label == "Update Plex"
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        ("Split album", "2 albums", "One album"),
        ("Title", "Lantern", "Lantern Song"),
        ("Date", "(empty)", "1994"),
        ("Cover", "Another picture", _COVER),
        ("Not in Plex yet", "Not listed", "Scan folder, then update"),
    ]
    assert spec.scope == "Not in Plex yet 1 · Title 1 · Date 1 · Cover 1 · Split album 1"
    assert "4 changes" not in spec.summary
    assert msg.PLEX_SYNC_STEP_SEND() in spec.steps
    assert "1 track is not in Plex yet" in spec.summary
    assert spec.no_undo and spec.reversibility.startswith(msg.PLEX_SYNC_NO_UNDO())
    assert msg.SCOPE_MERGES() in spec.reversibility
    assert msg.PLEX_SYNC_STEP_SCAN() in spec.steps

    never = sync_review(_result(_LANTERN, scope={"merge_album_splits": False}))
    assert msg.SCOPE_MERGES() not in sync_confirmation(never).reversibility
    scans = sync_review(_result(_item("Cinder"), scope=folders))
    assert sync_confirmation(scans).title == "Scan 1 folder in Plex"


def test_a_failed_request_that_names_no_file_has_no_file_actions(qtbot: Any) -> None:
    offered: list[Path] = []
    page, _controller = _page(qtbot, row_actions=lambda path, _row: offered.append(path) or [])
    result = {
        "track_count": 1,
        "attention_count": 0,
        "failed_count": 2,
        "failed_items": [
            {"path": "Plex music library", "message": "The scan failed."},
            {"path": "/music/Paper Moons", "message": "Plex rejected the folder scan."},
        ],
    }
    page.begin("execute")
    page.show_result("Finished", verified=True, ending="done", result=result)

    page.table.selectRow(1)
    assert page.why.why is not None and page.why.why.title == "Paper Moons"
    assert offered == []
    assert page.outcome.tone == "danger"
    assert needs_review(result, None).rows[0].title == "Plex music library"


# With the window's controller ---------------------------------------------------------------------


_NAMES = ("Lantern Song", "Cinder", "Pier")


class _Plex:
    """A service whose comparison finds a title that differs in every track it is asked for."""

    def __init__(self) -> None:
        self.previews: list[list[str]] = []
        self.sent: list[tuple[list[str], str]] = []
        self.hold: threading.Event | None = None
        self.missing = False
        self.verify = False
        self.old: dict[str, str] = {}
        self.same: set[str] = set()  # Plex shows what these files say
        self.scope: dict[str, Any] = {}
        self.roots: list[list[Path]] = []
        self.merges: list[dict[str, Any]] = []
        self.skipped: list[dict[str, Any]] = []
        self.new: set[str] = set()  # Plex has no such track: it scans the track's folder

    def preview_plex_sync(
        self, paths: list[Path], *, is_cancelled: Any = None, **_options: Any
    ) -> dict[str, Any]:
        self.previews.append([path.stem for path in paths])
        if self.hold is not None:
            while not (self.hold.wait(0.01) or is_cancelled()):
                pass
        items = [
            _item(path.stem, status="not_in_plex", plex_match="none")
            if path.stem in self.new
            else _item(
                path.stem,
                None
                if self.missing or path.stem in self.same
                else {"title": (path.stem, self.old.get(path.stem, "Old"))},
            )
            for path in paths
        ]
        folders = sorted({str(path.parent) for path in paths if path.stem in self.new})
        asked = {str(path) for path in paths}
        merges = [merge for merge in self.merges if asked.issuperset(merge["paths"])]
        return _result(
            *items,
            confirmation=f"preview-{len(self.previews)}",
            album_split_merges=merges,
            scope={**({"target_directories": folders} if folders else {}), **self.scope},
        )

    def preview_plex_folder_sync(self, roots: list[Path], **options: Any) -> dict[str, Any]:
        self.roots.append(roots)
        found = self.preview_plex_sync([Path(_path(name)) for name in _NAMES], **options)
        found["preview"]["target_directories"] = [str(root) for root in roots]
        return found

    def execute_plex_folder_sync(
        self, roots: list[Path], *, confirmation_id: str, **_options: Any
    ) -> dict[str, Any]:
        return self.execute_plex_sync(roots, confirmation_id=confirmation_id)

    def execute_plex_sync(
        self, paths: list[Path], *, confirmation_id: str, **_options: Any
    ) -> dict[str, Any]:
        self.sent.append(([path.stem for path in paths], confirmation_id))
        return {
            "track_count": len(paths),
            "attention_count": 0,
            "failed_count": 0,
            "metadata_update_count": len(paths),
            "album_consolidation_skipped_items": self.skipped,
            **(
                {"verification": {"items": [_item(path.stem) for path in paths]}}
                if self.verify
                else {}
            ),
        }


@pytest.fixture
def opened(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The page in a window, over three selected tracks, compared; confirmations are recorded."""

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    controller, plex = window.plex_sync_controller, _Plex()
    holder = _SyncService(lambda: plex)  # type: ignore[arg-type,return-value]
    paths = tuple(Path(_path(name)) for name in _NAMES)
    specs: list[WriteConfirmationSpec] = []
    answers = SimpleNamespace(accept=True)

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return bool(answers.accept)

    monkeypatch.setattr("beatneat.ui.plex_sync_controller.confirm_write", confirm)
    monkeypatch.setattr(controller, "plex_setup_blocker", lambda: None)
    monkeypatch.setattr(controller, "_new_sync_service", lambda: holder)
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: len(paths))
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: paths)

    def read(_session_factory: Any, folders: Any, tracks: Any, _tell: Any) -> Any:
        # The window's own database holds none of these files.
        named = paths if folders else tracks
        return ListedTracks.of((str(one), one.stem, "", "", None) for one in named), []

    monkeypatch.setattr("beatneat.ui.tools_open_plex._read_songs", read)
    window.tools_wiring.open_plex_sync_scope()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlexSyncForm)

    def idle() -> bool:
        return not (page.reading or page.busy or controller.sync_job.active())

    def ended() -> None:
        qtbot.waitUntil(idle, timeout=WAIT_MS)
        qtbot.wait(20)
        # After its last comparison the page asks on the next turn of the event loop.
        while not idle():
            qtbot.waitUntil(idle, timeout=WAIT_MS)
            qtbot.wait(20)

    page.compare_button.click()
    ended()
    yield SimpleNamespace(
        window=window,
        controller=controller,
        plex=plex,
        page=page,
        specs=specs,
        answers=answers,
        ended=ended,
    )
    if plex.hold is not None:
        plex.hold.set()
    window.close()


def _untick(page: PlexSyncForm, row: int) -> None:
    model = page.table.model()
    model.setData(model.index(row, TICK), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)


def _why_unticked(page: PlexSyncForm, row: int) -> str:
    """Why Sync took a row's tick off: its tooltip, and what a screen reader says too."""

    index = page.table.model().index(row, TICK)
    why = str(index.data(Qt.ItemDataRole.ToolTipRole) or "")
    assert str(index.data(Qt.ItemDataRole.AccessibleTextRole)).endswith(why)
    return why


def _pane(page: PlexSyncForm) -> str:
    return " ".join(label.text() for label in page.why.findChildren(QLabel) if label.isVisible())


def _update(opened: Any) -> None:
    opened.page.apply_button.click()
    opened.ended()


@pytest.mark.parametrize("merges", [True, False])
def test_all_ticked_is_compared_once_more_while_a_sync_can_merge(opened: Any, merges: bool) -> None:
    opened.plex.verify = True
    opened.plex.scope = {"merge_album_splits": merges}
    _again(opened)
    _update(opened)

    asked = 3 if merges else 2
    assert opened.plex.previews == [list(_NAMES)] * asked
    assert opened.plex.sent == [(list(_NAMES), f"preview-{asked}")]
    assert [spec.title for spec in opened.specs] == ["Update Plex for 3 tracks"]
    assert opened.page.steps.current == PAGE_DONE
    assert opened.page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE(n=3))


def test_some_ticked_plans_confirms_and_sends_exactly_those(opened: Any) -> None:
    _untick(opened.page, 1)
    opened.page.apply_button.click()
    opened.ended()

    assert opened.plex.previews[1:] == [["Lantern Song", "Pier"]]
    [spec] = opened.specs
    assert spec.title == "Update Plex for 2 tracks"
    assert [row.track.split(" · ")[0] for row in spec.rows] == ["Lantern Song", "Pier"]
    assert opened.plex.sent == [(["Lantern Song", "Pier"], "preview-2")]


def test_a_declined_confirmation_sends_nothing_and_keeps_the_ticks(opened: Any) -> None:
    opened.answers.accept = False
    _untick(opened.page, 1)
    opened.page.apply_button.click()
    opened.ended()

    assert len(opened.specs) == 1 and opened.plex.sent == []
    assert opened.page.outcome.message_label.text() == msg.TOOL_PAGE_PLAN_CANCELLED()
    assert [_tick(opened.page, row) for row in range(3)] == [
        Qt.CheckState.Checked,
        Qt.CheckState.Unchecked,
        Qt.CheckState.Checked,
    ]
    assert opened.page.apply_button.isEnabled()
    opened.answers.accept = True
    opened.page.apply_button.click()
    opened.ended()
    assert opened.plex.sent == [(["Lantern Song", "Pier"], "preview-3")]


def test_leaving_the_page_while_planning_gives_the_plan_up(opened: Any) -> None:
    opened.plex.hold = threading.Event()
    _untick(opened.page, 0)
    opened.page.apply_button.click()
    assert opened.page.phase == "plan"
    opened.page.header.back_button.click()
    opened.ended()

    assert opened.specs == [] and opened.plex.sent == []
    assert opened.page.outcome.message_label.text() == msg.TOOL_PAGE_PLAN_LEFT()


def test_cancel_while_planning_asks_nothing_and_keeps_the_comparison(opened: Any) -> None:
    opened.plex.hold = threading.Event()
    _untick(opened.page, 0)
    opened.page.apply_button.click()
    opened.page.run_line.cancel_button.click()
    opened.ended()

    assert opened.specs == [] and opened.plex.sent == []
    assert opened.page.outcome.message_label.text() == msg.TOOL_PAGE_PLAN_CANCELLED()
    assert opened.page.apply_button.isEnabled() and not opened.page.paused


def test_a_plan_that_finds_nothing_sends_nothing(opened: Any) -> None:
    opened.plex.missing = True  # Plex took the changes meanwhile
    _untick(opened.page, 0)
    opened.page.apply_button.click()
    opened.ended()

    assert opened.specs == [] and opened.plex.sent == []
    assert opened.page.outcome.message_label.text() == msg.PLEX_SYNC_ALREADY(n=2)
    assert [(row[0], _tick(opened.page, 0)) for row in _shown(opened.page)] == [
        ("Lantern Song", Qt.CheckState.Unchecked)
    ], "the row that was not ticked stays"
    assert not opened.page.apply_button.isEnabled()
    opened.plex.missing, opened.plex.same = False, {"Cinder", "Pier"}
    opened.page.table.rows.tick_all(True)
    _update(opened)
    assert [paths for paths, _id in opened.plex.sent] == [list(_NAMES)]


def test_all_ticked_that_match_by_now_say_so(opened: Any) -> None:
    opened.plex.missing = True
    _update(opened)

    assert opened.specs == [] and opened.plex.sent == []
    assert "already matches your 3 tracks" in opened.page.summary.headline_label.text()
    assert not opened.page.apply_button.isEnabled()


def test_a_cancelled_comparison_is_no_failure(opened: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(paths: list[Path], *, is_cancelled: Any = None, **_options: Any) -> dict[str, Any]:
        while not is_cancelled():
            threading.Event().wait(0.01)
        raise RuntimeError("Plex synchronization cancelled.")

    monkeypatch.setattr(opened.plex, "preview_plex_sync", refuse)
    opened.page.compare_button.click()
    assert opened.controller.sync_job.cancel()
    opened.ended()

    assert opened.page.outcome.message_label.text() == msg.PLEX_SYNC_CANCELLED()
    assert opened.page.outcome.tone == "neutral" and not opened.page.steps.stopped
    assert opened.page.steps.current == PAGE_SCOPE


def test_a_paused_comparison_continues_from_a_new_comparison(opened: Any) -> None:
    opened.plex.hold = threading.Event()
    opened.page.compare_button.click()
    opened.page.run_line.pause_button.click()
    opened.ended()
    assert opened.page.paused and opened.page.steps.current == PAGE_CHECK
    assert opened.page.findChild(QPushButton, "toolPageContinueButton").isEnabled()

    opened.plex.hold.set()
    opened.page.run_line.continue_button.click()
    opened.ended()
    assert opened.page.steps.current == PAGE_REVIEW and not opened.page.paused
    assert len(opened.plex.previews) == 3


def test_a_changed_selection_is_shown_before_it_is_compared(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = opened.window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 5)
    opened.page.compare_button.click()

    assert len(opened.plex.previews) == 1
    assert opened.page.steps.fact(PAGE_SCOPE) == "5 selected tracks"
    assert opened.page.outcome.message_label.text() == msg.TOOL_SYNC_SELECTION_CHANGED()
    opened.page.compare_button.click()
    opened.ended()
    assert len(opened.plex.previews) == 2


def test_the_folder_count_is_what_a_folder_comparison_reads(tmp_path: Path) -> None:
    from beatneat.db.repositories import InventoryRepository, RootRepository
    from beatneat.domain.scope import ScanRoot
    from beatneat.ui.tools_open_plex import _count_tracks

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    music, more = tmp_path / "Music", tmp_path / "More"
    with factory.begin() as session:
        for root in (music, more):
            root.mkdir()
            RootRepository(session).upsert_root(ScanRoot(root), available=True)
        for path, status in (
            (music / "Cinder.mp3", "ok"),
            (music / "Paper Moons" / "Pier.mp3", "ok"),
            (more / "Wharf.mp3", "ok"),
        ):
            InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=1, modified_time_ns=1, status=status
            )

    assert _count_tracks(factory, (music,)) == 2
    assert _count_tracks(factory, (music, more)) == 3
    assert _count_tracks(factory, (tmp_path / "Elsewhere",)) == 0


def test_a_file_that_needs_you_opens_in_review_or_in_library(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Path] = []
    monkeypatch.setattr(opened.controller, "open_attention_in_review", asked.append)
    reason = "Plex has not found this file yet."
    monkeypatch.setattr(
        opened.plex,
        "execute_plex_sync",
        lambda paths, **_options: {
            "track_count": len(paths),
            "attention_count": 1,
            "attention_items": [{"path": _path("Pier"), "message": reason}],
        },
    )
    assert [button.text() for button in opened.page.why.buttons] == [
        "Play",
        "Show in Library",
    ]
    opened.page.apply_button.click()
    opened.ended()

    buttons = {button.text(): button for button in opened.page.why.buttons}
    assert list(buttons) == ["Open in Review", "Open Plex settings", "Play", "Show in Library"]
    buttons["Open in Review"].click()
    assert asked == [Path(_path("Pier"))]


# Merges have no Undo ------------------------------------------------------------------------------


def _split(*names: str, albums: int = 2, album: str = "Paper Moons") -> dict[str, Any]:
    return {
        "album": album,
        "album_artist": "Mara Quill",
        "plex_album_count": albums,
        "paths": [_path(name) for name in names],
    }


def _parted(name: str, parent: str, differences: dict[str, Any] | None = None) -> dict[str, Any]:
    """A track of "Paper Moons" as Plex holds it: in the album ``parent``."""

    tags = {"title": name, "artist": "Mara Quill", "album": "Paper Moons"}
    return _item(
        name,
        differences,
        effective_expected={**tags, "album_artist": "Mara Quill", "date": "1994"},
        artwork_rating_key=parent,
        artist_rating_key="7",
        rating_key=f"track-{name}",
        plex_path=f"/music/{name}.mp3",
    )


def test_a_split_album_never_starts_ticked_and_has_its_own_tick(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    page.show_comparison(
        sync_review(
            _result(_LANTERN, _CINDER, _PIER, album_split_merges=[_split("Cinder", "Gull")])
        )
    )
    assert _shown(page)[2][0] == "Cinder"
    ticks = [_tick(page, row) for row in range(5)]
    on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
    assert ticks == [on, on, on, on, off], "the cover is separate from the merge"
    assert msg.PLEX_SYNC_MERGES_UNTICKED(n=1) in page.bar.why_label.text()
    page.apply_button.click()
    assert controller.applied == [["Lantern Song", "Cinder", "Pier"]]

    page.table.selectRow(4)
    assert "Gull" in str(page.why.why.facts)
    model = page.table.model()
    model.setData(model.index(4, TICK), on, Qt.ItemDataRole.CheckStateRole)
    assert [_tick(page, row) for row in range(5)] == [on] * 5, "the album and its other track"
    said = page.bar.why_label.text()
    assert said.startswith("Merges 1 split album. Plex has no Undo for a merge.")
    assert said.endswith("Activity can undo verified fields.") and "not ticked" not in said
    page.apply_button.click()
    assert len(controller.applied[1]) == 4


def test_the_bar_counts_the_merges_that_are_ticked_and_the_others(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    merges = [_split("Cinder", "Gull"), _split("Pier", "Wharf", album="Low Tide")]
    page.show_comparison(sync_review(_result(_LANTERN, album_split_merges=merges)))
    model = page.table.model()
    model.setData(model.index(2, TICK), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)

    assert _why(page) == [
        msg.PLEX_SYNC_MERGES_TICKED(n=1),
        msg.PLEX_SYNC_MERGES_OTHERS(n=1),
        msg.PLEX_SYNC_SENDS(),
        msg.PLEX_SYNC_BAR_NO_UNDO(),
    ]


def test_only_a_split_album_waits_for_its_tick(qtbot: Any) -> None:
    page, _controller = _page(qtbot)
    page.show_comparison(
        sync_review(_result(_item("Cinder"), album_split_merges=[_split("Cinder", "Gull")]))
    )
    assert page.summary.headline_label.text() == "1 change in 2 tracks"
    assert not page.apply_button.isEnabled()
    assert _why(page) == [msg.PLEX_SYNC_MERGES_UNTICKED(n=1), msg.PLEX_SYNC_BAR_NO_UNDO()]
    page.bar.all_button.click()
    assert page.apply_button.isEnabled()


def test_the_confirmation_names_every_merge_first() -> None:
    names = [f"Song {number}" for number in range(300)]
    merges = [_split(name, album=f"Album {name}") for name in names]
    review = sync_review(_result(_LANTERN, *map(_item, names), album_split_merges=merges))
    spec = sync_confirmation(review)

    assert [row.track.split(" · ")[0] for row in spec.rows[:300]] == [m["album"] for m in merges]
    assert len(spec.rows) == 302
    assert msg.PLEX_SYNC_CONFIRM_MERGES(n=300) in spec.summary
    assert spec.item_heading == "Track or album"
    assert sync_confirmation(sync_review(_result(_LANTERN))).item_heading == ""


def _ticked_all(opened: Any) -> None:
    opened.page.bar.all_button.click()
    opened.page.apply_button.click()
    opened.ended()


def _again(opened: Any) -> None:
    opened.page.compare_button.click()
    opened.ended()
    for row in opened.page.review.sent:
        if row.kind != "split":
            opened.page.table.rows.tick(row, True)


def test_a_split_album_that_changed_since_is_left_out(opened: Any) -> None:
    opened.plex.merges = [_split("Cinder", "Pier")]
    _again(opened)
    opened.plex.merges = [_split("Cinder", "Pier", albums=3)]  # another part appeared
    _ticked_all(opened)

    assert opened.plex.previews[-2:] == [list(_NAMES), ["Lantern Song"]]
    [spec] = opened.specs
    left = msg.PLEX_SYNC_LEFT_ALBUMS(n=1)
    assert [row.track.split(" · ")[0] for row in spec.rows] == ["Lantern Song"]
    assert spec.problems == (left,)
    assert [paths for paths, _id in opened.plex.sent] == [["Lantern Song"]]
    assert left in opened.page.outcome.message_label.text()
    assert [row[0] for row in _shown(opened.page)] == ["Paper Moons", "Lantern Song"]


def test_a_ticked_merge_that_did_not_change_is_sent(opened: Any) -> None:
    opened.plex.merges = [_split("Cinder", "Pier")]
    _again(opened)
    _ticked_all(opened)

    [spec] = opened.specs
    assert spec.rows[0].track.startswith("Paper Moons") and spec.problems == ()
    assert [paths for paths, _id in opened.plex.sent] == [["Lantern Song", "Cinder", "Pier"]]


def test_a_track_that_changed_since_is_left_out_with_the_reason(opened: Any) -> None:
    opened.plex.old["Pier"] = "Newer"
    _untick(opened.page, 0)
    opened.page.apply_button.click()
    opened.ended()

    left = msg.PLEX_SYNC_LEFT_TRACKS(n=1)
    assert opened.plex.previews[1:] == [["Cinder", "Pier"], ["Cinder"]]
    assert opened.specs[0].problems == (left,)
    assert opened.plex.sent == [(["Cinder"], "preview-3")]
    assert left in opened.page.outcome.message_label.text()


def test_what_was_left_out_has_no_tick_after_a_declined_question(opened: Any) -> None:
    """The next click sends nothing that changed since. The row says why, in words and to a
    screen reader."""

    opened.answers.accept = False
    opened.plex.old["Pier"] = "Newer"
    _untick(opened.page, 0)
    _update(opened)

    assert opened.plex.sent == []
    assert [_tick(opened.page, row) for row in range(3)] == [
        Qt.CheckState.Unchecked,
        Qt.CheckState.Checked,
        Qt.CheckState.Unchecked,
    ]
    why = msg.PLEX_SYNC_WHY_LEFT()
    assert [_why_unticked(opened.page, row) for row in range(3)] == ["", "", why]
    opened.page.table.selectRow(2)
    assert why in _pane(opened.page)
    opened.answers.accept = True
    _update(opened)
    assert [paths for paths, _id in opened.plex.sent] == [["Cinder"]]


def test_when_all_of_it_changed_nothing_is_sent(opened: Any) -> None:
    opened.plex.old["Pier"] = "Newer"
    _untick(opened.page, 0)
    _untick(opened.page, 1)
    opened.page.apply_button.click()
    opened.ended()

    assert opened.specs == [] and opened.plex.sent == []
    said = opened.page.outcome.message_label.text()
    assert said.startswith(msg.PLEX_SYNC_LEFT_NOTHING())
    assert msg.PLEX_SYNC_LEFT_TRACKS(n=1) in said


def test_a_track_shown_as_new_that_plex_lists_now_is_no_change() -> None:
    """A folder comparison looks tracks up by path only; that of ticked tracks looks further."""

    shown = sync_review(_result(_LANTERN, _PIER))
    found = _item("Pier", {"title": ("Pier", "Old")})
    again = shown.recheck({0, 1}, sync_review(_result(_LANTERN, found)))
    assert again.changed == frozenset() and again.review.sent[-1].plex_value == "Old"

    merged = sync_review(_result(_LANTERN, found, album_split_merges=[_split("Pier", "Gull")]))
    assert shown.recheck({0, 1}, merged).changed == {1}, "a merge that nobody saw is left out"


def test_a_merge_that_plex_did_not_get_is_listed_at_done(opened: Any) -> None:
    opened.plex.merges = [_split("Cinder", "Pier")]
    opened.plex.skipped = [
        {
            "release": {"album": "Paper Moons", "album_artist": "Mara Quill"},
            "source_paths": [_path("Cinder"), _path("Pier")],
            "message": "Synthetic reason.",
        }
    ]
    _again(opened)
    _ticked_all(opened)

    assert msg.PLEX_SYNC_DONE_SPLIT(n=1) in opened.page.outcome.message_label.text()
    album, *songs = _shown(opened.page)
    assert album[0] == "Paper Moons"
    assert {row[0] for row in songs} == set(_NAMES)
    assert all(row[1] == msg.PLEX_SYNC_UNREAD() for row in songs)
    assert "Synthetic reason." in opened.page.log.toPlainText()


def test_an_update_drops_the_windows_kept_plex_lists(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    dropped: list[str] = []
    for module, name in (
        ("plex_album_duplicate_operations", "invalidate_album_catalog_cache"),
        ("plex_artist_repair_operations", "invalidate_plex_artist_cache"),
    ):
        monkeypatch.setattr(
            f"beatneat.automation.{module}.{name}", lambda name=name: dropped.append(name)
        )
    _again(opened)
    assert dropped == [], "a comparison changes nothing"
    opened.page.apply_button.click()
    opened.ended()
    assert sorted(dropped) == ["invalidate_album_catalog_cache", "invalidate_plex_artist_cache"]


class _Server:
    """The background server: it follows runs, and pauses the first update."""

    def __init__(self, plex: _Plex) -> None:
        self.plex = plex
        self.runs: list[tuple[str, dict[str, Any], str | None]] = []
        self.ended: list[tuple[str, str]] = []

    def run_operation(
        self, operation: str, arguments: dict[str, Any], *, resume_id: Any = None, **_options: Any
    ) -> dict[str, Any]:
        self.runs.append((operation, arguments, resume_id))
        names = arguments.get("paths") or [_path("Lantern Song"), _path("Cinder")]
        paths = [Path(name) for name in names]
        if operation.endswith("preview"):
            return self.plex.preview_plex_sync(paths, is_cancelled=lambda: False)
        if sum(name.endswith("execute") for name, _arguments, _resume in self.runs) == 1:
            return {"desktop_paused_run_id": "run-1"}
        return self.plex.execute_plex_sync(paths, confirmation_id=arguments["confirmation_id"])

    def control(self, run_id: str, action: str) -> dict[str, Any]:
        self.ended.append((run_id, action))
        return {}


@pytest.mark.parametrize("some", [False, True])
def test_a_paused_folder_update_goes_on_as_folders_or_ends_for_ticked_tracks(
    opened: Any, monkeypatch: pytest.MonkeyPatch, some: bool
) -> None:
    """A run of folders cannot continue as a run of tracks: the server would refuse it."""

    server = _Server(opened.plex)
    controller, page = opened.controller, opened.page
    holder = LeaseHolder("Synthetic server", 1, "synthetic:1:token")
    monkeypatch.setattr(opened.window.writer_lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(
        controller,
        "_new_sync_service",
        lambda: _SyncService(lambda: opened.plex, server_factory=lambda: server),
    )
    controller.preview_tool_scope(page, True, (_FOLDER,))
    opened.ended()
    page.table.rows.tick_all(True)
    page.apply_button.click()
    opened.ended()
    assert page.paused and server.runs[-1][0] == "plex.folder_sync.execute"

    page.run_line.continue_button.click()  # compares again, then asks again
    opened.ended()
    page.table.rows.tick_all(True)
    if some:
        _untick(page, 0)
    page.apply_button.click()
    opened.ended()
    operation, arguments, resumed = server.runs[-1]
    if some:
        assert (operation, resumed) == ("plex.sync.execute", None)
        assert arguments["paths"] == [_path("Cinder")]
        assert server.ended == [("run-1", "cancel")]
    else:
        assert (operation, resumed) == ("plex.folder_sync.execute", "run-1")
        assert server.ended == []
    assert page.steps.current == PAGE_DONE


def test_plex_that_stops_answering_before_the_question_is_said_and_keeps_the_ticks(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def silent(_paths: list[Path], **_options: Any) -> dict[str, Any]:
        raise RuntimeError("Plex did not answer (synthetic).")

    _untick(opened.page, 0)
    monkeypatch.setattr(opened.plex, "preview_plex_sync", silent)
    opened.page.apply_button.click()
    opened.ended()

    said = opened.page.outcome.message_label.text()
    assert "stopped before anything was sent to Plex" in said and "changed" not in said
    assert "Plex did not answer (synthetic)." in opened.page.log.toPlainText()
    assert opened.page.outcome.tone == "danger"
    assert opened.specs == [] and opened.plex.sent == []
    assert [_tick(opened.page, row) for row in range(3)] == [
        Qt.CheckState.Unchecked,
        Qt.CheckState.Checked,
        Qt.CheckState.Checked,
    ]
    assert opened.page.apply_button.isEnabled()


# The second comparison ----------------------------------------------------------------------------


def test_an_album_that_plex_splits_after_the_comparison_is_not_merged(opened: Any) -> None:
    """Everything is ticked and no split is listed; then Plex splits an album."""

    opened.plex.merges = [_split("Cinder", "Pier")]
    _update(opened)

    left = msg.PLEX_SYNC_LEFT_TRACKS(n=2)
    assert opened.plex.previews[1:] == [list(_NAMES), ["Lantern Song"]]
    [spec] = opened.specs
    assert [row.field for row in spec.rows] == ["Title"] and spec.problems == (left,)
    assert [paths for paths, _id in opened.plex.sent] == [["Lantern Song"]]


def test_changes_of_files_that_were_not_listed_are_left_out(opened: Any) -> None:
    """Two files matched, so they had no row; then Plex splits their album."""

    opened.plex.same = {"Cinder", "Pier"}
    _again(opened)
    opened.plex.merges = [_split("Cinder", "Pier")]
    _update(opened)

    assert opened.plex.previews[-2:] == [list(_NAMES), ["Lantern Song"]]
    assert opened.specs[0].problems == (msg.PLEX_SYNC_LEFT_UNLISTED(n=2),)
    assert [paths for paths, _id in opened.plex.sent] == [["Lantern Song"]]


def test_when_all_that_was_ticked_changed_the_new_list_is_shown(opened: Any) -> None:
    opened.plex.old = dict.fromkeys(_NAMES, "Newer")
    _update(opened)

    assert opened.specs == [] and opened.plex.sent == []
    assert opened.page.outcome.message_label.text() == msg.PLEX_SYNC_NEW_LIST()
    assert [row[3] for row in _shown(opened.page)] == ["Newer"] * 3
    # The next click never sends what nobody has looked at.
    why = msg.TOOL_PAGE_NOT_CONFIRMED()
    assert [_why_unticked(opened.page, row) for row in range(3)] == [why] * 3
    assert not opened.page.apply_button.isEnabled()
    opened.page.bar.all_button.click()
    assert _why_unticked(opened.page, 0) == "" and why not in _pane(opened.page)
    _update(opened)
    assert [paths for paths, _id in opened.plex.sent] == [list(_NAMES)]


# Folders ------------------------------------------------------------------------------------------


def _folders(opened: Any) -> None:
    opened.page._count_tracks = None  # the window's own database holds none of these files
    opened.page.set_scope(3, (_FOLDER,))
    opened.page.scope_cards.cards[FOLDERS].button.click()
    _again(opened)


def test_folders_with_everything_ticked_are_scanned(opened: Any) -> None:
    _folders(opened)
    assert msg.PLEX_SYNC_NO_FOLDER_SCAN() not in opened.page.bar.why_label.text()
    _update(opened)

    assert opened.plex.roots == [[_FOLDER], [_FOLDER]], "the folders are compared once more"
    [spec] = opened.specs
    assert spec.problems == () and msg.PLEX_SYNC_CONFIRM_FOLDERS(n=1) in spec.summary
    assert opened.plex.sent == [([_FOLDER.stem], "preview-3")]


def test_folders_with_a_change_left_out_say_that_plex_scans_none(opened: Any) -> None:
    _folders(opened)
    _untick(opened.page, 0)
    assert msg.PLEX_SYNC_NO_FOLDER_SCAN() in opened.page.bar.why_label.text()
    _update(opened)

    assert opened.plex.roots == [[_FOLDER]], "only the ticked tracks are compared once more"
    assert opened.specs[0].problems == (msg.PLEX_SYNC_FOLDERS_NOT_SCANNED(),)
    assert [paths for paths, _id in opened.plex.sent] == [["Cinder", "Pier"]]


def test_a_new_track_among_the_ticked_ones_has_its_folder_scanned(opened: Any) -> None:
    """The bar and the question said that Plex scans no folder, and below that BeatNeat asks Plex
    to scan the new track's folder."""

    opened.plex.new = {"Pier"}
    _folders(opened)
    _untick(opened.page, 0)
    assert _why(opened.page) == [
        msg.PLEX_SYNC_SOME_FOLDERS(),
        msg.PLEX_SYNC_SENDS(),
        msg.PLEX_SYNC_WAITS(n=1),
        msg.PLEX_SYNC_BAR_NO_UNDO(),
    ]
    _update(opened)

    [spec] = opened.specs
    assert msg.PLEX_SYNC_CONFIRM_NEW(n=1) in spec.summary
    assert msg.PLEX_SYNC_STEP_SCAN() in spec.steps
    assert any("Lantern Song" in note and "Title" in note for note in spec.problems)


def test_with_tag_updates_off_the_button_counts_no_folder_of_the_other_tracks(
    opened: Any,
) -> None:
    opened.plex.new, opened.plex.scope = set(_NAMES), {"refresh_metadata": False}
    _folders(opened)
    assert opened.page.apply_button.text() == msg.PLEX_SYNC_SCAN_FOLDERS(n=1)
    _untick(opened.page, 0)
    assert opened.page.apply_button.text() == msg.PLEX_SYNC_CONFIRM_BUTTON_SCAN()
    assert msg.PLEX_SYNC_SOME_FOLDERS() in _why(opened.page)


def test_a_folder_scan_that_waits_for_a_merge_says_so(opened: Any) -> None:
    opened.plex.same, opened.plex.merges = set(_NAMES), [_split("Cinder", "Pier")]
    _folders(opened)
    assert not opened.page.apply_button.isEnabled()
    assert _why(opened.page) == [
        msg.PLEX_SYNC_MERGES_UNTICKED(n=1),
        msg.PLEX_SYNC_NO_FOLDER_SCAN(),
        msg.PLEX_SYNC_BAR_NO_UNDO(),
    ]
    _ticked_all(opened)
    assert opened.specs[0].problems == ()
    assert [paths for paths, _id in opened.plex.sent] == [[_FOLDER.stem]]


def test_a_scan_alone_is_compared_once_more_too(opened: Any) -> None:
    opened.plex.same = set(_NAMES)
    _folders(opened)
    opened.plex.merges = [_split("Cinder", "Pier")]
    _update(opened)
    assert opened.specs == [] and opened.plex.sent == [], "the scan would merge an album"
    assert opened.page.outcome.message_label.text() == msg.PLEX_SYNC_NEW_LIST()

    opened.plex.merges = []
    _again(opened)
    _update(opened)
    assert opened.specs[0].title == "Scan 1 folder in Plex"
    assert [paths for paths, _id in opened.plex.sent] == [[_FOLDER.stem]]


# Whole albums in Plex -----------------------------------------------------------------------------


def _new_cover(name: str, parent: str) -> dict[str, Any]:
    return _parted(name, parent, {"artwork": ("present", "present · different Plex image")})


def test_the_cover_changes_of_one_album_are_ticked_together(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    items = (_new_cover("Cinder", "1"), _new_cover("Pier", "2"), _new_cover("Gull", "1"))
    page.show_comparison(sync_review(_result(*items)))
    assert [row[4] for row in _shown(page)] == [_COVER] * 3
    assert page.why.why is not None and page.why.why.note == msg.PLEX_SYNC_COVERS_TOGETHER(
        n=2, album="Paper Moons"
    )

    _untick(page, 2)
    on, off = Qt.CheckState.Checked, Qt.CheckState.Unchecked
    assert [_tick(page, row) for row in range(3)] == [off, on, off]
    page.apply_button.click()
    assert controller.applied == [["Pier"]]


def test_a_cover_that_belongs_to_a_merge_has_its_own_tick() -> None:
    items = (_new_cover("Cinder", "1"), _parted("Pier", "2"), _new_cover("Gull", "1"))
    review = sync_review(_result(*items, album_split_merges=[_split("Cinder", "Pier")]))
    assert {t for row in review.sent if row.kind != "split" for t in row.tracks} == {0, 2}
    assert review.together({2}) == {0, 2}


def _moves(name: str, parent: str, **more: Any) -> dict[str, Any]:
    return _parted(name, parent, {"album_artist": ("Mara Quill", "Mara Quill feat. Example")})


def test_part_of_an_album_that_moves_is_a_warning(opened: Any, monkeypatch: Any) -> None:
    items = {name: _moves(name, "1") for name in _NAMES}
    monkeypatch.setattr(
        opened.plex,
        "preview_plex_sync",
        lambda paths, **_options: _result(*(items[path.stem] for path in paths)),
    )
    _again(opened)
    warning = msg.PLEX_SYNC_PARTED(n=1)
    assert warning not in opened.page.bar.why_label.text(), "the whole album moves"
    assert opened.page.why.why.text == msg.PLEX_SYNC_WHY_ALBUM()

    _untick(opened.page, 0)
    assert warning in opened.page.bar.why_label.text()
    _update(opened)
    assert opened.specs[0].problems == (warning,)


def test_a_track_that_joins_an_album_already_in_plex_says_so() -> None:
    there = (_parted("Cinder", "1"), _parted("Pier", "1"))
    moved = _moves("Gull", "2")
    review = sync_review(_result(*there, moved))

    [row] = review.rows
    says = "Mara Quill · joins the album Paper Moons already in Plex"
    assert row.result == says and review.changing == {2}
    assert [change.after for change in sync_confirmation(review).rows] == [says]
    assert review.joined({2}) == {0, 1}, "its tracks are compared along, so that it joins"

    # Alone in Plex, in another folder with another date, or with merges off, it joins nothing.
    elsewhere = {**there[0], "source_path": "C:/Synthetic/Other/Cinder.mp3"}
    elsewhere["effective_expected"] = {**elsewhere["effective_expected"], "date": "2001"}
    for items, scope in (
        ([moved], {}),
        ([elsewhere, moved], {}),
        ([*there, moved], {"merge_album_splits": False}),
    ):
        assert [row.joins for row in sync_review(_result(*items, scope=scope)).rows] == [""]


def test_an_album_that_appears_after_the_comparison_is_news() -> None:
    moved = _moves("Gull", "2")
    shown = sync_review(_result(moved))
    joins = sync_review(_result(_parted("Cinder", "1"), moved))
    assert shown.recheck({0}, joins).changed == {0}
    assert joins.recheck({1}, joins).changed == frozenset()


@pytest.mark.parametrize("column", [TICK, TRACK, FIELD])
def test_the_frame_of_the_current_cell_goes_round_the_whole_cell(qtbot: Any, column: int) -> None:
    """Round the text only, it looked like a second, empty checkbox."""

    page, _controller = _page(qtbot)
    page.show_comparison(sync_review(_result(_LANTERN)))
    option = QStyleOptionViewItem()
    option.widget = page.table
    option.rect = QRect(0, 0, 120, 30)
    pictures = []
    for focus in (QStyle.StateFlag.State_None, QStyle.StateFlag.State_HasFocus):
        option.state = QStyle.StateFlag.State_Enabled | focus
        picture = QPixmap(option.rect.size())
        picture.fill(Qt.GlobalColor.black)
        painter = QPainter(picture)
        page.table.itemDelegate().paint(painter, option, page.table.model().index(0, column))
        painter.end()
        pictures.append(picture.toImage())
    differs = {
        (x, y)
        for x in range(120)
        for y in range(30)
        if pictures[0].pixel(x, y) != pictures[1].pixel(x, y)
    }
    assert differs == {
        (x, y) for x in range(120) for y in range(30) if x in {0, 119} or y in {0, 29}
    }


# From Library -------------------------------------------------------------------------------------


@pytest.mark.parametrize("folders", [False, True])
def test_librarys_menu_opens_the_page_and_compares_at_once(
    opened: Any, monkeypatch: pytest.MonkeyPatch, folders: bool
) -> None:
    monkeypatch.setattr(opened.controller, "selected_sync_roots", lambda: (_FOLDER,))
    opened.window.navigation.setCurrentRow(Workspace.LIBRARY)
    if folders:
        opened.controller.start_manual_plex_folder_sync()
    else:
        opened.controller.start_manual_plex_sync()
    opened.ended()

    assert opened.window.tools_workspace.pages.currentWidget() is opened.page
    assert opened.page.scope_cards.value() == (FOLDERS if folders else TRACKS)
    assert len(opened.plex.previews) == 2 and len(opened.plex.roots) == int(folders)
    assert opened.page.steps.current == PAGE_REVIEW and opened.specs == []
    opened.page.header.back_button.click()
    assert opened.window.navigation.currentRow() == Workspace.LIBRARY


def test_the_albums_view_compares_its_own_tracks_on_the_page(opened: Any) -> None:
    paths = (Path(_path("Gull")), Path(_path("Wharf")))
    opened.window.navigation.setCurrentRow(Workspace.LIBRARY)
    opened.window.library_page._albums_sync_plex(paths)
    opened.ended()

    assert opened.window.tools_workspace.pages.currentWidget() is opened.page
    assert opened.plex.previews[-1] == ["Gull", "Wharf"]
    assert opened.page.steps.fact(PAGE_SCOPE) == "2 selected tracks"
    _update(opened)
    assert [sent for sent, _id in opened.plex.sent] == [["Gull", "Wharf"]]

    opened.window.tools_wiring.open_plex_sync_scope()  # from Tools: Library's selection again
    _again(opened)
    assert opened.plex.previews[-1] == list(_NAMES)


@pytest.mark.parametrize(
    ("phase", "error", "said"),
    [
        ("preview", "x", msg.SYNC_DIALOG_COMPARE_STOPPED),
        ("execute", "x", msg.SYNC_DIALOG_UPDATE_STOPPED),
        ("execute", _CHECK_CHANGED_MARKER, msg.SYNC_DIALOG_CHANGED),
    ],
)
def test_what_a_stopped_sync_says_is_found_in_the_texts(phase: str, error: str, said: Any) -> None:
    """The reason is English first; only a sentence that is in the texts is translated."""

    reason = plex_failure_reason(phase, error)
    assert _failure_notice(reason) == said()
    # Activity can know less than Plex received, so no sentence sends the person there.
    assert "Activity" not in said.text

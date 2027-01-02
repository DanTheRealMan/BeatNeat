"""0.9.9: the Tools page is one list; the groups fold, the search opens tools."""

from __future__ import annotations

from collections.abc import Iterator
from copy import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QLocale, QObject, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.application.library_checkup import CheckupRunOverview
from beatneat.application.tool_states import BadgeFacts, ToolState
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import RecentToolsRepository, ToolAuditRecord
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.tools_list import DUPLICATES, group_badge, list_words, row_facts, row_touches
from beatneat.ui.tools_list_page import APPROVALS, RunningTool
from beatneat.ui.tools_search import find_tools
from beatneat.ui.tools_workspace import NO_HISTORY_STATE, ToolsCallbacks, ToolsWorkspace

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
LISTED = {tool.key for group in TOOL_GROUPS for tool in group.tools}
NEVER = ToolState("not_started", "Never run")


def _audit(found: int, *, days: float = 1, stale: bool = False) -> ToolState:
    record = ToolAuditRecord(NOW - timedelta(days=days), found, f"{found} example findings.")
    return ToolState(
        "ready" if found else "applied",
        f"{found} to fix" if found else "OK",
        audit=record,
        audit_stale=stale,
    )


class _Hub:
    """The workspace over an empty library, and what it asked the window for."""

    def __init__(self, qtbot: Any, tmp_path: Path, **options: Any) -> None:
        self.asked: list[tuple[str, str]] = []
        self.plex = True
        self.reason: str | None = None
        self.writes = True
        self.engine = create_database(tmp_path / "tools.sqlite3")
        self.factory = create_session_factory(self.engine)

        def note(kind: str) -> Any:
            return lambda *what: self.asked.append((kind, *(str(item) for item in what)))

        self.tools = ToolsWorkspace(
            self.factory,
            lambda: object(),
            ToolsCallbacks(
                note("open"),
                note("help"),
                note("plex"),
                note("wrote"),
                open_duplicates=note("duplicates"),
                search_help=note("search help"),
                add_music_folder=note("add folder"),
            ),
            plex_enabled=lambda: self.plex,
            defer_reads=lambda: False,
            audit_writes_allowed=lambda: self.writes,
            tool_write_blocker=lambda _action, _retry: self.reason,
            **options,
        )
        qtbot.addWidget(self.tools)
        self.page = self.tools.list_page
        self.tools.resize(1040, 760)
        self.tools.show()

    def show(self, **states: ToolState) -> None:
        known = {key: NEVER for key in TOOLS_BY_KEY} | states
        self.tools._apply_states(known, CheckupRunOverview(1200))

    def shown(self) -> list[str]:
        return [
            key for key, row in self.page._rows.items() if row.isVisibleTo(self.page.scroll_area)
        ]


@pytest.fixture
def hub(qtbot: Any, tmp_path: Path) -> Iterator[_Hub]:
    made = _Hub(qtbot, tmp_path)
    yield made
    made.tools.shutdown()
    made.engine.dispose()


def test_all_groups_open_and_a_folded_group_reports_its_findings(hub: _Hub) -> None:
    hub.show(genres=_audit(12))
    groups = hub.tools.groups
    assert all(group.open for group in groups.values())
    assert {"genres", "plex_sync"} <= set(hub.shown())
    assert groups["covers"].badge is None
    groups["covers"].header.click()
    hub.show(genres=_audit(9))
    assert not groups["covers"].open and "genres" not in hub.shown()
    assert "plex_sync" in hub.shown()
    assert groups["covers"].badge is not None
    assert groups["covers"].badge.text() == "Need attention · 1"


def test_all_groups_open_when_nothing_needs_the_person(hub: _Hub) -> None:
    hub.show()
    assert all(group.open for group in hub.tools.groups.values())


def test_the_groups_hold_the_catalog_and_the_duplicates_workspace(hub: _Hub) -> None:
    hub.show()
    assert [group.key for group in TOOL_GROUPS] == [
        "covers",
        "audio",
        "review",
        "plex",
    ]
    assert set(hub.tools.rows) == LISTED
    assert [group.note.text() for group in hub.tools.groups.values()] == [
        "3 tools",
        "4 tools",
        "3 tools",
        "4 tools",
    ]
    row = hub.page.duplicates_row
    assert row is not None and row.badge is None
    hub.tools.show_duplicate_checkup_counts(3, 0)
    assert row.badge is not None and row.badge.text() == "3 groups to review"
    row.click()
    assert hub.asked == [("duplicates",)]


def test_a_row_says_what_it_touches_and_is_the_button(hub: _Hub) -> None:
    hub.show(credits=_audit(12))
    hub.page.finder.setText("Credits")
    row = hub.page.results.rows[0]
    assert [chip.text() for chip in row.chips] == ["File tags"]
    assert row.accessibleName().startswith(
        "Activity · Repair earlier changes (was Credits), File tags, "
    )
    assert row.accessibleName().endswith("12 to fix")
    assert row.accessibleDescription() == TOOLS_BY_KEY["credits"].what
    row.click()
    assert hub.tools.run_page.adapter is not None
    assert hub.tools.run_page.adapter.key == "credits"


@pytest.mark.parametrize(
    ("key", "touches"),
    [
        ("research", ("reads",)),
        ("plex_artists", ("plex",)),
        ("media_servers", ("server", "files")),
        ("plex_sidecars", ("files",)),
        ("rolled_back_approvals", ("records",)),
        ("comment_frames", ("files",)),
    ],
)
def test_what_a_tool_touches(key: str, touches: tuple[str, ...]) -> None:
    assert row_touches(TOOLS_BY_KEY[key]) == touches


def test_a_badge_states_only_what_is_saved() -> None:
    def badge(key: str, state: ToolState) -> tuple[str, str] | None:
        shown = row_facts(key, state, NOW).badge
        return None if shown is None else (shown.style, shown.text)

    assert badge("credits", _audit(12)) == ("ready", "12 to fix")
    assert badge("look_alikes", _audit(12)) == ("ready", "12 to review")
    clear = ToolAuditRecord(NOW - timedelta(days=3), 0, "Nothing found.")
    saved = ToolState("not_started", "No repairs yet", audit=clear)
    assert badge("credits", saved) == ("applied", "OK · 3 days ago")
    old = badge("credits", _audit(0, days=20, stale=True))
    assert old is not None and old[0] == "hint" and old[1].endswith("files changed since")
    assert badge("credits", NEVER) == ("not_started", "Never run")
    # A tool that keeps no history says nothing; one that records its runs never ran.
    assert badge("playlists", NO_HISTORY_STATE) is None
    assert badge("tempo_key", NO_HISTORY_STATE) == ("not_started", "Never run")
    moment = BadgeFacts("conversion", NOW - timedelta(days=1), NOW)
    ran = ToolState("not_started", "Last conversion · 1 day ago", badge=moment)
    assert badge("lossless", ran) == ("fact", "Last conversion · 1 day ago")
    damaged = ToolState("blocked", "1 damaged", "1 of 1,200 files")
    assert badge("integrity", damaged) == ("blocked", "1 damaged")
    assert row_facts("integrity", damaged).attention


def test_a_group_has_one_badge() -> None:
    clear = {"credits": row_facts("credits", _audit(0), NOW)}
    old = {"release_ids": row_facts("release_ids", _audit(0, stale=True), NOW)}
    never = {"genres": row_facts("genres", NEVER, NOW)}
    ran = ToolState("not_started", "Last run", badge=BadgeFacts("activity", NOW, NOW))
    one = {"release_ids": row_facts("release_ids", _audit(3), NOW)}
    broken = {"integrity": row_facts("integrity", ToolState("blocked", "1 damaged"), NOW)}

    def words(facts: dict[str, Any]) -> tuple[str, str] | None:
        badge = group_badge(facts)
        return None if badge is None else (badge.style, badge.text)

    assert words(clear) == ("applied", "Nothing to fix")
    # One tool that is clear does not speak for the others.
    assert words(clear | never) == words(clear | old) == ("fact", "1 of 2 tools up to date")
    open_tools = group_badge(clear | old | never)
    assert open_tools is not None and open_tools.tip.endswith("Genres and Release IDs.")
    assert words(never) == ("not_started", "Never run")
    assert words(one | clear) == ("ready", "3 to fix")
    assert words(one | broken) == ("blocked", "2 need attention")
    # A run is no check: it does not say that nothing is wrong.
    assert words({"lossless": row_facts("lossless", ran, NOW)}) is None


@pytest.mark.parametrize("computer", ["C", "de_DE", "ja_JP"])
def test_names_in_a_sentence_follow_its_language_not_the_computers(
    monkeypatch: pytest.MonkeyPatch, computer: str
) -> None:
    monkeypatch.setattr(QLocale, "system", staticmethod(lambda: QLocale(computer)))
    assert QLocale.system().name() == computer
    assert list_words(["Genres", "Release IDs"]) == "Genres and Release IDs"


def test_the_filters_show_their_tools_and_count_them(hub: _Hub) -> None:
    hub.show(genres=_audit(12), integrity=ToolState("blocked", "1 damaged"))
    chips = hub.page.chips
    assert chips.count("all") == 14
    assert chips.count("attention") == 2
    chips.buttons["attention"].click()
    assert set(hub.shown()) == {"genres", "integrity"}
    assert not hub.tools.groups["plex"].isVisibleTo(hub.tools)
    chips.buttons["all"].click()
    hub.page.impact.setCurrentIndex(hub.page.impact.findData("reads"))
    assert "research" in hub.shown() and "genres" not in hub.shown()
    hub.tools.groups["review"].header.click()
    assert "research" not in hub.shown() and "integrity" in hub.shown()
    # Back at All, the groups are as they were.
    hub.page.clear_filters.click()
    assert {"genres", "integrity"} <= set(hub.shown())


def test_a_filter_without_a_tool_says_so(hub: _Hub) -> None:
    hub.show()
    hub.page.chips.buttons["attention"].click()
    assert hub.page.none_here.isVisibleTo(hub.tools) and not hub.shown()
    hub.page.chips.buttons["all"].click()
    assert not hub.page.none_here.isVisibleTo(hub.tools)


def test_one_button_folds_and_unfolds_every_group(hub: _Hub) -> None:
    hub.show()
    button = hub.page.fold_button
    assert button.text() == "Collapse all groups"
    button.click()
    assert button.text() == "Expand all groups" and not hub.shown()
    button.click()
    assert all(group.open for group in hub.tools.groups.values())
    assert set(hub.shown()) == {*LISTED, DUPLICATES}


def test_the_arrows_go_through_the_list_and_enter_opens(qtbot: Any, hub: _Hub) -> None:
    hub.show()
    headings = [group.header for group in hub.tools.groups.values()]
    headings[0].setFocus()
    qtbot.keyClick(headings[0], Qt.Key.Key_Down)
    first = hub.tools.rows["folder_art"]
    assert hub.page.focusWidget() is first
    qtbot.keyClick(first, Qt.Key.Key_Up)
    assert hub.page.focusWidget() is headings[0]
    qtbot.keyClick(headings[0], Qt.Key.Key_Return)
    assert not hub.tools.groups["covers"].open
    qtbot.keyClick(headings[0], Qt.Key.Key_Down)
    assert hub.page.focusWidget() is headings[1]


def test_the_search_opens_a_tool_from_the_keyboard(qtbot: Any, hub: _Hub) -> None:
    hub.show()
    finder, results = hub.tools._finder, hub.page.results
    finder.setFocus()
    qtbot.keyClicks(finder, "frames")
    assert results.rows and hub.page.everything.isVisibleTo(hub.tools)
    names = [match.name for match in results.matches]
    assert (
        "Activity · Repair earlier changes (was Copied comments)" in names
        and len(names) > 1
        and results.current == 0
    )
    qtbot.keyClick(finder, Qt.Key.Key_Up)
    assert results.current == len(names) - 1
    qtbot.keyClick(finder, Qt.Key.Key_Down)
    assert results.current == 0 and hub.page.focusWidget() is finder
    chosen = results.matches[0].key
    qtbot.keyClick(finder, Qt.Key.Key_Return)
    adapter = hub.tools.run_page.adapter
    assert ("open", chosen) in hub.asked or (adapter is not None and adapter.key == chosen)
    # Back keeps the filtered directory.
    hub.tools.show_list()
    assert finder.text() == "frames" and hub.page.everything.isVisibleTo(hub.tools)


def test_escape_clears_the_search(qtbot: Any, hub: _Hub) -> None:
    hub.show()
    hub.tools._finder.setText("credits")
    qtbot.keyClick(hub.tools._finder, Qt.Key.Key_Escape)
    assert not hub.tools._finder.text()
    assert not hub.page.results.isVisibleTo(hub.tools)


def test_a_search_without_a_match_offers_the_closest_and_help(hub: _Hub) -> None:
    hub.show()
    hub.tools._finder.setText("credts")
    results = hub.page.results
    assert not results.matches and "credts" in results.no_match.text()
    assert results.closest[0].text() == "Activity · Repair earlier changes (was Credits)"
    results.help_button.click()
    assert hub.asked == [("search help", "credts")]
    results.closest[0].click()
    assert hub.tools.run_page.adapter is not None
    assert hub.tools.run_page.adapter.key == "credits"


def test_without_plex_its_group_says_what_needs_it(hub: _Hub) -> None:
    hub.plex = False
    hub.show()
    group = hub.tools.groups["plex"]
    assert group.open and "2 tools" in group.note.text()
    note = hub.page.plex_note
    assert note.isVisibleTo(hub.tools)
    words = note.findChild(QLabel, "toolsPlexSetupText")
    assert words is not None and "Sync to Plex" in words.text()
    assert {"playlists", "media_servers"} <= set(hub.shown())
    assert "plex_sync" not in hub.shown()
    # Playlists then changes files, not Plex.
    assert hub.tools.rows["playlists"].touches == ("files",)
    setup = note.findChild(QPushButton, "toolsPlexSetupButton")
    assert setup is not None
    setup.click()
    assert hub.asked == [("plex",)]
    hub.plex = True
    hub.tools.update_plex_visibility()
    assert not note.isVisibleTo(hub.tools) and "plex_sync" in hub.shown()
    # A search that is open follows too.
    hub.tools._finder.setText("sync to plex")
    hub.plex = False
    hub.tools.update_plex_visibility()
    assert "plex_sync" not in [match.key for match in hub.page.results.matches]


def test_an_empty_library_says_what_comes_first(hub: _Hub) -> None:
    known = {key: NEVER for key in TOOLS_BY_KEY}
    known["cover_facts"] = ToolState("not_started", "Never run", scope_tracks=0)
    hub.tools._apply_states(known, CheckupRunOverview(0))
    panel = hub.page.checkup_panel
    assert panel.heading.text() == "Scan your music first"
    assert not panel.check_button.isVisibleTo(hub.tools)
    panel.folder_button.click()
    assert hub.asked == [("add folder",)]
    # The tour points at this panel, and every tool stays reachable.
    assert panel.objectName() == "toolsCheckupHeader" and hub.shown()


def test_the_running_tool_shows_above_the_list(hub: _Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.show()
    running: list[RunningTool | None] = [RunningTool("Credits", "check", "40 of 100 tracks done")]
    monkeypatch.setattr(hub.page, "_running", lambda: running[0])
    hub.page.refresh_running()
    banner = hub.page.running_banner
    assert banner.isVisibleTo(hub.tools)
    assert banner.text.startswith("Credits is checking · 40 of 100 tracks done")
    assert hub.page.show_button.text() == "Show Credits"
    assert not hub.page.dont_wait_button.isVisibleTo(hub.tools)
    assert hub.page._running_timer.isActive()
    running[0] = RunningTool("Credits", "write", "", "Genres")
    hub.page.refresh_running()
    assert banner.text.startswith("Genres opens when Credits finishes")
    assert hub.page.dont_wait_button.isVisibleTo(hub.tools)
    running[0] = None
    hub.page.refresh_running()
    assert not banner.isVisibleTo(hub.tools) and not hub.page._running_timer.isActive()


def test_a_tool_asked_for_while_another_runs_waits_on_the_list(
    qtbot: Any, hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub.show(credits=_audit(3))
    page = hub.tools.run_page
    hub.tools.open_tool("credits")
    hub.tools.show_list()
    busy = [True]
    monkeypatch.setattr(type(page), "busy", property(lambda _self: busy[0]))
    hub.page.finder.setText("Release IDs")
    hub.page.results.rows[0].click()
    # The list stays open and says what waits; nothing about the running tool is lost.
    assert hub.tools.pages.currentWidget() is hub.page
    assert hub.tools.pending_tool == "release_ids"
    assert hub.page.running_banner.text.startswith("Release IDs opens when Credits finishes")
    hub.page.show_button.click()
    assert hub.tools.pages.currentWidget() is page and hub.tools.pending_tool == "release_ids"
    hub.tools.show_list()
    assert hub.tools.pending_tool == "release_ids"
    busy[0] = False
    hub.tools._on_run_busy_changed(False, page)
    qtbot.waitUntil(lambda: hub.tools.pages.currentWidget() is page)
    assert page.adapter is not None and page.adapter.key == "release_ids"
    assert hub.tools.pending_tool is None


def test_dont_wait_drops_the_waiting_tool(hub: _Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.show()
    hub.tools.open_tool("credits")
    hub.tools.show_list()
    monkeypatch.setattr(type(hub.tools.run_page), "busy", property(lambda _self: True))
    hub.page.finder.setText("Release IDs")
    hub.page.results.rows[0].click()
    hub.page.dont_wait_button.click()
    assert hub.tools.pending_tool is None
    assert hub.page.running_banner.text.startswith("Credits is running")


def test_back_from_a_finding_returns_to_the_check_up(qtbot: Any, hub: _Hub) -> None:
    hub.show(credits=_audit(12))
    hub.page.checkup_panel.menu.actions()[-1].trigger()
    checkup = hub.tools._checkup
    assert hub.tools.pages.currentWidget() is checkup
    checkup._visible_rows()[0].button.click()
    page = hub.tools.run_page
    assert hub.tools.pages.currentWidget() is page
    qtbot.waitUntil(lambda: not page.busy)
    assert page.back_button.text() == "Back to Library check-up"
    page.back_button.click()
    assert hub.tools.pages.currentWidget() is checkup
    checkup.back_requested.emit()
    assert hub.tools.pages.currentWidget() is hub.page


def test_a_window_that_only_reads_says_so_and_asks_at_the_click(hub: _Hub) -> None:
    hub.show()
    asked: list[bool] = []
    hub.reason = ReadOnlyReason("Another window writes.", "run", lambda: asked.append(True))
    hub.tools.refresh_write_access()
    notice = hub.page.notice
    assert notice.isVisibleTo(hub.tools) and not asked
    notice.switch_button.click()
    assert asked == [True]
    hub.reason = None
    hub.tools.refresh_write_access()
    assert not notice.isVisibleTo(hub.tools)


def test_the_tools_used_last_are_remembered(hub: _Hub) -> None:
    def saved() -> tuple[str, ...]:
        with hub.factory() as session:
            return RecentToolsRepository(session).load()

    hub.tools.refresh_states()
    hub.page.finder.setText("Credits")
    hub.page.results.rows[0].click()
    hub.tools.show_list()
    hub.page.finder.setText("Release IDs")
    hub.page.results.rows[0].click()
    hub.tools.show_list()
    assert saved() == ("release_ids", "credits")
    hub.page.finder.clear()
    hub.page.chips.buttons["recent"].click()
    assert set(hub.shown()) == {"release_ids", "credits"}
    # A window that does not write remembers it until it closes.
    hub.writes = False
    hub.tools.open_tool("comment_frames")
    hub.tools.show_list()
    assert hub.page.chips.count("recent") == 1
    assert set(hub.shown()) == {"release_ids", "credits", "comment_frames"}
    assert saved() == ("release_ids", "credits")


def test_back_and_forward_do_not_change_what_was_used_last(hub: _Hub) -> None:
    hub.tools.refresh_states()
    hub.tools.open_tool("credits")
    hub.tools.open_tool("release_ids")
    hub.tools.restore_place("tool:credits")
    assert hub.tools._recent == ("release_ids", "credits")


def test_a_tool_opened_before_the_states_are_read_is_remembered(hub: _Hub) -> None:
    hub.tools.open_tool("credits")
    hub.tools.show_list()
    assert hub.tools._recent == ("credits",)


@pytest.mark.parametrize("width", [560, 800, 1040, 1600])
def test_nothing_is_cut_at_any_width(hub: _Hub, width: int) -> None:
    register_bundled_fonts()
    hub.tools.setStyleSheet(stylesheet_for_theme("light", "large"))
    hub.show(credits=_audit(0, days=20, stale=True), integrity=ToolState("blocked", "1 damaged"))
    hub.page.fold_button.click()
    hub.page.fold_button.click()
    hub.tools.resize(width, 900)
    for _ in range(4):
        QApplication.processEvents()
    area = hub.page.scroll_area
    assert area.widget().width() <= area.viewport().width()
    for row in (*hub.tools.rows.values(), hub.page.duplicates_row):
        assert row is not None
        name = row.findChild(QLabel, "toolRowName")
        assert name is not None
        for label in (*row.chips, *([row.badge] if row.badge is not None else [])):
            assert label.height() >= label.heightForWidth(label.width()), (
                row.entry.key,
                label.text(),
            )
            right = label.mapTo(row, label.rect().topRight()).x()
            assert right <= row.width(), (row.entry.key, label.text())
    # A row in the list says what it is for only when the search found it.
    hub.page.finder.setText("plex")
    for _ in range(4):
        QApplication.processEvents()
    found = [row for row in hub.tools.rows.values() if row.isVisible()]
    assert len(found) > 2
    for row in found:
        what = row.findChild(QLabel, "toolRowWhat")
        assert what is not None and what.isVisible()
        assert what.height() >= what.heightForWidth(what.width()), (row.entry.key, what.text())


def test_the_lost_approvals_tool_stays_after_undo(
    hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.rolled_back_approval_operations import RolledBackApprovalOperations

    waiting: list[int | Exception] = [0]

    def notice(_self: object) -> dict[str, object]:
        if isinstance(waiting[0], Exception):
            raise waiting[0]
        return {"count": waiting[0]}

    monkeypatch.setattr(RolledBackApprovalOperations, "notice", notice)
    hub.show(credits=_audit(12))
    note = hub.tools.groups["review"].note
    listed = 3
    assert "rolled_back_approvals" not in hub.shown() and f"{listed} tools" in note.text()
    # The search finds it all the same, and what the person used last stays in "Recently used".
    hub.page.finder.setText("Lost approvals")
    assert [match.key for match in hub.page.results.matches] == ["rolled_back_approvals"]
    hub.page.finder.clear()
    hub.page.set_recent(("rolled_back_approvals",))
    hub.page.chips.buttons["recent"].click()
    assert hub.shown() == ["rolled_back_approvals"]
    hub.page.chips.buttons["all"].click()
    # Some wait: the row says how many and asks for attention.
    waiting[0] = 3
    hub.tools.refresh_states()  # as after every Apply, and when Tools opens again
    hub.page.finder.setText("Lost approvals")
    row = hub.page.results.rows[0]
    assert APPROVALS in hub.shown() and "1 tool" in note.text()
    assert row.badge is not None and row.badge.text() == "3 to fix" and row.facts.attention
    waiting[0] = 0
    hub.tools.refresh_states()
    assert APPROVALS in hub.shown() and not row.facts.attention
    # They can't be counted: the tool stays in the list, without a number.
    waiting[0] = RuntimeError("synthetic")
    hub.tools.show_list()
    assert "rolled_back_approvals" in hub.shown() and row.badge is None


def test_a_real_library_without_lost_approvals_counts_none(hub: _Hub) -> None:
    from beatneat.ui.tools_workspace import _waiting_approvals

    assert _waiting_approvals(hub.tools._session_factory) == 0


def test_the_lost_approvals_are_counted_in_the_background_in_the_desktop(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import get_ident

    from beatneat.automation.rolled_back_approval_operations import RolledBackApprovalOperations

    threads: list[int] = []

    def notice(_self: object) -> dict[str, object]:
        threads.append(get_ident())
        return {"count": 2}

    monkeypatch.setattr(RolledBackApprovalOperations, "notice", notice)
    engine = create_database(tmp_path / "background.sqlite3")
    tools = ToolsWorkspace(
        create_session_factory(engine),
        lambda: None,
        ToolsCallbacks(lambda _key: None, lambda _topic: None, lambda: None, lambda _key: None),
        plex_enabled=lambda: False,
        defer_reads=lambda: True,
    )
    qtbot.addWidget(tools)
    try:
        tools.refresh_states()
        qtbot.waitUntil(lambda: tools.list_page._row_facts(APPROVALS).attention, timeout=10_000)
        assert len(threads) == 1 and get_ident() not in threads
    finally:
        tools.shutdown()
        engine.dispose()


class _OwnWindows(QObject):
    """The widgets that showed as a window of their own: a flash on the person's screen."""

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and not isinstance(watched, ToolsWorkspace)
        ):
            self.shown.append(watched.objectName() or type(watched).__name__)
        return False


def test_no_part_of_the_pages_shows_as_a_window_of_its_own(qtbot: Any, tmp_path: Path) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    watcher = _OwnWindows()
    application.installEventFilter(watcher)
    try:
        hub = _Hub(qtbot, tmp_path)
        hub.show(credits=_audit(12), genres=_audit(0), release_ids=_audit(3, stale=True))
        hub.tools._apply_states(
            {"credits": _audit(12), "genres": _audit(0), "release_ids": _audit(0, stale=True)},
            CheckupRunOverview(1200, 20, NOW, 125, 14),
        )
        hub.tools.complete()
        hub.page.fold_button.click()
        hub.page.fold_button.click()
        hub.page.finder.setText("bpm")
        hub.page.finder.setText("zzzz")
        hub.page.finder.clear()
        hub.plex = False
        hub.tools.update_plex_visibility()
        hub.reason = ReadOnlyReason("This window only reads.", "run", lambda: None)
        hub.tools.show_checkup()
        hub.tools.show_list()
        QApplication.processEvents()
        assert watcher.shown == []
        hub.tools.shutdown()
        hub.engine.dispose()
    finally:
        application.removeEventFilter(watcher)


def test_the_lost_approvals_show_when_the_states_cannot_be_read(
    qtbot: Any, hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.ui.tools_workspace as workspace

    def broken(*_what: Any) -> Any:
        raise RuntimeError("synthetic")

    monkeypatch.setattr(workspace, "_waiting_approvals", lambda _factory: 4)
    monkeypatch.setattr(workspace, "_read_hub_state", broken)
    hub.tools._defer_reads = lambda: True
    hub.tools.refresh_states()
    qtbot.waitUntil(lambda: hub.page._row_facts(APPROVALS).attention, timeout=10_000)


def test_the_newer_of_the_check_and_the_live_state_is_the_news() -> None:
    def words(key: str, state: ToolState) -> str:
        badge = row_facts(key, state, NOW).badge
        assert badge is not None
        return badge.text

    def live(kind: str, days: float, **more: Any) -> BadgeFacts:
        return BadgeFacts(kind, NOW - timedelta(days=days), NOW, **more)

    found = ToolAuditRecord(NOW - timedelta(days=5), 9, "Nine example files wait.")
    # Synced after the check that found nine: they are synced.
    after = ToolState("applied", "Synced · 1 day ago", badge=live("sync", 1), audit=found)
    assert words("plex_sync", after) == "Synced · 1 day ago"
    assert words("plex_sync", replace(after, audit_stale=True)) == "Synced · 1 day ago"
    # Files changed after that sync: it is no promise for them.
    changed = live("sync", 1, changed_at=NOW - timedelta(hours=2))
    assert words("plex_sync", replace(after, badge=changed)).endswith("files changed since")
    # Synced before the check: the check is the news, and never "Synced" when it found some.
    before = replace(after, badge=live("sync", 9))
    assert words("plex_sync", before) == "9 to review"
    assert "Synced" not in words("plex_sync", replace(before, audit_stale=True))
    clean = ToolAuditRecord(NOW - timedelta(days=5), 0, "No damage found.")
    broken = ToolState("blocked", "3 damaged", badge=live("integrity", 1), audit=clean)
    assert words("integrity", broken) == "3 damaged"
    whole = ToolState("applied", "No damage", badge=live("integrity", 1), audit=found)
    assert words("integrity", whole) == "No damage"
    covers = ToolState("applied", "All covers read", badge=live("covers", 1), audit=found)
    assert words("cover_facts", covers) == "All covers read"
    assert not row_facts("cover_facts", covers, NOW).attention


def test_check_this_again_starts_a_check_or_says_open(
    hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.library_checkup import CHECKUP_TOOLS

    started: list[str] = []
    monkeypatch.setattr(
        type(hub.tools.run_page), "audit", lambda page, *_a, **_k: started.append(page.adapter.key)
    )
    kinds: set[bool] = set()
    for key in CHECKUP_TOOLS:
        hub.show(**{key: _audit(3, days=20, stale=True)})
        hub.tools.show_checkup()
        started.clear()
        hub.asked.clear()
        checks = hub.tools.checks_on_opening(key)
        row = next(row for row in hub.tools._checkup._visible_rows() if row.key == key)
        assert row.button.text() == ("Check this again" if checks else "Open"), key
        row.button.click()
        # What the button says is what happens, and nothing else.
        assert bool(started) is checks, key
        if checks:
            assert hub.tools._origin is not None and hub.tools._origin[0] == "Library check-up"
        kinds.add(checks)
    assert kinds == {True, False}


def test_a_page_the_window_opens_goes_back_to_the_check_up(hub: _Hub) -> None:
    from beatneat.ui.tool_catalog import ADAPTERS

    tools = hub.tools
    # The window answers a tool without a shared page by opening one, as Music health does.
    tools._callbacks = replace(
        tools._callbacks, open_dialog=lambda _key: tools.open_tool("health", adapter=adapter)
    )
    adapter = copy(ADAPTERS["credits"])
    adapter.key = "health"
    hub.show(integrity=_audit(3, days=20, stale=True))
    tools.show_checkup()
    tools._review_checkup("integrity")
    assert tools.pages.currentWidget() is tools.run_page
    assert tools.run_page.back_button.text() == "Back to Library check-up"
    tools.run_page.back_button.click()
    assert tools.pages.currentWidget() is tools._checkup
    # Opened from the list, the same page goes back to the list.
    tools.show_list()
    tools.open_tool("integrity")
    assert tools._origin is None


def test_a_screen_reader_hears_what_the_search_found(
    hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.ui.tools_list as listed

    said: list[str] = []
    monkeypatch.setattr(listed, "announce", lambda _w, words, *_a, **_k: said.append(words))
    hub.show()
    hub.page.finder.setText("cover")
    count = len(hub.page.results.matches)
    assert count > 1 and said == [f"{count} tools found"]
    hub.page.finder.setText("credts")
    assert "No tool matches “credts”." in said[-1] and "Credits" in said[-1]
    said.clear()
    hub.page.finder.clear()
    assert said == [] and hub.page.everything.isVisibleTo(hub.tools)


def test_enter_opens_the_only_tool_close_to_a_typing_slip(qtbot: Any, hub: _Hub) -> None:
    hub.show()
    finder, results = hub.page.finder, hub.page.results
    finder.setText("credts")
    assert not results.matches and len(results.closest) == 1
    assert results.closest[0].text().endswith("(was Credits)")
    qtbot.keyClick(finder, Qt.Key.Key_Return)
    adapter = hub.tools.run_page.adapter
    assert adapter is not None and adapter.key == "credits"
    # More than one: the person chooses.
    hub.tools.show_list()
    results.show_matches("example", (), find_tools("cover", tuple(TOOLS_BY_KEY.values()))[:2])
    assert len(results.closest) == 2 and not results.open_current()


def test_the_write_question_of_the_list_reads_as_a_sentence(hub: _Hub) -> None:
    actions: list[str] = []
    hub.page._actions = replace(
        hub.page._actions, write_blocker=lambda action, _retry: actions.append(action)
    )
    hub.page.refresh_write_access()
    assert set(actions) == {"make changes with the tools"}


def test_the_media_servers_row_names_the_tasks_that_wait(hub: _Hub) -> None:
    # Each task's check is saved for itself; the row gets their sum and their names.
    said = "Kodi: 3 changes wait. JRiver: 2 playlists differ."
    record = ToolAuditRecord(NOW - timedelta(days=1), 5, said)
    hub.show(media_servers=ToolState("ready", "5 to fix", audit=record))
    row = hub.tools.rows["media_servers"]
    assert row.badge is not None and row.badge.text() == "5 to review"
    assert row.badge.toolTip() == said
    hub.tools.show_checkup()
    finding = next(row for row in hub.tools._checkup._visible_rows() if row.key == "media_servers")
    assert finding.count.text() == "5" and finding.toolTip() == said


def test_home_opens_the_check_up_itself(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    window = MainWindow(create_session_factory(create_database(tmp_path / "home.sqlite3")))
    qtbot.addWidget(window)
    try:
        window.shell._home_destination("checkup")
        tools = window.tools_workspace
        assert tools.pages.currentWidget() is tools._checkup
        # A tool the person left open is not in the way.
        tools.open_tool("credits")
        window.navigation.setCurrentRow(Workspace.HOME)
        window.shell._home_destination("checkup")
        assert window.navigation.currentRow() == Workspace.TOOLS
        assert tools.pages.currentWidget() is tools._checkup
        # Home's Continue finds the page of the check-up's job.
        tools.show_list()
        job = tools._checkup_job
        assert job is not None and tools.show_job(job.job)
        assert tools.pages.currentWidget() is tools._checkup
    finally:
        window.close()


def test_tab_from_an_expanded_group_reaches_its_first_tool(hub: _Hub, qtbot: Any) -> None:
    from PySide6.QtCore import Qt

    hub.show(credits=_audit(12))
    hub.tools.activateWindow()
    group = hub.tools.groups["covers"]
    group.header.setFocus()
    qtbot.waitUntil(group.header.hasFocus)
    qtbot.keyClick(group.header, Qt.Key.Key_Tab)
    assert hub.tools.rows[hub.shown()[0]].hasFocus()


def test_directory_intersection_and_destinations(hub: _Hub) -> None:
    hub.show(credits=_audit(3))
    page = hub.page
    assert [len(page._entries(g)) for g in TOOL_GROUPS] == [4, 9, 4, 5]
    assert page.destination_count() == 14
    # Moving a registration in the directory preserves its internal family.
    assert TOOLS_BY_KEY["cover_facts"].group == "tags"
    assert TOOLS_BY_KEY["changed_files"].group == "audio"
    assert TOOLS_BY_KEY["media_servers"].group == "servers"
    assert page.impact_count("reads") == 3
    page.impact.setCurrentIndex(page.impact.findData("tags"))
    page.chips.buttons["attention"].click()
    page.finder.setText("repair")
    assert "repair_files" not in hub.shown()
    page.finder.setText("credits")
    assert hub.shown() == ["credits"]
    page.descriptions.click()
    assert not page._rows["credits"].purpose.isVisibleTo(page)
    page.clear_filters.click()
    assert page.impact.currentData() == "all" and not page.finder.text()
    page.finder.setText("Check Plex repeats")
    assert page.results.matches[0].opens == "plex_playlist_repeats"
    hub.plex = False
    page.refresh()
    assert not page.results.matches
    assert len(page._eligible()) == 19
    assert page.destination_count() == 12
    assert page.impact.findData("plex") == -1
    page.finder.setText("Build or update")
    assert page.results.matches[0].opens == "plex_playlists"


def test_no_change_is_not_a_first_run_and_live_results_can_age(hub: _Hub) -> None:
    from beatneat.application.tool_states import BadgeFacts

    hub.show(
        plex_artists=ToolState("not_started", "No repairs yet"),
        album_duplicates=ToolState("not_started", "No merges yet"),
        folder_art=ToolState("not_started", "No changes yet"),
        integrity=ToolState("ready", "1 to check again", badge=BadgeFacts("outdated", count=1)),
        plex_sync=ToolState(
            "applied",
            "Synced",
            badge=BadgeFacts("sync", NOW - timedelta(days=1), NOW, changed_at=NOW),
        ),
    )
    page = hub.page
    page.chips.buttons["never"].click()
    assert "genres" in hub.shown()
    assert not {"plex_artists", "album_duplicates", "folder_art"}.intersection(hub.shown())
    page.chips.buttons["stale"].click()
    assert set(hub.shown()) == {"plex_sync", "integrity"}
    page.chips.buttons["done"].click()
    assert "plex_sync" not in hub.shown()


def test_return_preserves_filtered_directory_focus_and_scroll(
    qtbot: Any, hub: _Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Back reads the saved checks again. Keep the same library and enough rows to scroll.
    saved = {key: NEVER for key in TOOLS_BY_KEY}
    saved.update(
        integrity=_audit(3), genres=_audit(4), artist_names=_audit(8), folder_art=_audit(12)
    )
    monkeypatch.setattr(
        "beatneat.ui.tools_workspace._read_hub_state",
        lambda _factory: (saved, CheckupRunOverview(1200)),
    )
    hub.tools.refresh_states()
    page = hub.page
    page.checkup_panel.toggle.click()
    page.impact.setCurrentIndex(page.impact.findData("tags"))
    page.chips.buttons["never"].click()
    page.descriptions.click()
    page.finder.setFocus()
    hub.tools.resize(750, 335)
    page.finder.setText("credits")
    qtbot.wait(20)
    scroll = page.scroll_area.verticalScrollBar()
    scroll.setValue(scroll.maximum())
    before = scroll.value()
    assert before > 0
    qtbot.keyClick(page.finder, Qt.Key.Key_Return)
    assert hub.tools.run_page.adapter.key == "credits"
    hub.tools.show_list()
    qtbot.wait(40)
    assert page.focusWidget() is page.finder and page.finder.text() == "credits"
    assert page.impact.currentData() == "tags" and page.chips.value() == "never"
    assert not page.descriptions.isChecked() and scroll.value() == before


def test_stacked_labels_keep_values_and_do_not_offer_unavailable_posters(hub: _Hub) -> None:
    hub.show(credits=_audit(3))
    page = hub.page
    page.finder.setText("credits")
    row = page._rows["credits"]
    row.reflow(True)
    assert row.status.text() == "3 to fix"
    assert row.impact.text() == "File tags"
    assert row.impact_caption.isVisibleTo(page) and row.status_caption.isVisibleTo(page)
    row.reflow(False)
    assert not row.impact_caption.isVisibleTo(page)
    hub.plex = False
    page.refresh()
    page.finder.setText("Folder artwork")
    assert "Plex" not in page._rows["folder_art"].purpose.text()
    assert "Plex" not in page._rows["artist_names"].purpose.text()
    page.finder.setText("write a cover")
    assert "tags" in page._rows["cover_only"].purpose.text()

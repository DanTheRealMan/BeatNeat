"""0.9.9: every tool page works with the keyboard alone: Tab goes down the page as it is read, from
the first button to Apply and back, no stop is without a name, and none keeps the focus.

``test_every_tool_from_the_first_step_to_apply_and_back`` goes through all registered tools, so a
tool that moves to the redesigned page is covered from then on. A page of its own in the shared
frame (``ToolShell``) calls ``tool_pages.tab_stops`` in its own test."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from tests.ui import plex_playlist_page as playlists
from tests.ui import plex_sidecar_page as sidecars
from tests.ui import test_v099d_plex_sync as plex_sync
from tests.ui import test_v099i_genres as genres
from tests.ui import test_v099k_cover_facts as covers
from tests.ui import test_v099k_decode_check as decode
from tests.ui import test_v099l_musicbrainz_check as matches
from tests.ui import test_v099l_research as research
from tests.ui.test_v099a_tool_page import _Service
from tests.ui.tool_pages import idle, open_page, spoken, tab_stops
from tests.ui.tool_stand_in import StandIn

from beatneat.ui.focus_order import focus_run
from beatneat.ui.plex_sync_rows import sync_review
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_inspector import WhyInspector, tool_results_with_detail
from beatneat.ui.tool_model import (
    ToolFilter,
    Why,
)
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_scope import ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell


def _down_the_page(qtbot: Any, shell: ToolShell, state: str) -> list[QWidget]:
    """Tab from Back to the last button or list that is on, and Shift+Tab back again."""

    qtbot.wait(50)  # what was just shown is laid out: a pane scrolls or not
    ends = [
        stop
        for stop in focus_run(shell)
        if stop.isVisible() and stop.isEnabled() and stop.focusPolicy() & Qt.FocusPolicy.TabFocus
    ]
    there = tab_stops(qtbot, shell.header.back_button, ends[-1])
    parts = (
        shell.header,
        shell.notice,
        shell.scope,
        shell.outcome,
        shell.summary,
        shell.run_line,
        shell.filters,
        *(shell.splitter.widget(index) for index in range(shell.splitter.count())),
        shell.below,
        shell.bar,
    )
    places = [
        next(n for n, part in enumerate(parts) if part is stop or part.isAncestorOf(stop))
        for stop in there
    ]
    names = [stop.objectName() for stop in there]
    assert places == sorted(places), f"{state}: Tab jumps on the page: {names}"
    lists = {view for view in shell.findChildren(QTableView) if view.isVisible()}
    assert lists <= {*there}, f"{state}: Tab never reaches a list: {names}"
    assert tab_stops(qtbot, there[-1], there[0], back=True) == there[::-1], state
    return there


@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_every_tool_from_the_first_step_to_apply_and_back(qtbot: Any, key: str) -> None:
    tool = StandIn(ADAPTERS[key])
    page, _specs = open_page(qtbot, _Service(), tool)
    if not on_new_page(tool):
        # The older look goes with its last tool. Until then its list lets the focus go, too.
        page.audit_button.click()
        idle(qtbot, page, lambda: bool(page.rows))
        page.activateWindow()
        qtbot.waitUntil(page.isActiveWindow)
        page.table.setFocus()
        QTest.keyClick(page.table, Qt.Key.Key_Tab)
        reached = QApplication.focusWidget()
        assert reached is not None and reached is not page.table
        return
    view = page._view
    assert view is not None
    for spec in tool.filters:
        if spec.kind == "cards":
            page.set_filter_values({spec.key: spec.choices[-1][1]})

    def check() -> None:
        page.audit_button.click()
        idle(qtbot, page, lambda: bool(page.rows))

    check()
    page.table.selectRow(0)
    # Why stands below the results, then beside them. The limit follows the letters: another
    # test of the same process may have loaded the app's own, narrower ones.
    limit = view.shell.WIDE_LETTERS * view.shell.fontMetrics().averageCharWidth()
    for width in (min(700, limit - 40), 1900):
        page.resize(width, 800)
        qtbot.waitUntil(lambda wide=width >= limit: view.shell.wide is wide)
        stops = _down_the_page(qtbot, view.shell, f"checked, {width} wide")
        assert page.apply_button in stops or not page.apply_button.isVisible()
    if page.apply_button.isVisible():
        page.set_checked(["one"])
        page.apply_button.click()
        idle(qtbot, page, page.undo_button.isVisible)
        page.table.selectRow(0)
        stops = _down_the_page(qtbot, view.shell, "applied")
        assert page.undo_button in stops
    tool.paused = True
    check()
    assert page.check_paused()
    page.table.selectRow(0)
    assert page.continue_button in _down_the_page(qtbot, view.shell, "paused")


def _cards_and_chips() -> tuple[ToolFilter, ...]:
    choices = (("Whole library", "all"), ("One folder", "folder"), ("The selection", "picked"))
    return (
        ToolFilter("scope", "What to check", kind="cards", choices=choices),
        ToolFilter(
            "show",
            "Show",
            kind="chips",
            choices=(("All", "all"), ("Some", "some")),
            match=lambda _row, _value: True,
        ),
    )


def _reach(qtbot: Any, start: QWidget, wanted: Callable[[QWidget], bool]) -> QWidget:
    start.setFocus()
    for _press in range(30):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        focus = QApplication.focusWidget()
        assert focus is not None
        if wanted(focus):
            return focus
    raise AssertionError("Tab never got there")


def test_tab_reaches_the_chosen_card_and_the_chosen_chip(qtbot: Any) -> None:
    """Also before one of them was ever clicked: a page opens with a choice made for it."""

    tool = StandIn(ADAPTERS["release_ids"])
    tool.filters = _cards_and_chips()
    page, _specs = open_page(qtbot, _Service(), tool)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    view = page._view
    assert view is not None
    cards, chips = view.cards["scope"], view.chips["show"]

    def card(widget: QWidget) -> bool:
        return cards.isAncestorOf(widget)

    # None is chosen yet: one stop, the first. The arrow keys go on, Space chooses.
    assert _reach(qtbot, page.back_button, card) is cards.cards["all"].button
    QTest.keyClick(cards.cards["all"].button, Qt.Key.Key_Tab)
    assert not card(QApplication.focusWidget())
    page.set_filter_values({"scope": "folder", "show": "some"})
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    chosen = cards.cards["folder"].button
    assert _reach(qtbot, page.back_button, card) is chosen
    QTest.keyClick(chosen, Qt.Key.Key_Right)
    assert cards.value() == "picked"
    assert QApplication.focusWidget() is cards.cards["picked"].button
    assert _reach(qtbot, page.back_button, card) is cards.cards["picked"].button
    assert _reach(qtbot, page.back_button, chips.isAncestorOf) is chips.buttons["some"]


def test_the_arrow_keys_go_through_the_results_and_space_ticks(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), StandIn(ADAPTERS["release_ids"]))
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    page.audit_button.setFocus()
    QTest.keyClick(page.audit_button, Qt.Key.Key_Return)
    idle(qtbot, page, lambda: bool(page.rows))
    assert QApplication.focusWidget() is page.table  # the results are what the person waits for
    assert [row.key for row in page.checked_rows()] == ["one", "two"]
    QTest.keyClick(page.table, Qt.Key.Key_Down)
    QTest.keyClick(page.table, Qt.Key.Key_Space)
    assert [row.key for row in page.checked_rows()] == ["one"]
    QTest.keyClick(page.table, Qt.Key.Key_Space)
    assert [row.key for row in page.checked_rows()] == ["one", "two"]


def test_cards_that_are_offered_anew_have_one_stop(qtbot: Any) -> None:
    cards = ScopeCards([ScopeChoice("a", "A"), ScopeChoice("b", "B")])
    qtbot.addWidget(cards)
    cards.set_value("b")
    cards.set_choices([ScopeChoice("c", "C"), ScopeChoice("d", "D")])
    stops = [
        value
        for value, card in cards.cards.items()
        if card.button.focusPolicy() & Qt.FocusPolicy.TabFocus
    ]
    assert stops == ["c"]


def test_the_page_scrolls_from_any_button_and_is_no_stop_itself(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), StandIn(ADAPTERS["release_ids"]))
    page.resize(900, 260)
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    assert page._view is not None
    scroll = page._view.shell.page_scroll
    bar = scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    assert spoken(scroll) == page.title_label.text()
    assert not scroll.focusPolicy() & Qt.FocusPolicy.TabFocus
    page.back_button.setFocus()
    QTest.keyClick(page.back_button, Qt.Key.Key_PageDown)
    assert bar.value() > 0


def test_a_long_why_is_a_stop_with_a_name_and_a_short_one_is_none(qtbot: Any) -> None:
    why = WhyInspector()
    qtbot.addWidget(why)
    why.resize(300, 240)
    why.show()
    scroll = why.findChild(QScrollArea, "toolPageWhyScroll")
    assert isinstance(scroll, QScrollArea) and spoken(scroll)
    why.show_why(Why("One", "", "An example kept what it had before. " * 60))
    qtbot.waitUntil(lambda: bool(scroll.focusPolicy() & Qt.FocusPolicy.TabFocus))
    why.show_why(Why("One", "", "Short."))
    qtbot.waitUntil(lambda: not scroll.focusPolicy() & Qt.FocusPolicy.TabFocus)


def test_from_outside_tab_enters_at_the_top_and_shift_tab_at_apply(qtbot: Any) -> None:
    """The window's other parts lead into the page in its order, before Tab was pressed in it."""

    window = QWidget()
    qtbot.addWidget(window)
    column = QVBoxLayout(window)
    before, after = QPushButton("Before"), QPushButton("After")
    shell = ToolShell("Example", touches=("files", "undo"), writing=bool, running=bool)
    for widget in (before, shell, after):
        column.addWidget(widget)
    window.resize(1000, 800)
    window.show()
    # Parts that come later: after the bar was made.
    table, field = QTableView(), QPushButton("Choose a folder")
    table.setAccessibleName("Results")
    table.setTabKeyNavigation(False)
    shell.set_body(table)
    shell.add_scope(field, QLabel("What it covers"))
    shell.bar.apply_button.setEnabled(True)
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    qtbot.wait(20)
    before.setFocus()
    QTest.keyClick(before, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is shell.header.back_button
    after.setFocus()
    QTest.keyClick(after, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
    assert QApplication.focusWidget() is shell.bar.apply_button
    stops = tab_stops(qtbot, before, after)
    wanted = [field, shell.summary.check_button, table, shell.bar.apply_button]
    assert [stop for stop in stops if stop in wanted] == wanted


def test_a_list_beside_its_detail_lets_tab_go(qtbot: Any) -> None:
    table = QTableView()
    from PySide6.QtGui import QStandardItem, QStandardItemModel

    model = QStandardItemModel(table)
    for name in ("one", "two"):
        model.appendRow([QStandardItem(name), QStandardItem("")])
    table.setModel(model)
    splitter = tool_results_with_detail(table)
    qtbot.addWidget(splitter)
    splitter.show()
    splitter.activateWindow()
    qtbot.waitUntil(splitter.isActiveWindow)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is splitter.widget(1)


def _covers(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page = covers._page(qtbot, monkeypatch)
    page._on_coverage("coverage", covers._coverage(1_479, 1_203, changed=3))
    return page


def _decode(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page = decode._page(qtbot, decode._Service())
    decode._choose(page, 0)
    return page


def _genres(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    return genres.checked(qtbot, genres.Service())


def _matches(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    job = matches._job(matches.FakeService())
    page = matches._page(qtbot, job, matches._Call(matches._LIBRARY), matches._Call({}))
    monkeypatch.setattr(page, "end_of_test", (job.shutdown, page.shutdown), raising=False)
    page.show()
    return page


def _playlists(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, _asked = playlists.playlist_page(qtbot, playlists.PlaylistService())
    page.recipe.setCurrentIndex(page.recipe.findData(playlists.LATE))
    playlists.settle(qtbot, page)
    return page


def _sidecars(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    return sidecars.sidecar_page(qtbot, sidecars.SidecarService(existing=sidecars.OLD_XML))[0]


def _research(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page = research.Run(qtbot).page
    page.set_scope(research.CHOSEN, research._scope(3))
    page.set_report(research._REPORT)
    return page


def _sync(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, _controller = plex_sync._page(qtbot)
    result = plex_sync._result(plex_sync._LANTERN, plex_sync._CINDER, plex_sync._WHARF)
    page.show_comparison(sync_review(result))
    page.table.selectRow(0)
    return page


_OWN_PAGES: dict[str, Callable[[Any, pytest.MonkeyPatch], ToolShell]] = {
    "cover_facts_dialog": _covers,
    "decode_verify_dialog": _decode,
    "genres_page": _genres,
    "musicbrainz_recheck_page": _matches,
    "plex_playlists_dialog": _playlists,
    "plex_sidecars_page": _sidecars,
    "plex_sync_form": _sync,
    "research_page": _research,
}


@pytest.mark.parametrize("name", _OWN_PAGES)
def test_a_page_of_its_own_goes_down_and_back_too(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    page = _OWN_PAGES[name](qtbot, monkeypatch)
    try:
        for width in (760, 1900):
            page.resize(width, 800)
            qtbot.wait(20)
            _down_the_page(qtbot, page, f"{width} wide")
    finally:
        for end in getattr(page, "end_of_test", ()):
            end()


_UI = Path(__file__).parents[2] / "src" / "beatneat" / "ui"


def test_every_page_in_the_shared_frame_has_a_keyboard_test() -> None:
    """A page that fills ``ToolShell`` itself is in no list of adapters: its own test walks it."""

    frame = re.compile(r"class (\w+)\(ToolShell\b|\bToolShell\(")
    own: Mapping[str, str] = {
        path.stem: path.read_text(encoding="utf-8")
        for path in _UI.rglob("*.py")
        if path.stem not in {"tool_shell", "tool_page_view"}
    }
    walked = "\n".join(
        text
        for path in Path(__file__).parent.glob("test_*.py")
        if re.search(r"tab_stops\(|Key_Tab\b", text := path.read_text(encoding="utf-8"))
    )
    missing = [
        name
        for name, text in own.items()
        if name not in _OWN_PAGES and frame.search(text) and f"beatneat.ui.{name} " not in walked
    ]
    assert missing == [], "test these pages with tests.ui.tool_pages.tab_stops"

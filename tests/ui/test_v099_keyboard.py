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
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QTableView,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from tests.ui import mood_library as moods
from tests.ui import playlists_page_fakes as arranging
from tests.ui import plex_playlist_page as playlists
from tests.ui import plex_sidecar_page as sidecars
from tests.ui import test_audio_trim_page as trim
from tests.ui import test_v0910p_integrity_check as integrity
from tests.ui import test_v0910q_changed_files as changed
from tests.ui import test_v0910r_measuring_page as measuring
from tests.ui import test_v0913_split_album_page as splits
from tests.ui import test_v099d_plex_sync as plex_sync
from tests.ui import test_v099i_genres as genres
from tests.ui import test_v099k_cover_facts as covers
from tests.ui import test_v099k_decode_check as decode
from tests.ui import test_v099l_musicbrainz_check as matches
from tests.ui import test_v099l_research as research
from tests.ui.look_alikes_pages import look_alikes_page
from tests.ui.test_v099a_tool_page import _Service
from tests.ui.tool_pages import idle, open_page, spoken, tab_stops
from tests.ui.tool_stand_in import StandIn

from beatneat.ui.focus_order import focus_run
from beatneat.ui.look_alikes_cards import CopyPanel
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
    frame: tuple[QWidget, ...] = (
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
    # A page may put the status line into its body: then it is read there.
    parts = [
        part
        for part in frame
        if not any(other is not part and other.isAncestorOf(part) for other in frame)
    ]
    places = [
        next(n for n, part in enumerate(parts) if part is stop or part.isAncestorOf(stop))
        for stop in there
    ]
    names = [stop.objectName() for stop in there]
    assert places == sorted(places), f"{state}: Tab jumps on the page: {names}"
    lists = {view for view in shell.findChildren(QTableView) if view.isVisible()}
    assert lists <= {*there}, f"{state}: Tab never reaches a list: {names}"
    assert tab_stops(qtbot, there[-1], there[0], back=True) == there[::-1], state
    assert len({*there}) == len(there), f"{state}: Tab comes to a control twice: {names}"
    for control in _controls(shell):
        name = control.objectName() or type(control).__name__
        assert spoken(control), f"{state}: a control without a name: {name}"
        assert control in there or _beside_a_stop(control, there), f"{state}: no Tab to {name}"
    return there


_CONTROLS = (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)


def _controls(shell: ToolShell) -> list[QWidget]:
    """What can be used on the page now. A part of another control, such as the field of a number
    box or the header of a table, is not one of its own."""

    return [
        control
        for control in shell.findChildren(QWidget)
        if isinstance(control, _CONTROLS)
        and not isinstance(control, (QHeaderView, QScrollBar))
        and control.isVisible()
        and control.isEnabled()
        and not isinstance(control.parentWidget(), _CONTROLS)
    ]


def _beside_a_stop(control: QWidget, stops: list[QWidget]) -> bool:
    """Of choices of which one holds, Tab reaches one and the arrow keys reach the others."""

    group = control.group() if isinstance(control, QAbstractButton) else None
    return group is not None and any(button in stops for button in group.buttons())


def _decisions(shell: ToolShell) -> list[object]:
    """What the person decided on this page: the ticks in its lists, and Keep or Remove."""

    ticks = [
        model.index(row, column).data(Qt.ItemDataRole.CheckStateRole)
        for table in shell.findChildren(QTableView)
        if (model := table.model()) is not None
        for row in range(min(20, model.rowCount()))
        for column in range(model.columnCount())
    ]
    kept = [
        button.isChecked()
        for card in shell.findChildren(CopyPanel)
        for button in card.choice.findChildren(QPushButton)
    ]
    return [*ticks, *kept]


def _arrows_decide_nothing(shell: ToolShell, stops: list[QWidget]) -> None:
    """From each button that is no choice of what the page shows, the arrow keys only move."""

    cards = shell.findChildren(CopyPanel)
    before = _decisions(shell)
    for stop in stops:
        if not isinstance(stop, QPushButton) or stop.group() is not None or not stop.isVisible():
            continue
        stop.setFocus(Qt.FocusReason.TabFocusReason)
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left):
            focus = QApplication.focusWidget()
            if focus is None or not shell.isAncestorOf(focus):
                break
            alone = isinstance(focus, QAbstractButton) and focus.group() is None
            if not alone and not any(card.isAncestorOf(focus) for card in cards):
                break  # there the keys choose what the page shows, as in any row of choices
            QTest.keyClick(focus, key)
        assert _decisions(shell) == before, f"an arrow key from {stop.objectName()} decided"


def _has_a_place(qtbot: Any, shell: ToolShell, step: str) -> None:
    """After a step the focus is on something of use on the page, and never on Back."""

    qtbot.wait(20)
    focus = shell.window().focusWidget()
    assert focus is not None and shell.isAncestorOf(focus), f"{step}: the focus is gone"
    assert focus.isVisible() and focus.isEnabled(), f"{step}: {focus.objectName()} is of no use"
    assert focus is not shell.header.back_button, f"{step}: the focus fell to Back"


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

    def press(button: QPushButton, ended: Callable[[], bool], step: str) -> None:
        button.setFocus(Qt.FocusReason.TabFocusReason)
        button.click()
        idle(qtbot, page, ended)
        _has_a_place(qtbot, view.shell, step)

    def check() -> None:
        press(page.audit_button, lambda: bool(page.rows), "checked")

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
        press(page.apply_button, page.undo_button.isVisible, "applied")
        page.table.selectRow(0)
        stops = _down_the_page(qtbot, view.shell, "applied")
        assert page.undo_button in stops
        press(page.undo_button, lambda: not page.undo_button.isVisible(), "undone")
    tool.paused = True
    check()
    assert page.check_paused()
    page.table.selectRow(0)
    stops = _down_the_page(qtbot, view.shell, "paused")
    assert page.continue_button in stops
    _arrows_decide_nothing(view.shell, stops)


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


def _integrity(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, end = integrity.checked_page(qtbot, qtbot._request.getfixturevalue("tmp_path"))
    monkeypatch.setattr(page, "end_of_test", (end,), raising=False)
    return page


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


def _arranging(*names: str, view: str = "arrange") -> Callable[..., ToolShell]:
    """The Playlists page: its list, one or several playlists with the switches, its History."""

    def opened(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
        page, _service, _asked = arranging.playlists_page(qtbot)
        if names:
            arranging.open_named(qtbot, page, *names)
            page.panel.shuffle.setChecked(True)
            page.panel.spread.setChecked(True)
            arranging.ready(qtbot, page)
        page.show_view(view)
        arranging.ready(qtbot, page)
        return page

    return opened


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


def _mood(view: str) -> Callable[[Any, pytest.MonkeyPatch], ToolShell]:
    def opened(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
        page = moods.mood_page(moods.MoodRuns(moods.few_songs()))
        qtbot.addWidget(page)
        page.show()
        page.show_view(view)
        page.open_saved()
        moods.read(qtbot, page)
        return page

    return opened


def _trim(view: str) -> Callable[[Any, pytest.MonkeyPatch], ToolShell]:
    """Audio trim has three views: what was found, one song, and the songs that were trimmed."""

    def opened(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
        found = [trim._finding(number, Path("C:/Example")) for number in range(1, 4)]
        done = [{"state": "REPAIRED", "path": found[0]["path"]}]
        result = {"run_id": trim.JOURNAL_RUN, "repaired_count": 1, "results": done}
        runs = [trim._run(trim.TRIM_RUN, "completed", result=result)]
        page = trim.desk_of(qtbot, found, trim_runs=runs).page
        if view == "overview":
            page.overview.show()
        else:
            trim._mark(page, 1)
        if view == "results":
            page.trim_button.click()
            qtbot.waitUntil(lambda: page.undo_button.isVisible())
        qtbot.waitUntil(lambda: trim._idle(page))
        assert getattr(page, "detail" if view == "song" else view).isVisible()
        monkeypatch.setattr(page, "end_of_test", (page.shutdown,), raising=False)
        return page

    return opened


def _split(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    """The albums that were found, with the songs of the first one."""

    opened = splits.one_album(qtbot._request.getfixturevalue("tmp_path"))
    made = splits.Seat(qtbot, opened.__enter__())
    monkeypatch.setattr(splits.split_album_find, "LONG_SECONDS", 1)
    made.page.search()
    made.rest(lambda: bool(made.page.albums.rows))
    made.page.table.selectRow(0)
    made.rest(made.page.bar.apply_button.isEnabled)
    ends = (made.page.shutdown, lambda: opened.__exit__(None, None, None))
    monkeypatch.setattr(made.page, "end_of_test", ends, raising=False)
    return made.page


def _measuring(qtbot: Any, _monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, _asked = measuring._measured(qtbot, measuring._Songs())
    page.change_button.click()  # the settings stand beside the readings
    return page


def _changed(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> ToolShell:
    page, ends = changed.page_with_findings(qtbot)
    monkeypatch.setattr(page, "end_of_test", ends, raising=False)
    return page


_OWN_PAGES: dict[str, Callable[[Any, pytest.MonkeyPatch], ToolShell]] = {
    "audio_trim_page": _trim("overview"),
    "audio_trim_page: a song": _trim("song"),
    "audio_trim_page: the results": _trim("results"),
    "changed_files_page": _changed,
    "cover_facts_dialog": _covers,
    "decode_verify_dialog": _decode,
    "genres_page": _genres,
    "integrity_check_page": _integrity,
    "look_alikes_page": look_alikes_page,
    "measuring_page": _measuring,
    "mood_page": _mood("map"),
    "mood_page_list": _mood("list"),
    "musicbrainz_recheck_page": _matches,
    "playlists_page": _arranging("Long drive"),
    "playlists_page_list": _arranging(),
    "playlists_page_several": _arranging("Long drive", "Kitchen"),
    "playlists_page_history": _arranging(view="history"),
    "plex_playlists_dialog": _playlists,
    "plex_sidecars_page": _sidecars,
    "plex_sync_form": _sync,
    "research_page": _research,
    "split_album_page": _split,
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
            stops = _down_the_page(qtbot, page, f"{width} wide")
        _arrows_decide_nothing(page, stops)
    finally:
        for end in getattr(page, "end_of_test", ()):
            end()


_UI = Path(__file__).parents[2] / "src" / "beatneat" / "ui"


def test_every_page_in_the_shared_frame_has_a_keyboard_test() -> None:
    """A page that fills ``ToolShell`` itself is in no list of adapters: its own test walks it."""

    # ``AudioToolPage`` is the frame of the audio tools; the pages that stand on it are looked at.
    frame = re.compile(r"class (\w+)\((ToolShell|AudioToolPage)\b|\bToolShell\(")
    own: Mapping[str, str] = {
        path.stem: path.read_text(encoding="utf-8")
        for path in _UI.rglob("*.py")
        if path.stem not in {"tool_shell", "tool_page_view", "audio_tool_page"}
    }
    missing = [name for name, text in own.items() if name not in _OWN_PAGES and frame.search(text)]
    if missing:  # the thousand test files are read only then
        walked = "\n".join(
            text
            for path in Path(__file__).parent.glob("test_*.py")
            if re.search(r"tab_stops\(|Key_Tab\b", text := path.read_text(encoding="utf-8"))
        )
        missing = [name for name in missing if f"beatneat.ui.{name} " not in walked]
    assert missing == [], "test these pages with tests.ui.tool_pages.tab_stops"

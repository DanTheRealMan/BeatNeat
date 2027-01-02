"""0.9.13: a tool page opens in one turn of the window, so it does no work twice and none in vain.

Under the window's style sheet Qt styles a part again each time that it moves, and measures
everything that stands in a splitter. Not measured in seconds here: what is styled, built and
drawn while the page opens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, perf_counter, sleep
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from tests.ui.sound_pages import FakeSound, open_shop, workshop
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.domain.sound_chain import StepKind
from beatneat.ui.menu_list import MenuList
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.tool_header import TouchChips
from beatneat.ui.tool_page_view import ToolPageView
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tools_open_audio import open_sound_workshop
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout


def _styled(part: QWidget) -> bool:
    return part.testAttribute(Qt.WidgetAttribute.WA_WState_Polished)


class _Windows(QObject):
    """Every widget that became a window of its own."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.seen.append(f"{type(watched).__name__} {watched.objectName()}")
        return False


# A part and its page ------------------------------------------------------------------------------


def test_a_part_comes_into_view_with_its_page(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    column = QVBoxLayout(page)
    part = QPushButton("Paper Moons")
    part.hide()
    column.addWidget(part)
    show_with_page(part, True)
    assert not _styled(part), "it waits for its page"
    assert not part.isHidden() and page.sizeHint().height() > part.sizeHint().height()
    page.show()
    assert part.isVisible() and _styled(part)

    show_with_page(part, False)
    assert part.isHidden() and not part.isVisible()
    show_with_page(part, True)
    assert part.isVisible(), "in a page that is in view it shows at once"


def test_a_part_that_was_taken_back_stays_hidden(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    part = QLabel("Paper Moons", page)
    show_with_page(part, True)
    show_with_page(part, False)
    page.show()
    assert part.isHidden()


# The header and its rows --------------------------------------------------------------------------


def test_the_same_touches_keep_their_chips(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    chips = TouchChips()
    QVBoxLayout(page).addWidget(chips)
    chips.set_touches(("files", "undo_here"))
    first = list(chips.chips)
    chips.set_touches(("files", "undo_here"))
    assert all(new is old for new, old in zip(chips.chips, first, strict=True))
    assert not chips.isHidden()
    usual = first[0].toolTip()
    chips.set_tip("files", "Only the list is a file.")
    chips.set_touches(("files", "undo_here"))
    assert chips.chips[0].toolTip() == usual
    chips.set_touches(("server",), server="Navidrome")
    assert "Navidrome" in chips.chips[0].text()
    chips.set_touches(("server",), server="Kodi")
    assert "Kodi" in chips.chips[0].text()
    chips.set_touches(("reads",))
    assert len(chips.chips) == 1


@pytest.mark.parametrize("kind", [WrappingRowLayout, EqualColumnsLayout])
def test_a_row_knows_what_changed_in_it(qtbot: Any, kind: Any) -> None:
    """It keeps the sizes of its items only until one of them changes."""

    holder = QWidget()
    qtbot.addWidget(holder)
    row = kind(holder)
    first, second = QPushButton("Play"), QPushButton("Stop")
    for button in (first, second):
        row.addWidget(button)
    holder.show()
    both = row.sizeHint().width()
    assert row.sizeHint().width() == both
    first.setText("Play every song of this album from the beginning")
    longer = row.sizeHint().width()
    assert longer > both and row.minimumSize().width() >= first.minimumSizeHint().width()
    second.hide()
    assert row.sizeHint().width() < longer
    second.show()
    assert row.sizeHint().width() == longer
    assert row.takeAt(1).widget() is second
    assert row.sizeHint().width() < longer
    second.setParent(None)
    second.deleteLater()


# The Sound workshop -------------------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Any:
    window = _window(qtbot, tmp_path)
    window.resize(1280, 860)
    window.show()
    return window


def test_the_goals_open_without_what_waits_for_one(qtbot: Any, window: Any) -> None:
    window.navigation.setCurrentRow(Workspace.TOOLS)
    windows = _Windows()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(windows)
    try:
        open_sound_workshop(window.tools_wiring)
    finally:
        application.removeEventFilter(windows)
    shop = window.tools_workspace._sound_workshop
    page = shop.steps
    assert not windows.seen, "the mark of a goal was a window for a moment"
    assert shop.head.shows_goals and shop.head.isVisible()
    assert not _styled(page.settings_card) and not _styled(page.table)

    shop.head.goal_cards["car"].click()
    assert page.splitter.isVisible() and page.settings_card.isVisible()
    assert [page.splitter.indexOf(part) for part in (page.body, page.inspector)] == [0, 1]


@pytest.mark.parametrize("step", [None, StepKind.SAVE, StepKind.LOUDNESS, StepKind.CUT])
def test_the_workshop_opens_from_another_page_of_the_window(window: Any, step: Any) -> None:
    """Its page is built where it will stand, also while Tools is out of view."""

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    open_sound_workshop(window.tools_wiring, Workspace.LIBRARY, step=step)
    shop = window.tools_workspace._sound_workshop
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert shop.page.isVisible() and shop.head.shows_goals is (step is None)
    assert shop.chain.kinds == (() if step is None else (step,))


@pytest.mark.parametrize("before", [Workspace.LIBRARY, Workspace.TOOLS])
@pytest.mark.parametrize("key", ["playlists", "tempo_key"])
def test_the_other_pages_open_where_they_will_stand(window: Any, key: str, before: Any) -> None:
    window.navigation.setCurrentRow(before)
    window.tools_wiring.open_tool(key)
    wiring, tools = window.tools_wiring, window.tools_workspace
    page = wiring._playlists_page if key == "playlists" else tools._tempo_key_page
    assert page.isVisible() and tools.pages.currentWidget() is page


def test_the_room_is_shared_once_the_results_show(qtbot: Any) -> None:
    shop = workshop(qtbot, FakeSound())
    open_shop(qtbot, shop, step=StepKind.SAVE)
    page = shop.steps
    assert page.splitter.isVisible() and not page._unshared
    page.splitter.setSizes([300, 690])
    chosen = page.splitter.sizes()
    page.hide()
    page.show()
    assert page.splitter.sizes() == chosen, "what the person chose stays"


def test_the_player_comes_with_the_first_goal(window: Any) -> None:
    open_sound_workshop(window.tools_wiring)
    shop = window.tools_workspace._sound_workshop
    page = shop.steps
    assert shop.head.shows_goals and page.listening is None
    shop.head.goal_cards["car"].click()
    panel = page.listening
    assert panel is not None and page.pane_column.indexOf(panel) == 1
    shop.show_goals()
    shop.head.goal_cards["car"].click()
    assert page.listening is panel


# The pages of the moved tools ---------------------------------------------------------------------

_PAGES = (ToolRunPage, ToolShell)
MOVED = ("release_ids", "credits", "comment_frames", "rolled_back_approvals")


class _Moves(QObject):
    """Every tool page (or the look in it) that got another parent: Qt styles all of it anew."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ParentChange and isinstance(
            watched, ToolRunPage | ToolShell
        ):
            self.seen.append(type(watched).__name__)
        return False


@pytest.mark.parametrize("key", [*MOVED, "missing_albums"])
def test_a_tool_page_is_built_where_it_will_stand(window: Any, key: str) -> None:
    window.navigation.setCurrentRow(Workspace.TOOLS)
    moves, windows = _Moves(), _Windows()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(moves)
    application.installEventFilter(windows)
    try:
        window.tools_wiring.open_tool(key)
    finally:
        application.removeEventFilter(moves)
        application.removeEventFilter(windows)
    tools = window.tools_workspace
    page = tools.moved_pages[key] if key in MOVED else tools.run_page
    assert page.isVisible() and page.adapter.key == key
    assert not moves.seen and not windows.seen


def _ahead(window: Any, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Let the idle window build all that it builds ahead: how many pages and looks each turn of
    its timer built."""

    built: list[int] = []
    for part in (ToolRunPage, ToolPageView):

        def counted(self: Any, *args: Any, _real: Any = part.__init__, **kwargs: Any) -> None:
            built[-1:] = [built[-1] + 1] if built else [1]
            _real(self, *args, **kwargs)

        monkeypatch.setattr(part, "__init__", counted)
    lazy = window.lazy_pages
    monkeypatch.setattr(type(lazy), "_in_use", lambda self: False)
    monkeypatch.setattr(type(lazy), "_reading", lambda self: False)
    lazy.prebuild_after_start_up()
    lazy._prebuild_timer.setInterval(3_600_000)  # its turns come from here
    for _turn in range(60):
        if not lazy._prebuild_timer.isActive():
            break
        built.append(0)
        lazy._prebuild_next()
    assert not lazy._prebuild_timer.isActive()
    return built


def test_the_tool_pages_stand_ready_before_their_click(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Built at the click, the page of each moved tool made it several times as long as in 0.9.12,
    where they all shared one."""

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    built = _ahead(window, monkeypatch)
    assert sum(built) == 2 * (len(MOVED) + 1) and max(built) == 1, "one small part each turn"
    tools = window.tools_workspace
    assert window.navigation.currentRow() == Workspace.LIBRARY and not tools.moved_pages
    assert not any(page.isVisible() for page in tools._run_pages())

    built.append(0)
    for key in (*MOVED, "missing_albums"):
        window.tools_wiring.open_tool(key)
        page = tools.moved_pages[key] if key in MOVED else tools.run_page
        assert page.isVisible() and page.adapter.key == key
    assert built[-1] == 0 and set(tools.moved_pages) == set(MOVED)


def test_a_page_built_ahead_follows_the_window(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Who writes changed, or the window closed, before its tool was opened."""

    _ahead(window, monkeypatch)
    tools = window.tools_workspace
    pages = tuple(tools._built_ahead.values())
    assert len(pages) == len(MOVED)
    asked: list[object] = []
    monkeypatch.setattr(ToolShell, "refresh_write_access", lambda shell: asked.append(shell))
    tools.refresh_write_access()
    assert {page._view.shell for page in pages} <= set(asked)
    window.close()
    assert all(page._closed for page in pages)
    assert not tools.build_ahead()


def test_a_tool_opened_first_builds_its_own_page_once(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.tools_wiring.open_tool("credits")
    page = window.tools_workspace.moved_pages["credits"]
    _ahead(window, monkeypatch)
    window.tools_wiring.open_tool("credits")
    assert window.tools_workspace.moved_pages["credits"] is page
    assert "credits" not in window.tools_workspace._built_ahead


def test_the_list_of_tools_is_complete_first(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A part of a page right after a group of the list would be one longer stop."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    assert tools.list_page.waiting_groups, "its groups are built after its first frame"
    assert tools.build_ahead() and tools._run_page is None
    tools.list_page.finish()
    assert tools.build_ahead() and tools._run_page is None, "the last rows came just now"
    assert tools.build_ahead() and tools._run_page is not None


def test_the_tool_pages_need_no_pause_of_the_reads(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reads of a large library go on for half a minute after the start. The small parts of
    the tools' pages are built beside them while Tools is in view; a whole page waits."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_workspace.list_page.finish()
    lazy = window.lazy_pages
    monkeypatch.setattr(type(lazy), "_in_use", lambda self: False)
    monkeypatch.setattr(type(lazy), "_reading", lambda self: True)
    waiting = lazy.pending()
    assert waiting and lazy._prebuild_timer.interval() == lazy.TOOLS_INTERVAL_MS
    for _turn in range(40):
        lazy._prebuild_next()
    assert set(window.tools_workspace._built_ahead) == set(MOVED)
    assert lazy.pending() == waiting
    assert lazy._prebuild_timer.interval() == lazy.PREBUILD_INTERVAL_MS


def test_nothing_is_built_ahead_while_a_tool_is_in_front(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Research and every other tool stand in Tools too. Beside the reads each part stopped the
    page that had just been opened for up to 0.24 seconds."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    tools.list_page.finish()
    lazy = window.lazy_pages
    monkeypatch.setattr(type(lazy), "_in_use", lambda self: False)
    monkeypatch.setattr(type(lazy), "_reading", lambda self: True)
    asked: list[bool] = []
    build = tools.build_ahead

    def watched() -> bool:
        asked.append(tools.list_page.isVisible())
        return bool(build())

    monkeypatch.setattr(tools, "build_ahead", watched)
    window.tools_wiring.open_tool("missing_albums")
    assert tools.isVisible() and not tools.list_page.isVisible()
    for _turn in range(3):
        lazy._prebuild_next()
    assert not asked and lazy._prebuild_timer.interval() == lazy.PREBUILD_INTERVAL_MS

    tools.show_list()
    lazy._prebuild_next()
    assert asked == [True] and lazy._prebuild_timer.interval() == lazy.TOOLS_INTERVAL_MS


def test_a_part_built_ahead_never_follows_another_stop(
    window: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The clean-up held the window for 74 ms, and the next part was built in the same breath: one
    stop of 142 ms in the list of tools."""

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    tools.list_page.finish()
    monkeypatch.setattr(type(window.lazy_pages), "_in_use", lambda self: False)
    built: list[float] = []

    def part() -> bool:
        built.append(perf_counter())
        return True

    monkeypatch.setattr(tools, "build_ahead", part)
    window.lazy_pages.tools_opened()
    free: list[float] = []

    def hold() -> None:
        sleep(0.25)
        free.append(perf_counter())

    QTimer.singleShot(0, hold)
    qtbot.waitUntil(lambda: bool(free) and built[-1:] > free, timeout=5_000)
    after = min(at for at in built if at > free[0]) - free[0]
    assert after >= window.lazy_pages.TOOLS_INTERVAL_MS / 1000 * 0.8


def test_a_page_filled_ahead_names_the_last_check_of_its_click(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hours can lie between the two."""

    _ahead(window, monkeypatch)
    tools = window.tools_workspace
    page = tools._built_ahead["credits"]
    assert page.adapter.key == "credits" and not page.has_last_check
    monkeypatch.setattr(
        tools, "_last_audit", lambda key: (datetime.now(UTC) - timedelta(days=3), "12 to repair")
    )
    opened: list[object] = []
    monkeypatch.setattr(ToolRunPage, "_open_tool", lambda *args: opened.append(args))
    window.tools_wiring.open_tool("credits")
    assert tools.moved_pages["credits"] is page and not opened
    assert page.has_last_check and "12 to repair" in page.note_label.text()
    # Shown again it stays as it was left.
    page.note_label.setText("as it was left")
    window.navigation.setCurrentRow(Workspace.TOOLS)
    window.tools_wiring.open_tool("credits")
    assert page.note_label.text() == "as it was left"


def test_a_tool_that_fails_ahead_opens_at_its_click(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, tries = ToolRunPage._open_tool, []

    def once(self: ToolRunPage, adapter: Any, last: Any) -> None:
        tries.append(adapter.key)
        if tries.count("credits") == 1 and adapter.key == "credits":
            raise RuntimeError("its table is being replaced")
        real(self, adapter, last)

    monkeypatch.setattr(ToolRunPage, "_open_tool", once)
    _ahead(window, monkeypatch)
    assert tries.count("credits") == 1
    jobs = {job.key for job in window.tool_jobs()}
    assert "tool_workflow:credits" not in jobs and "tool_workflow:release_ids" in jobs
    window.tools_wiring.open_tool("credits")
    page = window.tools_workspace.moved_pages["credits"]
    assert page.isVisible() and page.adapter.key == "credits"
    assert page.job in window.tool_jobs()


@pytest.mark.parametrize("ahead", [False, True])
def test_the_window_knows_the_job_of_every_tool_page(
    window: Any, monkeypatch: pytest.MonkeyPatch, ahead: bool
) -> None:
    """The strip, a close and the end of Windows ask these jobs: one page took the place of the
    other, so a check or a write on the page opened before was not named any more."""

    if ahead:
        _ahead(window, monkeypatch)
    for key in ("missing_albums", *MOVED):
        window.tools_wiring.open_tool(key)
    tools = window.tools_workspace
    jobs = window.tool_jobs()
    for page in (tools.run_page, *tools.moved_pages.values()):
        assert jobs.count(page.job) == 1
    window.tools_wiring.open_tool("credits")
    assert window.tool_jobs() == jobs


def test_a_changed_setting_reaches_the_pages_of_the_moved_tools(window: Any) -> None:
    window.tools_wiring.open_tool("credits")
    page = window.tools_workspace.moved_pages["credits"]
    page._audit_summary = ("2 to repair", "")
    page._preview = object()
    settings = window._user_settings
    window.tools_wiring.tool_defaults_changed(settings, ["tool_check_covers"])
    assert not page._list_outdated and page._preview is not None
    window.tools_wiring.tool_defaults_changed(settings, ["credits_restore_genres"])
    assert page._list_outdated and page._preview is None


def _own_pages(window: Any) -> Any:
    """What the program does right after its start: one of the two pages in each turn."""

    window.lazy_pages.ensure(Workspace.TOOLS)
    tools = window.tools_workspace
    assert tools.build_own_page() and tools._sound_steps_page is None
    assert tools.build_own_page() and not tools.build_own_page()
    return tools


def test_research_and_the_workshop_stand_ready_before_their_click(
    window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.12 built both with the window or right after it. At the click they took twice as long."""

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    tools = _own_pages(window)
    steps, research = tools._sound_steps_page, window._research_workspace
    assert steps.parent() is tools.pages and research.parent() is tools.pages
    assert steps.isHidden() and research.isHidden()
    assert tools._sound_workshop is None, "songs and recipes wait for the click"
    asked: list[object] = []
    controller = window.identification_controller
    monkeypatch.setattr(controller, "choose_research_scope", lambda *args: asked.append(args))

    window.navigation.setCurrentRow(Workspace.TOOLS)
    QApplication.processEvents()
    assert tools.list_page.isVisible() and not steps.isVisible() and not research.isVisible()
    window.tools_wiring.open_tool("sound_workshop")
    shop = tools._sound_workshop
    assert shop.steps is steps and steps.isVisible() and shop.head.shows_goals
    window.tools_wiring.open_tool("research")
    assert window.research_workspace is research and research.isVisible() and len(asked) == 1


def test_research_counts_when_it_first_shows_from_its_other_part(window: Any) -> None:
    """Built ahead, the page was there already, so it looked as if it had counted before."""

    _own_pages(window)
    controller = window.identification_controller
    assert not controller.research_page_opened
    window.tools_wiring.open_for_files("musicbrainz_recheck", (Path("one.flac"),))
    recheck = window.tools_workspace.pages.currentWidget()
    recheck.parts.setCurrentIndex(0)
    assert window.research_workspace.isVisible() and controller.research_page_opened


def test_a_closed_window_builds_neither(window: Any) -> None:
    window.lazy_pages.ensure(Workspace.TOOLS)
    tools = window.tools_workspace
    window.close()
    assert not tools.build_own_page() and tools._sound_steps_page is None


def test_a_change_of_page_leaves_the_rows_of_the_menu_where_they_are(
    qtbot: Any, window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each change of page told the Duplicates row again that it shows. Qt then placed every row
    of the menu anew, and the menu painted them from nothing: in front of the page just opened."""

    placed: list[float] = [monotonic()]
    lay_out = MenuList.doItemsLayout

    def counted(menu: MenuList) -> None:
        placed.append(monotonic())
        lay_out(menu)

    monkeypatch.setattr(MenuList, "doItemsLayout", counted)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    # The first numbers and the menu's width come after the start.
    qtbot.waitUntil(lambda: monotonic() - placed[-1] > 0.5, timeout=30_000)
    placed.clear()
    for _change in range(3):
        window.tools_wiring.apply_duplicates_menu()  # as each change of page does
        QApplication.processEvents()
    assert not placed
    assert window._user_settings.duplicates_menu_visibility == "when_needed"
    window.tools_wiring._duplicate_counts = (0, 0)
    window.tools_wiring.apply_duplicates_menu()
    assert window.navigation.item(Workspace.DUPLICATES).isHidden()
    window.tools_wiring._duplicate_counts = (1, 0)
    window.tools_wiring.apply_duplicates_menu()
    assert not window.navigation.item(Workspace.DUPLICATES).isHidden()

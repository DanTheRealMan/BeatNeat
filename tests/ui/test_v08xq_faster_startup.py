"""0.8.x (part Q): faster start-up.

The window applies the style sheet once it is built (``ui/app.build_main_window``), builds
Duplicates, Tools and Analytics when they are first opened (``ui/lazy_pages.py``), Help's guide
builds its sections when it is first opened (``ui/documentation_workspace.py``) and Settings adds
a group's info buttons when the group is first shown. These tests open each lazy part for the
first time, walk the tour onto a lazy page, switch the theme with pages built and not built, and
guard the start-up (lenient enough for CI).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSlider,
    QApplication,
    QLabel,
    QPushButton,
    QTableView,
    QWidget,
)
from tests.ui.lazy_pages import build_everything, build_page, open_workspace

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.app import build_main_window, finish_background_threads
from beatneat.ui.documentation_rendering import RichLabel, documentation_theme
from beatneat.ui.documentation_workspace import (
    DOCUMENTATION_SECTIONS,
    SECTION_ANCHORS,
    SECTION_IDS,
    DocumentationWorkspace,
)
from beatneat.ui.lazy_pages import LAZY_PAGE_ATTRIBUTES, LazyPages, placeholder_name
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_info import SettingInfoButton
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.theme_restyle import keyed_stylesheet

LAZY = (Workspace.DUPLICATES, Workspace.TOOLS, Workspace.ANALYTICS)
PAGE_NAMES = {
    Workspace.DUPLICATES: "duplicatesPage",
    Workspace.TOOLS: "toolsPage",
    Workspace.ANALYTICS: "analyticsWorkspace",
}


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> Iterator[MainWindow]:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    yield window
    window.close()


@pytest.fixture
def midnight() -> QApplication:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    application.setStyleSheet(stylesheet_for_theme("midnight"))  # conftest puts it back
    return application


# -- the pages built on first open ----------------------------------------------------------


def test_the_window_opens_without_the_lazy_parts(window: MainWindow) -> None:
    stack = window.workspace_stack
    for workspace in LAZY:
        assert not window.lazy_pages.is_built(workspace)
        assert stack.widget(workspace).objectName() == placeholder_name(workspace)
        assert window.findChild(QWidget, PAGE_NAMES[workspace]) is None
    assert window.lazy_pages.pending() == LAZY
    # Help's guide: its frame and every section id, no section built yet.
    docs = window.documentation_workspace
    assert not docs.started and docs.contents.topLevelItemCount() == 0
    assert not docs.findChildren(RichLabel)
    assert set(docs.section_ids) == SECTION_IDS | SECTION_ANCHORS
    # Settings: no info button yet, nor the row labels that lay them out (0.8.57).
    assert window.settings_workspace.setting_info_buttons == ()
    assert window.findChildren(SettingInfoButton) == []
    assert window.findChildren(SettingsRowLabel) == []
    # The window opens on Home, built with it.
    assert stack.currentWidget() is window.home_workspace


@pytest.mark.parametrize("attribute", sorted(LAZY_PAGE_ATTRIBUTES))
def test_a_lazy_pages_attribute_says_it_is_built_on_first_open(
    window: MainWindow, attribute: str
) -> None:
    workspace = LAZY_PAGE_ATTRIBUTES[attribute]
    with pytest.raises(AttributeError, match="built when it is first opened") as raised:
        getattr(window, attribute)
    assert f"Workspace.{workspace.name}" in str(raised.value)
    # Code that only follows a page when it is there keeps working.
    assert getattr(window, attribute, None) is None
    assert not hasattr(window, attribute)


def _signature(page: QWidget) -> list[tuple[object, ...]]:
    """What the window gives a page's widgets: each button's icon and hover help, each table's
    row height (by object name and text, in child order)."""

    found: list[tuple[object, ...]] = []
    for widget in page.findChildren(QWidget):
        if isinstance(widget, QAbstractButton):
            found.append(
                (widget.objectName(), widget.text(), widget.icon().isNull(), widget.toolTip())
            )
        elif isinstance(widget, QTableView):
            found.append((widget.objectName(), widget.verticalHeader().defaultSectionSize()))
    return found


@pytest.mark.parametrize("workspace", LAZY, ids=lambda workspace: workspace.name.lower())
def test_the_first_open_builds_the_page_like_the_window_would(
    qtbot: Any,
    window: MainWindow,
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    workspace: Workspace,
) -> None:
    built: list[int] = []
    window.lazy_pages.page_built.connect(built.append)
    stack = window.workspace_stack
    current: list[int] = []
    stack.currentChanged.connect(current.append)
    window.show()
    qtbot.waitExposed(window)

    window.navigation.setCurrentRow(workspace)

    page = stack.currentWidget()
    assert page.objectName() == PAGE_NAMES[workspace]
    assert stack.indexOf(page) == workspace and stack.count() == len(Workspace)
    assert window.lazy_pages.is_built(workspace)
    assert built == [int(workspace)] and current == [int(workspace)]
    assert window.findChild(QWidget, placeholder_name(workspace)) is None
    # Opening it again builds nothing.
    window.navigation.setCurrentRow(Workspace.HOME)
    window.navigation.setCurrentRow(workspace)
    assert built == [int(workspace)] and stack.currentWidget() is page
    # The page looks as it did when the window built it: the same icons, hover help and row
    # heights as a page built with the window, opened the same way.
    monkeypatch.setattr(LazyPages, "placeholder", lambda _self, _workspace, build: build())
    whole = MainWindow(session_factory)
    qtbot.addWidget(whole)
    whole.show()
    qtbot.waitExposed(whole)
    whole.navigation.setCurrentRow(workspace)
    assert _signature(page) == _signature(whole.workspace_stack.widget(workspace))
    whole.close()


def test_ctrl_numbers_and_back_open_a_lazy_page(qtbot: Any, window: MainWindow) -> None:
    window.show()
    qtbot.waitExposed(window)
    shortcut = next(
        item
        for item in window.findChildren(QShortcut)
        if item.key() == QKeySequence("Ctrl+5")  # Tools, in rail order
    )
    shortcut.activated.emit()
    assert window.current_workspace() == Workspace.TOOLS
    assert window.workspace_stack.currentWidget().objectName() == "toolsPage"
    window.navigation.setCurrentRow(Workspace.HOME)
    window.navigation_controller.navigate_workspace_back()
    assert window.current_workspace() == Workspace.TOOLS


def test_the_pages_built_later_track_menus_and_job_controls(window: MainWindow) -> None:
    menus = window.track_menu_controller
    assert "duplicateGroups" not in menus.installers and "toolRun" not in menus.installers
    library_menu = menus.installers["library"]
    bars = len(window.job_surface_controller.job_bars)

    build_page(window, Workspace.DUPLICATES)
    build_page(window, Workspace.TOOLS)

    assert "duplicateGroups" in menus.installers
    # 0.8.34 (part SB): Tools' five-step page is built when the first tool opens, and its list
    # gets its menu then.
    assert "toolRun" not in menus.installers
    assert window.tools_workspace.run_page is not None
    assert "toolRun" in menus.installers
    # Installed again only what is new.
    assert menus.installers["library"] is library_menu
    # 0.9.10: Fingerprint look-alikes carries its own run line; no other bar came with them.
    assert window.job_surface_controller.job_bars[bars:] == []
    window.job_surface_controller.install_job_bars()
    assert len(window.job_surface_controller.job_bars) == bars


def test_the_tools_tour_example_builds_tools(window: MainWindow) -> None:
    release = window.tools_wiring.show_sample()

    assert window.lazy_pages.is_built(Workspace.TOOLS)
    assert window.findChild(QWidget, "toolRunSteps") is not None
    if release is not None:
        release()


def test_a_tool_opened_from_elsewhere_builds_tools(window: MainWindow) -> None:
    window.tools_wiring.open_tool("artist_names")

    assert window.lazy_pages.is_built(Workspace.TOOLS)
    assert window.current_workspace() == Workspace.TOOLS


def test_safe_mode_and_playback_before_look_alikes_is_built(window: MainWindow) -> None:
    window.set_safe_mode(True)
    window._show_playback_status("Playing", True)
    controller = window.look_alikes_controller
    assert not window.lazy_pages.is_built(Workspace.DUPLICATES) and controller.page is None

    controller.open_tool()

    assert controller.page is not None
    assert not controller.page.bar.apply_button.isEnabled()
    assert "Safe Mode" in controller._removal_blocked_reason()
    # The tool opens without building Duplicates.
    assert not window.lazy_pages.is_built(Workspace.DUPLICATES)


def test_closing_with_lazy_parts_not_built(qtbot: Any, session_factory: SessionFactory) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    assert window.close()
    assert window.lazy_pages.pending() == LAZY


# -- Help's guide ---------------------------------------------------------------------------


def _settled(qtbot: Any, docs: DocumentationWorkspace) -> None:
    """Until the guide built what the view needs (one piece per event-loop turn)."""

    qtbot.waitUntil(lambda: not docs._filler.isActive(), timeout=60_000)


def test_opening_help_builds_its_part_and_scrolling_builds_the_rest(
    qtbot: Any, window: MainWindow
) -> None:
    window.resize(1366, 800)
    window.show()
    qtbot.waitExposed(window)
    docs = window.documentation_workspace
    built: list[QWidget] = []
    docs.section_built.connect(built.append)

    # A long section near the end: what comes before it is built when scrolled to.
    window.show_documentation("business-logic")

    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert docs.started
    assert set(docs.contents._items) == set(docs.section_ids)
    assert docs.is_built("business-logic") and len(built) == 1
    current = docs.contents.currentItem()
    assert current is not None and current.data(0, Qt.ItemDataRole.UserRole) == "business-logic"
    bar = docs.content_scroll.verticalScrollBar()
    panel = docs._section_widgets["business-logic"]

    def offset() -> int:
        return panel.mapTo(docs._content, panel.rect().topLeft()).y() - bar.value()

    start = offset()
    # What the view needs follows (a view's height around it); what is built above it keeps the
    # section where it was on the screen.
    _settled(qtbot, docs)
    assert abs(offset() - start) <= 2, (start, offset())
    assert not docs.is_built()  # the rest waits until it is read
    # Scrolling up builds what comes before it.
    index = next(
        position
        for position, section in enumerate(DOCUMENTATION_SECTIONS)
        if section.section_id == "business-logic"
    )
    earlier_index, placeholder = next(
        (section, holder)
        for (section, block), holder in docs._placeholders()
        if section < index and block == -1
    )
    earlier = DOCUMENTATION_SECTIONS[earlier_index].section_id
    bar.setSliderPosition(placeholder.mapTo(docs._content, placeholder.rect().topLeft()).y())
    bar.triggerAction(QAbstractSlider.SliderAction.SliderMove)
    qtbot.waitUntil(lambda: docs.is_built(earlier), timeout=60_000)
    # Reading order, whatever order the sections were built in.
    by_position = sorted(
        docs._content.findChildren(QLabel, "documentationSectionTitle"),
        key=lambda label: label.mapTo(docs._content, label.rect().topLeft()).y(),
    )
    titles = [section.title for section in DOCUMENTATION_SECTIONS]
    assert [label.text() for label in by_position] == [
        title for title in titles if title in {label.text() for label in by_position}
    ]
    # Opening the whole guide (tests, screenshots) builds every section in order.
    docs.build_all()
    assert docs.is_built() and len(built) == len(DOCUMENTATION_SECTIONS)


def test_a_long_settings_group_opens_with_its_first_settings(
    qtbot: Any, window: MainWindow
) -> None:
    window.resize(1366, 800)
    window.show()
    qtbot.waitExposed(window)
    docs = window.documentation_workspace

    # Albums and releases: 133 informationals (Updates and diagnostics has 15).
    window.show_documentation("settings-details/albums")

    group = docs._collapsibles["settings-details/albums"]
    first = len(group.body.findChildren(RichLabel))
    assert group.expanded and 0 < first < 40 and not group.built
    # 0.8.x (unreleased, part U): the rest follows when scrolling brings it near (it followed
    # one per event-loop turn, the scroll range growing with each).
    _settled(qtbot, docs)
    qtbot.wait(50)
    bar = docs.content_scroll.verticalScrollBar()
    bar.setValue(group.placeholder.mapTo(docs._content, group.placeholder.rect().topLeft()).y())
    qtbot.waitUntil(lambda: len(group.body.findChildren(RichLabel)) > first, timeout=60_000)
    group.build_rest()
    assert group.built
    assert len(group.body.findChildren(RichLabel)) == len(group._block.blocks)


def test_help_waits_while_hidden_and_a_section_opens_at_once(
    qtbot: Any, window: MainWindow
) -> None:
    window.show()
    qtbot.waitExposed(window)
    docs = window.documentation_workspace
    window.show_documentation("overview")
    window.navigation.setCurrentRow(Workspace.HOME)
    qtbot.wait(100)
    waiting = sum(1 for section in DOCUMENTATION_SECTIONS if not docs.is_built(section.section_id))
    assert waiting > 0  # hidden: the background waits

    docs.open_link("doc:business-logic/full-auto")

    assert docs.is_built("business-logic/full-auto")
    current = docs.contents.currentItem()
    assert current is not None
    assert current.data(0, Qt.ItemDataRole.UserRole) == "business-logic/full-auto"


def test_help_sections_get_icons_and_hover_help_from_the_window(window: MainWindow) -> None:
    window.show_documentation("overview")
    docs = window.documentation_workspace
    docs.build_all()

    links = docs.findChildren(QPushButton, "documentationWorkspaceLink")
    assert links and all(not button.icon().isNull() for button in links)
    assert all(button.toolTip().strip() for button in docs.findChildren(QPushButton))


def test_a_guide_built_on_its_own_builds_on_show(qtbot: Any, midnight: QApplication) -> None:
    docs = DocumentationWorkspace()
    qtbot.addWidget(docs)
    assert not docs.findChildren(RichLabel)

    docs.show()

    qtbot.waitUntil(lambda: docs.is_built("overview"))
    docs.build_all()
    assert docs.is_built()


# -- Settings' info buttons ------------------------------------------------------------------


def test_settings_adds_a_groups_info_buttons_when_it_is_first_shown(
    qtbot: Any, window: MainWindow
) -> None:
    window.show()
    qtbot.waitExposed(window)
    workspace = window.settings_workspace

    window.navigation.setCurrentRow(Workspace.SETTINGS)

    qtbot.waitUntil(lambda: bool(workspace.setting_info_buttons))
    first = workspace.setting_info_buttons
    # Shown with their rows (the Advanced fold's rows are folded away).
    assert first and all(
        button.isVisible() == button.parentWidget().isVisible() for button in first
    )
    assert any(button.isVisible() for button in first)
    groups = {workspace._group_of(button) for button in first}
    assert groups == {-1, 0}  # the header's and the shown group's
    workspace.open_group("safety")
    added = [button for button in workspace.setting_info_buttons if button not in first]
    assert added and {workspace._group_of(button) for button in added} == {
        GROUP_KEYS.index("safety")
    }
    total = len(workspace.install_info_buttons())
    assert total == len(window.findChildren(SettingInfoButton))
    assert len(workspace.install_info_buttons()) == total  # added once


def test_a_profile_mark_keeps_room_for_an_info_button_added_later(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(scan_batch_size=432))
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    width = 360
    workspace.show_profile_state("recommended", ("scan_batch_size",), {"scan_batch_size": "500"})
    mark = workspace.profile_mark("scan_batch_size")
    # 0.8.57: the row's label lays out its title, info button, mark and captions itself (it
    # is made with the first of them: the mark here).
    label = workspace._row_labels["scan_batch_size"]
    assert isinstance(label, SettingsRowLabel)
    assert mark is not None and mark.marked and mark.parentWidget() is label
    marked = label.heightForWidth(width)
    mark.hide_mark()
    base = label.heightForWidth(width)
    mark.show_profile_value("500")

    workspace.install_info_buttons()  # the row's info button arrives after its mark
    assert workspace._row_labels["scan_batch_size"] is label
    button = next(child for child in label.children() if isinstance(child, SettingInfoButton))
    with_button = label.heightForWidth(width)
    column = label.layout()
    assert column is not None
    column.setGeometry(QRect(0, 0, width, with_button))
    # Each has its own room: the button beside the title, the mark on its own line under them.
    assert not button.geometry().intersects(label.title.geometry())
    assert not button.geometry().intersects(mark.geometry())
    assert mark.geometry().top() > max(button.geometry().bottom(), label.title.geometry().bottom())
    mark.hide_mark()

    assert marked > base and with_button > marked
    # The mark takes back only its own room; the button's stays.
    assert label.heightForWidth(width) == with_button - (marked - base)
    assert button.parentWidget() is label and not button.isHidden()


# -- the tour, F1 and the theme ---------------------------------------------------------------


def test_the_tour_reaches_a_lazy_pages_stops(qtbot: Any, window: MainWindow) -> None:
    window.resize(1366, 800)
    window.show()
    qtbot.waitExposed(window)
    tour = window.guidance.tour

    assert tour.start("tools-list")

    assert window.lazy_pages.pending() == ()
    assert tour.current_step is not None and tour.current_step.key == "tools-list"
    assert window.current_workspace() == Workspace.TOOLS
    target = window.findChild(QWidget, "toolsCheckupHeader")
    assert target is not None and target.isVisible()
    keys = [step.key for step in tour._active]
    assert {"duplicates-compare", "tools-steps", "analytics"} <= set(keys)
    tour.skip()


def test_f1_on_a_lazy_page_opens_its_topic(qtbot: Any, window: MainWindow) -> None:
    window.show()
    qtbot.waitExposed(window)
    open_workspace(window, Workspace.ANALYTICS)

    window.guidance.open_help_for_focus()

    assert window.help_panel.isVisible()
    assert window.guidance.workspace_topic() == "analytics"


# Two whole-application theme switches with every page and the whole guide built: about
# 160 s on a loaded Windows matrix and more on CI's Linux runners (the guide grew in 0.8.37).
@pytest.mark.timeout(480)
@pytest.mark.parametrize("built_first", [True, False], ids=["built", "not_built"])
def test_a_lazy_page_follows_the_theme(
    qtbot: Any, window: MainWindow, midnight: QApplication, built_first: bool
) -> None:
    window.show()
    qtbot.waitExposed(window)
    if built_first:
        build_everything(window)

    midnight.setStyleSheet(stylesheet_for_theme("light"))
    open_workspace(window, Workspace.TOOLS)
    window.show_documentation("overview")
    window.documentation_workspace.build_all()
    QApplication.processEvents()

    title = window.findChild(QLabel, "toolsTitle")
    assert title is not None
    assert documentation_theme(title) == "light"
    rich = window.documentation_workspace.findChildren(RichLabel)[0]
    assert documentation_theme(rich) == "light"

    midnight.setStyleSheet(stylesheet_for_theme("midnight"))
    QApplication.processEvents()
    assert documentation_theme(title) == "midnight"
    assert documentation_theme(rich) == "midnight"


# -- nothing flashes, the Tab order, the start-up guard ----------------------------------------


class _WindowsShown(QObject):
    def __init__(self, window: QWidget) -> None:
        super().__init__()
        self._window = window
        self.shown: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and watched is not self._window
        ):
            self.shown.append(watched.objectName() or type(watched).__name__)
        return False


def test_building_later_never_shows_a_window_of_its_own(qtbot: Any, window: MainWindow) -> None:
    window.show()
    qtbot.waitExposed(window)
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    watcher = _WindowsShown(window)
    application.installEventFilter(watcher)
    try:
        for workspace in (*LAZY, Workspace.SETTINGS, Workspace.DOCUMENTATION):
            open_workspace(window, workspace)
            QApplication.processEvents()
        build_everything(window)
        QApplication.processEvents()
    finally:
        application.removeEventFilter(watcher)

    assert watcher.shown == []
    # No other window took the activation (activation itself arrives when the platform says).
    assert QApplication.activeWindow() in (None, window)


# Walking the focus chain from Python leaves wrappers of Qt's internal widgets behind (see
# ui/focus_order.py): the comparison runs in its own process.
_TAB_ORDER_SCRIPT = """
import re
import sys
from pathlib import Path
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication
application = QApplication([])
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import lazy_pages
from beatneat.ui.main_window import MainWindow

# Activity's sample row names the time of day ("4:25 AM. Example: ..."); the two windows are
# built seconds apart, so a minute can turn between them (CI on Linux, 0.8.36).
CLOCK = re.compile("[0-9]{1,2}:[0-9]{2}( ?[AP]M)?")

def chain(window):
    found = []
    node = window.nextInFocusChain()
    while node is not window:
        if node.focusPolicy() != Qt.FocusPolicy.NoFocus and not node.objectName().endswith(
            ("JobPauseButton", "JobContinueButton", "JobCancelButton")
        ):
            name = CLOCK.sub("<time>", node.accessibleName())
            found.append((type(node).__name__, node.objectName(), name))
        node = node.nextInFocusChain()
    return found

factory = create_session_factory(create_database(Path(sys.argv[1])))
lazy = MainWindow(factory)
for workspace in reversed(lazy.lazy_pages.pending()):  # built in any order
    lazy.lazy_pages.ensure(workspace)
docs = lazy.documentation_workspace
docs.open_section("maintenance")
docs.build_all()
built_later = chain(lazy)
lazy_pages.LazyPages.placeholder = lambda self, workspace, build: build()
eager = MainWindow(factory)
eager.documentation_workspace.build_all()
built_with_window = chain(eager)
# Release both trees while the event loop can still deliver their deferred deletes.
for window in (lazy, eager):
    window.close()
    window.deleteLater()
application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
factory.kw["bind"].dispose()
print("same" if built_later == built_with_window else "different", len(built_later))
"""


@pytest.mark.timeout(480)
def test_a_part_built_later_takes_its_place_in_the_tab_order(tmp_path: Path) -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    completed = subprocess.run(
        [sys.executable, "-c", _TAB_ORDER_SCRIPT, str(tmp_path / "inventory.sqlite3")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=420,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr[-2000:]
    verdict, count = completed.stdout.strip().splitlines()[-1].split()
    assert verdict == "same" and int(count) > 1000


# The window with the style sheet, as the desktop builds it. Before 0.8.x it took 25-30 s on a
# busy development machine (the style sheet re-polished every page as it was placed); now about
# 2 s there. The limit only catches a return of the old cost on a slow CI runner.
_STARTUP_LIMIT_SECONDS = 60.0
# Widgets in the window when it shows: about 6,000 (10,800 before); a part built with the window
# again (Help's guide alone is 3,700) crosses it. 0.8.59: about 8,090 here, where Home's read
# runs with the window (the desktop reads Home after the first frame). 0.8.60: 9,079 measured on
# the composed release, every Settings group built here with its sub-group headings (about 240,
# each a heading, its title and its line) and the Library redesign's panes, with Home's width
# layout deferred until after the first show.
_STARTUP_WIDGET_LIMIT = 9_250


def test_the_window_builds_quickly_and_small(qtbot: Any, session_factory: SessionFactory) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    settings = UserSettings(theme="midnight")
    started = time.perf_counter()

    window = build_main_window(
        application,
        settings,
        lambda: MainWindow(session_factory, user_settings=settings, defer_startup_work=True),
    )
    qtbot.addWidget(window)
    try:
        window.show()
        qtbot.waitExposed(window)
        elapsed = time.perf_counter() - started

        # 0.8.35 (part QA): the keyed sheet, the token sheet of the saved theme and size first.
        sheet = application.styleSheet()
        assert sheet == keyed_stylesheet("midnight", "medium")
        assert sheet.startswith(stylesheet_for_theme("midnight", "medium"))
        assert elapsed < _STARTUP_LIMIT_SECONDS, elapsed
        assert len(window.findChildren(QWidget)) < _STARTUP_WIDGET_LIMIT
        # 0.8.61: the menu's Documentation row (its overlay and count chip: two widgets) opens
        # the guide, which is still built only when it is first opened.
        documentation_row = window.navigation.item(Workspace.DOCUMENTATION)
        assert documentation_row is not None and documentation_row.text() == "Documentation"
        assert isinstance(window.lazy_pages, LazyPages) and window.lazy_pages.pending() == LAZY
        assert not window.documentation_workspace.started
    finally:
        window.close()
        finish_background_threads(window)


def test_importing_the_desktop_entry_point_does_not_load_the_service() -> None:
    """Importing the entry point alone does not start the desktop."""

    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, beatneat.ui.app; print('beatneat.automation.service' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr[-2000:]
    assert completed.stdout.strip().splitlines()[-1] == "False"


@pytest.mark.timeout(480)
def test_cold_service_import_finishes_before_the_main_window_shows(tmp_path: Path) -> None:
    cache = tmp_path / "empty-bytecode-cache"
    environment = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path

from PySide6.QtWidgets import QWidget

from beatneat.config import AppPaths
from beatneat.ui import app as desktop

def deny_network(event, _arguments):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("This cold-start test runs without network access")

sys.addaudithook(deny_network)
name = "beatneat.automation.service"
assert sys.dont_write_bytecode
assert name not in sys.modules
sys.pycache_prefix = sys.argv[2]

def build(app, icon, paths, prepared, *, safe_mode, **_options):
    # Observe what is loaded at the boundary before actual desktop window construction.
    print(f"service_loaded={name in sys.modules}", flush=True)
    window = QWidget()
    window.show()
    return window

def finish(app, window, prepared, crash_store, paths, *, safe_mode, **_options):
    try:
        window.close()
        return 0
    finally:
        prepared.writer.stop()
        prepared.engine.dispose()
        crash_store.complete_session()
        crash_store.restore_exception_hooks()

desktop._build_desktop_window = build
desktop._run_desktop = finish
raise SystemExit(desktop.launch_app(paths=AppPaths.from_base(Path(sys.argv[1])), safe_mode=True))
""",
            str(tmp_path),
            str(cache),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=420,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr[-2000:]
    assert "service_loaded=True" in completed.stdout
    assert not cache.exists()


def test_settings_knows_the_job_controls_mark() -> None:
    from beatneat.ui import job_controls, setting_info

    assert setting_info.JOB_CONTROLS_PROPERTY == job_controls.JOB_CONTROLS_PROPERTY

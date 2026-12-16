"""0.8.37 (part UX): the window's start-up calls into Python far less, and builds less.

Acceptance run6 (production, 0.8.36) found a 7.4 s start-up block whose top frames were Python
methods Qt calls while the window is built and styled (event filters, a check box's
``changeEvent``), each a hand-over of the interpreter lock while another thread runs Python, and
a 403 ms pause right after the window showed (Settings aligning the label column of every
group). Now:

* Settings' group pages are placed in their scroll areas when first shown, or ahead of that a
  little at a time after start-up (``SettingsWorkspace.prepare_groups``): the window's build and
  first style sheet no longer polish about 4,900 of its 6,500 widgets;
* the icons are tinted once, under the style sheet (``action_icons.deferred_tints``);
* the mouse's Back and Forward filter watches lists and tables only (text views and scroll areas
  pass the buttons on to the window), the tour watches the window only while it shows;
* a wrapping check box has no ``changeEvent``; a hidden Settings group is aligned when shown;
* Home keeps its Recent changes rows and builds a row only when it is shown.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QThread
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QPushButton,
    QTextBrowser,
    QWidget,
)

from beatneat.application.home_overview import HomeOverview, RecentChange
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.ui import action_icons
from beatneat.ui.app import build_main_window
from beatneat.ui.home_workspace import CHANGE_ROWS_READ, HomeWorkspace
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.window_banners import WindowBanners
from beatneat.ui.wrapping_check_box import WrappingCheckBox

_WAIT_MS = 30_000


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _polished(widget: QWidget) -> bool:
    return widget.testAttribute(Qt.WidgetAttribute.WA_WState_Polished)


@pytest.fixture
def desktop(
    qtbot: Any, session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    """The styled desktop with credential snapshots supplied by each test."""

    monkeypatch.setattr(WindowBanners, "_read_provider_credentials", lambda _banners: {})
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    previous = application.styleSheet()
    settings = UserSettings()
    window = build_main_window(
        application,
        settings,
        lambda: MainWindow(session_factory, user_settings=settings, defer_startup_work=True),
    )
    qtbot.addWidget(window)
    yield window
    window.close()
    application.setStyleSheet(previous)


# -- Settings' group pages -------------------------------------------------------------------


def test_settings_only_constructs_the_category_opened_by_a_deep_link(
    desktop: MainWindow,
) -> None:
    workspace = desktop.settings_workspace
    assert not any(group.sections for group in workspace._groups)
    control = workspace.find_control("namingTemplateEdit")
    assert control is not None
    desktop.show()
    desktop._open_documented_setting("names", "namingTemplateEdit")
    assert desktop.current_workspace() == Workspace.SETTINGS
    assert workspace.current_group() == "names"
    assert workspace.find_control("namingTemplateEdit") is control
    groups = [group.group.key for group in workspace._groups if group.sections]
    assert groups == ["names"]


@pytest.mark.parametrize(
    "eager_read_finished", [True, False], ids=["same_snapshot", "pending_read"]
)
def test_a_group_built_when_opened_looks_the_same_as_eager(
    qtbot: Any,
    desktop: MainWindow,
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    eager_read_finished: bool,
) -> None:
    """Building one category when it opens preserves its rows, styles and positions."""

    from beatneat.ui import settings_workspace as workspace_module

    snapshot = {
        "acoustid_user_key": {
            "state": "missing",
            "message": (
                "AcoustID user API key: missing. Fingerprint lookups are paused. The credential "
                "store is unavailable. AcoustID will require your user API key for lookups from "
                "January 1, 2027. Copy the API key shown on acoustid.org's API key page after you "
                "sign in (https://acoustid.org/api-key) and save it in Settings > Identification."
            ),
        }
    }
    desktop.banners.provider_credentials(snapshot)
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    settings = UserSettings()
    real = workspace_module.SettingsWorkspace.__init__

    def placed_at_once(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["defer_group_pages"] = False
        real(self, *args, **kwargs)

    with monkeypatch.context() as building:
        building.setattr(workspace_module.SettingsWorkspace, "__init__", placed_at_once)
        eager = build_main_window(
            application,
            settings,
            lambda: MainWindow(session_factory, user_settings=settings, defer_startup_work=True),
        )
    qtbot.addWidget(eager)
    if eager_read_finished:
        eager.banners.provider_credentials(snapshot)
    assert eager.settings_workspace.groups_attached
    for window in (desktop, eager):
        window.resize(1400, 900)
        window.show()
        window.navigation.setCurrentRow(Workspace.SETTINGS)
    try:
        # Identification keeps its geometry while a credential snapshot is pending.
        for key in (GROUP_KEYS[0], GROUP_KEYS[1]):
            pages = []
            for window in (desktop, eager):
                page = window.settings_workspace.open_group(key)
                assert page is not None
                workspace = window.settings_workspace
                qtbot.waitUntil(lambda workspace=workspace: not workspace._info_waiting)
                qtbot.wait(100)
                pages.append(page)

            def shape(page: QWidget) -> list[tuple[object, ...]]:
                return [
                    (
                        type(widget).__name__,
                        widget.objectName(),
                        widget.geometry().getRect(),
                        widget.font().key(),
                        widget.isVisible(),
                        widget.palette()
                        .color(QPalette.ColorGroup.Active, widget.foregroundRole())
                        .rgba(),
                    )
                    for widget in (page, *page.findChildren(QWidget))
                    if widget.isVisible()  # what shows (folded Advanced rows align when opened)
                ]

            def same_shape(pages: tuple[QWidget, ...] = tuple(pages)) -> bool:
                first, second = map(shape, pages)
                if len(first) != len(second):
                    return False
                for left, right in zip(first, second, strict=True):
                    if left == right:
                        continue
                    # Native arrow toggles can receive the style's 2 px focus treatment.
                    if left[0] != "QToolButton" or left[:2] != right[:2] or left[3:] != right[3:]:
                        return False
                    x, y, width, height = left[2]
                    other_x, other_y, other_width, other_height = right[2]
                    if (x, y, height) != (other_x, other_y, other_height):
                        return False
                    if abs(width - other_width) > 2:
                        return False
                return True

            # Every shown widget in the same place, font and colour once both settled
            # (their label columns are aligned on later turns; slower on Linux CI). Pixels and
            # the current colour group are not compared: only the active window draws its focused
            # control's focus and uses its active colours.
            try:
                qtbot.waitUntil(same_shape, timeout=_WAIT_MS)
            except Exception:  # name the widgets that differ
                differ = [
                    (one, two)
                    for one, two in zip(shape(pages[0]), shape(pages[1]), strict=False)
                    if one != two
                ]
                pytest.fail(f"{key}: {len(differ)} widgets differ, first {differ[:3]}")
    finally:
        eager.close()


# -- icons, filters and the check box ---------------------------------------------------------


def test_icons_given_during_the_build_are_tinted_once_after_it(qtbot: Any) -> None:
    button = QPushButton("Scan")
    qtbot.addWidget(button)
    with action_icons.deferred_tints() as pending:
        action_icons.set_action_icon(button, "scan")
        assert button.icon().isNull()  # not yet: the style sheet comes first
    assert pending == [button]
    assert action_icons.tint_deferred(pending) == 1
    assert not button.icon().isNull()
    # From now on its colours keep it tinted, as an icon given outside the build.
    other = QPushButton("Scan")
    qtbot.addWidget(other)
    action_icons.set_action_icon(other, "scan")
    assert not other.icon().isNull()


def test_repeated_style_and_palette_events_tint_each_icon_once(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    button = QPushButton("Scan")
    qtbot.addWidget(button)
    action_icons.set_action_icon(button, "scan")
    initial_icon = button.icon().cacheKey()
    seen: list[QWidget] = []
    real_tint = action_icons.tint_action_icon

    def tint(widget: QWidget, *, disabled: QColor | None = None) -> None:
        seen.append(widget)
        real_tint(widget, disabled=disabled)

    monkeypatch.setattr(action_icons, "tint_action_icon", tint)
    for color in ("#136c78", "#246d8a", "#512189"):
        palette = button.palette()
        palette.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText, QColor(color))
        button.setPalette(palette)
        QApplication.sendEvent(button, QEvent(QEvent.Type.StyleChange))
    QApplication.processEvents()

    assert seen.count(button) == 1
    assert button.icon().cacheKey() != initial_icon


def test_the_back_button_filter_watches_lists_and_tables_only(
    qtbot: Any, desktop: MainWindow
) -> None:
    watched: list[QObject] = []
    shell = desktop.shell
    real = type(shell).eventFilter

    def spy(self: Any, target: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            watched.append(target)
        return bool(real(self, target, event))

    desktop.resize(1400, 900)
    desktop.show()
    type(shell).eventFilter = spy  # type: ignore[method-assign]
    try:
        desktop.navigation.setCurrentRow(Workspace.LIBRARY)
        desktop.repaint()
        qtbot.wait(50)
    finally:
        type(shell).eventFilter = real  # type: ignore[method-assign]
    for target in watched:
        parent = target.parent()
        assert isinstance(parent, QAbstractItemView), type(parent).__name__
        assert parent.window() is desktop  # never a choice box's pop-up list

    # A text view passes the Back button on to the window, which takes it there.
    desktop.navigation.setCurrentRow(Workspace.ACTIVITY)
    desktop.navigation.setCurrentRow(Workspace.LIBRARY)
    desktop.show_documentation("overview")
    browsers = [
        browser
        for browser in desktop.documentation_workspace.findChildren(QTextBrowser)
        if browser.isVisible()
    ]
    target = browsers[0].viewport() if browsers else desktop.documentation_workspace
    QTest.mouseClick(target, Qt.MouseButton.BackButton, pos=QPoint(5, 5))
    assert desktop.current_workspace() == Workspace.LIBRARY


def test_the_tour_watches_the_window_only_while_it_shows(qtbot: Any, desktop: MainWindow) -> None:
    tour = desktop.guidance.tour
    assert tour._watching_window is False
    desktop.resize(1400, 900)
    desktop.show()
    assert tour.start()
    assert tour._watching_window is True
    tour.skip()
    assert tour._watching_window is False


def test_a_wrapping_check_box_measures_again_for_a_new_font(qtbot: Any) -> None:
    assert "changeEvent" not in WrappingCheckBox.__dict__
    box = WrappingCheckBox("Keep the best copy of each song and recycle the others")
    qtbot.addWidget(box)
    narrow = 160
    before = box.heightForWidth(narrow)
    font = QFont(box.font())
    font.setPointSizeF(font.pointSizeF() * 1.6)
    box.setFont(font)
    assert box.heightForWidth(narrow) > before


def test_a_hidden_settings_group_is_aligned_when_it_is_shown(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    hidden = workspace._groups[-1]
    labels = [
        widget
        for widget in hidden.page.findChildren(QWidget)
        if widget.objectName().endswith("Label") or widget.minimumWidth() > 0
    ]
    for label in labels:
        label.setMinimumWidth(0)
    # A restyle of a hidden group asks nothing of its rows.
    QApplication.sendEvent(hidden.page, QEvent(QEvent.Type.StyleChange))
    qtbot.wait(20)
    assert all(label.minimumWidth() == 0 for label in labels)
    workspace.open_group(hidden.group.key)
    qtbot.wait(20)
    assert hidden.scroll.isVisible()
    window.close()


# -- Home's Recent changes ---------------------------------------------------------------------


def _changes(count: int) -> tuple[RecentChange, ...]:
    now = datetime(2026, 11, 22, 9, 0, tzinfo=UTC)
    return tuple(
        RecentChange(
            category="tags",
            is_undo=False,
            journal="file",
            operation_ids=(f"op-{index}",),
            count=1,
            moved=0,
            last_at=now - timedelta(minutes=index),
            first_at=now - timedelta(minutes=index),
            name=f"Artist - Title {index}.mp3",
            path=f"M:\\Music\\Artist\\Album\\{index:02} Title.mp3",
        )
        for index in range(count)
    )


def _overview(changes: tuple[RecentChange, ...]) -> HomeOverview:
    return HomeOverview(
        status=LibraryStatusCounts(tracks=10, albums=2, artists=1, last_scan_at=None),
        changes=changes,
        read_at=datetime(2026, 11, 22, 9, 0, tzinfo=UTC),
    )


def test_late_home_read_renders_only_when_home_is_shown(
    desktop: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop.navigation.setCurrentRow(Workspace.LIBRARY)
    shell = desktop.shell
    applied = []
    monkeypatch.setattr(shell.home, "set_library_status", applied.append)
    first = _overview(_changes(1))
    latest = _overview(_changes(2))
    shell._home_stale = False
    shell._on_home_read("library", first)
    shell._on_home_read("library", latest)
    assert applied == []

    desktop.navigation.setCurrentRow(Workspace.HOME)
    assert applied == [latest]


def test_home_keeps_its_rows_and_builds_only_the_rows_it_shows(qtbot: Any) -> None:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1200, 700)
    home.show()
    changes = _changes(24)
    home.set_overview(_overview(changes))
    rows = home.change_rows()
    assert 6 <= len(rows) < CHANGE_ROWS_READ

    # The same changes read again keep every row.
    home.set_overview(_overview(changes))
    assert home.change_rows() == rows

    # A new change on top: the rows below are kept, the new one is built.
    newer = _changes(25)
    moved = (
        RecentChange(
            category="tags",
            is_undo=False,
            journal="file",
            operation_ids=("op-new",),
            count=1,
            moved=0,
            last_at=newer[0].last_at + timedelta(minutes=1),
            first_at=newer[0].first_at + timedelta(minutes=1),
            name="Artist - Newest.mp3",
        ),
        *changes,
    )
    home.set_overview(_overview(moved))
    after = home.change_rows()
    assert after[0] not in rows
    assert set(after[2:]) <= set(rows)


# -- the workspace stack -------------------------------------------------------------------------


def test_the_workspace_stack_asks_its_pages_for_a_height_for_a_width_once(qtbot: Any) -> None:
    """A plain stack's height for a width (the tallest page's, shown or not) was asked by every
    layout above it, three times a switch here; the workspace stack is asked none (its own
    layout still asks each page once when the shown page changes)."""

    from PySide6.QtWidgets import QStackedWidget, QVBoxLayout

    from beatneat.ui.window_widgets import WorkspaceStack

    asked: dict[str, list[str]] = {}

    def run(stack: QStackedWidget, name: str) -> list[str]:
        calls: list[str] = []

        class _Page(QWidget):
            def __init__(self, key: str) -> None:
                super().__init__()
                self.key = key

            def hasHeightForWidth(self) -> bool:
                return True

            def heightForWidth(self, width: int) -> int:
                calls.append(self.key)
                return 100

        holder = QWidget()
        qtbot.addWidget(holder)
        QVBoxLayout(holder).addWidget(stack)
        for key in "abc":
            stack.addWidget(_Page(key))
        holder.resize(800, 600)
        holder.show()
        qtbot.wait(10)
        calls.clear()
        stack.setCurrentIndex(2)
        holder.resize(900, 600)
        qtbot.wait(20)
        asked[name] = calls
        return calls

    plain = run(QStackedWidget(), "plain")
    ours = run(WorkspaceStack(), "workspace")
    assert not WorkspaceStack().hasHeightForWidth()
    assert len(ours) <= 3 < len(plain), asked


# -- lazy pages built ahead ----------------------------------------------------------------------


def test_opening_duplicates_leaves_fingerprint_tools_unbuilt_until_requested(
    desktop: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import look_alikes_controller

    reads: list[tuple[int, bool]] = []

    def read_look_alikes(
        _factory: SessionFactory, sort: tuple[int, bool], **_options: Any
    ) -> tuple[int, tuple]:
        # 0.8.61: the read also takes the video-track choice (video_tracks).
        reads.append(sort)
        return 0, ()

    monkeypatch.setattr(look_alikes_controller, "read_look_alikes", read_look_alikes)
    desktop.show()
    desktop.navigation.setCurrentRow(Workspace.DUPLICATES)
    workspace = desktop.duplicates_workspace
    assert desktop.workspace_stack.currentWidget() is workspace
    assert desktop.findChild(QWidget, "duplicatesLookAlikesView") is None
    assert "duplicateGroups" in desktop.track_menu_controller.installers
    assert "lookAlikes" not in desktop.track_menu_controller.installers

    desktop._show_playback_status("Playing a copy", True)
    desktop.navigation.setCurrentRow(Workspace.TOOLS)
    assert desktop.findChild(QWidget, "duplicatesLookAlikesView") is None
    assert reads == []

    desktop.tools_wiring.open_look_alikes()
    view = workspace.look_alikes
    assert desktop.tools_workspace.pages.currentWidget() is workspace.look_alikes_scroll
    assert "lookAlikes" in desktop.track_menu_controller.installers
    assert desktop.look_alikes_controller.exact_job.bar is not None
    assert view.stop_duplicate_playback_button.isEnabled()
    qtbot.waitUntil(lambda: not desktop.look_alikes_controller._look_alikes_runner.busy)
    assert len(reads) == 1
    view.back_requested.emit()
    assert desktop.workspace_stack.currentIndex() == Workspace.TOOLS
    assert desktop.tools_workspace.pages.currentWidget() is not workspace.look_alikes_scroll

    desktop.tools_wiring.open_look_alikes()
    assert workspace.look_alikes is view
    qtbot.waitUntil(lambda: not desktop.look_alikes_controller._look_alikes_runner.busy)
    assert len(reads) == 2


def test_the_desktop_builds_its_lazy_pages_ahead_one_at_a_time(
    desktop: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    lazy = desktop.lazy_pages
    pending = lazy.pending()
    assert Workspace.DUPLICATES in pending
    built: list[int] = []
    lazy.page_built.connect(built.append)
    monkeypatch.setattr(type(lazy), "_idle", lambda self: True)

    lazy.prebuild_after_start_up()
    timer = lazy._prebuild_timer
    assert timer is not None and timer.isActive()
    # Deliver Qt timer ticks ourselves so desktop activity and elapsed time cannot affect them.
    timer.stop()
    assert not built
    for count in range(1, len(pending) + 1):
        timer.timeout.emit()
        assert tuple(built) == pending[:count]
        assert lazy.pending() == pending[count:]

    timer.timeout.emit()
    assert tuple(built) == pending
    # A first open now only shows the page built ahead.
    desktop.resize(1400, 900)
    desktop.show()
    desktop.navigation.setCurrentRow(Workspace.DUPLICATES)
    assert desktop.workspace_stack.currentWidget() is desktop.duplicates_workspace
    assert tuple(built) == pending


@pytest.mark.parametrize("busy", ["read", "dialog"])
def test_lazy_prebuild_waits_while_the_desktop_is_busy(
    desktop: MainWindow, monkeypatch: pytest.MonkeyPatch, busy: str
) -> None:
    lazy = desktop.lazy_pages
    pending = lazy.pending()
    assert pending
    read = SimpleNamespace(isRunning=lambda: True)
    dialog = QDialog() if busy == "dialog" else None
    find_children = desktop.findChildren

    def find_read_threads(child_type):
        if child_type is QThread:
            return [read] if busy == "read" else []
        return find_children(child_type)

    with monkeypatch.context() as patched:
        patched.setattr(QApplication, "mouseButtons", lambda: Qt.MouseButton.NoButton)
        patched.setattr(QApplication, "activePopupWidget", lambda: None)
        patched.setattr(QApplication, "activeModalWidget", lambda: dialog)
        patched.setattr(desktop, "findChildren", find_read_threads)
        lazy._prebuild_next()

    assert lazy.pending() == pending


def test_home_rows_never_open_as_windows_of_their_own(qtbot: Any) -> None:
    """A row made without a parent and shown before it was placed opened as a window for a
    moment (most of a 473 ms Home render at 300,000 tracks)."""

    shown_as_windows: list[str] = []

    class _Watch(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if (
                event.type() == QEvent.Type.Show
                and isinstance(watched, QWidget)
                and watched.isWindow()
                and watched.objectName() == "homeChangeRow"
            ):
                shown_as_windows.append(watched.objectName())
            return False

    watch = _Watch()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(watch)
    try:
        home = HomeWorkspace()
        qtbot.addWidget(home)
        home.resize(1200, 700)
        home.show()
        home.set_overview(_overview(_changes(12)))
        qtbot.wait(20)
    finally:
        application.removeEventFilter(watch)
    assert home.change_rows()
    assert shown_as_windows == []
    assert all(not row.isWindow() for row in home.change_rows())

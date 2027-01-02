"""Workspace pages built when they are first opened (0.8.x, faster start-up).

The window used to build every page before it showed. Duplicates, Tools and Analytics are now
built the first time they are opened; until then the workspace stack holds an empty placeholder
at the page's index (the index stays the page's ``Workspace``), and the page's window attributes
(``window.duplicates_workspace``, ``window.duplicates_controller``, ``window.tools_workspace``,
``window.analytics_workspace``) do not exist yet. Home, Library, Review, Activity, Research and
Settings are built with the window, and Help's full guide builds its sections on first open
(``ui/documentation_workspace.py``).

* **Opening a page builds it first:** ``NavigationController.on_workspace_changed`` (the rail,
  Ctrl+1 onwards, Back and Forward, Help, a drill-down) calls ``ensure`` before the stack shows
  the page, so it never shows the placeholder.
* **Code that needs a page without opening it** calls ``ensure`` (a tool opened from Library's
  More menu, the tour's examples). Code that only follows a page when it is there checks
  ``is_built`` or keeps its ``getattr(window, "tools_workspace", None)``; a page built later reads
  what it shows when it is opened, so nothing is lost meanwhile.
* **The guided tour** builds every page (``build_all``) before it looks for its stops' targets.
* **Tests** that look widgets up by objectName (``findChild``) open the page or call
  ``window.lazy_pages.ensure(Workspace.X)`` / ``build_all()`` first; ``tests/ui/lazy_pages.py``
  has the helpers. Reading a lazy page's window attribute before it is built raises an
  ``AttributeError`` that says so.
* **A page built later looks like one built with the window:** ``finish`` gives its buttons
  their icons, its controls their hover help, its scroll views the mouse's Back and Forward and
  its tables the row height at the text size in use; the style sheet in use gives it the current
  theme and text size; and the window installs its track menus and job controls again (both
  install only what is new).
"""

from __future__ import annotations

import importlib
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.ui.action_icons import decorate_action_buttons
from beatneat.ui.focus_order import place_in_tab_order
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

# The window attributes a lazy page's builder sets, by page (the clear error before it is built).
LAZY_PAGE_ATTRIBUTES: dict[str, Workspace] = {
    "duplicates_workspace": Workspace.DUPLICATES,
    "duplicates_controller": Workspace.DUPLICATES,
    "tools_workspace": Workspace.TOOLS,
    "analytics_workspace": Workspace.ANALYTICS,
}

PLACEHOLDER_PROPERTY = "lazyPagePlaceholder"

# 0.9.10: the modules that Duplicates and Analytics load on their first open, each after the ones it
# needs. Loaded at the click they were most of it (180 ms of Analytics' 260 on a fast computer,
# 0.5 s on a laptop). ``load_ahead`` loads one in each turn of the event loop instead.
LOADED_AHEAD: Final = (
    "beatneat.ui.duplicate_why",
    "beatneat.ui.duplicates_presenter",
    "beatneat.ui.duplicate_patterns_view",
    "beatneat.ui.duplicate_why_panel",
    "beatneat.ui.duplicate_grid",
    "beatneat.ui.duplicates_workspace",
    "beatneat.ui.duplicate_removal_job",
    "beatneat.ui.duplicates_controller",
    "beatneat.application.genre_history.store",
    "beatneat.application.genre_history.plays",
    "beatneat.application.genre_history.cube",
    "beatneat.application.genre_history.figures",
    "beatneat.application.genre_history.boards",
    "beatneat.application.genre_history.reads",
    "beatneat.application.genre_history.mood_map",
    "beatneat.ui.genres_time_models",
    "beatneat.ui.genres_time_charts",
    "beatneat.ui.genres_release_strip",
    "beatneat.ui.genres_extras",
    "beatneat.ui.genres_band_evolution",
    "beatneat.ui.genre_key_wheel",
    "beatneat.ui.genres_fingerprints",
    "beatneat.ui.genres_time_data",
    "beatneat.ui.genres_mood_map",
    "beatneat.ui.genres_names_board",
    "beatneat.ui.genres_time_section",
    "beatneat.ui.genres_time_wiring",
)


def _load_tool_modules() -> None:
    """Import only. The window thread still constructs every widget."""
    for name in (
        "beatneat.ui.playlists_page",
        "beatneat.ui.sound_steps",
        "beatneat.ui.sound_workshop",
        "beatneat.automation.sound_listening",
        "beatneat.ui.addon_setup",
    ):
        importlib.import_module(name)


def placeholder_name(workspace: Workspace) -> str:
    """The object name of ``workspace``'s placeholder (``lazyDuplicatesPage``)."""

    return f"lazy{workspace.name.title()}Page"


@dataclass(slots=True)
class _Pending:
    placeholder: QWidget
    build: Callable[[], QWidget]


class LazyPages(WindowController):
    """The workspace pages the window builds on first open, and their placeholders."""

    # The Workspace of a page that was just built (after ``finish``).
    page_built = Signal(int)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._pending: dict[Workspace, _Pending] = {}
        self._prebuild_timer: QTimer | None = None
        self._prebuild_due = 0.0  # when its next turn should come (``monotonic``)
        self._prebuild_waited = False  # the last turn came late and built nothing
        self._load_timer: QTimer | None = None
        self._to_load = list(LOADED_AHEAD)
        self._stopped = False
        self._tool_imports: threading.Thread | None = None
        self._sound_ready = False

    def placeholder(self, workspace: Workspace, build: Callable[[], QWidget]) -> QWidget:
        """The empty page the stack holds at ``workspace``'s index until ``build`` runs."""

        page = QWidget()
        page.setObjectName(placeholder_name(workspace))
        page.setProperty(PLACEHOLDER_PROPERTY, int(workspace))
        page.setAccessibleName(f"{workspace.name.title()} (opens when first shown)")
        self._pending[workspace] = _Pending(page, build)
        return page

    def is_built(self, workspace: Workspace) -> bool:
        """False while ``workspace`` is a lazy page not opened yet."""

        return workspace not in self._pending

    def pending(self) -> tuple[Workspace, ...]:
        """The lazy pages not built yet, in workspace order."""

        return tuple(sorted(self._pending))

    def ensure(self, workspace: int) -> None:
        """Build ``workspace``'s page now if it is a lazy page not built yet (else nothing)."""

        try:
            pending = self._pending.pop(Workspace(workspace), None)
        except ValueError:
            return
        if pending is None:
            return
        stack = self._window.workspace_stack
        # 0.8.35 (part QA): the builders make the page a child of the stack from the start, so
        # placing it below moves no widget to a new parent (each move told every widget of the
        # moved part its style changed: 35 ms for Duplicates' page on its own).
        page = pending.build()
        index = stack.indexOf(pending.placeholder)
        shown = stack.currentIndex() == index
        # The page takes the placeholder's index; nothing listening to the stack sees a change
        # (its current page is the same, or the new page at the same index).
        blocked = stack.blockSignals(True)
        try:
            stack.insertWidget(index, page)
            stack.removeWidget(pending.placeholder)
            if shown:
                stack.setCurrentIndex(index)
        finally:
            stack.blockSignals(blocked)
        # In the window's own order: its jobs' Pause, Stop and Continue, then what the window
        # gives its widgets (icons, hover help...), then its lists' track menus (both install
        # only what is new).
        self._window.job_surface_controller.install_job_bars()
        self.finish(page)
        self._window.track_menu_controller.install()
        # Tab moves into the page where its stand-in stood (after the page before it).
        place_in_tab_order(page, pending.placeholder)
        # Out of the window now (findChild no longer finds it), deleted on the next turn.
        pending.placeholder.setParent(None)
        pending.placeholder.deleteLater()
        self.page_built.emit(int(workspace))

    # 0.9.10: how long after one module of a lazy page the next one is loaded.
    LOAD_INTERVAL_MS = 15

    def stop_building(self) -> None:
        """Build no page any more: the window has begun to close."""

        self._stopped = True
        for timer in (self._load_timer, self._prebuild_timer):
            if timer is not None:
                timer.stop()

    def shutdown(self) -> None:
        """Finish the imports before Qt releases the window (with the other controllers)."""

        self.stop_building()
        if self._tool_imports is not None:
            # This worker only imports modules. It never waits on the GUI thread.
            self._tool_imports.join()

    def load_ahead(self) -> None:
        """Load the modules of the lazy pages, one in each turn, once the window shows (the
        desktop calls it when the window is built; the start itself takes no longer). A page
        opened before that is done loads the rest itself. Nothing on the screen changes."""

        if self._stopped:
            return
        if self._load_timer is None:
            timer = QTimer(self)
            timer.setInterval(self.LOAD_INTERVAL_MS)
            timer.timeout.connect(self._load_next)
            self._load_timer = timer
        self._load_timer.start()

    def _load_next(self) -> None:
        if self._stopped:
            return
        if not self._window.isVisible() or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return  # the next tick looks again
        if self._window._defer_startup_work and self._tool_imports is None:
            self._tool_imports = threading.Thread(
                target=_load_tool_modules, name="tool-imports", daemon=False
            )
            self._tool_imports.start()
        while self._to_load:
            name = self._to_load.pop(0)
            if name not in sys.modules:
                importlib.import_module(name)
                return
        if self._tool_imports is not None:
            if self._tool_imports.is_alive():
                return
            # The list of tools, then the two large pages that its clicks open first, each in its
            # own turn. Their songs and reads wait for the click.
            if not self._sound_ready:
                if QApplication.activePopupWidget() or QApplication.activeModalWidget():
                    return
                if not self.is_built(Workspace.TOOLS):
                    self.ensure(Workspace.TOOLS)
                    return
                if self._window.tools_workspace.build_own_page():
                    return
            self._sound_ready = True
        if self._load_timer is not None:
            self._load_timer.stop()

    # 0.8.37 (part UX): how long apart the desktop builds its lazy pages after start-up.
    PREBUILD_INTERVAL_MS = 1_500

    def prebuild_after_start_up(self) -> None:
        """Build the lazy pages not opened yet, one every ``PREBUILD_INTERVAL_MS`` (the desktop
        calls it once the window has settled).

        0.8.37 (part UX): a first open built its page on the click, laid it out, polished it
        and painted it in one turn: Duplicates' 138-175 ms on production. Built ahead, one page
        at a time while the window is idle, a first open only lays out and paints.
        The start-up stays as fast as before (nothing is built there).
        """

        if self._stopped:
            return
        if self._prebuild_timer is None:
            timer = QTimer(self)
            timer.setInterval(self.PREBUILD_INTERVAL_MS)
            timer.timeout.connect(self._prebuild_turn)
            self._prebuild_timer = timer
        self._prebuild_timer.start()
        self._prebuild_due = monotonic() + self._prebuild_timer.interval() / 1000

    # 0.9.13: how long apart the parts of the tools' pages are built while the list of tools is
    # in view.
    TOOLS_INTERVAL_MS = 75

    # A turn that comes this much too late follows something else that held the window until now.
    LATE_SECONDS = 0.03

    def tools_opened(self) -> None:
        """Tools is in view: have the pages ready that its tools open on."""

        self.prebuild_after_start_up()
        if not self._stopped:
            self._next_prebuild(self.TOOLS_INTERVAL_MS)

    def _next_prebuild(self, interval: int) -> None:
        if self._prebuild_timer is not None:
            self._prebuild_timer.setInterval(interval)
            self._prebuild_due = monotonic() + interval / 1000

    def _prebuild_turn(self) -> None:
        """The timer's turn. After something else that held the window, such as the clean-up, the
        window answers first and the next turn builds: two stops in a row are one long one."""

        timer = self._prebuild_timer
        late = monotonic() > self._prebuild_due + self.LATE_SECONDS
        if timer is not None and late and not self._prebuild_waited:
            self._prebuild_waited = True
            self._next_prebuild(timer.interval())
            return
        self._prebuild_waited = False
        self._prebuild_next()

    def _prebuild_next(self) -> None:
        if self._stopped:
            return
        if self._in_use():
            return  # the next tick looks again
        pending = self.pending()
        tools = None if Workspace.TOOLS in pending else self._window.tools_workspace
        # The likeliest next click opens one of these pages. Their parts are small: they don't
        # wait for the reads of a large library, which go on for half a minute. In front of a
        # tool they do, like every other page: each part stopped the tool just opened.
        listed = tools is not None and tools.list_page.isVisible() and tools.build_ahead()
        self._next_prebuild(self.TOOLS_INTERVAL_MS if listed else self.PREBUILD_INTERVAL_MS)
        if listed:
            return
        if self._reading():
            return
        if pending:
            self.ensure(pending[0])
        elif (tools is None or not tools.build_ahead()) and self._prebuild_timer is not None:
            self._prebuild_timer.stop()

    def _in_use(self) -> bool:
        """Whether a mouse button is held (a drag), or a menu or a dialog is open."""

        return (
            QApplication.mouseButtons() != Qt.MouseButton.NoButton
            or QApplication.activePopupWidget() is not None
            or QApplication.activeModalWidget() is not None
        )

    def _reading(self) -> bool:
        """Whether a read of the window is running. Beside one, each call into Python waits for
        the interpreter lock: Duplicates' build took 617 ms instead of about 80 on the
        production copy while the start-up's reads ran."""

        return any(thread.isRunning() for thread in self._window.findChildren(QThread))

    def build_all(self) -> None:
        """Build every lazy page not built yet (the guided tour; tests).

        0.8.34 (part SB): a page that builds its parts progressively after its first open
        (Tools' groups and five-step page) builds them all now (its ``complete``)."""

        for workspace in self.pending():
            self.ensure(workspace)
        stack = self._window.workspace_stack
        for index in range(stack.count()):
            complete = getattr(stack.widget(index), "complete", None)
            if callable(complete):
                complete()

    def finish(self, root: QWidget) -> None:
        """Give widgets built after the window (a lazy page, a section of Help's guide) what
        the window gives the ones it builds itself: icons, hover help, the mouse's Back and
        Forward on scroll views and the row height of tables."""

        window = self._window
        decorate_action_buttons(root)
        window.navigation_controller.install_control_help(root)
        shell = getattr(window, "shell", None)
        if shell is not None:
            shell.watch_mouse_navigation(root)
        settings = window._user_settings
        window.settings_form.apply_display_scale(
            settings.font_size, settings.table_row_height_mode, root=root
        )


__all__ = [
    "LAZY_PAGE_ATTRIBUTES",
    "LOADED_AHEAD",
    "PLACEHOLDER_PROPERTY",
    "LazyPages",
    "placeholder_name",
]

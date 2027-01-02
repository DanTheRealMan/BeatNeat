"""Where the window is, for Back and Forward, and showing it again (0.8.61).

``capture_place`` reads the place shown (``ui/navigation_history.Place``): the workspace and the
place in it, with what a return there restores:

* **Library**: the track list with its filters (the search, the State, Format, Quality, Needs
  and Plex choices, the genre and year, the Tracks view, the Analytics bar it lists and the
  tracks another workspace asked it to show), or the Albums view with its filter;
* **Review**: its list (proposals, the inbox, kept tracks...) and its state (To decide,
  Approved...);
* **Tools**: the list or the tool page shown;
* **Activity**: its feed or a journal tab; **Analytics**: its tab;
* **Settings**: its group; **Documentation**: the part of the guide last opened.

``restore_place`` shows a place again. It only shows: it never starts a job, an audit or a
write, never changes a file, never opens or re-submits a dialog. A place that cannot be shown
as it was (a tool page gone, a tool busy with another) shows what is nearest (the tool list).
``read_state`` reads a place's state again as it is left.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QTabWidget

from beatneat.ui.documentation_workspace import section_title
from beatneat.ui.navigation_history import Place
from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace, workspace_label
from beatneat.ui.settings_layout import GROUPS_BY_KEY

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_COUNT = re.compile(r"\s*\(?[0-9][0-9,]*\)?$")

# Each workspace's name, as the rail shows it (Documentation has no rail row).
WORKSPACE_NAMES: dict[int, str] = {
    **{int(entry.workspace): entry.label for entry in NAV_ENTRIES},
    int(Workspace.DOCUMENTATION): "Documentation",
}


def _tab_name(text: str) -> str:
    """A tab's words without its mnemonic and its count ("Damaged sources (3)")."""

    return _COUNT.sub("", text.replace("&", "")).strip()


def _label(workspace: int, detail: str = "") -> str:
    name = workspace_label(Workspace(workspace)) if workspace in WORKSPACE_NAMES else ""
    detail = detail.strip()
    return f"{name} > {detail}" if detail and name else name or detail


def capture_place(window: MainWindow) -> Place | None:
    """The place the window shows (None before it shows a workspace)."""

    stack = getattr(window, "workspace_stack", None)
    if stack is None:
        return None
    index = stack.currentIndex()
    if index < 0 or index == Workspace.RESEARCH:
        return None
    workspace = Workspace(index)
    if workspace in (Workspace.ACTIVITY, Workspace.REVIEW) and window.lazy_pages.is_built(
        Workspace.TOOLS
    ):
        tools = window.tools_workspace
        if tools.current_moved_page() is not None:
            key, title = tools.place()
            return Place(index, key, label=_label(index, title))
    if workspace == Workspace.LIBRARY:
        return _library_place(window)
    if workspace == Workspace.REVIEW:
        return _review_place(window)
    if workspace == Workspace.TOOLS and window.lazy_pages.is_built(Workspace.TOOLS):
        key, title = window.tools_workspace.place()
        return Place(index, key, label=_label(index, title))
    if workspace == Workspace.ACTIVITY and hasattr(window, "activity_workspace"):
        return _activity_place(window)
    if workspace == Workspace.ANALYTICS and window.lazy_pages.is_built(Workspace.ANALYTICS):
        analytics = window.analytics_workspace
        tab = analytics.current_tab()
        return Place(index, tab, label=_label(index, analytics.current_title()))
    if workspace == Workspace.SETTINGS and hasattr(window, "settings_workspace"):
        group = window.settings_workspace.current_group()
        found = GROUPS_BY_KEY.get(group)
        return Place(index, group, label=_label(index, found.label if found else ""))
    if workspace == Workspace.DOCUMENTATION:
        section = window.documentation_workspace.current_section
        return Place(index, section, label=_label(index, section_title(section)))
    return Place(index, label=_label(index))


def _library_place(window: MainWindow) -> Place:
    key, state = window.library_page.navigation_place()
    index = int(Workspace.LIBRARY)
    return Place(index, key, state, _label(index, "Albums" if key == "albums" else ""))


def _review_place(window: MainWindow) -> Place:
    index = int(Workspace.REVIEW)
    tabs = window.review_page.review_queue_tabs
    tab = tabs.currentIndex()
    state = (("state", str(getattr(window, "_review_state_filter", "all"))),)
    detail = _tab_name(tabs.tabText(tab)) if tab > 0 else ""
    return Place(index, str(tab), state, _label(index, detail))


def _activity_place(window: MainWindow) -> Place:
    index = int(Workspace.ACTIVITY)
    if not window.activity_workspace.journal_shown:
        return Place(index, "feed", label=_label(index))
    tabs = journal_tabs(window)
    if tabs is None:
        return Place(index, "journal", label=_label(index))
    tab = tabs.currentIndex()
    return Place(index, f"journal:{tab}", label=_label(index, _tab_name(tabs.tabText(tab))))


def journal_tabs(window: MainWindow) -> QTabWidget | None:
    """Activity's journal tabs (the former History's)."""

    return window.activity_workspace.findChild(QTabWidget, "historyTabs")


def read_state(window: MainWindow, place: Place) -> Place:
    """``place`` with its state read again as it is left (Library's filters, Review's state);
    the place itself when it holds no state or its workspace shows another place."""

    if place.workspace == Workspace.LIBRARY:
        key, state = window.library_page.navigation_place(place.key)
        if key == place.key:
            return Place(place.workspace, key, state, place.label)
    elif place.workspace == Workspace.REVIEW and place.state:
        state = (("state", str(getattr(window, "_review_state_filter", "all"))),)
        return Place(place.workspace, place.key, state, place.label)
    return place


def restore_place(window: MainWindow, place: Place, go_to: Callable[[int], None]) -> None:
    """Show ``place`` again: its workspace (``go_to``) and the place in it."""

    workspace = place.workspace
    if workspace == Workspace.DOCUMENTATION:
        # The guide builds that part before it shows, as a documentation link opens it.
        window.documentation_workspace.prepare(place.key or "overview")
    if workspace in (
        Workspace.ACTIVITY,
        Workspace.REVIEW,
        Workspace.TOOLS,
    ) and place.key.startswith("tool:"):
        from beatneat.ui.tool_places import TOOL_PLACES

        key = place.key[5:].partition("/")[0]
        if key in TOOL_PLACES and TOOL_PLACES[key].page in ("activity", "review"):
            window.lazy_pages.ensure(Workspace.TOOLS)
            window.tools_workspace.restore_place(place.key)
            return
    go_to(workspace)
    if workspace == Workspace.LIBRARY:
        window.library_page.restore_navigation_place(place.key, dict(place.state))
    elif workspace == Workspace.REVIEW:
        _restore_review(window, place)
    elif workspace == Workspace.TOOLS and window.lazy_pages.is_built(Workspace.TOOLS):
        window.tools_workspace.restore_place(place.key or "list")
    elif workspace == Workspace.ACTIVITY and hasattr(window, "activity_workspace"):
        _restore_activity(window, place.key)
    elif workspace == Workspace.ANALYTICS and window.lazy_pages.is_built(Workspace.ANALYTICS):
        analytics = window.analytics_workspace
        if place.key and analytics.current_tab() != place.key:
            try:
                analytics.show_tab(place.key)
            except ValueError:
                return  # a tab this window does not show
    elif workspace == Workspace.SETTINGS and place.key:
        settings = window.settings_workspace
        if settings.current_group() != place.key:
            settings.open_group(place.key)
    elif workspace == Workspace.DOCUMENTATION and place.key:
        window.documentation_workspace.open_section(place.key)


def _restore_review(window: MainWindow, place: Place) -> None:
    window.review_workspace.pages.setCurrentIndex(0)
    state = place.value("state")
    if isinstance(state, str) and state != getattr(window, "_review_state_filter", "all"):
        window.review_queue_controller.set_review_state_filter(state)
    tabs = window.review_page.review_queue_tabs
    tab = int(place.key) if place.key.isdecimal() else 0
    if 0 <= tab < tabs.count() and tabs.currentIndex() != tab:
        tabs.setCurrentIndex(tab)


def _restore_activity(window: MainWindow, key: str) -> None:
    activity = window.activity_workspace
    if not key.startswith("journal:"):
        if activity.pages.currentIndex() != 0:
            activity.show_feed()
        return
    tab = key.removeprefix("journal:")
    tabs = journal_tabs(window)
    if tabs is not None and tab.isdecimal() and 0 <= int(tab) < tabs.count():
        tabs.setCurrentIndex(int(tab))
    activity.show_journal()


__all__ = ["WORKSPACE_NAMES", "capture_place", "journal_tabs", "read_state", "restore_place"]

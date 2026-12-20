"""Reaching the parts of the window built on first open, from tests (0.8.x, faster start-up).

The window builds Duplicates, Tools and Analytics when they are first opened, Help's full guide
builds its sections when it is first opened, and Settings adds a group's info buttons when the
group is first shown (``ui/lazy_pages.py``, ``ui/documentation_workspace.py``,
``ui/settings_workspace.py``). A test that looks a widget of those up (``findChild``,
``findChildren``, a page's window attribute) before anything opened it builds it first:

* ``open_workspace(window, Workspace.TOOLS)`` opens the page as the rail does (built first);
* ``build_page(window, Workspace.TOOLS)`` builds it without opening it;
* ``build_everything(window)`` builds every lazy page, the whole guide and every info button, for
  tests that walk the whole window (every objectName, every button, the tour's targets).

Without them ``findChild`` returns ``None`` for a widget of a page not built yet, and reading a
lazy page's window attribute (``window.tools_workspace``) raises an ``AttributeError`` that says
the page is built on first open.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QWidget

from beatneat.ui.navigation_map import Workspace


def build_page(window: Any, workspace: Workspace) -> QWidget:
    """Build ``workspace``'s page if it is a lazy page not built yet; returns the page."""

    window.lazy_pages.ensure(workspace)
    page = window.workspace_stack.widget(int(workspace))
    assert page is not None, workspace
    return page


def open_workspace(window: Any, workspace: Workspace) -> QWidget:
    """Open ``workspace`` as the rail does (Help's guide through ``show_documentation``)."""

    if workspace is Workspace.DOCUMENTATION:
        window.show_documentation("overview")
    else:
        window.navigation_controller.go_to_workspace(workspace)
    page = window.workspace_stack.widget(int(workspace))
    assert page is not None, workspace
    return page


def build_everything(window: Any) -> None:
    """Build every lazy page, every section of Help's guide and every Settings info button."""

    window.lazy_pages.build_all()
    window.documentation_workspace.build_all()
    window.settings_workspace.install_info_buttons()


__all__ = ["build_everything", "build_page", "open_workspace"]

"""0.8.8: the filter row's choices are read on their own, after the first tab.

Before, the first tab's read also read the choices (every path of the Library), so the first tab
took longer and its "Read in" time counted them. Now the tab is read and shown first; the choices
follow in the background and the menus use them, reading them themselves only when they open
before the choices arrive.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import (
    AnalyticsResult,
    FilterOptions,
    compute_tab,
    filter_options,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.ui.analytics_workspace import AnalyticsWorkspace


@pytest.fixture
def factory(tmp_path: Path) -> Any:
    engine = create_database(tmp_path / "inventory.sqlite3")
    varied_library(engine, tmp_path, tracks=120)
    return create_session_factory(engine)


def test_the_choices_follow_the_first_tab_in_the_background(qtbot: Any, factory: Any) -> None:
    order: list[str] = []
    threads: list[threading.Thread] = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        order.append(f"tab:{tab}")
        return compute_tab(factory, tab, filters)

    def options() -> FilterOptions:
        order.append("options")
        threads.append(threading.current_thread())
        return filter_options(factory)

    workspace = AnalyticsWorkspace(read, options, background=lambda: True)
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.workspace_shown()
    qtbot.waitUntil(lambda: not workspace.reading and order[-1:] == ["options"], timeout=10_000)
    assert order == ["tab:overview", "options"]
    assert threads[0] is not threading.main_thread()
    # The menus use the choices read in the background.
    workspace._fill_choices()
    workspace._fill_years()
    assert order == ["tab:overview", "options"]
    # A completed write makes them stale: the tab is read again, then the choices.
    workspace.mark_stale()
    qtbot.waitUntil(lambda: not workspace.reading and order.count("options") == 2, timeout=10_000)
    assert order == ["tab:overview", "options", "tab:overview", "options"]
    workspace.shutdown()


def test_a_menu_opened_first_reads_the_choices_itself(qtbot: Any, factory: Any) -> None:
    reads: list[str] = []

    def options() -> FilterOptions:
        reads.append("options")
        return filter_options(factory)

    workspace = AnalyticsWorkspace(
        lambda tab, filters: compute_tab(factory, tab, filters), options, background=lambda: False
    )
    qtbot.addWidget(workspace)
    # Even before a tab is shown the menus use a single worker.
    workspace._fill_choices()
    workspace._fill_years()
    qtbot.waitUntil(lambda: not workspace.reading)
    assert reads == ["options"]
    workspace.shutdown()


def test_a_failed_choices_read_shows_no_error(qtbot: Any, factory: Any) -> None:
    def options() -> FilterOptions:
        raise RuntimeError("database is locked")

    workspace = AnalyticsWorkspace(
        lambda tab, filters: compute_tab(factory, tab, filters), options, background=lambda: True
    )
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.workspace_shown()
    qtbot.waitUntil(lambda: not workspace.reading, timeout=10_000)
    qtbot.wait(50)
    qtbot.waitUntil(lambda: not workspace.reading, timeout=10_000)
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert workspace.page("overview").cards["tracks_by_format"].result is not None
    workspace.shutdown()

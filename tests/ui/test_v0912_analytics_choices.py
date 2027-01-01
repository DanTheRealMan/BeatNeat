from datetime import UTC, datetime
from threading import Event, current_thread, main_thread
from typing import Any

from beatneat.application.library_analytics import AnalyticsResult, FilterOptions
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.ui.analytics_workspace import AnalyticsWorkspace


def test_open_menus_lose_old_numbers_while_choices_are_read(qtbot: Any) -> None:
    release = Event()
    started = Event()

    def options(filters: AnalyticsFilters) -> FilterOptions:
        assert current_thread() is not main_thread()
        if filters.genres:
            started.set()
            release.wait(5)
        count = 1 if filters.genres else 3
        return FilterOptions((("Music", count),), (("Jazz", 1),), None)

    page = AnalyticsWorkspace(
        lambda _, filters: AnalyticsResult((), filters, datetime.now(UTC), 1),
        lambda: options(AnalyticsFilters()),
        filtered_options=lambda filters, _: options(filters),
    )
    qtbot.addWidget(page)
    try:
        page.workspace_shown()
        page._fill_choices()
        qtbot.waitUntil(lambda: page._options is not None)
        page._fill_choices()
        folders = page.folders_choice.list
        assert "(3)" in folders.item(0).text()
        page.set_filters(AnalyticsFilters(genres=("Jazz",)))
        page._fill_choices()
        assert folders.item(0).text() == "Music"
        qtbot.waitUntil(started.is_set)
        release.set()
        qtbot.waitUntil(lambda: "(1)" in folders.item(0).text())
    finally:
        release.set()
        page.shutdown()

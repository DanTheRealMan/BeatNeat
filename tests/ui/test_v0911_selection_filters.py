"""0.9.11: a number in the window opens exactly the songs it counted, whatever is chosen already.

Every entry of the Library's header, of its filters and every Analytics mark that opens a State is
walked, each after every trap (a search, another filter, an Analytics bar, another page's songs,
the Albums view, the same choice made before). A new entry is in the test without a line here.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from tests.ui.test_v0858_review_workbench import _library, _select_rows, _window
from tests.ui.test_v0864_genre_sequencing_ui import _idle, _ready, _section
from tests.unit.application.analytics_qc_support import _insert, _row
from tests.unit.application.genre_history_support import TRACKS, Track, build_library
from tests.unit.application.library_statistics_support import add_root

from beatneat.application import library_analytics
from beatneat.application.library_analytics import (
    AnalyticsResult,
    FilterOptions,
    library_drill,
    pipeline_drill,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import AnalyticsFilters, slice_from_drill
from beatneat.domain.library import InventoryFilter
from beatneat.ui.analytics_workspace import AnalyticsWorkspace
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import VIEW_ORDER
from beatneat.ui.library_workspace import PIPELINE_COUNTS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

# (fingerprint, identification) of the songs in the Library; every second one is a FLAC.
_STATES: Final = (
    ("ready", "identified"),
    ("ready", "identified"),
    ("ready", "not_started"),
    ("ready", "unresolved"),
    ("ready", "failed"),
    ("not_started", "not_started"),
    ("not_started", "not_started"),
    ("queued", "not_started"),
    ("failed", "not_started"),
)
# What each count stands for, said once more in Python.
_MEANS: Final[dict[str, Callable[[str, str], bool]]] = {
    "all": lambda _print, _found: True,
    "scanned": lambda _print, _found: True,
    "fingerprinted": lambda print_, _found: print_ == "ready",
    "identified": lambda _print, found: found == "identified",
    "ready_to_identify": lambda print_, found: (print_, found) == ("ready", "not_started"),
    "unresolved": lambda _print, found: found == "unresolved",
    "failures": lambda print_, found: "failed" in (print_, found),
}


def _songs(key: str) -> int:
    return sum(_MEANS[key](*state) for state in _STATES)


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    add_root(engine, tmp_path / "Music")
    rows = [
        _row(
            tmp_path
            / "Music"
            / f"Artist {number}"
            / f"{number:02d}.{'flac' if number % 2 else 'mp3'}",
            number,
            title=f"Song {number}",
            artist=f"Artist {number}",
            album=f"Album {number}",
            fingerprint_state=print_,
            identification_state=found,
        )
        for number, (print_, found) in enumerate(_STATES)
    ]
    # Never counted: a song outside the folders and one that is gone, in every state.
    rows += [
        _row(
            tmp_path / folder / f"{number:02d}.mp3",
            100 + number,
            fingerprint_state=print_,
            identification_state=found,
            status=status,
        )
        for folder, status in (("Elsewhere", "ok"), ("Music/Gone", "unavailable"))
        for number, (print_, found) in enumerate(_STATES)
    ]
    _insert(engine, rows)
    opened = MainWindow(create_session_factory(engine), user_settings=UserSettings())
    qtbot.addWidget(opened)
    opened.resize(1440, 900)
    opened.navigation.setCurrentRow(Workspace.LIBRARY)
    yield opened
    opened.close()


def _choose(window: MainWindow, combo: str, value: str) -> None:
    control = getattr(window.library_workspace, combo)
    index = control.findData(value)
    assert index >= 0, value
    control.setCurrentIndex(index)


def _paths_of_another_page(window: MainWindow) -> None:
    first = window.inventory_model.record_at(0)
    window.assistant_hooks.show_assistant_tracks_in_library((str(first.path),), "")
    assert window.inventory_model.total_rows == 1


# What a person may have chosen before the click.
TRAPS: Final[dict[str, Callable[[MainWindow], object]]] = {
    "nothing": lambda window: None,
    "a search": lambda window: window.library_page.inventory_search_box.setText("Song 1"),
    "a format": lambda window: _choose(window, "inventory_format_filter", "flac"),
    "a quality": lambda window: _choose(window, "inventory_quality_filter", "lossless"),
    "a need": lambda window: _choose(window, "inventory_needs_filter", "no_cover"),
    "a year": lambda window: window.library_workspace.inventory_year_filter.setText("1901"),
    "a genre": lambda window: window.library_workspace.inventory_genre_filter.setText("Polka"),
    "a view": lambda window: window.library_workspace.track_view_buttons["lossless"].click(),
    "an Analytics bar": lambda window: window.library_page.open_analytics_drill(
        library_drill("format", "flac", "FLAC")
    ),
    "another page's songs": _paths_of_another_page,
    "the Albums view": lambda window: window.library_workspace.show_library_view("albums"),
    "a State and a search": lambda window: (
        _choose(window, "inventory_pipeline_filter", "identified"),
        window.library_page.inventory_search_box.setText("Song 0"),
    ),
}


def _exactly(window: MainWindow, expected: int, where: tuple[str, str]) -> None:
    assert window.current_workspace() == Workspace.LIBRARY, where
    assert window.library_workspace.library_view == "tracks", where
    assert window.inventory_model.total_rows == expected, where


@pytest.mark.parametrize("trap", TRAPS)
def test_each_header_count_opens_the_songs_it_counted(window: MainWindow, trap: str) -> None:
    line = window.library_page.library_pipeline_counts
    for key, _caption, _tooltip in PIPELINE_COUNTS:
        if key == "to_review":
            continue  # Review's: below
        for _again in range(2):
            TRAPS[trap](window)
            said = line.counts[key]
            line.buttons[key].click()
            assert said == _songs(key), key
            _exactly(window, said, (trap, key))


@pytest.mark.parametrize("trap", TRAPS)
def test_each_view_lists_the_songs_its_button_counted(window: MainWindow, trap: str) -> None:
    buttons = window.library_workspace.track_view_buttons
    for view, button in buttons.items():
        window.library_page.clear_inventory_filters()
        TRAPS[trap](window)
        said = button.accessibleName()
        button.click()
        shown = window.inventory_model.total_rows
        assert said.endswith((f", {shown} tracks", f", {shown} track")), (trap, view, said)


def test_songs_of_another_page_replace_an_analytics_bar_and_the_albums(
    window: MainWindow,
) -> None:
    window.library_page.open_analytics_drill(library_drill("format", "flac", "FLAC"))
    window.library_workspace.show_library_view("albums")
    first = window.inventory_model.record_at(0)
    window.assistant_hooks.show_assistant_tracks_in_library((str(first.path),), "")
    _exactly(window, 1, ("an Analytics bar", "another page"))
    # The next filter starts from every song, not from the forgotten bar.
    window.library_page.inventory_search_box.setText("Song")
    _exactly(window, len(_STATES), ("another page", "a search"))


@pytest.mark.parametrize("trap", TRAPS)
def test_each_mark_that_opens_a_state_opens_that_state(window: MainWindow, trap: str) -> None:
    source = inspect.getsource(library_analytics)
    keys = set(re.findall(r'pipeline_drill\(\s*"([a-z_]+)"', source))
    assert {"failures", "unresolved"} <= keys
    for key in sorted(keys):
        for _again in range(2):
            TRAPS[trap](window)
            window.library_page.open_analytics_drill(pipeline_drill(key, key))
            _exactly(window, _songs(key), (trap, key))


@pytest.mark.parametrize("trap", TRAPS)
def test_a_link_to_one_song_shows_it(window: MainWindow, trap: str) -> None:
    wanted = window.inventory_model.record_at(window.inventory_model.rowCount() - 1).path
    TRAPS[trap](window)
    window.reviewer_decisions_controller.show_path_in_library(str(wanted))
    _exactly(window, 1, (trap, "one song"))
    assert window.inventory_model.record_at(0).path == wanted
    assert window.library_page.inventory_table.selectionModel().hasSelection()


def test_a_link_to_the_albums_lists_the_albums_it_counted(qtbot: Any, window: MainWindow) -> None:
    controller = window.albums_controller
    window.open_albums("no_cover")
    qtbot.waitUntil(
        lambda: controller.selection is not None and not controller.reading, timeout=20_000
    )
    said = controller.selection.counts()
    assert said["all"] > 1 and said["no_cover"] > 1
    for album_filter in ("no_cover", "needs_attention", "all"):
        for before in (
            lambda: controller.set_text("no such album"),
            lambda: controller.set_one_track("hide"),
            lambda: controller.set_filter("some_missing"),
        ):
            before()
            window.library_workspace.show_library_view("tracks")
            window.open_albums(album_filter)
            shown = window.albums_view.model.rowCount()
            assert shown == said[album_filter], album_filter


@pytest.mark.parametrize("trap", TRAPS)
def test_identify_more_in_review_opens_the_songs_its_number_counted(
    window: MainWindow, trap: str
) -> None:
    TRAPS[trap](window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_workspace.identify_requested.emit()
    _exactly(window, _songs("ready_to_identify"), (trap, "identify"))


def test_to_review_opens_the_proposals_it_counted(qtbot: Any, tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0911-to-review")
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    line = window.library_page.library_pipeline_counts
    queue = window.review_queue_controller
    assert line.counts["to_review"] == 1
    for before in (
        lambda: None,
        lambda: queue.set_review_state_filter("approved"),
        lambda: queue.set_review_state_filter("kept"),
        lambda: window.review_page.review_search_box.setText("no such song"),
    ):
        before()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        line.buttons["to_review"].click()
        assert window.current_workspace() == Workspace.REVIEW
        assert window._review_state_filter == "decide"
        assert window.review_page.review_model.rowCount() == 1
        assert queue.review_rail_counts()["state:decide"] == 1
    _select_rows(window, [0])
    queue.skip_selected_proposals()
    assert queue.review_rail_counts()["state:skipped"] == 1
    assert line.counts["to_review"] == queue.review_rail_counts()["state:decide"] == 0
    queue.show_whole_state("skipped")
    assert window.review_page.review_model.rowCount() == 1
    assert queue._take_skip_back(())
    assert line.counts["to_review"] == queue.review_rail_counts()["state:decide"] == 1
    window.close()


def test_every_state_and_filter_of_review_lists_what_it_said(qtbot: Any, tmp_path: Path) -> None:
    """The state segment and the side list, alone, within each other, within a search and within
    the songs that Research handed over."""

    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    queue, page = window.review_queue_controller, window.review_workspace
    rows = window.review_page.review_model.rowCount
    segment, entries = page.state_segment, page.filters_rail.entries
    states = ("decide", "approved", "applied", "skipped")
    for _song in range(2):
        _select_rows(window, [0])
        window.review_page.approve_button.click()

    def walk(where: str) -> int:
        walked = 0
        for state in states:
            said = queue.review_rail_counts()[f"state:{state}"]
            if not segment.buttons[state].isChecked():
                segment.buttons[state].click()
            assert rows() == said, (where, state)
            for key, entry in entries.items():
                said = queue.review_rail_counts().get(key)
                if said is None or not entry.isEnabled():
                    continue
                entry.click()
                if entry.isChecked():
                    assert rows() == said, (where, state, key)
                    walked += said
                    entry.click()
        return walked

    queue.clear_review_filters()
    assert walk("the whole queue") > 5
    window.review_page.review_search_box.setText("a")
    walk("a search")
    queue.show_research(tuple(paths[1:4]))
    walk("the songs of Research")
    assert queue._research == tuple(paths[1:4])
    window.close()


def test_the_approvals_beside_apply_are_all_shown(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    for _song in range(2):
        _select_rows(window, [0])
        window.review_page.approve_button.click()
    window.review_page.review_search_box.setText("no such song")
    assert window.review_page.review_model.rowCount() == 0
    window.review_workspace.apply_bar.show_button.click()
    shown = window.review_page.review_model.rowCount()
    assert shown == window.review_queue_controller.apply_count == 2
    window.close()


def test_every_mark_of_the_genre_charts_opens_the_songs_it_said(qtbot: Any, tmp_path: Path) -> None:
    """Each cell, line, name, print and key: its own number, the button's and the Library's."""

    odd = tuple(
        Track(f"Artist {n % 4}", None, f"Odd {n % 3}", f"Odd {n}", year, genres, bpm=bpm, key=key)
        for n, (year, genres, bpm, key) in enumerate(
            (
                (1999, ("House", "Rock"), 119.5, "Am"),
                (2000, ("house",), 119.4, "Am"),
                (2000, ("HOUSE", "House"), 120.0, "C"),
                (None, ("Rock",), 60.0, "F#m"),
                (1999, (), None, "C"),
                (None, (), 174.0, None),
                (1950, ("Électro",), 119.5, "Em"),
            )
        )
    )
    factory, _ids = build_library(tmp_path, TRACKS + odd)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    walked: dict[str, int] = {}
    # The tree, network, flow, wheel and bands: tests/ui/test_genre_explorer_selection.py.
    for view in (view for view in VIEW_ORDER if view in section._specs):
        section.show_view(view)
        _idle(qtbot, section)
        chart = section.chart(view)
        targets = getattr(chart, "targets", list)()
        for pick in {t.pick.key: t.pick for t in targets if t.pick is not None}.values():
            section.selection.select_only(pick)
            _ready(qtbot, section)
            opened.clear()
            section.show_button.click()
            (drill,) = opened
            chosen = InventoryFilter(analytics=slice_from_drill(drill, AnalyticsFilters()))
            with factory() as session:
                listed = InventoryRepository(session).count(inventory_filter=chosen)
            said = section.selection_plan().tracks
            assert (pick.tracks, said) == (listed, listed), (view, pick.key)
            walked[view] = walked.get(view, 0) + 1
    section.shutdown()
    assert {"stream", "decades", "families", "every", "names", "keywheel"} <= set(walked), walked


def test_a_bar_clicked_while_its_page_reads_again_opens_what_it_shows(qtbot: Any) -> None:
    """The figures on screen stay until the new ones are read; so must their filters."""

    fail = False

    def read(_tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        if fail:
            raise OSError("The library is busy.")
        return AnalyticsResult((), filters, datetime.now(UTC), 1)

    page = AnalyticsWorkspace(read, lambda: FilterOptions((), (), None), background=lambda: False)
    qtbot.addWidget(page)
    opened: list[AnalyticsFilters] = []
    page.drill_requested.connect(lambda _drill, filters: opened.append(filters))
    page.show_tab("overview")
    drill = library_drill("format", "mp3", "MP3")
    first = AnalyticsFilters(year_from=1990)
    page.set_filters(first)
    page._drill(drill, "Formats")
    # The next read does not arrive: the figures shown are still those of 1990 and later.
    fail = True
    page.set_filters(AnalyticsFilters(year_from=2020))
    page._drill(drill, "Formats")
    fail = False
    page.set_filters(AnalyticsFilters(year_from=2021))
    page._drill(drill, "Formats")
    assert opened == [first, first, AnalyticsFilters(year_from=2021)]
    page.shutdown()

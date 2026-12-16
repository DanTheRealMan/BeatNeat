"""0.8.64 (review T1011b): a new Plex plays read while a list or a figure is on screen.

* The Library's Played list keeps the read it was counted from until it is read again, so its
  pages never mix two reads.
* Review T1011c: a further page whose offsets another writer moved (a rename, an added row)
  reads the list again, so no row is skipped or shown twice. Review T1011d: the Library's change
  generations say so (an unchanged row before the page proves nothing), and only the shown last
  page and the next one are read again.
* Show tracks opens the tracks the selected bars were drawn with, as opening a bar does.
* A visible figure notices a new read even when two reads share a second.

Fake Plex server and synthetic names only; offscreen Qt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _read
from tests.unit.db.test_library_plex_facet import _library, _publish

from beatneat.application import plex_plays
from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_plays import PlexPlaysItem, PlexPlaysStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import AnalyticsFilters, slice_from_drill
from beatneat.domain.library import InventoryFilter, LibraryBrowse, LibraryPlexSource


def _played(cache: Path) -> InventoryFilter:
    return InventoryFilter(
        browse=LibraryBrowse(plex="played", plex_source=LibraryPlexSource(cache, "known"))
    )


def _items(paths: list[Path]) -> list[PlexPlaysItem]:
    return [PlexPlaysItem(str(key), 0, normalize_path(path), 1) for key, path in enumerate(paths)]


# ---- one read per loaded list --------------------------------------------------------------------
def test_a_new_read_does_not_mix_the_pages_of_a_loaded_list(tmp_path: Path, qapp: Any) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (first, second, third) = _library(tmp_path, ("a.mp3", "b.mp3", "c.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, _items([second, third]), [])
    model = InventoryTableModel(factory, page_size=1, inventory_filter=_played(cache))
    assert model.total_rows == 2 and model.record_at(0).path == second
    _publish(cache, _items([first, second]), [])
    model.fetchMore()
    shown = [model.record_at(index).path for index in range(model.rowCount())]
    assert shown == [second, third] and model.total_rows == 2
    assert not model.canFetchMore()
    # Read again (a filter, a sort or a refresh): the new read, count and pages together.
    model.reload()
    model.load_all()
    shown = [model.record_at(index).path for index in range(model.rowCount())]
    assert shown == [first, second] and model.total_rows == 2
    # The model's own filter stays the one it was given (export and counts compare it).
    assert model.inventory_filter == _played(cache)


def test_a_list_read_on_a_worker_keeps_its_read_too(tmp_path: Path, qtbot: Any) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (first, second, third) = _library(tmp_path, ("a.mp3", "b.mp3", "c.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, _items([second, third]), [])
    model = InventoryTableModel(factory, page_size=1, first_read_batched=True)
    model.set_background_reads(lambda: True)
    with qtbot.waitSignal(model.rows_reloaded, timeout=10_000), model.batched_reloads():
        model.set_filter(_played(cache))
    assert model.total_rows == 2 and model.record_at(0).path == second
    _publish(cache, _items([first, second]), [])
    with qtbot.waitSignal(model.loading_changed, timeout=10_000):
        model.fetchMore()
    qtbot.waitUntil(lambda: not model.fetching, timeout=10_000)
    shown = [model.record_at(index).path for index in range(model.rowCount())]
    assert shown == [second, third]


# ---- offsets another writer moved between pages --------------------------------------------------
def _rename(factory: Any, old: Path, new: Path) -> None:
    """Another Library writer renames a file while the list is open."""

    with factory.begin() as session:
        row = InventoryRepository(session).get_by_path(old)
        assert row is not None
        stored = session.get(InventoryRecordModel, row.id)
        assert stored is not None
        stored.path = str(new)
        stored.filename = new.name
        stored.normalized_path = normalize_path(new)


def _shown(model: Any) -> list[Path]:
    return [model.record_at(index).path for index in range(model.rowCount())]


def test_a_rename_before_the_next_page_does_not_skip_a_played_track(
    tmp_path: Path, qapp: Any
) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (first, second) = _library(tmp_path, ("a.mp3", "b.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, _items([first, second]), [])
    model = InventoryTableModel(factory, page_size=1, inventory_filter=_played(cache))
    assert _shown(model) == [first] and model.total_rows == 2
    # The shown row's new name is not one Plex played: the next page's offset moved by one.
    _rename(factory, first, first.with_name("z.mp3"))
    reloads = model.shown_reloads
    model.fetchMore()
    assert _shown(model) == [second] and model.total_rows == 1
    assert model.shown_reloads == reloads + 1  # shown as a reload (track details read again)


def test_a_row_moved_before_the_next_page_is_not_shown_twice(tmp_path: Path, qapp: Any) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (second, third, fourth) = _library(tmp_path, ("b.mp3", "c.mp3", "d.mp3"))
    model = InventoryTableModel(factory, page_size=1)
    assert _shown(model) == [second]
    first = fourth.with_name("a.mp3")
    _rename(factory, fourth, first)
    model.fetchMore()
    assert _shown(model) == [first, second] and model.total_rows == 3
    model.fetchMore()
    assert _shown(model) == [first, second, third] and not model.canFetchMore()


def test_a_rename_before_a_page_read_on_a_worker_reads_the_list_again(
    tmp_path: Path, qtbot: Any
) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (first, second) = _library(tmp_path, ("a.mp3", "b.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, _items([first, second]), [])
    model = InventoryTableModel(factory, page_size=1, first_read_batched=True)
    model.set_background_reads(lambda: True)
    with qtbot.waitSignal(model.rows_reloaded, timeout=10_000), model.batched_reloads():
        model.set_filter(_played(cache))
    assert _shown(model) == [first]
    _rename(factory, first, first.with_name("z.mp3"))
    with qtbot.waitSignal(model.rows_reloaded, timeout=10_000):
        model.fetchMore()
    qtbot.waitUntil(lambda: not model.fetching, timeout=10_000)
    assert _shown(model) == [second] and model.total_rows == 1


@pytest.mark.parametrize("background", [False, True])
def test_a_change_before_an_unchanged_row_is_still_seen(
    tmp_path: Path, qtbot: Any, background: bool
) -> None:
    # 0.8.64 (review T1011d): the row before the next page is still b, but a was renamed to z
    # and d to 0, so the offsets moved; the change generations tell.
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, (first, anchor, third, fourth) = _library(
        tmp_path, ("a.mp3", "b.mp3", "c.mp3", "d.mp3")
    )
    model = InventoryTableModel(factory, page_size=2)
    assert _shown(model) == [first, anchor]
    model.set_background_reads(lambda: background)
    renamed_first, renamed_fourth = first.with_name("z.mp3"), fourth.with_name("0.mp3")
    _rename(factory, first, renamed_first)
    _rename(factory, fourth, renamed_fourth)
    for _attempt in range(10):
        model.fetchMore()
    if background:
        qtbot.waitUntil(lambda: not model.fetching and model.rowCount() == 4, timeout=10_000)
    assert _shown(model) == [renamed_fourth, anchor, third, renamed_first]
    assert not model.canFetchMore()


def test_a_change_far_down_the_list_reads_only_the_last_page_again(
    tmp_path: Path, qapp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 0.8.64 (review T1011d): reading every row above again took 5 s at row 60,000; the rows
    # above are checked against the ids above the read instead (review T1011e), and no row
    # shows twice.
    from beatneat.ui.inventory_table_model import InventoryTableModel

    names = tuple(f"{index:02d}.mp3" for index in range(10))
    factory, paths = _library(tmp_path, names)
    model = InventoryTableModel(factory, page_size=2)
    model.fetchMore()
    model.fetchMore()
    assert _shown(model) == paths[:6]
    reads: list[tuple[int, int]] = []
    page = InventoryRepository.list_page

    def counted(self: InventoryRepository, **keywords: Any) -> Any:
        reads.append((keywords["offset"], keywords["limit"]))
        return page(self, **keywords)

    monkeypatch.setattr(InventoryRepository, "list_page", counted)
    # Row 01 moves to the end: every row after it moves up one, row 04 above the shown last
    # page (05) too.
    moved = paths[1].with_name("99.mp3")
    _rename(factory, paths[1], moved)
    reloads = model.shown_reloads
    model.fetchMore()
    # From one page above the shown last page through the next one, not the rows above.
    assert reads == [(2, 6)]
    assert model.shown_reloads == reloads + 1
    # Row 04 stays shown; row 01 leaves its old place (review T1011e: every row shown is in its
    # place now) and shows where a later page finds it.
    assert _shown(model) == [paths[0], *paths[2:9]]
    model.load_all()
    assert _shown(model) == [paths[0], *paths[2:], moved] and not model.canFetchMore()


def test_an_unchanged_list_appends_its_next_page(tmp_path: Path, qapp: Any) -> None:
    from beatneat.ui.inventory_table_model import InventoryTableModel

    factory, paths = _library(tmp_path, ("a.mp3", "b.mp3", "c.mp3"))
    model = InventoryTableModel(factory, page_size=1)
    reloads = model.shown_reloads
    model.load_all()
    assert _shown(model) == paths and model.shown_reloads == reloads


# ---- Show tracks opens the drawn tracks ----------------------------------------------------------
def test_a_played_bar_and_show_tracks_open_the_same_tracks_after_a_new_read(
    tmp_path: Path, qtbot: Any
) -> None:
    from beatneat.ui.genres_extras import OwnedPlayedView
    from beatneat.ui.genres_time_data import GenreHistorySource
    from beatneat.ui.genres_time_section import GenresTimeSection

    tracks = TRACKS[:2]
    factory, ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack(str(index + 1), [f"{PLEX_ROOT}/{index:03d} {track.title}.mp3"])
            for index, track in enumerate(tracks)
        ],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    cache = tmp_path / "cache"
    store = PlexPlaysStore(cache)
    assert _read(plex, tmp_path, store)["status"] == "read"

    class Source(GenreHistorySource):
        def _plays(self, factory: Any, account: str | None = None) -> Any:
            return (PlexPlays(cache, "config-1", account or ""),)

    section = GenresTimeSection(Source(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    section.resize(1300, 900)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    section.show_view("played")
    section.set_basis("played")
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    pick = next(
        target.pick
        for target in card.content.chart.targets()
        if target.row == 1 and target.pick is not None and target.pick.key[-1] == "rock"
    )
    assert pick.drill is not None and next(iter(pick.drill["played"].values())) == [ids[0]]
    # A new read moves the play to the other track before the figure is read again.
    plex.history = [FakeHistory(2, 1, "2", NOW - DAY)]
    # 0.8.64 (review T1011d): a read only adds plays; Read all plays again drops the old one.
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store, again=True)["dropped_plays"] == 1
    section._picked(pick, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    assert section.selection_plan().tracks == 1
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    section.open_pick(pick)
    section.open_selection()
    assert len(opened) == 2
    listed: list[list[int]] = []
    with factory() as session:
        repository = InventoryRepository(session)
        for drill in opened:
            analytics = slice_from_drill(drill, AnalyticsFilters())
            rows = repository.list_page(
                limit=10, offset=0, inventory_filter=InventoryFilter(analytics=analytics)
            )
            listed.append([row.id for row in rows])
    CUBES.clear()
    assert listed == [[ids[0]], [ids[0]]]


# ---- two reads in one second ---------------------------------------------------------------------
def test_a_visible_figure_notices_two_reads_in_one_second(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.test_v0864_owned_played_plex import FakeControl, _section, _view

    monkeypatch.setattr(plex_plays.time, "time", lambda: float(NOW))
    keeper = plex_plays.PlexPlaysKeeper(tmp_path / "cache")
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=3)])
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"

    class Control(FakeControl):
        def status(self) -> dict[str, Any]:
            return keeper.status("config-1")

    view = _view(_section(qtbot, Control()))
    figure = view.chart.figure
    assert figure is not None
    before = keeper.store.published("config-1")
    plex.tracks[0].plays = 8
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    after = keeper.store.published("config-1")
    assert before is not None and after is not None
    assert before.key != after.key and before.published_at == after.published_at
    assert keeper.status("config-1")["read_key"] == after.key
    view.refresh_status()
    assert view.chart.figure is not None and view.chart.figure is not figure

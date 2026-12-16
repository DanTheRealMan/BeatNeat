"""0.8.64 (review T1011e): the Library's further page after another writer changed the list.

Every row shown exists under the current filter, in its current place; ``total_rows`` is what
can be scrolled to; and a view keeps the one Plex read it was counted from until it is read
again. The bounded read (review T1011d: only from a page above the shown last page, however far
down) checks the shown rows above it against the list's current order in one id-only read: the
rows above stay when they are still exactly the rows above the read, in its order, and the view
is read again from the first page when a row it doesn't show moved or was added above.

Synthetic Library rows and a synthetic plays cache only; offscreen Qt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select
from tests.ui.test_v0864_plex_plays_delta_ui import _items, _played, _rename, _shown
from tests.unit.db.test_library_plex_facet import _library, _publish

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.inventory_table_model import InventoryTableModel


def _names(count: int) -> tuple[str, ...]:
    return tuple(f"t{i:04d}.mp3" for i in range(count))


def _scroll(model: InventoryTableModel, pages: int, qtbot: Any = None) -> None:
    for _ in range(pages):
        if not model.canFetchMore():
            return
        model.fetchMore()
        if qtbot is not None:
            qtbot.waitUntil(lambda: not model.fetching and not model.reloading, timeout=10_000)


def _scroll_to_end(model: InventoryTableModel, qtbot: Any = None) -> None:
    _scroll(model, 1_000, qtbot)
    assert not model.canFetchMore()


def _shown_ids(model: InventoryTableModel) -> list[int]:
    return [model.record_at(index).id for index in range(model.rowCount())]


def _ids(factory: Any) -> list[int]:
    """Every row's id in file-name order (the model's default order)."""

    with factory() as session:
        return [
            int(value)
            for value in session.scalars(
                select(InventoryRecordModel.id).order_by(InventoryRecordModel.filename)
            )
        ]


def _add(factory: Any, path: Path) -> None:
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=1, modified_time_ns=1, status="ok"
        )


def _remove(factory: Any, paths: list[Path]) -> None:
    with factory.begin() as session:
        session.execute(
            delete(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path.in_([normalize_path(p) for p in paths])
            )
        )


@pytest.mark.parametrize("background", [False, True])
def test_after_a_mass_removal_only_rows_that_exist_show(
    tmp_path: Path, qtbot: Any, background: bool
) -> None:
    factory, paths = _library(tmp_path, _names(300))
    model = InventoryTableModel(factory, page_size=50)
    model.set_background_reads(lambda: background)
    _scroll(model, 3, qtbot)
    assert model.rowCount() == 200
    _remove(factory, paths[:190])
    _scroll_to_end(model, qtbot)
    assert _shown_ids(model) == _ids(factory)
    assert model.total_rows == model.rowCount() == 110


def test_a_row_moved_up_from_the_last_page_still_shows(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, _names(40))
    model = InventoryTableModel(factory, page_size=5)
    _scroll(model, 3)
    assert model.rowCount() == 20
    _rename(factory, paths[17], paths[17].with_name("a-first.mp3"))
    _scroll_to_end(model)
    assert _shown_ids(model) == _ids(factory)
    assert model.total_rows == model.rowCount() == 40


def test_a_row_added_above_the_shown_rows_shows(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, _names(30))
    model = InventoryTableModel(factory, page_size=5)
    _scroll(model, 3)
    _add(factory, paths[0].with_name("a-new.mp3"))
    _scroll_to_end(model)
    assert _shown_ids(model) == _ids(factory)
    assert model.total_rows == model.rowCount() == 31


def test_a_row_removed_above_goes_and_the_rest_stay_without_a_reload(
    tmp_path: Path, qapp: Any
) -> None:
    factory, paths = _library(tmp_path, _names(40))
    model = InventoryTableModel(factory, page_size=5)
    _scroll(model, 3)
    reloads = model.shown_reloads
    _remove(factory, [paths[2]])
    model.fetchMore()
    # One bounded read (shown as a reload of the rows read), not a read from the first page.
    assert model.shown_reloads == reloads + 1 and model.rowCount() == 25
    assert _shown_ids(model) == _ids(factory)[:25]
    _scroll_to_end(model)
    assert _shown_ids(model) == _ids(factory) and model.total_rows == 39


@pytest.mark.parametrize("background", [False, True])
def test_the_played_list_keeps_one_plex_read(tmp_path: Path, qtbot: Any, background: bool) -> None:
    factory, paths = _library(tmp_path, _names(30))
    cache = tmp_path / "cache"
    old, new = paths[0:20], paths[5:25]
    _publish(cache, _items(old), [])
    model = InventoryTableModel(factory, page_size=5, inventory_filter=_played(cache))
    model.set_background_reads(lambda: background)
    _scroll(model, 2, qtbot)
    assert model.rowCount() == 15
    _publish(cache, _items(new), [])
    _rename(factory, paths[29], paths[29].with_name("zz-unplayed.mp3"))
    _scroll_to_end(model, qtbot)
    assert _shown(model) == old and model.total_rows == 20
    # The next reload shows the new read.
    model.reload()
    if background:
        qtbot.waitUntil(lambda: not model.reloading, timeout=10_000)
    _scroll_to_end(model, qtbot)
    assert _shown(model) == new and model.total_rows == 20


@pytest.mark.parametrize("background", [False, True])
def test_two_rows_added_at_the_top_do_not_skip_rows(
    tmp_path: Path, qtbot: Any, background: bool
) -> None:
    factory, paths = _library(tmp_path, tuple(f"track-{i:02d}.mp3" for i in range(14)))
    model = InventoryTableModel(factory, page_size=2)
    model.set_background_reads(lambda: background)
    _scroll(model, 3, qtbot)
    assert _shown(model) == paths[:8]
    added = [paths[0].with_name(f"added-{i}.mp3") for i in range(2)]
    for path in added:
        _add(factory, path)
    _scroll_to_end(model, qtbot)
    assert model.total_rows == 16 and _shown(model) == [*added, *paths]


def test_everything_above_the_read_removed_but_one_row(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, tuple(f"track-{i:02d}.mp3" for i in range(14)))
    model = InventoryTableModel(factory, page_size=2)
    _scroll(model, 3)
    assert _shown(model) == paths[:8]
    with factory.begin() as session:
        session.execute(
            delete(InventoryRecordModel).where(InventoryRecordModel.filename != paths[-1].name)
        )
    model.fetchMore()
    assert model.total_rows == 1 and not model.canFetchMore()
    assert _shown(model) == [paths[-1]]


def test_rows_below_show_once_across_several_changes(tmp_path: Path, qapp: Any) -> None:
    # Review T1011d's case: changes below and inside the shown last page between pages.
    factory, paths = _library(tmp_path, _names(80))
    model = InventoryTableModel(factory, page_size=5)
    _scroll(model, 3)
    _rename(factory, paths[16], paths[16].with_name("t0060a.mp3"))  # last page -> far below
    _add(factory, paths[0].with_name("t0017a.mp3"))  # into the last page
    _remove(factory, [paths[21], paths[22]])  # just below
    _scroll(model, 1)
    _rename(factory, paths[40], paths[40].with_name("t0018b.mp3"))  # far below -> near
    _add(factory, paths[0].with_name("t0050a.mp3"))
    _remove(factory, [paths[30]])
    _scroll(model, 1)
    _add(factory, paths[0].with_name("t0070a.mp3"))
    _scroll_to_end(model)
    assert _shown_ids(model) == _ids(factory)
    assert model.total_rows == model.rowCount()

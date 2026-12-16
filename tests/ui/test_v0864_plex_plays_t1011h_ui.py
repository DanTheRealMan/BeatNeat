"""0.8.64 (review T1011h): Export lists the Plex read the Library list shows.

The Library list pins its Plex filter to the read it counted; Export now passes that pinned
filter (``InventoryTableModel.shown_filter``), so the exported tracks are the ones the count on
screen says, even when a newer Plex read was published since. A filter not read yet exports as
it is (pinned when the export starts).

Synthetic Library rows and a synthetic plays cache; offscreen Qt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.db.test_library_plex_facet import _key, _library, _publish

from beatneat.application.library_export import LibraryExportService
from beatneat.db.plex_plays import PlexPlaysItem
from beatneat.domain.library import InventoryFilter, LibraryBrowse, LibraryPlexSource
from beatneat.ui.inventory_table_model import InventoryTableModel


def _played(cache: Path) -> InventoryFilter:
    browse = LibraryBrowse(plex="played", plex_source=LibraryPlexSource(cache, "known"))
    return InventoryFilter(browse=browse)


def _export(factory: Any, target: Path, inventory_filter: InventoryFilter) -> int:
    result = LibraryExportService(factory).export(
        target=target, export_format="m3u8", inventory_filter=inventory_filter
    )
    return result.record_count


def test_export_lists_the_plex_read_the_list_shows(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, ("one.mp3", "two.mp3", "three.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, [PlexPlaysItem("1", 0, _key(paths[0]), 3)], [])
    model = InventoryTableModel(factory, page_size=10)
    model.set_background_reads(lambda: False)
    model.set_filter(_played(cache))
    assert model.total_rows == 1
    shown = model.shown_filter
    source = shown.browse.plex_source
    assert source is not None and source.read is not None and source.paths is not None
    # A newer read, with two tracks played, is published after the list was read.
    _publish(
        cache,
        [PlexPlaysItem("1", 0, _key(paths[0]), 3), PlexPlaysItem("2", 0, _key(paths[1]), 2)],
        [],
    )
    assert _export(factory, tmp_path / "shown.m3u8", model.shown_filter) == model.total_rows == 1
    # The filter as chosen would list the newer read (what Export did before).
    assert _export(factory, tmp_path / "newer.m3u8", model.inventory_filter) == 2
    # Read again, the list and Export show the newer read.
    model.reload()
    assert model.total_rows == 2
    assert _export(factory, tmp_path / "again.m3u8", model.shown_filter) == 2


def test_a_filter_without_plex_or_not_read_yet_exports_as_it_is(tmp_path: Path, qapp: Any) -> None:
    factory, paths = _library(tmp_path, ("one.mp3", "two.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, [PlexPlaysItem("1", 0, _key(paths[0]), 3)], [])
    model = InventoryTableModel(factory, page_size=10)
    model.set_background_reads(lambda: False)
    assert model.shown_filter == model.inventory_filter == InventoryFilter()
    model.set_filter(_played(cache))
    pinned = model.shown_filter
    # Another filter chosen while the pinned one is still the last read: never the old pin.
    model._inventory_filter = InventoryFilter(text="two")
    assert model.shown_filter == InventoryFilter(text="two")
    assert model.shown_filter != pinned

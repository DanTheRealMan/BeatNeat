"""The Library's Plex filter and a track's Plex details come from the whole-library Plex read.

0.8.64: they read the Plex plays cache (``db/plex_plays``, read daily) by path, not the
Duplicates snapshot (which only a duplicate comparison fills, and which needed the file's exact
size and time): a file keeps its Plex match, rating and plays when its tags are rewritten.
Synthetic names only; no Plex.
"""

from dataclasses import replace
from pathlib import Path

from tests.unit.application.plex_plays_support import name_token_account

from beatneat.application.plex_plays import library_key_of
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import PlexHistoryEntry, PlexPlaysItem, PlexPlaysStore
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.library import InventoryFilter, LibraryBrowse, LibraryPlexSource
from beatneat.ui.library_track_evidence import TrackEvidenceRequest, read_track_evidence


def _library(tmp_path: Path, names: tuple[str, ...]) -> tuple[SessionFactory, list[Path]]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = [tmp_path / "Music" / name for name in names]
    with factory() as session:
        inventory = InventoryRepository(session)
        for number, path in enumerate(paths):
            inventory.upsert_discovered_file(
                path=path, size_bytes=100 + number, modified_time_ns=10, status="ok"
            )
        session.commit()
    return factory, paths


def _publish(cache: Path, items: list[PlexPlaysItem], plays: list[PlexHistoryEntry]) -> None:
    store = PlexPlaysStore(cache)
    read = store.open_read("known", "server", "7")
    store.stage_items(read, items)
    store.stage_history(read, plays)
    store.publish(read, tracks=len(items), outside=0, accounts={1: "A", 2: "B"}, history_read=True)


def _key(path: Path) -> str:
    return library_key_of(normalize_path(path))


def _count(factory: SessionFactory, browse: LibraryBrowse) -> int:
    with factory() as session:
        return InventoryRepository(session).count(inventory_filter=InventoryFilter(browse=browse))


def _record(factory: SessionFactory, path: Path) -> InventoryRecord:
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def test_the_plex_filter_uses_the_published_read_by_path(tmp_path: Path) -> None:
    factory, (played, rated, listed, _absent) = _library(
        tmp_path, ("played.mp3", "rated.mp3", "listed.mp3", "absent.mp3")
    )
    cache = tmp_path / "cache"
    source = LibraryPlexSource(cache, "known")
    played_browse = LibraryBrowse(plex="played", plex_source=source)
    # No read yet: nothing matches.
    assert _count(factory, played_browse) == 0

    _publish(
        cache,
        [
            PlexPlaysItem("1", 0, _key(played), 3),
            PlexPlaysItem("2", 0, _key(rated), 0, None, 8.0),
            PlexPlaysItem("3", 0, _key(listed), 0),
        ],
        # Someone else in the Plex Home played the rated track once.
        [PlexHistoryEntry("h1", 2, "2", 1_700_000_000)],
    )
    assert _count(factory, played_browse) == 2
    assert _count(factory, replace(played_browse, plex="rated")) == 1
    assert _count(factory, replace(played_browse, plex="matched")) == 3
    with factory() as session:
        total, page = InventoryRepository(session).count_and_page(
            inventory_filter=InventoryFilter(browse=played_browse), limit=5
        )
    assert total == 2 and sorted(row.path for row in page) == sorted([played, rated])
    other_settings = replace(played_browse, plex_source=LibraryPlexSource(cache, "changed"))
    assert _count(factory, other_settings) == 0

    # Rewriting a file's tags changes its size and time: it keeps its Plex facts.
    with factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=played, size_bytes=999, modified_time_ns=11, status="ok"
        )
        session.commit()
    assert _count(factory, played_browse) == 2


def test_a_track_shows_its_plex_match_rating_and_everyones_plays(tmp_path: Path) -> None:
    factory, (rated, gone, unknown) = _library(tmp_path, ("rated.mp3", "gone.mp3", "unknown.mp3"))
    cache = tmp_path / "cache"
    source = LibraryPlexSource(cache, "known")
    before = read_track_evidence(
        factory, TrackEvidenceRequest(_record(factory, rated), 0, 30, source)
    )
    assert [label for label, _value, _tip in before.plex] == ["Plex"]

    store = PlexPlaysStore(cache)
    read = store.open_read("known", "server", "7")
    store.stage_items(
        read,
        [PlexPlaysItem("1", 0, _key(rated), 3, None, 8.0), PlexPlaysItem("9", 0, _key(gone), 0)],
    )
    store.stage_history(
        read,
        [
            PlexHistoryEntry("h1", 2, "1", 1_700_000_000),
            PlexHistoryEntry("h2", 2, "9", 1_700_000_100),
        ],
    )
    store.publish(read, tracks=2, outside=0, accounts={1: "A", 2: "B"}, history_read=True)
    # Plex drops the second file's item; its stored play stays with the file.
    later = store.open_read("known", "server", "7")
    store.stage_items(later, [PlexPlaysItem("1", 0, _key(rated), 3, None, 8.0)])
    store.publish(later, tracks=1, outside=0, accounts={1: "A", 2: "B"}, history_read=True)
    # The token's account is A (one track is too few for the plays to say).
    name_token_account(cache, 1)

    shown = read_track_evidence(
        factory, TrackEvidenceRequest(_record(factory, rated), 0, 30, source)
    )
    fields = {label: (value, tip) for label, value, tip in shown.plex}
    assert fields["Plex match"][0] == "In Plex"
    assert fields["Plex rating"][0] == "8/10"
    assert fields["Plex plays"][0] == "4"
    assert "yours 3, others 1" in fields["Plex plays"][1]

    dropped = read_track_evidence(
        factory, TrackEvidenceRequest(_record(factory, gone), 0, 30, source)
    )
    fields = {label: (value, tip) for label, value, tip in dropped.plex}
    assert fields["Plex match"][0] == "Not in Plex yet" and "Plex rating" not in fields
    assert fields["Plex plays"][0] == "1"

    never = read_track_evidence(
        factory, TrackEvidenceRequest(_record(factory, unknown), 0, 30, source)
    )
    assert [(label, value) for label, value, _tip in never.plex] == [
        ("Plex match", "Not in Plex yet")
    ]
    assert (
        read_track_evidence(
            factory, TrackEvidenceRequest(_record(factory, rated), 0, 30, None)
        ).plex
        == ()
    )

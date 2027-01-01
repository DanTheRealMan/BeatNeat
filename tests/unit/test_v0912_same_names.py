"""0.9.12: names that differ only in letter case or in how an accent is written are one name.

Genre counts, the tools that take an album, the files of a cover and the genres of an artist all
use the key of ``db/folded_text``. The person's own spelling stays, and so do file paths.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from tests.unit.application.library_statistics_support import Track, add_root, seed_tracks

from beatneat.application import library_statistics
from beatneat.application.library_analytics import (
    compute_metrics,
    filter_options,
    spelling_groups,
    spelling_key,
)
from beatneat.automation import tempo_key_batch
from beatneat.automation.audio_leveling_operations import AudioLevelingOperations, LevelingScope
from beatneat.automation.cover_facts_runs import library_albums
from beatneat.automation.format_conversion_operations import (
    ConversionScope,
    FormatConversionOperations,
)
from beatneat.automation.measure_left_out import songs_left_out
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.folded_text import folded_text
from beatneat.db.inventory_scope import library_filter
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.domain.analytics import AnalyticsFacet, AnalyticsFilters, AnalyticsSlice
from beatneat.domain.library import InventoryFilter

UMLAUT = "Träumerei"
APART = unicodedata.normalize("NFD", UMLAUT)  # "a" and its dots as two characters
SHARP = "Straßenmusik"


def _songs() -> list[Track]:
    """Three spellings each of two genres and one album, in folders that differ alike."""

    names = [
        (UMLAUT, "Straße", "BÄR"),
        (UMLAUT, "Straße", "bär"),
        (APART.upper(), "STRASSE", unicodedata.normalize("NFD", "Bär")),
        (SHARP, "Straße", "Weg"),
        (SHARP, "Straße", "Weg"),
        ("STRASSENMUSIK", "Straße", "Weg"),
        ("Rock", "Straße", "Bar"),
    ]
    return [
        Track(f"{artist}/{number}.flac", artist=artist, album=album, genre=genre)
        for number, (genre, artist, album) in enumerate(names)
    ]


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Engine, SessionFactory, Path]]:
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_tracks(engine, root, _songs())
    yield engine, create_session_factory(engine), root
    engine.dispose()


def _found(factory: SessionFactory, slice_: AnalyticsSlice) -> int:
    with factory() as session:
        base = library_filter(session)
        narrowed = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=slice_,
        )
        return int(
            session.execute(
                select(func.count())
                .select_from(InventoryRecordModel)
                .where(_inventory_filter_expression(narrowed))
            ).scalar_one()
        )


def test_each_genre_is_counted_once_and_keeps_its_own_spelling(library: Any) -> None:
    _engine, factory, _root = library
    figures = compute_metrics(factory, ["tracks_by_genre", "albums_by_genre", "genre_kpis"]).by_id()

    tracks = {row.label: row.values[0] for row in figures["tracks_by_genre"].rows}
    assert tracks == {UMLAUT: 3, SHARP: 3, "Rock": 1}
    albums = {row.label: row.values[0] for row in figures["albums_by_genre"].rows}
    assert albums == {UMLAUT: 1, SHARP: 1, "Rock": 1}
    kpis = {row.key: row for row in figures["genre_kpis"].rows}
    assert kpis["genres"].values == (3.0,)
    assert dict(filter_options(factory).genres) == tracks


@pytest.mark.parametrize("name", [UMLAUT, UMLAUT.upper(), APART, SHARP, "STRASSENMUSIK"])
def test_a_genre_opens_as_many_songs_as_it_counts(library: Any, name: str) -> None:
    _engine, factory, _root = library
    for dimension in ("genre", "album_genre"):
        assert (
            _found(factory, AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet(dimension, name)))
            == 3
        )
    assert _found(factory, AnalyticsSlice(AnalyticsFilters(genres=(name,)))) == 3


def test_every_genre_of_a_song_counts_once(library: Any) -> None:
    engine, factory, root = library
    genres = json.dumps([UMLAUT.upper(), APART, "Jazz"], ensure_ascii=False)
    seed_tracks(engine, root, [Track("many.flac", genre=UMLAUT.upper())])
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE inventory_records SET genres = ? WHERE filename = 'many.flac'", (genres,)
        )
    figures = compute_metrics(factory, ["tracks_by_genre"]).by_id()["tracks_by_genre"]
    assert {row.label: row.values[0] for row in figures.rows} == {
        UMLAUT: 4,
        SHARP: 3,
        "Rock": 1,
        "Jazz": 1,
    }


def test_the_statistics_count_the_same_genres(library: Any) -> None:
    _engine, factory, _root = library
    with factory() as session:
        genres = library_statistics.compute_metrics(session, now=datetime.now(UTC)).metrics[
            "genres"
        ]
    assert genres["distinct"] == 3
    assert {folded_text(name): count for name, count in genres["tracks"].items()} == {
        folded_text(UMLAUT): 3,
        folded_text(SHARP): 3,
        "rock": 1,
    }
    assert set(genres["tracks"]) <= {song.genre for song in _songs()}


@pytest.mark.parametrize("junk", [UMLAUT.lower(), APART.upper(), f"{SHARP}"])
def test_a_junk_genre_is_junk_in_each_spelling(library: Any, junk: str) -> None:
    engine, factory, root = library
    seed_tracks(engine, root, [Track("brackets.flac", genre=f"< {junk.upper()} >")])
    with factory() as session:
        from beatneat.db.settings_repository import UserSettingsRepository

        UserSettingsRepository(session).save(UserSettings(junk_genres=[junk]))
        session.commit()
    figures = compute_metrics(factory, ["tracks_by_genre"]).by_id()["tracks_by_genre"]
    counts = {row.label: row.values[0] for row in figures.rows}
    assert sorted(counts.values()) == [1, 3, 4]
    for facet, found in ((junk, 0), ("", 4)):
        slice_ = AnalyticsSlice(
            AnalyticsFilters(), AnalyticsFacet("genre", facet), junk_genres=(junk,)
        )
        assert _found(factory, slice_) == found


def test_the_key_of_the_genres() -> None:
    assert spelling_key("ROCK É") == spelling_key("rock e\u0301")
    assert spelling_key("Rock") != spelling_key("Röck")
    assert spelling_groups([("Électro", 1), ("électro", 2), ("ÉLECTRO", 1)]) == {
        "électro": {"Électro": 1.0, "électro": 2.0, "ÉLECTRO": 1.0}
    }


@pytest.mark.parametrize("artist", [None, "strasse", "Straße"])
@pytest.mark.parametrize("album", ["bär", "BÄR", "ba\u0308r"])
def test_each_tool_takes_the_whole_album(library: Any, album: str, artist: str | None) -> None:
    engine, factory, root = library
    wanted = {str(root / f"{name}.flac") for name in ("Straße/0", "Straße/1", "STRASSE/2")}
    with factory() as session:
        query = tempo_key_batch._scope_query(
            ConversionScope(album=album, album_artist=artist), (root,), ()
        )
        ids = session.scalars(query).all()
        paths = session.scalars(
            select(InventoryRecordModel.path).where(InventoryRecordModel.id.in_(ids))
        ).all()
    assert set(paths) == wanted

    leveling = object.__new__(AudioLevelingOperations)
    leveling.sessions = factory
    leveling.roots = lambda _settings: (root,)  # type: ignore[method-assign]
    with factory() as session:
        songs = session.scalars(
            leveling._scope(LevelingScope(album=album, album_artist=artist), UserSettings())
        ).all()
    assert {song.path for song in songs} == wanted

    conversion = object.__new__(FormatConversionOperations)
    conversion._sessions = factory
    conversion._roots = lambda _settings: (root,)  # type: ignore[method-assign]
    request: Any = SimpleNamespace(
        scope=ConversionScope(album=album, album_artist=artist), legacy_wav_shn=False
    )
    found = conversion._candidates(request, UserSettings())
    assert {str(item.path) for item in found} == wanted

    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE inventory_records SET status = 'unavailable'")
    with factory() as session:
        left = songs_left_out(session, ConversionScope(album=album, album_artist=artist), (root,))
    assert left.out_of_reach + left.gone == 3


def test_the_saved_covers_know_one_album(library: Any) -> None:
    """The key is the one that Albums groups with, or a cover is looked for in half an album."""

    _engine, factory, _root = library
    albums = library_albums(factory)
    assert sorted(len(album.ids) for album in albums.values()) == [1, 3, 3]


def test_an_artists_songs_are_counted_in_each_spelling(library: Any) -> None:
    _engine, factory, _root = library
    with factory() as session:
        counts = InventoryRepository(session).count_artist_spellings("Straße", "STRASSE", "Weg")
        assert InventoryRepository(session).count_artist_spellings("STRASSE") == {"STRASSE": 1}
    assert counts == {"Straße": 6, "STRASSE": 1, "Weg": 0}
    from beatneat.automation.service import AutomationService

    service: Any = SimpleNamespace(session_factory=factory)
    assert AutomationService._full_auto_credit_splits_library(service, "Straße", "Strasse")


def test_names_of_files_and_folders_stay_apart(library: Any) -> None:
    """Folders follow the rules of the file system: these are two."""

    _engine, factory, root = library
    folders = {
        name: _found(factory, AnalyticsSlice(AnalyticsFilters(folders=(str(root / name),))))
        for name in ("Straße", "STRASSE")
    }
    assert folders == {"Straße": 6, "STRASSE": 1}
    from beatneat.db.repositories import normalize_path

    assert normalize_path(root / "Straße") != normalize_path(root / "STRASSE")

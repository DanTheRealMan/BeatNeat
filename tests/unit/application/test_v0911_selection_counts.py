"""0.9.11: what a chart says before a click, what Library lists after it and what the songs say.

``test_v0861_analytics_filter_qc`` compares a mark with the list it opens. Both read the same
SQL, so they could be wrong together: here a third count comes from the made-up songs themselves,
in Python. Every figure is walked, under no filter, under each filter and under two together, so
a new figure, mark or filter is in the test without a line here.
"""

from __future__ import annotations

import json
import os
import random
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
from sqlalchemy import Engine
from tests.unit.application.analytics_qc_support import _insert, _row
from tests.unit.application.library_statistics_support import (
    add_cover_decision,
    add_root,
    normalized,
)

from beatneat.application.library_analytics import (
    LONGEST_TRACKS,
    METRICS,
    MetricRow,
    MetricSpec,
    compute_metrics,
    filter_options,
    read_home_health,
)
from beatneat.application.library_statistics import LibraryStatisticsService, library_filter
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import (
    AnalyticsFacet,
    AnalyticsFilters,
    AnalyticsSlice,
    slice_from_drill,
)
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.ui.library_workspace import FORMAT_FILTERS, STATE_FILTERS, TRACK_VIEW_LABELS

CLOCK: Final = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
_SONGS: Final = 600
_YEARS: Final = (None, 0, 57, 1799, 1800, 1949, 1950, 1959, 1960, 1999, 2000, 2009, 2010, 2999)
_DATES: Final = (None, "", "Summer", "1950-12-31", "31/12/1999", "2000")
_GENRES: Final[tuple[tuple[str | None, str | None], ...]] = (
    (None, None),
    ("", "[]"),
    ("BadMusic", None),
    ("Rock", None),
    ("rock", '["rock"]'),
    ("ROCK", '["ROCK", "Jazz"]'),
    ("Électro", None),
    ("ÉLECTRO", '["ÉLECTRO", "Électro"]'),
    ("Pop, Rock", None),
    ("Jazz", '["Jazz", "BadMusic", "Rock", "jazz"]'),
    ("BadMusic", '["BadMusic", "Pop"]'),
    ("50% Off_Beat", None),
)
_ARTISTS: Final = (None, "", "Beyoncé", "BEYONCÉ", "Beyonce", "Straße", "STRASSE", "A  B", "a b")
_ALBUMS: Final = (None, "", "Une Été", "UNE ÉTÉ", "Live", "live")
_FORMATS: Final = (".mp3", ".MP3", ".flac", ".m4a", ".wav", ".aiff", ".tar.ogg", "")
_LENGTHS: Final = (None, 0.0, 59.999, 60.0, 119.5, 120.0, 419.999, 420.0, 1199.9, 1200.0)
_BITRATES: Final = (None, 0, 127_999, 128_000, 191_999, 192_000, 319_999, 320_000, 500_000)


def _songs(base: Path) -> list[dict[str, Any]]:
    """Songs with every trap: borders, empty values, other cases and accents, several genres, and
    songs of no saved folder, hidden, deleted or missing."""

    pick = random.Random(911)
    music, single = base / "Music", base / "Single"
    folders = (
        *(music, music / "Rock", music / "Rock 2", music / "Live" / "Boots", single),
        # Not in the Library: outside, a name that only begins alike, below a folder saved alone.
        *(base / "Outside", base / "Music 2", single / "below", music / ".hidden"),
    )
    rows = []
    for number in range(_SONGS):
        genre, genres = pick.choice(_GENRES)
        cover = pick.choice((0, 0, 1, 2))
        rows.append(
            _row(
                pick.choice(folders)
                / f"{'.' if number % 29 == 0 else ''}{number:03d}{pick.choice(_FORMATS)}",
                number,
                title=pick.choice((f"Song {number}", None, "", " ")),
                artist=pick.choice(_ARTISTS),
                album_artist=pick.choice((None, None, "Various Artists", "VA", "Beyoncé")),
                album=pick.choice(_ALBUMS),
                genre=genre,
                genres=genres,
                year=pick.choice(_YEARS),
                date=pick.choice(_DATES),
                duration_seconds=pick.choice(_LENGTHS),
                bitrate=pick.choice(_BITRATES),
                sample_rate=pick.choice((None, 0, 44_100, 48_000, 37_800)),
                channels=pick.choice((None, 0, 1, 2, 6)),
                track_number=pick.choice((None, 0, 1, 2, 3)),
                track_total=pick.choice((None, 0, 2, 3)),
                disc_number=pick.choice((None, 0, 1, 2)),
                artwork_count=cover,
                status=pick.choice(("ok",) * 6 + ("error", "unavailable", "missing")),
                metadata_state=pick.choice(("read",) * 7 + ("failed", "pending")),
                fingerprint_state=pick.choice(
                    ("ready", "not_started", "queued", "running", "failed", "too_short")
                ),
                identification_state=pick.choice(
                    ("identified", "identified", "unresolved", "not_started", "failed")
                ),
                audio_integrity_state=pick.choice(("pass", "fail", "not_checked")),
                recording_confidence_band=pick.choice(("certain", "review", "unmatched", "likely")),
                review_state=pick.choice(("not_ready", "required", "approved", "rejected")),
            )
        )
    return rows


def _listed(row: dict[str, Any], base: Path) -> bool:
    """Whether the song is in the Library, as a person would say it."""

    path = Path(row["path"])
    parent = path.parent
    saved = parent == base / "Single" or parent.is_relative_to(base / "Music")
    return (
        saved
        and not any(part.startswith(".") for part in path.relative_to(base).parts)
        and row["status"] not in {"unavailable", "missing"}
    )


def _year(row: dict[str, Any]) -> int | None:
    date = row["date"] or ""
    for text in (str(row["year"] or ""), date[:4], date[-4:]):
        if text.isdigit() and len(text) == 4 and 1800 <= int(text) <= CLOCK.year + 1:
            return int(text)
    return None


def _genres(row: dict[str, Any]) -> set[str]:
    named = json.loads(row["genres"]) if row["genres"] not in (None, "[]") else [row["genre"]]
    folded = {_genre_key((name or "").strip()) for name in named}
    return folded - {"", "badmusic"}


def _genre_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _name(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


def _covered(row: dict[str, Any]) -> bool:
    return bool(row["artwork_count"] or row.get("chosen_cover"))


def _band(value: float | None, borders: tuple[tuple[float, str], ...], last: str) -> str:
    if not value or value <= 0:
        return "unknown"
    return next((name for border, name in borders if value < border), last)


def _suffix(row: dict[str, Any]) -> str:
    stem, dot, end = row["filename"].rpartition(".")
    return end.lower() if dot and (stem or end) else "none"


_BIT_BANDS: Final = (
    (128_000, "under_128"),
    (192_000, "128_to_191"),
    (256_000, "192_to_255"),
    (320_000, "256_to_319"),
    (500_000, "320_to_499"),
)
_LENGTH_BANDS: Final = (
    (60, "under_1_min"),
    (120, "1_to_2_min"),
    (180, "2_to_3_min"),
    (240, "3_to_4_min"),
    (300, "4_to_5_min"),
    (420, "5_to_7_min"),
    (600, "7_to_10_min"),
    (1200, "10_to_20_min"),
)
_LOSSLESS: Final = {"flac", "wav", "aiff"}


def _missing(row: dict[str, Any], tag: str) -> bool:
    if row["metadata_state"] != "read":
        return False
    if tag == "cover":
        return not _covered(row)
    if tag == "genre":
        return not _genres(row)
    if tag == "year":
        return _year(row) is None
    if tag == "track_number":
        return not row["track_number"]
    return not (row[tag] or "").strip()


# How a person would decide whether a song belongs to a mark, by the mark's dimension. The whole
# albums and artists (their first decade, whether they are complete) are compared in
# ``test_v0861_analytics_filter_qc``.
ORACLE: Final[dict[str, Callable[[dict[str, Any], str], bool]]] = {
    "format": lambda row, value: _suffix(row) == value,
    "lossless": lambda row, value: (_suffix(row) in _LOSSLESS) == (value == "lossless"),
    "bitrate_band": lambda row, value: _band(row["bitrate"], _BIT_BANDS, "500_and_over") == value,
    "length_band": lambda row, value: (
        _band(row["duration_seconds"], _LENGTH_BANDS, "20_min_and_over") == value
    ),
    "decade": lambda row, value: (
        value == ("unknown" if (year := _year(row)) is None else str(year // 10 * 10))
    ),
    "year": lambda row, value: value == ("unknown" if _year(row) is None else str(_year(row))),
    "genre": lambda row, value: _genre_key(value) in _genres(row) if value else not _genres(row),
    "artist": lambda row, value: _name(row["artist"]) == value,
    "identification": lambda row, value: row["identification_state"] == value,
    "fingerprint": lambda row, value: row["fingerprint_state"] == value,
    "confidence": lambda row, value: (row["recording_confidence_band"] or "none") == value,
    "missing": _missing,
    "cover": lambda row, value: (
        value
        == (
            "embedded"
            if row["artwork_count"]
            else "reviewed"
            if row.get("chosen_cover")
            else "none"
            if row["metadata_state"] == "read"
            else "unreadable"
        )
    ),
    "has_cover": lambda row, value: _covered(row) == (value == "yes"),
    "timed": lambda row, value: bool(row["duration_seconds"]) == (value == "yes"),
    "track": lambda row, value: str(row["id"]) == value,
}


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[Engine, Path, list[dict[str, Any]]]]:
    base = tmp_path_factory.mktemp("selection")
    engine = create_database(base / "inventory.sqlite3")
    add_root(engine, base / "Music")
    add_root(engine, base / "Single", recursive=False)
    rows = _songs(base)
    ids = _insert(engine, rows)
    for row in rows:
        row["id"] = ids[row["path"]]
    for row in [row for row in rows if not row["artwork_count"]][::5]:
        add_cover_decision(engine, row["id"], Path(row["path"]))
        row["chosen_cover"] = True
    yield engine, base, [row for row in rows if _listed(row, base)]
    engine.dispose()


def _filters(base: Path) -> dict[str, AnalyticsFilters]:
    rock = str(base / "Music" / "Rock")
    other_case = os.path.normcase("A") == "a"  # Linux: "ROCK" is another folder than "Rock"
    return {
        "none": AnalyticsFilters(),
        "folder": AnalyticsFilters(folders=(rock.upper() if other_case else rock,)),
        "genres": AnalyticsFilters(genres=("rock", "Électro")),
        "no genre": AnalyticsFilters(genres=("",)),
        "years": AnalyticsFilters(year_from=1950, year_to=1999),
        "to one year": AnalyticsFilters(year_to=1950),
        "two together": AnalyticsFilters(genres=("ROCK", ""), year_from=2000),
        "three together": AnalyticsFilters(folders=(rock,), genres=("jazz",), year_from=1950),
    }


def _kept(row: dict[str, Any], filters: AnalyticsFilters) -> bool:
    year = _year(row)
    return (
        (
            not filters.folders
            or any(
                Path(normalized(row["path"])).is_relative_to(normalized(folder))
                for folder in filters.folders
            )
        )
        and (not filters.genres or any(ORACLE["genre"](row, genre) for genre in filters.genres))
        and (filters.year_from is None or (year is not None and year >= filters.year_from))
        and (filters.year_to is None or (year is not None and year <= filters.year_to))
    )


def _opened(engine: Engine, analytics: AnalyticsSlice, measure: str = "tracks") -> int:
    """What Library lists after the click."""

    with create_session_factory(engine)() as session:
        base = library_filter(session)
        wanted = InventoryFilter(
            scope_roots=base.scope_roots,
            scope_required=base.scope_required,
            include_unavailable=False,
            analytics=analytics,
        )
        repository = InventoryRepository(session)
        if measure in {"albums", "artists"}:
            return repository.count_level(inventory_filter=wanted, level=measure)
        rows = repository.list_page(limit=_SONGS, offset=0, inventory_filter=wanted)
        listed = repository.count(inventory_filter=wanted)
        assert listed == len(rows)
        return listed if measure == "tracks" else sum(row.size_bytes for row in rows)


def _said(spec: MetricSpec, row: MetricRow) -> tuple[float, str]:
    value = row.values[0]
    return (0.0 if value is None else value), row.unit or spec.unit


@pytest.mark.parametrize("name", _filters(Path("x")))
def test_the_number_of_a_mark_is_its_list_and_the_songs_themselves(
    library: tuple[Engine, Path, list[dict[str, Any]]], name: str
) -> None:
    engine, base, songs = library
    filters = _filters(base)[name]
    kept = [row for row in songs if _kept(row, filters)]
    assert len(songs) > 200 and kept
    specs = [spec for spec in METRICS.values() if spec.source == "library" and spec.filtered]
    results = compute_metrics(
        create_session_factory(engine), [spec.metric for spec in specs], filters, now=CLOCK
    ).by_id()
    compared = 0
    for spec in specs:
        for row in results[spec.metric].rows:
            drill = row.drill
            if not drill or drill.get("kind") != "library":
                continue
            said, unit = _said(spec, row)
            where = (name, spec.metric, row.key, unit)
            opened = _opened(
                engine, slice_from_drill(drill, filters), unit if unit != "seconds" else "tracks"
            )
            if unit in {"tracks", "bytes", "albums", "artists"}:
                assert opened == said, where
            facet = drill.get("facet")
            assert facet is None or isinstance(facet, dict)
            belongs = ORACLE.get(facet["dimension"]) if facet else (lambda _row, _value: True)
            if belongs is None or unit in {"albums", "artists", "genres"}:
                continue
            value = "" if facet is None else facet["value"]
            own = [song for song in kept if belongs(song, value)]
            assert opened == (
                sum(song["size_bytes"] for song in own) if unit == "bytes" else len(own)
            ), where
            compared += 1
    assert compared > 40 or name != "none"
    assert len(results["longest_tracks"].rows) <= LONGEST_TRACKS


def test_the_filter_row_says_what_each_choice_keeps(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    engine, _base, songs = library
    options = filter_options(create_session_factory(engine))
    choices = {
        f"folder {path}": (AnalyticsFilters(folders=(path,)), count)
        for path, count in options.folders
    }
    choices |= {
        f"genre {name}": (AnalyticsFilters(genres=(name,)), count) for name, count in options.genres
    }
    choices["no genre"] = (AnalyticsFilters(genres=("",)), options.no_genre)
    assert len(choices) > 9
    for name, (filters, said) in choices.items():
        kept = sum(_kept(song, filters) for song in songs)
        assert (said, _opened(engine, AnalyticsSlice(filters))) == (kept, kept), name


def test_each_menu_counts_inside_the_other_choices(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    engine, base, _songs = library
    factory = create_session_factory(engine)
    whole = filter_options(factory)
    for chosen in _filters(base).values():
        options = filter_options(factory, filters=chosen)
        assert dict(options.folders).keys() == dict(whole.folders).keys()
        assert dict(options.genres).keys() == dict(whole.genres).keys()
        for path, count in options.folders:
            assert count == _opened(engine, AnalyticsSlice(replace(chosen, folders=(path,))))
        for genre, count in (*options.genres, ("", options.no_genre)):
            assert count == _opened(engine, AnalyticsSlice(replace(chosen, genres=(genre,))))


def test_the_shares_and_formats_on_home_open_the_songs_they_counted(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    from beatneat.ui.home_health import _SHARE_DRILLS, formats_result

    engine, _base, songs = library
    factory = create_session_factory(engine)
    LibraryStatisticsService(factory).take(now=CLOCK, trigger="manual")
    health = read_home_health(factory, now=CLOCK)
    said = {share.key: (share.count, _SHARE_DRILLS[share.key]) for share in health.shares}
    said |= {
        row.key: (int(row.values[0] or 0), row.drill)
        for row in formats_result(health).rows
        if row.drill is not None
    }
    assert {"identified", "with_cover", "fingerprinted"} < set(said)
    for key, (count, drill) in said.items():
        facet = drill["facet"]
        assert isinstance(facet, dict)
        own = sum(ORACLE[facet["dimension"]](song, facet["value"]) for song in songs)
        opened = _opened(engine, slice_from_drill(drill, AnalyticsFilters()))
        assert (count, opened) == (own, own), key


# ---- the Library's own search and filters ---------------------------------------------------
# States that need saved findings; their songs are counted in test_v0740_damaged_source_filter,
# test_v0863_stale_verdicts, test_v0864_glitch_recheck and test_v0861_video_duplicates.
ELSEWHERE: Final = {
    *("integrity_attention", "integrity_fail", "damaged_source", "integrity_repairable"),
    *("integrity_outdated", "decode_glitches", "video_track"),
}
_STATE_MEANS: Final[dict[str, Callable[[dict[str, Any]], bool]]] = {
    "all": lambda row: True,
    "review_required": lambda row: row["review_state"] == "required",
    "not_fingerprinted": lambda row: (
        row["fingerprint_state"] in ("not_started", "queued", "running")
    ),
    "fingerprinted": lambda row: row["fingerprint_state"] == "ready",
    "ready_to_identify": lambda row: (
        (row["fingerprint_state"], row["identification_state"]) == ("ready", "not_started")
    ),
    "identified": lambda row: row["identification_state"] == "identified",
    "unresolved": lambda row: (
        row["identification_state"] == "unresolved" or row["review_state"] == "rejected"
    ),
    "failures": lambda row: (
        "failed" in (row["metadata_state"], row["fingerprint_state"], row["identification_state"])
    ),
}
_LOSSY: Final = {"mp3", "ogg"}


def _choices() -> list[tuple[str, dict[str, Any], Callable[[dict[str, Any]], bool]]]:
    """(dimension, what it changes in the filter, whether a song belongs) of every choice."""

    found: list[tuple[str, dict[str, Any], Callable[[dict[str, Any]], bool]]] = []
    for _label, state in STATE_FILTERS:
        if state not in ELSEWHERE:
            found.append(("state", {"pipeline": state}, _STATE_MEANS[state]))
    for _name, formats in FORMAT_FILTERS:
        found.append(
            (
                "format",
                {"formats": formats},
                lambda row, kept=formats: not kept or _suffix(row) in kept,
            )
        )
    quality: dict[str, Callable[[dict[str, Any]], bool]] = {
        "lossless": lambda row: _suffix(row) in _LOSSLESS,
        "lossy": lambda row: _suffix(row) in _LOSSY,
        "unknown": lambda row: _suffix(row) not in _LOSSLESS | _LOSSY,
    }
    needs: dict[str, Callable[[dict[str, Any]], bool]] = {
        "no_cover": lambda row: row["metadata_state"] == "read" and not row["artwork_count"],
        "no_genre": lambda row: _missing(row, "genre"),
        "no_title": lambda row: _missing(row, "title"),
    }
    views: dict[str, Callable[[dict[str, Any]], bool]] = {
        "ready_to_review": _STATE_MEANS["review_required"],
        "no_cover": needs["no_cover"],
        "lossless": quality["lossless"],
    }
    found += [("quality", {"browse": {"quality": key}}, mean) for key, mean in quality.items()]
    found += [("need", {"browse": {"need": key}}, mean) for key, mean in needs.items()]
    found += [("view", {"browse": {"view": key}}, mean) for key, mean in views.items()]
    for year in (1950, 1959, 1960, 1999, 2000):
        found.append(
            ("year", {"browse": {"year": year}}, lambda row, wanted=year: _year(row) == wanted)
        )
    for genre in ("ROCK", "électro", "e\u0301lectro", "50% off_beat", "Pop"):
        found.append(
            (
                "genre",
                {"browse": {"genre": genre}},
                lambda row, wanted=genre: _genre_key(wanted) in _genres(row),
            )
        )
    for text in ("beyoncé", "strasse", "une été", "song 1", "100%", "g_1"):
        found.append(
            (
                "search",
                {"text": text.upper()},
                lambda row, wanted=text: any(
                    wanted in (row[field] or "").casefold()
                    for field in ("path", "title", "artist", "album")
                ),
            )
        )
    bar = AnalyticsSlice(
        AnalyticsFilters(year_from=1950, year_to=2000), facet=AnalyticsFacet("format", "mp3")
    )
    found.append(
        (
            "Analytics bar",
            {"analytics": bar},
            lambda row: _suffix(row) == "mp3" and 1950 <= (_year(row) or 0) <= 2000,
        )
    )
    return found


def _with(base: InventoryFilter, *changes: dict[str, Any]) -> InventoryFilter:
    browse: dict[str, Any] = {}
    fields: dict[str, Any] = {}
    for change in changes:
        browse |= change.get("browse", {})
        fields |= {key: value for key, value in change.items() if key != "browse"}
    return replace(base, browse=LibraryBrowse(**browse), **fields)


def test_home_and_library_count_the_same_unfinished_fingerprints(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    engine, _, songs = library
    with create_session_factory(engine)() as session:
        repository, base = InventoryRepository(session), library_filter(session)
        for scope in (base, replace(base, text="Song")):
            pipeline = repository.pipeline_counts(inventory_filter=scope)
            chosen = replace(scope, pipeline="not_fingerprinted")
            assert pipeline.not_fingerprinted == repository.count(inventory_filter=chosen)
        assert repository.count(
            inventory_filter=replace(base, pipeline="not_fingerprinted")
        ) == sum(_STATE_MEANS["not_fingerprinted"](song) for song in songs)


def test_every_library_filter_alone_and_with_every_other_lists_the_songs_it_names(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    engine, _base, songs = library
    choices = _choices()
    assert {state for _label, state in STATE_FILTERS} == set(_STATE_MEANS) | ELSEWHERE
    listed = 0
    with create_session_factory(engine)() as session:
        repository, base = InventoryRepository(session), library_filter(session)
        for number, (dimension, change, belongs) in enumerate(choices):
            own = [song for song in songs if belongs(song)]
            assert repository.count(inventory_filter=_with(base, change)) == len(own), change
            for other, second, also in choices[number + 1 :]:
                if other == dimension:
                    continue
                both = sum(also(song) for song in own)
                chosen = _with(base, change, second)
                assert repository.count(inventory_filter=chosen) == both, (change, second)
                listed += both
    assert listed > 1_000


def test_every_view_button_says_what_its_view_lists_with_each_filter_on(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    engine, _base, _songs_in_library = library
    changed = 0
    with create_session_factory(engine)() as session:
        repository, base = InventoryRepository(session), library_filter(session)
        whole = repository.track_view_counts(base)
        assert whole.all == repository.count(inventory_filter=base)
        for _dimension, change, _belongs in _choices():
            if "view" in change.get("browse", {}):
                continue
            chosen = _with(base, change)
            said = repository.track_view_counts(chosen)
            for view, _label in TRACK_VIEW_LABELS:
                opened = replace(chosen, browse=replace(chosen.browse, view=view))
                assert getattr(said, view) == repository.count(inventory_filter=opened), (
                    change,
                    view,
                )
            changed += said != whole
    assert changed > 20


def test_more_songs_than_sqlite_takes_at_once_are_listed_like_a_few(
    library: tuple[Engine, Path, list[dict[str, Any]]],
) -> None:
    """Another page can hand over every song of a large library."""

    engine, base, songs = library
    paths = [Path(song["path"]) for song in songs]
    paths += [base / "Music" / "None" / f"{number}.mp3" for number in range(40_000)]
    chosen = InventoryFilter(
        scope_files=tuple(paths), scope_required=True, include_unavailable=False
    )
    with create_session_factory(engine)() as session:
        repository = InventoryRepository(session)
        assert repository.count(inventory_filter=chosen) == len(songs)
        assert repository.track_view_counts(chosen).all == len(songs)

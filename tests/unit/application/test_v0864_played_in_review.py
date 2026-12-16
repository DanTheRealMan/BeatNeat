"""0.8.64: Played in after review (the data layer).

* A mark of a series by the year played keeps the figure's scope: one program's plays when
  the figure counted one, and one family when the figure is that family's styles.
* A range of years played keeps the total to those years; the plays without a date are
  reported apart (as By year played counts them).
* The years strip under Played in counts the tracks whose plays have no date, so a range
  covering every year played is not every year.
* The largest styles of the selected years are ranked within those years.
* Plex's plays status names the published read, so a new read is seen even within the same
  second.
* Review T1016c: a range of years played counts its version's tracks from the figure's own
  read of the plays, even when a newer read is published meanwhile.
* Review T1016d: the count is remembered with its figure, or not at all (a copy that could not
  be read), and only under the copy both were counted from.
* Review T1016e: a published read whose lookup failed is not "no read": it names no copy, so
  nothing counted from it (the play index, the figure, its count, the years strip) is
  remembered, and the next figure reads the plays again.
* Review T1016g: a failed read of the plays (their dates too) is never a figure: a ranged
  headline says the plays could not be read, the years strip says so, and a played mark whose
  tracks can't be counted again raises instead of opening an empty list.
* Review T1016h: the years strip names the program whose plays could not be read (JRiver as
  well as Plex), and a Streams note keeps a readable program's plays without a zero for the
  one that failed.

Synthetic tracks, a fake Plex server and generic account names; no network.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import Track, build_library
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history import played_years, reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import (
    PlaysUnreadable,
    PlexPlays,
    SourcePlays,
    source_version,
    unreadable_version,
)
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysKeeper, PlexPlaysSetup, read_plex_plays
from beatneat.db import plex_plays
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.domain.genre_marks import GenreMark, YearSpan

REMOTE = "/synthetic/music"


def _at(year: int) -> int:
    return int(datetime(year, 6, 15, 12, tzinfo=UTC).timestamp())


def _rules(*, plays: str = "sum", other: str = "when_alone") -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, other, "split", basis="release", plays=plays)


@dataclass
class Sample:
    root: Path
    factory: Any
    ids: list[int]
    plex: FakePlex

    @property
    def store(self) -> PlexPlaysStore:
        return PlexPlaysStore(self.root / "cache")

    def source(self, account: str = "") -> PlexPlays:
        return PlexPlays(self.root / "cache", "synthetic", account)

    def publish(self) -> dict[str, Any]:
        result = read_plex_plays(
            PlexPlaysSetup(
                "synthetic",
                "7",
                self.plex.client(),
                PlexPathMapper(str(self.root / "Music"), REMOTE),
            ),
            self.store,
            owner="test",
            pause=0,
            sleep=lambda _seconds: None,
        )
        if result.get("status") == "read":
            name_token_account(self.root / "cache", 1)  # too few tracks for the plays to name it
        return result

    def series(self, account: str = "", **options: Any) -> Any:
        options.setdefault("plays_sources", [self.source(account)])
        options.setdefault("rules", _rules())
        if "span" not in options:
            options.setdefault("basis", "played")
        options.setdefault("grain", "year")
        return reads.read_series(self.factory, measure="plays", **options)

    def selected(self, mark: Any, sources: list[Any] | None = None) -> set[int]:
        selection = reads.selection(
            self.factory, [mark], plays_sources=[self.source()] if sources is None else sources
        )
        return {item.id for item in reads.selection_page(self.factory, selection, limit=50)}


def _tracks(specs: tuple[tuple[str, str, tuple[str, ...]], ...]) -> list[Track]:
    return [
        Track(artist, None, f"Release {index}", title, 1990 + index, genres)
        for index, (artist, title, genres) in enumerate(specs)
    ]


@pytest.fixture
def sample(tmp_path: Path) -> Iterator[Sample]:
    # Dated plays: Crossing 2019 (A) and 2020 (B); Echo 2020 (B); Kept 2020 (A) and 2021 (B);
    # Unlabelled 2021 (B). Without a date: Crossing 2 and Undated 4 (the token's own counts).
    tracks = _tracks(
        (
            ("North", "Crossing", ("Rock",)),
            ("West", "Echo", ("Jazz",)),
            ("East", "Kept", ("Rock", "Invented Style")),
            ("South", "Undated", ("Pop",)),
            ("West", "Unlabelled", ()),
            ("East", "Untouched", ("Rock",)),
        )
    )
    factory, ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack(str(index + 1), [f"{REMOTE}/{index:03d} {track.title}.mp3"], plays=plays)
            for index, (track, plays) in enumerate(zip(tracks, (3, 0, 1, 4, 0, 0), strict=True))
        ],
        history=[
            FakeHistory(1, 1, "1", _at(2019)),
            FakeHistory(2, 2, "1", _at(2020)),
            FakeHistory(3, 2, "2", _at(2020)),
            FakeHistory(4, 1, "3", _at(2020)),
            FakeHistory(5, 2, "3", _at(2021)),
            FakeHistory(6, 2, "5", _at(2021)),
        ],
    )
    found = Sample(tmp_path, factory, ids, plex)
    assert found.publish()["history_read"]
    yield found
    CUBES.clear()


@dataclass
class FixedKodi:
    """A program without dates holding many plays of one track."""

    id: int
    source: str = "kodi"
    label: str = "Kodi"

    def read(self, _factory: Any, _ids: Any) -> SourcePlays:
        return SourcePlays({self.id: 20})


# ---- the marks keep the figure's scope ----------------------------------------------------------
def test_a_one_program_figure_marks_count_that_program_only(sample: Sample) -> None:
    sources = [sample.source(), FixedKodi(sample.ids[0])]
    series = sample.series(
        plays_sources=sources, plays_source="plex", rules=_rules(plays="highest")
    )
    assert series.period_totals["2019"] == 1
    mark = series.period_marks["2019"]
    assert mark.plays_source == "plex"
    assert GenreMark.decoded(mark.encoded()) == mark
    # Re-read with every program, Kodi's 20 plays without a date would win under "highest".
    assert sample.selected(mark, sources) == {sample.ids[0]}
    for cell in series.cells:
        assert cell.mark.plays_source == "plex"
        assert len(sample.selected(cell.mark, sources)) == cell.tracks


def test_only_a_mark_by_the_year_played_names_one_program() -> None:
    with pytest.raises(ValueError, match="one program"):
        GenreMark("cell", family="rock", grain="year", period="1977", plays_source="plex")


def test_a_family_styles_period_mark_keeps_to_the_family(sample: Sample) -> None:
    series = sample.series(level="genre", family="rock", span=YearSpan(2020, 2021, "played"))
    assert series.period_totals["2020"] > 0
    # Echo (Jazz) was played in 2020 too: not one of Rock's styles.
    assert sample.selected(series.period_marks["2020"]) == {sample.ids[0], sample.ids[2]}


# ---- a range of years played --------------------------------------------------------------------
def test_a_ranged_total_keeps_to_the_years_played(sample: Sample) -> None:
    span = YearSpan(2020, 2021, "played")
    series = sample.series(span=span)
    board = reads.read_played_by_year(sample.factory, plays_sources=[sample.source()], span=span)
    assert board.plays == 5 and board.undated == 0
    assert series.total == sum(series.period_totals.values()) == board.plays
    # The plays without a date are still reported apart.
    assert sum(cell.value for cell in series.unknown) == 6
    whole = sample.series()
    assert whole.total == 6 + 6


def test_the_years_strip_counts_the_tracks_whose_plays_have_no_date(sample: Sample) -> None:
    found = reads.read_years(sample.factory, basis="played", plays_sources=[sample.source()])
    assert found.years == ((2019, 1), (2020, 3), (2021, 2))
    # Crossing (2 of its plays) and Undated have plays without a date.
    assert found.unknown == 2


# ---- the largest styles of the selected years ---------------------------------------------------
def test_the_styles_of_the_selected_years_are_ranked_within_them(tmp_path: Path) -> None:
    genres = (
        "Blues Rock",
        "Art Rock",
        "Garage Rock",
        "Hard Rock",
        "Indie Rock",
        "Progressive Rock",
        "Psychedelic Rock",
    )
    # Blues Rock's one track is of 1990; the six other styles have two tracks each of 1991.
    tracks = [
        Track("Example", None, f"Release {i}", f"Song {i}", 1990 if i == 0 else 1991, (genre,))
        for i, genre in enumerate(genres)
    ] + [
        Track("Example", None, f"Release {i}b", f"Song {i}b", 1991, (genre,))
        for i, genre in enumerate(genres)
        if i
    ]
    factory, ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack(str(i + 1), [f"{REMOTE}/{i:03d} {track.title}.mp3"])
            for i, track in enumerate(tracks[: len(genres)])
        ],
        history=[FakeHistory(1, 1, "1", _at(2020))]
        + [
            FakeHistory(2 + i * 2 + j, 1, str(i + 2), _at(2021)) for i in range(6) for j in range(2)
        ],
    )
    found = Sample(tmp_path, factory, ids, plex)
    assert found.publish()["history_read"]
    try:
        # Six styles played more in 2021; only Blues Rock was played in 2020.
        series = found.series(level="genre", family="rock", top=6, key_periods={"2020"})
        assert series.keys[0] == "blues rock"
        assert series.key_tracks["blues rock"] == 1
        # By a track's own year the styles of the selected years are ranked within them too.
        plain = reads.read_series(
            factory,
            level="genre",
            family="rock",
            grain="year",
            top=1,
            rules=_rules(),
            key_periods={"1990"},
        )
        assert plain.keys[0] == "blues rock"
    finally:
        CUBES.clear()


# ---- the status names the published read --------------------------------------------------------
def test_the_status_names_the_published_read(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = PlexPlaysStore.publish

    def same_second(store: PlexPlaysStore, read: Any, **options: Any) -> Any:
        return original(store, read, **{**options, "now": 1_780_000_000.0})

    monkeypatch.setattr(PlexPlaysStore, "publish", same_second)
    assert sample.publish()["history_read"]
    keeper = PlexPlaysKeeper(sample.root / "cache")
    first = keeper.status("synthetic")
    sample.plex.refuse_history = 403
    assert sample.publish()["history_read"] is False
    second = keeper.status("synthetic")
    assert first["read_at"] == second["read_at"]
    assert first["read_key"] and second["read_key"] and first["read_key"] != second["read_key"]
    assert second["history_read"] is False


# ---- a range's version and its figure read one copy of the plays (review T1016c) ----------------
def test_a_ranged_version_counts_the_figures_own_read_of_the_plays(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    span = YearSpan(2021, 2021, "played")
    original = played_years.played_index
    calls: list[int] = []

    def publish_after_the_first(cube: Any, sources: Any) -> Any:
        index = original(cube, sources)
        calls.append(1)
        if len(calls) == 1:
            # A newer read of the plays is published while the figure is counted.
            sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 20))
            assert sample.publish()["history_read"]
        return index

    monkeypatch.setattr(played_years, "played_index", publish_after_the_first)
    found = sample.series(span=span)
    assert found.tracks - found.unknown_tracks == 2
    assert found.version.tracks == 2
    # The next figure reads the newer copy, for its cells and its version alike.
    latest = sample.series(span=span)
    assert latest.tracks - latest.unknown_tracks == 3
    assert latest.version.tracks == 3


# ---- a range's count is kept with its figure (review T1016d) -------------------------------------
def test_a_date_read_that_failed_once_keeps_neither_the_figure_nor_its_count(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = PlexPlays.read_dated
    attempts: list[str] = []

    def unreadable_once(source: PlexPlays, factory: Any, ids: Any) -> Any:
        attempts.append(source.source)
        if len(attempts) == 1:
            raise OSError("synthetic copy unreadable for a moment")
        return original(source, factory, ids)

    monkeypatch.setattr(PlexPlays, "read_dated", unreadable_once)
    span = YearSpan(2021, 2021, "played")
    failed = sample.series(span=span)
    assert not failed.cells and "could not be read" in failed.note
    assert failed.version.tracks == 0
    recovered = sample.series(span=span)
    remembered = sample.series(span=span)
    assert recovered.period_totals == remembered.period_totals == {"2021": 2.0}
    assert (recovered.version.tracks, remembered.version.tracks) == (2, 2)
    assert len(attempts) == 2  # the recovered figure and its count were remembered together


def test_overlapping_reads_keep_each_count_with_its_own_figure(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    span = YearSpan(2021, 2021, "played")
    original = played_years.played_index
    first_read, first_may_finish = threading.Event(), threading.Event()
    main = threading.get_ident()
    published: list[bool] = []
    timeout = 30

    def overlapping(cube: Any, sources: Any) -> Any:
        if threading.get_ident() != main and not first_read.is_set():
            index = original(cube, sources)  # the older copy
            first_read.set()
            assert first_may_finish.wait(timeout)
            return index
        if threading.get_ident() == main and not published:
            # The second figure was named after the older copy; a newer one is published
            # before it reads, and the first figure finishes meanwhile.
            published.append(True)
            sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 20))
            assert sample.publish()["history_read"]
            first_may_finish.set()
            first.result(timeout=timeout)
        return original(cube, sources)

    monkeypatch.setattr(played_years, "played_index", overlapping)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(sample.series, span=span)
        try:
            assert first_read.wait(timeout)
            second = sample.series(span=span)
        finally:
            first_may_finish.set()
    earlier = first.result()
    assert earlier.tracks - earlier.unknown_tracks == earlier.version.tracks == 2
    assert second.tracks - second.unknown_tracks == second.version.tracks == 3
    # The next figure is of the newer copy too, not the second's figure kept under the older.
    latest = sample.series(span=span)
    assert latest.tracks - latest.unknown_tracks == latest.version.tracks == 3


# ---- a publication that can't be named keeps nothing (review T1016e) -----------------------------
def _publish_one_more(sample: Sample) -> None:
    sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 20))
    assert sample.publish()["history_read"]


def test_a_publication_whose_lookup_fails_is_unreadable_not_missing(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    unreadable = plex_plays.PlexPlaysUnreadable
    absent = PlexPlays(sample.root / "cache", "another configuration")
    assert sample.store.published("another configuration") is None
    assert not unreadable_version(source_version(absent, sample.factory))
    assert sample.store.published("synthetic") is not None

    def failing(_db: Any, _configuration: str) -> Any:
        raise sqlite3.OperationalError("synthetic publication query unavailable")

    monkeypatch.setattr(plex_plays, "_published", failing)
    with pytest.raises(unreadable, match="synthetic publication query unavailable"):
        sample.store.published("synthetic")
    assert unreadable_version(source_version(sample.source(), sample.factory))
    # Not "Plex plays have not been read yet": the desktop says the dates could not be read.
    with pytest.raises(unreadable):
        reads.played_in_problem([sample.source()])


@pytest.mark.parametrize("fault", ["version_error", "query_error"])
def test_nothing_counted_from_a_publication_that_cannot_be_named_is_remembered(
    sample: Sample, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    span = YearSpan(2021, 2021, "played")
    lookup = PlexPlaysStore.published
    query = plex_plays._published
    naming: list[bool] = []

    def cannot_name(_source: PlexPlays, _factory: Any) -> Any:
        raise OSError("synthetic publication metadata unreadable for now")

    def name(store: PlexPlaysStore, configuration: str) -> Any:
        naming.append(True)
        try:
            return lookup(store, configuration)
        finally:
            naming.pop()

    def select(db: Any, configuration: str) -> Any:
        # Only the lookup that names the publication fails; its plays still read.
        if naming:
            raise sqlite3.OperationalError("synthetic publication query unavailable")
        return query(db, configuration)

    def strip_2021() -> int:
        found = reads.read_years(sample.factory, basis="played", plays_sources=[sample.source()])
        return dict(found.years)[2021]

    with monkeypatch.context() as faults:
        if fault == "version_error":
            faults.setattr(PlexPlays, "version", cannot_name)
        else:
            faults.setattr(PlexPlaysStore, "published", name)
            faults.setattr(plex_plays, "_published", select)
        earlier = sample.series(span=span)
        earlier_strip = strip_2021()
        _publish_one_more(sample)
        later = sample.series(span=span)
        later_strip = strip_2021()
    recovered = sample.series(span=span)
    assert (earlier.period_totals, earlier.version.tracks, earlier_strip) == ({"2021": 2.0}, 2, 2)
    assert (later.period_totals, later.version.tracks, later_strip) == ({"2021": 3.0}, 3, 3)
    assert (recovered.period_totals, recovered.version.tracks) == ({"2021": 3.0}, 3)
    assert strip_2021() == 3


# ---- an unreadable cache is not "no plays read yet" (review T1016f) ------------------------------
@pytest.mark.parametrize("span", [None, YearSpan(2021, 2021, "played")])
@pytest.mark.parametrize("figure", ["owned_played", "played_by_year"])
def test_a_figure_says_its_plays_could_not_be_read_not_that_none_were_read(
    sample: Sample, figure: str, span: YearSpan | None
) -> None:
    read = reads.read_owned_played if figure == "owned_played" else reads.read_played_by_year
    never_read = PlexPlays(sample.root / "never read", "synthetic")
    missing = read(sample.factory, plays_sources=[never_read], span=span)
    assert missing.plays == 0
    healthy = read(sample.factory, plays_sources=[sample.source()], span=span)
    assert healthy.plays > 0
    path = sample.store.path
    original = path.read_bytes()
    path.write_bytes(b"synthetic non-SQLite bytes")
    try:
        unreadable = read(sample.factory, plays_sources=[sample.source()], span=span)
    finally:
        path.write_bytes(original)
    assert unreadable.plays == 0
    assert "could not be read" in unreadable.sources[0].note
    # The headline matches the source line, apart from a cache never read.
    assert "could not be read" in unreadable.note and unreadable.note != missing.note
    assert "have been read" not in unreadable.note and "have a date" not in unreadable.note
    assert read(sample.factory, plays_sources=[sample.source()], span=span).plays == healthy.plays


# ---- a failed play read is never a figure (review T1016g) ---------------------------------------
@pytest.mark.parametrize("figure", ["owned_played", "played_by_year"])
def test_a_failed_dated_read_says_the_plays_could_not_be_read_in_a_range(
    sample: Sample, monkeypatch: pytest.MonkeyPatch, figure: str
) -> None:
    read = reads.read_owned_played if figure == "owned_played" else reads.read_played_by_year
    span = YearSpan(2021, 2021, "played")
    healthy = read(sample.factory, plays_sources=[sample.source()], span=span)
    assert healthy.plays > 0
    CUBES.clear()

    def failed(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.DatabaseError("synthetic failure while reading dated rows")

    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", failed)
        unreadable = read(sample.factory, plays_sources=[sample.source()], span=span)
    # The published read and the totals were readable; only the dates failed.
    assert unreadable.sources[0].unreadable
    assert "could not be read" in unreadable.note
    assert "No plays have a date" not in unreadable.note
    assert read(sample.factory, plays_sources=[sample.source()], span=span).plays == healthy.plays


def test_the_years_strip_says_when_its_plays_could_not_be_read(
    sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    def strip() -> Any:
        return reads.read_years(sample.factory, basis="played", plays_sources=[sample.source()])

    healthy = strip()
    assert not healthy.unreadable and healthy.years
    CUBES.clear()

    def failed(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.DatabaseError("synthetic failure while reading dated rows")

    with monkeypatch.context() as fault:
        fault.setattr(PlexPlays, "read_dated", failed)
        assert strip().unreadable
    recovered = strip()
    assert (recovered.years, recovered.unknown, recovered.unreadable) == (
        healthy.years,
        healthy.unknown,
        False,
    )


class _DailyCopy:
    """A synthetic JRiver daily copy (its plays have no dates)."""

    source = "jriver"
    label = "JRiver"

    def __init__(self, readable: bool = True) -> None:
        self.readable = readable

    def read(self, _factory: Any, ids: Any) -> SourcePlays:
        if not self.readable:
            raise sqlite3.DatabaseError("synthetic daily copy unreadable")
        return SourcePlays({ids[0]: 7})


@pytest.mark.parametrize("failing", ["plex", "jriver"])
def test_the_years_strip_names_the_source_whose_plays_could_not_be_read(
    sample: Sample, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    def failed(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.DatabaseError("synthetic failure while reading dated rows")

    if failing == "plex":
        monkeypatch.setattr(PlexPlays, "read_dated", failed)
    copy = _DailyCopy(readable=failing != "jriver")
    found = reads.read_years(sample.factory, basis="played", plays_sources=[sample.source(), copy])
    assert found.unreadable
    assert found.unreadable_sources == (("Plex",) if failing == "plex" else ("JRiver",))


def test_a_streams_note_keeps_the_readable_total_without_a_zero_for_the_failed_one() -> None:
    from beatneat.application.genre_history.models import PlaysSourceInfo
    from beatneat.ui.genres_time_data import plays_note

    sources = (
        PlaysSourceInfo("plex", "Plex", 0, 0, None, "Plex's plays could not be read.", True),
        PlaysSourceInfo("jriver", "JRiver", 1, 7, None, ""),
    )
    words = plays_note(sources, "sum")
    assert "JRiver 7 plays" in words and "Plex 0 plays" not in words


@pytest.mark.parametrize("kind", ["by year played", "played in"])
def test_a_played_mark_whose_plays_cannot_be_read_never_opens_an_empty_list(
    sample: Sample, kind: str
) -> None:
    if kind == "by year played":
        found = reads.read_played_by_year(sample.factory, plays_sources=[sample.source()])
        mark = next(cell.mark for cell in found.cells if cell.year == 2021)
    else:
        mark = sample.series().period_marks["2021"]
    assert sample.selected(mark)
    path = sample.store.path
    original = path.read_bytes()
    path.write_bytes(b"synthetic non-SQLite bytes")
    try:
        with pytest.raises(PlaysUnreadable, match="could not be read"):
            reads.selection(sample.factory, [mark], plays_sources=[sample.source()])
    finally:
        path.write_bytes(original)
    assert sample.selected(mark)

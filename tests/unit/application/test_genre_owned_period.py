"""Genre ownership and plays use the same exact scope for each release year."""

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from tests.unit.application.genre_history_support import Track, build_library
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history import plays, reads
from beatneat.application.genre_history.plays import PlexPlays, SourcePlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.db.plex_plays import PlexPlaysStore


def test_owned_played_details_keep_year_weights_and_played_track_counts(tmp_path: Path) -> None:
    factory, ids = build_library(
        tmp_path,
        (
            Track("Example A", None, "Example", "First", 1977, ("Rock",)),
            Track("Example B", None, "Another", "Second", 1987, ("Pop",)),
        ),
    )

    class UndatedSource:
        source = "jriver"
        label = "JRiver"

        def read(self, _factory, _ids) -> SourcePlays:
            return SourcePlays({ids[0]: 3})

    board = reads.read_owned_played(factory, period="all_time", plays_sources=(UndatedSource(),))
    rock = next(row for row in board.rows if row.key == "rock")
    assert rock.track_count == 1 and rock.played_tracks == 1
    assert (rock.track_share, rock.play_share) == (0.5, 1.0)
    assert board.undated_plays == 3
    rows = [(row.year, row.key, row.owned, row.played, row.plays) for row in board.release_years]
    assert rows == [(1977, "rock", 1, 1, 3), (1987, "pop", 1, 0, 0)]


def test_last_twelve_months_counts_only_dated_plays(tmp_path: Path, monkeypatch) -> None:
    factory, ids = build_library(
        tmp_path, (Track("Example", None, "Example", "First", 1987, ("Rock",)),)
    )
    year = date.today().year
    source = PlexPlays(tmp_path, "synthetic")
    histories = []

    def plays(self, _factory, _ids):
        histories.append(self.since)
        years = {year: 2}
        if self.since is None:
            years[year - 2] = 4
        return {ids[0]: SimpleNamespace(total=9, years=years)}, None, ""

    monkeypatch.setattr(PlexPlays, "_plays", plays)
    monkeypatch.setattr(PlexPlays, "version", lambda self, _factory: self.since)
    board = reads.read_owned_played(factory, period="last_12_months", plays_sources=(source,))
    assert board.tracks == 1
    assert board.plays == 2
    assert board.undated_plays == 3
    assert board.rows[0].played_tracks == 1
    assert board.release_years[0].year == 1987
    assert board.release_years[0].plays == 2
    assert any(stamp is not None for stamp in histories)


def test_recent_play_years_disclose_undated_plays_and_filter_at_the_day_boundary(
    tmp_path: Path,
    monkeypatch,
) -> None:
    factory, _ids = build_library(
        tmp_path, (Track("Example", None, "Example", "First", 1987, ("Rock",)),)
    )

    class FixedDate(date):
        current = date(2026, 12, 12)

        @classmethod
        def today(cls) -> date:
            return cls.current

    monkeypatch.setattr(plays, "date", FixedDate)
    cutoff = int(datetime(2025, 12, 12).timestamp())
    server_root = "/synthetic/Music"
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{server_root}/000 First.mp3"], plays=5)],
        history=[
            FakeHistory(1, 1, "1", cutoff - 1),
            FakeHistory(2, 1, "1", cutoff),
        ],
    )
    cache = tmp_path / "cache"
    result = read_plex_plays(
        PlexPlaysSetup(
            "synthetic",
            "1",
            plex.client(),
            PlexPathMapper(str(tmp_path / "Music"), server_root),
        ),
        PlexPlaysStore(cache),
        owner="test",
        pause=0,
        sleep=lambda _seconds: None,
    )
    assert result["status"] == "read"
    name_token_account(cache, 1)
    sources = (PlexPlays(cache, "synthetic"),)
    for period, count in (("last_12_months", 1), ("all_time", 5)):
        assert reads.read_owned_played(factory, plays_sources=sources, period=period).plays == count
    years = reads.read_played_by_year(factory, plays_sources=sources, period="last_12_months")
    assert years.plays == 1
    assert years.undated == 0
    assert "3 plays in the selected library have no date." in years.note

    monkeypatch.setattr(FixedDate, "current", date(2027, 12, 12))
    empty_years = reads.read_played_by_year(factory, plays_sources=sources, period="last_12_months")
    empty_owned = reads.read_owned_played(factory, plays_sources=sources, period="last_12_months")
    assert empty_years.plays == empty_owned.plays == 0
    assert "No dated plays match" in empty_years.note
    assert "No dated plays match" in empty_owned.note
    assert "3 plays in the selected library have no date." in empty_years.note
    assert empty_owned.undated_plays == 3


def test_one_dated_copy_per_period_across_year_steps_and_styles(
    tmp_path: Path, monkeypatch
) -> None:
    from beatneat.domain.genre_marks import YearSpan

    factory, ids = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")
    copies = []

    def copy(self, _factory, _ids):
        copies.append(self.since)
        return {ids[0]: SimpleNamespace(total=5, years={2025: 2})}, None, ""

    monkeypatch.setattr(PlexPlays, "_plays", copy)
    monkeypatch.setattr(PlexPlays, "version", lambda self, _factory: self.since)
    for period in ("all_time", "last_12_months", "all_time"):
        for span in (None, YearSpan(1970, 1980), YearSpan(1980, 1990)):
            for level in ("family", "genre"):
                board = reads.read_owned_played(
                    factory, plays_sources=(source,), period=period, span=span, level=level
                )
                in_range = span is None or span.contains(1977)
                assert board.undated_plays == (3 if in_range else 0)
                assert board.plays == ((2 if period == "last_12_months" else 5) if in_range else 0)
                by_year = reads.read_played_by_year(
                    factory, plays_sources=(source,), period=period, span=span, level=level
                )
                assert by_year.plays == board.plays
        reads.read_series(factory, measure="plays", plays_sources=(source,))
    assert len(copies) == 2 and copies[0] is None and copies[1] is not None


def test_played_marks_keep_their_exact_cutoff_within_a_year(tmp_path: Path, monkeypatch) -> None:
    from beatneat.automation.genre_history_operations import GenreHistoryOperations

    factory, ids = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")

    def copy(self, _factory, _ids):
        picked = ids[:1] if self.since else ids[:3]
        return {record: SimpleNamespace(total=1, years={2025: 1}) for record in picked}, None, ""

    monkeypatch.setattr(PlexPlays, "_plays", copy)
    monkeypatch.setattr(PlexPlays, "version", lambda self, _factory: self.since)
    ops = GenreHistoryOperations(factory)
    monkeypatch.setattr(ops, "_sources", lambda *_args, **_kwargs: (source,))
    for period in ("all_time", "last_12_months"):
        board = ops.invoke("analytics.genres.owned_played", {"basis": "played", "period": period})
        assert board["by_year"]["cells"]
        for cell in board["by_year"]["cells"]:
            selected = ops.invoke("analytics.genres.select", {"marks": [cell["mark"]]})
            assert selected["total"] == cell["tracks"]


def test_played_marks_keep_the_chosen_account_and_omit_undated_sources(tmp_path, monkeypatch):
    from dataclasses import replace

    import pytest

    from beatneat.application.genre_history.cube import CubeRules
    from beatneat.domain.genre_marks import GenreMark

    factory, ids = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")

    class Undated:
        source = "jriver"
        label = "JRiver"

        def read(self, _factory, _ids):
            return SourcePlays({ids[0]: 10, ids[1]: 10})

    def copy(self, _factory, _ids):
        picked = {"one": ids[:1], "two": ids[1:2], "": ids[:2]}[self.account]
        return {record: SimpleNamespace(total=3, years={2025: 3}) for record in picked}, None, ""

    monkeypatch.setattr(PlexPlays, "_plays", copy)
    monkeypatch.setattr(PlexPlays, "version", lambda self, _factory: (self.account, self.since))
    for account, expected in (("one", ids[:1]), ("two", ids[1:2]), ("", ids[:2])):
        board = reads.read_played_by_year(
            factory,
            plays_sources=(replace(source, account=account), Undated()),
            period="last_12_months",
            rules=CubeRules((), "when_alone", "full", plays="highest"),
        )
        assert board.plays == 3 * len(expected)
        rock = next(cell for cell in board.cells if cell.key == "rock")
        mark = GenreMark.from_facet(rock.mark.facet())
        assert mark.plays_since and mark.plays == "highest"
        assert set(
            reads.played_tracks(factory, [mark], plays_sources=(source, Undated()))[
                mark.facet().value
            ]
        ) == set(expected)
    for invalid in (True, -1, "before yesterday", 2**64):
        with pytest.raises(ValueError):
            replace(mark, plays_since=invalid)
    with pytest.raises(ValueError):
        GenreMark("family", family="rock", plays_since=1)


def test_played_totals_count_distinct_tracks_with_or_without_release_details(tmp_path):
    from beatneat.application.genre_history.cube import CubeRules

    factory, ids = build_library(
        tmp_path,
        (
            Track("Example", None, "Test", "First", 1980, ("Pop", "Rock")),
            Track("Example", None, "Test", "Second", 1990, ("Rock",)),
        ),
    )

    class Source:
        source = "jriver"
        label = "JRiver"

        def read(self, _factory, _ids):
            return SourcePlays({ids[0]: 5})

    for period in (None, "all_time"):
        board = reads.read_owned_played(
            factory,
            period=period,
            plays_sources=(Source(),),
            rules=CubeRules((), "when_alone", "split"),
        )
        assert [(row.plays, row.played_tracks) for row in board.rows] == [(2.5, 1), (2.5, 1)]
        assert board.played_tracks == 1 and board.track_count == 2


def test_owned_documents_limit_release_year_rows_with_full_count(tmp_path, monkeypatch):
    from dataclasses import replace

    from beatneat.automation.genre_history_operations import GenreHistoryOperations

    factory, _ = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")
    monkeypatch.setattr(PlexPlays, "_plays", lambda *args: ({}, None, ""))
    monkeypatch.setattr(PlexPlays, "version", lambda *args: None)
    ops = GenreHistoryOperations(factory)
    monkeypatch.setattr(ops, "_sources", lambda *args, **kwargs: (source,))
    owned = reads.read_owned_played(factory, plays_sources=(source,), period="all_time")
    fields = tuple(replace(owned.release_years[0], key=f"Style {i}") for i in range(1234))
    monkeypatch.setattr(
        reads, "read_owned_played", lambda *args, **kwargs: replace(owned, release_years=fields)
    )
    for basis in ("original", "played"):
        board = ops.invoke("analytics.genres.owned_played", {"basis": basis, "period": "all_time"})
        assert len(board["release_years"]) == board["release_years_limit"] == 1000
        assert board["release_years_total"] == 1234
        assert [row["key"] for row in board["release_years"]] == [f.key for f in fields[:1000]]


def test_measure_genres_counts_the_window_periods_and_plays_in_a_synthetic_copy(
    tmp_path, monkeypatch
):
    from scripts import measure_genres

    factory, _ = build_library(tmp_path)
    monkeypatch.setattr(measure_genres, "factory_for", lambda *args, **kwargs: factory)
    cache = tmp_path / "synthetic"
    original = reads.read_owned_played
    requests = []

    def checked(*args, **kwargs):
        requests.append((kwargs.get("period"), kwargs["plays_sources"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(reads, "read_owned_played", checked)
    monkeypatch.setattr(
        PlexPlays,
        "_plays",
        lambda _source, _factory, ids: (
            {ids[0]: SimpleNamespace(total=2, years={2025: 1})},
            None,
            "",
        ),
    )
    options = SimpleNamespace(
        database=tmp_path / "copy",
        immutable=True,
        store=None,
        artist="Example",
        other="Another",
        checks=0,
        synthetic_plays=cache,
    )
    report = measure_genres.run(options)
    expected = (PlexPlays(cache, "synthetic-genre-history"),)
    assert set(requests) == {("all_time", expected), ("last_12_months", expected)}
    assert report["reads"]["owned_played"]["plays"] == 2
    assert report["reads"]["owned_last_12_months"]["plays"] == 1
    assert report["reads"]["owned_played"]["played_tracks"] == 1
    assert "warm" in report["reads"]["series_after_last_12_months"]


def test_year_step_uses_artist_and_album_columns_only_when_needed(tmp_path, monkeypatch):
    from beatneat.application.genre_history import cube
    from beatneat.domain.genre_marks import YearSpan

    factory, _ = build_library(tmp_path)
    whole, _ = reads.read_cube(factory)
    span = YearSpan(1970, 1980, "original")
    positions = [i for i, year in enumerate(whole.years("original")) if span.contains(year)]
    assert len(positions) >= 2
    columns = (
        "artist",
        "album",
        "album_title",
        "album_artist",
        "owner",
        "library_artist",
        "stored",
    )
    original = cube._take
    copied = []

    def project(indices, values):
        copied.extend(key for key in columns if values is getattr(whole, key))
        return original(indices, values)

    monkeypatch.setattr(cube, "_take", project)
    board = reads.read_owned_played(factory, span=span, period="all_time", plays_sources=())
    assert board.track_count == len(positions)
    assert not copied
    # A view using those columns next still gets exactly the same songs, in the same order.
    cut = whole.within(span)
    for key in columns:
        values = getattr(whole, key)
        if not values:
            continue
        expected = tuple(values[i] for i in positions)
        actual = getattr(cut, key)
        assert tuple(actual) == expected
        assert actual[-1] == expected[-1] and actual[::-1] == expected[::-1]
    assert reads.read_series(factory, span=span, measure="artists").cells

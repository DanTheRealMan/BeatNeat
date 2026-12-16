"""The folded "Other genres" of a series: its mark is exactly the folded genres' tracks.

Review finding 4 (T0995): the folded cell's value summed the folded genres, but its mark and
track count were the whole period (or the whole parent family), so Show N tracks opened tracks
already shown in the named genres.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CubeRules
from beatneat.application.genre_history.models import REST_KEY
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.domain.genre_marks import GenreMark

FULL = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "full")
SPLIT = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split")


def _tracks() -> tuple[Track, ...]:
    tracks: list[Track] = []
    # 1980s: Rock 5 (one with Jazz), Pop 4, Jazz 3 (one with Blues, one with Rock), Blues 1.
    for number in range(4):
        tracks.append(Track("Band A", None, "Rock One", f"Rock {number}", 1981, ("Rock",), number))
    for number in range(4):
        tracks.append(Track("Band B", None, "Pop One", f"Pop {number}", 1982, ("Pop",), number))
    tracks.append(Track("Band C", None, "Jazz One", "Jazz", 1983, ("Jazz",), 1))
    tracks.append(Track("Band C", None, "Jazz One", "Jazz Blues", 1983, ("Jazz", "Blues"), 2))
    tracks.append(Track("Band D", None, "Mixed", "Rock Jazz", 1984, ("Rock", "Jazz"), 1))
    # 1990s: one Pop track and one without a genre.
    tracks.append(Track("Band B", None, "Pop Two", "Pop 90", 1991, ("Pop",), 1))
    tracks.append(Track("Band E", None, "Nothing", "Untagged", 1992, (), 1))
    return tuple(tracks)


def _rest_cell(series: object, period: str) -> object:
    return next(
        cell
        for cell in series.cells  # type: ignore[attr-defined]
        if cell.key == REST_KEY and cell.period == period
    )


def test_the_folded_cell_opens_exactly_the_folded_genres_tracks(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, _tracks())
    series = reads.read_series(factory, level="genre", grain="decade", top=2, rules=FULL)
    named = [key for key in series.keys if key != REST_KEY]
    assert len(named) == 2 and REST_KEY in series.keys
    folded = _rest_cell(series, "1980")
    mark = folded.mark  # type: ignore[attr-defined]
    assert isinstance(mark, GenreMark) and mark.kind == "rest"
    # Jazz, Jazz+Blues and Rock+Jazz: three tracks, not the decade's eleven.
    assert folded.tracks == 3  # type: ignore[attr-defined]
    assert library_count(factory, [mark]) == 3
    # Counting each track fully, the value is the same count (a track with two folded genres
    # counts once, as Show N tracks opens it once).
    assert folded.value == 3  # type: ignore[attr-defined]
    # The 1990s fold the untagged track (No genre is not among the two largest).
    later = _rest_cell(series, "1990")
    assert later.tracks == library_count(factory, [later.mark]) == 1  # type: ignore[attr-defined]
    # Splitting a track between its genres, the value stays the folded genres' weights (Jazz 1,
    # Jazz and Blues 1/2 + 1/2, Rock and Jazz 1/2), and the mark still opens the same 3 tracks.
    split = _rest_cell(
        reads.read_series(factory, level="genre", grain="decade", top=2, rules=SPLIT), "1980"
    )
    assert split.value == 2.5  # type: ignore[attr-defined]
    assert split.tracks == library_count(factory, [split.mark]) == 3  # type: ignore[attr-defined]


def test_albums_and_artists_fold_exactly_too(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, _tracks())
    for measure in ("albums", "artists"):
        series = reads.read_series(factory, level="genre", grain="decade", measure=measure, top=2)
        for cell in series.cells:
            if cell.key == REST_KEY:
                assert cell.mark.kind == "rest", measure
                assert cell.tracks == library_count(factory, [cell.mark]), (measure, cell.period)


def test_only_the_first_families_get_their_own_series(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, _tracks())
    families = reads.read_series(factory, level="family", grain="decade", named_families=1)
    first = families.families[0].family_id
    assert families.keys == (first, REST_KEY)
    for cell in families.cells:
        if cell.key == REST_KEY:
            assert cell.mark.kind == "rest" and cell.mark.grouping == "family"
            assert cell.tracks == library_count(factory, [cell.mark])
    genres = reads.read_series(factory, level="genre", grain="decade", top=12, named_families=1)
    for key in genres.keys:
        if key != REST_KEY:
            place = next(row for row in reads.read_overview(factory).rows if row.genre == key)
            assert place.family == first, key
    for cell in genres.cells:
        if cell.key == REST_KEY:
            assert cell.tracks == library_count(factory, [cell.mark])


def test_a_rest_mark_round_trips_as_a_facet() -> None:
    mark = GenreMark("rest", grouping="genre", keys=("rock", "pop"), grain="decade", period="1980")
    assert GenreMark.from_facet(mark.facet()) == mark
    family = GenreMark(
        "rest", grouping="genre", family="rock", keys=("hard rock",), grain="year", period="1977"
    )
    assert GenreMark.from_facet(family.facet()) == family

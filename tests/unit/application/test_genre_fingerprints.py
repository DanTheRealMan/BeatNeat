from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES


@pytest.fixture
def library(tmp_path: Path):
    styles = {
        "Reference": [("Rock", "Pop"), ("Rock",)],
        "Echo": [("Rock", "Pop"), ("Rock",)] * 2,
        "Different": [("Jazz",)] * 3,
        "Outside": [("Christmas",)],
    }
    tracks = [
        Track(artist, None, "Synthetic", f"Track {index}", 2000, genres, number=index)
        for artist, values in styles.items()
        for index, genres in enumerate(values, 1)
    ]
    factory, _ = build_library(tmp_path, tracks)
    yield factory
    CUBES.clear()


def test_fingerprints_use_fixed_styles_and_actual_track_shares(library) -> None:
    split = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split")
    full = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "full")
    figure = reads.read_fingerprints(library, rules=split, genres=1)
    complete = reads.read_fingerprints(library, rules=full)
    assert {item.key for item in figure.spokes} == {"rock", "jazz", "pop"}
    assert figure.spokes == complete.spokes
    reference = next(row for row in figure.artists if row.artist.name == "Reference")
    counts = {
        spoke.key: share for spoke, share in zip(figure.spokes, reference.spoke_shares, strict=True)
    }
    assert counts["rock"] == 1.0
    assert counts["pop"] == 0.5
    assert reference.spoke_shares == next(
        row.spoke_shares for row in complete.artists if row.artist.name == "Reference"
    )
    assert library_count(library, [reference.artist.mark]) == reference.artist.tracks == 2


def test_fingerprints_rank_by_normalized_spoke_likeness(library) -> None:
    largest = reads.read_fingerprints(library)
    assert [row.artist.name for row in largest.artists] == [
        "Echo",
        "Different",
        "Reference",
        "Outside",
    ]
    reference = largest.artists[2].artist.key
    related = reads.read_fingerprints(library, similar_to=reference, sort="similarity")
    assert related.selected_artist == reference
    assert [row.artist.name for row in related.artists] == [
        "Reference",
        "Echo",
        "Different",
        "Outside",
    ]
    assert [row.likeness_pct for row in related.artists] == [None, 100.0, 0.0, None]
    assert related.likeness_explanation
    with pytest.raises(ValueError, match="artist"):
        reads.read_fingerprints(library, sort="similarity")


def test_shared_fingerprint_payload_includes_spokes_and_percentages(library) -> None:
    from beatneat.automation.genre_history_operations import GenreHistoryOperations

    operation = GenreHistoryOperations(library)
    first = operation.invoke("analytics.genres.fingerprints", {"artists": 4})
    anchor = first["artists"][2]["artist"]["key"]
    figure = operation.invoke(
        "analytics.genres.fingerprints", {"similar_to": anchor, "sort": "similarity"}
    )
    assert figure["spokes"] == first["spokes"]
    assert figure["selected_artist"] == anchor
    assert figure["artists"][1]["likeness_pct"] == 100.0
    assert figure["artists"][2]["likeness_pct"] == 0.0
    assert figure["artists"][3]["likeness_pct"] is None


def test_common_library_spokes_merge_variants_and_stay_fixed_across_filters(tmp_path):
    from beatneat.domain.analytics import AnalyticsFilters
    from beatneat.domain.genre_marks import YearSpan

    tracks = [
        Track("Wave", None, "Test", f"Track {i}", 1981, genres)
        for i, genres in enumerate((("Synth Pop", "Synth-pop"), ("Synthpop",), ("Synth-pop",)))
    ]
    for style in (
        "Punk",
        "New wave",
        "Grunge",
        "Classic rock",
        "Indie rock",
        "Dance",
        "Techno",
        "Disco",
        "Electronic",
        "R&B",
        "Hard rock",
        "Jazz",
        "Blues",
        "Funk",
        "Rock",
        "Pop",
        "Country",
        "Soul",
        "Reggae",
        "Folk",
        "Opera",
        "Classical",
        "Heavy metal",
        "House",
    ):
        tracks.extend(
            Track(style, None, "Test", style + str(n), 1990, (style,))
            for n in range(8 if style == "Punk" else 2)
        )
    factory, _ids = build_library(tmp_path, tracks)
    limited = reads.read_fingerprints(
        factory, filters=AnalyticsFilters(year_from=1980, year_to=1981)
    )
    whole = reads.read_fingerprints(factory)
    ranged = reads.read_fingerprints(factory, span=YearSpan(1981, 1981))
    assert len(whole.spokes) == 21
    assert whole.spokes == limited.spokes == ranged.spokes
    assert "punk" in {spoke.key for spoke in whole.spokes}
    synth = [
        i
        for i, spoke in enumerate(whole.spokes)
        if spoke.key.replace(" ", "").replace("-", "") == "synthpop"
    ]
    assert len(synth) == 1
    assert limited.artists[0].spoke_shares[synth[0]] == 1
    assert sum(limited.artists[0].spoke_shares) == 1


@pytest.mark.parametrize("count", [0, 1, 2, 8])
def test_only_styles_present_in_the_library_have_spokes(tmp_path, count):
    names = ("Punk", "New wave", "Pop", "Jazz", "Blues", "House", "Rock", "Heavy metal")[:count]
    tracks = [
        Track("Artist", None, "Test", str(i), 1990, (name,))
        for i, name in enumerate((*names, *("Christmas",) * 9))
    ]
    factory, _ = build_library(tmp_path, tracks)
    figure = reads.read_fingerprints(factory)
    assert len(figure.spokes) == count
    assert all(spoke.family != "other" for spoke in figure.spokes)
    order = {item.family_id: i for i, item in enumerate(figure.families)}
    positions = [(order[item.family], item.label.casefold()) for item in figure.spokes]
    assert positions == sorted(positions)
    assert figure.artists[0].outside_share == pytest.approx(9 / len(tracks))
    if count < 3:
        assert "too few for a shape" in figure.likeness_explanation

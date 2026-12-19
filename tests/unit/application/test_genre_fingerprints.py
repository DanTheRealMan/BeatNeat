from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.application.genre_history_support import (
    Track,
    add_tracks,
    build_library,
    library_count,
)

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


def test_fingerprints_rank_by_the_genres_two_artists_share(library) -> None:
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
    # Outside has no song on the wheel: no score, not 0.
    assert related.artists[3].outside_share == 1.0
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
    # No hip hop here: the classical styles have its place. Three spokes at most a family.
    assert whole.wheel_families == (
        "rock",
        "pop",
        "electronic",
        "soul",
        "jazz",
        "folk",
        "classical",
    )
    families = [spoke.family for spoke in whole.spokes]
    assert tuple(dict.fromkeys(families)) == whole.wheel_families
    assert {families.count(family) for family in families} == {2, 3}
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
    assert tuple(dict.fromkeys(item.family for item in figure.spokes)) == figure.wheel_families
    order = {family: i for i, family in enumerate(figure.wheel_families)}
    positions = [(order[item.family], item.label.casefold()) for item in figure.spokes]
    assert positions == sorted(positions)
    assert figure.artists[0].outside_share == pytest.approx(9 / len(tracks))
    if count < 3:
        assert "too few for a shape" in figure.likeness_explanation


# ---- the wheel's three styles a family ----------------------------------------------------
def _styles(artist: str, *genres: tuple[str, ...], album: str = "Album") -> list[Track]:
    return [
        Track(artist, None, album, f"{artist} {album} {n}", 1990, names, number=n)
        for n, names in enumerate(genres, 1)
    ]


@pytest.fixture
def many(tmp_path: Path):
    tracks = [
        *_styles("Plain", *[("Rock",)] * 9, ("Hard Rock",)),
        *_styles("Echo of Plain", *[("Rock",)] * 8),
        *_styles("Loud", *[("Hard Rock",)] * 4, *[("Punk",)] * 2),
        *_styles("Louder", *[("Hard Rock",)] * 3, *[("Punk",)] * 3, album="Third"),
        *_styles("Guitars", *[("Indie Rock",)] * 3, ("Grunge",)),
        *_styles("Cinema", *[("Soundtrack",)] * 9, ("Rock",)),
        *_styles("Others", ("Jazz",), ("Pop",), ("Reggae",)),
    ]
    factory, ids = build_library(tmp_path, tracks)
    yield factory, dict(zip([track.title for track in tracks], ids, strict=True))
    CUBES.clear()


def _row(figure, name: str):
    return next(row for row in figure.artists if row.artist.name == name)


def test_a_familys_own_name_is_no_spoke_while_it_has_three_styles(many) -> None:
    figure = reads.read_fingerprints(many[0])
    rock = [spoke.key for spoke in figure.spokes if spoke.family == "rock"]
    assert sorted(rock) == ["hard rock", "indie rock", "punk"]  # not Rock, the most common
    # Jazz and Pop have no three styles of their own here: their names keep their spoke.
    assert {"jazz", "pop"} <= {spoke.key for spoke in figure.spokes}


def test_songs_known_only_by_a_family_count_on_its_arc(many) -> None:
    figure = reads.read_fingerprints(many[0])
    plain = _row(figure, "Plain")
    arc = dict(zip(figure.wheel_families, plain.family_shares, strict=True))
    assert arc["rock"] == 1.0 and plain.outside_share == 0.0
    spokes = {
        spoke.key: share for spoke, share in zip(figure.spokes, plain.spoke_shares, strict=True)
    }
    assert spokes["hard rock"] == 0.1 and sum(spokes.values()) == pytest.approx(0.1)
    cinema = _row(figure, "Cinema")
    assert dict(zip(figure.wheel_families, cinema.family_shares, strict=True))["rock"] == 0.1


def test_likeness_separates_styles_and_is_half_for_a_shared_family_alone(many) -> None:
    factory, _ids = many

    def scores(name: str) -> dict[str, float | None]:
        anchor = _row(reads.read_fingerprints(factory), name).artist.key
        found = reads.read_fingerprints(factory, similar_to=anchor, sort="similarity")
        return {row.artist.name: row.likeness_pct for row in found.artists if row.likeness_pct}

    loud = scores("Loud")
    assert next(iter(loud)) == "Louder"
    assert loud["Louder"] == pytest.approx(50 + 50 * (1 / 2 + 1 / 3))
    assert loud["Guitars"] == 50.0  # the same family, no style in common
    assert loud["Plain"] == pytest.approx(55.0)
    # Two artists known only as Rock are half alike, not the same.
    assert scores("Echo of Plain")["Plain"] == 50.0


def test_an_artist_hardly_on_the_wheel_has_no_likeness() -> None:
    from beatneat.domain.genre_fingerprints import GenreShape, likeness_pct

    few = GenreShape({"rock": 1.0}, {"punk": 1.0}, 0.19)
    enough = GenreShape({"rock": 1.0}, {"punk": 1.0}, 0.2)
    assert likeness_pct(few, enough) is None and likeness_pct(enough, few) is None
    assert likeness_pct(enough, enough) == 100.0


# ---- pinned fingerprints and the search ----------------------------------------------------
def test_an_album_and_a_song_have_fingerprints_of_their_own(many) -> None:
    from beatneat.domain.genre_fingerprints import FingerprintPin

    factory, ids = many
    matches = reads.find_music(factory, "third")
    (album,) = matches.albums
    assert (album.title, album.artist, album.tracks) == ("Third", "Louder", 6)
    song = ids["Guitars Album 4"]
    figure = reads.read_fingerprints(
        factory,
        artists=1,
        pins=(
            FingerprintPin("album", album.key),
            FingerprintPin("artist", "loud"),
            FingerprintPin("song", str(song)),
            FingerprintPin("artist", "Nobody", "Nobody"),
        ),
    )
    assert [row.artist.name for row in figure.artists] == ["Cinema"]
    third, loud, guitars, nobody = figure.pinned
    assert (third.kind, third.artist.name, third.by, third.artist.tracks) == (
        "album",
        "Third",
        "Louder",
        6,
    )
    assert library_count(factory, [third.artist.mark]) == 6
    assert (loud.kind, loud.artist.name, loud.artist.tracks) == ("artist", "Loud", 6)
    assert guitars.artist.name == "Guitars" and guitars.song is not None
    assert guitars.song.title == "Guitars Album 4" and guitars.song.genres == ("Grunge",)
    # Grunge has no spoke here, so the song marks its family.
    assert guitars.song_spokes == () and guitars.song_families == ("rock",)
    assert nobody.artist.tracks == 0 and not any(nobody.spoke_shares)
    first = reads.read_fingerprints(
        factory, artists=1, pins=(FingerprintPin("song", str(ids["Loud Album 1"])),)
    ).pinned[0]
    assert [figure.spokes[i].key for i in first.song_spokes] == ["hard rock"]
    # A pinned fingerprint is compared as the others are.
    alike = reads.read_fingerprints(
        factory, pins=(FingerprintPin("album", album.key),), similar_to=album.key
    )
    assert _row(alike, "Louder").likeness_pct == 100.0


def test_the_search_finds_artists_albums_and_songs(many, tmp_path: Path) -> None:
    from beatneat.domain.genre_marks import YearSpan

    factory, ids = many
    found = reads.find_music(factory, "LOUD")
    assert [match.name for match in found.artists] == ["Loud", "Louder"]
    # An artist's name alone is no match for all the artist's albums and songs.
    assert found.albums == ()
    loud = {ids[title] for title in ids if title.startswith("Loud")}
    assert len(found.songs) == min(len(loud), reads.MUSIC_MATCHES)
    assert {song.track_id for song in found.songs} <= loud
    # Words may be shared between a title and its artist.
    both = reads.find_music(factory, "louder third")
    assert [album.title for album in both.albums] == ["Third"]
    (first, *_rest) = reads.find_music(factory, "louder third 1").songs
    assert (first.title, first.artist, first.album) == ("Louder Third 1", "Louder", "Third")
    assert reads.find_music(factory, "100%_nothing") == reads.find_music(factory, "  ")
    # Copies of one song on two albums are one answer.
    again = Track("Loud", None, "Best of", "Loud Album 1", 1995, ("Punk",))
    add_tracks(factory, tmp_path / "More", [again])
    copies = reads.find_music(factory, "loud album 1").songs
    assert [song.title for song in copies].count("Loud Album 1") == 1
    nothing = reads.find_music(factory, "loud", span=YearSpan(2001, 2005))
    assert (nothing.artists, nothing.albums, nothing.songs) == ((), (), ())


def test_the_search_reads_over_quotes_dashes_and_accents(many, tmp_path: Path) -> None:
    factory, _ids = many
    songs = [
        Track(
            "Guns", None, "Don\u2019t Look \u00c9LAN", "It\u2019s Over \u2013 Live", 1995, ("Punk",)
        ),
        Track("Beyonc\u00e9", None, "Plain", "Don't Stop", 1996, ("Punk",)),
    ]
    add_tracks(factory, tmp_path / "More", songs)
    for text in ("it's over", "it\u2019s over", "ITS OVER - live"):
        assert [song.title for song in reads.find_music(factory, text).songs] == [songs[0].title]
    for text in ("don't look", "\u00e9lan", "elan"):
        assert [album.title for album in reads.find_music(factory, text).albums] == [songs[0].album]
    assert [song.title for song in reads.find_music(factory, "don\u2019t stop").songs] == [
        "Don't Stop"
    ]
    assert [match.name for match in reads.find_music(factory, "beyonce").artists] == [
        "Beyonc\u00e9"
    ]
    assert reads.find_music(factory, "' \u2019").songs == ()


def test_a_song_without_an_artist_never_breaks_the_fingerprints(many, tmp_path: Path) -> None:
    from beatneat.domain.genre_fingerprints import FingerprintPin

    factory, _ids = many
    (nameless,) = add_tracks(
        factory, tmp_path / "More", [Track(None, None, None, "Nobody's Song", 1995, ("Punk",))]
    )
    # Choosing a song shows its artist: without one it is no answer.
    assert reads.find_music(factory, "nobody's").songs == ()
    pins = tuple(FingerprintPin("song", str(song)) for song in (nameless, 999_999))
    found = reads.read_fingerprints(factory, pins=pins)
    assert [row.artist.tracks for row in found.pinned] == [0, 0]
    assert len(found.artists) > 3

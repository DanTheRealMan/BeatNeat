"""0.9.8 (part K): read a pasted track list and pair its lines with an album's songs.

Pure functions: no files, no database. Synthetic names only.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.domain.track_list import (
    AlbumFieldValues,
    TrackListEntry,
    TrackListPair,
    TrackListPreviewRequest,
    TrackListSong,
    match_track_list,
    parse_track_list,
    positions,
    song_disc,
    track_total,
    track_totals,
)


def _rows(
    text: str, **options: bool | None
) -> list[tuple[int | None, str | None, str, int | None]]:
    parsed = parse_track_list(text, **options)  # type: ignore[arg-type]
    return [(e.number, e.artist, e.title, e.length_seconds) for e in parsed.entries]


def test_numbered_lines_with_lengths_in_every_common_form() -> None:
    text = "\n".join(
        [
            "1. Early Light",
            "02 - Night Drive 3:45",
            "3) Harbor Song (4:02)",
            "#4 Paper Moon [1:02:03]",
            "05\tSlow River\t2:10",
            "Track 6: Glass Garden",
        ]
    )
    assert _rows(text) == [
        (1, None, "Early Light", None),
        (2, None, "Night Drive", 225),
        (3, None, "Harbor Song", 242),
        (4, None, "Paper Moon", 3723),
        (5, None, "Slow River", 130),
        (6, None, "Glass Garden", None),
    ]


def test_lines_without_numbers_keep_a_leading_number_in_the_title() -> None:
    text = "99 Red Kites\nMorning Blue (3:01)\nHarbor"
    assert _rows(text) == [
        (None, None, "99 Red Kites", None),
        (None, None, "Morning Blue", 181),
        (None, None, "Harbor", None),
    ]


def test_a_list_numbered_by_spaces_alone_reads_its_numbers() -> None:
    assert _rows("01 Early Light\n02 Night Drive") == [
        (1, None, "Early Light", None),
        (2, None, "Night Drive", None),
    ]


def test_artists_are_read_when_every_line_has_one() -> None:
    text = "01 - River Band - Early Light 3:45\n02 - Juniper Vale \u2013 Night Drive"
    assert _rows(text) == [
        (1, "River Band", "Early Light", 225),
        (2, "Juniper Vale", "Night Drive", None),
    ]
    # One line without a dash: the dashes are part of the titles.
    mixed = "1. Night Drive - Live\n2. Harbor"
    assert _rows(mixed) == [(1, None, "Night Drive - Live", None), (2, None, "Harbor", None)]
    # The person can say which it is.
    assert _rows(mixed, artist_first=True)[0] == (1, "Night Drive", "Live", None)
    assert _rows(text, artist_first=False)[0] == (1, None, "River Band - Early Light", 225)


def test_headers_blank_lines_quotes_and_vinyl_sides() -> None:
    text = "\n".join(
        [
            "Tracklist",
            "",
            "Side A",
            'A1. "Early Light" \u2013 3:45',
            "A2 \u201cNight Drive\u201d",
            "Disc 2",
            "B1 Harbor",
        ]
    )
    parsed = parse_track_list(text)
    assert [(e.number, e.title, e.length_seconds) for e in parsed.entries] == [
        (None, "Early Light", 225),
        (None, "Night Drive", None),
        (None, "Harbor", None),
    ]
    assert parsed.skipped_lines == (1, 3, 6)


def test_disc_and_track_numbers_take_the_track_number() -> None:
    assert _rows("1-03 Early Light\n1-04 Night Drive") == [
        (3, None, "Early Light", None),
        (4, None, "Night Drive", None),
    ]


def test_bad_times_stay_in_the_title_and_long_lists_are_refused() -> None:
    assert _rows("1. Song 3:75") == [(1, None, "Song 3:75", None)]
    with pytest.raises(ValueError, match="256"):
        parse_track_list("\n".join(f"{n}. Song {n}" for n in range(1, 258)))
    with pytest.raises(ValueError, match="no track"):
        parse_track_list("Tracklist\n\n")


def test_track_total_is_the_highest_position() -> None:
    entries = parse_track_list("1. A\n2. B\n7. C").entries
    assert track_total(entries) == 7
    assert track_total(parse_track_list("A\nB\nC").entries) == 3


def _song(key: int, name: str, number: int | None = None, seconds: float | None = None, title=None):
    return TrackListSong(
        inventory_id=key,
        path=rf"M:\Music\Example Album\{name}",
        track_number=number,
        duration_seconds=seconds,
        title=title,
    )


def _pairs(entries, songs, chosen=None) -> dict[int, tuple[int | None, str | None]]:
    return {
        pair.inventory_id: (pair.line, pair.how)
        for pair in match_track_list(entries, songs, chosen or {})
    }


def test_titles_in_file_names_pair_first() -> None:
    entries = parse_track_list("1. Early Light\n2. Night Drive\n3. Harbor").entries
    songs = [
        _song(10, "Harbor.mp3"),
        _song(11, "02 - Night Drive.mp3"),
        _song(12, "untitled.mp3", title="Early Light"),
    ]
    assert _pairs(entries, songs) == {
        10: (3, "file_name"),
        11: (2, "file_name"),
        12: (1, "title"),
    }


def test_track_numbers_file_numbers_lengths_and_order() -> None:
    entries = parse_track_list("1. Jam 3:00\n2. Jam 5:00\n3. Jam 7:00\n4. Jam 9:00").entries
    songs = [
        _song(1, "a.mp3", number=2),
        _song(2, "gd77-05-08d1t01.flac"),
        _song(3, "x.mp3", seconds=541.4),
        _song(4, "y.mp3"),
    ]
    assert _pairs(entries, songs) == {
        1: (2, "track_number"),
        2: (1, "file_name"),
        3: (4, "length"),
        4: (3, "file_order"),
    }


def test_file_order_needs_as_many_songs_as_lines() -> None:
    entries = parse_track_list("Jam\nJam\nJam").entries
    songs = [_song(2, "b.mp3"), _song(1, "a.mp3")]
    assert _pairs(entries, songs) == {1: (None, None), 2: (None, None)}
    natural = [_song(3, "Track 10.mp3"), _song(2, "Track 9.mp3"), _song(1, "intro.mp3")]
    assert _pairs(parse_track_list("A\nB\nC").entries, natural) == {
        1: (1, "file_order"),
        2: (2, "file_order"),
        3: (3, "file_order"),
    }


def test_a_chosen_pair_wins_and_frees_the_rest() -> None:
    entries = parse_track_list("1. Early Light\n2. Night Drive").entries
    songs = [_song(1, "01 Early Light.mp3"), _song(2, "02 Night Drive.mp3")]
    assert _pairs(entries, songs, {1: 2, 2: None}) == {1: (2, "chosen"), 2: (None, "chosen")}
    assert _pairs(entries, songs, {1: 2}) == {1: (2, "chosen"), 2: (1, "file_order")}
    with pytest.raises(ValueError, match="once"):
        match_track_list(entries, songs, {1: 1, 2: 1})
    with pytest.raises(ValueError, match="line"):
        match_track_list(entries, songs, {1: 3})


def test_a_length_far_from_the_file_is_flagged() -> None:
    entries = parse_track_list("1. Early Light 3:00").entries
    (pair,) = match_track_list(entries, [_song(1, "01.mp3", number=1, seconds=250.0)], {})
    assert pair.length_differs is True
    (pair,) = match_track_list(entries, [_song(1, "01.mp3", number=1, seconds=182.6)], {})
    assert pair.length_differs is False


def test_the_request_takes_text_or_parsed_entries_but_not_both() -> None:
    track = {"inventory_id": 1, "path": r"M:\Music\a.mp3"}
    TrackListPreviewRequest.model_validate({"tracks": [track], "text": "1. A"})
    request = TrackListPreviewRequest.model_validate(
        {"tracks": [track], "entries": [{"title": "A", "number": 1, "length_seconds": 61}]}
    )
    assert request.entries == (TrackListEntry(title="A", number=1, length_seconds=61),)
    for bad in (
        {"tracks": [track]},
        {"tracks": [track], "text": "1. A", "entries": [{"title": "A"}]},
        {"tracks": [track], "entries": [{"title": "A"}], "artist_first": True},
        {"tracks": [track], "text": "A", "fields": []},
        {"tracks": [track, track], "text": "A"},
    ):
        with pytest.raises(ValidationError):
            TrackListPreviewRequest.model_validate(bad)
    with pytest.raises(ValidationError):
        AlbumFieldValues.model_validate({"date": "1999-13"})
    assert AlbumFieldValues.model_validate({"album": " Live at the Pier "}).album == (
        "Live at the Pier"
    )


def test_album_details_alone_need_no_field_of_the_lines() -> None:
    track = {"inventory_id": 1, "path": r"M:\Music\a.mp3"}
    request = TrackListPreviewRequest.model_validate(
        {"tracks": [track], "text": "A", "fields": [], "album_fields": {"disc_number": 2}}
    )
    assert request.fields == () and request.album_fields is not None
    assert request.album_fields.values() == {"disc_number": "2"}
    with pytest.raises(ValidationError):
        TrackListPreviewRequest.model_validate(
            {"tracks": [track], "text": "A", "fields": [], "album_fields": {"album": "  "}}
        )
    with pytest.raises(ValidationError):
        AlbumFieldValues.model_validate({"disc_number": 3, "disc_total": 2})


# -- review fixes (0.9.8 part K): discs, given numbers, taper numbers, artist suffixes ------


def _how(entries, songs) -> dict[str, tuple[int | None, str | None]]:
    by = {song.inventory_id: song for song in songs}
    return {
        by[pair.inventory_id].path.split("\\", 3)[-1]: (pair.line, pair.how)
        for pair in match_track_list(entries, songs, {})
    }


def _discs() -> list[TrackListSong]:
    return [
        TrackListSong(1, r"X:\Music\Pier Tapes\CD1\01.mp3"),
        TrackListSong(2, r"X:\Music\Pier Tapes\CD1\02.mp3"),
        TrackListSong(3, r"X:\Music\Pier Tapes\CD2\01.mp3"),
        TrackListSong(4, r"X:\Music\Pier Tapes\CD2\02.mp3"),
    ]


def test_disc_folders_pair_each_disc_with_its_own_lines() -> None:
    entries = parse_track_list("1-01 Alpha\n1-02 Beta\n2-01 Gamma\n2-02 Delta").entries
    assert [(e.disc, e.number) for e in entries] == [(1, 1), (1, 2), (2, 1), (2, 2)]
    assert _how(entries, _discs()) == {
        r"CD1\01.mp3": (1, "file_name"),
        r"CD1\02.mp3": (2, "file_name"),
        r"CD2\01.mp3": (3, "file_name"),
        r"CD2\02.mp3": (4, "file_name"),
    }
    assert track_totals(entries) == (2, 2, 2, 2) and track_total(entries) is None
    # Without numbers, the whole path decides the order: CD1 before CD2.
    plain = parse_track_list("Alpha\nBeta\nGamma\nDelta").entries
    assert [line for line, _how in _how(plain, _discs()).values()] == [1, 2, 3, 4]


def test_a_pair_never_crosses_a_disc() -> None:
    entries = parse_track_list("Disc 1\n1. Alpha\nDisc 2\n1. Gamma").entries
    assert [(e.disc, e.number) for e in entries] == [(1, 1), (2, 1)]
    songs = [
        TrackListSong(1, r"X:\Music\B\a.mp3", track_number=1, disc_number=2),
        TrackListSong(2, r"X:\Music\B\b.mp3", track_number=1, disc_number=1),
    ]
    assert {pair.inventory_id: pair.line for pair in match_track_list(entries, songs, {})} == {
        1: 2,
        2: 1,
    }
    # File order that would cross a disc pairs nothing.
    crossed = [TrackListSong(1, r"X:\Music\B\CD2\x.mp3"), TrackListSong(2, r"X:\Music\B\y.mp3")]
    later = parse_track_list("Disc 1\nAlpha\nBeta").entries
    assert [pair.line for pair in match_track_list(later, crossed, {})] == [None, None]
    # Unnumbered lines under headings count within their disc.
    counted = parse_track_list("Disc 1\nAlpha\nBeta\nDisc 2\nGamma").entries
    assert positions(counted) == (1, 2, 1) and track_totals(counted) == (2, 2, 1)


def test_the_song_disc_comes_from_its_number_folder_or_name() -> None:
    assert song_disc(TrackListSong(1, r"X:\Music\A\CD2\01.mp3", disc_number=3)) == 3
    assert song_disc(TrackListSong(1, r"X:\Music\A\Disc 2\01.mp3")) == 2
    assert song_disc(TrackListSong(1, r"X:\Music\A\cd02\01.mp3")) == 2
    assert song_disc(TrackListSong(1, r"X:\Music\A\2-03 Harbor.mp3")) == 2
    assert song_disc(TrackListSong(1, r"X:\Music\A\gd77-05-08d2t03.flac")) == 2
    assert song_disc(TrackListSong(1, r"X:\Music\CDs\03 Harbor.mp3")) is None


def test_only_numbers_the_lines_give_pair_by_number() -> None:
    entries = parse_track_list(
        "Juniper Vale - Harbor Hall 1999\nOpening\nSecond Song\nClosing"
    ).entries
    songs = [
        TrackListSong(11, r"X:\Music\Show\a.mp3", track_number=1),
        TrackListSong(12, r"X:\Music\Show\b.mp3", track_number=2),
        TrackListSong(13, r"X:\Music\Show\c.mp3", track_number=3),
    ]
    assert [pair.line for pair in match_track_list(entries, songs, {})] == [None, None, None]


def test_taper_and_three_digit_numbers_are_disc_and_track() -> None:
    for text in ("d1t01 - Opening\nd1t02 - Closing", "d1t01. Opening\nd1t02. Closing"):
        parsed = parse_track_list(text)
        assert not parsed.artist_first
        assert [(e.disc, e.number, e.artist, e.title) for e in parsed.entries] == [
            (1, 1, None, "Opening"),
            (1, 2, None, "Closing"),
        ]
    parsed = parse_track_list("101 Opening\n102 Closing\n201 Encore")
    assert [(e.disc, e.number) for e in parsed.entries] == [(1, 1), (1, 2), (2, 1)]
    assert track_totals(parsed.entries) == (2, 2, 1)
    assert [(e.disc, e.number) for e in parse_track_list("100 Opening\n101 Closing").entries] == [
        (None, 100),
        (None, 101),
    ]


def test_the_same_suffix_on_every_line_is_not_an_artist() -> None:
    assert not parse_track_list("1. Opening - Live\n2. Closing - Live").artist_first
    assert parse_track_list("Juniper Vale - Opening\nJuniper Vale - Closing").artist_first
    assert not parse_track_list("Opening - Live").artist_first


def test_a_later_disc_never_pairs_by_a_number_that_names_no_disc() -> None:
    # Only disc 2 is selected; the list is numbered 1 to 4 for the whole album.
    whole = parse_track_list("1. Alpha\n2. Beta\n3. Gamma\n4. Delta").entries
    disc_two = [
        TrackListSong(41, r"X:\Music\B\CD2\01.mp3", track_number=1),
        TrackListSong(42, r"X:\Music\B\CD2\02.mp3", track_number=2),
    ]
    pairs = match_track_list(whole, disc_two, {})
    assert [(pair.line, pair.why_unpaired) for pair in pairs] == [
        (None, "numbers_not_by_disc"),
        (None, "numbers_not_by_disc"),
    ]
    assert pairs[0].document()["why_unpaired"] == "numbers_not_by_disc"
    # The disc number tag counts as much as the folder; a title still pairs.
    tagged = [
        TrackListSong(41, r"X:\Music\B\01.mp3", track_number=1, disc_number=2, title="Gamma"),
        TrackListSong(42, r"X:\Music\B\02.mp3", track_number=2, disc_number=2),
    ]
    pairs = match_track_list(whole, tagged, {})
    assert [(pair.line, pair.how, pair.why_unpaired) for pair in pairs] == [
        (3, "title", None),
        (None, None, "numbers_not_by_disc"),
    ]
    # Disc 1 songs still pair by a number that names no disc: such a list starts with disc 1.
    disc_one = [
        TrackListSong(31, r"X:\Music\B\CD1\01.mp3", track_number=1),
        TrackListSong(32, r"X:\Music\B\CD1\02.mp3", track_number=2),
    ]
    assert [(pair.line, pair.how) for pair in match_track_list(whole, disc_one, {})] == [
        (1, "track_number"),
        (2, "track_number"),
    ]
    # Both discs, the second longer. By number, disc 2's tracks 3 and 4 would take lines 3 and
    # 4 (disc 2's first songs); they pair by path order after disc 1 instead.
    both = [
        TrackListSong(31, r"X:\Music\B\CD1\01.mp3", track_number=1),
        TrackListSong(32, r"X:\Music\B\CD1\02.mp3", track_number=2),
        *(TrackListSong(40 + n, rf"X:\Music\B\CD2\0{n}.mp3", track_number=n) for n in range(1, 5)),
    ]
    six = parse_track_list("\n".join(f"{n}. Song {n}" for n in range(1, 7))).entries
    assert [(pair.line, pair.how) for pair in match_track_list(six, both, {})] == [
        (1, "track_number"),
        (2, "track_number"),
        (3, "file_order"),
        (4, "file_order"),
        (5, "file_order"),
        (6, "file_order"),
    ]
    # With a line to spare, path order cannot run: disc 2 is left for the person.
    seven = parse_track_list("\n".join(f"{n}. Song {n}" for n in range(1, 8))).entries
    assert [pair.why_unpaired for pair in match_track_list(seven, both, {})] == [
        None,
        None,
        *["numbers_not_by_disc"] * 4,
    ]
    # A heading that names the disc lets its numbers pair.
    named = parse_track_list("Disc 2\n1. Gamma\n2. Delta").entries
    assert [(pair.line, pair.how) for pair in match_track_list(named, disc_two, {})] == [
        (1, "track_number"),
        (2, "track_number"),
    ]
    # As many lines as songs: path order still pairs them, and the person can choose.
    own = parse_track_list("1. Gamma\n2. Delta").entries
    assert [pair.how for pair in match_track_list(own, disc_two, {})] == ["file_order"] * 2
    assert match_track_list(whole, disc_two, {41: 3})[0] == TrackListPair(41, 3, "chosen")


def test_a_four_digit_number_from_1000_up_is_a_year_in_the_title() -> None:
    parsed = parse_track_list("1999 - Opening\n2001 - Closing")
    assert not parsed.artist_first
    assert [(e.number, e.artist, e.title) for e in parsed.entries] == [
        (None, None, "1999 - Opening"),
        (None, None, "2001 - Closing"),
    ]
    assert _rows("1. Intro\n1999 - Opening\n3. Closing") == [
        (1, None, "Intro", None),
        (None, None, "1999 - Opening", None),
        (3, None, "Closing", None),
    ]
    assert positions(parse_track_list("1. Intro\n1999 - Opening\n3. Closing").entries) == (1, 2, 3)
    assert _rows("1999. Opening\n2. Closing") == [
        (None, None, "1999. Opening", None),
        (2, None, "Closing", None),
    ]
    assert _rows("2001 Opening\n2002 Closing") == [
        (None, None, "2001 Opening", None),
        (None, None, "2002 Closing", None),
    ]
    assert _rows("1999\tOpening\t3:00\n2\tClosing") == [
        (None, None, "1999 - Opening", 180),
        (2, None, "Closing", None),
    ]
    # A number before a dash is never read as an artist, but the person can say it is one.
    assert not parse_track_list("1. 1999 - Opening\n2. 2001 - Closing").artist_first
    assert _rows("1999 - Opening\n2001 - Closing", artist_first=True)[0] == (
        None,
        "1999",
        "Opening",
        None,
    )
    # A leading-zero number is still a track number, and a weak one put back keeps its zeros.
    assert _rows("0012. Opening\n0013. Closing")[0][0] == 12
    assert _rows("007 Agents\nOther Song")[0] == (None, None, "007 Agents", None)

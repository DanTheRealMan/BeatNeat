"""0.7.86: the keywords of a representative cover search (domain/cover_keywords.py)."""

from __future__ import annotations

import pytest

from beatneat.domain.cover_keywords import (
    clean_cover_text,
    cover_keywords,
    significant_words,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ibiza Trance (Disc 2)", "Ibiza Trance"),
        ("OTR 2002-12-28 San Francisco, CA Disc 3", "OTR San Francisco CA"),
        ("Come To The Water - Volume II", "Come To The Water"),
        ("Hey Baby (Remastered 2009)", "Hey Baby"),
        ("Der Schreiber (Starecase Remix)", "Der Schreiber"),
        ("01 - Hush Little Baby", "Hush Little Baby"),
        ("Track 01", ""),
        ("Some Song feat. Another Act", "Some Song"),
        (
            "More Kids Fun" + chr(0x2236) + " Games, Songs & Sing-A-Longs",
            "More Kids Fun Games Songs & Sing-A-Longs",
        ),
        ("Best of www.example.com 1999", "Best of"),
        ("Epic", "Epic"),
        ("Volcano", "Volcano"),
    ],
)
def test_noise_is_removed_from_the_texts(text: str, expected: str) -> None:
    assert clean_cover_text(text) == expected


def test_stop_words_numbers_and_music_noise_are_not_keywords() -> None:
    assert significant_words("The Best of Volume 2") == ()
    assert significant_words("CRHP XI Musical Selections") == ("CRHP",)
    assert significant_words("57 Greatest Kids Songs") == ("Kids",)


def test_wedding_march_names_a_wedding_and_an_organ() -> None:
    keywords = cover_keywords(title="Wedding March", album="Wedding March, Processional")

    assert keywords.themes == ("wedding", "organ")
    assert keywords.queries[:2] == ("wedding", "pipe organ")
    assert "Wedding March Processional" in keywords.queries


def test_easter_and_christmas_titles_name_their_holiday() -> None:
    assert cover_keywords(album="Easter Party Music").queries[0] == "Easter eggs"
    christmas = cover_keywords(title="Silent Night", artist="The Hit Crew")
    assert christmas.themes == ("christmas",)
    assert christmas.queries == ("Christmas tree", "Silent Night")


def test_a_place_named_song_names_that_place() -> None:
    keywords = cover_keywords(
        title="San Antonio Rose",
        album="San Antonio Rose",
        artist="Bob Wills And His Texas Playboys",
    )

    assert keywords.places == ("San Antonio", "Texas")
    # The album's subjects first, the artist's name last.
    assert keywords.queries == ("red rose", "San Antonio", "San Antonio Rose", "Texas")


def test_a_bootleg_album_names_its_city_not_its_disc_or_date() -> None:
    keywords = cover_keywords(
        title="It Is What It Is", album="OTR 2002-12-28 San Francisco, CA Disc 3"
    )

    assert keywords.queries[0] == "San Francisco"
    assert all("2002" not in query and "Disc" not in query for query in keywords.queries)


def test_the_number_of_queries_is_bounded() -> None:
    keywords = cover_keywords(
        title="Silent Night in Paris", album="Easter in Texas and Ohio", max_queries=2
    )
    assert len(keywords.queries) == 2
    with pytest.raises(ValueError, match="1-8"):
        cover_keywords(title="x", max_queries=0)


def test_texts_without_subjects_give_their_own_words_or_nothing() -> None:
    assert cover_keywords(title="Track 01", album="Disc 1").queries == ()
    assert cover_keywords(album="Dirty Work 13", title="Starlito's Way").queries == (
        "Dirty Work",
        "Starlito's Way",
    )
    document = cover_keywords(album="Ibiza Trance (Disc 2)").document()
    assert document["places"] == ["Ibiza"] and document["themes"] == ["dance"]


def test_single_words_and_acronyms_are_no_search() -> None:
    """A live measurement: "CRHP" found the Canadian Register of Historic Places and
    "Happened" a 1934 film poster."""

    assert (
        cover_keywords(title="What's Happened to Me", album="CRHP XI Musical Selections").queries
        == ()
    )
    assert cover_keywords(title="Reach the World", album="Whereever I Go").queries == (
        "planet Earth",
        "Reach World",
    )
    assert cover_keywords(album="OTR San Francisco CA").queries == ("San Francisco",)

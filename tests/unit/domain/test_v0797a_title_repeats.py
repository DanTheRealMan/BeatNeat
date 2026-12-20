"""0.7.97 part A: ruling (dh), a title repeated inside one album or show is numbered
on its later copies (pure functions)."""

from __future__ import annotations

from beatneat.domain.title_repeats import (
    TitledTrack,
    number_repeats,
    numbered,
    repeat_key,
    split_number,
)


def test_a_suffix_is_recognised_and_folded() -> None:
    assert split_number("Saint Stephen (2)") == ("Saint Stephen", 2)
    assert split_number("Saint Stephen") == ("Saint Stephen", None)
    assert split_number("(2)") == ("(2)", None)
    assert split_number("Song (1)") == ("Song (1)", None)
    assert repeat_key("Jam (3)") == repeat_key("jam") == repeat_key("JAM!")
    assert numbered("Jam", 1) == "Jam" and numbered("Jam", 4) == "Jam (4)"


def test_the_later_copies_are_numbered_in_album_order() -> None:
    cornell = [
        TitledTrack("a", "Saint Stephen", track=9),
        TitledTrack("b", "Not Fade Away", track=10),
        TitledTrack("c", "Saint Stephen", track=11),
        TitledTrack("d", "Morning Dew", track=12),
    ]
    assert number_repeats(cornell) == {"c": "Saint Stephen (2)"}
    jams = [TitledTrack(index, "Jam", disc=1 + index // 3, track=index) for index in range(5)]
    assert number_repeats(jams) == {
        1: "Jam (2)",
        2: "Jam (3)",
        3: "Jam (4)",
        4: "Jam (5)",
    }


def test_fixed_tracks_hold_their_numbers() -> None:
    tracks = [
        TitledTrack("library", "Jam", track=9, fixed=True),
        TitledTrack("row-a", "Jam", track=2),
        TitledTrack("row-b", "Jam (2)", track=5),
    ]
    # The Library's track 9 keeps "Jam" (number 1): the rows take 2 and 3 in album order.
    assert number_repeats(tracks) == {"row-a": "Jam (2)", "row-b": "Jam (3)"}
    already = [TitledTrack("x", "Jam", track=1), TitledTrack("y", "Jam (2)", track=2)]
    assert number_repeats(already) == {}

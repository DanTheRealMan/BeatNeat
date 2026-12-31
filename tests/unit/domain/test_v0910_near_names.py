"""0.9.10: a typed name finds its artist in another spelling, or the names that look like it."""

from __future__ import annotations

import time

import pytest

from beatneat.domain.near_names import NameWords, NearNames, TypedName, could_be, plain_words

E_ACUTE = chr(0xE9)
HYPHEN = chr(0x2010)


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ("juniper vale", "Juniper Vale"),  # small letters
        ("  Juniper   Vale ", "Juniper Vale"),  # spaces
        ("Amelie Roux", f"Am{E_ACUTE}lie Roux"),  # accents, both ways
        (f"Am{E_ACUTE}lie Roux", "Amelie Roux"),
        ("The Glass Pines", "Glass Pines"),  # "The", both ways
        ("Glass Pines", "The Glass Pines"),
        ("Glass Pines, The", "The Glass Pines"),
        ("Wren & Wickett", "Wren and Wickett"),  # "&" and "and", both ways
        ("Wren and Wickett", "Wren & Wickett"),
        ("wickett", "Wren and Wickett"),  # a part of the name
        ("W R Pell", "W.R. Pell"),  # punctuation
        ("blink 99", f"Blink{HYPHEN}99"),
        ("ok/ko", "OKKO"),
    ],
)
def test_a_name_is_found_in_another_spelling(typed: str, name: str) -> None:
    assert NameWords.of([name]).has(TypedName.of(typed))


@pytest.mark.parametrize(
    ("typed", "name"),
    [("Santana", "Juniper Vale"), ("The Glass Pines", "Glass Pines of Oslo"), ("Art In", "Martin")],
)
def test_another_name_is_not_found(typed: str, name: str) -> None:
    assert not NameWords.of([name]).has(TypedName.of(typed))


def test_every_name_of_a_thing_counts_and_none_joins_two() -> None:
    names = NameWords.of(["Copper Kite", "Night Ferry"])
    assert names.has(TypedName.of("night ferry"))
    assert not names.has(TypedName.of("kite night"))


def test_a_name_of_signs_only_is_found_by_its_signs() -> None:
    assert NameWords.of(["!!!"]).has(TypedName.of("!!!"))
    assert not NameWords.of(["Juniper Vale"]).has(TypedName.of("!!!"))


def test_the_nearest_names_come_first_and_at_most_three() -> None:
    near = NearNames(["Juniper Vale", "Juniper Dale", "Jupiter Vale", "Juniper Vane", "Low Harbor"])
    found = near.of("Junper Vale")
    assert found[0] == "Juniper Vale" and len(found) == 3 and "Low Harbor" not in found


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ("Vale Juniper", "Juniper Vale"),
        ("Santanna", "Santana"),
        ("Carlos Santana Band", "Carlos Santana"),
        ("Santana, Juniper Vale", "Juniper Vale"),
    ],
)
def test_other_ways_to_miss_a_name(typed: str, name: str) -> None:
    assert NearNames(["Low Harbor", name]).of(typed) == (name,)


def test_nothing_alike_gives_nothing() -> None:
    near = NearNames(["Low Harbor", "Juniper Vale", ""])
    assert near.of("Santana") == () and near.of("") == () and near.of("?") == ()


def test_plain_words_keep_letters_of_other_alphabets() -> None:
    assert plain_words("Кино") == "кино"


def test_two_hundred_names_among_twenty_thousand_are_quick() -> None:
    names = [f"Artist {index:05d} of {index % 97}" for index in range(20_000)]
    started = time.perf_counter()
    near = NearNames(names)
    for index in range(200):
        near.of(f"Somebody {index} Else")
    assert time.perf_counter() - started < 20


def test_the_quick_look_never_drops_a_name_that_matches() -> None:
    names = [
        "The Peter Yarrow",
        "Peter-Yarrow",
        "AC/DC",
        "R.E.M.",
        "Simon & Vale",
        "Jüniper",
        "!!!",
    ]
    for typed in (
        "peter yarrow",
        "PeterYarrow",
        "ac dc",
        "REM",
        "Simon and Vale",
        "juniper",
        "!!!",
    ):
        name = TypedName.of(typed)
        for one in names:
            if NameWords.of([one]).has(name):
                assert could_be(one, name.longest), (typed, one)
    assert not could_be("Copper Kite", TypedName.of("Peter Yarrow").longest)

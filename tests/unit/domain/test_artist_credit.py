"""Featured-artist proposal policy tests."""

import pytest

from beatneat.domain.artist_credit import artist_credit_for_policy, primary_artist_credit


@pytest.mark.parametrize("separator", ("feat.", "feat", "ft.", "featuring"))
def test_primary_only_removes_a_featured_credit(separator: str) -> None:
    assert (
        artist_credit_for_policy(f"Primary Artist {separator} Guest Artist", "primary_only")
        == "Primary Artist"
    )


@pytest.mark.parametrize(
    ("style", "expected"),
    (
        ("feat.", "Primary Artist feat. Guest Artist"),
        ("featuring", "Primary Artist featuring Guest Artist"),
        ("ft.", "Primary Artist ft. Guest Artist"),
    ),
)
def test_include_featured_uses_configured_consistent_artist_tag_phrase(
    style: str, expected: str
) -> None:
    assert (
        artist_credit_for_policy("Primary Artist featuring Guest Artist", "include_featured", style)
        == expected
    )


def test_non_featured_collaboration_credit_is_preserved() -> None:
    assert artist_credit_for_policy("Artist One & Artist Two", "primary_only") == (
        "Artist One & Artist Two"
    )


@pytest.mark.parametrize(
    ("credit", "primary"),
    (
        ("Toby Keith Feat. Willie Nelson", "Toby Keith"),
        # U+2024 ONE DOT LEADER written for the dot of "Feat." (0.7.20).
        ("Sean Paul Feat\N{ONE DOT LEADER} Sasha", "Sean Paul"),
        (
            "Montell Jordan Feat\N{ONE DOT LEADER} Master P\N{ONE DOT LEADER} & "
            "Silkk 'The Shocker' Fiend",
            "Montell Jordan",
        ),
        ("Shaggy Feat Rikrok", "Shaggy"),
        ("Busta Rhymes ft. P. Diddy", "Busta Rhymes"),
        ("Santana featuring Rob Thomas", "Santana"),
        ("Toby Keith with Willie Nelson", "Toby Keith"),
    ),
)
def test_primary_artist_credit_drops_a_featured_or_with_guest(credit: str, primary: str) -> None:
    assert primary_artist_credit(credit) == primary


@pytest.mark.parametrize(
    "credit",
    ("Dr. Hook & The Medicine Show", "Hall & Oates", "Bobby Valentino", "Featurecast", "Withers"),
)
def test_primary_artist_credit_keeps_one_act(credit: str) -> None:
    assert primary_artist_credit(credit) == credit

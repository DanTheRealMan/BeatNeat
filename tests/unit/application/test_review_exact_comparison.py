"""Review compares the exact spelling that an approval would write."""

import pytest

from beatneat.application.metadata_comparison import describe_difference, difference_runs


@pytest.mark.parametrize(
    ("current", "proposed", "expected"),
    [
        (None, "", "same"),
        ("Example of Band", "Example of Band", "same"),
        ("Example Of Band", "Example of Band", "capitals"),
        ("Example\N{NO-BREAK SPACE}Band", "Example Band", "spaces"),
        ("Example Band ", "Example Band", "spaces"),
        ("Don\N{RIGHT SINGLE QUOTATION MARK}t Go", "Don't Go", "punctuation_style"),
        ("Soft\N{EN DASH}Light", "Soft-Light", "punctuation_style"),
        ("A\N{ONE DOT LEADER} B.", "A. B.", "look_alike"),
        ("Side A\N{RATIO} Track 1", "Side A: Track 1", "look_alike"),
        ("Sky\N{FRACTION SLASH}Sea", "Sky/Sea", "look_alike"),
        ("Soft\N{ZERO WIDTH SPACE}Light", "SoftLight", "invisible"),
        ("Cafe\N{COMBINING ACUTE ACCENT}", "Café", "unicode_form"),
        ("Soft Light", "Night Light", "changed"),
    ],
)
def test_review_describes_the_exact_difference(
    current: str | None, proposed: str | None, expected: str
) -> None:
    assert describe_difference(current, proposed) == expected


def test_diff_preserves_missing_and_replaced_characters() -> None:
    before, after = difference_runs("Band Of Rain ", "Band of Rain")
    assert "".join(text for text, _changed in before) == "Band Of Rain "
    assert "".join(text for text, _changed in after) == "Band of Rain"
    assert "".join(text for text, changed in before if changed) == "O "
    assert "".join(text for text, changed in after if changed) == "o"


def test_browser_comparison_carries_plain_spans_and_genre_lists() -> None:
    from beatneat.automation.browser_review.projection import comparison_field

    field = comparison_field("album_artist", "The Band Of Rain <i>", "The Band of Rain <i>")
    assert field["label"] == "Album artist"
    assert field["changes"] is True
    assert field["difference"] == "Capitals only"
    assert field["proposed_runs"] == (("The Band ", False), ("o", True), ("f Rain <i>", False))
    assert not comparison_field("genre", "Dream Pop;Ambient", "Dream Pop; Ambient")["changes"]

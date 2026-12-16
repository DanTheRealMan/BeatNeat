"""Shared display-equivalent metadata comparison behavior."""

import pytest

from beatneat.application.metadata_comparison import (
    kept_value_as_approved,
    lookalike_punctuation_differs,
    metadata_values_differ,
    metadata_write_differs,
    repair_lookalike_punctuation,
)


def test_display_equivalent_metadata_does_not_create_false_change() -> None:
    assert not metadata_values_differ("Bonnie Raitt", "  bonnie\u200b raitt ")
    assert not metadata_values_differ(
        "I can\N{RIGHT SINGLE QUOTATION MARK}t make you love me",
        "I CAN'T MAKE YOU LOVE ME",
    )
    assert not metadata_values_differ("Artist — Album", "artist - album")
    assert not metadata_values_differ("Artist\N{NON-BREAKING HYPHEN}Album", "artist-album")
    assert not metadata_values_differ(
        "Rock \N{RIGHT SINGLE QUOTATION MARK}n\N{RIGHT SINGLE QUOTATION MARK} Roll",
        "rock 'n' roll",
    )


def test_visible_metadata_difference_remains_a_change() -> None:
    assert metadata_values_differ("Original Album", "Greatest Hits")


# ---- 0.7.20: filename-safe look-alike punctuation --------------------------------------------

_DOT = "\N{ONE DOT LEADER}"
_RATIO = "\N{RATIO}"


@pytest.mark.parametrize(
    ("stored", "repaired"),
    [
        (f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr."),
        (f"Sounds Of The Sixties{_RATIO} 1965", "Sounds Of The Sixties: 1965"),
        (
            "Peace On Earth \N{FRACTION SLASH} Little Drummer Boy",
            "Peace On Earth / Little Drummer Boy",
        ),
        ("Either\N{DIVISION SLASH}Or", "Either/Or"),
        ("\N{ASTERISK OPERATOR}NSYNC", "*NSYNC"),
        ("Where Is The Love\N{FULLWIDTH QUESTION MARK}", "Where Is The Love?"),
        ("Artist \N{LATIN LETTER DENTAL CLICK} Title", "Artist | Title"),
        ("Back\N{REVERSE SOLIDUS OPERATOR}Slash", "Back\\Slash"),
    ],
)
def test_lookalike_punctuation_is_repaired_to_the_real_character(
    stored: str, repaired: str
) -> None:
    assert repair_lookalike_punctuation(stored) == repaired
    # Identity still treats both spellings as one value.
    assert not metadata_values_differ(stored, repaired)


@pytest.mark.parametrize(
    "value",
    [
        "Wait For It\N{HORIZONTAL ELLIPSIS}",
        "Don\N{RIGHT SINGLE QUOTATION MARK}t Stop",
        "blink\N{HYPHEN}182",
        "Side A \N{EN DASH} Side B",
        # A dental click touching a letter is the letter, not a pipe.
        "\N{LATIN LETTER DENTAL CLICK}Xam",
        # The fullwidth question mark belongs to CJK text.
        "\N{HIRAGANA LETTER NA}\N{HIRAGANA LETTER ZE}\N{FULLWIDTH QUESTION MARK}",
        "Plain Title",
    ],
)
def test_real_characters_and_letters_are_never_replaced(value: str) -> None:
    assert repair_lookalike_punctuation(value) == value


def test_a_lookalike_only_difference_is_a_write_but_not_a_visible_change() -> None:
    current, proposed = f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr."
    assert not metadata_values_differ(current, proposed)
    assert lookalike_punctuation_differs(current, proposed)
    assert metadata_write_differs(current, proposed)
    # Case is not visible; the look-alike still makes the write.
    assert lookalike_punctuation_differs(f"Album{_RATIO} Title", "album: title")


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # The proposal carries the look-alike too (a kept value): nothing to fix.
        (f"Sammy Davis Jr{_DOT}", f"Sammy Davis Jr{_DOT}"),
        # The real character replaced by a look-alike is not a repair.
        ("Sammy Davis Jr.", f"Sammy Davis Jr{_DOT}"),
        # Already real on both sides.
        ("Sammy Davis Jr.", "Sammy Davis Jr."),
    ],
)
def test_no_lookalike_write_without_a_repair(current: str, proposed: str) -> None:
    assert not lookalike_punctuation_differs(current, proposed)
    assert not metadata_write_differs(current, proposed)


def test_a_missing_value_is_never_a_lookalike_repair() -> None:
    assert not lookalike_punctuation_differs(None, "Sammy Davis Jr.")
    assert not lookalike_punctuation_differs(f"Sammy Davis Jr{_DOT}", None)


def test_a_visible_change_with_a_lookalike_is_an_ordinary_change() -> None:
    current, proposed = f"Sammy Davis Jr{_DOT}", "Sammy Davis, Jr."
    assert metadata_values_differ(current, proposed)
    assert not lookalike_punctuation_differs(current, proposed)
    assert metadata_write_differs(current, proposed)


def test_a_keep_current_lock_writes_the_value_as_the_approval_spelled_it() -> None:
    current = f"Sammy Davis Jr{_DOT}"
    # The approval recorded the kept value repaired: the lock writes the approved spelling.
    assert kept_value_as_approved(current, "Sammy Davis Jr.") == "Sammy Davis Jr."
    # Any other approved value is not the kept one: the lock writes the current value.
    assert kept_value_as_approved(current, "Sammy Davis, Jr.") == current
    assert kept_value_as_approved(current, current) == current
    assert kept_value_as_approved(None, "Sammy Davis Jr.") is None


def test_ascii_display_comparison_skips_unicode_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import beatneat.application.metadata_comparison as comparison

    def unexpected_normalization(*_args: object) -> str:
        raise AssertionError("ASCII comparison does not need Unicode normalization")

    class UnexpectedUnicode:
        normalize = staticmethod(unexpected_normalization)

    monkeypatch.setattr(comparison, "unicodedata", UnexpectedUnicode)
    ascii_controls = "".join(chr(code) for code in (*range(32), 127))
    assert not metadata_values_differ(f"Artist{ascii_controls}Track", "  artist track  ")
    assert metadata_write_differs("One", "Two")
    assert not metadata_write_differs("A-b", "a-B")

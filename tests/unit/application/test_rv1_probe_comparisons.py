"""Review probes (0.8.65, Review comparisons): one rule for "this field changes", the labels,
the file-name agreement and the date rule. Invented names only; no I/O."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application.metadata_comparison import describe_difference
from beatneat.application.proposal_quality import assess_filename_proposal
from beatneat.application.review_facets import BITS, changed_field_bits, changes_text
from beatneat.application.review_rows import (
    REVIEW_FIELD_LABELS,
    review_field_pairs,
    review_item_can_approve_in_bulk,
    review_item_has_metadata_changes,
    review_values_differ,
)
from beatneat.automation.browser_review.projection import comparison_field, row_facts
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.library import CURRENT_METADATA_INSPECTION_VERSION
from beatneat.domain.naming import place_rendered_mp3_path
from beatneat.domain.review_dates import keep_finer_date


def _item(**values: object) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=1,
        path="C:/Music/track.mp3",
        current_title="Wind on Glass",
        current_artist="The Glass Harbor",
        current_album="Small Hours",
        current_album_artist="The Glass Harbor",
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id="candidate",
        proposed_title="Wind on Glass",
        proposed_artist="The Glass Harbor",
        proposed_album="Small Hours",
        confidence_score=0.97,
        candidate_count=1,
        review_state="required",
        provider="acoustid+musicbrainz",
        reason="Synthetic proposal with original-album verification v18",
        current_artwork_count=1,
        metadata_inspection_version=CURRENT_METADATA_INSPECTION_VERSION,
    )
    return replace(item, **values)  # type: ignore[arg-type]


# -- one rule everywhere -------------------------------------------------------------------------

_HIDDEN_BEFORE = [
    ("current_title", "proposed_title", "Wind Of Glass", "Wind of Glass", "title"),
    ("current_artist", "proposed_artist", "The Glass  Harbor", "The Glass Harbor", "artist"),
    (
        "current_album",
        "proposed_album",
        "Don\N{RIGHT SINGLE QUOTATION MARK}t Go",
        "Don't Go",
        "album",
    ),
]


@pytest.mark.parametrize(("now", "new", "before", "after", "facet"), _HIDDEN_BEFORE)
def test_the_queue_flags_the_same_fields_as_the_card(
    now: str, new: str, before: str, after: str, facet: str
) -> None:
    """The card, the hover card and the row's change state call these changes. The queue's
    Changes column and its Changes filters come from ``changed_field_bits``."""

    item = _item(**{now: before, new: after})
    assert review_values_differ(before, after)
    assert review_item_has_metadata_changes(item)
    mask = changed_field_bits(item)
    assert mask & 1 << BITS[f"change:{facet}"], changes_text(mask, "none")
    assert review_item_can_approve_in_bulk(item)
    rendered = row_facts(
        replace(item, review_state="approved"),
        path_kind="none",
        confidence_routing="score",
        confidence_threshold=95,
    )
    label = REVIEW_FIELD_LABELS[facet]
    assert rendered.has_changes and rendered.state_word == "Approved"
    assert label in changes_text(rendered.mask, "none")
    assert comparison_field(facet, before, after)["changes"]


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"proposed_album_artist": "The glass harbor"}, "album_artist"),
        ({"proposed_positions": (1, 10, None, None)}, "track"),
        ({"proposed_positions": (None, None, 2, 3)}, "disc"),
        ({"current_date": "1987-11-01", "cleared_fields": ("date",)}, "date"),
    ],
)
def test_release_fields_and_known_clears_match_the_queue_and_browser(
    values: dict[str, object], field: str
) -> None:
    item = _item(**values)
    mask = changed_field_bits(item)
    assert review_item_has_metadata_changes(item)
    assert mask == 1 << BITS[f"change:{field}"]
    label = REVIEW_FIELD_LABELS[field]
    assert changes_text(mask, "none") == label
    before, after = next(
        (before, after) for name, before, after in review_field_pairs(item) if name == field
    )
    assert comparison_field(field, before, after or "")["changes"]


def test_the_browser_row_names_the_change_it_says_is_ready() -> None:
    """Review in a browser: a row whose state reads "Ready · Metadata Changes" must name the
    changed field in its Changes column and match the Changes filter."""

    item = _item(current_title="Wind On Glass")
    facts = row_facts(item, path_kind="none", confidence_routing="score", confidence_threshold=95)
    assert facts.has_changes and facts.state_word == "Ready · Metadata Changes"
    assert changes_text(facts.mask, "none") != "No changes"


# -- labels --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed", "wrong_label"),
    [
        # Another spelling, not other capitals: casefold writes the sharp s as "ss".
        ("Stra\N{LATIN SMALL LETTER SHARP S}e der Lieder", "Strasse der Lieder", "capitals"),
        # A visible sign becomes a digit or letters: compatibility forms are not invisible.
        ("Room 5\N{SUPERSCRIPT TWO}", "Room 52", "unicode_form"),
        ("N\N{MASCULINE ORDINAL INDICATOR} 1", "No 1", "unicode_form"),
    ],
)
def test_a_visible_spelling_change_is_not_labelled_as_style_only(
    current: str, proposed: str, wrong_label: str
) -> None:
    assert describe_difference(current, proposed) != wrong_label


# -- "File name disagrees" -----------------------------------------------------------------------


def test_a_title_track_file_still_disagrees_with_another_song_of_the_album() -> None:
    """ "Artist - Title" where the song is the album's title track is the commonest file name
    that equals "Artist - Album". Research that proposes ANOTHER song of that album is exactly
    the wrong identification the state exists to show."""

    assessment = assess_filename_proposal(
        Path("The Glass Harbor - Small Hours.mp3"),
        title="Wind on Glass",
        artist="The Glass Harbor",
        album="Small Hours",
    )
    assert not assessment.agrees


def test_an_artist_named_file_still_disagrees_with_another_act_on_an_album_of_that_name() -> None:
    """ "Artist - 07 - Title": a proposal by another act (a cover on a tribute album named after
    the artist) must not agree only because its album equals the file name's first part."""

    assessment = assess_filename_proposal(
        Path("The Glass Harbor - 07 - Wind on Glass.mp3"),
        title="Wind on Glass",
        artist="Tallow Choir",
        album="The Glass Harbor",
    )
    assert not assessment.agrees


# -- file names ----------------------------------------------------------------------------------


def test_a_file_is_not_moved_only_for_a_folder_apostrophe() -> None:
    """Never rename only for apostrophe style: the same holds for the folders in the path."""

    current = PureWindowsPath(
        "The Asters/Don\N{RIGHT SINGLE QUOTATION MARK}t Leave/01 - Small Hours.mp3"
    )
    rendered = PureWindowsPath("The Asters/Don't Leave/01 - Small Hours.mp3")
    assert place_rendered_mp3_path(current_relative_path=current, rendered_path=rendered) == current


# -- dates ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "current",
    [
        # What the tag reader returns for a date frame that also holds a time.
        "1987-11-01 12:00:00",
        "1987-11-01T12:00:00",
        # A month known, the day written as 00.
        "1987-11-00",
    ],
)
def test_a_fuller_date_in_another_notation_is_not_cut_to_the_year(current: str) -> None:
    assert keep_finer_date(current, "1987") != "1987"


@pytest.mark.parametrize(
    ("current", "proposed"),
    [("Don't Go", "Don\N{RIGHT SINGLE QUOTATION MARK}t Go"), ("Two  Words", "Two Words")],
)
def test_display_only_album_spelling_never_holds_the_move(current: str, proposed: str) -> None:
    from beatneat.application.field_policies import decision_for
    from beatneat.config import UserSettings

    decision = decision_for(
        UserSettings(field_policy_date="never_change"),
        {"album": current, "date": "1987"},
        {"album": proposed, "date": "1988"},
        None,
    )
    assert decision.kept_fields == {"date"}
    assert decision.hold is None

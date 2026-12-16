"""Review probes (0.8.65, Review comparisons): the desktop's queue rows against the card's rule.

The card, the hover card, the row's change state and Review in a browser call a change in
capitals, spaces or punctuation style a change. The desktop's queue index decides the State and
Changes columns, the state chips and which approved rows the Apply bar writes. No window.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.unit.application.test_rv1_probe_comparisons import _item

from beatneat.application.review_rows import review_item_has_metadata_changes
from beatneat.automation.browser_review.projection import row_facts
from beatneat.config import UserSettings
from beatneat.ui.review_queue_index import (
    CHANGES_COLUMN,
    STATE_COLUMN,
    build_review_queue_index,
)

_SETTINGS = UserSettings(path_update_mode="keep_current")
_CASES = [
    ("current_title", "Wind On Glass"),
    ("current_artist", "The Glass  Harbor"),
    ("current_album", "Small\N{NO-BREAK SPACE}Hours"),
]


def _cells(index: object, position: int) -> tuple[str, ...]:
    texts, _tone, _keys = index.cells[position]  # type: ignore[attr-defined]
    return tuple(texts)


@pytest.mark.parametrize(("field", "current"), _CASES)
def test_a_waiting_row_with_only_a_spelling_change_is_not_shown_as_up_to_date(
    field: str, current: str
) -> None:
    item = _item(**{field: current}, effective_change_state="metadata_changes")
    assert review_item_has_metadata_changes(item)
    index = build_review_queue_index([item], settings=_SETTINGS, roots=())
    browser = row_facts(item, path_kind="none", confidence_routing="score", confidence_threshold=95)
    texts = _cells(index, 0)
    # The same row in Review in a browser reads "Ready · Metadata Changes".
    assert texts[STATE_COLUMN] == browser.state_word
    assert texts[CHANGES_COLUMN] != "No changes"


@pytest.mark.parametrize(("field", "current"), _CASES)
def test_an_approved_spelling_change_waits_for_apply(field: str, current: str) -> None:
    """Approved and not written: the Apply bar counts it and Apply writes it. A row left out
    here reads "No Changes" (Up to date) and the next Apply never writes what was approved."""

    item = replace(
        _item(**{field: current}, effective_change_state="metadata_changes"),
        review_state="approved",
        candidate_status="selected",
    )
    index = build_review_queue_index([item], settings=_SETTINGS, roots=())
    assert index.awaits_apply == [True]
    assert _cells(index, 0)[STATE_COLUMN] == "Approved"

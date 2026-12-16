"""Review probes (0.8.65, Review comparisons): the card's comparison rows. Offscreen widgets."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtGui import Qt as QtText
from PySide6.QtWidgets import QGridLayout, QWidget

from beatneat.ui.review_comparison_label import ReviewComparisonLabel
from beatneat.ui.review_fields_controller import (
    NOW_COLUMN,
    PROPOSED_COLUMN,
    ReviewFieldsController,
)


def _pair(qtbot: Any, current: str, proposed: str) -> tuple[Any, Any, QWidget]:
    row = QWidget()
    qtbot.addWidget(row)
    layout = QGridLayout(row)
    now = ReviewComparisonLabel(current)
    new = ReviewComparisonLabel(proposed)
    layout.addWidget(now, 0, NOW_COLUMN)
    layout.addWidget(new, 0, PROPOSED_COLUMN)
    ReviewFieldsController.set_comparison_pair_changed(
        new, changed=current != proposed, values=(current, proposed)
    )
    return now, new, row


@pytest.mark.parametrize(
    "current",
    ["Don't Stop", "Salt & Stone", 'The "Quiet" Hour'],
)
def test_the_current_value_tooltip_reads_as_the_value(qtbot: Any, current: str) -> None:
    """A tooltip is drawn as rich text only when Qt takes it for rich text. Escaped text that
    Qt draws as plain text shows its entities ("Don&#x27;t Stop") to the owner."""

    now, _new, _row = _pair(qtbot, current, current + " (Remaster)")
    tip = now.toolTip()
    assert tip == current or QtText.mightBeRichText(tip), tip

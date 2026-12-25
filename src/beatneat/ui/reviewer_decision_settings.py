"""Settings rows for the durable reviewer decisions in Full Auto and research.

Settings > Library (Full Auto), the durable reviewer decisions
(``review.decisions.record``, ``review.keep``):

* Reviewer decisions in Full Auto (``reviewer_decisions_in_full_auto``): a keep or a hold is left
  as it is, a candidate or values decision becomes the track's manual approval and is written as
  it stands, a written decision is not written again;
* Stale decisions (``reviewer_decision_stale_route``, which replaced the older
  ``reviewer_decision_stale_holds``): a decision that no longer fits lets the track take Full
  Auto's ordinary route (default), the same with attention, or holds it for the reviewer;
* Pending decisions (``reviewer_decision_pending_attention``): a decision whose release
  research has not offered yet is an attention item;
* Reviewed covers from decisions (``reviewer_decision_covers_in_full_auto``): a track's cover
  decision is its Full Auto artwork choice when the batch names none;
* Research after a decision (``reviewer_decisions_close_research``): new research does not send
  a kept track, or a written decision the file still carries, back to Review, and Library
  processing does not research such a track again (off: such a track is researched and reviewed
  again).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout

from beatneat.config import UserSettings
from beatneat.ui.logic_settings import (
    PENDING_ATTENTION_ROW,
    SETTING_DETAILS,
    STALE_ROUTE_ROW,
)
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox


class ReviewerDecisionSettingsGroup:
    """Settings > Library: how the reviewer decisions govern Full Auto and research (on)."""

    def __init__(self, settings: UserSettings) -> None:
        self.in_full_auto = WrappingCheckBox("Full Auto follows reviewer decisions")
        self.in_full_auto.setObjectName("reviewerDecisionsInFullAutoCheckBox")
        self.in_full_auto.setAccessibleName(
            "Full Auto follows each track's recorded reviewer decision"
        )
        self.in_full_auto.setToolTip(
            "On by default. A track's recorded Review decision governs Full Auto. A kept "
            "track is settled as reviewed. A held track stays as it is."
        )
        set_search_terms(
            self.in_full_auto,
            "reviewer decision",
            "keep decision",
            "hold decision",
            "durable decision",
        )
        # 0.7.71: a stale decision does not hold the track by default.
        self.stale_route = QComboBox()
        self.stale_route.setObjectName("reviewerDecisionStaleRouteComboBox")
        self.stale_route.setAccessibleName(
            "What Full Auto does with a track whose reviewer decision no longer fits"
        )
        for label, value in (
            ("Take the ordinary route", "ordinary"),
            ("Take the ordinary route and flag it", "ordinary_attention"),
            ("Hold the track", "hold"),
        ):
            self.stale_route.addItem(label, value)
        self.stale_route.setToolTip(SETTING_DETAILS["reviewer_decision_stale_route"])
        set_search_terms(self.stale_route, "stale decision", "decision no longer fits")
        self.pending_attention = WrappingCheckBox("Flag a decision research has not caught up with")
        self.pending_attention.setObjectName("reviewerDecisionPendingAttentionCheckBox")
        self.pending_attention.setAccessibleName(
            "A track whose decided release research has not offered yet requires attention"
        )
        self.pending_attention.setToolTip(SETTING_DETAILS["reviewer_decision_pending_attention"])
        set_search_terms(self.pending_attention, "pending decision", "incomplete research")
        self.covers = WrappingCheckBox("Use a track's cover decision in Full Auto")
        self.covers.setObjectName("reviewerDecisionCoversInFullAutoCheckBox")
        self.covers.setAccessibleName(
            "A track's reviewed cover decision is its Full Auto artwork choice"
        )
        self.covers.setToolTip(
            "On by default. A cover decision (an image named by its URL and SHA-256, an image "
            "file, or keep the current cover) is the track's artwork choice when a Full Auto "
            "batch names none; the preview's confirmation binds it like any artwork choice. "
            "Off: only the batch's own artwork choices count."
        )
        set_search_terms(self.covers, "cover decision", "reviewed cover decision")
        self.close_research = WrappingCheckBox("New research does not reopen a decided track")
        self.close_research.setObjectName("reviewerDecisionsCloseResearchCheckBox")
        self.close_research.setAccessibleName(
            "New research does not send a kept or written track back to Review"
        )
        self.close_research.setToolTip(
            "On by default. When research runs again for a track you kept, or whose decision "
            "is written and still in the file, its new proposals are closed instead of sending "
            "the track back to Review, and Library processing does not research it again while "
            "the file is unchanged; a decision that no longer fits is marked stale. Off: such a "
            "track is researched again and its new proposals are reviewed again. Recording a "
            "keep closes the track's row either way."
        )
        set_search_terms(self.close_research, "research again", "reopen review", "rereview")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Reviewer decisions", self.in_full_auto)
        form.addRow(
            field_caption("reviewer_decision_stale_route", STALE_ROUTE_ROW), self.stale_route
        )
        form.addRow(PENDING_ATTENTION_ROW, self.pending_attention)
        form.addRow("Cover decisions", self.covers)
        form.addRow("Research after a decision", self.close_research)

    def set_values(self, settings: UserSettings) -> None:
        self.in_full_auto.setChecked(settings.reviewer_decisions_in_full_auto)
        self.stale_route.setCurrentIndex(
            max(self.stale_route.findData(settings.reviewer_decision_stale_route), 0)
        )
        self.pending_attention.setChecked(settings.reviewer_decision_pending_attention)
        self.covers.setChecked(settings.reviewer_decision_covers_in_full_auto)
        self.close_research.setChecked(settings.reviewer_decisions_close_research)

    def values(self) -> dict[str, Any]:
        return {
            "reviewer_decisions_in_full_auto": self.in_full_auto.isChecked(),
            "reviewer_decision_stale_route": str(self.stale_route.currentData()),
            "reviewer_decision_pending_attention": self.pending_attention.isChecked(),
            "reviewer_decision_covers_in_full_auto": self.covers.isChecked(),
            "reviewer_decisions_close_research": self.close_research.isChecked(),
        }


__all__ = ["ReviewerDecisionSettingsGroup"]

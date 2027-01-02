"""The confidence displayed when Review explains a proposal."""

from __future__ import annotations

from beatneat.application.confidence_calibration import displayed_confidence
from beatneat.application.evidence_confidence import confidence_threshold_of
from beatneat.application.hard_track_runtime import threshold_of
from beatneat.application.review_warnings import TITLE_WARNING, approval_warnings, titles_disagree
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateRecord, ReviewQueueItem
from beatneat.domain.musicbrainz_recheck import RECHECK_REASON
from beatneat.domain.why import WhyMeter
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words
from beatneat.ui.window_text import format_confidence


def review_confidence_tone(score: float | None) -> str | None:
    """Map Review confidence to the documented strong/medium/low row tone."""

    if score is None:
        return None
    if score >= 0.80:
        return "success"
    if score >= 0.55:
        return "attention"
    return "failure"


def warning_text(reason: str) -> str:
    return messages_review.TITLE_WARNING() if reason == TITLE_WARNING else reason


def title_check(item: ReviewQueueItem, reasons: tuple[str, ...]) -> bool:
    """A recording recheck alone cannot name a field on a mixed proposal."""
    return TITLE_WARNING in reasons or (
        RECHECK_REASON in reasons
        and bool(item.proposed_title and item.current_title != item.proposed_title)
        and (not item.proposed_artist or item.proposed_artist == item.current_artist)
        and (not item.proposed_album or item.proposed_album == item.current_album)
        and (not item.proposed_date or item.proposed_date == item.current_date)
    )


def check_caption(item: ReviewQueueItem) -> str:
    reasons = approval_warnings(item)
    if not reasons:
        return ""
    return (
        messages_review.CHECK_TITLE()
        if title_check(item, reasons)
        else messages_review.CHECK_SONG()
    )


def review_confidence_threshold(settings: UserSettings) -> float:
    """The threshold Review's confidence word uses (0.8.58: the list's word and its Low
    confidence filter use it too): the calibrated threshold under calibrated routing, else the
    research score's."""

    if settings.research_confidence_routing == "calibrated":
        return confidence_threshold_of(settings) / 100
    return threshold_of(settings)


def review_confidence(
    proposal: CandidateRecord | ReviewQueueItem,
    settings: UserSettings,
    *,
    warning: bool = False,
    current_title: str | None = None,
) -> tuple[WhyMeter, str]:
    """Use the queue's score and name the active mode and its configured threshold."""

    routing = settings.research_confidence_routing
    calibration_threshold = confidence_threshold_of(settings)
    value = displayed_confidence(
        proposal.confidence_score,
        proposal.evidence_confidence,
        routing,
        threshold=calibration_threshold,
        evidence_json=proposal.evidence_confidence_json,
    )
    if routing == "calibrated":
        mode = words.WHY_CALIBRATED()
        threshold = calibration_threshold / 100
    else:
        mode = words.WHY_SCORE()
        threshold = threshold_of(settings)
    word = words.NEEDS_REVIEW()
    if value >= threshold:
        word = words.WHY_ATTENTION() if warning else words.CONFIDENT()
    if isinstance(proposal, ReviewQueueItem):
        current_title, title = proposal.current_title, proposal.proposed_title
    else:
        title = proposal.title
    mode_text = words.WHY_THRESHOLD(mode=mode, threshold=round(threshold * 100))
    if titles_disagree(proposal.provider, current_title, title):
        word = words.QUEUE_LOOK()
        mode_text = f"{messages_review.TITLE_WARNING()} {mode_text}"
    return (
        WhyMeter(words.CONFIDENCE(), format_confidence(value), round(value * 100), word),
        mode_text,
    )

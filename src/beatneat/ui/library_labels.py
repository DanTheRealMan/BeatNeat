"""Library display text keyed by state and independent of the underlying data."""

from typing import Final

from beatneat.domain.pipeline import FingerprintState
from beatneat.messages import Message
from beatneat.ui import messages_library as library
from beatneat.ui import messages_pages as msg
from beatneat.ui import review_messages as words
from beatneat.ui.window_text import friendly_pipeline_label

_SOURCES: Final[dict[str, Message]] = {
    "Albums": words.LIBRARY_ALBUMS,
    "Analytics": words.NAV_ANALYTICS,
    "Review": words.REVIEW_NAME,
    "Duplicates": words.NAV_DUPLICATES,
    "Tools": words.NAV_TOOLS,
    "Activity": words.NAV_ACTIVITY,
}


def source_label(source: str) -> str:
    """Translate workspace names only at display. History keeps the source ID."""
    message = _SOURCES.get(source)
    return source if message is None else message()


# The worker controllers supply a fixed English stage, independent of the user's tags.
_STAGES: Final = {
    label.text: label
    for label in (
        words.LIBRARY_STAGE_AUDIT,
        words.LIBRARY_STAGE_FINGERPRINT,
        words.LIBRARY_STAGE_DEEP,
        words.LIBRARY_STAGE_RESEARCH,
        words.LIBRARY_STAGE_IDENTIFY,
    )
}


def live_label(stage: str) -> str:
    message = _STAGES.get(stage)
    return stage if message is None else message()


_BADGES: Final[dict[str, tuple[Message, Message]]] = {
    "not_started": (words.LIBRARY_BADGE_NOT_STARTED, words.LIBRARY_BADGE_NOT_STARTED_TIP),
    "read": (msg.LIBRARY_SCANNED, words.LIBRARY_BADGE_READ_TIP),
    "no_match": (words.LIBRARY_BADGE_NO_MATCH, words.LIBRARY_BADGE_NO_MATCH_TIP),
    "retryable": (words.LIBRARY_BADGE_RETRYABLE, words.LIBRARY_BADGE_RETRYABLE_TIP),
    "unresolved": (words.LIBRARY_BADGE_UNRESOLVED, words.LIBRARY_BADGE_UNRESOLVED_TIP),
    "up_to_date": (words.LIBRARY_BADGE_UP_TO_DATE, words.LIBRARY_BADGE_UP_TO_DATE_TIP),
    "ready": (words.LIBRARY_BADGE_READY, words.LIBRARY_BADGE_READY_TIP),
    "review_check": (library.BADGE_CHECK, words.LIBRARY_BADGE_READY_TIP),
    "approved": (words.LIBRARY_BADGE_APPROVED, words.LIBRARY_BADGE_APPROVED_TIP),
    "applied": (words.LIBRARY_BADGE_APPLIED, words.LIBRARY_BADGE_APPLIED_TIP),
    "undone": (words.LIBRARY_BADGE_UNDONE, words.LIBRARY_BADGE_UNDONE_TIP),
    "blocked": (words.LIBRARY_BADGE_BLOCKED, words.LIBRARY_BADGE_BLOCKED_TIP),
    "failed": (words.LIBRARY_BADGE_FAILED, words.LIBRARY_BADGE_FAILED_TIP),
    "no_cover": (words.LIBRARY_BADGE_NO_COVER, words.LIBRARY_BADGE_NO_COVER_TIP),
    "some_missing": (words.LIBRARY_BADGE_SOME_MISSING, words.LIBRARY_BADGE_SOME_MISSING_TIP),
    "check_cover": (words.LIBRARY_BADGE_CHECK_COVER, words.LIBRARY_BADGE_CHECK_COVER_TIP),
    "mixed_covers": (words.COVER_MIXED, words.LIBRARY_BADGE_MIXED_COVERS_TIP),
    "small_cover": (words.LIBRARY_BADGE_SMALL_COVER, words.LIBRARY_BADGE_SMALL_COVER_TIP),
}


def badge_word(key: str) -> str:
    return _BADGES[key][0]()


def badge_meaning(key: str) -> str:
    return _BADGES[key][1]()


_PIPELINE: Final[dict[str, Message]] = {
    "pending": words.LIBRARY_PIPELINE_PENDING,
    "reading": words.LIBRARY_PIPELINE_READING,
    "queued": words.LIBRARY_PIPELINE_QUEUED,
    "running": words.LIBRARY_PIPELINE_RUNNING,
    "completed": words.LIBRARY_PIPELINE_COMPLETED,
    "too_short": words.LIBRARY_PIPELINE_TOO_SHORT,
    "partial": words.LIBRARY_PIPELINE_PARTIAL,
    "failed_retryable": words.LIBRARY_PIPELINE_FAILED_RETRYABLE,
    "failed_terminal": words.LIBRARY_PIPELINE_FAILED_TERMINAL,
    "querying": words.LIBRARY_PIPELINE_QUERYING,
    "identified": words.LIBRARY_PIPELINE_IDENTIFIED,
    "ambiguous": words.LIBRARY_PIPELINE_AMBIGUOUS,
    "not_ready": words.LIBRARY_PIPELINE_NOT_READY,
    "required": words.LIBRARY_PIPELINE_REQUIRED,
    "rejected": words.LIBRARY_PIPELINE_REJECTED,
    "not_checked": words.LIBRARY_PIPELINE_NOT_CHECKED,
    "pass": words.LIBRARY_PIPELINE_PASS,
    "attention": words.LIBRARY_PIPELINE_ATTENTION,
    "fail": words.LIBRARY_PIPELINE_FAIL,
    "read": msg.LIBRARY_TAGS_READ,
    "not_started": words.LIBRARY_BADGE_NOT_STARTED,
    "no_match": words.LIBRARY_BADGE_NO_MATCH,
    "unresolved": words.LIBRARY_BADGE_UNRESOLVED,
    "ready": words.LIBRARY_BADGE_READY,
    "approved": words.LIBRARY_BADGE_APPROVED,
    "blocked": words.LIBRARY_BADGE_BLOCKED,
    "failed": words.LIBRARY_BADGE_FAILED,
}


def pipeline_label(state: str) -> str:
    """Fingerprint readiness means the fingerprint has already been computed."""
    if state is FingerprintState.READY:
        return words.LIBRARY_PIPELINE_COMPLETED()
    label = _PIPELINE.get(state)
    return label() if label is not None else friendly_pipeline_label(state)


_INTEGRITY: Final[dict[str, Message]] = {
    "damaged": words.LIBRARY_INTEGRITY_DAMAGED,
    "repairable": words.LIBRARY_INTEGRITY_REPAIRABLE,
    "outdated": words.LIBRARY_INTEGRITY_OUTDATED,
}


def integrity_label(classification: str) -> str:
    label = _INTEGRITY.get(classification)
    return label() if label is not None else pipeline_label(classification)

"""Display explicit tag removals separately from omitted or unchanged Review values."""

from collections.abc import Sequence

from beatneat.domain.identification import CandidateRecord, ReviewQueueItem
from beatneat.ui import review_messages as words

_FIELDS = {
    "date": words.WHY_DATE,
    "genre": words.FIELD_GENRE,
    "track": words.FIELD_TRACK,
    "disc": words.FIELD_DISC,
}


def proposal_clears(item: ReviewQueueItem, candidate: CandidateRecord) -> tuple[str, ...]:
    """A different candidate shown on the same row has no claim on this approval's clears."""
    return item.cleared_fields if item.top_candidate_id == candidate.id else ()


def removed() -> str:
    """Only a display label. The effective value of a removed tag remains None."""
    return words.RECIPE_PREVIEW_REMOVED()


def removal_summary(fields: Sequence[str]) -> str:
    names = ", ".join(_FIELDS[name]() for name in fields)
    return f"{removed()} ({names})"

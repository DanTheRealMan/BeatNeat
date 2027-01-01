"""Personal checks travel with a proposal, independent of its confidence or transport."""

from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache

from beatneat.application.proposal_quality import title_is_placeholder
from beatneat.application.why_builder import (
    ParsedSummary,
    WhyCandidate,
    WhyContext,
    parse_summary,
    parsed_record,
    review_reasons,
)
from beatneat.db.proposal_continuity import RESEARCH_CHANGED
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import RECORDING_CHECK_PENDING
from beatneat.domain.why import plain_words


@lru_cache(maxsize=256)
def _legacy_summary(summary: str) -> ParsedSummary:
    return parse_summary(summary)


def why_warnings(
    provider: str,
    title: str,
    artist: str,
    album: str | None,
    summary: str,
    path: str,
    record: str | None = None,
) -> tuple[str, ...]:
    saved = parsed_record(record) if record else None
    parsed, context = saved if saved is not None else (_legacy_summary(summary), None)
    if not any(hit.spec.review for hit in parsed.hits):
        return ()
    candidate = WhyCandidate(provider, summary, title, artist, album)
    return tuple(
        reason.text
        for reason in review_reasons(parsed, candidate, context or WhyContext(path=path))
    )


TITLE_WARNING = "The titles are very different. Check that this is the same song."


@lru_cache(maxsize=4096)
def titles_disagree(provider: str, current: str | None, proposed: str) -> bool:
    """Use the recording score's title comparison even for previously saved matches."""
    if (
        provider not in {"acoustid+musicbrainz", "musicbrainz-deep-research"}
        or not current
        or not proposed
    ):
        return False
    left, right = current.strip().casefold(), proposed.strip().casefold()
    return bool(
        left
        and right
        and left != right
        and not title_is_placeholder(left)
        and SequenceMatcher(None, left, right).ratio() < 0.5
    )


def approval_warnings(item: ReviewQueueItem) -> tuple[str, ...]:
    """Reasons under Check or Listen before approving, including file-specific findings."""
    warnings = item.why_warnings
    if warnings is None:
        warnings = why_warnings(
            item.provider,
            item.proposed_title,
            item.proposed_artist,
            item.proposed_album,
            item.reason,
            item.path,
        )
    if titles_disagree(item.provider, item.current_title, item.proposed_title):
        warnings = (TITLE_WARNING, *warnings)
    if item.trusted_tag_folder and item.approval_origin != "manual":
        from beatneat.ui.messages_folder_trust import FOLDER_TRUST_REVIEW

        warnings = (FOLDER_TRUST_REVIEW(), *warnings)
    if item.reason.startswith(RESEARCH_CHANGED):
        warnings = (RESEARCH_CHANGED, *warnings)
    if item.duration_phrase and item.duration_kind != "header":
        warnings += (plain_words(item.duration_phrase),)
    if item.unreadable_phrase:
        warnings += (item.unreadable_phrase,)
    if item.recording_check_pending:
        warnings += (RECORDING_CHECK_PENDING,)
    return warnings

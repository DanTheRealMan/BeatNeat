"""What a check of Fingerprint look-alikes proves, in words (0.9.10).

"No identical fingerprints" is said only when every track was compared, together with what such a
check can't find. What was not compared is counted and named, also what the last scan could not
reach, and a cancelled check has no answer. A file that is gone is only named.
The byte check of one group keeps to the same rule.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from beatneat.application.look_alikes import CheckedScope
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui import review_messages as msg
from beatneat.ui.tool_left_open import (
    CHANGED,
    MISSING,
    UNREACHABLE,
    UNREADABLE,
    LeftOpen,
    files_left_out,
)
from beatneat.ui.tool_status_line import ago

if TYPE_CHECKING:
    from collections.abc import Mapping

    from beatneat.application.duplicate_service import CoverageGap, LookAlikeCoverage
    from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysis
    from beatneat.messages import Message

# In this order they are named. ``REASON_WORDS`` adds the words that every tool page shares.
_GAPS: Final[tuple[CoverageGap, ...]] = (
    "waiting",
    UNREADABLE,
    "short",
    "video",
    UNREACHABLE,
    MISSING,
)
_GONE: Final = "gone"
_WORDS: Final[Mapping[str, Message]] = {
    "waiting": msg.LOOK_ALIKES_GAP_WAITING,
    "short": msg.LOOK_ALIKES_GAP_SHORT,
    "video": msg.LOOK_ALIKES_GAP_VIDEO,
    MISSING: msg.LOOK_ALIKES_GAP_MISSING,
    _GONE: msg.LOOK_ALIKES_BYTES_GONE,
}


def gap_words(coverage: LookAlikeCoverage, *, include_gone: bool = True) -> str:
    """Which tracks of the scope were not compared, and why, then the files that are gone ("":
    every track was compared, and none is gone)."""

    reasons: dict[str, int] = {gap: coverage.gaps.get(gap, 0) for gap in _GAPS}
    left = LeftOpen(coverage.left_out, unread_reasons=reasons).words(_WORDS)
    said = (
        msg.LOOK_ALIKES_NOT_COMPARED(reasons=left) if left else "",
        "" if coverage.tracks else msg.LOOK_ALIKES_NO_TRACKS(),
        files_left_out(0, coverage.gone) if include_gone else "",
    )
    return " ".join(part for part in said if part)


def coverage_words(coverage: LookAlikeCoverage) -> str:
    """What a check of the scope can compare, before it is started."""

    if not coverage.tracks:
        return gap_words(coverage)
    words = msg.LOOK_ALIKES_COVERAGE(ready=coverage.compared, total=coverage.tracks)
    return " ".join(part for part in (words, gap_words(coverage, include_gone=False)) if part)


def headline(checked: CheckedScope, found: int, *, whole: bool, out_of_date: bool) -> str:
    """The answer of a check. ``whole``: it was asked for the whole Library."""

    compared = checked.coverage.compared
    if found:
        return msg.LOOK_ALIKES_FOUND(n=found)
    if checked.part is not None:
        return msg.LOOK_ALIKES_UNFINISHED()
    if not compared:
        return msg.LOOK_ALIKES_NONE_READ()
    if out_of_date:
        return msg.LOOK_ALIKES_NONE_BEFORE()
    if not checked.complete:
        return msg.LOOK_ALIKES_NONE_COMPARED(n=compared)
    return msg.LOOK_ALIKES_FOUND_NONE() if whole else msg.LOOK_ALIKES_NONE_HERE(n=compared)


def note(checked: CheckedScope, *, nothing: bool = False) -> str:
    """When the check was made, how much it compared, and what it left out. ``nothing``: it found
    no group, so the note also says what this kind of check can't find."""

    coverage = checked.coverage
    if checked.part is not None:
        read = msg.LOOK_ALIKES_PART(done=checked.part[0], total=checked.part[1])
    else:
        read = msg.LOOK_ALIKES_CHECKED_NOTE(done=coverage.compared, total=coverage.tracks)
    parts = [msg.TOOL_PAGE_CHECKED(when=ago(checked.when), note=read), gap_words(coverage)]
    if checked.elsewhere:
        parts.append(msg.LOOK_ALIKES_ELSEWHERE(n=checked.elsewhere))
    if nothing and checked.part is None and coverage.compared:
        parts.append(msg.LOOK_ALIKES_MISSES())
    return " ".join(part for part in parts if part)


def saved_result(checked: CheckedScope, found: int) -> ToolAuditRecord:
    """What the Tools list keeps of a check of every track."""

    coverage = checked.coverage
    words = (
        headline(checked, found, whole=True, out_of_date=False),
        msg.LOOK_ALIKES_CHECKED_NOTE(done=coverage.compared, total=coverage.tracks),
    )
    return ToolAuditRecord(checked.when, found, " ".join(words), unread=coverage.left_out)


def check_fact(checked: CheckedScope) -> str:
    """Under the step Check."""

    coverage = checked.coverage
    if checked.part is not None:
        return msg.TOOL_PAGE_FACT_UNFINISHED()
    if coverage.complete:
        return msg.TOOL_PAGE_FACT_READ(n=coverage.compared)
    return msg.LOOK_ALIKES_FACT_COMPARED(done=coverage.compared, total=coverage.tracks)


def empty_fact(checked: CheckedScope) -> str:
    """Under the step Review, after a check that lists no group."""

    if checked.part is not None:
        return msg.TOOL_PAGE_FACT_UNFINISHED()
    return msg.TOOL_PAGE_FACT_NOTHING() if checked.complete else msg.TOOL_PAGE_FACT_FOUND(n=0)


def bytes_words(result: ExactDuplicateAnalysis) -> str:
    """What the byte check of one group found, and which files it did not read."""

    same = sum(len(group.members) for group in result.exact_groups)
    if result.cancelled:
        answer = msg.LOOK_ALIKES_BYTES_CANCELLED()
    elif same:
        answer = msg.LOOK_ALIKES_BYTES_SAME(n=same)
    elif result.hashed_members < 2:
        answer = msg.LOOK_ALIKES_BYTES_FEW()
    else:
        answer = msg.LOOK_ALIKES_BYTES_NONE()
    read = msg.LOOK_ALIKES_BYTES_READ(done=result.hashed_members, total=result.total_candidates)
    reasons = {
        CHANGED: len(result.stale_paths),
        _GONE: len(result.unavailable_paths),
        "video": len(result.left_out_video_paths),
    }
    left = LeftOpen(sum(reasons.values()), unread_reasons=reasons).words(_WORDS)
    named = msg.LOOK_ALIKES_BYTES_LEFT(reasons=left) if left else ""
    return " ".join(part for part in (answer, read, named) if part)


__all__ = [
    "bytes_words",
    "check_fact",
    "coverage_words",
    "empty_fact",
    "gap_words",
    "headline",
    "note",
]

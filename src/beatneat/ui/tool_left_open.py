"""What a check leaves open, in words (0.9.9).

A check may say that all is well only when every item of its scope got an answer and every answer
was good. Two numbers stand against it, each with its reasons:

- ``unread``: items that got no answer ("2 could not be reached · 1 could not be read").
- ``unsolved``: items that were checked, are not right, and that this tool can't put right ("3
  can't be put right here").

No Qt: a page with its own layout words its numbers here too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from beatneat.messages import Message
from beatneat.ui import review_messages as labels

# The reasons every page knows. A tool words others with its ``reason_words``.
UNREACHABLE: Final = "unreachable"
UNREADABLE: Final = "unreadable"
MISSING: Final = "missing"
SCAN: Final = "scan"
CHANGED: Final = "changed"
RULE: Final = "rule"
SETTING: Final = "setting"
REASON_WORDS: Final[Mapping[str, Message]] = {
    UNREACHABLE: labels.TOOL_PAGE_UNREAD_UNREACHABLE,
    UNREADABLE: labels.TOOL_PAGE_UNREAD_UNREADABLE,
    MISSING: labels.TOOL_PAGE_UNREAD_MISSING,
    SCAN: labels.TOOL_PAGE_UNREAD_SCAN,
    CHANGED: labels.TOOL_PAGE_UNREAD_CHANGED,
    RULE: labels.TOOL_PAGE_UNREAD_RULE,
    SETTING: labels.TOOL_PAGE_UNSOLVED_SETTING,
}


@dataclass(frozen=True, slots=True)
class LeftOpen:
    """Both numbers of one check, with their reasons ({reason: count}). A count is at least the
    sum of its reasons; what has no reason is "not checked" or "can't be put right here"."""

    unread: int = 0
    unsolved: int = 0
    unread_reasons: Mapping[str, int] = field(default_factory=dict)
    unsolved_reasons: Mapping[str, int] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.unread or self.unsolved)

    def plus(self, more: LeftOpen) -> LeftOpen:
        """Both together: a check that went on after a stop."""

        return LeftOpen(
            self.unread + more.unread,
            self.unsolved + more.unsolved,
            _added(self.unread_reasons, more.unread_reasons),
            _added(self.unsolved_reasons, more.unsolved_reasons),
        )

    def at_least(self, other: LeftOpen) -> LeftOpen:
        """The higher number of each, with its reasons."""

        unread = other if other.unread > self.unread else self
        unsolved = other if other.unsolved > self.unsolved else self
        return LeftOpen(
            unread.unread,
            unsolved.unsolved,
            unread.unread_reasons or self.unread_reasons,
            unsolved.unsolved_reasons or self.unsolved_reasons,
        )

    def changed(self, unread: int, unsolved: int) -> LeftOpen:
        """After rows were checked again: so many more (or fewer) of each."""

        return LeftOpen(
            max(0, self.unread + unread),
            max(0, self.unsolved + unsolved),
            self.unread_reasons if self.unread + unread > 0 else {},
            self.unsolved_reasons if self.unsolved + unsolved > 0 else {},
        )

    def words(self, own: Mapping[str, Message] | None = None) -> str:
        """Both numbers by reason, in the current language ("" when nothing is open). ``own``: a
        tool's words for reasons of its own."""

        known = {**REASON_WORDS, **(own or {})}
        parts = (
            *_named(self.unsolved, self.unsolved_reasons, known, labels.TOOL_PAGE_UNSOLVED),
            *_named(self.unread, self.unread_reasons, known, labels.TOOL_PAGE_UNREAD),
        )
        return " · ".join(parts)

    def short(self) -> str:
        """The two numbers without their reasons, for a small line or a badge."""

        return LeftOpen(self.unread, self.unsolved).words()


def files_left_out(away: int, gone: int, *, named: Message = labels.PLEX_SYNC_AWAY_N) -> str:
    """The files that a check of saved facts never sees, in sentences (0.9.10; "": none): those
    that the last scan could not reach (``away``), and quietly those that are no longer there."""

    said = (
        named(n=away).rstrip(".") + "." if away else "",
        labels.TAGS_GONE(n=gone) if gone else "",
    )
    return " ".join(part for part in said if part)


def counted(reason: Message, count: int) -> str:
    """The reason in words. One that stands for no number of files, such as a server that gave no
    answer, has no plural and says none."""

    return reason(n=count) if reason.plural or "n" in reason.fields else reason()


def _named(
    total: int, reasons: Mapping[str, int], known: Mapping[str, Message], rest: Message
) -> list[str]:
    parts = []
    for reason, count in reasons.items():
        # A write can settle some: the reasons never add up to more than what is left.
        count = min(count, total)
        if count > 0 and reason in known:
            parts.append(counted(known[reason], count))
            total -= count
    if total > 0:
        parts.append(rest(n=total))
    return parts


def _added(first: Mapping[str, int], more: Mapping[str, int]) -> dict[str, int]:
    return {
        reason: first.get(reason, 0) + more.get(reason, 0)
        for reason in (*first, *(reason for reason in more if reason not in first))
    }


__all__ = [
    "CHANGED",
    "MISSING",
    "REASON_WORDS",
    "RULE",
    "SCAN",
    "SETTING",
    "UNREACHABLE",
    "UNREADABLE",
    "LeftOpen",
    "counted",
    "files_left_out",
]

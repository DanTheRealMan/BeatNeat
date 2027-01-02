"""The desktop's findings, from saved facts only. No widget, session or media access."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from beatneat.application.library_checkup import (
    CHECKUP_TOOLS,
    PLEX_CHECKUP_TOOLS,
    CheckupRunOverview,
    CheckupSummary,
    covering_tools,
)
from beatneat.application.tool_states import ToolState
from beatneat.db.ui_state_repository import ToolAuditRecord


class Place(Protocol):
    """The directory supplies its ordered table, including destinations outside Tools."""

    @property
    def row(self) -> str: ...

    @property
    def page(self) -> str: ...

    @property
    def enabled(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class FindingPart:
    key: str
    count: int
    audit: ToolAuditRecord | None = None
    stale: bool = False
    failed: bool = False
    blocked: bool = False

    @property
    def priority(self) -> int:
        """A failed or incomplete check takes precedence over an ordinary suggestion."""
        if self.key in {"integrity", "decode_verify", "repair_files", "backup_compare"}:
            return 0
        if (
            self.failed
            or self.blocked
            or (self.audit and (self.audit.unread or self.audit.unsolved))
        ):
            return 1
        return 2


@dataclass(frozen=True, slots=True)
class FindingLine:
    row: str
    page: str
    parts: tuple[FindingPart, ...]

    @property
    def lead(self) -> FindingPart:
        return self.parts[0]


@dataclass(frozen=True, slots=True)
class ToolFindings:
    lines: tuple[FindingLine, ...]
    audits: Mapping[str, tuple[ToolAuditRecord, bool]]
    covering: tuple[str, ...]
    covered: frozenset[str]
    checked_at: datetime | None
    clear: bool

    @property
    def by_row(self) -> dict[str, FindingLine]:
        return {line.row: line for line in self.lines}

    def during(self, previous: ToolFindings) -> ToolFindings:
        """Replace in place, append newcomers, retire old rows only on completion."""
        rows = previous.by_row
        rows.update(self.by_row)
        return replace(self, lines=tuple(rows.values()), clear=False)

    def summary(self) -> CheckupSummary:
        """Home counts lines and names the largest individual result, in its own units."""
        largest = max(
            (part for line in self.lines for part in line.parts),
            key=lambda part: part.count,
            default=None,
        )
        return CheckupSummary(
            checked_at=self.checked_at,
            checks=len(self.audits),
            findings=len(self.lines),
            largest_tool=largest.key if largest else None,
            largest_count=largest.count if largest else 0,
            clear=self.clear,
        )


def _part(
    key: str, state: ToolState, check: tuple[ToolAuditRecord, bool] | None
) -> FindingPart | None:
    if check is not None:
        audit, stale = check
        if audit.attention:
            return FindingPart(key, audit.found or audit.unread or audit.unsolved, audit, stale)
    if state.state not in {"ready", "blocked", "failed"}:
        return None
    badge = state.badge
    if badge and badge.moment and badge.kind in {"covers", "integrity"}:
        audit = ToolAuditRecord(
            badge.moment,
            badge.count,
            state.tooltip,
            unread=badge.unread,
            unsolved=badge.unsolved,
            never=badge.never,
        )
        return FindingPart(key, badge.count or badge.unread or badge.unsolved, audit)
    count = (badge.count or badge.unread or badge.unsolved) if badge else 0
    return FindingPart(key, count, failed=state.state == "failed")


def tool_findings(
    states: Mapping[str, ToolState],
    places: Mapping[str, Place],
    *,
    current: Callable[[ToolState], tuple[ToolAuditRecord, bool] | None],
    plex_enabled: bool,
    tool_enabled: Callable[[str], bool],
    overview: CheckupRunOverview | None,
    duplicates: int | None,
    approvals: int | None,
) -> ToolFindings:
    """Group parts by row, never by block. Unknown queue counts cannot certify a clean library."""
    queues = {"duplicates": duplicates, "rolled_back_approvals": approvals}
    grouped: dict[str, list[FindingPart]] = {}
    offered: list[str] = []
    audits: dict[str, tuple[ToolAuditRecord, bool]] = {}
    for key, place in places.items():
        if not place.enabled or not tool_enabled(key):
            continue
        if not plex_enabled and key in PLEX_CHECKUP_TOOLS:
            continue
        if key in CHECKUP_TOOLS:
            offered.append(key)
        if key in queues:
            count = queues[key]
            if count:
                grouped.setdefault(place.row, []).append(FindingPart(key, count))
            continue
        state = states.get(key)
        if state is None:
            continue
        check = current(state)
        if check is not None and key in CHECKUP_TOOLS:
            audits[key] = check
        if part := _part(key, state, check):
            if state.state == "blocked":
                part = replace(part, blocked=True)
            grouped.setdefault(place.row, []).append(part)

    lines = [
        FindingLine(row, places[row].page, tuple(sorted(parts, key=lambda p: p.priority)))
        for row, parts in grouped.items()
    ]
    lines.sort(key=lambda line: (line.page != "tools", line.lead.priority != 0))
    covering = covering_tools(offered, audits)
    covered = frozenset(
        key for key in covering if key in audits and audits[key][0].clear and not audits[key][1]
    )
    covers = states.get("cover_only")
    scope = states.get("cover_facts")
    clear = bool(
        not lines
        and duplicates is not None
        and approvals is not None
        and covering
        and len(covered) == len(covering)
        and overview
        and overview.finished_at
        and overview.scope_tracks
        and not overview.files_changed
        and (scope is None or scope.scope_tracks in (None, overview.scope_tracks))
        and not (covers and (covers.missing_covers or covers.unknown_covers))
    )
    checked_at = (overview and overview.finished_at) or max(
        (audit.at for audit, _ in audits.values()), default=None
    )
    return ToolFindings(tuple(lines), audits, covering, covered, checked_at, clear)

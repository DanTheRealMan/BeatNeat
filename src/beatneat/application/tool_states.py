"""Each tool's state for the Tools list (0.8.9, Activity and Tools): one short badge.

A badge says where a tool stands in a few words ("In sync", "4 to fix", "Never run", "OK · 1 week
ago", "1 damaged") and takes its tone and glyph from the state vocabulary (``ui/design_system``):
``not_started`` (neutral outline) for a tool that has not run, ``ready`` (indigo) when an audit
found something to fix, ``applied`` (green) when the last run left nothing to do, ``blocked``
(red outline) for damage and ``failed`` (red) for a run that failed.

The facts come from what the desktop already records, read-only and bounded: the last audit of a
converted tool (``ui-tool-audits-v1``), the Plex sync outcomes, the Plex repair and merge
journals, the folder-art removals, the integrity audit's results on the inventory, the
final-frame repair receipts and the FLAC conversions. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.cover_facts import (
    FACTS_TABLE,
    CoverFactsCoverage,
    count_stale_cover_facts,
    current_join_condition,
    library_scope,
)
from beatneat.application.library_checkup import read_checkup_audits, stale_checkup_audits
from beatneat.db.audit_currency_sql import (
    current_audit_expression,
    outdated_audit_expression,
)
from beatneat.db.lossless_conversion_repository import (
    LosslessConversionEventStore,
    LosslessConversionOperation,
)
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.pipeline import MetadataState

# The tools converted to the five steps: their badge follows their last audit from Tools.
AUDITED_TOOLS: Final = frozenset(
    {
        "artist_names",
        "release_ids",
        "credits",
        "comment_frames",
        "content_mismatch",
        # 0.8.37 part QX.
        "backup_compare",
    }
)


@dataclass(frozen=True, slots=True)
class BadgeFacts:
    """Numbers and times for rendering a built-in badge, never part of saved results."""

    kind: str
    moment: datetime | None = None
    now: datetime | None = None
    count: int = 0
    total: int = 0
    stale: int = 0


@dataclass(frozen=True, slots=True)
class ToolState:
    """One tool's badge: a state vocabulary key, its words and a longer tooltip."""

    state: str
    text: str
    tooltip: str = ""
    audit: ToolAuditRecord | None = None
    scope_tracks: int | None = None
    run_finished_at: datetime | None = None
    audit_stale: bool = False
    # Track metadata, separate from the small-cover audit, which counts albums.
    missing_covers: int | None = None
    unknown_covers: int = 0
    badge: BadgeFacts | None = field(
        default=None, compare=False, repr=False, metadata={"serialize": False}
    )


def ago(moment: datetime, now: datetime) -> str:
    seconds = max(0, int((now - moment).total_seconds()))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    days = seconds // 86400
    if days < 7:
        return "1 day ago" if days == 1 else f"{days} days ago"
    weeks = days // 7
    return "1 week ago" if weeks == 1 else f"{weeks} weeks ago"


def audit_state(record: ToolAuditRecord | None, now: datetime) -> ToolState:
    """A converted tool's badge from its last audit."""

    if record is None:
        return ToolState("not_started", "Never run", "No audit from Tools yet.")
    when = ago(record.at, now)
    if record.found:
        return ToolState(
            "ready",
            f"{record.found:,} to fix",
            f"{record.summary} · audited {when}",
            badge=BadgeFacts("audit", record.at, now, record.found),
        )
    return ToolState(
        "applied",
        f"OK · {when}",
        f"{record.summary} · audited {when}",
        badge=BadgeFacts("audit", record.at, now),
    )


_MEASUREMENT_RUNS: Final = {
    "audio_leveling": "library.leveling.measure",
    "audio_trim": "audio.trim.find",
    "tempo_key": "library.tempo_key.batch.measure",
    "lossless": "library.convert_formats.execute",
    "decode_verify": "library.decode_verify.audit",
    "changed_files": "library.changed_files.run",
    "musicbrainz_recheck": "library.musicbrainz_recheck.start",
}
_LAST_SAVED_RUN = text(
    "SELECT max(finished_at) FROM operation_runs "
    "WHERE operation = :operation AND status = 'completed'"
)


def _conversion_state(
    preset: LosslessConversionOperation | None, completed: datetime | None, now: datetime
) -> ToolState:
    """The general converter records completed runs, the older FLAC preset individual files."""

    if completed is not None and (preset is None or completed >= _aware(preset.updated_at)):
        label = f"Last run · {ago(completed, now)}"
        return ToolState(
            "applied",
            label,
            f"{label}. See Operation runs for the files converted or left out.",
            run_finished_at=completed,
            badge=BadgeFacts("conversion", completed, now),
        )
    if preset is None:
        return ToolState("not_started", "Never run", "No completed conversion run yet.")
    when = _aware(preset.updated_at)
    state, words = {
        "COMPLETED": ("applied", "Last conversion"),
        "UNDONE": ("applied", "Conversion undone"),
        "FAILED": ("failed", "Conversion failed"),
        "BLOCKED": ("blocked", "Conversion blocked"),
        "UNDO_FAILED": ("failed", "Undo failed"),
    }.get(preset.state, ("not_started", "Last update"))
    label = f"{words} · {ago(when, now)}"
    return ToolState(
        state,
        label,
        f"FLAC preset · {label}. See Activity for details.",
        badge=BadgeFacts("preset", when, now),
    )


def read_tool_states(
    session_factory: sessionmaker[Session], *, now: datetime | None = None
) -> dict[str, ToolState]:
    """Every tool's badge (``ui/tool_catalog.TOOL_GROUPS`` keys)."""

    current = now or datetime.now(UTC)
    states: dict[str, ToolState] = {}
    with session_factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        audits = read_checkup_audits(session)
        stale = stale_checkup_audits(session, audits)
        latest_runs = {
            key: _newest(session.scalar(_LAST_SAVED_RUN, {"operation": operation}))
            for key, operation in _MEASUREMENT_RUNS.items()
        }
        integrity, recheck, coverage, covers = _inventory_states(session, current)
        # A synchronous API check can have saved evidence without an operation run.
        if latest_runs["changed_files"] is None:
            saved = session.scalar(text("SELECT 1 FROM file_comparisons LIMIT 1"))
            states["changed_files"] = (
                ToolState("applied", "Saved results")
                if saved
                else ToolState("not_started", "No saved result")
            )
        folder_art = _newest(
            session.scalar(
                select(func.max(DuplicateRecoveryEventModel.occurred_at)).where(
                    func.json_extract(
                        DuplicateRecoveryEventModel.payload_document, "$.details.artifact"
                    )
                    == "folder_art",
                    DuplicateRecoveryEventModel.event_type == "COMPLETED",
                )
            )
        )
        repairs = _newest(
            session.execute(
                text("SELECT max(created_at) FROM audio_repair_receipts WHERE state = 'done'")
            ).scalar_one_or_none()
        )
    for key in AUDITED_TOOLS:
        states[key] = audit_state(audits.get(key), current)
    sync = _plex_sync_state(session_factory, current)
    states["plex_sync"] = sync
    states["plex_folder_sync"] = sync
    artist_repairs = PlexArtistRepairEventStore(session_factory).list_recent(limit=1)
    states["plex_artists"] = (
        ToolState(
            "applied",
            f"Last repair · {ago(_aware(artist_repairs[0].updated_at), current)}",
            badge=BadgeFacts("activity", _aware(artist_repairs[0].updated_at), current),
        )
        if artist_repairs
        else ToolState("not_started", "No repairs yet", "No Plex artist item was repaired yet.")
    )
    merges = PlexAlbumMergeEventStore(session_factory).list_recent(limit=1)
    states["album_duplicates"] = (
        ToolState(
            "applied",
            f"Last merge · {ago(_aware(merges[0].updated_at), current)}",
            badge=BadgeFacts("activity", _aware(merges[0].updated_at), current),
        )
        if merges
        else ToolState("not_started", "No merges yet", "No duplicate album was merged yet.")
    )
    states["folder_art"] = (
        ToolState(
            "applied",
            f"Last change · {ago(folder_art, current)}",
            badge=BadgeFacts("activity", folder_art, current),
        )
        if folder_art is not None
        else ToolState("not_started", "No changes yet", "No folder image was moved yet.")
    )
    states["cover_only"] = covers
    states["integrity"] = integrity
    # 0.8.63: the files an older version of the integrity audit checked.
    states["integrity_recheck"] = recheck
    states["final_frames"] = (
        ToolState(
            "applied",
            f"Last repair · {ago(repairs, current)}",
            badge=BadgeFacts("activity", repairs, current),
        )
        if repairs is not None
        else ToolState("not_started", "No repairs yet", "No final frame was repaired yet.")
    )
    states["cover_facts"] = replace(
        _cover_facts_state(coverage, current), scope_tracks=coverage.tracks_in_scope
    )
    conversions = LosslessConversionEventStore(session_factory).list_recent(limit=1)
    states["lossless"] = _conversion_state(
        conversions[0] if conversions else None, latest_runs.pop("lossless"), current
    )
    for key, finished_at in latest_runs.items():
        if finished_at is not None:
            label = f"Last run · {ago(finished_at, current)}"
            state = states.get(
                key, ToolState("applied", label, badge=BadgeFacts("activity", finished_at, current))
            )
            states[key] = replace(state, run_finished_at=finished_at)
    for key, audit in audits.items():
        existing = states.get(key)
        states[key] = replace(
            existing or audit_state(audit, current), audit=audit, audit_stale=key in stale
        )
    return states


def _inventory_states(
    session: Session, now: datetime
) -> tuple[ToolState, ToolState, CoverFactsCoverage, ToolState]:
    record = InventoryRecordModel
    facts = FACTS_TABLE.c
    scope_filters = library_scope(session)
    scope = and_(*scope_filters)
    inspected = record.metadata_state == MetadataState.READ.value
    inventory = (
        func.count(record.id).filter(record.audio_integrity_state != "not_checked"),
        # 0.8.63: damage only from verdicts today's audit stands behind; the outdated ones are
        # counted apart (domain/audit_currency).
        func.count(record.id).filter(
            record.audio_integrity_state.in_(("attention", "fail")), current_audit_expression()
        ),
        func.max(record.audio_integrity_checked_at),
        func.count(record.id).filter(scope),
        # SQLite short-circuits aggregate FILTER conditions in order. Check the row first
        # so the root and exclusion tests only repeat for candidates for each count.
        func.count(record.id).filter(outdated_audit_expression(), scope),
        # Library > No cover counts only tracks whose tags have actually been read.
        func.count(record.id).filter(record.artwork_count == 0, inspected, scope),
        func.count(record.id).filter(~inspected, scope),
    )
    if session.scalar(select(facts.inventory_record_id).limit(1)) is None:
        # The inventory still contributes the available track count before any covers were read.
        checked, damaged, checked_at, total, outdated, missing, unknown = session.execute(
            select(*inventory)
        ).one()
        coverage = CoverFactsCoverage(0, int(total), None)
    else:
        checked, damaged, checked_at, total, outdated, missing, unknown, covered, read_at = (
            session.execute(
                select(*inventory, func.count(facts.inventory_record_id), func.max(facts.read_at))
                .select_from(record)
                .outerjoin(FACTS_TABLE, and_(scope, current_join_condition(record)))
            ).one()
        )
        coverage = CoverFactsCoverage(
            int(covered),
            int(total),
            _newest(read_at),
            count_stale_cover_facts(session, scope_filters),
        )
    return (
        _integrity_state(int(checked), int(damaged), _newest(checked_at), now),
        _recheck_state(int(outdated)),
        coverage,
        ToolState(
            "not_started",
            "Uses selected tracks",
            "Select tracks in Library, then open this tool.",
            missing_covers=int(missing) if total > unknown else None,
            unknown_covers=int(unknown),
        ),
    )


def _recheck_state(outdated: int) -> ToolState:
    """0.8.63: how many Library tracks an older version of the integrity audit checked."""

    if not outdated:
        return ToolState(
            "applied", "Up to date", "Every checked track was checked by today's integrity audit."
        )
    noun = "track was" if outdated == 1 else "tracks were"
    return ToolState(
        "ready",
        f"{outdated:,} to check again",
        f"{outdated:,} {noun} checked by an older version of the integrity audit.",
        badge=BadgeFacts("outdated", count=outdated),
    )


def _integrity_state(
    checked: int, damaged: int, checked_at: datetime | None, now: datetime
) -> ToolState:
    if not checked:
        return ToolState("not_started", "Never run", "No track's audio was checked yet.")
    when = f" · {ago(checked_at, now)}" if checked_at is not None else ""
    if damaged:
        return ToolState(
            "blocked",
            f"{damaged:,} damaged",
            f"{damaged:,} of {checked:,} checked tracks need attention{when}.",
            badge=BadgeFacts("integrity", checked_at, now, damaged, checked),
        )
    return ToolState(
        "applied",
        f"OK{when}",
        f"{checked:,} tracks checked, none damaged.",
        badge=BadgeFacts("integrity", checked_at, now, total=checked),
    )


def _cover_facts_state(coverage: CoverFactsCoverage, now: datetime) -> ToolState:
    """Part AF: how many Library tracks have cover facts (the Read cover facts window)."""

    missing = coverage.tracks_in_scope - coverage.tracks_with_facts
    if not coverage.tracks_with_facts:
        return ToolState(
            "not_started",
            "Never run",
            "No cover facts yet: Albums cannot show small or mixed covers until they are read.",
        )
    when = "" if coverage.last_read_at is None else f" · {ago(coverage.last_read_at, now)}"
    read = f"Covers read for {coverage.tracks_with_facts:,} of {coverage.tracks_in_scope:,} tracks"
    if coverage.tracks_stale:
        # 0.8.15: stale facts, counted apart.
        read += (
            f", {coverage.tracks_stale:,} changed since "
            f"{'its' if coverage.tracks_stale == 1 else 'their'} cover facts were read"
        )
    facts = BadgeFacts(
        "covers",
        coverage.last_read_at,
        now,
        missing,
        coverage.tracks_in_scope,
        coverage.tracks_stale,
    )
    if missing > 0:
        return ToolState("ready", f"{missing:,} to read", f"{read}{when}.", badge=facts)
    return ToolState("applied", f"OK{when}", f"{read}.", badge=facts)


def _plex_sync_state(session_factory: sessionmaker[Session], now: datetime) -> ToolState:
    for event in WorkflowActivityEventStore(session_factory).list_recent(limit=200):
        if event.operation_kind != "plex_sync" or "sync" not in event.message.casefold():
            continue
        when = ago(_aware(event.occurred_at), now)
        badge = BadgeFacts("sync", _aware(event.occurred_at), now)
        if event.event_type == "COMPLETED":
            return ToolState("applied", f"In sync · {when}", event.message[:200], badge=badge)
        if event.event_type == "FAILED":
            return ToolState("failed", f"Failed · {when}", event.message[:200], badge=badge)
        if event.event_type in {"CANCELLED", "BLOCKED"}:
            return ToolState("not_started", f"Stopped · {when}", event.message[:200], badge=badge)
    return ToolState("not_started", "Never run", "No Plex sync was recorded yet.")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _newest(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return _aware(value)
    if isinstance(value, str) and value:
        try:
            return _aware(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def states_document(states: Mapping[str, ToolState]) -> dict[str, dict[str, str]]:
    return {
        key: {"state": state.state, "text": state.text, "tooltip": state.tooltip}
        for key, state in states.items()
    }


__all__ = ["AUDITED_TOOLS", "ToolState", "audit_state", "read_tool_states", "states_document"]

"""Append-only format conversion journal matching migration 0110."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import PlaylistSwap


FORMAT_CONVERSION_SPEC: Final = JournalSpec(
    table="format_conversion_events",
    entry_column="conversion_id",
    scope_column="source_path",
    scope_chars=4096,
    event_types=frozenset(
        {
            "STARTED",
            "STAGED",
            "COMMITTED",
            "FAILED",
            "RECOVERY_REQUIRED",
            "UNDO_STARTED",
            "UNDONE",
            "UNDO_FAILED",
        }
    ),
    transitions=frozenset(
        {
            ("STARTED", "STAGED"),
            ("STARTED", "FAILED"),
            ("STARTED", "RECOVERY_REQUIRED"),
            ("STAGED", "COMMITTED"),
            ("STAGED", "FAILED"),
            ("STAGED", "RECOVERY_REQUIRED"),
            ("COMMITTED", "UNDO_STARTED"),
            ("UNDO_STARTED", "UNDONE"),
            ("UNDO_STARTED", "UNDO_FAILED"),
            ("UNDO_FAILED", "UNDO_STARTED"),
        }
    ),
    terminal=frozenset({"FAILED", "RECOVERY_REQUIRED", "UNDONE"}),
    label="format conversion",
)


class FormatConversionPlaylistStore:
    """Bind a complete playlist stage to the audio event in one SQLite commit."""

    def __init__(self, factory: SessionFactory, journal: RepairJournal) -> None:
        self._factory = factory
        self._journal = journal

    def append(
        self,
        event: NewJournalEvent,
        swaps: tuple[PlaylistSwap, ...],
        *,
        target: Path,
        recovery_root: Path,
    ) -> None:
        document = conversion_playlist_document(swaps, event.entry_id)
        validate_conversion_playlist_evidence(
            event.entry_id,
            event.event_type,
            event.scope,
            str(target),
            str(recovery_root),
            document,
        )
        with self._factory.begin() as session:
            written = self._journal._append(session, event, datetime.now(UTC))
            session.execute(
                text(
                    "INSERT INTO format_conversion_playlist_checkpoints "
                    "(conversion_event_sequence, conversion_id, phase, evidence_document) "
                    "VALUES (:sequence, :id, :phase, :evidence)"
                ),
                {
                    "sequence": written.sequence,
                    "id": written.entry_id,
                    "phase": written.event_type,
                    "evidence": document,
                },
            )

    def swaps(
        self, entry: JournalEntry, *, undo: bool = False, required: bool = True
    ) -> tuple[PlaylistSwap, ...]:
        if entry.started.get("playlist_bound") is not True:
            return ()
        phase = "UNDO_STARTED" if undo else "STAGED"
        with self._factory() as session:
            value = session.execute(
                text(
                    "SELECT evidence_document FROM format_conversion_playlist_checkpoints "
                    "WHERE conversion_id = :id AND phase = :phase "
                    "ORDER BY conversion_event_sequence DESC LIMIT 1"
                ),
                {"id": entry.entry_id, "phase": phase},
            ).scalar_one_or_none()
        if value is None and not required:
            return ()
        return validate_conversion_playlist_evidence(
            entry.entry_id,
            phase,
            entry.scope,
            entry.started["target"],
            entry.started["recovery_root"],
            value,
        )

    def require_no_pending(self, paths: set[Path], *, exclude: str = "") -> None:
        """A partially published conversion retains authority over its playlist files."""
        if not paths:
            return
        with self._factory() as session:
            pending = (
                session.execute(
                    text(
                        "SELECT json_extract(edit.value, '$.original.identity.path') "
                        "FROM format_conversion_playlist_checkpoints AS checkpoint, "
                        "json_each(checkpoint.evidence_document, '$.edits') AS edit "
                        "WHERE checkpoint.phase = 'STAGED' "
                        "AND checkpoint.conversion_id != :exclude "
                        "AND (SELECT event_type FROM format_conversion_events AS head "
                        "WHERE head.conversion_id = checkpoint.conversion_id "
                        "ORDER BY head.event_index DESC LIMIT 1) "
                        "IN ('STAGED', 'RECOVERY_REQUIRED', 'UNDO_STARTED', 'UNDO_FAILED') "
                        "UNION ALL "
                        "SELECT json_extract(edit.value, '$.original.identity.path') "
                        "FROM lossless_conversion_playlist_checkpoints AS checkpoint, "
                        "json_each(checkpoint.evidence_document, '$.edits') AS edit "
                        "WHERE checkpoint.phase = 'ORIGINAL_RECOVERY_INTENT' "
                        "AND checkpoint.operation_id != :exclude "
                        "AND (SELECT event_type FROM lossless_conversion_events AS head "
                        "WHERE head.operation_id = checkpoint.operation_id "
                        "ORDER BY head.event_index DESC LIMIT 1) "
                        "IN ('ORIGINAL_RECOVERY_INTENT', 'ORIGINAL_RECOVERED', 'UNDO_STARTED', "
                        "'ORIGINAL_RESTORED', 'FLAC_RECOVERED', 'UNDO_FAILED')"
                    ),
                    {"exclude": exclude},
                )
                .scalars()
                .all()
            )
        wanted = {normalize_path(path) for path in paths}
        if any(normalize_path(Path(path)) in wanted for path in pending):
            raise ValueError("A selected playlist needs recovery from an earlier conversion.")


def conversion_playlist_document(swaps: tuple[PlaylistSwap, ...], operation_id: str) -> str:
    from beatneat.application.playlist_file_transactions import playlist_swaps_document

    return json.dumps(
        {
            "edits": [swap.edit.document() for swap in swaps],
            "swaps": playlist_swaps_document(swaps, operation_id),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def validate_conversion_playlist_evidence(
    operation_id: object,
    phase: object,
    source: object,
    target: object,
    recovery_root: object,
    document: object,
) -> tuple[PlaylistSwap, ...]:
    from beatneat.application.mutation_plan import _playlists_from_document, _require_exact_dict
    from beatneat.application.playlist_file_transactions import playlist_swaps_from_evidence

    if (
        not isinstance(operation_id, str)
        or phase not in ("STAGED", "ORIGINAL_RECOVERY_INTENT", "UNDO_STARTED")
        or not isinstance(source, str)
        or not isinstance(target, str)
        or not isinstance(recovery_root, str)
        or not isinstance(document, str)
        or not 2 <= len(document.encode("utf-8")) <= 262_144
    ):
        raise ValueError("Conversion playlist evidence is missing or exceeds its review limit.")
    validate_hex_id(operation_id, "Conversion id")
    before, after, recovery = Path(source), Path(target), Path(recovery_root)
    if (
        any(not path.is_absolute() or ".." in path.parts for path in (before, after, recovery))
        or before == after
        or before.is_relative_to(recovery)
        or after.is_relative_to(recovery)
    ):
        raise ValueError("Conversion playlist evidence requires exact source and target paths.")
    payload = _require_exact_dict(json.loads(document), {"edits", "swaps"})
    edits = _playlists_from_document(payload["edits"])
    if not edits or any(
        recovery.is_relative_to(edit.library_root)
        or edit.library_root.is_relative_to(recovery)
        or not all(edit.matches_change(entry, before, after) for entry in edit.entries)
        for edit in edits
    ):
        raise ValueError("Playlist edits do not match the exact conversion plan.")
    return playlist_swaps_from_evidence(
        edits, payload["swaps"], undo=phase == "UNDO_STARTED", operation_id=operation_id
    )

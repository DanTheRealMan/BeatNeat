"""A file's Review state before a batch member's write, put back when the batch is compensated.

0.8.62. Example (production, 2026-11-29): a Review Bulk Apply wrote its first two files, stopped
at the third, and put the two back from their verified backups, byte for byte. The two files
still lost their approvals. The member Apply's projection had consumed the approved candidate
(``mark_decision_applied``: ``selected`` -> ``applied``) and reset the record for the written
bytes (``relocate_discovered_file``: fingerprint, identification run, ``review_state``
``not_ready``). The compensating Undo's projection reset it again for the restored bytes. The
two files dropped out of the approved set, and the next attempt had 30 files, not 32.

``capture`` reads what the write's projection resets, before the member's write:
the identification columns, the fingerprint and the candidates that were ``selected``.
``restore`` puts them back after the member's compensating Undo. It runs only when the record
is the same one, it is at the same path, and it holds a file of the same size again. The Undo
has already verified the restored bytes against the source's SHA-256, so the evidence describes
exactly these bytes again. A file the rule refuses keeps the state the Undo left, and the caller
names it as needing a new approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

# The columns a committed write's projection resets (``repositories._reset_current_identification``)
# besides ``pipeline_updated_at``; ``fingerprint`` is the stored column and its shared flag.
CHECKPOINT_COLUMNS: Final = (
    "current_fingerprint_id",
    "current_identification_run_id",
    "fingerprint_state",
    "fingerprint_stored",
    "fingerprint_shared",
    "fingerprint_duration_seconds",
    "fingerprinted_at",
    "provider_lookup_state",
    "identification_state",
    "confidence_score",
    "recording_confidence_band",
    "release_confidence_score",
    "release_confidence_band",
    "review_state",
    "unresolved_reason",
    "candidate_count",
    "identified_at",
    "fingerprint_engine_version",
    "fingerprint_failure_kind",
    "fingerprint_decoded_share",
    "audio_integrity_state",
    "audio_integrity_summary",
    "audio_integrity_findings",
    "audio_integrity_version",
    "audio_integrity_checked_at",
)


@dataclass(frozen=True, slots=True)
class ReviewStateCheckpoint:
    """One record's Review state before a write (see the module)."""

    record_id: int
    normalized_path: str
    size_bytes: int
    columns: tuple[tuple[str, Any], ...]
    selected_candidate_ids: tuple[str, ...]


def capture(session_factory: sessionmaker[Session], path: Path) -> ReviewStateCheckpoint | None:
    """The Review state of the record at ``path`` (None: no such record)."""

    with session_factory() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if model is None:
            return None
        selected = tuple(
            session.scalars(
                select(IdentificationCandidateModel.id).where(
                    IdentificationCandidateModel.inventory_record_id == model.id,
                    IdentificationCandidateModel.status == "selected",
                )
            )
        )
        return ReviewStateCheckpoint(
            record_id=int(model.id),
            normalized_path=str(model.normalized_path),
            size_bytes=int(model.size_bytes),
            columns=tuple((name, getattr(model, name)) for name in CHECKPOINT_COLUMNS),
            selected_candidate_ids=selected,
        )


def restore(session_factory: sessionmaker[Session], checkpoint: ReviewStateCheckpoint) -> bool:
    """Put ``checkpoint`` back after a verified compensating Undo; whether it was put back."""

    with session_factory.begin() as session:
        model = session.get(InventoryRecordModel, checkpoint.record_id)
        if (
            model is None
            or model.normalized_path != checkpoint.normalized_path
            or int(model.size_bytes) != checkpoint.size_bytes
            or model.status == "unavailable"
        ):
            return False
        for name, value in checkpoint.columns:
            setattr(model, name, value)
        model.pipeline_updated_at = datetime.now(UTC)
        for candidate_id in checkpoint.selected_candidate_ids:
            candidate = session.get(IdentificationCandidateModel, candidate_id)
            if candidate is not None and candidate.inventory_record_id == model.id:
                candidate.status = "selected"
        session.flush()
    return True


__all__ = ["CHECKPOINT_COLUMNS", "ReviewStateCheckpoint", "capture", "restore"]

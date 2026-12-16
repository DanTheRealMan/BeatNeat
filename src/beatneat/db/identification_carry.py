"""The identification a file keeps through BeatNeat's own writes (0.8.13, part X).

``inventory_records.identification_state`` (``domain.pipeline.IdentificationState``) says how far
the identification of a file's recording got:

* ``identified``: one recording identity is accepted for the file. Research settled on exactly one
  provider-backed candidate (waiting in Review, or matching the current tags), or a reviewer or
  Full Auto approved a candidate or the reviewer's own values (``review.approve``,
  ``review.approve_values``, a reviewer decision closing research as written), or BeatNeat
  wrote such an approval to the file;
* ``ambiguous``: research left several candidates for a reviewer to choose from;
* ``unresolved``: research found no acceptable candidate, or a reviewer kept the file as it is
  (Review's keep unresolved, "Verified correct as is", a reviewer's keep decision);
* ``not_started``, ``queued``, ``querying``: no identification of this file yet, or one running;
* ``blocked``, ``failed``: the last identification could not run or failed.

Every write resets the inventory projection for the new bytes (``repositories.
_reset_current_identification``): the fingerprint, the current research run and the Review row
belong to the old size and modification time. Until this change the reset also dropped the
identification itself, so every Applied track (Review Apply, Full Auto, a tranche) and every
track a later write touched read "not identified" again, and a later fingerprint run made it
"ready to identify" (on a copy of the production database, 128,901 of 147,907 tracks).

A *carried* identification is the state a write keeps: the projection of a committed write sets
it (``FileProjectionService``: ``identified`` after the Apply of an approval, the state before
the write otherwise), with no current research run and no candidates of the new bytes. A new
fingerprint keeps it unless the record's newest research ran on other audio
(:func:`carried_state_survives`). Library processing still researches the new bytes of a carried
record as it researched a reset one (``library_processing._needs_identification``), and research
replaces the carried state with its own result.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.db.models import FingerprintModel, IdentificationRunModel, InventoryRecordModel

SETTLED_IDENTIFICATION_STATES: Final[frozenset[str]] = frozenset(
    {"identified", "ambiguous", "unresolved"}
)
# The source-bound anchor rows (identification_repository.UNAVAILABLE_FINGERPRINT_ALGORITHM and
# MANUAL_FINGERPRINT_ALGORITHM): no audio fingerprint a new one could disagree with.
_ANCHOR_ALGORITHMS: Final[frozenset[str]] = frozenset({"unavailable", "manual"})


def is_carried(model: InventoryRecordModel) -> bool:
    """A settled state with no current research run and no candidates: kept through a write."""

    return (
        model.current_identification_run_id is None
        and int(model.candidate_count or 0) == 0
        and str(model.identification_state) in SETTLED_IDENTIFICATION_STATES
    )


def carried_state_survives(
    session: Session, model: InventoryRecordModel, fingerprint_id: int
) -> bool:
    """Whether ``model``'s carried state stays when ``fingerprint_id`` becomes its fingerprint.

    It stays unless the record's newest research run stood on another Chromaprint fingerprint
    (the audio changed). A record never researched, or researched on a source-bound anchor (an
    undecodable file, reviewer-supplied values), keeps it.
    """

    if not is_carried(model):
        return False
    newest = session.execute(
        select(IdentificationRunModel.fingerprint_id, FingerprintModel.algorithm)
        .join(FingerprintModel, FingerprintModel.id == IdentificationRunModel.fingerprint_id)
        .where(IdentificationRunModel.inventory_record_id == model.id)
        .order_by(IdentificationRunModel.created_at.desc(), IdentificationRunModel.id.desc())
        .limit(1)
    ).first()
    if newest is None:
        return True
    run_fingerprint, algorithm = newest
    return int(run_fingerprint) == int(fingerprint_id) or str(algorithm) in _ANCHOR_ALGORITHMS


__all__ = ["SETTLED_IDENTIFICATION_STATES", "carried_state_survives", "is_carried"]

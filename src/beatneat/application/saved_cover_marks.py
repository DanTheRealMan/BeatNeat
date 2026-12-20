"""What an approval and an Apply confirmed about a saved cover (0.8.65 verification).

Two small records, each an app-settings document written in the transaction that decides it:

* **What the approval said about its cover** (``saved-cover-pending-v1``): ``pending`` (it chose a
  cover whose picture was still being downloaded, and names it), ``kept_current`` (Keep this
  cover) or ``saved`` (its cover is saved). ``review.saved_covers.save`` (and the desktop's own
  late save) accepts a picture only for an approval that still stands (it is still the
  proposal's newest approval) and only while nothing it said rules the picture out
  (``late_picture_allowed``): the picture an approval recorded as pending is accepted, before
  or after the Apply; before the Apply, so is a picture for an approval that said nothing about
  its cover. After Keep this cover or another saved cover, or for a proposal already applied
  that recorded no pending picture, it is refused.
* **Sealed** (``saved-cover-seals-v1``): an Apply's confirmation listed the cover (its preview's
  ``saved_covers``). The Apply records the seal once its tags are committed, before it writes the
  cover. A cover written is settled and its seal removed; one held or failed keeps it, and only
  a sealed cover is written by a start-up catch-up, and only into the file exactly as that
  Apply left it (its journal's result): once the file is anything else, the seal is removed
  (0.8.65 second verification; a cover the desktop confirmed at that Apply's click is sealed
  too, until its confirmation is released, ``saved-cover-released-v1``). Every other cover
  still owed waits for a person's confirmation (Activity: **Write them now**).
* **Withdrawn at an Apply** (``saved-cover-withdrawals-v1``): Keep this cover ticked at the
  Apply's click. Recorded before the Apply with the proposal's newest committed Apply until
  then; the cover counts as withdrawn once a newer Apply of the proposal has committed (the
  Apply then revokes it and removes the entry). A failed Apply removes the entry, so the cover
  stays as it was; an entry a stopped process left is replaced at the track's next Apply.

Both are keyed by the proposal (``candidate_id``), which stays the same when a decision moves to
a new Library record. Each entry names what it was made for (the approval, or the picture and
the Apply), and is checked against that before it counts. Bounded: an entry is removed when it
is used or no longer applies, and at most :data:`MAXIMUM_ENTRIES` are kept.

Nothing here writes a media file.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel

PENDING_KEY: Final = "saved-cover-pending-v1"
SEALS_KEY: Final = "saved-cover-seals-v1"
WITHDRAWALS_KEY: Final = "saved-cover-withdrawals-v1"
RELEASED_KEY: Final = "saved-cover-released-v1"
MAXIMUM_ENTRIES: Final = 4096


@dataclass(frozen=True, slots=True)
class Seal:
    """An Apply's confirmation listed this proposal's saved cover (see the module)."""

    candidate_id: str
    sha256: str
    confirmation_id: str
    operation_id: str
    backup_retained: bool = True


def _read(session: Session, key: str) -> dict[str, dict[str, Any]]:
    model = session.get(AppSettingModel, key)
    if model is None:
        return {}
    try:
        document = json.loads(model.value)
    except (TypeError, ValueError):
        return {}
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, dict):
        return {}
    return {str(name): dict(value) for name, value in entries.items() if isinstance(value, dict)}


def _write(session: Session, key: str, entries: Mapping[str, Mapping[str, Any]]) -> None:
    kept = dict(entries)
    if len(kept) > MAXIMUM_ENTRIES:
        newest = sorted(kept.items(), key=lambda item: str(item[1].get("at") or ""))
        kept = dict(newest[-MAXIMUM_ENTRIES:])
    model = session.get(AppSettingModel, key)
    now = datetime.now(UTC)
    if model is None:
        if not kept:
            return
        model = AppSettingModel(key=key, value="", updated_at=now)
        session.add(model)
    model.value = json.dumps(
        {"schema_version": 1, "entries": kept},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    model.updated_at = now
    session.flush()


def _approval_id(session: Session, candidate_id: str) -> str | None:
    """The track's approval of ``candidate_id`` now (its newest approved Review decision)."""

    from sqlalchemy import select

    from beatneat.db.models import IdentificationCandidateModel, ReviewDecisionModel

    candidate = session.get(IdentificationCandidateModel, candidate_id)
    if candidate is None or candidate.status not in {"selected", "applied"}:
        return None
    return session.scalar(
        select(ReviewDecisionModel.id)
        .where(
            ReviewDecisionModel.candidate_id == candidate_id,
            ReviewDecisionModel.inventory_record_id == candidate.inventory_record_id,
            ReviewDecisionModel.decision == "approved",
        )
        .order_by(ReviewDecisionModel.sequence.desc())
        .limit(1)
    )


# -- pending ---------------------------------------------------------------------------------


def _record(session: Session, candidate_id: str, state: str, image_url: str = "") -> bool:
    approval = _approval_id(session, candidate_id)
    if approval is None:
        return False
    entries = _read(session, PENDING_KEY)
    entries[candidate_id] = {
        "approval_id": approval,
        "state": state,
        "image_url": str(image_url),
        "at": datetime.now(UTC).isoformat(),
    }
    _write(session, PENDING_KEY, entries)
    return True


def record_pending(session: Session, *, candidate_id: str, image_url: str) -> bool:
    """In the approval's transaction (after the approval is recorded): the cover chosen with it
    is still being downloaded. Returns False (nothing recorded) when there is no approval."""

    return bool(image_url) and _record(session, candidate_id, "pending", image_url)


def record_kept_current(session: Session, candidate_id: str) -> bool:
    """In the approval's transaction: the approval keeps the file's current cover."""

    return _record(session, candidate_id, "kept_current")


def record_saved(session: Session, candidate_id: str) -> bool:
    """In the approval's (or the late save's) transaction: its cover is saved."""

    return _record(session, candidate_id, "saved")


def clear_pending(session: Session, candidate_id: str) -> None:
    """Forget what the approval said about its cover (a cover withdrawn at an Apply)."""

    entries = _read(session, PENDING_KEY)
    if entries.pop(candidate_id, None) is not None:
        _write(session, PENDING_KEY, entries)


def late_picture_allowed(
    session: Session, *, candidate_id: str, image_url: str, applied: bool
) -> bool:
    """Whether a picture that arrives after the approval of ``candidate_id`` may be saved with
    it (see the module): the approval still stands, and either it recorded this picture as
    pending, or (``applied`` False) it said nothing about its cover."""

    approval = _approval_id(session, candidate_id)
    if approval is None:
        return False
    entry = _read(session, PENDING_KEY).get(candidate_id)
    if entry is None or entry.get("approval_id") != approval:
        return not applied
    state = entry.get("state")
    if state == "pending":
        return str(entry.get("image_url") or "") == str(image_url or "")
    return False


# -- sealed ----------------------------------------------------------------------------------


def seal(
    session: Session,
    *,
    candidate_id: str,
    sha256: str,
    confirmation_id: str,
    operation_id: str,
    backup_retained: bool = True,
) -> None:
    """In the Apply's own transaction after its tags (see the module)."""

    entries = _read(session, SEALS_KEY)
    entries[candidate_id] = {
        "sha256": sha256.lower(),
        "confirmation_id": confirmation_id,
        "operation_id": operation_id,
        "backup_retained": backup_retained,
        "at": datetime.now(UTC).isoformat(),
    }
    _write(session, SEALS_KEY, entries)


def seal_of(session: Session, candidate_id: str) -> Seal | None:
    entry = _read(session, SEALS_KEY).get(candidate_id)
    if entry is None:
        return None
    try:
        return Seal(
            candidate_id=candidate_id,
            sha256=str(entry["sha256"]),
            confirmation_id=str(entry["confirmation_id"]),
            operation_id=str(entry["operation_id"]),
            # Seals from an older build may have promised a backup. Only an explicit
            # database-history choice allows the writer to release it.
            backup_retained=entry.get("backup_retained") is not False,
        )
    except KeyError:
        return None


def unseal(session: Session, candidate_id: str) -> None:
    """The sealed cover was written, withdrawn or replaced."""

    entries = _read(session, SEALS_KEY)
    if entries.pop(candidate_id, None) is not None:
        _write(session, SEALS_KEY, entries)


def release(
    session: Session,
    *,
    candidate_id: str,
    operation_id: str,
    decision_id: str | None = None,
    backup_retained: bool | None = None,
) -> None:
    """Require Write them now after a stop or changed file. Preserve any backup promise
    for this exact Apply and saved picture without granting startup permission."""

    entries = _read(session, RELEASED_KEY)
    entries[candidate_id] = {
        "operation_id": operation_id,
        "decision_id": decision_id,
        "backup_retained": backup_retained,
        "at": datetime.now(UTC).isoformat(),
    }
    _write(session, RELEASED_KEY, entries)


def released(session: Session) -> dict[str, dict[str, Any]]:
    """The Apply and optional saved decision and backup choice for each manual write."""
    return _read(session, RELEASED_KEY)


# -- withdrawn at an Apply -------------------------------------------------------------------


def record_withdrawals(session: Session, decisions: Mapping[str, tuple[str, str | None]]) -> None:
    """Before an Apply (in its authorization's transaction): Keep this cover was ticked for
    these saved covers. ``decisions``: decision id to its proposal's ``candidate_id`` and that
    proposal's newest committed Apply before this one (None: none). Each counts as withdrawn
    once a newer Apply of its proposal has committed (see the module)."""

    if not decisions:
        return
    entries = _read(session, WITHDRAWALS_KEY)
    now = datetime.now(UTC).isoformat()
    for decision_id, (candidate_id, before) in decisions.items():
        entries[decision_id] = {"candidate_id": candidate_id, "applied_before": before, "at": now}
    _write(session, WITHDRAWALS_KEY, entries)


def withdrawals(session: Session) -> dict[str, tuple[str, str | None]]:
    """Every recorded withdrawal: decision id to (``candidate_id``, the newest committed Apply
    of the proposal before the one it is withdrawn with)."""

    found: dict[str, tuple[str, str | None]] = {}
    for decision_id, entry in _read(session, WITHDRAWALS_KEY).items():
        candidate_id, before = entry.get("candidate_id"), entry.get("applied_before")
        if isinstance(candidate_id, str) and (before is None or isinstance(before, str)):
            found[decision_id] = (candidate_id, before)
    return found


def withdrawn_with(
    marks: Mapping[str, tuple[str, str | None]], decision_id: str, applied: str | None
) -> bool:
    """Whether the saved cover ``decision_id`` was withdrawn by an Apply that has committed:
    Keep this cover was recorded for it, and the proposal's newest committed Apply
    (``applied``) is a newer one than the one before that click."""

    mark = marks.get(decision_id)
    return mark is not None and applied is not None and applied != mark[1]


def clear_withdrawals(session: Session, decision_ids: Iterable[str]) -> None:
    """The withdrawals were carried out (the Apply committed) or are void (it failed)."""

    entries = _read(session, WITHDRAWALS_KEY)
    removed = [decision for decision in decision_ids if entries.pop(decision, None) is not None]
    if removed:
        _write(session, WITHDRAWALS_KEY, entries)


__all__ = [
    "MAXIMUM_ENTRIES",
    "PENDING_KEY",
    "RELEASED_KEY",
    "SEALS_KEY",
    "WITHDRAWALS_KEY",
    "Seal",
    "clear_pending",
    "clear_withdrawals",
    "late_picture_allowed",
    "record_kept_current",
    "record_pending",
    "record_saved",
    "record_withdrawals",
    "release",
    "released",
    "seal",
    "seal_of",
    "unseal",
    "withdrawals",
    "withdrawn_with",
]

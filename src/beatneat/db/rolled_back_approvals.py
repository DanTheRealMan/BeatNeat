"""Approvals a failed Apply marked as used, though their write was put back (0.8.63).

Example (production, 2026-11-29): a Review Bulk Apply of 23 files on 0.8.61 wrote 17 files,
was refused at the 18th (MPEG Layer II audio under an .mp3 name) and put every written file
back from its verified backup. Each member's projection had consumed its approved candidate
(``identification_candidates.status`` ``selected`` -> ``applied``) and reset its record for the
written bytes; the compensating Undo reset it again for the restored bytes. The 17 files kept
their old tags, yet Review showed them as applied and the Approved queue no longer offered
them. 0.8.62's ``db/review_state_checkpoint`` keeps the approvals of a batch compensated from
then on; this module finds the ones stranded before it and puts them back.

* :func:`find_put_backs` reads the journals, never a file payload: every file Undo (the partial
  index ``ix_file_event_undo_parent``), the batch events that name them (``MEMBER_ROLLED_BACK``: a
  failed batch's compensation; ``MEMBER_UNDONE``: a Bulk Undo on request), and every file Apply
  that recovery rolled back after its projection had run (``RECOVERED_NOT_PROMOTED`` with a
  ``PROJECTION_UPDATED`` event). Each is a :class:`PutBack` with the decision the write
  consumed and the bytes from before it (``before_size_bytes`` and ``before_sha256``).
* :func:`approval_facts` answers for one put-back whether its approval can come back, from the
  database alone: exactly what the give-back would stand on (:class:`ApprovalFacts`), or why not
  (:class:`Blocked`). It asks everything again wherever it is called: in the preview and, under
  SQLite's write lock, in the transaction that changes the record.
* The bytes the file may hold are proved by a full SHA-256: the ones from before the write, or the
  ones from before the repairs this Apply itself ran first and its compensation undid
  (:func:`_repairs_of_this_apply`).
* :func:`restore_approval` gives one record the approved, ready-to-write state the checkpoint
  would have left (the candidate ``selected``; the record's research run, fingerprint,
  identification and Review state ``approved``). :func:`undo_restore` puts back exactly what it
  held, ``pipeline_updated_at`` included, and only while the whole row, the record's candidates
  and every later intent (``db/later_intent``) are as the restore left them. Both run inside
  the journal's transaction (:data:`APPROVAL_RESTORE_SPEC`, migration
  ``0161_approval_restore_events``).

Nothing here reads or writes a file.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.mutation_plan import MutationManifest, deserialize_mutation_manifest
from beatneat.db.compressed_text import compression_enabled
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.later_intent import ApprovalMoment, authority_stamp, later_intent, utc
from beatneat.db.left_out_files import GONE, UNREACHABLE, LeftOut
from beatneat.db.models import (
    FileTransactionEventModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.moved_places import earlier_places
from beatneat.db.plex_repair_journal import JournalSpec
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    ReviewState,
    confidence_band_for,
    release_confidence_band_for,
)

# One entry per record put back (``restore_id``); the run is one execute; the scope is the
# file's path as it was. ``STARTED`` (what the record held, what it gets and the journal
# evidence) and ``RESTORED`` are written in the one transaction that changes the record;
# ``RESTORED`` -> ``UNDONE`` when Undo puts back what it held.
APPROVAL_RESTORE_SPEC: Final = JournalSpec(
    table="approval_restore_events",
    entry_column="restore_id",
    scope_column="source_path",
    scope_chars=32767,
    event_types=frozenset({"STARTED", "RESTORED", "UNDONE"}),
    transitions=frozenset({("STARTED", "RESTORED"), ("RESTORED", "UNDONE")}),
    terminal=frozenset({"UNDONE"}),
    label="approval restore",
)

PutBackKind = Literal["failed_batch", "recovered", "batch_unfinished", "undone_on_request"]
# The kinds whose put-back no one asked for: a failed batch's compensation, a recovery.
AUTOMATIC_KINDS: Final[frozenset[str]] = frozenset({"failed_batch", "recovered"})
# A batch whose compensation finished.
_BATCH_ROLLED_BACK: Final = frozenset({"ROLLED_BACK", "RECOVERED_ROLLED_BACK"})
_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_CHUNK: Final = 400

# The record's columns a restore changes, in the order they are journaled.
RESTORED_COLUMNS: Final[tuple[str, ...]] = (
    "current_identification_run_id",
    "current_fingerprint_id",
    "fingerprint_state",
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
    "pipeline_updated_at",
)
_DATETIME_COLUMNS: Final = frozenset({"fingerprinted_at", "identified_at", "pipeline_updated_at"})
# The fingerprint rows a restore can make current again: the audio's own Chromaprint print, or
# the anchor of the reviewer's own values. An "unavailable" anchor's state (failed or too
# short) was not journaled, so such a record is left out.
RESTORABLE_FINGERPRINTS: Final = frozenset({"chromaprint", "manual"})
# The repairs an Apply ran first are undone right after its batch is put back; one undone later
# was undone by someone.
_REPAIR_UNDO_WINDOW: Final = timedelta(minutes=15)
_SHA256: Final = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class PutBack:
    """One journaled write of an approval that was put back afterwards."""

    kind: PutBackKind
    apply_operation_id: str
    undo_operation_id: str | None
    batch_operation_id: str | None
    batch_state: str | None
    member_index: int | None
    member_count: int | None
    failed_position: int | None
    approval_kept: bool
    decision_id: str
    before_size_bytes: int | None
    before_sha256: str | None
    # When the write was journaled as intended, and when its batch (a single Apply: its recovery)
    # ended.
    applied_at: datetime
    ended_at: datetime
    sequence: int
    occurred_at: datetime

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "apply_operation_id": self.apply_operation_id,
            "undo_operation_id": self.undo_operation_id,
            "batch_operation_id": self.batch_operation_id,
            "batch_state": self.batch_state,
            "member_position": None if self.member_index is None else self.member_index + 1,
            "member_count": self.member_count,
            "failed_position": self.failed_position,
            "put_back_at": self.occurred_at.isoformat(),
            "before_size_bytes": self.before_size_bytes,
            "before_sha256": self.before_sha256,
        }


def _chunks(values: Sequence[str]) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), _CHUNK):
        yield values[start : start + _CHUNK]


def _in(name: str, values: Sequence[str]) -> tuple[str, dict[str, str]]:
    names = ", ".join(f":{name}{index}" for index in range(len(values)))
    return names, {f"{name}{index}": value for index, value in enumerate(values)}


def _first_events(session: Session, operation_ids: Sequence[str]) -> dict[str, tuple[Any, ...]]:
    """Each file operation's decision and before identity (its first event's plain columns)."""

    found: dict[str, tuple[Any, ...]] = {}
    for chunk in _chunks(list(dict.fromkeys(operation_ids))):
        names, values = _in("op", chunk)
        for row in session.execute(
            text(
                "SELECT operation_id, manifest_decision_id, before_size_bytes, before_sha256, "  # nosec B608 # bound values
                f"occurred_at FROM file_transaction_events WHERE operation_id IN ({names}) "
                "AND event_index = 1"
            ),
            values,
        ):
            pause_for_gui()
            found[str(row[0])] = (row[1], row[2], row[3], row[4])
    return found


def _last_events(session: Session, operation_ids: Sequence[str]) -> dict[str, tuple[str, int, Any]]:
    """Each file operation's newest event: its type, sequence and time."""

    found: dict[str, tuple[str, int, Any]] = {}
    for chunk in _chunks(list(dict.fromkeys(operation_ids))):
        names, values = _in("op", chunk)
        for row in session.execute(
            text(
                "SELECT e.operation_id, e.event_type, e.sequence, e.occurred_at "  # nosec B608 # bound values
                "FROM file_transaction_events AS e JOIN ("
                "SELECT operation_id, max(event_index) AS last_index FROM file_transaction_events "
                f"WHERE operation_id IN ({names}) GROUP BY operation_id) AS t "
                "ON t.operation_id = e.operation_id AND t.last_index = e.event_index"
            ),
            values,
        ):
            pause_for_gui()
            found[str(row[0])] = (str(row[1]), int(row[2]), row[3])
    return found


def _projected(session: Session, operation_ids: Sequence[str]) -> set[str]:
    """The file operations whose projection ran (it consumes an Apply's approval)."""

    found: set[str] = set()
    for chunk in _chunks(list(dict.fromkeys(operation_ids))):
        names, values = _in("op", chunk)
        found.update(
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT DISTINCT operation_id FROM file_transaction_events "  # nosec B608 # bound values
                    f"WHERE operation_id IN ({names}) AND event_type = 'PROJECTION_UPDATED'"
                ),
                values,
            )
        )
    return found


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def find_put_backs(session: Session) -> list[PutBack]:
    """Every journaled write whose bytes were put back afterwards (see the module), oldest
    first. Read-only; file payloads are never decoded (a batch event's is plain JSON).

    The window counts them each time that Tools opens. Between two rows the count waits for a busy
    window (``pause_for_gui``): another page that opened meanwhile stopped for up to 0.2 s."""

    undos = []
    for row in session.execute(
        text(
            "SELECT DISTINCT operation_id, parent_operation_id FROM file_transaction_events "
            "INDEXED BY ix_file_event_undo_parent "
            "WHERE transaction_kind = 'file_undo' AND parent_operation_id IS NOT NULL"
        )
    ):
        pause_for_gui()
        undos.append((str(row[0]), str(row[1])))
    batch_members: dict[str, tuple[str, str, Mapping[str, Any]]] = {}
    for operation_id, event_type, document in session.execute(
        text(
            "SELECT operation_id, event_type, payload_document FROM bulk_file_transaction_events "
            "WHERE event_type IN ('MEMBER_ROLLED_BACK', 'MEMBER_UNDONE') ORDER BY sequence"
        )
    ):
        try:
            payload = json.loads(str(document))
        except ValueError:
            continue
        undo_id = payload.get("undo_operation_id") if isinstance(payload, dict) else None
        if isinstance(undo_id, str):
            batch_members[undo_id] = (str(operation_id), str(event_type), payload)
    batch_ids = sorted({batch for batch, _type, _payload in batch_members.values()})
    batch_terminal: dict[str, tuple[str, Mapping[str, Any], Any]] = {}
    for chunk in _chunks(batch_ids):
        names, values = _in("op", chunk)
        for operation_id, event_type, document, ended in session.execute(
            text(
                "SELECT e.operation_id, e.event_type, e.payload_document, e.occurred_at "  # nosec B608 # bound values
                "FROM bulk_file_transaction_events AS e JOIN ("
                "SELECT operation_id, max(event_index) AS last_index "
                f"FROM bulk_file_transaction_events WHERE operation_id IN ({names}) "
                "GROUP BY operation_id) AS t "
                "ON t.operation_id = e.operation_id AND t.last_index = e.event_index"
            ),
            values,
        ):
            try:
                payload = json.loads(str(document))
            except ValueError:
                payload = {}
            batch_terminal[str(operation_id)] = (
                str(event_type),
                payload if isinstance(payload, dict) else {},
                ended,
            )
    recovered = [
        str(row[0])
        for row in session.execute(
            text(
                "SELECT DISTINCT operation_id FROM file_transaction_events "
                "WHERE event_type = 'RECOVERED_NOT_PROMOTED' AND transaction_kind = 'file_apply'"
            )
        )
    ]
    applies = [parent for _undo, parent in undos] + recovered
    firsts = _first_events(session, applies)
    lasts = _last_events(session, applies + [undo for undo, _parent in undos])
    projected = _projected(session, recovered)
    found: list[PutBack] = []
    for undo_id, apply_id in undos:
        pause_for_gui()
        first = firsts.get(apply_id)
        undo_last = lasts.get(undo_id)
        apply_last = lasts.get(apply_id)
        if (
            first is None
            or not first[0]
            or undo_last is None
            or apply_last is None
            or undo_last[0] not in _COMMITTED
            or apply_last[0] not in _COMMITTED
        ):
            continue
        batch = batch_members.get(undo_id)
        kind: PutBackKind = "undone_on_request"
        batch_id = batch_state = None
        member_index = member_count = failed_position = None
        kept = False
        ended_at = utc(undo_last[2])
        if batch is not None:
            batch_id, event_type, payload = batch
            state, terminal, ended = batch_terminal.get(batch_id, ("", {}, None))
            batch_state = state or None
            member_index = _int(payload.get("member_index"))
            member_count = _int(payload.get("member_count"))
            failed = _int(terminal.get("failed_member_index"))
            failed_position = None if failed is None else failed + 1
            kept = payload.get("approval_kept") is True
            ended_at = max(ended_at, utc(ended))
            if event_type == "MEMBER_ROLLED_BACK":
                kind = "failed_batch" if state in _BATCH_ROLLED_BACK else "batch_unfinished"
        found.append(
            PutBack(
                kind=kind,
                apply_operation_id=apply_id,
                undo_operation_id=undo_id,
                batch_operation_id=batch_id,
                batch_state=batch_state,
                member_index=member_index,
                member_count=member_count,
                failed_position=failed_position,
                approval_kept=kept,
                decision_id=str(first[0]),
                before_size_bytes=_int(first[1]),
                before_sha256=first[2] if isinstance(first[2], str) else None,
                applied_at=utc(first[3]),
                ended_at=ended_at,
                sequence=undo_last[1],
                occurred_at=utc(undo_last[2]),
            )
        )
    for apply_id in recovered:
        first = firsts.get(apply_id)
        last = lasts.get(apply_id)
        if first is None or not first[0] or last is None or apply_id not in projected:
            continue
        if last[0] != "RECOVERED_NOT_PROMOTED":
            continue
        found.append(
            PutBack(
                kind="recovered",
                apply_operation_id=apply_id,
                undo_operation_id=None,
                batch_operation_id=None,
                batch_state=None,
                member_index=None,
                member_count=None,
                failed_position=None,
                approval_kept=False,
                decision_id=str(first[0]),
                before_size_bytes=_int(first[1]),
                before_sha256=first[2] if isinstance(first[2], str) else None,
                applied_at=utc(first[3]),
                ended_at=utc(last[2]),
                sequence=last[1],
                occurred_at=utc(last[2]),
            )
        )
    found.sort(key=lambda item: item.sequence)
    return found


def committed_writes_not_put_back(
    session: Session, decision_ids: Sequence[str], put_back: Iterable[PutBack]
) -> set[str]:
    """The decisions with a committed file Apply that no put-back undid: a successful write."""

    undone = {item.apply_operation_id for item in put_back}
    found: set[str] = set()
    for chunk in _chunks(list(dict.fromkeys(decision_ids))):
        names, values = _in("d", chunk)
        for decision_id, operation_id in session.execute(
            text(
                "SELECT manifest_decision_id, operation_id FROM file_transaction_events "  # nosec B608 # bound values
                "INDEXED BY ix_file_event_apply_decision_id "
                f"WHERE transaction_kind = 'file_apply' AND manifest_decision_id IN ({names}) "
                "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')"
            ),
            values,
        ):
            if str(operation_id) not in undone:
                found.add(str(decision_id))
    return found


# The repairs an Apply ran first, put back with it ------------------------------------------


@dataclass(frozen=True, slots=True)
class UndoneRepair:
    """A repair Apply ran before its tags (0.8.61) that its compensation undid: the final-frame
    trim (``audio_repair_receipts``) or a lossless repair (``audio_repair_events``)."""

    kind: str
    operation_id: str
    before_sha256: str
    after_sha256: str
    made_at: datetime
    undone_at: datetime

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "operation_id": self.operation_id,
            "before_sha256": self.before_sha256,
            "after_sha256": self.after_sha256,
        }


def _undone_repairs(session: Session, record_id: int, path: str) -> list[UndoneRepair]:
    """Every undone repair of this record's file at this exact path."""

    found = [
        UndoneRepair(
            kind="final_frames",
            operation_id=str(row[0]),
            before_sha256=str(row[1]),
            after_sha256=str(row[2]),
            made_at=utc(row[3]),
            undone_at=utc(row[4]),
        )
        for row in session.execute(
            text(
                "SELECT operation_id, before_sha256, after_sha256, created_at, undone_at "
                "FROM audio_repair_receipts WHERE path = :path "
                "AND inventory_record_id = :record AND undone_at IS NOT NULL"
            ),
            {"path": path, "record": record_id},
        )
    ]
    steps: dict[str, dict[str, tuple[Mapping[str, Any], datetime]]] = {}
    for repair_id, event_type, document, occurred_at in session.execute(
        text(
            "SELECT repair_id, event_type, payload_document, occurred_at FROM audio_repair_events "
            "WHERE source_path = :path ORDER BY repair_id, event_index"
        ),
        {"path": path},
    ):
        try:
            payload = json.loads(str(document))
        except ValueError:
            continue
        details = payload.get("details") if isinstance(payload, dict) else None
        steps.setdefault(str(repair_id), {})[str(event_type)] = (
            details if isinstance(details, dict) else {},
            utc(occurred_at),
        )
    for repair_id, events in steps.items():
        if not {"STARTED", "REPAIRED", "UNDONE"} <= set(events):
            continue
        before = events["STARTED"][0].get("sha256")
        after = events["REPAIRED"][0].get("sha256")
        if isinstance(before, str) and isinstance(after, str):
            found.append(
                UndoneRepair(
                    kind=str(events["STARTED"][0].get("kind") or "lossless_repair"),
                    operation_id=repair_id,
                    before_sha256=before,
                    after_sha256=after,
                    made_at=events["STARTED"][1],
                    undone_at=events["UNDONE"][1],
                )
            )
    return found


@dataclass(frozen=True, slots=True)
class AcceptedIdentity:
    """The exact bytes the file may hold: from before the write, or from before the repairs
    (``repairs``, oldest first) this Apply ran first and its compensation undid."""

    size_bytes: int
    sha256: str
    repairs: tuple[UndoneRepair, ...] = ()


def _confirmed_changes(
    session: Session, decision_id: str
) -> list[tuple[MutationManifest, datetime]]:
    """The exact changes an approval was bound to at each confirmation, with their times."""

    found: list[tuple[MutationManifest, datetime]] = []
    for snapshot in session.scalars(
        select(ReviewExecutionSnapshotModel).where(
            ReviewExecutionSnapshotModel.decision_id == decision_id
        )
    ):
        try:
            manifest = deserialize_mutation_manifest(snapshot.manifest_document)
        except ValueError:
            continue
        found.append((manifest, utc(snapshot.created_at)))
    return found


def _repairs_of_this_apply(
    session: Session, put_back: PutBack, record_id: int, manifest: MutationManifest
) -> AcceptedIdentity | None:
    """The bytes from before the repairs this exact Apply ran, when its compensation undid them.

    Each link is proved, never guessed from adjacent digests alone:

    * the repairs lead, digest to digest, to the exact bytes the write started from, and each is
      of this record's file at this path;
    * the approval was bound, at the Apply's confirmation, to the bytes from before the first
      repair, and bound again, after the last one, to the write that was made: so the repairs
      were made inside this Apply, between those two confirmations;
    * every one was undone after the write's put-back had ended, within a few minutes, newest
      first: so this Apply's compensation undid them.
    """

    repairs = _undone_repairs(session, record_id, str(manifest.source.path))
    chain: list[UndoneRepair] = []
    wanted = manifest.source.sha256_hex
    while True:
        links = [item for item in repairs if item.after_sha256 == wanted and item not in chain]
        if len(links) != 1:
            break
        chain.insert(0, links[0])
        wanted = links[0].before_sha256
    if not chain:
        return None
    confirmed = _confirmed_changes(session, put_back.decision_id)
    written_at = [when for item, when in confirmed if item.manifest_id == manifest.manifest_id]
    first = [
        (item, when)
        for item, when in confirmed
        if item.source.sha256_hex == chain[0].before_sha256
        and normalize_path(item.source.path) == normalize_path(manifest.source.path)
    ]
    if not written_at or not first:
        return None
    original, bound_at = max(first, key=lambda pair: pair[1])
    made = [item.made_at for item in chain]
    undone = [item.undone_at for item in chain]
    if (
        any(not _SHA256.fullmatch(item.before_sha256) for item in chain)
        or bound_at > made[0]
        or made != sorted(made)
        or not made[-1] <= min(written_at) <= put_back.applied_at
        or undone != sorted(undone, reverse=True)
        or min(undone) < put_back.ended_at
        or max(undone) > put_back.ended_at + _REPAIR_UNDO_WINDOW
    ):
        return None
    return AcceptedIdentity(original.source.size_bytes, chain[0].before_sha256, tuple(chain))


# Whether an approval can come back -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Blocked:
    """Why an approval cannot come back (``gone``: its file is no longer in the library)."""

    reason: str
    detail: str = ""
    gone: bool = False


@dataclass(frozen=True, slots=True)
class ApprovalFacts:
    """Everything a give-back stands on in the database: the same facts, or nothing is given."""

    put_back: PutBack
    record_id: int
    path: str
    normalized_path: str
    size_bytes: int
    modified_time_ns: int
    decision_id: str
    candidate_id: str
    run_id: str
    fingerprint_id: int
    accepted: tuple[AcceptedIdentity, ...]
    # The whole row, the record's candidates, and how far every later intent had got.
    row_sha256: str
    candidates_sha256: str
    authority_sha256: str


def _digest(value: object) -> str:
    document = json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)
    return hashlib.sha256(document.encode("utf-8", "surrogatepass")).hexdigest()


def row_columns() -> list[str]:
    """Every column of a record, by name."""

    return [str(column.name) for column in InventoryRecordModel.__table__.columns]


def row_digest(session: Session, record_id: int, columns: Sequence[str]) -> str | None:
    """The digest of a record's row over ``columns`` (None: there is no such row or column)."""

    table = InventoryRecordModel.__table__
    if any(name not in table.columns for name in columns):
        return None
    session.flush()
    row = session.execute(
        select(*(table.columns[name] for name in columns)).where(table.columns["id"] == record_id)
    ).first()
    return None if row is None else _digest(dict(zip(columns, row, strict=True)))


def candidates_digest(session: Session, record_id: int) -> str:
    """The digest of every candidate of a record: its status and research run."""

    session.flush()
    return _digest(
        [
            list(row)
            for row in session.execute(
                select(
                    IdentificationCandidateModel.id,
                    IdentificationCandidateModel.status,
                    IdentificationCandidateModel.identification_run_id,
                )
                .where(IdentificationCandidateModel.inventory_record_id == record_id)
                .order_by(IdentificationCandidateModel.id)
            )
        ]
    )


def _applied_manifest(session: Session, put_back: PutBack) -> MutationManifest | None:
    """The exact change the write was made from (its first journal event)."""

    event = session.scalar(
        select(FileTransactionEventModel).where(
            FileTransactionEventModel.operation_id == put_back.apply_operation_id,
            FileTransactionEventModel.event_index == 1,
        )
    )
    if event is None:
        return None
    try:
        payload = json.loads(event.payload_document)
        return deserialize_mutation_manifest(str(payload["manifest_document"]))
    except (ValueError, KeyError, TypeError):
        return None


def _row_problem(record: InventoryRecordModel, fingerprint_id: int, run_id: str) -> str | None:
    """Why the row is not as the put-back left it: without its approval, and either cleared for
    the restored bytes or (0.9.10: a verified write keeps a song's research) still on the run
    that made the approved proposal."""

    if record.review_state in {ReviewState.APPROVED.value, ReviewState.REJECTED.value}:
        return "newer_decision"
    cleared = (
        record.current_identification_run_id is None
        and record.confidence_score is None
        and record.release_confidence_score is None
        and record.provider_lookup_state == "not_started"
    )
    same_run = (
        record.current_identification_run_id == run_id
        and record.provider_lookup_state == "completed"
    )
    if (
        not (cleared or same_run)
        or record.review_state != ReviewState.NOT_READY.value
        or record.candidate_count
        or record.unresolved_reason is not None
        or record.identification_state
        not in {IdentificationState.IDENTIFIED.value, IdentificationState.NOT_STARTED.value}
    ):
        return "researched_since"
    untouched = (
        record.current_fingerprint_id is None
        and record.fingerprint_state == FingerprintState.NOT_STARTED.value
        and record.fingerprint_stored is None
        and not record.fingerprint_shared
    )
    same_print = (
        record.current_fingerprint_id == fingerprint_id
        and record.fingerprint_state == FingerprintState.READY.value
    )
    if not untouched and not same_print:
        return "fingerprinted_since"
    if record.outside_change_observed_at_ns is not None:
        return "file_changed"
    return None


def approval_facts(session: Session, put_back: PutBack) -> ApprovalFacts | Blocked | None:
    """What giving this put-back's approval back would stand on, or why it cannot come back
    (None: nothing to say about it: no Review approval, its candidate no longer applied, or an
    Undo on request that a later decision followed)."""

    decision = session.scalar(
        select(ReviewDecisionModel).where(ReviewDecisionModel.id == put_back.decision_id)
    )
    if (
        decision is None
        or decision.decision != "approved"
        or decision.provider in TRANSACTION_ONLY_PROVIDERS
    ):
        return None
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if candidate is not None and candidate.status != "applied":
        return None
    if put_back.kind == "undone_on_request":
        newest = session.scalar(
            select(func.max(ReviewDecisionModel.sequence)).where(
                ReviewDecisionModel.inventory_record_id == decision.inventory_record_id,
                ReviewDecisionModel.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
            )
        )
        return Blocked("undone_on_request") if newest == decision.sequence else None
    if put_back.kind == "batch_unfinished":
        return Blocked("batch_unfinished")
    record = session.get(InventoryRecordModel, decision.inventory_record_id)
    if record is None:
        return Blocked("record_gone", gone=True)
    if record.status == "unavailable":
        # 0.9.9: a file the last scan could not reach can be back. One that somebody deleted or
        # moved, or that BeatNeat took out of the Library, cannot.
        missed = LeftOut.of(session).reason(record.path, record.status, record.error_message)
        if missed == UNREACHABLE:
            return Blocked("not_at_scan")
        return Blocked("gone" if missed == GONE else "unavailable", gone=True)
    if put_back.approval_kept:
        return Blocked("kept_by_checkpoint")
    if candidate is None:
        return Blocked("candidate_gone")
    manifest = _applied_manifest(session, put_back)
    confirmed = (
        []
        if manifest is None
        else [
            when
            for item, when in _confirmed_changes(session, decision.id)
            if item.manifest_id == manifest.manifest_id
        ]
    )
    later = later_intent(
        session,
        ApprovalMoment(
            record_id=record.id,
            path=record.path,
            normalized_path=record.normalized_path,
            decision_id=decision.id,
            decision_sequence=decision.sequence,
            decided_at=utc(decision.decided_at),
            candidate_id=candidate.id,
            identification_run_id=candidate.identification_run_id,
            applied_at=max(utc(decision.decided_at), put_back.applied_at),
            put_back_at=put_back.occurred_at,
            put_back_sequence=put_back.sequence,
        ),
    )
    if later is not None:
        return Blocked(later.reason, later.detail)
    if record.status != "ok":
        return Blocked("not_readable")
    run = (
        session.get(IdentificationRunModel, candidate.identification_run_id)
        if candidate.identification_run_id
        else None
    )
    if run is None or run.inventory_record_id != record.id:
        return Blocked("research_gone")
    fingerprint = session.get(FingerprintModel, run.fingerprint_id)
    if fingerprint is None or fingerprint.algorithm not in RESTORABLE_FINGERPRINTS:
        return Blocked("fingerprint_unrestorable")
    problem = _row_problem(record, fingerprint.id, run.id)
    if problem is not None:
        return Blocked(problem)
    if manifest is None or not confirmed:
        return Blocked("evidence_missing")
    places = earlier_places(session, {record.id: record.path})[record.id]
    if normalize_path(manifest.source.path) not in {normalize_path(path) for path in places}:
        return Blocked("moved")
    if (
        put_back.before_size_bytes is None
        or put_back.before_sha256 is None
        or not _SHA256.fullmatch(put_back.before_sha256)
        or put_back.before_sha256 != manifest.source.sha256_hex
        or put_back.before_size_bytes != manifest.source.size_bytes
    ):
        return Blocked("evidence_missing")
    accepted = [AcceptedIdentity(put_back.before_size_bytes, put_back.before_sha256)]
    repaired = _repairs_of_this_apply(session, put_back, record.id, manifest)
    if repaired is not None:
        accepted.append(repaired)
    if int(record.size_bytes) not in {item.size_bytes for item in accepted}:
        unproved = repaired is None and any(
            item.after_sha256 == manifest.source.sha256_hex
            for path in places
            for item in _undone_repairs(session, record.id, path)
        )
        return Blocked("repair_unproved" if unproved else "file_changed")
    row = row_digest(session, record.id, row_columns())
    if row is None:
        return Blocked("record_gone", gone=True)
    stamp = authority_stamp(
        session,
        record_id=record.id,
        path=record.path,
        normalized_path=record.normalized_path,
    )
    return ApprovalFacts(
        put_back=put_back,
        record_id=record.id,
        path=record.path,
        normalized_path=record.normalized_path,
        size_bytes=int(record.size_bytes),
        modified_time_ns=int(record.modified_time_ns),
        decision_id=decision.id,
        candidate_id=candidate.id,
        run_id=run.id,
        fingerprint_id=fingerprint.id,
        accepted=tuple(accepted),
        row_sha256=row,
        candidates_sha256=candidates_digest(session, record.id),
        authority_sha256=_digest(stamp),
    )


# The restore ---------------------------------------------------------------------------------


def _journal_value(value: object) -> object:
    if isinstance(value, datetime):
        return utc(value).isoformat()
    return value


def record_state(model: InventoryRecordModel) -> dict[str, Any]:
    """The restored columns' values, as the journal keeps them."""

    return {name: _journal_value(getattr(model, name)) for name in RESTORED_COLUMNS}


def _column_value(name: str, value: object) -> object:
    if name in _DATETIME_COLUMNS and value is not None:
        return utc(value)
    if name == "fingerprint_shared":
        return bool(value)
    return value


class RestoreRefused(ValueError):
    """Something changed since the preview; nothing changed for this record."""

    def __init__(self, blocked: Blocked) -> None:
        super().__init__(blocked.reason)
        self.blocked = blocked


class UndoRefused(ValueError):
    """Something changed since the give-back; Undo changes nothing for this record."""


def restore_approval(session: Session, facts: ApprovalFacts) -> dict[str, Any]:
    """Put one record back to its approved, ready-to-write state (see the module).

    Called under SQLite's write lock: every fact is read again and must be the previewed one, else
    :class:`RestoreRefused`. Returns what the journal keeps: the restored columns before and
    after, the whole row, the candidates and every later intent as the give-back leaves them.
    """

    session.expire_all()
    current = approval_facts(session, facts.put_back)
    if current != facts:
        raise RestoreRefused(
            current if isinstance(current, Blocked) else Blocked("changed_since_preview")
        )
    model = session.get_one(InventoryRecordModel, facts.record_id)
    candidate = session.get_one(IdentificationCandidateModel, facts.candidate_id)
    fingerprint = session.get_one(FingerprintModel, facts.fingerprint_id)
    before = record_state(model)
    now = datetime.now(UTC)
    if model.current_fingerprint_id is None:
        shared = compression_enabled()
        model.fingerprint_stored = None if shared else fingerprint.fingerprint_payload
        model.fingerprint_shared = shared
        model.current_fingerprint_id = fingerprint.id
        model.fingerprint_duration_seconds = fingerprint.duration_ms / 1000
        model.fingerprinted_at = fingerprint.generated_at
        model.fingerprint_state = FingerprintState.READY.value
    model.current_identification_run_id = facts.run_id
    model.provider_lookup_state = "completed"
    model.identification_state = IdentificationState.IDENTIFIED.value
    model.confidence_score = candidate.recording_confidence_score
    model.recording_confidence_band = confidence_band_for(
        candidate.recording_confidence_score
    ).value
    model.release_confidence_score = candidate.release_confidence_score
    model.release_confidence_band = release_confidence_band_for(
        candidate.release_confidence_score
    ).value
    model.review_state = ReviewState.APPROVED.value
    model.unresolved_reason = None
    model.candidate_count = int(
        session.scalar(
            select(func.count())
            .select_from(IdentificationCandidateModel)
            .where(IdentificationCandidateModel.identification_run_id == facts.run_id)
        )
        or 0
    )
    if model.identified_at is None:
        model.identified_at = now
    model.pipeline_updated_at = now
    candidate.status = "selected"
    session.flush()
    columns = row_columns()
    return {
        "before": before,
        "after": record_state(model),
        "candidate_status": {"before": "applied", "after": "selected"},
        "row": {"columns": columns, "sha256": row_digest(session, model.id, columns)},
        "candidates_sha256": candidates_digest(session, model.id),
        "authority": authority_stamp(
            session,
            record_id=model.id,
            path=model.path,
            normalized_path=model.normalized_path,
        ),
    }


# What each part of the journaled authority means when it moved on.
_AUTHORITY_WORDS: Final[Mapping[str, str]] = {
    "review_decisions": "a newer decision exists for it",
    "reviewer_decisions": "a newer decision exists for it",
    "reviewer_decision_events": "a newer decision exists for it",
    "identification_runs": "it was researched again",
    "file_writes": "it was written, or a write of it was started",
    "confirmed_applies": "its Apply was confirmed",
    "browser_applies": "its Apply was confirmed in the browser",
    "cover_approvals": "a cover was approved for it",
    "planned_batches": "a planned batch decided about it",
    "removals": "it was removed from the library, or restored to it",
    "paths_left": "it was moved or renamed",
}


def undo_restore(session: Session, started: Mapping[str, Any]) -> None:
    """Put back exactly what one restored record held (``started``: the entry's STARTED details).

    Called under SQLite's write lock. :class:`UndoRefused`, and nothing changes, unless
    nothing changed since the give-back: every later intent, the whole row and every candidate
    are as it left them. A fresh approval, a decision or an Apply is never lost.
    """

    session.expire_all()
    record_id, candidate_id = started.get("record_id"), started.get("candidate_id")
    before, row = started.get("before"), started.get("row")
    if (
        not isinstance(record_id, int)
        or not isinstance(candidate_id, str)
        or not isinstance(before, dict)
        or set(before) != set(RESTORED_COLUMNS)
        or not isinstance(row, dict)
        or not isinstance(row.get("columns"), list)
    ):
        raise UndoRefused("The journal does not hold this file's exact earlier state.")
    model = session.get(InventoryRecordModel, record_id)
    candidate = session.get(IdentificationCandidateModel, candidate_id)
    if model is None or candidate is None:
        raise UndoRefused("The file's record or its proposal is gone.")
    authority = authority_stamp(
        session, record_id=model.id, path=model.path, normalized_path=model.normalized_path
    )
    journaled = started.get("authority")
    if authority != journaled:
        kept = journaled if isinstance(journaled, dict) else {}
        moved = [
            words
            for name, words in _AUTHORITY_WORDS.items()
            if authority.get(name) != kept.get(name)
        ]
        raise UndoRefused(
            "Since its approval was given back, "
            + " and ".join(dict.fromkeys(moved) or ["its decisions changed"])
            + "; it stays as it is."
        )
    if (
        row_digest(session, model.id, [str(name) for name in row["columns"]]) != row.get("sha256")
        or candidates_digest(session, model.id) != started.get("candidates_sha256")
        or candidate.status != "selected"
    ):
        raise UndoRefused(
            "Its Review state or its Library record changed since its approval was given back; "
            "it stays as it is."
        )
    for name in RESTORED_COLUMNS:
        setattr(model, name, _column_value(name, before.get(name)))
    if before.get("current_fingerprint_id") is None:
        # The restore made the fingerprint row's payload current; before it there was none.
        model.fingerprint_stored = None
    candidate.status = "applied"
    session.flush()
    session.refresh(model)
    if record_state(model) != before:
        raise UndoRefused("Its earlier state could not be put back exactly; it stays as it is.")


__all__ = [
    "APPROVAL_RESTORE_SPEC",
    "AUTOMATIC_KINDS",
    "RESTORABLE_FINGERPRINTS",
    "RESTORED_COLUMNS",
    "AcceptedIdentity",
    "ApprovalFacts",
    "Blocked",
    "PutBack",
    "RestoreRefused",
    "UndoRefused",
    "UndoneRepair",
    "approval_facts",
    "committed_writes_not_put_back",
    "find_put_backs",
    "record_state",
    "restore_approval",
    "undo_restore",
]

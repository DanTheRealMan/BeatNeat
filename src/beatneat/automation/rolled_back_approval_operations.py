"""``review.rolled_back_approvals.*``: approvals put back by a failed Apply (0.8.63).

Before 0.8.62 a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each one's approval marked as used: Review showed the file as applied
and its Approved queue no longer offered it, though its tags were never written. Production,
2026-11-29: a Bulk Apply of 23 files wrote 17, stopped at the 18th (MPEG Layer II audio under an
.mp3 name) and put the 17 back; an earlier Bulk Apply of 32 that morning had done the same to two
(Argent's "Hold Your Head Up" and Brian Auger's "Bumpin' on Sunset"). 0.8.62 keeps the approvals
of a batch put back from then on (``db/review_state_checkpoint``); this repair gives the earlier
ones theirs back.

* :meth:`RolledBackApprovalOperations.preview` (read-only; it reads each file to compare its
  SHA-256) lists every file whose approved decision's write the journal shows committed and then
  put back by a failed batch's compensation (or by transaction recovery), with nothing decided or
  done about it since (``db/later_intent``: every place the owner's or an agent's intent is
  kept), whose candidate is still marked applied and whose bytes on disk are exactly the ones
  from before the write. The journal's full SHA-256 proves them; after repairs this Apply ran
  first and its compensation undid, the bytes from before those repairs count. Each item has its
  title, artist, path, what was approved and why it qualifies. A file in doubt is left out with
  its reason (``left_out``). A file no longer in the library (its record unavailable, or the file
  gone from disk) is never offered: it is listed apart (``not_in_library``) with no action.
* :meth:`execute` (the preview's exact ``confirmation_id``) gives each file the approved,
  ready-to-write state 0.8.62's checkpoint would have left. It writes the database only, never a
  file. Each record is one unit: the file is read again (path, size, modification time, file id
  and SHA-256) and then, in one short transaction that holds SQLite's write lock from its start,
  the file is compared once more, every database fact is asked again, the record changes and is
  journaled (``approval_restore_events``), and the file is compared a last time before the
  commit. A record for which anything differs is left out, unchanged, with the reason. An error
  of one file leaves out that file and the next one is tried; an error every file would meet (the
  writer lease, the database) ends the run. Ctrl+C stops the rest.
* :meth:`undo` puts back exactly what each record held, under the same guarantees, and only while
  nothing about it changed since: its whole row, its candidates, its file and every later intent
  are as the give-back left them. Otherwise it stays as it is, with the reason.
* :meth:`notice` counts the files the preview would offer from the database alone (no file is
  read), for the desktop's one-line notice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import signal
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select, text
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import recovery_availability
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.source_revision import (
    SourceChangedError,
    SourceRead,
    read_source,
    require_unchanged,
)
from beatneat.db import sqlite_library
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.operation_run_repository import is_busy
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent, RepairJournal
from beatneat.db.rolled_back_approvals import (
    APPROVAL_RESTORE_SPEC,
    AUTOMATIC_KINDS,
    AcceptedIdentity,
    ApprovalFacts,
    Blocked,
    PutBack,
    RestoreRefused,
    UndoRefused,
    approval_facts,
    committed_writes_not_put_back,
    find_put_backs,
    restore_approval,
    undo_restore,
)
from beatneat.db.write_lock_wait import WriteLockWait
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS
from beatneat.installation_guard import InstallationChangedError

_LOGGER = logging.getLogger(__name__)

PREVIEW_OPERATION: Final = "review.rolled_back_approvals.preview"
EXECUTE_OPERATION: Final = "review.rolled_back_approvals.execute"
UNDO_OPERATION: Final = "review.rolled_back_approvals.undo"
# 0.9.9: the tool's name (until 0.9.8: Approvals put back by a failed Apply).
TOOL_NAME: Final = "Give back lost approvals"
NOT_IN_LIBRARY: Final = "File no longer in the library"
_CHUNK: Final = 400
MAX_RECORDS: Final = 5_000
# What reading a file, or comparing it with what was read, refuses with.
_FILE_ERRORS: Final = (OSError, SourceChangedError, MetadataMutationError)

# Why a file with a consumed approval is left out, in plain words.
LEFT_OUT_REASONS: Final[dict[str, str]] = {
    "newer_decision": (
        "A newer decision exists for this file, so its earlier approval is not brought back."
    ),
    "undone_on_request": (
        "Its write was undone on request with Undo, not put back by a failed Apply. Approve it "
        "again in Review if you still want it."
    ),
    "batch_unfinished": (
        "The Bulk Apply that wrote it still needs transaction recovery. Use Check and resolve "
        "in Activity first."
    ),
    "kept_by_checkpoint": (
        "The Bulk Apply that put it back kept its approval itself, so there is nothing to give "
        "back."
    ),
    "written_since": (
        "The file was written, or a write of it was started, since its write was put back."
    ),
    "researched_since": (
        "The file was researched again since its write was put back; decide its new proposal "
        "in Review."
    ),
    "fingerprinted_since": "The file was fingerprinted again since, with another result.",
    "candidate_gone": "Its approved proposal is no longer stored.",
    "research_gone": "The research its approval came from is no longer stored.",
    "evidence_missing": (
        "The journal does not hold the exact file this approval was confirmed and written for "
        "(its full SHA-256), so nothing proves that the file is unchanged. Approve it again in "
        "Review."
    ),
    "repair_unproved": (
        "A repair of the file was undone too, and the journal does not prove that this Apply ran "
        "it and undid it. Approve it again in Review."
    ),
    "fingerprint_unrestorable": (
        "Its audio has no fingerprint of its own, so its state before the write cannot be "
        "rebuilt exactly. Identify it again from the Library."
    ),
    "not_readable": (
        "The file cannot be read now, or its last scan could not read it. Scan it again first."
    ),
    "drive_away": ("Its drive or share cannot be reached now. Connect it, then check again."),
    "not_at_scan": (
        "The last scan did not find this file. Connect its drive or scan its folder, then check "
        "again."
    ),
    "file_changed": "The file changed since its write was put back.",
    "file_changed_since_preview": (
        "The file changed since the preview, so its approval was not given back."
    ),
    "changed_since_preview": (
        "Its record or its approval changed since the preview, so its approval was not given back."
    ),
    "moved": "The file is no longer at the path its write was put back to, or left it since.",
    "database_busy": (
        "The database was busy with another write, so its approval was not given back. Preview "
        "again."
    ),
    "writer_unavailable": (
        "BeatNeat could no longer write to the database here (another process writes to it, or "
        "this one is restarting), so its approval was not given back. Preview again."
    ),
    "failed": "An unexpected error stopped it, so its approval was not given back.",
    "cancelled": "The give-back was cancelled, so its approval was not given back.",
    "unclear": (
        "An error came right after its database change, and the journal could not be read, so it "
        "is not known whether its approval was given back. Undo reverses it if it was."
    ),
}
NOT_IN_LIBRARY_REASONS: Final[dict[str, str]] = {
    "unavailable": "It was removed from the library (its record is marked unavailable).",
    "gone": "The file is not on disk any more.",
    "missing": "The file is not on disk any more.",
    "record_gone": "Its record is no longer in the database.",
}
# What a left-out approval means for the preview (``outcome``, 0.9.9). It was not checked while its
# file could not be looked at; nothing is missing when the file was decided, written or researched
# again since, or left the Library; every other one is lost and cannot be given back here.
NOT_CHECKED: Final = "not_checked"
SETTLED: Final = "settled"
CANNOT: Final = "cannot"
_OUTCOMES: Final[Mapping[str, str]] = {
    **dict.fromkeys(("drive_away", "not_readable", "not_at_scan", "missing"), NOT_CHECKED),
    **dict.fromkeys(
        (
            "newer_decision",
            "undone_on_request",
            "kept_by_checkpoint",
            "written_since",
            "researched_since",
            "changed_since_preview",
            "unavailable",
            "gone",
            "record_gone",
        ),
        SETTLED,
    ),
}


def _chunks(values: Sequence[Any]) -> list[Sequence[Any]]:
    return [values[start : start + _CHUNK] for start in range(0, len(values), _CHUNK)]


def _when(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d at %H:%M UTC")


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def qualifying_reason(put_back: PutBack, *, repairs: int = 0) -> str:
    """Why a file qualifies, in plain words (Review's words for the batch and its files);
    ``repairs``: how many repairs Apply ran first and put back with the write."""

    when = _when(put_back.occurred_at)
    with_repairs = (
        ""
        if not repairs
        else ", with the repair Apply ran first"
        if repairs == 1
        else f", with the {repairs:,} repairs Apply ran first"
    )
    used = (
        "Its approval was marked as used, though nothing was written: the file still holds "
        "exactly its bytes from before the Apply."
    )
    if put_back.kind == "recovered":
        return f"Transaction recovery put back an interrupted Apply of this file on {when}. {used}"
    count = put_back.member_count
    position = None if put_back.member_index is None else put_back.member_index + 1
    wrote = (
        f"A Bulk Apply of {_plural(count, 'file')} wrote it"
        + (f" (file {position} of {count:,})" if position is not None else "")
        if count
        else "A Bulk Apply wrote it"
    )
    stopped = (
        f", stopped at file {put_back.failed_position:,}"
        if put_back.failed_position is not None
        else ", stopped at another file"
    )
    return (
        f"{wrote}{stopped} and put it back from its verified backup on {when}{with_repairs}. {used}"
    )


def left_out_text(reason: str, detail: str = "") -> str:
    """Why a file is left out, in plain words, with what was found ("kept as reviewed on …")."""

    words = LEFT_OUT_REASONS.get(reason)
    if words is None:
        words = f"{NOT_IN_LIBRARY}: {NOT_IN_LIBRARY_REASONS[reason]}"
    return f"{words.rstrip('.')}: {detail}." if detail else words


def _preview_summary(count: int, outcomes: Mapping[str, int]) -> str:
    """What the preview found. "None needs giving back" only when every one was looked at."""

    said = []
    if count:
        said.append(f"{_plural(count, 'approval')} put back by a failed Apply can be given back")
    if unread := outcomes.get(NOT_CHECKED, 0):
        said.append(f"{_plural(unread, 'approval')} could not be checked (the file cannot be read)")
    if lost := outcomes.get(CANNOT, 0):
        said.append(f"{_plural(lost, 'approval')} cannot be given back")
    return "; ".join(said) or "No approval put back by a failed Apply needs giving back"


def _stops_the_run(error: Exception) -> bool:
    """Whether every file would meet the error: the writer lease, a busy or failing database
    (a constraint or a value the database refuses is the one record's)."""

    if isinstance(error, DBAPIError):
        return not isinstance(error, IntegrityError | DataError)
    return isinstance(
        error,
        (
            WriterLeaseUnavailableError,
            InstallationChangedError,
            PoolTimeoutError,
            *sqlite_library.error_types(),
        ),
    )


def _failure(error: Exception) -> Blocked:
    """An unexpected error, in plain words (the log has its traceback)."""

    if is_busy(error):
        return Blocked("database_busy")
    if isinstance(error, WriterLeaseUnavailableError | InstallationChangedError):
        return Blocked("writer_unavailable")
    if isinstance(error, DBAPIError):
        return Blocked("failed", " ".join(str(error.orig).split()).rstrip(".")[:200])
    words = " ".join(str(error).split()).rstrip(".")[:200]
    named = f"{type(error).__name__}: {words}" if words else type(error).__name__
    return Blocked("failed", f"{named} (the log has the details)")


@contextmanager
def _ctrl_c() -> Iterator[Callable[[], bool]]:
    """Whether Ctrl+C was pressed, asked between two files and while waiting for the database.

    In the command line every Ctrl+C while a run gives approvals back, also a second one, only
    stops the rest: wherever it comes, the result with its run id still comes back. Elsewhere
    (another thread, another handler) nothing changes.
    """

    pressed: list[int] = []  # appended to, never locked: a handler can interrupt itself
    replaced = (
        threading.current_thread() is threading.main_thread()
        and signal.getsignal(signal.SIGINT) is signal.default_int_handler
    )
    if replaced:
        signal.signal(signal.SIGINT, lambda number, _frame: pressed.append(number))
    try:
        yield lambda: bool(pressed)
    finally:
        if replaced:
            signal.signal(signal.SIGINT, signal.default_int_handler)


def _base(
    put_back: PutBack, decision: ReviewDecisionModel, record: InventoryRecordModel | None
) -> dict[str, Any]:
    return {
        "record_id": decision.inventory_record_id,
        "path": record.path if record is not None else decision.path,
        "title": record.title if record is not None else None,
        "artist": record.artist if record is not None else None,
        "album": record.album if record is not None else None,
        "approved": {
            "title": decision.proposed_title,
            "artist": decision.proposed_artist,
            "album": decision.proposed_album,
            "date": decision.proposed_date,
            "genre": decision.proposed_genre,
        },
        "decision_id": decision.id,
        "decided_at": decision.decided_at.isoformat() if decision.decided_at else None,
        "candidate_id": decision.candidate_id,
        "provider": decision.provider,
        "put_back": put_back.document(),
    }


@dataclass(slots=True)
class _Ready:
    """One file whose approval can come back: what the database and the file proved."""

    item: dict[str, Any]
    facts: ApprovalFacts


@dataclass(slots=True)
class _Unit:
    """One file's give-back: its journal entry, and whether its commit was reached (before it,
    an error means that nothing of it stays)."""

    run_id: str
    restore_id: str
    committing: bool = False


@dataclass(slots=True)
class _Classified:
    ready: list[_Ready] = field(default_factory=list)
    left_out: list[dict[str, Any]] = field(default_factory=list)
    gone: list[dict[str, Any]] = field(default_factory=list)
    resolved: int = 0
    # How far the give-backs' own journal had got: a confirmation serves one state of it.
    journal_sequence: int = 0

    @staticmethod
    def _left(base: Mapping[str, Any], reason: str, detail: str = "") -> dict[str, Any]:
        return {
            **base,
            "reason": reason,
            "reason_text": left_out_text(reason, detail),
            "outcome": _OUTCOMES.get(reason, CANNOT),
        }

    def leave(self, base: Mapping[str, Any], reason: str, detail: str = "") -> None:
        self.left_out.append(self._left(base, reason, detail))

    def is_gone(self, base: Mapping[str, Any], reason: str) -> None:
        self.gone.append(self._left(base, reason))

    def outcomes(self) -> Counter[str]:
        """How many approvals that are not offered were not checked, are settled or are lost."""

        return Counter(str(item["outcome"]) for item in (*self.left_out, *self.gone))

    @property
    def items(self) -> list[dict[str, Any]]:
        return [ready.item for ready in self.ready]

    @property
    def confirmation_id(self) -> str | None:
        """The exact files, approvals and state this preview is about (None: nothing)."""

        if not self.ready:
            return None
        bound = sorted(
            [
                ready.facts.record_id,
                ready.facts.decision_id,
                ready.facts.candidate_id,
                ready.facts.run_id,
                ready.facts.put_back.apply_operation_id,
                ready.facts.put_back.undo_operation_id,
                ready.facts.path,
                ready.item["file"]["size_bytes"],
                ready.item["file"]["modified_time_ns"],
                ready.item["file"]["sha256"],
                ready.item["file"]["file_id"],
                ready.facts.row_sha256,
                ready.facts.candidates_sha256,
                ready.facts.authority_sha256,
            ]
            for ready in self.ready
        )
        document = json.dumps(
            {"operation": EXECUTE_OPERATION, "journal": self.journal_sequence, "items": bound},
            separators=(",", ":"),
        )
        return hashlib.sha256(document.encode("utf-8", "surrogatepass")).hexdigest()


class _ReportFailed(Exception):
    """The caller's progress callback raised an error (``cause``): about no file, no database."""

    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


class RolledBackApprovalOperations:
    """``review.rolled_back_approvals.*`` over one database (see the module)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @property
    def _journal(self) -> RepairJournal:
        return RepairJournal(self._session_factory, APPROVAL_RESTORE_SPEC)

    # -- what the journals show ------------------------------------------------------------------

    def _subjects(self, session: Session) -> tuple[list[tuple[PutBack, ReviewDecisionModel]], int]:
        """Every Review approval a put-back write consumed whose candidate is still applied, its
        newest put-back, in the order of the writes; and how many are resolved already."""

        put_backs = find_put_backs(session)
        newest = {item.decision_id: item for item in put_backs}  # in sequence order: the newest
        reviews: dict[str, ReviewDecisionModel] = {}
        for chunk in _chunks(sorted(newest)):
            for decision in session.scalars(
                select(ReviewDecisionModel).where(
                    ReviewDecisionModel.id.in_(chunk),
                    ReviewDecisionModel.decision == "approved",
                    ReviewDecisionModel.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
                )
            ):
                reviews[decision.id] = decision
        statuses: dict[str, str] = {}
        for chunk in _chunks(sorted({decision.candidate_id for decision in reviews.values()})):
            for candidate_id, status in session.execute(
                select(IdentificationCandidateModel.id, IdentificationCandidateModel.status).where(
                    IdentificationCandidateModel.id.in_(chunk)
                )
            ):
                statuses[str(candidate_id)] = str(status)
        written = committed_writes_not_put_back(session, sorted(reviews), put_backs)
        found: list[tuple[PutBack, ReviewDecisionModel]] = []
        resolved = 0
        for decision_id, decision in reviews.items():
            put_back = newest[decision_id]
            if statuses.get(decision.candidate_id, "applied") != "applied":
                resolved += put_back.kind in AUTOMATIC_KINDS
            elif decision_id not in written:
                found.append((put_back, decision))
            # else: applied again since, successfully: rightly marked applied.
        # Each batch where it was first put back, then its files in their batch's order.
        first_seen: dict[str, int] = {}
        for item in put_backs:
            first_seen.setdefault(item.batch_operation_id or item.apply_operation_id, item.sequence)
        found.sort(
            key=lambda pair: (
                first_seen[pair[0].batch_operation_id or pair[0].apply_operation_id],
                pair[0].member_index or 0,
            )
        )
        return found, resolved

    def _classify(
        self,
        *,
        check_files: bool,
        progress: Callable[[int, int, str], None] | None = None,
        record_ids: Sequence[int] | None = None,
    ) -> _Classified:
        """The preview's lists (``check_files``: read each file on disk; ``record_ids``: only
        these files)."""

        found = _Classified()
        checks: list[tuple[dict[str, Any], ApprovalFacts]] = []
        wanted = None if record_ids is None else set(record_ids)
        with self._session_factory() as session:
            subjects, found.resolved = self._subjects(session)
            found.journal_sequence = int(
                session.scalar(text("SELECT max(sequence) FROM approval_restore_events")) or 0
            )
            for put_back, decision in subjects:
                if wanted is not None and decision.inventory_record_id not in wanted:
                    continue
                record = session.get(InventoryRecordModel, decision.inventory_record_id)
                base = _base(put_back, decision, record)
                facts = approval_facts(session, put_back)
                if isinstance(facts, Blocked):
                    if facts.gone:
                        found.is_gone(base, facts.reason)
                    else:
                        found.leave(base, facts.reason, facts.detail)
                elif facts is not None:
                    checks.append((base, facts))
        with recovery_availability.recovery_run():  # it asks each drive once
            self._check_files(found, checks, check_files=check_files, progress=progress)
        if progress is not None:
            progress(
                len(checks),
                len(checks),
                f"{_plural(len(found.ready), 'approval')} can be given back.",
            )
        return found

    @staticmethod
    def _check_files(
        found: _Classified,
        checks: Sequence[tuple[dict[str, Any], ApprovalFacts]],
        *,
        check_files: bool,
        progress: Callable[[int, int, str], None] | None,
    ) -> None:
        """Compare each file with its bytes from before the write."""

        for done, (base, facts) in enumerate(checks):
            if progress is not None:
                progress(done, len(checks), f"Checking {Path(facts.path).name}")
            file_document: dict[str, Any] = {
                "size_bytes": facts.size_bytes,
                "modified_time_ns": facts.modified_time_ns,
                "sha256": None,
                "file_id": None,
                "checked": "database",
            }
            repairs: list[dict[str, Any]] = []
            if check_files:
                path = Path(facts.path)
                if not path.is_file():
                    # Windows says the same of a file on a drive that is away (0.9.9).
                    if recovery_availability.accessible([path]):
                        found.is_gone(base, "missing")
                    else:
                        found.leave(base, "drive_away")
                    continue
                try:
                    source = read_source(path)
                except _FILE_ERRORS as error:
                    # Unreadable now (a link in its path, the share gone): never offered.
                    found.leave(base, "not_readable", str(error).rstrip("."))
                    continue
                identity = _matching(facts, source)
                if identity is None:
                    found.leave(base, "file_changed")
                    continue
                repairs = [repair.document() for repair in identity.repairs]
                file_document = {
                    **source.document(),
                    "checked": "sha256",
                    "state": "before_repairs" if repairs else "before_write",
                }
            found.ready.append(
                _Ready(
                    item={
                        **base,
                        "run_id": facts.run_id,
                        "fingerprint_id": facts.fingerprint_id,
                        "reason": facts.put_back.kind,
                        "reason_text": qualifying_reason(facts.put_back, repairs=len(repairs)),
                        "repairs_put_back": repairs,
                        "file": file_document,
                    },
                    facts=facts,
                )
            )

    # -- the operations --------------------------------------------------------------------------

    def preview(
        self,
        *,
        record_ids: Sequence[int] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``review.rolled_back_approvals.preview`` (read-only; see the module). ``record_ids``
        (optional): only these files, as Tools previews the ticked rows."""

        _check_record_ids(record_ids)
        found = self._classify(check_files=True, progress=progress, record_ids=record_ids)
        items = found.items
        reasons = Counter(str(item["reason"]) for item in found.left_out)
        outcomes = found.outcomes()
        return {
            "read_only": True,
            "status": "completed",
            "items": items,
            "left_out": found.left_out,
            "not_in_library": found.gone,
            "counts": {
                "items": len(items),
                "left_out": len(found.left_out),
                "not_in_library": len(found.gone),
                "resolved_since": found.resolved,
                "left_out_by_reason": dict(sorted(reasons.items())),
                NOT_CHECKED: outcomes[NOT_CHECKED],
                CANNOT: outcomes[CANNOT],
            },
            "confirmation_id": found.confirmation_id,
            "summary": _preview_summary(len(items), outcomes),
            "guidance": (
                f"{EXECUTE_OPERATION} with this confirmation_id gives each listed file its "
                "approval back (the database only; no file is written), and the files return to "
                f"Review's Approved queue; {UNDO_OPERATION} with the run_id reverses it. Each "
                "approval was used by the write that was put back, and an approval authorizes "
                "one write: Review's Apply in the desktop records fresh authority itself; an "
                "automation client calls review.approve for each file before review.apply."
            ),
        }

    def execute(
        self,
        *,
        confirmation_id: str,
        record_ids: Sequence[int] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``review.rolled_back_approvals.execute``: the database only (see the module);
        ``record_ids`` as previewed.

        An error of one file (its progress callback, a defect, a record the database refuses)
        leaves out that file and the next one is tried. An error every file would meet (the writer
        lease, a busy or failing database) ends the run, and the rest is left out untried with the
        same reason; the waits for a busy database share one bound. When nothing was given back
        then, the error is raised.

        Otherwise the result comes back with its ``run_id``, also after Ctrl+C; ``undo`` names
        it when an approval was given back, or when the journal could not tell.
        """

        if not confirmation_id or len(confirmation_id) > 128:
            raise ValueError("confirmation_id is the preview's confirmation_id.")
        _check_record_ids(record_ids)
        found = self._classify(check_files=True, record_ids=record_ids)
        if not found.ready:
            raise ValueError(
                "Nothing to give back: no approval put back by a failed Apply qualifies now. "
                "Preview again."
            )
        if found.confirmation_id != confirmation_id:
            raise ValueError(
                "The files or their approvals changed since the preview; nothing was changed. "
                "Preview again."
            )
        run_id = uuid.uuid4().hex
        total = len(found.ready)
        _LOGGER.info("Giving back %d approvals: run %s", total, run_id)
        result = _Classified()
        restored: list[dict[str, Any]] = []
        ended: Blocked | None = None  # why the rest is left out, untried
        stopped_by: Exception | None = None
        with _ctrl_c() as pressed:
            wait = WriteLockWait(pressed)
            for done, ready in enumerate(found.ready):
                item, unit = ready.item, _Unit(run_id, uuid.uuid4().hex)
                if ended is None and pressed():
                    ended = Blocked("cancelled")
                blocked = ended
                if blocked is None:
                    try:
                        name = Path(str(item["path"])).name
                        self._report(progress, done, total, f"Giving back {name}")
                        self._give_back(unit, ready, found.journal_sequence, wait)
                    except KeyboardInterrupt:
                        blocked = ended = Blocked("cancelled")
                    except RestoreRefused as error:
                        blocked = error.blocked
                    except _FILE_ERRORS as error:
                        blocked = Blocked("file_changed_since_preview")
                        if unit.committing:
                            self._log(unit, item, error)
                    except Exception as error:
                        failed = error.cause if isinstance(error, _ReportFailed) else error
                        blocked = _failure(failed)
                        self._log(unit, item, failed)
                        if failed is error and _stops_the_run(error):
                            ended, stopped_by = blocked, error
                    if blocked is not None and unit.committing:
                        blocked = self._outcome(unit, blocked)
                if blocked is not None:
                    result.leave(item, blocked.reason, blocked.detail)
                else:
                    restored.append(
                        {
                            "record_id": item["record_id"],
                            "path": item["path"],
                            "title": item["title"],
                            "artist": item["artist"],
                            "restore_id": unit.restore_id,
                        }
                    )
            left_out = [
                {key: item[key] for key in ("record_id", "path", "reason", "reason_text")}
                for item in result.left_out
            ]
            undoable = bool(restored) or any(item["reason"] == "unclear" for item in left_out)
            if stopped_by is not None and not undoable:
                raise stopped_by
            try:
                self._report(
                    progress, total, total, f"{_plural(len(restored), 'approval')} given back."
                )
            except (_ReportFailed, KeyboardInterrupt):
                _LOGGER.warning("Run %s could not report its end", run_id, exc_info=True)
            return {
                "status": "completed" if not left_out else "partial" if undoable else "left_out",
                "run_id": run_id,
                "restored": restored,
                "left_out": left_out,
                "restored_count": len(restored),
                "left_out_count": len(left_out),
                "files_written": 0,
                "undo": (
                    {"operation": UNDO_OPERATION, "arguments": {"run_id": run_id}}
                    if undoable
                    else None
                ),
                "message": (
                    f"{_plural(len(restored), 'approval')} given back: "
                    f"{'it is' if len(restored) == 1 else 'they are'} in Review's Approved queue, "
                    "ready to write. No file was written."
                    if restored
                    else "Whether an approval was given back is not known. Undo reverses it."
                    if undoable
                    else "No approval was given back; each file has its reason."
                ),
            }

    @staticmethod
    def _report(
        progress: Callable[[int, int, str], None] | None, done: int, total: int, message: str
    ) -> None:
        """Report the progress (:class:`_ReportFailed`: the callback raised an error)."""

        try:
            if progress is not None:
                progress(done, total, message)
        except Exception as error:
            raise _ReportFailed(error) from error

    @staticmethod
    def _log(unit: _Unit, item: Mapping[str, Any], error: BaseException) -> None:
        _LOGGER.error(
            "Giving back the approval of record %s failed (run %s)",
            item["record_id"],
            unit.run_id,
            exc_info=error,
        )

    def _outcome(self, unit: _Unit, blocked: Blocked) -> Blocked | None:
        """Whether a give-back that ended with an error at its commit was committed (None), was
        not (why it ended), or cannot be told."""

        try:
            return None if self._journal.entry(unit.restore_id) is not None else blocked
        except (Exception, KeyboardInterrupt):
            _LOGGER.error("Run %s: its journal could not be read", unit.run_id, exc_info=True)
            return Blocked("unclear")

    def _give_back(
        self, unit: _Unit, ready: _Ready, journal_sequence: int, wait: WriteLockWait
    ) -> None:
        """Give one approval back, or nothing at all.

        The file is read again after the progress callback, and its identity must be the
        previewed one. Then one short transaction, under SQLite's write lock from its start:
        the give-backs' journal is where the preview left it but for this run (one confirmation
        serves once), the file is still the one just read, every database fact is the previewed
        one, the record changes and is journaled, and the file is still the one just read.

        An error before the commit rolls back all of it, the record's change and its journal
        events together: nothing of it stays, so Undo, which reads the journal, never sees it.
        """

        item, facts = ready.item, ready.facts
        source = read_source(Path(facts.path))
        if any(source.document()[name] != item["file"][name] for name in source.document()):
            raise SourceChangedError("The file changed since the preview.")

        def build(session: Session) -> list[NewJournalEvent]:
            # Any other give-back or Undo, also an Undo of this run.
            moved = session.scalar(
                text(
                    "SELECT max(sequence) FROM approval_restore_events "
                    "WHERE run_id <> :run OR event_type = 'UNDONE'"
                ),
                {"run": unit.run_id},
            )
            if int(moved or 0) > journal_sequence:
                raise RestoreRefused(
                    Blocked(
                        "changed_since_preview", "another give-back or an Undo of one ran meanwhile"
                    )
                )
            require_unchanged(source)
            kept = restore_approval(session, facts)
            return [
                NewJournalEvent(
                    unit.restore_id,
                    "STARTED",
                    unit.run_id,
                    facts.path,
                    f"Giving back the approval of {Path(facts.path).name}",
                    {
                        "record_id": facts.record_id,
                        "candidate_id": facts.candidate_id,
                        "decision_id": facts.decision_id,
                        "identification_run_id": facts.run_id,
                        "file": source.document(),
                        "evidence": item["put_back"],
                        "repairs_put_back": item["repairs_put_back"],
                        **kept,
                    },
                ),
                NewJournalEvent(
                    unit.restore_id,
                    "RESTORED",
                    unit.run_id,
                    facts.path,
                    "Its approval is back: it is approved and ready to write again.",
                    {"review_state": "approved", "candidate_status": "selected"},
                ),
            ]

        def before_commit() -> None:
            require_unchanged(source)
            unit.committing = True

        self._journal.append_built(build, before_commit=before_commit, wait=wait)

    def undo(self, *, run_id: str) -> dict[str, Any]:
        """``review.rolled_back_approvals.undo``: each record the run gave an approval back gets
        exactly what it held, while nothing about it changed since; otherwise it stays as it is
        and the reason says what changed (a fresh approval is never lost)."""

        if not isinstance(run_id, str) or len(run_id) != 32:
            raise ValueError("run_id is the execute's 32-character run_id.")
        journal = self._journal
        entries = journal.run_entries(run_id)
        if not entries:
            raise ValueError("No approval was given back with this run_id: nothing to undo.")
        results: list[dict[str, Any]] = []
        for entry in entries:
            path = entry.scope
            if entry.state == "UNDONE":
                state, message = "already_undone", "Already undone."
            elif entry.state != "RESTORED":
                state, message = "left", "Not restored."
            else:
                try:
                    self._take_back(entry)
                except UndoRefused as error:
                    state, message = "left", str(error)
                except _FILE_ERRORS:
                    state, message = (
                        "left",
                        "The file changed, moved or could not be read since its approval was "
                        "given back; it stays as it is.",
                    )
                else:
                    state, message = (
                        "undone",
                        "Its approval is marked as used again, exactly as before the repair.",
                    )
            results.append({"path": path, "state": state, "message": message})
        counts = Counter(result["state"] for result in results)
        return {
            "status": "completed",
            "run_id": run_id,
            "results": results,
            "undone_count": counts["undone"],
            "left_count": counts["left"],
            "files_written": 0,
        }

    def _take_back(self, entry: JournalEntry) -> None:
        """Undo one give-back, under the same guarantees as :meth:`_give_back`."""

        kept = entry.started.get("file")
        source = read_source(Path(entry.scope))
        if source.document() != kept:
            raise SourceChangedError("The file changed since its approval was given back.")

        def build(session: Session) -> list[NewJournalEvent]:
            require_unchanged(source)
            undo_restore(session, entry.started)
            return [
                NewJournalEvent(
                    entry.entry_id,
                    "UNDONE",
                    entry.run_id,
                    entry.scope,
                    "Its approval is marked as used again, exactly as before the repair.",
                    {"review_state": entry.started["before"]["review_state"]},
                )
            ]

        self._journal.append_built(build, before_commit=lambda: require_unchanged(source))

    def notice(self) -> dict[str, Any]:
        """How many files the preview would offer, from the database alone (no file is read);
        a file whose give-back was undone is not announced again."""

        found = self._classify(check_files=False)
        with self._session_factory() as session:
            undone = {
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT source_path FROM approval_restore_events "
                        "WHERE event_type = 'UNDONE'"
                    )
                )
            }
        count = sum(ready.facts.path not in undone for ready in found.ready)
        return {
            "count": count,
            "title": TOOL_NAME,
            "text": (
                f"{_plural(count, 'approval')} {'was' if count == 1 else 'were'} marked as used by "
                "a failed Apply that put the files back. Tools > "
                f"{TOOL_NAME} can give {'it' if count == 1 else 'them'} back."
                if count
                else ""
            ),
        }


def _matching(facts: ApprovalFacts, source: SourceRead) -> AcceptedIdentity | None:
    """The accepted identity the file holds now, exactly as its record describes it."""

    if (source.size_bytes, source.modified_time_ns) != (
        facts.size_bytes,
        facts.modified_time_ns,
    ):
        return None
    return next(
        (
            identity
            for identity in facts.accepted
            if (identity.size_bytes, identity.sha256) == (source.size_bytes, source.sha256)
        ),
        None,
    )


def _check_record_ids(record_ids: Sequence[int] | None) -> None:
    if record_ids is None:
        return
    if not 1 <= len(record_ids) <= MAX_RECORDS or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1 for value in record_ids
    ):
        raise ValueError(f"record_ids names 1-{MAX_RECORDS:,} file records.")


__all__ = [
    "EXECUTE_OPERATION",
    "LEFT_OUT_REASONS",
    "MAX_RECORDS",
    "NOT_IN_LIBRARY",
    "NOT_IN_LIBRARY_REASONS",
    "PREVIEW_OPERATION",
    "TOOL_NAME",
    "UNDO_OPERATION",
    "RolledBackApprovalOperations",
    "left_out_text",
    "qualifying_reason",
]

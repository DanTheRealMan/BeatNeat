"""Check and resolve: the user's own resolution of a recovery entry no rule can prove (0.8.61).

The message "Interrupted changes need attention" listed two files without a way to fix
them: each entry offered only Open in Review, and Review cannot close a journal entry. Reconcile
inventory closes what the journal and the files prove (``recovery_attention``); what they cannot
prove now gets a check the user reads and a resolution they record:

* **Check** (read-only): every affected path as it is now: whether it exists, its size and
  modification time, the library's integrity check of it, whether it matches the library's
  current record, and the later committed writes the journal follows from the entry's recorded
  bytes on that path (tag writes, cover writes and repairs, oldest first, up to
  ``MAX_LATER_WRITES``). ``facts_token`` is a digest of those facts and of the entry's journal
  head.
* **Mark as resolved** (``mark_resolved``): refused unless the entry is recovery-required, of a
  kind its journal lets close (a tag Apply or Undo, a cover Apply, a batch of tag Applies, and
  since 0.8.67 a Rename or its Undo), not provable by Reconcile inventory (that one says what
  happened, so it is the resolution offered), and the facts are still exactly the ones the user
  saw (``facts_token``). 0.8.67: an interrupted change that waits for a drive, a file or the
  library can be marked too, of any kind. The summary says what the person gives up: BeatNeat
  no longer finishes the change or puts the original back. Its journal stays at the step where it
  stopped; the mark is a row of its own (``waiting_change_marks``). Any other mark records
  ``recovery_resolution`` ``marked_resolved`` with ``resolution_facts`` (the digest) in the
  journal, append-only: a file or cover entry first records its recovery intent, the facts are
  read again, and an entry whose facts changed in between is closed as it was and refused. It
  never changes a file, a backup or the library.
* **Undo** (``undo``): appends the entry's payload as it was before the mark; the entry needs
  attention again (and the next start judges it again). A change that was waiting waits again, of
  any kind: Home offers Try again now, and it goes on from the evidence it had before the mark.

A path on a drive that does not answer is listed as such, without waiting for each file.

Plain words throughout: no operation ids or internal names in ``title``, ``summary``, ``refusal``
or the path lines.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from beatneat.application.recovery_attention import (
    MARKED_RESOLVED_STAGE,
    RESTORED_BATCH_STAGE,
    RecoveryAttention,
    RecoveryAttentionService,
    RecoveryCategory,
    on_day,
)
from beatneat.application.recovery_availability import accessible, recovery_run, settling
from beatneat.application.recovery_limit import format_bytes
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.pending_file_recovery import (
    MarkedChange,
    PendingRecovery,
    mark_waiting,
    marked_changes,
    open_group_members,
    pending_recoveries,
    reopen_marked,
)
from beatneat.db.recovery_resolution_fields import (
    MARKED_RESOLUTION_KEYS,
    MARKED_RESOLVED,
    RESOLUTION_FACTS_KEY,
)
from beatneat.domain.audit_currency import effective_integrity_state
from beatneat.filesystem.path_identity import library_key, path_key

MAX_CHECKED_PATHS: Final = 64
MAX_LATER_WRITES: Final = 16
# The entries whose journal lets a resolution close them (and its Undo reopen them).
RESOLVABLE_KINDS: Final = frozenset(
    {
        "file_apply",
        "file_undo",
        "artwork_apply",
        "bulk_file_apply",
        "filename_apply",
        "filename_undo",
    }
)
# The steps after the files are done. Only the library still misses the change.
_FILES_DONE: Final = frozenset({"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"})

LibraryMatch = Literal["matches", "changed", "unavailable", "not_in_library", "missing"]

_WRITE_LABELS: Final = {
    "metadata": "Tags written",
    "artwork": "Cover embedded",
    "repair": "Ending repaired",
}
_KIND_TITLES: Final = {
    "filename_apply": "Rename of",
    "filename_undo": "Undo of the Rename of",
    "file_apply": "Tag change of",
    "file_undo": "Undo of a tag change of",
    "artwork_apply": "Cover change of",
    "artwork_undo": "Undo of a cover change of",
}
# The library's integrity states in plain words (the audio integrity audit's ``state``).
_INTEGRITY: Final = (
    ("pass", "Passed"),
    ("attention", "Something to look at"),
    ("fail", "Damaged"),
    ("not_checked", "Not checked yet"),
    ("outdated", "Checked by an older version: check again"),
)


def _integrity_words(state: str) -> str:
    return next((words for key, words in _INTEGRITY if key == state), state.replace("_", " "))


class RecoveryCheckError(ValueError):
    """A check or resolution refused, in plain words (the HTTP API answers 400)."""


@dataclass(frozen=True, slots=True)
class LaterWrite:
    """One later committed write of a checked path (oldest first)."""

    kind: str
    label: str
    occurred_at: datetime
    operation_id: str
    path: str


@dataclass(frozen=True, slots=True)
class PathCheck:
    """One affected path as it is now."""

    path: str
    role: str
    exists: bool
    size_bytes: int | None
    modified_at: datetime | None
    integrity_state: str | None
    integrity: str
    library_match: LibraryMatch
    library: str
    later_writes: tuple[LaterWrite, ...] = ()
    # 0.8.67: whether its drive or share answered. The file itself was not looked at otherwise.
    reachable: bool = True

    def lines(self) -> tuple[str, ...]:
        """The path's facts in plain words, one per line."""

        if not self.reachable:
            presence = "Its drive or share does not answer, so the file could not be checked"
        elif self.exists:
            presence = "Exists"
            if self.size_bytes is not None:
                presence += f" · {format_bytes(self.size_bytes)}"
            if self.modified_at is not None:
                presence += f" · last changed {on_day(self.modified_at)}"
        else:
            presence = "Does not exist"
        writes = (
            "; ".join(
                f"{write.label.lower()} {on_day(write.occurred_at)}" for write in self.later_writes
            )
            if self.later_writes
            else "none recorded"
        )
        return (
            presence,
            f"Integrity check: {self.integrity}",
            f"Library: {self.library}",
            f"Later changes by BeatNeat: {writes}",
        )


@dataclass(frozen=True, slots=True)
class RecoveryCheck:
    """One recovery entry's check (see the module)."""

    operation_id: str
    category: RecoveryCategory
    transaction_kind: str
    title: str
    summary: str
    stage: str
    occurred_at: datetime
    paths: tuple[PathCheck, ...]
    more_paths: int
    marked_resolved: bool
    can_mark_resolved: bool
    can_undo: bool
    can_settle_automatically: bool
    refusal: str | None
    facts_token: str
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class RecoveryResolutionResult:
    """What Mark as resolved or its Undo recorded."""

    operation_id: str
    outcome: Literal["marked_resolved", "reopened"]
    detail: str
    media_changed: bool = False


class RecoveryCheckService:
    """Check one recovery entry, mark it resolved, or undo the mark (see the module)."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        duplicate_recovery_store: DuplicateRecoveryEventStore | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._file_store = FileTransactionEventStore(session_factory)
        self._artwork_store = ArtworkTransactionEventStore(session_factory)
        self._bulk_store = BulkFileTransactionEventStore(session_factory)
        self._renames = FilenameRenameEventStore(session_factory)
        self._attention = RecoveryAttentionService(
            file_store=self._file_store,
            artwork_store=self._artwork_store,
            bulk_store=self._bulk_store,
            duplicate_recovery_store=duplicate_recovery_store,
        )

    # Reading ---------------------------------------------------------------------------------

    def check(self, operation_id: str) -> RecoveryCheck:
        """The entry's check, read-only; refused for an entry that needs no attention."""

        attention = self._entry(operation_id)
        events = self._events(attention)
        head = _head(events)
        paths, more = self._paths(attention, events)
        if attention.transaction_kind == "bulk_file_undo":
            # Include the full list the listener sees, even past the path detail limit.
            head.append(attention.detail)
        token = _digest(head, paths)
        marked = attention.stage == MARKED_RESOLVED_STAGE
        automatic = "reconcile_inventory" in attention.resolution_options
        waiting = self._waiting(attention) is not None
        given_up = marked and self._given_up(operation_id) is not None
        group_mark = (
            given_up
            and attention.transaction_kind == "file_undo"
            and operation_id in open_group_members(self._session_factory)
        )
        refusal = _refusal(attention, marked=marked, automatic=automatic, waiting=waiting)
        if (
            waiting
            and attention.category == "file"
            and operation_id in open_group_members(self._session_factory, given_up=False)
        ):
            # Given up alone, it would end its batch for good with the other songs half done.
            refusal = (
                "This song belongs to a batch that waits too. Choose Try again now for the batch, "
                "or mark the batch as resolved."
            )
        return RecoveryCheck(
            operation_id=attention.operation_id,
            category=attention.category,
            transaction_kind=attention.transaction_kind,
            title=_title(attention),
            summary="Undo the mark for the batch to resume this song with it."
            if group_mark
            else _summary(
                attention,
                events,
                marked=marked,
                automatic=automatic,
                waiting=waiting,
                given_up=given_up,
            ),
            stage=attention.stage,
            occurred_at=attention.occurred_at,
            paths=paths,
            more_paths=more,
            marked_resolved=marked,
            can_mark_resolved=refusal is None,
            can_undo=marked
            and not group_mark
            and (given_up or attention.transaction_kind in RESOLVABLE_KINDS),
            can_settle_automatically=automatic and not marked,
            refusal=refusal,
            facts_token=token,
        )

    # Writing (the journal only) --------------------------------------------------------------

    def mark_resolved(self, operation_id: str, facts_token: str) -> RecoveryResolutionResult:
        """Record the entry as resolved when its facts are still ``facts_token`` (no file
        changes); refused otherwise, with the reason in plain words."""

        with settling:  # never while a recovery works on the same entry (0.8.67)
            return self._mark_resolved(operation_id, facts_token)

    def _mark_resolved(self, operation_id: str, facts_token: str) -> RecoveryResolutionResult:
        checked = self.check(operation_id)
        if checked.refusal is not None:
            raise RecoveryCheckError(checked.refusal)
        if not isinstance(facts_token, str) or facts_token != checked.facts_token:
            raise RecoveryCheckError(_CHANGED)
        attention = self._entry(operation_id)
        waits = self._waiting(attention)
        if waits is not None:
            # 0.8.67: its journal stays where it stopped, so Undo can let it go on from there.
            try:
                mark_waiting(self._session_factory, waits, facts_token)
            except IntegrityError as error:
                raise RecoveryCheckError(_CHANGED) from error
            return RecoveryResolutionResult(
                operation_id=operation_id,
                outcome="marked_resolved",
                detail=(
                    f"{_title(attention)} was marked as resolved. Nothing was changed in any "
                    "file; Undo lets it wait again."
                ),
            )
        events = self._events(attention)
        latest = events[-1]
        head = _head(events)
        marked_payload = {
            **latest.payload,
            "recovery_resolution": MARKED_RESOLVED,
            RESOLUTION_FACTS_KEY: facts_token,
        }
        if attention.category == "filename":
            # The Rename journal ends at recovery-required. The mark is a decision after it.
            self._renames.decide(
                latest, {"resolution": MARKED_RESOLVED, RESOLUTION_FACTS_KEY: facts_token}
            )
        elif attention.category == "batch":
            # The batch journal closes a recovery-required batch in one step (migration 0043).
            if _digest(head, self._paths(attention, events)[0]) != facts_token:
                raise RecoveryCheckError(_CHANGED)
            self._bulk_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="RECOVERY_REQUIRED",
                payload=marked_payload,
            )
        else:
            store: Any = self._file_store if attention.category == "file" else self._artwork_store
            intent = (
                "RECOVERY_INTENT" if attention.category == "file" else "RECOVERY_CLEANUP_INTENT"
            )
            store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type=intent,
                payload=latest.payload,
            )
            # The facts are read again under the recorded intent; a change in between (or a
            # read that fails) closes the entry as it was.
            try:
                unchanged = _digest(head, self._paths(attention, events)[0]) == facts_token
            except (OSError, RuntimeError, ValueError):
                unchanged = False
            store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="RECOVERY_REQUIRED",
                payload=marked_payload if unchanged else latest.payload,
            )
            if not unchanged:
                raise RecoveryCheckError(_CHANGED)
        return RecoveryResolutionResult(
            operation_id=attention.operation_id,
            outcome="marked_resolved",
            detail=(
                f"{_title(attention)} was marked as resolved. Nothing was changed in any file; "
                "Undo puts it back in the recovery list."
            ),
        )

    def undo(self, operation_id: str) -> RecoveryResolutionResult:
        """Put a marked entry back in the recovery list (its payload as before the mark).

        One that was waiting waits again (0.8.67), with its Try again now on Home.
        """

        with settling:
            return self._undo(operation_id)

    def _undo(self, operation_id: str) -> RecoveryResolutionResult:
        attention = self._entry(operation_id)
        if attention.stage != MARKED_RESOLVED_STAGE:
            raise RecoveryCheckError(
                "This entry is not marked as resolved, so there is no mark to undo."
            )
        if (given_up := self._given_up(operation_id)) is not None:
            if attention.transaction_kind == "file_undo" and operation_id in open_group_members(
                self._session_factory
            ):
                raise RecoveryCheckError("Undo the mark for the batch to resume this song with it.")
            try:
                reopen_marked(self._session_factory, given_up)
            except IntegrityError as error:
                raise RecoveryCheckError(
                    "The entry changed since you opened it. Check it again."
                ) from error
            return RecoveryResolutionResult(
                operation_id=operation_id,
                outcome="reopened",
                detail=(
                    f"{_title(attention)} waits again. Choose Try again now on Home; the next "
                    "start tries it too. Nothing was changed in any file."
                ),
            )
        events = self._events(attention)
        latest = events[-1]
        reopened = {
            key: value for key, value in latest.payload.items() if key not in MARKED_RESOLUTION_KEYS
        }
        if attention.category == "filename":
            self._renames.decide(latest, None)
        elif attention.category == "batch":
            self._bulk_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="RECOVERY_REQUIRED",
                payload=reopened,
            )
        else:
            store: Any = self._file_store if attention.category == "file" else self._artwork_store
            intent = (
                "RECOVERY_INTENT" if attention.category == "file" else "RECOVERY_CLEANUP_INTENT"
            )
            for event_type, payload in ((intent, latest.payload), ("RECOVERY_REQUIRED", reopened)):
                store.append(
                    operation_id=latest.operation_id,
                    parent_operation_id=latest.parent_operation_id,
                    transaction_kind=latest.transaction_kind,
                    event_type=event_type,
                    payload=payload,
                )
        return RecoveryResolutionResult(
            operation_id=attention.operation_id,
            outcome="reopened",
            detail=(
                f"{_title(attention)} is back in the recovery list. Nothing was changed in any "
                "file."
            ),
        )

    # Internals -------------------------------------------------------------------------------

    def _waiting(self, attention: RecoveryAttention) -> PendingRecovery | None:
        """The change as it waits, if it is open and the last recovery had to leave it (0.8.67)."""

        if attention.event_type in {"RECOVERY_REQUIRED", *_FILES_DONE}:
            return None
        return next(
            (
                row
                for row in pending_recoveries(self._session_factory)
                if row.operation_id == attention.operation_id
            ),
            None,
        )

    def _given_up(self, operation_id: str) -> MarkedChange | None:
        """The newest mark of a waiting change, unless it was undone."""

        return next(iter(marked_changes(self._session_factory, operation_id)), None)

    def _entry(self, operation_id: str) -> RecoveryAttention:
        if (
            not isinstance(operation_id, str)
            or len(operation_id) != 32
            or any(character not in "0123456789abcdef" for character in operation_id)
        ):
            raise RecoveryCheckError("This recovery entry is unknown.")
        attention = self._attention.inspect_one(operation_id)
        if attention is not None and attention.journal_settles:
            raise RecoveryCheckError(attention.detail)
        if attention is None:
            # 0.9.10: an album move or a conversion is listed, too. Only its own journal settles it.
            for item in self._attention.inspect().items:
                if item.operation_id == operation_id and item.journal_settles:
                    raise RecoveryCheckError(item.detail)
            raise RecoveryCheckError(
                "This entry no longer needs attention: BeatNeat or someone else already settled it."
            )
        return attention

    def _events(self, attention: RecoveryAttention) -> Sequence[Any]:
        if attention.category == "filename":
            return self._renames.load_transaction(attention.operation_id)
        if attention.category == "file":
            return self._file_store.load_transaction(attention.operation_id)
        if attention.category == "artwork":
            return self._artwork_store.list_events(attention.operation_id)
        return self._bulk_store.load_transaction(attention.operation_id)

    def _paths(
        self, attention: RecoveryAttention, events: Sequence[Any]
    ) -> tuple[tuple[PathCheck, ...], int]:
        """Each affected path's facts (at most ``MAX_CHECKED_PATHS``) and how many more."""

        roles = _roles(attention, events)
        shown = roles[:MAX_CHECKED_PATHS]
        since = events[0].occurred_at if events else attention.occurred_at
        with recovery_run():
            checks = tuple(
                self._path_check(
                    path, role, starts, since=since, reachable=accessible([Path(path)])
                )
                for path, role, starts in shown
            )
            if events and checks and all(c.reachable and not c.exists for c in checks):
                # Neither the original nor a possible moved name holds the song.
                # Include the copy locations in the same read-only facts and token.
                checks += tuple(
                    self._path_check(str(path), role, (), since=since, reachable=accessible([path]))
                    for path, role in self._copy_locations(attention, events[0])
                )
        return checks, max(0, len(roles) - len(shown))

    def _copy_locations(self, attention: RecoveryAttention, intent: Any) -> list[tuple[Path, str]]:
        from beatneat.application import artwork_recovery, file_recovery

        try:
            if attention.category == "file":
                return file_recovery.recorded_copies(intent)
            if attention.category == "artwork":
                return artwork_recovery.recorded_copies(intent, self._artwork_store)
        except (ValueError, OSError):
            # An incomplete legacy receipt cannot establish trustworthy copy paths.
            return []
        return []

    def _path_check(
        self,
        path: str,
        role: str,
        starts: Sequence[tuple[int, str]],
        *,
        since: datetime,
        reachable: bool = True,
    ) -> PathCheck:
        exists, size, modified = _stat(path) if reachable else (False, None, None)
        record = self._record(path)
        if record is None:
            integrity_state = None
            integrity = "Not in the library"
            match: LibraryMatch = "not_in_library"
            library = "No library record for this path"
        else:
            # 0.8.63: outdated when today's audit does not stand behind the saved verdict.
            integrity_state = str(effective_integrity_state(record) or "not_checked")
            integrity = _integrity_words(integrity_state)
            if record.audio_integrity_summary and integrity_state in {"attention", "fail"}:
                integrity += f": {record.audio_integrity_summary}"
            if not reachable:
                match, library = "unavailable", "Could not be compared with the library's record"
            elif record.status == "unavailable":
                match, library = "unavailable", "The library lists it as unavailable"
            elif not exists:
                match, library = "missing", "The library still has a record, but the file is gone"
            elif (size, _modified_ns(path)) == (record.size_bytes, record.modified_time_ns):
                match, library = "matches", "Matches the library's current record"
            else:
                match, library = "changed", "Changed since the library last read it"
        return PathCheck(
            path=path,
            role=role,
            exists=exists,
            size_bytes=size,
            modified_at=modified,
            integrity_state=integrity_state,
            integrity=integrity,
            library_match=match,
            library=library,
            later_writes=self._later_writes(path, starts, since=since),
            reachable=reachable,
        )

    def _record(self, path: str) -> Any:
        try:
            key = library_key(path)
        except (OSError, ValueError):
            return None
        with self._session_factory() as session:
            return session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.normalized_path == key)
            )

    def _later_writes(
        self, path: str, starts: Sequence[tuple[int, str]], *, since: datetime
    ) -> tuple[LaterWrite, ...]:
        """The committed writes the journal follows on ``path`` from each start, oldest first."""

        found: dict[str, LaterWrite] = {}
        for start in starts:
            state, key, cursor = start, path_key(path), since
            for _step in range(MAX_LATER_WRITES):
                candidates = [
                    write
                    for write in self._file_store.committed_writes_from(*state)
                    if write.operation_id not in found
                    and write.occurred_at > cursor
                    and write.before.path
                    and path_key(Path(write.before.path)) == key
                ]
                if not candidates:
                    break
                write = min(candidates, key=lambda item: (item.occurred_at, item.order))
                found[write.operation_id] = LaterWrite(
                    kind=str(write.kind),
                    label=_WRITE_LABELS.get(str(write.kind), "Written"),
                    occurred_at=write.occurred_at,
                    operation_id=write.operation_id,
                    path=write.after.path or write.before.path,
                )
                state, cursor = write.after.key, write.occurred_at
                key = path_key(Path(write.after.path)) if write.after.path else key
        ordered = sorted(found.values(), key=lambda item: item.occurred_at)
        return tuple(ordered[:MAX_LATER_WRITES])


_CHANGED: Final = (
    "The files or the entry changed since you checked them, so nothing was marked. Check again "
    "and mark it resolved if the new facts are what you expect."
)


def _refusal(
    attention: RecoveryAttention, *, marked: bool, automatic: bool, waiting: bool
) -> str | None:
    if marked:
        return "This entry is already marked as resolved."
    if attention.stage == RESTORED_BATCH_STAGE:
        return "There is nothing left to undo for this batch."
    if automatic:
        return (
            "BeatNeat can prove what happened to this entry, so it settles it for you: use "
            "Settle automatically."
        )
    if waiting:
        return None
    if attention.event_type != "RECOVERY_REQUIRED":
        return (
            "This change is still being recorded; BeatNeat finishes it when it can read the "
            "file again."
        )
    if attention.transaction_kind not in RESOLVABLE_KINDS:
        return (
            "An interrupted Undo of a cover or of a batch can't be marked as resolved here. Open "
            "its file in Review to decide it again."
        )
    return None


def _roles(
    attention: RecoveryAttention, events: Sequence[Any]
) -> list[tuple[str, str, tuple[tuple[int, str], ...]]]:
    """(path, role, the recorded byte states its later writes are followed from)."""

    if attention.category == "filename":
        return [(path, "A path in the interrupted Rename", ()) for path in attention.affected_paths]
    if not events:
        return [(path, "The file", ()) for path in attention.affected_paths]
    first = events[0].payload
    last = events[-1].payload
    if attention.category == "artwork":
        source = str(first.get("source_path") or attention.path)
        return [(source, "The file", _states(first.get("before"), last.get("after"), "sha256"))]
    if attention.category == "file":
        source = str(first.get("source") or "")
        target = str(first.get("target") or "")
        before = first.get("before")
        after = last.get("after")
        if attention.transaction_kind == "file_undo":
            # An Undo starts from the Apply's result (its target) and goes back to its source.
            rows = [(target, "The file", _states(before, None, "sha256_hex"))]
            if source and path_key(source) != path_key(target):
                rows.append(
                    (source, "The name it was going back to", _states(None, after, "sha256_hex"))
                )
            return [row for row in rows if row[0]]
        if source and target and path_key(source) != path_key(target):
            return [
                (source, "Its original name", _states(before, None, "sha256_hex")),
                (target, "The new name it was given", _states(None, after, "sha256_hex")),
            ]
        return [(source or target, "The file", _states(before, after, "sha256_hex"))]
    return [(path, "A file of the batch", ()) for path in attention.affected_paths]


def _states(before: object, after: object, sha_field: str) -> tuple[tuple[int, str], ...]:
    states: list[tuple[int, str]] = []
    for value in (before, after):
        if isinstance(value, dict):
            size = value.get("size_bytes")
            sha = value.get(sha_field)
            if isinstance(size, int) and not isinstance(size, bool) and isinstance(sha, str):
                states.append((size, sha.lower()))
    return tuple(dict.fromkeys(states))


def _stat(path: str) -> tuple[bool, int | None, datetime | None]:
    try:
        metadata = os.lstat(path)
    except OSError:
        return False, None, None
    if not stat.S_ISREG(metadata.st_mode):
        return True, None, None
    return True, metadata.st_size, datetime.fromtimestamp(metadata.st_mtime_ns / 1e9, UTC)


def _modified_ns(path: str) -> int | None:
    try:
        return os.lstat(path).st_mtime_ns
    except OSError:
        return None


def _head(events: Sequence[Any]) -> list[object]:
    if not events:
        return []
    latest = events[-1]
    return [
        latest.operation_id,
        int(latest.sequence),
        str(latest.event_type),
        latest.payload.get("recovery_resolution"),
    ]


def _digest(head: list[object], paths: Sequence[PathCheck]) -> str:
    """The facts a resolution is bound to: the journal head and each path as checked."""

    facts: list[object] = [head]
    for check in paths:
        if not check.reachable:
            facts.append([check.path, "away"])
            continue
        try:
            metadata = os.lstat(check.path)
            identity: list[object] = [
                metadata.st_size,
                metadata.st_mtime_ns,
                metadata.st_ino,
                metadata.st_dev,
            ]
        except OSError:
            identity = ["absent"]
        facts.append(
            [
                check.path,
                identity,
                check.integrity_state,
                check.library_match,
                [write.operation_id for write in check.later_writes],
            ]
        )
    document = json.dumps(facts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(document.encode()).hexdigest()


def _name(path: str) -> str:
    return PureWindowsPath(path).name or Path(path).name or path


def _title(attention: RecoveryAttention) -> str:
    if attention.stage == RESTORED_BATCH_STAGE:
        return RESTORED_BATCH_STAGE
    if attention.category == "batch":
        count = len(attention.affected_paths)
        return f"Batch of {count:,} tag change{'' if count == 1 else 's'}"
    lead = _KIND_TITLES.get(attention.transaction_kind, "Change of")
    path = attention.path
    if attention.transaction_kind == "file_apply" and len(attention.affected_paths) == 2:
        # A rename: the file by the name it has had all along (its new name never stood).
        lead, path = "Tag change and rename of", attention.affected_paths[-1]
    return f"{lead} “{_name(path)}”"


_STEPS: Final = {
    "INTENT_RECORDED": "before it changed anything",
    "PREPARED": "after it prepared its copy, before it put it in place",
    "PROMOTION_INTENT": "as it was about to put its copy in place",
    "TARGET_PROMOTED": "after it put its copy in place, before it finished",
    "SOURCE_REMOVAL_INTENT": "while it was retiring the original name",
    "ROLLBACK_INTENT": "while it was putting the original back",
    "FILESYSTEM_COMMITTED": "after the file was written, before the library recorded it",
    "PROJECTION_INTENT": "after the file was written, before the library recorded it",
    "PROJECTION_UPDATED": "just before it finished",
}


def _summary(
    attention: RecoveryAttention,
    events: Sequence[Any],
    *,
    marked: bool,
    automatic: bool,
    waiting: bool,
    given_up: bool = False,
) -> str:
    started = on_day(events[0].occurred_at) if events else on_day(attention.occurred_at)
    if given_up:
        return (
            f"This change started on {started} and was interrupted. You marked it as resolved "
            "while it was waiting, so BeatNeat stopped trying. Undo lets it wait again. Then "
            "Try again now on Home, or the next start, can finish it or put the original back. "
            "Marking it and undoing the mark change no file."
        )
    if (
        attention.transaction_kind == "file_undo"
        and not marked
        and attention.event_type != "RECOVERY_REQUIRED"
        and not waiting
    ):
        return (
            f"This Undo started on {started}. Check the song below. If it belongs to a batch, "
            "open Bulk Undo in Activity to see which songs still need attention."
        )
    if attention.transaction_kind == "bulk_file_undo" and not marked:
        if waiting:
            return (
                "Keep the songs as they are now. If you mark this entry as resolved, BeatNeat "
                "won't finish the change. No files change. Undo the mark to try again.\n"
                + attention.detail
            )
        return attention.detail
    if waiting:
        return (
            f"This change started on {started} and was interrupted. It waits because a drive, a "
            "file or the library could not be used. If you mark it as resolved, BeatNeat "
            "stops trying: it won't finish the change and won't put the original back, also "
            "when the drive is there again. Every file and every copy stays where it is now. "
            "If the drive can come back, choose Try again now on Home instead."
        )
    if attention.category == "filename":
        if marked:
            return attention.detail
        return (
            f"{attention.detail} Marking it as resolved only records your decision and changes "
            "no file."
        )
    checkpoint = next(
        (str(event.event_type) for event in reversed(events) if str(event.event_type) in _STEPS),
        "",
    )
    step = _STEPS.get(checkpoint, "before it finished")
    if marked:
        return (
            f"This change started on {started} and stopped {step}. You checked its files and "
            "marked it as resolved. Undo puts it back in the recovery list; nothing in any file "
            "changes either way."
        )
    lead = f"This change started on {started} and stopped {step}."
    if automatic:
        return (
            f"{lead} BeatNeat can prove what happened next: {attention.detail} Settle "
            "automatically records that; no file is changed."
        )
    return (
        f"{lead} BeatNeat can't prove from its records whether the change took effect. "
        "Check each file below. If they are as you expect, mark the entry as resolved: that "
        "only records your decision and changes no file. Otherwise open the file in Review to "
        "decide it again."
    )


def check_document(check: RecoveryCheck) -> dict[str, Any]:
    """The check as the HTTP API, MCP and CLI return it."""

    return {
        "operation_id": check.operation_id,
        "category": check.category,
        "transaction_kind": check.transaction_kind,
        "title": check.title,
        "summary": check.summary,
        "stage": check.stage,
        "occurred_at": check.occurred_at.isoformat(),
        "checked_at": check.checked_at.isoformat(),
        "paths": [
            {
                "path": path.path,
                "role": path.role,
                "exists": path.exists,
                "reachable": path.reachable,
                "size_bytes": path.size_bytes,
                "modified_at": None if path.modified_at is None else path.modified_at.isoformat(),
                "integrity_state": path.integrity_state,
                "integrity": path.integrity,
                "library_match": path.library_match,
                "library": path.library,
                "later_writes": [
                    {
                        "kind": write.kind,
                        "label": write.label,
                        "occurred_at": write.occurred_at.isoformat(),
                        "operation_id": write.operation_id,
                        "path": write.path,
                    }
                    for write in path.later_writes
                ],
                "lines": list(path.lines()),
            }
            for path in check.paths
        ],
        "more_paths": check.more_paths,
        "marked_resolved": check.marked_resolved,
        "can_mark_resolved": check.can_mark_resolved,
        "can_undo": check.can_undo,
        "can_settle_automatically": check.can_settle_automatically,
        "refusal": check.refusal,
        "facts_token": check.facts_token,
        "media_changed": False,
    }


def resolution_document(result: RecoveryResolutionResult) -> dict[str, Any]:
    return {
        "operation_id": result.operation_id,
        "outcome": result.outcome,
        "detail": result.detail,
        "media_changed": result.media_changed,
    }


__all__ = [
    "MAX_CHECKED_PATHS",
    "MAX_LATER_WRITES",
    "RESOLVABLE_KINDS",
    "LaterWrite",
    "PathCheck",
    "RecoveryCheck",
    "RecoveryCheckError",
    "RecoveryCheckService",
    "RecoveryResolutionResult",
    "check_document",
    "resolution_document",
]

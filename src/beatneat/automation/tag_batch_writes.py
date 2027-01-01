"""One Apply of Mood or of BPM and key is one run, with one Undo for all of it (0.9.10).

A batch is one confirmation. Each file it writes has its own receipt and backup, and
``bulk_write_runs`` ties them together: Activity and Home show one row with the full count, and
Undo takes back everything the confirmation wrote, however many files that are, however long ago
it was and whichever window asks. The recorded run is the operation run that first claimed the
confirmation; a Continue after an interruption is another run of the same confirmation and any of
them names the batch.

``record_batch`` completes the record from the confirmed plan, which names every write exactly:
for a program that ended between a write and its record, and for a batch of an earlier version,
as long as its plan is kept (``operation_run_retention_days``).

A file can be written while its Library entry can't follow, or when its drive goes away. The
journal leaves such a change open, so it is in no run yet. ``record_batch`` names it and looks
again until the journal has settled it. The run's Undo finishes it first, or leaves it out with
the reason.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import receipt_from_event
from beatneat.application.pending_file_recovery import guard_file_paths
from beatneat.application.playlists_left import playlists_left_in
from beatneat.automation.recovery_transaction import words
from beatneat.db.batch_write_states import (
    CommittedWrite,
    decision_writes,
    operation_writes,
    write_targets,
)
from beatneat.db.bulk_write_runs import MOOD_FILL, TEMPO_KEY_FILL, BulkWriteRuns
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.operation_run_repository import ACTIVE_STATUSES
from beatneat.db.pending_file_recovery import marked_changes
from beatneat.db.recovery_resolution_fields import is_closed
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.mood_review import TagBatchWritesQuery
from beatneat.logging import diagnostic_event

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.musical_tag_values import MusicalTagValues

_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
# The file is back and the Library still has to follow: the next Undo or start sees to that.
_LIBRARY_OWED: Final = frozenset({"FILESYSTEM_COMMITTED", "PROJECTION_INTENT"})
# A file is written and only its Library entry is missing.
_FILE_WRITTEN: Final = _LIBRARY_OWED | {"PROJECTION_UPDATED"}
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
# A plan was compared with the journal after its last run had ended.
_COMPARED: Final = "tag-batch-recorded"
_UNREADABLE: Final = "The details of this run can't be read. Undo its songs in Activity."
_BEING_UNDONE: Final = "This run is already being undone."
_STILL_OPEN: Final = (
    "An interrupted tag change of this file is still open. Restart BeatNeat or the background "
    "server to check it again."
)
_TO_CHECK: Final = "Check the interrupted tag change of this song in Needs attention."


@dataclass(frozen=True, slots=True)
class TagBatch:
    """What tells the batches of one tool from those of the other."""

    execute: str
    undo: str
    plans: str
    provider: str
    tags: str
    wrote: Callable[[MusicalTagValues], bool]


TEMPO_KEY: Final = TagBatch(
    "library.tempo_key.batch.execute",
    "library.tempo_key.batch.undo",
    "tempo-key-batch-preview",
    TEMPO_KEY_FILL,
    "BPM and key tags",
    lambda values: values.bpm is not None or values.initial_key is not None,
)
MOOD: Final = TagBatch(
    "library.mood.batch.execute",
    "library.mood.batch.undo",
    "mood-tag-batch-preview",
    MOOD_FILL,
    "mood tags",
    lambda values: values.mood is not None,
)
_BATCHES: Final[Mapping[str, TagBatch]] = {batch.execute: batch for batch in (TEMPO_KEY, MOOD)}
# The tool of each Undo operation.
TAG_BATCH_UNDOS: Final[Mapping[str, TagBatch]] = {batch.undo: batch for batch in (TEMPO_KEY, MOOD)}

_CONFIRMATION: Final = "json_extract(arguments_document, '$.confirmation_id')"
_RUNS: Final = text(
    f"SELECT {_CONFIRMATION}, run_id, operation, status, "  # nosec B608 - constants
    "coalesce(finished_at, updated_at) FROM operation_runs WHERE operation IN :operations "
    "ORDER BY submitted_at, run_id"
).bindparams(bindparam("operations", expanding=True))

_UNDOS: Final = text(
    "SELECT run_id, json_extract(arguments_document, '$.run_id') FROM operation_runs "
    "WHERE operation = :operation AND status IN ('queued', 'running')"
)


@dataclass(frozen=True, slots=True)
class _Batch:
    """One confirmation: its runs, oldest first, and how the newest of them stands."""

    kind: TagBatch
    confirmation: str
    runs: tuple[str, ...]
    status: str
    ended: str


def _batches(session: Session, *kinds: TagBatch) -> list[_Batch]:
    """The confirmations whose runs are kept, oldest first."""

    found: dict[str, _Batch] = {}
    for confirmation, run_id, operation, status, ended in session.execute(
        _RUNS, {"operations": [kind.execute for kind in kinds]}
    ):
        before = found.pop(str(confirmation), None)
        found[str(confirmation)] = _Batch(
            _BATCHES[str(operation)],
            str(confirmation),
            (*(before.runs if before else ()), str(run_id)),
            str(status),
            str(ended),
        )
    return list(found.values())


def record_batch(sessions: sessionmaker[Session], batch: _Batch) -> dict[str, str]:
    """Record what this confirmation wrote and its run does not hold yet. Told: the changes that
    the journal left open, each with its file."""

    with sessions() as session:
        cache = ProviderCacheRepository(session)
        if cache.get(provider=_COMPARED, key=batch.runs[-1]) is not None:
            return {}
        try:
            plan = cache.get(provider=batch.kind.plans, key=batch.confirmation)
            claimed = plan and (plan.payload.get("first_run_id") or plan.payload.get("run_id"))
            if plan is None or not claimed:
                return {}
            items = cast("Sequence[dict[str, Any]]", plan.payload["items"])
            files = {str(item["decision_id"]): str(item["path"]) for item in items}
        except (AttributeError, LookupError, RecursionError, TypeError, ValueError) as error:
            raise ValueError(_UNREADABLE) from error
        found = decision_writes(session, list(files))
    unfinished = {operation: files[decision] for operation, decision in found.unfinished.items()}
    BulkWriteRuns(sessions).record_files(
        run_id=str(claimed),
        provider=batch.kind.provider,
        operations=[
            write.operation_id
            for write in sorted(found.written.values(), key=lambda write: write.sequence)
        ],
        written_at=batch.ended,
    )
    if unfinished or batch.status in ACTIVE_STATUSES or batch.status == "paused":
        return unfinished  # more can still belong to it: look again later
    with sessions.begin() as session:
        ProviderCacheRepository(session).upsert(
            provider=_COMPARED, key=batch.runs[-1], payload={}, expires_at=plan.expires_at
        )
    return {}


def record_earlier_batches(sessions: sessionmaker[Session]) -> None:
    """At the start: every batch whose plan is kept has its run, also one of an earlier version
    and one whose program ended before it was recorded. A plan that can't be read leaves its songs
    as single entries of the journal and stops no other."""

    with sessions() as session:
        batches = _batches(session, TEMPO_KEY, MOOD)
    for batch in batches:
        try:
            record_batch(sessions, batch)
        except Exception as error:
            diagnostic_event(
                "tag_batch_record_failed", run_id=batch.runs[-1], reason=words(error)[:300]
            )


# The runs whose Undo goes on in this program. Only the program that writes undoes anything.
_UNDOING: Final[set[str]] = set()
_UNDOING_LOCK: Final = threading.Lock()


@contextmanager
def _only_undo(name: str) -> Iterator[None]:
    """One Undo of a run at a time, also of two that were asked for at the same moment."""

    with _UNDOING_LOCK:
        if name in _UNDOING:
            raise ValueError(_BEING_UNDONE)
        _UNDOING.add(name)
    try:
        yield
    finally:
        with _UNDOING_LOCK:
            _UNDOING.discard(name)


@dataclass(frozen=True, slots=True)
class _Written:
    sequence: int
    operation_id: str
    path: Path
    undone: bool


class TagBatchRuns:
    """The batches of one tool: which there are, what of them stands, and their Undo."""

    def __init__(self, service: AutomationService, kind: TagBatch) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.kind = kind

    # -- what stands -----------------------------------------------------------------------

    def read(self, query: TagBatchWritesQuery) -> dict[str, Any]:
        """``library.mood.batch.writes`` and ``library.tempo_key.batch.writes``."""

        with self.sessions() as session:
            kept = {run: batch for batch in _batches(session, self.kind) for run in batch.runs}
        recorded = self._recorded(query.run_id, kept)
        writes: list[dict[str, Any]] = []
        items: list[dict[str, Any]] | None = None
        for run_id in recorded:
            if len(writes) == query.limit:
                break
            chunks = BulkWriteRuns(self.sessions).chunks(run_id)
            names = [chunk.chunk_operation_id for chunk in chunks]
            with self.sessions() as session:
                states = operation_writes(session, names)
                files = [states[name] for name in names if name in states]
                standing = [write for write in files if not write.restored]
                if query.run_id is not None:
                    items = _items(session, files)
                elif not files or (query.standing and not standing):
                    continue
                first = _first_track(session, standing[:1])
            batch = kept.get(run_id)
            writes.append(
                {
                    # The newest run of the confirmation, as the window that wrote it knows it.
                    "run_id": batch.runs[-1] if batch else run_id,
                    "status": self._status(batch),
                    "written_at": batch.ended if batch else chunks[-1].created_at,
                    "written_count": len(files),
                    "undone_count": len(files) - len(standing),
                    "standing_count": len(standing),
                    "first_track": first,
                }
            )
        return {"writes": writes, "items": items}

    def _recorded(self, run_id: str | None, kept: Mapping[str, _Batch]) -> Sequence[str]:
        """The recorded runs asked for, the newest first. A run that wrote nothing names itself."""

        runs = BulkWriteRuns(self.sessions)
        if run_id is None:
            return [run.run_id for run in runs.newest_file_runs(1000, self.kind.provider)]
        names = kept[run_id].runs if run_id in kept else (run_id,)
        found = [name for name in names if self._holds(name)]
        if not found and run_id not in kept:
            raise ValueError(f"Choose the run that wrote the {self.kind.tags}.")
        return found or [run_id]

    def _holds(self, run_id: str) -> bool:
        chunks = BulkWriteRuns(self.sessions).chunks(run_id)
        return bool(chunks) and chunks[0].provider == self.kind.provider

    def _status(self, batch: _Batch | None) -> str:
        if batch is None:
            return "completed"  # the run itself is no longer kept
        if batch.status not in ACTIVE_STATUSES:
            return batch.status
        # Its program may be gone: the service looks after it.
        return str(self.service.get_operation_run(batch.runs[-1], items_limit=1)["status"])

    # -- undo ------------------------------------------------------------------------------

    def arguments_for_undo(self, arguments: Mapping[str, Any]) -> dict[str, object]:
        """Refuse a request that names nothing to undo before its run starts. The run looks at the
        songs themselves."""

        run_id, operation_ids = arguments.get("run_id"), arguments.get("operation_ids")
        self._require_one(run_id, operation_ids)
        if run_id is not None:
            batch = self._finished_write(str(run_id))
            self._require_no_undo(batch.runs if batch else (str(run_id),))
            return {"run_id": str(run_id)}
        names = [str(name) for name in cast("Sequence[object]", operation_ids)]
        self._require_distinct(names)
        return {"operation_ids": names}

    def undo(
        self,
        *,
        run_id: str | None = None,
        operation_ids: Sequence[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Undo what one batch wrote (any run of it), or the named receipts, newest first."""

        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to undo {self.kind.tags}.")
        self._require_one(run_id, operation_ids)
        if run_id is None:
            return self._undo(self._named(operation_ids or ()), [], progress, is_cancelled)
        batch = self._finished_write(run_id)
        with _only_undo(batch.confirmation if batch else run_id):
            return self._undo(*self._written_by(run_id, batch), progress, is_cancelled)

    def _undo(
        self,
        named: Sequence[_Written],
        unfinished: Sequence[dict[str, str]],
        progress: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        """``unfinished``: files that nobody could finish, so they are left out."""

        writes = sorted(named, key=lambda item: item.sequence, reverse=True)
        pending = [item for item in writes if not item.undone]
        journal = FileTransactionEventStore(self.sessions)
        restored: list[str] = []
        results: list[dict[str, Any]] = []
        behind: list[dict[str, str]] = []
        left_out: list[dict[str, str]] = []
        # In no other list, so a window knows that nothing of them is left to undo.
        already = [str(item.path) for item in writes if item.undone]
        total = len(writes) + len(unfinished)
        done = total - len(pending)
        stopped = False
        if progress is not None:
            progress(done, total, "")
        for item in pending:
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            try:
                if owed := _library_owed(journal, item.operation_id):
                    # An earlier Undo put the file back; only the Library has to follow.
                    FileProjectionService(session_factory=self.sessions).project(owed)
                else:
                    results.append(self.service.undo_review_apply(item.operation_id))
            except Exception as error:  # one song's error stops no other song
                told = {
                    "path": str(item.path),
                    "operation_id": item.operation_id,
                    "reason": words(error),
                }
                if _file_is_back(journal, item.operation_id):
                    restored.append(str(item.path))
                    behind.append(told)
                else:
                    left_out.append(told)
            else:
                restored.append(str(item.path))
            done += 1
            if progress is not None:
                progress(done, total, str(item.path))
        not_started = len(pending) - len(restored) - len(left_out)
        # The Undo of a single song, from another window, may have put it back since.
        back = [told for told in left_out if _file_is_back(journal, told["operation_id"])]
        already.extend(told["path"] for told in back)
        left_out = [*unfinished, *(told for told in left_out if told not in back)]
        return {
            "status": (
                "stopped"
                if stopped
                else "completed"
                if not left_out
                else "partial"
                if restored
                else "refused"
            ),
            "stopped": stopped,
            "total": total,
            "restored_count": len(restored),
            "restored": restored,
            **playlists_left_in(results),
            "library_behind": behind,
            "already_undone_count": len(already),
            "already_undone": already,
            "left_out_count": len(left_out),
            "left_out": left_out,
            "not_started_count": not_started,
        }

    def _written_by(
        self, run_id: str, batch: _Batch | None
    ) -> tuple[list[_Written], list[dict[str, str]]]:
        """Everything one confirmation wrote: a write that stopped, or ended without saving its
        result, is undone as well. Beside it the files that nobody could finish."""

        unfinished: list[dict[str, str]] = []
        if batch is not None and (left_open := record_batch(self.sessions, batch)):
            unfinished = self._finish(left_open)
            record_batch(self.sessions, batch)  # a finished one belongs to the run now
        names = [
            chunk.chunk_operation_id
            for run in (batch.runs if batch else (run_id,))
            for chunk in BulkWriteRuns(self.sessions).chunks(run)
        ]
        with self.sessions() as session:
            found = operation_writes(session, names)
            targets = write_targets(session, list(found))
            if not found and batch and not self._plan_is_kept(session, batch):
                raise ValueError(
                    "The details of this run are no longer kept. Undo its songs in Activity."
                )
        if not found and not unfinished:
            raise ValueError(f"This run wrote no {self.kind.tags}.")
        return [
            _Written(write.sequence, name, Path(targets[name]), write.undone)
            for name, write in found.items()
        ], unfinished

    def _finish(self, left_open: Mapping[str, str]) -> list[dict[str, str]]:
        """Finish the changes that the journal left open. Told: those that stay open, and why."""

        journal = FileTransactionEventStore(self.sessions)
        told: list[dict[str, str]] = []
        for operation_id, path in left_open.items():
            try:
                reason = self._why_open(journal, operation_id, Path(path))
            except Exception as error:  # one song's error stops no other song
                reason = words(error)
            if reason:
                told.append({"path": path, "operation_id": operation_id, "reason": reason})
        return told

    def _why_open(self, journal: FileTransactionEventStore, operation_id: str, path: Path) -> str:
        """Finish one change as the next start would. Empty: it is settled."""

        if journal.load_transaction(operation_id)[-1].event_type not in _FILE_WRITTEN:
            # Settles a change that waits for its drive, or says what it needs.
            guard_file_paths(self.sessions, [path])
        if journal.load_transaction(operation_id)[-1].event_type in _FILE_WRITTEN:
            FileProjectionService(session_factory=self.sessions).project(operation_id)
        head = journal.load_transaction(operation_id)[-1]
        if head.event_type in _COMMITTED | _NOT_WRITTEN:
            return ""
        if head.event_type == "RECOVERY_REQUIRED":
            return "" if is_closed(head.payload) else _TO_CHECK
        # A person can also give a waiting change up.
        return "" if marked_changes(self.sessions, operation_id) else _STILL_OPEN

    def _plan_is_kept(self, session: Session, batch: _Batch) -> bool:
        cache = ProviderCacheRepository(session)
        return cache.get(provider=batch.kind.plans, key=batch.confirmation) is not None

    def _finished_write(self, run_id: str) -> _Batch | None:
        """The batch of this run while its runs are kept. Later the record alone names it."""

        with self.sessions() as session:
            batch = next(
                (batch for batch in _batches(session, self.kind) if run_id in batch.runs), None
            )
        if batch is None and not self._holds(run_id):
            raise ValueError(f"Choose the run that wrote the {self.kind.tags}.")
        if self._status(batch) in ACTIVE_STATUSES:
            raise ValueError(
                f"The {self.kind.tags} are still being written. Pause or cancel that first."
            )
        return batch

    def _require_no_undo(self, runs: Sequence[str]) -> None:
        """Refuse a second Undo while one of this run waits or goes on."""

        with self.sessions() as session:
            asked = session.execute(_UNDOS, {"operation": self.kind.undo}).all()
        for undo, named in asked:
            # Its program may be gone: the service looks after it.
            if named in runs and (
                self.service.get_operation_run(str(undo), items_limit=1)["status"]
                in ACTIVE_STATUSES
            ):
                raise ValueError(_BEING_UNDONE)

    def _named(self, operation_ids: Sequence[str]) -> list[_Written]:
        """The named receipts; one of another kind refuses the whole request."""

        self._require_distinct(operation_ids)
        journal = FileTransactionEventStore(self.sessions)
        refused = f"Choose only the Undo operation IDs of written {self.kind.tags}."
        written = []
        for operation_id in operation_ids:
            events = journal.load_transaction(operation_id)
            if (
                not events
                or events[-1].transaction_kind != "file_apply"
                or events[-1].event_type not in _COMMITTED
            ):
                raise ValueError(refused)
            receipt = receipt_from_event(events[-1], verify_current_files=False)
            values = receipt.manifest.managed_values.musical_tags
            if values is None or not self.kind.wrote(values):
                raise ValueError(refused)
            written.append(
                _Written(
                    events[-1].sequence,
                    operation_id,
                    receipt.target_path,
                    undone(journal, operation_id),
                )
            )
        return written

    def _require_one(self, run_id: object, operation_ids: object) -> None:
        if (run_id is None) == (operation_ids is None):
            raise ValueError(
                f"Name the run that wrote the {self.kind.tags} or its Undo operation IDs."
            )

    def _require_distinct(self, operation_ids: Sequence[str]) -> None:
        if not operation_ids:
            raise ValueError(f"Choose at least one of the written {self.kind.tags}.")
        if len(set(operation_ids)) != len(operation_ids):
            raise ValueError(f"Choose each of the written {self.kind.tags} only once.")


def _items(session: Session, files: Sequence[CommittedWrite]) -> list[dict[str, Any]]:
    targets = write_targets(session, [write.operation_id for write in files])
    return [
        {
            "path": targets[write.operation_id],
            "operation_id": write.operation_id,
            "undone": write.restored,
        }
        for write in files
    ]


def _first_track(session: Session, files: Sequence[CommittedWrite]) -> dict[str, str] | None:
    """The first file, by its title in the Library, so that two batches can be told apart. None:
    there is no file."""

    for path in write_targets(session, [write.operation_id for write in files]).values():
        title = session.scalar(
            select(InventoryRecordModel.title).where(
                InventoryRecordModel.normalized_path == normalize_path(Path(path))
            )
        )
        return {"path": path, "title": (title or "").strip() or Path(path).stem}
    return None


def undone(journal: FileTransactionEventStore, operation_id: str) -> bool:
    return any(event.event_type in _COMMITTED for event in journal.undo_heads(operation_id))


def _library_owed(journal: FileTransactionEventStore, operation_id: str) -> str | None:
    """The Undo that put the file back while the Library still has to follow, if any."""

    for event in journal.undo_heads(operation_id):
        if event.event_type in _LIBRARY_OWED:
            return event.operation_id
    return None


def _file_is_back(journal: FileTransactionEventStore, operation_id: str) -> bool:
    """Whether an Undo that ended with an error had put the file back before that."""

    try:
        return undone(journal, operation_id) or _library_owed(journal, operation_id) is not None
    except Exception:  # the database cannot be read now; the next Undo looks again
        return False


__all__ = [
    "MOOD",
    "TAG_BATCH_UNDOS",
    "TEMPO_KEY",
    "TagBatch",
    "TagBatchRuns",
    "record_batch",
    "record_earlier_batches",
    "undone",
]

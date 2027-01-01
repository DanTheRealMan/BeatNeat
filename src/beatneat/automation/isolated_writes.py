"""Confirmed bulk metadata writes that isolate a failing file (0.7.48, shared since 0.7.50).

The artist-name unification (0.7.46) and the MusicBrainz release-identity repair (0.7.50) write
a confirmed batch of files through the unchanged metadata transaction: for each file one
approved transaction-only Review decision (provider ``artist-names`` or ``release-ids``) with
exactly the values the manifest writes, its immutable execution snapshot, then
``MetadataMutationExecutor`` (one file) or ``BulkMetadataMutationExecutor`` (2-256 files, all or
compensated): durable intent, verified backup, staged copy, verification of every managed value
and the audio payload, no-replacement promotion, projection, Undo.

A file whose write fails never sinks the batch: the bulk transaction restores every file of the
round, the failing file is left out and the rest of the confirmed files are written again, at
most ``MAX_ISOLATION_ROUNDS`` more times. Each isolation round captures every file's identity
again and accepts it only with the first round's size and SHA-256; a file that changed in
between is left out (``source_changed``), never written. Since 0.7.55 one refused class costs
one round: when the failure names the exact value that could not be written or read back
(``ExactValueError``, a credits repair's frame or field), every other remaining file whose plan
writes that same field is left out with it (``same_failure_class``) before the next round, so
one pattern (such as a few iTunes sound-check comments in 100 files) cannot use up the
rounds and stop the good files; the setting ``isolate_failure_class`` (default on) turns this
off. The work moved here from
``automation/artist_name_operations`` unchanged; the decision recorder, the candidate id prefix
and the move seam (the unification's playlist carry) are the caller's.

0.7.99: a refusal before a file's write never sinks the batch either (example: a user-data restore
run failed with nothing written because one retained copy's journal spelling differed from the
inventory's after a case-only rename, so binding its execution snapshot raised). Each file's
decision and snapshot are recorded in a transaction of their own; a file whose decision or snapshot
is refused is left out (``decision_refused``), as is, in the first round, a file that changed since
it was planned (``changed_since_preview``) or whose identity cannot be read (``source_unreadable``);
the other files are written.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application.backup_policy import release_after_write, requires_review_backup
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.external_edits import external_edit
from beatneat.application.failure_detail import detail_of
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    PathLimitError,
    build_collision_safe_mutation_manifest,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    bind_wav_riff_info,
    keep_artist_list_version,
    mutation_path_change_kind,
)
from beatneat.application.navidrome_identity import changes_song_identity
from beatneat.application.path_readiness import settings_max_path
from beatneat.application.run_playlists import PLAYLIST_FAILED, PLAYLIST_STEPS
from beatneat.application.taken_names import FILENAME_PREVIEW_CHANGED
from beatneat.application.write_readiness import manifest_path_refusal
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    ExactValueError,
    ID3WriteError,
    ManagedID3Values,
    file_system_error,
)
from beatneat.automation import batch_failures
from beatneat.automation.plex_playlist_operations import path_changed
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import normalize_path
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository

if TYPE_CHECKING:
    from beatneat.application.run_playlists import RunPlaylists
    from beatneat.automation.service import AutomationService

# After a file's write fails (and the batch was restored), at most this many more rounds write
# the rest, each without the file that just failed.
MAX_ISOLATION_ROUNDS: Final = 3
# 0.8.23: a run with stop hooks writes its files in chunks of this many (each chunk its
# own isolating bulk transaction with its own receipt), so a Stop ends it between two chunks.
CHUNK_SIZE: Final = 64
STOPPED_REASON: Final = "stopped"
STOPPED_MESSAGE: Final = (
    "A Pause or Cancel ended the run before this file's chunk; it was not written. Preview "
    "again to write it."
)


class WritePlan(Protocol):
    """One confirmed file of a batch: its identity, values and target."""

    @property
    def path(self) -> Path: ...

    @property
    def size_bytes(self) -> int: ...

    @property
    def modified_time_ns(self) -> int: ...

    @property
    def library_root(self) -> Path: ...

    @property
    def values(self) -> ManagedID3Values: ...

    @property
    def target_relative(self) -> PureWindowsPath: ...

    def document(self) -> dict[str, Any]: ...


def check_unread_moves(service: AutomationService, plans: Sequence[WritePlan]) -> None:
    """Refuse the confirmed group before its first write if any move could lose plays."""
    if not plans:
        return
    unread = service.unread_navidrome_moves([plan.path for plan in plans])
    if any(plan.path in unread and changes_song_identity(plan.path, plan.values) for plan in plans):
        raise ValueError("Navidrome hasn't read the move yet. Try again in a minute")


class MoveSeam(Protocol):
    """What a batch's move scope yields: each committed move, then the playlist summary."""

    def moved(self, source: Path, target: Path | None) -> None: ...

    def playlist_summary(self) -> dict[str, Any] | None: ...


type DecisionRecorder = Callable[[Session, Any, str, str, str], None]
type MoveScope = Callable[[Sequence[Path], bool], AbstractContextManager[MoveSeam]]
# 0.7.55: the class of a write failure (``None``: unclassified) and the classes a plan belongs to.
type FailureClassifier = Callable[[BaseException], str | None]
type PlanClasses = Callable[[Any], Collection[str]]


def exact_value_failure_class(exc: BaseException) -> str | None:
    """``exact:<field>`` for a failure that names the exact value it could not write (0.7.55)."""

    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if isinstance(current, ExactValueError):
            return f"exact:{current.field}"
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


@dataclass(slots=True)
class _NoMoves:
    """The seam of a batch that moves no file (an in-place repair)."""

    def moved(self, source: Path, target: Path | None) -> None:
        del source, target

    def playlist_summary(self) -> dict[str, Any] | None:
        return None


@contextmanager
def no_move_scope(sources: Sequence[Path], moving: bool) -> Iterator[MoveSeam]:
    """A move scope for batches whose files keep their paths: nothing is captured.

    0.8.x (unreleased): a batch of such a tool whose files are renamed to fit (setting
    ``over_long_paths``) moves files after all; ``IsolatedMetadataWriter`` then opens a Plex
    playlist carry scope for those files instead (``fit_move_scope``).
    """

    del sources, moving
    yield _NoMoves()


@dataclass(slots=True)
class _CarriedMoves:
    """The seam of a keep-path batch whose files were renamed to fit: each move reaches the
    0.7.45 Plex playlist carry, so the renamed files keep their playlist entries."""

    playlist_carry: Any

    def moved(self, source: Path, target: Path | None) -> None:
        self.playlist_carry.moved(source, target)

    def playlist_summary(self) -> dict[str, Any] | None:
        summary = self.playlist_carry.summary()
        return None if summary is None else dict(summary)


@contextmanager
def fit_move_scope(
    service: AutomationService, sources: Sequence[Path], *, operation_kind: str
) -> Iterator[MoveSeam]:
    """The Plex playlist carry scope of a keep-path batch's renamed-to-fit files (0.8.x,
    unreleased): lazy, so Plex's playlists are read once, just before the first move."""

    from beatneat.automation.plex_playlist_operations import CarryScope

    with service._plex_playlists().scope(
        list(sources), operation_kind=operation_kind, moving=True, lazy=True
    ) as playlist_carry:
        if isinstance(playlist_carry, CarryScope):
            playlist_carry.ensure_captured()
        yield _CarriedMoves(playlist_carry)


def sync_renamed(service: AutomationService, written: Mapping[str, Any]) -> dict[str, Any] | None:
    """The Plex synchronization of the files a keep-path tool renamed to fit (0.8.x,
    unreleased; ``over_long_paths``): their folders are scanned so Plex indexes the new paths
    and the playlist carry can re-add their entries. ``None`` when no file moved or Plex
    synchronization is not automatic (``plex_sync_mode``)."""

    renames = [item for item in written.get("renames") or [] if item.get("to")]
    if not renames:
        return None
    try:
        return service._automatic_plex_after_apply(
            [Path(str(item["to"])) for item in renames], scan_required=True
        )
    except Exception as exc:  # the written files stand; only their Plex step failed
        return {"status": "failed", "message": str(exc) or type(exc).__name__}


class RoundFailed(Exception):
    """One write round stopped on a file (0.7.48); its files were restored unless it says not."""

    def __init__(
        self,
        *,
        cause: Exception,
        plan: Any,
        recovery_required: bool,
        restored: int,
        files_in_round: int,
        bulk_operation_id: str | None,
        playlist_carry: dict[str, Any] | None,
        identities: dict[str, SourceIdentity],
        changed: list[Any],
        path_refused: list[tuple[Any, dict[str, Any]]] | None = None,
        not_put_back: Sequence[Any] = (),
        file_in_doubt: bool | None = None,
    ) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.plan = plan
        self.recovery_required = recovery_required
        self.restored = restored
        self.files_in_round = files_in_round
        self.bulk_operation_id = bulk_operation_id
        self.playlist_carry = playlist_carry
        self.identities = identities
        self.changed = changed
        # 0.7.60: files left out before the round started, a path their write would create
        # being too long (each plan and its ``not_writable_path`` refusal).
        self.path_refused = path_refused or []
        # 0.9.9: the round's files that were written and could not be put back, and whether the
        # failed file itself needs recovery (with a batch, often only another one does).
        self.not_put_back = not_put_back
        self.file_in_doubt = recovery_required if file_in_doubt is None else file_in_doubt


@dataclass(slots=True)
class WriteOutcome:
    """What the write rounds of one batch did (0.7.48)."""

    written: dict[str, Any] = field(
        default_factory=lambda: {"files": [], "renames": [], "file_operation_ids": []}
    )
    failed_files: list[dict[str, Any]] = field(default_factory=list)
    isolated_failures: list[dict[str, Any]] = field(default_factory=list)
    not_written: list[dict[str, Any]] = field(default_factory=list)
    stop: dict[str, Any] | None = None
    # 0.7.55: files left out because their plan has a failed file's refused class.
    same_class_excluded: int = 0
    # 0.8.23: a Stop ended a chunked run between two chunks.
    stopped: bool = False

    def exclude_changed(
        self,
        plans: Sequence[Any],
        round_index: int,
        service: AutomationService,
        settings: UserSettings,
        baseline: Mapping[str, SourceIdentity] | None,
    ) -> None:
        sources = baseline or {}
        self.failed_files.extend(
            {
                "path": str(plan.path),
                "reason": "source_changed",
                **external_edit(
                    settings,
                    service.session_factory,
                    plan.path,
                    plan.size_bytes,
                    plan.modified_time_ns,
                    source.sha256_hex
                    if (source := sources.get(normalize_path(plan.path)))
                    else None,
                ),
                "message": (
                    "The file changed while a failed file was isolated; it was left out and "
                    "not written."
                ),
                "round": round_index,
            }
            for plan in plans
        )

    def exclude_path_refused(
        self, refused: Sequence[tuple[Any, dict[str, Any]]], round_index: int
    ) -> None:
        """Leave out the files a path of whose write would be too long (0.7.60)."""

        self.failed_files.extend(
            {
                **document,
                "path": str(plan.path),
                "round": round_index,
                "recovery_required": False,
            }
            for plan, document in refused
        )

    def exclude_same_class(
        self, plans: Sequence[Any], failure: RoundFailed, round_index: int, failure_class: str
    ) -> None:
        """Leave out the remaining files whose plan has the failed file's refused class."""

        reason, message = failure_reason(failure.cause)
        failed_path = None if failure.plan is None else str(failure.plan.path)
        value = failure_class.partition(":")[2]
        self.failed_files.extend(
            {
                "path": str(plan.path),
                "reason": "same_failure_class",
                "message": (
                    f"Left out with {failed_path}: its write was refused ({reason}: {message}) "
                    f"and this file's plan writes the same value ({value}); it was not "
                    "written. Preview again after the cause is fixed."
                ),
                "round": round_index,
                "failure_class": failure_class,
                "recovery_required": False,
            }
            for plan in plans
        )
        self.same_class_excluded += len(plans)

    def exclude_not_put_back(self, failure: RoundFailed, round_index: int) -> None:
        """Name the files that this round wrote and could not put back (0.9.9): they are changed,
        so they are neither written files of the batch nor files it did not get to."""

        self.failed_files.extend(
            {
                "path": str(plan.path),
                "reason": "recovery_required",
                "message": (
                    "This file was written before another file of its batch failed, and could "
                    "not be put back."
                ),
                "round": round_index,
                "recovery_required": True,
            }
            for plan in failure.not_put_back
        )

    def record_round(self, failure: RoundFailed, round_index: int, *, isolated: bool) -> None:
        reason, message = failure_reason(failure.cause)
        # 0.7.60: the failure's own detail (errno, the system's message, which path failed).
        detail = detail_of(failure.cause)
        if failure.plan is not None:
            self.failed_files.append(
                {
                    "path": str(failure.plan.path),
                    "reason": reason,
                    "message": message,
                    "round": round_index,
                    "recovery_required": failure.file_in_doubt,
                    "detail": detail,
                }
            )
        self.isolated_failures.append(
            {
                "round": round_index,
                "path": None if failure.plan is None else str(failure.plan.path),
                "reason": reason,
                "message": message,
                "files_in_round": failure.files_in_round,
                "files_restored": failure.restored,
                "recovery_required": failure.recovery_required,
                "bulk_operation_id": failure.bulk_operation_id,
                "isolated": isolated,
                "playlist_carry": failure.playlist_carry,
                "detail": detail,
            }
        )

    def failure_details(self) -> dict[str, Any]:
        return {
            "failed_files": self.failed_files,
            "failed_count": len(self.failed_files),
            "isolated_failures": self.isolated_failures,
            "isolation_rounds": sum(bool(item["isolated"]) for item in self.isolated_failures),
            "same_class_excluded_count": self.same_class_excluded,
            "not_written": self.not_written,
            "recovery_required": bool(self.stop and self.stop.get("recovery_required")),
        }


def failure_reason(exc: BaseException) -> tuple[str, str]:
    """A write failure's reason code and its most specific per-file message."""

    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and len(chain) < 8:
        chain.append(current)
        current = current.__cause__
    specific = next(
        (item for item in chain if isinstance(item, MetadataMutationError)),
        chain[0],
    )
    message = str(specific) or type(specific).__name__
    if any(isinstance(item, PathLimitError) for item in chain):
        return "not_writable_path", message
    if any(isinstance(item, CodecMismatchError) for item in chain):
        return "not_writable_codec_mismatch", message
    # 0.7.60: an operating-system error is a file-system failure even when a writer wrapped it
    # in its staging error (the staged copy could not be created, not refused for its tags).
    if any(file_system_error(item) is not None for item in chain):
        return "filesystem_error", message
    if any(isinstance(item, ID3WriteError) for item in chain):
        return "not_writable_staging", message
    return "write_failed", message


def failed_playlist(exc: BaseException) -> Path | None:
    """0.9.9: the local playlist whose change failed, when that is why a write failed."""

    current: BaseException | None = exc
    for _link in range(12):
        if current is None:
            break
        if isinstance(current, MetadataMutationError) and current.playlist is not None:
            return current.playlist
        current = current.__cause__ or current.__context__
    return None


def stop_document(
    exc: BaseException, *, recovery_required: bool, limit_reached: bool = False
) -> dict[str, Any]:
    """Why the write rounds stopped, for ``not_written`` and the ``FAILED`` journal event. An
    error that says itself that its batch was not put back is believed (0.9.9)."""

    recovery_required = recovery_required or getattr(exc, "compensated", None) is False
    _reason, message = failure_reason(exc)
    if recovery_required:
        reason = "recovery_required"
        message = (
            f"{message} The transaction could not restore every file; run recovery and review "
            "Activity before writing again."
        )
    elif limit_reached:
        reason = "isolation_limit"
        message = (
            f"{message} {MAX_ISOLATION_ROUNDS} failing files were isolated already, so the "
            "remaining files were not written. Preview again to continue."
        )
    else:
        reason = "write_stopped"
    return {"reason": reason, "message": message, "recovery_required": recovery_required}


def unwritten(plan: Any, stop: Mapping[str, Any]) -> dict[str, Any]:
    return {"path": str(plan.path), "reason": stop.get("reason"), "message": stop.get("message")}


def chunks_of(files: Sequence[Any], size: int = CHUNK_SIZE) -> list[list[Any]]:
    """``files`` in chunks of ``size`` (0.8.23), in order; a last chunk of one file is
    avoided (one file is not a bulk transaction), so every chunk of a run of two or more files
    writes as one bulk transaction with its own receipt."""

    values = list(files)
    if len(values) <= size:
        return [values] if values else []
    chunks = [values[start : start + size] for start in range(0, len(values), size)]
    if len(chunks[-1]) == 1:
        chunks[-1].insert(0, chunks[-2].pop())
    return chunks


def _with_the_failed_playlist(
    failure: RoundFailed, remaining: Sequence[Any], playlists: RunPlaylists
) -> list[tuple[Any, dict[str, Any]]]:
    """0.9.9: when a file failed because a playlist could not be changed, the other files that
    playlist names, each with why it is left out. The files of its other playlists go on."""

    if (detail_of(failure.cause) or {}).get("step") not in PLAYLIST_STEPS:
        return []
    message = failure_reason(failure.cause)[1]
    playlist = failed_playlist(failure.cause)
    return [
        (
            plan,
            {
                "reason": PLAYLIST_FAILED,
                "message": (
                    f"{plan.path}: a playlist that names it could not be updated ({message}). "
                    "The song was left out and not written."
                ),
            },
        )
        for plan in playlists.sharing(failure.plan, remaining, playlist)
    ]


class IsolatedMetadataWriter:
    """Write a confirmed batch through the metadata transaction, isolating failing files."""

    def __init__(
        self,
        service: AutomationService,
        *,
        candidate_prefix: str,
        record_decision: DecisionRecorder,
        move_scope: MoveScope = no_move_scope,
        failure_class: FailureClassifier | None = None,
        plan_classes: PlanClasses | None = None,
        still_as_planned: Callable[[Any], bool] | None = None,
    ) -> None:
        """``still_as_planned`` (0.9.9) looks into each file once more right before the write, after
        its identity was read: the write accepts only those bytes. A file that is no longer what
        the plan was made for is left out (``changed_since_preview``)."""

        self._service = service
        self._candidate_prefix = candidate_prefix
        self._record_decision = record_decision
        self._move_scope = move_scope
        self._failure_class = failure_class
        self._plan_classes = plan_classes
        self._still_as_planned = still_as_planned

    def write_isolating(
        self,
        files: Sequence[WritePlan],
        backup_root: Path,
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        chunk_size: int = CHUNK_SIZE,
        on_chunk: Callable[[int, dict[str, Any]], None] | None = None,
        reviewed_sources: Mapping[str, SourceIdentity] | None = None,
        playlists: RunPlaylists | None = None,
    ) -> WriteOutcome:
        """Write the confirmed files; with stop hooks (``is_cancelled``), in chunks (0.8.23).

        Without ``is_cancelled`` the files are one isolating batch, exactly as before. With it,
        they are written in chunks of ``chunk_size`` (``chunks_of``): each chunk is its own
        isolating bulk transaction with its own receipt (its files' identities read again, its
        failures isolated within it), ``is_cancelled`` is asked before each chunk and never
        inside one, and the files of the chunks not started are listed as ``not_written`` with
        the reason ``stopped`` (``outcome.stopped``). ``on_chunk(position, written)`` hears each
        written chunk (the caller records the run's chunks). The merged ``written`` lists every
        chunk's ``bulk_operation_ids`` and ``chunks`` (each chunk's bulk or single-file receipt
        and its files); ``bulk_operation_id`` stays the first chunk's.

        Supplied ``reviewed_sources`` bind each file to its preview identity, keyed by
        normalized path. A missing or different identity leaves that file out before its
        decision is recorded.

        0.9.9: with ``playlists`` (the previewed playlist changes of the moves), each
        transaction also changes its own files' lines in the local playlists. A chunk then
        holds no more files than its journal can hold with their playlist lines.
        """

        reviewed = None if reviewed_sources is None else dict(reviewed_sources)
        if is_cancelled is None:
            if playlists is not None and len(playlists.split(files, max(1, len(files)))) > 1:
                raise ValueError("These playlist changes need more than one transaction.")
            return self._write_isolating_batch(
                files,
                backup_root,
                settings,
                progress,
                reviewed_sources=reviewed,
                playlists=playlists,
            )
        outcome = WriteOutcome()
        chunks = (
            chunks_of(files, chunk_size)
            if playlists is None
            else playlists.split(files, chunk_size)
        )
        total = sum(len(chunk) for chunk in chunks)
        done = 0
        chunk_documents: list[dict[str, Any]] = []
        for position, chunk in enumerate(chunks):
            if is_cancelled():
                outcome.stopped = True
                stop = {"reason": STOPPED_REASON, "message": STOPPED_MESSAGE}
                outcome.not_written.extend(
                    unwritten(plan, stop) for rest in chunks[position:] for plan in rest
                )
                break
            offset = done

            def chunk_progress(
                completed: int, _total: int, text: str, *, offset: int = offset
            ) -> None:
                if progress is not None:
                    progress(offset + completed, total, text)

            part = self._write_isolating_batch(
                chunk,
                backup_root,
                settings,
                chunk_progress,
                reviewed_sources=reviewed,
                playlists=playlists,
            )
            done += len(chunk)
            written = part.written
            outcome.written["files"].extend(written.get("files", []))
            outcome.written["renames"].extend(written.get("renames", []))
            outcome.written["file_operation_ids"].extend(written.get("file_operation_ids", []))
            if written.get("files"):
                document = {
                    "position": position,
                    "bulk_operation_id": written.get("bulk_operation_id"),
                    "file_operation_ids": list(written.get("file_operation_ids", [])),
                    "file_count": len(written.get("files", [])),
                }
                chunk_documents.append(document)
                if on_chunk is not None:
                    on_chunk(position, document)
            outcome.failed_files.extend(part.failed_files)
            outcome.isolated_failures.extend(part.isolated_failures)
            outcome.not_written.extend(part.not_written)
            outcome.same_class_excluded += part.same_class_excluded
            if part.stop is not None:
                outcome.stop = part.stop
                listener = batch_failures.active()
                if part.stop.get("recovery_required") or (listener and listener.reason):
                    # Recovery or a stop at this file precludes the next chunk.
                    outcome.not_written.extend(
                        unwritten(plan, part.stop)
                        for rest in chunks[position + 1 :]
                        for plan in rest
                    )
                    break
        bulk_ids = [
            str(item["bulk_operation_id"]) for item in chunk_documents if item["bulk_operation_id"]
        ]
        outcome.written["bulk_operation_ids"] = bulk_ids
        outcome.written["bulk_operation_id"] = bulk_ids[0] if bulk_ids else None
        outcome.written["chunks"] = chunk_documents
        return outcome

    def _write_isolating_batch(
        self,
        files: Sequence[WritePlan],
        backup_root: Path,
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        *,
        reviewed_sources: Mapping[str, SourceIdentity] | None,
        playlists: RunPlaylists | None = None,
    ) -> WriteOutcome:
        """Write the batch; on a file's failure write the rest again without it (bounded).

        Every round writes a subset of the confirmed files and nothing else. Each isolation
        round captures every file's identity again and accepts it only with the first round's
        size and SHA-256 (a restored file's modification time may differ on a share); a file that
        changed in between is left out (``source_changed``), never written.
        """

        outcome = WriteOutcome()
        # 0.8.37 (part RP): a file whose planned values break a field write policy is left out
        # before any round (``field_policy``); the others are written.
        refused = self._field_policy_refusals(files, settings)
        if refused:
            outcome.exclude_path_refused(refused, 0)
            left_out = {id(plan) for plan, _document in refused}
            files = [plan for plan in files if id(plan) not in left_out]
            if not files:
                return outcome
        remaining = list(files)
        baseline: dict[str, SourceIdentity] | None = None
        for round_index in range(MAX_ISOLATION_ROUNDS + 1):
            try:
                written = self.write(
                    remaining,
                    backup_root,
                    settings,
                    progress,
                    baseline=baseline,
                    reviewed_sources=reviewed_sources,
                    playlists=playlists,
                )
            except RoundFailed as failure:
                if baseline is None:
                    baseline = failure.identities
                outcome.exclude_changed(
                    failure.changed, round_index, self._service, settings, baseline
                )
                outcome.exclude_path_refused(failure.path_refused, round_index)
                left_out = (
                    {id(plan) for plan in failure.changed}
                    | {id(plan) for plan, _document in failure.path_refused}
                    | {id(plan) for plan in failure.not_put_back}
                    | {id(failure.plan)}
                )
                remaining = [plan for plan in remaining if id(plan) not in left_out]
                if failure.plan is None and failure.path_refused and not remaining:
                    # 0.7.60: every remaining file was refused before the round wrote anything.
                    outcome.stop = {
                        "reason": "every_file_failed",
                        "message": failure_reason(failure.cause)[1],
                        "recovery_required": False,
                    }
                    return outcome
                # A file's own write failed and its round was restored: the rest may be retried.
                retry = failure.plan is not None and not failure.recovery_required
                listener = batch_failures.active()
                if listener and listener.kind == "duplicates":
                    # A failed transfer to the retained copy is known before isolation
                    # retries another file. A rollback never makes a full disk safe.
                    error = (
                        {"recovery_required": True} if failure.recovery_required else failure.cause
                    )
                    if listener.record(error) == "stop":
                        retry = False
                same_class = (
                    self._same_failure_class(remaining, failure, settings) if retry else None
                )
                if same_class is not None:
                    excluded = {id(plan) for plan in same_class[1]}
                    remaining = [plan for plan in remaining if id(plan) not in excluded]
                if retry and playlists is not None:
                    # 0.9.9: its playlist could not be changed, so no song it names is moved.
                    named = _with_the_failed_playlist(failure, remaining, playlists)
                    outcome.exclude_path_refused(named, round_index)
                    excluded = {id(plan) for plan, _document in named}
                    remaining = [plan for plan in remaining if id(plan) not in excluded]
                isolate = retry and bool(remaining) and round_index < MAX_ISOLATION_ROUNDS
                outcome.record_round(failure, round_index, isolated=isolate)
                outcome.exclude_not_put_back(failure, round_index)
                if same_class is not None:
                    outcome.exclude_same_class(same_class[1], failure, round_index, same_class[0])
                if isolate:
                    continue
                if retry and not remaining:
                    outcome.stop = {
                        "reason": "every_file_failed",
                        "message": failure_reason(failure.cause)[1],
                        "recovery_required": False,
                    }
                    return outcome
                outcome.stop = stop_document(
                    failure.cause,
                    recovery_required=failure.recovery_required,
                    limit_reached=retry,
                )
                outcome.not_written = [unwritten(plan, outcome.stop) for plan in remaining]
                return outcome
            outcome.exclude_changed(
                written.pop("changed"), round_index, self._service, settings, baseline
            )
            outcome.exclude_path_refused(written.pop("path_refused", []), round_index)
            outcome.written = written
            return outcome
        return outcome  # pragma: no cover - every round returns or continues

    def _field_policy_refusals(
        self, files: Sequence[WritePlan], settings: UserSettings
    ) -> list[tuple[Any, dict[str, Any]]]:
        """0.8.37 (part RP): the files whose planned values change a field the field write
        policies keep (``application/field_policies.operation_refusal``: *Never change*, and
        *Fill only if empty* where the file has a value), each with its refusal."""

        from sqlalchemy import select

        from beatneat.application.field_policies import (
            FIELD_POLICY_REFUSAL,
            inventory_values,
            managed_values,
            operation_refusal,
            policies_of,
            refusal_message,
        )
        from beatneat.db.models import InventoryRecordModel
        from beatneat.domain.genre_values import genres_from_document

        if not files or not policies_of(settings).active:
            return []
        keys = [normalize_path(plan.path) for plan in files]
        rows: dict[str, tuple[dict[str, str | None], tuple[str, ...]]] = {}
        with self._service.session_factory() as session:
            for start in range(0, len(keys), 500):
                for record in session.scalars(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path.in_(keys[start : start + 500])
                    )
                ):
                    rows[str(record.normalized_path)] = (
                        inventory_values(record),
                        genres_from_document(record.genres, record.genre),
                    )
        refused: list[tuple[Any, dict[str, Any]]] = []
        for plan, key in zip(files, keys, strict=True):
            row = rows.get(key)
            if row is None:
                continue
            current, current_genres = row
            written = managed_values(plan.values)
            planned_genres = tuple(getattr(plan.values, "genres", None) or ())
            if planned_genres:
                # 0.8.37 (merge of parts QX and RP): a write of several genres (the genre
                # repair's, its lost genres among them) changes the genre field when the list
                # changes, also when the first genre stays: the policies compare every genre.
                current = {**current, "genre": "; ".join(current_genres) or None}
                written = {**written, "genre": "; ".join(planned_genres)}
            decision = operation_refusal(settings, current, written)
            if decision is None:
                continue
            refused.append(
                (
                    plan,
                    {
                        "reason": FIELD_POLICY_REFUSAL,
                        "message": refusal_message(decision),
                        "field_policy": [item.document() for item in decision.kept],
                    },
                )
            )
        return refused

    def _same_failure_class(
        self, remaining: list[Any], failure: RoundFailed, settings: UserSettings
    ) -> tuple[str, list[Any]] | None:
        """The failed file's refused class and the remaining files of it (0.7.55), if any."""

        if (
            self._failure_class is None
            or self._plan_classes is None
            or not getattr(settings, "isolate_failure_class", True)
        ):
            return None
        failure_class = self._failure_class(failure.cause)
        if failure_class is None:
            return None
        plan_classes = self._plan_classes
        same = [plan for plan in remaining if failure_class in plan_classes(plan)]
        return (failure_class, same) if same else None

    def write(
        self,
        files: Sequence[WritePlan],
        backup_root: Path,
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        *,
        baseline: Mapping[str, SourceIdentity] | None = None,
        require_complete: bool = False,
        reviewed_sources: Mapping[str, SourceIdentity] | None = None,
        playlists: RunPlaylists | None = None,
    ) -> dict[str, Any]:
        """Record the decisions, bind the snapshots and write the batch through the seam.

        ``baseline`` (an isolation round, 0.7.48): each file's identity from the first round; a
        file whose size or SHA-256 differs from it now is left out (``changed``) instead of
        refusing the batch. With ``reviewed_sources`` set, the first round checks the exact
        identity from Preview as well, and retries keep that path spelling. With ``playlists``
        (0.9.9) the manifests also hold their files' lines in the local playlists; a file whose
        playlist is no longer as previewed is left out.
        ``RoundFailed`` reports a failed write and whether recovery is required.
        """

        service = self._service
        if any(
            plan.values.keep_artist_list_version != keep_artist_list_version(plan.path, settings)
            for plan in files
        ):
            raise ValueError("The separate artist setting changed. Preview again.")
        batch_id = str(uuid4())
        members: list[tuple[Any, MutationManifest, str, str, Path | None]] = []
        identities: dict[str, SourceIdentity] = {}
        changed: list[Any] = []
        path_refused: list[tuple[Any, dict[str, Any]]] = []
        max_path = settings_max_path(settings)

        # An isolation round accepts only the bytes of the first round: they were looked into.
        look = self._still_as_planned if baseline is None else None

        def capture(plan: WritePlan) -> tuple[SourceIdentity | MetadataMutationError, bool]:
            try:
                identity = capture_source_identity(plan.path)
            except MetadataMutationError as exc:
                return exc, False
            return identity, look is None or look(plan)

        # 0.7.57: the files' identities (a full read and SHA-256 each) are read in bounded
        # parallel lanes and used in the files' order, exactly as the serial loop used them.
        with contextlib.closing(
            ordered_reads(capture, files, thread_name_prefix="write-identity")
        ) as captured:
            for plan, (outcome, as_planned) in zip(files, captured, strict=True):
                key = normalize_path(plan.path)
                decision_id = str(uuid4())
                candidate_id = f"{self._candidate_prefix}{uuid4()}"
                if baseline is None:
                    # 0.7.99: such a file is left out; the others are written.
                    if isinstance(outcome, MetadataMutationError):
                        path_refused.append(
                            (
                                plan,
                                {
                                    "reason": "source_unreadable",
                                    "message": (
                                        f"{plan.path} could not be read before the write ("
                                        f"{outcome}); it was left out and not written."
                                    ),
                                    "detail": detail_of(outcome),
                                },
                            )
                        )
                        continue
                    identity = outcome
                    reviewed = None if reviewed_sources is None else reviewed_sources.get(key)
                    if (
                        not as_planned
                        or identity.size_bytes != plan.size_bytes
                        or identity.modified_time_ns != plan.modified_time_ns
                        or (
                            reviewed_sources is not None
                            and (
                                reviewed is None
                                or identity != reviewed
                                or str(identity.path) != str(reviewed.path)
                            )
                        )
                    ):
                        path_refused.append(
                            (
                                plan,
                                {
                                    "reason": "changed_since_preview",
                                    **external_edit(
                                        settings,
                                        service.session_factory,
                                        plan.path,
                                        plan.size_bytes,
                                        plan.modified_time_ns,
                                        reviewed.sha256_hex if reviewed else None,
                                    ),
                                    "message": (
                                        f"{plan.path} changed since it was planned; it was left "
                                        "out and not written. Preview again."
                                    ),
                                },
                            )
                        )
                        continue
                else:
                    first = baseline.get(key)
                    if isinstance(outcome, MetadataMutationError):
                        changed.append(plan)
                        continue
                    identity = outcome
                    if (
                        first is None
                        or identity.size_bytes != first.size_bytes
                        or identity.sha256_hex != first.sha256_hex
                        or (require_complete and identity != first)
                        or (reviewed_sources is not None and str(identity.path) != str(first.path))
                    ):
                        changed.append(plan)
                        continue
                identities[key] = identity
                try:
                    safe = build_collision_safe_mutation_manifest(
                        decision_id=decision_id,
                        source=identity,
                        managed_values=bind_wav_riff_info(plan.values, identity.path, settings),
                        library_root=plan.library_root,
                        target_relative_path=plan.target_relative,
                        backup_root=backup_root,
                        intake_folders=settings.intake_folders,
                    )
                    # The preview already chose the number. A last-minute arrival
                    # cannot authorize a second suffix or a different destination.
                    if str(safe.manifest.target_path) != str(
                        plan.library_root.joinpath(*plan.target_relative.parts)
                    ):
                        path_refused.append(
                            (
                                plan,
                                {
                                    "reason": "path_changed",
                                    "message": FILENAME_PREVIEW_CHANGED,
                                },
                            )
                        )
                        continue
                except ValueError as exc:
                    # 0.8.x (unreleased): a file whose path the manifest refuses (unsafe, or
                    # too long to keep) is left out on its own; it never stops the batch. On
                    # production one such file stopped a 147,000-file genre repair twice.
                    path_refused.append(
                        (
                            plan,
                            {
                                "reason": "unsafe_path",
                                "message": (
                                    f"{plan.path}: its path cannot be written ({exc}); it was "
                                    "left out and not written."
                                ),
                            },
                        )
                    )
                    continue
                # 0.7.60: a file a path of whose write would be too long is left out before
                # the round starts (its preview refused it too; this is the round's own check
                # of its exact manifest), so it can never roll back the files written before it.
                path_refusal = manifest_path_refusal(safe.manifest, max_path=max_path)
                if path_refusal is not None:
                    path_refused.append((plan, path_refusal.document(plan.path)))
                    continue
                members.append(
                    (
                        plan,
                        safe.manifest,
                        decision_id,
                        candidate_id,
                        safe.skipped_occupied_destination,
                    )
                )
        if playlists is not None and members:
            bound_playlists = playlists.bind([member[1] for member in members])
            path_refused.extend(
                (members[index][0], document)
                for index, document in sorted(bound_playlists.left_out.items())
            )
            members = [
                (member[0], manifest, *member[2:])
                for index, (member, manifest) in enumerate(
                    zip(members, bound_playlists.manifests, strict=True)
                )
                if index not in bound_playlists.left_out
            ]
        if require_complete and (changed or path_refused):
            raise RoundFailed(
                cause=MetadataMutationError(
                    "A confirmed album member changed or could not be written."
                ),
                plan=None,
                recovery_required=False,
                restored=0,
                files_in_round=0,
                bulk_operation_id=None,
                playlist_carry=None,
                identities=identities,
                changed=changed,
                path_refused=path_refused,
            )
        # 0.7.99: each file's decision and snapshot in a transaction of its own; a
        # refused one leaves that file out (decision_refused) instead of failing the batch.
        bound: list[tuple[Any, MutationManifest, str, str, Path | None]] = []
        for member in members:
            plan, manifest, decision_id, candidate_id, _skipped = member
            try:
                with service.session_factory.begin() as session:
                    self._record_decision(session, plan, batch_id, decision_id, candidate_id)
                    ReviewExecutionSnapshotRepository(session).bind(
                        manifest,
                        MutationAuthorization(
                            manifest_id=manifest.manifest_id,
                            apply_authorized=True,
                            source_removal_authorized=manifest.requires_source_removal,
                            review_candidate_id=candidate_id,
                        ),
                    )
            except (ValueError, LookupError) as exc:
                path_refused.append(
                    (
                        plan,
                        {
                            "reason": "decision_refused",
                            "message": (
                                f"{plan.path}: its write could not be authorized ({exc}); it "
                                "was left out and not written. Rescan its folder and preview "
                                "again."
                            ),
                        },
                    )
                )
                continue
            bound.append(member)
        if (
            playlists is not None
            and bound
            and len(bound) < len(members)
            and any(member[1].playlist_edits or member[1].playlist_bulk_undo for member in members)
        ):
            # 0.9.9: the playlist edits also hold the refused file's lines: plan them again for
            # the files that are left (the decisions recorded above are not used).
            return self._write_without_refused(
                [member[0] for member in bound],
                backup_root,
                settings,
                progress,
                baseline=baseline,
                reviewed_sources=reviewed_sources,
                playlists=playlists,
                changed=changed,
                path_refused=path_refused,
            )
        members = bound
        if not members or (require_complete and path_refused):
            raise RoundFailed(
                cause=(
                    MetadataMutationError("Every remaining file changed; nothing was written.")
                    if not path_refused
                    else MetadataMutationError(
                        "Every remaining file was refused before the write started: "
                        f"{path_refused[0][1]['message']}"
                    )
                ),
                plan=None,
                recovery_required=False,
                restored=0,
                files_in_round=0,
                bulk_operation_id=None,
                playlist_carry=None,
                identities=identities,
                path_refused=path_refused,
                changed=changed,
            )
        # Only files whose path changes get a new Plex item; an in-place write keeps its item
        # and its playlist entries (a case-only rename is a move, as for the playlist carry).
        sources = tuple(
            manifest.source.path
            for _plan, manifest, *_rest in members
            if path_changed(manifest.source.path, manifest.target_path)
        )
        moving = bool(sources)
        receipts: list[MetadataMutationReceipt] = []
        bulk_operation_id: str | None = None
        failure: MetadataMutationError | BulkMetadataMutationError | None = None
        single_operation_id = uuid4().hex
        projection = FileProjectionService(session_factory=service.session_factory)
        # One playlist carry scope per round, for that round's moving files only: a failed
        # round moved nothing, and its captured entries are abandoned as the scope closes.
        # 0.8.x (unreleased): a keep-path tool's files renamed to fit (over_long_paths) move,
        # so their playlist entries are carried too.
        scope = (
            fit_move_scope(
                service, sources, operation_kind=self._candidate_prefix.rstrip(":") or "write"
            )
            if moving and self._move_scope is no_move_scope
            else self._move_scope(sources, moving)
        )
        with scope as carry:
            try:
                if len(members) == 1:
                    _plan, manifest, _decision, candidate_id, _skipped = members[0]
                    receipt = MetadataMutationExecutor(
                        event_store=FileTransactionEventStore(service.session_factory)
                    ).apply(
                        manifest=manifest,
                        authorization=MutationAuthorization(
                            manifest_id=manifest.manifest_id,
                            apply_authorized=True,
                            source_removal_authorized=manifest.requires_source_removal,
                            review_candidate_id=candidate_id,
                        ),
                        operation_id=single_operation_id,
                    )
                    receipts = [receipt]
                    projection.project(receipt.operation_id)
                else:
                    plan_members = [
                        BulkMutationMember(manifest=manifest, review_candidate_id=candidate_id)
                        for _plan, manifest, _decision, candidate_id, _skipped in members
                    ]
                    bulk = BulkMutationPlan.build(plan_members)
                    bulk_receipt = BulkMetadataMutationExecutor(
                        event_store=BulkFileTransactionEventStore(service.session_factory),
                        file_event_store=FileTransactionEventStore(service.session_factory),
                        project=projection.project,
                        progress=progress,
                    ).apply(
                        plan=bulk,
                        authorization=BulkMutationAuthorization(
                            plan_id=bulk.plan_id,
                            apply_authorized=True,
                            manifest_ids=tuple(
                                member.manifest.manifest_id for member in plan_members
                            ),
                            source_removal_manifest_ids=tuple(
                                member.manifest.manifest_id
                                for member in plan_members
                                if member.manifest.requires_source_removal
                            ),
                        ),
                    )
                    receipts = list(bulk_receipt.member_receipts)
                    bulk_operation_id = bulk_receipt.operation_id
            except (MetadataMutationError, BulkMetadataMutationError) as exc:
                if receipts:
                    # One file committed and only its projection failed: not a write failure.
                    raise
                failure = exc
            for receipt in receipts:
                carry.moved(receipt.source_path, receipt.target_path)
        playlist_carry = carry.playlist_summary()
        if failure is not None:
            round_failed = self.round_failure(
                failure,
                members=[member[0] for member in members],
                single_operation_id=single_operation_id,
                playlist_carry=playlist_carry,
                identities=identities,
                changed=changed,
            )
            round_failed.path_refused = path_refused + round_failed.path_refused
            raise round_failed
        if playlists is not None:
            playlists.committed(receipt.manifest for receipt in receipts)
        kept: dict[str, str] = {}  # the backups that have to stay, and why
        if settings.backup_strategy != "full_file":
            # 0.7.96 part B: a write that clears fields keeps its backup, so its
            # Undo restores them whatever backup_strategy says. 0.7.98 part A: so
            # does a frames-only write of a duplicate removal's rating frames under
            # frames_only_backup = retain (its carry's Undo restores the file). 0.8.21
            # (0.8.21): so does a genre repair's genre-only write (ruling dm: undoable).
            # 0.9.9: a playlist's Undo needs every backup of its transaction.
            from beatneat.application.review_tag_history import remember

            grouped = any(manifest.playlist_edits for _plan, manifest, *_rest in members)
            clearing = {
                normalize_path(manifest.source.path)
                for plan, manifest, *_rest in members
                if grouped
                or requires_review_backup(manifest)
                or (
                    getattr(plan, "kind", None) in {"user_frames", "genre_only"}
                    and settings.frames_only_backup == "retain"
                )
            }
            for receipt in receipts:
                if normalize_path(receipt.source_path) in clearing:
                    continue
                if not remember(service.session_factory, receipt):
                    continue
                if notice := release_after_write(receipt, backup_root):
                    kept[receipt.operation_id] = notice
        by_source = {normalize_path(plan.path): (plan, skipped) for plan, *_m, skipped in members}
        written_files: list[dict[str, Any]] = []
        renames: list[dict[str, str]] = []
        for receipt in receipts:
            plan, skipped = by_source[normalize_path(receipt.source_path)]
            entry = {
                **plan.document(),
                "source": str(receipt.source_path),
                "target": str(receipt.target_path),
                "operation_id": receipt.operation_id,
                "path_change": mutation_path_change_kind(receipt.manifest),
                "skipped_occupied_destination": None if skipped is None else str(skipped),
            }
            if receipt.operation_id in kept:
                entry["backup_notice"] = kept[receipt.operation_id]
            written_files.append(entry)
            if str(receipt.source_path) != str(receipt.target_path):
                renames.append({"from": str(receipt.source_path), "to": str(receipt.target_path)})
        return {
            "files": written_files,
            "renames": renames,
            "file_operation_ids": [receipt.operation_id for receipt in receipts],
            "bulk_operation_id": bulk_operation_id,
            "playlist_carry": playlist_carry,
            "changed": changed,
            "path_refused": path_refused,
        }

    def _write_without_refused(
        self,
        files: Sequence[WritePlan],
        backup_root: Path,
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        *,
        baseline: Mapping[str, SourceIdentity] | None,
        reviewed_sources: Mapping[str, SourceIdentity] | None,
        playlists: RunPlaylists,
        changed: list[Any],
        path_refused: list[tuple[Any, dict[str, Any]]],
    ) -> dict[str, Any]:
        """The same round without the files refused so far (``changed``, ``path_refused``)."""

        try:
            written = self.write(
                files,
                backup_root,
                settings,
                progress,
                baseline=baseline,
                reviewed_sources=reviewed_sources,
                playlists=playlists,
            )
        except RoundFailed as failure:
            failure.changed = [*changed, *failure.changed]
            failure.path_refused = [*path_refused, *failure.path_refused]
            raise
        written["changed"] = [*changed, *written["changed"]]
        written["path_refused"] = [*path_refused, *written["path_refused"]]
        return written

    def round_failure(
        self,
        failure: MetadataMutationError | BulkMetadataMutationError,
        *,
        members: Sequence[Any],
        single_operation_id: str,
        playlist_carry: dict[str, Any] | None,
        identities: dict[str, SourceIdentity],
        changed: list[Any],
    ) -> RoundFailed:
        """Which file failed, and whether the files of its round are intact again."""

        file_events = FileTransactionEventStore(self._service.session_factory)

        def needs_recovery(member_operation_id: str | None) -> bool:
            if member_operation_id is None:
                return False
            history = file_events.load_transaction(member_operation_id)
            return bool(history) and history[-1].event_type == "RECOVERY_REQUIRED"

        if isinstance(failure, BulkMetadataMutationError):
            index = failure.failed_member_index
            # 0.7.60: a batch refused before it started names every refused member; all of
            # them are left out at once (the first as this round's failure). 0.8.62: a member
            # whose change no longer matches its approval is a refused decision, with its reason.
            refused_rest = [
                (
                    members[other],
                    {
                        "reason": {
                            "approval_changed": "decision_refused",
                            # 0.8.67: an interrupted change of the file is still waiting.
                            "change_waiting": "write_failed",
                        }.get(str(failure.refusal_kind), "not_writable_path"),
                        "message": str(failure),
                        "detail": failure.detail,
                    },
                )
                for other in failure.refused_member_indexes
                if other != index and other < len(members)
            ]
            changed_files = [
                members[other] for other in failure.not_put_back if other < len(members)
            ]
            in_doubt = needs_recovery(failure.failed_member_operation_id)
            return RoundFailed(
                cause=failure,
                plan=None if index is None or index >= len(members) else members[index],
                recovery_required=failure.compensated is False or in_doubt,
                not_put_back=changed_files,
                # A batch that names no such file leaves only the failed one to look at.
                file_in_doubt=in_doubt or (failure.compensated is False and not changed_files),
                restored=failure.completed_members if failure.compensated is True else 0,
                files_in_round=len(members),
                bulk_operation_id=failure.operation_id,
                playlist_carry=playlist_carry,
                identities=identities,
                changed=changed,
                path_refused=refused_rest,
            )
        return RoundFailed(
            cause=failure,
            plan=members[0] if members else None,
            recovery_required=needs_recovery(single_operation_id),
            restored=0,
            files_in_round=len(members),
            bulk_operation_id=None,
            playlist_carry=playlist_carry,
            identities=identities,
            changed=changed,
        )


__all__ = [
    "MAX_ISOLATION_ROUNDS",
    "DecisionRecorder",
    "FailureClassifier",
    "IsolatedMetadataWriter",
    "MoveScope",
    "MoveSeam",
    "PlanClasses",
    "RoundFailed",
    "WriteOutcome",
    "WritePlan",
    "check_unread_moves",
    "exact_value_failure_class",
    "failure_reason",
    "no_move_scope",
    "stop_document",
    "unwritten",
]

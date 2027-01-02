"""Explicit, recoverable removal of one current duplicate-candidate member."""

from __future__ import annotations

import ctypes
import os
import stat
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.application import exact_files, inbox_rules
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import path_present
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _remove_verified_source,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _copy_from_stable_handle,
    capture_file_identity,
)
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.restored_file import release_recovery_copy
from beatneat.application.standing_permission import PermissionRefusedError, running_grant
from beatneat.application.volume_reachability import linux_mount_locality
from beatneat.audio.wavpack_media import wavpack_path_change_refusal
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.inbox import InboxGrant
from beatneat.domain.path_limits import bounded_operation_name


def send2trash(path: object) -> None:
    """Move ``path`` to the Recycle Bin (0.8.64: the library loads on the first use, not at the
    desktop's start)."""

    from send2trash import send2trash as recycle  # type: ignore[import-untyped]

    recycle(path)


if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import PlaylistSwap


class DuplicateRecycleError(RuntimeError):
    """A requested duplicate removal could not be proven safe or recoverable."""


class RemovalSourceChanged(DuplicateRecycleError):
    """A selected song was refused before removal or journal intent."""


class ReplacedMeanwhileError(DuplicateRecycleError):
    """Another program's file has the name now. It stays. The text says where the old one is."""


type RemovalDestination = Literal["windows_recycle_bin", "managed_recovery"]
type RemovalKind = Literal["library_delete", "duplicate_remove"]


# 0.8.33: why a copy is never removed for another catalog name of the same file.
SAME_FILE_AS_KEPT: Final = "same file as the kept copy (another name for it)"
SAME_FILE_AS_ANOTHER: Final = "same file as another copy of its group (another name for it)"
_SAME_FILE_DETAIL: Final = (
    "a link, a hard link, a folder junction, or a mapped drive and its network name reach one "
    "file; moving this name would take the other with it, so it was not moved"
)


def same_physical_file(first: Path | str, second: Path | str) -> bool:
    """Whether two names reach one file (0.8.33).

    Two catalog rows can name one file: a symbolic link or a folder junction and its target, two
    hard links, or a mapped drive and its network name. ``os.stat`` follows links and answers the
    file's own device (volume serial number on Windows) and file index for each name; equal pairs
    are one file. No path is resolved (a mapped drive keeps its name). False when either name
    cannot be read or the file system gives no file index (the removal's own checks decide then).
    """

    try:
        one = os.stat(first)
        other = os.stat(second)
    except (OSError, ValueError):
        return False
    return one.st_ino != 0 and (one.st_dev, one.st_ino) == (other.st_dev, other.st_ino)


def same_file_message(reason: str) -> str:
    """The refusal's sentence: the reason and what it means."""

    return f"Not removed: {reason}; {_SAME_FILE_DETAIL}."


def _require_kept_copy(kept: Path, others: Sequence[Any]) -> None:
    """Refuse a removal whose kept copy is not in the group, or not the file it was."""

    wanted = normalize_path(kept)
    listed = next((other for other in others if other.normalized_path == wanted), None)
    if listed is None:
        raise DuplicateRecycleError(
            "The copy to keep is no longer in this group, so the selected file was not moved."
        )
    try:
        found = kept.lstat()
    except OSError as exc:
        raise DuplicateRecycleError(
            "The copy to keep is no longer available, so the selected file was not moved."
        ) from exc
    if (
        not stat.S_ISREG(found.st_mode)
        or found.st_size != listed.size_bytes
        or found.st_mtime_ns != listed.modified_time_ns
    ):
        raise DuplicateRecycleError(
            "The copy to keep changed after the check, so the selected file was not moved."
        )


@dataclass(frozen=True, slots=True)
class DuplicateRecycleReceipt:
    """Result of one user-authorized recoverable duplicate removal."""

    path: Path
    size_bytes: int
    remaining_group_members: int
    destination: Literal["windows_recycle_bin", "managed_recovery"]
    recovery_path: Path | None = None
    recovery_sha256: str | None = None
    prior_status: str | None = None
    prior_error_message: str | None = None
    # After a restore: what the person has to know about the recovery copy, if it had to stay.
    notice: str | None = None


@dataclass(frozen=True, slots=True)
class RecoverableFileRemovalReceipt:
    """Result of removing one current inventory file into recoverable storage."""

    path: Path
    size_bytes: int
    destination: RemovalDestination
    recovery_path: Path | None = None
    recovery_sha256: str | None = None
    prior_status: str | None = None
    prior_error_message: str | None = None


def removal_receipt_document(
    receipt: DuplicateRecycleReceipt | RecoverableFileRemovalReceipt,
) -> dict[str, object]:
    """Keep receipt paths in the wire and journal format shared by existing consumers."""

    return {
        key: str(value) if isinstance(value, Path) else value
        for key, value in asdict(receipt).items()
        if key != "notice"  # a removal has none
    }


@dataclass(frozen=True)
class AnsweredRemoval:
    """One side of a confirmed Inbox pair, only while its file step is running."""

    source: Path
    contents: exact_files.Content
    kept: Path
    verified: exact_files.Content
    rules: str
    # A same-name pair retires the library copy while its successor is still in the Inbox.
    intent: str = ""
    answer: str = ""


_answered: ContextVar[AnsweredRemoval | None] = ContextVar("inbox_removal", default=None)


@contextmanager
def answered_removal(pair: AnsweredRemoval) -> Iterator[None]:
    token = _answered.set(pair)
    try:
        yield
    finally:
        _answered.reset(token)


def _inbox_permission(
    source: Path, intent: Mapping[str, object] | None = None, *, inbox_intent: object = None
) -> Callable[[Session], None] | None:
    """0.9.13: work that runs under an Inbox folder's permission asks it in the transaction that
    records a removal. Any other work has no such question."""

    grant = running_grant()
    if not isinstance(grant, InboxGrant):
        return None

    def ask(session: Session) -> None:
        from beatneat.db.duplicate_exclusion_repository import protects_copy

        path = normalize_path(source)
        record_id = session.scalar(
            select(InventoryRecordModel.id).where(InventoryRecordModel.normalized_path == path)
        )
        pair = _answered.get()
        allowed = grant.choices.copies in {"better", "new"}
        if pair is not None:
            allowed = bool(
                intent
                and intent.get("managed_removal_intent") is True
                and (not pair.intent or (pair.answer and pair.intent == inbox_intent))
                and source == pair.source
                and source != pair.kept
                and (intent.get("size_bytes"), intent.get("recovery_sha256")) == pair.contents
                and inbox_rules.rules_now(grant.folder, session) == pair.rules
                and exact_files.named_content(pair.kept) == pair.verified
            )
        if (
            not allowed
            or not inbox_rules.holds(grant, session)
            or protects_copy(session, record_id, path)
        ):
            raise PermissionRefusedError(
                "This Inbox folder has no permission for this any more. Nothing was removed."
            )

    return ask


class RemovalJournal:
    """Keep the verified recovery address durable before a source can be retired."""

    def __init__(
        self,
        store: DuplicateRecoveryEventStore,
        *,
        operation_id: str,
        kind: RemovalKind,
        source: Path,
        context: Mapping[str, object] | None = None,
        playlist_factory: SessionFactory | None = None,
    ) -> None:
        self.operation_id = operation_id
        self._store = store
        self._kind: RemovalKind = kind
        self._source = source
        self._context = dict(context or {})
        self._started = False
        self._managed = False
        self._completed = False
        self._playlist_factory = playlist_factory
        self._playlist_intent: DuplicateRecoveryEvent | None = None
        self.playlist_swaps: tuple[PlaylistSwap, ...] = ()
        # 0.9.10: the playlists that something else saved while the song left its folder.
        self.playlists_left: tuple[Path, ...] = ()

    def keep_evidence(self, known: Mapping[str, object]) -> None:
        """0.9.10: what the file's record knew of its sound: the restore gives it back."""

        if known:
            self._context[PRIOR_EVIDENCE] = dict(known)

    @property
    def copy_recorded(self) -> bool:
        """The verified copy in managed recovery was recorded (0.8.64): a removal that failed
        after this may have left it there."""

        return self._managed

    def start(self, *, intent: Mapping[str, object] | None = None) -> None:
        pair = _answered.get()
        if pair and pair.intent:
            self._context["inbox_answer"] = pair.answer
        asked = _inbox_permission(
            self._source, intent, inbox_intent=self._context.get("inbox_intent")
        )
        self._start(intent, asked=asked)

    def _start(
        self, intent: Mapping[str, object] | None, *, asked: Callable[[Session], None] | None = None
    ) -> None:
        event = self._store.append(
            operation_id=self.operation_id,
            transaction_kind=self._kind,
            event_type="STARTED",
            source_path=self._source,
            message="Confirmed recoverable file removal started.",
            details={**self._context, **(intent or {})},
            asked=asked,
        )
        self._started = True
        self._managed = intent is not None
        if self._playlist_factory is not None:
            from beatneat.application.removal_playlists import prepare_removal_playlists

            self._playlist_intent = event
            self.playlist_swaps = prepare_removal_playlists(
                event, self._store, self._playlist_factory
            )

    def complete(self, receipt: DuplicateRecycleReceipt | RecoverableFileRemovalReceipt) -> None:
        try:
            self._complete(receipt)
        except Exception:
            if self._playlist_intent is None or self._playlist_factory is None:
                raise
            # 0.9.10: the song is gone from its folder. Finish what is left now, not only at the
            # next start, so that the answer is what is true.
            from beatneat.application.removal_playlists import settle_removal_playlists

            left = settle_removal_playlists(
                self._playlist_intent, self._store, self._playlist_factory
            )
            self._completed = True
            if left is None:
                raise
            self.playlists_left = left
            self.playlist_swaps = tuple(
                swap for swap in self.playlist_swaps if swap.edit.path not in left
            )

    def _complete(self, receipt: DuplicateRecycleReceipt | RecoverableFileRemovalReceipt) -> None:
        if self._playlist_intent is not None and self._playlist_factory is not None:
            from beatneat.application.removal_playlists import publish_removal_playlists

            publish_removal_playlists(
                self._playlist_intent, self.playlist_swaps, self._playlist_factory
            )
        # Before the last entry: no later start looks for them after it.
        self._discard_playlist_stages()
        self._store.append(
            operation_id=self.operation_id,
            transaction_kind=self._kind,
            event_type="COMPLETED",
            source_path=self._source,
            message="File moved to recoverable storage.",
            details={**self._context, **removal_receipt_document(receipt)},
        )
        self._completed = True

    def fail(self, message: str) -> None:
        if self._completed:
            return
        # If removal may have succeeded, a startup pass must prove the outcome from the bytes.
        if self._managed:
            try:
                if not path_present(self._source):
                    return
            except OSError:
                return
        if not self._started:
            self._start(None)
        self._discard_playlist_stages()
        self._store.append(
            operation_id=self.operation_id,
            transaction_kind=self._kind,
            event_type="FAILED",
            source_path=self._source,
            message=message,
            details=self._context,
        )

    @property
    def playlist_recovery_pending(self) -> bool:
        if self._playlist_intent is None or self._completed:
            return False
        try:
            return not path_present(self._source)
        except OSError:
            return True

    def _discard_playlist_stages(self) -> None:
        if self.playlist_swaps:
            from beatneat.application.playlist_file_transactions import (
                discard_prepared_playlist_swaps,
            )

            discard_prepared_playlist_swaps(self.playlist_swaps, self.operation_id)


class RecoverableFileRemovalService:
    """Remove one unchanged inventory file without permitting permanent deletion."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        local_destination: RemovalDestination = "managed_recovery",
    ) -> None:
        self._session_factory = session_factory
        self._local_destination = local_destination

    def remove(
        self,
        *,
        path: Path,
        recovery_directory: Path | None = None,
        reason: str = "Moved to recoverable storage by explicit Library deletion.",
        expected_destination: RemovalDestination | None = None,
        expected_source: PathIdentity | None = None,
        journal: RemovalJournal | None = None,
    ) -> RecoverableFileRemovalReceipt:
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._session_factory, (path,), DuplicateRecycleError)
        with self._session_factory() as session:
            member = session.execute(
                select(
                    InventoryRecordModel.size_bytes,
                    InventoryRecordModel.modified_time_ns,
                    InventoryRecordModel.status,
                    InventoryRecordModel.error_message,
                ).where(
                    InventoryRecordModel.normalized_path == normalize_path(path),
                    InventoryRecordModel.status != "unavailable",
                )
            ).one_or_none()
        if member is None:
            raise DuplicateRecycleError("The selected file is not current inventory.")
        try:
            identity = path.lstat()
        except OSError as exc:
            raise DuplicateRecycleError("The selected file is no longer available.") from exc
        if stat.S_ISLNK(identity.st_mode) or not stat.S_ISREG(identity.st_mode):
            raise DuplicateRecycleError("Only a current regular file can be removed.")
        if (
            identity.st_size != member.size_bytes
            or identity.st_mtime_ns != member.modified_time_ns
            or (
                expected_source is not None
                and (
                    expected_source.path != path
                    or expected_source.size_bytes != identity.st_size
                    or expected_source.modified_time_ns != identity.st_mtime_ns
                )
            )
        ):
            raise RemovalSourceChanged(
                "The selected file changed after inventory; rescan before removing it."
            )
        if (refusal := wavpack_path_change_refusal(path)) is not None:
            raise DuplicateRecycleError(refusal)

        destination = removal_destination(path, self._local_destination)
        if expected_destination is not None and expected_destination != destination:
            raise DuplicateRecycleError(
                "The removal destination changed. Preview the removal again."
            )
        receipt = RecoverableFileRemovalReceipt(
            path=path,
            size_bytes=identity.st_size,
            destination=destination,
            prior_status=member.status,
            prior_error_message=member.error_message,
        )
        if destination == "managed_recovery":
            if recovery_directory is None:
                raise DuplicateRecycleError(
                    "Managed recovery requires a configured backup directory for recoverable "
                    "removal; the source was not changed."
                )
            if journal is not None:
                with self._session_factory() as session:
                    journal.keep_evidence(
                        InventoryRepository(session).identification_evidence(path)
                    )
            recovery_path, recovery_sha256 = _move_to_managed_recovery(
                source=path,
                recovery_directory=recovery_directory,
                expected_size=member.size_bytes,
                expected_mtime_ns=member.modified_time_ns,
                approved_stat=identity,
                recovery_namespace="library-delete-recovery",
                expected_sha256=expected_source.sha256_hex if expected_source else None,
                bind_intent=_bind_intent(journal, receipt, recovery_directory, identity),
                operation_id=journal.operation_id if journal is not None else None,
            )
            receipt = replace(receipt, recovery_path=recovery_path, recovery_sha256=recovery_sha256)
        else:
            if expected_source is not None and capture_file_identity(path) != expected_source:
                raise RemovalSourceChanged(
                    "The file's bytes differ from the confirmed ones, so it was left where it is."
                )
            _recycle(path, identity, journal, expected=expected_source)

        with self._session_factory() as session:
            InventoryRepository(session).mark_source_unavailable(path=path, reason=reason)
            session.commit()
        return receipt


def _recycle(
    path: Path,
    identity: os.stat_result,
    journal: RemovalJournal | None,
    *,
    expected: PathIdentity | None = None,
) -> None:
    try:
        exact_files.recycle(
            path,
            send2trash,
            approved=identity,
            expected=expected,
            start=journal.start if journal is not None else None,
        )
    except exact_files.Changed as exc:
        raise DuplicateRecycleError(str(exc)) from exc
    except OSError as exc:
        raise DuplicateRecycleError(
            f'Windows could not move "{path}" safely. Check the folder and the Recycle Bin.'
        ) from exc


class DuplicateRecycleService:
    """Revalidate a current duplicate member before recoverable removal."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        local_destination: RemovalDestination = "managed_recovery",
    ) -> None:
        self._session_factory = session_factory
        self._local_destination = local_destination

    def recycle(
        self,
        *,
        fingerprint_digest: str,
        path: Path,
        recovery_directory: Path | None = None,
        expected_destination: RemovalDestination | None = None,
        journal: RemovalJournal | None = None,
        kept_path: Path | None = None,
    ) -> DuplicateRecycleReceipt:
        """Move one copy away. ``kept_path`` (0.9.10) names the copy that was shown as the one
        that stays: without that copy, unchanged and on its disk, nothing is moved."""

        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        if len(fingerprint_digest) != 64 or any(
            character not in "0123456789abcdef" for character in fingerprint_digest
        ):
            raise DuplicateRecycleError("Duplicate fingerprint evidence is invalid.")
        guard_rename_paths(self._session_factory, (path,), DuplicateRecycleError)
        with self._session_factory() as session:
            # 0.9.10: both the copy that goes and the ones that stay are files of your library.
            library = library_files(session)
            member = session.execute(
                select(
                    InventoryRecordModel.size_bytes,
                    InventoryRecordModel.modified_time_ns,
                    InventoryRecordModel.status,
                    InventoryRecordModel.error_message,
                )
                .join(
                    FingerprintModel,
                    InventoryRecordModel.current_fingerprint_id == FingerprintModel.id,
                )
                .where(
                    InventoryRecordModel.normalized_path == normalize_path(path),
                    InventoryRecordModel.fingerprint_state == "ready",
                    *library,
                    FingerprintModel.algorithm == "chromaprint",
                    FingerprintModel.algorithm_version == "2",
                    FingerprintModel.fingerprint_digest == fingerprint_digest,
                )
            ).one_or_none()
            member_count = session.scalar(
                select(func.count(InventoryRecordModel.id))
                .join(
                    FingerprintModel,
                    InventoryRecordModel.current_fingerprint_id == FingerprintModel.id,
                )
                .where(
                    InventoryRecordModel.fingerprint_state == "ready",
                    *library,
                    FingerprintModel.algorithm == "chromaprint",
                    FingerprintModel.algorithm_version == "2",
                    FingerprintModel.fingerprint_digest == fingerprint_digest,
                )
            )
            # 0.8.33: the group's other current copies (another name of this file is refused).
            others = tuple(
                session.execute(
                    select(
                        InventoryRecordModel.path,
                        InventoryRecordModel.normalized_path,
                        InventoryRecordModel.size_bytes,
                        InventoryRecordModel.modified_time_ns,
                    )
                    .join(
                        FingerprintModel,
                        InventoryRecordModel.current_fingerprint_id == FingerprintModel.id,
                    )
                    .where(
                        InventoryRecordModel.fingerprint_state == "ready",
                        *library,
                        InventoryRecordModel.normalized_path != normalize_path(path),
                        FingerprintModel.algorithm == "chromaprint",
                        FingerprintModel.algorithm_version == "2",
                        FingerprintModel.fingerprint_digest == fingerprint_digest,
                    )
                )
            )
        if member is None or not member_count or member_count < 2:
            raise DuplicateRecycleError(
                "The file is no longer a current member of a duplicate candidate group."
            )
        try:
            identity = path.lstat()
        except OSError as exc:
            raise DuplicateRecycleError("The selected file is no longer available.") from exc
        if stat.S_ISLNK(identity.st_mode) or not stat.S_ISREG(identity.st_mode):
            raise DuplicateRecycleError("Only a current regular file can be recycled.")
        if identity.st_size != member.size_bytes or identity.st_mtime_ns != member.modified_time_ns:
            raise DuplicateRecycleError(
                "The selected file changed after duplicate analysis; refresh before removing it."
            )
        if (refusal := wavpack_path_change_refusal(path)) is not None:
            raise DuplicateRecycleError(refusal)
        # 0.8.33: checked again just before the move, whatever a preview found.
        if any(same_physical_file(path, other.path) for other in others):
            raise DuplicateRecycleError(same_file_message(SAME_FILE_AS_ANOTHER))
        if kept_path is not None:
            _require_kept_copy(kept_path, others)
        destination = removal_destination(path, self._local_destination)
        if expected_destination is not None and expected_destination != destination:
            raise DuplicateRecycleError(
                "The removal destination changed. Preview the removal again."
            )
        receipt = DuplicateRecycleReceipt(
            path=path,
            size_bytes=identity.st_size,
            remaining_group_members=int(member_count) - 1,
            destination=destination,
            prior_status=member.status,
            prior_error_message=member.error_message,
        )
        if destination == "managed_recovery":
            if recovery_directory is None:
                raise DuplicateRecycleError(
                    "Managed recovery requires a configured backup directory for removal; "
                    "the source was not changed."
                )
            recovery_path, recovery_sha256 = _move_to_managed_recovery(
                source=path,
                recovery_directory=recovery_directory,
                expected_size=member.size_bytes,
                expected_mtime_ns=member.modified_time_ns,
                approved_stat=identity,
                bind_intent=_bind_intent(journal, receipt, recovery_directory, identity),
                operation_id=journal.operation_id if journal is not None else None,
            )
            receipt = replace(receipt, recovery_path=recovery_path, recovery_sha256=recovery_sha256)
            with self._session_factory.begin() as session:
                model = session.scalar(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path == normalize_path(path)
                    )
                )
                if model is None:
                    raise DuplicateRecycleError("The managed removal lost its inventory record.")
                model.status = "unavailable"
                model.error_message = "Moved to the recovery folder from duplicate evidence."
        else:
            _recycle(path, identity, journal)
            with self._session_factory() as session:
                InventoryRepository(session).mark_source_unavailable(
                    path=path,
                    reason="Moved to the Recycle Bin from reviewed duplicate evidence.",
                )
                session.commit()
        return receipt

    def restore(
        self,
        receipt: DuplicateRecycleReceipt,
        *,
        retain_recovery_copy: bool = False,
        operation_id: str | None = None,
        evidence: object = None,
    ) -> DuplicateRecycleReceipt:
        """Restore one managed recovery copy without overwriting any current file.

        ``evidence`` (0.9.10): the ``prior_evidence`` in the removal's journal.

        ``operation_id``: the journaled restore. The hidden copy that it prepares has this ID in
        its name, so that the next start finds it after a stop."""

        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._session_factory, (receipt.path,), DuplicateRecycleError)

        recovery_path = receipt.recovery_path
        expected_sha256 = receipt.recovery_sha256
        if (
            receipt.destination != "managed_recovery"
            or recovery_path is None
            or expected_sha256 is None
        ):
            raise DuplicateRecycleError(
                "Only BeatNeat managed-recovery removals can be undone here."
            )
        if path_present(receipt.path):
            raise DuplicateRecycleError(
                "Undo refused because the original file path is now occupied."
            )
        # 0.7.73: the removal's record is found before anything is restored: at its path, or
        # retired from it when another file was renamed onto the freed name and later moved
        # away (``InventoryRepository._retire_unavailable_occupant``). A path another current
        # record holds is refused, so a restored file never lacks its record.
        with self._session_factory() as session:
            current = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(receipt.path)
                )
            )
            retired = InventoryRepository(session).retired_record_for(receipt.path)
        if current is not None and current.status != "unavailable":
            raise DuplicateRecycleError(
                "Undo refused because another Library record holds the original path; rescan "
                "the folder first."
            )
        if current is None and retired is None:
            raise DuplicateRecycleError("The removed file has no retained inventory record.")
        from beatneat.platform_paths import managed_path

        recovery_path = managed_path(recovery_path)
        recovery_identity = _stable_identity(recovery_path)
        if recovery_identity[0] != receipt.size_bytes or recovery_identity[2] != expected_sha256:
            raise DuplicateRecycleError(
                "Undo refused because the recovery copy no longer matches its verified receipt."
            )
        staging = restore_staging(receipt.path, operation_id or uuid4().hex)
        stage_object = None
        expected = (receipt.size_bytes, expected_sha256)
        try:
            staged_digest = _copy_verified(recovery_path, staging, known=recovery_identity)
            stage_object = staging.lstat()
            if staged_digest != expected_sha256:
                raise DuplicateRecycleError(
                    "Undo refused because the recovery copy changed before publishing."
                )
            if path_present(receipt.path):
                raise DuplicateRecycleError(
                    "Undo refused because the original file path became occupied."
                )
            exact_files.move(staging, receipt.path, expected, approved=stage_object)
            restored = _stable_identity(receipt.path)
            if restored[0] != receipt.size_bytes or restored[2] != expected_sha256:
                raise DuplicateRecycleError("The restored file failed exact verification.")
        except Exception as exc:
            if stage_object is not None:
                with suppress(OSError):
                    exact_files.retire(staging, expected, approved=stage_object)
            if isinstance(exc, DuplicateRecycleError):
                raise
            raise DuplicateRecycleError(
                "The managed recovery could not be restored; its verified copy was retained."
            ) from exc
        project_restored_removal(
            self._session_factory,
            receipt.path,
            receipt.prior_status,
            receipt.prior_error_message,
            identity=(restored[0], restored[1]),
            evidence=evidence,
        )
        # The song and its Library record are back. A copy that has to stay is only an extra one
        # at first. Nothing removes it later but the person.
        notice = release_recovery_copy(
            receipt.path, expected, recovery_path, retain=retain_recovery_copy
        )
        with suppress(OSError):
            recovery_path.parent.rmdir()
        return replace(receipt, notice=notice)


def restore_staging(target: Path, token: str) -> Path:
    """The hidden name beside ``target`` under which a restore prepares its copy."""
    # 0.7.60: bounded (``domain/path_limits``): the original name plus 41 characters.
    return target.parent / bounded_operation_name(
        stem=target.name, token=token, marker="restore", parent=target.parent
    )


def project_restored_removal(
    factory: SessionFactory,
    source: Path,
    status: str | None,
    error_message: str | None,
    *,
    identity: tuple[int, int] | None = None,
    evidence: object = None,
) -> None:
    """The restored file's inventory record: its prior status and, given the verified
    ``identity`` (size, modification time), that identity. The same bytes are back, so
    keep any outside change already observed before removal.
    ``evidence`` (0.9.10): its fingerprint, identification and check from before the removal."""

    with factory.begin() as session:
        lookup = select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(source)
        )
        model = session.scalar(lookup)
        if model is None:
            # 0.7.73: the record was retired from this path; it takes it back.
            InventoryRepository(session).restore_retired_record(path=source)
            model = session.scalar(lookup)
        if model is None:
            raise DuplicateRecycleError("The restored file has no retained inventory record.")
        if identity is not None:
            model.size_bytes, model.modified_time_ns = identity
        model.status = status or "ok"
        model.error_message = error_message
        if isinstance(evidence, Mapping):
            InventoryRepository(session).give_back_evidence(model, evidence)


def is_network_path(path: Path) -> bool:
    """Recognize UNC paths, mapped Windows drives and known remote Linux mounts."""

    drive = PureWindowsPath(str(path)).drive
    if drive.startswith("\\\\"):
        return True
    if sys.platform == "linux":
        return linux_mount_locality(path.absolute()) == "remote"
    if os.name != "nt" or len(drive) != 2 or drive[1] != ":":
        return False
    win_dll = vars(ctypes)["WinDLL"]
    get_drive_type = win_dll("kernel32", use_last_error=True).GetDriveTypeW
    get_drive_type.argtypes = (ctypes.c_wchar_p,)
    get_drive_type.restype = ctypes.c_uint
    return int(get_drive_type(f"{drive}\\")) == 4


def removal_destination(
    path: Path, local_destination: RemovalDestination = "managed_recovery"
) -> RemovalDestination:
    """Apply the local preference while keeping network removals in managed recovery."""

    if local_destination == "managed_recovery" or is_network_path(path):
        return "managed_recovery"
    return "windows_recycle_bin"


def recover_managed_removals(session_factory: SessionFactory) -> int:
    """Recover missing receipts only when the bound backup and absent source prove the move."""

    store = DuplicateRecoveryEventStore(session_factory)
    pending = store.interrupted_managed_removals()
    for event in pending:
        details = event.payload.get("details")
        source_text = event.payload.get("source_path")
        if not isinstance(details, dict) or not isinstance(source_text, str):
            continue
        if "playlist_edits" in details:
            # The exact playlist checkpoint owns this audio and sidecar outcome.
            continue
        if not availability.drives_answer(event.payload):
            # 0.8.67: without the recovery drive nothing is proven. Undo needs this entry.
            continue
        source = Path(source_text)
        try:
            if path_present(source):
                raise DuplicateRecycleError("The original path is occupied.")
            root = Path(details["recovery_root"])
            namespace = (
                "library-delete-recovery"
                if event.transaction_kind == "library_delete"
                else "duplicate-recovery"
            )
            backup = root / namespace / event.operation_id / source.name
            expected = PathIdentity(
                source,
                details["size_bytes"],
                details["modified_time_ns"],
                details["recovery_sha256"],
            )
            if not root.is_absolute() or details.get("recovery_path") != str(backup):
                raise DuplicateRecycleError("The recorded recovery path does not match the intent.")
            from beatneat.platform_paths import managed_path

            proof = _stable_identity(managed_path(backup))
            if (proof[0], proof[2]) != (expected.size_bytes, expected.sha256_hex):
                raise DuplicateRecycleError("The recovery copy no longer matches the intent.")
            with session_factory.begin() as session:
                record = session.scalar(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path == normalize_path(source)
                    )
                )
                if record is None or (record.size_bytes, record.modified_time_ns) != (
                    expected.size_bytes,
                    expected.modified_time_ns,
                ):
                    raise DuplicateRecycleError("The original inventory record changed.")
                if record.status != "unavailable":
                    reason = "Interrupted removal verified from its recovery copy."
                    if event.transaction_kind == "library_delete":
                        InventoryRepository(session).mark_source_unavailable(
                            path=source, reason=reason
                        )
                    else:
                        record.status = "unavailable"
                        record.error_message = reason
        except (DuplicateRecycleError, KeyError, OSError, TypeError, ValueError) as error:
            if availability.unavailable(error) or not availability.drives_answer(
                event.payload, again=True
            ):
                continue
            store.append(
                operation_id=event.operation_id,
                transaction_kind=event.transaction_kind,
                event_type="FAILED",
                source_path=source,
                message=(
                    "An interrupted removal could not be verified. "
                    "Any remaining files and recovery copies were kept."
                ),
                details={**details, "recovery_attention": True},
            )
        else:
            store.append(
                operation_id=event.operation_id,
                transaction_kind=event.transaction_kind,
                event_type="COMPLETED",
                source_path=source,
                message="Interrupted removal verified. Undo is available from recovery.",
                details=dict(details),
            )
    return len(pending)


def _move_to_managed_recovery(
    *,
    source: Path,
    recovery_directory: Path,
    expected_size: int,
    expected_mtime_ns: int,
    approved_stat: os.stat_result | None = None,
    recovery_namespace: str = "duplicate-recovery",
    bind_intent: Callable[[Path, str], None] | None = None,
    operation_id: str | None = None,
    expected_sha256: str | None = None,
) -> tuple[Path, str]:
    """Copy ``source`` into managed recovery (verified), then retire it from its name.

    0.8.63: ``expected_sha256`` (the confirmed bytes) binds the move to them. Size and
    modification time alone can match a replacement, so the recovery copy's SHA-256 must equal
    it before ``bind_intent`` runs or the source is touched, and the retired file is then proven
    against that same identity. Other bytes leave the source where it is; the copy made of them
    is removed."""

    operation_id = operation_id or uuid4().hex
    try:
        _assert_no_reparse_components(source)
        source_stat = approved_stat if approved_stat is not None else source.lstat()
        recovery_path, digest = _copy_to_managed_recovery(
            source=source,
            recovery_path=recovery_directory / recovery_namespace / operation_id / source.name,
            source_stat=source_stat,
            expected_size=expected_size,
            expected_mtime_ns=expected_mtime_ns,
            expected_sha256=expected_sha256,
        )
        expected = PathIdentity(source.absolute(), expected_size, expected_mtime_ns, digest)
        if bind_intent is not None:
            bind_intent(recovery_path, digest)
        with exact_files.hold(recovery_path, expected) as backup:
            _remove_beside_copy(
                source, expected, source_stat, operation_id=operation_id, backup=backup
            )
        if path_present(source):
            raise DuplicateRecycleError(
                "Removal from the source path was not confirmed; the recovery copy was retained."
            )
        return recovery_path, digest
    except (FilenameRenameError, MetadataMutationError, exact_files.Changed) as exc:
        raise DuplicateRecycleError(str(exc)) from exc


def _remove_beside_copy(
    source: Path,
    expected: PathIdentity,
    source_stat: os.stat_result,
    *,
    operation_id: str,
    backup: exact_files.Held,
) -> None:
    try:
        _remove_verified_source(
            source, expected, source_stat, operation_id=operation_id, keep=backup
        )
    except FilenameRenameError as exc:
        if not isinstance(exc.__cause__, exact_files.Changed):
            raise
        backup.check()  # if the copy is what changed, this says so instead
        raise ReplacedMeanwhileError(
            f'{exc} The version from before is at "{backup.path}".'
        ) from exc


def _copy_to_managed_recovery(
    *,
    source: Path,
    recovery_path: Path,
    source_stat: os.stat_result,
    expected_size: int,
    expected_mtime_ns: int,
    expected_sha256: str | None,
) -> tuple[Path, str]:
    """The verified copy of ``source`` in a folder of its own; ``source`` stays where it is."""

    if (source_stat.st_size, source_stat.st_mtime_ns) != (expected_size, expected_mtime_ns):
        raise DuplicateRecycleError("The source changed since the preview.")
    _assert_no_reparse_components(recovery_path)
    recovery_path.parent.mkdir(parents=True, exist_ok=False)
    digest = _copy_verified(source, recovery_path)
    if expected_sha256 is not None and digest != expected_sha256:
        # A copy of bytes still at the source, made in a folder created here: not needed.
        with suppress(OSError):
            copied = (expected_size, digest)
            exact_files.retire_after_restore(source, copied, recovery_path, copied)
            recovery_path.parent.rmdir()
        raise RemovalSourceChanged(
            "The file's bytes differ from the confirmed ones, so it was left where it is."
        )
    return recovery_path, digest


def _bind_intent(
    journal: RemovalJournal | None,
    receipt: DuplicateRecycleReceipt | RecoverableFileRemovalReceipt,
    recovery_root: Path,
    approved_stat: os.stat_result,
) -> Callable[[Path, str], None] | None:
    if journal is None:
        return None

    def bind(path: Path, digest: str) -> None:
        ready = replace(receipt, recovery_path=path, recovery_sha256=digest)
        journal.start(
            intent={
                **removal_receipt_document(ready),
                "managed_removal_intent": True,
                "recovery_root": str(recovery_root),
                "modified_time_ns": approved_stat.st_mtime_ns,
            }
        )

    return bind


def _copy_verified(
    source: Path, destination: Path, *, known: tuple[int, int, str] | None = None
) -> str:
    """``known``: what the caller has just read at ``source`` (size, time and SHA-256)."""
    before = known or _stable_identity(source)
    try:
        _assert_no_reparse_components(destination)
        _copy_from_stable_handle(source, destination)
        after = source.lstat()
    except MetadataMutationError as exc:
        raise DuplicateRecycleError(str(exc)) from exc
    copied = _stable_identity(destination)
    # The copy has the bytes that were read first. Whoever removes the source afterwards
    # compares its bytes again, so a second full read of it here would prove nothing more.
    if (after.st_size, after.st_mtime_ns) != before[:2] or (copied[0], copied[2]) != (
        before[0],
        before[2],
    ):
        raise DuplicateRecycleError("The recovery copy failed exact byte verification.")
    return before[2]


def _stable_identity(path: Path) -> tuple[int, int, str]:
    try:
        proof = capture_file_identity(path)
    except MetadataMutationError as exc:
        raise DuplicateRecycleError(str(exc)) from exc
    return proof.size_bytes, proof.modified_time_ns, proof.sha256_hex

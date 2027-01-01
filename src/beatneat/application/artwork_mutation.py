"""Crash-audited, backup-first atomic cover-art mutation transactions."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat as stat_module
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack, suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from beatneat import platform_paths
from beatneat.application import exact_files, phase_timing
from beatneat.application.filesystem_safety import discard_created_file
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.truncated_frame_repair import (
    TruncatedFrameRepairError,
    trim_truncated_final_frame_in_staged_copy,
)
from beatneat.application.write_space import drive_full, space_status
from beatneat.audio.id3_writer import EmbeddedArtwork, replace_artwork_in_staged_copy
from beatneat.audio.media import is_supported_media_path, media_format_for_path
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
    EventType,
    TransactionKind,
    artwork_undo_staging_path,
)
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.media_reads import read_slot
from beatneat.providers.artwork_policy import (
    REVIEWER_FILE_PROVIDER,
    provider_artwork_url_permitted,
)

_COPY_CHUNK_BYTES = 1024 * 1024


class ArtworkMutationError(RuntimeError):
    """A writable artwork transaction could not complete or roll back safely.

    ``recovery_required`` (0.9.9): the file may have changed and could not be put back."""

    def __init__(self, *args: object, recovery_required: bool = False) -> None:
        super().__init__(*args)
        self.recovery_required = recovery_required


class ChangedArtworkSource(ArtworkMutationError):
    """The current song no longer has the bytes the cover transaction wrote."""


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """Exact regular-file identity used at every mutation boundary."""

    size_bytes: int
    modified_time_ns: int
    sha256: str
    device_id: int
    file_id: int

    @property
    def data(self) -> exact_files.Content:
        return self.size_bytes, self.sha256

    @classmethod
    def from_descriptor(
        cls, descriptor: int, *, opened: os.stat_result | None = None
    ) -> FileIdentity:
        info = opened if opened is not None else os.fstat(descriptor)
        size, digest = exact_files.descriptor_content(descriptor, opened=info)
        return cls(size, info.st_mtime_ns, digest, info.st_dev, info.st_ino)

    @classmethod
    def from_held(cls, held: exact_files.Held) -> FileIdentity:
        info = held.info
        return cls(held.data[0], info.st_mtime_ns, held.data[1], info.st_dev, info.st_ino)


@dataclass(frozen=True, slots=True)
class ArtworkProvenance:
    """Immutable provider/candidate/request identity for one embedded image."""

    provider_key: str
    provider_name: str
    candidate_id: str
    context_id: str
    expected_url: str
    final_url: str
    payload_sha256: str
    provider_url: str | None = None
    # Both absent on historical snapshots. Keep their canonical serialization unchanged.
    release_id: str | None = None
    selection_reason: str | None = None

    def document(self) -> dict[str, object]:
        values = asdict(self)
        if self.selection_reason is None:
            del values["selection_reason"], values["release_id"]
        return values

    def __post_init__(self) -> None:
        if (self.selection_reason is not None or self.release_id is not None) and (
            self.selection_reason
            not in ("manual", "ranked", "missing", "better_quality", "higher_confidence")
            or not isinstance(self.release_id, str)
            or not self.release_id.strip()
            or len(self.release_id) > 1024
            or not self.release_id.isprintable()
        ):
            from beatneat.ui.messages_pages import COVER_CHOOSE

            raise ValueError(COVER_CHOOSE())
        if not all(
            value.strip()
            for value in (
                self.provider_key,
                self.provider_name,
                self.candidate_id,
                self.context_id,
            )
        ):
            raise ValueError("Artwork provenance identity fields cannot be empty.")
        for value in (self.expected_url, self.final_url):
            parsed = urlsplit(value)
            is_network = parsed.scheme.casefold() == "https" and bool(parsed.hostname)
            is_internal = (
                (
                    self.provider_key in {"local", "plex"}
                    and parsed.scheme
                    in {
                        "file",
                        "mp3art",
                        "plexart",
                    }
                )
                or (
                    # 0.7.52: a reviewer-chosen local image file, recorded by its own file: URL.
                    self.provider_key == REVIEWER_FILE_PROVIDER and parsed.scheme == "file"
                )
                or (
                    # 0.7.86: a generated text cover, recorded by its own specification.
                    self.provider_key == "generated" and parsed.scheme == "mp3gen"
                )
            )
            if not is_network and not is_internal:
                raise ValueError(
                    "Artwork provenance URLs must be absolute HTTPS or a trusted local reference."
                )
        if not all(
            provider_artwork_url_permitted(self.provider_key, value)
            for value in (self.expected_url, self.final_url)
        ):
            raise ValueError("Artwork provenance violated the provider URL policy.")
        if (
            len(self.payload_sha256) != 64
            or self.payload_sha256 != self.payload_sha256.casefold()
            or any(character not in "0123456789abcdef" for character in self.payload_sha256)
        ):
            raise ValueError("Artwork provenance digest must be canonical SHA-256 hex.")


@dataclass(frozen=True, slots=True)
class ArtworkMutationAuthorization:
    """Explicit user authorization bound to one durable artwork choice and candidate."""

    decision_id: str
    review_candidate_id: str
    apply_authorized: bool

    def __post_init__(self) -> None:
        try:
            parsed = UUID(self.decision_id)
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError(
                "Artwork authorization requires a canonical artwork approval UUID."
            ) from exc
        if str(parsed) != self.decision_id:
            raise ValueError("Artwork authorization requires a canonical artwork approval UUID.")
        if (
            not self.apply_authorized
            or not isinstance(self.review_candidate_id, str)
            or not self.review_candidate_id.strip()
            or len(self.review_candidate_id) > 200
            or "\x00" in self.review_candidate_id
        ):
            raise ValueError("Artwork authorization must approve one bounded Review candidate.")


@dataclass(frozen=True, slots=True)
class ArtworkMutationReceipt:
    """Durable evidence needed to audit or undo one committed transaction."""

    operation_id: str
    source_path: Path
    backup_path: Path
    before: FileIdentity
    after: FileIdentity
    provenance: ArtworkProvenance
    authorization: ArtworkMutationAuthorization
    committed_at: datetime
    # What the drive showed at the name right before the last check of the written bytes. Only the
    # process that wrote the file knows it (``backup_policy.release_after_write``).
    written: os.stat_result | None = field(
        default=None, compare=False, repr=False, metadata={"serialize": False}
    )


def receipt_from_committed_event(
    event: ArtworkTransactionEvent, *, verify_current_files: bool = True
) -> ArtworkMutationReceipt:
    """Reconstruct a restart-safe Undo receipt after validating durable evidence."""

    if event.transaction_kind != "artwork_apply" or event.event_type not in {
        "COMMITTED",
        "RECOVERED_COMMITTED",
    }:
        raise ArtworkMutationError("Artwork history does not describe a committed Apply.")
    payload = event.payload
    source_value = payload.get("source_path")
    backup_value = payload.get("backup_path")
    if not isinstance(source_value, str) or not isinstance(backup_value, str):
        raise ArtworkMutationError("Artwork history is missing durable source or backup paths.")
    source = Path(source_value)
    backup = Path(backup_value)
    before = _identity_from_event(payload.get("before"))
    after = _identity_from_event(payload.get("after"))
    provenance = _provenance_from_event(payload.get("artwork_provenance"))
    authorization = _authorization_from_event(payload)
    if verify_current_files:
        _assert_no_reparse_components(source)
        physical_backup = platform_paths.managed_path(backup)
        _assert_no_reparse_components(physical_backup)
        if not _same_version(_identity(source), after):
            raise ArtworkMutationError(
                "Committed artwork source no longer matches durable history."
            )
        if not _same_content(_identity(physical_backup), before):
            raise ArtworkMutationError(
                "Committed artwork backup no longer matches durable history."
            )
    return ArtworkMutationReceipt(
        operation_id=event.operation_id,
        source_path=source,
        backup_path=backup,
        before=before,
        after=after,
        provenance=provenance,
        authorization=authorization,
        committed_at=event.occurred_at,
    )


def undoable_artwork_receipt(
    store: ArtworkTransactionEventStore, event: ArtworkTransactionEvent
) -> ArtworkMutationReceipt:
    """Validate a restart candidate without writing a backup on a read-only visit."""
    from beatneat.application.review_tag_history import recorded

    receipt = receipt_from_committed_event(event, verify_current_files=False)
    if not receipt.backup_path.exists() and recorded(store.session_factory, [receipt.operation_id]):
        ArtworkMutationExecutor.require_undo_source(receipt)
        return receipt
    return receipt_from_committed_event(event)


class ArtworkMutationExecutor:
    """Promote a verified staged artwork copy only after a verified backup exists."""

    def __init__(
        self,
        *,
        event_store: ArtworkTransactionEventStore,
        record_lock: Lock | None = None,
    ) -> None:
        self._event_store = event_store
        self._record_lock = record_lock

    def _record(
        self,
        *,
        operation_id: str,
        transaction_kind: TransactionKind,
        event_type: EventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
    ) -> None:
        occurred_at = datetime.now(UTC)

        def append() -> None:
            self._event_store.append(
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload=payload,
                occurred_at=occurred_at,
            )

        if self._record_lock is None:
            append()
            return
        # File backup/staging/promotion may overlap across independent cohort members, but
        # SQLite event commits remain deliberately single-writer and ordered at this boundary.
        with self._record_lock:
            append()

    @phase_timing.timed("transaction", label="file transaction", counter="transactions")
    def apply(
        self,
        *,
        source: Path,
        artwork: EmbeddedArtwork,
        backup_directory: Path,
        provenance: ArtworkProvenance | None = None,
        authorization: ArtworkMutationAuthorization | None = None,
        cover_marker: Mapping[str, object] | None = None,
        reviewed_cover_evidence: Mapping[str, object] | None = None,
        selection_id: str | None = None,
        operation_id: str | None = None,
        expected_source: SourceIdentity | None = None,
        trim_final_frame: bool = False,
        keep_artist_list_version: bool = False,
    ) -> ArtworkMutationReceipt:
        """Write ``artwork`` into ``source`` through a backed-up, staged, verified transaction.

        ``cover_marker`` (0.7.86): the journal mark of a representative cover, or of a reviewed
        cover under the preferred minimum size (``domain/representative_cover.cover_marker``);
        every event of the transaction carries it, so a later run can find the cover and look
        for an original. ``None`` (an original cover) leaves the events as before.

        ``reviewed_cover_evidence`` (0.7.92): how a reviewed cover whose bytes are not its pin
        answered it (a re-encoded pin, ``perceptual_reencoded``; a Cover Art Archive rendition
        fallback, ``caa_rendition_fallback``, with the pinned URL, its failure and the URL
        used); every event carries it. ``None`` leaves the events as before.
        """

        if provenance is None or authorization is None:
            raise ArtworkMutationError(
                "Artwork Apply requires a journaled artwork-only authorization."
            )
        if provenance.context_id != authorization.review_candidate_id:
            raise ArtworkMutationError(
                "Artwork provenance does not match the authorized identification candidate."
            )
        if provenance is not None and hashlib.sha256(artwork.data).hexdigest() != (
            provenance.payload_sha256
        ):
            raise ArtworkMutationError("Artwork bytes did not match the provenance digest.")
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._event_store.session_factory, (source,), ArtworkMutationError)
        _assert_no_reparse_components(source)
        if not source.is_absolute():
            raise ArtworkMutationError("Artwork Apply requires an absolute approved source path.")
        if not source.is_file() or not is_supported_media_path(source):
            raise ArtworkMutationError(
                "Artwork can only be embedded into an existing supported audio file."
            )
        target_format = media_format_for_path(source)
        if target_format is not None and not target_format.artwork_mime_types:
            # 0.8.62: WebM has no attachments, so a WebM file never holds a cover.
            reason = (
                "WebM has no attachments"
                if target_format.key == "webm"
                else "the format has no place for one"
            )
            raise ArtworkMutationError(
                f"{target_format.label} files cannot hold a cover: {reason}. Nothing was written."
            )
        _assert_no_reparse_components(backup_directory)
        backup_root = backup_directory.resolve(strict=False)
        if backup_root == source.parent:
            raise ArtworkMutationError(
                "The backup directory must be separate from the source directory."
            )
        before = _identity(source)
        if expected_source is not None and (
            expected_source.path != source
            or (
                expected_source.size_bytes,
                expected_source.modified_time_ns,
                expected_source.sha256_hex,
            )
            != (before.size_bytes, before.modified_time_ns, before.sha256)
        ):
            raise ChangedArtworkSource("The track changed since the confirmed artwork preview.")
        operation_id = operation_id or uuid4().hex
        if len(operation_id) != 32 or any(char not in "0123456789abcdef" for char in operation_id):
            raise ArtworkMutationError("The artwork operation ID is invalid.")
        operation_directory = backup_root / operation_id
        backup_path = operation_directory / source.name
        # 0.7.60: bounded (``domain/path_limits``); the journal records the exact name.
        staged_path = source.parent / bounded_operation_name(
            stem=source.name, token=operation_id, marker="stage", parent=source.parent
        )
        promoted = False
        intent_recorded = False
        terminal_recorded = False
        after: FileIdentity | None = None
        stage_object: os.stat_result | None = None
        event_payload = _event_payload(
            source=source,
            backup=backup_path,
            staged=staged_path,
            before=before,
            after=None,
            provenance=provenance,
            authorization=authorization,
            cover_marker=cover_marker,
            reviewed_cover_evidence=reviewed_cover_evidence,
            selection_id=selection_id,
        )
        try:
            self._event_store.require_apply_authority(event_payload)
        except ValueError as exc:
            raise ArtworkMutationError(
                "Artwork Apply requires a matching durable artwork-only authorization."
            ) from exc
        self._record(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type="INTENT_RECORDED",
            payload=event_payload,
        )
        intent_recorded = self._event_store is not None
        source_descriptor = -1
        saving = True
        try:
            source_descriptor = _open_stable_source_handle(source)
            if not _same_version(_identity_from_open_handle(source, source_descriptor), before):
                raise ArtworkMutationError(
                    "The source changed before stable artwork staging began."
                )
            operation_directory.mkdir(parents=True, exist_ok=False)
            landed = _copy_from_open_handle(source, source_descriptor, backup_path)
            if (landed or _identity(backup_path).data) != before.data:
                raise ArtworkMutationError("The backup did not match the source byte-for-byte.")
            saving = False
            _copy_from_open_handle(source, source_descriptor, staged_path)
            stage_object = staged_path.lstat()
            if trim_final_frame:
                _assert_no_reparse_components(staged_path)
                try:
                    trim_truncated_final_frame_in_staged_copy(
                        staged_path, backup_path, before_sha256=before.sha256
                    )
                except TruncatedFrameRepairError as exc:
                    raise ArtworkMutationError(str(exc)) from exc
            replace_artwork_in_staged_copy(
                staged_path,
                artwork,
                expected_media_suffix=source.suffix,
                keep_artist_list_version=keep_artist_list_version,
            )
            _fsync_file(staged_path)
            with ExitStack() as checks:
                prepared = checks.enter_context(exact_files.hold(staged_path))
                stage_object = prepared.info
                after = FileIdentity.from_held(prepared)
                event_payload = _event_payload(
                    source=source,
                    backup=backup_path,
                    staged=staged_path,
                    before=before,
                    after=after,
                    provenance=provenance,
                    authorization=authorization,
                    cover_marker=cover_marker,
                    reviewed_cover_evidence=reviewed_cover_evidence,
                    selection_id=selection_id,
                )
                if trim_final_frame:
                    event_payload["truncated_frame_trimmed"] = True
                self._record(
                    operation_id=operation_id,
                    transaction_kind="artwork_apply",
                    event_type="PREPARED",
                    payload=event_payload,
                )
                current = checks.enter_context(exact_files.hold(source))
                if not _same_version(FileIdentity.from_held(current), before):
                    raise ArtworkMutationError(
                        "The source changed after staging; promotion was refused."
                    )
                self._record(
                    operation_id=operation_id,
                    transaction_kind="artwork_apply",
                    event_type="PROMOTION_INTENT",
                    payload=event_payload,
                )
                os.close(source_descriptor)
                source_descriptor = -1
                _replace_current_path_with_retry(
                    staged=staged_path,
                    source=source,
                    expected_source=before,
                    expected_staged=after,
                    held_current=current,
                    held_stage=prepared,
                )
            promoted = True
            # 0.7.38: a scanner that opened the new file without write sharing makes the flush
            # (which reopens it for writing) fail for a moment; both steps retry briefly.
            _retry_access_denied(lambda: _fsync_file(source))
            written = source.lstat()
            # 0.7.39: the promoted file is verified by its bytes (size and SHA-256), as a file
            # Apply's destination is. On the NAS the renamed file can carry another file ID and
            # time than the staged copy recorded: such files held exactly the staged bytes
            # and still closed RECOVERY_REQUIRED.
            if not _same_content(_retry_access_denied(lambda: _identity(source)), after):
                raise ArtworkMutationError(
                    "The promoted source failed exact post-write verification."
                )
            committed_at = datetime.now(UTC)
            self._record(
                operation_id=operation_id,
                transaction_kind="artwork_apply",
                event_type="FILESYSTEM_COMMITTED",
                payload=event_payload,
            )
            terminal_recorded = True
            return ArtworkMutationReceipt(
                operation_id=operation_id,
                source_path=source,
                backup_path=backup_path,
                before=before,
                after=after,
                provenance=provenance,
                authorization=authorization,
                committed_at=committed_at,
                written=written,
            )
        except Exception as exc:
            if (
                promoted
                and intent_recorded
                and not terminal_recorded
                and after is not None
                and _is_filesystem_access_failure(exc)
            ):
                # 0.7.38: when the flush or read-back of the promoted file still fails, a file that
                # holds exactly the staged bytes, with the exact original in the backup, is
                # committed rather than rolled back: replacing it again fails for the same reason
                # (example: a cover Apply that stayed ROLLBACK_INTENT this way).
                rolled_forward = self._roll_forward_promoted(
                    operation_id=operation_id,
                    source=source,
                    backup=backup_path,
                    staged=staged_path,
                    before=before,
                    after=after,
                    payload=event_payload,
                    provenance=provenance,
                    authorization=authorization,
                )
                if rolled_forward is not None:
                    return rolled_forward
            if promoted:
                try:
                    promoted_bytes_are_known = after is not None and _same_content(
                        _identity(source), after
                    )
                except ArtworkMutationError:
                    promoted_bytes_are_known = False
                if not promoted_bytes_are_known:
                    if intent_recorded and not terminal_recorded:
                        self._record(
                            operation_id=operation_id,
                            transaction_kind="artwork_apply",
                            event_type="RECOVERY_REQUIRED",
                            payload=_event_payload(
                                source=source,
                                backup=backup_path,
                                staged=staged_path,
                                before=before,
                                after=after,
                                provenance=provenance,
                                authorization=authorization,
                                cover_marker=cover_marker,
                                reviewed_cover_evidence=reviewed_cover_evidence,
                                selection_id=selection_id,
                            ),
                        )
                    raise ArtworkMutationError(
                        "Artwork rollback refused unknown current bytes; preserve the backup and "
                        "durable event history for recovery.",
                        recovery_required=True,
                    ) from exc
                try:
                    self._record(
                        operation_id=operation_id,
                        transaction_kind="artwork_apply",
                        event_type="ROLLBACK_INTENT",
                        payload=_event_payload(
                            source=source,
                            backup=backup_path,
                            staged=staged_path,
                            before=before,
                            after=after,
                            provenance=provenance,
                            authorization=authorization,
                            cover_marker=cover_marker,
                            reviewed_cover_evidence=reviewed_cover_evidence,
                            selection_id=selection_id,
                        ),
                    )
                    _restore_backup(
                        source=source, backup=backup_path, expected=before, current=after
                    )
                    if intent_recorded and not terminal_recorded:
                        self._record(
                            operation_id=operation_id,
                            transaction_kind="artwork_apply",
                            event_type="ROLLED_BACK",
                            payload=_event_payload(
                                source=source,
                                backup=backup_path,
                                staged=staged_path,
                                before=before,
                                after=after,
                                provenance=provenance,
                                authorization=authorization,
                                cover_marker=cover_marker,
                                reviewed_cover_evidence=reviewed_cover_evidence,
                                selection_id=selection_id,
                            ),
                        )
                        terminal_recorded = True
                except Exception as rollback_exc:
                    self._record(
                        operation_id=operation_id,
                        transaction_kind="artwork_apply",
                        event_type="RECOVERY_REQUIRED",
                        payload=event_payload,
                    )
                    raise ArtworkMutationError(
                        f'Check "{source}" and its backup at "{backup_path}". '
                        "The original cover could not be put back.",
                        recovery_required=True,
                    ) from rollback_exc
            elif intent_recorded and not terminal_recorded:
                self._record(
                    operation_id=operation_id,
                    transaction_kind="artwork_apply",
                    event_type="CLEANUP_INTENT",
                    payload=_event_payload(
                        source=source,
                        backup=backup_path,
                        staged=staged_path,
                        before=before,
                        after=after,
                        provenance=provenance,
                        authorization=authorization,
                        cover_marker=cover_marker,
                        reviewed_cover_evidence=reviewed_cover_evidence,
                        selection_id=selection_id,
                    ),
                )
                _discard_stage(staged_path, stage_object, after)
                self._record(
                    operation_id=operation_id,
                    transaction_kind="artwork_apply",
                    event_type="ABORTED",
                    payload=_event_payload(
                        source=source,
                        backup=backup_path,
                        staged=staged_path,
                        before=before,
                        after=after,
                        provenance=provenance,
                        authorization=authorization,
                        cover_marker=cover_marker,
                        reviewed_cover_evidence=reviewed_cover_evidence,
                        selection_id=selection_id,
                    ),
                )
            if not promoted and after is None and drive_full(exc):
                folder = backup_root if saving else staged_path.parent
                raise ArtworkMutationError(
                    space_status(folder, before.size_bytes, backup=saving)
                ) from None
            if isinstance(exc, ArtworkMutationError):
                raise
            raise ArtworkMutationError("The artwork transaction failed before commit.") from exc
        finally:
            if source_descriptor >= 0:
                os.close(source_descriptor)

    def _roll_forward_promoted(
        self,
        *,
        operation_id: str,
        source: Path,
        backup: Path,
        staged: Path,
        before: FileIdentity,
        after: FileIdentity,
        payload: dict[str, object],
        provenance: ArtworkProvenance,
        authorization: ArtworkMutationAuthorization,
    ) -> ArtworkMutationReceipt | None:
        """Commit a promoted cover whose file already holds exactly the staged bytes (0.7.38).

        Returns ``None`` (the caller compensates as before) unless the file holds exactly the
        staged bytes, the backup exactly the original and no staged copy is left. A failure to
        record the commit is raised: startup recovery classifies the ``PROMOTION_INTENT`` head
        from the same bytes, and rolling the verified write back would replace it once more.
        """

        try:
            written = source.lstat()
            current = _retry_access_denied(lambda: _identity(source))
            if (
                staged.exists()
                or not _same_content(current, after)
                or not _same_content(_identity(backup), before)
            ):
                return None
        except (ArtworkMutationError, OSError):
            return None
        committed_at = datetime.now(UTC)
        try:
            self._record(
                operation_id=operation_id,
                transaction_kind="artwork_apply",
                event_type="FILESYSTEM_COMMITTED",
                payload=payload,
            )
        except Exception as exc:
            raise ArtworkMutationError(
                "The cover is written exactly, but BeatNeat could not record the committed "
                "artwork transaction. Restart BeatNeat to finish transaction recovery."
            ) from exc
        return ArtworkMutationReceipt(
            operation_id=operation_id,
            source_path=source,
            backup_path=backup,
            before=before,
            after=after,
            provenance=provenance,
            authorization=authorization,
            committed_at=committed_at,
            written=written,
        )

    def undo(self, parent_operation_id: str) -> str:
        """Restore a commit through a separate durable rollback-capable transaction."""

        parent = self._event_store.committed_apply(parent_operation_id)
        if parent is None:
            raise ArtworkMutationError("Artwork Undo requires a durable committed Apply parent.")
        receipt = receipt_from_committed_event(parent, verify_current_files=False)
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(
            self._event_store.session_factory, (receipt.source_path,), ArtworkMutationError
        )

        from beatneat.application.review_tag_history import recovered_cover

        try:
            with recovered_cover(self._event_store.session_factory, receipt):
                return self._undo_cover(receipt, parent)
        except ChangedArtworkSource:
            from beatneat.application.external_edits import external_edit
            from beatneat.db.settings_repository import UserSettingsRepository

            factory = self._event_store.session_factory
            with factory() as session:
                settings = UserSettingsRepository(session).load()
            after = receipt.after
            external_edit(
                settings,
                factory,
                receipt.source_path,
                after.size_bytes,
                after.modified_time_ns,
                after.sha256,
            )
            raise
        except ValueError as exc:
            raise ArtworkMutationError(str(exc)) from exc

    def _undo_cover(self, receipt: ArtworkMutationReceipt, parent: ArtworkTransactionEvent) -> str:
        from beatneat.application.companion_creation import CompanionCreationService
        from beatneat.application.companion_files import CompanionFileError

        parent_operation_id = receipt.operation_id
        operation_id = uuid4().hex
        companions = CompanionCreationService(self._event_store.session_factory)
        try:
            prepared = companions.prepare_parent_undo(parent_operation_id, operation_id)
        except CompanionFileError as exc:
            raise ArtworkMutationError(str(exc)) from exc
        try:
            result = self._undo(
                receipt,
                operation_id=operation_id,
                restores_trim=parent.payload.get("truncated_frame_trimmed") is True,
            )
        except Exception:
            companions.finish_parent_undo(prepared)
            raise
        companions.finish_parent_undo(prepared)
        return result

    @staticmethod
    def require_undo_source(receipt: ArtworkMutationReceipt) -> None:
        """Check the source before a group starts and again at the individual Undo."""
        _assert_no_reparse_components(receipt.source_path)
        # Cross-layer Undo and SMB timestamp normalization can replace the
        # file object while retaining the exact committed bytes. Refuse
        # any byte drift, but do not make mtime/inode normalization block
        # restoration of a hash-bound backup.
        if not _same_content(_identity(receipt.source_path), receipt.after):
            raise ChangedArtworkSource(
                "Undo refused because the current source no longer matches the commit."
            )

    @staticmethod
    def require_undo_backup(receipt: ArtworkMutationReceipt) -> None:
        backup = platform_paths.managed_path(receipt.backup_path)
        _assert_no_reparse_components(backup)
        if not _same_content(_identity(backup), receipt.before):
            raise ArtworkMutationError("Undo refused because the verified backup has changed.")

    def _undo(
        self, receipt: ArtworkMutationReceipt, *, operation_id: str, restores_trim: bool = False
    ) -> str:
        # Keep the Apply-derived names in every checkpoint, even after a restart
        # with a different physical location for the same managed folder.
        backup = platform_paths.managed_path(receipt.backup_path)
        recorded_backup = (
            receipt.backup_path.parent / f"undo-{operation_id}" / receipt.source_path.name
        )
        committed_backup = platform_paths.managed_path(recorded_backup)
        undo_directory = committed_backup.parent
        staged_path = artwork_undo_staging_path(receipt.source_path, operation_id)
        promoted = False
        intent_recorded = False
        terminal_recorded = False
        stage_object: os.stat_result | None = None
        staged_identity: FileIdentity | None = None
        event_payload = _event_payload(
            source=receipt.source_path,
            backup=recorded_backup,
            staged=staged_path,
            before=receipt.after,
            after=None,
            provenance=receipt.provenance,
            authorization=receipt.authorization,
        )
        self._record(
            operation_id=operation_id,
            parent_operation_id=receipt.operation_id,
            transaction_kind="artwork_undo",
            event_type="INTENT_RECORDED",
            payload=event_payload,
        )
        intent_recorded = True
        try:
            self.require_undo_source(receipt)
            self.require_undo_backup(receipt)
            undo_directory.mkdir(parents=False, exist_ok=False)
            landed = _copy_from_stable_handle(receipt.source_path, committed_backup)
            if (landed or _identity(committed_backup).data) != receipt.after.data:
                raise ArtworkMutationError("Undo could not back up the committed source.")
            _copy_from_stable_handle(backup, staged_path)
            with ExitStack() as checks:
                prepared = checks.enter_context(exact_files.hold(staged_path))
                stage_object = prepared.info
                staged_identity = FileIdentity.from_held(prepared)
                if not _same_content(staged_identity, receipt.before):
                    raise ArtworkMutationError("Undo staging did not match the verified original.")
                event_payload = _event_payload(
                    source=receipt.source_path,
                    backup=recorded_backup,
                    staged=staged_path,
                    before=receipt.after,
                    after=staged_identity,
                    provenance=receipt.provenance,
                    authorization=receipt.authorization,
                )
                if restores_trim:
                    event_payload["truncated_frame_trimmed"] = True

                self._record(
                    operation_id=operation_id,
                    parent_operation_id=receipt.operation_id,
                    transaction_kind="artwork_undo",
                    event_type="PREPARED",
                    payload=event_payload,
                )
                current = checks.enter_context(exact_files.hold(receipt.source_path))
                if current.data != receipt.after.data:
                    raise ArtworkMutationError(
                        "Undo refused because the source changed after staging."
                    )

                self._record(
                    operation_id=operation_id,
                    parent_operation_id=receipt.operation_id,
                    transaction_kind="artwork_undo",
                    event_type="PROMOTION_INTENT",
                    payload=event_payload,
                )
                _replace_current_path_with_retry(
                    staged=staged_path,
                    source=receipt.source_path,
                    expected_source=FileIdentity.from_held(current),
                    expected_staged=staged_identity,
                    held_current=current,
                    held_stage=prepared,
                )
            promoted = True
            _fsync_file(receipt.source_path)
            if not _same_content(_identity(receipt.source_path), staged_identity):
                raise ArtworkMutationError("Undo promotion failed exact verification.")

            self._record(
                operation_id=operation_id,
                parent_operation_id=receipt.operation_id,
                transaction_kind="artwork_undo",
                event_type="FILESYSTEM_COMMITTED",
                payload=event_payload,
            )
            terminal_recorded = True
            return operation_id
        except Exception as exc:
            if promoted:
                try:
                    self._record(
                        operation_id=operation_id,
                        parent_operation_id=receipt.operation_id,
                        transaction_kind="artwork_undo",
                        event_type="ROLLBACK_INTENT",
                        payload=_event_payload(
                            source=receipt.source_path,
                            backup=recorded_backup,
                            staged=staged_path,
                            before=receipt.after,
                            after=staged_identity,
                            provenance=receipt.provenance,
                            authorization=receipt.authorization,
                        ),
                    )
                    _restore_backup(
                        source=receipt.source_path,
                        backup=committed_backup,
                        expected=receipt.after,
                        current=staged_identity,
                    )
                    if intent_recorded and not terminal_recorded:
                        self._record(
                            operation_id=operation_id,
                            parent_operation_id=receipt.operation_id,
                            transaction_kind="artwork_undo",
                            event_type="ROLLED_BACK",
                            payload=_event_payload(
                                source=receipt.source_path,
                                backup=recorded_backup,
                                staged=staged_path,
                                before=receipt.after,
                                after=staged_identity,
                                provenance=receipt.provenance,
                                authorization=receipt.authorization,
                            ),
                        )
                except Exception as rollback_exc:
                    self._record(
                        operation_id=operation_id,
                        parent_operation_id=receipt.operation_id,
                        transaction_kind="artwork_undo",
                        event_type="RECOVERY_REQUIRED",
                        payload=event_payload,
                    )
                    raise ArtworkMutationError(
                        f'Undo could not put "{receipt.source_path}" back. Check the song and '
                        f'the copy at "{committed_backup}".',
                        recovery_required=True,
                    ) from rollback_exc
            elif intent_recorded and not terminal_recorded:
                self._record(
                    operation_id=operation_id,
                    parent_operation_id=receipt.operation_id,
                    transaction_kind="artwork_undo",
                    event_type="CLEANUP_INTENT",
                    payload=_event_payload(
                        source=receipt.source_path,
                        backup=recorded_backup,
                        staged=staged_path,
                        before=receipt.after,
                        after=staged_identity,
                        provenance=receipt.provenance,
                        authorization=receipt.authorization,
                    ),
                )
                _discard_stage(staged_path, stage_object, staged_identity)
                self._record(
                    operation_id=operation_id,
                    parent_operation_id=receipt.operation_id,
                    transaction_kind="artwork_undo",
                    event_type="ABORTED",
                    payload=_event_payload(
                        source=receipt.source_path,
                        backup=recorded_backup,
                        staged=staged_path,
                        before=receipt.after,
                        after=staged_identity,
                        provenance=receipt.provenance,
                        authorization=receipt.authorization,
                    ),
                )
            if isinstance(exc, ArtworkMutationError):
                raise
            raise ArtworkMutationError("The artwork undo transaction failed.") from exc


# 0.7.38: the promoted file's flush and read-back are retried after a brief access denial (a
# scanner such as Plex opens the new file at once, without write sharing).
_POST_PROMOTION_ACCESS_RETRY_DELAYS = (0.05, 0.10, 0.20, 0.40, 0.80)


def _retry_access_denied[T](operation: Callable[[], T]) -> T:
    """Run one step on a just-promoted file, retrying a bounded number of access denials."""

    for delay in _POST_PROMOTION_ACCESS_RETRY_DELAYS:
        try:
            return operation()
        except ArtworkMutationError as exc:
            if not isinstance(exc.__cause__, PermissionError):
                raise
            time.sleep(delay)
    return operation()


def _is_filesystem_access_failure(exc: BaseException) -> bool:
    """An operating-system failure, raised directly or wrapped by this module (0.7.38)."""

    return isinstance(exc, OSError) or (
        isinstance(exc, ArtworkMutationError) and isinstance(exc.__cause__, OSError)
    )


def _discard_stage(
    path: Path, created: os.stat_result | None, expected: FileIdentity | None
) -> None:
    if created is None:
        return
    with suppress(OSError):
        if expected is None:
            discard_created_file(path, created)
        elif path.exists():
            exact_files.retire(path, expected.data, approved=created)


def _restore_backup(
    *, source: Path, backup: Path, expected: FileIdentity, current: FileIdentity | None
) -> None:
    if current is None:
        raise ArtworkMutationError(f'Check "{source}". The previous write could not be verified.')
    # 0.7.60: a bounded, operation-unique name (``tempfile`` added 19 characters to the source's
    # name). The copy is created exclusively, so no other file can be written through it.
    temporary = source.parent / bounded_operation_name(
        stem=source.name, token=uuid4().hex, marker="rollback", parent=source.parent
    )
    created = None
    try:
        _copy_from_stable_handle(backup, temporary)
        created = temporary.lstat()
        exact_files.replace(
            temporary,
            source,
            current=current.data,
            incoming=expected.data,
        )
        _fsync_file(source)
        if not _same_content(_identity(source), expected):
            raise ArtworkMutationError("The restored source did not match its original identity.")
    finally:
        _discard_stage(temporary, created, expected)


def _provenance_from_event(value: object) -> ArtworkProvenance:
    if not isinstance(value, dict):
        raise ArtworkMutationError("Artwork history is missing exact provenance.")
    try:
        return ArtworkProvenance(**value)
    except (TypeError, ValueError) as exc:
        raise ArtworkMutationError("Artwork history contains invalid provenance.") from exc


def _authorization_from_event(payload: dict[str, object]) -> ArtworkMutationAuthorization:
    try:
        return ArtworkMutationAuthorization(
            decision_id=payload["review_decision_id"],  # type: ignore[arg-type]
            review_candidate_id=payload["review_candidate_id"],  # type: ignore[arg-type]
            apply_authorized=payload["apply_authorized"],  # type: ignore[arg-type]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ArtworkMutationError("Artwork history contains invalid Review authority.") from exc


def _identity_from_event(value: object) -> FileIdentity:
    if not isinstance(value, dict):
        raise ArtworkMutationError("Artwork history is missing a file identity.")
    integer_keys = ("size_bytes", "modified_time_ns", "device_id", "file_id")
    if any(type(value.get(key)) is not int for key in integer_keys):
        raise ArtworkMutationError("Artwork history contains an invalid file identity.")
    digest = value.get("sha256")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise ArtworkMutationError("Artwork history contains an invalid file digest.")
    return FileIdentity(
        size_bytes=value["size_bytes"],
        modified_time_ns=value["modified_time_ns"],
        sha256=digest,
        device_id=value["device_id"],
        file_id=value["file_id"],
    )


def _identity(path: Path) -> FileIdentity:
    _assert_no_reparse_components(path)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = exact_files.Opened(os.open(path, flags))
    except OSError as exc:
        raise ArtworkMutationError("A transaction file identity could not be verified.") from exc
    try:
        return _read_bound_identity(
            path,
            descriptor,
            unbound="A transaction path is not bound to a regular file handle.",
            changed="A transaction file changed while its identity was read.",
        )
    except OSError as exc:
        raise ArtworkMutationError("A transaction file identity could not be verified.") from exc
    finally:
        os.close(descriptor)


def _regular_version(first: os.stat_result, current: os.stat_result) -> bool:
    return (
        stat_module.S_ISREG(first.st_mode)
        and stat_module.S_ISREG(current.st_mode)
        and exact_files.version(first) == exact_files.version(current)
    )


def _bound(
    source: Path, descriptor: exact_files.Opened, data: exact_files.Content | None = None
) -> bool:
    return _regular_version(os.fstat(descriptor), source.lstat()) and exact_files.bound(
        source, descriptor, data=data
    )


def _read_bound_identity(
    source: Path, descriptor: exact_files.Opened, *, unbound: str, changed: str
) -> FileIdentity:
    opened = os.fstat(descriptor)
    if not _regular_version(opened, source.lstat()):
        raise ArtworkMutationError(unbound)
    identity = FileIdentity.from_descriptor(descriptor, opened=opened)
    if not _bound(source, descriptor, identity.data):
        raise ArtworkMutationError(changed)
    return identity


def _open_stable_source_handle(source: Path) -> exact_files.Opened:
    """Open and bind one regular source descriptor for an entire staging chain."""

    _assert_no_reparse_components(source)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = exact_files.Opened(os.open(source, flags))
        try:
            if not _bound(source, descriptor):
                raise ArtworkMutationError(
                    "Artwork source is not bound to a stable regular handle."
                )
            return descriptor
        except Exception:
            os.close(descriptor)
            raise
    except OSError as exc:
        raise ArtworkMutationError("Artwork source could not be opened safely.") from exc


def _identity_from_open_handle(source: Path, descriptor: exact_files.Opened) -> FileIdentity:
    """Hash one open handle and prove the named file still has that version."""

    try:
        return _read_bound_identity(
            source,
            descriptor,
            unbound="Artwork source handle is no longer bound to its path.",
            changed="Artwork source changed while its handle was verified.",
        )
    except OSError as exc:
        raise ArtworkMutationError("Artwork source handle could not be verified.") from exc


@read_slot()
def _copy_from_open_handle(
    source: Path, descriptor: exact_files.Opened, destination: Path
) -> exact_files.Content | None:
    """Copy from the already-bound Apply handle into one exclusive destination.

    Returns what was read back from the copy, if the drive has no lasting file ids. The caller
    then needs no read of its own. With ids nothing is read back here.
    """

    _assert_no_reparse_components(destination.parent)
    created = None
    changed = "Artwork source changed during stable-handle copy."
    try:
        step = exact_files.clock_step()
        before = os.fstat(descriptor)
        if not _bound(source, descriptor):
            raise ArtworkMutationError("Artwork copy handle is no longer bound to its path.")
        os.lseek(descriptor, 0, os.SEEK_SET)
        passed = None
        with (
            os.fdopen(descriptor, "rb", closefd=False) as input_stream,
            destination.open("xb") as output_stream,
        ):
            created = os.fstat(output_stream.fileno())
            if exact_files.same_id(created, os.fstat(output_stream.fileno())):
                shutil.copyfileobj(input_stream, output_stream, length=_COPY_CHUNK_BYTES)
            else:
                # No lasting id will prove this copy. Its bytes have to, so hash them in passing.
                passed = hashlib.sha256()
                for chunk in iter(lambda: input_stream.read(_COPY_CHUNK_BYTES), b""):
                    passed.update(chunk)
                    output_stream.write(chunk)
            output_stream.flush()
            os.fsync(output_stream.fileno())
            written = os.fstat(output_stream.fileno())
        copied = destination.lstat()
        if not stat_module.S_ISREG(copied.st_mode) or copied.st_size != before.st_size:
            raise ArtworkMutationError(changed)
        if not exact_files.looks_same(written, copied) and not exact_files.matches_name(
            destination, created, exact_files.descriptor_content(descriptor), named=copied
        ):
            raise ArtworkMutationError(changed)
        os.utime(destination, ns=(before.st_atime_ns, before.st_mtime_ns))
        _fsync_file(destination)
        after = os.fstat(descriptor)
        named = source.lstat()
        if not _regular_version(before, after) or not _regular_version(after, named):
            _discard_stage(destination, created, None)
            raise ArtworkMutationError(changed)
        data = None if passed is None else (before.st_size, passed.hexdigest())
        if exact_files.same_id(descriptor.info, named):
            if exact_files.same_id(created, destination.lstat()):
                return None
        elif not (
            before.st_ctime_ns < step
            and exact_files.stamp(before) == exact_files.stamp(after)
            and exact_files.still_named(source, descriptor)
        ):
            # Without an id and an unchanged old time, only the present bytes of the source can
            # tell whether it changed.
            data = exact_files.descriptor_content(descriptor, opened=after)
            if not exact_files.matches_name(source, descriptor.info, data):
                raise ArtworkMutationError(changed)
        # A second open of the source alone would miss a same-length save
        # after the copy. Compare what actually landed at the destination.
        landed = exact_files.named_content(destination)
        if landed != (data or exact_files.descriptor_content(descriptor, opened=after)):
            raise ArtworkMutationError(changed)
        return landed
    except OSError as exc:
        _discard_stage(destination, created, None)
        raise ArtworkMutationError("Artwork source could not be copied safely.") from exc


def _copy_from_stable_handle(source: Path, destination: Path) -> exact_files.Content | None:
    """``_copy_from_open_handle`` for a file that is not open yet."""

    _assert_no_reparse_components(source)
    _assert_no_reparse_components(destination.parent)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = exact_files.Opened(os.open(source, flags))
    except OSError as exc:
        raise ArtworkMutationError("A transaction copy source could not be opened safely.") from exc
    try:
        return _copy_from_open_handle(source, descriptor, destination)
    finally:
        os.close(descriptor)


def _same_content(left: FileIdentity, right: FileIdentity) -> bool:
    return left.size_bytes == right.size_bytes and left.sha256 == right.sha256


def _same_version(left: FileIdentity, right: FileIdentity) -> bool:
    # Compare fresh bytes and the approved time. A share may have reassigned the
    # numbers in the journal, which are still part of the durable evidence.
    return _same_content(left, right) and left.modified_time_ns == right.modified_time_ns


def _replace_current_path_with_retry(
    *,
    staged: Path,
    source: Path,
    expected_source: FileIdentity,
    expected_staged: FileIdentity,
    held_current: exact_files.Held | None = None,
    held_stage: exact_files.Held | None = None,
) -> None:
    for delay in (0.05, 0.10, 0.20, 0.40, None):
        try:
            exact_files.replace(
                staged,
                source,
                current=expected_source.data,
                incoming=expected_staged.data,
                current_mtime=expected_source.modified_time_ns,
                held_current=held_current,
                held_stage=held_stage,
            )
            return
        except exact_files.Changed as exc:
            raise ArtworkMutationError(str(exc)) from exc
        except PermissionError:
            if delay is None:
                raise
        finally:
            if held_current is not None:
                held_current.close()
            if held_stage is not None:
                held_stage.close()
        held_current = held_stage = None
        time.sleep(delay)


def _assert_no_reparse_components(path: Path) -> None:
    """Reject symbolic links and Windows reparse points before resolving a write path."""

    absolute = Path(os.path.abspath(path))
    for candidate in reversed((absolute, *absolute.parents)):
        if not candidate.exists() and not candidate.is_symlink():
            continue
        try:
            path_stat = candidate.lstat()
        except OSError as exc:
            raise ArtworkMutationError(
                "A transaction path component could not be verified."
            ) from exc
        file_attributes = getattr(path_stat, "st_file_attributes", 0)
        reparse_flag = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if stat_module.S_ISLNK(path_stat.st_mode) or file_attributes & reparse_flag:
            raise ArtworkMutationError(
                "Artwork mutation refuses symbolic-link or reparse-point path components."
            )


def _event_payload(
    *,
    source: Path,
    backup: Path,
    staged: Path,
    before: FileIdentity,
    after: FileIdentity | None,
    provenance: ArtworkProvenance | None = None,
    authorization: ArtworkMutationAuthorization | None = None,
    cover_marker: Mapping[str, object] | None = None,
    reviewed_cover_evidence: Mapping[str, object] | None = None,
    selection_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 2,
        "source_path": str(source),
        "backup_path": str(backup),
        "staged_path": str(staged),
        "before": asdict(before),
        "after": None if after is None else asdict(after),
        "artwork_provenance": None if provenance is None else provenance.document(),
        "review_decision_id": None if authorization is None else authorization.decision_id,
        "review_candidate_id": None if authorization is None else authorization.review_candidate_id,
        "apply_authorized": None if authorization is None else authorization.apply_authorized,
    }
    if selection_id is not None:
        payload["selection_id"] = selection_id
    if cover_marker is not None:
        # 0.7.86: only a marked cover's events carry the key; other journals are unchanged.
        payload["cover_marker"] = dict(cover_marker)
    if reviewed_cover_evidence is not None:
        # 0.7.92: only a re-encoded pin's or a rendition fallback's events carry the key.
        payload["reviewed_cover_evidence"] = dict(reviewed_cover_evidence)
    return payload


def _fsync_file(path: Path) -> None:
    try:
        # Windows requires a writable descriptor for ``fsync`` even when the file is already closed.
        with path.open("r+b") as stream:
            os.fsync(stream.fileno())
    except OSError as exc:
        raise ArtworkMutationError("A transaction file could not be flushed durably.") from exc

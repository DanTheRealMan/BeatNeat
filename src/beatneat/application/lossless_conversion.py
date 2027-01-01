"""Verified, recoverable conversion of WAV and SHN files to FLAC (0.7.42).

WAV and SHN files stay as they are unless the option to convert them losslessly to FLAC is on
(on by default). A second option replaces the files, the originals going to the recovery
folder (on by default).

One conversion is one journaled transaction (``db/lossless_conversion_repository.py``):

1. ``STARTED`` (durable intent) once the source is still exactly the previewed file and the FLAC
   name is free. ffmpeg decodes the source once, encodes a hidden, untagged FLAC beside the
   target and streams the decoded PCM, whose MD5 is the reference. When the WAV carries INFO
   tags, the FLAC tag writer of 0.7.41 (``audio.flac_media.stage_flac_metadata_copy``, which
   verifies the audio frames unchanged) stages the tagged copy that is then verified.
2. ``VERIFIED`` only when the staging FLAC decodes to exactly the same PCM (MD5 and length), its
   STREAMINFO block carries the source's sample rate, channels, bit depth and sample count and an
   MD5 equal to the reference, the expected Vorbis comments are present and the source did not
   change meanwhile. Any mismatch removes the staging copy; the source is never touched.
3. ``PROMOTED``: the staging copy is renamed to ``<stem>.flac`` without replacing anything (a name
   that appears meanwhile is a reported collision) and re-verified by SHA-256 at its final path.
   The new FLAC is then handed to the single registration hook (a Library scan of that file).
4. With *Replace converted originals*: ``ORIGINAL_RECOVERY_INTENT``, then the original moves to
   verified managed recovery (``<backup folder>/lossless-conversion-recovery/<id>/<name>``: a
   byte-verified copy first, then the source is removed) and ``ORIGINAL_RECOVERED``. It is never
   deleted. Without the option, or when the move is refused, the original stays where it is.
5. ``COMPLETED``. Undo restores the original from recovery (verified, never over an existing file)
   and moves the FLAC to recovery: ``UNDO_STARTED`` ... ``UNDONE``.

A crash between checkpoints is finished at the next start (:meth:`recover_interrupted`): a staging
copy is removed, a promotion that happened is recorded, a recovery move that completed is found by
its name, size and time, and an interrupted Undo becomes ``UNDO_FAILED`` so it can be retried.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, cast
from uuid import uuid4

from mutagen import MutagenError

from beatneat import platform_paths
from beatneat.application import exact_files, navidrome_moves
from beatneat.application import recovery_availability as availability
from beatneat.application.apply_companions import _clear_own_copy
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    _copy_verified,
    _move_to_managed_recovery,
    _stable_identity,
)
from beatneat.application.filename_rename import _remove_verified_source
from beatneat.application.filesystem_safety import (
    remove_verified_file_by_handle,
    visibility_at,
)
from beatneat.application.interrupted_stage import set_aside_interrupted_stage
from beatneat.application.kept_playlists import settle_or_keep
from beatneat.application.metadata_mutation import (
    capture_file_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import _playlists_from_document
from beatneat.application.playlist_file_transactions import (
    PlaylistSwaps,
    PlaylistUpdateBatch,
    clear_undo_copies,
    discard_prepared_playlist_swaps,
    discard_settled_copies,
    leave_changed_playlists,
    prepare_playlist_swaps,
    prepare_undo_again,
    require_own_lines_stage,
    require_prepared_playlist_swap,
)
from beatneat.application.playlist_file_updates import (
    PlaylistReview,
    playlist_exception_preview_fields,
    playlist_recovery_sizes,
    require_playlist_exception_choice,
    require_playlist_recovery_root,
    require_playlist_roots,
    review_library_playlist_review,
)
from beatneat.application.playlist_turns import PlaylistTurnTimeout, playlist_turn
from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    playlists_left_sentences,
    playlists_result,
)
from beatneat.application.restored_file import kept_copy_notice, release_recovery_copy
from beatneat.application.song_turns import SongInUse, song_turn
from beatneat.application.system_errors import converted_file_missed, original_missing
from beatneat.audio.flac_media import flac_audio_payload_digest, stage_flac_metadata_copy
from beatneat.audio.format_conversion_tags import (
    ConversionTags,
    read_conversion_tags,
    verify_flac_tags,
    write_conversion_tags,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.lossless_codec import (
    AudioStreamFacts,
    LosslessCodec,
    LosslessCodecCancelled,
    LosslessCodecError,
    LosslessDecodeError,
    PcmDigest,
    read_flac_streaminfo,
    read_flac_vorbis_comments,
    read_wav_info_tags,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import (
    forget_undo_copies,
    note_undo_copies,
    noted_undo_copies,
)
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.lossless_conversion_repository import (
    LosslessConversionEvent,
    LosslessConversionEventStore,
    fold_operation,
)
from beatneat.db.newer_song_changes import newer_song_change
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.lossless_conversion import (
    CONVERSION_DISABLED_REASON,
    FFMPEG_UNAVAILABLE_REASON,
    clean_tag_value,
    conversion_source_format,
    encode_path,
    flac_sample_bits,
    flac_target_path,
    is_lossless_conversion_source,
    is_sidecar_name,
    lossless_sample_bits,
    staging_path,
    unsupported_codec_reason,
    vorbis_comments_from_info,
)
from beatneat.domain.path_limits import bounded_operation_name

RECOVERY_NAMESPACE = "lossless-conversion-recovery"
MAXIMUM_PATHS = 256
MAXIMUM_CANDIDATES = 10_000
MAXIMUM_CANDIDATE_ROOTS = 16
# A rough planning figure per source byte for a share on a gigabit LAN: one decode and
# encode (67 MB/s WAV, 37 MB/s SHN measured), the FLAC written, decoded and hashed twice,
# and a replaced original copied, verified and removed. Progress events replace it with
# the measured rate.
_ESTIMATED_BYTES_PER_SECOND = 15 * 1024 * 1024
_REPLACE_ATTEMPTS = 6
_MAXIMUM_INFO_TAGS = 32
_MAXIMUM_INFO_VALUE_CHARS = 512
_PLAYLIST_ERRORS = (OSError, RuntimeError, ValueError)

type RegistrationStatus = Literal["registered", "not_inventoried", "failed"]


class LosslessConversionError(RuntimeError):
    """A conversion request was refused; nothing was changed."""


@dataclass(frozen=True, slots=True)
class ConversionSettings:
    """The settings one preview binds (and an execution must still match)."""

    enabled: bool
    replace_originals: bool
    compression_level: int
    recovery_directory: Path | None
    playlist_files_follow_changes: bool = True


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    """What the registration hook did with a new FLAC."""

    status: RegistrationStatus
    message: str
    inventory_record_id: int | None = None


@dataclass(frozen=True, slots=True)
class ConversionProgress:
    """One progress report: after each finished file, and when a file starts."""

    completed: int
    total: int
    path: str
    stage: Literal["started", "finished"]
    outcome: str | None
    bytes_completed: int
    bytes_total: int
    elapsed_seconds: float
    eta_seconds: float | None


@dataclass(frozen=True, slots=True)
class LosslessRecoverySummary:
    examined: int = 0
    completed: int = 0
    failed: int = 0
    undo_failed: int = 0
    undone: int = 0
    recovery_required: int = 0


ConvertedFileRegistrar = Callable[[Path], RegistrationResult]
ConvertedFileRetirer = Callable[[Path, str], None]


class LosslessConversionService:
    """Preview, execute, undo and recover lossless WAV/SHN to FLAC conversions."""

    def __init__(
        self,
        *,
        store: LosslessConversionEventStore,
        codec: LosslessCodec,
        settings: ConversionSettings,
        register: ConvertedFileRegistrar,
        retire: ConvertedFileRetirer,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._codec = codec
        self._settings = settings
        self._register = register
        self._retire = retire
        self._clock = clock

    # ------------------------------------------------------------------ discovery

    def candidates(
        self,
        roots: Sequence[Path],
        *,
        limit: int = 1_000,
        recursive: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """List WAV and SHN files under folders (read-only; hidden names are skipped)."""

        if not 1 <= len(roots) <= MAXIMUM_CANDIDATE_ROOTS:
            raise ValueError(f"Choose between 1 and {MAXIMUM_CANDIDATE_ROOTS} folders.")
        if not 1 <= limit <= MAXIMUM_CANDIDATES:
            raise ValueError(f"The candidate limit must be between 1 and {MAXIMUM_CANDIDATES:,}.")
        started = self._clock()
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        directories = 0
        truncated = False
        cancelled = False
        for root in roots:
            stack = [root.expanduser().absolute()]
            while stack and not truncated:
                if is_cancelled is not None and is_cancelled():
                    cancelled = True
                    break
                directory = stack.pop()
                directories += 1
                try:
                    with os.scandir(directory) as iterator:
                        entries = sorted(iterator, key=lambda entry: entry.name.casefold())
                except OSError:
                    continue
                subdirectories: list[Path] = []
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not entry.name.startswith("."):
                                subdirectories.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        if not is_lossless_conversion_source(entry.name):
                            continue
                        key = os.path.normcase(entry.path)
                        if key in seen:
                            continue
                        seen.add(key)
                        identity = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if len(items) >= limit:
                        truncated = True
                        break
                    source = Path(entry.path)
                    target = flac_target_path(source)
                    items.append(
                        {
                            "path": str(source),
                            "format": conversion_source_format(source),
                            "size_bytes": identity.st_size,
                            "modified_time_ns": identity.st_mtime_ns,
                            "target_path": str(target),
                            "target_exists": _exists(target),
                        }
                    )
                stack.extend(reversed(subdirectories))
            if truncated or cancelled:
                break
        return {
            "items": items,
            "count": len(items),
            "wav_count": sum(item["format"] == "wav" for item in items),
            "shn_count": sum(item["format"] == "shn" for item in items),
            "total_bytes": sum(int(item["size_bytes"]) for item in items),
            "truncated": truncated,
            "cancelled": cancelled,
            "directories_scanned": directories,
            "roots": [str(root.expanduser().absolute()) for root in roots],
            "elapsed_seconds": round(self._clock() - started, 3),
            "media_changed": False,
        }

    # ------------------------------------------------------------------ preview

    def preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Bind the exact sources, targets and settings of a conversion; no file changes."""

        sources = _distinct_sources(paths)
        settings = self._settings
        availability = self._codec.availability()
        if settings.enabled and settings.replace_originals and settings.recovery_directory is None:
            raise ValueError(
                "Replacing converted originals moves them to the recovery folder: choose a "
                "backup folder in Settings > Backups and recovery > Backups and Undo, or turn "
                "off 'Replace converted originals'. No file changed."
            )
        items: list[dict[str, Any]] = []
        claimed_targets: dict[str, str] = {}
        for source in sources:
            item = self._preview_item(source, availability_ok=availability.available)
            if item["status"] == "ready":
                key = os.path.normcase(str(item["target_path"]))
                other = claimed_targets.get(key)
                if other is not None:
                    item.update(
                        status="collision",
                        reason=(
                            f'Another selected file ("{Path(other).name}") converts to the same '
                            "FLAC name; convert one of them first."
                        ),
                    )
                else:
                    claimed_targets[key] = str(source)
            items.append(item)
        ready = [item for item in items if item["status"] == "ready"]
        ready_bytes = sum(int(item["size_bytes"]) for item in ready)
        moving = {Path(item["path"]): Path(item["target_path"]) for item in ready}
        playlists = (
            review_library_playlist_review(self._store.session_factory, moving)
            if settings.enabled
            and settings.replace_originals
            and settings.playlist_files_follow_changes
            else PlaylistReview()
        )
        edits = playlists.edits
        require_playlist_recovery_root(edits, settings.recovery_directory)
        batch = PlaylistUpdateBatch(edits, moving)
        for item in ready:
            path = Path(item["path"])
            if batch.affects(path):
                size, mtime, digest = _stable_identity(path)
                if (size, mtime) != (item["size_bytes"], item["modified_time_ns"]):
                    raise ValueError("A conversion source changed during playlist preview.")
                item["playlist_source_sha256"] = digest
        playlist_sizes = playlist_recovery_sizes(edits, moving)
        playlist_documents = [edit.document() for edit in edits]
        authority = {
            "items": [
                {
                    "path": item["path"],
                    "status": item["status"],
                    "size_bytes": item.get("size_bytes"),
                    "modified_time_ns": item.get("modified_time_ns"),
                    "target_path": item.get("target_path"),
                    "tag_plan_sha256": item.get("tag_plan_sha256"),
                    **(
                        {"playlist_source_sha256": item["playlist_source_sha256"]}
                        if "playlist_source_sha256" in item
                        else {}
                    ),
                }
                for item in items
            ],
            "settings": {
                "enabled": settings.enabled,
                "replace_originals": settings.replace_originals,
                "compression_level": settings.compression_level,
                "recovery_directory": (
                    None
                    if settings.recovery_directory is None
                    else str(settings.recovery_directory)
                ),
                "ffmpeg": availability.ffmpeg,
            },
        }
        if edits:
            authority["playlist_edits"] = playlist_documents
        confirmation_id = _digest(authority)
        counts: dict[str, int] = {}
        for item in items:
            counts[str(item["status"])] = counts.get(str(item["status"]), 0) + 1
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "items": items,
            "count": len(items),
            "ready_count": len(ready),
            "status_counts": counts,
            "total_bytes": sum(int(item.get("size_bytes") or 0) for item in items),
            "ready_bytes": ready_bytes,
            "playlist_edits": playlist_documents,
            **playlist_exception_preview_fields(
                confirmation_id, playlists.problems, playlists.notes
            ),
            "playlist_recovery_files": len(playlist_sizes),
            "playlist_recovery_bytes": sum(playlist_sizes),
            "estimated_seconds": round(ready_bytes / _ESTIMATED_BYTES_PER_SECOND, 1),
            "conversion_enabled": settings.enabled,
            "replace_originals": settings.replace_originals,
            "compression_level": settings.compression_level,
            "recovery_root": (
                None
                if settings.recovery_directory is None
                else str(settings.recovery_directory / RECOVERY_NAMESPACE)
            ),
            "ffmpeg": {
                "available": availability.available,
                "ffmpeg": availability.ffmpeg,
                "ffprobe": availability.ffprobe,
                "reason": availability.reason,
            },
            "media_changed": False,
        }

    def _preview_item(self, source: Path, *, availability_ok: bool) -> dict[str, Any]:
        item: dict[str, Any] = {"path": str(source)}
        if not is_lossless_conversion_source(source):
            item.update(
                status="not_a_source",
                reason="Only WAV and SHN files are converted to FLAC.",
            )
            return item
        target = flac_target_path(source)
        item.update(format=conversion_source_format(source), target_path=str(target))
        try:
            identity = source.lstat()
        except OSError as exc:
            item.update(status="unreadable", reason=f"The file cannot be read: {exc.strerror}.")
            return item
        if not stat.S_ISREG(identity.st_mode):
            item.update(status="unreadable", reason="Only a regular file (not a link) converts.")
            return item
        item.update(size_bytes=identity.st_size, modified_time_ns=identity.st_mtime_ns)
        item["sidecars"] = lossless_sidecars(source)
        if not self._settings.enabled:
            item.update(status="conversion_disabled", reason=CONVERSION_DISABLED_REASON)
            return item
        if not availability_ok:
            item.update(status="ffmpeg_unavailable", reason=FFMPEG_UNAVAILABLE_REASON)
            return item
        if _exists(target):
            item.update(
                status="collision",
                reason=(
                    f'"{target.name}" already exists; nothing is converted over it (no numbered '
                    "name is invented). Compare the two files and decide."
                ),
                filename_collision=_collision_report(source, target),
            )
            return item
        if identity.st_size == 0:
            item.update(
                status="damaged",
                reason="The file is empty (0 bytes): there is no audio to convert.",
            )
            return item
        try:
            facts = self._codec.probe(source)
        except LosslessDecodeError as exc:
            item.update(status="damaged", reason=f"The audio cannot be read: {exc}")
            return item
        except LosslessCodecError as exc:
            item.update(status="unreadable", reason=str(exc))
            return item
        item.update(_facts_document(facts))
        bits = lossless_sample_bits(facts.codec_name, sample_format=facts.sample_format)
        if bits is None:
            item.update(
                status="unsupported",
                reason=unsupported_codec_reason(
                    facts.codec_name, sample_format=facts.sample_format
                ),
            )
            return item
        item["sample_bits"] = bits
        item["flac_bits"] = flac_sample_bits(bits)
        try:
            tags, info = _read_source_tags(source)
        except (OSError, MutagenError, ValueError) as error:
            item.update(status="unreadable", reason=f"The source tags could not be read: {error}")
            return item
        mapping = vorbis_comments_from_info(info)
        _, rejected = managed_tag_values(dict(mapping.comments))
        names = list(tags.names())
        item.update(
            info_tags=info,
            vorbis_comments=_managed_comments(tags),
            rejected_tags=rejected,
            unmapped_info_tags={key: value for key, value in mapping.unmapped if key != "ICMT"},
            tags_to_copy=names,
            tags_not_copied=list(tags.unmapped),
            tag_note="The FLAC will carry " + ", ".join(names) + "."
            if names
            else "The FLAC will have no tags.",
            tag_plan_sha256=_tag_digest(tags, info),
        )
        item["status"] = "ready"
        return item

    # ------------------------------------------------------------------ execute

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        playlist_exception_confirmation_id: str | None = None,
        progress: Callable[[ConversionProgress], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        require_capacity: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        """Convert the previewed ready sources one at a time; per-file failure isolation.

        ``require_capacity(file_count, byte_count)`` may refuse the batch (raise) before any
        file changes when the originals would exceed the recovery location's limits.
        """

        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(
            self._store.session_factory, (*paths, *(path.with_suffix(".flac") for path in paths))
        )
        preview = self.preview(paths)
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(
                "The files or conversion settings changed since the preview; preview again."
            )
        require_playlist_exception_choice(
            preview["playlist_exception_confirmation_id"], playlist_exception_confirmation_id
        )
        if not self._settings.enabled:
            raise ValueError(CONVERSION_DISABLED_REASON)
        if not preview["ffmpeg"]["available"]:
            raise ValueError(FFMPEG_UNAVAILABLE_REASON)
        started = self._clock()
        ready = [item for item in preview["items"] if item["status"] == "ready"]
        bytes_total = sum(int(item["size_bytes"]) for item in ready)
        playlist_batch = PlaylistUpdateBatch(
            _playlists_from_document(preview["playlist_edits"]),
            {Path(item["path"]): Path(item["target_path"]) for item in ready},
        )
        if require_capacity is not None and ready and self._settings.replace_originals:
            require_capacity(
                len(ready) + preview["playlist_recovery_files"],
                bytes_total + preview["playlist_recovery_bytes"],
            )
        bytes_done = 0
        results: list[dict[str, Any]] = []
        position = 0
        cancelled = False
        for item in preview["items"]:
            if item["status"] != "ready":
                results.append(
                    {
                        "path": item["path"],
                        "outcome": "skipped",
                        "status": item["status"],
                        "message": item.get("reason", "Not converted."),
                        **(
                            {"filename_collision": item["filename_collision"]}
                            if "filename_collision" in item
                            else {}
                        ),
                    }
                )
                continue
            if cancelled or (is_cancelled is not None and is_cancelled()):
                cancelled = True
                results.append(
                    {
                        "path": item["path"],
                        "outcome": "cancelled",
                        "message": "Not started: the conversion was cancelled.",
                    }
                )
                continue
            _report(
                progress,
                ConversionProgress(
                    completed=position,
                    total=len(ready),
                    path=str(item["path"]),
                    stage="started",
                    outcome=None,
                    bytes_completed=bytes_done,
                    bytes_total=bytes_total,
                    elapsed_seconds=round(self._clock() - started, 3),
                    eta_seconds=_eta(self._clock() - started, bytes_done, bytes_total),
                ),
            )
            result = self._convert_one(
                item, is_cancelled=is_cancelled, playlist_batch=playlist_batch
            )
            results.append(result)
            if result["outcome"] == "cancelled":
                cancelled = True
            position += 1
            bytes_done += int(item["size_bytes"])
            elapsed = self._clock() - started
            _report(
                progress,
                ConversionProgress(
                    completed=position,
                    total=len(ready),
                    path=str(item["path"]),
                    stage="finished",
                    outcome=str(result["outcome"]),
                    bytes_completed=bytes_done,
                    bytes_total=bytes_total,
                    elapsed_seconds=round(elapsed, 3),
                    eta_seconds=_eta(elapsed, bytes_done, bytes_total),
                ),
            )
        converted = [item for item in results if item["outcome"] == "converted"]
        return {
            "items": results,
            "count": len(results),
            "converted_count": len(converted),
            "replaced_count": sum(bool(item.get("original_replaced")) for item in converted),
            "damaged_count": sum(
                item["outcome"] == "damaged_source"
                or (item["outcome"] == "skipped" and item.get("status") == "damaged")
                for item in results
            ),
            "verification_failed_count": sum(
                item["outcome"] == "verification_failed" for item in results
            ),
            "collision_count": sum(
                item["outcome"] == "collision"
                or (item["outcome"] == "skipped" and item.get("status") == "collision")
                for item in results
            ),
            "failed_count": sum(
                item["outcome"]
                in {
                    "failed",
                    "damaged_source",
                    "verification_failed",
                    "collision",
                    "changed",
                    "recovery_required",
                }
                for item in results
            ),
            "skipped_count": sum(item["outcome"] == "skipped" for item in results),
            "cancelled": cancelled,
            "source_bytes": sum(int(item.get("source_size_bytes") or 0) for item in converted),
            "flac_bytes": sum(int(item.get("flac_size_bytes") or 0) for item in converted),
            "elapsed_seconds": round(self._clock() - started, 3),
            "replace_originals": self._settings.replace_originals,
            "compression_level": self._settings.compression_level,
            "registered_paths": [
                str(item["target_path"])
                for item in converted
                if isinstance(item.get("registration"), dict)
                and item["registration"].get("status") == "registered"
            ],
        }

    def _convert_one(self, item: Mapping[str, Any], **how: Any) -> dict[str, Any]:
        source, target = Path(str(item["path"])), str(item["target_path"])
        try:
            with song_turn(source):
                return self._convert_one_now(item, **how)
        except SongInUse as busy:
            operation_id, outcome = uuid4().hex, "changed"
            self._store.append(
                operation_id=operation_id,
                event_type="BLOCKED",
                source_path=source,
                message=str(busy),
                details={"outcome": outcome, "target_path": target},
            )
            return {
                "path": str(source),
                "target_path": target,
                "operation_id": operation_id,
                "outcome": outcome,
                "message": str(busy),
            }

    def _convert_one_now(
        self,
        item: Mapping[str, Any],
        *,
        is_cancelled: Callable[[], bool] | None,
        playlist_batch: PlaylistUpdateBatch,
    ) -> dict[str, Any]:
        source = Path(str(item["path"]))
        target = Path(str(item["target_path"]))
        expected = (int(item["size_bytes"]), int(item["modified_time_ns"]))
        operation_id = uuid4().hex
        playlist_digest = item.get("playlist_source_sha256")
        result: dict[str, Any] = {
            "path": str(source),
            "target_path": str(target),
            "operation_id": operation_id,
        }
        try:
            current = source.lstat()
        except OSError:
            current = None
        if (
            current is None
            or (current.st_size, current.st_mtime_ns) != expected
            or (playlist_digest is not None and not _same_sha256(source, playlist_digest))
        ):
            message = "The file changed or disappeared after the preview; it was not converted."
            self._store.append(
                operation_id=operation_id,
                event_type="BLOCKED",
                source_path=source,
                message=message,
                details={"outcome": "changed", "target_path": str(target)},
            )
            return {**result, "outcome": "changed", "message": message}
        if _exists(target):
            collision = _collision_report(source, target)
            collision["audio_identical"] = self._audio_identical(source, target, item)
            message = _collision_message(target, collision)
            self._store.append(
                operation_id=operation_id,
                event_type="BLOCKED",
                source_path=source,
                message=message,
                details={
                    "outcome": "collision",
                    "target_path": str(target),
                    "filename_collision": collision,
                },
            )
            return {
                **result,
                "outcome": "collision",
                "message": message,
                "filename_collision": collision,
            }
        staging = staging_path(target, operation_id)
        bits = int(item["sample_bits"])
        flac_bits = int(item.get("flac_bits", bits))
        # The preview never serializes artwork or holds a whole batch of pictures in memory.
        encoded = encode_path(target, operation_id) if item["tags_to_copy"] else staging
        started = self._clock()
        with self._store.session_factory() as session:
            known = InventoryRepository(session).identification_evidence(source)
        with navidrome_moves.move_intent(
            self._store.session_factory, (target,) if self._settings.replace_originals else ()
        ):
            self._store.append(
                operation_id=operation_id,
                event_type="STARTED",
                source_path=source,
                message="Confirmed lossless conversion to FLAC started.",
                details={
                    "target_path": str(target),
                    "staging_path": str(staging),
                    "encode_path": str(encoded),
                    "format": item["format"],
                    "size_bytes": expected[0],
                    "modified_time_ns": expected[1],
                    PRIOR_EVIDENCE: known,
                    "codec": item.get("codec"),
                    "sample_rate": item.get("sample_rate"),
                    "channels": item.get("channels"),
                    "sample_bits": bits,
                    "flac_bits": flac_bits,
                    "compression_level": self._settings.compression_level,
                    "replace_originals": self._settings.replace_originals,
                    **({"playlist_source_sha256": playlist_digest} if playlist_digest else {}),
                    "recovery_directory": (
                        None
                        if self._settings.recovery_directory is None
                        else str(self._settings.recovery_directory)
                    ),
                    "info_tags": item.get("info_tags", {}),
                    "vorbis_comments": item.get("vorbis_comments", {}),
                    "tags_to_copy": item["tags_to_copy"],
                    "tag_plan_sha256": item["tag_plan_sha256"],
                    "unmapped_info_tags": item.get("unmapped_info_tags", {}),
                    "sidecars": item.get("sidecars", []),
                },
            )
        try:
            tags, info = _read_source_tags(source)
            if _tag_digest(tags, info) != item["tag_plan_sha256"]:
                raise ValueError("The source tags changed after preview.")
            source_digest = self._codec.encode_flac(
                source,
                encoded,
                sample_bits=flac_bits,
                compression_level=self._settings.compression_level,
                comments=(),
                is_cancelled=is_cancelled,
            )
            if encoded != staging:
                _stage_tags(encoded, staging, tags)
        except LosslessDecodeError as exc:
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="damaged_source",
                message=(
                    "The source failed to decode, so it is reported as damaged and was not "
                    f"converted; the original is unchanged. {exc}"
                ),
            )
        except LosslessCodecError as exc:
            cancelled = isinstance(exc, LosslessCodecCancelled)
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="cancelled" if cancelled else "failed",
                message=f"{exc} The original is unchanged.",
            )
        except (OSError, ID3WriteError, MutagenError, ValueError) as exc:
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="failed",
                message=f"The FLAC could not be written: {exc} The original is unchanged.",
            )
        finally:
            if encoded != staging:
                _remove_staging(encoded)
        try:
            verification = self._verify(
                source=source,
                staging=staging,
                expected=expected,
                source_digest=source_digest,
                tags=tags,
                item=item,
                is_cancelled=is_cancelled,
            )
        except (LosslessCodecError, OSError, MutagenError, ValueError) as exc:
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="verification_failed",
                message=(
                    f"The FLAC could not be verified ({exc}); it was discarded and the original "
                    "is unchanged."
                ),
            )
        if verification["mismatches"]:
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="verification_failed",
                message=(
                    "The FLAC did not prove lossless ("
                    + "; ".join(cast(list[str], verification["mismatches"]))
                    + "); it was discarded and the original is unchanged."
                ),
                details={"verification": verification},
            )
        self._store.append(
            operation_id=operation_id,
            event_type="VERIFIED",
            source_path=source,
            message="The staged FLAC decodes to exactly the source's samples.",
            details={"verification": verification},
        )
        flac_sha256 = str(verification["flac_sha256"])
        flac_size = int(verification["flac_size_bytes"])
        try:
            _promote_without_replace(staging, target, (flac_size, flac_sha256))
            exact_files.keep_visibility(target, visibility_at(source))
        except FileExistsError:
            collision = _collision_report(source, target)
            message = _collision_message(target, collision)
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="collision",
                message=message,
                details={"filename_collision": collision},
                extra={"filename_collision": collision},
                staged_content=(flac_size, flac_sha256),
            )
        except OSError:
            if not self._drives_answer(source, target):
                return self._waits(source, result)
            return self._fail(
                operation_id,
                source,
                staging,
                result,
                outcome="failed",
                message=f'Check "{target}" and "{staging}". The FLAC could not be published.',
                staged_content=(flac_size, flac_sha256),
            )
        try:
            promoted = _stable_identity(target)
        except Exception as exc:
            promoted = None
            promoted_error = str(exc)
        else:
            promoted_error = ""
        if promoted is None or promoted[0] != flac_size or promoted[2] != flac_sha256:
            if promoted is None and not self._drives_answer(source, target):
                return self._waits(source, result)
            return self._promoted_mismatch(
                operation_id, source, target, result, error=promoted_error
            )
        self._store.append(
            operation_id=operation_id,
            event_type="PROMOTED",
            source_path=source,
            message=f'"{target.name}" holds the verified FLAC.',
            details={
                "flac_sha256": flac_sha256,
                "flac_size_bytes": flac_size,
                "flac_modified_time_ns": promoted[1],
            },
            verified_file=(target, flac_size, int(verification["flac_staged_modified_time_ns"])),
        )
        registration = self._registration(target)
        replaced = False
        recovery_path: Path | None = None
        original_message = "The original was kept next to the FLAC (Replace originals is off)."
        if self._settings.replace_originals:
            try:
                replaced, recovery_path, original_message = self._recover_original(
                    operation_id,
                    source,
                    expected=expected,
                    target=target,
                    flac_sha256=flac_sha256,
                    source_sha256=playlist_digest,
                    playlist_batch=playlist_batch,
                )
            except LosslessConversionError as error:
                return {**result, "outcome": "recovery_required", "message": str(error)}
        seconds = round(self._clock() - started, 3)
        ratio = round(flac_size / expected[0], 4) if expected[0] else None
        completed_details: dict[str, Any] = {
            "outcome": "converted",
            "target_path": str(target),
            "flac_size_bytes": flac_size,
            "flac_sha256": flac_sha256,
            "source_size_bytes": expected[0],
            "size_ratio": ratio,
            "seconds": seconds,
            "original_replaced": replaced,
            "original_recovery_path": None if recovery_path is None else str(recovery_path),
            "registration": {
                "status": registration.status,
                "message": registration.message,
                "inventory_record_id": registration.inventory_record_id,
            },
            "sidecars": item.get("sidecars", []),
        }
        message = f'Converted to "{target.name}" losslessly. {original_message}'
        self._store.append(
            operation_id=operation_id,
            event_type="COMPLETED",
            source_path=source,
            message=message,
            details=completed_details,
        )
        if playlist_digest is not None:
            swaps = self._store.playlist_swaps(
                operation_id,
                source=source,
                started=_details(self._store.events(operation_id), "STARTED"),
            )
            discard_prepared_playlist_swaps(swaps, operation_id)
        return {
            **result,
            **completed_details,
            "message": message,
            "pcm_md5": verification["pcm_md5"],
            "sample_count": verification["sample_count"],
            "vorbis_comments": item.get("vorbis_comments", {}),
            "undo_available": self._settings.recovery_directory is not None,
        }

    def _verify(
        self,
        *,
        source: Path,
        staging: Path,
        expected: tuple[int, int],
        source_digest: PcmDigest,
        tags: ConversionTags,
        item: Mapping[str, Any],
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, Any]:
        """Prove the staged FLAC lossless; every failed check is named in ``mismatches``.

        8-bit sources are compared twice: the FLAC (16-bit) must decode to the exactly widened
        samples, and narrowed back to 8 bits it must decode to the source's own 8-bit samples.
        """

        source_bits = int(item["sample_bits"])
        bits = int(item.get("flac_bits", source_bits))
        channels = int(item["channels"])
        frame_bytes = channels * bits // 8
        mismatches: list[str] = []
        info = read_flac_streaminfo(staging)
        flac_digest = self._codec.pcm_digest(staging, sample_bits=bits, is_cancelled=is_cancelled)
        if source_bits != bits:
            narrowed = self._codec.pcm_digest(
                staging, sample_bits=source_bits, is_cancelled=is_cancelled
            )
            original = self._codec.pcm_digest(
                source, sample_bits=source_bits, is_cancelled=is_cancelled
            )
            if narrowed != original:
                mismatches.append(
                    f"narrowed back to {source_bits} bits the FLAC differs from the source"
                )
        if source_digest.byte_count % frame_bytes:
            mismatches.append("the decoded source ends in a partial sample frame")
        source_samples = source_digest.byte_count // frame_bytes
        if flac_digest.md5 != source_digest.md5:
            mismatches.append("the decoded FLAC samples differ from the source samples (MD5)")
        if flac_digest.byte_count != source_digest.byte_count:
            mismatches.append(
                f"the FLAC decodes to {flac_digest.byte_count:,} bytes of samples, the source "
                f"to {source_digest.byte_count:,}"
            )
        if info.md5 != source_digest.md5:
            mismatches.append("the FLAC STREAMINFO MD5 differs from the source samples' MD5")
        if info.sample_rate != int(item["sample_rate"]):
            mismatches.append(
                f"sample rate {info.sample_rate} Hz instead of {item['sample_rate']} Hz"
            )
        if info.channels != channels:
            mismatches.append(f"{info.channels} channel(s) instead of {channels}")
        if info.bits_per_sample != bits:
            mismatches.append(f"{info.bits_per_sample}-bit samples instead of {bits}-bit")
        if info.total_samples != source_samples:
            mismatches.append(
                f"{info.total_samples:,} samples per channel instead of {source_samples:,}"
            )
        expected_comments = {
            str(key).upper(): str(value) for key, value in item["vorbis_comments"].items()
        }
        if expected_comments:
            written = set(read_flac_vorbis_comments(staging))
            missing = sorted(
                key for key, value in expected_comments.items() if (key, value) not in written
            )
            if missing:
                mismatches.append("tags not written: " + ", ".join(missing))
        if item["tags_to_copy"]:
            try:
                verify_flac_tags(staging, tags)
            except ValueError as exc:
                mismatches.append(str(exc))
        try:
            current = source.lstat()
        except OSError:
            mismatches.append("the source disappeared during the conversion")
        else:
            if (current.st_size, current.st_mtime_ns) != expected:
                mismatches.append("the source changed during the conversion")
            elif _tag_digest(*_read_source_tags(source)) != item["tag_plan_sha256"]:
                mismatches.append("the source tags changed during the conversion")
        size, mtime, sha256 = _stable_identity(staging)
        return {
            "mismatches": mismatches,
            "pcm_md5": source_digest.md5,
            "flac_pcm_md5": flac_digest.md5,
            "streaminfo_md5": info.md5,
            "pcm_bytes": source_digest.byte_count,
            "sample_count": source_samples,
            "source_bits": source_bits,
            "flac_bits": bits,
            "streaminfo": {
                "sample_rate": info.sample_rate,
                "channels": info.channels,
                "bits_per_sample": info.bits_per_sample,
                "total_samples": info.total_samples,
            },
            "flac_size_bytes": size,
            "flac_staged_modified_time_ns": mtime,
            "flac_sha256": sha256,
        }

    def _recover_original(
        self, operation_id: str, source: Path, *, playlist_batch: PlaylistUpdateBatch, **how: Any
    ) -> tuple[bool, Path | None, str]:
        try:
            with playlist_turn(playlist_batch.affects(source)):
                return self._recover_original_now(
                    operation_id, source, playlist_batch=playlist_batch, **how
                )
        except PlaylistTurnTimeout as error:
            return False, None, f"The original was kept. {error}"

    def _recover_original_now(
        self,
        operation_id: str,
        source: Path,
        expected: tuple[int, int],
        *,
        target: Path,
        flac_sha256: str,
        source_sha256: str | None,
        playlist_batch: PlaylistUpdateBatch,
    ) -> tuple[bool, Path | None, str]:
        recovery_directory = self._settings.recovery_directory
        if recovery_directory is None:  # the preview refuses this combination
            return False, None, "The original was kept: no recovery folder is configured."
        prepared = PlaylistSwaps()
        intent = {"recovery_root": str(recovery_directory / RECOVERY_NAMESPACE)}

        def record_intent(path: Path | None = None, digest: str | None = None) -> None:
            nonlocal prepared
            details = dict(intent)
            if source_sha256 is not None:
                if path is None or digest != source_sha256 or not _same_sha256(target, flac_sha256):
                    raise CompanionFileError(
                        "The exact conversion bytes changed before retirement."
                    )
                edits = playlist_batch.member(source)
                require_playlist_roots(
                    edits,
                    self._store.session_factory,
                    require_resolved_removals=True,
                )
                prepared = prepare_playlist_swaps(
                    edits,
                    {source: target},
                    path.parent,
                    operation_id,
                    undo=False,
                )
                for swap in prepared:
                    require_prepared_playlist_swap(swap)
                details.update(recovery_path=str(path), recovery_sha256=source_sha256)
            self._store.append(
                operation_id=operation_id,
                event_type="ORIGINAL_RECOVERY_INTENT",
                source_path=source,
                message="Moving the original to verified managed recovery.",
                details=details,
                playlist_checkpoint=prepared or None,
            )

        if source_sha256 is None:
            record_intent()
        try:
            recovery_path, sha256 = _move_to_managed_recovery(
                source=source,
                recovery_directory=recovery_directory,
                expected_size=expected[0],
                expected_mtime_ns=expected[1],
                recovery_namespace=RECOVERY_NAMESPACE,
                bind_intent=record_intent if source_sha256 is not None else None,
                operation_id=operation_id,
            )
        except Exception as exc:
            copy = _original_copy(recovery_directory, operation_id, source)
            if not self._drives_answer(source, target, recovery_directory):
                # 0.9.9: nobody knows whether the original has left. The next start looks.
                raise LosslessConversionError(_unfinished(source, target, copy)) from exc
            if source_sha256 is not None and (
                not _can_be_read(source)
                or not _settle_playlists(
                    self._store, prepared, operation_id, recovery_directory, commit=False
                )
            ):
                raise LosslessConversionError(
                    f"The original and its playlist need recovery. "
                    f"{_unfinished(source, target, copy)}"
                ) from exc
            discard_prepared_playlist_swaps(prepared, operation_id)
            standing = _standing(source, expected)
            if standing == "unread":
                raise LosslessConversionError(_unfinished(source, target, copy)) from exc
            moved = _moved_original(copy, expected, source_sha256)
            if standing or moved is None:
                return False, None, _not_moved(standing, source, moved, exc)
            # 0.9.9: the original did leave, and only the answer got lost.
            recovery_path, sha256 = moved
        self._store.append(
            operation_id=operation_id,
            event_type="ORIGINAL_RECOVERED",
            source_path=source,
            message="The original is in verified managed recovery.",
            details={
                "recovery_path": str(recovery_path),
                "recovery_sha256": sha256,
                "size_bytes": expected[0],
                "modified_time_ns": expected[1],
            },
        )
        if prepared:
            if not _same_sha256(target, flac_sha256) or not _settle_playlists(
                self._store, prepared, operation_id, recovery_directory, commit=True
            ):
                raise LosslessConversionError("The verified conversion playlist needs recovery.")
            playlist_batch.committed(prepared)
        return (
            True,
            recovery_path,
            f"The original moved to the recovery folder ({recovery_path}).",
        )

    @staticmethod
    def _drives_answer(*paths: Path) -> bool:
        """After an error: Windows says "not found" for each file of a drive that went away."""

        return availability.drives_answer([str(path) for path in paths], again=True)

    @staticmethod
    def _waits(source: Path, result: dict[str, Any]) -> dict[str, Any]:
        """0.9.9: the drive went away while the FLAC got its name. The journal keeps the step, and
        the next start looks at what is there."""

        message = (
            f'Not finished: the drive doesn\'t answer. The original stays at "{source}". '
            "Connect the drive and start BeatNeat again."
        )
        return {**result, "outcome": "recovery_required", "message": message}

    def _registration(self, target: Path) -> RegistrationResult:
        try:
            return self._register(target)
        except Exception as exc:
            return RegistrationResult(
                status="failed",
                message=f"The FLAC is in place, but a Library scan of it failed: {exc}",
            )

    def _fail(
        self,
        operation_id: str,
        source: Path,
        staging: Path,
        result: dict[str, Any],
        *,
        outcome: str,
        message: str,
        details: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        staged_content: exact_files.Content | None = None,
    ) -> dict[str, Any]:
        removed = _remove_staging(staging, staged_content)
        self._store.append(
            operation_id=operation_id,
            event_type="FAILED",
            source_path=source,
            message=message,
            details={"outcome": outcome, "staging_removed": removed, **(details or {})},
        )
        return {**result, "outcome": outcome, "message": message, **(extra or {})}

    def _promoted_mismatch(
        self,
        operation_id: str,
        source: Path,
        target: Path,
        result: dict[str, Any],
        *,
        error: str,
    ) -> dict[str, Any]:
        """The renamed FLAC is not the verified bytes: set it aside, keep the original."""

        moved: str | None = None
        if self._settings.recovery_directory is not None:
            with suppress(Exception):
                identity = target.lstat()
                moved_path, _sha = _move_to_managed_recovery(
                    source=target,
                    recovery_directory=self._settings.recovery_directory,
                    expected_size=identity.st_size,
                    expected_mtime_ns=identity.st_mtime_ns,
                    recovery_namespace=RECOVERY_NAMESPACE,
                )
                moved = str(moved_path)
        message = (
            "The promoted FLAC did not match the verified copy"
            + (f" ({error})" if error else "")
            + (
                f"; it was moved to recovery ({moved})"
                if moved
                else "; it was left in place for inspection"
            )
            + ". The original is unchanged."
        )
        self._store.append(
            operation_id=operation_id,
            event_type="FAILED",
            source_path=source,
            message=message,
            details={"outcome": "verification_failed", "promoted_copy_recovery_path": moved},
        )
        return {**result, "outcome": "verification_failed", "message": message}

    def _audio_identical(self, source: Path, target: Path, item: Mapping[str, Any]) -> bool | None:
        """Whether an existing FLAC already holds exactly the source's samples (None: unknown)."""

        bits = item.get("flac_bits", item.get("sample_bits"))
        if not isinstance(bits, int):
            return None
        try:
            return self._codec.pcm_digest(source, sample_bits=bits) == self._codec.pcm_digest(
                target, sample_bits=bits
            )
        except (LosslessCodecError, OSError):
            return None

    # ------------------------------------------------------------------ undo

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Restore the original from recovery and move the FLAC to recovery."""

        events = self._store.events(operation_id)
        started = _details(events, "STARTED")
        songs = [Path(str(event.source_path)) for event in events[:1]]
        if "target_path" in started:
            songs.append(Path(str(started["target_path"])))
        with song_turn(*songs), playlist_turn("playlist_source_sha256" in started):
            return self._undo(operation_id)

    def _undo(self, operation_id: str) -> dict[str, Any]:
        events = self._store.events(operation_id)
        if not events:
            raise ValueError("Unknown lossless conversion operation.")
        operation = fold_operation(events)
        if operation.state not in {"COMPLETED", "UNDO_FAILED"}:
            raise ValueError(
                f"This conversion cannot be undone in its current state ({operation.state})."
            )
        recovery_directory = self._settings.recovery_directory
        if recovery_directory is None:
            raise ValueError(
                "Undo moves the FLAC to the recovery folder: choose a backup folder in "
                "Settings > Backups and recovery > Backups and Undo first. Nothing changed."
            )
        started = _details(events, "STARTED")
        promoted = _details(events, "PROMOTED")
        original = _details(events, "ORIGINAL_RECOVERED")
        source = Path(operation.source_path)
        target = Path(str(started["target_path"]))
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._store.session_factory, (source, target))
        if not self._drives_answer(source, target, recovery_directory):
            raise ValueError(
                "A drive with files of this conversion doesn't answer. Connect it, then try again. "
                "Nothing changed."
            )
        # A start that found the FLAC in place noted no SHA-256 of its own before 0.9.9.
        checked = _details(events, "VERIFIED").get("verification", {})
        flac_sha256 = str(promoted.get("flac_sha256") or checked["flac_sha256"])
        restored_before = any(event.event_type == "ORIGINAL_RESTORED" for event in events)
        if not _exists(source) and (restored_before or not original):
            # 0.9.9: the FLAC is the only file of this song here. Before, Undo took it away.
            original = original or self._left_before(operation_id, source, events, started)
            restored_before = False
        if original.get("recovered") and not self._sounds_the_same(
            platform_paths.managed_path(Path(str(original["recovery_path"]))), events
        ):
            raise ValueError(
                f'Undo was refused: "{original["recovery_path"]}" is not the original of this '
                "conversion. Nothing changed."
            )
        recovery_path = (
            platform_paths.managed_path(Path(str(original["recovery_path"]))) if original else None
        )
        try:
            flac_present, needs_restore = _undo_preconditions(
                source=source,
                target=target,
                flac_sha256=flac_sha256,
                recovery_path=recovery_path if not restored_before else None,
                recovery_sha256=str(original.get("recovery_sha256", "")),
            )
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Undo was refused: {exc} Nothing changed.") from exc
        # 0.9.10: the FLAC isn't lost when BeatNeat itself converted or removed it since.
        if not flac_present and (
            newer := newer_song_change(
                self._store.session_factory, (target,), events[0].occurred_at
            )
        ):
            raise ValueError(newer)
        with navidrome_moves.move_intent(
            self._store.session_factory, (source,) if needs_restore else ()
        ):
            prepared = PlaylistSwaps()
            swaps = prepared
            absent = False
            if original and "playlist_source_sha256" in started:
                forward = self._store.playlist_swaps(operation_id, started=started, source=source)
                if not forward or recovery_path is None:
                    raise ValueError("Undo needs the original's exact playlist recovery receipt.")
                if (
                    platform_paths.managed_path(Path(started["recovery_directory"]))
                    != recovery_directory
                ):
                    raise ValueError(
                        "The conversion recovery folder changed. Restore it before Undo."
                    )
                if restored_before and not _same_sha256(source, str(original["recovery_sha256"])):
                    raise ValueError(
                        "The restored original changed before conversion Undo. "
                        + (_copy_notice(source, original, recovery_path) or "")
                    )
                edits = tuple(swap.edit for swap in forward)
                try:
                    require_playlist_roots(
                        edits,
                        self._store.session_factory,
                        require_resolved_removals=True,
                        exclude_conversion_id=operation_id,
                    )
                    earlier = self._store.playlist_swaps(
                        operation_id,
                        started=started,
                        source=source,
                        undo=True,
                    )
                    # A missing output on the first try is different from one we moved
                    # ourselves. A retry must still prove any earlier recovery copy. 0.9.12: when
                    # there is none, another program took the FLAC after the try that stopped.
                    absent = not flac_present and (
                        not earlier.edits
                        or _details(events, "UNDO_STARTED").get("flac_absent") is True
                        or not _exists(
                            _playlist_undo_output(recovery_directory, operation_id, target)
                        )
                    )
                    discard_prepared_playlist_swaps(forward, operation_id)
                    note_undo_copies(self._store.session_factory, operation_id)
                    # 0.9.10: what something else changed since stays as it is. What BeatNeat
                    # changed since gets only this song's lines back.
                    prepared = swaps = prepare_undo_again(
                        edits,
                        earlier,
                        recovery_path.parent,
                        operation_id,
                        shared_lines=partial(self._store.require_newest, operation_id),
                        own_lines=(target, source),
                    )
                    if flac_present or absent:
                        for swap in leave_changed_playlists(swaps):
                            require_prepared_playlist_swap(swap)
                except _PLAYLIST_ERRORS as error:
                    raise ValueError(f"Conversion playlist Undo refused. {error}") from error
            self._store.append(
                operation_id=operation_id,
                event_type="UNDO_STARTED",
                source_path=source,
                message="Undo of the lossless conversion started.",
                details={"flac_absent": True} if absent else None,
                playlist_checkpoint=prepared if prepared.edits else None,
            )
        restored = False
        flac_recovery: Path | None = None
        try:
            if needs_restore and recovery_path is not None:
                restored_size, restored_mtime = _restore_from_recovery(
                    recovery_path,
                    source,
                    expected_size=int(original["size_bytes"]),
                    expected_sha256=str(original["recovery_sha256"]),
                    operation_id=operation_id,
                    aside=recovery_directory,
                )
                restored = True
                if flac_present:  # It took the song's place, and is hidden if the song was.
                    exact_files.keep_visibility(source, visibility_at(target))
                self._store.append(
                    operation_id=operation_id,
                    event_type="ORIGINAL_RESTORED",
                    source_path=source,
                    message="The original is back at its path, verified.",
                    details={"restored_from": str(recovery_path)},
                    verified_file=(source, restored_size, restored_mtime),
                    evidence=started.get(PRIOR_EVIDENCE, {}),
                )
            if flac_present:
                if prepared.edits:
                    flac_recovery = _retire_playlist_conversion_output(
                        target,
                        recovery_directory,
                        operation_id,
                        flac_sha256,
                    )
                else:
                    identity = target.lstat()
                    flac_recovery, _sha = _move_to_managed_recovery(
                        source=target,
                        recovery_directory=recovery_directory,
                        expected_size=identity.st_size,
                        expected_mtime_ns=identity.st_mtime_ns,
                        recovery_namespace=RECOVERY_NAMESPACE,
                    )
                with suppress(Exception):
                    self._retire(
                        target,
                        "Moved to the recovery folder by Undo of a lossless conversion.",
                    )
            if prepared.edits and flac_recovery is None and not absent:
                flac_recovery = _playlist_undo_output(recovery_directory, operation_id, target)
                if not _same_sha256(flac_recovery, flac_sha256):
                    raise ValueError("Undo cannot prove the converted audio's recovery copy.")
            self._store.append(
                operation_id=operation_id,
                event_type="FLAC_RECOVERED",
                source_path=source,
                message=(
                    "The FLAC is in verified managed recovery."
                    if flac_present
                    else "The FLAC was no longer at its path."
                ),
                details={"recovery_path": None if flac_recovery is None else str(flac_recovery)},
            )
        except Exception as exc:
            self._store.append(
                operation_id=operation_id,
                event_type="UNDO_FAILED",
                source_path=source,
                message=f"Undo stopped: {exc}",
                details={"original_restored": restored or restored_before},
            )
            discard_settled_copies(prepared, operation_id)
            raise ValueError(f"Undo stopped safely: {exc}") from exc
        # 0.9.10: neither this try nor an earlier one took the FLAC to recovery.
        missed = flac_recovery is None and not any(
            event.event_type == "FLAC_RECOVERED" and event.details.get("recovery_path")
            for event in events
        )
        swaps = leave_changed_playlists(prepared)
        if swaps and not _settle_playlists(
            self._store, swaps, operation_id, recovery_directory, commit=True
        ):
            raise ValueError("The conversion playlist needs recovery before Undo can finish.")
        # The original's recovery copy goes last, and only in the Undo that put the original back.
        # A later try says where the copy is: that the original was back says nothing by then.
        if restored and recovery_path is not None:
            notice = release_recovery_copy(source, _original_content(original), recovery_path)
            with suppress(OSError):
                recovery_path.parent.rmdir()
        else:
            notice = _copy_notice(source, original, recovery_path)
        self._store.append(
            operation_id=operation_id,
            event_type="UNDONE",
            source_path=source,
            message=" ".join(
                filter(
                    None,
                    (
                        f"The conversion was undone. {_flac_missed(target)}"
                        if missed
                        else "The conversion was undone, and the FLAC is in recovery.",
                        notice or _BACK,
                        playlists_left_sentences(swaps.named),
                    ),
                )
            ),
            details=_left_details(swaps),
        )
        discard_prepared_playlist_swaps(prepared, operation_id)
        return {
            **({"new_file_missed": True, "new_file_note": _flac_missed(target)} if missed else {}),
            "operation_id": operation_id,
            "path": str(source),
            "target_path": str(target),
            "outcome": "undone",
            "original_restored": restored or restored_before or not original,
            "flac_recovery_path": None if flac_recovery is None else str(flac_recovery),
            **playlists_result(prepared.edits, swaps.named),
            **({} if notice is None else {"notice": notice}),
        }

    def _left_before(
        self,
        operation_id: str,
        source: Path,
        events: tuple[LosslessConversionEvent, ...],
        started: dict[str, Any],
    ) -> dict[str, Any]:
        """The recovery copy of an original that the journal calls kept, though it is gone. 0.9.8
        wrote that when the original had left and the drive lost the answer."""

        expected = _expected(started)
        found = (
            [
                fits
                for fits in _recovered_originals(source, started, operation_id)
                if self._sounds_the_same(fits[0], events)
            ]
            if _details(events, "ORIGINAL_RECOVERY_INTENT")
            else []
        )
        if len(found) != 1 or "playlist_source_sha256" in started:
            flac = (
                "The FLAC is the only file of the song here, so it stays."
                if _exists(Path(str(started["target_path"])))
                else "The FLAC is not at its place either."
            )
            said = f'Undo was refused: the original is not at "{source}" any more. {flac}'
            raise ValueError(" ".join(filter(None, (said, _several(found), "Nothing changed."))))
        ((path, digest),) = found
        return {
            "recovery_path": str(path),
            "recovery_sha256": digest,
            "size_bytes": expected[0],
            "modified_time_ns": expected[1],
        }

    def _sounds_the_same(self, copy: Path, events: tuple[LosslessConversionEvent, ...]) -> bool:
        """Whether a file that was found by its name, size and time holds the samples that were
        converted. The journal has their checksum; without one, or without a decoder, nothing says
        that it does not."""

        checked = _details(events, "VERIFIED").get("verification", {})
        wanted, bits = checked.get("pcm_md5"), checked.get("flac_bits")
        if not isinstance(wanted, str) or not isinstance(bits, int):
            return True
        try:
            return self._codec.pcm_digest(copy, sample_bits=bits).md5 == wanted
        except (LosslessCodecError, OSError):
            return True

    # ------------------------------------------------------------------ history and recovery

    def history(self, *, limit: int = 100) -> dict[str, Any]:
        operations = self._store.list_recent(limit=limit)
        return {
            "items": [
                {
                    "operation_id": item.operation_id,
                    "path": item.source_path,
                    "target_path": item.target_path,
                    "state": item.state,
                    "outcome": item.outcome,
                    "message": item.message,
                    "original_replaced": item.original_replaced,
                    "original_recovery_path": item.original_recovery_path,
                    "flac_recovery_path": item.flac_recovery_path,
                    "undo_available": item.undo_available,
                    "started_at": item.started_at.isoformat(),
                    "updated_at": item.updated_at.isoformat(),
                }
                for item in operations
            ],
            "count": len(operations),
        }

    def recover_interrupted(self) -> LosslessRecoverySummary:
        """Finish operations a crash left between checkpoints; never guesses bytes."""

        return recover_interrupted_conversions(self._store)


# A conversion takes minutes at the most. After this time it is not at work any more.
_AT_WORK: Final = timedelta(minutes=10)


def conversions_to_settle(
    sessions: SessionFactory, *, limit: int
) -> list[tuple[LosslessConversionEvent, str]]:
    """0.9.10: the conversions that stopped in the middle and that each start leaves as they are,
    with where their files are."""

    store, at_work = LosslessConversionEventStore(sessions), datetime.now(UTC) - _AT_WORK
    found = []
    for operation_id in reversed(store.interrupted_operation_ids()):
        events = store.events(operation_id)
        head, source = events[-1], Path(events[0].source_path)
        occurred = head.occurred_at
        if (occurred if occurred.tzinfo else occurred.replace(tzinfo=UTC)) > at_work:
            continue
        started, target = _details(events, "STARTED"), Path(str(events[0].details["target_path"]))
        kept = _details(events, "ORIGINAL_RECOVERED").get("recovery_path")
        folder = started.get("recovery_directory")
        copy = Path(str(kept)) if kept else None
        if copy is None and folder:
            copy = _original_copy(Path(str(folder)), operation_id, source)
        if head.event_type in {"STARTED", "VERIFIED"}:
            said = f'Not finished. The original is at "{source}".'
        elif head.event_type in {"UNDO_STARTED", "ORIGINAL_RESTORED", "FLAC_RECOVERED"}:
            said = " ".join(filter(None, (head.message, _recorded_copy_notice(source, events))))
        else:
            said = _unfinished(source, target, copy or source)
        found.append((head, said))
        if len(found) >= limit:
            break
    return found


def recover_interrupted_conversions(
    store: LosslessConversionEventStore,
) -> LosslessRecoverySummary:
    """Startup recovery of the conversion journal (desktop, API and MCP servers)."""

    return _InterruptedConversionRecovery(store).run()


class _InterruptedConversionRecovery:
    """Close conversion operations whose process stopped between two checkpoints.

    Before promotion the staged copy is removed (``FAILED``) unless the verified FLAC already
    holds its final name (then ``PROMOTED`` and ``COMPLETED``, original kept); after promotion the
    operation completes, with the original found in managed recovery by name, size and time when
    its move finished; an interrupted Undo becomes ``UNDO_FAILED`` (run Undo again) and one whose
    FLAC already moved is ``UNDONE``. Anything else stays for attention.
    """

    def __init__(self, store: LosslessConversionEventStore) -> None:
        self._store = store
        self._events: tuple[LosslessConversionEvent, ...] = ()

    def _note(self, **event: Any) -> None:
        """Note what the files said, when their drives still answer after they were read. Windows
        says "not found" for each file of a drive that just went away."""

        if not availability.drives_answer(
            [(row.source_path, row.details) for row in self._events], again=True
        ):
            raise availability.RecoveryUnavailable
        self._store.append(**event)

    def _clear_unrecorded_copies(self) -> None:
        """0.9.10: an Undo stopped after it had prepared its playlists and before its journal said
        so. Nothing else had changed yet. Its copies go; a file that it did not write stays."""

        sessions = self._store.session_factory
        for operation_id in noted_undo_copies(sessions):
            events = self._store.events(operation_id)
            if not events or not availability.drives_answer(
                [(row.source_path, row.details) for row in events]
            ):
                continue
            with suppress(*_PLAYLIST_ERRORS, KeyError):
                source, started = Path(events[0].source_path), _details(events, "STARTED")
                original = _details(events, "ORIGINAL_RECOVERED")
                clear_undo_copies(
                    self._store.playlist_swaps(operation_id, started=started, source=source).edits,
                    self._store.playlist_swaps(
                        operation_id, started=started, source=source, undo=True
                    ),
                    platform_paths.managed_path(Path(str(original["recovery_path"]))).parent,
                    operation_id,
                    shared_lines=partial(self._store.require_newest, operation_id),
                    own_lines=(Path(str(started["target_path"])), source),
                )
                with sessions.begin() as session:
                    forget_undo_copies(session, operation_id)

    def run(self) -> LosslessRecoverySummary:
        """Finish operations a crash left between checkpoints; never guesses bytes."""

        self._clear_unrecorded_copies()
        examined = completed = failed = undo_failed = undone = required = 0
        for operation_id in self._store.interrupted_operation_ids():
            examined += 1
            events = self._store.events(operation_id)
            head = events[-1]
            if not availability.drives_answer([(row.source_path, row.details) for row in events]):
                required += 1
                continue  # 0.8.67: judged when every drive it names is there
            self._events = events
            try:
                outcome = self._recover_one(operation_id, events, head)
            except availability.RecoveryUnavailable:
                outcome = "recovery_required"  # it went away meanwhile: the next start looks again
            except _PLAYLIST_ERRORS:
                if "playlist_source_sha256" not in _details(events, "STARTED"):
                    raise
                outcome = "recovery_required"
            if outcome == "completed":
                completed += 1
            elif outcome == "failed":
                failed += 1
            elif outcome == "undo_failed":
                undo_failed += 1
            elif outcome == "undone":
                undone += 1
            else:
                required += 1
        return LosslessRecoverySummary(
            examined=examined,
            completed=completed,
            failed=failed,
            undo_failed=undo_failed,
            undone=undone,
            recovery_required=required,
        )

    def _recover_one(
        self,
        operation_id: str,
        events: tuple[LosslessConversionEvent, ...],
        head: LosslessConversionEvent,
    ) -> str:
        source = Path(head.source_path)
        started = _details(events, "STARTED")
        target = Path(str(started.get("target_path", "")))
        staging = Path(str(started.get("staging_path", "")))
        expected = _expected(started)
        if head.event_type in {"STARTED", "VERIFIED"}:
            verified = _details(events, "VERIFIED").get("verification", {})
            promoted = None
            if (
                head.event_type == "VERIFIED"
                and isinstance(verified, dict)
                and not _exists(staging)
                and _exists(target)
            ):
                promoted = _matching_identity(target, str(verified.get("flac_sha256", "")))
            if promoted is not None:
                if "playlist_source_sha256" in started and not _can_be_read(source):
                    return "recovery_required"
                size, modified, _digest = promoted
                staged_modified = verified.get("flac_staged_modified_time_ns")
                if type(staged_modified) is int and staged_modified >= 0:
                    modified = staged_modified
                self._note(
                    operation_id=operation_id,
                    event_type="PROMOTED",
                    source_path=source,
                    message="Recovery found the verified FLAC promoted.",
                    details={"recovered": True, "flac_sha256": verified.get("flac_sha256")},
                    verified_file=(target, size, modified),
                )
                self._complete_recovered(
                    operation_id, source, target, _interrupted(source, expected)
                )
                return "completed"
            encoded = Path(str(started.get("encode_path", "")))
            removed = False
            for leftover in (staging, encoded):
                if leftover.name.startswith(".") and leftover.parent == target.parent:
                    if leftover == staging and head.event_type == "VERIFIED":
                        if not isinstance(verified, dict):
                            return "recovery_required"
                        staged_size, digest = (
                            verified.get("flac_size_bytes"),
                            verified.get("flac_sha256"),
                        )
                        if _exists(staging):
                            if type(staged_size) is not int or not isinstance(digest, str):
                                return "recovery_required"
                            removed = _remove_staging(staging, (staged_size, digest))
                            if not removed:
                                return "recovery_required"
                    else:
                        removed = _remove_staging(leftover) or removed
            self._note(
                operation_id=operation_id,
                event_type="FAILED",
                source_path=source,
                message=(
                    "Interrupted before the FLAC was promoted; the staged copy was removed and the "
                    "original is unchanged."
                ),
                details={"outcome": "interrupted", "staging_removed": removed},
            )
            return "failed"
        if head.event_type == "PROMOTED":
            if "playlist_source_sha256" in started and not _can_be_read(source):
                return "recovery_required"
            self._complete_recovered(operation_id, source, target, _interrupted(source, expected))
            return "completed"
        if "playlist_source_sha256" in started:
            if head.event_type in {"ORIGINAL_RECOVERY_INTENT", "ORIGINAL_RECOVERED"}:
                return self._recover_playlist_retirement(
                    operation_id,
                    source,
                    target,
                    events,
                    started,
                    head,
                )
            if head.event_type in {"UNDO_STARTED", "ORIGINAL_RESTORED", "FLAC_RECOVERED"}:
                resumed = self._try_recover_playlist_undo(
                    operation_id,
                    source,
                    target,
                    events,
                    started,
                    head,
                )
                if resumed is not None:
                    return resumed
        if head.event_type == "ORIGINAL_RECOVERY_INTENT":
            standing = _standing(source, expected)
            if standing == "unread":
                return "recovery_required"  # the next start looks again
            candidates = [] if standing else _recovered_originals(source, started, operation_id)
            if standing or len(candidates) > 1:
                message = f"{_interrupted(source, expected)} {_several(candidates)}".strip()
                self._complete_recovered(operation_id, source, target, message)
                return "completed"
            if not candidates:
                return "recovery_required"
            (found,) = candidates
            self._note(
                operation_id=operation_id,
                event_type="ORIGINAL_RECOVERED",
                source_path=source,
                message="Recovery found the original in managed recovery.",
                details={
                    "recovery_path": str(found[0]),
                    "recovery_sha256": found[1],
                    "size_bytes": expected[0],
                    "modified_time_ns": expected[1],
                    "recovered": True,
                },
            )
            self._complete_recovered(
                operation_id,
                source,
                target,
                f"The original moved to the recovery folder ({found[0]}).",
                original_recovery=found[0],
            )
            return "completed"
        if head.event_type == "ORIGINAL_RECOVERED":
            details = head.details
            self._complete_recovered(
                operation_id,
                source,
                target,
                "The original moved to the recovery folder.",
                original_recovery=Path(str(details.get("recovery_path"))),
            )
            return "completed"
        if head.event_type in {"UNDO_STARTED", "ORIGINAL_RESTORED"}:
            self._note(
                operation_id=operation_id,
                event_type="UNDO_FAILED",
                source_path=source,
                message="Undo was interrupted; run Undo again to finish it.",
                details={
                    "interrupted": True,
                    "original_restored": head.event_type == "ORIGINAL_RESTORED"
                    or any(event.event_type == "ORIGINAL_RESTORED" for event in events),
                },
            )
            prepared = self._store.playlist_swaps(
                operation_id, started=started, source=source, undo=True
            )
            discard_settled_copies(prepared, operation_id)
            return "undo_failed"
        if head.event_type == "FLAC_RECOVERED":
            self._note(
                operation_id=operation_id,
                event_type="UNDONE",
                source_path=source,
                message="The conversion was undone (recorded at startup recovery). "
                + (_recorded_copy_notice(source, events) or _BACK),
            )
            return "undone"
        return "recovery_required"

    def _recover_playlist_retirement(
        self,
        operation_id: str,
        source: Path,
        target: Path,
        events: tuple[LosslessConversionEvent, ...],
        started: dict[str, Any],
        head: LosslessConversionEvent,
    ) -> str:
        intent = _details(events, "ORIGINAL_RECOVERY_INTENT")
        original_sha = str(started["playlist_source_sha256"])
        output_sha = str(_details(events, "PROMOTED").get("flac_sha256", ""))
        recorded = Path(started["recovery_directory"])
        backup = recorded / RECOVERY_NAMESPACE / operation_id / source.name
        root = platform_paths.managed_path(recorded)
        swaps = self._store.playlist_swaps(operation_id, started=started, source=source)
        if not (
            swaps
            and intent.get("recovery_path") == str(backup)
            and intent.get("recovery_sha256") == original_sha
            and _same_sha256(platform_paths.managed_path(backup), original_sha)
            and _same_sha256(target, output_sha)
        ):
            return "recovery_required"
        # 0.9.10: once the original has left, a file at its place is of another program. It stays,
        # and the playlist goes on to the converted song: only the exact original takes it back.
        standing = head.event_type == "ORIGINAL_RECOVERY_INTENT" and _exists(source)
        if standing and not _can_be_read(source):
            return "recovery_required"
        if standing and _same_sha256(source, original_sha):
            if not _settle_playlists(self._store, swaps, operation_id, root, commit=False):
                return "recovery_required"
            kept = _interrupted(source, _expected(started))
            self._complete_recovered(operation_id, source, target, kept)
        else:
            if head.event_type == "ORIGINAL_RECOVERY_INTENT":
                self._note(
                    operation_id=operation_id,
                    event_type="ORIGINAL_RECOVERED",
                    source_path=source,
                    message="Recovery found the exact original in managed recovery.",
                    details={
                        "recovery_path": str(backup),
                        "recovery_sha256": original_sha,
                        "size_bytes": started["size_bytes"],
                        "modified_time_ns": started["modified_time_ns"],
                        "recovered": True,
                    },
                )
            if not _settle_playlists(self._store, swaps, operation_id, root, commit=True):
                return "recovery_required"
            self._complete_recovered(
                operation_id,
                source,
                target,
                "The original moved to the recovery folder.",
                original_recovery=backup,
            )
        discard_prepared_playlist_swaps(swaps, operation_id)
        return "completed"

    def _try_recover_playlist_undo(
        self,
        operation_id: str,
        source: Path,
        target: Path,
        events: tuple[LosslessConversionEvent, ...],
        started: dict[str, Any],
        head: LosslessConversionEvent,
    ) -> str | None:
        if "playlist_source_sha256" not in started or not _details(events, "ORIGINAL_RECOVERED"):
            return None
        prepared = self._store.playlist_swaps(
            operation_id,
            started=started,
            source=source,
            undo=True,
        )
        if not prepared.edits:
            return "recovery_required"
        root = platform_paths.managed_path(Path(started["recovery_directory"]))
        backup = _playlist_undo_output(root, operation_id, target)
        if _exists(target):
            return None if head.event_type != "FLAC_RECOVERED" else "recovery_required"
        absent = _details(events, "UNDO_STARTED").get("flac_absent") is True or not _exists(backup)
        if absent and head.event_type == "UNDO_STARTED" and not _exists(source):
            return None  # the original still needs restoring, offer a retry
        if not _same_sha256(source, str(started["playlist_source_sha256"])):
            return "recovery_required"
        if not absent and not _same_sha256(
            backup, str(_details(events, "PROMOTED").get("flac_sha256", ""))
        ):
            return "recovery_required"
        if head.event_type != "FLAC_RECOVERED":
            self._note(
                operation_id=operation_id,
                event_type="FLAC_RECOVERED",
                source_path=source,
                message=_flac_missed(target)
                if absent
                else "Recovery found the exact converted audio in managed recovery.",
                details={"recovery_path": None if absent else str(backup)},
            )
        swaps = leave_changed_playlists(prepared)
        try:
            for swap in swaps:
                original = _details(events, "ORIGINAL_RECOVERED")
                require_own_lines_stage(
                    swap,
                    (target, source),
                    platform_paths.managed_path(Path(str(original["recovery_path"]))).parent,
                    partial(self._store.require_newest, operation_id),
                )
        except _PLAYLIST_ERRORS:
            return "recovery_required"
        if not _settle_playlists(self._store, swaps, operation_id, root, commit=True):
            return "recovery_required"
        self._note(
            operation_id=operation_id,
            event_type="UNDONE",
            source_path=source,
            message=" ".join(
                filter(
                    None,
                    (
                        "Conversion recovery restored the original audio and playlist."
                        if swaps
                        else "Conversion recovery restored the original audio.",
                        _flac_missed(target) if absent else "",
                        _recorded_copy_notice(source, events),
                        playlists_left_sentences(swaps.named),
                    ),
                )
            ),
            details=_left_details(swaps),
        )
        discard_prepared_playlist_swaps(prepared, operation_id)
        return "undone"

    def _complete_recovered(
        self,
        operation_id: str,
        source: Path,
        target: Path,
        message: str,
        *,
        original_recovery: Path | None = None,
    ) -> None:
        self._note(
            operation_id=operation_id,
            event_type="COMPLETED",
            source_path=source,
            message=f'Converted to "{target.name}" (recorded at startup recovery). {message}',
            details={
                "outcome": "converted",
                "target_path": str(target),
                "original_replaced": original_recovery is not None,
                "original_recovery_path": (
                    None if original_recovery is None else str(original_recovery)
                ),
                "recovered": True,
            },
        )


def _settle_playlists(
    store: LosslessConversionEventStore,
    swaps: PlaylistSwaps,
    operation_id: str,
    recovery_directory: Path,
    *,
    commit: bool,
) -> bool:
    copies = recovery_directory / RECOVERY_NAMESPACE / operation_id
    return settle_or_keep(store.session_factory, swaps, operation_id, backups=copies, commit=commit)


def _original_copy(recovery_directory: Path, operation_id: str, source: Path) -> Path:
    """Where the original of a conversion goes."""

    return recovery_directory / RECOVERY_NAMESPACE / operation_id / source.name


def _unfinished(source: Path, target: Path, copy: Path) -> str:
    where = (
        f'A copy of the original is at "{copy}".'
        if _exists(copy)
        else f'The original is at "{source}" or at "{copy}".'
    )
    return (
        f'The FLAC is at "{target}". {where} Connect the drive and start BeatNeat again. It then '
        "finishes the conversion."
    )


def _expected(started: Mapping[str, Any]) -> tuple[int, int]:
    """The size and the time of the original when its conversion began."""

    return int(started.get("size_bytes", -1)), int(started.get("modified_time_ns", -1))


def _standing(source: Path, expected: tuple[int, int]) -> str:
    """0.9.9: what is at the original's place now: the "original", an "other" file, nothing (""),
    or "unread" when nobody can tell: it can't be read, or its whole folder is missing."""

    try:
        found = source.lstat()
    except FileNotFoundError:
        return "" if _exists(source.parent) else "unread"
    except OSError:
        return "unread"
    return "original" if (found.st_size, found.st_mtime_ns) == expected else "other"


_KEPT: Final = "Interrupted before the original moved; the original was kept next to the FLAC."


def _interrupted(source: Path, expected: tuple[int, int]) -> str:
    """What a start says of the original of a conversion that stopped before it moved."""

    standing = _standing(source, expected)
    if standing == "original":
        return _KEPT
    now = {
        "": f'The original is not at "{source}" now.',
        "other": f'The file at "{source}" was changed since, and it stays.',
    }.get(standing, f'The original at "{source}" could not be read now.')
    return f"Interrupted before the original moved. {now}"


def _not_moved(standing: str, source: Path, copy: tuple[Path, str] | None, error: Exception) -> str:
    """What the run says of an original that did not go to the recovery folder."""

    if standing == "original":
        return f"The original was kept next to the FLAC: moving it to recovery failed ({error})."
    now = (
        f'The file at "{source}" is not the original any more, and it stays.'
        if standing
        else f'The original is not at "{source}" any more, and moving it was not finished.'
    )
    where = ""
    if copy is not None and str(copy[0]) not in str(error):
        where = f' A copy of the original is at "{copy[0]}".'
    return f"{now}{where} ({error})"


def _several(found: Sequence[tuple[Path, str]]) -> str:
    """0.9.9: the files that can all be the original. Nobody can know which one is."""

    if len(found) < 2:
        return ""
    names = ", ".join(f'"{path}"' for path, _digest in found[:5])
    more = f", and {len(found) - 5} more" if len(found) > 5 else ""
    return f"More than one file in the recovery folder can be it, so none was taken: {names}{more}."


def _moved_original(
    copy: Path, expected: tuple[int, int], sha256: str | None = None
) -> tuple[Path, str] | None:
    """The original's copy in the recovery folder, by its size and time, and by its checksum when
    the journal has one."""

    with suppress(OSError, DuplicateRecycleError):
        found = copy.lstat()
        if (found.st_size, found.st_mtime_ns) == expected:
            digest = _stable_identity(copy)[2]
            return (copy, digest) if sha256 in (None, digest) else None
    return None


def _recovered_originals(
    source: Path, started: Mapping[str, Any], operation_id: str
) -> list[tuple[Path, str]]:
    """The files in the recovery folder that can be this conversion's original.

    0.9.9: its folder has the conversion's id. Before, only some had it: those are looked for by
    their name, size and time. With a checksum in the journal the first that has it is the one."""

    root_text = started.get("recovery_directory")
    if not isinstance(root_text, str) or not root_text:
        return []
    directory = platform_paths.managed_path(Path(root_text))
    noted = started.get("playlist_source_sha256")
    sha256 = noted if isinstance(noted, str) else None
    expected = _expected(started)
    if own := _moved_original(_original_copy(directory, operation_id, source), expected, sha256):
        return [own]
    try:
        folders = sorted(
            entry for entry in (directory / RECOVERY_NAMESPACE).iterdir() if entry.is_dir()
        )
    except OSError:
        return []
    found = [
        fits
        for folder in folders
        if (fits := _moved_original(folder / source.name, expected, sha256)) is not None
    ]
    return found[:1] if sha256 is not None else found


def managed_tag_values(comments: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """(Vorbis comments the FLAC tag writer accepts, comments it would refuse).

    A value the managed writer cannot store (a date that is not YYYY[-MM[-DD]], a track
    total below its number ...) is left out of the FLAC and kept in the journal.
    """

    accepted: dict[str, str] = {}
    rejected: dict[str, str] = {}
    for key, value in comments.items():
        trial = {**accepted, key: value}
        if key == "TRACKTOTAL" and "TRACKNUMBER" not in trial:
            rejected[key] = value
            continue
        try:
            _managed_values(trial)
        except (TypeError, ValueError):
            rejected[key] = value
            continue
        accepted[key] = value
    return accepted, rejected


def _managed_values(comments: Mapping[str, str]) -> ManagedID3Values:
    number = comments.get("TRACKNUMBER")
    total = comments.get("TRACKTOTAL")
    return ManagedID3Values(
        title=comments.get("TITLE"),
        artist=comments.get("ARTIST"),
        album_artist=None,
        album=comments.get("ALBUM"),
        track_number=None if number is None else int(number),
        track_total=None if total is None else int(total),
        disc_number=None,
        disc_total=None,
        date=comments.get("DATE"),
        genre=comments.get("GENRE"),
    )


def _read_source_tags(source: Path) -> tuple[ConversionTags, dict[str, str]]:
    info = _bounded_info(read_wav_info_tags(source)) if source.suffix.casefold() == ".wav" else {}
    return read_conversion_tags(source, ConversionTarget.FLAC, wav_info=info), info


def _tag_digest(tags: ConversionTags, info: Mapping[str, str]) -> str:
    cover = tags.cover
    return _digest(
        {
            "fields": tags.fields,
            "info": info,
            "unmapped": tags.unmapped,
            "identifiers": tags.musicbrainz.document() if tags.musicbrainz else {},
            "loudness": tags.loudness,
            "cover": (hashlib.sha256(cover.data).hexdigest(), cover.mime_type, cover.description)
            if cover
            else None,
        }
    )


def _managed_comments(tags: ConversionTags) -> dict[str, str]:
    """Keep the original scalar preview fields, with the chosen values after ID3 precedence."""
    comments = {
        key.upper(): values[0]
        for key, values in tags.fields.items()
        if key in {"title", "artist", "album", "genre", "date"}
    }
    if "track" in tags.fields:
        number, _, total = tags.fields["track"][0].partition("/")
        comments["TRACKNUMBER"] = number
        if total:
            comments["TRACKTOTAL"] = total
    return managed_tag_values(comments)[0]


def _stage_tags(encoded: Path, staging: Path, tags: ConversionTags) -> None:
    """Stage with the managed writer, then transfer the complete set including repeated fields."""
    stage_flac_metadata_copy(encoded, staging, _managed_values(_managed_comments(tags)))
    write_conversion_tags(staging, tags, ConversionTarget.FLAC)
    if flac_audio_payload_digest(staging) != flac_audio_payload_digest(encoded):
        raise ID3WriteError("The staged FLAC copy changed the audio frames.")


def _playlist_undo_id(operation_id: str) -> str:
    return _digest({"lossless_playlist_undo": operation_id})[:32]


def _playlist_undo_output(root: Path, operation_id: str, target: Path) -> Path:
    return root / RECOVERY_NAMESPACE / _playlist_undo_id(operation_id) / target.name


def _retire_playlist_conversion_output(
    target: Path,
    root: Path,
    operation_id: str,
    digest: str,
) -> Path:
    expected = _playlist_undo_output(root, operation_id, target)
    identity = capture_file_identity(target)
    if identity.sha256_hex != digest:
        raise ValueError("The converted audio changed before conversion Undo.")
    attributes = checked_source_status(target)
    if _exists(expected):
        if _same_sha256(expected, digest):
            _remove_verified_source(target, identity, attributes, operation_id=operation_id)
            return expected
        # 0.9.12: the program ended in the middle of the copy. Its exact beginning may go.
        _clear_own_copy(expected, identity, intact=target)
        if _exists(expected):
            raise ValueError("The converted audio's Undo recovery file changed.")
    # An earlier try made the copy's folder and stopped before the copy, on a full drive for
    # example. The copy goes only into a new folder. (One with a file in it stays.)
    with suppress(OSError):
        expected.parent.rmdir()

    def require_copy(path: Path, sha: str) -> None:
        if path != expected or sha != digest:
            raise ValueError("The Undo recovery copy did not match the verified audio.")

    backup, _sha = _move_to_managed_recovery(
        source=target,
        recovery_directory=root,
        expected_size=identity.size_bytes,
        expected_mtime_ns=identity.modified_time_ns,
        approved_stat=attributes,
        recovery_namespace=RECOVERY_NAMESPACE,
        bind_intent=require_copy,
        operation_id=_playlist_undo_id(operation_id),
    )
    return backup


def _undo_preconditions(
    *,
    source: Path,
    target: Path,
    flac_sha256: str,
    recovery_path: Path | None,
    recovery_sha256: str,
) -> tuple[bool, bool]:
    """(FLAC present, original needs restoring), or ValueError/RuntimeError when refused."""

    flac_present = _exists(target)
    if flac_present and _stable_identity(target)[2] != flac_sha256:
        raise ValueError(
            f'"{target.name}" changed after the conversion (tags or audio were written to it).'
        )
    if recovery_path is None:
        return flac_present, False
    if _exists(source):
        if _stable_identity(source)[2] != recovery_sha256:
            raise ValueError(
                f'"{source.name}" exists again with other content; the original cannot be '
                "restored over it."
            )
        return flac_present, False
    if not _exists(recovery_path):
        # 0.9.12: before, the words were the system's own, with a number.
        raise ValueError(original_missing(str(recovery_path), target.name))
    if _stable_identity(recovery_path)[2] != recovery_sha256:
        raise ValueError("The original's recovery copy no longer matches its verified receipt.")
    return flac_present, True


def _distinct_sources(paths: Sequence[Path]) -> list[Path]:
    if not 1 <= len(paths) <= MAXIMUM_PATHS:
        raise ValueError(f"Select between 1 and {MAXIMUM_PATHS} files to convert.")
    sources = [path.expanduser().absolute() for path in paths]
    if len({os.path.normcase(str(path)) for path in sources}) != len(sources):
        raise ValueError("Selection paths must be distinct.")
    return sources


def _bounded_info(info: Mapping[str, str]) -> dict[str, str]:
    """At most 32 INFO tags of at most 512 characters each (they are journaled verbatim)."""

    bounded: dict[str, str] = {}
    for key, value in list(info.items())[:_MAXIMUM_INFO_TAGS]:
        cleaned = clean_tag_value(value)[:_MAXIMUM_INFO_VALUE_CHARS]
        if cleaned:
            bounded[key[:8]] = cleaned
    return bounded


def _facts_document(facts: AudioStreamFacts) -> dict[str, Any]:
    return {
        "codec": facts.codec_name,
        "sample_format": facts.sample_format,
        "sample_rate": facts.sample_rate,
        "channels": facts.channels,
        "bits_per_sample": facts.bits_per_sample,
        "duration_seconds": (
            None if facts.duration_seconds is None else round(facts.duration_seconds, 3)
        ),
    }


def lossless_sidecars(source: Path) -> list[str]:
    """Checksum, info and cue files in the source's folder (reported, never touched)."""

    try:
        with os.scandir(source.parent) as entries:
            names = [
                entry.name
                for entry in entries
                if is_sidecar_name(entry.name) and entry.is_file(follow_symlinks=False)
            ]
    except OSError:
        return []
    return sorted(names, key=str.casefold)[:64]


def _collision_report(source: Path, target: Path) -> dict[str, Any]:
    """Describe the existing file that holds the FLAC name (only read, never changed)."""

    report: dict[str, Any] = {
        "path": str(target),
        "compared_with": str(source),
        "in_library": None,
        "size_bytes": None,
        "same_size": None,
        "byte_identical": False,
        "audio_identical": None,
    }
    with suppress(OSError):
        report["size_bytes"] = target.stat().st_size
        report["same_size"] = report["size_bytes"] == source.stat().st_size
    return report


def _collision_message(target: Path, collision: Mapping[str, Any]) -> str:
    if collision.get("audio_identical"):
        kind = "the same audio: an earlier conversion"
    elif collision.get("audio_identical") is False:
        kind = "other audio"
    else:
        kind = "not compared"
    return (
        f'Not converted: "{target.name}" already exists ({kind}). Neither file was deleted, '
        "moved or renamed, and no numbered name was invented; decide about the two files."
    )


def _promote_without_replace(staging: Path, target: Path, expected: exact_files.Content) -> None:
    """Publish a verified FLAC or restore copy only at a free name."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            exact_files.move(staging, target, expected)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.25 * (attempt + 1))


def _restore_from_recovery(
    recovery_path: Path,
    original: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    operation_id: str,
    aside: Path,
) -> tuple[int, int]:
    """Copy a verified recovery file back to its free original path. Returns its size and time.

    0.9.9: the hidden copy has the conversion's id in its name, so an Undo that stopped with it is
    finished with it. An unfinished one goes to the recovery folder first."""

    def hidden(token: str) -> Path:
        return original.with_name(
            bounded_operation_name(
                stem=original.name, token=token, marker="restore", parent=original.parent
            )
        )

    staged, expected = hidden(operation_id), (expected_size, expected_sha256)
    if _exists(staged) and not _same_sha256(staged, expected_sha256):
        set_aside_interrupted_stage(
            staged=staged,
            backup_root=aside,
            operation_id=operation_id,
            manifest_id=operation_id,
            source=original,
            reason="Undo of a conversion stopped while this copy was made.",
            remove=remove_verified_file_by_handle,
        )
        if _exists(staged):
            staged = hidden(uuid4().hex)
    if not _exists(staged):
        _copy_verified(recovery_path, staged)
    try:
        _promote_without_replace(staged, original, expected)
        restored = _stable_identity(original)
        if restored[0] != expected_size or restored[2] != expected_sha256:
            raise LosslessConversionError("The restored original failed exact verification.")
    except Exception:
        with suppress(OSError):
            exact_files.retire(staged, expected)
        raise
    return restored[0], restored[1]


_BACK = "The original is back."


# 0.9.10: an Undo that did not find the FLAC, although nothing of BeatNeat had taken it away.
def _flac_missed(target: Path) -> str:
    """0.9.12: which file it was and where, so the person can look for it."""
    return converted_file_missed(str(target))


def _original_content(recovered: Mapping[str, Any]) -> exact_files.Content:
    return int(recovered["size_bytes"]), str(recovered["recovery_sha256"])


def _copy_notice(
    source: Path, recovered: Mapping[str, Any], recovery_path: Path | None
) -> str | None:
    """Where the original's recovery copy is, if there is one."""
    if recovery_path is None or not _exists(recovery_path):
        return None
    return kept_copy_notice(source, _original_content(recovered), recovery_path)


def _recorded_copy_notice(source: Path, events: tuple[LosslessConversionEvent, ...]) -> str | None:
    recovered = _details(events, "ORIGINAL_RECOVERED")
    if not recovered:
        return None
    copy = platform_paths.managed_path(Path(str(recovered["recovery_path"])))
    return _copy_notice(source, recovered, copy)


def _remove_staging(staging: Path, expected: exact_files.Content | None = None) -> bool:
    """Remove this operation's own hidden staging copy; True when one was removed."""

    try:
        if expected is None:
            staging.unlink()
        else:
            exact_files.retire(staging, expected)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def _exists(path: Path) -> bool:
    try:
        path.lstat()
    except OSError:
        return False
    return True


def _can_be_read(source: Path) -> bool:
    """0.9.10: whether a file that can be read now is at the original's place: the original, or what
    another program saved there meanwhile. Either stays, and the playlist goes on naming it."""

    try:
        _stable_identity(source)
    except Exception:
        return False
    return True


def _same_sha256(path: Path, expected: str) -> bool:
    return _matching_identity(path, expected) is not None


def _matching_identity(path: Path, expected: str) -> tuple[int, int, str] | None:
    if not expected:
        return None
    try:
        identity = _stable_identity(path)
    except Exception:
        return None
    return identity if identity[2] == expected else None


def _left_details(swaps: PlaylistSwaps) -> dict[str, Any] | None:
    left = [each.record() for each in swaps.named]
    return {PLAYLISTS_LEFT: left} if left else None


def _details(events: tuple[LosslessConversionEvent, ...], event_type: str) -> dict[str, Any]:
    for event in reversed(events):
        if event.event_type == event_type:
            return event.details
    return {}


def _report(
    progress: Callable[[ConversionProgress], None] | None, update: ConversionProgress
) -> None:
    if progress is not None:
        with suppress(Exception):
            progress(update)


def _eta(elapsed: float, done: int, total: int) -> float | None:
    if done <= 0 or elapsed <= 0:
        return None
    return round(max(0.0, (total - done) * elapsed / done), 1)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()

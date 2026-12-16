"""Lossless audio repairs: the MP3 duration header, the FLAC rebuild and audio from a backup copy.

0.8.x, part D. Example: a genre repair refused 35 files as damaged; the comparison with the
two library backups showed three things this module repairs,
each as a preview (read-only, bound into a ``confirmation_id``), an execute (an operation run that
stops between files) and the shared journal and Undo:

* ``audio.repair_duration_header.*`` (D1): an MP3 whose header gives readers a wrong length, bit
  rate or sample rate while its frames are complete gets a correct Xing/Info header
  (``audio/mpeg_header_repair``): every audio frame is kept byte for byte, the decoded PCM is
  hashed before and after and must be identical, a TLEN frame is set to the decoded length and
  every other tag stays.
* ``audio.rebuild_flac.*`` (D2): a FLAC whose frames don't verify is decoded and encoded again with
  the same rate, depth and channels (``audio/flac_rebuild``), keeping its Vorbis comments and
  pictures; the preview says how many samples the decoder already dropped. Never automatic.
* ``audio.replace_from_backup.*`` (D3): a file a copy in a ``genre_restore_mirror_roots`` folder
  holds better (the same recording: decoded lengths within 1 s or matching fingerprints, and fewer
  decode errors) gets the copy's audio under its own tags (``audio/backup_audio``). Never automatic.
* ``audio.repair_mp4_container.*`` (0.8.63): an MP4/M4A whose media-data (``mdat``) size counts
  more than the file holds while every audio sample the sample tables list lies inside it (audio
  taken out of a video download keeps the video's size) gets the size that is present
  (``audio/mp4_container_repair``): only that size field changes, every other byte (each sample,
  tag and the cover) is checked equal, and the decoded PCM is hashed before and after and must be
  identical. A file whose samples run past its end (a truncated copy) is refused.

Every repair goes through the same steps, journaled in ``audio_repair_events``: ``STARTED``; the
repaired file staged beside the original under a hidden name and verified: ``STAGED``; the
original moved to managed recovery (``<backup folder>/audio-repair-recovery/<id>/<name>``, a
byte-verified copy, never deleted): ``ORIGINAL_RECOVERED``; the staged file promoted to the name
(never over a file) and verified by SHA-256; the inventory row keeps its record, evidence and
decisions (identification runs move to the new size and time) with its technical facts and
fingerprint read again, and the file is audited again: ``REPAIRED``. A failed check fails the file
with nothing changed; a later failure restores the original and journals ``FAILED``. ``.undo`` puts
the original back (the repaired file, unchanged since, goes to recovery).

0.8.63, the transaction's edges: ``STAGED`` names the exact recovery copy and the confirmed
SHA-256 before the original leaves its name, and the move proves its copy and the retired file
against that identity (a same-size, same-time replacement is refused, never adopted). An entry
interrupted at ``STAGED`` is resumed by ``.undo`` from that copy. The repaired file takes the
free name never over a file, on every platform. Undo and the rollback of a failed promotion prove
the recovery copy and stage it beside the name before the file there moves; a missing or
different copy changes nothing. ``FAILED`` means nothing changed; an original in recovery that
cannot go back (another file took its name) leaves the entry at ``ORIGINAL_RECOVERED`` for Undo
(the helpers are in ``automation.recovery_transaction``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import _move_to_managed_recovery
from beatneat.application.filename_rename import _publish_without_replace
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.automation.recovery_transaction import (
    RollbackIncomplete,
    bound_recovery,
    intent_check,
    journal_failed_move,
    journal_kept_after_promotion,
    kept_after_promotion,
    leftover_to_recovery,
    reinstate,
    require_publication_without_replace,
    resume_staged,
    roll_back_promotion,
    rollback_of,
)
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.plex_repair_journal import (
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.path_limits import bounded_operation_name

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

Kind = Literal["duration_header", "flac_rebuild", "backup_replacement", "mp4_container"]
KINDS: Final[tuple[Kind, ...]] = (
    "duration_header",
    "flac_rebuild",
    "backup_replacement",
    "mp4_container",
)
MAX_PATHS: Final = 256
RECOVERY_NAMESPACE: Final = "audio-repair-recovery"
PREVIEW_OPERATIONS: Final[dict[str, str]] = {
    "duration_header": "audio.repair_duration_header.preview",
    "flac_rebuild": "audio.rebuild_flac.preview",
    "backup_replacement": "audio.replace_from_backup.preview",
    "mp4_container": "audio.repair_mp4_container.preview",
}
KIND_LABELS: Final[dict[str, str]] = {
    "duration_header": "Duration header repair",
    "flac_rebuild": "FLAC repair",
    "backup_replacement": "Audio from a backup copy",
    "mp4_container": "MP4 container repair",
}
_STAGE_MARKER: Final = "repair"
_UNDOABLE: Final = frozenset({"REPAIRED", "ORIGINAL_RECOVERED", "UNDO_FAILED"})


def _md5_state(path: Path, decoded: Any, *, reference: Path | None = None) -> str | None:
    """0.8.37 (part RP): for a FLAC file, whether its decoded samples (``decoded.md5``) match
    the MD5 signature in its STREAMINFO (``reference``'s, when given): "match", "mismatch", or
    None (not a FLAC, or no signature stored)."""

    if path.suffix.casefold() != ".flac":
        return None
    from beatneat.audio.quality_analysis import flac_md5

    expected = flac_md5(reference or path)
    if expected is None:
        return None
    return "match" if str(getattr(decoded, "md5", "")).casefold() == expected else "mismatch"


class StageError(Exception):
    """A staged repair was refused or failed its checks; nothing changed."""

    def __init__(self, message: str, *, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class _NeverCancelled:
    def is_cancelled(self) -> bool:
        return False


def own_snapshots(started: Mapping[str, Any]) -> set[tuple[int, int]]:
    """0.8.64: the (size, time) snapshots that are the original's own, from a journal's STARTED
    details: the file as the operation read it and, when journaled, the Library's record of it
    then (a file touched after its scan keeps its bytes but not its time)."""

    own: set[tuple[int, int]] = set()
    with contextlib.suppress(KeyError, TypeError, ValueError):
        own.add((int(started["size_bytes"]), int(started["modified_time_ns"])))
    recorded = started.get("recorded_snapshot")
    if isinstance(recorded, (list, tuple)) and len(recorded) == 2:
        with contextlib.suppress(TypeError, ValueError):
            own.add((int(recorded[0]), int(recorded[1])))
    return own


class AudioRepairOperations:
    """``audio.repair_duration_header.*``, ``audio.rebuild_flac.*``, ``audio.replace_from_backup.*``
    and ``audio.lossless_repairs.undo`` / ``.journal`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- shared ----------------------------------------------------------------------------------

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, AUDIO_REPAIR_SPEC)

    def _ffmpeg(self) -> str | None:
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        return resolve_ffmpeg(self._service._settings().ffmpeg_executable)

    def _backup(self) -> Path | None:
        directory = self._service._settings().backup_directory
        return Path(str(directory)).expanduser().resolve(strict=False) if directory else None

    def _paths(self, paths: Sequence[Path], operation: str) -> list[Path]:
        if not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"{operation} takes 1-{MAX_PATHS} paths.")
        records = self._service._inventory_records(
            [Path(path) for path in paths], maximum=MAX_PATHS
        )
        return [Path(record.path) for record in records]

    def _identity(self, path: Path) -> dict[str, Any]:
        identity = capture_source_identity(path)
        return {
            "size_bytes": identity.size_bytes,
            "modified_time_ns": identity.modified_time_ns,
            "sha256": identity.sha256_hex,
        }

    def _envelope(
        self,
        kind: Kind,
        items: list[dict[str, Any]],
        settings_bound: dict[str, Any],
        backup: Path | None,
        ffmpeg: str | None,
    ) -> dict[str, Any]:
        ready = [item for item in items if item["status"] == "ready"]
        capacity = None
        if ready and backup is not None:
            from beatneat.automation.serialization import jsonable

            capacity = jsonable(
                self._service._recovery_capacity(
                    backup,
                    planned_file_count=len(ready),
                    planned_bytes=sum(int(item["size_bytes"]) for item in ready),
                    reserve=False,
                )
            )
        return {
            "kind": kind,
            "items": items,
            "count": len(items),
            "ready_count": len(ready),
            "settings": settings_bound,
            "ffmpeg": bool(ffmpeg),
            "recovery_folder": None if backup is None else str(backup / RECOVERY_NAMESPACE),
            "recovery_capacity": capacity,
            "confirmation_id": _confirmation(kind, ready, settings_bound) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
        }

    def _prerequisites(self, item: dict[str, Any], backup: Path | None, ffmpeg: str | None) -> None:
        if item["status"] != "ready":
            return
        if backup is None:
            item.update(status="refused", reason="no_backup_directory")
        elif ffmpeg is None:
            item.update(status="refused", reason="ffmpeg_unavailable")

    # -- D1: the MP3 duration header ---------------------------------------------------------------

    def duration_header_preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each MP3's header problems and the planned header, bound into a confirmation id."""

        files = self._paths(paths, "audio.repair_duration_header")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        items = [self._duration_item(path) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
        settings = self._service._settings()
        bound = {"duration_header_handling": settings.duration_header_handling}
        return self._envelope("duration_header", items, bound, backup, ffmpeg)

    def _duration_item(self, path: Path, *, repair_checksums: bool = True) -> dict[str, Any]:
        from beatneat.audio import mpeg_header_repair as mhr

        item: dict[str, Any] = {"path": str(path), "kind": "duration_header"}
        if path.suffix.casefold() != ".mp3":
            return {**item, "status": "skipped", "reason": "not_an_mp3"}
        try:
            data = path.read_bytes()
            item.update(self._identity(path))
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        if len(data) != item["size_bytes"]:
            return {**item, "status": "refused", "reason": "changed_while_read"}
        layout = mhr.read_layout(data)
        if layout is None:
            return {**item, "status": "refused", "reason": "no_frame_stream"}
        reader = mhr.reader_view(data)
        diagnosis = mhr.diagnose(layout, reader, repair_checksums=repair_checksums)
        item.update(
            layout=layout.document(),
            reader_before=reader.document(),
            problems=list(diagnosis.problems),
            messages=diagnosis.messages(),
        )
        if diagnosis.refusal is not None:
            return {**item, "status": "refused", "reason": diagnosis.refusal}
        if not diagnosis.problems:
            return {**item, "status": "not_needed", "reason": "header_matches_audio"}
        try:
            rebuilt = mhr.rebuild(data, layout, repair_checksums=repair_checksums)
        except mhr.HeaderRepairError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        check = mhr.verify_rebuild(data, layout, rebuilt)
        item.update(plan=rebuilt.document(), reader_after=check["reader_after"])
        if not check["verified"]:
            return {**item, "status": "refused", "reason": "rebuild_unverified", "check": check}
        action = "repair_checksums" if rebuilt.header_action == "unchanged" else "rebuild_header"
        return {**item, "status": "ready", "action": action}

    def duration_header_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.duration_header_preview(paths)
        return self._execute(
            current, confirmation_id, self._stage_duration_header, is_cancelled, progress
        )

    def _stage_duration_header(
        self, path: Path, staged: Path, item: Mapping[str, Any]
    ) -> dict[str, Any]:
        from beatneat.audio import mpeg_header_repair as mhr
        from beatneat.audio import tag_preservation
        from beatneat.audio.decoded_audio import DecodeUnavailableError, decode_audio
        from beatneat.audio.id3_writer import ID3WriteError

        ffmpeg = self._ffmpeg()
        if ffmpeg is None:
            raise StageError("ffmpeg is not available.", code="ffmpeg_unavailable")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise StageError("The file changed after the preview.", code="source_changed")
        layout = mhr.read_layout(data)
        if layout is None:
            raise StageError("No confirmed run of MPEG frames was found.", code="no_frame_stream")
        channels = 1 if layout.channel_mode == 3 else 2
        try:
            before = decode_audio(
                path,
                ffmpeg=ffmpeg,
                sample_format="f32le",
                channels=channels,
                sample_rate=layout.sample_rate,
            )
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        if before.byte_count == 0:
            raise StageError("The file decodes to no audio.", code="no_audio")
        expected_checksums = int(item["plan"].get("mpeg_checksums_repaired") or 0)
        if expected_checksums and not before.clean:
            raise StageError(
                "The source must decode cleanly before its frame checksums can be repaired.",
                code="source_decode_failed",
                details={"decode_before": before.document()},
            )
        try:
            rebuilt = mhr.rebuild(
                data,
                layout,
                decoded_seconds=before.seconds,
                repair_checksums=bool(expected_checksums),
            )
        except mhr.HeaderRepairError as error:
            raise StageError(str(error), code=error.code) from error
        if rebuilt.mpeg_checksums_repaired != expected_checksums:
            raise StageError("The checksum work differs from the preview.", code="repair_changed")
        check = mhr.verify_rebuild(data, layout, rebuilt)
        if not check["verified"]:
            raise StageError(
                "The rebuilt header failed its checks.", code="verification_failed", details=check
            )
        _write_new(staged, rebuilt.data)
        try:
            after = decode_audio(
                staged,
                ffmpeg=ffmpeg,
                sample_format="f32le",
                channels=channels,
                sample_rate=layout.sample_rate,
                require_valid_frame_checksums=bool(expected_checksums),
            )
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        details: dict[str, Any] = {
            "plan": rebuilt.document(),
            "byte_checks": check["checks"],
            "reader_after": check["reader_after"],
            "decode_before": before.document(),
            "decode_after": after.document(),
        }
        if after.sha256 != before.sha256 or after.byte_count != before.byte_count:
            raise StageError(
                "The decoded audio would change; the header was not rewritten.",
                code="pcm_changed",
                details=details,
            )
        if expected_checksums and not after.clean:
            raise StageError(
                "The repaired file failed the decode with frame checks enabled.",
                code="checksum_decode_failed",
                details=details,
            )
        if after.error_lines > before.error_lines:
            raise StageError(
                "The rebuilt file decodes with more errors.", code="more_errors", details=details
            )
        scope = (
            frozenset({"key:ID3:TLEN"})
            if rebuilt.tlen_after_ms != rebuilt.tlen_before_ms
            else frozenset()
        )
        try:
            tag_preservation.require_preserved(
                tag_preservation.capture(path),
                tag_preservation.capture(staged, ".mp3"),
                tag_preservation.WriteScope(scope, "duration header"),
                label="repaired",
            )
        except ID3WriteError as error:
            raise StageError(
                str(error)[:300], code="tags_not_preserved", details=details
            ) from error
        details["pcm_identical"] = True
        if after.error_lines:
            details["note"] = (
                f"The audio itself still decodes with {after.error_lines} error line(s); the "
                "header repair never changes audio. A cleaner backup copy, if one exists, can "
                "replace it (audio.replace_from_backup)."
            )
        details["fingerprint_duration_seconds"] = round(after.seconds, 2)
        return details

    # -- D2: the FLAC rebuild ----------------------------------------------------------------------

    def flac_rebuild_preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each FLAC's structure, decode errors and dropped samples, bound into a confirmation."""

        files = self._paths(paths, "audio.rebuild_flac")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        items = [self._flac_item(path, ffmpeg) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
        settings = self._service._settings()
        bound = {"flac_compression_level": settings.flac_compression_level}
        return self._envelope("flac_rebuild", items, bound, backup, ffmpeg)

    def _flac_item(self, path: Path, ffmpeg: str | None) -> dict[str, Any]:
        from beatneat.audio.decoded_audio import DecodeUnavailableError
        from beatneat.audio.flac_rebuild import FlacRebuildError, inspect_flac_source

        item: dict[str, Any] = {"path": str(path), "kind": "flac_rebuild"}
        if path.suffix.casefold() != ".flac":
            return {**item, "status": "skipped", "reason": "not_a_flac"}
        if ffmpeg is None:
            return {**item, "status": "refused", "reason": "ffmpeg_unavailable"}
        try:
            item.update(self._identity(path))
            facts = inspect_flac_source(path, ffmpeg=ffmpeg)
        except FlacRebuildError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        except (DecodeUnavailableError, OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        item["facts"] = facts.document()
        if not facts.needs_rebuild:
            return {**item, "status": "not_needed", "reason": "frames_verify"}
        if facts.decode.sample_frames == 0:
            return {**item, "status": "refused", "reason": "no_audio"}
        item["plan"] = {
            "method": facts.method,
            "decoded_samples": facts.decode.sample_frames,
            "dropped_samples": facts.dropped_samples,
            "dropped_seconds": item["facts"]["dropped_seconds"],
            "streaminfo_md5_matches": facts.md5_matches,
            "message": _flac_plan_message(facts.method, facts.dropped_samples, item["facts"]),
        }
        return {**item, "status": "ready", "action": "rebuild_flac"}

    def flac_rebuild_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.flac_rebuild_preview(paths)
        return self._execute(current, confirmation_id, self._stage_flac, is_cancelled, progress)

    def _stage_flac(self, path: Path, staged: Path, item: Mapping[str, Any]) -> dict[str, Any]:
        from beatneat.audio.decoded_audio import DecodeUnavailableError
        from beatneat.audio.flac_rebuild import (
            FlacRebuildError,
            inspect_flac_source,
            rebuild_flac,
            repair_flac_metadata,
        )

        ffmpeg = self._ffmpeg()
        if ffmpeg is None:
            raise StageError("ffmpeg is not available.", code="ffmpeg_unavailable")
        try:
            facts = inspect_flac_source(path, ffmpeg=ffmpeg)
            if facts.decode.sha256 != item["facts"]["decode"]["sha256"]:
                raise StageError(
                    "The file decodes differently than in the preview.", code="source_changed"
                )
            if facts.method != item["plan"]["method"]:
                raise StageError(
                    "The file's layout changed after the preview.", code="source_changed"
                )
            if facts.method == "metadata_block_repair":
                result = repair_flac_metadata(path, staged, facts, ffmpeg=ffmpeg)
            else:
                result = rebuild_flac(
                    path,
                    staged,
                    facts,
                    ffmpeg=ffmpeg,
                    compression_level=int(self._service._settings().flac_compression_level),
                )
        except FlacRebuildError as error:
            raise StageError(str(error), code=error.code) from error
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        return {
            "method": facts.method,
            "rebuild": result.document(),
            "facts": facts.document(),
            "fingerprint_duration_seconds": round(result.decoded_samples / facts.sample_rate, 2),
        }

    # -- 0.8.63: the MP4 container's media-data size ---------------------------------------------

    def mp4_container_preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each MP4/M4A's media-data size against the bytes present, bound into a
        confirmation id."""

        files = self._paths(paths, "audio.repair_mp4_container")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        items = [self._mp4_container_item(path) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
        return self._envelope("mp4_container", items, {}, backup, ffmpeg)

    def _mp4_container_item(self, path: Path) -> dict[str, Any]:
        from beatneat.audio.media import MP4_MEDIA_SUFFIXES
        from beatneat.audio.mp4_container_repair import (
            Mp4ContainerRepairError,
            plan_media_size,
        )

        item: dict[str, Any] = {"path": str(path), "kind": "mp4_container"}
        if path.suffix.casefold() not in MP4_MEDIA_SUFFIXES:
            return {**item, "status": "skipped", "reason": "not_an_mp4"}
        try:
            item.update(self._identity(path))
            plan = plan_media_size(path)
        except Mp4ContainerRepairError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        if plan is None:
            return {**item, "status": "not_needed", "reason": "sizes_match"}
        if plan.file_bytes != item["size_bytes"]:
            return {**item, "status": "refused", "reason": "changed_while_read"}
        return {**item, "status": "ready", "action": "correct_media_size", "plan": plan.document()}

    def mp4_container_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.mp4_container_preview(paths)
        return self._execute(
            current, confirmation_id, self._stage_mp4_container, is_cancelled, progress
        )

    def _stage_mp4_container(
        self, path: Path, staged: Path, item: Mapping[str, Any]
    ) -> dict[str, Any]:
        from beatneat.audio.decoded_audio import DecodeUnavailableError
        from beatneat.audio.mp4_container_repair import (
            Mp4ContainerRepairError,
            plan_media_size,
            verify_corrected,
            write_corrected,
        )

        ffmpeg = self._ffmpeg()
        if ffmpeg is None:
            raise StageError("ffmpeg is not available.", code="ffmpeg_unavailable")
        if capture_source_identity(path).sha256_hex != item["sha256"]:
            raise StageError("The file changed after the preview.", code="source_changed")
        try:
            plan = plan_media_size(path)
            if plan is None or plan.document() != item["plan"]:
                raise StageError(
                    "The file's container differs from the preview.", code="source_changed"
                )
            before = self._decode_any(path, ffmpeg)
            if before.byte_count == 0:
                raise StageError("The file decodes to no audio.", code="no_audio")
            write_corrected(path, staged, plan)
            byte_checks = verify_corrected(path, staged, plan)
            after = self._decode_any(staged, ffmpeg)
        except Mp4ContainerRepairError as error:
            raise StageError(str(error), code=error.code) from error
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        details: dict[str, Any] = {
            "plan": plan.document(),
            "byte_checks": byte_checks,
            "decode_before": before.document(),
            "decode_after": after.document(),
        }
        if after.sha256 != before.sha256 or after.byte_count != before.byte_count:
            raise StageError(
                "The decoded audio would change; the size was not corrected.",
                code="pcm_changed",
                details=details,
            )
        if after.error_lines > before.error_lines:
            raise StageError(
                "The corrected file decodes with more errors.", code="more_errors", details=details
            )
        details["pcm_identical"] = True
        details["fingerprint_duration_seconds"] = round(after.seconds, 2)
        return details

    # -- D3: audio from a backup copy --------------------------------------------------------------

    def backup_preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each file's copies in the mirror folders, compared; the best copy is bound."""

        from beatneat.application.genre_repair import mirror_roots_of

        files = self._paths(paths, "audio.replace_from_backup")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        settings = self._service._settings()
        roots = mirror_roots_of(settings)
        items = [self._backup_item(path, roots, ffmpeg) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
        bound = {"genre_restore_mirror_roots": [root.text for root in roots]}
        result = self._envelope("backup_replacement", items, bound, backup, ffmpeg)
        if not roots:
            result["note"] = (
                "Set the backup mirror folders for each Library root in Settings on this computer."
            )
        return result

    def _decode_any(self, path: Path, ffmpeg: str) -> Any:
        from beatneat.audio.decoded_audio import decode_audio
        from beatneat.audio.media import inspect_media

        technical = inspect_media(path).technical
        channels = int(technical.channels or 2)
        rate = int(technical.sample_rate or 44_100)
        sample_format: Literal["f32le", "s16le", "s24le", "s32le"] = "f32le"
        if path.suffix.casefold() == ".flac":
            from beatneat.audio.flac_rebuild import sample_format_for
            from beatneat.audio.lossless_codec import read_flac_streaminfo

            try:
                info = read_flac_streaminfo(path)
                channels, rate = info.channels, info.sample_rate
                sample_format = sample_format_for(info.bits_per_sample)
            except Exception:
                sample_format = "s16le"
        return decode_audio(
            path, ffmpeg=ffmpeg, sample_format=sample_format, channels=channels, sample_rate=rate
        )

    def _backup_item(self, path: Path, roots: Sequence[Any], ffmpeg: str | None) -> dict[str, Any]:
        from beatneat.audio.backup_audio import (
            SAME_RECORDING_SECONDS,
            SUPPORTED_SUFFIXES,
            copy_candidates,
        )
        from beatneat.audio.decoded_audio import DecodeUnavailableError

        item: dict[str, Any] = {"path": str(path), "kind": "backup_replacement"}
        if path.suffix.casefold() not in SUPPORTED_SUFFIXES:
            return {**item, "status": "skipped", "reason": "unsupported_format"}
        if not roots:
            return {**item, "status": "refused", "reason": "no_mirror_folders"}
        if ffmpeg is None:
            return {**item, "status": "refused", "reason": "ffmpeg_unavailable"}
        try:
            item.update(self._identity(path))
            library = self._decode_any(path, ffmpeg)
        except (DecodeUnavailableError, OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        item["library_decode"] = library.document()
        # 0.8.37 (part RP): a FLAC whose samples no longer match its MD5 signature (the Full
        # decode check's damage) is replaced by a copy that matches its own, even when neither
        # decodes with an error.
        library_md5 = _md5_state(path, library)
        if library_md5 is not None:
            item["library_md5"] = library_md5
        compared: list[dict[str, Any]] = []
        for candidate in copy_candidates(str(path), roots):
            entry: dict[str, Any] = candidate.document()
            try:
                identity = capture_source_identity(candidate.path)
                entry.update(size_bytes=identity.size_bytes, sha256=identity.sha256_hex)
                if identity.sha256_hex == item["sha256"]:
                    entry.update(usable=False, reason="identical_to_library")
                    compared.append(entry)
                    continue
                decoded = self._decode_any(candidate.path, ffmpeg)
            except (DecodeUnavailableError, OSError, ValueError) as error:
                entry.update(usable=False, reason="unreadable", error=str(error)[:200])
                compared.append(entry)
                continue
            entry["decode"] = decoded.document()
            same_length = abs(decoded.seconds - library.seconds) <= SAME_RECORDING_SECONDS
            same = same_length or self._fingerprints_match(path, candidate.path)
            entry["same_recording"] = "length" if same_length else "fingerprint" if same else None
            copy_md5 = _md5_state(candidate.path, decoded)
            if copy_md5 is not None:
                entry["md5"] = copy_md5
            md5_cleaner = (
                library_md5 == "mismatch"
                and copy_md5 == "match"
                and decoded.error_lines <= library.error_lines
            )
            if not same:
                entry.update(usable=False, reason="other_recording")
            elif decoded.error_lines >= library.error_lines and not md5_cleaner:
                entry.update(usable=False, reason="not_cleaner")
            else:
                entry.update(usable=True)
            compared.append(entry)
        item["copies"] = compared
        usable = [entry for entry in compared if entry.get("usable")]
        if not compared:
            return {**item, "status": "not_needed", "reason": "no_copy_found"}
        if not usable:
            reasons = {str(entry.get("reason")) for entry in compared}
            reason = "copies_not_cleaner" if "not_cleaner" in reasons else sorted(reasons)[0]
            return {**item, "status": "not_needed", "reason": reason}
        best = min(
            usable,
            key=lambda entry: (
                0 if entry.get("md5") != "mismatch" else 1,
                int(entry["decode"]["error_lines"]),
                0 if entry["match"] == "same_path" else 1,
            ),
        )
        item["plan"] = {
            "copy": best["path"],
            "copy_sha256": best["sha256"],
            "match": best["match"],
            "same_recording": best["same_recording"],
            "errors_before": library.error_lines,
            "errors_after": best["decode"]["error_lines"],
            "md5_before": library_md5,
        }
        return {**item, "status": "ready", "action": "replace_audio"}

    def _fingerprints_match(self, left: Path, right: Path) -> bool:
        from beatneat.application.library_copies import fingerprints_match
        from beatneat.audio.fingerprint import ChromaprintAdapter

        adapter = ChromaprintAdapter(executable=self._service._settings().fingerprint_executable)
        try:
            first = adapter.fingerprint(left).fingerprint
            second = adapter.fingerprint(right).fingerprint
        except Exception:
            return False
        return fingerprints_match(first, second)

    def backup_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.backup_preview(paths)
        return self._execute(current, confirmation_id, self._stage_backup, is_cancelled, progress)

    def _stage_backup(self, path: Path, staged: Path, item: Mapping[str, Any]) -> dict[str, Any]:
        from beatneat.audio.backup_audio import BackupAudioError, build_replacement
        from beatneat.audio.decoded_audio import DecodeUnavailableError

        ffmpeg = self._ffmpeg()
        if ffmpeg is None:
            raise StageError("ffmpeg is not available.", code="ffmpeg_unavailable")
        plan = item["plan"]
        copy = Path(str(plan["copy"]))
        if capture_source_identity(copy).sha256_hex != plan["copy_sha256"]:
            raise StageError("The backup copy changed after the preview.", code="copy_changed")
        try:
            made = build_replacement(path, copy, staged)
            copy_decode = self._decode_any(copy, ffmpeg)
            result_decode = self._decode_any(staged, ffmpeg)
        except BackupAudioError as error:
            raise StageError(str(error), code=error.code) from error
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        details = {
            "copy": str(copy),
            "built": made,
            "decode_copy": copy_decode.document(),
            "decode_after": result_decode.document(),
            "errors_before": plan["errors_before"],
        }
        if result_decode.sha256 != copy_decode.sha256:
            raise StageError(
                "The new file does not decode to the copy's audio.",
                code="pcm_mismatch",
                details=details,
            )
        md5_repaired = (
            plan.get("md5_before") == "mismatch"
            and _md5_state(staged, result_decode, reference=copy) == "match"
            and result_decode.error_lines <= int(plan["errors_before"])
        )
        if md5_repaired:
            details["md5_after"] = "match"
        if result_decode.error_lines >= int(plan["errors_before"]) and not md5_repaired:
            raise StageError(
                "The new file does not decode with fewer errors.",
                code="not_cleaner",
                details=details,
            )
        details["fingerprint_duration_seconds"] = round(result_decode.seconds, 2)
        return details

    # -- the shared execute ------------------------------------------------------------------------

    def _execute(
        self,
        current: dict[str, Any],
        confirmation_id: str,
        stage: Callable[[Path, Path, Mapping[str, Any]], dict[str, Any]],
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> dict[str, Any]:
        kind = str(current["kind"])
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError(
                f"The confirmation does not match the current {KIND_LABELS[kind].lower()} preview."
            )
        backup = self._backup()
        if backup is None:  # narrowed: a ready item needs one
            raise ValueError("Choose a backup folder in Settings first.")
        ready = [item for item in current["items"] if item["status"] == "ready"]
        self._service._require_recovery_capacity(
            self._service._recovery_capacity(
                backup,
                planned_file_count=len(ready),
                planned_bytes=sum(int(item["size_bytes"]) for item in ready),
            )
        )
        run = uuid.uuid4().hex
        results: list[dict[str, Any]] = []
        for number, item in enumerate(ready, start=1):
            if is_cancelled is not None and is_cancelled():
                results.append({"path": item["path"], "state": "not_started", "cancelled": True})
                continue
            if progress is not None:
                progress(number - 1, len(ready), Path(item["path"]).name)
            started = time.monotonic()
            result = self.repair_one(kind, item, run=run, backup=backup, stage=stage)
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
            results.append(result)
        if progress is not None:
            progress(len(ready), len(ready), "done")
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        repaired = [str(result["path"]) for result in results if result["state"] == "REPAIRED"]
        return {
            "kind": kind,
            "run_id": run,
            "results": results,
            "counts": counts,
            "repaired_count": len(repaired),
            "failed_count": counts.get("FAILED", 0),
            # 0.8.63: originals kept in recovery because another file holds the name (Undo).
            "kept_in_recovery_count": counts.get("ORIGINAL_RECOVERED", 0),
            "not_ready": [item for item in current["items"] if item["status"] != "ready"],
            "journal": {
                "operation": "audio.lossless_repairs.journal",
                "arguments": {"run_id": run},
            },
            "undo": {"operation": "audio.lossless_repairs.undo", "arguments": {"run_id": run}},
            "next_step": (
                {
                    "operation": "plex.check.resync",
                    "arguments": {"paths": repaired},
                    "note": "Plex reads the repaired files' new length when it rescans them.",
                }
                if repaired
                else None
            ),
            "media_changed": bool(repaired),
        }

    def _append(
        self,
        entry: str,
        event: str,
        run: str,
        path: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._journal().append(NewJournalEvent(entry, event, run, path, message, details))

    def repair_one(
        self,
        kind: str,
        item: Mapping[str, Any],
        *,
        run: str,
        backup: Path,
        stage: Callable[[Path, Path, Mapping[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        """Stage, verify, recover the original, promote and register one file (see the module)."""

        entry = uuid.uuid4().hex
        path = Path(str(item["path"]))
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._service.session_factory, (path,))
        scope = str(item["path"])
        label = KIND_LABELS.get(kind, kind)
        self._append(
            entry,
            "STARTED",
            run,
            scope,
            f"{label} of {path.name}.",
            {
                "kind": kind,
                "path": scope,
                "size_bytes": item["size_bytes"],
                "modified_time_ns": item["modified_time_ns"],
                "sha256": item["sha256"],
                "plan": item.get("plan"),
                "recovery_root": str(backup / RECOVERY_NAMESPACE),
                # 0.8.64: the Library's own snapshot of the file (its decisions are bound to
                # it), so a put-back recognises the original's record even when the file was
                # touched after its scan.
                "recorded_snapshot": self.library_snapshot(path),
            },
        )
        staged = path.parent / bounded_operation_name(
            stem=path.stem,
            token=entry,
            marker=_STAGE_MARKER,
            suffix=path.suffix,
            parent=path.parent,
        )
        made = False
        try:
            if not _unchanged(path, item):
                raise StageError("The file changed after the preview.", code="source_changed")
            if staged.exists():
                raise StageError("The staging name is taken.", code="staging_exists")
            made = True
            details = stage(path, staged, item)
            staged_identity = capture_source_identity(staged)
        except (StageError, OSError, ValueError) as error:
            if made:
                staged.unlink(missing_ok=True)  # the staged copy made here, never the original
            code = error.code if isinstance(error, StageError) else "repair_failed"
            problem = f"{error}"[:500]
            extra = error.details if isinstance(error, StageError) else {}
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                f"The repair was refused; nothing changed: {problem}",
                {"code": code, **_bounded(extra)},
            )
            return {
                "path": scope,
                "repair_id": entry,
                "kind": kind,
                "state": "FAILED",
                "code": code,
                "error": problem,
                "details": extra,
            }
        # 0.8.63: where the original goes, and the bytes it must have, are journaled (durably)
        # before it leaves its name, so an interruption after that still finds it; the move's
        # intent check proves the copy is exactly that before the original is retired.
        bound = bound_recovery(backup, RECOVERY_NAMESPACE, entry, path)
        original_sha = str(item["sha256"])
        self._append(
            entry,
            "STAGED",
            run,
            scope,
            "The repaired file is written and verified beside the original.",
            {
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
                "staged_size_bytes": staged_identity.size_bytes,
                "recovery_path": str(bound),
                "recovery_sha256": original_sha,
                **_bounded(details),
            },
        )
        try:
            if not _unchanged(path, item):
                raise OSError("The file changed while it was repaired.")
            require_publication_without_replace(staged)
            recovery_path, digest = _move_to_managed_recovery(
                source=path,
                recovery_directory=backup,
                expected_size=int(item["size_bytes"]),
                expected_mtime_ns=int(item["modified_time_ns"]),
                recovery_namespace=RECOVERY_NAMESPACE,
                operation_id=entry,
                expected_sha256=original_sha,
                bind_intent=intent_check(bound, original_sha),
            )
        except Exception as error:
            staged.unlink(missing_ok=True)
            # 0.8.63: a failure after the original left its name never ends the entry with the
            # original only in recovery: it is put back from the journaled copy, or the entry
            # stays open (ORIGINAL_RECOVERED) for Undo when another file took the name.
            ended = journal_failed_move(
                self._append,
                entry=entry,
                run=run,
                scope=scope,
                error=error,
                path=path,
                bound=bound,
                sha256=original_sha,
                staged=staged,
                staged_sha256=staged_identity.sha256_hex,
            )
            return {
                "path": scope,
                "repair_id": entry,
                "kind": kind,
                "code": "recovery_failed",
                **ended,
            }
        self._append(
            entry,
            "ORIGINAL_RECOVERED",
            run,
            scope,
            "The original is in managed recovery (byte-verified).",
            {
                "recovery_path": str(recovery_path),
                "recovery_sha256": digest,
                "staged_path": str(staged),
                "staged_sha256": staged_identity.sha256_hex,
            },
        )
        try:
            # 0.8.63: atomically never over a file (POSIX rename would replace one that arrived
            # at the free name since the move).
            _publish_without_replace(staged, path)
            promoted = capture_source_identity(path)
            if promoted.sha256_hex != staged_identity.sha256_hex:
                raise OSError("The promoted file failed byte verification.")
        except Exception as error:
            rollback = roll_back_promotion(
                path,
                staged_identity.sha256_hex,
                recovery_path,
                original_sha,
                backup=backup,
                namespace=RECOVERY_NAMESPACE,
            )
            staged.unlink(missing_ok=True)
            failed = {
                "path": scope,
                "repair_id": entry,
                "kind": kind,
                "code": "promotion_failed",
                "restored": bool(rollback["restored"]),
                "recovery_path": str(recovery_path),
            }
            if not rollback["restored"]:
                # 0.8.63: the original is only in recovery, so the entry stays open at
                # ORIGINAL_RECOVERED: Undo puts it back once the name is free (FAILED is final).
                # 0.8.64: the journal says why (a second ORIGINAL_RECOVERED event).
                reason = journal_kept_after_promotion(
                    self._append,
                    entry=entry,
                    run=run,
                    scope=scope,
                    error=error,
                    recovery_path=recovery_path,
                    recovery_sha256=digest,
                    staged=staged,
                    staged_sha256=staged_identity.sha256_hex,
                    rollback=rollback,
                )
                return {
                    **failed,
                    "state": "ORIGINAL_RECOVERED",
                    "error": reason,
                    "detail": kept_after_promotion(recovery_path, error),
                    "rollback": rollback,
                }
            self._append(
                entry,
                "FAILED",
                run,
                scope,
                "The repaired file could not take the name; the original was restored: "
                + str(error)[:300],
                {"recovery_path": str(recovery_path), **rollback},
            )
            return {**failed, "state": "FAILED"}
        registration = self.register(
            path,
            previous=(int(item["size_bytes"]), int(item["modified_time_ns"])),
            fingerprint_duration=details.get("fingerprint_duration_seconds"),
        )
        self._append(
            entry,
            "REPAIRED",
            run,
            scope,
            f"{label} done; the original is in recovery.",
            {
                "sha256": promoted.sha256_hex,
                "size_bytes": promoted.size_bytes,
                "recovery_path": str(recovery_path),
                "original_sha256": item["sha256"],
                "registration": registration,
            },
        )
        return {
            "path": scope,
            "repair_id": entry,
            "kind": kind,
            "state": "REPAIRED",
            "recovery_path": str(recovery_path),
            "before_sha256": item["sha256"],
            "before_size_bytes": int(item["size_bytes"]),
            "after_sha256": promoted.sha256_hex,
            "after_size_bytes": promoted.size_bytes,
            "details": details,
            "registration": registration,
        }

    def register(
        self,
        path: Path,
        *,
        previous: tuple[int, int],
        fingerprint_duration: object = None,
    ) -> dict[str, Any]:
        """Project the repaired (or restored) file onto its inventory row and audit it again.

        The record, its evidence and its decisions stay: the identification runs bound to the
        previous size and time move to the new ones (as after a truncated-frame repair), the
        technical facts are read again and the fingerprint computed again (its length is what
        readers now report), then the integrity audit runs.
        """

        from beatneat.application.audio_integrity import AudioIntegrityAuditService
        from beatneat.audio.fingerprint import ChromaprintAdapter
        from beatneat.audio.media import inspect_media
        from beatneat.db.identification_repository import IdentificationWorkRepository
        from beatneat.db.repositories import InventoryRepository

        service = self._service
        outcome: dict[str, Any] = {}
        try:
            stat_result = path.stat()
            technical = inspect_media(path).technical
        except OSError as error:
            return {"error": f"{type(error).__name__}: {error}"[:300]}
        fingerprint: str | None = None
        fingerprint_seconds: float | None = None
        try:
            computed = ChromaprintAdapter(
                executable=service._settings().fingerprint_executable
            ).fingerprint(path)
            fingerprint, fingerprint_seconds = computed.fingerprint, computed.duration_seconds
            outcome["fingerprint"] = "done"
        except Exception as error:
            outcome["fingerprint"] = f"{type(error).__name__}: {error}"[:200]
            if isinstance(fingerprint_duration, (int, float)):
                outcome["fingerprint_duration"] = "decoded length"
        try:
            with service.session_factory.begin() as session:
                repository = InventoryRepository(session)
                record = repository.get_by_path(path)
                if record is None:
                    return {**outcome, "inventory": "not_in_inventory"}
                repository.project_artwork_source_identity(
                    path=path,
                    size_bytes=stat_result.st_size,
                    modified_time_ns=stat_result.st_mtime_ns,
                    status="ok",
                )
                if fingerprint is None and isinstance(fingerprint_duration, (int, float)):
                    stored = record.fingerprint
                    fingerprint = stored if isinstance(stored, str) and stored else None
                    fingerprint_seconds = float(fingerprint_duration) if fingerprint else None
                repository.project_repaired_audio_facts(
                    path=path,
                    duration_seconds=technical.duration_seconds,
                    header_duration_seconds=technical.header_duration_seconds,
                    bitrate=technical.bitrate,
                    sample_rate=technical.sample_rate,
                    channels=technical.channels,
                    fingerprint=fingerprint,
                    fingerprint_duration_seconds=fingerprint_seconds,
                )
                moved = IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
                    inventory_record_id=record.id,
                    previous_size_bytes=previous[0],
                    previous_modified_time_ns=previous[1],
                    size_bytes=stat_result.st_size,
                    modified_time_ns=stat_result.st_mtime_ns,
                )
            outcome.update(inventory="projected", identification_runs_moved=moved)
        except Exception as error:
            outcome["inventory"] = f"{type(error).__name__}: {error}"[:300]
            return outcome
        try:
            with service.session_factory() as session:
                refreshed = InventoryRepository(session).get_by_path(path)
            if refreshed is not None:
                batch = AudioIntegrityAuditService(service.session_factory).audit(
                    [refreshed], _NeverCancelled()
                )
                outcome["integrity_audit"] = (
                    "pass"
                    if batch.failed == 0 and batch.attention == 0
                    else "attention"
                    if batch.failed == 0
                    else "fail"
                )
        except Exception as error:
            outcome["integrity_audit"] = f"{type(error).__name__}: {error}"[:300]
        return outcome

    # -- undo and journal --------------------------------------------------------------------------

    def undo(
        self, *, repair_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Put repaired files back to their original bytes (see the module)."""

        journal = self._journal()
        if (not repair_ids) == (run_id is None):
            raise ValueError("Name repair_ids or a run_id.")
        entries: list[JournalEntry] = []
        if run_id is not None:
            validate_hex_id(run_id, "A run id")
            entries = list(journal.run_entries(run_id))
        else:
            for value in repair_ids or ():
                validate_hex_id(value, "A repair id")
                found = journal.entry(value)
                if found is not None:
                    entries.append(found)
        if not entries:
            raise ValueError("No such audio repair in the journal.")
        backup = self._backup()
        if backup is None:
            raise ValueError("Choose a backup folder in Settings first.")
        results: list[dict[str, Any]] = []
        for entry in entries:
            resumed = False
            if entry.state == "STAGED":
                try:
                    found = resume_staged(
                        entry, append=self._append, reload=journal.entry, noun="repair"
                    )
                except Exception as error:
                    results.append(
                        {
                            "repair_id": entry.entry_id,
                            "state": entry.state,
                            "error": f"{type(error).__name__}: {error}"[:500],
                            "journaled": False,
                        }
                    )
                    continue
                resumed, entry = found is not entry, found
            if entry.state not in _UNDOABLE:
                result: dict[str, Any] = {"repair_id": entry.entry_id, "state": entry.state}
                if resumed:
                    result.update(resumed=True, message=entry.message)
                results.append(result)
                continue
            forward = _forward(entry)
            try:
                details = self._undo_repair(entry, forward, backup)
            except Exception as error:
                problem = f"{type(error).__name__}: {error}"[:500]
                journaled = (entry.state, "UNDO_FAILED") in AUDIO_REPAIR_SPEC.transitions
                if journaled:
                    lead = (
                        "Undo failed"
                        if isinstance(error, RollbackIncomplete)
                        else "Undo failed; nothing more changed"
                    )
                    self._append(
                        entry.entry_id,
                        "UNDO_FAILED",
                        entry.run_id,
                        entry.scope,
                        f"{lead}: {problem}",
                        {"forward": forward, "problem": problem, **rollback_of(error)},
                    )
                results.append(
                    {
                        "repair_id": entry.entry_id,
                        "state": "UNDO_FAILED" if journaled else entry.state,
                        "error": problem,
                        **rollback_of(error),
                        "journaled": journaled,
                    }
                )
                continue
            if resumed:
                details["resumed"] = True
            try:
                self._append(
                    entry.entry_id,
                    "UNDONE",
                    entry.run_id,
                    entry.scope,
                    "The original file is back.",
                    details,
                )
            except Exception as error:
                # 0.8.64: the original is back and any copy parked: the result names them (so
                # they are counted) and says the Undo was not recorded. The entry stays open;
                # its next Undo finds the original in place and records it.
                results.append(
                    {
                        **details,
                        "repair_id": entry.entry_id,
                        "state": entry.state,
                        "message": "The original file is back, but its Undo could not be recorded.",
                        "error": f"{type(error).__name__}: {error}"[:500],
                        "journaled": False,
                        "restored": True,
                    }
                )
                continue
            results.append({"repair_id": entry.entry_id, "state": "UNDONE", **details})
        return {
            "results": results,
            "count": len(results),
            "undone_count": sum(1 for result in results if result["state"] == "UNDONE"),
            # 0.8.64: an original put back whose Undo could not be recorded changed media too.
            "media_changed": any(
                result["state"] == "UNDONE" or result.get("restored") for result in results
            ),
        }

    def _undo_repair(
        self, entry: JournalEntry, forward: Mapping[str, Any], backup: Path
    ) -> dict[str, Any]:
        path = Path(entry.scope)
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(self._service.session_factory, (path,))
        details = dict(forward["details"])
        recovery_path = Path(str(details["recovery_path"]))
        original_sha = str(entry.started["sha256"])
        repaired_sha = details.get("sha256") if forward["state"] == "REPAIRED" else None
        staged_sha = details.get("staged_sha256")
        displaced: SourceIdentity | None = None
        already_original = False
        previous: tuple[int, int] | None = None
        if path_present(path):
            current = capture_source_identity(path)
            if current.sha256_hex == original_sha:
                already_original = True
            elif current.sha256_hex in {repaired_sha, staged_sha} - {None}:
                previous = (current.size_bytes, current.modified_time_ns)
                displaced = current
            else:
                raise ValueError(
                    "The file changed after the repair (a later write?); undo that first, then "
                    "undo the repair."
                )
        # 0.8.63: the original is proven and staged beside the name before the repaired file
        # moves; a missing or different recovery copy changes nothing.
        moved: dict[str, Any] = {}
        if not already_original:
            parked = reinstate(
                path,
                recovery_path,
                original_sha,
                backup=backup,
                namespace=RECOVERY_NAMESPACE,
                displaced=displaced,
            )
            if parked is not None:
                moved = {"repaired_recovery_path": str(parked[0]), "repaired_sha256": parked[1]}
        staged = Path(str(details["staged_path"])) if details.get("staged_path") else None
        if forward["state"] == "ORIGINAL_RECOVERED" and staged is not None:
            # The original is back by now: a leftover that cannot move is named, not an error.
            moved.update(
                leftover_to_recovery(
                    staged, staged_sha, backup=backup, namespace=RECOVERY_NAMESPACE
                )
            )
        rescan = False
        if previous is None and not already_original:
            # 0.8.64 (T1010b): the name was empty (stopped before the repaired file took it):
            # the restored original is registered from the record's own snapshot, so its
            # decisions stay bound to it. A record of another file at the name is read again
            # instead: its decisions never carry over to the restored original.
            previous = self.recorded_snapshot(path, entry.started)
            rescan = previous is None
        try:
            if previous is not None:
                registration = self.register(path, previous=previous)
            elif rescan:
                registration = self.rescan(path)
            else:
                registration = {"inventory": "kept"}
        except Exception as error:
            # 0.8.64: the original is back: a registration that fails never makes the Undo look
            # failed (Activity says what is on disk).
            registration = {"error": f"{type(error).__name__}: {error}"[:300]}
        return {
            **moved,
            "restored_path": str(path),
            "restored_sha256": original_sha,
            "already_original": already_original,
            "registration": registration,
        }

    def recorded_snapshot(self, path: Path, started: Mapping[str, Any]) -> tuple[int, int] | None:
        """0.8.64 (T1010b): the (size, time) the Library records for ``path``, the snapshot its
        research and decisions are bound to, when it is the original's own (:func:`own_snapshots`
        of the journal's ``started``: the file as the repair read it, or the record as it was
        then). None: no record, or a record of another file (one put at the empty name and
        scanned meanwhile), whose decisions never belong to the restored original."""

        snapshot = self.library_snapshot(path)
        return snapshot if snapshot is not None and snapshot in own_snapshots(started) else None

    def library_snapshot(self, path: Path) -> tuple[int, int] | None:
        """0.8.64: the (size, time) the Library records for ``path`` (None: no record)."""

        from beatneat.db.repositories import InventoryRepository

        with self._service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
        return None if record is None else (int(record.size_bytes), int(record.modified_time_ns))

    def rescan(self, path: Path) -> dict[str, Any]:
        """0.8.64: read a restored original as a new file (its record belonged to another file):
        scan, audit and fingerprint it. The other file's decisions stop applying (the scan sends
        the record back to review)."""

        service = self._service
        outcome: dict[str, Any] = {"inventory": "scanned"}
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("scan", lambda: service.scan(selected_files=[path])),
            ("integrity_audit", lambda: service.integrity_audit([path])),
            ("fingerprint", lambda: service.fingerprint([path])),
        )
        for name, step in steps:
            try:
                step()
                outcome[name] = "done"
            except Exception as error:
                outcome[name] = f"{type(error).__name__}: {error}"[:300]
        return outcome

    def journal(self, *, run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        entries = self._journal().list_recent(limit=limit, run_id=run_id)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": self._journal().runs(limit=20),
            "interrupted": [
                entry.entry_id
                for entry in entries
                if entry.state in {"STARTED", "STAGED", "ORIGINAL_RECOVERED"}
            ],
        }

    # -- Full Auto: the duration header repaired just before a write -----------------------------

    def repair_duration_header_before_write(self, path: Path) -> dict[str, Any]:
        """One file's D1 repair for Full Auto (``duration_header_handling = repair``): the same
        preview checks, journal and verification as ``audio.repair_duration_header.execute``.
        Returns the result (``state`` ``REPAIRED`` with the before and after SHA-256 and size), or
        the preview item when it was not ready (``status`` ``not_needed`` / ``refused``)."""

        backup, ffmpeg = self._backup(), self._ffmpeg()
        item = self._duration_item(path, repair_checksums=False)
        self._prerequisites(item, backup, ffmpeg)
        if item["status"] != "ready" or backup is None:
            return item
        return self.repair_one(
            "duration_header",
            item,
            run=uuid.uuid4().hex,
            backup=backup,
            stage=self._stage_duration_header,
        )


def _flac_plan_message(method: str, dropped: int, facts: Mapping[str, Any]) -> str:
    if method == "metadata_block_repair":
        return (
            "A forgotten padding block sits between the tags and the first frame: the repair "
            "joins it to the tags (one flag changes). Every frame and tag stays byte for byte; "
            "nothing is re-encoded and no sample is lost."
        )
    if dropped == 0:
        return (
            "The file is encoded again with the same sample rate, bit depth and channels; every "
            "sample STREAMINFO declares decodes, and the new file holds them all."
        )
    return (
        f"The file is encoded again with the same sample rate, bit depth and channels. The "
        f"decoder already drops {dropped:,} sample(s) ({facts['dropped_seconds']} s); the new "
        "file holds every sample that decodes."
    )


def _write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _bounded(details: Mapping[str, Any]) -> dict[str, Any]:
    """Details small enough for one journal event (64 KB): long lists are cut."""

    text = json.dumps(details, default=str)
    if len(text) <= 48_000:
        return dict(details)
    return {"summary": text[:4_000], "truncated": True}


def _forward(entry: JournalEntry) -> dict[str, Any]:
    if entry.state == "UNDO_FAILED":
        forward = entry.outcome.get("forward")
        if isinstance(forward, Mapping):
            return dict(forward)
    return {"state": entry.state, "details": dict(entry.outcome)}


def _unchanged(path: Path, item: Mapping[str, Any]) -> bool:
    try:
        current = capture_source_identity(path)
    except (OSError, ValueError):
        return False
    return current.size_bytes == int(item["size_bytes"]) and current.sha256_hex == item["sha256"]


def _confirmation(kind: str, items: Sequence[Mapping[str, Any]], bound: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {
            "kind": kind,
            "settings": dict(bound),
            "items": [
                {
                    "path": item["path"],
                    "sha256": item["sha256"],
                    "size_bytes": item["size_bytes"],
                    "modified_time_ns": item["modified_time_ns"],
                    "action": item.get("action"),
                    "plan": item.get("plan"),
                }
                for item in items
            ],
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "KINDS",
    "KIND_LABELS",
    "MAX_PATHS",
    "PREVIEW_OPERATIONS",
    "RECOVERY_NAMESPACE",
    "AudioRepairOperations",
    "StageError",
]

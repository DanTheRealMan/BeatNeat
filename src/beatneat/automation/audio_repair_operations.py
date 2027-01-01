"""Lossless audio repairs: the MP3 duration header, the FLAC rebuild and audio from a backup copy.

0.8.x, part D. Example: a genre repair refused 35 files as damaged; the comparison with the
two library backups showed three things this module repairs,
each as a preview (read-only, bound into a ``confirmation_id``), an execute (an operation run that
stops between files) and the shared journal and Undo:

* ``audio.repair_duration_header.*`` (D1): an MP3 whose header gives readers a wrong length, bit
  rate or sample rate while its frames are complete gets a correct Xing/Info header
  (``audio/mpeg_header_repair``). Manual repairs can also replace an unusable VBRI frame, drop
  one skipped first frame, remove listed zero gaps or fix frame checksums. Playable frames stay
  byte for byte apart from listed checksums. The decoded PCM must be identical. Header repairs
  may correct an existing TLEN frame. Every other tag stays.
* ``audio.rebuild_flac.*`` (D2): a FLAC whose frames don't verify is decoded and encoded again with
  the same rate, depth and channels (``audio/flac_rebuild``), keeping its Vorbis comments and
  pictures; the preview says how many samples the decoder already dropped. Never automatic. 0.9.10:
  a file whose own checksum does not confirm its audio waits for the person's choice.
* ``audio.replace_from_backup.*`` (D3): a file a copy in a ``genre_restore_mirror_roots`` folder
  holds better (the same recording: the same sound and not shorter, and fewer
  decode errors) gets the copy's audio under its own tags (``audio/backup_audio``). Never automatic.
* ``audio.repair_mp4_container.*`` (0.8.63): an MP4/M4A whose media-data (``mdat``) size counts
  more than the file holds while every audio sample the sample tables list lies inside it (audio
  taken out of a video download keeps the video's size) gets the size that is present
  (``audio/mp4_container_repair``): only that size field changes, every other byte (each sample,
  tag and the cover) is checked equal, and the decoded PCM is hashed before and after and must be
  identical. A file whose samples run past its end (a truncated copy) is refused.

The steps of the write, what happens after a stop, and Undo are the same for every repair:
``automation/media_repairs``. This journal is ``audio_repair_events``, and the originals are in
``<backup folder>/audio-repair-recovery``.

Afterwards the inventory row keeps its record, evidence and decisions (the identification runs move
to the new size and time), its technical facts and fingerprint are read again, and the file is
audited again (:meth:`AudioRepairOperations.register`).

0.9.1: trimming a song's start and end (``automation/audio_trim_operations``) is one more kind of
entry, ``edge_trim``, of this transaction and journal.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.audio_trim import done_message
from beatneat.application.filename_playlist_recovery import guard_rename_paths
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.automation.media_repairs import (
    MediaRepairs,
    Progress,
    Snapshot,
    bounded,
    spelled,
    unchanged,
)
from beatneat.automation.recovery_transaction import discard, hidden_name, not_registered, words
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import normalize_path
from beatneat.db.trimmed_audio import (
    TrimmedAudio,
    before_trim,
    follow_audio,
    put_back_outdated,
)
from beatneat.media_reads import read_song_bytes

if TYPE_CHECKING:
    from beatneat.audio.flac_rebuild import FlacSourceFacts

Kind = Literal[
    "duration_header", "flac_rebuild", "backup_replacement", "mp4_container", "edge_trim"
]
KINDS: Final[tuple[Kind, ...]] = (
    "duration_header",
    "flac_rebuild",
    "backup_replacement",
    "mp4_container",
    "edge_trim",
)
MAX_PATHS: Final = 256
RECOVERY_NAMESPACE: Final = "audio-repair-recovery"
PREVIEW_OPERATIONS: Final[dict[str, str]] = {
    "duration_header": "audio.repair_duration_header.preview",
    "flac_rebuild": "audio.rebuild_flac.preview",
    "backup_replacement": "audio.replace_from_backup.preview",
    "mp4_container": "audio.repair_mp4_container.preview",
    "edge_trim": "audio.trim.preview",
}
KIND_LABELS: Final[dict[str, str]] = {
    "duration_header": "Duration header repair",
    "flac_rebuild": "FLAC repair",
    "backup_replacement": "Audio from a backup copy",
    "mp4_container": "MP4 container repair",
    "edge_trim": "Trim of the start and end",
}
# The repairs after which the file plays other audio (``db/trimmed_audio``).
_OTHER_AUDIO: Final = frozenset({"backup_replacement", "edge_trim"})
type Stage = Callable[[Path, Path, Mapping[str, Any]], dict[str, Any]]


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


class AudioRepairOperations(MediaRepairs):
    """``audio.repair_duration_header.*``, ``audio.rebuild_flac.*``, ``audio.replace_from_backup.*``
    and ``audio.lossless_repairs.undo`` / ``.journal`` (see the module)."""

    SPEC = AUDIO_REPAIR_SPEC
    NAMESPACE = RECOVERY_NAMESPACE
    OPERATION = "audio.lossless_repairs"
    WHAT = "audio repair"
    STAGE = "repair"
    BOUND = ("kind", "action", "plan")
    PARKED = ("repaired_recovery_path", "repaired_sha256")

    def _settle_from_journal(self, entry: JournalEntry, *, asked: bool = False) -> dict[str, Any]:
        from beatneat.automation import hidden_repair

        if entry.started.get("kind") == hidden_repair.KIND:
            return hidden_repair.settle(self, entry)
        return super()._settle_from_journal(entry, asked=asked)

    def _undo_copies(self, entry: JournalEntry) -> bool:
        from beatneat.automation import hidden_repair

        return entry.started.get("kind") != hidden_repair.KIND

    def _undo_done(self, entry: JournalEntry, backup: Path | None) -> dict[str, Any]:
        from beatneat.automation import hidden_repair

        if entry.started.get("kind") == hidden_repair.KIND:
            return hidden_repair.undo(self, entry)
        return super()._undo_done(entry, backup)

    # -- shared ----------------------------------------------------------------------------------

    def _paths(self, paths: Sequence[Path], operation: str) -> list[Path]:
        if not paths:
            raise ValueError(f"{operation} requires at least one path.")
        records = self._service._inventory_records([Path(path) for path in paths], maximum=None)
        return [Path(record.path) for record in records]

    def _identity(self, path: Path) -> dict[str, Any]:
        identity = capture_source_identity(path)
        return {
            "size_bytes": identity.size_bytes,
            "modified_time_ns": identity.modified_time_ns,
            "sha256": identity.sha256_hex,
        }

    def _previewed(
        self,
        kind: Kind,
        items: list[dict[str, Any]],
        settings: dict[str, Any],
        backup: Path | None,
        ffmpeg: str | None,
    ) -> dict[str, Any]:
        return {
            "kind": kind,
            "ffmpeg": bool(ffmpeg),
            **self._envelope(items, settings, backup),
        }

    def _prerequisites(self, item: dict[str, Any], backup: Path | None, ffmpeg: str | None) -> None:
        if item["status"] != "ready":
            return
        if backup is None:
            item.update(status="refused", reason="no_backup_directory")
        elif ffmpeg is None:
            item.update(status="refused", reason="ffmpeg_unavailable")

    # -- D1: the MP3 duration header ---------------------------------------------------------------

    def duration_header_preview(
        self,
        paths: Sequence[Path],
        *,
        manual: bool = False,
        accept_uncertain_gaps: Sequence[Path] = (),
    ) -> dict[str, Any]:
        """Each MP3's header problems and the planned header, bound into a confirmation id."""

        files = self._paths(paths, "audio.repair_duration_header")
        chosen = set(accept_uncertain_gaps)
        if chosen and (
            not manual or len(chosen) != len(accept_uncertain_gaps) or not chosen.issubset(files)
        ):
            raise ValueError("Choose each selected file with uncertain length only once.")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        items = [self._duration_item(path, manual=manual) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
            if item["status"] == "ready" and item["plan"].get("length_evidence") == "unknown":
                path = Path(item["path"])
                if path in chosen:
                    chosen.remove(path)
                else:
                    item.update(status="needs_choice", reason="may_be_missing_audio")
        if chosen:
            raise ValueError("The selected gaps have changed. Preview the files again.")
        settings = self._service._settings()
        bound = {"duration_header_handling": settings.duration_header_handling}
        return self._previewed("duration_header", items, bound, backup, ffmpeg)

    def _duration_item(
        self, path: Path, *, repair_checksums: bool = True, manual: bool = False
    ) -> dict[str, Any]:
        from beatneat.audio import mpeg_header_repair as mhr

        item: dict[str, Any] = {"path": str(path), "kind": "duration_header"}
        if path.suffix.casefold() != ".mp3":
            return {**item, "status": "skipped", "reason": "not_an_mp3"}
        try:
            data = read_song_bytes(path)
            item.update(self._identity(path))
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": words(error)}
        if len(data) != item["size_bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            return {**item, "status": "refused", "reason": "changed_while_read"}
        layout = mhr.read_layout(data, retain_zero_gaps=not manual)
        if layout is None:
            return {**item, "status": "refused", "reason": "no_frame_stream"}
        reader = mhr.reader_view(data)
        diagnosis = mhr.diagnose(layout, reader, repair_checksums=repair_checksums)
        item.update(
            layout=layout.document(),
            reader_before=reader.document(),
            problems=list(diagnosis.problems),
            messages=[hit.message() for hit in layout.damage] + diagnosis.messages(),
        )
        if diagnosis.refusal is not None:
            return {**item, "status": "refused", "reason": diagnosis.refusal}
        if layout.manual_repair and not manual:
            reason, action = {
                "drop_leading_frame": ("leading_audio_unverified", "check the first frame"),
                "replace_vbri": ("vbri_layout", "preview replacing the damaged VBRI header"),
                "remove_zero_gaps": ("damaged_audio_frames", "review the zero bytes"),
            }[layout.manual_repair]
            hint = f"Use Repair duration header to {action}."
            return {
                **item,
                "status": "refused",
                "reason": reason,
                "manual_hint": hint,
                "error": hint,
            }
        if not diagnosis.problems:
            reason = "long_length_tag_kept" if diagnosis.length_message else "header_matches_audio"
            return {**item, "status": "not_needed", "reason": reason}
        # A length tag can change even in an ordinary header repair. Use exactly
        # the decoded time that staging will use to calculate the new TLEN value.
        before = None
        if (layout.manual_repair or layout.tlen) and (ffmpeg := self._ffmpeg()):
            from beatneat.audio.decoded_audio import DecodeUnavailableError, decode_audio

            channels = 1 if layout.channel_mode == 3 else 2
            leading = layout.manual_repair == "drop_leading_frame"
            try:
                before = decode_audio(
                    path,
                    ffmpeg=ffmpeg,
                    sample_format="f32le",
                    channels=channels,
                    sample_rate=layout.sample_rate,
                    local_audio_only=True,
                )
                kept = (
                    decode_audio(
                        path,
                        ffmpeg=ffmpeg,
                        sample_format="f32le",
                        channels=channels,
                        sample_rate=layout.sample_rate,
                        local_audio_only=True,
                        skip_initial_bytes=layout.frames_start,
                    )
                    if leading
                    else before
                )
            except DecodeUnavailableError:
                return {**item, "status": "refused", "reason": "decode_unavailable"}
            if layout.manual_repair and (
                not before.clean
                or not kept.clean
                or before.byte_count != layout.decoded_samples * channels * 4
                or before.byte_count != kept.byte_count
                or before.sha256 != kept.sha256
            ):
                reason = "leading_audio_unverified" if leading else "decode_length_unverified"
                item["messages"].append(mhr.REFUSAL_TEXT[reason])
                return {**item, "status": "refused", "reason": reason}
        try:
            rebuilt = mhr.rebuild(
                data,
                layout,
                repair_checksums=repair_checksums,
                decoded_seconds=before.seconds if before is not None else None,
            )
        except mhr.HeaderRepairError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        check = mhr.verify_rebuild(data, layout, rebuilt)
        if rebuilt.tlen_warning:
            # Prefer the exact decoded time to the initial frame estimate.
            if diagnosis.length_message:
                item["messages"].remove(diagnosis.length_message)
            item["messages"].append(rebuilt.tlen_warning)
        if rebuilt.other_audio_seconds:
            item["messages"].append(
                f"The file holds about {rebuilt.other_audio_seconds} seconds of audio in another "
                "format, which the header would not count."
            )
            if not manual:
                # Nobody is asked here: the song keeps its header.
                return {**item, "status": "refused", "reason": "header_claims_shorter_stream"}
        item.update(plan=rebuilt.document(), reader_after=check["reader_after"])
        if not check["verified"]:
            return {**item, "status": "refused", "reason": "rebuild_unverified", "check": check}
        if layout.manual_repair and before is not None:
            item["plan"]["pcm_sha256"] = before.sha256
        action = layout.manual_repair or (
            "repair_checksums" if rebuilt.header_action == "unchanged" else "rebuild_header"
        )
        return {**item, "status": "ready", "action": action}

    def duration_header_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        manual: bool = False,
        accept_uncertain_gaps: Sequence[Path] = (),
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.duration_header_preview(
            paths, manual=manual, accept_uncertain_gaps=accept_uncertain_gaps
        )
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
        data = read_song_bytes(path)
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise StageError("The file changed after the preview.", code="source_changed")
        layout = mhr.read_layout(data, retain_zero_gaps=not item["plan"].get("manual_repair"))
        if layout is None:
            raise StageError("No confirmed run of MPEG frames was found.", code="no_frame_stream")
        if layout.manual_repair != item["plan"].get("manual_repair"):
            raise StageError("The repair differs from the preview.", code="repair_changed")
        channels = 1 if layout.channel_mode == 3 else 2
        try:
            before = decode_audio(
                path,
                ffmpeg=ffmpeg,
                sample_format="f32le",
                channels=channels,
                sample_rate=layout.sample_rate,
                local_audio_only=True,
            )
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        if before.byte_count == 0:
            raise StageError("The file decodes to no audio.", code="no_audio")
        if layout.manual_repair and (
            item["plan"].get("pcm_sha256") != before.sha256
            or before.byte_count != layout.decoded_samples * channels * 4
        ):
            raise StageError("The audio differs from the preview.", code="repair_changed")
        expected_checksums = int(item["plan"].get("mpeg_checksums_repaired") or 0)
        if (expected_checksums or layout.manual_repair) and not before.clean:
            raise StageError(
                "The source must decode cleanly before this repair.",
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
        plan = rebuilt.document()
        if layout.manual_repair:
            plan["pcm_sha256"] = before.sha256
        if item["plan"] != plan:
            raise StageError("The repair differs from the preview.", code="repair_changed")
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
                local_audio_only=True,
            )
        except DecodeUnavailableError as error:
            raise StageError(str(error), code="decode_unavailable") from error
        details: dict[str, Any] = {
            "plan": rebuilt.document(),
            "rebuilt_sha256": hashlib.sha256(rebuilt.data).hexdigest(),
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
        if layout.manual_repair and not after.clean:
            raise StageError(
                "The repaired file did not decode cleanly. Nothing changed.",
                code="decode_failed",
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

    def flac_rebuild_preview(
        self, paths: Sequence[Path], *, accept_possible_loss: Sequence[Path] = ()
    ) -> dict[str, Any]:
        """Each FLAC's structure, decode errors and dropped samples, bound into a confirmation.
        0.9.10: a file that may lose audio waits until ``accept_possible_loss`` names it."""

        files = self._paths(paths, "audio.rebuild_flac")
        chosen = accepted_paths(accept_possible_loss, files)
        backup, ffmpeg = self._backup(), self._ffmpeg()
        items = [self._flac_item(path, ffmpeg) for path in files]
        for item in items:
            self._prerequisites(item, backup, ffmpeg)
            accepted = normalize_path(Path(item["path"])) in chosen
            if item["status"] == "ready" and flac_may_lose_audio(item["plan"]):
                item["may_lose_audio"] = True
                if not accepted:
                    item.update(status="needs_choice", reason="may_lose_audio")
            elif accepted and item["status"] != "not_needed":
                raise ValueError(
                    "The songs with possible audio loss have changed. Preview the songs again."
                )
        settings = self._service._settings()
        bound = {"flac_compression_level": settings.flac_compression_level}
        return self._previewed("flac_rebuild", items, bound, backup, ffmpeg)

    def _flac_item(self, path: Path, ffmpeg: str | None) -> dict[str, Any]:
        from beatneat.audio.decoded_audio import DecodeUnavailableError
        from beatneat.audio.flac_rebuild import (
            FlacRebuildError,
            carried_blocks,
            frames_pass,
            inspect_flac_source,
        )

        item: dict[str, Any] = {"path": str(path), "kind": "flac_rebuild"}
        if path.suffix.casefold() != ".flac":
            return {**item, "status": "skipped", "reason": "not_a_flac"}
        if ffmpeg is None:
            return {**item, "status": "refused", "reason": "ffmpeg_unavailable"}
        try:
            item.update(self._identity(path))
            facts = inspect_flac_source(path, ffmpeg=ffmpeg)
            whole = facts.needs_rebuild or frames_pass(path, facts, ffmpeg=ffmpeg)
        except FlacRebuildError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        except (DecodeUnavailableError, OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": words(error)}
        item["facts"] = facts.document()
        if not whole:
            return {**item, "status": "refused", "reason": "damaged_audio_frames"}
        if not facts.needs_rebuild:
            return {**item, "status": "not_needed", "reason": "frames_verify"}
        if facts.decode.sample_frames == 0:
            return {**item, "status": "refused", "reason": "no_audio"}
        try:
            carried_blocks(path)  # 0.9.1: the preview refuses tags that the new file cannot get
        except FlacRebuildError as error:
            return {**item, "status": "refused", "reason": error.code, "error": str(error)}
        item["plan"] = {
            "method": facts.method,
            "decoded_samples": facts.decode.sample_frames,
            "dropped_samples": facts.dropped_samples,
            "dropped_seconds": item["facts"]["dropped_seconds"],
            "streaminfo_md5_matches": facts.md5_matches,
            "message": _flac_plan_message(facts),
        }
        return {**item, "status": "ready", "action": "rebuild_flac"}

    def flac_rebuild_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        accept_possible_loss: Sequence[Path] = (),
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        current = self.flac_rebuild_preview(paths, accept_possible_loss=accept_possible_loss)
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
        return self._previewed("mp4_container", items, {}, backup, ffmpeg)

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
            return {**item, "status": "refused", "reason": "unreadable", "error": words(error)}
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

    def backup_preview(
        self,
        paths: Sequence[Path],
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Each file's copies in the mirror folders, compared; the best copy is bound.

        0.9.9: every file and its copies are decoded whole, so it counts the files and stops
        between two of them; a stopped comparison has nothing to confirm."""

        from beatneat.application.genre_repair import mirror_roots_of

        files = self._paths(paths, "audio.replace_from_backup")
        backup, ffmpeg = self._backup(), self._ffmpeg()
        settings = self._service._settings()
        roots = mirror_roots_of(settings)
        items: list[dict[str, Any]] = []
        for number, path in enumerate(files):
            if progress is not None:
                progress(number, len(files), path.name)
            if is_cancelled is not None and is_cancelled():
                return {
                    "kind": "backup_replacement",
                    "ffmpeg": bool(ffmpeg),
                    "items": items,
                    "confirmation_id": None,
                    "cancelled": True,
                }
            item = self._backup_item(path, roots, ffmpeg)
            self._prerequisites(item, backup, ffmpeg)
            items.append(item)
        if progress is not None:
            progress(len(files), len(files), "done")
        bound = {"genre_restore_mirror_roots": [root.text for root in roots]}
        result = self._previewed("backup_replacement", items, bound, backup, ffmpeg)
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
            return {**item, "status": "refused", "reason": "unreadable", "error": words(error)}
        item["library_decode"] = library.document()
        # 0.8.37 (part RP): a FLAC whose samples no longer match its MD5 signature (the Full
        # decode check's damage) is replaced by a copy that matches its own, even when neither
        # decodes with an error.
        library_md5 = _md5_state(path, library)
        if library_md5 is not None:
            item["library_md5"] = library_md5
        compared: list[dict[str, Any]] = []
        same_sound = self._same_sound(path, ffmpeg)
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
                entry.update(usable=False, reason="unreadable", error=words(error))
                compared.append(entry)
                continue
            entry["decode"] = decoded.document()
            longer = decoded.seconds - library.seconds
            copy_md5 = _md5_state(candidate.path, decoded)
            if copy_md5 is not None:
                entry["md5"] = copy_md5
            md5_cleaner = (
                library_md5 == "mismatch"
                and copy_md5 == "match"
                and decoded.error_lines <= library.error_lines
            )
            cleaner = decoded.error_lines < library.error_lines or md5_cleaner
            # 0.9.8: an equal length proves nothing (another song can be as long), and a copy
            # that ends sooner is cut short. Only matching sound makes it the same recording.
            entry["same_recording"] = None
            if longer < -SAME_RECORDING_SECONDS:
                entry.update(usable=False, reason="shorter_copy")
            elif not cleaner and longer <= SAME_RECORDING_SECONDS:
                entry.update(usable=False, reason="not_cleaner")
            elif (same := same_sound(candidate.path)) is None:
                entry.update(usable=False, reason="not_proven")
            elif not same:
                entry.update(usable=False, reason="other_recording")
            else:
                entry["same_recording"] = same
                if cleaner:
                    entry.update(usable=True)
                else:
                    entry.update(usable=False, reason="not_cleaner")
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

    def _same_sound(self, path: Path, ffmpeg: str) -> Callable[[Path], str | None]:
        """What proves that a copy is the recording of ``path``: ``encoding`` (this very file from
        before the damage), ``fingerprint``, an empty text (another recording), or None when it
        cannot be told (no fingerprint program, or too little audio). A damaged file that the
        program cannot read is fingerprinted from its error-tolerant decode."""

        from beatneat.application.library_copies import fingerprints_match
        from beatneat.audio.backup_audio import same_encoding
        from beatneat.audio.fingerprint import (
            ChromaprintAdapter,
            FingerprintGenerationError,
            FingerprintToolMissing,
        )

        adapter = ChromaprintAdapter(
            executable=self._service._settings().fingerprint_executable,
            decode_fallback=True,
            ffmpeg_executable=ffmpeg,
        )
        own: list[str | None] = []

        def printed(file: Path) -> str | None:
            try:
                return adapter.fingerprint(file).fingerprint
            except FingerprintToolMissing:
                return None
            except (FingerprintGenerationError, OSError, ValueError):
                pass
            try:
                return adapter.fingerprint_decoded(file).fingerprint
            except (FingerprintGenerationError, OSError, ValueError):
                return None

        def compare(copy: Path) -> str | None:
            if same_encoding(path, copy):
                return "encoding"
            if not own:
                own.append(printed(path))
            other = printed(copy) if own[0] else None
            if not own[0] or not other:
                return None
            return "fingerprint" if fingerprints_match(own[0], other) else ""

        return compare

    def backup_execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """The copies are compared again before the first write: that, too, counts the files and
        stops between two of them (0.9.9). Cancelled there, no file was started."""

        current = self.backup_preview(paths, is_cancelled=is_cancelled, progress=progress)
        if current.get("cancelled"):
            files = self._paths(paths, "audio.replace_from_backup")
            nothing = self._outcome(None, [self._not_started(path) for path in files], [])
            return {"kind": "backup_replacement", **nothing, "cancelled": True}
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
        stage: Stage,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> dict[str, Any]:
        kind = str(current["kind"])
        done = self._execute_confirmed(
            current,
            confirmation_id,
            lambda item, run, backup: self.repair_one(
                kind,
                {**item, "selection_id": run} if len(current["items"]) > 1 else item,
                run=run,
                backup=backup,
                stage=stage,
            ),
            is_cancelled,
            progress,
        )
        return {"kind": kind, **done}

    def repair_one(
        self, kind: str, item: Mapping[str, Any], *, run: str, backup: Path, stage: Stage
    ) -> dict[str, Any]:
        """Make and verify one repaired file and put it in the song's place."""

        return self._alone(item, lambda: self._repair(kind, item, run, backup, stage))

    def _repair(
        self, kind: str, item: Mapping[str, Any], run: str, backup: Path, stage: Stage
    ) -> dict[str, Any]:
        path = Path(str(item["path"]))
        factory = self._service.session_factory
        guard_rename_paths(factory, (path,))
        before = before_trim(factory, path)
        with self._working(
            item,
            run=run,
            backup=backup,
            message=f"{KIND_LABELS.get(kind, kind)} of {path.name}.",
            kind=kind,
            plan=item.get("plan"),
            **({"selection_id": run} if item.get("selection_id") == run else {}),
            **({"library_before": before} if before else {}),
        ) as entry:
            named = {"path": entry.scope, "repair_id": entry.entry_id, "kind": kind}
            place = spelled(path)
            staged = hidden_name(place, entry.entry_id, self.STAGE)
            made = False
            try:
                if not unchanged(place, item):
                    raise StageError("The file changed after the preview.", code="source_changed")
                if staged.exists():
                    raise StageError("The staging name is taken.", code="staging_exists")
                made = True
                details = stage(place, staged, item)
                new = capture_source_identity(staged)
                # Bind the staged file to the bytes whose frames and tags were verified.
                # A second writer could have changed it while the decoder was finishing.
                if kind == "duration_header" and details.get("rebuilt_sha256") != new.sha256_hex:
                    raise StageError(
                        "The staged MP3 changed during verification. Nothing changed in the "
                        "library.",
                        code="stage_changed",
                    )
            except (StageError, OSError, ValueError) as error:
                left: list[dict[str, Any]] = []
                discard(staged if made else None, None, left)  # the copy made here
                code = error.code if isinstance(error, StageError) else "repair_failed"
                extra = error.details if isinstance(error, StageError) else {}
                told = {**bounded(extra), "left_behind": left}
                refused = self._refused(entry, words(error), code, **told)
                return {**named, **refused, "details": extra}
            result = self._swap_in(
                entry,
                backup=backup,
                place=place,
                staged=staged,
                made=new,
                message="The repaired file is written and verified beside the original.",
                details=bounded(details),
            )
            return {**result, "kind": kind, "details": details}

    # -- the Library -----------------------------------------------------------------------------

    def _noun(self, started: Mapping[str, Any]) -> str:
        return "trim" if started.get("kind") == "edge_trim" else "repair"

    def _done(
        self, started: Mapping[str, Any], staged: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        kind = str(started.get("kind"))
        if kind == "edge_trim":
            return done_message(started.get("plan")), {}
        return f"{KIND_LABELS.get(kind, kind)} done; the original is in the backup folder.", {}

    def _follow(
        self, started: Mapping[str, Any], staged: Mapping[str, Any], place: Path
    ) -> dict[str, Any]:
        return self.register(
            place,
            previous=(int(started["size_bytes"]), int(started["modified_time_ns"])),
            fingerprint_duration=staged.get("fingerprint_duration_seconds"),
            trim=_other_audio(started),
        )

    def _follow_original(
        self, started: Mapping[str, Any], place: Path, previous: Snapshot
    ) -> dict[str, Any]:
        return self.register(place, previous=previous, trim=_other_audio(started, undone=True))

    def _remembered(self, started: Mapping[str, Any], place: Path) -> dict[str, Any] | None:
        return before_trim(self._service.session_factory, place)

    def _outdated_original(self, started: Mapping[str, Any], place: Path) -> dict[str, Any]:
        before = started.get("library_before")
        if before and put_back_outdated(self._service.session_factory, place, before):
            return {"inventory": "kept"}
        return super()._outdated_original(started, place)

    def register(
        self,
        path: Path,
        *,
        previous: tuple[int, int],
        fingerprint_duration: object = None,
        trim: TrimmedAudio | None = None,
    ) -> dict[str, Any]:
        """Project the repaired (or restored) file onto its inventory row and audit it again.

        The record, its evidence and its decisions stay: the identification runs bound to the
        previous size and time move to the new ones (as after a truncated-frame repair), the
        technical facts are read again and the fingerprint computed again (its length is what
        readers now report), then the integrity audit runs.

        0.9.1: ``trim`` is for a trim, audio from a backup copy, and their Undo: the file plays
        other audio than before, so the record is linked to the new audio (``db/trimmed_audio``).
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
            return {"error": words(error)}
        fingerprint: str | None = None
        fingerprint_seconds: float | None = None
        try:
            if trim is None or trim.needs_fingerprint(service.session_factory):
                computed = ChromaprintAdapter(
                    executable=service._settings().fingerprint_executable
                ).fingerprint(path)
                fingerprint, fingerprint_seconds = computed.fingerprint, computed.duration_seconds
                if trim is not None and trim.follows(fingerprint):
                    trim = None  # the same recording: its research moves to the new fingerprint
            outcome["fingerprint"] = "done"
        except Exception as error:
            outcome["fingerprint"] = words(error)
            if trim is not None:
                fingerprint_duration = None  # the stored fingerprint is the old audio's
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
                    fingerprint=fingerprint if trim is None else None,
                    fingerprint_duration_seconds=fingerprint_seconds,
                )
                if trim is not None:
                    outcome.update(
                        trim.project(
                            session,
                            record_id=record.id,
                            previous=previous,
                            fingerprint=fingerprint,
                            fingerprint_seconds=fingerprint_seconds,
                        )
                    )
                moved = (
                    IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
                        inventory_record_id=record.id,
                        previous_size_bytes=previous[0],
                        previous_modified_time_ns=previous[1],
                        size_bytes=stat_result.st_size,
                        modified_time_ns=stat_result.st_mtime_ns,
                    )
                    if trim is None
                    else 0
                )
                if trim is None and outcome["fingerprint"] == "done":
                    follow_audio(session, record.id, fingerprint, fingerprint_seconds)
            outcome.update(inventory="projected", identification_runs_moved=moved)
        except Exception as error:
            return {**outcome, "inventory": words(error), **not_registered(error)}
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
            outcome["integrity_audit"] = words(error)
        return outcome

    # -- undo and journal --------------------------------------------------------------------------

    def undo(
        self,
        *,
        repair_ids: Sequence[str] | None = None,
        run_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Put repaired files back to their original bytes."""

        return self._undo(repair_ids, run_id, is_cancelled=is_cancelled, progress=progress)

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


def flac_may_lose_audio(plan: Mapping[str, Any]) -> bool:
    """Whether a rebuilt FLAC can hold other audio than the person expects: its own checksum does
    not confirm what decodes now. The number of samples says nothing: a changed byte can decode to
    as many wrong ones, and the new file gets a checksum that fits them."""

    return plan.get("method") == "re_encode" and plan.get("streaminfo_md5_matches") is not True


def accepted_paths(accepted: Sequence[Path], files: Sequence[Path]) -> set[str]:
    """The songs whose possible audio loss the person accepted, each one named once."""

    chosen = {normalize_path(Path(path).absolute()) for path in accepted}
    if len(chosen) != len(accepted) or not chosen <= set(map(normalize_path, files)):
        raise ValueError("Accept possible audio loss only once for each of the chosen songs.")
    return chosen


def _flac_plan_message(facts: FlacSourceFacts) -> str:
    if facts.method == "metadata_block_repair":
        return (
            "A forgotten padding block sits between the tags and the first frame: the repair "
            "joins it to the tags (one flag changes). Every frame and tag stays byte for byte; "
            "nothing is re-encoded and no sample is lost."
        )
    again = "The file is encoded again with the same sample rate, bit depth and channels. "
    if facts.md5_matches:
        return (
            again + "The audio decodes exactly as the file's own checksum says, and the new file "
            "holds all of it."
        )
    if dropped := facts.dropped_samples:
        return (
            f"{again}The decoder already drops {dropped:,} sample(s) "
            f"({facts.document()['dropped_seconds']} s); the new file holds every sample that "
            "decodes."
        )
    # A full count proves nothing: one changed byte can decode to as many wrong samples. The new
    # file's checksum is made from them, so afterwards nothing shows the damage any more.
    if not facts.streaminfo_md5.strip("0"):
        return (
            again + "It has no checksum of its audio, so BeatNeat can't tell whether the audio is "
            "still right: some of it may already be damaged. The new file holds what decodes now, "
            "with a new checksum. Listen to the file or compare it with a backup first."
        )
    return (
        again + "The audio does not match the file's own checksum, so some of it may already be "
        "damaged and sound wrong. The new file holds what decodes now, with a new checksum that no "
        "longer shows this. Listen to the file or compare it with a backup first."
    )


def _write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _other_audio(started: Mapping[str, Any], *, undone: bool = False) -> TrimmedAudio | None:
    """How this repair changes the Library's record of its song; None: as a repair that keeps the
    audio (also the Undo of one journaled before 0.9.1)."""

    kind, before = started.get("kind"), started.get("library_before")
    known = before if isinstance(before, Mapping) else {}
    if kind not in _OTHER_AUDIO or (kind != "edge_trim" and not known):
        return None
    return TrimmedAudio(known, undone=undone, same_recording=kind != "edge_trim")


__all__ = [
    "KINDS",
    "KIND_LABELS",
    "MAX_PATHS",
    "PREVIEW_OPERATIONS",
    "RECOVERY_NAMESPACE",
    "AudioRepairOperations",
    "StageError",
]

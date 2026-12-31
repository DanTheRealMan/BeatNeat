"""Read-only write readiness: will this file's format writer accept it? (0.7.48)

Example: a pilot of ``library.artist_names.unify.execute`` (202 files) stopped on one MP3
file: the ID3 writer refused it ("not a verified
MPEG Layer III stream"), the bulk transaction restored the files it had already written, and one
unwritable file had sunk 201 good ones. A planner can know that before it binds a file into a
confirmation, without writing a byte. This module is that check, shared by every bulk planner:

1. **Damaged source** (no I/O): the stored integrity audit classifies the file as damaged
   (``domain/source_damage``, the 0.7.40 rule Full Auto, Approve All and the Library filter use).
   Reason ``damaged_source``. 0.8.63: a saved verdict from an older audit version that today's
   audit no longer stands behind (``domain/audit_currency``) is unknown, never damage.
   :func:`stored_integrity` judges such a verdict again from the file, read-only and in memory
   (at most :data:`RECHECK_LIMIT` files per read), when it named damage; one it could not judge
   again is refused as ``integrity_outdated`` (check it again, then plan again).
2. **The format writer's own source preconditions** (bounded reads): for MP3/MP2 exactly what
   ``stage_id3_copy`` requires before it copies a byte (``require_id3_writable``: no MP4 container,
   an ID3 boundary that leaves audio, an MPEG frame of the extension's layers within the first MiB
   of it, a tag Mutagen can parse and save); for M4A/MP4, FLAC, Ogg Vorbis, APE and WMA their
   backend's ``require_writable`` (container signature, structure walk, codec). Reasons
   ``not_writable_codec_mismatch`` (the bytes are another codec than the extension names),
   ``not_writable_structure`` (the container is damaged where the writer needs it),
   ``not_writable_unsupported_format`` and ``unavailable``.

3. **The staged copy's tag checks, rehearsed** (0.7.55, MP3/MP2, when the planner passes the
   values it would write and the setting ``rehearse_tag_writes`` is on): the writer's own frame
   changes and save are applied to the source's ID3v2 tag in memory, read back and checked as
   the staged copy is (exact credit values, the involved-people list, the tag preservation
   invariant; ``id3_writer.rehearse_id3_write``). Nothing is written. Reason
   ``not_writable_staging`` with ``predicted: true``, the refused ``field`` and its ``cause``
   (example: four files of a credits repair failed exact verification of an iTunes comment
   only at execute; the cause was knowable from the tags alone).
4. **Every path the write creates** (0.7.60, when the planner passes the target and the
   recovery root; always on): the target, its new folders, the staged copy, the backup and
   every rollback and Undo copy, against the file-system name limits and, where the platform
   needs it, the full-path limit (``application/path_readiness``). Reason ``not_writable_path``
   with ``path_limits`` (each path's ``role``, ``limit``, ``actual`` and ``maximum``).
   Example: a 262-byte staged name failed mid-batch and rolled back 24 written files.

A codec mismatch is diagnosed further (read-only, bounded): what the bytes at the audio start are
(``detected``: ``mp4``, ``aac_adts``, ``flac``, ``zero_filled`` for audio the share lost ...) and,
for an MPEG extension, the offset of the
first run of MPEG frames within 8 MiB after the writer's 1 MiB window (``mpeg_frame_offset``). The
full payload digests and the staged verification still run at write time; a planner that uses
this check refuses fewer files there, it never trusts a file more.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO, Final, Literal

from sqlalchemy import select

from beatneat.application.audio_integrity import _find_frame_run
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import MutationManifest
from beatneat.application.path_readiness import (
    manifest_path_violations,
    path_violation_message,
    planned_path_violations,
)
from beatneat.audio.asf_media import HEADER_GUID as ASF_HEADER_GUID
from beatneat.audio.formats import (
    MP3,
    SUPPORTED_MEDIA_LABEL,
    MediaFormat,
    media_backend,
    media_format_for_path,
)
from beatneat.audio.id3_reader import ID3Metadata, read_id3_metadata
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    ExactValueError,
    ID3WriteError,
    ManagedID3Values,
    ManagedValueTranslated,
    rehearse_id3_write,
    require_id3_writable,
)
from beatneat.audio.media import content_mismatch
from beatneat.audio.tag_preservation import TagPreservationError
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import CURRENCY_FIELDS, OUTDATED_STATE, effective_verdict
from beatneat.domain.path_limits import PathLimitViolation
from beatneat.domain.source_damage import (
    DAMAGED_SOURCE_GUIDANCE,
    OUTDATED_LABEL,
    audit_findings,
    classify_source_integrity,
    damage_codes,
)

type WriteRefusalReason = Literal[
    "damaged_source",
    # 0.8.63: an older audit called it damaged and it could not be judged again now.
    "integrity_outdated",
    "not_writable_codec_mismatch",
    "not_writable_structure",
    "not_writable_unsupported_format",
    "not_writable_staging",
    "not_writable_path",
    "unavailable",
    # 0.8.37 (part RP): the write would change a field the field write policies keep.
    "field_policy",
    "review_date_reapproval",
    # 0.9.10: the approval holds another spelling than your own pick for the artist.
    "artist_pick_reapproval",
    "source_changed",
]

WRITE_REFUSAL_REASONS: Final[tuple[str, ...]] = (
    "damaged_source",
    "integrity_outdated",
    "not_writable_codec_mismatch",
    "not_writable_structure",
    "not_writable_unsupported_format",
    "not_writable_staging",
    "not_writable_path",
    "unavailable",
    "field_policy",
    "review_date_reapproval",
    "artist_pick_reapproval",
    "source_changed",
)
# The ID3 writer scans this much audio for an MPEG frame (``id3_writer._MPEG_HEADER_SCAN_LIMIT``);
# the diagnosis looks this much further for a run of frames the writer could not reach.
_WRITER_SCAN_BYTES: Final = 1024 * 1024
_DIAGNOSIS_SCAN_BYTES: Final = 8 * 1024 * 1024
_INTEGRITY_BATCH: Final = 500
# 0.8.63: the outdated damage verdicts one read of the stored integrity judges again in memory
# (bounded reads of each file); the rest are refused as ``integrity_outdated``.
RECHECK_LIMIT: Final = 64
# The "check these again" job (automation/integrity_recheck_runs), named by such a refusal.
RECHECK_OPERATION: Final = "library.integrity_recheck.run"
# ``detected`` values and how a message names them.
_DETECTED: Final[dict[str, str]] = {
    "mp4": "an MP4 (AAC or ALAC) container",
    "aac_adts": "AAC (ADTS) audio",
    "aac_adif": "AAC (ADIF) audio",
    "flac": "a FLAC stream",
    "ogg": "an Ogg stream",
    "ape": "Monkey's Audio",
    "asf": "an ASF (WMA) container",
    "wav": "a RIFF WAVE file",
    "matroska": "a Matroska or WebM file",
    "mpeg_layer_1": "MPEG Layer I audio",
    "mpeg_layer_2": "MPEG Layer II audio",
    "mpeg_layer_3": "MPEG Layer III audio",
    "id3_tag": "a second ID3 tag",
    "mpeg_audio_after_non_audio_bytes": "not audio; MPEG frames follow later",
    "zero_filled": "all zero bytes, as are the middle and the end (the audio data is lost)",
    "empty": "missing: the file holds no audio bytes",
}


def approvals_left_out(rows: Iterable[tuple[Path, str]]) -> list[dict[str, str]]:
    """0.9.10: the tracks an approval of several left out because the artist changed since it was
    shown (``domain/artist_names.approval_artist_changed``), for an operation's result."""

    reason: WriteRefusalReason = "artist_pick_reapproval"
    return [{"path": str(path), "reason": reason, "message": message} for path, message in rows]


@dataclass(frozen=True, slots=True)
class WriteRefusal:
    """Why a file's format writer would refuse it, in a planner's ``refused`` vocabulary."""

    reason: WriteRefusalReason
    message: str
    media_format: str | None = None
    # A codec mismatch: what the bytes at the audio start are, and (MPEG extensions) where a run
    # of MPEG frames starts beyond the writer's window, if one does within the diagnosis bound.
    detected: str | None = None
    mpeg_frame_offset: int | None = None
    damage_codes: tuple[str, ...] = ()
    # 0.7.55: a refusal the rehearsal of the tag write predicted (``not_writable_staging``):
    # the value it names (an exact credit field or ID3 frame key) and the stable cause code.
    predicted: bool = False
    field: str | None = None
    cause: str | None = None
    preservation: dict[str, Any] | None = None
    # 0.7.60: ``not_writable_path``: each path the write would create that is too long.
    path_limits: tuple[PathLimitViolation, ...] = ()
    # 0.8.x (unreleased; part C): the operation that makes the file writable (a content-mismatch
    # rename under content_mismatch_files = rename), as {"operation", "arguments"}.
    next_step: dict[str, Any] | None = None
    # 0.8.37 (part RP): ``field_policy``: the fields the policies keep (``Kept.document``).
    field_policy: tuple[dict[str, Any], ...] = ()

    def message_for(self, path: Path | str) -> str:
        """Keep the recording warning stable for Full Auto's one-time notice."""
        if self.reason == "source_changed":
            return f"{PureWindowsPath(path).name}: {self.message}"
        return self.message

    def document(self, path: Path | str) -> dict[str, Any]:
        """A ``refused`` item: ``path``, ``reason`` and ``message`` plus the diagnosis."""

        document: dict[str, Any] = {
            "path": str(path),
            "reason": self.reason,
            "message": self.message_for(path),
        }
        if self.media_format is not None:
            document["format"] = self.media_format
        if self.detected is not None:
            document["detected"] = self.detected
        if self.mpeg_frame_offset is not None:
            document["mpeg_frame_offset"] = self.mpeg_frame_offset
        if self.damage_codes:
            document["damage_codes"] = list(self.damage_codes)
        if self.predicted:
            document["predicted"] = True
        if self.field is not None:
            document["field"] = self.field
        if self.cause is not None:
            document["cause"] = self.cause
        if self.preservation is not None:
            document["preservation"] = self.preservation
        if self.path_limits:
            document["path_limits"] = [item.document() for item in self.path_limits]
        if self.next_step is not None:
            document["next_step"] = self.next_step
        if self.field_policy:
            document["field_policy"] = [dict(item) for item in self.field_policy]
        return document


def path_refusal(violations: tuple[PathLimitViolation, ...]) -> WriteRefusal | None:
    """``not_writable_path`` for the paths a write would create that are too long (0.7.60)."""

    if not violations:
        return None
    return WriteRefusal(
        reason="not_writable_path",
        message=path_violation_message(violations),
        predicted=True,
        cause="path_too_long",
        path_limits=violations,
    )


def planned_path_refusal(
    source: Path, *, target: Path, backup_root: Path, max_path: int | None
) -> WriteRefusal | None:
    """Would a path of the planned write of ``source`` to ``target`` be invalid? (0.7.60)

    Read-only (it only asks which of the target's folders exist). The staged copy and the
    backup are named as the write's manifest will name them (``application/path_readiness``).
    """

    return path_refusal(
        planned_path_violations(
            source=source, target=target, backup_root=backup_root, max_path=max_path
        )
    )


def manifest_path_refusal(
    manifest: MutationManifest, *, max_path: int | None
) -> WriteRefusal | None:
    """``planned_path_refusal`` for a built manifest (its own staged copy and backup paths)."""

    return path_refusal(manifest_path_violations(manifest, max_path=max_path))


def damaged_source_refusal(
    integrity_state: str | None, integrity_findings: object, *, path: Path | str | None = None
) -> WriteRefusal | None:
    """The stored audit's verdict (no I/O): a damaged source is never written by a bulk plan.

    0.8.63: ``integrity_state`` is the effective state (``audit_currency.effective_verdict``).
    An outdated verdict is unknown: no refusal, unless the older audit named damage, which is
    refused as ``integrity_outdated`` until the file is checked again (``stored_integrity``
    judges such files again in memory first, so only those it could not judge reach here)."""

    if integrity_state == OUTDATED_STATE:
        if not damage_codes(audit_findings(integrity_findings)):
            return None
        return WriteRefusal(
            reason="integrity_outdated",
            message=(
                f"{OUTDATED_LABEL}. An older version of the integrity check called this file "
                "damaged, and today's check judges some such files differently, so it is left "
                "out until it is checked again. Check it again (Home > Check again, or Tools > "
                "Audio files > Integrity check; it only reads the file), then plan again."
            ),
            next_step={
                "operation": RECHECK_OPERATION,
                "arguments": {} if path is None else {"paths": [str(path)]},
            },
        )
    damage = classify_source_integrity(integrity_state, integrity_findings)
    if not damage.damaged:
        return None
    summary = damage.summary or "The integrity audit found damage."
    return WriteRefusal(
        reason="damaged_source",
        message=f"Damaged source: {summary} {DAMAGED_SOURCE_GUIDANCE}",
        damage_codes=damage_codes(audit_findings(integrity_findings)),
    )


def media_write_refusal(
    path: Path, *, content_mismatch_files: str = "rename"
) -> WriteRefusal | None:
    """The format writer's source preconditions, checked read-only (bounded reads).

    0.8.x (unreleased; part C): under ``content_mismatch_files`` = ``rename`` (the default) a
    codec mismatch whose content another Library format reads names the rename tool
    (``library.content_mismatch.rename``) in its message and ``next_step``; MPEG Layer II names
    its converter (ruling dj). 0.8.63: the Layer II words are :func:`layer_ii_refusal_message`
    (the conversion, ``library.mp2_in_mp3``, instead of the writer's "not a verified MPEG Layer
    III stream" and a rename), and an MP4 whose media-data size counts more than the file holds
    while every sample is inside it names the MP4 container repair."""

    media_format = media_format_for_path(path)
    if media_format is None:
        return WriteRefusal(
            reason="not_writable_unsupported_format",
            message=f"Only {SUPPORTED_MEDIA_LABEL} files are written.",
        )
    try:
        if media_format.mpeg_layers:
            require_id3_writable(path)
        else:
            check = media_backend(media_format).require_writable
            if check is not None:
                check(path)
    except CodecMismatchError as exc:
        detected, offset = _diagnose(path, media_format)
        mismatch = content_mismatch(path)
        if (mismatch is not None and mismatch.content == "mpeg_layer_2") or (
            detected == "mpeg_layer_2" and media_format is MP3
        ):
            # 0.8.63: MPEG Layer II under an .mp3 name is no damage and no rename case by
            # default: the refusal names the conversion (MPEG Layer II under .mp3).
            return WriteRefusal(
                reason="not_writable_codec_mismatch",
                message=layer_ii_refusal_message(path),
                media_format=media_format.key,
                detected=detected,
                mpeg_frame_offset=offset,
                next_step={
                    "operation": "library.mp2_in_mp3.preview",
                    "arguments": {"paths": [str(path)]},
                },
            )
        message = str(exc)
        if offset is not None:
            message += (
                f" Diagnosis: MPEG audio frames start only at byte {offset:,}, beyond the first "
                "MiB after the ID3 tag that the writer verifies; the bytes in between are not "
                "audio (a damaged or oversized tag). Replace or repair the file."
            )
        elif detected in {"zero_filled", "empty"}:
            message += (
                f" The bytes where the audio should start are {_DETECTED[detected]}; replace "
                "the file from a known-good source."
            )
        elif detected not in {"unknown", "unreadable"}:
            named = _DETECTED.get(detected, detected)
            message += f" The bytes where the audio should start are {named}."
        next_step: dict[str, Any] | None = None
        if mismatch is not None and "Rename it to" not in message:
            # 0.7.90 (part B): what to do with another container under this name.
            message += (
                f" Rename it to {mismatch.suggested_suffix} (the extension of its content) and "
                "rescan it"
                + (
                    f"; BeatNeat then writes it as {mismatch.readable_as.label}."
                    if mismatch.readable_as is not None
                    else "."
                )
            )
        if (
            mismatch is not None
            and content_mismatch_files == "rename"
            and mismatch.content != "mpeg_layer_2"
            and mismatch.readable_as is not None
        ):
            # 0.8.x (unreleased; part C): the tool that renames it (Tools > Audio files).
            message += (
                " library.content_mismatch.rename does that (Tools > Audio files > Files named "
                "as another format): journaled and undoable, its Plex playlists and ratings kept."
            )
            next_step = {
                "operation": "library.content_mismatch.rename.preview",
                "arguments": {"paths": [str(path)]},
            }
        return WriteRefusal(
            reason="not_writable_codec_mismatch",
            message=message,
            media_format=media_format.key,
            detected=detected,
            mpeg_frame_offset=offset,
            next_step=next_step,
        )
    except ID3WriteError as exc:
        if not path.is_file():
            return WriteRefusal(
                reason="unavailable",
                message="The file is not available.",
                media_format=media_format.key,
            )
        stale = _stale_mp4_media_size(path)
        if stale is not None:
            # 0.8.63: the audio is complete; only the container's media-data size is wrong.
            return WriteRefusal(
                reason="not_writable_structure",
                message=stale,
                media_format=media_format.key,
                cause="mp4_media_size_stale",
                next_step={
                    "operation": "audio.repair_mp4_container.preview",
                    "arguments": {"paths": [str(path)]},
                },
            )
        return WriteRefusal(
            reason="not_writable_structure",
            message=str(exc) or "The file's structure cannot be written safely.",
            media_format=media_format.key,
        )
    except OSError:
        return WriteRefusal(
            reason="unavailable",
            message="The file is not available.",
            media_format=media_format.key,
        )
    return None


# 0.8.63: where the MPEG Layer II setting is.
_LAYER_II_SETTING: Final = (
    "Settings > Audio and formats > Formats and conversion > MPEG Layer II under .mp3"
)


def layer_ii_refusal_message(path: Path) -> str:
    """0.8.63: why a file of MPEG Layer II audio under an .mp3 name is left out of a write, and
    the conversion that lets it be written (``library.mp2_in_mp3``). Before, the words were the
    writer's ("The source is not a verified MPEG Layer III stream ...") and named a rename to
    .mp2, although the setting's default converts the file."""

    named = path.suffix or "(no extension)"
    return (
        f"The file holds MPEG Layer II audio under a {named} name. Its audio plays and is not "
        f"damaged, but BeatNeat writes tags to a {named} file only when it holds MPEG Layer "
        "III audio, so this file is left out. Convert it to a real MP3 first with the MPEG "
        "Layer II conversion (library.mp2_in_mp3.preview, then .execute): it keeps the tags and "
        "cover, puts the original in managed recovery and can be undone. "
        f"{_LAYER_II_SETTING} chooses Convert to a real MP3 (the default) or Rename to .mp2. "
        "Then apply it again. To have Apply convert such a file first, set Settings > Backups "
        "and recovery > Writes > When an approved file is MPEG Layer II under .mp3 to Convert "
        "it first."
    )


def _stale_mp4_media_size(path: Path) -> str | None:
    """0.8.63: the refusal's words for an MP4 whose media-data size counts more than the file
    holds while every audio sample is inside it (``audio/mp4_container_repair``), else None."""

    from beatneat.audio.media import MP4_MEDIA_SUFFIXES
    from beatneat.audio.mp4_container_repair import Mp4ContainerRepairError, plan_media_size

    if path.suffix.casefold() not in MP4_MEDIA_SUFFIXES:
        return None
    try:
        plan = plan_media_size(path)
    except Mp4ContainerRepairError:
        return None
    if plan is None:
        return None
    return (
        f"The MP4 container's media-data box declares {plan.declared_bytes:,} bytes but "
        f"{plan.present_bytes:,} are present. Every audio sample is inside the file, so the "
        "audio is complete (audio taken out of a video download often keeps the video's size), "
        "but the MP4 writer cannot write the file until that size is corrected. The MP4 "
        "container repair (audio.repair_mp4_container.preview, then .execute) changes only the "
        "size, keeps every sample, tag and cover, and can be undone. Then write it again."
    )


def staging_refusal(path: Path, values: ManagedID3Values) -> WriteRefusal | None:
    """The staged copy's tag checks, rehearsed in memory with ``values`` (0.7.55, read-only).

    MP3/MP2 only (``id3_writer.rehearse_id3_write``); every other format, and a tag too large
    to rehearse, gets no verdict here (its writer still verifies the staged copy).
    """

    media_format = media_format_for_path(path)
    if media_format is not None and media_format.key == "wav":
        # 0.8.61: with the RIFF INFO list kept as it is, a clear of a field it holds would
        # still be read; refused here, before any staging (audio/wav_media).
        from beatneat.audio.wav_media import kept_info_clear

        message = kept_info_clear(path, values)
        if message is None:
            return None
        return WriteRefusal(
            reason="not_writable_staging",
            message=f"{message} Nothing was written.",
            media_format=media_format.key,
            predicted=True,
        )
    if media_format is None or not media_format.mpeg_layers:
        return None
    suffix = " Found by rehearsing the write in memory; nothing was written."
    try:
        rehearse_id3_write(path, values)
    except ExactValueError as exc:
        return WriteRefusal(
            reason="not_writable_staging",
            message=f"Managed ID3 staging would fail: {exc}{suffix}",
            media_format=media_format.key,
            predicted=True,
            field=exc.field,
            cause=exc.reason,
        )
    except TagPreservationError as exc:
        return WriteRefusal(
            reason="not_writable_staging",
            message=f"Managed ID3 staging would fail: {exc}{suffix}",
            media_format=media_format.key,
            predicted=True,
            cause=exc.reason,
            preservation=exc.document(),
        )
    except ManagedValueTranslated as exc:
        # 0.8.65 (ASF3, item 5): a value the tag library reads back otherwise (an old ID3v1
        # genre code); the file is left out and named before the batch starts.
        return WriteRefusal(
            reason="not_writable_staging",
            message=f"{exc} Nothing was written.",
            media_format=media_format.key,
            predicted=True,
            field=exc.field,
            cause="value_translated_on_save",
        )
    except ID3WriteError as exc:
        if not path.is_file():
            return WriteRefusal(
                reason="unavailable",
                message="The file is not available.",
                media_format=media_format.key,
            )
        return WriteRefusal(
            reason="not_writable_staging",
            message=f"Managed ID3 staging would fail: {exc}{suffix}",
            media_format=media_format.key,
            predicted=True,
            cause="staging_failed",
        )
    except OSError:
        return WriteRefusal(
            reason="unavailable",
            message="The file is not available.",
            media_format=media_format.key,
        )
    return None


def write_refusal(
    path: Path,
    *,
    integrity_state: str | None = None,
    integrity_findings: object = None,
    values: ManagedID3Values | None = None,
    rehearse: bool = False,
    target: Path | None = None,
    backup_root: Path | None = None,
    max_path: int | None = None,
    content_mismatch_files: str = "rename",
) -> WriteRefusal | None:
    """Damaged-source rule first (stored audit, no I/O), then the writer's preconditions, then
    (0.7.55, with ``values`` and ``rehearse``) the staged copy's tag checks rehearsed in memory,
    then (0.7.60, with ``target`` and ``backup_root``) every path the write would create."""

    return (
        damaged_source_refusal(integrity_state, integrity_findings, path=path)
        or media_write_refusal(path, content_mismatch_files=content_mismatch_files)
        or (staging_refusal(path, values) if values is not None and rehearse else None)
        or (
            planned_path_refusal(path, target=target, backup_root=backup_root, max_path=max_path)
            if target is not None and backup_root is not None
            else None
        )
    )


def recording_refusal_summary(refused: Sequence[Mapping[str, Any]]) -> str | None:
    """A short reason for a refused plan. Individual rows keep their own guidance."""
    recordings = [item for item in refused if item.get("reason") == "source_changed"]
    if not recordings:
        return None
    message = str(recordings[0]["message"])
    # The first refusal also supplies KeptPathRefused.reason. Do not replace its
    # explanation when another member happens to need a recording check.
    if refused[0] is not recordings[0]:
        message = f"{refused[0]['message']} {message}"
    if len(recordings) == 1:
        return message
    return f"{message} Check {len(recordings) - 1:,} more before applying."


class WriteRefusedError(MetadataMutationError):
    """A write refused before it started: its rehearsal predicts the writer would refuse it.

    0.7.56: a single Apply (``review.apply.execute``) whose preview reports ``write_refusal``
    raises this instead of copying a backup and staging a copy that would be refused. It is a
    ``MetadataMutationError``, so every interface reports it as the structured 409 of a refused
    media write (with ``detail.write_refusal``).
    """

    def __init__(self, path: Path, refusal: WriteRefusal) -> None:
        super().__init__(f"The write was refused before it started. {refusal.message_for(path)}")
        self.path = path
        self.refusal = refusal

    def document(self) -> dict[str, Any]:
        return self.refusal.document(self.path)


def apply_write_refusal(
    path: Path, values: ManagedID3Values, *, content_mismatch_files: str = "rename"
) -> WriteRefusal | None:
    """Would the single-file writer refuse writing ``values`` to ``path``? (0.7.56, read-only)

    The writer's own source preconditions, then (MP3/MP2) the staged copy's tag checks
    rehearsed in memory with exactly ``values``: what a single Apply preview and Full Auto check
    before a track's first write when ``rehearse_tag_writes`` is on. No damaged-source rule: a
    reviewer may still write a damaged file by hand, and Full Auto's source-health gate refuses
    damaged sources before this runs.
    """

    return media_write_refusal(
        path, content_mismatch_files=content_mismatch_files
    ) or staging_refusal(path, values)


def member_write_refusal(
    manifest: MutationManifest,
    *,
    settings: Any,
    session_factory: Any,
    rehearse: bool,
    rehearsal: Any = None,
) -> WriteRefusal | None:
    """0.8.63: one Apply member's readiness, in one order for every route (the desktop's single
    and Bulk Apply, the automation service's previews): every path the write would create
    (always), the field write policies (always), then the write rehearsal (``rehearse`` and the
    saved ``rehearse_tag_writes``) with the saved ``content_mismatch_files`` choice. A member
    repaired first passes ``rehearse=False`` and is rehearsed after its repair.

    ``rehearsal`` is the rehearsal function the caller's module uses (``apply_write_refusal``).
    It catches the writer refusals it can predict; the writer still checks each file.
    """

    from beatneat.application.field_policies import manifest_refusal
    from beatneat.application.path_readiness import settings_max_path

    path_refusal = manifest_path_refusal(manifest, max_path=settings_max_path(settings))
    if path_refusal is not None:
        return path_refusal
    policy_refusal = manifest_refusal(session_factory, settings, manifest)
    if isinstance(policy_refusal, WriteRefusal):
        return policy_refusal
    if not rehearse or not getattr(settings, "rehearse_tag_writes", True):
        return None
    check = apply_write_refusal if rehearsal is None else rehearsal
    refusal = check(
        manifest.source.path,
        manifest.managed_values,
        content_mismatch_files=getattr(settings, "content_mismatch_files", "rename"),
    )
    return refusal if isinstance(refusal, WriteRefusal) else None


# 0.8.63: the errors building one Bulk Apply member's exact change raises that leave that member
# out (the rest planned) instead of stopping the batch, on the desktop and the automation server
# alike: a path it cannot keep, its file gone or unreadable, its approval or library root no
# longer there.
MEMBER_BUILD_ERRORS: Final = (MetadataMutationError, ValueError, OSError)


def member_build_reason(error: BaseException, path: Path) -> str:
    """0.8.63: why a Bulk Apply member whose exact change cannot be built is left out, in the
    same words on both routes: the error's own sentence, each full path as its name. 0.8.65: a
    file the system refuses to read says why in plain words (it read "[Errno 13] Permission
    denied: ..." while another program held the file)."""

    from beatneat.application.apply_failure_text import plain_message

    if isinstance(error, OSError):
        return _unreadable_reason(error, path)
    return plain_message(str(error).strip() or type(error).__name__, paths=(path,))


def _unreadable_reason(error: OSError, path: Path) -> str:
    from beatneat.application.filesystem_safety import IN_USE_WINERRORS, file_in_use
    from beatneat.filesystem.path_identity import library_key

    refused = Path(error.filename) if isinstance(error.filename, str) else path
    subject = "the file" if library_key(refused) == library_key(path) else refused.name
    if isinstance(error, FileNotFoundError):
        return f"{subject} is no longer there. Rescan its folder, then approve it again"
    if getattr(error, "winerror", None) in IN_USE_WINERRORS or (
        isinstance(error, PermissionError) and file_in_use(refused)
    ):
        return f"another program has {subject} open. Close that program, then preview again"
    if isinstance(error, PermissionError):
        return (
            f"{subject} can't be read: another program has it open, or you don't have permission "
            "to read it. Close that program or check the permission, then preview again"
        )
    why = f" ({error.strerror})" if error.strerror else ""
    return f"{subject} can't be read{why}. Check that its folder is reachable, then preview again"


def member_build_document(error: BaseException, path: Path) -> dict[str, Any]:
    """0.8.63: the automation preview's ``refused`` item for such a member. A path it cannot keep
    keeps its own reason (and the length and limit); another error is named by its kind
    (``source_missing``, ``filesystem``...) or ``not_buildable``."""

    from beatneat.application.apply_failure_text import failure_kind
    from beatneat.application.over_long_paths import KeptPathRefused

    document: dict[str, Any] = (
        error.document(path)
        if isinstance(error, KeptPathRefused)
        else {"path": str(path), "reason": failure_kind(error) or "not_buildable"}
    )
    document["message"] = member_build_reason(error, path)
    return document


def current_values(metadata: ID3Metadata) -> ManagedID3Values | None:
    """The file's own managed values: the plan of a write that keeps every value (0.7.56).

    Composer, producer and publisher stay unmanaged (None), as in the repair planners. None
    when a current value cannot be written back exactly (``ManagedID3Values`` refuses it); a
    rehearsal then has no verdict.
    """

    try:
        return ManagedID3Values(
            title=metadata.title,
            artist="; ".join(metadata.artists) or None,
            album_artist=metadata.album_artist,
            album=metadata.album,
            track_number=metadata.track_number,
            track_total=metadata.track_total,
            disc_number=metadata.disc_number,
            disc_total=metadata.disc_total,
            date=metadata.date,
            genre=metadata.genre,
            composer=None,
            producer=None,
            publisher=None,
        )
    except (TypeError, ValueError):
        return None


def identity_write_refusal(
    path: Path, *, content_mismatch_files: str = "rename"
) -> WriteRefusal | None:
    """Would every tag write of ``path`` be refused? (0.7.56, Full Auto preview, read-only)

    Full Auto's preview cannot know the values research will approve, but it can rehearse the
    write that keeps every current value: the writer's preconditions, then (MP3/MP2) the frame
    changes, save and checks of the staged copy. A refusal there (a frame the writer cannot
    keep, a codec mismatch) refuses any tag write of the file, so the track is left for
    attention before provider or write work. The values research approves are rehearsed again
    before the track's first write.
    """

    precondition = media_write_refusal(path, content_mismatch_files=content_mismatch_files)
    if precondition is not None:
        return precondition
    media_format = media_format_for_path(path)
    if media_format is None or not media_format.mpeg_layers:
        return None
    try:
        metadata = read_id3_metadata(path)
    except Exception:  # an unreadable tag is the writer's precondition, checked above
        return None
    values = current_values(metadata)
    return None if values is None else staging_refusal(path, values)


def record_integrity(record: object) -> tuple[str | None, str | None]:
    """0.8.63: one file's ``(state, findings)`` for a single write's damaged-source rule.

    Today's saved verdict as it is. An outdated one (``domain/audit_currency``) that named damage
    is judged again from the file, read-only and in memory (one bounded read; nothing is saved);
    if that cannot judge the bytes, or the verdict named no damage, it stays ``outdated``
    (unknown: :func:`damaged_source_refusal` asks for a check only where damage was named).
    ``record`` is an ``InventoryRecord`` or an inventory ORM row."""

    state, findings = effective_verdict(record)
    if state != OUTDATED_STATE or not damage_codes(audit_findings(findings)):
        return state, findings
    judged = _judged_again(record)
    return (state, findings) if judged is None else judged


def repair_verdict(record: object) -> tuple[str | None, str | None]:
    """0.8.64: one file's ``(state, findings)`` as a repair decides on it: Full Auto's trim of a
    cut-short last MP3 frame and its rewrite of a wrong duration header, Full Auto's
    source-health gate and the cover write's trim.

    Today's saved verdict as it is. An outdated one (``domain/audit_currency``) that failed is
    judged again from the file, read-only and in memory (one bounded read; nothing is saved), and
    today's verdict replaces it. If that cannot judge the bytes, the state stays ``outdated``:
    unknown, so no repair is decided on it. An outdated pass or attention names nothing a repair
    fixes and stays ``outdated`` without a read. ``record`` is an ``InventoryRecord`` or an
    inventory ORM row."""

    state, findings = effective_verdict(record)
    if state != OUTDATED_STATE or getattr(record, "audio_integrity_state", None) != "fail":
        return state, findings
    judged = _judged_again(record)
    return (state, findings) if judged is None else judged


def repair_needed(record: object, code: str) -> bool | None:
    """0.8.64: whether today's verdict of ``record``'s file names the repairable failure ``code``
    (a cut-short last frame, a wrong duration header), by :func:`repair_verdict`. None: the saved
    failure is outdated, today's audit could not check the file again, and the older audit named
    ``code`` (unknown: no repair is decided on it alone)."""

    state, findings = repair_verdict(record)
    named = any(
        found == code and severity == "fail" for found, severity, _ in audit_findings(findings)
    )
    if state == OUTDATED_STATE:
        return None if named else False
    return state == "fail" and named


def outdated_cover_refusal(path: Path) -> str:
    """0.8.64: why no cover is written to ``path``: its saved cut-short last frame is from an older
    audit version, and today's audit could not check the file again."""

    return (
        f"{path.name}: {OUTDATED_LABEL[0].lower()}{OUTDATED_LABEL[1:]}. An older version of the "
        "integrity audit found its last MP3 frame cut short, and the file could not be checked "
        "again just now, so no cover is written to it. Check it again with Tools > Audio files > "
        "Integrity check, then prepare the cover again."
    )


def _judged_again(record: object) -> tuple[str, str] | None:
    """Today's verdict of ``record``'s file, judged in memory (None: it could not be judged)."""

    from beatneat.application import audio_integrity
    from beatneat.db.repositories import InventoryRecord, inventory_record_of

    snapshot = (
        record
        if isinstance(record, InventoryRecord)
        else inventory_record_of(record)
        if isinstance(record, InventoryRecordModel)
        else None
    )
    return None if snapshot is None else audio_integrity.judge_in_memory(snapshot)


def stored_integrity(
    session_factory: SessionFactory,
    record_ids: Iterable[int],
    *,
    recheck_limit: int = RECHECK_LIMIT,
) -> Mapping[int, tuple[str | None, str | None]]:
    """Each inventory row's ``(state, audio_integrity_findings)`` as a planner's damaged-source
    rule reads it.

    0.8.63: the state is the effective one (``domain/audit_currency``): ``outdated`` for a saved
    verdict today's audit no longer stands behind. Of those, the verdicts that named damage are
    judged again from the file, read-only and in memory (nothing is saved), for at most
    ``recheck_limit`` files, and today's verdict replaces them; the rest stay ``outdated``."""

    from beatneat.application.audio_integrity import judge_in_memory
    from beatneat.db.repositories import InventoryRepository

    wanted = sorted({int(value) for value in record_ids})
    found: dict[int, tuple[str | None, str | None]] = {}
    again: list[int] = []
    columns = tuple(getattr(InventoryRecordModel, name) for name in CURRENCY_FIELDS)
    with session_factory() as session:
        for start in range(0, len(wanted), _INTEGRITY_BATCH):
            batch = wanted[start : start + _INTEGRITY_BATCH]
            rows = session.execute(
                select(InventoryRecordModel.id, *columns).where(InventoryRecordModel.id.in_(batch))
            )
            for row in rows:
                state, findings = effective_verdict(row._mapping)
                found[int(row.id)] = (state, findings)
                if (
                    state == OUTDATED_STATE
                    and len(again) < recheck_limit
                    and damage_codes(audit_findings(findings))
                ):
                    again.append(int(row.id))
    if again:
        with session_factory() as session:
            records = InventoryRepository(session).get_by_ids(again)
        for record_id, record in records.items():
            judged = judge_in_memory(record)
            if judged is not None:
                found[int(record_id)] = judged
    return found


def _diagnose(path: Path, media_format: MediaFormat) -> tuple[str, int | None]:
    """What the bytes at the audio start are; for MPEG, a frame run past the writer's window."""

    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            head = stream.read(10)
            start = _id3_audio_start(head, size)
            stream.seek(start)
            sample = stream.read(64)
            if not sample:
                return "empty", None
            detected = _signature(sample)
            offset: int | None = None
            if not any(sample) and _zero_filled_audio(stream, start, size):
                # The share lost the data: start, middle and end of the audio are zero bytes.
                return "zero_filled", None
            if media_format.mpeg_layers and detected == "unknown":
                window_end = start + _WRITER_SCAN_BYTES
                stream.seek(window_end)
                data = stream.read(_DIAGNOSIS_SCAN_BYTES)
                run = _find_frame_run(data, 0, len(data), layers=media_format.mpeg_layers)
                if run is not None:
                    offset = window_end + run[0]
                    detected = "mpeg_audio_after_non_audio_bytes"
    except OSError:
        return "unreadable", None
    return detected, offset


def _zero_filled_audio(stream: BinaryIO, start: int, size: int) -> bool:
    """Whether 64 KiB at the audio start, the middle and the end are all zero bytes.

    An ID3v1 trailer (the last 128 bytes, ``TAG``) is not audio and does not count.
    """

    end = size
    if size - start >= 128:
        stream.seek(size - 128)
        if stream.read(3) == b"TAG":
            end = size - 128
    sample_bytes = 64 * 1024
    middle = start + max(0, (end - start) // 2 - sample_bytes // 2)
    for offset in dict.fromkeys((start, middle, max(start, end - sample_bytes))):
        stream.seek(offset)
        chunk = stream.read(min(sample_bytes, end - offset))
        if not chunk or any(chunk):
            return False
    return True


def _id3_audio_start(head: bytes, size: int) -> int:
    if not head.startswith(b"ID3") or len(head) < 10 or any(b & 0x80 for b in head[6:10]):
        return 0
    tag_size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
    start = 10 + tag_size + (10 if head[5] & 0x10 else 0)
    return start if start < size else 0


def _signature(data: bytes) -> str:
    """The container or codec whose signature starts ``data`` (``unknown`` when none does)."""

    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "mp4"
    for prefix, name in (
        (b"fLaC", "flac"),
        (b"OggS", "ogg"),
        (b"MAC ", "ape"),
        (b"ADIF", "aac_adif"),
        (ASF_HEADER_GUID, "asf"),
    ):
        if data.startswith(prefix):
            return name
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    if data.startswith(bytes.fromhex("1a45dfa3")):
        return "matroska"
    if len(data) >= 2 and data[0] == 0xFF:
        # ADTS: a 12-bit sync and layer bits 00; MPEG audio: an 11-bit sync and layer bits != 00.
        if data[1] & 0xF6 == 0xF0:
            return "aac_adts"
        if data[1] & 0xE0 == 0xE0 and (data[1] >> 1) & 0x03:
            return f"mpeg_layer_{4 - ((data[1] >> 1) & 0x03)}"
    if data[:3] == b"ID3":
        return "id3_tag"
    return "unknown"


def readiness_summary(refusals: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """How many refusals of each write-readiness reason a list of ``refused`` items holds."""

    counts: dict[str, int] = {}
    for item in refusals:
        reason = str(item.get("reason"))
        if reason in WRITE_REFUSAL_REASONS:
            counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))


__all__ = [
    "MEMBER_BUILD_ERRORS",
    "RECHECK_LIMIT",
    "RECHECK_OPERATION",
    "WRITE_REFUSAL_REASONS",
    "WriteRefusal",
    "WriteRefusalReason",
    "WriteRefusedError",
    "apply_write_refusal",
    "current_values",
    "damaged_source_refusal",
    "identity_write_refusal",
    "manifest_path_refusal",
    "media_write_refusal",
    "member_build_document",
    "member_build_reason",
    "member_write_refusal",
    "outdated_cover_refusal",
    "path_refusal",
    "planned_path_refusal",
    "readiness_summary",
    "record_integrity",
    "repair_needed",
    "repair_verdict",
    "staging_refusal",
    "stored_integrity",
    "write_refusal",
]

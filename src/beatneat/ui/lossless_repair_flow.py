"""What the desktop says about the lossless audio repairs (0.8.x, part D).

Library's "Check and repair files" actions (the selection toolbar, its More menu and the track
menu) run three repairs on the selected files, each as a preview, the one structured write
confirmation and an execute (``AudioToolsController``):

* **Repair duration header…** (``audio.repair_duration_header``): repairs playing-time headers
  and mismatched MPEG frame checksums with identical decoded audio. It can also drop one
  unplayed first frame or remove zero bytes between intact MP3 frames.
* **Repair FLAC…** (``audio.rebuild_flac``): a FLAC whose frames don't verify; a forgotten
  padding block is joined to the tags (nothing re-encoded), anything else is encoded again with
  the same rate, depth and channels.
* **Take audio from a backup copy…** (``audio.replace_from_backup``): the audio of a copy in a
  mirror folder that decodes with fewer errors, under the file's own tags.
* **Repair MP4 containers** (0.8.63, ``audio.repair_mp4_container``; Tools > Audio files): an
  M4A or MP4 whose media-data size still counts a video track a downloader removed. Only that
  size field changes; every sample, tag and cover stays and both files decode identically.

This module builds the confirmation from a preview and words the outcome; it holds no widget.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.audio_progress import number_text
from beatneat.ui.storage_sizes import storage_size, two_sizes
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class RepairAction:
    """One repair's words."""

    kind: str
    noun: str
    title: str
    running: str
    nothing: str


_ACTION_LABELS: Final[dict[str, tuple[str, Message, Message, Message]]] = {
    "duration_header": (
        "header",
        words.AUDIO_REPAIR_DURATION,
        words.AUDIO_REPAIR_DURATION_RUNNING,
        words.AUDIO_REPAIR_DURATION_EMPTY,
    ),
    "flac_rebuild": (
        "FLAC file",
        words.AUDIO_REPAIR_FLAC,
        words.AUDIO_REPAIR_FLAC_RUNNING,
        words.AUDIO_REPAIR_FLAC_EMPTY,
    ),
    "backup_replacement": (
        "file",
        words.AUDIO_REPAIR_BACKUP,
        words.AUDIO_REPAIR_BACKUP_RUNNING,
        words.AUDIO_REPAIR_BACKUP_EMPTY,
    ),
    # 0.8.63: the MP4 container's media-data size.
    "mp4_container": (
        "MP4 file",
        words.AUDIO_REPAIR_MP4,
        words.AUDIO_REPAIR_MP4_RUNNING,
        words.AUDIO_REPAIR_MP4_EMPTY,
    ),
}

# Keep the public source labels independent of the language active at import.
ACTIONS: Final[dict[str, RepairAction]] = {
    key: RepairAction(key, noun, title.text, running.text, nothing.text)
    for key, (noun, title, running, nothing) in _ACTION_LABELS.items()
}


def display_action(kind: str) -> RepairAction:
    """Render the preview and progress labels at the point of use."""

    noun, title, running, nothing = _ACTION_LABELS[kind]
    return RepairAction(kind, noun, title(), running(), nothing())


# Why a file was left out of a preview, in plain words.
_REASON_LABELS: Final[dict[str, Message]] = {
    "header_matches_audio": words.AUDIO_REPAIR_DURATION_OK,
    "not_an_mp3": words.AUDIO_REPAIR_NOT_MP3,
    "not_a_flac": words.AUDIO_REPAIR_NOT_FLAC,
    "frames_verify": words.AUDIO_REPAIR_FRAMES_OK,
    "no_copy_found": words.AUDIO_REPAIR_NO_COPY,
    "copies_not_cleaner": words.AUDIO_REPAIR_NOT_BETTER,
    "identical_to_library": words.AUDIO_REPAIR_IDENTICAL,
    "other_recording": words.AUDIO_REPAIR_DIFFERENT,
    "shorter_copy": words.AUDIO_REPAIR_SHORTER_COPY,
    "not_proven": words.AUDIO_REPAIR_NOT_PROVEN,
    "no_mirror_folders": (words.AUDIO_REPAIR_NO_MIRROR),
    "no_backup_directory": words.AUDIO_REPAIR_NO_BACKUP,
    "ffmpeg_unavailable": words.AUDIO_REPAIR_DECODER,
    "write_protected": words.AUDIO_REPAIR_PROTECTED,
    "header_claims_longer_stream": words.AUDIO_REPAIR_LONGER,
    "header_claims_shorter_stream": words.AUDIO_REPAIR_SHORTER,
    "gapless_frame_count": words.AUDIO_REPAIR_GAPLESS,
    "vbri_layout": words.AUDIO_REPAIR_VBRI_UNSAFE,
    "vbri_incomplete_stream": words.AUDIO_REPAIR_VBRI_NEEDS,
    "damaged_audio_frames": words.AUDIO_REPAIR_DAMAGED,
    "gap_borrowed_start": words.AUDIO_REPAIR_BEFORE,
    "gap_trailing_data": words.AUDIO_REPAIR_TRAILING,
    "leading_audio_unverified": words.AUDIO_REPAIR_HEARD,
    "audio_missing": words.AUDIO_REPAIR_MISSING,
    "length_unverified": words.AUDIO_REPAIR_UNVERIFIED,
    "decode_length_unverified": words.AUDIO_REPAIR_DECODING,
    "may_be_missing_audio": (words.AUDIO_REPAIR_INSPECT),
    "may_lose_audio": words.REPAIR_FILES_CHOOSE_THERE,
    "decode_unavailable": words.AUDIO_REPAIR_DECODE,
    "rebuild_unverified": words.AUDIO_REPAIR_FAILED,
    "vbr_header_layout": words.AUDIO_REPAIR_FIELDS,
    "mpeg_crc_incomplete_stream": words.AUDIO_REPAIR_CHECKSUM_NEEDS,
    "tag_block_before_audio": words.AUDIO_REPAIR_BLOCK,
    "no_frame_stream": words.AUDIO_REPAIR_NO_MPEG,
    "unsupported_format": words.AUDIO_REPAIR_SUPPORTED,
    "unreadable": words.AUDIO_REPAIR_UNREADABLE,
    # 0.8.63: the MP4 container repair's.
    "not_an_mp4": words.AUDIO_REPAIR_NOT_MP4,
    "not_mp4": words.AUDIO_REPAIR_CONTAINER,
    "sizes_match": words.AUDIO_REPAIR_CORRECT,
    "samples_missing": (words.AUDIO_REPAIR_CUT_SHORT),
    "samples_not_counted": words.AUDIO_REPAIR_SAMPLES,
    "box_truncated": words.AUDIO_REPAIR_BOX,
    "changed_while_read": words.AUDIO_REPAIR_CHANGED,
}


REASONS: Final = {key: message.text for key, message in _REASON_LABELS.items()}


def reason_label(code: str) -> Message | None:
    """0.9.10: the words of a reason, a part of a sentence, for Repair files."""

    return _REASON_LABELS.get(code)


def _name(path: str) -> str:
    return PureWindowsPath(path).name


def manual_options(
    kind: str, service: object, accept_uncertain_gaps: tuple[Path, ...] = ()
) -> dict[str, Any]:
    """The server opts in at dispatch. This local flag never goes over the wire."""
    options: dict[str, Any] = {}
    if kind == "duration_header":
        if not getattr(service, "writes_via_server", False):
            options["manual"] = True
        if accept_uncertain_gaps:
            options["accept_uncertain_gaps"] = accept_uncertain_gaps
    return options


def left_out(items: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """The files a preview left out, each with its reason."""

    found: list[str] = []
    for item in items:
        if item.get("status") == "ready":
            continue
        reason = str(item.get("reason"))
        places = (item.get("layout") or item.get("plan") or {}).get("damage") or ()
        locations = "".join(f"{hit['message']} " for hit in places)
        label = _REASON_LABELS.get(reason)
        note = label() if label else reason
        if reason in {
            "audio_missing",
            "header_claims_longer_stream",
            "long_length_tag_kept",
        } and item.get("messages"):
            note = item["messages"][-1]
        if reason == "may_be_missing_audio" and (item.get("plan") or {}).get("tlen_warning"):
            note = item["plan"]["tlen_warning"] + words.AUDIO_REPAIR_HEADER_HINT()
        found.append(f"{_name(str(item['path']))}: {locations}{note}")
    return tuple(found)


def _mp3_change(path: str, field: str, before: str, after: str) -> ChangeRow:
    # The confirmation uses the tooltip as the entire plain-text row for screen readers.
    return ChangeRow(_name(path), field, before, after, f"{path}\n{field}\n{before}\n{after}")


def _rows(kind: str, items: Sequence[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
    rows: list[ChangeRow] = []
    for item in items:
        name = _name(str(item["path"]))
        plan = item.get("plan") or {}
        if kind == "duration_header":
            before = item.get("reader_before") or {}
            after = item.get("reader_after") or {}
            old_length = plan.get("tlen_before_ms")
            new_length = plan.get("tlen_after_ms")
            if warning := plan.get("tlen_warning"):
                rows.append(
                    _mp3_change(
                        str(item["path"]),
                        words.AUDIO_REPAIR_TLEN(),
                        warning,
                        words.AUDIO_REPAIR_KEEP_TLEN(),
                    )
                )
            if old_length != new_length and isinstance(new_length, int):
                rows.append(
                    _mp3_change(
                        str(item["path"]),
                        words.AUDIO_REPAIR_TLEN(),
                        words.AUDIO_REPAIR_MS(value=old_length)
                        if isinstance(old_length, int)
                        else words.AUDIO_REPAIR_UNREADABLE_TAG(),
                        words.AUDIO_REPAIR_MS(value=new_length),
                    )
                )
            if plan.get("action") != "unchanged":
                prior_header = ((item.get("layout") or {}).get("vbr_header") or {}).get("kind")
                rows.append(
                    ChangeRow(
                        name,
                        words.AUDIO_REPAIR_TIME(),
                        _seconds(before.get("seconds")),
                        _seconds(after.get("seconds")),
                        str(item["path"]),
                    )
                )
                if plan.get("manual_repair") == "drop_leading_frame":
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            words.AUDIO_REPAIR_FIRST(),
                            plan["damage"][0]["message"],
                            words.AUDIO_REPAIR_REMOVE(header=str(plan["header"])),
                        )
                    )
                elif plan.get("manual_repair") == "replace_vbri" or (
                    prior_header == "VBRI" and plan.get("action") == "replaced"
                ):
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            words.AUDIO_REPAIR_VBRI(),
                            words.AUDIO_REPAIR_BROKEN(),
                            words.AUDIO_REPAIR_REPLACE(header=str(plan["header"])),
                        )
                    )
                elif plan.get("header") == "VBRI":
                    rows.append(
                        ChangeRow(
                            name,
                            words.AUDIO_REPAIR_VBRI(),
                            words.AUDIO_REPAIR_EXISTING(),
                            words.AUDIO_REPAIR_COUNTS(
                                frames=plan["frames"], size=storage_size(plan["bytes"])
                            ),
                            str(item["path"]),
                        )
                    )
                elif plan.get("manual_repair") == "remove_zero_gaps":
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            words.AUDIO_REPAIR_HEADER(),
                            str(prior_header or words.AUDIO_REPAIR_ABSENT()),
                            words.AUDIO_REPAIR_UPDATED(header=str(plan["header"])),
                        )
                    )
            if plan.get("manual_repair") == "remove_zero_gaps":
                warning = (
                    words.AUDIO_REPAIR_WARNING() if plan["length_evidence"] == "unknown" else ""
                )
                for hit in plan["damage"]:
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            words.AUDIO_REPAIR_LEADING()
                            if hit.get("kind") == "leading_zeros"
                            else words.AUDIO_REPAIR_GAP(),
                            warning + hit["message"],
                            words.AUDIO_REPAIR_ZEROS(),
                        )
                    )
            if checksums := int(plan.get("mpeg_checksums_repaired") or 0):
                rows.append(
                    ChangeRow(
                        name,
                        words.AUDIO_REPAIR_CHECKSUMS(),
                        words.AUDIO_REPAIR_MISMATCHES(n=checksums),
                        words.AUDIO_REPAIR_RECALCULATED(n=checksums),
                        str(item["path"]),
                    )
                )
        elif kind == "flac_rebuild":
            method = plan.get("method")
            rows.append(
                ChangeRow(
                    name,
                    "FLAC",
                    words.AUDIO_REPAIR_BAD_FRAMES(),
                    words.AUDIO_REPAIR_PADDING()
                    if method == "metadata_block_repair"
                    else words.AUDIO_REPAIR_ENCODED(n=int(plan.get("dropped_samples") or 0))
                    if plan.get("dropped_samples") or plan.get("streaminfo_md5_matches")
                    else words.AUDIO_REPAIR_UNPROVEN(),
                    str(item["path"]),
                )
            )
        elif kind == "mp4_container":
            declared, actual = two_sizes(
                int(plan.get("declared_bytes") or 0), int(plan.get("corrected_bytes") or 0)
            )
            rows.append(
                ChangeRow(
                    name,
                    words.AUDIO_REPAIR_SIZE(),
                    words.AUDIO_REPAIR_DECLARED(size=declared),
                    words.AUDIO_REPAIR_ACTUAL(size=actual),
                    str(item["path"]),
                )
            )
        else:
            rows.append(_copy_row(item))
    return tuple(rows)


def _copy_row(item: Mapping[str, Any]) -> ChangeRow:
    """0.9.9: a file and the copy its audio comes from: the copy's path and what proves that it is
    the same recording, how long both play, and what the decoder and the MD5 signature say."""

    plan = item.get("plan") or {}
    copy = _copy_of(item)
    now, after = item.get("library_decode") or {}, copy.get("decode") or {}
    errors = int(plan.get("errors_before") or 0), int(plan.get("errors_after") or 0)
    md5 = item.get("library_md5"), copy.get("md5")

    def side(index: int, decode: Mapping[str, Any]) -> str:
        seconds = decode.get("seconds")
        said = []
        if isinstance(seconds, (int, float)):
            length = _seconds(seconds) if seconds > 0 else "0:00"
            said.append(words.DECODE_COPY_LENGTH(length=length))
        if any(errors):
            said.append(
                words.DECODE_COPY_ERRORS(n=errors[index])
                if errors[index]
                else words.DECODE_COPY_CLEAN()
            )
        if any(md5):
            said.append(_MD5_WORDS.get(str(md5[index]), words.DECODE_COPY_NO_MD5)())
        return " · ".join(said)

    source = words.DECODE_COPY_FROM(path=str(plan.get("copy") or ""))
    proof = _PROOFS.get(str(plan.get("same_recording")))
    return _mp3_change(
        str(item["path"]),
        source if proof is None else f"{source}\n{proof()}",
        side(0, now),
        side(1, after),
    )


# What proves that a copy is the same recording (``AudioRepairOperations._same_sound``).
_PROOFS: Final[dict[str, Message]] = {
    "encoding": words.DECODE_COPY_SAME_ENCODING,
    "fingerprint": words.DECODE_COPY_SAME_FINGERPRINT,
}
_MD5_WORDS: Final[dict[str, Message]] = {
    "match": words.DECODE_COPY_MD5_MATCHES,
    "mismatch": words.DECODE_COPY_MD5_FAILS,
}


def _copy_of(item: Mapping[str, Any]) -> Mapping[str, Any]:
    """The chosen copy's own facts among the ones the preview compared."""

    chosen = (item.get("plan") or {}).get("copy")
    return next((copy for copy in item.get("copies") or () if copy.get("path") == chosen), {})


def _fewer_errors(item: Mapping[str, Any]) -> bool:
    plan = item.get("plan") or {}
    return int(plan.get("errors_after") or 0) < int(plan.get("errors_before") or 0)


def _seconds(value: object) -> str:
    if not isinstance(value, (int, float)) or value <= 0:
        return words.AUDIO_REPAIR_NONE()
    minutes, seconds = divmod(round(float(value)), 60)
    return f"{minutes}:{seconds:02d}"


def confirmation(
    kind: str, preview: Mapping[str, Any], *, undo_here: bool = False
) -> WriteConfirmationSpec:
    """The one structured confirmation of a repair preview's ready files. ``undo_here``
    (0.9.8): the page has its own Undo (the repairs of Tools), so the words say so."""

    items = list(preview.get("items") or [])
    ready = [item for item in items if item.get("status") == "ready"]
    count = len(ready)
    if kind == "duration_header":
        if any(
            (item.get("plan") or {}).get("manual_repair")
            in {"drop_leading_frame", "remove_zero_gaps"}
            for item in ready
        ):
            title = words.AUDIO_REPAIR_MP3_TITLE(n=count)
            summary = words.AUDIO_REPAIR_MP3_SUMMARY()
        elif any((item.get("plan") or {}).get("mpeg_checksums_repaired") for item in ready):
            title = words.AUDIO_REPAIR_MP3_TITLE(n=count)
            summary = words.AUDIO_REPAIR_CHECKSUM_SUMMARY()
        else:
            title = words.AUDIO_REPAIR_DURATION_TITLE(n=count)
            summary = words.AUDIO_REPAIR_SUMMARY(n=count)
        unchanged: tuple[str, ...] = (
            words.AUDIO_REPAIR_KEEP_AUDIO(),
            words.AUDIO_TRIM_TAGS(),
            words.AUDIO_TRIM_NAMES(),
        )
        if any(
            plan.get("tlen_before_ms") != plan.get("tlen_after_ms")
            for plan in (item.get("plan") or {} for item in ready)
        ):
            summary += words.AUDIO_REPAIR_ONLY_LENGTH()
            unchanged = (words.AUDIO_REPAIR_KEEP_AUDIO(), words.AUDIO_TRIM_NAMES())
    elif kind == "flac_rebuild":
        joined = sum(
            1 for item in ready if (item.get("plan") or {}).get("method") == "metadata_block_repair"
        )
        title = words.AUDIO_REPAIR_FLAC_TITLE(n=count)
        summary = (
            (words.AUDIO_REPAIR_JOINED(n=joined) if joined else "")
            + (words.AUDIO_REPAIR_REENCODED(n=count - joined) if count - joined else "")
            + words.AUDIO_REPAIR_COMMENTS()
        )
        unchanged = (words.AUDIO_REPAIR_PICTURES(), words.AUDIO_TRIM_NAMES())
    elif kind == "mp4_container":
        title = words.AUDIO_REPAIR_MP4_TITLE(n=count)
        summary = words.AUDIO_REPAIR_MP4_SUMMARY(n=count)
        unchanged = (
            words.AUDIO_REPAIR_EVERY_SAMPLE(),
            words.AUDIO_REPAIR_COVERS(),
            words.AUDIO_TRIM_NAMES(),
        )
    else:
        title = words.AUDIO_REPAIR_BACKUP_TITLE(n=count)
        # A FLAC whose only damage is its MD5 decodes with no error before and after.
        by_errors = all(_fewer_errors(item) for item in ready)
        summary = (words.AUDIO_REPAIR_BACKUP_SUMMARY if by_errors else words.DECODE_COPY_SUMMARY)(
            n=count
        )
        unchanged = (
            words.AUDIO_REPAIR_COVERS(),
            words.AUDIO_TRIM_NAMES(),
            words.AUDIO_REPAIR_COPIES(),
        )
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=_rows(kind, ready),
        steps=(
            words.AUDIO_REPAIR_COMPARE(),
            words.AUDIO_REPAIR_VERIFY(),
            words.AUDIO_REPAIR_RECOVERY(),
            words.AUDIO_REPAIR_RECORD(),
        ),
        problems=left_out(items),
        unchanged=unchanged,
        reversibility=words.AUDIO_REPAIR_UNDO_HERE() if undo_here else words.AUDIO_REPAIR_UNDO(),
        can_undo=True,
        confirm_label=title,
        item_heading=words.DECODE_FILE() if kind == "backup_replacement" else "",
    ).for_files(item.get("path") for item in ready)


def outcome_text(kind: str, result: Mapping[str, Any], *, undo_here: bool = False) -> str:
    """The status line after an execute (``undo_here``: see ``confirmation``)."""

    repaired = int(result.get("repaired_count") or 0)
    failed = int(result.get("failed_count") or 0)
    waiting = not_started(result)
    status = {
        "duration_header": words.AUDIO_REPAIR_DURATION_DONE(),
        "flac_rebuild": words.AUDIO_REPAIR_FLAC_DONE(),
        "backup_replacement": words.AUDIO_REPAIR_BACKUP_DONE(),
        "mp4_container": words.AUDIO_REPAIR_MP4_DONE(),
    }[kind]
    if kind == "duration_header" and _applied_mp3_changes(result):
        status = words.AUDIO_REPAIR_MP3_DONE()
    if waiting or result.get("cancelled"):
        status = words.AUDIO_REPAIR_CANCELLED()
    text = words.AUDIO_REPAIR_OUTCOME(status=status, count=number_text(repaired))
    if failed:
        text += words.AUDIO_REPAIR_REFUSED(count=number_text(failed))
    # 0.9.1: a repair that stopped and could not be settled yet.
    kept = int(result.get("kept_in_recovery_count") or 0)
    if kept:
        text += words.AUDIO_REPAIR_UNFINISHED(count=number_text(kept))
    if waiting:
        text += words.AUDIO_REPAIR_NOT_STARTED(count=number_text(waiting))
    available = words.AUDIO_REPAIR_AVAILABLE_HERE if undo_here else words.AUDIO_REPAIR_AVAILABLE
    return text + available() if repaired or kept else text


def not_started(result: Mapping[str, Any]) -> int:
    """The files a cancelled execute left as they were."""

    return sum(item.get("state") == "not_started" for item in result.get("results") or ())


def nothing_done(result: Mapping[str, Any]) -> bool:
    """Whether an execute was cancelled before it touched any file."""

    counts = ("repaired_count", "failed_count", "kept_in_recovery_count")
    return bool(result.get("cancelled") or not_started(result)) and not any(
        result.get(key) for key in counts
    )


def completion(kind: str, result: Mapping[str, Any]) -> tuple[str, str]:
    """The completion message after an execute that repaired something (else empty)."""

    repaired = int(result.get("repaired_count") or 0)
    if not repaired:
        return "", ""
    failed = int(result.get("failed_count") or 0)
    title = {
        "duration_header": words.AUDIO_REPAIR_DURATION_SAVED(n=repaired),
        "flac_rebuild": words.AUDIO_REPAIR_FLAC_SAVED(n=repaired),
        "backup_replacement": words.AUDIO_REPAIR_BACKUP_SAVED(n=repaired),
        "mp4_container": words.AUDIO_REPAIR_MP4_SAVED(n=repaired),
    }[kind]
    if kind == "duration_header" and _applied_mp3_changes(result):
        title = words.AUDIO_REPAIR_MP3_SAVED(n=repaired)
    detail = words.AUDIO_REPAIR_SAVED()
    if failed:
        detail += words.AUDIO_REPAIR_EXCLUDED(n=failed)
    kept = int(result.get("kept_in_recovery_count") or 0)
    if kept:
        detail += words.AUDIO_REPAIR_PENDING(n=kept)
    if waiting := not_started(result):
        detail += words.AUDIO_REPAIR_LEFT(n=waiting)
    return title, detail


def _applied_mp3_changes(result: Mapping[str, Any]) -> bool:
    return any(
        item.get("state") == "REPAIRED"
        and (plan := item.get("details", {}).get("plan", {}))
        and (plan.get("mpeg_checksums_repaired") or plan.get("manual_repair"))
        for item in result.get("results", ())
    )


__all__ = [
    "ACTIONS",
    "REASONS",
    "RepairAction",
    "completion",
    "confirmation",
    "display_action",
    "left_out",
    "manual_options",
    "not_started",
    "nothing_done",
    "outcome_text",
    "reason_label",
]

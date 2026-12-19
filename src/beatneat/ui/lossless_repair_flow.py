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

from beatneat.ui.home_workspace import plural
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class RepairAction:
    """One repair's words."""

    kind: str
    noun: str
    title: str
    running: str
    nothing: str


ACTIONS: Final[dict[str, RepairAction]] = {
    "duration_header": RepairAction(
        "duration_header",
        "header",
        "Repair duration headers",
        "Repairing duration headers",
        "No selected MP3 is ready for repair.",
    ),
    "flac_rebuild": RepairAction(
        "flac_rebuild",
        "FLAC file",
        "Repair FLAC files",
        "Repairing FLAC files",
        "None of the selected FLAC files needs a repair.",
    ),
    "backup_replacement": RepairAction(
        "backup_replacement",
        "file",
        "Take audio from backup copies",
        "Taking audio from backup copies",
        "No selected file has a backup copy that decodes better.",
    ),
    # 0.8.63: the MP4 container's media-data size.
    "mp4_container": RepairAction(
        "mp4_container",
        "MP4 file",
        "Repair MP4 containers",
        "Repairing MP4 containers",
        "None of the selected files has an MP4 container size to correct.",
    ),
}
# Why a file was left out of a preview, in plain words.
REASONS: Final[dict[str, str]] = {
    "header_matches_audio": "its header already gives the right playing time",
    "not_an_mp3": "not an MP3",
    "not_a_flac": "not a FLAC file",
    "frames_verify": "its frames verify",
    "no_copy_found": "no copy in the mirror folders",
    "copies_not_cleaner": "the backup copies decode no better",
    "identical_to_library": "the backup copy holds the same bytes",
    "other_recording": "the backup copy is another recording",
    "no_mirror_folders": (
        "no mirror folder is set (Settings > Tags and names > Genres > Genre repair: mirror "
        "folders)"
    ),
    "no_backup_directory": "no backup folder is set (Settings > Backups and recovery)",
    "ffmpeg_unavailable": "ffmpeg is not available",
    "write_protected": "it is write-protected. Remove the protection, then repair it",
    "header_claims_longer_stream": "its header describes a longer file: it may be cut short",
    "header_claims_shorter_stream": "its header describes a shorter file: listen to it first",
    "gapless_frame_count": "its gapless information would change",
    "vbri_layout": "the VBRI header or its seek table cannot be rebuilt safely",
    "vbri_incomplete_stream": "the VBRI repair needs complete, consecutive audio frames",
    "damaged_audio_frames": "the damaged frames may contain sound. Use a complete copy",
    "gap_borrowed_start": "gap removal cannot be verified because the first frames need data "
    "from before the start of this recording",
    "gap_trailing_data": "extra bytes after the last frame prevent verification of gap removal",
    "leading_audio_unverified": "removing the first frame could change what you hear",
    "audio_missing": "audio appears to be missing. Replace this file with a complete copy",
    "length_unverified": "its length information could not be verified",
    "decode_length_unverified": "the decoder could not play the expected audio cleanly",
    "may_be_missing_audio": (
        "May be missing audio. Choose this file in Tools > Audio files > "
        "Repair MP3 duration headers to review the proposed changes."
    ),
    "decode_unavailable": "the decoder could not verify the audio",
    "rebuild_unverified": "the proposed repair did not pass verification",
    "vbr_header_layout": "the header lacks fields needed to keep the gapless information",
    "mpeg_crc_incomplete_stream": "the checksum repair needs complete, consecutive audio frames",
    "tag_block_before_audio": "a tag block sits before its audio",
    "no_frame_stream": "no MPEG audio found",
    "unsupported_format": "only MP3 and FLAC files are repaired",
    "unreadable": "the file could not be read",
    # 0.8.63: the MP4 container repair's.
    "not_an_mp4": "not an M4A or MP4 file",
    "not_mp4": "the file is not an MP4 container",
    "sizes_match": "its container size already matches the file",
    "samples_missing": (
        "audio samples lie past the end of the file: the copy is cut short and its audio is lost"
    ),
    "samples_not_counted": "its audio samples could not be counted",
    "box_truncated": "a container box other than the media data is cut short",
    "changed_while_read": "the file changed while it was read",
}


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
        note = REASONS.get(reason, reason)
        if reason in {
            "audio_missing",
            "header_claims_longer_stream",
            "long_length_tag_kept",
        } and item.get("messages"):
            note = item["messages"][-1]
        if reason == "may_be_missing_audio" and (item.get("plan") or {}).get("tlen_warning"):
            note = (
                item["plan"]["tlen_warning"] + " Choose this file in Repair MP3 duration headers."
            )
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
                        "Length tag (TLEN)",
                        warning,
                        "Keep the original length tag.",
                    )
                )
            if old_length != new_length and isinstance(new_length, int):
                rows.append(
                    _mp3_change(
                        str(item["path"]),
                        "Length tag (TLEN)",
                        f"{old_length:,} ms" if isinstance(old_length, int) else "Unreadable",
                        f"{new_length:,} ms",
                    )
                )
            if plan.get("action") != "unchanged":
                prior_header = ((item.get("layout") or {}).get("vbr_header") or {}).get("kind")
                rows.append(
                    ChangeRow(
                        name,
                        "Playing time",
                        _seconds(before.get("seconds")),
                        _seconds(after.get("seconds")),
                        str(item["path"]),
                    )
                )
                if plan.get("manual_repair") == "drop_leading_frame":
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            "First frame",
                            plan["damage"][0]["message"],
                            f"Remove the unplayed first frame and add {plan['header']}.",
                        )
                    )
                elif plan.get("manual_repair") == "replace_vbri" or (
                    prior_header == "VBRI" and plan.get("action") == "replaced"
                ):
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            "VBRI header",
                            "Unusable seek table, VBRI delay and quality fields",
                            f"Replace with {plan['header']} and a new seek table. "
                            "The VBRI fields are removed.",
                        )
                    )
                elif plan.get("header") == "VBRI":
                    rows.append(
                        ChangeRow(
                            name,
                            "VBRI header",
                            "Existing counts and seek table",
                            f"{plan['frames']:,} frames, {plan['bytes']:,} bytes "
                            "and rebuilt seek table",
                            str(item["path"]),
                        )
                    )
                elif plan.get("manual_repair") == "remove_zero_gaps":
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            "Duration header",
                            str(prior_header or "No header"),
                            f"{plan['header']} with updated counts and seek positions",
                        )
                    )
            if plan.get("manual_repair") == "remove_zero_gaps":
                warning = "May be missing audio. " if plan["length_evidence"] == "unknown" else ""
                for hit in plan["damage"]:
                    rows.append(
                        _mp3_change(
                            str(item["path"]),
                            "Gap before the first frame"
                            if hit.get("kind") == "leading_zeros"
                            else "Gap between frames",
                            warning + hit["message"],
                            "Remove the zero bytes. This cannot restore missing audio.",
                        )
                    )
            if checksums := int(plan.get("mpeg_checksums_repaired") or 0):
                rows.append(
                    ChangeRow(
                        name,
                        "Frame checksums",
                        plural(checksums, "mismatch", "mismatches"),
                        plural(checksums, "checksum recalculated", "checksums recalculated"),
                        str(item["path"]),
                    )
                )
        elif kind == "flac_rebuild":
            method = plan.get("method")
            rows.append(
                ChangeRow(
                    name,
                    "FLAC",
                    "frames don't verify",
                    "padding joined to the tags"
                    if method == "metadata_block_repair"
                    else f"encoded again · {int(plan.get('dropped_samples') or 0):,} samples lost",
                    str(item["path"]),
                )
            )
        elif kind == "mp4_container":
            rows.append(
                ChangeRow(
                    name,
                    "MP4 container size",
                    f"{int(plan.get('declared_bytes') or 0):,} bytes declared",
                    f"{int(plan.get('corrected_bytes') or 0):,} bytes, what the file holds",
                    str(item["path"]),
                )
            )
        else:
            rows.append(
                ChangeRow(
                    name,
                    "Audio",
                    f"{plan.get('errors_before')} decode errors",
                    f"the backup copy's audio · {plan.get('errors_after')} errors",
                    str(plan.get("copy") or item["path"]),
                )
            )
    return tuple(rows)


def _seconds(value: object) -> str:
    if not isinstance(value, (int, float)) or value <= 0:
        return "none"
    minutes, seconds = divmod(round(float(value)), 60)
    return f"{minutes}:{seconds:02d}"


def confirmation(kind: str, preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """The one structured confirmation of a repair preview's ready files."""

    items = list(preview.get("items") or [])
    ready = [item for item in items if item.get("status") == "ready"]
    count = len(ready)
    if kind == "duration_header":
        if any(
            (item.get("plan") or {}).get("manual_repair")
            in {"drop_leading_frame", "remove_zero_gaps"}
            for item in ready
        ):
            title = f"Repair {plural(count, 'MP3 file', 'MP3 files')}"
            summary = (
                "Remove only the listed unplayed first frames or zero bytes and make any listed "
                "header and checksum changes. Both files must decode to identical audio."
            )
        elif any((item.get("plan") or {}).get("mpeg_checksums_repaired") for item in ready):
            title = f"Repair {plural(count, 'MP3 file', 'MP3 files')}"
            summary = (
                "Recalculate the listed frame checksums and apply any listed playing-time "
                "repairs. Encoded audio is preserved and both files must decode to identical sound."
            )
        else:
            title = f"Repair {plural(count, 'duration header', 'duration headers')}"
            summary = (
                f"{plural(count, 'file gets', 'files get')} a header that gives the right playing "
                "time. Every audio frame stays byte for byte and both files must decode to "
                "identical audio."
            )
        unchanged: tuple[str, ...] = ("the audio", "tags", "file names")
        if any(
            plan.get("tlen_before_ms") != plan.get("tlen_after_ms")
            for plan in (item.get("plan") or {} for item in ready)
        ):
            summary += " Only the listed length tags (TLEN) change."
            unchanged = ("the audio", "file names")
    elif kind == "flac_rebuild":
        joined = sum(
            1 for item in ready if (item.get("plan") or {}).get("method") == "metadata_block_repair"
        )
        title = f"Repair {plural(count, 'FLAC file', 'FLAC files')}"
        summary = (
            (
                f"{plural(joined, 'file has', 'files have')} a forgotten padding block between "
                "the tags and the audio: it is joined to the tags, nothing is re-encoded and no "
                "sample is lost. "
                if joined
                else ""
            )
            + (
                f"{plural(count - joined, 'file is', 'files are')} encoded again with the same "
                "sample rate, bit depth and channels; the decoded audio is checked to match. "
                if count - joined
                else ""
            )
            + "Vorbis comments and pictures stay."
        )
        unchanged = ("tags and pictures", "file names")
    elif kind == "mp4_container":
        title = f"Repair {plural(count, 'MP4 container', 'MP4 containers')}"
        summary = (
            f"{plural(count, 'file declares', 'files declare')} more media data than "
            f"{'it holds' if count == 1 else 'they hold'}, often the size of a video track a "
            "downloader removed. Only that size field is corrected: every audio sample, tag "
            "and cover stays byte for byte, and both files must decode to identical audio."
        )
        unchanged = ("every audio sample", "tags and covers", "file names")
    else:
        title = f"Take audio from {plural(count, 'backup copy', 'backup copies')}"
        summary = (
            f"{plural(count, 'file gets', 'files get')} the audio of a backup copy that is the "
            "same recording and decodes with fewer errors; each file keeps its own tags and "
            "cover. The backup copies are only read."
        )
        unchanged = ("tags and covers", "file names", "the backup copies")
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=_rows(kind, ready),
        steps=(
            "Check each file is exactly as it was in the preview.",
            "Write the repaired file beside it and verify it (decoding both files).",
            "Move the original to managed recovery, byte-verified, then give the repaired file "
            "its name.",
            "Record the repair so Activity can undo it, and audit the file again.",
        ),
        problems=left_out(items),
        unchanged=unchanged,
        reversibility="Undo in Activity puts the original back from managed recovery.",
        confirm_label=title,
    )


def outcome_text(kind: str, result: Mapping[str, Any]) -> str:
    """The status line after an execute."""

    repaired = int(result.get("repaired_count") or 0)
    failed = int(result.get("failed_count") or 0)
    words = {
        "duration_header": "Duration header repair complete",
        "flac_rebuild": "FLAC repair complete",
        "backup_replacement": "Audio from backup copies complete",
        "mp4_container": "MP4 container repair complete",
    }[kind]
    if kind == "duration_header" and _applied_mp3_changes(result):
        words = "MP3 repair complete"
    text = f"{words} · {repaired} repaired"
    if failed:
        text += f", {failed} refused (unchanged)"
    # 0.9.1: a repair that stopped and could not be settled yet.
    kept = int(result.get("kept_in_recovery_count") or 0)
    if kept:
        text += f", {kept} not finished (the reason is in Activity)"
    return text + " · Undo is in Activity" if repaired or kept else text


def completion(kind: str, result: Mapping[str, Any]) -> tuple[str, str]:
    """The completion message after an execute that repaired something (else empty)."""

    repaired = int(result.get("repaired_count") or 0)
    if not repaired:
        return "", ""
    failed = int(result.get("failed_count") or 0)
    title = {
        "duration_header": f"Repaired {plural(repaired, 'duration header', 'duration headers')}.",
        "flac_rebuild": f"Repaired {plural(repaired, 'FLAC file', 'FLAC files')}.",
        "backup_replacement": f"Took the audio of {plural(repaired, 'file', 'files')} from "
        "backup copies.",
        "mp4_container": f"Repaired {plural(repaired, 'MP4 container', 'MP4 containers')}.",
    }[kind]
    if kind == "duration_header" and _applied_mp3_changes(result):
        title = f"Repaired {plural(repaired, 'MP3 file', 'MP3 files')}."
    detail = "Every file verified; the originals are in managed recovery and Undo is in Activity."
    if failed:
        detail += f" {plural(failed, 'file was', 'files were')} refused and left unchanged."
    kept = int(result.get("kept_in_recovery_count") or 0)
    if kept:
        detail += (
            f" {plural(kept, 'repair is', 'repairs are')} not finished. Activity gives the reason "
            "and the place of the original's copy in the backup folder."
        )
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
    "left_out",
    "manual_options",
    "outcome_text",
]

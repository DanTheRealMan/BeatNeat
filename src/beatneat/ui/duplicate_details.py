"""The words of the duplicate-copies tool (0.8.37, part RD2: 6A stage 2).

Until 0.8.37 Duplicates > More > Duplicate copies tool opened a window of its own
(``ui/duplicate_copies_dialog.py``, 0.7.61): every group of copies page by page, many groups
removed at once, Broken albums, Repair playlists and Restore last removal. The redesign moved
it onto the five-step tool page (``ui/tool_run.py``, its adapter in
``ui/tool_adapters_duplicates.py``) and the window retired; its labels, the readable account of a
group and the album-aware choice of the groups one removal plans moved here unchanged.

A group lists proven copies of one recording (identical audio, the same stored fingerprint or the
same reviewed MusicBrainz recording) with the copy the duplicate-copies rule keeps and why; whole
albums are kept together (0.7.66), and under the detailed quality model (0.7.88 part B) each copy's
audio-quality profile is in words.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from beatneat.application.duplicate_copies import REASON_MESSAGES
from beatneat.automation.duplicate_copy_operations import ALBUM_RULE_LABELS, REFUSAL_MESSAGES
from beatneat.domain.duplicate_copies import PROOF_LABELS, criterion_label
from beatneat.ui import review_messages as msg
from beatneat.ui.credit_details import code_text
from beatneat.ui.tool_common import entries as _entries
from beatneat.ui.tool_common import mapping as _mapping

GROUP_STATUS_LABELS: Final[Mapping[str, str]] = {
    "copies": "Copies of one recording",
    # 0.8.0: duplicates_audit_album_scope.
    "kept_by_album_scope": "Kept: copies on different albums",
    "keep_separate": "Kept separate",
    "unproven": "Unproven look-alikes",
    "removed": "Copies removed",
}
PROOF_SHORT: Final[Mapping[str, str]] = {
    "identical_file": "identical files",
    "identical_audio": "identical audio",
    "same_fingerprint": "same fingerprint",
    "matching_fingerprint": "matching fingerprints",
    "same_recording": "same reviewed recording",
}
# 0.7.66: what happens to one whole album of a group.
ALBUM_DECISION_LABELS: Final[Mapping[str, str]] = {
    "kept_only": "kept whole",
    "kept_best": "kept whole (the best whole copy)",
    "removed_whole": "removed whole",
    "overlap_kept": "kept whole (the albums only partly overlap)",
    "blocked_kept": "kept whole (another of its tracks cannot be removed)",
    "split_selection": "kept (not every file of the albums is named)",
}
# 0.7.88 part B: the quality model that ranked a group.
QUALITY_MODEL_LABELS: Final[Mapping[str, str]] = {
    "detailed": "detailed (the copies' audio-quality profiles)",
    "basic": "basic (lossless, bit rate, integrity)",
}
# 0.7.67: Broken Albums lists the real breaks first; an album removed whole is intended.
_ALBUM_STATUSES = {
    "broken": msg.DUP_ALBUMS_BROKEN,
    "whole_again": msg.DUP_ALBUMS_AGAIN,
    "removed_whole": msg.DUP_ALBUMS_WHOLE,
}
ALBUM_STATUS_LABELS: Final[Mapping[str, str]] = {
    code: label.text for code, label in _ALBUM_STATUSES.items()
}


def album_status(code: str) -> str:
    return _ALBUM_STATUSES[code]() if code in _ALBUM_STATUSES else code


def kept_kind(entry: Mapping[str, Any]) -> str:
    original = str(entry.get("kept_kind_label"))
    label = {
        "loose": msg.DUP_ALBUMS_LOOSE,
        "album_same": msg.DUP_ALBUMS_SAME,
        "album_other": msg.DUP_ALBUMS_OTHER,
        "unknown": msg.DUP_ALBUMS_UNKNOWN,
    }.get(str(entry.get("kept_kind")))
    return label() if label is not None and label.text == original else original


def megabytes(value: object) -> str:
    number = value if isinstance(value, int | float) and not isinstance(value, bool) else 0
    from beatneat.ui.storage_sizes import storage_size

    return storage_size(number)


def why_text(item: Mapping[str, Any]) -> str:
    """Why a group's copy is kept, or why the group is not removed, as words."""

    if item.get("status") != "copies":
        codes = [str(entry.get("code")) for entry in _entries(item.get("reasons"))]
        return ", ".join(dict.fromkeys(code_text(code) for code in codes))
    refused = [str(code) for code in item.get("not_removable") or []]
    if refused:
        return "not removed: " + ", ".join(code_text(code) for code in refused)
    return str(item.get("kept_because") or "")


def group_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one group: its copies, the proof, the carry and the reasons."""

    status = str(item.get("status"))
    lines = [
        f"{GROUP_STATUS_LABELS.get(status, status)} · {item.get('group_id')}",
        str(item.get("status_message") or ""),
    ]
    if item.get("proof_kind"):
        lines.append(
            f"Proof: {PROOF_LABELS.get(str(item['proof_kind']), item['proof_kind'])} · "
            f"{str(item.get('folder_relation', '')).replace('_', ' ')} · "
            f"{str(item.get('album_relation', '')).replace('_', ' ')}"
        )
    if item.get("kept_because"):
        lines.append(f"Kept because: {item['kept_because']}")
    if item.get("quality_model"):
        # 0.7.88 part B: the model that ranked the copies.
        lines.append(f"Quality model: {QUALITY_MODEL_LABELS.get(str(item['quality_model']), '')}")
    rule = item.get("album_rule")
    if rule:
        lines.append(f"Album rule: {ALBUM_RULE_LABELS.get(str(rule), str(rule))}")
    albums = _entries(item.get("album_units"))
    if albums:
        lines.append("Whole albums:")
        for album in albums:
            decision = str(album.get("decision"))
            lines.append(
                f"  {ALBUM_DECISION_LABELS.get(decision, decision)}: {album.get('album')} "
                f"({album.get('album_artist')}, {album.get('track_count')} tracks) in "
                f"{album.get('folder')}"
            )
            if album.get("because"):
                lines.append(f"    {album['because']}")
    lines.append("")
    for member in _entries(item.get("members")):
        mark = "KEEP" if member.get("kept") else "remove" if status == "copies" else "-"
        rate = (
            str(made.get("description"))
            if (made := _mapping(member.get("made_from")))
            else "lossless"
            if member.get("lossless")
            else f"{member.get('bitrate_kbps')} kbps"
            if member.get("bitrate_kbps")
            else "rate unknown"
        )
        lines.append(f"[{mark}] {member.get('path')}")
        if member.get("own_copy_of"):
            lines.append(f"    your copy of {member['own_copy_of']}")
        sound = _mapping(member.get("sound"))
        if sound.get("changed"):
            lines.append(f"    {sound.get('description')}")
        lines.append(
            f"    {member.get('format')} · {rate} · "
            f"{member.get('duration_seconds') or 0:.2f} s · integrity {member.get('integrity')}"
            f" · tags {member.get('tag_status')} · {megabytes(member.get('size_bytes'))}"
        )
        quality = _mapping(member.get("quality"))
        if quality:
            # 0.7.88 part B: the copy's audio-quality profile in words.
            analysed = "analysed" if quality.get("analysed") else "header facts only"
            lines.append(f"    quality: {quality.get('summary')} ({analysed})")
        unit = _mapping(member.get("album_unit"))
        if unit:
            position = _mapping(unit.get("position"))
            lines.append(
                f"    in the whole album {unit.get('album')} ({unit.get('track_count')} tracks), "
                f"disc {position.get('disc')} track {position.get('track')}"
            )
        elif member.get("album_role") == "loose_copy":
            lines.append("    a loose copy (not in a whole album)")
        because = member.get("kept_because") or member.get("removed_because")
        if because:
            lines.append(f"    {'kept' if member.get('kept') else 'removed'} because: {because}")
        if member.get("quality_reason") and not member.get("kept"):
            lines.append(f"    removed because {member['quality_reason']}")
        elif not because and member.get("decided_by") and not member.get("kept"):
            lines.append(f"    the kept copy has {criterion_label(str(member['decided_by']))}")
    carry = _mapping(item.get("carry"))
    if carry and carry.get("held"):
        # 0.7.68: a compilation album is not carried; the kept copy keeps its own tags.
        lines.append("")
        lines.append(
            f"Reviewed tags NOT carried (compilation album, held back; from "
            f"{carry.get('source_path')}): "
            + ", ".join(code_text(code) for code in carry.get("held_reasons") or [])
            + (f" ({carry.get('held_series')})" if carry.get("held_series") else "")
        )
        lines.append(f"    {carry.get('held_message')}")
    elif carry:
        lines.append("")
        lines.append(
            f"Reviewed tags carried to the kept copy first ({carry.get('kind')}, from "
            f"{carry.get('source_path')})"
            + (f" - refused: {code_text(carry['refused'])}" if carry.get("refused") else "")
            + ("" if carry.get("enabled", True) else " - off in Settings")
            + (
                " - a compilation album, carried: the kept copy is on a compilation too and a "
                "reviewer approved the values"
                if carry.get("compilation_exception")
                else ""
            )
        )
        for change in _entries(carry.get("changes")):
            lines.append(
                f"    {change.get('field')}: {change.get('from')!r} -> {change.get('to')!r}"
            )
    refused = [str(code) for code in item.get("not_removable") or []]
    for entry in _entries(item.get("refused")):
        refused.append(str(entry.get("code")))
    if refused:
        lines.append("")
        lines.append("Not removed:")
        for code in dict.fromkeys(refused):
            lines.append(f"  {code_text(code)}: {REFUSAL_MESSAGES.get(code, '')}")
    reasons = _entries(item.get("reasons"))
    if reasons:
        lines.append("")
        lines.append("Why the files are not grouped:")
        for entry in reasons:
            code = str(entry.get("code"))
            message = entry.get("message") or REASON_MESSAGES.get(code)
            lines.append(f"  {code_text(code)}: {message}")
            paths = entry.get("paths")
            if isinstance(paths, list):
                lines.extend(f"    {path}" for path in paths)
            detail = _mapping(entry.get("detail"))
            if detail:
                lines.append(f"    {dict(detail)}")
    return "\n".join(line for line in lines if line is not None)


def by_album_cluster(groups: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """At most ``limit`` groups, never cutting the groups of one album decision apart (a
    losing album is removed whole or not at all, 0.7.66)."""

    clusters: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for index, item in enumerate(groups):
        key = str(item.get("album_cluster_id") or f"group-{index}")
        if key not in clusters:
            clusters[key] = []
            order.append(key)
        clusters[key].append(item)
    chosen: list[dict[str, Any]] = []
    for key in order:
        members = clusters[key]
        if chosen and len(chosen) + len(members) > limit:
            break
        chosen.extend(members)
    return chosen[: max(limit, 0)] if len(chosen) > limit else chosen


__all__ = [
    "ALBUM_DECISION_LABELS",
    "ALBUM_STATUS_LABELS",
    "GROUP_STATUS_LABELS",
    "PROOF_SHORT",
    "QUALITY_MODEL_LABELS",
    "album_status",
    "by_album_cluster",
    "group_details_text",
    "kept_kind",
    "megabytes",
    "why_text",
]

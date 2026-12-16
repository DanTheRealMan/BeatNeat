"""The words of the written-file repair tools: Credits and Comment frames (0.8.37, part RD2).

Until 0.8.36 these texts lived beside the windows of Library > Credits (``ui/credits_dialog.py``,
0.7.55) and Library > Comment Frames (``ui/comment_frames_dialog.py``, 0.7.57). The redesign
moved both tools onto the five-step tool page (``ui/tool_run.py``; Credits in 0.8.36, Comment
frames in 0.8.37) and the windows retired with the ``CreditsDialog`` base the duplicate-copies and
Plex-artist windows shared. Their labels and the readable account of a selected file moved here
unchanged, with real plurals ("1 write", "2 writes").

* **Credits** (0.7.55): until 0.7.54 an ID3 write that set the producer replaced the whole
  involved-people list, several producers, composers or labels were collapsed into one value, and
  an ID3v2.3 save joined several values of a text frame with "/". ``file_details_text`` explains
  one audited file: its writes, the evidence, the losses, the planned changes and what is not
  repaired.
* **Comment frames** (0.7.57): until 0.7.56 every write saved the ID3v1 trailer's comment as a
  real ``COMM:ID3v1 Comment:eng`` frame. ``frame_details_text`` explains one audited file: the
  frame, the trailer, the writes, the evidence, the plan and why a frame is kept.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from beatneat.application.comment_frames import REASON_MESSAGES
from beatneat.application.comment_frames import STATUS_MESSAGES as FRAME_STATUS_MESSAGES
from beatneat.application.credits_audit import NOT_REPAIRED_REASONS

# -- Credits ----------------------------------------------------------------------------------

STATUS_LABELS: Final[Mapping[str, str]] = {
    "lost": "Credits lost",
    "ok": "Consistent",
    "unverifiable": "Unverifiable",
    "changed_since_write": "Changed since the write",
    "unreadable": "Unreadable",
}
EVIDENCE_LABELS: Final[Mapping[str, str]] = {
    "journal_before_state": "Journaled tags",
    "retained_backup": "Retained backup",
    "byte_identical_copy": "Identical copy",
}
FIELD_LABELS: Final[Mapping[str, str]] = {
    "involved_people": "involved people",
    "producer": "producer",
    "composer": "composer",
    "publisher": "label",
    # 0.7.56: restored genres and ID3v1 trailer comments.
    "TCON": "genres (TCON)",
    "ID3v1:comment": "ID3v1 comment",
}


def _writes(count: int) -> str:
    return f"{count:,} write" + ("" if count == 1 else "s")


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return (
        [entry for entry in value if isinstance(entry, Mapping)] if isinstance(value, list) else []
    )


def code_text(code: object) -> str:
    """A reason code as words: "joined_frame_not_writable" -> "joined frame not writable"."""

    return str(code).replace("_", " ").strip()


def not_repaired_reason(item: Mapping[str, Any], code: str) -> str:
    """What a ``not_repaired`` code means and what to do (0.7.56): the item's own text, else
    this build's."""

    for entry in _entries(item.get("not_repaired_reasons")):
        if str(entry.get("code")) == code and entry.get("message"):
            return str(entry["message"])
    return NOT_REPAIRED_REASONS.get(code, "")


def field_label(field: object) -> str:
    """A planned change's field: a credit by name, an ID3 frame by its key."""

    return FIELD_LABELS.get(str(field), str(field))


def values_text(value: object) -> str:
    """Credit values exactly: quoted values ("A", "B" is two values, "A; B" one), role pairs."""

    if value is None or value == [] or value == ():
        return "(none)"
    if isinstance(value, list | tuple):
        if all(isinstance(entry, list | tuple) for entry in value):
            return "; ".join(": ".join(str(part) for part in entry) for entry in value)
        return ", ".join(json.dumps(str(entry), ensure_ascii=False) for entry in value)
    return str(value)


def changes_text(item: Mapping[str, Any]) -> str:
    """ "involved people, composer, TSRC" from a planned repair, or "none"."""

    changes = _entries(_mapping(item.get("planned")).get("changes"))
    if not changes:
        return "none"
    return ", ".join(dict.fromkeys(field_label(change.get("field")) for change in changes))


def not_repaired_text(item: Mapping[str, Any]) -> str:
    """The losses a repair does not write back (any reason code, as words)."""

    notes = [code_text(code) for code in item.get("not_repaired") or [] if str(code).strip()]
    if item.get("probable_collapse"):
        notes.append("joined credit without evidence")
    return ", ".join(notes)


def refusal_text(entry: Mapping[str, Any]) -> str:
    """One refused or failed file's reason code as words, with the value it names, if any
    (a predicted refusal says so)."""

    extras = (["predicted"] if entry.get("predicted") else []) + (
        [field_label(entry.get("field"))] if entry.get("field") else []
    )
    reason = code_text(entry.get("reason") or "refused")
    return reason + (f" ({', '.join(extras)})" if extras else "")


def _credits_lines(title: str, credits: Mapping[str, Any]) -> list[str]:
    lines = [title]
    people = [
        (entry[1], entry[2]) if len(entry) >= 3 else tuple(entry)
        for entry in credits.get("people") or []
        if isinstance(entry, list | tuple)
    ]
    lines.append(f"  involved people: {values_text(people)}")
    for name in ("composer", "producer", "publisher"):
        lines.append(f"  {field_label(name)}: {values_text(credits.get(name))}")
    return lines


def file_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one audited file: evidence, losses, planned changes, not repaired."""

    status = str(item.get("status"))
    lines = [
        str(item.get("path")),
        f"Status: {STATUS_LABELS.get(status, status)}"
        + (f" · format {item.get('format')}" if item.get("format") else "")
        + (" · repairable" if item.get("repairable") else ""),
        str(item.get("reason") or ""),
    ]
    writes = _entries(item.get("writes"))
    if writes:
        lines.append(f"Produced by {_writes(len(writes))} of the tool (newest first):")
        for write in writes:
            fields = ", ".join(str(name) for name in write.get("credit_fields") or [])
            lines.append(
                f"  {write.get('occurred_at')} · {write.get('kind')} write "
                f"{str(write.get('operation_id'))[:12]}" + (f" · set {fields}" if fields else "")
            )
    evidence = _mapping(item.get("evidence"))
    if evidence:
        kind = str(evidence.get("kind"))
        lines.append(
            f"Evidence: {EVIDENCE_LABELS.get(kind, kind)} of write "
            f"{str(evidence.get('operation_id'))[:12]} ({evidence.get('occurred_at')})"
            + (f" · {evidence.get('path')}" if evidence.get("path") else "")
        )
    comparison = _mapping(item.get("comparison"))
    if comparison.get("lost_roles"):
        lines.append(f"Roles dropped: {values_text(comparison.get('lost_roles'))}")
    if comparison.get("producer_collapsed"):
        lines.append("Several producers were collapsed into one entry.")
    if comparison.get("composer_lost"):
        lines.append(f"Composer values lost: {values_text(comparison.get('composer_lost'))}")
    if comparison.get("publisher_lost"):
        lines.append(f"Label values lost: {values_text(comparison.get('publisher_lost'))}")
    if comparison.get("joined_frames"):
        frames = ", ".join(str(key) for key in comparison.get("joined_frames") or [])
        lines.append(f"Frames whose values were joined with '/': {frames}")
    if comparison.get("producer_changed_by_an_approved_write"):
        lines.append(
            "An approved write changed the producer; only its other entries were compared."
        )
    if item.get("probable_collapse"):
        lines.append(
            "A credit the tool wrote is joined with '; ', but no evidence of the original "
            "values remains, so it cannot be repaired."
        )
    changes = _entries(_mapping(item.get("planned")).get("changes"))
    if changes:
        lines.append("")
        lines.append("Planned changes:")
        for change in changes:
            frame = f" ({change.get('frame')})" if change.get("frame") else ""
            lines.append(f"  {field_label(change.get('field'))}{frame}")
            lines.append(f"    before: {values_text(change.get('before'))}")
            lines.append(f"    after:  {values_text(change.get('after'))}")
    not_repaired = [str(code) for code in item.get("not_repaired") or [] if str(code).strip()]
    if not_repaired:
        lines.append("")
        lines.append("Not repaired (left as they are):")
        for code in not_repaired:
            lines.append(f"  {code_text(code)} [{code}]")
            reason = not_repaired_reason(item, code)
            if reason:
                lines.append(f"    {reason}")
    for title, credits in (
        ("Credits in the file now:", _mapping(item.get("current"))),
        ("Credits in the evidence:", _mapping(evidence.get("credits"))),
    ):
        if credits:
            lines.append("")
            lines.extend(_credits_lines(title, credits))
    return "\n".join(lines)


def _folder_key(text: str) -> str:
    return text.strip().replace("/", "\\").rstrip("\\").casefold()


def in_folder(path: object, folder: str) -> bool:
    """Whether ``path`` lies below ``folder`` (case-insensitive; either slash)."""

    key = _folder_key(folder)
    if not key:
        return True
    candidate = _folder_key(str(path))
    return candidate == key or candidate.startswith(key + "\\")


# -- Comment frames ---------------------------------------------------------------------------

FRAME_STATUS_LABELS: Final[Mapping[str, str]] = {
    "copied": "Copied by a write",
    "already_present": "Already in the file",
    "unproven": "Unproven",
    "changed_since_write": "Changed since the write",
    "unreadable": "Unreadable",
    "removed": "Frame removed",
}


def _text(value: object) -> str:
    return "(none)" if value is None else f'"{value}"'


def reasons_text(item: Mapping[str, Any]) -> str:
    """Why a frame is kept (unproven, or a copy not removed), as words."""

    codes = [str(code) for code in (item.get("reason"), *(item.get("not_repaired") or [])) if code]
    return ", ".join(code_text(code) for code in codes)


def frame_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one audited file: the frame, the trailer, evidence and the plan."""

    status = str(item.get("status"))
    frame = _mapping(item.get("frame"))
    trailer = _mapping(item.get("trailer"))
    lines = [
        str(item.get("path")),
        f"Status: {FRAME_STATUS_LABELS.get(status, status)}"
        + (f" · format {item.get('format')}" if item.get("format") else "")
        + (" · repairable" if item.get("repairable") else ""),
        str(item.get("status_message") or FRAME_STATUS_MESSAGES.get(status, "")),
        f"Frame {frame.get('key') or 'COMM:ID3v1 Comment:eng'}: {_text(frame.get('value'))}",
        "ID3v1 trailer: "
        + (
            f"comment {_text(trailer.get('comment'))}"
            if trailer.get("present")
            else "none (the file has no ID3v1 trailer)"
        ),
    ]
    writes = _entries(item.get("writes"))
    if writes:
        lines.append(f"Produced by {_writes(len(writes))} of the tool (newest first):")
        for write in writes:
            lines.append(
                f"  {write.get('occurred_at')} · {write.get('kind')} write "
                f"{str(write.get('operation_id'))[:12]}"
            )
    evidence = _mapping(item.get("evidence"))
    if evidence:
        kind = str(evidence.get("kind"))
        lines.append(
            f"Evidence: {EVIDENCE_LABELS.get(kind, kind)} of write "
            f"{str(evidence.get('operation_id'))[:12]} ({evidence.get('occurred_at')})"
            + (f" · {evidence.get('path')}" if evidence.get("path") else "")
        )
        lines.append(
            "  before that write the file "
            + ("held" if evidence.get("frame_present") else "had no")
            + " such frame; its ID3v1 comment was "
            + _text(evidence.get("trailer_comment"))
            + (
                " (tags journaled with the trailer merged in: a listed frame proves nothing)"
                if evidence.get("trailer_merged_capture")
                else ""
            )
        )
    planned = _mapping(item.get("planned"))
    if planned:
        lines.append("")
        lines.append("Planned:")
        lines.append(f"  remove {planned.get('remove_frame')} = {_text(planned.get('value'))}")
        if planned.get("restore_trailer_comment") is not None:
            lines.append(
                "  first write the ID3v1 comment back: "
                + _text(planned.get("restore_trailer_comment"))
            )
    reasons = _entries(item.get("reasons"))
    if reasons:
        lines.append("")
        lines.append("Why it is kept:")
        for entry in reasons:
            code = str(entry.get("code"))
            lines.append(f"  {code_text(code)} [{code}]")
            message = entry.get("message") or REASON_MESSAGES.get(code)
            if message:
                lines.append(f"    {message}")
    return "\n".join(lines)


__all__ = [
    "EVIDENCE_LABELS",
    "FIELD_LABELS",
    "FRAME_STATUS_LABELS",
    "STATUS_LABELS",
    "changes_text",
    "code_text",
    "field_label",
    "file_details_text",
    "frame_details_text",
    "in_folder",
    "not_repaired_reason",
    "not_repaired_text",
    "reasons_text",
    "refusal_text",
    "values_text",
]

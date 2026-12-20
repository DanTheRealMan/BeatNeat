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
from beatneat.messages import Message
from beatneat.ui import review_messages as words

# -- Credits ----------------------------------------------------------------------------------

_STATUS: Final[Mapping[str, Message]] = {
    "lost": words.COVERS_CREDIT_LOST,
    "ok": words.COVERS_CREDIT_CONSISTENT,
    "unverifiable": words.COVERS_CREDIT_UNVERIFIABLE,
    "changed_since_write": words.COVERS_CREDIT_CHANGED,
    "unreadable": words.COVERS_CREDIT_UNREADABLE,
}
_EVIDENCE: Final[Mapping[str, Message]] = {
    "journal_before_state": words.COVERS_CREDIT_JOURNAL,
    "retained_backup": words.COVERS_CREDIT_BACKUP,
    "byte_identical_copy": words.COVERS_CREDIT_COPY,
}
_FIELDS: Final[Mapping[str, Message]] = {
    "involved_people": words.COVERS_CREDIT_PEOPLE,
    "producer": words.COVERS_CREDIT_PRODUCER,
    "composer": words.COVERS_CREDIT_COMPOSER,
    "publisher": words.COVERS_CREDIT_LABEL,
    # 0.7.56: restored genres and ID3v1 trailer comments.
    "TCON": words.COVERS_CREDIT_GENRES,
    "ID3v1:comment": words.COVERS_CREDIT_COMMENT,
}


# Keep the original labels available to callers that record information in English.
STATUS_LABELS: Final = {key: label.text for key, label in _STATUS.items()}
EVIDENCE_LABELS: Final = {key: label.text for key, label in _EVIDENCE.items()}
FIELD_LABELS: Final = {key: label.text for key, label in _FIELDS.items()}

_CREDIT_NOTES: Final = {
    "joined_frame_not_writable": words.COVERS_EXPLANATION_CREDIT_JOINED_FRAME_NOT_WRITABLE,
    "joined_frame_not_representable": words.COVERS_EXPLANATION_CREDIT_FRAME_ENCODING,
    "genre_values_not_writable": words.COVERS_EXPLANATION_CREDIT_GENRE_VALUES_NOT_WRITABLE,
    "genre_values_translated": words.COVERS_EXPLANATION_CREDIT_GENRE_VALUES_TRANSLATED,
    "genre_values_not_representable": words.COVERS_EXPLANATION_CREDIT_GENRE_ENCODING,
    "genre_values_joined": words.COVERS_EXPLANATION_CREDIT_GENRE_VALUES_JOINED,
    "id3v1_comment": words.COVERS_EXPLANATION_CREDIT_ID3V1_COMMENT,
    "id3v1_comment_not_writable": words.COVERS_EXPLANATION_CREDIT_ID3V1_COMMENT_NOT_WRITABLE,
    "id3v1_trailer_missing": words.COVERS_EXPLANATION_CREDIT_ID3V1_TRAILER_MISSING,
}
_FRAME_NOTES: Final = {
    "no_evidence": words.COVERS_EXPLANATION_FRAME_NO_EVIDENCE,
    "ambiguous_evidence": words.COVERS_EXPLANATION_FRAME_AMBIGUOUS_EVIDENCE,
    "different_comment": words.COVERS_EXPLANATION_FRAME_DIFFERENT_COMMENT,
    "not_a_copied_comment": words.COVERS_EXPLANATION_FRAME_NOT_A_COPIED_COMMENT,
    "trailer_comment_emptied": words.COVERS_EXPLANATION_FRAME_TRAILER_COMMENT_EMPTIED,
    "id3v1_trailer_missing": words.COVERS_EXPLANATION_FRAME_ID3V1_TRAILER_MISSING,
    "id3v1_comment_not_writable": words.COVERS_EXPLANATION_FRAME_ID3V1_COMMENT_NOT_WRITABLE,
}
_FRAME_EXPLANATIONS: Final = {
    "copied": words.COVERS_EXPLANATION_STATUS_COPIED,
    "already_present": words.COVERS_EXPLANATION_STATUS_ALREADY_PRESENT,
    "unproven": words.COVERS_EXPLANATION_STATUS_UNPROVEN,
    "changed_since_write": words.COVERS_EXPLANATION_STATUS_CHANGED_SINCE_WRITE,
    "unreadable": words.COVERS_EXPLANATION_STATUS_UNREADABLE,
}
_SHORT_REASONS: Final = {
    "no_evidence": words.COVERS_REASON_NO_EVIDENCE,
    "ambiguous_evidence": words.COVERS_REASON_AMBIGUOUS_EVIDENCE,
    "different_comment": words.COVERS_REASON_DIFFERENT_COMMENT,
    "not_a_copied_comment": words.COVERS_REASON_NOT_A_COPIED_COMMENT,
    "trailer_comment_emptied": words.COVERS_REASON_TRAILER_COMMENT_EMPTIED,
    "id3v1_trailer_missing": words.COVERS_REASON_ID3V1_TRAILER_MISSING,
    "id3v1_comment_not_writable": words.COVERS_REASON_ID3V1_COMMENT_NOT_WRITABLE,
    "joined_frame_not_writable": words.COVERS_REASON_JOINED_FRAME_NOT_WRITABLE,
    "joined_frame_not_representable": words.COVERS_REASON_JOINED_FRAME_NOT_REPRESENTABLE,
    "genre_values_not_writable": words.COVERS_REASON_GENRE_VALUES_NOT_WRITABLE,
    "genre_values_translated": words.COVERS_REASON_GENRE_VALUES_TRANSLATED,
    "genre_values_not_representable": words.COVERS_REASON_GENRE_VALUES_NOT_REPRESENTABLE,
    "genre_values_joined": words.COVERS_REASON_GENRE_VALUES_JOINED,
    "id3v1_comment": words.COVERS_REASON_ID3V1_COMMENT,
}


def _explanation(label: Message | None, source: object) -> str:
    """Older reports and custom text take precedence over today's reason labels."""

    raw = str(source)
    return label() if label and raw == label.text else raw


def status_label(status: str, *, frame: bool = False) -> str:
    label = (_FRAME_STATUS if frame else _STATUS).get(status)
    return label() if label else status


def evidence_label(kind: str) -> str:
    label = _EVIDENCE.get(kind)
    return label() if label else kind


def _reason_label(code: object) -> str:
    label = _SHORT_REASONS.get(str(code))
    return label() if label else code_text(code)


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
            return _explanation(_CREDIT_NOTES.get(code), entry["message"])
    return _explanation(_CREDIT_NOTES.get(code), NOT_REPAIRED_REASONS.get(code, ""))


def field_label(field: object) -> str:
    """A planned change's field: a credit by name, an ID3 frame by its key."""

    label = _FIELDS.get(str(field))
    return label() if label else str(field)


def values_text(value: object) -> str:
    """Credit values exactly: quoted values ("A", "B" is two values, "A; B" one), role pairs."""

    if value is None or value == [] or value == ():
        return words.COVERS_CREDIT_EMPTY()
    if isinstance(value, list | tuple):
        if all(isinstance(entry, list | tuple) for entry in value):
            return "; ".join(": ".join(str(part) for part in entry) for entry in value)
        return ", ".join(json.dumps(str(entry), ensure_ascii=False) for entry in value)
    return str(value)


def changes_text(item: Mapping[str, Any]) -> str:
    """ "involved people, composer, TSRC" from a planned repair, or "none"."""

    changes = _entries(_mapping(item.get("planned")).get("changes"))
    if not changes:
        return words.COVERS_CREDIT_NONE()
    return ", ".join(dict.fromkeys(field_label(change.get("field")) for change in changes))


def not_repaired_text(item: Mapping[str, Any]) -> str:
    """The losses a repair does not write back (any reason code, as words)."""

    notes = [_reason_label(code) for code in item.get("not_repaired") or [] if str(code).strip()]
    if item.get("probable_collapse"):
        notes.append(words.COVERS_CREDIT_JOINED())
    return ", ".join(notes)


def refusal_text(entry: Mapping[str, Any], *, display: bool = False) -> str:
    """One refused or failed file's reason code as words, with the value it names, if any
    (a predicted refusal says so)."""

    extras = []
    if entry.get("predicted"):
        extras.append(words.COVERS_CREDIT_PREDICTED() if display else "predicted")
    if entry.get("field"):
        field = str(entry["field"])
        extras.append(field_label(field) if display else FIELD_LABELS.get(field, field))
    reason = code_text(entry.get("reason") or "refused")
    if display:
        reason = (
            _reason_label(entry["reason"]) if entry.get("reason") else words.COVERS_CREDIT_REFUSED()
        )
    return reason + (f" ({', '.join(extras)})" if extras else "")


def _credits_lines(title: str, credits: Mapping[str, Any]) -> list[str]:
    lines = [title]
    people = [
        (entry[1], entry[2]) if len(entry) >= 3 else tuple(entry)
        for entry in credits.get("people") or []
        if isinstance(entry, list | tuple)
    ]
    lines.append(words.COVERS_CREDIT_INVOLVED(values=values_text(people)))
    for name in ("composer", "producer", "publisher"):
        lines.append(
            words.COVERS_CREDIT_CURRENT(
                field=field_label(name), values=values_text(credits.get(name))
            )
        )
    return lines


def file_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one audited file: evidence, losses, planned changes, not repaired."""

    status = str(item.get("status"))
    lines = [
        str(item.get("path")),
        words.COVERS_CREDIT_STATUS(value=status_label(status))
        + (words.COVERS_CREDIT_FORMAT(name=str(item.get("format"))) if item.get("format") else "")
        + (words.COVERS_CREDIT_REPAIRABLE() if item.get("repairable") else ""),
        str(item.get("reason") or ""),
    ]
    writes = _entries(item.get("writes"))
    if writes:
        lines.append(words.COVERS_CREDIT_WRITES(n=len(writes)))
        for write in writes:
            fields = ", ".join(str(name) for name in write.get("credit_fields") or [])
            lines.append(
                words.COVERS_CREDIT_WRITE(
                    when=str(write.get("occurred_at")),
                    kind=str(write.get("kind")),
                    operation=str(write.get("operation_id"))[:12],
                )
                + (words.COVERS_CREDIT_SET(names=fields) if fields else "")
            )
    evidence = _mapping(item.get("evidence"))
    if evidence:
        kind = str(evidence.get("kind"))
        lines.append(
            words.COVERS_CREDIT_EVIDENCE(
                kind=evidence_label(kind),
                operation=str(evidence.get("operation_id"))[:12],
                when=str(evidence.get("occurred_at")),
            )
            + (f" · {evidence.get('path')}" if evidence.get("path") else "")
        )
    comparison = _mapping(item.get("comparison"))
    if comparison.get("lost_roles"):
        lines.append(words.COVERS_CREDIT_ROLES(values=values_text(comparison.get("lost_roles"))))
    if comparison.get("producer_collapsed"):
        lines.append(words.COVERS_CREDIT_COLLAPSED())
    if comparison.get("composer_lost"):
        lines.append(
            words.COVERS_CREDIT_LOST_COMPOSER(values=values_text(comparison.get("composer_lost")))
        )
    if comparison.get("publisher_lost"):
        lines.append(
            words.COVERS_CREDIT_LOST_LABEL(values=values_text(comparison.get("publisher_lost")))
        )
    if comparison.get("joined_frames"):
        frames = ", ".join(str(key) for key in comparison.get("joined_frames") or [])
        lines.append(words.COVERS_CREDIT_FRAMES(frames=frames))
    if comparison.get("producer_changed_by_an_approved_write"):
        lines.append(words.COVERS_CREDIT_APPROVED())
    if item.get("probable_collapse"):
        lines.append(words.COVERS_CREDIT_NO_PROOF())
    changes = _entries(_mapping(item.get("planned")).get("changes"))
    if changes:
        lines.append("")
        lines.append(words.COVERS_CREDIT_PLANNED())
        for change in changes:
            frame = f" ({change.get('frame')})" if change.get("frame") else ""
            lines.append(f"  {field_label(change.get('field'))}{frame}")
            lines.append(words.COVERS_CREDIT_BEFORE(values=values_text(change.get("before"))))
            lines.append(words.COVERS_CREDIT_AFTER(values=values_text(change.get("after"))))
    not_repaired = [str(code) for code in item.get("not_repaired") or [] if str(code).strip()]
    if not_repaired:
        lines.append("")
        lines.append(words.COVERS_CREDIT_SKIPPED())
        for code in not_repaired:
            lines.append(f"  {_reason_label(code)} [{code}]")
            reason = not_repaired_reason(item, code)
            if reason:
                lines.append(f"    {reason}")
    for title, credits in (
        (words.COVERS_CREDIT_NOW(), _mapping(item.get("current"))),
        (words.COVERS_CREDIT_ORIGINAL(), _mapping(evidence.get("credits"))),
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

_FRAME_STATUS: Final[Mapping[str, Message]] = {
    "copied": words.COVERS_CREDIT_COPIED,
    "already_present": words.COVERS_CREDIT_PRESENT,
    "unproven": words.COVERS_CREDIT_UNPROVEN,
    "changed_since_write": words.COVERS_CREDIT_CHANGED,
    "unreadable": words.COVERS_CREDIT_UNREADABLE,
    "removed": words.COVERS_CREDIT_REMOVED,
}


FRAME_STATUS_LABELS: Final = {key: label.text for key, label in _FRAME_STATUS.items()}


def _text(value: object) -> str:
    return words.COVERS_CREDIT_EMPTY() if value is None else f'"{value}"'


def reasons_text(item: Mapping[str, Any]) -> str:
    """Why a frame is kept (unproven, or a copy not removed), as words."""

    codes = [str(code) for code in (item.get("reason"), *(item.get("not_repaired") or [])) if code]
    return ", ".join(_reason_label(code) for code in codes)


def frame_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one audited file: the frame, the trailer, evidence and the plan."""

    status = str(item.get("status"))
    frame = _mapping(item.get("frame"))
    trailer = _mapping(item.get("trailer"))
    lines = [
        str(item.get("path")),
        words.COVERS_CREDIT_STATUS(value=status_label(status, frame=True))
        + (words.COVERS_CREDIT_FORMAT(name=str(item.get("format"))) if item.get("format") else "")
        + (words.COVERS_CREDIT_REPAIRABLE() if item.get("repairable") else ""),
        _explanation(
            _FRAME_EXPLANATIONS.get(status),
            item.get("status_message") or FRAME_STATUS_MESSAGES.get(status, ""),
        ),
        words.COVERS_CREDIT_FRAME(
            key=str(frame.get("key") or "COMM:ID3v1 Comment:eng"), value=_text(frame.get("value"))
        ),
        words.COVERS_CREDIT_TRAILER()
        + (
            words.COVERS_CREDIT_TRAILER_COMMENT(value=_text(trailer.get("comment")))
            if trailer.get("present")
            else words.COVERS_CREDIT_MISSING()
        ),
    ]
    writes = _entries(item.get("writes"))
    if writes:
        lines.append(words.COVERS_CREDIT_WRITES(n=len(writes)))
        for write in writes:
            lines.append(
                words.COVERS_CREDIT_WRITE(
                    when=str(write.get("occurred_at")),
                    kind=str(write.get("kind")),
                    operation=str(write.get("operation_id"))[:12],
                )
            )
    evidence = _mapping(item.get("evidence"))
    if evidence:
        kind = str(evidence.get("kind"))
        lines.append(
            words.COVERS_CREDIT_EVIDENCE(
                kind=evidence_label(kind),
                operation=str(evidence.get("operation_id"))[:12],
                when=str(evidence.get("occurred_at")),
            )
            + (f" · {evidence.get('path')}" if evidence.get("path") else "")
        )
        lines.append(
            (
                words.COVERS_CREDIT_HELD
                if evidence.get("frame_present")
                else words.COVERS_CREDIT_ABSENT
            )(value=_text(evidence.get("trailer_comment")))
            + (words.COVERS_CREDIT_MERGED() if evidence.get("trailer_merged_capture") else "")
        )
    planned = _mapping(item.get("planned"))
    if planned:
        lines.append("")
        lines.append(words.COVERS_CREDIT_PLAN())
        lines.append(
            words.COVERS_CREDIT_REMOVE(
                key=str(planned.get("remove_frame")), value=_text(planned.get("value"))
            )
        )
        if planned.get("restore_trailer_comment") is not None:
            lines.append(
                words.COVERS_CREDIT_RESTORE() + _text(planned.get("restore_trailer_comment"))
            )
    reasons = _entries(item.get("reasons"))
    if reasons:
        lines.append("")
        lines.append(words.COVERS_CREDIT_KEPT())
        for entry in reasons:
            code = str(entry.get("code"))
            lines.append(f"  {_reason_label(code)} [{code}]")
            message = entry.get("message") or REASON_MESSAGES.get(code)
            if message:
                lines.append(f"    {_explanation(_FRAME_NOTES.get(code), message)}")
    return "\n".join(lines)


__all__ = [
    "EVIDENCE_LABELS",
    "FIELD_LABELS",
    "FRAME_STATUS_LABELS",
    "STATUS_LABELS",
    "changes_text",
    "code_text",
    "evidence_label",
    "field_label",
    "file_details_text",
    "frame_details_text",
    "in_folder",
    "not_repaired_reason",
    "not_repaired_text",
    "reasons_text",
    "refusal_text",
    "status_label",
    "values_text",
]

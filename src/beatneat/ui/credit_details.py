"""Words the file repair tools share: a reason code, a credit's name, a refused file's reason.

0.9.9: the full account of a file that Credits and Copied comments showed as text left with their
old page; ``ui/earlier_writes_tools.py`` says it in sentences.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from beatneat.messages import Message
from beatneat.ui import review_messages as words

_FIELDS: Final[Mapping[str, Message]] = {
    "involved_people": words.COVERS_CREDIT_PEOPLE,
    "producer": words.COVERS_CREDIT_PRODUCER,
    "composer": words.COVERS_CREDIT_COMPOSER,
    "publisher": words.COVERS_CREDIT_LABEL,
    # 0.7.56: restored genres and ID3v1 trailer comments.
    "TCON": words.COVERS_CREDIT_GENRES,
    "ID3v1:comment": words.COVERS_CREDIT_COMMENT,
}
_FIELD_LABELS: Final = {key: label.text for key, label in _FIELDS.items()}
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


def _reason_label(code: object) -> str:
    label = _SHORT_REASONS.get(str(code))
    return label() if label else code_text(code)


def code_text(code: object) -> str:
    """A reason code as words: "joined_frame_not_writable" -> "joined frame not writable"."""

    return str(code).replace("_", " ").strip()


def field_label(field: object) -> str:
    """A planned change's field: a credit by name, an ID3 frame by its key."""

    label = _FIELDS.get(str(field))
    return label() if label else str(field)


def refusal_text(entry: Mapping[str, Any], *, display: bool = False) -> str:
    """One refused or failed file's reason code as words, with the value it names, if any
    (a predicted refusal says so)."""

    extras = []
    if entry.get("predicted"):
        extras.append(words.COVERS_CREDIT_PREDICTED() if display else "predicted")
    if entry.get("field"):
        field = str(entry["field"])
        extras.append(field_label(field) if display else _FIELD_LABELS.get(field, field))
    reason = code_text(entry.get("reason") or "refused")
    if display:
        reason = (
            _reason_label(entry["reason"]) if entry.get("reason") else words.COVERS_CREDIT_REFUSED()
        )
    return reason + (f" ({', '.join(extras)})" if extras else "")


def _folder_key(text: str) -> str:
    return text.strip().replace("/", "\\").rstrip("\\").casefold()


def in_folder(path: object, folder: str) -> bool:
    """Whether ``path`` lies below ``folder`` (case-insensitive; either slash)."""

    key = _folder_key(folder)
    if not key:
        return True
    candidate = _folder_key(str(path))
    return candidate == key or candidate.startswith(key + "\\")


__all__ = ["code_text", "field_label", "in_folder", "refusal_text"]

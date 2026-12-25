"""Built-in explanations saved as English by the comparison service.

Use the actual file names, ranks and measured summaries to recognise a whole sentence.
Older or custom explanations need not follow today's template. Keep them verbatim.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any

from beatneat.domain.duplicate_copies import criterion_label
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import decision_fact, origin_text, ranking_sentence

_Record = Mapping[str, Any]

_CLASSES = (msg.DUP_QUALITY_LOSSLESS, msg.DUP_QUALITY_LOSSY)
_REPAIRS = {
    "always": msg.DUP_QUALITY_ALWAYS,
    "bitrate": msg.DUP_QUALITY_BITRATE,
    "transcode": msg.DUP_QUALITY_TRANSCODE,
}

_AUDIO = {
    value.text: value
    for value in (
        msg.DUP_AUDIO_DRM,
        msg.DUP_AUDIO_CLEAR,
        msg.DUP_AUDIO_MONO,
        msg.DUP_AUDIO_STEREO,
        msg.DUP_AUDIO_MD5,
        msg.DUP_AUDIO_MD5_MISMATCH,
        msg.DUP_AUDIO_NO_ERROR,
        msg.DUP_AUDIO_DAMAGED,
        msg.DUP_AUDIO_FAILURE,
        msg.DUP_AUDIO_REPAIR,
        msg.DUP_AUDIO_INTEGRITY,
        msg.DUP_AUDIO_CUT,
        msg.DUP_AUDIO_START,
        msg.DUP_AUDIO_COMPLETE,
        msg.DUP_AUDIO_ENCODER,
        msg.DUP_FACTOR_AUTHENTICITY,
        msg.DUP_FACTOR_AUTHENTICITY_SOURCE,
        msg.DUP_STEP_ORIGIN,
        *_CLASSES,
    )
}
_COUNTS = {
    "decoder error(s)": msg.DUP_PROOF_ERRORS,
    "dropout(s)": msg.DUP_AUDIO_DROPOUTS,
    "non-conformant frames": msg.DUP_AUDIO_FRAMES,
    "non-conformant frame(s)": msg.DUP_AUDIO_FRAMES,
}


def _render(label: Message, source: bool, **values: object) -> str:
    """Match the original ungrouped values before displaying the same facts locally."""
    return label.text.format(**values) if source else label(**values)


def _entries(value: object) -> list[_Record]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _mapping(value: object) -> _Record:
    return value if isinstance(value, Mapping) else {}


def _decimal(value: str) -> str:
    return display_number(float(value), decimals=1)


def _audio_fact(text: str) -> str:
    if word := _AUDIO.get(text):
        return word()
    number, _, unit = text.partition(" ")
    if unit in _COUNTS and len(number) <= 9 and number.isascii() and number.isdecimal():
        return _COUNTS[unit](n=int(number))
    if match := re.fullmatch(
        r"ends at about ([0-9]{1,4}(?:\.[0-9])?) kHz \(an old recording or a converted MP3\)", text
    ):
        return msg.DUP_AUDIO_LOSSLESS(cutoff=display_number(float(match[1])))
    if match := re.fullmatch(r"cutoff ([0-9]{1,4}\.[0-9]) kHz", text):
        return msg.DUP_AUDIO_CUTOFF(cutoff=_decimal(match[1]))
    if match := re.fullmatch(r"([0-9]{1,9}\.[0-9]) s of audio missing", text):
        return msg.DUP_AUDIO_MISSING(duration=_decimal(match[1]))
    if match := re.fullmatch(r"clipped \(([0-9]{1,9})/min\)", text):
        return msg.DUP_AUDIO_CLIPPED(count=display_number(int(match[1])))
    if match := re.fullmatch(r"([0-9]{1,4}(?:\.[0-9]{1,4})?) kHz", text):
        return display_number(float(match[1])) + " kHz"
    if match := re.fullmatch(r"([^\n]+ kbps) \(counts ([0-9]{1,9})\)", text):
        return msg.DUP_AUDIO_COUNTS(value=match[1], count=display_number(int(match[2])))
    return text


def audio_text(text: str) -> str:
    """Display the standard technical phrases in a measurement, preserving unknown values."""
    if not viewing_draft():
        return text
    text = origin_text(text)
    # This fact itself contains a comma. Only match the complete recorded wording.
    label = msg.DUP_AUDIO_LOSSY
    match = re.search(
        r"(?:^|, )a ([0-9]{1,4}\.[0-9]) kHz cutoff "
        r"\(upconverted, about ([0-9]{1,9}) kbps of audio\)(?:, |$)",
        text,
    )
    if match is None:
        return _facts(text)
    before, _, after = text.partition(label.text.format(cutoff=match[1], rate=match[2]))
    return (
        _facts(before)
        + label(cutoff=_decimal(match[1]), rate=display_number(int(match[2])))
        + _facts(after)
    )


def _facts(text: str) -> str:
    return ", ".join(_audio_fact(word) for word in text.split(", "))


def loss_reason(member: _Record) -> str:
    text = str(member.get("quality_reason") or member.get("removed_because") or "")
    if not text or not viewing_draft():
        return text
    for reason in (msg.DUP_QUALITY_EQUAL, msg.DUP_QUALITY_ALBUM):
        if text == reason.text:
            return reason()
    for best in _CLASSES:
        for other in _CLASSES:
            if text == msg.DUP_QUALITY_CLASS_LOSS.text.format(best=best.text, other=other.text):
                return msg.DUP_QUALITY_CLASS_LOSS(best=best(), other=other())
    stage = str(member.get("deciding_stage") or member.get("decided_by") or "")
    return _comparison(text, stage)


def _comparison(text: str, stage: str) -> str:
    label = criterion_label(stage)
    if not label:
        return text
    if text == msg.DUP_QUALITY_TIE.text.format(label=label):
        return msg.DUP_QUALITY_TIE(label=decision_fact(stage, label))
    prefix = msg.DUP_QUALITY_HAS.text.format(label=label)
    if text == prefix:
        return msg.DUP_QUALITY_HAS(label=decision_fact(stage, label))
    if not (text.startswith(prefix + " (") and text.endswith(")")):
        return text
    facts = text[len(prefix) + 2 : -1]
    best, separator, other = facts.partition("; this copy: ")
    if separator:
        return msg.DUP_QUALITY_BOTH(
            label=decision_fact(stage, label), best=audio_text(best), other=audio_text(other)
        )
    if facts.startswith("this copy: "):
        return msg.DUP_QUALITY_HERE(
            label=decision_fact(stage, label), other=audio_text(facts.removeprefix("this copy: "))
        )
    return text


def _name(member: _Record) -> str:
    return PureWindowsPath(str(member.get("path") or "")).name


def chosen_sentence(text: str, members: Sequence[_Record]) -> str:
    for member in members:
        if not member.get("kept"):
            continue
        name = _name(member)
        extension = PureWindowsPath(name).suffix[1:].upper()
        label = msg.DUP_QUALITY_CHOSEN
        if extension and text == label.text.format(name=name, kind=extension):
            return label(name=name, kind=extension)
        for kind in _CLASSES:
            if text == label.text.format(name=name, kind=kind.text):
                return label(name=name, kind=kind())
    return text


def _rank(member: _Record) -> int:
    value = member.get("rank")
    return value if type(value) is int else 0


def _brief(member: _Record, *, source: bool) -> str:
    quality = _mapping(member.get("quality"))
    summary = str(quality.get("summary") or "")
    if not summary:
        return _name(member)
    # The decision omits the optional dynamic range and loudness at the end.
    summary = re.sub(r"(?:, DR -?[0-9]+)?(?:, -?[0-9]+\.[0-9] LUFS)?$", "", summary)
    if source:
        return summary
    # The first segment includes encoder data. Do not translate tags supplied by an encoder.
    first, separator, rest = summary.partition(", ")
    if any(", " in str(quality.get(key)) for key in ("encoder", "encoder_settings")):
        return summary
    return origin_text(first) + separator + audio_text(rest)


def _detailed(members: Sequence[_Record], *, source: bool) -> str:
    kept: list[str] = []
    others: list[str] = []
    for member in members:
        value = _brief(member, source=source)
        if member.get("kept"):
            if kept:
                label = msg.DUP_QUALITY_ALSO
                value = _render(label, source, copy=value)
            kept.append(value)
            continue
        reason = str(member.get("quality_reason") or "")
        if reason:
            form = msg.DUP_QUALITY_LOST_FOR
            others.append(
                _render(form, source, copy=value, reason=reason if source else loss_reason(member))
            )
        else:
            form = msg.DUP_QUALITY_LOST
            others.append(_render(form, source, copy=value))
    held = msg.DUP_QUALITY_HELD
    first = held.text.format(copies="; and ".join(kept)) if source else held(copies=", ".join(kept))
    return ("; " if source else " · ").join([first, *others]) + "."


def _repair(members: Sequence[_Record], *, source: bool) -> str:
    planned = [item for item in members if item.get("repair_planned")]
    if not planned:
        return ""
    names = ", ".join(_name(item) for item in planned)
    label = msg.DUP_QUALITY_REPAIR
    words = _render(label, source, names=names)
    for member in planned:
        if reason := _REPAIRS.get(str(member.get("repair_reason"))):
            why = msg.DUP_QUALITY_WHY
            return " " + _render(
                why, source, repair=words, reason=reason.text if source else reason()
            )
    return " " + words + "."


def _origins(members: Sequence[_Record], *, source: bool) -> str:
    """What each copy made from a lossy file counts as (domain ``origin_sentence``)."""

    words = ""
    for member in members:
        phrase = str(_mapping(member.get("made_from")).get("description") or "")
        if phrase:
            words += " " + _render(
                msg.DUP_ORIGIN_COUNTS,
                source,
                name=_name(member),
                origin=phrase if source else origin_text(phrase),
            )
    return words


def comparison_reason(item: _Record, text: str) -> str:
    if not viewing_draft():
        return text
    if text.startswith("The whole album"):
        return _album_reason(item, text)
    members = sorted(_entries(item.get("members")), key=_rank)
    suffix = _repair(members, source=True)
    if suffix and not text.endswith(suffix):
        return text
    body = text.removesuffix(suffix)
    ending = _repair(members, source=False)
    origins = _origins(members, source=True)
    if origins and body.endswith(origins):
        body = body.removesuffix(origins)
        ending = _origins(members, source=False) + ending
    if body.startswith("Kept ") and members and _detailed(members, source=True) == body:
        return _detailed(members, source=False) + ending
    if body.startswith("Your Duplicate copies: formats"):
        label = msg.DUP_QUALITY_CLASSES
        for member in members:
            if not member.get("kept"):
                continue
            name = _name(member)
            for first, second in (_CLASSES, _CLASSES[::-1]):
                if body == label.text.format(first=first.text, second=second.text, name=name):
                    return label(first=first(), second=second(), name=name) + ending
    return ranking_sentence(body) + ending


_UNIT_CRITERIA = {
    label.text: label
    for label in (
        msg.DUP_UNIT_LOSSLESS,
        msg.DUP_UNIT_BITRATE,
        msg.DUP_UNIT_INTEGRITY,
        msg.DUP_UNIT_LOCATION,
        msg.DUP_UNIT_FOLDER,
        msg.DUP_UNIT_TAGS,
        msg.DUP_UNIT_STANDARD,
        msg.DUP_UNIT_PATH,
    )
}
_UNIT_ENDINGS = (
    msg.DUP_UNIT_LOOSE_BETTER,
    msg.DUP_UNIT_CLASS_COPY,
    msg.DUP_UNIT_LOOSE_REMOVED,
    msg.DUP_UNIT_EXTRA,
)


def _place(unit: _Record, *, source: bool) -> str:
    n = unit.get("track_count")
    if type(n) is not int:
        return ""
    title = str(unit.get("album"))
    artist = str(unit.get("album_artist"))
    album = _render(msg.DUP_UNIT_LABEL, source, album=title, artist=artist, n=n)
    return _render(msg.DUP_UNIT_PLACE, source, album=album, folder=str(unit.get("folder")))


def _unit_words(unit: _Record, units: Mapping[str, _Record], *, source: bool) -> str:
    where = _place(unit, source=source)
    code = unit.get("decision")
    if not where:
        return ""
    if code == "kept_only":
        return _render(msg.DUP_UNIT_ONLY, source, where=where)
    criterion = str(unit.get("decided_by_label") or "")
    if not source:
        wording = _UNIT_CRITERIA.get(criterion)
        criterion = (
            wording() if wording else decision_fact(str(unit.get("decided_by") or ""), criterion)
        )
    detail = _mapping(unit.get("detail"))
    if code == "kept_best":
        n = unit.get("albums_in_cluster")
        if type(n) is not int:
            return ""
        if unit.get("decided_by") == "format_class" and detail.get("format_class"):
            kind = str(detail["format_class"])
            label = {"lossless": msg.DUP_RANK_LOSSLESS, "lossy": msg.DUP_RANK_LOSSY}.get(kind)
            return _render(
                msg.DUP_UNIT_FORMAT,
                source,
                where=where,
                kind=kind if source or label is None else label(),
                count=n,
            )
        return _render(msg.DUP_UNIT_BEST, source, where=where, n=n, criterion=criterion)
    other = units.get(str(unit.get("beaten_by")))
    if not other:
        return ""
    there = _place(other, source=source)
    if code == "removed_whole":
        return _render(msg.DUP_UNIT_REMOVED, source, where=where, there=there, criterion=criterion)
    if code == "overlap_kept":
        absent = detail.get("positions_without_proven_copy")
        if isinstance(absent, list):
            return _render(
                msg.DUP_UNIT_OVERLAP, source, where=where, there=there, count=len(absent)
            )
    if code == "blocked_kept":
        return _render(msg.DUP_UNIT_BLOCKED, source, where=where, there=there)
    if code == "split_selection":
        return _render(msg.DUP_UNIT_SPLIT, source, where=where, there=there)
    return ""


def _album_reason(item: _Record, text: str) -> str:
    entries = _entries(item.get("album_units"))
    units = {str(entry.get("unit_id")): entry for entry in entries}
    if not units:
        return text
    result = []
    remaining = text
    for unit in sorted(entries, key=_album_order):
        sentence = _unit_words(unit, units, source=True)
        if not sentence or not remaining.startswith(sentence):
            return text
        remaining = remaining[len(sentence) :].removeprefix(" ")
        result.append(_unit_words(unit, units, source=False))
    for label in _UNIT_ENDINGS:
        if remaining.startswith(label.text):
            result.append(label())
            remaining = remaining[len(label.text) :].removeprefix(" ")
    return text if remaining else " ".join(result)


def _album_order(unit: _Record) -> tuple[int, str]:
    rank = unit.get("album_rank")
    return rank if type(rank) is int else 0, str(unit.get("folder"))

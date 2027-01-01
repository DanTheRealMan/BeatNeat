"""Render known Review diagnostics without changing stored records or worker replies.

The worker and the server both emit English. Match complete messages, or the documented
composition of a recording refusal. Never translate a substring of arbitrary provider text.
"""

import re
from collections.abc import Iterable
from pathlib import Path

from beatneat.application.companion_files import COMPANION_PATH_HOLD
from beatneat.audio.media import is_supported_media_path
from beatneat.messages import Message, viewing_draft
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as words
from beatneat.ui.messages_pages import REVIEW_LOOKING_UP
from beatneat.ui.messages_tools_audio import INTEGRITY_CHECK_CHANGED

_RECORDING = {
    item.text: item
    for item in (
        INTEGRITY_CHECK_CHANGED,
        words.JOINSTATUS_PENDING,
        words.JOINSTATUS_PENDING_LENGTH,
        words.JOINSTATUS_UNKNOWN,
        words.JOINSTATUS_DIFFERENT,
        words.JOINSTATUS_APPROVED_UNKNOWN,
        words.JOINSTATUS_APPROVED_DIFFERENT,
        words.JOINSTATUS_MISSING,
        words.JOINSTATUS_IN_USE,
        words.JOINSTATUS_VERIFY,
        words.JOINSTATUS_OTHER,
        words.JOINSTATUS_APPROVAL_CHANGED,
        words.JOINSTATUS_AVAILABILITY,
    )
}
_EXACT = {
    item.text: item
    for item in (
        REVIEW_LOOKING_UP,
        words.JOINSTATUS_REJECTED,
        words.JRIVER_NO_CHANGE,
        words.KODI_NO_CHANGE,
        words.CONVERSION_RECOVERY,
        words.CONVERSION_RECOVERY_CHANGED,
        words.CONVERSION_OUTSIDE,
        words.CONVERSION_PATH_OUTSIDE,
        words.JOINSTATUS_UNREADABLE,
        words.JOINSTATUS_ALBUM_FILE,
        words.JOINSTATUS_ALBUM_MEMBERS,
        words.JOINSTATUS_ALBUM_BUSY,
        words.JOINSTATUS_MOVED,
        pages.REVIEW_LOOKING_UP,
        words.JOINSTATUS_PROPOSAL,
        words.JOINSTATUS_REVIEW,
        words.JOINSTATUS_AGAIN,
    )
}
_LENGTH = words.JOINSTATUS_SAME_LENGTH.text.removeprefix("{reason}")
_COUNT = r"[1-9][0-9]{0,2}(?:,[0-9]{3}){0,4}"


def _recording(text: str) -> str:
    """One recording warning, optionally following a name or an earlier refusal."""
    if item := _RECORDING.get(text):
        return item()
    if text.endswith(_LENGTH) and (item := _RECORDING.get(text.removesuffix(_LENGTH))):
        return words.JOINSTATUS_SAME_LENGTH(reason=item())
    before, separator, reason = text.rpartition(": ")
    if separator and is_supported_media_path(before) and (item := _RECORDING.get(reason)):
        return words.JOINSTATUS_NAMED(name=before, reason=item())
    return text


def _names(text: str) -> str | None:
    names, separator, suffix = text.rpartition(" and ")
    if (
        separator
        and is_supported_media_path(names)
        and (match := re.fullmatch(rf"({_COUNT}) more", suffix))
    ):
        return words.JOINSTATUS_MORE(names=names, n=int(match[1].replace(",", "")))
    return text if is_supported_media_path(text) else None


def _changes(text: str) -> str | None:
    """The three ordered name groups from stale_confirmation_message, or a local recheck."""
    for item in (words.JOINSTATUS_MISMATCH, words.JOINSTATUS_MISMATCH_BULK):
        if text == item.text:
            return item()
    parts: list[str] = []
    while text and len(parts) < 3:
        names, changed, rest = text.partition(" changed since the preview.")
        if changed:
            prefix = "What would be written for " if parts else "what would be written for "
            if names.startswith(prefix):
                message = words.JOINSTATUS_REPLANNED
                names = names.removeprefix(prefix)
            else:
                message = words.JOINSTATUS_CHANGED
        elif text.endswith(" can't be read now."):
            message = words.JOINSTATUS_CANNOT_READ
            names = text.removesuffix(" can't be read now.")
            rest = ""
        else:
            return None
        if not (listed := _names(names)):
            return None
        parts.append(message(names=listed))
        text = rest.removeprefix(" ")
    return " ".join(parts) if parts and not text else None


def _known_cautions(tail: str) -> bool:
    """An older server suffix is kept verbatim. Never discard an unrecognized diagnostic."""
    holds = tail.removesuffix(" A saved cover it listed may have changed.")
    if not holds:
        return True
    *files, rest = holds.split(f" {COMPANION_PATH_HOLD}.")
    return not rest and all(
        name.startswith(" ") and is_supported_media_path(name[1:]) for name in files
    )


def _stale(text: str) -> str | None:
    stale = text.startswith("Nothing was written: ")
    body = text.removeprefix("Nothing was written: ")
    for advice in (*_RECORDING.values(), words.JOINSTATUS_AGAIN):
        before, found, tail = body.rpartition(" " + advice.text)
        if not found or (tail and (not stale or not _known_cautions(tail))):
            continue
        if changes := _changes(before):
            if stale:
                return words.JOINSTATUS_STALE(said=changes, advice=advice()) + tail
            return f"{changes} {advice()}"
    return None


def _summary(text: str) -> str:
    """recording_refusal_summary appends a count to the first refusal's explanation."""
    reason, separator, suffix = text.rpartition(" Check ")
    if separator and (match := re.fullmatch(rf"({_COUNT}) more before applying\.", suffix)):
        shown = _recording(reason)
        if shown != reason:
            return words.JOINSTATUS_CHECK_MORE(reason=shown, n=int(match[1].replace(",", "")))
    return _recording(text)


def display_status(text: str) -> str:
    """Translate a status at its last display boundary. Machine-readable text stays English."""
    if not viewing_draft():
        return text
    if item := _EXACT.get(text):
        return item()
    # The server can confirm an approval before reporting the refusal. A local recheck
    # prefixes the explanation with the assurance that nothing was written.
    wrappers: list[Message] = []
    body = text
    for item in (
        words.JOINSTATUS_APPROVED,
        words.JOINSTATUS_NOTHING,
        words.JOINSTATUS_REFUSED,
        words.JOINSTATUS_BULK,
    ):
        prefix = item.text.removesuffix("{reason}")
        if body.startswith(prefix):
            wrappers.append(item)
            body = body.removeprefix(prefix)
    if match := re.fullmatch(
        r"Only one approved file is left after ([1-9][0-9]{0,14}) left out "
        r"\((.+)\); apply it on its own\.",
        body,
        re.DOTALL,
    ):
        shown = words.JOINSTATUS_ONE(n=int(match[1]), reason=_summary(match[2]))
    elif message := _EXACT.get(body):
        shown = message()
    else:
        shown = _stale(body) or _summary(body)
    if shown == body:
        return text
    for item in reversed(wrappers):
        shown = item(reason=shown)
    return shown


def left_out(name: str, reason: str, *, stays_in_review: bool = False) -> str:
    """One confirmation line. A server recording refusal already includes its filename."""
    if stays_in_review:
        return words.JOINSTATUS_LEFT_REVIEW(
            name=name, reason=display_status(reason).rstrip().rstrip(".")
        )
    detail = display_status(reason.removeprefix(f"{name}: "))
    return words.JOINSTATUS_LEFT(reason=words.JOINSTATUS_NAMED(name=name, reason=detail))


def not_approved_lines(not_approved: Iterable[tuple[Path, str]]) -> tuple[str, ...]:
    """0.9.10: the tracks an Approve & Apply did not approve: one line for each reason, with
    their number and the first names."""

    names: dict[str, list[str]] = {}
    for path, reason in not_approved:
        names.setdefault(reason, []).append(path.name)
    return tuple(
        words.JOINSTATUS_NOT_APPROVED(
            n=len(found),
            names=", ".join(found if len(found) <= 3 else (*found[:3], "…")),
            reason=display_status(reason).rstrip().rstrip("."),
        )
        for reason, found in names.items()
    )


def recording_progress(kind: str, done: object, total: object, text: str) -> str:
    """Only a known progress event with matching counts replaces the incoming English."""
    if not viewing_draft():
        return text
    if type(done) is int and type(total) is int and 0 <= done <= total and total:
        if kind == "recording_check_started" and done == 0:
            if text == f"Checking recordings before Full Auto · 0 of {total:,}.":
                return words.JOINSTATUS_CHECKING(total=total)
        elif kind == "recording_check_progress":
            percent = f"{done / total:.0%}"
            if text == f"Checked recordings · {done:,} of {total:,} ({percent}).":
                return words.JOINSTATUS_CHECKED(done=done, total=total, number=int(percent[:-1]))
    return display_status(text) if kind == "track_deferred" else text


def display_cue(kind: str, summary: str) -> str:
    """Only BeatNeat's own two genre-free Deep Research cues. Never rewrite tag values."""
    if not viewing_draft() or kind != "deep_research_cue":
        return summary
    for item in (words.JOINSTATUS_CUE_FILENAME, words.JOINSTATUS_CUE_TAGS):
        prefix, separator, suffix = re.split(r"{artist}|{title}", item.text)
        if summary.startswith(prefix) and summary.endswith(suffix):
            fields = summary.removeprefix(prefix).removesuffix(suffix).split(separator)
            if len(fields) == 2:
                return item(artist=fields[0], title=fields[1])
    return summary

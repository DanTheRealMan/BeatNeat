"""Render a complete space refusal inside a service answer. Leave other evidence alone."""

from __future__ import annotations

import re

from beatneat.domain.byte_sizes import shown_bytes
from beatneat.messages import viewing_draft
from beatneat.ui import messages_tools_shared as msg

_SIZE = r"[0-9][0-9,]*(?:\.[0-9]+)? (?:bytes?|[KMGTP]B)"
_REFUSAL = re.compile(
    r"(?:Drive (?P<drive>[A-Za-z]:)|The drive for the (?P<folder>backup|destination) folder)"
    rf" is full\. (?:This copy needs at least (?P<needed>{_SIZE})\. )?"
    rf"(?:(?P<free>{_SIZE}) free|BeatNeat couldn't check the free space)"
    r"\. Nothing changed\."
)
_LEFT = re.compile(
    r'An unfinished file may be left at "(?P<path>.+)"\. Check it before you delete it\.', re.S
)


def _translated(found: re.Match[str]) -> str:
    from beatneat.ui.charts import format_bytes

    if drive := found["drive"]:
        where = msg.SPACE_DRIVE(drive=drive)
    elif found["folder"] == "backup":
        where = msg.SPACE_BACKUP()
    else:
        where = msg.SPACE_DESTINATION()
    parts = [where]
    if needed := found["needed"]:
        parts.append(msg.SPACE_NEEDED(size=format_bytes(shown_bytes(needed))))
    if free := found["free"]:
        parts.append(msg.SPACE_FREE(size=format_bytes(shown_bytes(free))))
    else:
        parts.append(msg.SPACE_UNKNOWN())
    return " ".join((*parts, msg.SPACE_UNCHANGED()))


def without_left_file(text: str) -> tuple[str, str]:
    """What a service said, and apart from it the translated sentence about a file that stayed."""
    if not viewing_draft() or (found := _LEFT.search(text)) is None:
        return text, ""
    return text[: found.start()].rstrip() + text[found.end() :], msg.SPACE_LEFT(path=found["path"])


def space_words(text: str) -> str:
    if not viewing_draft():
        return text
    text, left = without_left_file(text)
    return " ".join(filter(None, (_REFUSAL.sub(_translated, text), left)))

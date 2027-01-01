"""The notice that names the saved settings this version could not read (0.9.12).

Each is named once: the cache folder remembers a digest of what was saved, so a read-only window
remembers it too, and another value of the same setting is news again. A cache folder that can't
be written only means that the next start says it again.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Final

from beatneat.db.unread_settings import SAFE_VALUES, UnreadSettings
from beatneat.ui import messages_pages as texts
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_tracking import setting_topic

_FILE_NAME: Final = "settings-told.json"
_MAX_BYTES: Final = 64 * 1024
_MAX_NAMES: Final = 8
_MAX_NAME_LENGTH: Final = 60


def new_notice(unread: UnreadSettings, cache_dir: Path) -> str | None:
    """What to say at this start, or None when all of it has been said. Remembers it."""

    path = cache_dir / _FILE_NAME
    told = _told(path)
    now = {**unread.unknown, **unread.replaced}
    if unread.document:
        now[""] = unread.document  # no setting has an empty name
        # Saving the stand-ins for this document must not announce them as new damage.
        now.update(dict.fromkeys(SAFE_VALUES, "careful"))
    lines = [texts.UNREADABLE_SETTINGS()] if _news(told, now, ("",)) else []
    for message, saved in (
        (texts.UNKNOWN_CHOICES, unread.unknown),
        (texts.REPLACED_CHOICES, unread.replaced),
    ):
        if fresh := _news(told, now, tuple(saved)):
            lines.append(message(names=_names(fresh)))
    if told != now:
        with suppress(OSError):
            cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(now), encoding="utf-8")
    return " ".join(lines) or None


def _news(told: Mapping[str, object], now: Mapping[str, str], names: tuple[str, ...]) -> list[str]:
    return [name for name in names if name in now and told.get(name) != now[name]]


def _told(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as handle:
            found = json.loads(handle.read(_MAX_BYTES))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _names(fields: list[str]) -> str:
    """The settings as Settings names them; one this version doesn't have goes by its key in
    words."""

    names = []
    for field in fields[:_MAX_NAMES]:
        name = " ".join(field_caption(field, setting_topic(field)).split())
        names.append("".join(c for c in name if c.isprintable())[:_MAX_NAME_LENGTH] or "?")
    return ", ".join(names) + (", …" if len(fields) > _MAX_NAMES else "")


__all__ = ["new_notice"]

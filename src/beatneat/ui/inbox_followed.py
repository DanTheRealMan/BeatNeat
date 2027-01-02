"""The settings of other pages that the Inbox follows: their names, places and values in words."""

from __future__ import annotations

import json
from typing import Final

from beatneat.config import UserSettings
from beatneat.domain.inbox import InboxChoices, Wider
from beatneat.messages import Message
from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_choices import PROGRAMS, MenuContext, options, program_names

FOLLOW: Final[dict[str, tuple[Message, Message]]] = {
    "naming_template": (m.INBOX_NAMES, m.INBOX_AT_TAGS),
    "field_policy_title": (m.INBOX_FIELDS, m.INBOX_AT_TAGS),
    "full_auto_moderate_evidence": (m.INBOX_SURE, m.INBOX_AT_AUTO),
    "full_auto_cue_sheets": (m.INBOX_CUE, m.INBOX_AT_AUTO),
    "embed_artwork": (m.INBOX_COVERS, m.INBOX_AT_COVERS),
    "duplicate_copies_quality_order": (m.INBOX_QUALITY, m.INBOX_AT_COPIES),
    "duplicate_copies_carry_user_data": (m.INBOX_RATINGS, m.INBOX_AT_COPIES),
    "audio_leveling_target_lufs": (m.INBOX_LOUDNESS, m.INBOX_AT_AUDIO),
    "sound_new_songs": (m.INBOX_RECIPE, m.INBOX_AT_AUDIO),
    "batch_failure_limit": (m.INBOX_FAILURES, m.INBOX_AT_RUNS),
    "backup_retention_days": (m.INBOX_BACKUPS, m.INBOX_AT_BACKUPS),
    "plex_enabled": (m.INBOX_ACCOUNTS, m.INBOX_AT_SERVERS),
}
# What a followed setting says now, in the words of a table.
NOW: Final[dict[object, Message]] = {
    "propose": m.INBOX_NOW_PROPOSE,
    "fill_if_empty": m.INBOX_NOW_EMPTY,
    "strong_evidence_only": m.INBOX_NOW_STRONG,
    "never_change": m.INBOX_NOW_NEVER,
    "apply_confident_fields": m.INBOX_NOW_CONFIDENT,
    "hold_track": m.INBOX_NOW_HOLD,
    "skip": m.INBOX_NOW_SKIP,
    "review": m.INBOX_NOW_WAITS,
    "change_anyway": m.INBOX_NOW_MOVES,
    "lossless_bitrate_integrity": m.INBOX_NOW_BITRATE,
    "lossless_integrity_bitrate": m.INBOX_NOW_HEALTH,
    "carry_or_refuse": m.INBOX_NOW_CARRY,
    "carry_best_effort": m.INBOX_NOW_TRY,
    "off": m.INBOX_NOW_STAY,
    "no": m.INBOX_NOW_NO,
    "copies": m.INBOX_NOW_COPIES,
    "library": m.INBOX_NOW_LIBRARY,
}
# The setting of the table above that stands for a group of keys.
_GROUPS: Final = (
    ("naming_", "naming_template"),
    ("path_update_", "naming_template"),
    ("include_disc_", "naming_template"),
    ("field_policy_", "field_policy_title"),
    ("full_auto_cue_", "full_auto_cue_sheets"),
    ("full_auto_", "full_auto_moderate_evidence"),
    ("embed_", "embed_artwork"),
    ("artwork_", "embed_artwork"),
    ("duplicate_copies_carry_", "duplicate_copies_carry_user_data"),
    ("duplicate_", "duplicate_copies_quality_order"),
    ("audio_leveling_", "audio_leveling_target_lufs"),
    ("loudness_", "audio_leveling_target_lufs"),
    ("sound_", "sound_new_songs"),
    ("batch_", "batch_failure_limit"),
    ("backup_", "backup_retention_days"),
    ("recovery_", "backup_retention_days"),
    ("local_removal_", "backup_retention_days"),
)
_ALLOWS: Final[dict[tuple[str, str], Message]] = {
    ("copies", "better"): m.INBOX_ALLOWS_BETTER,
    ("copies", "new"): m.INBOX_ALLOWS_NEW,
    ("copies", "both"): m.INBOX_ALLOWS_BOTH,
    ("full_auto_moderate_evidence", "apply_confident_fields"): m.INBOX_ALLOWS_PARTIAL,
}


_PARTIAL: Final = "full_auto_moderate_evidence"
_SURE: Final[dict[str, Message]] = {
    "hold_track": m.INBOX_WAIT_FOR_ME,
    "apply_confident_fields": m.INBOX_WRITE_SURE,
}


def _readable(text: str) -> str:
    return text.replace("_", " ")


def _name(key: str) -> str:
    if key == "copies":
        return m.INBOX_DUPES()
    if key in InboxChoices.__dataclass_fields__:
        words: Message = getattr(m, "INBOX_" + key.upper())
        return words()
    group = next((entry for start, entry in _GROUPS if key.startswith(start)), "")
    if not group:
        return _readable(key)
    name, place = FOLLOW[group]
    words = m.INBOX_PART_SURE if key == _PARTIAL else name
    return f"{place()}: {words()}"


def _value(key: str, value: str) -> str:
    if key in {"destination", "playlist_folder", "playlist"}:
        return value
    if key == _PARTIAL and value in _SURE:
        return _SURE[value]()
    known = options(InboxChoices(), MenuContext(UserSettings())).get(key, {})
    if value in known:
        return known[value]
    if value in {"on", "off", "true", "false"}:
        return m.INBOX_ON() if value in {"on", "true"} else m.INBOX_OFF()
    if value.isdecimal() and int(value) in known:
        return known[int(value)]
    if key == "playlist_programs":
        try:
            programs = [str(program) for program in json.loads(value)]
        except (ValueError, TypeError):
            return value
        if all(program in PROGRAMS for program in programs):
            return program_names(programs) or m.INBOX_NO_PROGRAM()
        return value
    if value in NOW:
        return NOW[value]()
    return value if not key.islower() or "_" not in value else _readable(value)


def change_words(change: Wider) -> tuple[str, str, str]:
    """What allows more now, what the person allowed, and what it is now, in words."""

    return (
        _name(change.name),
        _value(change.name, change.allowed),
        _value(change.name, change.now),
    )


def allows_words(change: Wider) -> str:
    return _ALLOWS.get((change.name, change.now), m.INBOX_ALLOWS_THIS)()


__all__ = ["FOLLOW", "NOW", "allows_words", "change_words"]

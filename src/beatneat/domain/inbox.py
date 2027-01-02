"""What an Inbox folder may do: its choices, a run's grant and an arriving song (0.9.13).

A folder prepares only until the person gives it a permission in the window. The records here are
what the parts of the Inbox hand to each other. Nothing here reads or writes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal


def inbox_key(kind: str, *parts: object) -> str:
    """Stable saved row name shared by the worker and music folder takeover."""
    digest = hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()
    return "inbox." + kind + "." + digest[:48]


type CheckSchedule = Literal[
    "every_15_minutes",
    "every_30_minutes",
    "hourly",
    "every_2_hours",
    "every_6_hours",
    "every_12_hours",
    "daily",
    "at_start",
    "off",
]
type Mode = Literal["prepare_only", "clean_and_file", "my_choice"]
type Loudness = Literal["off", "playback_tags"]
type UnsureAlbum = Literal["sure_songs", "whole_album"]
type Copies = Literal["ask", "better", "new", "both"]
# Whose tags and cover stay when a new copy takes the place: the old ones (the new song fills
# their empty fields), the new ones, or the new ones with gaps filled from the old.
type CopyTags = Literal["old", "new", "new_fill_gaps"]
type PlaylistProgram = Literal[
    "plex", "kodi", "jellyfin", "emby", "navidrome", "jriver", "playlist_file"
]

# none: never given. given: counts now. asks: something allows more than the person allowed, so the
# folder prepares only until the answer. withdrawn: taken back. ended: the folder was removed from
# the Inbox folders, another one lies in its place, or this permission is not one that was given
# in this library.
type PermissionState = Literal["none", "given", "asks", "withdrawn", "ended"]

type Step = Literal[
    "landed",
    "read",
    "name",
    "compare",
    "repair",
    "measure",
    "write",
    "file",
    "tell",
    "playlist",
]
type ArrivalState = Literal[
    "arriving", "working", "waits", "filed", "removed_as_copy", "undone", "left"
]
STEPS: Final[tuple[Step, ...]] = (
    "landed",
    "read",
    "name",
    "compare",
    "repair",
    "measure",
    "write",
    "file",
    "tell",
    "playlist",
)
ARRIVAL_STATES: Final[tuple[ArrivalState, ...]] = (
    "arriving",
    "working",
    "waits",
    "filed",
    "removed_as_copy",
    "undone",
    "left",
)
PROGRAMS: Final[tuple[PlaylistProgram, ...]] = (
    "plex",
    "kodi",
    "jellyfin",
    "emby",
    "navidrome",
    "jriver",
    "playlist_file",
)


@dataclass(frozen=True, slots=True)
class InboxChoices:
    """Every row of Settings > Inbox, as one folder uses it: its own value, else the general one.

    ``mode`` alone never lets a folder write: that takes a permission (:class:`InboxGrant`).
    """

    # Where finished songs go. None: no saved music folder can take them, so they stay.
    destination: Path | None = None
    check_schedule: CheckSchedule = "every_15_minutes"
    check_time: str = "03:00"
    settle_minutes: int = 5
    # 0: do not wait for the rest of an album.
    album_wait_minutes: int = 60
    source_retry_days: int = 3
    mode: Mode = "prepare_only"
    repair: bool = True
    tempo_key: bool = True
    mood: bool = False
    loudness: Loudness = "off"
    tags: bool = True
    # False: "Do not move".
    move: bool = True
    unsure_album: UnsureAlbum = "sure_songs"
    remove_empty: bool = True
    copies: Copies = "ask"
    copy_tags: CopyTags = "old"
    # A playlist's name. None: no playlist.
    playlist: str | None = None
    playlist_programs: tuple[PlaylistProgram, ...] = ()
    playlist_folder: Path | None = None
    playlist_ids: tuple[tuple[PlaylistProgram, str], ...] = ()
    playlist_wait_hours: int = 24
    run_songs: int = 250
    daily_limit: int = 1_000
    pause_full_screen: bool = True
    # Full Auto that a person starts by hand may include Inbox folders.
    full_auto: bool = False


# The closed list of values of each choice. A switch isn't named here, nor are those that take a
# text of their own (destination, check_time, playlist and its folder and IDs) and the programs.
CHOICE_VALUES: Final[Mapping[str, tuple[object, ...]]] = MappingProxyType(
    {
        "check_schedule": (
            "every_15_minutes",
            "every_30_minutes",
            "hourly",
            "every_2_hours",
            "every_6_hours",
            "every_12_hours",
            "daily",
            "at_start",
            "off",
        ),
        "settle_minutes": (2, 5, 10, 30),
        "album_wait_minutes": (0, 30, 60, 120, 360, 1_440),
        "source_retry_days": (1, 3, 7),
        "mode": ("prepare_only", "clean_and_file", "my_choice"),
        "loudness": ("off", "playback_tags"),
        "unsure_album": ("sure_songs", "whole_album"),
        "copies": ("ask", "better", "new", "both"),
        "copy_tags": ("old", "new", "new_fill_gaps"),
        "playlist_wait_hours": (6, 24, 72),
        "run_songs": (25, 50, 100, 250),
        "daily_limit": (250, 500, 1_000, 5_000),
    }
)
SWITCHES: Final[frozenset[str]] = frozenset(
    {
        "repair",
        "tempo_key",
        "mood",
        "tags",
        "move",
        "remove_empty",
        "pause_full_screen",
        "full_auto",
    }
)

# The choices that a folder may have for itself. The others are the same for all folders.
FOLDER_CHOICES: Final[frozenset[str]] = frozenset(
    {
        "destination",
        "check_schedule",
        "check_time",
        "album_wait_minutes",
        "mode",
        "repair",
        "tempo_key",
        "mood",
        "loudness",
        "tags",
        "move",
        "unsure_album",
        "copies",
        "copy_tags",
        "playlist",
        "playlist_programs",
        "playlist_folder",
        "playlist_ids",
        "daily_limit",
    }
)
_CLOCK: Final = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_PLAYLIST_LENGTH: Final = 200
# A playlist file is known by its whole path.
_PLAYLIST_ID_LENGTH: Final = 32_767


def checked_choice(name: str, value: object) -> Any:
    """``value`` as :class:`InboxChoices` holds it, or a ValueError with a plain sentence.

    Takes what JSON has too: a path as text, the programs as a list.
    """

    problem = ValueError(f"This isn't a value of the Inbox choice {name}.")
    if name in SWITCHES:
        if type(value) is not bool:
            raise problem
        return value
    if name in CHOICE_VALUES:
        # True == 1 in Python, so the type is compared too.
        for known in CHOICE_VALUES[name]:
            if type(value) is type(known) and value == known:
                return known
        raise problem
    if name == "check_time":
        if not isinstance(value, str) or not _CLOCK.fullmatch(value):
            raise problem
        return value
    if name == "playlist_folder" and value is None:
        return None
    if name in ("destination", "playlist_folder"):
        if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
            raise problem
        if any(ord(letter) < 32 for letter in str(value)):
            raise problem
        return Path(value)
    if name == "playlist":
        if value is None:
            return None
        if not isinstance(value, str) or len(value) > _PLAYLIST_LENGTH:
            raise problem
        if any(ord(letter) < 32 for letter in value):
            raise problem
        return value.strip() or None
    if name == "playlist_programs":
        if not isinstance(value, (list, tuple)) or any(item not in PROGRAMS for item in value):
            raise problem
        return tuple(program for program in PROGRAMS if program in value)
    if name == "playlist_ids":
        if not isinstance(value, (list, tuple)):
            raise problem
        numbers: dict[str, str] = {}
        for pair in value:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise problem
            program, number = pair
            if program not in PROGRAMS or program in numbers:
                raise problem
            if not isinstance(number, str) or not 1 <= len(number) <= _PLAYLIST_ID_LENGTH:
                raise problem
            if any(ord(letter) < 32 for letter in number):
                raise problem
            numbers[program] = number
        return tuple((program, numbers[program]) for program in PROGRAMS if program in numbers)
    raise ValueError(f"The Inbox has no choice {name}.")


def choices_document(choices: InboxChoices) -> dict[str, Any]:
    """The choices as JSON can hold them. ``choices_of`` reads them back."""

    return {item.name: stored_choice(getattr(choices, item.name)) for item in fields(choices)}


def stored_choice(value: object) -> Any:
    if isinstance(value, Path):
        return str(value)
    return [stored_choice(item) for item in value] if isinstance(value, tuple) else value


def choices_of(document: Mapping[str, object]) -> InboxChoices:
    """The choices of a stored document. A missing, unknown or unreadable one is a ValueError."""

    names = {item.name for item in fields(InboxChoices)}
    if set(document) != names:
        raise ValueError("These Inbox choices are not complete.")
    values: dict[str, Any] = {
        name: None if name == "destination" and value is None else checked_choice(name, value)
        for name, value in document.items()
    }
    return InboxChoices(**values)


@dataclass(frozen=True, slots=True)
class Wider:
    """One choice or followed setting that allows more now than the person allowed.

    ``name`` is the name of a choice above, or the key of a setting of another page.
    """

    name: str
    allowed: str
    now: str


@dataclass(frozen=True, slots=True)
class InboxGrant:
    """What one folder may do in this run, and the permission it rests on.

    Ask ``inbox_rules.holds(grant, session)`` inside every transaction that writes. The grant
    itself proves nothing: the permission can be taken back while the run goes on.
    """

    id: int
    folder: Path
    choices: InboxChoices
    # The settings of other pages that the Inbox follows, with their values at the start of the run.
    followed: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class InboxFolder:
    path: Path
    choices: InboxChoices
    # The names of the choices that this folder has for itself.
    own: frozenset[str] = frozenset()
    permission: PermissionState = "none"
    # What waits for the person's answer. The folder keeps its old choices until then, or it
    # prepares only (``permission`` says "asks").
    asks: tuple[Wider, ...] = ()
    # When the last permission was given, whether or not it still counts.
    given_at: datetime | None = None
    # Why it prepares only although it was told otherwise: a choice that this version can't read
    # or doesn't know, a place where more than new songs lie, or another folder in the place of
    # the one that was allowed. None when there is nothing wrong.
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class ChoiceChange:
    """What became of a change. ``asks``: only counts after the answer to the permission dialog."""

    folder: InboxFolder
    saved: frozenset[str]
    asks: tuple[Wider, ...] = ()


@dataclass(frozen=True, slots=True)
class ArrivedSong:
    """One file of an Inbox folder and how far it came.

    ``path`` stays the place where it landed, also when the song has moved on (``library_path``).
    """

    path: Path
    folder: Path
    size_bytes: int
    modified_time_ns: int
    step: Step = "landed"
    state: ArrivalState = "arriving"
    # A code from the closed list of the run, never a sentence.
    reason: str = ""
    run_id: str = ""
    # Where the song is in the library, once it was filed.
    library_path: Path | None = None
    # 0 for a song that isn't saved yet.
    id: int = 0
    landed_at: datetime | None = None
    changed_at: datetime | None = None


__all__ = [
    "ARRIVAL_STATES",
    "CHOICE_VALUES",
    "FOLDER_CHOICES",
    "PROGRAMS",
    "STEPS",
    "SWITCHES",
    "ArrivalState",
    "ArrivedSong",
    "CheckSchedule",
    "ChoiceChange",
    "Copies",
    "CopyTags",
    "InboxChoices",
    "InboxFolder",
    "InboxGrant",
    "Loudness",
    "Mode",
    "PermissionState",
    "PlaylistProgram",
    "Step",
    "UnsureAlbum",
    "Wider",
    "checked_choice",
    "choices_document",
    "choices_of",
    "stored_choice",
]

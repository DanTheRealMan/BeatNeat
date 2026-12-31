"""What may leave this computer in a song's fact (0.9.10).

A lookup, a cover search and an AI report send a song's title, artist, album and the like. A tag
is free text, so any of them can hold a file's path or an e-mail address instead. Every place that
hands facts out goes through ``song_fact``: a fact that names a place on this computer, or an
e-mail address, counts as missing. ``providers/outgoing`` looks once more at the finished request.

Real titles stay: "AC/DC", "10:15 Saturday Night", "Live @ the Harbor", "50/50".
"""

from __future__ import annotations

import re
from pathlib import PurePath, PureWindowsPath
from typing import Final, overload

_AUDIO: Final = (
    r"(?:mp[234]|m4[abp]|mp4|flac|wav|wma|ogg|oga|opus|aac|aiff?|ape|wv|mpc|dsf|dff|alac)"
)
_POSIX_ROOTS: Final = (
    "home|users|mnt|media|volumes|root|tmp|var|srv|opt|etc|usr|run|share|private|storage|sdcard"
    r"|data|volume\d+"
)
_PLACE: Final = re.compile(
    "|".join(
        (
            r"(?<![A-Za-z])[A-Za-z]:(?:\\|/(?![/\s]))",  # C:\Music, c:/Music, not "A:/ Side B"
            r"(?<![A-Za-z:])[A-Za-z]:[^\\/:\s][^\\/:]*\\",  # C:Music\Album
            r"\A\s*[A-Za-z]:/?\s*\Z",  # D:, D:/
            r"(?<!\\)\\\\[^\\/\s][^\\/]*\\",  # \\server\share
            r"(?<![:/\w])//[\w.$-]+/[\w$]",  # //server/share
            r"\A\s*[\"']?/[^\\/\s][^\\/]*/[^\\/\s]",  # /anything/below, as the whole text
            r"(?:\A|[\s\"'(\[=,;:])\\[^\\/\s][^\\/]*\\[^\\/\s]",  # \Music\Album
            r"\bfile:/",
            r"(?:\A|[\s\"'(\[=,;])~[\\/]\w",  # ~/Music
            r"%\w+%[\\/]",  # %USERPROFILE%\Music
            r"\$(?:HOME|\{HOME\})[\\/]",
            r"(?:\A|[\\/\s\"'(])(?:users|home|documents and settings)\\[^\\/]",  # Users\Name
            rf"(?:\A|[\s\"'(\[=,;:])/(?:{_POSIX_ROOTS})/[^\s/]",  # /home/name, /mnt/music
            r"(?:\A|[\s\"'(\[=,;:])/[A-Za-z]/(?:users|music|multimedia|temp|documents)/",  # /c/
            r"[^\\/\s]\\[^\\/\s][^\\/]*\\[^\\/\s]",  # Music\Album\Song
            rf"\\[^\\/]*\.{_AUDIO}\b",  # Album\Song.mp3
            rf"/[^\\/]*[^\\/\s]/[^\\/]*\.{_AUDIO}\s*\Z",  # Music/Album/Song.mp3
        )
    ),
    re.IGNORECASE,
)
_EMAIL: Final = re.compile(
    r"""(?:[\w.+%'-]+|"[^"@]{1,64}")@"""
    r"(?:(?:[\w-]+\.)+[\w-]{2,}|\d{1,3}(?:\.\d{1,3}){3}"
    r"|\[(?:IPv6:[\da-f:.]+|\d{1,3}(?:\.\d{1,3}){3})\])",
    re.IGNORECASE,
)


def names_a_place(text: str) -> bool:
    """Whether ``text`` holds a drive letter, a path, a network share or a home folder."""

    return _PLACE.search(text) is not None


def has_email(text: str) -> bool:
    """Whether ``text`` holds an e-mail address."""

    return "@" in text and _EMAIL.search(text) is not None


def is_private(text: str) -> bool:
    """Whether ``text`` must stay on this computer."""

    return has_email(text) or names_a_place(text)


@overload
def song_fact(value: str) -> str | None: ...
@overload
def song_fact(value: None) -> None: ...
def song_fact(value: str | None) -> str | None:
    """One fact as it may leave this computer, or None when it names a place or an address."""

    if value is None or is_private(value):
        return None
    return value


def song_facts(values: tuple[str, ...]) -> tuple[str, ...]:
    """The facts of ``values`` that may leave this computer."""

    return tuple(value for value in values if not is_private(value))


def shareable_folders(path: PurePath) -> tuple[str, ...]:
    """The names of the folders ``path`` stands in, from the outside in, as they may be sent:
    none of a home folder's own chain ("Users", "Dana"), no share and no drive."""

    parts = path.parent.parts
    if not parts or not PureWindowsPath(parts[0]).anchor:
        return song_facts(parts)
    names = [part.strip("\\/").casefold() for part in parts]
    start = 1
    if names[0].rpartition("\\")[2] in {"homes", "home", "users"}:
        start = 2  # a server's share of home folders: \\server\homes\name
    for index, name in enumerate(names[1:5], start=1):
        if name in {"users", "documents and settings"} or (index == 1 and name == "home"):
            start = index + 2
    return song_facts(parts[start:])

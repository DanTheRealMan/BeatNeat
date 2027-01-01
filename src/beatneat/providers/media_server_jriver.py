"""JRiver Media Center's Media Network (MCWS) for "Keep up with moves" (0.8.63, phase 1).

The client speaks the documented MCWS calls only, through :class:`MediaServerRequester` with
JRiver's own URL-parameter allow-list (:data:`QUERY_NAMES`), and never opens JRiver's library
database. Facts it relies on (the design's sources; the laptop's real-install check confirms
the marked ones):

* ``Alive`` answers without a log-in with the program name, version and platform.
* ``Authenticate`` takes HTTP Basic with the Media Network user and answers a token that lasts
  about two days. The token is held in memory only; a refused token logs in again, so the
  password goes over the wire only at log-in. A log-in with no credentials that succeeds means
  JRiver's read-only "Everyone" access is on.
* ``Files/Search`` takes JRiver's search language and a field list and answers JSON (MC 26 and
  later). It has no paging, only a maximum count, so reads go folder by folder; an answer past
  the 1 MB limit is read again file by file.
* ``File/SetInfo`` sets fields of one entry by its key. **Every field change carries the
  "don't touch the file" flag** (:data:`DIRTY_FLAG`, added in MC 34.0.15): without it a field
  change marks the file dirty, and JRiver may move it and rewrite its tags. **Each call sets one
  field**: MC 34.0.71 ignores the flag on a ``List=CSV`` call that sets several fields at once
  and rewrites the file's tags when "Update tags when file info changes" is on (the real-install
  check). :meth:`JRiverClient._send` refuses any other shape, and ``List`` is not even an
  allowed URL parameter. A JRiver build without the flag gets no field change at all. Only the
  fields in :data:`WRITABLE_FIELDS` are ever sent: never a tag field (title, artist, album,
  genre and so on).
* ``Library/Import`` imports one file and, with the wait flag, answers when it is done
  (0.8.64, bus 0120: never a folder, which re-reads every entry JRiver lists there).
* JRiver's quirks: "No changes." comes back as a failure; an unknown field name can come back
  as success (so every change is read back); failures in XML come with HTTP 500.
* Every call is a GET with URL parameters (MC 34.0.71: POST isn't usable, so none is sent).

Phase 2 (0.8.64) adds, each behind its own guard in :meth:`JRiverClient._send`:

* ``Library/Fields`` also builds the allow-list of **the owner's own fields** a carry may write
  (:meth:`JRiverClient.own_fields`): only fields the owner names, that the library lists with
  the ``User`` flag in their ``Type`` and without ``SavedInTag``, and that are not one of
  JRiver's own or BeatNeat's managed fields. A field outside that list is refused like a tag
  field. (A new JRiver user field is saved in tags by default, so it is refused until the owner
  unticks "Save in file tags".)
* ``File/Delete`` removes an old library entry (a removed duplicate copy's, after its history
  was carried). **It is only ever sent with the file's key and no ``Mode``**: a ``Mode`` of
  ``Disk`` deletes the file and ``Recycle`` recycles it, so :func:`_refuse_unsafe_delete`
  refuses any mode outright, and ``Mode`` is not even an allowed URL parameter. The entry is
  read just before and refused unless it still names the expected file and that file no
  longer exists at that path (the copy is in managed recovery already).
* ``Playlists/List`` (each playlist's ID, name, path and type, ``Playlist`` or ``Smartlist``),
  ``Playlist/Files`` with ``Action=Serialize`` (the ordered keys), ``Playlist/Clear`` and
  ``Playlist/AddFiles`` (keys in order). Only playlists this session listed as type
  ``Playlist`` are read or edited (:func:`_refuse_unsafe_playlist_call`): a Smartlist is a rule
  and is never read through ``Playlist/Files`` nor edited.

**Deletes and playlist edits wait until a build is verified on a real install**
(:data:`VERIFIED_DELETE_BUILDS`, :data:`VERIFIED_PLAYLIST_EDIT_BUILDS`): on any other build the
client refuses them whatever the caller asks, and previews report them as waiting.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final, Literal
from urllib.parse import urlencode
from xml.etree.ElementTree import Element, ParseError, TreeBuilder, XMLParser  # nosec B405

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.providers.http import (
    MAXIMUM_PROVIDER_URL_LENGTH,
    HttpRequest,
    HttpResponse,
)
from beatneat.providers.media_server_http import (
    MULTI_LINE_CONTROLS,
    MediaServerRequester,
    MediaServerRequestError,
)

BASE: Final = "/MCWS/v1"
ALIVE: Final = f"{BASE}/Alive"
AUTHENTICATE: Final = f"{BASE}/Authenticate"
FIELDS: Final = f"{BASE}/Library/Fields"
SEARCH: Final = f"{BASE}/Files/Search"
GET_INFO: Final = f"{BASE}/File/GetInfo"
SET_INFO: Final = f"{BASE}/File/SetInfo"
IMPORT: Final = f"{BASE}/Library/Import"
# Phase 2 (0.8.64): an old entry's removal and static playlists.
DELETE: Final = f"{BASE}/File/Delete"
PLAYLISTS: Final = f"{BASE}/Playlists/List"
# 0.8.64 (bus 0109): the loaded library's name and path, so a carry is bound to its library.
LIBRARIES: Final = f"{BASE}/Library/List"
PLAYLIST_FILES: Final = f"{BASE}/Playlist/Files"
PLAYLIST_CLEAR: Final = f"{BASE}/Playlist/Clear"
PLAYLIST_ADD_FILES: Final = f"{BASE}/Playlist/AddFiles"
PLAYLIST_CALLS: Final = frozenset({PLAYLIST_FILES, PLAYLIST_CLEAR, PLAYLIST_ADD_FILES})
# The calls this client may send.
PATHS: Final = frozenset(
    {
        ALIVE,
        AUTHENTICATE,
        FIELDS,
        SEARCH,
        GET_INFO,
        SET_INFO,
        IMPORT,
        DELETE,
        PLAYLISTS,
        LIBRARIES,
        *PLAYLIST_CALLS,
    }
)
# The "don't touch the file" flag on File/SetInfo (its name confirmed on MC 34.0.71). With it
# JRiver changes the entry only, as long as the call sets one field.
DIRTY_FLAG: Final = ("Dirty", "0")
# JRiver's "List" parameter (a CSV list of several fields) is deliberately absent: MC 34.0.71
# ignores the flag on it. So is File/Delete's "Mode" (Disk deletes the file, Recycle recycles
# it). The requester refuses any parameter not listed here.
QUERY_NAMES: Final = frozenset(
    {
        "Token",
        "Query",
        "Fields",
        "Action",
        "File",
        "FileType",
        "Field",
        "Value",
        "Formatted",
        "Dirty",
        "Path",
        "Block",
        "Playlist",
        "PlaylistType",
        "Keys",
    }
)
_SET_INFO_NAMES: Final = frozenset({"File", "FileType", "Field", "Value", "Formatted", "Dirty"})
_DELETE_NAMES: Final = frozenset({"File", "FileType"})
_DELETE_MODES: Final = frozenset({"mode", "deletemode"})
# Playlist/AddFiles takes the keys in order, comma separated; a long playlist goes in chunks so
# each request stays well inside the 2,048-character URL limit (a comma is sent as "%2C").
_ADD_FILES_BUDGET: Final = 1_200


def _key_chunks(keys: Sequence[int]) -> list[str]:
    """``keys`` as comma-separated chunks, in order, each within :data:`_ADD_FILES_BUDGET`
    characters once encoded in a URL."""

    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for key in keys:
        text = str(key)
        if current and size + len(text) + 3 > _ADD_FILES_BUDGET:
            chunks.append(",".join(current))
            current, size = [], 0
        current.append(text)
        size += len(text) + 3
    if current:
        chunks.append(",".join(current))
    return chunks


FILENAME: Final = "Filename"
RATING: Final = "Rating"
PLAYS: Final = "Number Plays"
LAST_PLAYED: Final = "Last Played"
HISTORY_FIELDS: Final = (RATING, PLAYS, LAST_PLAYED)
WRITABLE_FIELDS: Final = frozenset({FILENAME, *HISTORY_FIELDS})
READ_FIELDS: Final = ("Key", FILENAME, *HISTORY_FIELDS)
# The tag fields BeatNeat manages: JRiver saving any of them in file tags means an edit in
# JRiver rewrites the files (the Check reports it).
MANAGED_TAG_FIELDS: Final = (
    "Name",
    "Artist",
    "Album",
    "Album Artist",
    "Genre",
    "Date",
    "Track #",
    "Disc #",
    "Composer",
    "Comment",
)
# How Library/Fields marks a field (seen on MC 34.0.71): each <Field> has Name, DataType,
# EditType, Type and DisplayName, and Type holds ";"-separated flags. "SavedInTag" means the
# field is saved in file tags; "User" marks a field the owner made (Manage Library Fields or
# Library/CreateField), which is saved in tags by default until the owner unticks it.
_SAVED_IN_TAG: Final = "SavedInTag"
_USER_FIELD: Final = "User"
# JRiver's own fields a carry never writes, even when the owner names one as their own: the
# file's properties, JRiver's bookkeeping and the fields BeatNeat manages. A name the
# library does not list, or one JRiver saves in file tags, is refused as well.
_NEVER_OWN_FIELDS: Final = frozenset(
    name.casefold()
    for name in (
        "Key",
        FILENAME,
        *HISTORY_FIELDS,
        *MANAGED_TAG_FIELDS,
        "Media Type",
        "Media Sub Type",
        "File Type",
        "File Size",
        "File Created",
        "File Modified",
        "Date Created",
        "Date Modified",
        "Date Imported",
        "Date Last Opened",
        "Duration",
        "Bitrate",
        "Bit Depth",
        "Sample Rate",
        "Channels",
        "Compression",
        "Image File",
        "Cover Art",
        "Lyrics",
        "Description",
        "Keywords",
        "Bookmark",
        "Skip Count",
        "Last Skipped",
        "Peak Level",
        "Replay Gain",
        "Volume Level (R128)",
        "Volume Level (ReplayGain)",
        "BPM",
        "Publisher",
        "Grouping",
        "Mood",
        "Copyright",
        "Total Tracks",
        "Total Discs",
        "Year",
        "Name (Sort)",
        "Artist (Sort)",
        "Album (Sort)",
        "Album Artist (auto)",
    )
)
MAX_OWN_FIELDS: Final = 16
MAX_OWN_FIELD_VALUE: Final = 1_024
# The historical threshold determines the legacy import/report workflow only. Exact builds
# enter the field-write allowlist after an observed no-media-change check on a real install.
# JRiver's release notes add the flag in MC 34.0.15: an entry changes without the file being
# marked dirty, which would make JRiver move and re-tag it.
FIRST_FLAG_BUILD: Final = (34, 0, 15)
# MC 34.0.71 (Windows), checked on a scratch library on 2026-11-28 with "Update tags when file
# info changes" on: set_fields, one field per call with Dirty=0, wrote Rating, Number Plays and
# Last Played to an mp3, a flac and an m4a and re-pointed each format's Filename, and no file
# changed. (A CSV list of several fields rewrote the tags, so it is never sent.)
# 0.8.64, the owner's own fields (they ride on this set; no set of their own), checked on the
# scratch library on 2026-11-29 with "Update tags when file info changes" on: a user field not
# saved in tags, sent as one field with Dirty=0, left the mp3, the flac and the m4a unchanged.
# So did a SavedInTag field sent alone with Dirty=0, but own_fields still refuses such a field.
VERIFIED_FIELD_WRITE_BUILDS: Final[frozenset[tuple[int, int, int]]] = frozenset({(34, 0, 71)})
# Phase 2 (0.8.64): File/Delete without a mode and the static-playlist edits are off on every
# build until a real-install check on test data shows, for that exact build, that the delete
# removes the library entry only and that Clear + AddFiles keeps the order. A build enters each
# set only after its own check.
# MC 34.0.71 (Windows), checked on a scratch library on 2026-11-29: File/Delete?File=<key>&
# FileType=Key, with no Mode, removed only the library entry, both for a file already moved away
# and for a file still on disk: that file was byte-identical afterwards, nothing changed in the
# media tree and the Recycle Bin count was unchanged. File/GetInfo still answered for the
# removed key while Files/Search no longer listed it, and every playlist place it held was gone.
VERIFIED_DELETE_BUILDS: Final[frozenset[tuple[int, int, int]]] = frozenset({(34, 0, 71)})
# MC 34.0.71 (Windows), checked on a scratch library on 2026-11-29: Playlist/Clear, then
# Playlist/AddFiles in 7 chunks, kept a static playlist's exact order, a key twice and a key
# three times included; a 40-key reversed rebuild and the restore matched exactly; the playlist
# kept its ID through the Clear (817044166 before and after); no file changed.
VERIFIED_PLAYLIST_EDIT_BUILDS: Final[frozenset[tuple[int, int, int]]] = frozenset({(34, 0, 71)})
# 0.8.64 (bus 0120): putting back JRiver's own values of fields it saves in file tags (Genre,
# Album, Artist, ...) after BeatNeat's single-file import. MC 34.0.71 (Windows), checked
# on 2026-11-29 on the scratch library jrlib8, with Update tags off and on: a one-field
# File/SetInfo with Dirty=0 of Genre, Album and Artist on an mp3, a flac and an m4a answered
# 200 and set the values, and no file changed. Every other build stays unverified: its
# files are not read again where JRiver's own values would need putting back.
VERIFIED_TAG_FIELD_BUILDS: Final[frozenset[tuple[int, int, int]]] = frozenset({(34, 0, 71)})
# 0.8.64 (bus 0124): a File/SetInfo put-back of JRiver's own tag values (and the Undo of one)
# may carry line breaks (MULTI_LINE_CONTROLS). MC 34.0.71 (Windows), checked on 2026-11-29 on
# a scratch library with Update tags off and on, synthetic values: "\r\n", "\n" and UTF-8
# values were put back with a GET (POST isn't usable) and read back exactly; no file changed.
# The results: the remote PC's bus 0110 report (the put-back-values probes).
# 0.8.64 (bus 0124): the longest URL such a put-back sends, the only request allowed past the
# provider-wide MAXIMUM_PROVIDER_URL_LENGTH (2,048), which stays for every other call,
# JRiver's included. The same check answered GET URLs up to 38,689 characters (JRiver has no
# 2,048 limit; that one is BeatNeat's transport). The results: the same report (the
# long-get probes). 16,384 keeps a margin under what was verified. To drop back, make it
# MAXIMUM_PROVIDER_URL_LENGTH.
PUT_BACK_URL_LIMIT: Final = 16_384
_VERSION = re.compile(r"([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,6})")
_INTEGRAL_FIELD = re.compile(r"([+-]?[0-9]{1,19})(?:\.0+)?")
# 0.8.64 (bus 0110): MC 34.0.71's description of a local library, its only path item.
_LOCAL_LIBRARY = re.compile(r"'(?P<name>.*)' is a local library located at (?P<path>.+)")
_SERIAL_PART = re.compile(r"-?[0-9]{1,19}")
_MAX_ENTRIES_PER_READ: Final = 100_000
_IMPORT_DEADLINE_SECONDS: Final = 300.0
# 0.8.64 (bus 0124): the longest field value File/SetInfo carries (the URL limit in force
# decides first), and the room kept for the session token when a URL's length is checked
# before it is sent.
_MAX_SET_INFO_VALUE: Final = 32_767
_TOKEN_ROOM: Final = 64
type SupportState = Literal["tested", "untested", "too_old"]


class JRiverError(MediaServerRequestError):
    """A refusal or invalid answer from Media Network, in plain words."""


class JRiverListedTwice(JRiverError):
    """JRiver lists one file under two entries, so neither can stand for it (0.9.12)."""


class JRiverTokenRefused(JRiverError):
    """JRiver refused the token of a change; the client logged in again. The caller reads the
    entry again and decides (a change is never resent blindly)."""


@dataclass(frozen=True, slots=True)
class JRiverAlive:
    program: str
    version: tuple[int, int, int] | None
    version_text: str
    platform: str
    friendly_name: str


@dataclass(frozen=True, slots=True)
class JRiverSupport:
    """What a JRiver version allows (the design's "A different version")."""

    state: SupportState
    dirty_flag: bool
    version_text: str
    # Phase 2 (0.8.64): verified for this exact build on a real install (see the module).
    deletes_verified: bool = False
    playlist_edits_verified: bool = False
    tag_fields_verified: bool = False

    @property
    def field_changes(self) -> bool:
        """Whether entries may be pointed over or given history: a tested build with the flag."""

        return self.state == "tested" and self.dirty_flag

    @property
    def entry_deletes(self) -> bool:
        """Whether an old entry may be removed with ``File/Delete`` (without a mode)."""

        return self.field_changes and self.deletes_verified

    @property
    def playlist_edits(self) -> bool:
        """Whether a static playlist may be rebuilt (``Playlist/Clear`` + ``AddFiles``)."""

        return self.field_changes and self.playlist_edits_verified

    @property
    def tag_field_put_backs(self) -> bool:
        """0.8.64: whether JRiver's own values of fields it saves in file tags may be put back
        (one field per ``File/SetInfo`` with the flag) after a single-file import."""

        return self.field_changes and self.tag_fields_verified

    @property
    def reads(self) -> bool:
        return True

    def document(self) -> dict[str, object]:
        return {
            "state": self.state,
            "version": self.version_text,
            "dont_touch_flag": self.dirty_flag,
            "field_changes": self.field_changes,
            "entry_deletes": self.entry_deletes,
            "playlist_edits": self.playlist_edits,
            "tag_field_put_backs": self.tag_field_put_backs,
        }


def _set_info_params(key: int, field: str, value: str) -> list[tuple[str, str]]:
    """The one ``File/SetInfo`` this client sends: one field of one entry by its key, with
    the "don't touch the file" flag (the token is added when it is sent)."""

    return [
        ("File", str(key)),
        ("FileType", "Key"),
        ("Field", field),
        ("Value", value),
        ("Formatted", "0"),
        DIRTY_FLAG,
    ]


def _refuse_unsafe_set_info(
    params: Sequence[tuple[str, str]], allowed: frozenset[str] = WRITABLE_FIELDS
) -> None:
    """Allow the one shape of ``File/SetInfo`` this client sends: one writable field, by key,
    with the "don't touch the file" flag.

    MC 34.0.71 ignores the flag on a call that sets several fields as a CSV list, and then
    rewrites the file's tags; such a call is refused here, before anything is sent. ``allowed``
    adds the owner's own fields this session checked against the library's field list."""

    names = [name for name, _value in params if name != "Token"]
    found = dict(params)
    if (
        len(names) != len(set(names))
        or set(names) != _SET_INFO_NAMES
        or found.get(DIRTY_FLAG[0]) != DIRTY_FLAG[1]
        or found.get("FileType") != "Key"
        or found.get("Field") not in (WRITABLE_FIELDS | allowed)
    ):
        raise ValueError(
            'A JRiver change sets one field per call, always with the "don\'t touch the file" flag.'
        )


def _refuse_unsafe_delete(params: Sequence[tuple[str, str]]) -> None:
    """Allow the one shape of ``File/Delete`` this client sends: one entry by its key, with no
    ``Mode`` (JRiver's ``Disk`` deletes the file and ``Recycle`` recycles it)."""

    for name, value in params:
        if name.casefold() in _DELETE_MODES and value.strip():
            raise ValueError(
                "BeatNeat never asks JRiver to delete or recycle a file; it removes library "
                "entries only."
            )
    names = [name for name, _value in params if name != "Token"]
    found = dict(params)
    if (
        len(names) != len(set(names))
        or set(names) != _DELETE_NAMES
        or found.get("FileType") != "Key"
        or not found.get("File", "").isdigit()
    ):
        raise ValueError("A JRiver entry is removed by its key alone, never with a delete mode.")


def _refuse_unsafe_playlist_call(
    path: str, params: Sequence[tuple[str, str]], static_ids: frozenset[int]
) -> None:
    """Allow a playlist call only for a playlist this session listed as a static Playlist, by
    its ID: a Smartlist is a rule and is never read through Playlist/Files nor edited."""

    names = [name for name, _value in params if name != "Token"]
    found = dict(params)
    expected = {
        PLAYLIST_FILES: {"Playlist", "PlaylistType", "Action"},
        PLAYLIST_CLEAR: {"Playlist", "PlaylistType"},
        PLAYLIST_ADD_FILES: {"Playlist", "PlaylistType", "Keys"},
    }[path]
    playlist = found.get("Playlist", "")
    if (
        len(names) != len(set(names))
        or set(names) != expected
        or found.get("PlaylistType") != "ID"
        or not playlist.isdigit()
        or int(playlist) not in static_ids
        or (path == PLAYLIST_FILES and found.get("Action") != "Serialize")
        or (
            path == PLAYLIST_ADD_FILES
            and not all(part.isdigit() for part in found.get("Keys", "").split(","))
        )
    ):
        raise ValueError(
            "BeatNeat reads and edits only static JRiver playlists it has just listed, by "
            "their ID; a Smartlist is never edited."
        )


def support_for(version: tuple[int, int, int] | None, text: str = "") -> JRiverSupport:
    if version is None or version < FIRST_FLAG_BUILD:
        return JRiverSupport("too_old", False, text)
    if version in VERIFIED_FIELD_WRITE_BUILDS:
        return JRiverSupport(
            "tested",
            True,
            text,
            deletes_verified=version in VERIFIED_DELETE_BUILDS,
            playlist_edits_verified=version in VERIFIED_PLAYLIST_EDIT_BUILDS,
            tag_fields_verified=version in VERIFIED_TAG_FIELD_BUILDS,
        )
    return JRiverSupport("untested", False, text)


@dataclass(frozen=True, slots=True)
class JRiverEntry:
    """One library entry: its key, file name and history (rating in whole stars)."""

    key: int
    filename: str
    rating: int | None = None
    plays: int = 0
    last_played: int | None = None
    # 0.8.64: the owner's own fields this read asked for, as JRiver's text (in the asked order).
    extra: tuple[tuple[str, str], ...] = ()

    def values(self) -> dict[str, str]:
        """The entry's writable fields as JRiver's unformatted text."""

        return {
            FILENAME: self.filename,
            RATING: "" if self.rating is None else str(self.rating),
            PLAYS: str(self.plays),
            LAST_PLAYED: "" if self.last_played is None else str(self.last_played),
            **dict(self.extra),
        }


@dataclass(frozen=True, slots=True)
class JRiverField:
    name: str
    saved_in_tags: bool | None
    # 0.8.64: a field the owner made in JRiver (the "User" flag); None when JRiver does not say.
    user: bool | None = None


@dataclass(frozen=True, slots=True)
class OwnFields:
    """The owner's own fields a carry may write this session, and why others are refused."""

    allowed: tuple[str, ...] = ()
    refused: tuple[tuple[str, str], ...] = ()

    def document(self) -> dict[str, object]:
        return {
            "allowed": list(self.allowed),
            "refused": [{"field": name, "reason": reason} for name, reason in self.refused],
        }


@dataclass(frozen=True, slots=True)
class JRiverLibrary:
    """0.8.64 (bus 0110): the loaded JRiver library: ``identity`` is its name, a newline and its
    path (just the name when its path can't be read), ``None`` unless exactly one is loaded;
    ``ambiguous`` is its name when another listed library shares it and the paths don't tell
    them apart."""

    identity: str | None
    ambiguous: str | None = None


@dataclass(frozen=True, slots=True)
class JRiverPlaylist:
    """One entry of JRiver's playlist list: a static ``Playlist``, a ``Smartlist`` (a rule,
    never edited) or a group."""

    playlist_id: int
    name: str
    path: str
    kind: str

    @property
    def static(self) -> bool:
        return self.kind == "Playlist"

    def document(self) -> dict[str, object]:
        return {
            "playlist_id": self.playlist_id,
            "name": self.name,
            "path": self.path,
            "type": self.kind,
        }


class RequestPace:
    """At most ``per_second`` requests a second, shared by the threads of one connection."""

    def __init__(
        self,
        per_second: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0 < per_second <= 1_000:
            raise ValueError("The request pace must be between 1 and 1,000 a second.")
        self._interval = 1.0 / per_second
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            delay = self._next - now
            self._next = max(now, self._next) + self._interval
        if delay > 0:
            self._sleep(delay)


def _parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(text.strip())
    if match is None:
        return None
    major, minor, build = (int(group) for group in match.groups())
    return major, minor, build


class _FlatResponse(TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        # Called by the parser after decoding the input and before interpreting declarations.
        raise JRiverError("JRiver returned an invalid answer.")


def _xml(body: bytes) -> Element:
    try:
        parser = XMLParser(target=_FlatResponse())  # nosec B314 - forbids DTDs while decoding
        parser.feed(body)
        return parser.close()
    except ParseError:
        raise JRiverError("JRiver returned an invalid answer.") from None


def _response_items(body: bytes) -> tuple[str, dict[str, str]]:
    root = _xml(body)
    if root.tag != "Response":
        raise JRiverError("JRiver returned an invalid answer.")
    items = {
        str(item.get("Name") or ""): (item.text or "").strip()
        for item in root.iter("Item")
        if item.get("Name")
    }
    # MC 34.0.71 puts a failure's message in the response itself:
    # <Response Status="Failure" Information="No changes."/>.
    information = root.get("Information")
    if information is not None and "Information" not in items:
        items["Information"] = information.strip()
    return str(root.get("Status") or ""), items


def _no_changes(status: str, items: Mapping[str, str]) -> bool:
    """JRiver's answer to a change that would change nothing: HTTP 500, ``Status="Failure"``,
    ``Information="No changes."`` exactly. Whether it counts as done is read back."""

    return status == "Failure" and items.get("Information", "").casefold() == "no changes."


def _read_back_text(field: str, value: str) -> str:
    """``value`` as :meth:`JRiverEntry.values` reads it back (a history field's text)."""

    if field not in HISTORY_FIELDS:
        return value
    number = _int(value) if value else None
    if value and number is None:
        return value  # not a number: never what a read-back shows
    if field == RATING:
        return str(number) if number is not None and 1 <= number <= 5 else ""
    if field == PLAYS:
        return str(max(0, min(number or 0, 100_000_000)))
    return str(number) if number is not None and number > 0 else ""


def _int(value: object) -> int | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    matched = _INTEGRAL_FIELD.fullmatch(str(value).strip())
    if matched is None:
        return None
    number = int(matched[1])
    return number if -(2**63) <= number < 2**63 else None


def _text(value: object, *, multi_line: bool = False) -> str | None:
    """A field's value as JRiver's text: a string, or a whole number JSON gave as a number.
    ``multi_line`` (bus 0124): a tag field's value may hold line breaks (MC 34.0.71 reads
    them back exactly); ``None`` for any other control character."""

    if value is None:
        return ""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, str) and (value.isprintable() or (multi_line and _multi_line_text(value))):
        return value
    return None


def _multi_line_text(value: str) -> bool:
    """0.8.64 (bus 0124): printable text that may hold line breaks, and no other control
    character (``MULTI_LINE_CONTROLS``)."""

    return all(character.isprintable() or character in MULTI_LINE_CONTROLS for character in value)


def _entry(document: Mapping[str, object], extra: Sequence[str] = ()) -> JRiverEntry | None:
    key = _int(document.get("Key"))
    filename = document.get(FILENAME)
    if key is None or key < 0 or not isinstance(filename, str) or not filename.isprintable():
        return None
    rating = _int(document.get(RATING))
    plays = _int(document.get(PLAYS))
    last = _int(document.get(LAST_PLAYED))
    own: list[tuple[str, str]] = []
    for name in extra:
        value = _text(document.get(name))
        if value is None:
            return None  # a value BeatNeat cannot read back exactly is never written
        own.append((name, value))
    return JRiverEntry(
        key=key,
        filename=filename,
        rating=rating if rating is not None and 1 <= rating <= 5 else None,
        plays=max(0, min(plays or 0, 100_000_000)),
        last_played=last if last is not None and last > 0 else None,
        extra=tuple(own),
    )


def _entries(body: bytes, extra: Sequence[str] = ()) -> list[JRiverEntry]:
    """A JSON search answer (a list of objects), or an MPL answer when JSON is not spoken."""

    stripped = body.lstrip()
    documents: list[Mapping[str, object]] = []
    if stripped.startswith(b"["):
        try:
            loaded = json.loads(body)
        except (ValueError, RecursionError):
            raise JRiverError("JRiver returned an invalid file list.") from None
        if not isinstance(loaded, list):
            raise JRiverError("JRiver returned an invalid file list.")
        documents = [item for item in loaded if isinstance(item, dict)]
    else:
        root = _xml(body)
        if root.tag == "Response":
            raise JRiverError("JRiver refused the file list.")
        if root.tag != "MPL":
            raise JRiverError("JRiver returned an invalid file list.")
        for item in root.iter("Item"):
            documents.append(
                {
                    str(field.get("Name") or ""): (field.text or "")
                    for field in item.iter("Field")
                    if field.get("Name")
                }
            )
    if len(documents) > _MAX_ENTRIES_PER_READ:
        raise JRiverError("JRiver returned more entries than one read takes.")
    return [entry for document in documents if (entry := _entry(document, extra)) is not None]


def _playlists(body: bytes) -> list[JRiverPlaylist]:
    """``Playlists/List``: each item's ``ID``, ``Name``, ``Path`` and ``Type``, which is
    ``Playlist``, ``Smartlist`` or ``Group`` (the fields and types MC 34.0.71 answers; the
    real-install check, 2026-11-29). Only a ``Playlist`` is static; an item without a valid ID or
    type is left out: it is never edited."""

    root = _xml(body)
    if root.tag != "Response" or root.get("Status") != "OK":
        raise JRiverError("JRiver did not list its playlists.")
    found: list[JRiverPlaylist] = []
    for item in root.iter("Item"):
        fields = {
            str(field.get("Name") or ""): (field.text or "").strip()
            for field in item.iter("Field")
            if field.get("Name")
        }
        playlist_id = _int(fields.get("ID"))
        kind = fields.get("Type", "")
        if playlist_id is None or playlist_id < 0 or not kind:
            continue
        found.append(
            JRiverPlaylist(
                playlist_id=playlist_id,
                name=fields.get("Name", "")[:256],
                path=fields.get("Path", "")[:1024],
                kind=kind[:32],
            )
        )
    return found


def serialized_keys(body: bytes) -> tuple[int, ...]:
    """``Playlist/Files`` with ``Action=Serialize``: JRiver's serialized file array, a
    semicolon-separated list whose version-2 form is ``2;count;active;key;key;...`` (version 1
    has no active index). MC 34.0.71 answers ``2;<count>;-1;<keys…>``, ``2;0;-1`` for an empty
    playlist, and keeps a repeated key (the real-install check, 2026-11-29). Any other form is
    refused rather than guessed at."""

    try:
        text = body.decode("ascii").strip()
    except UnicodeDecodeError:
        raise JRiverError("JRiver returned a playlist BeatNeat cannot read.") from None
    parts = text.split(";") if text else []
    if len(parts) < 2 or not all(_SERIAL_PART.fullmatch(part) for part in parts):
        raise JRiverError("JRiver returned a playlist BeatNeat cannot read.")
    numbers = [int(part) for part in parts]
    version, count = numbers[0], numbers[1]
    if version == 2 and len(numbers) >= 3:
        keys = numbers[3:]
    elif version == 1:
        keys = numbers[2:]
    else:
        raise JRiverError("JRiver returned a playlist BeatNeat cannot read.")
    if count != len(keys) or any(key < 0 for key in keys):
        raise JRiverError("JRiver returned a playlist BeatNeat cannot read.")
    return tuple(keys)


def search_value(text: str) -> str:
    """A quoted value for JRiver's search language. Windows names never hold a double quote,
    so a path with one is refused rather than guessed at."""

    if '"' in text or not text.isprintable():
        raise ValueError("A path with a double quote cannot be searched in JRiver.")
    return f'"{text}"'


def _basic(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def _credential_pair(username: str, password: str) -> tuple[str, str]:
    username = username.strip()
    if not username or ":" in username or not username.isprintable() or len(username) > 256:
        raise ValueError("Enter a valid JRiver Media Network user.")
    if not password.strip():
        raise ValueError("Enter the JRiver Media Network password.")
    return username, password


def encode_jriver_credential(username: str, password: str) -> str:
    """Encode one Media Network credential for the address-bound secure store."""

    return json.dumps(_credential_pair(username, password))


def decode_jriver_credential(value: str | None) -> tuple[str, str] | None:
    if not value:
        return None
    try:
        pair = json.loads(value)
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(item, str) for item in pair)
        ):
            return None
        return _credential_pair(*pair)
    except (ValueError, RecursionError):
        return None


class JRiverClient:
    """One Media Network session (see the module)."""

    def __init__(
        self,
        requester: MediaServerRequester,
        *,
        username: str,
        password: str,
        pace: RequestPace | None = None,
    ) -> None:
        if not username.strip() or not password:
            raise ValueError("JRiver needs its Media Network user and a stored password.")
        self._requester = requester
        self._username = username
        self._password = password
        self._pace = pace
        self._token: str | None = None
        self._read_only = True
        self._lock = threading.Lock()
        self.logins = 0
        # 0.8.64: the owner's own fields this session checked against the library's field
        # list, and the static playlists the newest playlist list named.
        self._own_fields: frozenset[str] = frozenset()
        self._static_playlists: frozenset[int] = frozenset()
        # 0.8.64 (bus 0120): the fields JRiver saves in file tags, as this session read them:
        # the only tag fields a put-back may send (``put_back_tag_fields``).
        self._tag_fields: frozenset[str] = frozenset()

    @property
    def read_only(self) -> bool:
        """Whether the authenticated session lacks permission to change the library."""

        with self._lock:
            return self._read_only

    # ---- the session -----------------------------------------------------------------------
    def _send(
        self,
        path: str,
        params: Sequence[tuple[str, str]] = (),
        *,
        headers: Mapping[str, str] | None = None,
        deadline: float = 12.0,
        timeout: float = 5.0,
        put_back: bool = False,
    ) -> HttpResponse:
        """One GET. ``put_back`` (bus 0124): a ``File/SetInfo`` of a tag field this session
        read (``put_back_tag_fields``), the one call whose value may hold line breaks and
        whose URL may reach ``PUT_BACK_URL_LIMIT``."""

        if path not in PATHS:
            raise ValueError("That Media Network call is not one BeatNeat sends.")
        if put_back and (path != SET_INFO or dict(params).get("Field") not in self._tag_fields):
            raise ValueError("Only a put-back of JRiver's own tag value is sent as one.")
        if path == SET_INFO:
            _refuse_unsafe_set_info(params, self._own_fields | self._tag_fields)
        elif path == DELETE:
            _refuse_unsafe_delete(params)
        elif path in PLAYLIST_CALLS:
            _refuse_unsafe_playlist_call(path, params, self._static_playlists)
        if self._pace is not None:
            self._pace.wait()
        return self._requester.send(
            "GET",
            path,
            headers=headers,
            query=list(params),
            accept_statuses=frozenset({401, 500}),
            timeout=timeout,
            deadline=deadline,
            multi_line=frozenset({"Value"}) if put_back else frozenset(),
            maximum_url_length=PUT_BACK_URL_LIMIT if put_back else None,
        )

    def alive(self) -> JRiverAlive:
        """JRiver's program, version and platform; no log-in needed."""

        response = self._send(ALIVE)
        status, items = _response_items(response.body)
        if status != "OK":
            raise JRiverError("JRiver did not answer as Media Network does.")
        text = items.get("ProgramVersion", "")[:64]
        return JRiverAlive(
            program=items.get("ProgramName", "")[:128],
            version=_parse_version(text),
            version_text=text,
            platform=items.get("Platform", "")[:64],
            friendly_name=items.get("FriendlyName", "")[:128],
        )

    def login(self) -> None:
        response = self._send(
            AUTHENTICATE, headers={"Authorization": _basic(self._username, self._password)}
        )
        if response.status == 401:
            raise JRiverError("JRiver refused the Media Network user or password.", status=401)
        status, items = _response_items(response.body)
        token = items.get("Token", "")
        if status != "OK" or not token or not token.isascii() or not token.isprintable():
            raise JRiverError("JRiver did not give a session token.")
        with self._lock:
            self._token = token
            self._read_only = items.get("ReadOnly") != "0"
            self.logins += 1

    def everyone_can_read(self) -> bool | None:
        """Whether JRiver's read-only "Everyone" access is on: a log-in with no credentials
        succeeds. ``None`` when JRiver's answer says neither.

        JRiver gives each client computer one token (MC 34.0.71): a log-in with no credentials
        answers it too and turns it anonymous, so every write session of this computer gets 401
        on its next change. Call this before logging in, while nothing in this process sends
        changes; a client that already holds a session logs in again right after the probe,
        which makes the token a write user's again."""

        with self._lock:
            held = self._token is not None
        found = self._everyone_answer()
        if held:
            self.login()
        return found

    def _everyone_answer(self) -> bool | None:
        try:
            response = self._send(AUTHENTICATE)
        except MediaServerRequestError as error:
            if error.status == 401:
                return False
            raise
        if response.status == 401:
            return False
        try:
            status, items = _response_items(response.body)
        except JRiverError:
            return None
        return status == "OK" and bool(items.get("Token"))

    def _session(self) -> tuple[str, bool]:
        with self._lock:
            token = self._token
            if token is not None:
                return token, self._read_only
        self.login()
        with self._lock:
            if self._token is None:
                raise JRiverError("JRiver did not give a session token.")
            return self._token, self._read_only

    def _authorized(
        self,
        path: str,
        params: Sequence[tuple[str, str]],
        *,
        change: bool = False,
        deadline: float = 12.0,
        timeout: float = 5.0,
        put_back: bool = False,
    ) -> HttpResponse:
        for attempt in (1, 2):
            token, read_only = self._session()
            if change and read_only:
                raise JRiverError(
                    "The JRiver connection is read-only. Use a write user to send changes."
                )
            response = self._send(
                path,
                [*params, ("Token", token)],
                deadline=deadline,
                timeout=timeout,
                put_back=put_back,
            )
            if response.status != 401:
                return response
            with self._lock:
                if self._token == token:
                    self._token = None
            if attempt == 2:
                break
            # The token expired, JRiver restarted, or a log-in without credentials from this
            # computer turned JRiver's one token for it anonymous: log in again (the password
            # goes over the wire only here). A change refused so was not applied.
            self.login()
            if change:
                raise JRiverTokenRefused("JRiver asked for a new log-in during a change.")
        raise JRiverError("JRiver refused the session token.", status=401)

    # ---- reads -------------------------------------------------------------------------------
    def fields(self) -> tuple[JRiverField, ...]:
        response = self._authorized(FIELDS, ())
        root = _xml(response.body)
        if root.tag != "Response" or root.get("Status") != "OK":
            raise JRiverError("JRiver did not list its library fields.")
        found: list[JRiverField] = []
        for field in root.iter("Field"):
            name = field.get("Name")
            if not name:
                continue
            kind = field.get("Type")
            if kind is None:
                # JRiver does not say: whether it is saved in tags stays unknown.
                found.append(JRiverField(name[:128], None, None))
                continue
            tokens = {token.strip() for token in kind.split(";") if token.strip()}
            found.append(JRiverField(name[:128], _SAVED_IN_TAG in tokens, _USER_FIELD in tokens))
        return tuple(found)

    def tag_fields(self) -> tuple[str, ...]:
        """0.8.64 (bus 0120): the fields JRiver saves in file tags (``SavedInTag``), which a
        single-file import reads from the file again: read for this session, and the only tag
        fields ``put_back_tag_fields`` sends. Rating is one; the file name is never one."""

        names = tuple(
            field.name
            for field in self.fields()
            if field.saved_in_tags
            and field.name != FILENAME
            and "," not in field.name
            and field.name.isprintable()
        )
        with self._lock:
            self._tag_fields = frozenset(name for name in names if name not in WRITABLE_FIELDS)
        return names

    def own_fields(self, names: Sequence[str]) -> OwnFields:
        """Check the owner's own fields against the library's field list and allow exactly
        those a carry may write this session (see the module): a field the library lists, marks
        as the owner's (``User``) and does not save in file tags (no ``SavedInTag``), and not
        one of JRiver's own. The rest are refused, each with its reason. Read again for every
        session, so a field JRiver now saves in file tags is refused from then on."""

        wanted = [name.strip() for name in names if name.strip()][:MAX_OWN_FIELDS]
        if not wanted:
            with self._lock:
                self._own_fields = frozenset()
            return OwnFields()
        listed = {field.name.casefold(): field for field in self.fields()}
        allowed: list[str] = []
        refused: list[tuple[str, str]] = []
        for name in dict.fromkeys(wanted):
            field = listed.get(name.casefold())
            if name.casefold() in _NEVER_OWN_FIELDS or (
                field is not None and field.name.casefold() in _NEVER_OWN_FIELDS
            ):
                refused.append((name, "jriver_or_managed_field"))
            elif field is None:
                refused.append((name, "not_in_library"))
            elif field.saved_in_tags is None:
                refused.append((field.name, "tag_setting_unknown"))
            elif not field.user:
                # A third guard beside the owner's own list and the deny-list: only a field
                # JRiver marks as one the owner made.
                refused.append((field.name, "not_a_user_field"))
            elif field.saved_in_tags:
                refused.append((field.name, "saved_in_tags"))
            elif "," in field.name or not field.name.isprintable():
                refused.append((field.name, "unreadable_name"))
            else:
                allowed.append(field.name)
        with self._lock:
            self._own_fields = frozenset(allowed)
        return OwnFields(tuple(allowed), tuple(refused))

    def search(self, query: str, extra: Sequence[str] = ()) -> list[JRiverEntry]:
        response = self._authorized(
            SEARCH,
            [("Query", query), ("Action", "JSON"), ("Fields", ",".join((*READ_FIELDS, *extra)))],
        )
        if response.status != 200:
            raise JRiverError("JRiver refused the search.", status=response.status)
        return _entries(response.body, extra)

    def folder_entries(
        self, server_folder: str, separator: str, extra: Sequence[str] = ()
    ) -> list[JRiverEntry]:
        """The entries whose file is directly in ``server_folder`` (exactly, read back)."""

        folder = server_folder.rstrip("\\/") + separator
        found = self.search(f"[{FILENAME}]={search_value(folder)}", extra)
        fold = separator == "\\"
        prefix = folder.casefold() if fold else folder
        return [
            entry
            for entry in found
            if (entry.filename.casefold() if fold else entry.filename).startswith(prefix)
            and separator not in entry.filename[len(folder) :]
        ]

    def entry_by_path(
        self, server_path: str, separator: str, extra: Sequence[str] = ()
    ) -> JRiverEntry | None:
        found = self.search(f"[{FILENAME}]={search_value(server_path)}", extra)
        fold = separator == "\\"
        wanted = server_path.casefold() if fold else server_path
        matches = [
            entry
            for entry in found
            if (entry.filename.casefold() if fold else entry.filename) == wanted
        ]
        if len(matches) > 1:
            raise JRiverListedTwice("JRiver lists one file under two entries.")
        return matches[0] if matches else None

    def entry(self, key: int, extra: Sequence[str] = ()) -> JRiverEntry | None:
        response = self._authorized(
            GET_INFO,
            [
                ("File", str(key)),
                ("FileType", "Key"),
                ("Action", "JSON"),
                ("Fields", ",".join((*READ_FIELDS, *extra))),
            ],
        )
        if response.status != 200:
            return None
        found = [entry for entry in _entries(response.body, extra) if entry.key == key]
        return found[0] if found else None

    def library(self) -> JRiverLibrary:
        """0.8.64 (bus 0109, 0110): the loaded library, from ``Library/List``: its name, plus its
        path when its description item (``Library{n}``) reads exactly "'<name>' is a local
        library located at <path>" (MC 34.0.71 has no path item). ``ambiguous`` names it when
        another listed library has the same name and the paths can't tell them apart. Keys are
        a library's own: a new library starts them again."""

        response = self._authorized(LIBRARIES, ())
        try:
            status, items = _response_items(response.body)
        except JRiverError:
            return JRiverLibrary(None)
        if status != "OK":
            return JRiverLibrary(None)
        count = _int(items.get("NumberOfLibraries")) or 0
        listed: list[tuple[str, str | None, bool]] = []
        for index in range(max(0, min(count, 64))):
            name = items.get(f"Library{index}Name", "")
            matched = _LOCAL_LIBRARY.fullmatch(items.get(f"Library{index}", ""))
            path = matched["path"] if matched and matched["name"] == name else None
            listed.append((name, path, items.get(f"Library{index}Loaded") == "1"))
        loaded = [(name, path) for name, path, is_loaded in listed if is_loaded]
        if len(loaded) != 1 or not loaded[0][0].strip():
            return JRiverLibrary(None)
        name, path = loaded[0]
        identity = (f"{name}\n{path}" if path else name)[:1024]
        others = [
            other_path
            for other_name, other_path, is_loaded in listed
            if not is_loaded and other_name.casefold() == name.casefold()
        ]
        ambiguous = any(
            path is None or other is None or other.casefold() == path.casefold() for other in others
        )
        return JRiverLibrary(identity, name if ambiguous else None)

    def library_identity(self) -> str | None:
        """The loaded library's identity (:meth:`library`): its name, and its path if read."""

        return self.library().identity

    def playlists(self) -> tuple[JRiverPlaylist, ...]:
        """Every playlist JRiver lists, with its type; the static ones become the only
        playlists this session may read or edit."""

        response = self._authorized(PLAYLISTS, ())
        found = tuple(_playlists(response.body))
        with self._lock:
            self._static_playlists = frozenset(
                playlist.playlist_id for playlist in found if playlist.static
            )
        return found

    def playlist_keys(self, playlist_id: int) -> tuple[int, ...]:
        """A static playlist's keys in order (``Action=Serialize``)."""

        response = self._authorized(
            PLAYLIST_FILES,
            [("Playlist", str(playlist_id)), ("PlaylistType", "ID"), ("Action", "Serialize")],
        )
        if response.status != 200:
            raise JRiverError("JRiver refused the playlist.", status=response.status)
        if response.body.lstrip().startswith(b"<"):
            raise JRiverError("JRiver refused the playlist.")
        return serialized_keys(response.body)

    # ---- changes -----------------------------------------------------------------------------
    def set_fields(self, key: int, values: Mapping[str, str], support: JRiverSupport) -> None:
        """Change fields of one entry, one ``File/SetInfo`` call per field, each with the
        "don't touch the file" flag.

        The file name goes first, then the history fields in :data:`HISTORY_FIELDS` order, then
        the owner's own fields this session allowed (:meth:`own_fields`). A cut-off call leaves
        some fields changed and the rest as they were; the caller reads the entry back and
        recognizes that partial state (the follow-up journal)."""

        if not support.field_changes:
            raise JRiverError(
                "This JRiver version is not tested for library changes, or has no "
                '"don\'t touch the file" option. Nothing was changed.'
            )
        with self._lock:
            own = self._own_fields
        if not values or not set(values) <= WRITABLE_FIELDS | own:
            raise ValueError("BeatNeat never sends tag fields to JRiver.")
        if not all(
            self._fits(key, field, value, put_back=False) for field, value in values.items()
        ):
            raise ValueError(
                "A JRiver field value must be one line of printable text that fits one "
                "request (a history value a number)."
            )
        history = [field for field in HISTORY_FIELDS if field in values]
        owned = [field for field in values if field in own and field not in WRITABLE_FIELDS]
        if any(len(values[field]) > MAX_OWN_FIELD_VALUE for field in owned):
            raise ValueError("A JRiver field value is too long to carry.")
        order = ([FILENAME] if FILENAME in values else []) + history + owned
        for field in order:
            params = _set_info_params(key, field, values[field])
            response = self._authorized(SET_INFO, params, change=True)
            status, items = _response_items(response.body)
            if status == "OK":
                continue
            if _no_changes(status, items) and self._holds(key, field, values[field]):
                continue  # JRiver's answer to the value the field holds already, read back
            raise JRiverError("JRiver refused the change.", status=response.status)

    def put_back_tag_fields(
        self, key: int, values: Mapping[str, str], support: JRiverSupport
    ) -> None:
        """0.8.64 (bus 0120): put back JRiver's own values of fields it saves in file tags,
        after BeatNeat's single-file import read them from the file, one ``File/SetInfo``
        per field with the "don't touch the file" flag, each answer checked as for
        ``set_fields``. Only on a build in ``VERIFIED_TAG_FIELD_BUILDS``, and only fields
        ``tag_fields`` read this session."""

        if not support.tag_field_put_backs:
            raise JRiverError(
                "This JRiver build isn't verified for putting back its own tag values. "
                "Nothing was changed."
            )
        with self._lock:
            allowed = self._tag_fields
        if not values or not set(values) <= allowed:
            raise ValueError("Only JRiver's own values of its tag fields are put back.")
        if not all(self._fits(key, field, value, put_back=True) for field, value in values.items()):
            raise ValueError(
                "A value of JRiver's own tag field must be printable text (line breaks "
                "included) that fits one request."
            )
        for field, value in values.items():
            params = _set_info_params(key, field, value)
            response = self._authorized(SET_INFO, params, change=True, put_back=True)
            status, items = _response_items(response.body)
            if status == "OK":
                continue
            if _no_changes(status, items) and self.tag_values(key, (field,))[0].get(field) == value:
                continue
            raise JRiverError("JRiver refused the change.", status=response.status)

    def can_put_back(self, key: int, field: str, value: object) -> bool:
        """0.8.64 (bus 0124): whether one ``File/SetInfo`` can carry ``value`` back to
        ``field`` of entry ``key`` after an import (the follow-up asks before it lets JRiver
        read a file again, and before an Undo writes). Rating goes as ``set_fields`` sends
        it, a tag field this session read as ``put_back_tag_fields`` does (``_fits``)."""

        with self._lock:
            put_back = field in self._tag_fields and field not in WRITABLE_FIELDS
        return self._fits(key, field, value, put_back=put_back)

    def _fits(self, key: int, field: str, value: object, *, put_back: bool) -> bool:
        """0.8.64 (bus 0124): the only place the rules for a ``File/SetInfo`` value live.

        * Every value: text, at most ``_MAX_SET_INFO_VALUE`` long, in a URL (the session
          token included) within the limit in force.
        * ``set_fields`` (``put_back`` false): one line of printable text, a history value
          without a comma or quote; the provider-wide ``MAXIMUM_PROVIDER_URL_LENGTH``.
        * ``put_back_tag_fields`` (``put_back`` true): printable text that may hold line
          breaks (``MULTI_LINE_CONTROLS``), no other control character;
          ``PUT_BACK_URL_LIMIT``."""

        if not isinstance(value, str) or len(value) > _MAX_SET_INFO_VALUE:
            return False
        if put_back:
            if not _multi_line_text(value):
                return False
        elif not value.isprintable() or (
            field in HISTORY_FIELDS and ("," in value or '"' in value)
        ):
            return False
        with self._lock:
            token = self._token or ""
        params = [
            *_set_info_params(key, field, value),
            ("Token", "0" * max(len(token), _TOKEN_ROOM)),
        ]
        url = f"{self._requester.base_url}{SET_INFO}?{urlencode(params)}"
        return len(url) <= (PUT_BACK_URL_LIMIT if put_back else MAXIMUM_PROVIDER_URL_LENGTH)

    def tag_values(self, key: int, names: Sequence[str]) -> tuple[dict[str, str], tuple[str, ...]]:
        """0.8.64 (bus 0124): the text entry ``key`` holds for each of ``names`` (Rating as
        whole stars, \"\" for none), read with ``File/GetInfo`` in as many calls as keep each URL
        within the provider-wide limit, and the names whose value BeatNeat can't read back
        exactly (a control character other than a line break). A key JRiver doesn't answer
        for gives no values."""

        found: dict[str, str] = {}
        unreadable: list[str] = []
        pending = [name for name in dict.fromkeys(names) if name]
        while pending:
            chunk: list[str] = []
            while pending:
                trial = [*chunk, pending[0]]
                params = [
                    ("File", str(key)),
                    ("FileType", "Key"),
                    ("Action", "JSON"),
                    ("Fields", ",".join(("Key", *trial))),
                    ("Token", "0" * _TOKEN_ROOM),
                ]
                url = f"{self._requester.base_url}{GET_INFO}?{urlencode(params)}"
                if chunk and len(url) > MAXIMUM_PROVIDER_URL_LENGTH:
                    break
                chunk.append(pending.pop(0))
            response = self._authorized(
                GET_INFO,
                [
                    ("File", str(key)),
                    ("FileType", "Key"),
                    ("Action", "JSON"),
                    ("Fields", ",".join(("Key", *chunk))),
                ],
            )
            if response.status != 200:
                return {}, ()
            try:
                document = json.loads(response.body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return {}, ()
            items = document if isinstance(document, list) else [document]
            item = next(
                (
                    entry
                    for entry in items
                    if isinstance(entry, dict) and _int(entry.get("Key")) == key
                ),
                None,
            )
            if item is None:
                return {}, ()
            for name in chunk:
                if name == RATING:
                    rating = _int(item.get(name))
                    found[name] = "" if rating is None or not 1 <= rating <= 5 else str(rating)
                    continue
                text = _text(item.get(name), multi_line=True)
                if text is None:
                    unreadable.append(name)
                else:
                    found[name] = text
        return found, tuple(unreadable)

    def _holds(self, key: int, field: str, value: str) -> bool:
        """Whether a read-back of entry ``key`` shows ``field`` holding ``value``."""

        entry = self.entry(key, () if field in WRITABLE_FIELDS else (field,))
        if entry is None or entry.key != key:
            return False
        return entry.values().get(field) == _read_back_text(field, value)

    def delete_entry(
        self,
        key: int,
        expected_filename: str,
        support: JRiverSupport,
        *,
        file_gone: Callable[[str], bool],
    ) -> None:
        """Remove one library entry with ``File/Delete``, by its key and without a mode.

        Refused unless this build is verified for it, the library still lists the entry under
        ``expected_filename`` (a search: ``File/GetInfo`` still answers for an entry JRiver
        removed, so it never decides whether one is listed) and ``file_gone`` confirms that file
        no longer exists at that path (the removed copy is in managed recovery already). The
        caller searches again afterwards: the entry must no longer be listed."""

        if not support.entry_deletes:
            raise JRiverError(
                "Removing JRiver entries waits until this JRiver build is verified on a real "
                "install. Nothing was removed."
            )
        separator = "\\" if "\\" in expected_filename else "/"
        current = self.entry_by_path(expected_filename, separator)
        if current is None or current.key != key:
            raise JRiverError(
                "JRiver no longer lists the entry, or it names another file. Nothing was removed."
            )
        if not file_gone(current.filename):
            raise JRiverError("The entry's file is still on disk. Nothing was removed.")
        response = self._authorized(DELETE, [("File", str(key)), ("FileType", "Key")], change=True)
        status, _items = _response_items(response.body)
        if status != "OK":
            raise JRiverError("JRiver refused to remove the entry.", status=response.status)

    def rebuild_playlist(
        self,
        playlist_id: int,
        keys: Sequence[int],
        support: JRiverSupport,
        *,
        clear: bool = True,
    ) -> None:
        """Make a static playlist hold exactly ``keys`` in order: ``Playlist/Clear``, then
        ``Playlist/AddFiles`` in order, in chunks. With ``clear=False`` the keys are added after
        what the playlist holds (a rebuild cut off after its Clear continues here). The caller
        reads it back with :meth:`playlist_keys`."""

        if not support.playlist_edits:
            raise JRiverError(
                "Playlist edits wait until this JRiver build is verified on a real install. "
                "Nothing was changed."
            )
        if any(isinstance(key, bool) or not isinstance(key, int) or key < 0 for key in keys):
            raise ValueError("A JRiver playlist is rebuilt from valid entry keys only.")
        target = [("Playlist", str(playlist_id)), ("PlaylistType", "ID")]
        if clear:
            response = self._authorized(PLAYLIST_CLEAR, target, change=True)
            status, items = _response_items(response.body)
            # "No changes." to a Clear is done only when the playlist reads back empty. An
            # append always changes a playlist, so the same answer to AddFiles is a refusal.
            if status != "OK" and not (
                _no_changes(status, items) and not self.playlist_keys(playlist_id)
            ):
                raise JRiverError("JRiver refused to clear the playlist.", status=response.status)
        for chunk in _key_chunks(keys):
            response = self._authorized(PLAYLIST_ADD_FILES, [*target, ("Keys", chunk)], change=True)
            status, _items = _response_items(response.body)
            if status != "OK":
                raise JRiverError(
                    "JRiver refused to add the playlist's entries.", status=response.status
                )

    def import_file(self, server_path: str) -> None:
        """Ask JRiver to import one file and wait until it is done (0.8.64, bus 0120). MC
        34.0.71 reads only that file again (its rating, and its tag fields where the file has
        them), and adds a file it doesn't list yet; the folder's other entries stay. A folder
        is never imported: it re-reads every entry JRiver lists there."""

        # Bus 0124: an audio file's own suffix (a folder named "Vol. 2" is no file).
        suffix = PurePosixPath(server_path.replace("\\", "/")).suffix.casefold()
        if server_path.endswith(("\\", "/")) or suffix not in SUPPORTED_MEDIA_SUFFIXES:
            raise ValueError("BeatNeat asks JRiver to read one file, never a folder.")
        response = self._authorized(
            IMPORT,
            [("Path", server_path), ("Block", "1")],
            change=True,
            deadline=_IMPORT_DEADLINE_SECONDS,
            timeout=60.0,
        )
        status, _items = _response_items(response.body)
        if status != "OK":
            raise JRiverError("JRiver refused the file import.", status=response.status)


# ---- the stored-key Test probe (the seam for 0.8.61's key Tests) --------------------------------
def jriver_probe_request(
    base: str, username: str, secret: str, *, is_cancelled: Callable[[], bool]
) -> HttpRequest:
    """0.8.61's stored-key Test asks one bounded, read-only request per provider
    (``providers/credential_probe.build_probe``): for JRiver, a Media Network log-in. The token
    it answers is never kept. Plug in as ``case "jriver": return jriver_probe_request(...)``."""

    if not username.strip() or not secret:
        raise ValueError("Invalid credential format.")
    headers = {
        "Accept": "application/xml",
        "Cache-Control": "no-cache",
        "User-Agent": "BeatNeat",
        "Authorization": _basic(username, secret),
    }
    return HttpRequest(
        "GET",
        f"{base}{AUTHENTICATE}",
        headers,
        None,
        timeout=4.0,
        maximum_response_bytes=65_536,
        is_cancelled=is_cancelled,
        deadline_seconds=7.0,
    )


type ProbeStatus = Literal["ok", "rejected", "forbidden", "unexpected_response", "unreachable"]


def read_jriver_probe(response: HttpResponse) -> ProbeStatus:
    """Read the probe's answer before any JSON parsing (Media Network answers XML): plug in
    as ``if provider == "jriver": return read_jriver_probe(response), None``."""

    if response.status == 401:
        return "rejected"
    if response.status == 403:
        return "forbidden"
    if response.status in {502, 503, 504}:
        return "unreachable"
    try:
        status, items = _response_items(response.body)
    except JRiverError:
        return "unexpected_response"
    if response.status == 200 and status == "OK" and items.get("Token"):
        return "forbidden" if items.get("ReadOnly", "0") not in {"0", ""} else "ok"
    return "unexpected_response"

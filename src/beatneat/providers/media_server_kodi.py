"""Kodi's remote control (JSON-RPC over HTTP) for "Keep up with moves" (0.8.63, phase 1).

The client posts JSON-RPC 2.0 requests to Kodi's web server (``/jsonrpc``, port 8080 by
default) through :class:`MediaServerRequester`, with HTTP Basic on every request (Kodi has no
session token), and never opens Kodi's music database. It sends only the methods in
:data:`METHODS`; :class:`KodiClient` refuses any other before a byte is sent. Kodi's other
remote-control port (9090) has no password and is never used.

The methods and fields, checked against Kodi's own JSON-RPC schema (``methods.json`` and
``types.json`` at the 21.3-Omega tag, interface 13.5.0) and the kodi.wiki pages for interface
versions 12 (Kodi 19 Matrix) and 13 (Kodi 20 Nexus, 21 Omega; Kodi 22 Piers reports 13.2000.0):

* ``JSONRPC.Version`` (``version.major``/``minor``/``patch``) and ``Application.GetProperties``
  (``name``, ``version``): the interface and the program's version, read each session.
* ``AudioLibrary.GetSongs`` (``properties``, ``limits`` ``start``/``end``, ``filter`` with the
  ``path`` and ``filename`` fields and the ``is`` operator) and ``AudioLibrary.GetSongDetails``
  (``songid``): the song fields ``file``, ``userrating``, ``rating``, ``playcount``,
  ``lastplayed`` and ``art``. Kodi's ``is`` compares with SQL ``LIKE`` (no escaping), so every
  match is kept only when the path is exactly equal, read back here.
* ``AudioLibrary.SetSongDetails`` (``songid`` with ``userrating``, ``rating``, ``playcount``,
  ``lastplayed`` as ``YYYY-MM-DD HH:MM:SS``): only these four are ever sent
  (:data:`WRITABLE_SONG_FIELDS`), never a tag field. Kodi keeps them in its database only; it
  never writes tags into music files.
* ``AudioLibrary.Scan`` (``directory``, ``showdialogs``) scans one folder in the background, and
  a second request stops a running scan, so ``XBMC.GetInfoBooleans`` with
  ``Library.IsScanningMusic`` is read before and after each scan. ``AudioLibrary.Clean``
  (``showdialogs``) has no folder option: it is sent only by the Clean on request.
* ``Textures.GetTextures`` (``properties``, ``filter`` on ``url``) and
  ``Textures.RemoveTexture`` (``textureid``): a cached cover is dropped after a cover write, and
  Kodi caches the new picture from the file the next time it shows it.
* ``AudioLibrary.GetProperties`` (``librarylastupdated``, ``songslastadded``,
  ``songsmodified``), ``AudioLibrary.GetSources`` (``file``, ``paths``),
  ``Files.GetDirectory`` (``directory``, ``media``, ``limits``) and
  ``Settings.GetSettingValue`` (``setting``): reads for the Check, the shared-library guard and
  the Clean's checks. Kodi 22 refuses ``Files.GetDirectory`` for every file-system path
  (:data:`FOLDERS_REFUSED_EVIDENCE`), so a refusal there says only that BeatNeat can't tell
  (:meth:`KodiClient.list_state`), never that a folder is unreachable; a source's own library
  address (``musicdb://sources/<id>/``) still answers.

Nothing deletes a file: Kodi's remote control has no file write or delete, and the client
names no such method.
"""

from __future__ import annotations

import base64
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from beatneat.providers.http import HttpRequest, HttpResponse
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError
from beatneat.providers.media_server_jriver import RequestPace

JSONRPC_PATH: Final = "/jsonrpc"
VERSION: Final = "JSONRPC.Version"
APPLICATION: Final = "Application.GetProperties"
GET_SONGS: Final = "AudioLibrary.GetSongs"
GET_SONG: Final = "AudioLibrary.GetSongDetails"
SET_SONG: Final = "AudioLibrary.SetSongDetails"
SCAN: Final = "AudioLibrary.Scan"
CLEAN: Final = "AudioLibrary.Clean"
LIBRARY_PROPERTIES: Final = "AudioLibrary.GetProperties"
SOURCES: Final = "AudioLibrary.GetSources"
DIRECTORY: Final = "Files.GetDirectory"
TEXTURES: Final = "Textures.GetTextures"
REMOVE_TEXTURE: Final = "Textures.RemoveTexture"
INFO_BOOLEANS: Final = "XBMC.GetInfoBooleans"
SETTING: Final = "Settings.GetSettingValue"
# The methods this client may send; any other is refused before a byte is sent.
METHODS: Final = frozenset(
    {
        VERSION,
        APPLICATION,
        GET_SONGS,
        GET_SONG,
        SET_SONG,
        SCAN,
        CLEAN,
        LIBRARY_PROPERTIES,
        SOURCES,
        DIRECTORY,
        TEXTURES,
        REMOVE_TEXTURE,
        INFO_BOOLEANS,
        SETTING,
    }
)
# The methods that change Kodi's library (its database or its cover cache), never a file.
CHANGES: Final = frozenset({SET_SONG, SCAN, CLEAN, REMOVE_TEXTURE})
USER_RATING: Final = "userrating"
RATING: Final = "rating"
PLAYS: Final = "playcount"
LAST_PLAYED: Final = "lastplayed"
WRITABLE_SONG_FIELDS: Final = frozenset({USER_RATING, RATING, PLAYS, LAST_PLAYED})
SONG_PROPERTIES: Final = ("file", USER_RATING, RATING, PLAYS, LAST_PLAYED)
SCANNING: Final = "Library.IsScanningMusic"
# Kodi's settings the Check reads: "Update library on startup" (the owner keeps it off) and
# "Allow remote control from applications on other systems" (opens port 9090, no password).
UPDATE_ON_STARTUP: Final = "musiclibrary.updateonstartup"
OTHER_SYSTEMS: Final = "services.esallinterfaces"
COVER_ART_KEYS: Final = ("thumb", "album.thumb")
LAST_PLAYED_FORMAT: Final = "%Y-%m-%d %H:%M:%S"
# Kodi's web server refuses a JSON-RPC request body over 64 KiB.
MAX_REQUEST_BYTES: Final = 64 * 1024
PAGE_SIZE: Final = 2_500
_MIN_PAGE: Final = 100
_MAX_SONGS_PER_READ: Final = 100_000
_INVALID_PARAMS: Final = -32602
# The tested range (the design's section 5): interface 12 (Kodi 19) and 13 (Kodi 20, 21, 22).
TESTED_MAJORS: Final = (12, 13)
OLDEST_MAJOR: Final = 12
# Program version and JSON-RPC interface pairs exercised on a real install.
VERIFIED_AUTOMATIC_BUILDS: Final[frozenset[tuple[str, str]]] = frozenset(
    {("22.0 releasecandidate", "13.2000.0")}
)
# 0.8.64 (Kodi phase 2, finding 1): Kodi 22.0 RC2 (Windows Store), interface 13.2000.0, on a real
# install on 2026-11-29, answered Files.GetDirectory and Files.GetFileDetails with -32602
# (Invalid params) for every file-system path, its own music source and special:// included;
# only its library's own addresses answered (musicdb://sources/, addons://). So -32602 from a
# folder or file read means "can't tell", never "unreachable".
FOLDERS_REFUSED_EVIDENCE: Final = (
    "Kodi 22.0 RC2, interface 13.2000.0, real install 2026-11-29: Files.GetDirectory and "
    "Files.GetFileDetails answer -32602 for every file-system path; musicdb://sources/ answers."
)
MUSIC_SOURCES_ADDRESS: Final = "musicdb://sources/"
type SupportState = Literal["tested", "untested", "too_old"]
# Whether Kodi listed a folder: ``cant_tell`` when it refused (see FOLDERS_REFUSED_EVIDENCE).
type ListState = Literal["listed", "cant_tell"]


class KodiError(MediaServerRequestError):
    """A refusal or invalid answer from Kodi's remote control, in plain words. ``code`` is the
    JSON-RPC error code when Kodi gave one."""

    def __init__(
        self, message: str, *, status: int | None = None, reason: str = "", code: int | None = None
    ) -> None:
        super().__init__(message, status=status, reason=reason)
        self.code = code


@dataclass(frozen=True, slots=True)
class KodiVersion:
    """Kodi's interface version and program version."""

    interface: tuple[int, int, int] | None
    program: str
    version_text: str

    @property
    def interface_text(self) -> str:
        return "" if self.interface is None else ".".join(str(part) for part in self.interface)


@dataclass(frozen=True, slots=True)
class KodiSupport:
    """What a Kodi version allows (the design's "A different version")."""

    state: SupportState
    version_text: str
    interface_text: str

    @property
    def changes(self) -> bool:
        """Whether scans, history, Clean and cover refreshes may be sent: a tested interface.
        A newer interface is read and checked, and its changes wait: a scan is what drops a
        moved song's history in Kodi, so it waits with the carry."""

        return self.state == "tested"

    @property
    def automatic_changes(self) -> bool:
        return (
            self.changes and (self.version_text, self.interface_text) in VERIFIED_AUTOMATIC_BUILDS
        )

    def document(self) -> dict[str, object]:
        return {
            "state": self.state,
            "version": self.version_text,
            "interface": self.interface_text,
            "changes": self.changes,
        }


def support_for(version: KodiVersion) -> KodiSupport:
    interface = version.interface
    if interface is None or interface[0] < OLDEST_MAJOR:
        state: SupportState = "too_old"
    elif interface[0] in TESTED_MAJORS:
        state = "tested"
    else:
        state = "untested"
    return KodiSupport(state, version.version_text, version.interface_text)


@dataclass(frozen=True, slots=True)
class KodiSong:
    """One song: its id, file and history (user rating 1-10 or ``None``)."""

    songid: int
    file: str
    userrating: int | None = None
    rating: float | None = None
    plays: int = 0
    last_played: str = ""

    def values(self) -> dict[str, object]:
        """The song's writable fields as Kodi holds them."""

        return {
            USER_RATING: self.userrating or 0,
            RATING: self.rating or 0.0,
            PLAYS: self.plays,
            LAST_PLAYED: self.last_played,
        }


@dataclass(frozen=True, slots=True)
class KodiSource:
    """One of Kodi's music sources: its id (``None`` when Kodi gave none), name and folders."""

    sourceid: int | None
    label: str
    paths: tuple[str, ...]

    @property
    def library_address(self) -> str | None:
        """Its address in Kodi's own music library (``musicdb://sources/<id>/``)."""

        return None if self.sourceid is None else f"{MUSIC_SOURCES_ADDRESS}{self.sourceid}/"


@dataclass(frozen=True, slots=True)
class KodiTexture:
    textureid: int
    url: str
    cachedurl: str


def last_played_seconds(text: str) -> int | None:
    """Kodi's ``YYYY-MM-DD HH:MM:SS`` (the device's local time) as epoch seconds, read in this
    computer's time zone; ``None`` for never played or an unreadable value."""

    if not text:
        return None
    try:
        moment = datetime.strptime(text, LAST_PLAYED_FORMAT)
    except ValueError:
        return None
    seconds = int(moment.timestamp())
    return seconds if seconds > 0 else None


def last_played_text(seconds: int | None) -> str:
    """Epoch seconds as Kodi's last-played text, in this computer's time zone."""

    if seconds is None or seconds <= 0:
        return ""
    return datetime.fromtimestamp(seconds).strftime(LAST_PLAYED_FORMAT)


def _int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value:
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return None
    return None


def _song(document: object) -> KodiSong | None:
    if not isinstance(document, Mapping):
        return None
    songid = _int(document.get("songid"))
    file = document.get("file")
    if songid is None or songid < 1 or not isinstance(file, str) or not file.isprintable():
        return None
    userrating = _int(document.get(USER_RATING))
    raw_rating = document.get(RATING)
    rating = (
        float(raw_rating)
        if isinstance(raw_rating, int | float) and not isinstance(raw_rating, bool)
        else None
    )
    plays = _int(document.get(PLAYS))
    last = document.get(LAST_PLAYED)
    return KodiSong(
        songid=songid,
        file=file,
        userrating=userrating if userrating is not None and 1 <= userrating <= 10 else None,
        rating=rating if rating is not None and 0 < rating <= 10 else None,
        plays=max(0, min(plays or 0, 100_000_000)),
        last_played=last if isinstance(last, str) and last_played_seconds(last) else "",
    )


def _basic(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def folder_with_separator(server_folder: str, separator: str) -> str:
    """A folder as Kodi stores a song's path: with its trailing separator."""

    return server_folder.rstrip("\\/") + separator


def same_song_path(left: str, right: str, separator: str) -> bool:
    return left.casefold() == right.casefold() if separator == "\\" else left == right


class KodiClient:
    """One device's remote control (see the module)."""

    def __init__(
        self,
        requester: MediaServerRequester,
        *,
        username: str,
        password: str,
        pace: RequestPace | None = None,
    ) -> None:
        if not username.strip() or not password:
            raise ValueError("Kodi needs its web-server user and a stored password.")
        self._requester = requester
        self._authorization = _basic(username, password)
        self._pace = pace
        self._lock = threading.Lock()
        self._next_id = 0

    # ---- the transport ---------------------------------------------------------------------
    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float = 5.0,
        deadline: float = 12.0,
    ) -> Any:
        """One JSON-RPC request; the result, or :class:`KodiError` with Kodi's refusal."""

        if method not in METHODS:
            raise ValueError("That Kodi request is not one BeatNeat sends.")
        arguments = dict(params or {})
        if method == SET_SONG and not set(arguments) - {"songid"} <= WRITABLE_SONG_FIELDS:
            raise ValueError("BeatNeat never sends tag fields to Kodi.")
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
        document: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if arguments:
            document["params"] = arguments
        if len(json.dumps(document, allow_nan=False).encode("ascii")) > MAX_REQUEST_BYTES:
            raise ValueError("A Kodi request must stay within 64 KiB.")
        if self._pace is not None:
            self._pace.wait()
        response = self._requester.send(
            "POST",
            JSONRPC_PATH,
            headers={"Authorization": self._authorization},
            document=document,
            accept_statuses=frozenset({401}),
            timeout=timeout,
            deadline=deadline,
        )
        if response.status == 401:
            raise KodiError("Kodi refused the web-server user or password.", status=401)
        try:
            answer = json.loads(response.body)
        except (ValueError, RecursionError):
            raise KodiError("Kodi returned an invalid answer.") from None
        if not isinstance(answer, dict) or answer.get("jsonrpc") != "2.0":
            raise KodiError("Kodi returned an invalid answer.")
        if answer.get("id") != request_id:
            raise KodiError("Kodi answered another request.")
        error = answer.get("error")
        if isinstance(error, Mapping):
            code = _int(error.get("code"))
            raise KodiError("Kodi refused the request.", code=code)
        if "result" not in answer:
            raise KodiError("Kodi returned an invalid answer.")
        return answer["result"]

    # ---- version and settings --------------------------------------------------------------
    def version(self) -> KodiVersion:
        result = self.call(VERSION)
        version = result.get("version") if isinstance(result, Mapping) else None
        interface: tuple[int, int, int] | None = None
        if isinstance(version, Mapping):
            parts = [_int(version.get(name)) for name in ("major", "minor", "patch")]
            if all(part is not None and part >= 0 for part in parts):
                interface = (int(parts[0] or 0), int(parts[1] or 0), int(parts[2] or 0))
        program, text = "Kodi", ""
        try:
            application = self.call(APPLICATION, {"properties": ["name", "version"]})
        except KodiError:
            application = None
        if isinstance(application, Mapping):
            name = application.get("name")
            if isinstance(name, str) and name.isprintable():
                program = name[:64]
            found = application.get("version")
            if isinstance(found, Mapping):
                major, minor = _int(found.get("major")), _int(found.get("minor"))
                tag = found.get("tag")
                if major is not None and minor is not None:
                    text = f"{major}.{minor}"
                    if isinstance(tag, str) and tag not in {"", "stable"} and tag.isalpha():
                        text += f" {tag}"
        return KodiVersion(interface, program, text)

    def setting(self, name: str) -> object:
        result = self.call(SETTING, {"setting": name})
        return result.get("value") if isinstance(result, Mapping) else None

    def is_scanning(self) -> bool:
        result = self.call(INFO_BOOLEANS, {"booleans": [SCANNING]})
        if not isinstance(result, Mapping):
            raise KodiError("Kodi did not say whether it is scanning.")
        value = result.get(SCANNING)
        if value is None:
            value = next(
                (
                    item
                    for key, item in result.items()
                    if str(key).casefold() == SCANNING.casefold()
                ),
                None,
            )
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().casefold() in {"true", "1", "yes"}
        raise KodiError("Kodi did not say whether it is scanning.")

    def library_properties(self) -> dict[str, str]:
        result = self.call(
            LIBRARY_PROPERTIES,
            {"properties": ["librarylastupdated", "songslastadded", "songsmodified"]},
        )
        if not isinstance(result, Mapping):
            return {}
        return {
            key: str(value)[:64]
            for key, value in result.items()
            if isinstance(value, str | int) and str(value).isprintable()
        }

    def music_sources(self) -> list[KodiSource]:
        """Kodi's music sources, each with its id, name and folders as Kodi names them."""

        result = self.call(SOURCES, {"properties": ["file", "paths"]})
        found: list[KodiSource] = []
        for source in (result.get("sources") if isinstance(result, Mapping) else None) or ():
            if not isinstance(source, Mapping):
                continue
            paths = source.get("paths")
            folders: list[str] = []
            if isinstance(paths, list) and paths:
                folders.extend(str(path) for path in paths if isinstance(path, str))
            elif isinstance(source.get("file"), str):
                folders.append(str(source["file"]))
            folders = [path for path in dict.fromkeys(folders) if path and path.isprintable()]
            if not folders:
                continue
            sourceid = _int(source.get("sourceid"))
            label = source.get("label")
            found.append(
                KodiSource(
                    sourceid=sourceid if sourceid is not None and sourceid > 0 else None,
                    label=label[:128] if isinstance(label, str) and label.isprintable() else "",
                    paths=tuple(folders),
                )
            )
        return found

    def sources(self) -> list[str]:
        """Each folder of Kodi's music sources, as Kodi names it."""

        return list(dict.fromkeys(path for source in self.music_sources() for path in source.paths))

    def list_state(self, directory: str) -> ListState:
        """0.8.64 (Kodi phase 2, finding 1): whether Kodi lists ``directory`` now: ``listed``,
        or ``cant_tell`` when it refuses. Kodi 22 refuses every file-system path
        (:data:`FOLDERS_REFUSED_EVIDENCE`), so a refusal never says the folder is unreachable."""

        try:
            result = self.call(
                DIRECTORY,
                {"directory": directory, "media": "music", "limits": {"start": 0, "end": 1}},
                timeout=15.0,
                deadline=30.0,
            )
        except KodiError as error:
            if error.status == 401:
                raise
            return "cant_tell"
        if isinstance(result, Mapping) and isinstance(result.get("limits"), Mapping):
            return "listed"
        return "cant_tell"

    def can_list(self, directory: str) -> bool:
        """Whether Kodi listed ``directory`` now (``False`` also when it can't tell)."""

        return self.list_state(directory) == "listed"

    # ---- songs -------------------------------------------------------------------------------
    def songs_page(
        self, start: int, end: int, song_filter: Mapping[str, Any] | None = None
    ) -> tuple[list[KodiSong], int]:
        params: dict[str, Any] = {
            "properties": list(SONG_PROPERTIES),
            "limits": {"start": start, "end": end},
        }
        if song_filter is not None:
            params["filter"] = dict(song_filter)
        result = self.call(GET_SONGS, params, timeout=30.0, deadline=60.0)
        if not isinstance(result, Mapping):
            raise KodiError("Kodi returned an invalid song list.")
        limits = result.get("limits")
        total = _int(limits.get("total")) if isinstance(limits, Mapping) else None
        songs = result.get("songs") or []
        if total is None or total < 0 or not isinstance(songs, list):
            raise KodiError("Kodi returned an invalid song list.")
        if len(songs) > _MAX_SONGS_PER_READ:
            raise KodiError("Kodi returned more songs than one read takes.")
        return [song for item in songs if (song := _song(item)) is not None], total

    def all_songs(
        self,
        *,
        page: int = PAGE_SIZE,
        song_filter: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
        start: int = 0,
    ) -> tuple[list[KodiSong], int, bool]:
        """Every song in pages (an answer past the 1 MB limit is read again in smaller pages).
        Returns the songs, the total and whether the read stopped early."""

        found: list[KodiSong] = []
        position, total, size = start, None, page
        while total is None or position < total:
            if is_cancelled is not None and is_cancelled():
                return found, total or 0, True
            try:
                songs, total = self.songs_page(position, position + size, song_filter)
            except MediaServerRequestError as error:
                if error.reason != "too_large" or size <= _MIN_PAGE:
                    raise
                size = max(_MIN_PAGE, size // 2)
                continue
            found.extend(songs)
            position += size
            if progress is not None:
                progress(min(position, total), total)
            if not songs and position >= total:
                break
        return found, total or 0, False

    def song_count(self) -> int:
        _songs, total = self.songs_page(0, 1)
        return total

    def newest_song(self) -> KodiSong | None:
        result = self.call(
            GET_SONGS,
            {
                "properties": list(SONG_PROPERTIES),
                "limits": {"start": 0, "end": 1},
                "sort": {"method": "dateadded", "order": "descending"},
            },
        )
        songs = result.get("songs") if isinstance(result, Mapping) else None
        return _song(songs[0]) if isinstance(songs, list) and songs else None

    def folder_songs(self, server_folder: str, separator: str) -> list[KodiSong]:
        """The songs whose file is directly in ``server_folder`` (exactly, read back)."""

        folder = folder_with_separator(server_folder, separator)
        songs, _total, _stopped = self.all_songs(
            song_filter={"field": "path", "operator": "is", "value": folder}
        )
        return [
            song
            for song in songs
            if same_song_path(song.file[: len(folder)], folder, separator)
            and separator not in song.file[len(folder) :]
        ]

    def song_by_path(self, server_path: str, separator: str) -> KodiSong | None:
        folder, _sep, name = server_path.rpartition(separator)
        if not folder or not name:
            return None
        song_filter = {
            "and": [
                {
                    "field": "path",
                    "operator": "is",
                    "value": folder_with_separator(folder, separator),
                },
                {"field": "filename", "operator": "is", "value": name},
            ]
        }
        songs, _total = self.songs_page(0, 50, song_filter)
        matches = [song for song in songs if same_song_path(song.file, server_path, separator)]
        if len(matches) > 1:
            raise KodiError("Kodi lists one file as two songs.")
        return matches[0] if matches else None

    def song(self, songid: int) -> KodiSong | None:
        try:
            result = self.call(GET_SONG, {"songid": songid, "properties": list(SONG_PROPERTIES)})
        except KodiError as error:
            if error.code == _INVALID_PARAMS:
                return None  # Kodi's answer for a song id it no longer has
            raise
        details = result.get("songdetails") if isinstance(result, Mapping) else None
        song = _song(details)
        return song if song is not None and song.songid == songid else None

    def song_art(self, songid: int) -> dict[str, str]:
        try:
            result = self.call(GET_SONG, {"songid": songid, "properties": ["art"]})
        except KodiError as error:
            if error.code == _INVALID_PARAMS:
                return {}
            raise
        details = result.get("songdetails") if isinstance(result, Mapping) else None
        art = details.get("art") if isinstance(details, Mapping) else None
        if not isinstance(art, Mapping):
            return {}
        return {
            str(key): str(value)
            for key, value in art.items()
            if isinstance(value, str) and value and value.isprintable()
        }

    # ---- changes (Kodi's library only) --------------------------------------------------------
    def set_song(self, songid: int, values: Mapping[str, object], support: KodiSupport) -> None:
        """Set a song's rating, plays or last played (never a tag field). The caller reads the
        song back."""

        if not support.changes:
            raise KodiError(
                "This Kodi version is not tested for library changes. Nothing was changed."
            )
        if not values or not set(values) <= WRITABLE_SONG_FIELDS:
            raise ValueError("BeatNeat never sends tag fields to Kodi.")
        params: dict[str, object] = {"songid": songid}
        for name, value in values.items():
            if name == LAST_PLAYED:
                if not isinstance(value, str) or (value and last_played_seconds(value) is None):
                    raise ValueError("Kodi's last played is YYYY-MM-DD HH:MM:SS.")
            elif name == RATING:
                if not isinstance(value, int | float) or isinstance(value, bool):
                    raise ValueError("A Kodi rating is a number from 0 to 10.")
                if not 0 <= float(value) <= 10:
                    raise ValueError("A Kodi rating is a number from 0 to 10.")
            elif not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("A Kodi user rating or play count is a whole number.")
            elif name == USER_RATING and value > 10:
                raise ValueError("A Kodi user rating is from 0 to 10.")
            params[name] = value
        result = self.call(SET_SONG, params)
        if result != "OK":
            raise KodiError("Kodi did not accept the change.")

    def scan(self, server_folder: str, support: KodiSupport) -> None:
        """Ask Kodi to scan one folder in the background (the caller waits until it is idle
        first: a scan request stops a running scan)."""

        if not support.changes:
            raise KodiError("This Kodi version is not tested for library changes.")
        if not server_folder or not server_folder.isprintable():
            raise ValueError("A Kodi scan needs a folder.")
        result = self.call(SCAN, {"directory": server_folder, "showdialogs": False})
        if result != "OK":
            raise KodiError("Kodi did not start the scan.")

    def clean(self, support: KodiSupport) -> None:
        """Kodi's Clean: removes every song whose file Kodi can't find. Only the Clean on
        request sends it, after its preview and reachability checks."""

        if not support.changes:
            raise KodiError("This Kodi version is not tested for library changes.")
        result = self.call(CLEAN, {"showdialogs": False})
        if result != "OK":
            raise KodiError("Kodi did not start the Clean.")

    def textures(self, url: str) -> list[KodiTexture]:
        """The cached pictures Kodi keeps for one image address (exactly, read back)."""

        result = self.call(
            TEXTURES,
            {
                "properties": ["url", "cachedurl"],
                "filter": {"field": "url", "operator": "is", "value": url},
            },
        )
        found: list[KodiTexture] = []
        for item in (result.get("textures") if isinstance(result, Mapping) else None) or ():
            if not isinstance(item, Mapping):
                continue
            textureid = _int(item.get("textureid"))
            found_url = item.get("url")
            cached = item.get("cachedurl")
            if textureid is None or textureid < 1 or not isinstance(found_url, str):
                continue
            found.append(
                KodiTexture(textureid, found_url, cached if isinstance(cached, str) else "")
            )
        return found

    def remove_texture(self, textureid: int, support: KodiSupport) -> None:
        if not support.changes:
            raise KodiError("This Kodi version is not tested for library changes.")
        try:
            result = self.call(REMOVE_TEXTURE, {"textureid": textureid})
        except KodiError as error:
            if error.code == _INVALID_PARAMS:
                return  # already gone: the cache refilled or someone else removed it
            raise
        if result != "OK":
            raise KodiError("Kodi did not remove the cached picture.")


def wanted_cover_urls(art: Mapping[str, str]) -> list[str]:
    """The cover addresses of a song's art: its own picture and its album's."""

    return list(dict.fromkeys(art[key] for key in COVER_ART_KEYS if art.get(key)))


# ---- the stored-key Test probe (the seam for 0.8.61's key Tests) --------------------------------
def kodi_probe_request(
    base: str, username: str, secret: str, *, is_cancelled: Callable[[], bool]
) -> HttpRequest:
    """0.8.61's stored-key Test asks one bounded, read-only request per provider
    (``providers/credential_probe.build_probe``): for Kodi, ``JSONRPC.Version`` with the
    web-server user. Plug in as ``case "kodi": return kodi_probe_request(...)``."""

    if not username.strip() or not secret:
        raise ValueError("Invalid credential format.")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": VERSION}).encode("ascii")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Cache-Control": "no-cache",
        "User-Agent": "BeatNeat",
        "Authorization": _basic(username, secret),
    }
    return HttpRequest(
        "POST",
        f"{base}{JSONRPC_PATH}",
        headers,
        body,
        timeout=4.0,
        maximum_response_bytes=65_536,
        is_cancelled=is_cancelled,
        deadline_seconds=7.0,
    )


type ProbeStatus = Literal["ok", "rejected", "forbidden", "unexpected_response", "unreachable"]


def read_kodi_probe(response: HttpResponse) -> ProbeStatus:
    """Read the probe's answer: plug in as ``if provider == "kodi": return
    read_kodi_probe(response), None``."""

    if response.status == 401:
        return "rejected"
    if response.status == 403:
        return "forbidden"
    if response.status in {502, 503, 504}:
        return "unreachable"
    try:
        answer = json.loads(response.body)
    except (ValueError, RecursionError):
        return "unexpected_response"
    if (
        response.status == 200
        and isinstance(answer, dict)
        and isinstance(answer.get("result"), dict)
        and isinstance(answer["result"].get("version"), dict)
    ):
        return "ok"
    return "unexpected_response"


__all__ = [
    "CHANGES",
    "METHODS",
    "WRITABLE_SONG_FIELDS",
    "KodiClient",
    "KodiError",
    "KodiSong",
    "KodiSource",
    "KodiSupport",
    "KodiTexture",
    "KodiVersion",
    "kodi_probe_request",
    "last_played_seconds",
    "last_played_text",
    "read_kodi_probe",
    "support_for",
    "wanted_cover_urls",
]

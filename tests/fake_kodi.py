"""A small fake Kodi JSON-RPC server for the automated tests (0.8.63).

It is a real HTTP server on 127.0.0.1 that the tests start, built from Kodi's documented
interface (``methods.json``/``types.json``, interface 13) and the scanner's behaviour the design
cites, so BeatNeat's client is tested over the wire on Windows and Linux CI alike. It never
touches a file: its "disk" is a mapping of server paths to the tags a scan reads.

What it records, so a test can fail on it:

* ``requests``: each call's method and parameters (passwords are not kept);
* ``violations``: any call outside :data:`ALLOWED` (a file delete, a playlist edit, a tag field
  in ``SetSongDetails``...), a scan requested while Kodi is scanning (Kodi would stop its own
  scan) and a Clean while scanning (Kodi ignores it). Such a request is answered as an error.

``refuse_file_paths`` (0.8.64) answers ``Files.GetDirectory`` for every file-system path with
-32602, as Kodi 22.0 RC2 (interface 13.2000.0) did on a real install; its library's own
addresses (``musicdb://sources/``, ``addons://``) answer on every version.

Kodi's real rescan behaviour (``MusicInfoScanner``): a scanned folder's songs are removed and
added again with new song ids; history is kept only for an unchanged full path, so a moved file
is a new song with no history. 0.8.64: but a scanned file whose album, disc, track and title
match an existing song takes that song over (the same song id, its path changed, its rating,
plays and last played cleared),
as Kodi 22.0 RC2 did on a real install: Kodi keeps one song for two files with the same tags, at
whichever path it scanned last. :meth:`FakeLibrary.tag` gives a file those tags. Clean removes
every song whose file it can't find, including the songs of a share that is offline. Several
devices can share one :class:`FakeLibrary` (one MySQL or MariaDB library); each device keeps
its own cover cache.
"""

from __future__ import annotations

import base64
import contextlib
import json
import ssl
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote

ALLOWED = frozenset(
    {
        "JSONRPC.Version",
        "Application.GetProperties",
        "AudioLibrary.GetSongs",
        "AudioLibrary.GetSongDetails",
        "AudioLibrary.SetSongDetails",
        "AudioLibrary.Scan",
        "AudioLibrary.Clean",
        "AudioLibrary.GetProperties",
        "AudioLibrary.GetSources",
        "Files.GetDirectory",
        "Textures.GetTextures",
        "Textures.RemoveTexture",
        "XBMC.GetInfoBooleans",
        "Settings.GetSettingValue",
    }
)
SONG_FIELDS = frozenset({"userrating", "rating", "playcount", "lastplayed"})
MAX_BODY = 64 * 1024
INVALID_PARAMS = -32602


@dataclass
class FakeSong:
    songid: int
    file: str
    userrating: int = 0
    rating: float = 0.0
    playcount: int = 0
    lastplayed: str = ""
    dateadded: int = 0
    # 0.8.64: album, disc, track and title (casefolded), when the file has them.
    identity: tuple[str, ...] | None = None

    def value(self, name: str) -> object:
        if name == "file":
            return self.file
        if name == "art":
            return {"thumb": wrap_music(self.file), "album.thumb": wrap_music(self.file)}
        return getattr(self, name, "")


def wrap_music(path: str) -> str:
    """Kodi's address of a file's embedded picture."""

    encoded = "".join(
        character if character.isalnum() or character in "-_.!()~" else f"%{ord(character):02x}"
        for character in path
    )
    return f"image://music@{encoded}/"


def unwrap(url: str) -> str:
    if url.startswith("image://") and "@" not in url.split("/", 3)[2]:
        return unquote(url[len("image://") :].rstrip("/"))
    return url


def _identity(tags: dict[str, Any] | None) -> tuple[str, ...] | None:
    """0.8.64: the tags Kodi matches songs by (album, disc, track, title), when all are set."""

    if not tags or not all(tags.get(name) for name in ("album", "track", "title")):
        return None
    return (
        str(tags["album"]).casefold(),
        str(tags.get("disc") or 1),
        str(tags["track"]),
        str(tags["title"]).casefold(),
    )


def _separator(path: str) -> str:
    return "\\" if "\\" in path else "/"


def _folder(path: str) -> str:
    separator = _separator(path)
    return path.rsplit(separator, 1)[0] + separator


class FakeLibrary:
    """One music library (a device's own database, or a shared MySQL or MariaDB one)."""

    def __init__(self) -> None:
        self.songs: dict[int, FakeSong] = {}
        self.disk: dict[str, dict[str, Any]] = {}
        self.next_id = 1
        self.clock = 0
        self.last_updated = "2026-11-01 10:00:00"
        self.last_added = "2026-11-01 10:00:00"
        self.offline: set[str] = set()
        self.sources: list[str] = []
        self.lock = threading.RLock()
        self._index: dict[str, list[int]] | None = None
        self._ordered: list[FakeSong] | None = None

    def _tick(self) -> None:
        self.clock += 1
        self.last_updated = f"2026-11-02 10:{self.clock // 60 % 60:02d}:{self.clock % 60:02d}"

    def add(self, file: str, **history: Any) -> int:
        with self.lock:
            songid = self.next_id
            self.next_id += 1
            tags = self.disk.setdefault(file, {})
            self.songs[songid] = FakeSong(
                songid, file, dateadded=self.clock, identity=_identity(tags), **history
            )
            self._index = self._ordered = None
            self.last_added = f"2026-11-02 09:00:{songid % 60:02d}"
            return songid

    def add_many(self, files: list[str]) -> None:
        with self.lock:
            for file in files:
                songid = self.next_id
                self.next_id += 1
                self.songs[songid] = FakeSong(songid, file)
                self.disk[file] = {}
            self._index = self._ordered = None

    def tag(self, file: str, **tags: Any) -> None:
        """0.8.64: the file holds these tags (album, disc, track, title); Kodi's song for it,
        if any, is matched by them from now on."""

        with self.lock:
            self.disk.setdefault(file, {}).update(tags)
            for song in self.songs.values():
                if song.file == file:
                    song.identity = _identity(self.disk[file])

    def move_on_disk(self, old: str, new: str) -> None:
        """BeatNeat moved the file: Kodi's song still names the old path."""

        with self.lock:
            self.disk[new] = self.disk.pop(old, {})

    def by_file(self, file: str) -> FakeSong | None:
        with self.lock:
            return next((song for song in self.songs.values() if song.file == file), None)

    def ordered(self) -> list[FakeSong]:
        with self.lock:
            if self._ordered is None:
                self._ordered = sorted(self.songs.values(), key=lambda item: item.songid)
            return self._ordered

    def index(self) -> dict[str, list[int]]:
        with self.lock:
            if self._index is None:
                found: dict[str, list[int]] = {}
                for song in sorted(self.songs.values(), key=lambda item: item.songid):
                    found.setdefault(_folder(song.file).casefold(), []).append(song.songid)
                self._index = found
            return self._index

    def scan_folder(self, folder: str) -> None:
        """Kodi's rescan of one changed folder (see the module)."""

        with self.lock:
            wanted = folder.rstrip("\\/") + _separator(folder)
            # 0.8.64: a file no song names yet takes over the song with its tags, wherever
            # it is (Kodi keeps one song for two files with the same tags).
            listed = {song.file for song in self.songs.values()}
            moved: set[str] = set()
            for file, tags in sorted(self.disk.items()):
                identity = _identity(tags)
                if _folder(file).casefold() != wanted.casefold() or file in listed or not identity:
                    continue
                match = next(
                    (
                        song
                        for song in sorted(self.songs.values(), key=lambda item: item.songid)
                        if song.identity == identity and song.file not in moved
                    ),
                    None,
                )
                if match is not None:
                    match.file = file
                    # Kodi 22 clears the moved song's rating, plays and last played.
                    match.userrating, match.rating, match.playcount, match.lastplayed = (
                        0,
                        0.0,
                        0,
                        "",
                    )
                    moved.add(file)
            history = {}
            for songid in list(self.songs):
                song = self.songs[songid]
                if _folder(song.file).casefold() != wanted.casefold() or song.file in moved:
                    continue
                if song.file in self.disk and not self._is_offline(song.file):
                    history[song.file] = (
                        song.userrating,
                        song.rating,
                        song.playcount,
                        song.lastplayed,
                    )
                del self.songs[songid]
            for file, tags in sorted(self.disk.items()):
                if _folder(file).casefold() != wanted.casefold() or file in moved:
                    continue
                kept = history.get(file)
                identity = _identity(tags)
                if (
                    kept is None
                    and identity is not None
                    and any(song.identity == identity for song in self.songs.values())
                ):
                    continue  # Kodi's one song for these tags names another file
                if kept is not None:
                    userrating, rating, plays, last = kept
                else:
                    userrating, rating, plays, last = int(tags.get("userrating", 0)), 0.0, 0, ""
                songid = self.next_id
                self.next_id += 1
                self.songs[songid] = FakeSong(
                    songid,
                    file,
                    userrating,
                    rating,
                    plays,
                    last,
                    dateadded=self.clock,
                    identity=_identity(tags),
                )
                if kept is None:
                    self.last_added = f"2026-11-02 11:00:{songid % 60:02d}"
            self._index = self._ordered = None
            self._tick()

    def scan_tree(self, directory: str) -> None:
        """A requested scan: the folder and every folder inside it (Kodi's scan is recursive)."""

        with self.lock:
            prefix = (directory.rstrip("\\/") + _separator(directory)).casefold()
            folders = {
                _folder(file)
                for file in (*self.disk, *(song.file for song in self.songs.values()))
                if _folder(file).casefold().startswith(prefix)
            }
        for folder in sorted(folders or {directory}):
            self.scan_folder(folder)

    def clean(self) -> list[int]:
        with self.lock:
            gone = [
                songid
                for songid, song in self.songs.items()
                if song.file not in self.disk or self._is_offline(song.file)
            ]
            for songid in gone:
                del self.songs[songid]
            self._index = self._ordered = None
            self._tick()
            return gone

    def _is_offline(self, path: str) -> bool:
        return any(path.casefold().startswith(prefix.casefold()) for prefix in self.offline)


class FakeKodi:
    """One Kodi device's web server (see the module)."""

    def __init__(
        self,
        *,
        library: FakeLibrary | None = None,
        interface: tuple[int, int, int] = (13, 5, 0),
        version: tuple[int, int] = (21, 3),
        users: dict[str, str] | None = None,
        settings: dict[str, object] | None = None,
    ) -> None:
        self.library = library or FakeLibrary()
        self.interface = interface
        self.version = version
        self.users = users if users is not None else {"kodi": "test-password"}
        self.settings: dict[str, object] = {
            "musiclibrary.updateonstartup": False,
            "services.esallinterfaces": False,
            **(settings or {}),
        }
        self.textures: dict[int, tuple[str, str]] = {}
        self._next_texture = 1
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.violations: list[dict[str, Any]] = []
        self.scan_seconds = 0.0
        self.clean_seconds = 0.0
        self.scanning_until = 0.0
        self.scans: list[str] = []
        self.cleans = 0
        self.drop_after_changes: int | None = None
        self.changes = 0
        self.delay_seconds = 0.0
        # 0.8.64: Kodi 22's Files.GetDirectory answers -32602 for every file-system path.
        self.refuse_file_paths = False
        # 0.8.64: source ids whose musicdb://sources/<id>/ address Kodi no longer answers.
        self.unknown_sources: set[int] = set()
        # 0.8.64: Kodi 22 accepts lastplayed "" and ignores it (the real install, 2026-11-29).
        self.ignores_empty_last_played = False
        # 0.8.64: folders whose requested scan Kodi skips ("does not exist - skipping scan").
        self.skip_scans: set[str] = set()
        self.skipped: list[str] = []
        self.tls: ssl.SSLContext | None = None
        self._dropping: threading.Thread | None = None
        self._lock = threading.RLock()
        self._server: ThreadingHTTPServer | None = None
        self.port = 0

    # ---- controls --------------------------------------------------------------------------
    @property
    def url(self) -> str:
        scheme = "https" if self.tls is not None else "http"
        return f"{scheme}://127.0.0.1:{self.port}"

    def cache(self, url: str, cached: str = "") -> int:
        """Kodi cached a picture for ``url`` (an image address or a file path)."""

        with self._lock:
            textureid = self._next_texture
            self._next_texture += 1
            self.textures[textureid] = (unwrap(url), cached or f"{textureid:x}/{textureid}.jpg")
            return textureid

    def calls(self, method: str) -> list[dict[str, Any]]:
        with self._lock:
            return [params for name, params in self.requests if name == method]

    @property
    def scanning(self) -> bool:
        return time.monotonic() < self.scanning_until

    def start(self) -> FakeKodi:
        server = _Server(("127.0.0.1", self.port), _handler(self))
        server.fake = self
        server.daemon_threads = True
        self._server = server
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return self

    def close(self) -> None:
        self._close_server(self._server)

    def _close_server(self, server: ThreadingHTTPServer | None) -> None:
        if server is None:
            return
        server.shutdown()
        server.server_close()
        with self._lock:
            if self._server is server:
                self._server = None

    def wait_closed(self, timeout: float = 10.0) -> None:
        if self._dropping is not None:
            self._dropping.join(timeout)

    def reopen(self) -> None:
        self.start()

    # ---- the interface -------------------------------------------------------------------
    def answer(self, body: bytes, authorization: str | None) -> tuple[int, bytes]:
        if len(body) > MAX_BODY:
            return 413, b""
        if not self._authorized(authorization):
            return 401, b""
        try:
            document = json.loads(body)
        except ValueError:
            return 200, json.dumps(_error(None, -32700, "Parse error.")).encode()
        if isinstance(document, list):
            answers = [self._one(item) for item in document]
            return 200, json.dumps([item for item in answers if item is not None]).encode()
        answer = self._one(document)
        if answer is None:
            return 0, b""
        return 200, json.dumps(answer).encode()

    def _authorized(self, authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Basic "):
            return False
        try:
            user, _sep, password = base64.b64decode(authorization[6:]).decode().partition(":")
        except ValueError:
            return False
        return self.users.get(user) == password

    def _one(self, document: object) -> dict[str, Any] | None:
        if not isinstance(document, dict) or document.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid request.")
        request_id = document.get("id")
        method = document.get("method")
        params = document.get("params") or {}
        with self._lock:
            self.requests.append((str(method), dict(params) if isinstance(params, dict) else {}))
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        if method not in ALLOWED:
            with self._lock:
                self.violations.append({"kind": "not_allowed", "method": method})
            return _error(request_id, -32601, "Method not found.")
        if method in {"AudioLibrary.SetSongDetails", "Textures.RemoveTexture"}:
            with self._lock:
                if self.drop_after_changes is not None and self.changes >= self.drop_after_changes:
                    self._dropping = threading.Thread(
                        target=self._close_server, args=(self._server,), daemon=True
                    )
                    self._dropping.start()
                    return None
                self.changes += 1
        handler = getattr(self, "_" + str(method).replace(".", "_"))
        try:
            return {"jsonrpc": "2.0", "id": request_id, "result": handler(params)}
        except _Invalid as invalid:
            return _error(request_id, INVALID_PARAMS, str(invalid))

    # ---- methods ---------------------------------------------------------------------------
    def _JSONRPC_Version(self, _params: dict[str, Any]) -> Any:
        major, minor, patch = self.interface
        return {"version": {"major": major, "minor": minor, "patch": patch}}

    def _Application_GetProperties(self, params: dict[str, Any]) -> Any:
        major, minor = self.version
        return {
            "name": "Kodi",
            "version": {"major": major, "minor": minor, "revision": "fixture", "tag": "stable"},
        }

    def _matches(self, song: FakeSong, rule: dict[str, Any]) -> bool:
        if "and" in rule:
            return all(self._matches(song, item) for item in rule["and"])
        if "or" in rule:
            return any(self._matches(song, item) for item in rule["or"])
        if rule.get("operator") != "is":
            raise _Invalid("Only is is used.")
        value = str(rule.get("value", "")).casefold()
        if rule.get("field") == "path":
            return _folder(song.file).casefold() == value
        if rule.get("field") == "filename":
            return song.file.rsplit(_separator(song.file), 1)[-1].casefold() == value
        raise _Invalid("Unknown field.")

    def _songs(self, song_filter: dict[str, Any] | None) -> list[FakeSong]:
        library = self.library
        with library.lock:
            if song_filter is None:
                return library.ordered()
            folder = None
            rules = song_filter.get("and") or [song_filter]
            for rule in rules:
                if rule.get("field") == "path":
                    folder = str(rule.get("value", "")).casefold()
            ids = library.index().get(folder, []) if folder is not None else list(library.songs)
            return [
                song
                for songid in ids
                if (song := library.songs.get(songid)) is not None
                and self._matches(song, song_filter)
            ]

    def _AudioLibrary_GetSongs(self, params: dict[str, Any]) -> Any:
        songs = self._songs(params.get("filter"))
        sort = params.get("sort") or {}
        if sort.get("method") == "dateadded":
            songs = sorted(songs, key=lambda song: (song.dateadded, song.songid))
            if sort.get("order") == "descending":
                songs.reverse()
        limits = params.get("limits") or {}
        start = int(limits.get("start", 0))
        end = int(limits.get("end", -1))
        page = songs[start:] if end < 0 else songs[start:end]
        properties = params.get("properties") or []
        return {
            "limits": {"start": start, "end": start + len(page), "total": len(songs)},
            "songs": [
                {
                    "songid": song.songid,
                    "label": song.file,
                    **{name: song.value(name) for name in properties},
                }
                for song in page
            ],
        }

    def _AudioLibrary_GetSongDetails(self, params: dict[str, Any]) -> Any:
        song = self.library.songs.get(int(params.get("songid", 0)))
        if song is None:
            raise _Invalid("No such song.")
        properties = params.get("properties") or []
        return {"songdetails": {"songid": song.songid, **{n: song.value(n) for n in properties}}}

    def _AudioLibrary_SetSongDetails(self, params: dict[str, Any]) -> Any:
        fields = set(params) - {"songid"}
        if not fields <= SONG_FIELDS:
            with self._lock:
                self.violations.append({"kind": "tag_field_sent", "params": params})
            raise _Invalid("Tag fields are not BeatNeat's to send.")
        with self.library.lock:
            song = self.library.songs.get(int(params.get("songid", 0)))
            if song is None:
                raise _Invalid("No such song.")
            last = params.get("lastplayed")
            if last is not None and last != "" and not _strict_date(str(last)):
                raise _Invalid("lastplayed must be YYYY-MM-DD HH:MM:SS.")
            for name in fields:
                if name == "lastplayed" and params[name] == "" and self.ignores_empty_last_played:
                    continue  # Kodi 22 accepts an empty last played and keeps its own
                setattr(song, name, params[name])
        return "OK"

    def _AudioLibrary_Scan(self, params: dict[str, Any]) -> Any:
        directory = str(params.get("directory") or "")
        with self._lock:
            if self.scanning:
                self.violations.append({"kind": "scan_while_scanning", "directory": directory})
                self.scanning_until = 0.0
                raise _Invalid("A scan was running and is now stopped.")
            self.scans.append(directory)
            if directory and directory.rstrip("\\/") in self.skip_scans:
                # 0.8.64: Kodi 22 logged "does not exist - skipping scan" for a folder that
                # existed, after an earlier scan of it ran late; a scan of its parent finds it.
                self.skipped.append(directory)
            elif directory:
                self.library.scan_tree(directory)
            self.scanning_until = time.monotonic() + self.scan_seconds
        return "OK"

    def _AudioLibrary_Clean(self, params: dict[str, Any]) -> Any:
        with self._lock:
            if self.scanning:
                self.violations.append({"kind": "clean_while_scanning"})
                return "OK"  # Kodi ignores it
            self.cleans += 1
            self.library.clean()
            self.scanning_until = time.monotonic() + self.clean_seconds
        return "OK"

    def _AudioLibrary_GetProperties(self, params: dict[str, Any]) -> Any:
        library = self.library
        return {
            "librarylastupdated": library.last_updated,
            "songslastadded": library.last_added,
            "songsmodified": library.last_updated,
        }

    def _AudioLibrary_GetSources(self, params: dict[str, Any]) -> Any:
        sources = [
            {"label": path, "file": path, "paths": [path], "sourceid": index + 1}
            for index, path in enumerate(self.library.sources)
        ]
        return {
            "limits": {"start": 0, "end": len(sources), "total": len(sources)},
            "sources": sources,
        }

    def _Files_GetDirectory(self, params: dict[str, Any]) -> Any:
        directory = str(params.get("directory") or "")
        sources = self.library.sources
        if directory.startswith("musicdb://sources/"):
            # Kodi's own library addresses answer on every version (Kodi 22 included).
            rest = directory[len("musicdb://sources/") :].strip("/")
            if not rest:
                files = [
                    {"file": f"musicdb://sources/{index}/", "label": path, "filetype": "directory"}
                    for index, path in enumerate(sources, start=1)
                ]
                total = len(files)
                return {"limits": {"start": 0, "end": total, "total": total}, "files": files}
            if (
                not rest.isdigit()
                or not 1 <= int(rest) <= len(sources)
                or int(rest) in self.unknown_sources
            ):
                raise _Invalid("Invalid directory.")
            return {"limits": {"start": 0, "end": 0, "total": 0}, "files": []}
        if directory.startswith("addons://"):
            return {"limits": {"start": 0, "end": 0, "total": 0}, "files": []}
        if self.refuse_file_paths:
            # 0.8.64: Kodi 22 (interface 13.2000.0) refuses every file-system path and
            # special://, its own sources included (the real install, 2026-11-29).
            raise _Invalid("Invalid params.")
        if self.library._is_offline(directory):
            raise _Invalid("Invalid directory.")
        return {"limits": {"start": 0, "end": 0, "total": 0}, "files": []}

    def _Textures_GetTextures(self, params: dict[str, Any]) -> Any:
        rule = params.get("filter") or {}
        wanted = unwrap(str(rule.get("value", "")))
        with self._lock:
            found = [
                {"textureid": textureid, "url": url, "cachedurl": cached}
                for textureid, (url, cached) in sorted(self.textures.items())
                if rule.get("field") == "url" and url == wanted
            ]
        return {"textures": found}

    def _Textures_RemoveTexture(self, params: dict[str, Any]) -> Any:
        with self._lock:
            if self.textures.pop(int(params.get("textureid", 0)), None) is None:
                raise _Invalid("No such texture.")
        return "OK"

    def _XBMC_GetInfoBooleans(self, params: dict[str, Any]) -> Any:
        return {name: self.scanning for name in params.get("booleans") or ()}

    def _Settings_GetSettingValue(self, params: dict[str, Any]) -> Any:
        name = str(params.get("setting"))
        if name not in self.settings:
            raise _Invalid("No such setting.")
        return {"value": self.settings[name]}


class _Invalid(Exception):
    pass


def _strict_date(text: str) -> bool:
    try:
        time.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return len(text) == 19


def _error(request_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class _Server(ThreadingHTTPServer):
    fake: FakeKodi

    def get_request(self) -> tuple[Any, Any]:
        connection, address = super().get_request()
        context = self.fake.tls
        if context is not None:
            connection = context.wrap_socket(connection, server_side=True)
        return connection, address

    def handle_error(self, request: Any, client_address: Any) -> None:
        return


def _handler(fake: FakeKodi) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            if self.path != "/jsonrpc":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            status, answer = fake.answer(body, self.headers.get("Authorization"))
            if status == 0:
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.connection.shutdown(2)
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def do_GET(self) -> None:
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler


def history_of(song: FakeSong | None) -> tuple[int, int, str] | None:
    return None if song is None else (song.userrating, song.playcount, song.lastplayed)


__all__ = ["ALLOWED", "FakeKodi", "FakeLibrary", "FakeSong", "history_of", "unwrap", "wrap_music"]

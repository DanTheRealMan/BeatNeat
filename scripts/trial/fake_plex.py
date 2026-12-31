"""A made-up Plex server for the trial, over the demo library's real files.

It answers the requests ``application/plex_integration.PlexClient`` sends, on 127.0.0.1 only. A
scan reads the tags of the files that are really there, so a repair made in the trial shows up as
it would with a real Plex: a changed file updates its song, a renamed one becomes a new item and a
removed one leaves the library and its playlists. Everything it knows is kept in
``servers/plex.json`` of the trial's data folder, with the pictures beside it.

Like a real server it holds things of its own: plays, ratings, playlists, edited titles, albums it
lists twice and artists in two spellings (``set_up`` makes those).
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any, Final
from urllib.parse import parse_qsl, unquote, urlsplit

from scripts.trial.demo_music import made_up_id

SECTION: Final = "1"
SERVER_ROOT: Final = "/music"
MACHINE: Final = "trialplexserver00000000000000000000000000"
KINDS: Final = {"artist": 8, "album": 9, "track": 10}
SOUNDS: Final = (".mp3", ".flac", ".m4a", ".wav", ".aiff", ".ogg", ".opus")
TAG_KINDS: Final = {
    "genre": "Genre",
    "mood": "Mood",
    "label": "Label",
    "collection": "Collection",
}
_MAX_BODY: Final = 12_000_000


@dataclass
class Item:
    """An artist, an album or a song, as this server lists it."""

    key: str
    kind: str
    title: str
    parent: str = ""
    guid: str = ""
    sort: str = ""
    # The names in the files' tags that lead here: an item may be titled differently.
    names: list[str] = field(default_factory=list)
    locks: list[str] = field(default_factory=list)
    added: int = 0
    updated: int = 0
    year: int = 0
    date: str = ""
    rating: float = 0.0
    plays: int = 0
    played: int = 0
    skips: int = 0
    tags: dict[str, list[str]] = field(default_factory=dict)
    posters: list[str] = field(default_factory=list)
    poster: str = ""
    # Songs only.
    file: str = ""
    artist: str = ""
    number: int = 0
    changed: int = 0
    filed: list[str] = field(default_factory=list)


@dataclass
class Playlist:
    key: str
    title: str
    smart: bool = False
    entries: list[list[Any]] = field(default_factory=list)  # [entry id, song key]


def fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def read_tags(path: Path) -> dict[str, str]:
    """The tags of one file, whatever its name says it is."""

    from mutagen import File, MutagenError
    from mutagen.id3 import ID3

    try:
        found = File(path, easy=True)
    except (MutagenError, OSError):
        found = None
    if found is None or found.tags is None:
        return {}
    if isinstance(found.tags, ID3):  # a WAV or AIFF file's
        frames = {
            "title": "TIT2",
            "artist": "TPE1",
            "album": "TALB",
            "albumartist": "TPE2",
            "date": "TDRC",
            "tracknumber": "TRCK",
            "genre": "TCON",
        }
        texts = {
            name: str(found.tags[frame]) for name, frame in frames.items() if frame in found.tags
        }
        return {name: text for name, text in texts.items() if text}
    names = ("title", "artist", "album", "albumartist", "date", "tracknumber")
    values: dict[str, str] = {}
    for name in names:
        value = found.tags.get(name)
        if value and str(value[0]).strip():
            values[name] = str(value[0])
    genres = found.tags.get("genre")
    if genres:
        values["genre"] = "\n".join(str(genre) for genre in genres)
    return values


def read_cover(path: Path) -> bytes | None:
    """The picture inside a file."""

    from mutagen import File, MutagenError

    try:
        found = File(path)
    except (MutagenError, OSError):
        return None
    if found is None:
        return None
    pictures = getattr(found, "pictures", None)
    if pictures:
        return bytes(pictures[0].data)
    tags = found.tags
    if tags is None:
        return None
    if hasattr(tags, "getall"):
        frames = tags.getall("APIC")
        return bytes(frames[0].data) if frames else None
    covers = tags.get("covr") if hasattr(tags, "get") else None
    return bytes(covers[0]) if covers else None


class NotThere(Exception):
    """HTTP 404."""


class FakePlex:
    def __init__(self, music: Path, folder: Path, token: str) -> None:
        self.music = music
        self.folder = folder
        self.token = token
        self.items: dict[str, Item] = {}
        self.playlists: dict[str, Playlist] = {}
        self.history: list[dict[str, int | str]] = []
        self.next = 100
        self.scanning_until = 0.0
        self.port = 0
        self._lock = threading.RLock()
        self._server: ThreadingHTTPServer | None = None
        self.load()

    # -- kept between starts --------------------------------------------------------------------

    @property
    def _state(self) -> Path:
        return self.folder / "plex.json"

    def load(self) -> None:
        if not self._state.exists():
            return
        document = json.loads(self._state.read_text(encoding="utf-8"))
        self.items = {row["key"]: Item(**row) for row in document["items"]}
        self.playlists = {row["key"]: Playlist(**row) for row in document["playlists"]}
        self.history = document["history"]
        self.next = document["next"]

    def save(self) -> None:
        with self._lock:
            document = {
                "next": self.next,
                "history": self.history,
                "items": [asdict(item) for item in self.items.values()],
                "playlists": [asdict(playlist) for playlist in self.playlists.values()],
            }
            self.folder.mkdir(parents=True, exist_ok=True)
            new = self._state.with_suffix(".new")
            new.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
            deadline = time.monotonic() + 2
            while True:
                try:
                    new.replace(self._state)
                    break
                except PermissionError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(0.05, remaining))

    # -- the library ----------------------------------------------------------------------------

    def _key(self) -> str:
        self.next += 1
        return str(self.next)

    def of(self, kind: str) -> list[Item]:
        return [item for item in self.items.values() if item.kind == kind]

    def under(self, key: str) -> list[Item]:
        """The songs of an album or an artist."""

        item = self.items[key]
        if item.kind == "track":
            return [item]
        albums = (
            {key} if item.kind == "album" else {a.key for a in self.of("album") if a.parent == key}
        )
        songs = [song for song in self.of("track") if song.parent in albums]
        return sorted(songs, key=lambda song: (int(song.parent), song.number, song.file))

    def local(self, file: str) -> Path:
        return self.music.joinpath(*PurePosixPath(file).relative_to(SERVER_ROOT).parts)

    def by_name(self, name: str) -> Item:
        """The song of the file with this name (for ``set_up`` and the tests)."""

        return next(song for song in self.of("track") if song.file.endswith("/" + name))

    def find(self, kind: str, title: str, parent: str = "") -> Item | None:
        wanted = fold(title)
        for item in self.of(kind):
            if item.parent == parent and wanted in (
                fold(name) for name in (*item.names, item.title)
            ):
                return item
        return None

    def new(self, kind: str, title: str, parent: str = "") -> Item:
        now = int(time.time())
        key = self._key()
        item = Item(
            key, kind, title, parent, f"local://{key}", names=[title], added=now, updated=now
        )
        self.items[key] = item
        return item

    def _place(self, song: Item, artist: str, album: str) -> None:
        holder = self.find("artist", artist) or self.new("artist", artist)
        home = self.find("album", album, holder.key) or self.new("album", album, holder.key)
        song.parent = home.key

    def scan(self, folder: str = SERVER_ROOT) -> None:
        """Read the files below one folder again, as Plex's library scan does."""

        with self._lock:
            self.scanning_until = time.monotonic() + 0.8
            start = self.local(folder) if folder != SERVER_ROOT else self.music
            prefix = folder.rstrip("/") + "/"
            present: dict[str, Path] = {}
            if start.is_dir():
                for path in sorted(start.rglob("*")):
                    if path.suffix.casefold() in SOUNDS and path.is_file():
                        name = path.relative_to(self.music).as_posix()
                        present[f"{SERVER_ROOT}/{name}"] = path
            known = {song.file: song for song in self.of("track") if song.file.startswith(prefix)}
            for file in known.keys() - present.keys():
                self._forget(known[file].key)
            for file, path in present.items():
                changed = path.stat().st_mtime_ns
                song = known.get(file)
                if song is None:
                    song = self.new("track", path.stem)
                    song.file = file
                if song.changed != changed:
                    self._read(song, path)
                    song.changed = changed
            self._tidy()
            self.save()

    def _read(self, song: Item, path: Path) -> None:
        tags = read_tags(path)
        if "title" not in song.locks:
            song.title = tags.get("title") or path.stem
        if "originalTitle" not in song.locks:
            song.artist = tags.get("artist", "")
        if "originallyAvailableAt" not in song.locks:
            self._date(song, tags.get("date", ""))
        if "genre" not in song.locks:
            song.tags["genre"] = [name for name in tags.get("genre", "").split("\n") if name]
        number = tags.get("tracknumber", "0").split("/")[0]
        song.number = int(number) if number.isdigit() else 0
        song.updated = int(time.time())
        filed = [
            tags.get("albumartist") or tags.get("artist") or "[Unknown Artist]",
            tags.get("album") or "[Unknown Album]",
        ]
        if song.filed != filed:
            self._place(song, *filed)
            song.filed = filed
        album = self.items[song.parent]
        if not album.year and song.year:
            album.year, album.date = song.year, song.date
        if not album.posters and (cover := read_cover(path)) is not None:
            self.add_poster(album, cover)

    @staticmethod
    def _date(item: Item, text: str) -> None:
        year = text[:4]
        item.year = int(year) if year.isdigit() else 0
        item.date = text if len(text) == 10 else f"{year}-01-01" if item.year else ""

    def _forget(self, key: str) -> None:
        self.items.pop(key, None)
        for playlist in self.playlists.values():
            playlist.entries = [entry for entry in playlist.entries if entry[1] != key]

    def _tidy(self) -> None:
        """Albums without songs and artists without albums go."""

        used = {song.parent for song in self.of("track")}
        for album in self.of("album"):
            if album.key not in used:
                del self.items[album.key]
        used = {album.parent for album in self.of("album")}
        for artist in self.of("artist"):
            if artist.key not in used:
                del self.items[artist.key]

    # -- pictures ---------------------------------------------------------------------------------

    def add_poster(self, item: Item, data: bytes) -> str:
        name = hashlib.sha1(data, usedforsecurity=False).hexdigest()
        pictures = self.folder / "pictures"
        pictures.mkdir(parents=True, exist_ok=True)
        (pictures / name).write_bytes(data)
        if name not in item.posters:
            item.posters.append(name)
        item.poster = name
        item.updated = max(int(time.time()), item.updated + 1)
        return name

    def picture(self, item: Item) -> bytes:
        if not item.poster:
            raise NotThere
        return (self.folder / "pictures" / item.poster).read_bytes()

    # -- what the answers hold ----------------------------------------------------------------

    def _thumb(self, item: Item) -> str | None:
        return f"/library/metadata/{item.key}/thumb/{item.updated}" if item.poster else None

    def document(self, item: Item) -> dict[str, Any]:
        row: dict[str, Any] = {
            "ratingKey": item.key,
            "key": f"/library/metadata/{item.key}",
            "type": item.kind,
            "guid": item.guid,
            "title": item.title,
            "titleSort": item.sort or None,
            "addedAt": item.added,
            "updatedAt": item.updated,
            "year": item.year or None,
            "originallyAvailableAt": item.date or None,
            "userRating": item.rating or None,
            "viewCount": item.plays or None,
            "lastViewedAt": item.played or None,
            "skipCount": item.skips or None,
            "librarySectionID": int(SECTION),
            "thumb": self._thumb(item),
            "Field": [{"name": name, "locked": True} for name in item.locks] or None,
        }
        for kind, element in TAG_KINDS.items():
            row[element] = [{"tag": tag} for tag in item.tags.get(kind, [])] or None
        if item.guid.startswith("plex://"):
            row["Guid"] = [{"id": f"mbid://{made_up_id(item.kind, item.title)}"}]
        if item.kind == "artist":
            row["childCount"] = sum(album.parent == item.key for album in self.of("album"))
        elif item.kind == "album":
            artist = self.items[item.parent]
            row |= {"parentRatingKey": artist.key, "parentTitle": artist.title}
            row["leafCount"] = len(self.under(item.key))
        else:
            album = self.items[item.parent]
            artist = self.items[album.parent]
            row |= {
                "originalTitle": item.artist or None,
                "index": item.number or None,
                "duration": 8000,
                "parentRatingKey": album.key,
                "parentTitle": album.title,
                "parentThumb": self._thumb(album),
                "thumb": self._thumb(album),
                "grandparentRatingKey": artist.key,
                "grandparentTitle": artist.title,
                "Media": [
                    {"id": int(item.key), "Part": [{"id": int(item.key), "file": item.file}]}
                ],
            }
        return {name: value for name, value in row.items() if value is not None}

    def _playlist(self, playlist: Playlist) -> dict[str, Any]:
        return {
            "ratingKey": playlist.key,
            "key": f"/playlists/{playlist.key}/items",
            "guid": f"com.plexapp.agents.none://playlist-{playlist.key}",
            "type": "playlist",
            "title": playlist.title,
            "playlistType": "audio",
            "smart": playlist.smart,
            "leafCount": len(playlist.entries),
        }

    # -- requests -----------------------------------------------------------------------------

    def answer(
        self,
        method: str,
        path: str,
        query: list[tuple[str, str]],
        page: tuple[int, int],
        body: bytes,
    ) -> dict[str, Any] | bytes:
        """The answer to one request: a container, or the bytes of a picture."""

        values = dict(query)
        parts = [part for part in path.split("/") if part]
        with self._lock:
            match (method, parts):
                case ("GET", []):
                    return {
                        "friendlyName": "Trial Plex (made up)",
                        "machineIdentifier": MACHINE,
                        "version": "1.41.0.0-trial",
                        "myPlex": True,
                        "myPlexSigninState": "ok",
                    }
                case ("GET", ["identity"]):
                    return {"machineIdentifier": MACHINE, "version": "1.41.0.0-trial"}
                case ("GET", ["myplex", "account"]):
                    return {"username": "trial"}
                case ("GET", ["accounts"]):
                    accounts = ({"id": 1, "name": "Trial"}, {"id": 2, "name": "Guest"})
                    return {"Account": list(accounts), "size": 2}
                case ("GET", ["butler"]):
                    return {"ButlerTasks": {"ButlerTask": []}}
                case ("GET", ["diagnostics", "logs"]):
                    return self._logs()
                case ("GET", ["activities"]):
                    return {"Activity": self._activities()}
                case ("GET", ["library", "sections"]):
                    return {"Directory": [self._section()], "size": 1}
                case ("GET", ["library", "sections", _section, "refresh"]):
                    self.scan(unquote(values.get("path", SERVER_ROOT)))
                    return {}
                case ("GET", ["library", "sections", _section, "all"]):
                    return paged(self._listing(values), page)
                case ("PUT", ["library", "sections", _section, "all"]):
                    self._edit(values.get("id", ""), query)
                case (_, ["library", "metadata", keys, *rest]):
                    return self._metadata(method, keys, rest, values, page, body)
                case ("GET", ["status", "sessions", "history", "all"]):
                    after = int(values.get("viewedAt>", 0))
                    rows = [row for row in self.history if int(row["viewedAt"]) > after]
                    rows.sort(key=lambda row: -int(row["viewedAt"]))
                    return paged(rows, page)
                case (_, [":", action]):
                    self._listen(action, values)
                case (_, ["playlists", *rest]):
                    return self._playlists(method, rest, values, page)
                case _:
                    raise NotThere
            self.save()
            return {}

    @staticmethod
    def _logs() -> bytes:
        with io.BytesIO() as stream:
            with zipfile.ZipFile(stream, "w") as archive:
                archive.writestr("Plex Media Server.log", "The made-up Plex keeps no log.\n")
            return stream.getvalue()

    def _section(self) -> dict[str, Any]:
        return {
            "key": SECTION,
            "type": "artist",
            "title": "Trial music",
            "agent": "tv.plex.agents.music",
            "refreshing": time.monotonic() < self.scanning_until,
            "Location": [{"id": 1, "path": SERVER_ROOT}],
        }

    def _activities(self) -> list[dict[str, Any]]:
        if time.monotonic() >= self.scanning_until:
            return []
        return [
            {
                "uuid": "trial-scan",
                "type": "library.update.section",
                "title": "Scanning Trial music",
                "progress": 50,
                "Context": {"librarySectionID": SECTION},
            }
        ]

    def _listing(self, values: dict[str, str]) -> list[dict[str, Any]]:
        kind = next(
            (name for name, number in KINDS.items() if str(number) == values.get("type")), ""
        )
        found = self.of(kind) if kind else []
        if "title" in values:
            found = [item for item in found if fold(values["title"]) in fold(item.title)]
        if "file" in values:
            wanted = values["file"].casefold()
            found = [item for item in found if wanted in item.file.casefold()]
        if "artist.id" in values:
            found = [item for item in found if item.parent == values["artist.id"]]
        if "addedAt>>" in values:
            found = [item for item in found if item.added > int(values["addedAt>>"])]
        found.sort(key=lambda item: int(item.key), reverse=values.get("sort") == "id:desc")
        return [self.document(item) for item in found]

    def _metadata(
        self,
        method: str,
        keys: str,
        rest: list[str],
        values: dict[str, str],
        page: tuple[int, int],
        body: bytes,
    ) -> dict[str, Any] | bytes:
        found = [self.items[key] for key in keys.split(",") if key in self.items]
        if not found:
            raise NotThere
        item = found[0]
        match (method, rest):
            case ("GET", []):
                rows = [self.document(one) for one in found]
                return {"size": len(rows), "librarySectionID": int(SECTION), "Metadata": rows}
            case ("GET", ["allLeaves"]):
                return paged([self.document(song) for song in self.under(item.key)], page)
            case ("GET", ["children"]):
                rows = (
                    self.under(item.key)
                    if item.kind == "album"
                    else [album for album in self.of("album") if album.parent == item.key]
                )
                return paged([self.document(row) for row in rows], page)
            case ("GET", ["thumb", *_version]):
                return self.picture(item)
            case ("GET", ["posters"]):
                return {"Metadata": [self._poster(item, name) for name in item.posters]}
            case ("GET", ["file"]):
                return (self.folder / "pictures" / PurePosixPath(values["url"]).name).read_bytes()
            case ("GET", ["matches"]):
                return {"SearchResult": [self._match(item, values.get("title") or item.title)]}
            case ("POST", ["posters"]) if body:
                self.add_poster(item, body)
            case ("PUT", ["poster"]):
                name = values.get("url", "").rsplit("/", 1)[-1]
                if name not in item.posters:
                    raise NotThere
                item.poster, item.updated = name, item.updated + 1
            case ("PUT", ["refresh"]):
                for song in self.under(item.key):
                    if (path := self.local(song.file)).is_file():
                        self._read(song, path)
            case ("PUT", ["unmatch"]):
                # The title stays, as in the tests' Plex.
                item.guid = f"local://{item.key}"
            case ("PUT", ["match"]):
                item.guid = values["guid"]
                if "title" not in item.locks:
                    item.title = values["name"]
            case ("PUT", ["merge"]):
                self._merge(item, values.get("ids", "").split(","))
            case _:
                raise NotThere
        self._tidy()
        self.save()
        return {}

    def _match(self, item: Item, title: str) -> dict[str, Any]:
        key = hashlib.sha1(fold(title).encode(), usedforsecurity=False).hexdigest()[:24]
        return {"guid": f"plex://{item.kind}/{key}", "name": title, "score": 100, "year": item.year}

    @staticmethod
    def _poster(item: Item, name: str) -> dict[str, Any]:
        reference = f"upload://posters/{name}"
        return {
            "ratingKey": reference,
            "key": f"/library/metadata/{item.key}/file?url={reference}",
            "thumb": f"/library/metadata/{item.key}/file?url={reference}",
            "selected": name == item.poster,
            "provider": "local",
        }

    def _merge(self, primary: Item, others: Iterable[str]) -> None:
        for key in others:
            other = self.items.get(key)
            if other is None or other.kind != primary.kind or other is primary:
                raise NotThere
            for child in list(self.items.values()):
                if child.parent == key:
                    child.parent = primary.key
            primary.names += [name for name in other.names if name not in primary.names]
            primary.posters += [name for name in other.posters if name not in primary.posters]
            primary.poster = primary.poster or other.poster
            primary.plays += other.plays
            del self.items[key]

    def _edit(self, key: str, query: list[tuple[str, str]]) -> None:
        item = self.items.get(key)
        if item is None:
            raise NotThere
        values = dict(query)
        tags: dict[str, list[str]] = {}
        for name, value in query:
            kind, _dot, rest = name.partition("[")
            if kind in TAG_KINDS and rest.endswith("].tag.tag"):
                tags.setdefault(kind, []).append(value)
            elif kind in TAG_KINDS and rest == "].tag.tag-":
                gone = {unquote(part) for part in value.split(",")}
                item.tags[kind] = [tag for tag in item.tags.get(kind, []) if tag not in gone]
            elif name.endswith(".locked"):
                self._lock_field(item, name.removesuffix(".locked"), value == "1")
        item.tags |= tags
        if "title.value" in values:
            item.title = values["title.value"]
        if "titleSort.value" in values:
            item.sort = values["titleSort.value"]
        if "originalTitle.value" in values:
            item.artist = values["originalTitle.value"]
        if "originallyAvailableAt.value" in values:
            self._date(item, values["originallyAvailableAt.value"])
        if item.kind == "track" and "album.title.value" in values:
            artist = self.items[self.items[item.parent].parent].title
            self._place(
                item,
                values.get("artist.title.value") or artist,
                values["album.title.value"] or "[Unknown Album]",
            )
        item.updated = max(int(time.time()), item.updated + 1)
        self._tidy()

    @staticmethod
    def _lock_field(item: Item, name: str, locked: bool) -> None:
        item.locks = [kept for kept in item.locks if kept != name] + ([name] if locked else [])

    def _listen(self, action: str, values: dict[str, str]) -> None:
        item = self.items.get(values.get("key", ""))
        if item is None:
            raise NotThere
        if action == "rate":
            item.rating = max(0.0, float(values["rating"]))
        elif action == "scrobble":
            self.play(item, int(time.time()))
        elif action == "unscrobble":
            item.plays = item.played = 0
        else:
            raise NotThere

    def play(self, item: Item, when: int, account: int = 1) -> None:
        if account == 1:
            item.plays += 1
            item.played = max(item.played, when)
        number = len(self.history) + 1
        self.history.append(
            {
                "historyKey": f"/status/sessions/history/{number}",
                "type": "track",
                "ratingKey": item.key,
                "accountID": account,
                "viewedAt": when,
            }
        )

    # -- playlists ----------------------------------------------------------------------------

    def new_playlist(
        self, title: str, songs: Iterable[Item] = (), *, smart: bool = False
    ) -> Playlist:
        playlist = Playlist(self._key(), title, smart)
        self.playlists[playlist.key] = playlist
        self._append(playlist, [song.key for song in songs])
        return playlist

    def _append(self, playlist: Playlist, keys: Iterable[str]) -> None:
        for key in keys:
            if key not in self.items:
                raise NotThere
            playlist.entries.append([int(self._key()), key])

    def _playlists(
        self, method: str, rest: list[str], values: dict[str, str], page: tuple[int, int]
    ) -> dict[str, Any]:
        if not rest:
            if method == "POST":
                made = self.new_playlist(values["title"])
                self.save()
                return {"size": 1, "Metadata": [self._playlist(made)]}
            rows = [self._playlist(playlist) for playlist in self.playlists.values()]
            return {"size": len(rows), "totalSize": len(rows), "offset": 0, "Metadata": rows}
        playlist = self.playlists.get(rest[0])
        if playlist is None:
            raise NotThere
        match (method, rest[1:]):
            case ("GET", []):
                return {"size": 1, "Metadata": [self._playlist(playlist)]}
            case ("GET", ["items"]):
                rows = [
                    self.document(self.items[key]) | {"playlistItemID": entry}
                    for entry, key in playlist.entries
                ]
                return paged(rows, page)
            case ("DELETE", []):
                del self.playlists[playlist.key]
            case ("PUT", ["items"]) if not playlist.smart:
                self._append(playlist, values["uri"].rsplit("/", 1)[-1].split(","))
            case ("PUT", ["items", entry, "move"]) if not playlist.smart:
                moved = self._entry(playlist, entry)
                playlist.entries.remove(moved)
                after = values.get("after")
                place = (
                    0 if after is None else playlist.entries.index(self._entry(playlist, after)) + 1
                )
                playlist.entries.insert(place, moved)
            case ("DELETE", ["items", entry]) if not playlist.smart:
                playlist.entries.remove(self._entry(playlist, entry))
            case _:
                raise NotThere
        self.save()
        return {}

    @staticmethod
    def _entry(playlist: Playlist, entry: str) -> list[Any]:
        for found in playlist.entries:
            if str(found[0]) == entry:
                return found
        raise NotThere

    # -- the server itself ----------------------------------------------------------------------

    def start(self) -> FakePlex:
        self._server = server = ThreadingHTTPServer(("127.0.0.1", self.port), _handler(self))
        server.daemon_threads = True
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True, name="trial-plex").start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def paged(rows: list[dict[str, Any]], page: tuple[int, int]) -> dict[str, Any]:
    start, size = page
    part = rows[start : start + size]
    return {"size": len(part), "totalSize": len(rows), "offset": start, "Metadata": part}


def _handler(plex: FakePlex) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            """Quiet."""

        def _serve(self) -> None:
            length = min(int(self.headers.get("Content-Length") or 0), _MAX_BODY)
            body = self.rfile.read(length) if length else b""
            address = urlsplit(self.path)
            page = (
                int(self.headers.get("X-Plex-Container-Start") or 0),
                int(self.headers.get("X-Plex-Container-Size") or 1000),
            )
            status, kind, content = 200, "application/json", b""
            if self.headers.get("X-Plex-Token") != plex.token and address.path != "/identity":
                status = 401
            else:
                query = parse_qsl(address.query, keep_blank_values=True)
                try:
                    found = plex.answer(self.command, unquote(address.path), query, page, body)
                except (NotThere, KeyError, FileNotFoundError):
                    status = 404
                except ValueError:
                    status = 400
                else:
                    if isinstance(found, bytes):
                        kind = "image/png" if found.startswith(b"\x89PNG") else "image/jpeg"
                        content = found
                    else:
                        content = json.dumps({"MediaContainer": found}).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_PUT = do_POST = do_DELETE = _serve

    return Handler


# -- what this Plex got wrong ---------------------------------------------------------------------


def _songs(plex: FakePlex, *names: str) -> Iterator[Item]:
    for name in names:
        yield plex.by_name(name)


def set_up(plex: FakePlex, now: int) -> None:
    """Scan the demo library, then leave behind what the Plex tools look for."""

    plex.scan()
    day = 86_400

    # One album in two entries, with the same tags in every file.
    lantern = plex.items[plex.by_name("01 Paper Lanterns.mp3").parent]
    second = plex.new("album", lantern.title, lantern.parent)
    second.year, second.date, second.added = lantern.year, lantern.date, lantern.added + 3 * day
    for song in _songs(plex, "04 Two Umbrellas.mp3", "05 Goodnight, Harbor.mp3"):
        song.parent = second.key
    second.posters, second.poster = list(lantern.posters), lantern.poster

    # The end of an album as an album of its own: these files say another year.
    shore = plex.items[plex.by_name("01 Northern Shore.mp3").parent]
    rest = plex.new("album", shore.title, shore.parent)
    rest.year, rest.date, rest.poster = 2016, "2016-01-01", shore.poster
    rest.posters = list(shore.posters)
    for song in _songs(plex, "03 Tide Table.mp3", "04 Lantern Rock.mp3"):
        song.parent = rest.key

    # One artist listed twice under the same name.
    tides = plex.items[plex.by_name("01 Ember Tides.mp3").parent]
    twin = plex.new("artist", plex.items[tides.parent].title)
    tides.parent = twin.key

    # An artist Plex took for somebody else, and one under a misspelled title.
    choir = plex.items[plex.items[plex.by_name("01 Processional.mp3").parent].parent]
    choir.title, choir.guid = "Salt March Quartet", "plex://artist/5d07bf00a1b2c3d4e5f60001"
    paperclip = plex.items[plex.items[plex.by_name("01 Office Hours.mp3").parent].parent]
    paperclip.title = "Dj Paper Clip"

    # Songs whose tags changed since Plex read them, and an album without its picture.
    fog, keeper, lens = _songs(plex, "02 Fog Signal.flac", "03 Keeper.flac", "04 Lens.flac")
    fog.title = "Fog Signl"
    keeper.artist = "Quiet Light"
    lens.year, lens.date = 2003, "2003-02-02"
    beam = plex.items[fog.parent]
    beam.posters, beam.poster = [], ""

    # A song Plex has not seen yet.
    plex._forget(plex.by_name("04 Thaw.mp3").key)

    # Plays, ratings and what the listener added.
    songs = sorted(plex.of("track"), key=lambda song: song.file)
    for number, song in enumerate(songs):
        for turn in range(number * 7 % 5):
            plex.play(song, now - (number % 40 + turn * 11 + 1) * day - number * 60)
        if number % 4 == 0:
            song.rating = float(4 + number % 7)
        if number % 9 == 0:
            plex.play(song, now - (number % 25 + 2) * day, account=2)
    for name, mood in (
        ("01 Glass Meadow.mp3", "Calm"),
        ("02 Pale Moss.mp3", "Calm"),
        ("01 Undertow.mp3", "Driving"),
        ("01 Steam and Sugar.mp3", "Cheerful"),
    ):
        song = plex.by_name(name)
        song.tags["mood"] = [mood]
        song.locks.append("mood")

    # Playlists: two with repeats, one without, and one Plex fills itself.
    evening = list(
        _songs(
            plex,
            "01 Glass Meadow.mp3",
            "02 Pale Moss.mp3",
            "03 Slow Ferry.mp3",
            "01 Beam.flac",
            "02 Pale Moss.mp3",
            "03 Eleven Swans.mp3",
            "01 Glass Meadow.mp3",
        )
    )
    plex.new_playlist("Evening mix", evening)
    kitchen = list(
        _songs(plex, "02 Kitchen Window.mp3", "02 Tea at Nine.mp3", "04 Copper Shoes.mp3")
    )
    plex.new_playlist("Kitchen songs", [*kitchen, kitchen[0]])
    plex.new_playlist("Ferry crossing", _songs(plex, "01 Night Ferry.mp3", "03 Engine Room.mp3"))
    plex.new_playlist("Most played", songs[:5], smart=True)
    plex.save()

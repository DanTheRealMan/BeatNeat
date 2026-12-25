"""The trial's made-up servers: Plex, Jellyfin, Kodi and JRiver, on 127.0.0.1 only.

They run in a program of their own (``python scripts/trial/servers.py``), started by the trial and
inside the same walls. It says its addresses in one line and ends when the trial ends (its input
closes). What the servers know is kept in ``servers`` of the trial's data folder, and each keeps
its port, because BeatNeat remembers a server's changes under its address.

Kodi and JRiver are the ones the automated tests use (``tests/fake_kodi.py`` and
``tests/fake_mcws.py``), over the demo library's real files.
"""

from __future__ import annotations

import contextlib
import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.trial import demo_keys, isolation
from scripts.trial.fake_plex import SERVER_ROOT, SOUNDS, FakePlex, read_tags, set_up
from tests.fake_kodi import FakeKodi, FakeLibrary, FakeSong, wrap_music
from tests.fake_mcws import FakeEntry, FakeMCWS, FakePlaylist

KODI_ROOT: Final = "smb://trial-box/Music"
JRIVER_ROOT: Final = "M:\\Music"
JELLYFIN_ROOT: Final = "/media/music"
KODI_NAME: Final = "Living room"
KODI_PLAYLISTS: Final = "kodi-playlists"
PORTS: Final = "ports.json"
NAMES: Final = ("plex", "jellyfin", "kodi", "jriver")


def is_free(port: int) -> bool:
    """Whether no program uses the port. Windows lets a second web server share one that is taken,
    so the made-up servers ask first."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if sys.platform == "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def folder_of(data: Path) -> Path:
    """Where the servers keep what they know."""

    return data / "servers"


def songs_below(music: Path) -> Iterator[Path]:
    for path in sorted(music.rglob("*")):
        if path.suffix.casefold() in SOUNDS and path.is_file():
            yield path


class DiskLibrary(FakeLibrary):
    """Kodi's library over the demo library: a scan and a Clean look at the real files."""

    def __init__(self, music: Path) -> None:
        super().__init__()
        self.music = music
        self.sources = [f"{KODI_ROOT}/"]

    def read_disk(self) -> None:
        found: dict[str, dict[str, Any]] = {}
        for path in songs_below(self.music):
            tags = read_tags(path)
            found[f"{KODI_ROOT}/{path.relative_to(self.music).as_posix()}"] = {
                "album": tags.get("album", ""),
                "disc": 1,
                "track": tags.get("tracknumber", "").split("/")[0],
                "title": tags.get("title", ""),
            }
        with self.lock:
            self.disk = found

    def scan_tree(self, directory: str) -> None:
        self.read_disk()
        super().scan_tree(directory)

    def clean(self) -> list[int]:
        self.read_disk()
        return super().clean()

    def document(self) -> dict[str, Any]:
        with self.lock:
            return {
                "next_id": self.next_id,
                "clock": self.clock,
                "last_updated": self.last_updated,
                "last_added": self.last_added,
                "songs": [asdict(song) for song in self.songs.values()],
            }

    def restore(self, document: dict[str, Any]) -> None:
        for row in document.pop("songs"):
            identity = row.pop("identity")
            song = FakeSong(**row, identity=tuple(identity) if identity else None)
            self.songs[song.songid] = song
        for name, value in document.items():
            setattr(self, name, value)


class DiskJRiver(FakeMCWS):
    """JRiver's library over the demo library."""

    KEPT: Final = ("_next_key", "_next_playlist", "changes", "deleted")

    def __init__(self, music: Path) -> None:
        # The version whose library BeatNeat may change.
        super().__init__(version="34.0.71", users={demo_keys.USER: demo_keys.JRIVER_PASSWORD})
        self.music = music
        self.library_path = str(music.parent / "JRiver" / "Library") + "\\"

    def answer(self, *args: Any, **options: Any) -> tuple[int, str, bytes]:
        self.read_disk()
        return super().answer(*args, **options)

    def read_disk(self) -> None:
        found = {self.named(path) for path in songs_below(self.music)}
        with self._lock:
            self.disk = found

    def named(self, path: Path) -> str:
        return "\\".join((JRIVER_ROOT, *path.relative_to(self.music).parts))

    def document(self) -> dict[str, Any]:
        with self._lock:
            return {
                "entries": [asdict(entry) for entry in self.entries.values()],
                "removed": [asdict(entry) for entry in self.removed_entries.values()],
                "playlists": [asdict(playlist) for playlist in self.playlists.values()],
                "kept": {name: getattr(self, name) for name in self.KEPT},
            }

    def restore(self, document: dict[str, Any]) -> None:
        self.entries = {row["key"]: FakeEntry(**row) for row in document["entries"]}
        self.removed_entries = {row["key"]: FakeEntry(**row) for row in document["removed"]}
        self.playlists = {row["playlist_id"]: FakePlaylist(**row) for row in document["playlists"]}
        for name, value in document["kept"].items():
            setattr(self, name, value)


class FakeJellyfin:
    """Takes BeatNeat's "these files changed" and says who it is."""

    def __init__(self, folder: Path) -> None:
        self.told = folder / "jellyfin-told.txt"
        self.port = 0
        self._server: ThreadingHTTPServer | None = None

    def start(self) -> FakeJellyfin:
        told = self.told

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                """Quiet."""

            def _serve(self) -> None:
                length = min(int(self.headers.get("Content-Length") or 0), 4_000_000)
                body = self.rfile.read(length)
                content = b""
                if demo_keys.JELLYFIN_KEY not in str(self.headers.get("Authorization")):
                    status = 401
                elif self.command == "GET" and self.path.startswith("/System/Info"):
                    status = 200
                    content = b'{"ServerName": "Trial Jellyfin (made up)", "Version": "10.10.0"}'
                elif self.command == "POST" and self.path == "/Library/Media/Updated":
                    status = 204
                    with told.open("a", encoding="utf-8") as stream:
                        for update in json.loads(body)["Updates"]:
                            stream.write(f"{update['UpdateType']}: {update['Path']}\n")
                else:
                    status = 404
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = _serve

        self._server = server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        server.daemon_threads = True
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True, name="trial-jellyfin").start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


class Servers:
    """All four, over one demo library."""

    def __init__(self, music: Path, folder: Path) -> None:
        self.folder = folder
        self.plex = FakePlex(music, folder, demo_keys.PLEX_TOKEN)
        self.jellyfin = FakeJellyfin(folder)
        self.kodi_library = DiskLibrary(music)
        self.kodi = FakeKodi(
            library=self.kodi_library, users={demo_keys.USER: demo_keys.KODI_PASSWORD}
        )
        self.jriver = DiskJRiver(music)
        self.music = music
        self._kept: dict[str, str] = {}
        if (state := self._read("kodi.json")) is not None:
            self.kodi.textures = {
                int(key): tuple(row) for key, row in state.pop("textures").items()
            }
            self.kodi._next_texture = max(self.kodi.textures, default=0) + 1
            self.kodi_library.restore(state)
        if (state := self._read("jriver.json")) is not None:
            self.jriver.restore(state)
        self.kodi_library.read_disk()

    def _read(self, name: str) -> dict[str, Any] | None:
        path = self.folder / name
        if not path.is_file():
            return None
        document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return document

    def _write(self, name: str, document: object) -> None:
        text = json.dumps(document, ensure_ascii=False)
        if self._kept.get(name) == text:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        new = self.folder / f"{name}.new"
        new.write_text(text, encoding="utf-8")
        new.replace(self.folder / name)
        self._kept[name] = text

    def save(self) -> None:
        textures = {str(key): list(row) for key, row in self.kodi.textures.items()}
        self._write("kodi.json", self.kodi_library.document() | {"textures": textures})
        self._write("jriver.json", self.jriver.document())
        self.plex.save()

    # -- running --------------------------------------------------------------------------------

    def start(self) -> dict[str, int]:
        """Start all four, each on the port it had before where that is still free."""

        kept = self._read(PORTS) or {}
        for name in NAMES:
            server = getattr(self, name)
            for port in (int(kept.get(name, 0)), 0):
                if port == isolation.REAL_SERVER_PORT or not is_free(port):
                    continue
                server.port = port
                try:
                    server.start()
                except OSError:
                    continue
                break
            if server.port in (0, isolation.REAL_SERVER_PORT):
                raise RuntimeError(f"The made-up {name} server found no free port.")
        ports = {name: int(getattr(self, name).port) for name in NAMES}
        self._write(PORTS, ports)
        return ports

    def close(self) -> None:
        for name in NAMES:
            with contextlib.suppress(OSError):
                getattr(self, name).close()

    # -- the first time ---------------------------------------------------------------------------

    def set_up(self, former: dict[str, str]) -> None:
        """Fill the servers from the demo library. ``former`` names the files BeatNeat already
        renamed or removed, by where they are now ("" for a removed one): Kodi and JRiver still
        have the old names."""

        now = int(time.time())
        set_up(self.plex, now)
        names = [path.relative_to(self.music).as_posix() for path in songs_below(self.music)]
        old = {now_at: before for before, now_at in former.items() if now_at}
        listed = [old.get(name, name) for name in names]
        listed += [before for before, now_at in former.items() if not now_at]
        day = 86_400
        keys: dict[str, int] = {}
        self.kodi_library.read_disk()
        for number, name in enumerate(listed):
            plays, stars = number * 5 % 7, number % 6
            played = now - (number % 50 + 1) * day if plays else 0
            # Two songs neither program has heard of yet.
            if name.endswith(("04 Reply All.mp3", "03 Lunch Break.mp3")):
                continue
            keys[name] = self.jriver.add(
                "\\".join((JRIVER_ROOT, *name.split("/"))),
                rating=stars,
                plays=plays,
                last_played=played,
            )
            file = f"{KODI_ROOT}/{name}"
            self.kodi_library.add(
                file,
                userrating=stars * 2,
                playcount=plays,
                lastplayed=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(played))
                if played
                else "",
            )
            self.kodi.cache(wrap_music(file))
        gone = [name for name in former if name in keys]
        some = [name for name in names if name in keys]
        self.jriver.add_playlist(
            "Sunday slow", [keys[name] for name in (*some[:3], *gone[:2], *some[10:12])]
        )
        self.jriver.add_playlist("Garage", [keys[name] for name in (*some[20:24], *gone[2:4])])
        self.jriver.add_playlist(
            "Recently played", [keys[name] for name in some[:6]], kind="Smartlist"
        )
        self._kodi_playlists(some, gone)
        self.kodi_library.read_disk()
        self.save()

    def _kodi_playlists(self, some: list[str], gone: list[str]) -> None:
        folder = self.folder / KODI_PLAYLISTS
        folder.mkdir(parents=True, exist_ok=True)
        for title, names in (
            ("Slow evening", (*some[:3], *gone[:3], *some[6:8])),
            ("Road trip", tuple(some[30:36])),
        ):
            lines = ["#EXTM3U"]
            for name in names:
                lines += [f"#EXTINF:8,{name.rsplit('/', 1)[-1]}", f"{KODI_ROOT}/{name}"]
            text = "\n".join(lines) + "\n"
            (folder / f"{title}.m3u").write_text(text, encoding="utf-8", newline="\n")


def settings(data: Path, ports: dict[str, int]) -> dict[str, Any]:
    """What the trial's settings say about these servers, at their ports of this start."""

    music = str(data / "home" / "Music")
    address = {name: f"http://127.0.0.1:{port}" for name, port in ports.items()}
    return {
        "plex_enabled": True,
        "plex_server_url": address["plex"],
        "plex_credential_ref": demo_keys.reference(demo_keys.PLEX),
        "plex_library_key": "1",
        "plex_windows_root": music,
        "plex_server_root": SERVER_ROOT,
        # Off at first in BeatNeat, on here: both tools are there to be tried.
        "plex_playlist_repeat_write_enabled": True,
        "plex_music_nfo_enabled": True,
        "media_server_jellyfin": {
            "enabled": True,
            "url": address["jellyfin"],
            "mappings": [{"local_root": music, "server_root": JELLYFIN_ROOT}],
        },
        "media_server_jriver": {
            "enabled": True,
            "url": address["jriver"],
            "mappings": [{"local_root": music, "server_root": JRIVER_ROOT}],
        },
        "media_server_kodi": [
            {
                "enabled": True,
                "name": KODI_NAME,
                "url": address["kodi"],
                "username": demo_keys.USER,
                "mappings": [{"local_root": music, "server_root": KODI_ROOT}],
                "playlist_folder": str(folder_of(data) / KODI_PLAYLISTS),
            }
        ],
    }


def main() -> int:
    walls = isolation.active()
    servers = Servers(walls.data / "home" / "Music", folder_of(walls.data))
    print(json.dumps(servers.start()), flush=True)
    ended = threading.Event()

    def watch() -> None:
        with contextlib.suppress(OSError, ValueError):
            sys.stdin.read()
        ended.set()

    threading.Thread(target=watch, daemon=True).start()
    while not ended.wait(1.0):
        servers.save()
    servers.save()
    servers.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

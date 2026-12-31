"""A simulated Plex Media Server on a virtual clock, for the 0.7.96 part C Plex tail measurements.

``SimulatedPlex`` answers the ``PlexClient`` calls a Full Auto batch's Plex tail makes (path
lookups, rating-key reads, edits, poster uploads and reads, folder scans, the scanning flag, the
activity list, refreshes) from an in-memory library, with Plex's timing on ``VirtualClock``:

- a folder scan indexes its folder's files ``scan_seconds`` after it starts; Plex runs scans one
  after another and lists them as activities until they finish, and keeps its library-wide
  refreshing flag set for ``flag_tail_seconds`` after the last one (busy libraries
  keep the flag for minutes);
- an Artist refresh sets the flag for ``artist_refresh_seconds``;
- every request costs ``latency_seconds``;
- an album artist named in ``agent_artists`` is kept by Plex's agent whatever an edit sends
  (for example, the files bill "Nilsson" and Plex's agent names the artist "Harry
  Nilsson").

Nothing touches a network; the files are real synthetic MP3s read with Mutagen. ``VirtualClock``
replaces the service module's ``time`` so waits cost no real time; the timing receipts the
service computes from it are simulated seconds.
"""

from __future__ import annotations

import hashlib
import threading
import time as real_time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from beatneat.application.plex_integration import PlexClient, PlexTrack, _resolve_track_matches
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover


class VirtualClock:
    """A monotonic clock only ``sleep`` and request latencies advance (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.now = 1_000.0

    def monotonic(self) -> float:
        with self._lock:
            return self.now

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.now += max(0.0, float(seconds))

    def advance(self, seconds: float) -> None:
        self.sleep(seconds)

    @staticmethod
    def time() -> float:
        return real_time.time()

    @staticmethod
    def perf_counter() -> float:
        return real_time.perf_counter()


@dataclass(slots=True)
class _Item:
    rating_key: str
    plex_path: str
    title: str | None
    artist: str | None
    album_artist: str | None
    album: str | None
    date: str | None


class SimulatedPlex:
    compare = PlexClient.compare
    server_url = "http://plex.invalid:32400"

    def __init__(
        self,
        clock: VirtualClock,
        *,
        windows_root: Path,
        plex_root: str = "/music",
        scan_seconds: float = 4.0,
        flag_tail_seconds: float = 20.0,
        artist_refresh_seconds: float = 20.0,
        latency_seconds: float = 0.05,
        agent_artists: dict[str, str] | None = None,
    ) -> None:
        self.clock = clock
        self.windows_root = windows_root
        self.plex_root = plex_root
        self.scan_seconds = scan_seconds
        self.flag_tail_seconds = flag_tail_seconds
        self.artist_refresh_seconds = artist_refresh_seconds
        self.latency_seconds = latency_seconds
        self.agent_artists = dict(agent_artists or {})
        self._lock = threading.RLock()
        self.items: dict[str, _Item] = {}
        self.indexed: dict[str, str] = {}  # case-folded Plex path -> rating key
        self.posters: dict[str, bytes] = {}  # album rating key -> poster bytes
        self._ids: dict[str, str] = {}
        self._next = 100
        self._scans: list[tuple[float, str]] = []  # (indexed at, Plex directory)
        self._scan_free_at = 0.0
        self.flag_until = 0.0
        self.requests: Counter[str] = Counter()
        self.uploads: list[str] = []

    # -- building the library ------------------------------------------------------------------

    def to_plex(self, path: Path) -> str:
        relative = path.relative_to(self.windows_root)
        return str(PurePosixPath(self.plex_root).joinpath(*relative.parts))

    def to_windows(self, plex_path: str) -> Path:
        relative = PurePosixPath(plex_path).relative_to(self.plex_root)
        return self.windows_root.joinpath(*relative.parts)

    def _id(self, kind: str, name: str) -> str:
        key = f"{kind}:{name.casefold()}"
        if key not in self._ids:
            self._next += 1
            self._ids[key] = str(self._next)
        return self._ids[key]

    def add(self, path: Path, *, values: dict[str, str | None], poster: bytes | None) -> str:
        """An item Plex already lists (before the batch wrote the file)."""

        with self._lock:
            self._next += 1
            key = str(self._next)
            plex_path = self.to_plex(path)
            self.items[key] = _Item(key, plex_path, **values)  # type: ignore[arg-type]
            self.indexed[plex_path.casefold()] = key
            if poster is not None:
                self.posters.setdefault(self._album_key(self.items[key]), poster)
            return key

    def _album_key(self, item: _Item) -> str:
        return self._id("album", f"{item.album_artist}|{item.album}")

    def _index(self, plex_path: str) -> None:
        source = self.to_windows(plex_path)
        record = inspect_media(source).to_record()
        album_artist = record.get("album_artist") or record.get("artist")
        album_artist = self.agent_artists.get(str(album_artist), album_artist)
        self._next += 1
        key = str(self._next)
        item = _Item(
            key,
            plex_path,
            record.get("title"),
            record.get("artist"),
            album_artist,
            record.get("album"),
            record.get("date"),
        )
        self.items[key] = item
        self.indexed[plex_path.casefold()] = key
        cover = read_media_embedded_front_cover(source)
        if cover is not None:
            self.posters.setdefault(self._album_key(item), cover.data)

    # -- time ----------------------------------------------------------------------------------

    def _request(self, name: str) -> None:
        self.requests[name] += 1
        self.clock.advance(self.latency_seconds)
        self._advance()

    def _advance(self) -> None:
        with self._lock:
            now = self.clock.monotonic()
            due = [scan for scan in self._scans if scan[0] <= now]
            self._scans = [scan for scan in self._scans if scan[0] > now]
            for _at, directory in due:
                folder = self.to_windows(directory)
                for file in sorted(folder.rglob("*.mp3")):
                    plex_path = self.to_plex(file)
                    if plex_path.casefold() not in self.indexed:
                        self._index(plex_path)

    # -- the PlexClient surface ----------------------------------------------------------------

    def status(self) -> dict[str, str]:
        self._request("status")
        return {"status": "ready"}

    def with_read_retry(self) -> Any:
        return self

    def latest_track_rating_key(self, _library_key: str, **_kwargs: object) -> str:
        self._request("latest_track_rating_key")
        with self._lock:
            return max(self.items, key=int)

    def scan_directory(self, _library_key: str, directory: str) -> None:
        self._request("scan_directory")
        with self._lock:
            start = max(self.clock.monotonic(), self._scan_free_at)
            done = start + self.scan_seconds
            self._scan_free_at = done
            self._scans.append((done, directory))
            self.flag_until = max(self.flag_until, done + self.flag_tail_seconds)

    def scan_library(self, library_key: str) -> None:
        self.scan_directory(library_key, self.plex_root)

    def library_is_scanning(self, _library_key: str) -> bool:
        self._request("library_is_scanning")
        return self.clock.monotonic() < self.flag_until

    def library_scan_activities(self, _library_key: str) -> list[dict[str, str]]:
        self._request("library_scan_activities")
        with self._lock:
            return [{"type": "library.update.section"} for _scan in self._scans]

    def _track(self, item: _Item) -> PlexTrack:
        album = self._album_key(item)
        return PlexTrack(
            rating_key=item.rating_key,
            file_path=item.plex_path,
            title=item.title,
            artist=item.artist,
            album=item.album,
            date=item.date,
            has_artwork=album in self.posters,
            artwork_path=f"/library/metadata/{album}/thumb/1",
            parent_rating_key=album,
            album_artist=item.album_artist,
            artist_rating_key=self._id("artist", str(item.album_artist)),
        )

    def list_tracks_for_paths(
        self, _library_key: str, *, path_titles: dict[str, str | None], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        self._request("list_tracks_for_paths")
        with self._lock:
            candidates = [
                self._track(self.items[key])
                for path in path_titles
                if (key := self.indexed.get(path.casefold())) is not None
            ]
        return tuple(_resolve_track_matches(tuple(path_titles), candidates).values())

    def list_tracks(self, _library_key: str, **_kwargs: object) -> tuple[PlexTrack, ...]:
        self._request("list_tracks")
        with self._lock:
            return tuple(self._track(self.items[key]) for key in self.indexed.values())

    def list_tracks_by_rating_keys(
        self, rating_keys: list[str], **_kwargs: object
    ) -> tuple[PlexTrack, ...]:
        self._request("list_tracks_by_rating_keys")
        with self._lock:
            return tuple(
                self._track(self.items[key])
                for key in rating_keys
                if key in self.items and self.items[key].plex_path.casefold() in self.indexed
            )

    def list_album_tracks(self, rating_key: str) -> tuple[PlexTrack, ...]:
        self._request("list_album_tracks")
        with self._lock:
            return tuple(
                self._track(item)
                for item in self.items.values()
                if self._album_key(item) == rating_key
            )

    def list_artist_tracks(self, rating_key: str) -> tuple[PlexTrack, ...]:
        self._request("list_artist_tracks")
        with self._lock:
            songs = (self._track(item) for item in self.items.values())
            return tuple(song for song in songs if song.artist_rating_key == rating_key)

    def update_track_metadata(
        self, _library_key: str, rating_key: str, *, values: dict[str, str]
    ) -> None:
        self._request("update_track_metadata")
        with self._lock:
            item = self.items[rating_key]
            for field, value in values.items():
                if field == "album_artist" and value in self.agent_artists:
                    value = self.agent_artists[value]  # Plex's agent keeps its own name
                setattr(item, field, value)

    def clear_track_metadata(self, _library_key: str, _rating_key: str, **_kwargs: object) -> None:
        self._request("clear_track_metadata")

    def refresh_item(self, _rating_key: str) -> None:
        self._request("refresh_item")
        with self._lock:
            self.flag_until = max(
                self.flag_until, self.clock.monotonic() + self.artist_refresh_seconds
            )

    def set_item_artwork(self, rating_key: str, data: bytes, _mime_type: str) -> None:
        self._request("set_item_artwork")
        with self._lock:
            self.uploads.append(rating_key)
            self.posters[rating_key] = data

    def artwork_bytes(self, artwork_path: str, *, maximum_bytes: int) -> bytes:
        self._request("artwork_bytes")
        album = artwork_path.split("/")[3]
        with self._lock:
            return self.posters.get(album, b"")[:maximum_bytes]


def poster_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

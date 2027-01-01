r"""Model the Plex work of one artist-name unification batch, 0.7.58 against 0.7.59.

A production library (read-only: the journal and the batch receipts) measured 627-877 s per
94-184-file ``library.artist_names.unify.execute`` batch, about 85 % of it after the write: the
sync's preview looked up every renamed file before Plex had scanned it (one ``file=`` query each, a
pass over Plex's roughly 190,000 media parts, about 0.6 s per file), the wait for the targeted scans
probed 64 files at a time the same way (33-37 s per probe) until its five-minute bound, the
exact-credit check looked every file up again, and the batch driver ran a second full ``plex.sync``
per batch for the dates and covers Plex dropped. This benchmark runs the real service code (the
unification's ``_synchronize_plex`` and ``_exact_plex_credits``, ``preview_plex_sync``,
``execute_plex_sync``, the real ``PlexClient``) against an in-process Plex that indexes a renamed
file as a new item only when a targeted scan of its folder has run (serially, ``--scan-request``
seconds per scan plus ``--scan-file`` per file), drops the album date of a re-added file, and
answers every request after a modeled cost (``COSTS``, production-calibrated) on a fake clock. It
reports, per phase, the requests by kind, the scan waits and the modeled seconds, and checks that
both runs leave every file's Plex item in the same state.

    uv run python scripts/benchmark_unify_plex_sync.py
    uv run python scripts/benchmark_unify_plex_sync.py --contention 0.5 --output result.json

``--contention`` adds that many seconds to Plex's running scans for every ``file=`` query it
answers while scanning (the queries and the scanner share Plex's database; 0 assumes they do not
slow each other). Synthetic paths only: no media file is written and no network is used.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
import threading
import time as real_time
from collections import Counter, deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

# Modeled wall-clock seconds per request at the client's parallelism (8 path queries, 8 edits),
# calibrated on a production library (read-only): a 64-path convergence probe took 33-37 s
# while Plex scanned (0.55 s per file= query); the pre-scan lookups of 184 renamed files took
# 113 s; 183 track edits took 5.3 s; 54 scan requests 1.6 s; a sync's comparison of 184 cached
# identities about 3 s. A new-item page (sort=id:desc, the production server's album sort since
# 0.7.49) is one indexed listing; its cost could not be measured without querying Plex.
COSTS: dict[str, float] = {
    "file_query": 0.55,
    "title_query": 0.55,
    # A whole-catalog pass (``list_tracks`` without a filter, the lookup chain's last fallback
    # for a path no query found): about 190,000 tracks in 94 pages. Measured: 95 s (a 21-file
    # sync's resolution) to 543 s (a 2,700-track run); charged for the first page.
    "catalog_pass": 95.0,
    "new_item_page": 0.5,
    "metadata_read": 0.25,
    "edit": 0.03,
    "scan_request": 0.03,
    "scan_flag": 0.03,
    "activities": 0.03,
    "status": 0.02,
    "other": 0.05,
}
# Plex's own serial processing of one targeted folder scan (seconds per request, per file).
# Fitted to the production batches' sync times against their scan counts (2.5-6.5 s per scan).
SCAN_REQUEST_SECONDS = 3.0
SCAN_FILE_SECONDS = 0.3
# The folders of one 256-file batch, shaped like a measured batch (184 files in 91 folders:
# 71 single-file folders, 12 of two, a few whole albums).
DEFAULT_FOLDERS: tuple[int, ...] = (
    (1,) * 99 + (2,) * 17 + (3,) + (8, 10, 11, 11, 12, 14, 20, 14, 20)
)
SIBLINGS_PER_FOLDER = 6
ARTIST_FIELDS = {"artist", "album_artist", "album"}


class FakeClock:
    """A monotonic clock that only requests and sleeps advance (thread-safe)."""

    def __init__(self) -> None:
        self.now = 10_000.0
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self.now

    def perf_counter(self) -> float:
        return self.monotonic()

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += max(0.0, seconds)

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def __getattr__(self, name: str) -> Any:
        return getattr(real_time, name)


@dataclass
class FileTags:
    title: str
    artist: str
    album_artist: str
    album: str
    date: str


@dataclass
class BusyPlex:
    """An in-process Plex music library (section 1) that indexes files only when scanned."""

    clock: FakeClock
    disk: dict[str, FileTags]
    scan_request_seconds: float = SCAN_REQUEST_SECONDS
    scan_file_seconds: float = SCAN_FILE_SECONDS
    contention_seconds: float = 0.0
    # 0.7.69: how long the library's refreshing flag stays set after its last scan finished (a
    # busy production library keeps it set for minutes); /activities lists a scan only while one
    # runs.
    refreshing_tail_seconds: float = 0.0
    tracks: dict[str, dict[str, Any]] = field(default_factory=dict)
    albums: dict[str, dict[str, Any]] = field(default_factory=dict)
    artists: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: Counter[str] = field(default_factory=Counter)
    next_key: int = 200_000
    _queue: deque[list[Any]] = field(default_factory=deque)
    _last_finish: float = 0.0
    _lock: threading.RLock = field(default_factory=threading.RLock)

    # -- library state ------------------------------------------------------------------------
    def _key(self) -> str:
        self.next_key += 1
        return str(self.next_key)

    def _artist(self, title: str) -> str:
        for key, artist in self.artists.items():
            if artist["title"] == title:
                return key
        key = self._key()
        self.artists[key] = {"title": title}
        return key

    def _album(self, artist_title: str, title: str, year: str | None) -> str:
        artist = self._artist(artist_title)
        for key, album in self.albums.items():
            if album["artist"] == artist and album["title"] == title:
                return key
        key = self._key()
        self.albums[key] = {"artist": artist, "title": title, "year": year}
        return key

    def index(self, path: str, tags: FileTags, *, keep_date: bool) -> str:
        """Add one file as a new item (a re-added file loses its album date)."""

        key = self._key()
        self.tracks[key] = {
            "file": path,
            "title": tags.title,
            "artist": tags.artist,
            "album": self._album(tags.album_artist, tags.album, tags.date if keep_date else None),
            "date": tags.date if keep_date else None,
            "locks": {},
        }
        return key

    def _settle(self) -> None:
        now = self.clock.monotonic()
        while self._queue and self._queue[0][0] <= now:
            _finish, directory = self._queue.popleft()
            prefix = directory.rstrip("/") + "/"
            for key in [k for k, t in self.tracks.items() if t["file"].startswith(prefix)]:
                if self.tracks[key]["file"] not in self.disk:
                    del self.tracks[key]  # Plex's scan removes an item whose file is gone
            indexed = {track["file"] for track in self.tracks.values()}
            for path in sorted(self.disk):
                if path.startswith(prefix) and path not in indexed:
                    self.index(path, self.disk[path], keep_date=False)

    def _scan(self, directory: str) -> None:
        now = self.clock.monotonic()
        prefix = directory.rstrip("/") + "/"
        indexed = {track["file"] for track in self.tracks.values()}
        new_files = sum(1 for path in self.disk if path.startswith(prefix) and path not in indexed)
        start = max(now, self._last_finish)
        finish = start + self.scan_request_seconds + self.scan_file_seconds * new_files
        self._last_finish = finish
        self._queue.append([finish, directory])

    @property
    def scanning(self) -> bool:
        """The library's refreshing flag (set while a scan runs, and its tail after it)."""

        return bool(self._queue) or (
            self._last_finish > 0
            and self.clock.monotonic() < self._last_finish + self.refreshing_tail_seconds
        )

    @property
    def scan_running(self) -> bool:
        return bool(self._queue)

    # -- responses ----------------------------------------------------------------------------
    def _track_item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        album = self.albums[track["album"]]
        item: dict[str, Any] = {
            "ratingKey": key,
            "type": "track",
            "librarySectionID": "1",
            "Field": [{"name": name, "locked": locked} for name, locked in track["locks"].items()],
            "parentRatingKey": track["album"],
            "grandparentRatingKey": album["artist"],
            "title": track["title"],
            "parentTitle": album["title"],
            "grandparentTitle": self.artists[album["artist"]]["title"],
            "originalTitle": track["artist"],
            "Media": [{"Part": [{"file": track["file"]}]}],
        }
        if track["date"]:
            item["originallyAvailableAt"] = f"{track['date']}-01-01"
        return item

    @staticmethod
    def _container(items: list[dict[str, Any]], **extra: Any) -> bytes:
        return json.dumps({"MediaContainer": {"Metadata": items, **extra}}).encode()

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _timeout: float, _maximum: int
    ) -> bytes:
        with self._lock:
            parsed = urlparse(url)
            query = parse_qs(parsed.query)
            kind = self._kind(method, parsed.path, query, headers)
            self.requests[kind] += 1
            self.clock.advance(COSTS.get(kind, COSTS["other"]))
            if kind == "file_query" and self.scanning and self.contention_seconds:
                for entry in self._queue:
                    entry[0] += self.contention_seconds
                self._last_finish += self.contention_seconds
            self._settle()
            return self._respond(method, parsed.path, query, headers)

    @staticmethod
    def _kind(
        method: str, path: str, query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> str:
        if path == "/":
            return "status"
        if path == "/library/sections":
            return "scan_flag"
        if path == "/activities":
            return "activities"
        if path.endswith("/refresh") and path.startswith("/library/sections/"):
            return "scan_request"
        if method != "GET":
            return "edit"
        if path == "/library/sections/1/all" and "file" in query:
            return "file_query"
        if path == "/library/sections/1/all" and "title" in query:
            return "title_query"
        if path == "/library/sections/1/all" and query.get("type") == ["10"]:
            if query.get("sort") == ["id:desc"]:
                return "new_item_page"
            first = headers.get("X-Plex-Container-Start", "0") == "0"
            return "catalog_pass" if first else "catalog_page"
        if path.startswith("/library/metadata/"):
            return "metadata_read"
        return "other"

    def _respond(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Mapping[str, str],
    ) -> bytes:
        parts = path.split("/")
        if path == "/":
            return json.dumps(
                {"MediaContainer": {"machineIdentifier": "benchmark", "version": "1"}}
            ).encode()
        if path == "/library/sections":
            directory = {"key": "1", "type": "artist", "title": "Music", "Location": []}
            directory["refreshing"] = self.scanning
            return json.dumps({"MediaContainer": {"Directory": [directory]}}).encode()
        if path == "/library/sections/1/refresh":
            self._scan(query.get("path", ["/music"])[0])
            return b""
        if path == "/activities":
            running = [
                {
                    "uuid": "scan-1",
                    "type": "library.update.section",
                    "title": "Scanning Music",
                    "progress": 50,
                    "Context": {"librarySectionID": "1"},
                }
            ]
            activities = running if self.scan_running else []
            return json.dumps(
                {"MediaContainer": {"size": len(activities), "Activity": activities}}
            ).encode()
        if method == "PUT" and path == "/library/sections/1/all":
            self._edit(query)
            return b""
        if method == "PUT":
            return b""  # an Artist refresh, a merge: no effect on these tracks
        start = int(headers.get("X-Plex-Container-Start", "0"))
        size = int(headers.get("X-Plex-Container-Size", "2000"))
        if path == "/library/sections/1/all" and query.get("type") == ["10"]:
            if "file" in query:
                wanted = query["file"][0].casefold()
                keys = [k for k, t in self.tracks.items() if wanted in t["file"].casefold()]
            elif "title" in query:
                wanted = query["title"][0].casefold()
                keys = [k for k, t in self.tracks.items() if wanted in t["title"].casefold()]
            elif query.get("sort") == ["id:desc"]:
                keys = sorted(self.tracks, key=int, reverse=True)
            else:
                keys = sorted(self.tracks, key=int)
            page = keys[start : start + size]
            return self._container(
                [self._track_item(key) for key in page],
                offset=start,
                size=len(page),
                totalSize=len(keys),
            )
        if path == "/library/sections/1/all" and query.get("type") == ["9"]:
            keys = sorted(self.albums, key=int, reverse=True)[:1]
            return self._container([{"ratingKey": key, "type": "album"} for key in keys])
        if path == "/library/sections/1/all" and query.get("type") == ["8"]:
            keys = sorted(self.artists, key=int)[start : start + size]
            return self._container(
                [
                    {"ratingKey": k, "title": self.artists[k]["title"], "type": "artist"}
                    for k in keys
                ]
            )
        if path.startswith("/library/metadata/") and len(parts) == 4:
            items: list[dict[str, Any]] = []
            for key in parts[3].split(","):
                if key in self.tracks:
                    items.append(self._track_item(key))
                elif key in self.albums:
                    album = self.albums[key]
                    items.append(
                        {
                            "ratingKey": key,
                            "type": "album",
                            "title": album["title"],
                            "parentRatingKey": album["artist"],
                            "parentTitle": self.artists[album["artist"]]["title"],
                        }
                    )
                elif key in self.artists:
                    items.append(
                        {"ratingKey": key, "type": "artist", "title": self.artists[key]["title"]}
                    )
            return self._container(items)
        if path.startswith("/library/metadata/") and parts[-1] in {"children", "allLeaves"}:
            owner = parts[3]
            if owner in self.albums:
                keys = [k for k, t in self.tracks.items() if t["album"] == owner]
                return self._container([self._track_item(key) for key in keys])
            if parts[-1] == "allLeaves":
                keys = [
                    k for k, t in self.tracks.items() if self.albums[t["album"]]["artist"] == owner
                ]
                return self._container([self._track_item(key) for key in keys])
            albums = [
                {"ratingKey": k, "type": "album", "title": a["title"], "parentRatingKey": owner}
                for k, a in self.albums.items()
                if a["artist"] == owner
            ]
            return self._container(albums)
        if path.startswith("/playlists"):
            return self._container([])
        raise AssertionError(f"unmodeled Plex request {method} {path}")

    def _edit(self, query: dict[str, list[str]]) -> None:
        track = self.tracks[query["id"][0]]
        for key, values in query.items():
            if key.endswith(".locked"):
                track["locks"][key.removesuffix(".locked")] = int(values[0])
        if "title.value" in query:
            track["title"] = query["title.value"][0]
        if "originalTitle.value" in query:
            track["artist"] = query["originalTitle.value"][0]
        if "artist.title.value" in query and "album.title.value" in query:
            track["album"] = self._album(
                query["artist.title.value"][0], query["album.title.value"][0], None
            )
        if "originallyAvailableAt.value" in query:
            value = query["originallyAvailableAt.value"][0]
            track["date"] = value[:4] if value else None


@dataclass(frozen=True)
class Scenario:
    library: Path
    targets: tuple[Path, ...]
    records: dict[str, SimpleNamespace]
    disk: dict[str, FileTags]
    indexed_before: dict[str, FileTags]
    files: tuple[dict[str, Any], ...]


def build_scenario(root: Path, folders: Sequence[int]) -> Scenario:
    """A renamed batch: Plex knows the old names, the disk holds the new ones."""

    library = root / "Music"
    targets: list[Path] = []
    records: dict[str, SimpleNamespace] = {}
    disk: dict[str, FileTags] = {}
    indexed_before: dict[str, FileTags] = {}
    files: list[dict[str, Any]] = []
    number = 0
    for folder_index, size in enumerate(folders):
        artist = f"Artist {folder_index:03d}"
        album = f"Album {folder_index:03d}"
        folder = library / f"Artist {folder_index:03d}" / f"Album {folder_index:03d}"
        plex_folder = f"/music/Artist {folder_index:03d}/Album {folder_index:03d}"
        for sibling in range(SIBLINGS_PER_FOLDER):
            tags = FileTags(f"Other {sibling}", artist, artist, album, "1970")
            path = f"{plex_folder}/{90 + sibling:02d} Other {sibling}.mp3"
            disk[path] = tags
            indexed_before[path] = tags
        for track in range(size):
            number += 1
            title = f"Song {number:04d}"
            tags = FileTags(title, artist, artist, album, "1971")
            old = f"{plex_folder}/{track + 1:02d} {title}.mp3"
            new = f"{plex_folder}/{artist} - {title}.mp3"
            indexed_before[old] = FileTags(title, artist.upper(), artist.upper(), album, "1971")
            disk[new] = tags
            target = folder / f"{artist} - {title}.mp3"
            targets.append(target)
            records[str(target).casefold()] = SimpleNamespace(
                path=target,
                title=title,
                artist=artist,
                album_artist=artist,
                album=album,
                date="1971",
                year=1971,
                artwork_count=0,
                status="ok",
                size_bytes=5_000_000 + number,
                modified_time_ns=1_700_000_000_000_000_000 + number,
            )
            files.append(
                {
                    "path": str(folder / f"{track + 1:02d} {title}.mp3"),
                    "target": str(target),
                    "artist": {"current": artist.upper(), "written": artist},
                    "album_artist": {"current": artist.upper(), "written": artist},
                }
            )
    return Scenario(library, tuple(targets), records, disk, indexed_before, tuple(files))


@contextlib.contextmanager
def benchmark_service(
    work: Path,
    scenario: Scenario,
    plex: BusyPlex,
    clock: FakeClock,
    settings: Mapping[str, Any] | None = None,
) -> Iterator[tuple[Any, Any]]:
    import beatneat.automation.artist_name_operations as artist_module
    import beatneat.automation.service as service_module
    from beatneat.application.plex_integration import PlexClient
    from beatneat.automation.artist_name_operations import ArtistNameOperations
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(work))
    client = PlexClient("http://127.0.0.1:32400", transport=plex)

    def inventory_records(selected: list[Path], *, maximum: int) -> list[Any]:
        assert 1 <= len(selected) <= maximum
        return [scenario.records[str(Path(path)).casefold()] for path in selected]

    saved = (service_module.time, artist_module.time)
    service._inventory_records = inventory_records  # type: ignore[method-assign]
    service._provider_backed_artist_aliases = lambda *_a, **_k: ()  # type: ignore[method-assign]
    service._plex_client = lambda _settings, **_kwargs: client  # type: ignore[method-assign]
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "manual",
            "plex_refresh_metadata": True,
            "plex_library_key": "1",
            "plex_windows_root": str(scenario.library),
            "plex_server_root": "/music",
            **dict(settings or {}),
        }
    )
    service_module.time = clock  # type: ignore[assignment]
    artist_module.time = clock  # type: ignore[assignment]
    try:
        yield service, ArtistNameOperations(service)
    finally:
        service_module.time, artist_module.time = saved
        service.close()


def plex_for(scenario: Scenario, clock: FakeClock, **options: Any) -> BusyPlex:
    plex = BusyPlex(clock=clock, disk=dict(scenario.disk), **options)
    for path, tags in sorted(scenario.indexed_before.items()):
        plex.index(path, tags, keep_date=True)
    return plex


@dataclass
class _Phases:
    clock: FakeClock
    plex: BusyPlex
    rows: list[dict[str, Any]] = field(default_factory=list)

    @contextlib.contextmanager
    def phase(self, name: str) -> Iterator[dict[str, Any]]:
        before_requests = Counter(self.plex.requests)
        started = self.clock.monotonic()
        row: dict[str, Any] = {"phase": name}
        yield row
        row["modeled_seconds"] = round(self.clock.monotonic() - started, 1)
        row["requests"] = dict(sorted((self.plex.requests - before_requests).items()))
        self.rows.append(row)


def _state(plex: BusyPlex, scenario: Scenario) -> dict[str, tuple[Any, ...]]:
    by_file = {track["file"]: (key, track) for key, track in plex.tracks.items()}
    state: dict[str, tuple[Any, ...]] = {}
    for target in scenario.targets:
        plex_path = "/music/" + "/".join(target.relative_to(scenario.library).parts)
        key, track = by_file.get(plex_path, (None, {}))
        state[plex_path] = (key, track.get("title"), track.get("artist"), track.get("date"))
    return state


def _sync_row(row: dict[str, Any], sync: Mapping[str, Any]) -> None:
    for key in (
        "status",
        "targeted_scan_count",
        "library_scan_fallback_count",
        "metadata_update_count",
        "scan_wait_seconds",
        "scan_wait_count",
        "scan_wait_probe_count",
        "scan_wait_probed_track_count",
        "scan_wait_extended_count",
        "lookup_telemetry",
        "stage_seconds",
    ):
        if sync.get(key) is not None:
            row[key] = sync[key]
    row["failed_items"] = [item.get("path") for item in sync.get("failed_items") or []]


def run_v0758(
    work: Path,
    scenario: Scenario,
    settings: Mapping[str, Any] | None = None,
    **plex_options: Any,
) -> dict[str, Any]:
    """0.7.58: the unification's sync (artist fields, every file looked up), its exact-credit
    lookups, and the batch driver's second full plex.sync of the batch."""

    clock = FakeClock()
    plex = plex_for(scenario, clock, **plex_options)
    phases = _Phases(clock, plex)
    with benchmark_service(work, scenario, plex, clock, settings) as (service, operations):
        targets = list(scenario.targets)
        with phases.phase("unify plex sync") as row:
            sync = operations._synchronize_plex(targets, scan_required=True)
            _sync_row(row, sync)
        with phases.phase("exact credits") as row:
            _settings, client, mapper = service._configured_plex()
            found = client.list_tracks_for_paths(
                "1",
                path_titles={mapper.to_plex(path): None for path in targets},
                allow_catalog_fallback=False,
            )
            row["tracks"] = len(found)
        with phases.phase("ledger second plex.sync") as row:
            preview = service.preview_plex_sync(targets)
            second = service.execute_plex_sync(
                targets, confirmation_id=str(preview["confirmation_id"])
            )
            _sync_row(row, second)
    return {"phases": phases.rows, "state": _state(plex, scenario), "requests": dict(plex.requests)}


def run_v0759(
    work: Path,
    scenario: Scenario,
    settings: Mapping[str, Any] | None = None,
    **plex_options: Any,
) -> dict[str, Any]:
    """0.7.59: the track watermark, the sync with every field and the lookup hints, the
    exact credits through the cached identities; no second sync."""

    clock = FakeClock()
    plex = plex_for(scenario, clock, **plex_options)
    phases = _Phases(clock, plex)
    with benchmark_service(work, scenario, plex, clock, settings) as (_service_object, operations):
        targets = list(scenario.targets)
        with phases.phase("track watermark") as row:
            watermark = operations._track_watermark()
            row["watermark"] = watermark
        with phases.phase("unify plex sync") as row:
            sync = operations._synchronize_plex(
                targets,
                scan_required=True,
                fields=["album", "album_artist", "artist", "artwork", "date", "title"],
                renamed=targets,
                new_items_after=watermark,
            )
            _sync_row(row, sync)
        with phases.phase("exact credits") as row:
            credits = operations._exact_plex_credits(scenario.files, "benchmark")
            row["identity_reads"] = credits.get("identity_reads")
            row["path_lookups"] = credits.get("path_lookups")
    return {"phases": phases.rows, "state": _state(plex, scenario), "requests": dict(plex.requests)}


def run(
    *,
    work_root: Path,
    folders: Sequence[int] = DEFAULT_FOLDERS,
    scan_request_seconds: float = SCAN_REQUEST_SECONDS,
    scan_file_seconds: float = SCAN_FILE_SECONDS,
    contention_seconds: float = 0.0,
    refreshing_tail_seconds: float = 0.0,
    end_on_activity: bool = True,
) -> dict[str, Any]:
    """``refreshing_tail_seconds`` (0.7.69): the refreshing flag stays set that long after the
    scans; ``end_on_activity`` is the setting ``plex_scan_end_on_activity`` for both runs."""

    scenario = build_scenario(work_root / "library", folders)
    options = {
        "scan_request_seconds": scan_request_seconds,
        "scan_file_seconds": scan_file_seconds,
        "contention_seconds": contention_seconds,
        "refreshing_tail_seconds": refreshing_tail_seconds,
    }
    settings = {"plex_scan_end_on_activity": end_on_activity}
    before = run_v0758(work_root / "v0758", scenario, settings, **options)
    after = run_v0759(work_root / "v0759", scenario, settings, **options)
    plex_seconds = scan_request_seconds * len(folders) + scan_file_seconds * len(scenario.targets)
    summary = {
        "files": len(scenario.targets),
        "folders": len(folders),
        "plex_indexing_seconds_without_contention": round(plex_seconds, 1),
        "v0758_seconds": round(sum(row["modeled_seconds"] for row in before["phases"]), 1),
        "v0759_seconds": round(sum(row["modeled_seconds"] for row in after["phases"]), 1),
        "v0758_requests": before["requests"],
        "v0759_requests": after["requests"],
        # Every file ends on the same Plex item number of its run with the file's title, artist
        # and date, in both runs.
        "same_final_state": _comparable(before["state"]) == _comparable(after["state"]),
        "every_date_restored": all(item[3] == "1971" for item in after["state"].values()),
    }
    return {"summary": summary, "v0758": before, "v0759": after, "costs": COSTS}


def _comparable(state: Mapping[str, tuple[Any, ...]]) -> dict[str, tuple[Any, ...]]:
    # Rating keys are allocated per run; compare that each file has one, and its values.
    return {path: (key is not None, *values) for path, (key, *values) in state.items()}


def _folders(text: str) -> tuple[int, ...]:
    """``SIZE`` or ``SIZExCOUNT`` items, comma-separated."""

    sizes: list[int] = []
    for item in text.split(","):
        size, _, count = item.strip().partition("x")
        sizes.extend([int(size)] * int(count or 1))
    if not sizes or min(sizes) < 1:
        raise argparse.ArgumentTypeError("folders are positive file counts")
    return tuple(sizes)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan-request", type=float, default=SCAN_REQUEST_SECONDS)
    parser.add_argument("--scan-file", type=float, default=SCAN_FILE_SECONDS)
    parser.add_argument("--contention", type=float, default=0.0)
    parser.add_argument(
        "--refreshing-tail",
        type=float,
        default=0.0,
        help="seconds the refreshing flag stays set after the last scan finished",
    )
    parser.add_argument(
        "--folders",
        type=_folders,
        default=DEFAULT_FOLDERS,
        help="files per renamed folder, e.g. 1x71,2x12,3,8,10,11x2,12,14,20",
    )
    parser.add_argument(
        "--flag-only",
        action="store_true",
        help="plex_scan_end_on_activity off: waits follow only the refreshing flag",
    )
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="mp3-cleaner-unify-plex-") as directory:
        result = run(
            work_root=Path(directory),
            folders=arguments.folders,
            scan_request_seconds=arguments.scan_request,
            scan_file_seconds=arguments.scan_file,
            contention_seconds=arguments.contention,
            refreshing_tail_seconds=arguments.refreshing_tail,
            end_on_activity=not arguments.flag_only,
        )
    for version in ("v0758", "v0759"):
        print(f"== {version}")
        for row in result[version]["phases"]:
            details = {k: v for k, v in row.items() if k not in {"phase", "modeled_seconds"}}
            print(f"  {row['phase']:<26} {row['modeled_seconds']:>7.1f} s  {json.dumps(details)}")
    print(json.dumps(result["summary"], indent=2))
    if arguments.output is not None:
        printable = {**result}
        for version in ("v0758", "v0759"):
            printable[version] = {k: v for k, v in result[version].items() if k != "state"}
        arguments.output.write_text(json.dumps(printable, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "COSTS",
    "BusyPlex",
    "FakeClock",
    "Scenario",
    "benchmark_service",
    "build_scenario",
    "plex_for",
    "run",
]

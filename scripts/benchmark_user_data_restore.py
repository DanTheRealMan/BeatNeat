"""Time the duplicates' user-data audit, restore preview and restore execute on a synthetic
library (0.7.99).

Measured on a real library: ``library.duplicates.user_data.audit`` over about 30,000 journaled
removals with a 1 GB Plex database backup on a hard disk took about 25 minutes, ``.restore.preview``
22 and ``.restore.execute`` re-planned for about as long before it wrote. The costs are per removal
and per target on network storage and in Plex: a file-existence check of each retained copy and a
frame read of each removed copy in managed recovery (both on the NAS share), the backup read, and
one Plex path lookup per target whose removed copies held user data (a ``file=`` query costs Plex a
pass over every media part). This script builds the same shape synthetically and injects those
latencies (``--stat-ms``, ``--frames-ms``, ``--plex-path-ms``, ``--plex-batch-ms``) so the
orchestration can be measured on any computer; nothing outside ``--output-dir`` is touched (the
"Library" paths are never created: their existence and frame reads are simulated, and Plex is an
in-process fake).

    uv run python scripts/benchmark_user_data_restore.py --removals 3000 --output-dir out

prints one JSON document: per operation its wall time and the phase timings it reports, the call
counts of each simulated latency, and the settings used. ``--repeat`` runs audit, preview and
execute again on the same server object (the backup and frame caches of 0.7.99 apply then).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePath, PurePosixPath
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from beatneat.application.plex_integration import PlexTrack  # noqa: E402
from beatneat.automation import duplicate_user_data_operations as user_data_module  # noqa: E402
from beatneat.automation.service import AutomationService  # noqa: E402
from beatneat.config import AppPaths  # noqa: E402
from beatneat.db import sqlite_library  # noqa: E402
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel  # noqa: E402
from beatneat.db.repositories import normalize_path  # noqa: E402
from beatneat.domain.plex_user_data import PlexUserData  # noqa: E402
from beatneat.domain.user_frames import UserFrames  # noqa: E402

PLEX_ROOT = "/share/Music"
CALLS: Counter[str] = Counter()
_LOCK = threading.Lock()


def _count(name: str, seconds: float) -> None:
    with _LOCK:
        CALLS[name] += 1
    if seconds > 0:
        time.sleep(seconds)


class _Mapper:
    def __init__(self, windows_root: Path) -> None:
        self.windows_root = windows_root
        self.plex_root = PLEX_ROOT

    def to_plex(self, path: Path | str) -> str:
        relative = PurePath(str(path)).relative_to(self.windows_root)
        return PLEX_ROOT + "/" + "/".join(relative.parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        posix = PurePosixPath(plex_path)
        root = PurePosixPath(PLEX_ROOT)
        if not str(posix).startswith(str(root) + "/"):
            return None
        return self.windows_root.joinpath(*posix.relative_to(root).parts)


class _FakePlex:
    """The calls the user-data restore makes, with latencies; user data lives in memory."""

    def __init__(self, mapper: _Mapper, keys: Mapping[str, str], path_ms: float, batch_ms: float):
        self.mapper = mapper
        self.key_of = dict(keys)  # Plex path -> rating key
        self.path_of = {key: path for path, key in keys.items()}
        self.path_seconds = path_ms / 1000
        self.batch_seconds = batch_ms / 1000
        self.user: dict[str, dict[str, Any]] = {}

    # lookups
    def list_tracks_for_paths(
        self, library_key: str, *, path_titles: Mapping[str, str | None], **_options: Any
    ) -> tuple[PlexTrack, ...]:
        found = []
        for path in path_titles:
            _count("plex_path_lookup", self.path_seconds)
            key = self.key_of.get(path)
            if key is not None:
                found.append(PlexTrack(key, path, None, None, None, None, False))
        return tuple(found)

    def _data(self, key: str) -> PlexUserData:
        values = self.user.get(key, {})
        return PlexUserData.of(
            rating_key=key,
            guid=f"local://{key}",
            title="t",
            user_rating=values.get("rating"),
            view_count=values.get("views", 0),
            last_viewed_at=None,
            skip_count=0,
            last_skipped_at=None,
            tags=values.get("tags", {}),
            locked=frozenset(),
            source="plex",
        )

    def read_user_data(self, rating_keys: Sequence[str]) -> tuple[PlexUserData, ...]:
        keys = list(dict.fromkeys(rating_keys))
        for _start in range(0, len(keys), 100):
            _count("plex_metadata_batch", self.batch_seconds)
        return tuple(self._data(key) for key in keys if key in self.path_of)

    def read_user_data_with_parts(
        self, rating_keys: Sequence[str]
    ) -> tuple[tuple[PlexUserData, tuple[str, ...]], ...]:
        keys = list(dict.fromkeys(rating_keys))
        for _start in range(0, len(keys), 100):
            _count("plex_metadata_batch", self.batch_seconds)
        return tuple((self._data(key), (self.path_of[key],)) for key in keys if key in self.path_of)

    # writes
    def rate_item(self, key: str, rating: float | None) -> None:
        _count("plex_write", 0)
        self.user.setdefault(key, {})["rating"] = rating

    def scrobble_item(self, key: str) -> None:
        _count("plex_write", 0)
        entry = self.user.setdefault(key, {})
        entry["views"] = int(entry.get("views", 0)) + 1

    def unscrobble_item(self, key: str) -> None:
        self.user.setdefault(key, {})["views"] = 0

    def remove_item_tags(
        self, library_key: str, key: str, kind: str, values: Any, **_kw: Any
    ) -> None:
        tags = self.user.setdefault(key, {}).setdefault("tags", {})
        tags[kind] = [value for value in tags.get(kind, []) if value not in set(values)]

    def add_item_tags(self, library_key: str, key: str, kind: str, values: Any, **_kw: Any) -> None:
        _count("plex_write", 0)
        tags = self.user.setdefault(key, {}).setdefault("tags", {})
        tags[kind] = list(dict.fromkeys([*tags.get(kind, []), *values]))


def _backup(path: Path, tracks: Sequence[tuple[int, str, dict[str, Any] | None]]) -> None:
    connection = sqlite_library.connect(path)
    try:
        for statement in (
            "CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT)",
            "CREATE TABLE metadata_items (id INTEGER PRIMARY KEY, guid TEXT, title TEXT, "
            "metadata_type INTEGER)",
            "CREATE TABLE media_items (id INTEGER PRIMARY KEY, metadata_item_id INTEGER)",
            "CREATE TABLE media_parts (id INTEGER PRIMARY KEY, media_item_id INTEGER, file TEXT)",
            "CREATE TABLE metadata_item_settings (id INTEGER PRIMARY KEY, account_id INTEGER, "
            "guid TEXT, rating REAL, view_count INTEGER, last_viewed_at INTEGER, "
            "skip_count INTEGER, last_skipped_at INTEGER)",
            "CREATE TABLE tags (id INTEGER PRIMARY KEY, tag TEXT, tag_type INTEGER)",
            "CREATE TABLE taggings (id INTEGER PRIMARY KEY, metadata_item_id INTEGER, "
            "tag_id INTEGER)",
        ):
            connection.execute(statement)
        connection.execute("INSERT INTO accounts VALUES (1, 'owner')")
        connection.execute("INSERT INTO tags VALUES (1, 'Road Trip', 2)")
        connection.executemany(
            "INSERT INTO metadata_items VALUES (?, ?, 'Song', 10)",
            [(key, f"local://{key}") for key, _file, _settings in tracks],
        )
        connection.executemany(
            "INSERT INTO media_items VALUES (?, ?)", [(key, key) for key, _f, _s in tracks]
        )
        connection.executemany(
            "INSERT INTO media_parts VALUES (?, ?, ?)",
            [(key, key, file) for key, file, _s in tracks],
        )
        connection.executemany(
            "INSERT INTO metadata_item_settings (account_id, guid, rating, view_count, "
            "last_viewed_at, skip_count) VALUES (1, ?, ?, ?, 1792537644, 0)",
            [
                (f"local://{key}", settings.get("rating"), settings.get("views", 0))
                for key, _file, settings in tracks
                if settings
            ],
        )
        connection.executemany(
            "INSERT INTO taggings (metadata_item_id, tag_id) VALUES (?, 1)",
            [(key,) for key, _file, settings in tracks if settings and settings.get("tagged")],
        )
        connection.commit()
    finally:
        connection.close()


def _seed(service: AutomationService, music: Path, removals: int, tracks: int, seed: int) -> Any:
    rng = random.Random(seed)
    now = datetime.now(UTC)
    mapper = _Mapper(music)
    plex_keys: dict[str, str] = {}
    backup_tracks: list[tuple[int, str, dict[str, Any] | None]] = []
    next_key = 100_000
    inventory: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for index in range(removals):
        artist = f"Artist {index % 2_500:04d}"
        kept = music / "Library" / artist / f"Album {index % 7}" / f"{artist} - Song {index}.mp3"
        removed = music / "Device Backups" / f"Box {index % 40}" / f"{artist} - Song {index}.mp3"
        kept_key = str(next_key)
        removed_key = str(next_key + 1)
        next_key += 2
        plex_keys[mapper.to_plex(kept)] = kept_key
        held = rng.random() < 0.1  # measured: about one removal in ten had user data
        backup_tracks.append((int(kept_key), mapper.to_plex(kept), None))
        backup_tracks.append(
            (
                int(removed_key),
                mapper.to_plex(removed),
                {"rating": 8.0, "views": 3, "tagged": index % 3 == 0} if held else None,
            )
        )
        inventory.append(
            {
                "path": str(kept),
                "normalized_path": normalize_path(kept),
                "filename": kept.name,
                "size_bytes": 4_000_000,
                "modified_time_ns": 1_700_000_000_000_000_000 + index,
                "status": "inspected",
                "discovered_at": now,
            }
        )
        run = f"{index // 500:032x}"
        operation = uuid.uuid4().hex
        details = {
            "path": str(removed),
            "duplicate_run_id": run,
            "duplicate_group_id": f"dup-{index:020x}",
            "duplicate_kept_path": str(kept),
            "duplicate_retained_paths": [{"path": str(kept), "format_class": "lossy", "rank": 0}],
            "destination": "managed_recovery",
            "recovery_path": str(music.parent / "recovery" / f"{index}.mp3"),
        }
        for event_index, event_type in ((1, "STARTED"), (2, "COMPLETED")):
            events.append(
                {
                    "operation_id": operation,
                    "event_index": event_index,
                    "transaction_kind": "duplicate_remove",
                    "event_type": event_type,
                    "payload_document": json.dumps(
                        {"source_path": str(removed), "message": "Removed.", "details": details}
                    ),
                    "occurred_at": now,
                }
            )
    for filler in range(max(0, tracks - len(backup_tracks))):
        backup_tracks.append(
            (next_key + filler, f"{PLEX_ROOT}/Other/{filler % 900}/Track {filler}.mp3", None)
        )
    with service.session_factory.begin() as session:
        session.execute(InventoryRecordModel.__table__.insert(), inventory)
        session.execute(DuplicateRecoveryEventModel.__table__.insert(), events)
    return mapper, plex_keys, backup_tracks


def _patch_storage(music: Path, stat_ms: float, frames_ms: float) -> None:
    """Simulate the network share: the Library and recovery files 'exist' after a stat's
    latency; a frame read takes ``frames_ms`` and finds no rating frames."""

    # The simulated share: the Library and managed recovery (never the backup's folder).
    prefix = (str(music), str(music.parent / "recovery"))
    original_exists = os.path.exists
    original_is_file = Path.is_file

    def exists(path: Any) -> bool:
        if str(path).startswith(prefix):
            _count("stat", stat_ms / 1000)
            return True
        return original_exists(path)

    def is_file(self: Path, **kwargs: Any) -> bool:
        if str(self).startswith(prefix):
            _count("stat", stat_ms / 1000)
            return True
        return original_is_file(self, **kwargs)

    original_stat = Path.stat

    def stat(self: Path, **kwargs: Any) -> Any:
        if str(self).startswith(prefix):
            _count("stat", stat_ms / 1000)
            return SimpleNamespace(
                st_mode=0o100644, st_size=4_000_000, st_mtime_ns=1_700_000_000_000_000_000
            )
        return original_stat(self, **kwargs)

    def read_user_frames(path: Path) -> UserFrames:
        _count("frame_read", frames_ms / 1000)
        return UserFrames(tag_system="id3", frames=())

    os.path.exists = exists  # type: ignore[assignment]
    Path.is_file = is_file  # type: ignore[method-assign]
    Path.stat = stat  # type: ignore[method-assign]
    user_data_module.read_user_frames = read_user_frames  # type: ignore[assignment]


def _timed(name: str, call: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    before = Counter(CALLS)
    started = time.perf_counter()
    result = call()
    elapsed = time.perf_counter() - started
    calls = {
        key: CALLS[key] - before.get(key, 0) for key in CALLS if CALLS[key] - before.get(key, 0)
    }
    return result, {
        "operation": name,
        "seconds": round(elapsed, 2),
        "calls": calls,
        "timings": result.get("timings") or result.get("plan_timings"),
        "reused_plan": result.get("reused_plan"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--removals", type=int, default=3_000)
    parser.add_argument("--backup-tracks", type=int, default=40_000)
    parser.add_argument("--stat-ms", type=float, default=2.0)
    parser.add_argument("--frames-ms", type=float, default=12.0)
    parser.add_argument("--plex-path-ms", type=float, default=60.0)
    parser.add_argument("--plex-batch-ms", type=float, default=150.0)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output-dir", type=Path, required=True)
    arguments = parser.parse_args(argv)
    base = arguments.output_dir.resolve()
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    music = base / "Music"
    service = AutomationService.open(AppPaths.from_base(base / "app"))
    report: dict[str, Any] = {"parameters": {k: str(v) for k, v in vars(arguments).items()}}
    try:
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(music),
                "plex_server_root": PLEX_ROOT,
                "backup_directory": str(base / "backups"),
            }
        )
        seeding = time.perf_counter()
        mapper, plex_keys, tracks = _seed(
            service, music, arguments.removals, arguments.backup_tracks, arguments.seed
        )
        backup = base / "plex-db" / "com.plexapp.plugins.library.db-2026-10-28"
        backup.parent.mkdir()
        _backup(backup, tracks)
        report["seed_seconds"] = round(time.perf_counter() - seeding, 2)
        report["backup_bytes"] = backup.stat().st_size
        plex = _FakePlex(mapper, plex_keys, arguments.plex_path_ms, arguments.plex_batch_ms)
        settings = service._settings()
        service._configured_plex = (  # type: ignore[method-assign]
            lambda **_kwargs: (service._settings(), plex, mapper)
        )
        service._run_plex_mutation = lambda call, *a, **k: call(*a, **k)  # type: ignore[method-assign]
        del settings
        _patch_storage(music, arguments.stat_ms, arguments.frames_ms)
        runs = []
        for _round in range(arguments.repeat):
            audit, timing = _timed(
                "audit",
                lambda: service.invoke(
                    "library.duplicates.user_data.audit",
                    {"backup_path": str(backup), "limit": 1},
                ),
            )
            runs.append({**timing, "counts": audit.get("counts")})
            preview, timing = _timed(
                "restore.preview",
                lambda: service.invoke(
                    "library.duplicates.user_data.restore.preview", {"backup_path": str(backup)}
                ),
            )
            runs.append({**timing, "targets": preview.get("target_count")})
            confirmation = preview["confirmation_id"]
            result, timing = _timed(
                "restore.execute",
                lambda confirmation=confirmation: service.invoke(
                    "library.duplicates.user_data.restore.execute",
                    {"backup_path": str(backup), "confirmation_id": confirmation},
                ),
            )
            runs.append({**timing, "status": result.get("status"), "counts": result.get("counts")})
            # Undo, so the next round finds the same removals restorable again.
            if result.get("undo", {}).get("available"):
                service.invoke(
                    "library.duplicates.user_data.restore.undo",
                    {"operation_id": result["undo"]["operation_id"]},
                )
        report["runs"] = runs
    finally:
        service.close()
    sys.stdout.write(json.dumps(report, indent=2, default=str) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

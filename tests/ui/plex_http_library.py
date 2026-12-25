"""A real service over a synthetic library, with a Plex that answers HTTP reads and counts them."""

from __future__ import annotations

import json
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import insert

from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel


class HttpPlex:
    """Plex's answers over HTTP. While ``open`` is clear, only the first ``answered`` path
    queries since the last ``taken()`` get their answer; the others wait."""

    def __init__(self, tracks: dict[str, tuple[str, str]]) -> None:
        self.tracks = tracks  # Plex path: (rating key, title)
        self.kinds: list[str] = []
        self.open = threading.Event()
        self.open.set()
        self.answered = 0
        self._lock = threading.Lock()

    def _track(self, key: str) -> dict[str, Any]:
        path, title = next(
            (path, title) for path, (other, title) in self.tracks.items() if other == key
        )
        return {
            "ratingKey": key,
            "type": "track",
            "title": title,
            "grandparentTitle": "Wide Sky",
            "Media": [{"Part": [{"file": path}]}],
        }

    def __call__(self, _method: str, url: str, *_more: Any) -> bytes:
        parts = urlsplit(url)
        kind, body = "other", {}
        if parts.path == "/":
            kind, body = "status", {"machineIdentifier": "synthetic", "friendlyName": "Example"}
        elif parts.path == "/playlists":
            kind, body = "playlists", {"size": 0, "totalSize": 0, "Metadata": []}
        elif parts.path.endswith("/all"):
            kind = "paths"
        elif parts.path.startswith("/library/metadata/"):
            keys = parts.path.rsplit("/", 1)[1].split(",")
            kind, body = "tracks", {"size": len(keys), "Metadata": [*map(self._track, keys)]}
        with self._lock:
            self.kinds.append(kind)
            waits = self.kinds.count("paths") > self.answered
        if kind == "paths":
            if waits:
                self.open.wait(20)
            (path,) = parse_qs(parts.query)["file"]
            found = [self._track(self.tracks[path][0])] if path in self.tracks else []
            body = {"size": len(found), "totalSize": len(found), "Metadata": found}
        return json.dumps({"MediaContainer": body}).encode()

    def taken(self) -> dict[str, int]:
        """The requests since the last call, by kind."""

        with self._lock:
            kinds, self.kinds = self.kinds, []
        return dict(Counter(kinds))


def plex_library(
    tmp_path: Path, monkeypatch: Any, *, songs: int, missing: int = 0
) -> tuple[AutomationService, HttpPlex]:
    """``songs`` Jazz songs, each in a folder of its own; Plex doesn't have the last ``missing``."""

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-requests")
    service = AutomationService.open(seed.app_paths)
    root = seed.media_directory
    mapper = PlexPathMapper(str(root), "/synthetic/music")
    rows: list[dict[str, Any]] = []
    tracks: dict[str, tuple[str, str]] = {}
    for number in range(songs):
        path = root / f"Artist {number:04d}" / "Album" / f"{number:04d} Song.mp3"
        rows.append(
            {
                "path": str(path),
                "normalized_path": normalize_path(path),
                "filename": path.name,
                "size_bytes": 4_000_000,
                "modified_time_ns": number,
                "status": "ok",
                "discovered_at": datetime(2026, 1, 1, tzinfo=UTC),
                "title": f"Song {number}",
                "artist": f"Artist {number}",
                "year": 1950 + number % 70,
                "genre": "Jazz",
                "playlist_audio_ready": True,
                "playlist_bpm": 60 + number % 120,
            }
        )
        if number < songs - missing:
            tracks[mapper.to_plex(path)] = (str(100 + number), f"Song {number}")
    with service.session_factory.begin() as session:
        session.execute(insert(InventoryRecordModel), rows)
    plex = HttpPlex(tracks)
    client = PlexClient("https://plex.example.test", token="synthetic", transport=plex)
    settings = SimpleNamespace(
        plex_playlist_refresh_existing=True,
        mood_playlist_include_low_confidence=True,
        plex_windows_root=str(root),
        plex_library_key="11",
    )
    monkeypatch.setattr(service, "_configured_plex", lambda: (settings, client, mapper))
    stored = service._settings
    monkeypatch.setattr(
        service, "_settings", lambda: stored().model_copy(update={"plex_enabled": True})
    )
    return service, plex

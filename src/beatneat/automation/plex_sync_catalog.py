"""A catalog pass retains path identities only. Metadata always comes from Plex."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Any, Final
from uuid import uuid4

from beatneat.application.plex_integration import PlexTrack
from beatneat.config import UserSettings

MAX_IDENTITIES: Final = 500_000
RECENT_SECONDS: Final = 30 * 60


def path_key(path: str) -> str:
    if (
        path.startswith("/")
        and "\\" not in path
        and "//" not in path
        and "/./" not in path
        and not path.endswith(("/", "/."))
    ):
        return path.casefold()
    return str(PurePosixPath(path.replace("\\", "/"))).casefold()


@dataclass(frozen=True, slots=True)
class Identity:
    expires_at: float
    configuration_digest: str
    mapped_path: str
    plex_item_path: str
    rating_key: str
    parent_rating_key: str | None


@dataclass(frozen=True, slots=True)
class RecentCatalog:
    configuration: str
    until: float
    watermark: str


class CatalogRead:
    """Keep only selected metadata across pages. Publish nothing until the last page."""

    def __init__(self, digest: str, expiry: float, wanted: Iterable[str]) -> None:
        self.digest = digest
        self.expiry = expiry
        self.wanted = {path_key(p): p for p in wanted}
        self.entries: dict[str, Identity] = {}
        self.matches: dict[str, PlexTrack] = {}
        self.ambiguous: set[str] = set()
        self.highest = 0
        self.started = False
        self.complete = False
        self.reusable = True

    def page(self, tracks: Sequence[PlexTrack], complete: bool) -> None:
        self.started = True
        for track in tracks:
            rating = track.rating_key
            if rating.isascii() and rating.isdigit():
                self.highest = max(self.highest, int(rating))
            else:
                self.reusable = False
            for path in track.file_paths or (track.file_path,):
                key = path_key(path)
                previous = self.entries.get(key)
                if previous is not None and previous.rating_key != rating:
                    self.ambiguous.add(key)
                    self.matches.pop(key, None)
                    self.entries.pop(key)
                if key in self.ambiguous:
                    continue
                if len(self.entries) < MAX_IDENTITIES:
                    self.entries[key] = Identity(
                        self.expiry, self.digest, path, path, rating, track.parent_rating_key
                    )
                else:
                    self.reusable = False
                if key in self.wanted:
                    self.matches[key] = replace(
                        track, matched_path=self.wanted[key], match_strategy="catalog_exact_path"
                    )
        self.complete = complete


# One complete v1 JSON object. New files have one entry per line, so loading one
# doesn't also require a copy of the entire document and half a million dictionaries.
_HEADER = '{"schema_version":1,"items":{\n'


def rows(path: Path) -> Iterable[tuple[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        header = stream.readline()
        if header != _HEADER:
            old = json.loads(header + stream.read())
            if isinstance(old, dict) and old.get("schema_version") == 1:
                items = old.get("items")
                if isinstance(items, dict):
                    yield from items.items()
            return
        for line in stream:
            if line == "}}":
                return
            row = json.loads("{" + line.rstrip(",\n") + "}")
            yield from row.items()
        raise ValueError  # A truncated stream has no closing braces.


def saved_albums(
    cache: Path | None,
    settings: UserSettings,
    paths: Mapping[int, Path],
    *,
    cancel: Event | None = None,
) -> dict[int, str]:
    """A recent path match only, never authority to edit or merge an album."""
    from beatneat.application.plex_integration import PlexIntegrationError, PlexPathMapper
    from beatneat.db.settings_repository import (
        plex_configuration_digest,
        plex_configuration_signature,
    )

    if (
        cache is None
        or not paths
        or not settings.plex_windows_root
        or not settings.plex_server_root
    ):
        return {}
    try:
        digest = plex_configuration_digest(plex_configuration_signature(settings))
        mapper = PlexPathMapper(settings.plex_windows_root, settings.plex_server_root)
    except (ValueError, PlexIntegrationError):
        return {}
    wanted = {}
    for key, path in paths.items():
        with suppress(PlexIntegrationError, ValueError):
            wanted[key] = mapper.to_plex(path)
    if not wanted:
        return {}
    entries = load(
        cache / "plex-path-identities-v1.json",
        time.time(),
        wanted={path_key(p) for p in wanted.values()},
        cancel=cancel,
    )
    return {
        key: entry.parent_rating_key
        for key, mapped in wanted.items()
        if (entry := entries.get(path_key(mapped)))
        and entry.configuration_digest == digest
        and entry.mapped_path == entry.plex_item_path == mapped
        and entry.parent_rating_key
    }


def load(
    path: Path, now: float, *, wanted: set[str] | None = None, cancel: Event | None = None
) -> dict[str, Identity]:
    entries: dict[str, Identity] = {}
    digests: dict[str, str] = {}
    try:
        for key, raw in rows(path):
            if cancel is not None and cancel.is_set():
                return {}
            if wanted is not None and key not in wanted:
                continue
            if not isinstance(raw, dict):
                continue
            expiry = raw.get("expires_at")
            digest = raw.get("configuration_digest")
            mapped = raw.get("mapped_path")
            actual = raw.get("plex_item_path")
            rating = raw.get("rating_key")
            parent = raw.get("parent_rating_key")
            if (
                not isinstance(expiry, (int, float))
                or isinstance(expiry, bool)
                or not expiry > now
                or not isinstance(digest, str)
                or not digest
                or not isinstance(mapped, str)
                or not mapped
                or not isinstance(actual, str)
                or not actual
                or not isinstance(rating, str)
                or not rating
                or (parent is not None and not isinstance(parent, str))
            ):
                continue
            if len(entries) < MAX_IDENTITIES:
                entries[key] = Identity(
                    float(expiry),
                    digests.setdefault(digest, digest),
                    mapped,
                    mapped if mapped == actual else actual,
                    rating,
                    parent,
                )
    except (OSError, ValueError, OverflowError, RecursionError):
        return {}
    return entries


def save(path: Path, snapshot: Mapping[str, Identity], now: float) -> None:
    temporary = path.with_suffix(path.suffix + f".{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("x", encoding="utf-8", newline="\n", buffering=256 * 1024) as stream:
            stream.write(_HEADER)
            separator = ""
            for key, value in snapshot.items():
                if value.expires_at <= now:
                    continue
                row = {
                    "expires_at": value.expires_at,
                    "configuration_digest": value.configuration_digest,
                    "mapped_path": value.mapped_path,
                    "plex_item_path": value.plex_item_path,
                    "rating_key": value.rating_key,
                    "parent_rating_key": value.parent_rating_key,
                }
                stream.write(separator + json.dumps({key: row}, separators=(",", ":"))[1:-1])
                separator = ",\n"
            stream.write("\n}}" if separator else "}}")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)

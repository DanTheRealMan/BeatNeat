"""A small made-up library beside a simulated Plex, for the tests of Sync to Plex (0.9.10).

Each ``Song`` is a real tone file with the tags and the cover that the test names, and an item of
the simulated Plex that says something else where the test wants it to. Covers are pictures that
the comparison can tell apart (``picture``); one colour alone looks like any other to it.
"""

from __future__ import annotations

import io
import random
import shutil
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2
from PIL import Image
from tests.unit.automation.plex_simulation import SimulatedPlex, VirtualClock
from tests.unit.automation.test_v0721_renamed_reverification import _PortablePlexPathMapper

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import (
    PlexArtist,
    PlexTrack,
    plex_artist_names_equal,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def picture(name: str, size: int = 96) -> bytes:
    """A cover of its own for each name."""

    noise = random.Random(name)
    small = Image.new("L", (9, 8))
    small.putdata([noise.randrange(256) for _pixel in range(72)])
    buffer = io.BytesIO()
    small.resize((size, size), Image.Resampling.BICUBIC).convert("RGB").save(buffer, "JPEG")
    return buffer.getvalue()


@dataclass(frozen=True)
class Song:
    folder: str
    title: str
    artist: str = "Copper Kettle Club"
    album: str = "Second Pot"
    cover: str = ""  # the name of its picture
    album_artist: str = ""
    # What Plex says instead (None as a whole: Plex doesn't list the file).
    plex: dict[str, str] | None = field(default_factory=dict)
    # Whether Plex has read the file since it was last written.
    read: bool = True

    @property
    def tags(self) -> dict[str, str | None]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album_artist": self.album_artist or self.artist,
            "album": self.album,
            "date": "2011",
        }


class _Mapper(_PortablePlexPathMapper):
    def to_windows(self, plex_path: str) -> Path:
        relative = PurePosixPath(plex_path).relative_to(self._plex_root)
        return self._source_root.joinpath(*relative.parts)


class LibraryPlex(SimulatedPlex):
    """The simulated Plex with its artists: their titles are the album artists of their songs."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.unread: set[str] = set()  # files written since Plex read them
        self.artist_titles: dict[str, str] = {}  # {title of the songs: title of the item}

    def _track(self, item: Any) -> PlexTrack:
        late = 0 if item.plex_path in self.unread else int(time.time()) + 60
        return replace(super()._track(item), updated_at=late)

    def read_artists(self, rating_keys: Sequence[str]) -> tuple[PlexArtist, ...]:
        self._request("read_artists")
        names = {self._id("artist", str(one.album_artist)): one for one in self.items.values()}
        titles = {
            key: self.artist_titles.get(str(names[key].album_artist), names[key].album_artist)
            for key in rating_keys
            if key in names
        }
        return tuple(PlexArtist(key, title, f"local://{key}") for key, title in titles.items())

    def has_artist_named(self, _library_key: str, name: str) -> bool:
        self._request("has_artist_named")
        return any(plex_artist_names_equal(name, one.album_artist) for one in self.items.values())


@dataclass
class Library:
    service: AutomationService
    plex: LibraryPlex
    clock: VirtualClock
    root: Path
    paths: list[Path]

    def path(self, title: str) -> Path:
        return next(path for path in self.paths if path.stem == title)

    def compare(self, *titles: str) -> dict[str, dict[str, Any]]:
        """{title: the comparison of its file}, of these songs or of all."""

        paths = [self.path(title) for title in titles] or self.paths
        items = self.service.compare_plex(paths)["items"]
        return {Path(item["source_path"]).stem: item for item in items}

    def preview(self, *titles: str) -> dict[str, Any]:
        paths = [self.path(title) for title in titles] or self.paths
        return self.service.preview_plex_sync(paths, scan_required=False)

    def sync(self, *titles: str, **options: Any) -> dict[str, Any]:
        paths = [self.path(title) for title in titles] or self.paths
        preview = self.preview(*titles)
        return self.service.execute_plex_sync(
            paths, confirmation_id=preview["preview_id"], scan_required=False, **options
        )

    def changes(self, *titles: str) -> dict[str, set[str]]:
        """{title: the fields that a sync would change}, only of songs with any."""

        return {
            title: set(item["differences"])
            for title, item in self.compare(*titles).items()
            if item["differences"]
        }


@contextmanager
def opened_library(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    songs: Sequence[Song],
    *,
    posters: dict[str, str] | None = None,
    cover_files: dict[str, str] | None = None,
    agent_artists: dict[str, str] | None = None,
    settings: dict[str, Any] | None = None,
) -> Iterator[Library]:
    """``posters``: {album: the picture that Plex shows for it}; ``cover_files``: {folder: the
    picture in its cover.jpg}; ``agent_artists``: {an album artist: the name Plex keeps for it}."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-sync-page")
    service = AutomationService.open(seeded.app_paths)
    root, clock = seeded.media_directory, VirtualClock()
    server = LibraryPlex(clock, windows_root=root, agent_artists=agent_artists)
    paths: list[Path] = []
    for song in songs:
        target = root / song.folder / f"{song.title}.mp3"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seeded.source_path, target)
        tags = ID3(target)
        for frame, kind in (
            (TIT2, "title"),
            (TPE1, "artist"),
            (TPE2, "album_artist"),
            (TALB, "album"),
            (TDRC, "date"),
        ):
            tags.add(frame(encoding=3, text=[str(song.tags[kind])]))
        tags.delall("APIC")
        if song.cover:
            data = picture(song.cover)
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Front", data=data))
        tags.save(target, v2_version=3)
        if song.plex is not None:
            values = song.tags | song.plex
            poster = (posters or {}).get(str(values["album"]))
            server.add(target, values=values, poster=picture(poster) if poster else None)
            if not song.read:
                server.unread.add(server.to_plex(target))
        paths.append(target)
    for folder, name in (cover_files or {}).items():
        (root / folder / "cover.jpg").write_bytes(picture(name))
    service.scan(selected_files=paths)
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_sync_mode": "automatic",
            "plex_refresh_metadata": True,
            "plex_library_key": "1",
            "plex_windows_root": str(root),
            "plex_server_root": "/music",
            **(settings or {}),
        }
    )
    monkeypatch.setattr(automation_module, "PlexPathMapper", _Mapper)
    monkeypatch.setattr(service, "_plex_client", lambda _settings, **_kwargs: server)
    monkeypatch.setattr(automation_module, "time", clock)
    try:
        yield Library(service, server, clock, root, paths)
    finally:
        service.close()

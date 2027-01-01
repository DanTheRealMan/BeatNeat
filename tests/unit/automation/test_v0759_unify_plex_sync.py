"""0.7.59: the artist-name unification's own Plex sync, end to end on synthetic MP3s.

Example (read-only): after a unification's sync, 619 of 632 written files of nine
batches still differed in Plex in date (618) or artwork (284): Plex re-adds a renamed file as a
new item and the sync's re-parenting re-groups albums, while the sync changed only artist, album
artist and album, so a second full plex.sync had to run per batch. The sync also looked every
renamed file up before Plex had scanned it and again by path for the exact-credit check. Here a
fake Plex indexes a renamed file (as a new item, without its album date) only once a targeted
scan of its folder ran.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TDRC
from tests.unit.automation.test_v0721_plex_post_apply_waits import _Clock
from tests.unit.automation.test_v0746_artist_names import FakeArtistPlex, Mapper, _library

import beatneat.automation.service as automation_module
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameEventStore

ALL_FIELDS = ["album", "album_artist", "artist", "artwork", "date", "title"]
DATES = {
    "Eagles/The Eagles - Desperado.mp3": "1973",
    "Missy/Missy Elliott feat. Da Brat - Sock It 2 Me.mp3": "1997",
}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


class ScanningPlex(FakeArtistPlex):
    """The 0.7.46 fake library, with Plex's scanning: a folder scan (``refresh?path=``) indexes
    the folder's files ``delay`` seconds later as new items without their album date, and drops
    the items whose file is gone; ``file=`` is a substring filter, ``sort=id:desc`` lists the
    newest tracks, edits change title, artist, album and date."""

    def __init__(self, base: FakeArtistPlex, library: Path, clock: _Clock) -> None:
        super().__init__()
        self.__dict__.update(base.__dict__)
        self.library = library
        self.clock = clock
        self.delay = 20.0
        self.urls: list[tuple[str, str]] = []
        self.queue: list[tuple[float, str]] = []
        self.next_key = 1_000

    def _new_key(self) -> str:
        self.next_key += 1
        return str(self.next_key)

    def _album_for(self, artist_title: str, title: str) -> str:
        artist = next(
            (key for key, item in self.artists.items() if item["title"] == artist_title), None
        )
        if artist is None:
            artist = self._new_key()
            self.artist(artist, artist_title)
        album = next(
            (
                key
                for key, item in self.albums.items()
                if item["artist"] == artist and item["title"] == title
            ),
            None,
        )
        if album is None:
            album = self._new_key()
            self.album(album, artist, title)
        return album

    def _settle(self) -> None:
        due = [entry for entry in self.queue if entry[0] <= self.clock.now]
        self.queue = [entry for entry in self.queue if entry[0] > self.clock.now]
        for _at, directory in due:
            folder = self.library.joinpath(*Path(directory).parts[2:])
            present = {f"{directory}/{name}" for name in os.listdir(folder)}
            for key in [k for k, t in self.tracks.items() if t["file"].startswith(directory + "/")]:
                if self.tracks[key]["file"] not in present:
                    self.purge(key)
            indexed = {track["file"] for track in self.tracks.values()}
            for plex_path in sorted(present - indexed):
                tags = ID3(folder / Path(plex_path).name)
                key = self._new_key()
                self.tracks[key] = {
                    "album": self._album_for(str(tags["TPE2"].text[0]), str(tags["TALB"].text[0])),
                    "file": plex_path,
                    "artist": str(tags["TPE1"].text[0]),
                    "title": str(tags["TIT2"].text[0]),
                }

    def _track_item(self, key: str) -> dict[str, Any]:
        item = super()._track_item(key)
        track = self.tracks[key]
        item["Field"] = [{"name": k, "locked": True} for k in sorted(track.get("locks", ()))]
        item["title"] = track.get("title", item["title"])
        if track.get("date"):
            item["originallyAvailableAt"] = f"{track['date']}-01-01"
        return item

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        query = parse_qs(parsed.query)
        self.urls.append((method, url))
        self._settle()
        if path == "/library/sections":
            directory = {"key": "1", "type": "artist", "refreshing": bool(self.queue)}
            return json.dumps({"MediaContainer": {"Directory": [directory]}}).encode()
        if path == "/library/sections/1/refresh":
            self.queue.append((self.clock.now + self.delay, query["path"][0].rstrip("/")))
            return b""
        if path == "/activities":
            # 0.7.69: Plex lists its scan of the section while one runs.
            running = (
                [
                    {
                        "uuid": "scan",
                        "type": "library.update.section",
                        "Context": {"librarySectionID": "1"},
                    }
                ]
                if self.queue
                else []
            )
            return json.dumps({"MediaContainer": {"Activity": running}}).encode()
        if method == "PUT" and path == "/library/sections/1/all":
            self.edits.append(query)
            track = self.tracks[query["id"][0]]
            locks = track.setdefault("locks", set())
            for name, values in query.items():
                if name.endswith(".locked"):
                    (locks.add if values == ["1"] else locks.discard)(name.removesuffix(".locked"))
            if "originalTitle.value" in query:
                track["artist"] = query["originalTitle.value"][0]
            if "title.value" in query:
                track["title"] = query["title.value"][0]
            if "originallyAvailableAt.value" in query:
                track["date"] = query["originallyAvailableAt.value"][0][:4] or None
            if "artist.title.value" in query:
                track["album"] = self._album_for(
                    query["artist.title.value"][0], query["album.title.value"][0]
                )
            return b""
        if method == "PUT" and path.endswith("/refresh"):
            return b""
        if method == "GET" and path == "/library/sections/1/all" and query.get("type") == ["10"]:
            start = int(headers.get("X-Plex-Container-Start", "0"))
            size = int(headers.get("X-Plex-Container-Size", "2000"))
            if "file" in query:
                wanted = query["file"][0].casefold()
                keys = [k for k, t in self.tracks.items() if wanted in t["file"].casefold()]
            else:
                keys = sorted(self.tracks, key=int, reverse=query.get("sort") == ["id:desc"])
            items = [self._track_item(key) for key in keys[start : start + size]]
            return json.dumps({"MediaContainer": {"Metadata": items}}).encode()
        return super().__call__(method, url, headers, _t, _m)


def _scanning_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, all_fields: bool = True
) -> tuple[AutomationService, Path, ScanningPlex]:
    service, library, base = _library(tmp_path, plex_enabled=True)
    for relative, date in DATES.items():
        tags = ID3(library / relative)
        tags.add(TDRC(encoding=3, text=[date]))
        tags.save(library / relative, v2_version=3)
    service.scan(roots=[library])
    clock = _Clock()
    monkeypatch.setattr(automation_module, "time", clock)
    plex = ScanningPlex(base, library, clock)
    for track in plex.tracks.values():
        relative = track["file"].removeprefix("/music/")
        if relative in DATES:
            track["date"] = DATES[relative]
    settings = service._settings().model_copy(
        update={
            "artist_unify_plex_sync_all_fields": all_fields,
            # 0.8.x (unreleased): these tests count the sync's own Plex lookups; the rename
            # user-data carry looks the files up before they move, by their cached identity or
            # one file= query per folder (test_v08xrc_rename_user_data).
            "plex_rename_user_data_carry": "off",
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return service, library, plex


def _unify(service: AutomationService, identities: list[str]) -> tuple[dict[str, Any], ...]:
    preview = service.preview_artist_name_unify(identity_ids=identities)
    result = service.execute_artist_name_unify(
        confirmation_id=preview["confirmation_id"], identity_ids=identities
    )
    return preview, result


def _plex_dates(plex: ScanningPlex, paths: list[str]) -> dict[str, str | None]:
    by_file = {track["file"]: track for track in plex.tracks.values()}
    return {path: by_file[path].get("date") for path in paths}


def test_the_unification_repairs_what_plex_dropped_without_a_second_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, plex = _scanning_library(tmp_path, monkeypatch)
    try:
        preview, result = _unify(service, ["k:eagles", "k:missyelliott"])
        journal = ArtistNameEventStore(service.session_factory).list_recent(kinds=["unify"])
    finally:
        service.close()

    renamed = sorted(item["to"] for item in result["renamed_paths"])
    plex_paths = sorted(
        "/music/" + "/".join(Path(path).relative_to(library).parts) for path in renamed
    )
    assert preview["plex_sync_fields"] == ALL_FIELDS
    assert len(renamed) == 2
    # 0.9.9: the scan also added each folder's other song, which Plex had not known. The artists
    # to keep hold a song nobody confirmed, so both merges are left out, and the result says so.
    assert result["status"] == "attention"
    assert [(item["outcome"], item["reason"]) for item in result["plex_artist_merges"]] == [
        ("changed", "kept_artist_changed")
    ] * 2
    sync = result["plex_sync"]
    assert sync["status"] == "accepted"
    assert sync["allowed_fields"] == ALL_FIELDS
    # Plex re-added both renamed files without their album date; the sync restored it.
    assert sync["field_repaired_counts"]["date"] == 2
    assert _plex_dates(plex, plex_paths) == {
        "/music/Eagles/Eagles - Desperado.mp3": "1973",
        "/music/Missy/Missy Elliott - Sock It 2 Me.mp3": "1997",
    }
    # No file= query for a renamed file before Plex was asked to scan it; afterwards the new
    # items' listing found them, and the exact credits read them by their identities.
    first_scan = next(i for i, (_m, url) in enumerate(plex.urls) if "/refresh?path=" in url)
    early = [url for _m, url in plex.urls[:first_scan] if "file=" in url]
    assert early == []
    assert sync["preview_pending_discovery_count"] == 2
    assert sync["lookup_telemetry"]["new_item_identity_hits"] == 2
    assert sync["lookup_telemetry"]["indexed_path_lookups"] == 0
    assert not [url for _m, url in plex.urls if "file=" in url]
    credits = sync["exact_credits"]
    assert (credits["identity_reads"], credits["path_lookups"]) == (2, 0)
    # Where the time went, in the result and in the journal.
    timing = result["timing"]
    assert set(timing) >= {
        "plan_seconds",
        "write_seconds",
        "record_seconds",
        "plex_sync_seconds",
        "exact_credits_seconds",
        "album_splits_seconds",
        "total_seconds",
    }
    assert all(value >= 0 for value in timing.values())
    assert sync["stage_seconds"] and sync["scan_wait_count"] >= 1
    completed = journal[0].events[-1]
    assert completed.event_type == "COMPLETED" and completed.details["timing"] == timing


def test_with_the_setting_off_the_sync_changes_the_artist_fields_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, plex = _scanning_library(tmp_path, monkeypatch, all_fields=False)
    try:
        preview, result = _unify(service, ["k:eagles"])
    finally:
        service.close()

    assert preview["plex_sync_fields"] == ["album", "album_artist", "artist"]
    sync = result["plex_sync"]
    assert sync["allowed_fields"] == ["album", "album_artist", "artist"]
    # As before 0.7.59: the date Plex dropped stays dropped (a later full sync repairs it).
    assert _plex_dates(plex, ["/music/Eagles/Eagles - Desperado.mp3"]) == {
        "/music/Eagles/Eagles - Desperado.mp3": None
    }
    assert sync["lookup_telemetry"]["new_item_identity_hits"] == 1
    assert library.exists()


def test_the_undo_restores_the_plex_state_of_the_files_it_renames_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _library_root, plex = _scanning_library(tmp_path, monkeypatch)
    try:
        _preview, result = _unify(service, ["k:eagles"])
        before_undo = len(plex.urls)
        undone = service.undo_artist_name_unify(result["operation_id"])
    finally:
        service.close()

    sync = undone["plex_sync"]
    assert undone["restored_count"] == 1
    # The renamed song has a different identity. Discovery may find the new
    # item, but only the exact previously verified fields can ever be undone.
    assert sync["status"] == "attention" and (sync["left"] or sync["unknown"])
    discovery = sync["discovery"]
    assert discovery["allowed_fields"] == []
    assert discovery["metadata_update_count"] == 0
    # Discovery may read the restored path. It cannot write to the new item.
    assert any("/refresh?path=" in url for _, url in plex.urls[before_undo:])
    (new_key,) = [
        key
        for key, row in plex.tracks.items()
        if row["file"] == "/music/Eagles/The Eagles - Desperado.mp3"
    ]
    assert not [
        url
        for method, url in plex.urls[before_undo:]
        if method == "PUT" and parse_qs(urlparse(url).query).get("id") == [new_key]
    ]
    assert _plex_dates(plex, ["/music/Eagles/The Eagles - Desperado.mp3"]) == {
        "/music/Eagles/The Eagles - Desperado.mp3": None
    }

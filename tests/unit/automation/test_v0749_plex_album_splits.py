"""0.7.49: a Plex sync never leaves the album containers it split behind.

The problem: "A number of recent tracks ... have the same blink 182 album Buddha but
they are not combined onto one album." The artist-name unification's Plex sync reparented the
eleven "Buddha" tracks one edit at a time; Plex created a new album container for every edit
(289967 ... 289987), and the in-sync consolidation dropped every track because the new
containers have no date. Synthetic MP3 fixtures only; the Plex server is an in-process fake that
reparents the way a real server did: it finds the album artist by name and always creates a new
album container for the edited track.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK, TXXX

import beatneat.automation.service as automation_module
from beatneat.application.plex_album_duplicates import PlexAlbumDuplicateAuditor
from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexTrack,
)
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.plex_album_split_repair import (
    PlexAlbumSplitRepair,
    SplitTrack,
    summarize,
)
from beatneat.automation.service import (
    AutomationService,
    _combine_plex_lane_results,
    _plex_reparent_phases,
)
from beatneat.config import AppPaths
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore

BLINK_182 = "blink\u2010182"
_REAL_SLEEP = time.sleep


def write_mp3(
    path: Path,
    *,
    title: str,
    artist: str,
    album_artist: str,
    album: str = "Buddha",
    date: str = "1994-01",
    track: int = 1,
    release_group: str | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=[album_artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TDRC(encoding=3, text=[date]))
    tags.add(TRCK(encoding=3, text=[f"{track}/12"]))
    if release_group is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=[release_group]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + path.name.encode() * 64)
    return path


class Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class SplittingPlex:
    """A music library (section 1) whose reparenting edits split albums, as a real server did.

    A track edit with ``artist.title.value`` and ``album.title.value`` files the track under the
    artist of that name (created when missing) and always into a new ``local://`` album
    container without a date (with ``new_album_subformat``, one Plex classifies as that
    Subformat: such ``tv.plex.agents.none`` containers can be "Compilation"). ``merge`` merges
    album (or artist) items. A targeted refresh indexes the folder's files that Plex does not know
    into ``scanner_albums[folder]`` and forgets tracks whose file is gone. An artist's
    ``/children`` lists only its "Albums" hub (no album with a Subformat), the section listing
    filtered by ``artist.id`` all of its albums (0.7.69).
    """

    def __init__(self, library: Path) -> None:
        self.library = library
        self.next_key = 1000
        self.artists: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, Any]] = {}
        self.tracks: dict[str, dict[str, Any]] = {}
        self.scanner_albums: dict[str, str] = {}
        self.requests: list[tuple[str, str]] = []
        self.created_albums: list[str] = []
        self.merges: list[tuple[str, list[str]]] = []
        self.reparent_edits: list[str] = []
        self.new_album_subformat: str | None = None
        # The artists whose hub-limited ``/children`` was read.
        self.artist_children_reads: list[str] = []
        self.lock = threading.RLock()

    # -- state ----------------------------------------------------------------------------------

    def _key(self, key: str | None = None) -> str:
        # Plex allocates rating keys in increasing order.
        if key is not None:
            self.next_key = max(self.next_key, int(key))
            return key
        self.next_key += 1
        return str(self.next_key)

    def artist(self, title: str, *, guid: str | None = None, key: str | None = None) -> str:
        key = self._key(key)
        self.artists[key] = {"title": title, "guid": guid or f"local://{key}"}
        return key

    def album(
        self,
        artist: str,
        title: str,
        *,
        guid: str | None = None,
        year: int | None = None,
        key: str | None = None,
        subformat: str | None = None,
    ) -> str:
        key = self._key(key)
        self.albums[key] = {
            "artist": artist,
            "title": title,
            "guid": guid or f"local://{key}",
            "year": year,
            "subformat": subformat,
        }
        return key

    def track(self, album: str, path: Path, *, key: str | None = None) -> str:
        key = self._key(key)
        tags = ID3(path)
        self.tracks[key] = {
            "album": album,
            "file": Mapper(self.library).to_plex(path),
            "title": str(tags["TIT2"].text[0]),
            "artist": str(tags["TPE1"].text[0]),
        }
        return key

    def album_of(self, path: Path) -> str:
        plex_path = Mapper(self.library).to_plex(path)
        return next(track["album"] for track in self.tracks.values() if track["file"] == plex_path)

    def albums_titled(self, title: str) -> list[str]:
        return sorted(key for key, album in self.albums.items() if album["title"] == title)

    def writes(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path in self.requests if method != "GET"]

    # -- items ----------------------------------------------------------------------------------

    def _track_item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        album = self.albums[track["album"]]
        item: dict[str, Any] = {
            "ratingKey": key,
            "type": "track",
            "librarySectionID": "1",
            "Field": [{"name": name, "locked": 1} for name in sorted(track.get("locked", ()))],
            "parentRatingKey": track["album"],
            "grandparentRatingKey": album["artist"],
            "title": track["title"],
            "parentTitle": album["title"],
            "grandparentTitle": self.artists[album["artist"]]["title"],
            "originalTitle": track["artist"],
            "Media": [{"Part": [{"file": track["file"]}]}],
        }
        if date := track.get("originallyAvailableAt"):
            item["originallyAvailableAt"] = date
        if album["year"]:
            item["year"] = album["year"]
        return item

    def _album_item(self, key: str) -> dict[str, Any]:
        album = self.albums[key]
        item = {
            "ratingKey": key,
            "type": "album",
            "title": album["title"],
            "parentRatingKey": album["artist"],
            "parentTitle": self.artists[album["artist"]]["title"],
            "guid": album["guid"],
            "year": album["year"],
            "addedAt": 1_791_085_000 + int(key),
        }
        if album["subformat"]:
            item["Subformat"] = [{"tag": album["subformat"]}]
        return item

    def _artist_item(self, key: str) -> dict[str, Any]:
        artist = self.artists[key]
        return {
            "ratingKey": key,
            "type": "artist",
            "title": artist["title"],
            "guid": artist["guid"],
        }

    @staticmethod
    def _container(items: list[dict[str, Any]], *, sizes: bool = True) -> bytes:
        container: dict[str, Any] = {"Metadata": items}
        if sizes:
            container |= {"offset": 0, "size": len(items), "totalSize": len(items)}
        return json.dumps({"MediaContainer": container}).encode()

    # -- writes ---------------------------------------------------------------------------------

    def _edit(self, query: dict[str, list[str]]) -> None:
        track = self.tracks[query["id"][0]]
        locked = track.setdefault("locked", set())
        for name in ("title", "originalTitle", "originallyAvailableAt"):
            if flag := query.get(f"{name}.locked"):
                (locked.add if flag[0] == "1" else locked.discard)(name)
        if "originallyAvailableAt.value" in query:
            track["originallyAvailableAt"] = query["originallyAvailableAt.value"][0]
        if "title.value" in query:
            track["title"] = query["title.value"][0]
        if "originalTitle.value" in query:
            track["artist"] = query["originalTitle.value"][0]
        if "artist.title.value" in query and "album.title.value" in query:
            name = query["artist.title.value"][0]
            artist = next(
                (key for key, item in self.artists.items() if item["title"] == name), None
            ) or self.artist(name)
            # Plex: a new album container for every reparenting edit, never an existing
            # one, and without a date.
            album = self.album(
                artist, query["album.title.value"][0], subformat=self.new_album_subformat
            )
            self.created_albums.append(album)
            self.reparent_edits.append(query["id"][0])
            previous = track["album"]
            track["album"] = album
            self._drop_empty(previous)

    def _drop_empty(self, album: str) -> None:
        # The scanner keeps the album it files a folder into.
        if album in self.scanner_albums.values():
            return
        if not any(track["album"] == album for track in self.tracks.values()):
            self.albums.pop(album, None)

    def _merge(self, primary: str, duplicates: list[str]) -> None:
        self.merges.append((primary, duplicates))
        if primary in self.albums:
            for track in self.tracks.values():
                if track["album"] in duplicates:
                    track["album"] = primary
            for duplicate in duplicates:
                self.albums.pop(duplicate, None)
            return
        for album in self.albums.values():
            if album["artist"] in duplicates:
                album["artist"] = primary
        for duplicate in duplicates:
            self.artists.pop(duplicate, None)

    def _rescan(self, folder: str | None) -> None:
        mapper = Mapper(self.library)
        for key in [
            key
            for key, track in self.tracks.items()
            if not Path(str(mapper.to_windows(track["file"]))).exists()
        ]:
            previous = self.tracks.pop(key)["album"]
            self._drop_empty(previous)
        if folder is None or folder not in self.scanner_albums:
            return
        local = Path(str(mapper.to_windows(folder)))
        known = {track["file"] for track in self.tracks.values()}
        for path in sorted(local.glob("*.mp3")):
            if mapper.to_plex(path) not in known:
                self.track(self.scanner_albums[folder], path)

    # -- transport ------------------------------------------------------------------------------

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        # Restoring an absent override sends an explicit empty value.
        query = parse_qs(parsed.query, keep_blank_values=True)
        with self.lock:
            self.requests.append((method, path))
            return self._handle(method, path, query, headers)

    def _handle(
        self, method: str, path: str, query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> bytes:
        parts = path.split("/")
        if path == "/":
            return json.dumps({"MediaContainer": {"machineIdentifier": "fake"}}).encode()
        if path == "/library/sections":
            directory = {"key": "1", "type": "artist", "title": "Music", "refreshing": False}
            return json.dumps({"MediaContainer": {"Directory": [directory]}}).encode()
        if path == "/library/sections/1/refresh":
            self._rescan(query.get("path", [None])[0])
            return b""
        if path == "/playlists":
            return self._container([])
        if method == "PUT" and path == "/library/sections/1/all":
            self._edit(query)
            return b""
        if method == "PUT" and path.endswith("/merge"):
            self._merge(parts[3], query["ids"][0].split(","))
            return b""
        if method == "PUT" and (path.endswith("/refresh") or path.endswith("/unmatch")):
            return b""
        assert method == "GET", (method, path)
        if path == "/library/sections/1/all":
            kind = query.get("type", [""])[0]
            if kind == "10":
                wanted = query.get("file", [None])[0]
                title = query.get("title", [None])[0]
                keys = [
                    key
                    for key, track in self.tracks.items()
                    if (wanted is None or track["file"] == wanted)
                    and (title is None or track["title"] == title)
                ]
                return self._container([self._track_item(key) for key in keys])
            if kind == "9":
                keys = sorted(self.albums, key=int, reverse=True)
                if query.get("sort") == ["id:desc"]:
                    keys = keys[:1]
                if "artist.id" in query:
                    artist = query["artist.id"][0]
                    keys = [key for key in keys if self.albums[key]["artist"] == artist]
                return self._container([self._album_item(key) for key in keys], sizes=False)
            assert kind == "8", query
            start = int(headers.get("X-Plex-Container-Start", "0"))
            size = int(headers.get("X-Plex-Container-Size", "50"))
            keys = sorted(self.artists, key=int)[start : start + size]
            return self._container([self._artist_item(key) for key in keys], sizes=False)
        if path.endswith("/children"):
            key = parts[3]
            if key in self.albums:
                tracks = [k for k, track in self.tracks.items() if track["album"] == key]
                return self._container([self._track_item(k) for k in tracks])
            # The artist's "Albums" hub: compilations and live albums are under other hubs.
            self.artist_children_reads.append(key)
            albums = [
                k
                for k, album in self.albums.items()
                if album["artist"] == key and not album["subformat"]
            ]
            return self._container([self._album_item(k) for k in albums])
        if path.endswith("/allLeaves"):
            key = parts[3]
            tracks = [
                k
                for k, track in self.tracks.items()
                if self.albums[track["album"]]["artist"] == key
            ]
            return self._container([self._track_item(k) for k in tracks])
        if path.startswith("/library/metadata/"):
            items: list[dict[str, Any]] = []
            for key in parts[3].split(","):
                if key in self.tracks:
                    items.append(self._track_item(key))
                elif key in self.albums:
                    items.append(self._album_item(key))
                elif key in self.artists:
                    items.append(self._artist_item(key))
            if not items:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            return self._container(items)
        raise AssertionError(path)


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(PlexAlbumSplitRepair, "verify_delays_seconds", (0.0, 0.0))
    # Skip service polling delays without changing the clock shared by other threads.
    monkeypatch.setattr(
        automation_module,
        "time",
        SimpleNamespace(monotonic=time.monotonic, sleep=lambda _seconds: None, time=time.time),
    )


def test_other_threads_keep_the_real_sleep_during_fast_plex_checks() -> None:
    seen: list[object] = []
    thread = threading.Thread(target=lambda: seen.append(time.sleep))
    thread.start()
    thread.join()
    assert seen == [_REAL_SLEEP]


TITLES = ("Carousel", "Strings", "Fentoozler", "Time")


def _service(
    tmp_path: Path, files: dict[str, dict[str, Any]], **settings_update: Any
) -> tuple[AutomationService, Path, SplittingPlex]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    for relative, tags in files.items():
        write_mp3(library / relative, **tags)
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
        }
    )
    plex = SplittingPlex(library)
    settings = service._settings().model_copy(
        update={
            "plex_enabled": True,
            "plex_credential_ref": "keyring:synthetic",
            "plex_library_key": "1",
            "plex_windows_root": str(library),
            "plex_server_root": "/music",
            **settings_update,
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return service, library, plex


def _buddha(*, album_artist: str = "Blink", artist: str = BLINK_182) -> dict[str, dict[str, Any]]:
    return {
        f"Blink 182/Buddha/{artist} - {title}.mp3": {
            "title": title,
            "artist": artist,
            "album_artist": album_artist,
            "track": index,
        }
        for index, title in enumerate(TITLES, start=1)
    }


def _scanner_album(plex: SplittingPlex, library: Path, paths: list[Path]) -> tuple[str, str]:
    """Plex's scanner filed the folder under blink-182's agent-matched "Buddha" (289756)."""

    artist = plex.artist(BLINK_182, guid="plex://artist/5d07bbfc403c6402904a6150", key="97943")
    album = plex.album(
        artist, "Buddha", guid="plex://album/5d07c170403c640290844a4c", year=1994, key="289756"
    )
    for path in paths:
        plex.track(album, path)
    return artist, album


def _sync(service: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
    preview = service.preview_plex_sync(paths)
    return service.execute_plex_sync(
        paths,
        confirmation_id=str(preview["confirmation_id"]),
        allowed_fields={"artist", "album_artist", "album"},
        **kwargs,
    )


# -- the root cause -------------------------------------------------------------------------------


def _production_item(index: int, *, plex_date: str | None) -> dict[str, Any]:
    return {
        "source_path": f"M:/Music/Main Library/Blink 182/Buddha/{index:02d}.mp3",
        "plex_path": f"/music/Main Library/Blink 182/Buddha/{index:02d}.mp3",
        "rating_key": str(289_757 + index),
        "artwork_rating_key": str(289_967 + 2 * index),
        "artist_rating_key": "289966",
        "status": "different",
        "differences": {"date": ("1994-01", plex_date)},
        "effective_expected": {"album_artist": "Blink", "album": "Buddha", "date": "1994-01"},
    }


def test_an_empty_plex_date_no_longer_drops_the_reparented_cohort() -> None:
    """Example: every "Buddha" track reported the empty date of its new container."""

    production = {"items": [_production_item(index, plex_date=None) for index in range(11)]}
    groups = AutomationService._plex_album_consolidation_groups(production)

    assert len(groups) == 1
    assert len(groups[0]["parent_rating_keys"]) == 11
    # A date Plex holds that differs from the tags is still another release.
    conflicting = {"items": [_production_item(index, plex_date="1999-01-01") for index in range(2)]}
    assert AutomationService._plex_album_consolidation_groups(conflicting) == []


def test_reparent_phases_put_one_edit_per_album_artist_first() -> None:
    def item(name: str, album_artist: str, differences: set[str]) -> dict[str, Any]:
        return {
            "name": name,
            "differences": {field: ("x", "y") for field in differences},
            "effective_expected": {"album_artist": album_artist, "album": "A"},
        }

    items = [
        item("a1", "Blink", {"album_artist"}),
        item("a2", "Blink", {"album_artist", "album"}),
        item("t1", "Other", {"title"}),
        item("b1", "Other", {"album"}),
        item("b2", "other", {"album"}),
    ]
    phases = _plex_reparent_phases(items, lambda _item: {"title", "album_artist", "album"})

    assert [[entry["name"] for entry in phase] for phase in phases] == [
        ["a1", "b1"],
        ["a2", "t1", "b2"],
    ]
    # Without a reparenting edit there is nothing to order.
    assert _plex_reparent_phases(items[2:3], lambda _item: {"title"}) == [items[2:3]]


# -- plex.sync ------------------------------------------------------------------------------------


def test_a_sync_that_reparents_one_album_leaves_one_container(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, _buddha())
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths)
    try:
        result = _sync(service, paths)
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
    finally:
        service.close()

    # The fake splits like a real server: one reparenting edit and one new container per track.
    assert len(plex.reparent_edits) == 4 and len(plex.created_albums) == 4
    blink = [key for key, artist in plex.artists.items() if artist["title"] == "Blink"]
    assert len(blink) == 1
    # ... and the sync leaves one album holding all four tracks.
    assert len({plex.album_of(path) for path in paths}) == 1
    assert [key for key, album in plex.albums.items() if album["artist"] == blink[0]] == [
        plex.album_of(paths[0])
    ]
    assert result["status"] == "accepted"
    assert result["album_consolidation_group_count"] == 1
    assert result["album_container_merge_count"] == 3
    assert result["album_consolidation_verified_count"] == 1
    assert result["album_consolidation_checked"] is True
    assert result["album_consolidation_split_count"] == 0
    assert result["album_consolidation_own_split_remaining_count"] == 0
    [merge] = result["album_consolidation_items"]
    assert merge["cause"] == "exact_release_cohort"
    assert merge["outcome"] == "verified"
    assert merge["primary_rating_key"] == plex.created_albums[0]
    assert sorted(merge["duplicate_rating_keys"]) == sorted(plex.created_albums[1:])
    # Journaled before the request, in the 0.7.44 duplicate-album journal.
    [operation] = journal
    assert operation.state == "VERIFIED"
    assert operation.batch_id == result["operation_id"]
    assert operation.document()["origin"] == "plex.sync"
    assert operation.primary_rating_key == plex.created_albums[0]
    assert {item["rating_key"] for item in operation.containers} == set(plex.created_albums)


def test_the_sync_merges_its_own_split_into_the_album_already_in_the_folder(
    tmp_path: Path,
) -> None:
    """Two tracks were filed under "Blink" by an earlier sync; two more follow now."""

    service, library, plex = _service(tmp_path, _buddha())
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths[2:])
    earlier_artist = plex.artist("Blink")
    earlier = plex.album(earlier_artist, "Buddha")
    for path in paths[:2]:
        plex.track(earlier, path)
    try:
        result = _sync(service, paths[2:])
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
    finally:
        service.close()

    assert len(plex.created_albums) == 2
    assert {plex.album_of(path) for path in paths} == {earlier}
    assert result["album_consolidation_verified_count"] == 2
    assert result["album_container_merge_count"] == 2
    assert result["album_consolidation_split_count"] == 1
    causes = [item["cause"] for item in result["album_consolidation_items"]]
    assert causes == ["exact_release_cohort", "same_folder_split"]
    split = result["album_consolidation_items"][1]
    assert split["primary_rating_key"] == earlier
    assert split["folder"] == "/music/Blink 182/Buddha"
    assert {operation.state for operation in journal} == {"VERIFIED"}
    assert {operation.folder for operation in journal} == {None, "/music/Blink 182/Buddha"}


def test_distinct_releases_in_one_folder_are_never_merged(tmp_path: Path) -> None:
    """Two MusicBrainz release groups under one title: the v0.7.44 rules keep them apart."""

    files = _buddha()
    for index, tags in enumerate(files.values()):
        tags["release_group"] = (
            "b9ed79e9-b925-3631-bf80-98258226e5c6"
            if index < 2
            else "0a3b5b6c-1111-4222-8333-944455556666"
        )
    service, library, plex = _service(tmp_path, files)
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths)
    try:
        result = _sync(service, paths)
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
    finally:
        service.close()

    assert len(plex.created_albums) == 4
    assert plex.merges == [] and journal == ()
    assert len({plex.album_of(path) for path in paths}) == 4
    assert result["album_container_merge_count"] == 0
    assert result["album_consolidation_skipped_count"] == 1
    assert "release_group_conflict" in result["album_consolidation_skipped_items"][0]["message"]
    [remaining] = result["album_consolidation_remaining"]
    assert remaining["reason"] == "keep_separate"
    assert "release_group_conflict" in remaining["keep_separate_reasons"]
    assert remaining["own"] is True
    assert result["album_consolidation_own_split_remaining_count"] == 1


def test_a_split_this_sync_did_not_create_is_reported_never_merged(tmp_path: Path) -> None:
    """Two containers of one folder that were there before the sync, holding tracks outside it:
    the sync's own container joins one of them, the other is only reported."""

    service, library, plex = _service(tmp_path, _buddha())
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    blink = plex.artist("Blink")
    first = plex.album(blink, "Buddha")
    second = plex.album(blink, "Buddha")
    plex.track(first, paths[0])
    plex.track(second, paths[1])
    _scanner_album(plex, library, paths[2:3])
    try:
        result = _sync(service, paths[2:3])
    finally:
        service.close()

    # The one reparented track joins the folder's album; the older split stays as it was.
    reparented = plex.created_albums[0]
    assert reparented not in plex.albums
    assert first in plex.albums and second in plex.albums
    [merge] = result["album_consolidation_items"]
    assert merge["cause"] == "same_folder_split"
    assert merge["duplicate_rating_keys"] == [reparented]
    assert merge["primary_rating_key"] in {first, second}
    [remaining] = result["album_consolidation_remaining"]
    assert remaining["reason"] == "not_this_operation"
    assert remaining["own"] is False
    assert result["album_consolidation_own_split_remaining_count"] == 0
    assert all(
        primary == merge["primary_rating_key"] and duplicates == [reparented]
        for primary, duplicates in plex.merges
    )


@pytest.mark.parametrize("compilation", ["the_sync_s_own", "the_album_already_there"])
def test_a_split_of_containers_plex_files_as_compilations_is_found_and_merged(
    tmp_path: Path, compilation: str
) -> None:
    """0.7.69: the split check reads the artist's albums from the library catalog. The artist's
    ``/children`` lists only its "Albums" hub, so a container Plex files as a compilation
    (reparenting containers can be "Compilation") was not seen and
    the split stayed."""

    service, library, plex = _service(tmp_path, _buddha())
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths[2:])
    earlier = plex.album(
        plex.artist("Blink"),
        "Buddha",
        subformat="Compilation" if compilation == "the_album_already_there" else None,
    )
    for path in paths[:2]:
        plex.track(earlier, path)
    if compilation == "the_sync_s_own":
        plex.new_album_subformat = "Compilation"
    try:
        result = _sync(service, paths[2:])
    finally:
        service.close()

    assert len(plex.created_albums) == 2
    assert {plex.album_of(path) for path in paths} == {earlier}
    assert result["album_consolidation_split_count"] == 1
    split = result["album_consolidation_items"][1]
    assert split["cause"] == "same_folder_split" and split["primary_rating_key"] == earlier
    assert result["album_consolidation_own_split_remaining_count"] == 0
    assert plex.artist_children_reads == []


def test_full_auto_lanes_run_the_split_repair_and_combine_it(tmp_path: Path) -> None:
    """Full Auto's automatic lane is execute_plex_sync with per-path fields."""

    service, library, plex = _service(tmp_path, _buddha(), plex_sync_mode="automatic")
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _scanner_album(plex, library, paths)
    fields = {"artist", "album_artist", "album", "title", "date", "artwork"}
    try:
        lane = service._automatic_plex_after_apply(
            paths,
            scan_required=False,
            allowed_fields_by_path={normalize_path(path): set(fields) for path in paths},
        )
    finally:
        service.close()

    assert lane is not None
    assert len(plex.created_albums) == 4
    assert len({plex.album_of(path) for path in paths}) == 1
    assert lane["album_consolidation_verified_count"] == 1
    combined = _combine_plex_lane_results(
        {"post_apply": lane, "other": {**lane, "operation_id": "e" * 32}}
    )
    assert combined is not None
    assert combined["album_consolidation_checked"] is True
    assert combined["album_consolidation_verified_count"] == 2
    assert len(combined["album_consolidation_items"]) == 2
    assert combined["album_container_merge_count"] == 6


# -- the split repair itself ----------------------------------------------------------------------


class _MemoryJournal:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def append(self, *, operation_id: str, event_type: str, **_kwargs: Any) -> None:
        self.events.append((operation_id, event_type))


class _AlbumsClient:
    def __init__(self, albums: dict[str, PlexAlbum], members: dict[str, tuple[PlexTrack, ...]]):
        self.albums = albums
        self.members = members
        self.merged: list[tuple[str, tuple[str, ...]]] = []
        self.unreadable_artists: set[str] = set()

    def list_album_tracks(self, key: str) -> tuple[PlexTrack, ...]:
        return self.members[key]

    def read_albums(self, keys: list[str]) -> tuple[PlexAlbum, ...]:
        return tuple(self.albums[key] for key in keys if key in self.albums)

    def list_albums_of_artist(self, library_key: str, artist: str) -> tuple[PlexAlbum, ...]:
        assert library_key == "1"
        if self.unreadable_artists and artist in self.unreadable_artists:
            raise PlexIntegrationError("Plex did not filter the album listing by artist.")
        return tuple(album for album in self.albums.values() if album.artist_rating_key == artist)

    def merge_metadata_items(self, primary: str, duplicates: tuple[str, ...]) -> None:
        self.merged.append((primary, duplicates))


def _track(key: str, parent: str, name: str) -> PlexTrack:
    return PlexTrack(
        rating_key=key,
        file_path=f"/music/Album/{name}.mp3",
        title=name,
        artist="Artist",
        album="Album",
        date=None,
        has_artwork=False,
        parent_rating_key=parent,
        album_artist="Artist",
        artist_rating_key="7",
    )


def _repair(
    client: _AlbumsClient, journal: _MemoryJournal, *, library_key: str = "1"
) -> PlexAlbumSplitRepair:
    return PlexAlbumSplitRepair(
        client,  # type: ignore[arg-type]
        store=journal,  # type: ignore[arg-type]
        run_mutation=lambda operation, *args: operation(*args),
        auditor=PlexAlbumDuplicateAuditor(
            client,  # type: ignore[arg-type]
            library_key="1",
            mapper=None,
            session_factory=None,
        ),
        library_key=library_key,
        origin="plex.sync",
        batch_id="a" * 32,
        sleep=lambda _seconds: None,
    )


def test_different_agent_releases_are_never_merged_even_as_an_exact_cohort() -> None:
    albums = {
        key: PlexAlbum(
            rating_key=key,
            title="Album",
            artist_rating_key="7",
            artist_title="Artist",
            guid=f"plex://album/{key}",
        )
        for key in ("101", "102")
    }
    members = {"101": (_track("1", "101", "a"),), "102": (_track("2", "102", "b"),)}
    client = _AlbumsClient(albums, members)
    journal = _MemoryJournal()

    result = _repair(client, journal).exact_cohort(
        artist_rating_key="7",
        parents=("101", "102"),
        expected_tracks={"1", "2"},
        expected_paths={"/music/album/a.mp3", "/music/album/b.mp3"},
        path_key=lambda value: value.casefold(),
    )

    assert result == {
        "status": "skipped",
        "reason": "keep_separate",
        "keep_separate_reasons": ["different_agent_releases"],
    }
    assert client.merged == [] and journal.events == []


def test_only_containers_proven_to_be_the_operations_own_are_merged() -> None:
    """Agent matches, containers older than the start and foreign tracks stay put."""

    def album(key: str, guid: str | None = None) -> PlexAlbum:
        return PlexAlbum(
            rating_key=key, title="Album", artist_rating_key="7", artist_title="Artist", guid=guid
        )

    albums = {"90": album("90"), "150": album("150"), "151": album("151")}
    members = {
        "90": (_track("1", "90", "a"),),
        "150": (_track("2", "150", "b"),),
        "151": (_track("3", "151", "c"), _track("9", "151", "foreign")),
    }
    albums |= {"95": album("95"), "152": album("152"), "153": album("153", "plex://album/x")}
    members |= {
        "95": (_track("4", "95", "d"),),
        "152": (_track("5", "152", "e"),),
        "153": (_track("6", "153", "f"),),
    }
    client = _AlbumsClient(albums, members)
    journal = _MemoryJournal()
    tracks = [
        SplitTrack(key, parent, "7", f"/music/Album/{name}.mp3", name, "Artist", "Album", None)
        for key, parent, name in (
            ("2", "150", "b"),
            ("3", "151", "c"),
            ("4", "95", "d"),
            ("5", "152", "e"),
            ("6", "153", "f"),
        )
    ]

    report = _repair(client, journal).same_folder_splits(
        tracks,
        reparented={"2", "3", "4", "5", "6"},
        pre_edit_parents={"152"},
        watermark="100",
        merge=True,
    )

    # Only 150 is the operation's own: created after the start (above 100), holding only a
    # track it reparented, not the album of a track before the edits, not an agent match.
    [outcome] = report["merged"]
    # The primary is chosen as the v0.7.44 rules choose it: the agent match first.
    assert client.merged == [("153", ("150",))]
    assert outcome["primary_rating_key"] == "153" and outcome["duplicate_rating_keys"] == ["150"]
    assert [event for _operation, event in journal.events] == ["STARTED", "MERGED", "VERIFIED"] or [
        event for _operation, event in journal.events
    ] == ["STARTED", "MERGED", "UNVERIFIED"]
    [remaining] = report["remaining"]
    assert remaining["reason"] == "not_this_operation"
    assert remaining["rating_keys"] == ["90", "95", "151", "152"]
    reasons = {item["rating_key"]: item["not_artifact_reason"] for item in remaining["containers"]}
    assert reasons == {
        "90": "holds_other_tracks",
        "95": "created_before_the_operation",
        "150": None,
        "151": "holds_other_tracks",
        "152": "existed_before_the_edits",
        "153": "agent_match",
    }

    # Without the start, the unification's check proves nothing and merges nothing.
    unproven = _repair(_AlbumsClient(albums, members), _MemoryJournal()).same_folder_splits(
        tracks,
        reparented={"1", "2", "3", "9"},
        pre_edit_parents=set(),
        watermark=None,
        require_watermark=True,
    )
    assert unproven["merged"] == []
    assert unproven["remaining"][0]["reason"] == "start_unknown"


def test_an_artist_listing_plex_does_not_return_is_reported_not_passed_as_no_split() -> None:
    """0.7.69: the catalog listing fails closed (an album of another artist, no answer); the
    cohort is reported as not checked instead of looking like a folder without a split."""

    albums = {
        key: PlexAlbum(rating_key=key, title="Album", artist_rating_key="7", artist_title="Artist")
        for key in ("150", "151")
    }
    members = {"150": (_track("2", "150", "b"),), "151": (_track("3", "151", "c"),)}
    tracks = [
        SplitTrack(key, parent, "7", f"/music/Album/{name}.mp3", name, "Artist", "Album", None)
        for key, parent, name in (("2", "150", "b"), ("3", "151", "c"))
    ]
    client = _AlbumsClient(albums, members)
    client.unreadable_artists.add("7")
    journal = _MemoryJournal()

    def check(repair: PlexAlbumSplitRepair) -> dict[str, Any]:
        return repair.same_folder_splits(
            tracks, reparented={"2", "3"}, pre_edit_parents=set(), watermark="100"
        )

    report = check(_repair(client, journal))

    assert client.merged == [] and journal.events == []
    assert report["checked"] is True and report["split_count"] == 0
    [remaining] = report["remaining"]
    assert remaining["reason"] == "albums_unreadable" and remaining["own"] is False
    assert remaining["folder"] == "/music/Album" and remaining["containers"] == []
    assert summarize([], report)["album_consolidation_remaining_count"] == 1
    # Without the library whose catalog lists the albums the check does not claim to have run.
    client.unreadable_artists.clear()
    assert check(_repair(client, journal, library_key=""))["checked"] is False
    assert client.merged == []
    # Readable: the same cohort is a split of the operation's own, and merged.
    merged = check(_repair(client, journal))
    assert merged["split_count"] == 1 and client.merged == [("150", ("151",))]


# -- library.artist_names.unify -------------------------------------------------------------------


def _unify_library(tmp_path: Path) -> tuple[AutomationService, Path, SplittingPlex, list[Path]]:
    """Three "Buddha" files tagged album artist "Blink" and one tagged "blink-182", all with the
    track artist "Blink 182"; Plex filed the folder under blink-182's agent-matched album."""

    files = {
        f"Blink 182/Buddha/Blink 182 - {title}.mp3": {
            "title": title,
            "artist": "Blink 182",
            "album_artist": "Blink" if index < 3 else BLINK_182,
            "track": index + 1,
        }
        for index, title in enumerate(TITLES)
    }
    service, library, plex = _service(tmp_path, files)
    paths = sorted((library / "Blink 182/Buddha").glob("*.mp3"))
    _artist, album = _scanner_album(plex, library, paths)
    plex.scanner_albums["/music/Blink 182/Buddha"] = album
    return service, library, plex, paths


def _unify(service: AutomationService, **options: Any) -> dict[str, Any]:
    preview = service.preview_artist_name_unify(identity_ids=["k:blink182"], **options)
    assert preview["file_count"] == 4 and preview["rename_count"] == 4
    assert preview["merge_album_splits"] is options.get("merge_album_splits", True)
    return service.execute_artist_name_unify(
        confirmation_id=preview["confirmation_id"], identity_ids=["k:blink182"], **options
    )


def _written(library: Path) -> list[Path]:
    return sorted((library / "Blink 182/Buddha").glob(f"{BLINK_182} - *.mp3"))


def test_unify_runs_the_split_repair_and_reports_it(tmp_path: Path) -> None:
    service, library, plex, _paths = _unify_library(tmp_path)
    try:
        result = _unify(service)
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
        events = service.artist_name_journal(kinds=["unify"])
    finally:
        service.close()

    written = _written(library)
    blink = [path for path in written if ID3(path)["TPE2"].text[0] == "Blink"]
    assert len(written) == 4 and len(blink) == 3
    # The sync reparented the three "Blink" tracks (three new containers) and merged them.
    assert len(plex.created_albums) == 3
    assert len({plex.album_of(path) for path in blink}) == 1
    sync = result["plex_sync"]
    assert sync["album_consolidation_verified_count"] == 1
    assert sync["album_container_merge_count"] == 2
    assert sync["album_consolidation_items"][0]["outcome"] == "verified"
    [operation] = journal
    assert operation.document()["origin"] == "plex.sync"
    # The unification's own check finds no split left, and names the folder whose album-artist
    # tags file it under two Plex artists ("Blink" and "blink-182").
    splits = result["plex_album_splits"]
    assert splits["status"] == "checked" and splits["merge_requested"] is True
    assert splits["album_consolidation_split_count"] == 0
    assert splits["album_consolidation_items"] == []
    [cross] = splits["album_consolidation_cross_artist"]
    assert cross["folder"] == "/music/Blink 182/Buddha"
    tags = sorted(tuple(item["album_artist_tags"].items()) for item in cross["artists"])
    assert tags == sorted([(("Blink", 3),), ((BLINK_182, 1),)])
    assert result["status"] == "completed"
    completed = events["items"][0]["details"]
    assert completed["plex_album_splits"]["status"] == "checked"


def _no_sync_merge(service: AutomationService) -> None:
    """A sync that cannot merge (an older version, or a merge Plex refused)."""

    service._consolidate_plex_album_parents = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (0, 0, 0, [], [])
    )
    service._repair_plex_album_splits = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: {"checked": True, "merged": [], "remaining": []}
    )


def test_unify_merges_its_own_split_when_the_sync_did_not(tmp_path: Path) -> None:
    service, library, plex, _paths = _unify_library(tmp_path)
    _no_sync_merge(service)
    try:
        result = _unify(service)
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
    finally:
        service.close()

    blink = [path for path in _written(library) if ID3(path)["TPE2"].text[0] == "Blink"]
    assert len(plex.created_albums) == 3
    assert len({plex.album_of(path) for path in blink}) == 1
    assert result["plex_sync"]["album_container_merge_count"] == 0
    splits = result["plex_album_splits"]
    assert splits["album_consolidation_split_count"] == 1
    assert splits["album_consolidation_verified_count"] == 1
    [merge] = splits["album_consolidation_items"]
    assert merge["cause"] == "same_folder_split"
    assert sorted([merge["primary_rating_key"], *merge["duplicate_rating_keys"]]) == sorted(
        plex.created_albums
    )
    [operation] = journal
    assert operation.document()["origin"] == "library.artist_names.unify"
    assert operation.batch_id == result["operation_id"]
    assert result["status"] == "completed"


def test_unify_only_reports_its_split_when_merging_is_not_requested(tmp_path: Path) -> None:
    service, library, plex, _paths = _unify_library(tmp_path)
    _no_sync_merge(service)
    try:
        result = _unify(service, merge_album_splits=False)
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent()
    finally:
        service.close()

    blink = [path for path in _written(library) if ID3(path)["TPE2"].text[0] == "Blink"]
    assert len({plex.album_of(path) for path in blink}) == 3
    assert journal == () and not any(path.endswith("/merge") for _m, path in plex.writes())
    splits = result["plex_album_splits"]
    assert splits["merge_requested"] is False
    [remaining] = splits["album_consolidation_remaining"]
    assert remaining["reason"] == "merge_disabled" and remaining["own"] is True
    assert {container["artifact"] for container in remaining["containers"]} == {True}
    assert result["status"] == "attention"


# -- interfaces -----------------------------------------------------------------------------------


@pytest.mark.allow_loopback
def test_merge_album_splits_reaches_the_service_through_every_interface() -> None:
    import asyncio
    from unittest.mock import Mock

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service = Mock(spec=AutomationService)
    service.preview_artist_name_unify.return_value = {"confirmation_id": "c"}
    service.execute_artist_name_unify.return_value = {"status": "completed"}
    body = {"identity_ids": ["k:blink182"], "merge_album_splits": False}
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        headers = {"Authorization": "Bearer test-token"}
        preview = client.post("/v1/library/artist-names/unify/preview", json=body, headers=headers)
        execute = client.post(
            "/v1/library/artist-names/unify/execute",
            json={**body, "confirmation_id": "c"},
            headers=headers,
        )
    assert preview.status_code == execute.status_code == 200
    assert service.preview_artist_name_unify.call_args.kwargs["merge_album_splits"] is False
    assert service.execute_artist_name_unify.call_args.kwargs["merge_album_splits"] is False

    mcp_service = Mock(spec=AutomationService)
    mcp_service.execute_artist_name_unify.return_value = {"status": "completed"}

    async def call() -> None:
        async with Client(create_mcp_server(mcp_service)) as client:
            result = await client.call_tool(
                "library_artist_names_unify_execute", {**body, "confirmation_id": "c"}
            )
            assert result.is_error is False

    asyncio.run(call())
    assert mcp_service.execute_artist_name_unify.call_args.kwargs["merge_album_splits"] is False

    # The CLI's ``automation call`` goes through the service's generic dispatch.
    dispatched = Mock(spec=AutomationService)
    dispatched.writer_readiness = None
    dispatched.execute_artist_name_unify.return_value = {"status": "completed"}
    AutomationService.invoke(
        dispatched,
        "library.artist_names.unify.execute",
        {**body, "confirmation_id": "c"},
    )
    assert dispatched.execute_artist_name_unify.call_args.kwargs["merge_album_splits"] is False


def test_the_start_watermark_is_one_read_of_the_newest_album() -> None:
    seen: list[tuple[str, str, Mapping[str, str]]] = []

    def transport(method: str, url: str, headers: Mapping[str, str], _t: float, _m: int) -> bytes:
        seen.append((method, url, headers))
        metadata = [{"ratingKey": "289995", "type": "album"}] if "type=9" in url else []
        return json.dumps({"MediaContainer": {"Metadata": metadata}}).encode()

    client = PlexClient("http://127.0.0.1:32400", transport=transport)

    assert client.latest_album_rating_key("1") == "289995"
    [(method, url, headers)] = seen
    query = parse_qs(urlparse(url).query)
    assert method == "GET" and urlparse(url).path == "/library/sections/1/all"
    assert query["type"] == ["9"] and query["sort"] == ["id:desc"]
    assert headers["X-Plex-Container-Size"] == "1"

    def empty(method: str, url: str, headers: Mapping[str, str], _t: float, _m: int) -> bytes:
        return json.dumps({"MediaContainer": {}}).encode()

    assert (
        PlexClient("http://127.0.0.1:32400", transport=empty).latest_album_rating_key("1") is None
    )

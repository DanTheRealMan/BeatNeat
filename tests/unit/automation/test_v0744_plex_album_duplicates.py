"""v0.7.44: duplicate Plex albums - audit, consolidation preview/execute, journal.

The problem: "Plex has many artists which have the same album listed more than once." The Plex
server here is a synthetic in-process fake that pages ``type=9`` album lists, lists an artist's
albums and an album's tracks, reads albums by key, and merges albums (moving the duplicates'
tracks to the primary and deleting the duplicates) or, on request, ignores or refuses a merge.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2, TXXX

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
)
from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

REVOLVER_GUID = "plex://album/5d07c170403c6402908456a7"
QUEEN_1981 = "plex://album/5d07c17a403c64029084aaaa"
QUEEN_2004 = "plex://album/5d07c288403c64029084bbbb"
RG_REVOLVER = "72d15666-99a7-321e-b1f3-a3f8c09dff9f"


def write_track(
    path: Path,
    *,
    album: str,
    album_artist: str,
    title: str,
    year: str = "1966",
    release_group: str | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[album_artist]))
    tags.add(TPE2(encoding=3, text=[album_artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TDRC(encoding=3, text=[year]))
    if release_group is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=[release_group]))
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release_group[::-1]]))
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


class FakeAlbumPlex:
    """Albums, tracks and merges of a synthetic Plex music library (section 1)."""

    def __init__(self) -> None:
        self.albums: dict[str, dict[str, Any]] = {}
        self.tracks: dict[str, dict[str, str]] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.merges: list[tuple[str, list[str]]] = []
        self.merge_mode = "merge"

    def album(
        self,
        key: str,
        artist: str,
        artist_title: str,
        title: str,
        *,
        year: int | None = None,
        guid: str | None = None,
        view_count: int | None = None,
        user_rating: float | None = None,
    ) -> None:
        self.albums[key] = {
            "ratingKey": key,
            "parentRatingKey": artist,
            "parentTitle": artist_title,
            "title": title,
            "year": year,
            "guid": guid or f"local://{key}",
            "addedAt": 1_700_000_000 + int(key),
            "viewCount": view_count,
            "userRating": user_rating,
            "type": "album",
        }

    def track(self, key: str, album: str, file: str) -> None:
        self.tracks[key] = {"album": album, "file": file}

    def _album_item(self, key: str) -> dict[str, Any]:
        return {name: value for name, value in self.albums[key].items() if value is not None}

    def _track_item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        album = self.albums[track["album"]]
        return {
            "ratingKey": key,
            "parentRatingKey": track["album"],
            "grandparentRatingKey": album["parentRatingKey"],
            "title": PurePosixPath(track["file"]).stem,
            "index": 3,
            "duration": 187000,
            "parentTitle": album["title"],
            "grandparentTitle": album["parentTitle"],
            "Media": [{"Part": [{"file": track["file"]}]}],
        }

    @staticmethod
    def _container(items: list[dict[str, Any]], *, sizes: bool = True) -> bytes:
        container: dict[str, Any] = {"Metadata": items}
        if sizes:
            container |= {"offset": 0, "size": len(items), "totalSize": len(items)}
        return json.dumps({"MediaContainer": container}).encode()

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        query = parse_qs(parsed.query)
        self.requests.append((method, path, dict(headers)))
        if method == "PUT" and path.endswith("/merge"):
            primary = path.split("/")[3]
            duplicates = query["ids"][0].split(",")
            self.merges.append((primary, duplicates))
            if self.merge_mode == "refuse":
                raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
            if self.merge_mode in {"merge", "rename"}:
                for track in self.tracks.values():
                    if track["album"] in duplicates:
                        track["album"] = primary
                for duplicate in duplicates:
                    self.albums.pop(duplicate, None)
            if self.merge_mode == "rename":
                self.albums[primary]["title"] = "Revolver (Merged)"
            return b""
        assert method == "GET", (method, path)
        if path == "/library/sections/1/all":
            assert query["type"] == ["9"]
            if "artist.id" in query:
                # 0.7.58: the section listing filtered by artist (the catalog's albums of it).
                artist = query["artist.id"][0]
                keys = [
                    k
                    for k in sorted(self.albums, key=int)
                    if self.albums[k]["parentRatingKey"] == artist
                ]
                return self._container([self._album_item(key) for key in keys], sizes=False)
            start = int(headers["X-Plex-Container-Start"])
            size = int(headers["X-Plex-Container-Size"])
            keys = sorted(self.albums, key=int)[start : start + size]
            # PMS drops the size attributes when includeFields restricts the fields.
            return self._container([self._album_item(key) for key in keys], sizes=False)
        parts = path.split("/")
        if path.endswith("/children"):
            key = parts[3]
            if key in self.albums:
                keys = [k for k, track in self.tracks.items() if track["album"] == key]
                return self._container([self._track_item(k) for k in keys])
            albums = [k for k, album in self.albums.items() if album["parentRatingKey"] == key]
            if not albums:
                raise PlexIntegrationError("Plex rejected the request with HTTP 400.")
            return self._container([self._album_item(k) for k in albums])
        if path.startswith("/library/metadata/"):
            found = [key for key in parts[3].split(",") if key in self.albums]
            if not found:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            return self._container([self._album_item(key) for key in found])
        raise AssertionError(path)

    def writes(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path, _headers in self.requests if method != "GET"]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_album_catalog_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0, 0.0))


def _library(tmp_path: Path) -> tuple[AutomationService, FakeAlbumPlex, Path]:
    """The Beatles "Revolver" in three containers (one a stray outside the inventory), Queen
    "Greatest Hits" matched to two releases, DJ Skribble "Essential Dance 2000" twice in one
    folder, a Various Artists "Greatest Hits" twice, and the single "Help!"."""

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    plex = FakeAlbumPlex()
    plex.album("201", "100", "The Beatles", "Revolver", year=1966, guid=REVOLVER_GUID)
    plex.album("202", "100", "The Beatles", "Revolver", year=1966, guid=REVOLVER_GUID, view_count=7)
    plex.album("203", "100", "The Beatles", "Revolver", year=None, user_rating=8.0)
    plex.album("221", "100", "The Beatles", "Help!", year=1965)
    plex.album("211", "110", "Queen", "Greatest Hits", year=1981, guid=QUEEN_1981)
    plex.album("212", "110", "Queen", "Greatest Hits", year=1981, guid=QUEEN_2004)
    plex.album("301", "300", "DJ Skribble", "Essential Dance 2000")
    plex.album("302", "300", "DJ Skribble", "Essential Dance 2000")
    plex.album("401", "400", "Various Artists", "Greatest Hits")
    plex.album("402", "400", "Various Artists", "Greatest Hits")
    files = {
        "1": ("201", "Main Library/Beatles/Revolver/01 Taxman.mp3", "The Beatles"),
        "2": ("201", "Main Library/Beatles/Revolver/02 Eleanor Rigby.mp3", "The Beatles"),
        "3": ("201", "Main Library/Beatles/Revolver/03 I'm Only Sleeping.mp3", "The Beatles"),
        "4": ("202", "Collection/Beatles, The/Revolver/Taxman.mp3", "Beatles, The"),
        "5": ("202", "Collection/Beatles, The/Revolver/Doctor Robert.mp3", "Beatles, The"),
        "7": ("221", "Main Library/Beatles/Help!/01 Help!.mp3", "The Beatles"),
        "8": ("211", "Queen/GH 1981/01 Bohemian Rhapsody.mp3", "Queen"),
        "9": ("212", "Queen/GH 2004/01 Bohemian Rhapsody.mp3", "Queen"),
        "10": ("301", "Club Style/DJ Skribble - Everybody.mp3", "DJ Skribble"),
        "11": ("302", "Club Style/DJ Skribble - Wanna Be.mp3", "DJ Skribble"),
        "12": ("401", "Hits A/01 One.mp3", "Various Artists"),
        "13": ("402", "Hits B/01 Two.mp3", "Various Artists"),
    }
    for key, (album, relative, album_artist) in files.items():
        title = str(plex.albums[album]["title"])
        write_track(
            library / relative,
            album=title,
            album_artist=album_artist,
            title=PurePosixPath(relative).stem,
            release_group=RG_REVOLVER if title == "Revolver" else None,
        )
        plex.track(key, album, "/music/" + relative)
    service.add_root(library)
    service.scan(roots=[library])
    # The stray "Revolver" copy arrived after the last scan: no inventory row, tags read.
    write_track(
        library / "iPod/Revolver/Taxman.mp3",
        album="Revolver",
        album_artist="The Beatles",
        title="Taxman",
        year="2009",
        release_group=RG_REVOLVER,
    )
    plex.track("6", "203", "/music/iPod/Revolver/Taxman.mp3")
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return service, plex, library


def _by_title(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f"{item['artist']['title']}/{item['title']}": item for item in items}


def test_the_client_pages_albums_until_a_short_page() -> None:
    plex = FakeAlbumPlex()
    for key in range(1, 6):
        plex.album(str(key), "9", "Artist", f"Album {key}")
    client = PlexClient("http://127.0.0.1:32400", transport=plex)

    albums = client.list_albums("1", page_size=2)

    assert [album.rating_key for album in albums] == ["1", "2", "3", "4", "5"]
    starts = [headers["X-Plex-Container-Start"] for _m, _p, headers in plex.requests]
    assert starts == ["0", "2", "4"]
    four = FakeAlbumPlex()
    for key in range(1, 5):
        four.album(str(key), "9", "Artist", f"Album {key}")
    assert (
        len(PlexClient("http://127.0.0.1:32400", transport=four).list_albums("1", page_size=2)) == 4
    )
    assert len(four.requests) == 3  # the empty third page ends the listing

    class Repeating(FakeAlbumPlex):
        def __call__(
            self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
        ) -> bytes:
            return super().__call__(method, url, {**headers, "X-Plex-Container-Start": "0"}, _t, _m)

    repeating = Repeating()
    for key in range(1, 5):
        repeating.album(str(key), "9", "Artist", f"Album {key}")
    with pytest.raises(PlexIntegrationError, match="repeated"):
        PlexClient("http://127.0.0.1:32400", transport=repeating).list_albums("1", page_size=2)
    with pytest.raises(ValueError, match="between 1 and 1000"):
        client.list_albums_page("1", offset=0, size=5_000)


def test_audit_groups_pages_and_explains_each_group(tmp_path: Path) -> None:
    service, plex, library = _library(tmp_path)

    first = service.audit_plex_album_duplicates(limit=2)
    second = service.audit_plex_album_duplicates(limit=2, offset=2)

    assert first["albums_total"] == 10 and first["total"] == 4
    assert first["catalog"]["groups"] == 4 and first["catalog"]["extra_containers"] == 5
    assert (first["count"], first["next_offset"], second["count"], second["next_offset"]) == (
        2,
        2,
        2,
        None,
    )
    assert second["performance"]["catalog_cached"] is True
    album_pages = [path for _m, path, _h in plex.requests if path == "/library/sections/1/all"]
    assert len(album_pages) == 1  # the second page reused the catalog
    assert plex.writes() == [] and first["read_only"] is True
    items = _by_title([*first["items"], *second["items"]])
    assert set(items) == {
        "DJ Skribble/Essential Dance 2000",
        "Queen/Greatest Hits",
        "The Beatles/Revolver",
        "Various Artists/Greatest Hits",
    }
    revolver = items["The Beatles/Revolver"]
    assert revolver["group_id"] == "100:revolver"
    for copy in revolver["containers"]:
        assert len(copy["songs"]) == copy["track_count"]
        assert all(
            song["title"] and song["number"] == 3 and song["duration_ms"] == 187000
            for song in copy["songs"]
        )
    assert (revolver["status"], revolver["primary_rating_key"]) == ("consolidate", "201")
    assert revolver["duplicate_rating_keys"] == ["202", "203"]
    assert revolver["agent_identity"] == "agent_match_with_unmatched"
    assert revolver["cause"] == "album_artist_tag_differs"
    assert "year_missing" in revolver["causes"]
    assert revolver["tag_sources"] == {
        "inventory": 5,
        "tags": 1,
        "unknown": 0,
        "musicbrainz_read": 6,
    }
    containers = {item["rating_key"]: item for item in revolver["containers"]}
    assert containers["201"]["role"] == "primary" and containers["201"]["track_count"] == 3
    assert containers["201"]["folders"] == [str(library / "Main Library" / "Beatles" / "Revolver")]
    assert containers["202"]["formats"] == {"mp3": 2}
    assert containers["203"]["user_rating"] == 8.0
    disagreements = revolver["tag_disagreements"]
    assert disagreements["fields"]["album_artist"]["target"] == "The Beatles"
    assert disagreements["fields"]["album_artist"]["files_to_change"] == 2
    assert disagreements["fields"]["year"]["values"] == [
        {"value": "1966", "count": 5},
        {"value": "2009", "count": 1},
    ]
    assert disagreements["plan"]["write_media"] is False
    queen = items["Queen/Greatest Hits"]
    assert queen["status"] == "keep_separate"
    assert queen["keep_separate_reasons"] == ["different_agent_releases"]
    assert queen["keep_separate_messages"][0]["message"].startswith("Plex matched")
    skribble = items["DJ Skribble/Essential Dance 2000"]
    assert (skribble["cause"], skribble["status"]) == ("no_visible_difference", "consolidate")
    various = items["Various Artists/Greatest Hits"]
    assert various["keep_separate_reasons"] == ["various_artists_unproven"]
    assert first["next_action"] == "plex.album_duplicates.consolidate.preview"
    assert first["undo"]["available"] is False


def test_audit_filters_without_details_and_caps_tag_reads(tmp_path: Path) -> None:
    service, _plex, _library_root = _library(tmp_path)

    quick = service.audit_plex_album_duplicates(details=False, status="keep_separate")
    beatles = service.audit_plex_album_duplicates(artists=["Beatles, The"], max_tag_reads=0)
    by_key = service.audit_plex_album_duplicates(artist_rating_keys=["300"])

    assert {item["group_id"] for item in quick["items"]} == {"110:greatesthits", "400:greatesthits"}
    assert all(item["details"] is False for item in quick["items"])
    assert quick["filter"]["status_basis"] == "catalog"
    assert [item["group_id"] for item in beatles["items"]] == ["100:revolver"]
    sources = beatles["items"][0]["tag_sources"]
    assert (sources["tags"], sources["unknown"], sources["musicbrainz_read"]) == (0, 1, 0)
    assert beatles["tag_reads"] == {"limit": 0, "used": 0, "refused": 7, "capped": True}
    assert [item["group_id"] for item in by_key["items"]] == ["300:essentialdance2000"]
    with pytest.raises(ValueError, match="status"):
        service.audit_plex_album_duplicates(status="merged")
    with pytest.raises(ValueError, match="1-500"):
        service.audit_plex_album_duplicates(limit=501)
    with pytest.raises(ValueError, match="digits"):
        service.audit_plex_album_duplicates(artist_rating_keys=["x"])


def test_a_report_streams_every_group_to_a_file_under_the_data_folder(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)

    result = service.audit_plex_album_duplicates(report=True, limit=1)

    report = result["report"]
    path = Path(report["path"])
    assert path.parent == service.paths.data_dir / "reports" and path.suffix == ".jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["kind"] for line in lines] == [
        "header",
        "group",
        "group",
        "group",
        "group",
        "summary",
    ]
    assert lines[-1]["summary"]["status_counts"] == {"consolidate": 2, "keep_separate": 2}
    assert report["groups_written"] == 4 and report["summary"]["duplicates_to_merge"] == 3
    assert result["count"] == 1 and result["next_offset"] is None
    assert plex.writes() == []


def test_preview_binds_groups_and_refuses_keep_separate_ones(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)

    preview = service.preview_plex_album_consolidation(
        ["100:revolver", "110:greatesthits", "300:essentialdance2000", "100:help", "999:x"]
    )

    assert preview["group_count"] == 2 and preview["duplicate_count"] == 3
    assert preview["track_count"] == 8
    groups = {group["group_id"]: group for group in preview["groups"]}
    revolver = groups["100:revolver"]
    assert revolver["primary"]["rating_key"] == "201"
    assert [item["rating_key"] for item in revolver["duplicates"]] == ["202", "203"]
    assert revolver["primary"]["track_rating_keys"] == ["1", "2", "3"]
    assert revolver["album_level_user_data_not_carried_over"] == [
        {"rating_key": "202", "view_count": 7, "user_rating": None, "added_at": 1_700_000_202},
        {"rating_key": "203", "view_count": None, "user_rating": 8.0, "added_at": 1_700_000_203},
    ]
    refused = {item["group_id"]: item for item in preview["refused"]}
    assert refused["110:greatesthits"]["keep_separate_reasons"] == ["different_agent_releases"]
    assert refused["100:help"]["reason"] == "not_a_duplicate_group"
    # 0.7.58: the artist's albums come from the section listing filtered by artist, which is
    # empty for an artist Plex does not know (its /children listing answered HTTP 400).
    assert refused["999:x"]["reason"] == "not_a_duplicate_group"
    assert preview["undo"]["available"] is False and "split" in preview["undo"]["note"]
    assert "tracks" in preview["plex_effects"] and preview["media_files_changed"] is False
    assert len(str(preview["confirmation_id"])) == 64
    assert plex.writes() == []
    with pytest.raises(ValueError, match="distinct group ids"):
        service.preview_plex_album_consolidation(["100:revolver", "100:revolver"])
    with pytest.raises(ValueError, match="Invalid duplicate-album group id"):
        service.preview_plex_album_consolidation(["revolver"])


def test_execute_merges_verifies_and_journals_each_group(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    ids = ["100:revolver", "300:essentialdance2000"]
    preview = service.preview_plex_album_consolidation(ids)
    progress: list[tuple[int, int, str]] = []

    result = service.execute_plex_album_consolidation(
        ids,
        confirmation_id=str(preview["confirmation_id"]),
        progress=lambda done, total, text: progress.append((done, total, text)),
    )

    assert plex.merges == [("201", ["202", "203"]), ("301", ["302"])]
    assert plex.writes() == [
        ("PUT", "/library/metadata/201/merge"),
        ("PUT", "/library/metadata/301/merge"),
    ]
    assert result["status"] == "completed" and result["verified_count"] == 2
    outcome = result["groups"][0]
    assert outcome["outcome"] == "verified"
    assert outcome["verification"]["one_container_remains"] is True
    assert outcome["verification"]["track_count"] == 6
    assert {key for key, track in plex.tracks.items() if track["album"] == "201"} == {
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
    }
    assert progress[-1][:2] == (2, 2)
    store = PlexAlbumMergeEventStore(service.session_factory)
    events = store.events(outcome["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "MERGED", "VERIFIED"]
    started = events[0].details
    assert started["primary_rating_key"] == "201" and started["duplicate_rating_keys"] == [
        "202",
        "203",
    ]
    assert {item["rating_key"]: item["track_rating_keys"] for item in started["containers"]} == {
        "201": ["1", "2", "3"],
        "202": ["4", "5"],
        "203": ["6"],
    }
    journal = service.plex_album_merge_journal()
    assert journal["count"] == 2 and journal["interrupted_operation_ids"] == []
    assert journal["items"][1]["state"] == "VERIFIED"
    assert journal["items"][1]["undo_available"] is False
    activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=10)
    assert {event.event_type for event in activity} >= {"STARTED", "COMPLETED"}
    after = service.audit_plex_album_duplicates()
    assert {item["group_id"] for item in after["items"]} == {
        "110:greatesthits",
        "400:greatesthits",
    }
    assert result["media_files_changed"] is False and result["undo"]["available"] is False


def test_a_song_changed_since_the_comparison_stops_the_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _ = _library(tmp_path)
    preview = service.preview_plex_album_consolidation(["100:revolver"])
    read = plex._track_item
    monkeypatch.setattr(plex, "_track_item", lambda key: {**read(key), "title": "Different"})
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_album_consolidation(
            ["100:revolver"], confirmation_id=preview["confirmation_id"]
        )
    assert not plex.writes()


def test_execute_refuses_any_change_since_the_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, library = _library(tmp_path)
    preview = service.preview_plex_album_consolidation(["100:revolver"])
    # Plex scanned another copy of a track into a duplicate container.
    write_track(
        library / "Collection/Beatles, The/Revolver/Yellow Submarine.mp3",
        album="Revolver",
        album_artist="Beatles, The",
        title="Yellow Submarine",
        release_group=RG_REVOLVER,
    )
    plex.track("14", "202", "/music/Collection/Beatles, The/Revolver/Yellow Submarine.mp3")

    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_album_consolidation(
            ["100:revolver"], confirmation_id=str(preview["confirmation_id"])
        )
    assert plex.writes() == []
    assert PlexAlbumMergeEventStore(service.session_factory).list_recent() == ()


def test_keep_separate_groups_are_never_merged(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_album_consolidation(["110:greatesthits", "400:greatesthits"])

    assert preview["confirmation_id"] is None and preview["group_count"] == 0
    assert preview["refused_count"] == 2
    with pytest.raises(ValueError, match="No selected group can be consolidated"):
        service.execute_plex_album_consolidation(["110:greatesthits"], confirmation_id="x" * 64)
    assert plex.writes() == []


@pytest.mark.parametrize(
    ("mode", "outcome", "events", "finding"),
    [
        ("ignore", "unverified", ["STARTED", "MERGED", "UNVERIFIED"], "one_container_remains"),
        ("rename", "unverified", ["STARTED", "MERGED", "UNVERIFIED"], "title_unchanged"),
        ("refuse", "failed", ["STARTED", "FAILED"], None),
    ],
)
def test_a_merge_plex_ignores_changes_or_refuses_is_reported_and_journaled(
    tmp_path: Path, mode: str, outcome: str, events: list[str], finding: str | None
) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_album_consolidation(["100:revolver"])
    plex.merge_mode = mode

    result = service.execute_plex_album_consolidation(
        ["100:revolver"], confirmation_id=str(preview["confirmation_id"])
    )

    group = result["groups"][0]
    assert result["status"] == "attention" and group["outcome"] == outcome
    stored = PlexAlbumMergeEventStore(service.session_factory).events(group["operation_id"])
    assert [event.event_type for event in stored] == events
    if finding is not None:
        assert group["verification"][finding] is False
        assert stored[-1].details["verification"][finding] is False
    else:
        assert "HTTP 500" in group["message"]


def test_invoke_and_the_capability_catalog(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}

    audit = service.invoke("plex.album_duplicates.audit", {"artists": ["DJ Skribble"]})
    preview = service.invoke(
        "plex.album_duplicates.consolidate.preview", {"group_ids": ["300:essentialdance2000"]}
    )
    executed = service.invoke(
        "plex.album_duplicates.consolidate.execute",
        {"group_ids": ["300:essentialdance2000"], "confirmation_id": preview["confirmation_id"]},
    )
    journal = service.invoke(
        "plex.album_duplicates.journal", {"group_id": "300:essentialdance2000"}
    )

    assert audit["items"][0]["group_id"] == "300:essentialdance2000"
    assert executed["verified_count"] == 1 and journal["count"] == 1
    assert plex.merges == [("301", ["302"])]
    assert catalog["plex.album_duplicates.audit"]["mutates_database"] is False
    assert catalog["plex.album_duplicates.consolidate.preview"]["confirmation"] == "none"
    execute = catalog["plex.album_duplicates.consolidate.execute"]
    assert (execute["confirmation"], execute["uses_network"], execute["mutates_media"]) == (
        "preview_id",
        True,
        False,
    )
    assert catalog["plex.album_duplicates.journal"]["uses_network"] is False
    with pytest.raises(ValueError, match="group_ids"):
        service.invoke("plex.album_duplicates.consolidate.preview", {"group_ids": "x"})


def test_a_group_whose_intent_cannot_be_journaled_is_not_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_album_consolidation(["100:revolver"])
    monkeypatch.setattr("beatneat.db.plex_album_merge_repository._MAXIMUM_PAYLOAD_BYTES", 200)

    result = service.execute_plex_album_consolidation(
        ["100:revolver"], confirmation_id=str(preview["confirmation_id"])
    )

    group = result["groups"][0]
    assert (group["outcome"], group["operation_id"]) == ("failed", None)
    assert "Not journaled, so not merged" in group["message"]
    assert plex.merges == [] and plex.writes() == []


def test_whole_album_plan_reports_progress_and_never_confirms_a_stopped_check(
    tmp_path: Path,
) -> None:
    service, _, _ = _library(tmp_path)
    ids = [f"{i + 500}:other" for i in range(257)]
    reports = []
    result = service.preview_plex_album_consolidation(
        ids, progress=lambda n, total, _: reports.append((n, total))
    )
    assert len(result["refused"]) == len(ids)
    assert any(0 < done < total for done, total in reports)
    assert reports[-1][0] == reports[-1][1]
    stopped = service.preview_plex_album_consolidation(ids, is_cancelled=lambda: True)
    assert stopped["cancelled"] and not stopped.get("confirmation_id")

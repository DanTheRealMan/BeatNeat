"""0.7.46: artist names - audit, overrides, unification, Plex artist merges, Undo, journal.

The requirement: "There are likely other artists besides BTO which are listed multiple times with
different spellings. Determine an elegant and efficient way to accurately unify their naming and
consolidate." Synthetic MP3 fixtures only; the Plex server is an in-process fake that pages the
artist catalog (``type=8``), reads artists, lists an artist's albums (the catalog filtered by
``artist.id``; the artist's ``/children`` only its "Albums" hub, as a real server does) and tracks,
merges artists and keeps static playlists (the 0.7.45 playlist carry).
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK, TXXX
from sqlalchemy import select

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    MoveRecorder,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore, ArtistNameEventStore
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.review_repository import IdentificationReviewRepository

DOT = "\u2024"
SLASH = "\u2044"
EN_DASH = "\u2013"
BTO = f"Bachman{EN_DASH}Turner Overdrive"


def write_mp3(path: Path, *, title: str, artist: str, album_artist: str, album: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=[album_artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TRCK(encoding=3, text=["3/9"]))
    tags.add(TXXX(encoding=3, desc="MP3-CLEANER-TEST", text=["kept"]))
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


class FakeArtistPlex:
    """Artists, albums and tracks of a synthetic Plex music library (section 1)."""

    def __init__(self) -> None:
        self.artists: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, str]] = {}
        self.tracks: dict[str, dict[str, str]] = {}
        self.requests: list[tuple[str, str]] = []
        self.merge_mode = "merge"
        # Albums the catalog does not list (yet) although tracks point at them: Plex changed the
        # artist between the track read and the album read.
        self.catalog_lag: set[str] = set()
        # A section listing that ignores the ``artist.id`` filter.
        self.unfiltered = False
        self.edits: list[dict[str, list[str]]] = []
        # Static playlists: key -> title and [playlistItemID, track rating key] entries.
        self.playlists: dict[str, dict[str, Any]] = {}
        self.next_entry = 5000

    def artist(self, key: str, title: str, guid: str | None = None) -> None:
        self.artists[key] = {"ratingKey": key, "title": title, "guid": guid or f"local://{key}"}

    def album(self, key: str, artist: str, title: str, *, subformat: str | None = None) -> None:
        # ``subformat``: Plex's album Subformat ("Compilation", "Live"); such an album is filed
        # under another hub, so the artist's ``/children`` leaves it out (for
        # example, the albums of "albums_unlisted" shells).
        self.albums[key] = {"artist": artist, "title": title}
        if subformat is not None:
            self.albums[key]["subformat"] = subformat

    def track(self, key: str, album: str, file: str, artist: str | None = None) -> None:
        self.tracks[key] = {"album": album, "file": file}
        if artist is not None:
            self.tracks[key]["artist"] = artist

    def playlist(self, key: str, title: str, tracks: list[str]) -> None:
        entries = []
        for rating_key in tracks:
            self.next_entry += 1
            entries.append([self.next_entry, rating_key])
        self.playlists[key] = {"title": title, "entries": entries}

    def playlist_keys(self, key: str) -> list[str]:
        return [rating_key for _entry, rating_key in self.playlists[key]["entries"]]

    def purge(self, key: str) -> None:
        """Plex's scan deletes an item whose file is gone, and its playlist entries."""

        self.tracks.pop(key)
        for playlist in self.playlists.values():
            playlist["entries"] = [item for item in playlist["entries"] if item[1] != key]

    def _playlist_request(
        self, method: str, parts: list[str], query: dict[str, list[str]], headers: Mapping[str, str]
    ) -> bytes:
        entries = self.playlists[parts[2]]["entries"]
        if method == "GET":
            start = int(headers.get("X-Plex-Container-Start", "0"))
            size = int(headers.get("X-Plex-Container-Size", "50"))
            page = entries[start : start + size]
            rows = [
                self._track_item(key) | {"playlistItemID": entry, "guid": f"local://{key}"}
                if key in self.tracks
                else {"ratingKey": key, "playlistItemID": entry, "type": "track"}
                for entry, key in page
            ]
            container = {"Metadata": rows, "size": len(rows), "totalSize": len(entries)}
            return json.dumps({"MediaContainer": container}).encode()
        if method == "PUT" and len(parts) == 4:
            self.next_entry += 1
            entries.append([self.next_entry, query["uri"][0].rsplit("/", 1)[1]])
            return b""
        if method == "PUT" and parts[5:] == ["move"]:
            moving = next(item for item in entries if item[0] == int(parts[4]))
            entries.remove(moving)
            after = query.get("after")
            index = (
                0
                if not after
                else next(i for i, item in enumerate(entries) if item[0] == int(after[0])) + 1
            )
            entries.insert(index, moving)
            return b""
        assert method == "DELETE", (method, parts)
        self.playlists[parts[2]]["entries"] = [item for item in entries if item[0] != int(parts[4])]
        return b""

    def _track_item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        album = self.albums[track["album"]]
        return {
            "ratingKey": key,
            "type": "track",
            "librarySectionID": "1",
            "Field": [{"name": "originalTitle", "locked": 1}] if track.get("locked") else [],
            "parentRatingKey": track["album"],
            "grandparentRatingKey": album["artist"],
            "title": PurePosixPath(track["file"]).stem,
            "parentTitle": album["title"],
            "grandparentTitle": self.artists[album["artist"]]["title"],
            "Media": [{"Part": [{"file": track["file"]}]}],
        } | ({"originalTitle": track["artist"]} if "artist" in track else {})

    def _album_item(self, key: str) -> dict[str, Any]:
        album = self.albums[key]
        item = {"ratingKey": key, "title": album["title"], "type": "album"}
        item["parentRatingKey"] = album["artist"]
        if "subformat" in album:
            item["Subformat"] = [{"tag": album["subformat"]}]
        return item

    def artist_children_requests(self) -> list[str]:
        """The artists whose ``/children`` was read (their hub listing, not the catalog's)."""

        return [
            path.split("/")[3]
            for method, path in self.requests
            if method == "GET"
            and path.endswith("/children")
            and path.split("/")[3] not in self.albums
        ]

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
        self.requests.append((method, path))
        parts = path.split("/")
        if path == "/":
            return json.dumps(
                {"MediaContainer": {"machineIdentifier": "fake-machine", "version": "1"}}
            ).encode()
        if path == "/playlists":
            playlists = [
                {"ratingKey": key, "title": item["title"], "smart": False}
                | {"leafCount": len(item["entries"]), "playlistType": "audio"}
                for key, item in self.playlists.items()
            ]
            return self._container(playlists)
        if path.startswith("/playlists/"):
            return self._playlist_request(method, parts, query, headers)
        if method == "PUT" and path.endswith("/merge"):
            primary = parts[3]
            duplicates = query["ids"][0].split(",")
            if self.merge_mode == "refuse":
                raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
            for album in self.albums.values():
                if album["artist"] in duplicates:
                    album["artist"] = primary
            for duplicate in duplicates:
                self.artists.pop(duplicate, None)
            return b""
        if method == "PUT" and path == "/library/sections/1/all":
            self.edits.append(query)
            track = self.tracks[query["id"][0]]
            if "originalTitle.value" in query:
                track["artist"] = query["originalTitle.value"][0]
                track["locked"] = query["originalTitle.locked"] == ["1"]
            return b""
        assert method == "GET", (method, path)
        if path == "/library/sections/1/all" and query.get("type") == ["10"]:
            wanted = query.get("file", [None])[0]
            keys = [key for key, track in self.tracks.items() if track["file"] == wanted]
            return self._container([self._track_item(key) for key in keys])
        if path == "/library/sections/1/all" and query.get("type") == ["9"]:
            if "artist.id" in query:
                # 0.7.69: the catalog's albums of one artist, compilations and live included.
                artist = query["artist.id"][0]
                return self._container(
                    [
                        self._album_item(key)
                        for key, album in self.albums.items()
                        if (self.unfiltered or album["artist"] == artist)
                        and key not in self.catalog_lag
                    ]
                )
            # 0.7.49: the highest album rating key (``sort=id:desc``, one row).
            assert query.get("sort") == ["id:desc"]
            keys = sorted(self.albums, key=int, reverse=True)[:1]
            return self._container([{"ratingKey": key, "type": "album"} for key in keys])
        if path == "/library/sections/1/all":
            assert query["type"] == ["8"]
            start = int(headers["X-Plex-Container-Start"])
            size = int(headers["X-Plex-Container-Size"])
            keys = sorted(self.artists, key=int)[start : start + size]
            return self._container([self.artists[key] for key in keys], sizes=False)
        if path.endswith("/allLeaves"):
            artist = parts[3]
            keys = [
                key
                for key, track in self.tracks.items()
                if self.albums[track["album"]]["artist"] == artist
            ]
            return self._container([self._track_item(key) for key in keys])
        if path.endswith("/children") and parts[3] in self.albums:
            # 0.7.49: an album's tracks (the album split check reads them).
            keys = [key for key, track in self.tracks.items() if track["album"] == parts[3]]
            return self._container([self._track_item(key) for key in keys])
        if path.endswith("/children"):
            # An artist's "Albums" hub: no compilation or live album.
            artist = parts[3]
            albums = [
                self._album_item(key)
                for key, album in self.albums.items()
                if album["artist"] == artist and "subformat" not in album
            ]
            return self._container(albums)
        if path.startswith("/library/metadata/"):
            found = [key for key in parts[3].split(",") if key in self.artists]
            albums = [self._album_item(key) for key in parts[3].split(",") if key in self.albums]
            tracks = [self._track_item(k) for k in parts[3].split(",") if k in self.tracks]
            return self._container([self.artists[key] for key in found] + albums + tracks)
        raise AssertionError(path)

    def writes(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path in self.requests if method != "GET"]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


FILES = {
    # relative path: (title, artist, album artist, album)
    "BTO/Bachman\u2013Turner Overdrive - Takin' Care of Business.mp3": (
        "Takin' Care of Business",
        BTO,
        BTO,
        "Bachman\u2013Turner Overdrive II",
    ),
    "BTO/Bachman\u2013Turner Overdrive - Let It Ride.mp3": (
        "Let It Ride",
        BTO,
        BTO,
        "Bachman\u2013Turner Overdrive II",
    ),
    "BTO/Bachman Turner Overdrive - Roll On Down the Highway.mp3": (
        "Roll On Down the Highway",
        "Bachman Turner Overdrive",
        "Bachman Turner Overdrive",
        "Not Fragile",
    ),
    "AC/AC\u2044DC - Back in Black.mp3": (
        "Back in Black",
        f"AC{SLASH}DC",
        f"AC{SLASH}DC",
        "Back in Black",
    ),
    "AC/AC\u2044DC - Hells Bells.mp3": (
        "Hells Bells",
        f"AC{SLASH}DC",
        f"AC{SLASH}DC",
        "Back in Black",
    ),
    "AC/AC_DC - Thunderstruck.mp3": ("Thunderstruck", "AC/DC", "AC/DC", "The Razors Edge"),
    "Eagles/Eagles - Hotel California.mp3": (
        "Hotel California",
        "Eagles",
        "Eagles",
        "Hotel California",
    ),
    "Eagles/The Eagles - Desperado.mp3": ("Desperado", "The Eagles", "The Eagles", "Desperado"),
    "Missy/Missy Elliott - Get Ur Freak On.mp3": (
        "Get Ur Freak On",
        "Missy Elliott",
        "Missy Elliott",
        "Miss E",
    ),
    "Missy/Missy Elliott feat. Da Brat - Sock It 2 Me.mp3": (
        "Sock It 2 Me",
        "Missy Elliott feat. Da Brat",
        f"Missy Elliott Feat{DOT} Da Brat",
        "Supa Dupa Fly",
    ),
    "Kingsmen/The Kingsmen - Louie Louie.mp3": (
        "Louie Louie",
        "The Kingsmen",
        "The Kingsmen",
        "Louie Louie",
    ),
    "Kingsmen/Kingsmen - Money.mp3": ("Money", "Kingsmen", "Kingsmen", "Louie Louie"),
}


def _library(
    tmp_path: Path, *, plex_enabled: bool = False
) -> tuple[AutomationService, Path, FakeArtistPlex]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    for relative, (title, artist, album_artist, album) in FILES.items():
        write_mp3(
            library / relative, title=title, artist=artist, album_artist=album_artist, album=album
        )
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
    plex = FakeArtistPlex()
    plex.artist("35856", BTO, "plex://artist/bto")
    plex.artist("40001", "Bachman Turner Overdrive")
    plex.artist("31967", "AC/DC", "plex://artist/acdc")
    plex.artist("272586", f"AC{SLASH}DC")
    plex.artist("168", "Eagles", "plex://artist/eagles")
    plex.artist("169", "The Eagles")
    plex.artist("88831", "Missy Elliott", "plex://artist/missy")
    plex.artist("251358", f"Missy Elliott Feat{DOT} Da Brat")
    plex.artist("248507", "The Kingsmen", "plex://artist/kingsmen-a")
    plex.artist("203361", "Kingsmen", "plex://artist/kingsmen-b")
    plex.album("901", "40001", "Not Fragile")
    plex.track("1", "901", "/music/BTO/Bachman Turner Overdrive - Roll On Down the Highway.mp3")
    plex.album("902", "272586", "Back in Black")
    plex.track("2", "902", "/music/AC/AC\u2044DC - Back in Black.mp3")
    plex.track("3", "902", "/music/AC/AC\u2044DC - Hells Bells.mp3")
    plex.album("903", "169", "Desperado")
    plex.track("4", "903", "/music/Eagles/The Eagles - Desperado.mp3")
    plex.track("5", "903", "/music/Elsewhere/The Eagles - Outside The Library.mp3")
    plex.album("904", "251358", "Supa Dupa Fly")
    plex.track("6", "904", "/music/Missy/Missy Elliott feat. Da Brat - Sock It 2 Me.mp3")
    settings = service._settings().model_copy(
        update={
            "plex_enabled": plex_enabled,
            "plex_credential_ref": "keyring:synthetic",
            "plex_library_key": "1",
            "plex_windows_root": str(library),
            "plex_server_root": "/music",
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (settings, client, Mapper(library))  # type: ignore[method-assign]
    return service, library, plex


def _items(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["identity_id"]: item for item in result["items"]}


@pytest.mark.parametrize("other_intake", [False, True])
def test_artist_model_rebuilds_when_the_intake_setting_changes(
    tmp_path: Path, other_intake: bool
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    intake = library / "Incoming"
    write_mp3(
        intake / "Song.mp3",
        title="Song",
        artist="Test Artist",
        album_artist="Test Artist",
        album="Test Album",
    )
    try:
        service.add_root(library)
        service.scan(roots=[library])
        # No Intake folder (none is held back, whatever its name) or another one first.
        if other_intake:
            service.update_settings({"intake_folders": [str(library / "Other")]})
        before = service.audit_artist_names(limit=500)
        assert before["sources"]["manual_lane_rows_excluded"] == 0
        assert before["summary"]["identities"] == 1
        service.update_settings({"intake_folders": [str(intake)]})
        protected = service.audit_artist_names(limit=500)
        assert not protected["performance"]["model_cached"]
        assert protected["sources"]["manual_lane_rows_excluded"] == 1
        assert protected["summary"]["identities"] == 0
        assert service.audit_artist_names(limit=500)["performance"]["model_cached"]
    finally:
        service.close()


def test_audit_pages_filters_reports_and_never_writes(tmp_path: Path) -> None:
    service, _library_root, plex = _library(tmp_path, plex_enabled=True)
    try:
        first = service.audit_artist_names(limit=2)
        second = service.audit_artist_names(limit=2, offset=2)
        everything = service.audit_artist_names(limit=500)
        featured = service.audit_artist_names(classes=["featured"])
        needs = service.audit_artist_names(classes=["needs_decision"])
        query = service.audit_artist_names(query="TURNER")
        report = service.audit_artist_names(report=True, limit=1)
    finally:
        service.close()

    assert first["read_only"] is True and plex.writes() == []
    assert (first["count"], first["next_offset"], second["offset"]) == (2, 2, 2)
    assert second["performance"]["model_cached"] is True
    assert sum(path == "/library/sections/1/all" for _m, path in plex.requests) == 1
    items = _items(everything)
    assert set(items) == {
        "k:acdc",
        "k:bachmanturneroverdrive",
        "k:eagles",
        "k:kingsmen",
        "k:missyelliott",
    }
    bto = items["k:bachmanturneroverdrive"]
    # The seeded override (migration seed) wins; Plex agrees.
    assert (bto["canonical"], bto["canonical_source"]) == (BTO, "user_override")
    assert bto["alternatives"]["plex"] == BTO
    assert {(v["value"], v["target"], v["class"]) for v in bto["variants"]} == {
        ("Bachman Turner Overdrive", BTO, "auto")
    }
    assert {(p["rating_key"], p["role"]) for p in bto["plex_artists"]} == {
        ("35856", "canonical"),
        ("40001", "duplicate"),
    }
    acdc = items["k:acdc"]
    assert (acdc["canonical"], acdc["canonical_source"]) == ("AC/DC", "plex")
    assert acdc["variants"][0]["kinds"] == ["lookalike"] and acdc["variants"][0]["lookalike"]
    assert items["k:kingsmen"]["status"] == "needs_decision"
    assert set(_items(featured)) == {"k:missyelliott"}
    assert set(_items(needs)) == {"k:kingsmen"}
    assert set(_items(query)) == {"k:bachmanturneroverdrive"}
    summary = everything["summary"]
    assert summary["class_identity_counts"]["needs_decision"] == 1
    assert everything["sources"]["plex"]["status"] == "read"
    assert everything["next_action"] == "library.artist_names.unify.preview"
    assert "duplicate-album" in everything["order_note"]
    lines = [
        json.loads(line) for line in Path(report["report"]["path"]).read_text("utf-8").splitlines()
    ]
    assert [line["kind"] for line in lines] == ["header", *["identity"] * 5, "summary"]
    assert report["count"] == 1 and report["next_offset"] is None


def test_overrides_are_validated_journaled_and_resolve_decisions(tmp_path: Path) -> None:
    service, _library_root, _plex = _library(tmp_path, plex_enabled=True)
    try:
        with pytest.raises(ValueError, match="same identity"):
            service.set_artist_name_override("Kingsmen Five", identity_id="k:kingsmen")
        with pytest.raises(ValueError, match="look-alike"):
            service.set_artist_name_override(f"AC{SLASH}DC")
        result = service.set_artist_name_override("The Kingsmen", note="The Louie Louie band")
        audit = _items(service.audit_artist_names(identity_ids=["k:kingsmen"]))
        listed = service.artist_name_overrides()
        removed = service.remove_artist_name_override("k:kingsmen")
        with pytest.raises(ValueError, match="No override"):
            service.remove_artist_name_override("k:kingsmen")
        journal = service.artist_name_journal(kinds=["override"])
        after = _items(service.audit_artist_names(identity_ids=["k:kingsmen"]))
    finally:
        service.close()

    assert result["identity_id"] == "k:kingsmen" and result["media_files_changed"] is False
    kingsmen = audit["k:kingsmen"]
    assert (kingsmen["status"], kingsmen["canonical"], kingsmen["canonical_source"]) == (
        "ok",
        "The Kingsmen",
        "user_override",
    )
    # Two agent matches: the one titled with the chosen spelling is canonical; the other
    # stays distinct (never merged).
    assert {p["rating_key"]: p["role"] for p in kingsmen["plex_artists"]} == {
        "248507": "canonical",
        "203361": "distinct",
    }
    assert {item["identity_id"] for item in listed["items"]} == {
        "k:bachmanturneroverdrive",
        "k:kingsmen",
    }
    assert removed["removed"]["canonical"] == "The Kingsmen"
    assert [item["state"] for item in journal["items"]] == ["REMOVED", "SET"]
    assert after["k:kingsmen"]["status"] == "needs_decision"


def _tags(path: Path) -> dict[str, list[str]]:
    tags = ID3(path)
    return {key: [str(value) for value in tags[key].text] for key in sorted(tags.keys())}


@contextmanager
def _recorded_moves(service: AutomationService, record: list[MoveRecorder]) -> Iterator[None]:
    original = service._artist_unify_move_scope

    @contextmanager
    def scope(sources: Sequence[Path], *, moving: bool) -> Iterator[MoveRecorder]:
        with original(sources, moving=moving) as carry:
            record.append(carry)
            yield carry

    service._artist_unify_move_scope = scope  # type: ignore[method-assign]
    try:
        yield
    finally:
        service._artist_unify_move_scope = original  # type: ignore[method-assign]


def test_artist_unify_previews_number_and_refuses_a_later_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, _ = _library(tmp_path)
    try:
        settings = service._settings().model_copy(update={"tranche_filename_collisions": "number"})
        monkeypatch.setattr(service, "_settings", lambda: settings)
        identities = ["k:acdc"]
        first = service.preview_artist_name_unify(identity_ids=identities)
        item = next(row for row in first["files"] if row["path_change"] == "rename")
        taken = Path(item["target_path"])
        taken.write_bytes(b"occupied")
        preview = service.preview_artist_name_unify(identity_ids=identities)
        numbered = taken.with_stem(taken.stem + " (2)")
        assert any(row["target_path"] == str(numbered) for row in preview["files"])
        numbered.write_bytes(b"new")
        with pytest.raises(ValueError):
            service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=identities
            )
        assert taken.read_bytes() == b"occupied" and numbered.read_bytes() == b"new"
        assert Path(item["path"]).exists()
    finally:
        service.close()


def test_unify_writes_only_artist_fields_renames_and_reports_every_move(tmp_path: Path) -> None:
    service, library, plex = _library(tmp_path)
    moves: list[MoveRecorder] = []
    try:
        before = {
            str(record.path): (record.review_state, record.identification_state)
            for record in _records(service)
        }
        preview = service.preview_artist_name_unify(
            identity_ids=["k:acdc", "k:bachmanturneroverdrive"]
        )
        with _recorded_moves(service, moves):
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"],
                identity_ids=["k:acdc", "k:bachmanturneroverdrive"],
            )
        after_records = {str(record.path): record for record in _records(service)}
        authority = ArtistNameAuthorityStore(service.session_factory)
        journal = service.artist_name_journal(kinds=["unify"])
        with service.session_factory() as session:
            decisions = session.scalars(
                select(ReviewDecisionModel).where(ReviewDecisionModel.provider == "artist-names")
            ).all()
            latest = IdentificationReviewRepository(session).get_latest_decision(
                library / "AC" / "AC_DC - Back in Black.mp3"
            )
    finally:
        service.close()

    assert preview["file_count"] == 3 and preview["rename_count"] == 3
    assert preview["fields_written"] == ["artist", "album_artist"]
    assert result["status"] == "completed" and result["file_count"] == 3
    renamed = {(item["from"], item["to"]) for item in result["renamed_paths"]}
    assert renamed == {
        (
            str(library / "AC/AC\u2044DC - Back in Black.mp3"),
            str(library / "AC/AC_DC - Back in Black.mp3"),
        ),
        (
            str(library / "AC/AC\u2044DC - Hells Bells.mp3"),
            str(library / "AC/AC_DC - Hells Bells.mp3"),
        ),
        (
            str(library / "BTO/Bachman Turner Overdrive - Roll On Down the Highway.mp3"),
            str(library / "BTO/Bachman\u2013Turner Overdrive - Roll On Down the Highway.mp3"),
        ),
    }
    # Every committed move passed the one seam (the 0.7.45 playlist carry wraps it).
    assert len(moves) == 1 and moves[0].moving is True
    assert {(str(source), str(target)) for source, target in moves[0].moves} == renamed
    written = library / "AC/AC_DC - Back in Black.mp3"
    assert _tags(written) == {
        "TALB": ["Back in Black"],
        "TIT2": ["Back in Black"],
        "TPE1": ["AC/DC"],
        "TPE2": ["AC/DC"],
        "TRCK": ["3/9"],
        "TXXX:MP3-CLEANER-TEST": ["kept"],
    }
    assert _tags(library / "BTO/Bachman\u2013Turner Overdrive - Roll On Down the Highway.mp3")[
        "TPE1"
    ] == [BTO]
    assert after_records[str(written)].artist == "AC/DC"
    # The Review state of every file is untouched; the decision is no Review decision.
    for path, state in before.items():
        renamed_to = dict(renamed).get(path, path)
        record = after_records[renamed_to]
        assert (record.review_state, record.identification_state) == state
    assert len(decisions) == 3 and latest is None
    assert {decision.origin for decision in decisions} == {"manual"}
    recorded = authority.canonical_for_key("acdc")
    # Plex is off here: the majority clean spelling (a look-alike is never canonical).
    assert recorded is not None
    assert (recorded.canonical_name, recorded.source) == ("AC/DC", "majority")
    assert authority.canonical_for_key("bachmanturneroverdrive").source == "user_override"  # type: ignore[union-attr]
    assert [item["state"] for item in journal["items"]] == ["COMPLETED"]
    assert journal["items"][0]["details"]["renames"] == result["renamed_paths"]
    assert plex.writes() == []  # Plex disabled: no sync, no merge


def _records(service: AutomationService) -> list[InventoryRecordModel]:
    with service.session_factory() as session:
        return list(session.scalars(select(InventoryRecordModel)))


def test_unify_refuses_a_changed_preview_and_bad_selections(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path, plex_enabled=True)
    try:
        source = library / "Eagles/The Eagles - Desperado.mp3"
        preview = service.preview_artist_name_unify(paths=[source])
        assert preview["files"][0]["artist"] == {"current": "The Eagles", "written": "Eagles"}
        tags = ID3(source)
        tags.add(TXXX(encoding=3, desc="EDITED", text=["after the preview"]))
        tags.save(source, v2_version=3)
        with pytest.raises(ValueError, match="changed since the preview"):
            service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], paths=[source]
            )
        assert source.exists()
        with pytest.raises(ValueError, match="Choose either files or recording identities"):
            service.preview_artist_name_unify(paths=[source], identity_ids=["k:eagles"])
        with pytest.raises(ValueError, match="only for identities"):
            service.preview_artist_name_unify(paths=[source], classes=["review"])
        with pytest.raises(ValueError, match="1-256 files"):
            service.preview_artist_name_unify(paths=[source] * 257)
        with pytest.raises(ValueError, match="classes are among"):
            service.preview_artist_name_unify(paths=[source], classes=["keep_separate"])
        clean = service.preview_artist_name_unify(
            paths=[library / "Eagles/Eagles - Hotel California.mp3"]
        )
        needs = service.preview_artist_name_unify(identity_ids=["k:kingsmen"])
    finally:
        service.close()

    assert clean["file_count"] == 0 and clean["skipped"][0]["reason"] == "already_canonical"
    assert clean["confirmation_id"] is None
    assert needs["file_count"] == 0 and needs["refused"][0]["reason"] == "needs_decision"


def test_undo_restores_the_files_and_forgets_the_recorded_spellings(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path)
    try:
        originals = {path: path.read_bytes() for path in (library / "Eagles").iterdir()}
        preview = service.preview_artist_name_unify(identity_ids=["k:eagles"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:eagles"]
        )
        assert (library / "Eagles/Eagles - Desperado.mp3").exists()
        assert ArtistNameAuthorityStore(service.session_factory).canonical_for_key("eagles")
        undone = service.undo_artist_name_unify(result["operation_id"])
        with pytest.raises(ValueError, match="names the operation id"):
            service.undo_artist_name_unify(undone["operation_id"])
        authority = ArtistNameAuthorityStore(service.session_factory).canonical_for_key("eagles")
        journal = service.artist_name_journal()
    finally:
        service.close()

    assert result["file_count"] == 1 and result["bulk_operation_id"] is None
    assert undone["restored"] == [
        {
            "from": str(library / "Eagles/Eagles - Desperado.mp3"),
            "to": str(library / "Eagles/The Eagles - Desperado.mp3"),
        }
    ]
    assert {path: path.read_bytes() for path in (library / "Eagles").iterdir()} == originals
    assert authority is None and undone["authority_forgotten"] == 1
    assert [(item["operation_kind"], item["state"]) for item in journal["items"]][:2] == [
        ("unify_undo", "COMPLETED"),
        ("unify", "COMPLETED"),
    ]


def test_execute_syncs_plex_and_merges_only_safe_duplicate_artists(tmp_path: Path) -> None:
    service, library, plex = _library(tmp_path, plex_enabled=True)
    synced: list[dict[str, Any]] = []

    def preview_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        synced.append({"preview": [str(path) for path in paths], **kwargs})
        return {"confirmation_id": "sync-confirmation"}

    def execute_sync(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        synced.append({"execute": [str(path) for path in paths], **kwargs})
        return {"operation_id": "f" * 32, "status": "accepted", "metadata_update_count": 0}

    service.preview_plex_sync = preview_sync  # type: ignore[method-assign,assignment]
    service.execute_plex_sync = execute_sync  # type: ignore[method-assign,assignment]
    identities = ["k:acdc", "k:bachmanturneroverdrive", "k:eagles", "k:missyelliott"]
    try:
        preview = service.preview_artist_name_unify(identity_ids=identities)
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=identities
        )
        merges = ArtistNameEventStore(service.session_factory).list_recent(
            kinds=["plex_artist_merge"]
        )
    finally:
        service.close()

    assert {merge["identity_id"] for merge in preview["plex_artist_merges_planned"]} == {
        "k:acdc",
        "k:bachmanturneroverdrive",
        "k:eagles",
        "k:missyelliott",
    }
    assert synced[0]["scan_required"] is True
    # 0.7.59: every Plex field (artist_unify_plex_sync_all_fields, default on); the renamed
    # files are not looked up before their scan.
    assert synced[1]["allowed_fields"] == {
        "artist",
        "album_artist",
        "album",
        "title",
        "date",
        "artwork",
    }
    assert sorted(map(str, synced[0]["pending_discovery"])) == sorted(
        item["to"] for item in result["renamed_paths"]
    )
    assert len(synced[1]["execute"]) == result["file_count"] == 5
    outcomes = {merge["identity_id"]: merge for merge in result["plex_artist_merges"]}
    assert outcomes["k:acdc"]["outcome"] == "verified"
    assert outcomes["k:acdc"]["duplicate_rating_keys"] == ["272586"]
    assert outcomes["k:acdc"]["track_rating_keys_unchanged"] is True
    assert outcomes["k:bachmanturneroverdrive"]["outcome"] == "verified"
    assert outcomes["k:missyelliott"]["duplicate_rating_keys"] == ["251358"]
    # A Plex track whose file still carries "The Eagles" (outside the library) blocks it.
    eagles = outcomes["k:eagles"]
    assert eagles["outcome"] == "skipped"
    assert eagles["refused"][0]["reason"] == "tags_still_differ"
    assert "169" in plex.artists and "272586" not in plex.artists
    assert ("PUT", "/library/metadata/31967/merge") in plex.writes()
    assert all("/library/metadata/248507" not in path for _m, path in plex.writes())
    assert {change["from"] for change in result["plex_rating_key_changes"]} == {
        "272586",
        "40001",
        "251358",
    }
    assert {item.state for item in merges} == {"VERIFIED"}
    started = merges[0].events[0].details
    assert started["duplicates"][0]["track_rating_keys"]
    assert "Split Apart" in started["undo"]
    assert result["status"] == "completed"
    assert str(library / "AC/AC_DC - Back in Black.mp3") in synced[1]["execute"]


def test_a_refused_plex_merge_is_journaled_and_unreadable_plex_refuses_the_plan(
    tmp_path: Path,
) -> None:
    service, _library_root, plex = _library(tmp_path, plex_enabled=True)
    plex.merge_mode = "refuse"
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"], synchronize_plex=False)
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"],
            identity_ids=["k:acdc"],
            synchronize_plex=False,
        )
        failed = ArtistNameEventStore(service.session_factory).list_recent(
            kinds=["plex_artist_merge"]
        )

        def broken(*_args: object, **_kwargs: object) -> bytes:
            raise PlexIntegrationError("Plex could not be reached.")

        invalidate_artist_name_model_cache()
        settings = service._settings()
        service._configured_plex = lambda **_kwargs: (  # type: ignore[method-assign]
            settings,
            PlexClient("http://127.0.0.1:32400", transport=broken),
            None,
        )
        audit = service.audit_artist_names()
        with pytest.raises(ValueError, match="Plex could not be read"):
            service.preview_artist_name_unify(identity_ids=["k:eagles"])
    finally:
        service.close()

    assert result["status"] == "attention"
    assert result["plex_artist_merges"][0]["outcome"] == "failed"
    assert [item.state for item in failed] == ["FAILED"]
    assert audit["sources"]["plex"]["status"] == "error"


def test_capabilities_and_cli_names(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
        overrides = service.invoke("library.artist_names.overrides.list", {})
        authority = service.invoke("library.artist_names.authority.list", {"limit": 5})
    finally:
        service.close()

    assert catalog["library.artist_names.audit"]["mutates_media"] is False
    execute = catalog["library.artist_names.unify.execute"]
    assert execute["mutates_media"] is True and execute["confirmation"] == "preview_id"
    assert catalog["library.artist_names.unify.undo"]["mutates_media"] is True
    assert catalog["library.artist_names.overrides.set"]["mutates_database"] is True
    assert overrides["count"] == 1
    assert authority["items"][0]["canonical"] == BTO
    assert isinstance(UserSettings().artist_name_canonical_source, str)


def test_the_duplicate_album_audit_names_albums_split_across_one_identity() -> None:
    from beatneat.application.plex_integration import PlexAlbum
    from beatneat.automation.plex_album_duplicate_operations import (
        same_identity_artist_albums,
    )

    albums = [
        PlexAlbum(
            rating_key="1", title="Hotel California", artist_rating_key="168", artist_title="Eagles"
        ),
        PlexAlbum(
            rating_key="2",
            title="Hotel California (Disc 1)",
            artist_rating_key="169",
            artist_title="The Eagles",
        ),
        PlexAlbum(
            rating_key="3", title="Desperado", artist_rating_key="168", artist_title="Eagles"
        ),
        PlexAlbum(
            rating_key="4", title="Back in Black", artist_rating_key="31967", artist_title="AC/DC"
        ),
        PlexAlbum(
            rating_key="5",
            title="Back in Black",
            artist_rating_key="272586",
            artist_title="AC\u2044DC",
        ),
        PlexAlbum(
            rating_key="6", title="Back in Black", artist_rating_key="7", artist_title="Shakira"
        ),
    ]

    found = same_identity_artist_albums(albums)

    assert set(found["index"]) == {("eagles", "hotelcalifornia"), ("acdc", "backinblack")}
    summary = found["summary"]
    assert (summary["titles"], summary["artist_items"]) == (2, 4)
    assert summary["next_action"] == "library.artist_names.audit"
    assert same_identity_artist_albums(albums[:1])["summary"]["next_action"] is None


def test_an_identity_larger_than_one_batch_unifies_in_successive_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.automation.artist_name_operations as operations

    monkeypatch.setattr(operations, "MAX_UNIFY_FILES", 1)
    service, library, _plex = _library(tmp_path)
    try:
        first = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        done = service.execute_artist_name_unify(
            confirmation_id=first["confirmation_id"], identity_ids=["k:acdc"]
        )
        second = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        service.execute_artist_name_unify(
            confirmation_id=second["confirmation_id"], identity_ids=["k:acdc"]
        )
        third = service.preview_artist_name_unify(identity_ids=["k:acdc"])
    finally:
        service.close()

    assert (first["file_count"], first["remaining_files"]) == (1, 1)
    assert done["remaining_files"] == 1
    assert (second["file_count"], second["remaining_files"]) == (1, 0)
    # Nothing left to write; the identity can still be confirmed to record its spelling and
    # merge leftover Plex duplicates.
    assert third["file_count"] == 0 and third["canonical_decisions"][0]["canonical"] == "AC/DC"
    assert sorted(path.name for path in (library / "AC").iterdir()) == [
        "AC_DC - Back in Black.mp3",
        "AC_DC - Hells Bells.mp3",
        "AC_DC - Thunderstruck.mp3",
    ]


def test_a_bulk_unification_is_undone_file_by_file(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path)
    try:
        originals = {path.name: path.read_bytes() for path in (library / "AC").iterdir()}
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
        )
        undone = service.undo_artist_name_unify(result["operation_id"])
    finally:
        service.close()

    assert result["bulk_operation_id"] and len(result["file_operation_ids"]) == 2
    assert undone["restored_count"] == 2
    assert {item["to"] for item in undone["restored"]} == {
        str(library / "AC/AC\u2044DC - Back in Black.mp3"),
        str(library / "AC/AC\u2044DC - Hells Bells.mp3"),
    }
    assert {path.name: path.read_bytes() for path in (library / "AC").iterdir()} == originals


def test_a_plex_failure_after_the_write_never_hides_the_committed_files(tmp_path: Path) -> None:
    service, library, _plex = _library(tmp_path, plex_enabled=True)
    try:
        preview = service.preview_artist_name_unify(
            identity_ids=["k:eagles"], synchronize_plex=False
        )

        def unavailable(**_kwargs: object) -> Any:
            raise ValueError("Plex mapping is not configured.")

        service._configured_plex = unavailable  # type: ignore[method-assign,assignment]
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"],
            identity_ids=["k:eagles"],
            synchronize_plex=False,
        )
        journal = service.artist_name_journal(kinds=["unify"])
    finally:
        service.close()

    assert result["file_count"] == 1 and (library / "Eagles/Eagles - Desperado.mp3").exists()
    assert result["plex_artist_merges"][0]["outcome"] == "failed"
    assert result["status"] == "attention"
    assert journal["items"][0]["state"] == "COMPLETED"


def test_plex_artist_shells_merge_and_credits_are_written_exactly(tmp_path: Path) -> None:
    """0.7.46 inputs: "Bachman<U+2013>Turner Overdrive" 288848 (guid
    tv.plex.agents.none, tracks pointing at it) beside the agent match 35856, and track credits
    Plex holds as "Bachman-Turner Overdrive" after an ASCII edit.

    0.7.69: 288848's albums are compilations (Plex's Subformat), which the artist's
    ``/children`` leaves out; that is all its "albums_unlisted" shell was. The catalog lists
    them, so it is an ordinary duplicate with its albums."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    plex.artist("288848", BTO, "tv.plex.agents.none://288848")
    plex.album("905", "288848", "Bachman\u2013Turner Overdrive II", subformat="Compilation")
    plex.track(
        "7",
        "905",
        "/music/BTO/Bachman\u2013Turner Overdrive - Let It Ride.mp3",
        artist="Bachman-Turner Overdrive",
    )
    plex.artist("288900", BTO, "tv.plex.agents.none://288900")  # truly empty
    plex.artist("288901", "Bachman-Turner Overdrive", "plex://artist/another-match")
    # The file this unification writes, listed by Plex with an ASCII credit.
    written = "/music/BTO/Bachman\u2013Turner Overdrive - Roll On Down the Highway.mp3"
    plex.album("906", "35856", "Not Fragile")
    plex.track("8", "906", written, artist="Bachman-Turner Overdrive")
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}  # type: ignore[method-assign,assignment,misc]
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}  # type: ignore[method-assign,assignment,misc]
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:bachmanturneroverdrive"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"],
            identity_ids=["k:bachmanturneroverdrive"],
        )
        merges = ArtistNameEventStore(service.session_factory).list_recent(
            kinds=["plex_artist_merge"]
        )
        # Another Plex item now at the restored path has no lock receipt. Leave it alone.
        plex.tracks["1"]["artist"] = BTO
        undone = service.undo_artist_name_unify(result["operation_id"])
    finally:
        service.close()

    assert plex.tracks["1"]["artist"] == BTO
    assert undone["plex_sync"]["restored"] == [
        {"item": "8", "kind": "track", "field": "originalTitle"}
    ]
    merge = result["plex_artist_merges"][0]
    assert merge["outcome"] == "verified"
    assert sorted(merge["duplicate_rating_keys"]) == ["288848", "288900", "40001"], merge["refused"]
    assert merge["empty_shells"] == ["288900"]
    assert "unlisted_album_shells" not in merge
    # A distinct agent match is refused, never merged.
    assert [(item["rating_key"], item["reason"]) for item in merge["refused"]] == [
        ("288901", "distinct_agent_match")
    ]
    assert "288901" in plex.artists and "288848" not in plex.artists
    started = merges[0].events[0].details
    compilations = next(item for item in started["duplicates"] if item["rating_key"] == "288848")
    assert compilations["shell"] is None and compilations["track_rating_keys"] == ["7"]
    assert compilations["albums"] == [
        {"rating_key": "905", "title": "Bachman\u2013Turner Overdrive II", "listed": True}
    ]
    # The catalog's listing, never the hub-limited /children of an artist.
    assert plex.artist_children_requests() == []
    # The written file's Plex credit is written exactly (no reparent); others are untouched.
    credits = result["plex_sync"]["exact_credits"]
    assert credits["updates"] == [
        {"rating_key": "8", "from": "Bachman-Turner Overdrive", "to": BTO}
    ]
    assert len(plex.edits) == 2
    assert plex.edits[0]["originalTitle.value"] == [BTO]
    assert plex.edits[1]["originalTitle.value"] == ["Bachman-Turner Overdrive"]
    assert plex.edits[1]["originalTitle.locked"] == ["0"]
    assert "artist.title.value" not in plex.edits[0]
    assert plex.tracks["7"]["artist"] == "Bachman-Turner Overdrive"
    del library


def _merge_acdc(service: AutomationService) -> tuple[dict[str, Any], tuple[Any, ...]]:
    preview = service.preview_artist_name_unify(identity_ids=["k:acdc"], synchronize_plex=False)
    result = service.execute_artist_name_unify(
        confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"], synchronize_plex=False
    )
    merges = ArtistNameEventStore(service.session_factory).list_recent(kinds=["plex_artist_merge"])
    return result, tuple(merges)


def test_a_track_album_the_catalog_does_not_list_refuses_the_artist_merge(tmp_path: Path) -> None:
    """0.7.69: the catalog lists every album of an artist, compilations included, so an album a
    track points at that the catalog does not list means Plex changed the item between the two
    reads. An artist merge has no automatic Undo, so the duplicate waits for a consistent read
    (until 0.7.69 such an item merged as an "albums_unlisted" shell)."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    plex.catalog_lag.add("902")
    try:
        result, merges = _merge_acdc(service)
    finally:
        service.close()

    [merge] = result["plex_artist_merges"]
    assert merge["outcome"] == "skipped" and merge["reason"] == "nothing_eligible"
    [refused] = merge["refused"]
    assert (refused["rating_key"], refused["reason"]) == ("272586", "albums_not_in_catalog")
    assert refused["albums"] == [{"rating_key": "902", "title": "Back in Black"}]
    assert "272586" in plex.artists and merges == ()
    assert not any(path.endswith("/merge") for _method, path in plex.writes())
    # The files are written all the same; only the Plex artist merge waits.
    assert result["file_count"] == 2 and (library / "AC/AC_DC - Back in Black.mp3").exists()


def test_an_album_listing_plex_did_not_filter_refuses_the_artist_merge(tmp_path: Path) -> None:
    service, _library_root, plex = _library(tmp_path, plex_enabled=True)
    plex.unfiltered = True
    try:
        result, merges = _merge_acdc(service)
    finally:
        service.close()

    [merge] = result["plex_artist_merges"]
    [refused] = merge["refused"]
    assert refused["reason"] == "unreadable" and "did not filter" in refused["message"]
    assert "272586" in plex.artists and merges == ()


def test_a_unify_rename_records_and_carries_its_playlist_entries(tmp_path: Path) -> None:
    """0.7.45 integration: the unify seam opens the playlist carry (``artist.unify``) for the
    renamed files; the unification's Plex sync carries each entry to the renamed file's new
    Plex item at its old place, and Undo carries it back."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    plex.album("910", "31967", "Back in Black")
    plex.playlist("143150", "Classic Rock", ["4", "2", "6"])
    syncs: list[list[str]] = []
    new_keys = iter(range(3000, 3100))

    def fake_sync(paths: Sequence[Path], **_kwargs: Any) -> dict[str, Any]:
        """A targeted scan: new paths become new items and gone files are purged; then the
        0.7.45 apply_after_sync gets the verified paths as execute_plex_sync passes them."""

        syncs.append([str(path) for path in paths])
        items = []
        for path in paths:
            plex_path = "/music/" + "/".join(Path(path).relative_to(library).parts)
            key = next((k for k, t in plex.tracks.items() if t["file"] == plex_path), None)
            if key is None:
                key = str(next(new_keys))
                plex.track(key, "910", plex_path)
            items.append({"source_path": str(path), "rating_key": key})
        for key, track in list(plex.tracks.items()):
            local = library.joinpath(*track["file"].split("/")[2:])
            if track["album"] in {"902", "910"} and not local.exists():
                plex.purge(key)
        carried = service._plex_playlists().apply_after_sync({"items": items})
        return {"status": "accepted", "playlist_carry": carried}

    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}  # type: ignore[method-assign,assignment,misc]
    service.execute_plex_sync = fake_sync  # type: ignore[method-assign,assignment]
    moves: list[MoveRecorder] = []
    try:
        preview = service.preview_artist_name_unify(
            identity_ids=["k:acdc"], merge_plex_artists=False
        )
        with _recorded_moves(service, moves):
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"],
                identity_ids=["k:acdc"],
                merge_plex_artists=False,
            )
        after_unify = plex.playlist_keys("143150")
        renamed_item = plex.tracks[after_unify[1]]["file"]
        carries = [
            carry.document()
            for carry in PlexPlaylistCarryStore(service.session_factory).list_recent(limit=20)
        ]
        undone = service.undo_artist_name_unify(result["operation_id"])
        after_undo = plex.playlist_keys("143150")
    finally:
        service.close()

    back_in_black = library / "AC/AC_DC - Back in Black.mp3"
    assert result["rename_count"] == 2
    # Only the moving files open the carry; the seam forwarded each committed move to it.
    assert len(moves) == 1 and moves[0].moving is True
    assert sorted(str(path) for path in moves[0].sources) == sorted(
        str(library / "AC" / f"AC{SLASH}DC - {title}.mp3")
        for title in ("Back in Black", "Hells Bells")
    )
    summary = result["playlist_carry"]
    assert summary["operation_kind"] == "artist.unify" and summary["captured_count"] == 1
    assert summary["playlists"] == ["Classic Rock"]
    assert summary["waiting_for_plex_count"] == 1  # Plex had not indexed the renamed file yet
    # The unification's Plex sync got the renamed path and carried the entry in place.
    assert str(back_in_black) in syncs[0]
    assert result["plex_sync"]["playlist_carry"]["counts"]["carried"] == 1
    new_key = after_unify[1]
    assert after_unify == ["4", new_key, "6"] and new_key not in {"2", "3"}
    assert renamed_item == "/music/AC/AC_DC - Back in Black.mp3"
    assert new_key not in plex.tracks  # purged again by the Undo's scan
    (carry,) = carries
    assert carry["state"] == "CARRIED" and carry["successor_path"] == str(back_in_black)
    # Undo (the bulk Undo's own carry scope) puts the entry back on the restored file's item.
    assert undone["playlist_carry"]["captured_count"] == 1
    restored_key = after_undo[1]
    assert after_undo == ["4", restored_key, "6"] and restored_key != new_key
    assert plex.tracks[restored_key]["file"] == f"/music/AC/AC{SLASH}DC - Back in Black.mp3"

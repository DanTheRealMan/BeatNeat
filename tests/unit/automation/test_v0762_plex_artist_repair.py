"""v0.7.62: Plex artist items against their tracks' tags - audit, repair, verify, Undo, journal.

The Plex server is a synthetic in-process
fake (section 1) that lists artists and tracks, reads artist items with their field locks, edits
an artist's title and sort title with their locks, removes and restores agent matches, and
re-parents a track to the artist and album named by Plex's reparenting fields (creating them, or
ignoring the edit for tracks it "files back"). Non-ASCII names are built with ``chr``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
)
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_repair_operations import (
    PlexArtistRepairOperations,
    invalidate_plex_artist_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_artist_repair_repository import PlexArtistRepairEventStore
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

HYPHEN = chr(0x2010)
APOSTROPHE = chr(0x2019)
JAY_STYLED = "JA" + chr(0x178) + "-Z"
JAY = "Jay" + HYPHEN + "Z"
ALAN = "Alan O" + APOSTROPHE + "Day"
SUPPE = "Franz von Supp" + chr(0xE9)
JAY_GUID = "plex://artist/5d07bbfc403c6402904a5cd8"
DAN_GUID = "mbid://91937055-3f88-47d7-a805-05ebabed5569"


def write_mp3(path: Path, *, title: str, artist: str, album_artist: str, album: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=[album_artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TRCK(encoding=3, text=["1/9"]))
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


class FakePlex:
    """Artists, albums and tracks of a synthetic Plex music library (section 1)."""

    def __init__(self) -> None:
        self.artists: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, str]] = {}
        self.tracks: dict[str, dict[str, str]] = {}
        self.requests: list[tuple[str, str, dict[str, list[str]]]] = []
        self.next_key = 900_000
        self.refuse_edits = False
        self.keep_match_on_unmatch = False
        self.ignore_reparent: set[str] = set()
        self.refuse_match = False

    def artist(
        self,
        key: str,
        title: str,
        guid: str | None = None,
        *,
        title_sort: str | None = None,
        locked: tuple[str, ...] = (),
    ) -> None:
        self.artists[key] = {
            "title": title,
            "titleSort": title_sort,
            "guid": guid or f"local://{key}",
            "locked": set(locked),
        }

    def album(self, key: str, artist: str, title: str) -> None:
        self.albums[key] = {"artist": artist, "title": title}

    def track(self, key: str, album: str, file: str) -> None:
        self.tracks[key] = {"album": album, "file": file}

    def artist_of(self, track: str) -> str:
        return self.albums[self.tracks[track]["album"]]["artist"]

    def _new_key(self) -> str:
        self.next_key += 1
        return str(self.next_key)

    def _artist_item(self, key: str) -> dict[str, Any]:
        artist = self.artists[key]
        item: dict[str, Any] = {
            "ratingKey": key,
            "title": artist["title"],
            "guid": artist["guid"],
            "type": "artist",
            "childCount": sum(album["artist"] == key for album in self.albums.values()),
        }
        if artist["titleSort"] is not None:
            item["titleSort"] = artist["titleSort"]
        if artist["locked"]:
            item["Field"] = [{"name": name, "locked": True} for name in sorted(artist["locked"])]
        return item

    def _track_item(self, key: str) -> dict[str, Any]:
        track = self.tracks[key]
        album = self.albums[track["album"]]
        return {
            "ratingKey": key,
            "type": "track",
            "parentRatingKey": track["album"],
            "grandparentRatingKey": album["artist"],
            "title": PurePosixPath(track["file"]).stem,
            "parentTitle": album["title"],
            "grandparentTitle": self.artists[album["artist"]]["title"],
            "Media": [{"Part": [{"file": track["file"]}]}],
        }

    @staticmethod
    def _container(items: list[dict[str, Any]]) -> bytes:
        return json.dumps({"MediaContainer": {"Metadata": items, "librarySectionID": "1"}}).encode()

    def _page(self, items: list[dict[str, Any]], headers: Mapping[str, str]) -> bytes:
        start = int(headers.get("X-Plex-Container-Start", "0"))
        size = int(headers.get("X-Plex-Container-Size", "100000"))
        return self._container(items[start : start + size])

    def writes(self) -> list[tuple[str, str, dict[str, list[str]]]]:
        return [request for request in self.requests if request[0] != "GET"]

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        self.requests.append((method, path, query))
        parts = path.split("/")
        if method == "PUT":
            if self.refuse_edits:
                raise PlexIntegrationError("Plex rejected the request with HTTP 400.")
            if path == "/library/sections/1/all" and query["type"] == ["8"]:
                artist = self.artists[query["id"][0]]
                for field in ("title", "titleSort"):
                    if f"{field}.value" in query:
                        artist[field] = query[f"{field}.value"][0]
                    if f"{field}.locked" in query:
                        if query[f"{field}.locked"] == ["1"]:
                            artist["locked"].add(field)
                        else:
                            artist["locked"].discard(field)
                return b""
            if path == "/library/sections/1/all" and query["type"] == ["10"]:
                track = query["id"][0]
                if track in self.ignore_reparent:
                    return b""
                title = query["artist.title.value"][0]
                artist = next((k for k, a in self.artists.items() if a["title"] == title), None)
                if artist is None:
                    artist = self._new_key()
                    self.artist(artist, title)
                album_title = query["album.title.value"][0]
                album = next(
                    (
                        k
                        for k, a in self.albums.items()
                        if a["artist"] == artist and a["title"] == album_title
                    ),
                    None,
                )
                if album is None:
                    album = self._new_key()
                    self.album(album, artist, album_title)
                self.tracks[track]["album"] = album
                return b""
            if path.endswith("/unmatch"):
                if not self.keep_match_on_unmatch:
                    self.artists[parts[3]]["guid"] = f"tv.plex.agents.none://{parts[3]}"
                return b""
            if path.endswith("/match"):
                if self.refuse_match:
                    raise PlexIntegrationError("Plex rejected the request with HTTP 400.")
                artist = self.artists[parts[3]]
                artist["guid"] = query["guid"][0]
                if "title" not in artist["locked"]:
                    artist["title"] = query["name"][0]
                return b""
            raise AssertionError((method, path))
        assert method == "GET", (method, path)
        if path == "/":
            return b'{"MediaContainer":{"machineIdentifier":"music"}}'
        if path == "/library/sections/1/all":
            if query["type"] == ["8"]:
                keys = sorted(self.artists, key=int)
                return self._page([self._artist_item(key) for key in keys], headers)
            assert query["type"] == ["10"]
            keys = sorted(self.tracks, key=int)
            return self._page([self._track_item(key) for key in keys], headers)
        if path.endswith("/allLeaves"):
            keys = [key for key in sorted(self.tracks, key=int) if self.artist_of(key) == parts[3]]
            return self._page([self._track_item(key) for key in keys], headers)
        if path.startswith("/library/metadata/"):
            ids = parts[3].split(",")
            items = [
                self._artist_item(key) if key in self.artists else self._track_item(key)
                for key in ids
                if key in self.artists or key in self.tracks
            ]
            if not items:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            return self._container(items)
        raise AssertionError(path)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(PlexArtistRepairOperations, "verify_delays_seconds", (0.0, 0.0))
    monkeypatch.setattr(PlexArtistRepairOperations, "unmatch_delays_seconds", (0.0, 0.0))


FILES = {
    "Jay/Jay-Z - Izzo.mp3": ("Izzo", JAY, JAY, "The Blueprint"),
    "Jay/Jay-Z - Girls.mp3": ("Girls", JAY, JAY, "The Blueprint"),
    "Alan/Alan O'Day - Undercover Angel.mp3": ("Undercover Angel", ALAN, ALAN, "Appetizers"),
    "Peter/Peter Yarrow - Weave Me.mp3": ("Weave Me", "Peter Yarrow", "Peter Yarrow", "Peter"),
    "Peter/Peter Yarrow - Mary.mp3": ("Mary", "Peter Yarrow", "Peter Yarrow", "Peter"),
    "Peter/Stray - Lost.mp3": ("Lost", "The Strays", "The Strays", "Stray Songs"),
    "VA/Suppe - Light Cavalry.mp3": ("Light Cavalry", SUPPE, SUPPE, "Overtures"),
    "VA/Various - Theme.mp3": ("Theme", "Various Artists", "Various Artists", "Overtures"),
}


def _library(tmp_path: Path, **settings_update: Any) -> tuple[AutomationService, FakePlex, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    for relative, (title, artist, album_artist, album) in FILES.items():
        write_mp3(
            library / relative, title=title, artist=artist, album_artist=album_artist, album=album
        )
    service.add_root(library)
    service.scan(roots=[library])
    plex = FakePlex()
    plex.artist("185471", JAY_STYLED, JAY_GUID, title_sort=JAY)
    plex.album("1001", "185471", "The Blueprint")
    plex.track("299842", "1001", "/music/Jay/Jay-Z - Izzo.mp3")
    plex.track("299805", "1001", "/music/Jay/Jay-Z - Girls.mp3")
    plex.artist("310614", "Dan O'Day", DAN_GUID)
    plex.album("1002", "310614", "Appetizers")
    plex.track("292614", "1002", "/music/Alan/Alan O'Day - Undercover Angel.mp3")
    plex.artist("500", "Peter Yarrow", "plex://artist/yarrow")
    plex.album("1003", "500", "Peter")
    plex.track("11", "1003", "/music/Peter/Peter Yarrow - Weave Me.mp3")
    plex.track("12", "1003", "/music/Peter/Peter Yarrow - Mary.mp3")
    plex.album("1004", "500", "Stray Songs")
    plex.track("13", "1004", "/music/Peter/Stray - Lost.mp3")
    plex.artist("21", "Various Artists")
    plex.album("1005", "21", "Overtures")
    plex.track("14", "1005", "/music/VA/Suppe - Light Cavalry.mp3")
    plex.track("15", "1005", "/music/VA/Various - Theme.mp3")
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
    return service, plex, library


def _items(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["rating_key"]: item for item in result["items"]}


def test_the_audit_classifies_every_item_pages_reports_and_never_writes(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    result = service.audit_plex_artists(classes=["ok", *("title_differs", "unrelated", "mixed")])
    items = _items(result)
    assert result["read_only"] is True and plex.writes() == []
    jay = items["185471"]
    assert (jay["class"], jay["relation"], jay["agent_matched"], jay["guid"]) == (
        "title_differs",
        "diacritics",
        True,
        JAY_GUID,
    )
    assert (
        jay["plan"]["remedy"] == "retitle" and jay["next_action"] == "plex.artists.repair.preview"
    )
    assert jay["identities"][0]["canonical"] == JAY
    dan = items["310614"]
    assert (dan["class"], dan["plan"]["remedy"]) == ("unrelated", "unmatch+retitle")
    peter = items["500"]
    assert (peter["class"], peter["plan"]["remedy"]) == ("mixed", "refile")
    (step,) = peter["plan"]["steps"]
    assert [track["rating_key"] for track in step["tracks"]] == ["13"]
    assert step["tracks"][0]["album_artist"] == "The Strays"
    various = items["21"]
    assert various["class"] == "mixed" and various["repairable"] is False
    assert various["plan"]["blockers"][0]["code"] == "various_artists_container"
    assert various["next_action"] == "plex.misfiled.list"
    summary = result["summary"]
    assert summary["class_counts"]["title_differs"] == 1
    assert summary["repairable_items"] == 3
    assert result["sources"]["plex"] == {
        "artists": 4,
        "agent_matched": 3,
        "tracks": 8,
        "tracks_without_artist": 0,
        "catalog_cached": False,
        "catalog_seconds": result["sources"]["plex"]["catalog_seconds"],
    }

    default = service.audit_plex_artists()
    assert set(_items(default)) == {"185471", "310614", "500", "21"}
    assert [item["rating_key"] for item in service.audit_plex_artists(query="o'day")["items"]] == [
        "310614"
    ]
    repairable = service.audit_plex_artists(repairable_only=True, limit=1)
    assert repairable["count"] == 1 and repairable["total"] == 3 and repairable["next_offset"] == 1
    assert service.audit_plex_artists(rating_keys=["21"])["items"][0]["rating_key"] == "21"
    assert service.audit_plex_artists(classes=["ok"])["count"] == 0
    reported = service.audit_plex_artists(report=True, limit=2)
    lines = [
        json.loads(line)
        for line in Path(reported["report"]["path"]).read_text(encoding="utf-8").splitlines()
    ]
    assert [line["kind"] for line in lines] == ["header", *["item"] * 4, "summary"]
    assert reported["count"] == 2 and reported["next_offset"] is None
    assert plex.writes() == []
    with pytest.raises(ValueError, match="classes"):
        service.audit_plex_artists(classes=["broken"])
    with pytest.raises(ValueError, match="1-500"):
        service.audit_plex_artists(limit=501)
    with pytest.raises(ValueError, match="rating keys"):
        service.audit_plex_artists(rating_keys=["1/2"])


def test_the_jay_z_item_is_retitled_locked_verified_journaled_and_undone(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["185471", "21", "999"])
    assert plex.writes() == []
    assert preview["item_count"] == 1 and preview["step_counts"] == {"retitle": 1}
    (entry,) = preview["items"]
    assert entry["before"] == {
        "rating_key": "185471",
        "title": JAY_STYLED,
        "title_sort": JAY,
        "guid": JAY_GUID,
        "agent_matched": True,
        "title_locked": False,
        "title_sort_locked": False,
    }
    assert entry["track_rating_keys"] == ["299805", "299842"]
    assert {item["rating_key"]: item["reason"] for item in preview["refused"]} == {
        "21": "not_repairable",
        "999": "not_found",
    }
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_artist_repair(["185471"], confirmation_id="0" * 64)
    assert plex.writes() == []

    result = service.execute_plex_artist_repair(
        ["185471", "21", "999"], confirmation_id=preview["confirmation_id"]
    )
    assert result["status"] == "completed" and result["verified_count"] == 1
    assert result["media_files_changed"] is False
    artist = plex.artists["185471"]
    assert (artist["title"], artist["guid"], artist["locked"]) == (JAY, JAY_GUID, {"title"})
    assert artist["titleSort"] == JAY  # the sort title already was the canonical spelling
    (outcome,) = result["items"]
    assert outcome["verification"]["title_set"] and outcome["verification"]["tracks_kept"]
    edit = next(request for request in plex.writes())
    assert edit[2]["title.value"] == [JAY] and edit[2]["title.locked"] == ["1"]
    assert "titleSort.value" not in edit[2]
    store = PlexArtistRepairEventStore(service.session_factory)
    operation = store.operation(outcome["operation_id"])
    assert operation is not None and operation.state == "VERIFIED"
    assert [event.event_type for event in store.events(outcome["operation_id"])] == [
        "STARTED",
        "STEP",
        "VERIFIED",
    ]
    assert operation.before["title"] == JAY_STYLED and operation.undo_available
    journal = service.plex_artist_repair_journal(rating_key="185471")
    assert journal["count"] == 1 and journal["items"][0]["state"] == "VERIFIED"
    activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=5)
    assert any("Plex artist repair" in event.message for event in activity)
    # The repaired item audits as ok now.
    audited = service.audit_plex_artists(rating_keys=["185471"], refresh=True)
    assert audited["items"][0]["class"] == "ok"
    # The title is locked by this repair, so a later repair of the item is not refused for it.
    assert service.preview_plex_artist_repair(["185471"])["refused"][0]["blockers"][0]["code"] == (
        "nothing_to_repair"
    )

    undone = service.undo_plex_artist_repair(result["batch_id"])
    assert undone["status"] == "completed" and undone["undone_count"] == 1
    assert (artist["title"], artist["locked"], artist["guid"]) == (JAY_STYLED, set(), JAY_GUID)
    assert store.operation(outcome["operation_id"]).state == "UNDONE"  # type: ignore[union-attr]
    again = service.undo_plex_artist_repair(outcome["operation_id"])
    assert again["items"][0]["outcome"] == "skipped"
    with pytest.raises(ValueError, match="No Plex artist repair"):
        service.undo_plex_artist_repair("e" * 32)
    with pytest.raises(ValueError, match="32 lowercase hex"):
        service.undo_plex_artist_repair("nope")


def test_another_acts_item_is_unmatched_retitled_and_its_match_restored_by_undo(
    tmp_path: Path,
) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["310614"])
    assert [step["kind"] for step in preview["items"][0]["plan"]["steps"]] == [
        "unmatch",
        "retitle",
    ]
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    artist = plex.artists["310614"]
    assert (artist["title"], artist["guid"]) == (ALAN, "tv.plex.agents.none://310614")
    assert result["items"][0]["verification"]["agent_match_removed"] is True
    assert [request[1] for request in plex.writes()] == [
        "/library/metadata/310614/unmatch",
        "/library/sections/1/all",
    ]
    undone = service.undo_plex_artist_repair(result["items"][0]["operation_id"])
    assert undone["items"][0]["actions"] == ["title_restored", "match_restored"]
    assert (artist["title"], artist["guid"], artist["locked"]) == ("Dan O'Day", DAN_GUID, set())
    match = plex.writes()[-1]
    assert match[1] == "/library/metadata/310614/match"
    assert match[2] == {"guid": [DAN_GUID], "name": ["Dan O'Day"]}


@pytest.mark.parametrize("key", ["310614", "185471"])
def test_undo_keeps_a_new_match_before_writing_any_field(tmp_path: Path, key: str) -> None:
    service, plex, _ = _library(tmp_path)
    plan = service.preview_plex_artist_repair([key])
    result = service.execute_plex_artist_repair([key], confirmation_id=plan["confirmation_id"])
    artist = plex.artists[key]
    artist["guid"] = "plex://artist/new-choice"
    writes = plex.writes()
    [item] = service.undo_plex_artist_repair(result["batch_id"])["items"]
    assert plex.writes() == writes
    assert artist["guid"] == "plex://artist/new-choice"
    assert item["outcome"] == "refused" and not item.get("can_retry")
    assert item["changed_fields"] == ["guid"] and "match" in item["message"]
    # The service can also run under a draft catalog, outside the artist page.
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_tools_plex as words

    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            [translated] = service.undo_plex_artist_repair(result["batch_id"])["items"]
            assert translated["message"] == words.PLEX_ARTISTS_UNDO_CHECK(
                artist=artist["title"], fields=words.PLEX_ARTISTS_MATCH()
            )
    assert plex.writes() == writes


def test_undo_checks_values_after_an_unmatch_even_if_retitle_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _ = _library(tmp_path)
    original = plex._artist_item

    def read(key: str) -> dict[str, Any]:
        if key == "310614" and "none://" in plex.artists[key]["guid"]:
            plex.refuse_edits = True
        return original(key)

    monkeypatch.setattr(plex, "_artist_item", read)
    plan = service.preview_plex_artist_repair(["310614"])
    result = service.execute_plex_artist_repair(["310614"], confirmation_id=plan["confirmation_id"])
    assert result["failed_count"] == 1
    artist = plex.artists["310614"]
    assert "none://" in artist["guid"]
    monkeypatch.setattr(plex, "_artist_item", original)
    plex.refuse_edits = False
    artist["title"] = "Harbour"
    artist["locked"].add("titleSort")
    writes = plex.writes()
    [item] = service.undo_plex_artist_repair(result["batch_id"])["items"]
    assert plex.writes() == writes
    assert item["outcome"] == "refused"
    assert set(item["changed_fields"]) == {"title", "title_sort_locked"}


def test_undo_checks_the_match_again_between_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, plex, _ = _library(tmp_path)
    plan = service.preview_plex_artist_repair(["310614"])
    result = service.execute_plex_artist_repair(["310614"], confirmation_id=plan["confirmation_id"])
    artist = plex.artists["310614"]
    original = plex._artist_item

    def read(key: str) -> dict[str, Any]:
        if not artist["locked"]:
            artist["guid"] = "plex://artist/new-choice"
        return original(key)

    monkeypatch.setattr(plex, "_artist_item", read)
    writes = len(plex.writes())
    [item] = service.undo_plex_artist_repair(result["batch_id"])["items"]
    assert len(plex.writes()) == writes + 1
    assert item["actions"] == ["title_restored"] and not item.get("can_retry")
    assert item["changed_fields"] == ["guid"]


def test_blank_sort_is_left_alone_on_a_plain_name_change(tmp_path: Path) -> None:
    service, plex, _root = _library(tmp_path)
    artist = plex.artists["185471"]
    artist["titleSort"] = None
    preview = service.preview_plex_artist_repair(["185471"])
    result = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=preview["confirmation_id"]
    )
    assert result["verified_count"] == 1
    assert "185471" not in service._plex_artists()._sort_followups()
    undone = service.undo_plex_artist_repair(result["items"][0]["operation_id"])
    assert undone["items"][0]["outcome"] == "undone"
    assert artist["titleSort"] is None and artist["locked"] == set()
    assert not any(k.startswith("titleSort.") for _, _, q in plex.writes() for k in q)


@pytest.mark.parametrize("ignored", ["", "titleSort.locked", "titleSort.value", "guid"])
def test_undo_reads_back_even_an_empty_sort_and_both_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignored: str
) -> None:
    service, plex, _root = _library(tmp_path)
    artist = plex.artists["185471"]
    artist["titleSort"] = None
    # A separate sort form is needed here, as with a leading article.
    monkeypatch.setattr("beatneat.domain.plex_artist_repair.sort_title", lambda _: "River, The")
    preview = service.preview_plex_artist_repair(["185471"])
    result = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=preview["confirmation_id"]
    )
    assert artist["titleSort"] == "River, The"
    original = plex._artist_item

    def read(key: str) -> dict[str, Any]:
        if not artist["locked"] and ignored:
            if ignored == "titleSort.locked":
                artist["locked"].add("titleSort")
            elif ignored == "titleSort.value":
                artist["titleSort"] = artist["title"]
            else:
                artist["guid"] = "local://999"
        return original(key)

    monkeypatch.setattr(plex, "_artist_item", read)
    undone = service.undo_plex_artist_repair(result["items"][0]["operation_id"])
    assert undone["items"][0]["outcome"] == ("unverified" if ignored else "undone")
    assert not undone["items"][0].get("can_retry")
    assert plex.writes()[-1][2]["titleSort.value"] == [""]
    if not ignored:
        assert artist["titleSort"] == "" and not artist["locked"]


def test_undo_refuses_a_sort_that_changed_after_repair(tmp_path: Path) -> None:
    service, plex, _ = _library(tmp_path)
    artist = plex.artists["185471"]
    artist["titleSort"] = "Old  order"
    preview = service.preview_plex_artist_repair(["185471"])
    result = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=preview["confirmation_id"]
    )
    artist["titleSort"] = "Another order"
    operation = result["items"][0]["operation_id"]
    assert service.undo_plex_artist_repair(operation)["items"][0]["outcome"] == "refused"
    assert artist["titleSort"] == "Another order"
    artist["titleSort"] = artist["title"]
    assert service.undo_plex_artist_repair(operation)["items"][0]["outcome"] == "undone"
    assert artist["titleSort"] == "Old  order"


def test_settings_keep_the_match_leave_titles_unlocked_or_report_only(tmp_path: Path) -> None:
    service, plex, _library_root = _library(
        tmp_path,
        plex_artist_repair_unmatch_contradicting=False,
        plex_artist_repair_lock_titles=False,
        plex_artist_repair_refile_tracks=False,
    )
    preview = service.preview_plex_artist_repair(["310614", "500"])
    (entry,) = preview["items"]
    assert [step["kind"] for step in entry["plan"]["steps"]] == ["retitle"]
    assert entry["plan"]["steps"][0]["lock"] is False
    assert preview["refused"][0]["blockers"][0]["code"] == "refile_disabled"
    assert preview["settings"]["plex_artist_repair_unmatch_contradicting"] is False
    service.execute_plex_artist_repair(["310614"], confirmation_id=preview["confirmation_id"])
    artist = plex.artists["310614"]
    assert (artist["title"], artist["guid"], artist["locked"]) == (ALAN, DAN_GUID, set())


def test_a_mixed_item_re_files_the_other_acts_track_by_its_tags(tmp_path: Path) -> None:
    service, plex, library = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["500"])
    result = service.execute_plex_artist_repair(["500"], confirmation_id=preview["confirmation_id"])
    assert result["verified_count"] == 1
    moved_to = plex.artist_of("13")
    assert moved_to != "500" and plex.artists[moved_to]["title"] == "The Strays"
    assert {plex.artist_of("11"), plex.artist_of("12")} == {"500"}
    (outcome,) = result["items"]
    assert outcome["verification"]["refiled_verified_count"] == 1
    assert result["refiled_paths"] == [str(library / "Peter" / "Stray - Lost.mp3")]
    assert result["next_actions"][0]["operation"] == "plex.sync.preview"
    reparent = plex.writes()[0][2]
    assert reparent["artist.title.value"] == ["The Strays"]
    assert reparent["album.title.value"] == ["Stray Songs"]
    assert "originalTitle.value" not in reparent and "title.value" not in reparent
    undone = service.undo_plex_artist_repair(result["batch_id"])
    assert undone["items"][0]["outcome"] == "skipped"
    assert undone["items"][0]["refiled_tracks_left"][0]["rating_key"] == "13"
    assert plex.artist_of("13") == moved_to


def test_a_track_plex_files_back_is_reported_unverified(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    plex.ignore_reparent.add("13")
    preview = service.preview_plex_artist_repair(["500"])
    result = service.execute_plex_artist_repair(["500"], confirmation_id=preview["confirmation_id"])
    (outcome,) = result["items"]
    assert outcome["outcome"] == "unverified" and result["status"] == "attention"
    assert outcome["verification"]["refiled_tracks_still_here"] == ["13"]
    assert (
        PlexArtistRepairEventStore(service.session_factory).operation(outcome["operation_id"]).state  # type: ignore[union-attr]
        == "UNVERIFIED"
    )


def test_refusals_and_unconfirmed_unmatches_stop_before_the_next_step(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    plex.keep_match_on_unmatch = True
    preview = service.preview_plex_artist_repair(["310614"])
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    (outcome,) = result["items"]
    assert outcome["outcome"] == "failed" and "still shows" in outcome["message"]
    assert [request[1] for request in plex.writes()] == ["/library/metadata/310614/unmatch"]
    assert plex.artists["310614"]["title"] == "Dan O'Day"
    events = PlexArtistRepairEventStore(service.session_factory).events(outcome["operation_id"])
    assert [event.event_type for event in events] == ["STARTED", "STEP", "FAILED"]

    plex.keep_match_on_unmatch = False
    plex.refuse_edits = True
    invalidate_plex_artist_cache()
    preview = service.preview_plex_artist_repair(["185471"])
    result = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=preview["confirmation_id"]
    )
    assert result["failed_count"] == 1 and "HTTP 400" in result["items"][0]["message"]
    assert plex.artists["185471"]["title"] == JAY_STYLED


def test_a_change_since_the_preview_or_a_users_lock_refuses(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["185471"])
    plex.artists["185471"]["titleSort"] = "Jay Z"
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_artist_repair(["185471"], confirmation_id=preview["confirmation_id"])
    plex.tracks["299842"]["album"] = "1002"
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_plex_artist_repair(["185471"], confirmation_id=preview["confirmation_id"])
    assert plex.writes() == []

    plex.tracks["299842"]["album"] = "1001"
    plex.artists["185471"]["locked"].add("title")
    refused = service.preview_plex_artist_repair(["185471"])
    assert refused["confirmation_id"] is None
    assert refused["refused"][0]["blockers"][0]["code"] == "title_locked"
    with pytest.raises(ValueError, match="nothing was sent"):
        service.execute_plex_artist_repair(["185471"], confirmation_id="0" * 64)


def test_undo_refuses_an_item_whose_title_changed_since_the_repair(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["185471"])
    result = service.execute_plex_artist_repair(
        ["185471"], confirmation_id=preview["confirmation_id"]
    )
    plex.artists["185471"]["title"] = "Shawn Carter"
    undone = service.undo_plex_artist_repair(result["batch_id"])
    assert undone["items"][0]["outcome"] == "refused"
    assert plex.artists["185471"]["title"] == "Shawn Carter"


def test_the_preview_bounds_and_a_plex_failure_are_refusals(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    with pytest.raises(ValueError, match="1-256 distinct"):
        service.preview_plex_artist_repair([])
    with pytest.raises(ValueError, match="1-256 distinct"):
        service.preview_plex_artist_repair(["1", "1"])
    with pytest.raises(ValueError, match="1-256 distinct"):
        service.preview_plex_artist_repair([str(index) for index in range(257)])
    with pytest.raises(ValueError, match="batch_id"):
        service.plex_artist_repair_journal(batch_id="x")
    original = plex.__call__

    def broken(method: str, url: str, headers: Mapping[str, str], t: float, m: int) -> bytes:
        if "allLeaves" in url:
            raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
        return original(method, url, headers, t, m)

    service.audit_plex_artists()  # the catalog is read before the failure
    plex.__call__ = broken  # type: ignore[method-assign]
    client = PlexClient("http://127.0.0.1:32400", transport=broken)
    settings, _client, mapper = service._configured_plex()
    service._configured_plex = lambda **_kwargs: (settings, client, mapper)  # type: ignore[method-assign]
    preview = service.preview_plex_artist_repair(["185471"])
    assert preview["refused"][0]["reason"] == "membership_unreadable"


def test_a_partial_undo_is_journaled_and_a_retry_finishes_it(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    preview = service.preview_plex_artist_repair(["310614"])
    result = service.execute_plex_artist_repair(
        ["310614"], confirmation_id=preview["confirmation_id"]
    )
    operation_id = result["items"][0]["operation_id"]
    plex.refuse_match = True
    failed = service.undo_plex_artist_repair(operation_id)
    assert failed["items"][0]["outcome"] == "failed"
    assert failed["items"][0]["actions"] == ["title_restored"]
    assert failed["items"][0]["can_retry"]
    artist = plex.artists["310614"]
    assert (artist["title"], artist["guid"]) == ("Dan O'Day", "tv.plex.agents.none://310614")
    store = PlexArtistRepairEventStore(service.session_factory)
    assert store.operation(operation_id).state == "UNDO_FAILED"  # type: ignore[union-attr]

    plex.refuse_match = False
    retried = service.undo_plex_artist_repair(operation_id)
    assert retried["items"][0]["outcome"] == "undone"
    assert retried["items"][0]["actions"] == ["match_restored"]
    assert (artist["title"], artist["guid"]) == ("Dan O'Day", DAN_GUID)
    assert store.operation(operation_id).state == "UNDONE"  # type: ignore[union-attr]

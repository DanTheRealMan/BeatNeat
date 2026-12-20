"""0.8.x (unreleased): Plex ratings and plays follow renamed files.

Plex indexes a renamed file as a new item: a listener's rating, plays and last-played time stay
only when Plex matches it to the same ``plex://`` guid, and its collections and labels never
follow. Before a write renames or moves a file its Plex item's user data is journaled
(``rename_user_data_events``); the Plex synchronization that indexes the new path gives it to the
new item. Synthetic files, a temporary database and an in-process fake Plex; no Plex is contacted.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper, _json
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex

from beatneat.application.plex_integration import PlexClient
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_repair_journal import RENAME_USER_DATA_SPEC, RepairJournal


class _Library:
    def __init__(self, service: AutomationService, music: Path, plex: UserDataPlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex

    def file(self, name: str) -> Path:
        path = self.music / name
        path.write_bytes(b"synthetic-audio-" + name.encode())
        return path

    def plex_path(self, path: Path) -> str:
        return Mapper(self.music).to_plex(path)

    def rename(self, source: Path, name: str, *, kind: str = "review.apply") -> dict[str, Any]:
        target = source.with_name(name)
        with self.service._plex_playlists().scope([source], operation_kind=kind) as carry:
            os.rename(source, target)
            carry.moved(source, target)
        summary = carry.summary()
        assert summary is not None
        return summary

    def index(self, old_key: str | None, new_key: str, path: Path, guid: str | None = None) -> None:
        """Plex's scan: the old item is purged, the renamed file becomes a new item."""

        if old_key is not None:
            self.plex.purge(old_key)
        self.plex.add_track(new_key, self.plex_path(path), guid)

    def sync(self, path: Path, key: str) -> dict[str, Any] | None:
        return self.service._rename_user_data().apply_after_sync(
            {"items": [{"source_path": str(path), "rating_key": key}]}
        )

    def entries(self) -> dict[str, Any]:
        journal = RepairJournal(self.service.session_factory, RENAME_USER_DATA_SPEC)
        return {entry.scope: entry for entry in journal.list_recent(limit=100)}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    plex = UserDataPlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, Mapper(music))
    )
    try:
        yield _Library(service, music, plex)
    finally:
        service.close()


def _rated(library: _Library, name: str, key: str, guid: str | None = None) -> Path:
    path = library.file(name)
    library.plex.add_track(key, library.plex_path(path), guid)
    library.plex.set_user(
        key,
        userRating=8.0,
        viewCount=5,
        lastViewedAt=1792537644,
        skipCount=2,
        collection=["Road Trip"],
        label=["Party"],
        locked=["collection", "label"],
    )
    return path


def test_a_renamed_files_rating_plays_and_tags_follow_it_and_are_undone(
    library: _Library,
) -> None:
    old = _rated(library, "23 Still.mp3", "201")

    summary = library.rename(old, "Commodores - Still.mp3")
    new = old.with_name("Commodores - Still.mp3")

    user_data = summary["user_data"]
    assert user_data["recorded_count"] == 1 and user_data["moved_count"] == 1
    assert user_data["status"] == "recorded"
    entry = library.entries()[str(old)]
    assert entry.state == "MOVED" and entry.outcome["successor_path"] == str(new)
    assert entry.started["sources"][0]["plex"]["user_rating"] == 8.0
    assert library.plex.writes() == []  # nothing is written before Plex indexes the new path

    library.index("201", "305", new)
    result = library.sync(new, "305")

    assert result is not None and result["counts"] == {"CARRIED": 1}
    carried = library.plex.user["305"]
    assert carried["userRating"] == 8.0
    assert carried["viewCount"] == 5
    assert carried["tags"] == {"collection": ["Road Trip"], "label": ["Party"]}
    entry = library.entries()[str(old)]
    assert entry.state == "CARRIED"
    assert entry.outcome["applied"]["plays_added"] == 5
    assert entry.outcome["applied"]["target_rating_key"] == "305"
    # A second synchronization of the same file carries nothing again.
    assert library.sync(new, "305") is None

    undone = library.service.invoke("plex.renames.user_data.undo", {"operation_id": entry.run_id})

    assert undone["undone_count"] == 1
    assert library.plex.user["305"]["userRating"] is None
    assert library.plex.user["305"]["viewCount"] == 0
    assert library.plex.user["305"]["tags"] == {"collection": [], "label": []}
    assert library.entries()[str(old)].state == "UNDONE"


def test_a_same_guid_match_keeps_rating_and_plays_and_gets_only_the_tags(
    library: _Library,
) -> None:
    old = _rated(library, "06 The Warrior.mp3", "29747", "plex://track/warrior")
    library.rename(old, "Scandal - The Warrior.mp3")
    new = old.with_name("Scandal - The Warrior.mp3")
    library.index("29747", "30314", new, "plex://track/warrior")
    # Plex keys a listener's rating and plays by guid: the new item shows them already.
    library.plex.set_user("30314", userRating=8.0, viewCount=5)

    result = library.sync(new, "30314")

    assert result is not None and result["counts"] == {"CARRIED": 1}
    assert library.plex.user["30314"]["viewCount"] == 5  # no play is added twice
    assert library.plex.user["30314"]["tags"] == {"collection": ["Road Trip"], "label": ["Party"]}
    (item,) = result["items"]
    assert item["applied"]["plays_added"] == 0 and item["applied"]["rating"] is None


def test_nothing_to_add_ends_not_needed(library: _Library) -> None:
    path = library.file("Toto - Africa.mp3")
    library.plex.add_track("400", library.plex_path(path), "plex://track/africa")
    library.plex.set_user("400", userRating=10.0, viewCount=3)
    library.rename(path, "Toto - Africa (Remastered).mp3")
    new = path.with_name("Toto - Africa (Remastered).mp3")
    library.index("400", "401", new, "plex://track/africa")
    library.plex.set_user("401", userRating=10.0, viewCount=3)

    result = library.sync(new, "401")

    assert result is not None and result["counts"] == {"NOT_NEEDED": 1}
    assert library.plex.writes() == []
    assert library.entries()[str(path)].state == "NOT_NEEDED"


def test_items_without_user_data_and_files_that_do_not_move_record_nothing_lasting(
    library: _Library,
) -> None:
    plain = library.file("Plain.mp3")
    library.plex.add_track("500", library.plex_path(plain))
    summary = library.rename(plain, "Plain (renamed).mp3")
    assert "user_data" not in summary
    assert library.entries() == {}

    kept = _rated(library, "Kept.mp3", "501")
    with library.service._plex_playlists().scope([kept], operation_kind="review.apply") as carry:
        pass  # the write failed before the move
    assert carry.summary() is not None
    assert library.entries()[str(kept)].state == "ABANDONED"


def test_off_and_removals_record_nothing(library: _Library) -> None:
    removed = _rated(library, "Copy.mp3", "600")
    with library.service._plex_playlists().scope(
        [removed], operation_kind="library.delete"
    ) as carry:
        removed.unlink()
        carry.moved(removed, None)
    assert library.entries() == {}

    library.service.update_settings({"plex_rename_user_data_carry": "off"})
    renamed = _rated(library, "Off.mp3", "601")
    summary = library.rename(renamed, "Off (renamed).mp3")
    assert "user_data" not in summary
    assert library.entries() == {}


def test_an_unreadable_plex_never_blocks_the_rename(library: _Library) -> None:
    old = _rated(library, "Unread.mp3", "700")
    library.plex.fail_reads = True

    summary = library.rename(old, "Unread (renamed).mp3")

    assert old.with_name("Unread (renamed).mp3").is_file()
    assert summary["user_data"]["status"] == "capture_failed"
    assert "were not recorded" in summary["user_data"]["message"]
    assert library.entries() == {}


def test_a_failed_carry_is_tried_again_by_the_next_synchronization(library: _Library) -> None:
    path = library.file("Plays.mp3")
    library.plex.add_track("800", library.plex_path(path))
    library.plex.set_user("800", viewCount=4)
    library.rename(path, "Plays (renamed).mp3")
    new = path.with_name("Plays (renamed).mp3")
    library.index("800", "801", new)
    library.plex.fail_scrobbles_after = 0

    first = library.sync(new, "801")

    assert first is not None and first["counts"] == {"FAILED": 1}
    library.plex.fail_scrobbles_after = None
    second = library.sync(new, "801")
    assert second is not None and second["counts"] == {"CARRIED": 1}
    assert library.plex.user["801"]["viewCount"] == 4


def test_a_file_renamed_again_before_plex_indexed_it_takes_its_data_along(
    library: _Library,
) -> None:
    first = _rated(library, "Again.mp3", "900")
    library.rename(first, "Again 2.mp3")
    second = first.with_name("Again 2.mp3")
    library.plex.purge("900")  # Plex never indexed "Again 2.mp3"

    summary = library.rename(second, "Again 3.mp3", kind="library.rename")
    third = first.with_name("Again 3.mp3")

    assert summary["user_data"]["superseded_count"] == 1
    entries = library.entries()
    assert entries[str(first)].state == "NOT_NEEDED"
    assert entries[str(first)].outcome["reason"] == "moved_again"
    assert entries[str(second)].state == "MOVED"
    library.index(None, "902", third)
    result = library.sync(third, "902")
    assert result is not None and result["counts"] == {"CARRIED": 1}
    assert library.plex.user["902"]["userRating"] == 8.0
    assert library.plex.user["902"]["viewCount"] == 5


def test_the_manual_carry_finds_a_file_plex_indexed_on_its_own(library: _Library) -> None:
    old = _rated(library, "Own.mp3", "1000")
    library.rename(old, "Own (renamed).mp3")
    new = old.with_name("Own (renamed).mp3")
    listed = library.service.invoke("plex.renames.user_data.list", {})
    assert listed["open_count"] == 1 and listed["open_counts"] == {"waiting": 1}

    preview = library.service.invoke("plex.renames.user_data.carry.preview", {})
    assert preview["carry_count"] == 1
    (planned,) = preview["plan"]
    assert planned["successor_exists"] is True
    waiting = library.service.invoke(
        "plex.renames.user_data.carry.execute",
        {"confirmation_id": preview["confirmation_id"]},
    )
    assert waiting["counts"] == {"waiting_for_plex": 1}  # Plex has not indexed it yet

    library.index("1000", "1001", new)  # Plex's own scan, no synchronization from here
    preview = library.service.invoke("plex.renames.user_data.carry.preview", {})
    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.invoke(
            "plex.renames.user_data.carry.execute", {"confirmation_id": "0" * 64}
        )
    result = library.service.invoke(
        "plex.renames.user_data.carry.execute",
        {"confirmation_id": preview["confirmation_id"]},
    )
    assert result["counts"] == {"CARRIED": 1}
    assert library.plex.user["1001"]["viewCount"] == 5
    assert library.service.invoke("plex.renames.user_data.list", {})["open_count"] == 0


def test_a_duplicates_removal_that_left_copies_out_gets_an_activity_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0798a_duplicate_user_data import make_library

    for duplicates in make_library(tmp_path, monkeypatch):
        duplicates.plex.fail_scrobbles_after = 3  # the user-data carry fails: copies kept

        result = duplicates.remove()

        assert result["files_removed"] == 0
        assert result["activity_operation_id"]
        feed = duplicates.service.invoke("history.activity", {"limit": 50})
        rows = [row for row in feed["entries"] if row.get("journal") == "workflow"]
        (row,) = [row for row in rows if "Duplicates removal left 1 file out" in row["title"]]
        assert row["tracks"][0]["path"] == str(duplicates.removed)
        assert "nothing was removed" in row["tracks"][0]["detail"]


@pytest.mark.allow_loopback
def test_the_operations_reach_every_interface_and_the_setting_is_portable(
    library: _Library, tmp_path: Path
) -> None:
    from beatneat.application.settings_profile import PROFILE_SCHEMA, V08XRC_PROFILE_FIELDS
    from beatneat.automation.service import _CAPABILITIES
    from beatneat.config import UserSettings
    from beatneat.ui.setting_details import SETTING_DETAILS

    catalog = {item.name: item for item in _CAPABILITIES}
    assert not catalog["plex.renames.user_data.list"].mutates_database
    assert not catalog["plex.renames.user_data.carry.preview"].mutates_database
    assert catalog["plex.renames.user_data.carry.execute"].confirmation == "preview_id"
    assert catalog["plex.renames.user_data.undo"].confirmation == "operation_id"
    assert "`rename_user_data`" in catalog["plex.sync.execute"].summary
    assert UserSettings().plex_rename_user_data_carry == "carry"
    assert library.service.invoke("settings.get")["plex_rename_user_data_carry"] == "carry"
    assert {"plex_rename_user_data_carry"} == V08XRC_PROFILE_FIELDS
    profile = tmp_path / "profile.json"
    library.service.invoke("settings.profile.export", {"target": str(profile)})
    exported = json.loads(profile.read_text(encoding="utf-8"))
    assert exported["schema"] == PROFILE_SCHEMA
    assert exported["settings"]["plex_rename_user_data_carry"] == "carry"
    details = SETTING_DETAILS["plex_rename_user_data_carry"]
    assert [option.value for option in details.options] == ["carry", "off"]

    old = _rated(library, "Interfaces.mp3", "1100")
    library.rename(old, "Interfaces (renamed).mp3")
    listed = library.service.invoke("plex.renames.user_data.list", {})
    app = create_api_app(library.service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        response = client.post("/v1/plex/renames/user-data/list", json={}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["open_count"] == listed["open_count"] == 1
        preview = client.post("/v1/plex/renames/user-data/carry/preview", json={}, headers=headers)
        assert preview.status_code == 200, preview.text
        refused = client.post(
            "/v1/plex/renames/user-data/undo", json={"operation_id": "z" * 32}, headers=headers
        )
        assert refused.status_code in {400, 422}

    server = create_mcp_server(library.service)

    async def exercise() -> dict[str, Any]:
        async with Client(server) as client:
            called = await client.call_tool("plex_renames_user_data_list", {"states": ["MOVED"]})
            assert called.is_error is False
            preview = await client.call_tool("plex_renames_user_data_carry_preview", {})
            assert preview.is_error is False
            return dict(json.loads(called.content[0].text))  # type: ignore[union-attr]

    assert asyncio.run(exercise())["count"] == 1


class _SubstringPlex(UserDataPlex):
    """Plex's ``file=`` filter is a case-insensitive substring match (a folder query)."""

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        parsed = urlparse(url)
        if method == "GET" and unquote(parsed.path) == "/library/sections/1/all":
            self.requests.append((method, unquote(parsed.path)))
            wanted = parse_qs(parsed.query).get("file", [""])[0].casefold()
            rows = [
                self._row(key, None)
                for key, track in self.tracks.items()
                if wanted in track["path"].casefold()
            ]
            return _json({"size": len(rows), "totalSize": len(rows), "Metadata": rows})
        return super().__call__(method, url, headers, timeout, limit)


def test_full_auto_looks_up_a_folder_once_for_its_moving_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    (music / "Album").mkdir(parents=True)
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    plex = _SubstringPlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, Mapper(music))
    )
    library = _Library(service, music, plex)
    try:
        files = [library.file(f"Album/{name}.mp3") for name in ("01 A", "02 B", "03 C")]
        for number, path in enumerate(files[:2], start=1):
            plex.add_track(str(number), library.plex_path(path))
            plex.set_user(str(number), viewCount=number)
        plex.add_track("3", library.plex_path(files[2]))
        operations = service._plex_playlists()
        with operations.scope(files, operation_kind="full_auto", lazy=True) as outer:
            for path in files[:2]:
                with operations.scope([path], operation_kind="review.apply") as inner:
                    target = path.with_name(path.stem + " (renamed).mp3")
                    os.rename(path, target)
                    inner.moved(path, target)
        summary = outer.summary()

        assert summary is not None
        assert summary["user_data"]["recorded_count"] == 2
        assert summary["user_data"]["moved_count"] == 2
        lookups = [item for item in plex.requests if item[1] == "/library/sections/1/all"]
        assert len(lookups) == 1  # one folder query for both moving files
        assert {entry.state for entry in library.entries().values()} == {"MOVED"}
    finally:
        service.close()


def test_a_file_plex_synchronized_recently_is_found_by_its_cached_identity(
    library: _Library,
) -> None:
    from beatneat.db.settings_repository import plex_configuration_signature

    old = _rated(library, "Cached.mp3", "1200")
    client = library.service._configured_plex()[1]
    library.service._remember_plex_path_identities(
        configuration=plex_configuration_signature(library.service._settings()),
        tracks=client.list_tracks_by_rating_keys(["1200"]),
    )
    library.plex.requests.clear()

    summary = library.rename(old, "Cached (renamed).mp3")

    assert summary["user_data"]["recorded_count"] == 1
    assert library.entries()[str(old)].started["rating_key"] == "1200"
    # No file= query: the identity was read back by its rating key.
    assert not [item for item in library.plex.requests if item[1] == "/library/sections/1/all"]

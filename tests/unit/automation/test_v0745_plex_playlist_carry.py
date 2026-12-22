"""v0.7.45: a moved file's Plex playlist entries follow it to its successor's Plex item.

Example (playlists compared with an earlier Plex backup): writes
that renamed 20 files and one duplicate removal ("Lo Fidelity Allstars - Battle Flag-Copy(1)")
dropped 21 curated entries once Plex's scan purged the old items; Plex kept 8 others only because
another copy had the same ``plex://track`` guid, relinking the same ``playlistItemID``. The Plex
server here is a synthetic in-process fake that purges and relinks the same way.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.repositories import InventoryRepository

MACHINE = "a1b2c3d4e5"


class Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class FakePlex:
    """Tracks and playlists of a synthetic Plex server; ``purge`` mimics its emptied trash."""

    def __init__(self) -> None:
        self.tracks: dict[str, dict[str, str]] = {}
        self.playlists: dict[str, dict[str, Any]] = {}
        self.next_entry = 1000
        self.requests: list[tuple[str, str]] = []
        self.unavailable = False

    # -- test setup ---------------------------------------------------------------------------

    def add_track(self, key: str, path: str, guid: str | None = None) -> None:
        self.tracks[key] = {"path": path, "guid": guid or f"local://{key}"}

    def add_playlist(self, key: str, title: str, keys: list[str], *, smart: bool = False) -> None:
        entries = []
        for rating_key in keys:
            self.next_entry += 1
            entries.append([self.next_entry, rating_key])
        self.playlists[key] = {"title": title, "smart": smart, "entries": entries}

    def purge(self, key: str) -> None:
        """Plex deletes an item whose file is gone; a same-guid copy keeps its entries."""

        guid = self.tracks.pop(key)["guid"]
        twin = next(
            (
                other
                for other, track in self.tracks.items()
                if guid.startswith("plex://") and track["guid"] == guid
            ),
            None,
        )
        for playlist in self.playlists.values():
            if twin is None:
                playlist["entries"] = [item for item in playlist["entries"] if item[1] != key]
            else:
                for item in playlist["entries"]:
                    if item[1] == key:
                        item[1] = twin

    def keys(self, playlist: str) -> list[str]:
        return [rating_key for _entry, rating_key in self.playlists[playlist]["entries"]]

    def writes(self) -> list[tuple[str, str]]:
        return [request for request in self.requests if request[0] != "GET"]

    # -- transport ----------------------------------------------------------------------------

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        self.requests.append((method, path))
        if self.unavailable:
            raise PlexIntegrationError("Plex server is unavailable.")
        if method == "GET" and path == "/":
            return _json({"machineIdentifier": MACHINE, "friendlyName": "Fake", "version": "1"})
        if method == "GET" and path == "/playlists":
            return _json(
                {
                    "Metadata": [
                        {
                            "ratingKey": key,
                            "title": playlist["title"],
                            "smart": playlist["smart"],
                            "leafCount": len(playlist["entries"]),
                        }
                        for key, playlist in self.playlists.items()
                    ]
                }
            )
        parts = path.strip("/").split("/")
        if parts[0] == "playlists":
            playlist = self.playlists.get(parts[1])
            if playlist is None:
                raise PlexNotFoundError("Plex rejected the request with HTTP 404.")
            entries = playlist["entries"]
            if method == "GET" and parts[2:] == ["items"]:
                start = int(headers.get("X-Plex-Container-Start", "0"))
                size = int(headers.get("X-Plex-Container-Size", "50"))
                page = entries[start : start + size]
                return _json(
                    {
                        "totalSize": len(entries),
                        "size": len(page),
                        "Metadata": [self._row(key, entry) for entry, key in page],
                    }
                )
            if method == "PUT" and parts[2:] == ["items"]:
                uri = query["uri"][0]
                assert uri.startswith(f"server://{MACHINE}/com.plexapp.plugins.library/")
                self.next_entry += 1
                entries.append([self.next_entry, uri.rsplit("/", 1)[1]])
                return _json({})
            if method == "PUT" and parts[4:] == ["move"]:
                entry = int(parts[3])
                moving = next(item for item in entries if item[0] == entry)
                entries.remove(moving)
                after = query.get("after")
                index = (
                    0
                    if not after
                    else next(i for i, item in enumerate(entries) if item[0] == int(after[0])) + 1
                )
                entries.insert(index, moving)
                return b""
            if method == "DELETE" and len(parts) == 4:
                playlist["entries"] = [item for item in entries if item[0] != int(parts[3])]
                return b""
        if method == "GET" and path.startswith("/library/metadata/"):
            # 0.7.98: fresh metadata by rating key (a removal reads its copies' user data).
            keys = path.removeprefix("/library/metadata/").split(",")
            rows = [self._row(key, None) for key in keys if key in self.tracks]
            return _json({"size": len(rows), "Metadata": rows})
        if method == "GET" and path == "/library/sections/1/all":
            wanted = query.get("file", [None])[0]
            rows = [
                self._row(key, None)
                for key, track in self.tracks.items()
                if wanted is None or track["path"] == wanted
            ]
            return _json({"size": len(rows), "totalSize": len(rows), "Metadata": rows})
        raise AssertionError(f"Unexpected Plex request {method} {url}")

    def _row(self, key: str, entry: int | None) -> dict[str, Any]:
        track = self.tracks.get(key, {"path": f"/missing/{key}.mp3", "guid": f"local://{key}"})
        row: dict[str, Any] = {
            "ratingKey": key,
            "guid": track["guid"],
            "title": f"Track {key}",
            "type": "track",
            "Media": [{"Part": [{"file": track["path"]}]}],
        }
        if entry is not None:
            row["playlistItemID"] = entry
        return row


def _json(container: dict[str, Any]) -> bytes:
    return json.dumps({"MediaContainer": container}).encode()


@pytest.fixture
def setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[AutomationService, Path, FakePlex]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    library.mkdir()
    plex = FakePlex()
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(library))
    )
    yield service, library, plex
    service.close()


def _file(library: Path, name: str) -> Path:
    path = library / name
    path.write_bytes(b"synthetic-audio-" + name.encode())
    return path


def _carries(service: AutomationService) -> list[dict[str, Any]]:
    return [
        carry.document()
        for carry in PlexPlaylistCarryStore(service.session_factory).list_recent(limit=100)
    ]


def test_renamed_file_takes_its_old_place_once_plex_indexes_it(setup: Any) -> None:
    service, library, plex = setup
    old = _file(library, "23 Still.mp3")
    plex.add_track("64637", "/music/23 Still.mp3")
    for key in ("a", "b", "c", "d"):
        plex.add_track(key, f"/music/{key}.mp3")
    plex.add_playlist("143136", "Mellow", ["a", "b", "64637", "c", "d"])
    plex.add_playlist("143140", "One Hit Wonders", ["64637", "a"])

    with service._plex_playlists().scope([old], operation_kind="review.apply") as carry:
        os.rename(old, library / "Commodores - Still.mp3")
        carry.moved(old, library / "Commodores - Still.mp3")
    summary = carry.summary()

    assert summary is not None
    assert summary["captured_count"] == 2
    assert summary["waiting_for_plex_count"] == 2  # not indexed yet: nothing changes
    assert plex.writes() == []
    # Plex's scan: the old item is purged with its entries, the renamed file is a new item.
    plex.purge("64637")
    plex.add_track("275862", "/music/Commodores - Still.mp3")
    assert plex.keys("143136") == ["a", "b", "c", "d"]

    result = service._plex_playlists().apply_after_sync(
        {
            "items": [
                {"source_path": str(library / "Commodores - Still.mp3"), "rating_key": "275862"}
            ]
        }
    )

    assert result is not None and result["counts"]["carried"] == 2
    assert plex.keys("143136") == ["a", "b", "275862", "c", "d"]
    assert plex.keys("143140") == ["275862", "a"]
    states = {(item["playlist_title"], item["state"]) for item in _carries(service)}
    assert states == {("Mellow", "CARRIED"), ("One Hit Wonders", "CARRIED")}


def test_stale_entry_still_listed_is_replaced_in_place_without_a_scan(setup: Any) -> None:
    """A removed duplicate's kept twin is already in Plex: carried at once (Battle Flag)."""

    service, library, plex = setup
    copy = _file(library, "Lo Fidelity Allstars - Battle Flag-Copy(1).mp3")
    kept = _file(library, "Lo Fidelity Allstars - Battle Flag.mp3")
    plex.add_track("24894", "/music/Lo Fidelity Allstars - Battle Flag-Copy(1).mp3")
    plex.add_track("24895", "/music/Lo Fidelity Allstars - Battle Flag.mp3")
    for key in ("x", "y"):
        plex.add_track(key, f"/music/{key}.mp3")
    plex.add_playlist("143157", "Rap", ["x", "24894", "y"])

    with service._plex_playlists().scope(
        [copy], operation_kind="library.delete", successors={copy: kept}
    ) as carry:
        copy.unlink()
        carry.moved(copy, None)

    summary = carry.summary()
    assert summary is not None and summary["carried_count"] == 1
    assert plex.keys("143157") == ["x", "24895", "y"]
    (item,) = summary["carried"]
    assert item["outcome"]["action"] == "replaced" and item["outcome"]["verified"] is True


def test_library_delete_execute_carries_to_the_named_successor(
    setup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, plex = setup
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    copy = _file(library, "Len - Steal My Sunshine-Copy(1).mp3")
    kept = _file(library, "Len - Steal My Sunshine.mp3")
    identity = copy.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=copy,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    plex.add_track("44610", "/music/Len - Steal My Sunshine-Copy(1).mp3")
    plex.add_track("278365", "/music/Len - Steal My Sunshine.mp3")
    plex.add_track("p", "/music/p.mp3")
    plex.add_playlist("143147", "Upbeat Pop", ["p", "44610"])
    preview = service.preview_library_delete([copy])

    with pytest.raises(ValueError, match="itself being removed"):
        service.execute_library_delete(
            [copy],
            confirmation_id=str(preview["confirmation_id"]),
            successor_paths={copy: copy},
        )
    result = service.execute_library_delete(
        [copy], confirmation_id=str(preview["confirmation_id"]), successor_paths={copy: kept}
    )

    assert result["completed_count"] == 1
    assert result["playlist_carry"]["carried_count"] == 1
    assert plex.keys("143147") == ["p", "278365"]


def test_entry_relinked_by_plex_and_present_successor_are_never_duplicated(setup: Any) -> None:
    service, library, plex = setup
    old = _file(library, "06 Scandal - The Warrior.mp3")
    other = _file(library, "Toto - Africa.mp3")
    plex.add_track("29747", "/music/06 Scandal - The Warrior.mp3", "plex://track/warrior")
    plex.add_track("30314", "/music/6-The Warrior.flac", "plex://track/warrior")
    plex.add_track("29130", "/music/Toto - Africa.mp3")
    plex.add_track("30983", "/music/2-Africa.flac")
    plex.add_playlist("143140", "One Hit Wonders", ["29747", "29130", "30983"])

    with service._plex_playlists().scope([old, other], operation_kind="full_auto") as carry:
        os.rename(old, library / "Scandal - The Warrior.mp3")
        carry.moved(old, library / "Scandal - The Warrior.mp3")
        os.rename(other, library / "Toto - Africa (2).mp3")
        carry.moved(other, library / "Toto - Africa (2).mp3")
    plex.purge("29747")  # relinked to the FLAC 30314 (same guid)
    plex.purge("29130")
    plex.add_track("281000", "/music/Scandal - The Warrior.mp3")
    # The renamed Africa resolves to the FLAC already listed: no second copy.
    plex.add_track("30983", "/music/Toto - Africa (2).mp3")

    result = service._plex_playlists().apply(record_missing=True)

    assert result["counts"]["carried"] == 2
    assert plex.keys("143140") == ["30314", "30983"]
    actions = sorted(item["result"] for item in result["items"])
    assert actions == ["already_present", "relinked_by_plex"]


def test_neighbours_moved_together_keep_their_order(setup: Any) -> None:
    service, library, plex = setup
    first = _file(library, "14 Working My Way Back to You.mp3")
    second = _file(library, "23 Still.mp3")
    plex.add_track("64628", "/music/14 Working My Way Back to You.mp3")
    plex.add_track("64637", "/music/23 Still.mp3")
    plex.add_track("x", "/music/x.mp3")
    plex.add_track("y", "/music/y.mp3")
    plex.add_playlist("143136", "Mellow", ["x", "64628", "64637", "y"])

    with service._plex_playlists().scope([first, second], operation_kind="library.rename") as carry:
        for source, name in ((first, "Spinners - WMWBTY.mp3"), (second, "Commodores - Still.mp3")):
            os.rename(source, library / name)
            carry.moved(source, library / name)
    plex.purge("64628")
    plex.purge("64637")
    plex.add_track("282936", "/music/Spinners - WMWBTY.mp3")
    plex.add_track("275862", "/music/Commodores - Still.mp3")

    result = service._plex_playlists().apply(record_missing=True)

    assert result["counts"]["carried"] == 2
    assert plex.keys("143136") == ["x", "282936", "275862", "y"]


def test_nested_scopes_capture_once_and_unmoved_files_are_abandoned(setup: Any) -> None:
    service, library, plex = setup
    moved = _file(library, "a.mp3")
    kept = _file(library, "b.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_track("2", "/music/b.mp3")
    plex.add_playlist("10", "Static", ["1", "2"])
    plex.add_playlist("11", "Smart", ["1"], smart=True)
    operations = service._plex_playlists()

    with operations.scope([moved, kept], operation_kind="full_auto", lazy=True) as outer:
        assert plex.requests == []  # lazy: nothing read until a file is about to move
        with operations.scope([kept], operation_kind="review.apply", moving=False) as inner:
            assert inner.summary() is None
        assert plex.requests == []
        with operations.scope([moved], operation_kind="review.apply") as inner:
            os.rename(moved, library / "A.mp3x")
            inner.moved(moved, library / "A.mp3x")
            assert inner.summary() is None  # the outer scope reports
        with operations.scope([kept], operation_kind="review.apply") as inner:
            pass

    playlist_reads = [path for method, path in plex.requests if path == "/playlists"]
    assert len(playlist_reads) == 1
    assert not any(path == "/playlists/11/items" for _method, path in plex.requests)
    summary = outer.summary()
    assert summary is not None
    assert summary["captured_count"] == 2
    assert summary["abandoned_count"] == 1
    states = {item["source_path"]: item["state"] for item in _carries(service)}
    assert states == {str(moved): "RETARGETED", str(kept): "ABANDONED"}


def test_capture_failure_and_disabled_setting_never_block_the_file_operation(
    setup: Any,
) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    plex.unavailable = True

    with service._plex_playlists().scope([source], operation_kind="library.rename") as carry:
        os.rename(source, library / "b.mp3")
        carry.moved(source, library / "b.mp3")

    summary = carry.summary()
    assert summary is not None and summary["status"] == "capture_failed"
    assert "not recorded" in summary["message"]

    service.update_settings({"plex_playlist_carry": False})
    plex.requests.clear()
    with service._plex_playlists().scope([library / "b.mp3"], operation_kind="x") as carry:
        pass
    assert plex.requests == []
    assert carry.summary() is not None and carry.summary()["status"] == "disabled"


def test_source_still_present_is_never_carried(setup: Any) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    kept = _file(library, "b.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_track("2", "/music/b.mp3")
    plex.add_playlist("10", "Static", ["1"])

    with service._plex_playlists().scope(
        [source], operation_kind="library.delete", successors={source: kept}
    ) as carry:
        result = service._plex_playlists().apply(record_missing=True)  # before the delete
        assert result["counts"]["source_still_present"] == 1
        assert plex.writes() == []
    # The delete never happened: the entry is abandoned, the playlist untouched.
    assert carry.summary()["abandoned_count"] == 1
    assert plex.keys("10") == ["1"]


def test_case_only_rename_is_a_move(setup: Any) -> None:
    service, library, plex = setup
    source = _file(library, "abba - sos.mp3")
    plex.add_track("1", "/music/abba - sos.mp3")
    plex.add_playlist("10", "Static", ["1"])

    with service._plex_playlists().scope([source], operation_kind="library.rename") as carry:
        os.rename(source, library / "ABBA - SOS.mp3")
        carry.moved(source, library / "ABBA - SOS.mp3")
    plex.purge("1")
    plex.add_track("2", "/music/ABBA - SOS.mp3")

    result = service._plex_playlists().apply(record_missing=True)

    assert carry.summary()["abandoned_count"] == 0
    assert result["counts"]["carried"] == 1
    assert plex.keys("10") == ["2"]


def test_a_successor_renamed_again_before_plex_saw_it_is_followed(setup: Any) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_playlist("10", "Static", ["1"])
    operations = service._plex_playlists()
    with operations.scope([source], operation_kind="review.apply") as carry:
        os.rename(source, library / "b.mp3")
        carry.moved(source, library / "b.mp3")
    with operations.scope([library / "b.mp3"], operation_kind="library.rename") as carry:
        os.rename(library / "b.mp3", library / "c.mp3")
        carry.moved(library / "b.mp3", library / "c.mp3")
    plex.purge("1")
    plex.add_track("3", "/music/c.mp3")

    result = operations.apply(record_missing=True)

    assert result["counts"]["carried"] == 1
    assert plex.keys("10") == ["3"]


def test_manual_run_names_successors_and_dismisses(setup: Any) -> None:
    service, library, plex = setup
    first = _file(library, "a.mp3")
    second = _file(library, "b.mp3")
    kept = _file(library, "kept.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_track("2", "/music/b.mp3")
    plex.add_track("9", "/music/kept.mp3")
    plex.add_playlist("10", "Static", ["1", "2"])
    with service._plex_playlists().scope([first, second], operation_kind="library.delete") as c:
        first.unlink()
        c.moved(first, None)
        second.unlink()
        c.moved(second, None)
    assert c.summary()["needs_successor_count"] == 2
    listing = service.invoke("plex.playlists.carry.list", {})
    assert listing["open_counts"] == {"needs_successor": 2}
    dismiss = next(
        item["carry_id"] for item in listing["open"] if item["source_path"] == str(second)
    )
    arguments = {"successors": {str(first): str(kept)}, "dismiss": [dismiss]}

    preview = service.invoke("plex.playlists.carry.preview", arguments)
    assert (preview["carry_count"], preview["dismiss_count"]) == (1, 1)
    with pytest.raises(ValueError, match="changed since the preview"):
        service.invoke("plex.playlists.carry.execute", {**arguments, "confirmation_id": "0" * 64})
    result = service.invoke(
        "plex.playlists.carry.execute",
        {**arguments, "confirmation_id": preview["confirmation_id"]},
    )

    assert result["counts"]["carried"] == 1 and result["dismissed_count"] == 1
    assert plex.keys("10") == ["9", "2"]  # "2" is the stale dismissed entry; Plex drops it later
    assert service.invoke("plex.playlists.carry.list", {})["open_count"] == 0


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (PlexNotFoundError("Playlist removed."), "ABANDONED"),
        (PlexIntegrationError("No response, expected HTTP 404."), "FAILED"),
    ],
)
def test_only_a_missing_playlist_abandons_the_carry(
    setup: Any, monkeypatch: pytest.MonkeyPatch, error: PlexIntegrationError, expected: str
) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_playlist("10", "Static", ["1"])
    with service._plex_playlists().scope([source], operation_kind="review.apply") as carry:
        source.rename(library / "b.mp3")
        carry.moved(source, library / "b.mp3")
    plex.purge("1")
    plex.add_track("2", "/music/b.mp3")

    def fail(_client: PlexClient, _key: str) -> None:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(PlexClient, "list_playlist_items", fail)
        service._plex_playlists().apply(record_missing=True)

    assert [item["state"] for item in _carries(service)] == [expected]
    assert plex.writes() == []
    if expected == "FAILED":
        assert service._plex_playlists().apply(record_missing=True)["counts"]["carried"] == 1
        assert plex.keys("10") == ["2"]


def test_successor_not_in_plex_yet_fails_retryably_on_manual_runs(setup: Any) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_playlist("10", "Static", ["1"])
    with service._plex_playlists().scope([source], operation_kind="review.apply") as carry:
        os.rename(source, library / "b.mp3")
        carry.moved(source, library / "b.mp3")
    preview = service.preview_plex_playlist_carry()

    result = service.execute_plex_playlist_carry(confirmation_id=preview["confirmation_id"])

    assert result["counts"]["waiting_for_plex"] == 1
    (state,) = [item["state"] for item in _carries(service)]
    assert state == "FAILED"
    plex.purge("1")
    plex.add_track("2", "/music/b.mp3")
    retry = service.execute_plex_playlist_carry(
        confirmation_id=service.preview_plex_playlist_carry()["confirmation_id"]
    )
    assert retry["counts"]["carried"] == 1
    assert plex.keys("10") == ["2"]


def test_snapshot_writes_every_static_playlist(setup: Any) -> None:
    service, _library, plex = setup
    plex.add_track("1", "/music/a.mp3")
    plex.add_playlist("10", "Static", ["1"])
    plex.add_playlist("11", "Smart", ["1"], smart=True)

    result = service.invoke("plex.playlists.snapshot", {})

    report = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
    assert result["static_entry_count"] == 1
    assert [item["title"] for item in report["playlists"]] == ["Static", "Smart"]
    assert report["playlists"][0]["entries"][0]["rating_key"] == "1"
    assert report["playlists"][1]["entries"] == []


def _seeded_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plex: FakePlex
) -> tuple[AutomationService, Any]:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-carry")
    service = AutomationService.open(seeded.app_paths)
    backup = tmp_path / "backups"
    backup.mkdir()
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": "{artist}/{title}.mp3",
            "backup_directory": str(backup),
        }
    )
    library = seeded.media_directory
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(library))
    )
    mapper = Mapper(library)
    plex.add_track("100", mapper.to_plex(seeded.source_path))
    plex.add_track("7", "/music/other.mp3")
    plex.add_playlist("10", "Static", ["7", "100"])
    return service, seeded


def test_library_rename_and_its_undo_carry_the_entry_both_ways(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = FakePlex()
    service, seeded = _seeded_service(tmp_path, monkeypatch, plex)
    mapper = Mapper(seeded.media_directory)
    try:
        preview = service.invoke("library.rename.preview", {"paths": [str(seeded.source_path)]})
        target = Path(preview["changes"][0]["target"])
        receipt = service.invoke(
            "library.rename.execute",
            {
                "paths": [str(seeded.source_path)],
                "confirmation_id": str(preview["confirmation_id"]),
            },
        )
        assert receipt["playlist_carry"]["captured_count"] == 1
        assert receipt["playlist_carry"]["waiting_for_plex_count"] == 1
        plex.purge("100")
        plex.add_track("200", mapper.to_plex(target))
        carried = service._plex_playlists().apply_after_sync(
            {"items": [{"source_path": str(target), "rating_key": "200"}]}
        )
        assert carried is not None and carried["counts"]["carried"] == 1
        assert plex.keys("10") == ["7", "200"]

        undo = service.invoke("library.rename.undo", {"operation_id": receipt["operation_id"]})

        assert undo["playlist_carry"]["captured_count"] == 1
        plex.purge("200")
        plex.add_track("300", mapper.to_plex(seeded.source_path))
        service._plex_playlists().apply(record_missing=True)
        assert plex.keys("10") == ["7", "300"]
    finally:
        service.close()


def test_review_apply_that_renames_captures_the_entry_and_its_undo_carries_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = FakePlex()
    service, seeded = _seeded_service(tmp_path, monkeypatch, plex)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )

        assert Path(receipt["target_path"]) != seeded.source_path
        assert receipt["playlist_carry"]["captured_count"] == 1
        (carry,) = _carries(service)
        assert (carry["state"], carry["successor_path"]) == ("RETARGETED", receipt["target_path"])

        undo = service.undo_review_apply(str(receipt["operation_id"]))

        # Plex never indexed the written file: the undo follows the open carry back, and the
        # untouched old item at the original path closes it without a playlist change.
        assert undo["playlist_carry"]["chained_count"] == 1
        (carry,) = _carries(service)
        assert carry["successor_path"] == str(seeded.source_path)
        assert carry["state"] == "CARRIED"
        assert carry["outcome"]["action"] == "already_present"
        assert plex.keys("10") == ["7", "100"]
        assert plex.writes() == []
    finally:
        service.close()


def test_in_place_review_apply_reads_no_playlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = FakePlex()
    service, seeded = _seeded_service(tmp_path, monkeypatch, plex)
    try:
        service.update_settings({"path_update_mode": "keep_current"})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        plex.requests.clear()

        result = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            synchronize_plex=False,
        )

        assert Path(result["target_path"]) == seeded.source_path
        assert "playlist_carry" not in result
        assert plex.requests == []
    finally:
        service.close()


def test_an_unavailable_journal_never_blocks_the_file_operation(
    setup: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, plex = setup
    source = _file(library, "a.mp3")
    plex.add_track("1", "/music/a.mp3")
    plex.add_playlist("10", "Static", ["1"])

    def locked(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(PlexPlaylistCarryStore, "append_many", locked)
    with service._plex_playlists().scope([source], operation_kind="library.rename") as carry:
        os.rename(source, library / "b.mp3")
        carry.moved(source, library / "b.mp3")

    assert (library / "b.mp3").exists()
    summary = carry.summary()
    assert summary is not None and summary["status"] == "capture_failed"
    assert "database is locked" in summary["message"]

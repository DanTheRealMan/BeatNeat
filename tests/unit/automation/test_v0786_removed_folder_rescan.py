"""0.7.86: every removal rescans the folders the removed copies left, once, and verifies Plex.

Example on 0.7.85: ``library.duplicates.remove.batches.execute`` (with synchronize_plex)
moved 456 copies to managed recovery, but Plex kept listing them (their album containers still
counted the tracks, the files missing, nothing marked deleted): the removal's Plex step synced
only the kept copies' folders, so the removed copies' folders were never rescanned, even with
Plex's autoEmptyTrash on. Scanning the 55 folders the copies left fixed it (Dave Matthews Band
"Busted Stuff": three album containers to one). The Plex server here is the synthetic fake of
the 0.7.45 tests with Plex's folder scan: a scanned folder's items whose file is gone are
emptied (``empty_trash``) and its files Plex does not list get items.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper, _json
from tests.unit.automation.test_v0761_duplicate_copies import _network, _scan
from tests.unit.automation.test_v0766_duplicate_whole_albums import _album, _track

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.automation.plex_removed_folders import PlexFolderRescan
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


class ScanningPlex(FakePlex):
    """The 0.7.45 fake with Plex's folder scans (``GET /library/sections/1/refresh``)."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self.scans: list[str] = []
        self.library_scans = 0
        self.empty_trash = True  # Plex's "Empty trash automatically after every scan"
        self.reject_targeted = False
        self._next_key = 5000

    def plex_path(self, path: Path) -> str:
        return "/music/" + "/".join(path.relative_to(self.root).parts)

    def index(self, path: Path) -> str:
        self._next_key += 1
        key = str(self._next_key)
        self.add_track(key, self.plex_path(path))
        return key

    def listed(self, path: Path) -> bool:
        return any(track["path"] == self.plex_path(path) for track in self.tracks.values())

    def scan(self, folder: str | None) -> None:
        prefix = None if folder is None else folder.rstrip("/") + "/"
        for key, track in list(self.tracks.items()):
            if prefix is not None and not track["path"].startswith(prefix):
                continue
            local = self.root.joinpath(*PurePosixPath(track["path"]).parts[2:])
            if not local.exists() and self.empty_trash:
                self.purge(key)
        base = self.root if folder is None else self.root.joinpath(*PurePosixPath(folder).parts[2:])
        known = {track["path"] for track in self.tracks.values()}
        if base.is_dir():
            for file in sorted(base.rglob("*.mp3")):
                if self.plex_path(file) not in known:
                    self.index(file)

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        if method == "GET" and path == "/library/sections/1/refresh":
            self.requests.append((method, path))
            if "path" in query:
                if self.reject_targeted:
                    raise PlexIntegrationError("Plex rejected the request with HTTP 400.")
                self.scans.append(query["path"][0])
                self.scan(query["path"][0])
            else:
                self.library_scans += 1
                self.scan(None)
            return b""
        if method == "GET" and path == "/library/sections":
            return _json({"Directory": [{"key": "1", "type": "artist", "refreshing": False}]})
        return super().__call__(method, url, headers, timeout, limit)


@pytest.fixture
def plexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path, ScanningPlex]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "duplicate_copies_location_priority": [str(music / "Main Library"), "*"],
            "plex_enabled": True,
        }
    )
    service.add_root(music)
    plex = ScanningPlex(music)
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(music),
        plex_server_root="/music",
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, client, Mapper(music))
    )
    monkeypatch.setattr(service, "_plex_track_watermark", lambda: None)
    monkeypatch.setattr(
        service._plex_playlists().__class__, "memberships", lambda _self, _paths: {}
    )
    monkeypatch.setattr(PlexFolderRescan, "verify_delays_seconds", (0.0,))
    try:
        yield service, music, plex
    finally:
        service.close()


def _kept_sync(
    service: AutomationService, plex: ScanningPlex, monkeypatch: pytest.MonkeyPatch
) -> list[list[Path]]:
    """The kept copies' sync as 0.7.85 runs it: only folders holding a kept copy are scanned."""

    synced: list[list[Path]] = []

    def preview(paths: list[Path], **_options: Any) -> dict[str, Any]:
        return {"confirmation_id": "sync"}

    def execute(paths: list[Path], **_options: Any) -> dict[str, Any]:
        synced.append(list(paths))
        for folder in sorted({path.parent for path in paths}):
            plex.scan(plex.plex_path(folder))
        return {"operation_id": "op", "status": "completed", "targeted_scan_count": 1}

    monkeypatch.setattr(service, "preview_plex_sync", preview)
    monkeypatch.setattr(service, "execute_plex_sync", execute)
    return synced


def _index_all(plex: ScanningPlex, paths: list[Path]) -> None:
    for path in paths:
        plex.index(path)


@pytest.mark.parametrize("names", [("MixedCase.mp3",), ("Straße.mp3", "Strasse.mp3")])
def test_scan_wait_recognizes_each_removed_local_path_on_the_first_probe(
    plexed: tuple[AutomationService, Path, ScanningPlex],
    monkeypatch: pytest.MonkeyPatch,
    names: tuple[str, ...],
) -> None:
    service, root, _plex = plexed
    paths = [root / name for name in names]
    assert len({normalize_path(path) for path in paths}) == len(paths)
    settings, client, mapper = service._configured_plex()
    verdicts = []

    def wait(*args: Any, **kwargs: Any) -> None:
        probe = kwargs["converged"]
        verdicts.append((probe(), probe.pending_count))

    monkeypatch.setattr(service, "_wait_for_plex_scan", wait)
    PlexFolderRescan(service)._wait(
        client, "1", paths, kind="removed", mapper=mapper, settings=settings, is_cancelled=None
    )
    assert verdicts == [(True, 0)]


def test_a_removal_rescans_the_folders_the_copies_left_once_and_verifies(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    filed = _album(music / "Main Library" / "Dave Matthews Band" / "Busted Stuff")
    other = music / "Shared Archive" / "Dave Matthews Band" / "Busted Stuff"
    other.mkdir(parents=True)
    copies = [Path(shutil.copy2(path, other / path.name)) for path in filed]
    # A loose copy beside its kept copy: the kept copies' sync scans that folder already.
    beside = _track(music / "Assorted" / "Rush - Tom Sawyer.mp3", title="Tom Sawyer", number=None)
    beside_copy = Path(shutil.copy2(beside, music / "Assorted" / "Rush - Tom Sawyer-Copy(1).mp3"))
    _scan(service, music)
    _network(monkeypatch)
    _index_all(plex, [*filed, *copies, beside, beside_copy])
    synced = _kept_sync(service, plex, monkeypatch)
    paths = [*filed, *copies, beside, beside_copy]

    plan = service.preview_duplicate_copies_removal(paths=paths)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"])
    )

    removed = sorted(
        Path(entry["path"]) for group in result["groups"] for entry in group["removed"]
    )
    assert removed == sorted([*copies, beside_copy]) and synced
    rescan = result["plex_rescan"]
    assert rescan["status"] == "verified" and rescan["verified"] is True, rescan
    assert rescan["kind"] == "removed" and rescan["path_count"] == len(removed)
    # Six copies in one folder: one scan; the Assorted folder was scanned by the kept copies' sync.
    assert plex.scans == ["/music/Shared Archive/Dave Matthews Band/Busted Stuff"]
    assert rescan["scanned"] == plex.scans and rescan["scan_count"] == 1
    assert rescan["folder_count"] == 2 and rescan["covered_by_sync"] == [str(music / "Assorted")]
    assert rescan["still_listed_count"] == 0 and rescan["still_listed"] == []
    assert not any(plex.listed(path) for path in removed)
    assert all(plex.listed(path) for path in [*filed, beside])
    # The library delete under the removal did not scan on its own.
    assert len(plex.scans) == 1
    events = WorkflowActivityEventStore(service.session_factory).list_recent(limit=20)
    rescans = [event for event in events if event.operation_id == rescan["operation_id"]]
    assert {event.event_type for event in rescans} == {"STARTED", "COMPLETED"}


def test_the_planned_batches_rescan_once_after_the_last_batch(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    filed = _album(music / "Main Library" / "Rush" / "A Farewell To Kings")
    archive = music / "Shared Archive" / "Rush" / "A Farewell To Kings"
    archive.mkdir(parents=True)
    copies = [Path(shutil.copy2(path, archive / path.name)) for path in filed]
    first = _track(music / "Assorted" / "Rush - Tom Sawyer.mp3", title="Tom Sawyer", number=None)
    (music / "Assorted B").mkdir()
    second = Path(shutil.copy2(first, music / "Assorted B" / "Rush - Tom Sawyer.mp3"))
    _scan(service, music)
    _network(monkeypatch)
    _index_all(plex, [*filed, *copies, first, second])
    _kept_sync(service, plex, monkeypatch)
    service.update_settings({"duplicates_batch_max_files": 4, "duplicates_batch_max_groups": 2})
    named = [*filed, *copies, first, second]
    plan = service.invoke(
        "library.duplicates.remove.batches.preview", {"paths": [str(path) for path in named]}
    )
    assert plan["batch_count"] == 2

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
    )

    assert result["files_removed"] == 7
    removed = [
        Path(entry["path"])
        for batch in result["batches"]
        for group in batch["groups"]
        for entry in group["removed"]
    ]
    assert set(copies) <= set(removed) and len(removed) == 7
    rescan = result["plex_rescan"]
    assert rescan["status"] == "verified", rescan
    assert rescan["origin"] == "library.duplicates.remove.batches.execute"
    # Each removed copy's folder once, after the last batch (no batch rescans on its own).
    assert sorted(plex.scans) == sorted({plex.plex_path(path.parent) for path in removed})
    assert len(plex.scans) == 2 and rescan["path_count"] == 7
    assert all(batch.get("plex_rescan") is None for batch in result["batches"])
    assert not any(plex.listed(path) for path in removed)
    assert sum(plex.listed(path) for path in (first, second)) == 1


def test_library_delete_rescans_and_reports_what_plex_still_lists(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    tracks = [
        _track(music / "Unfiled" / f"Back {index}.mp3", title=f"Back {index}", number=None)
        for index in range(3)
    ]
    _scan(service, music)
    _network(monkeypatch)
    _index_all(plex, tracks)

    preview = service.preview_library_delete(tracks[:2])
    deleted = service.execute_library_delete(tracks[:2], confirmation_id=preview["confirmation_id"])

    assert deleted["completed_count"] == 2
    rescan = deleted["plex_rescan"]
    assert rescan["status"] == "verified" and rescan["origin"] == "library.delete.execute"
    assert plex.scans == ["/music/Unfiled"] and rescan["folder_count"] == 1
    assert not plex.listed(tracks[0]) and not plex.listed(tracks[1]) and plex.listed(tracks[2])

    # Plex's trash kept: the removed file is still listed after the scan, and the report says so.
    plex.empty_trash = False
    preview = service.preview_library_delete(tracks[2:])
    deleted = service.execute_library_delete(tracks[2:], confirmation_id=preview["confirmation_id"])

    rescan = deleted["plex_rescan"]
    assert rescan["status"] == "unverified" and rescan["verified"] is False
    assert rescan["still_listed_count"] == 1 and rescan["still_listed"] == [str(tracks[2])]
    assert "Empty trash automatically" in rescan["note"]
    assert rescan["retry"]["operation"] == "plex.check"


def test_a_rejected_folder_scan_falls_back_to_one_library_scan(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    tracks = [
        _track(music / folder / "Song.mp3", title=f"Song {folder}", number=None)
        for folder in ("A", "B", "C")
    ]
    _scan(service, music)
    _network(monkeypatch)
    _index_all(plex, tracks)
    plex.reject_targeted = True

    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])

    rescan = deleted["plex_rescan"]
    assert rescan["status"] == "verified", rescan
    assert rescan["library_scan_fallback"] is True and plex.library_scans == 1
    assert rescan["scan_count"] == 0 and rescan["folder_count"] == 3


def test_a_restore_rescans_the_restored_folders_before_the_resync(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    tracks = [
        _track(music / "Unfiled" / f"Back {index}.mp3", title=f"Back {index}", number=None)
        for index in range(2)
    ]
    _scan(service, music)
    _network(monkeypatch)
    _index_all(plex, tracks)
    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])
    assert not any(plex.listed(path) for path in tracks)
    plex.scans.clear()
    order: list[str] = []

    class _Check:
        def resync_paths(self, paths: list[str], **kwargs: Any) -> dict[str, Any]:
            order.append("resync")
            assert all(plex.listed(Path(path)) for path in paths)  # indexed by the rescan
            return {"status": "completed"}

    monkeypatch.setattr(service, "_plex_check", lambda: _Check())
    plan = service.invoke("library.recovery.restore.preview", {"run_ids": [deleted["run_id"]]})
    result = service.invoke(
        "library.recovery.restore.execute",
        {"run_ids": [deleted["run_id"]], "confirmation_id": plan["confirmation_id"]},
    )

    assert result["restored_count"] == 2 and order == ["resync"]
    rescan = result["plex_rescan"]
    assert rescan["kind"] == "restored" and rescan["status"] == "verified", rescan
    assert rescan["not_listed_count"] == 0 and plex.scans == ["/music/Unfiled"]
    assert all(plex.listed(path) for path in tracks)


def test_without_plex_or_a_mapping_nothing_is_scanned(
    plexed: tuple[AutomationService, Path, ScanningPlex], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music, plex = plexed
    tracks = [_track(music / "X" / "One.mp3", title="One", number=None)]
    _scan(service, music)
    _network(monkeypatch)
    service.update_settings({"plex_enabled": False})

    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])

    assert "plex_rescan" not in deleted and plex.scans == []

    # A configured Plex that cannot be reached: reported, the removal stands.
    def unconfigured(**_kwargs: Any) -> Any:
        raise ValueError("Discover and select a Plex music library first.")

    monkeypatch.setattr(service, "_configured_plex", unconfigured)
    outcome = service._plex_folder_rescan().run(tracks, kind="removed", origin="test")
    assert outcome["status"] == "unavailable" and outcome["verified"] is False

"""0.7.70 (roadmap 14): a compilation's sleeve left as folder art; a second delayed poster check.

A review of the artwork workflow: 9 of 600 Plex posters still differed
after the cover-sleeves writes and their first delayed check; 8 of the 9 were in folders whose
``Folder.jpg`` / ``AlbumArt*.jpg`` was the compilation's sleeve (the tracks had been moved off the
compilation to their own albums, so the folder became a mixed-album folder lending the sleeve to
every album). One ``plex.sync.execute`` (a manual re-sync) fixed them. Now Full Auto moves
such a sleeve to managed recovery (``full_auto_quarantine_compilation_folder_art``, on;
``library.folder_art.restore`` undoes it) and checks the posters a second time
(``plex_second_poster_recheck``, on).

Synthetic folders and files, a mock-free service with a temporary database; no Plex, no network.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0743_folder_art import GUID, cover_image, write_track
from tests.unit.automation.test_v0743_folder_art_operations import _service
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _full_auto, _use_artwork
from tests.unit.automation.test_v0765_reviewed_cover_repair import _NoDiscovery

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.folder_art_operations import (
    SLEEVE_ORIGIN,
    FolderArtOperations,
    invalidate_folder_art_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.domain.folder_art import compilations_left, is_compilation_album

_NOW = "Now That's What I Call Music! 5"
_SLEEVE = cover_image(1)
_ONE = cover_image(10)
_TWO = cover_image(11)


@pytest.fixture(autouse=True)
def _local_library(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    invalidate_folder_art_cache()
    # A local library: the automatic move must still go to managed recovery, never the bin.
    monkeypatch.setattr(FolderArtOperations, "network_path", lambda _path: False)

    def no_recycle(_path: str) -> None:
        raise AssertionError("an automatic folder-art move never uses the Recycle Bin")

    monkeypatch.setattr(FolderArtOperations, "recycle", no_recycle)
    yield
    invalidate_folder_art_cache()


def _compilation_folder(library: Path, *, still_on_it: bool = False) -> Path:
    folder = library / "Compilations" / "Now 5"
    write_track(folder / "A - One.mp3", album="Own Album One", artist="A", cover=_ONE, title="One")
    write_track(folder / "B - Two.mp3", album="Own Album Two", artist="B", cover=_TWO, title="Two")
    write_track(
        folder / "C - Three.mp3",
        album=_NOW if still_on_it else "Own Album Three",
        artist="C",
        album_artist="Various Artists" if still_on_it else None,
        title="Three",
    )
    (folder / "Folder.jpg").write_bytes(_SLEEVE)
    (folder / f"AlbumArt_{GUID}_Large.jpg").write_bytes(cover_image(1, size=96))
    # Album One's own cover as a folder thumbnail: an album of the folder still shows it.
    (folder / "AlbumArtSmall.jpg").write_bytes(_ONE)
    return folder


def _moves(folder: Path) -> list[tuple[Path, str | None, str | None, str | None]]:
    return [
        (folder / "A - One.mp3", _NOW, "Various Artists", "Own Album One"),
        (folder / "B - Two.mp3", _NOW, "Various Artists", "Own Album Two"),
    ]


# --- the rule --------------------------------------------------------------------------------


def test_the_compilation_a_folder_was_moved_off() -> None:
    assert is_compilation_album(_NOW, None)
    assert is_compilation_album("Greatest Party", "Various Artists")
    assert not is_compilation_album("Own Album", "An Act")
    assert compilations_left(
        [(_NOW, "Various Artists", "Own Album One"), ("Old", "Act", "New")], ["own album one"]
    ) == (_NOW,)
    # Still the album of a track of the folder, or not moved at all: nothing is left behind.
    assert compilations_left([(_NOW, None, "Own")], ["now that s what i call music 5"]) == ()
    assert compilations_left([(_NOW, None, _NOW)], []) == ()


# --- the move ----------------------------------------------------------------------------------


def test_the_sleeve_goes_to_managed_recovery_and_an_albums_cover_stays(tmp_path: Path) -> None:
    service, library = _service(tmp_path)
    folder = _compilation_folder(library)
    recovery = tmp_path / "Recovery"
    try:
        result = service._folder_art().quarantine_compilation_sleeves(
            _moves(folder), recovery_directory=recovery
        )
        events = DuplicateRecoveryEventStore(service.session_factory).list_recent(
            limit=10, artifact="folder_art"
        )
        moved_away = sorted(path.name for path in folder.iterdir() if path.suffix == ".jpg")
        restored = service.restore_folder_art(result["batch_operation_id"])
    finally:
        service.close()

    assert result["status"] == "moved" and result["moved_count"] == 2
    (entry,) = result["folders"]
    assert entry["compilations"] == [_NOW]
    assert sorted(entry["moved"]) == sorted(["Folder.jpg", f"AlbumArt_{GUID}_Large.jpg"])
    assert entry["kept"] == [{"name": "AlbumArtSmall.jpg", "reason": "an_album_of_the_folder"}]
    assert moved_away == ["AlbumArtSmall.jpg"]
    assert result["undo"] == {
        "operation": "library.folder_art.restore",
        "operation_id": result["batch_operation_id"],
    }
    started = [event for event in events if event.event_type == "STARTED"]
    assert started and started[0].payload["details"]["origin"] == SLEEVE_ORIGIN
    assert "compilation's sleeve" in str(started[0].payload["message"])
    assert restored["restored_count"] == 2
    assert (folder / "Folder.jpg").read_bytes() == _SLEEVE


@pytest.mark.parametrize(
    ("layout", "reason"),
    [
        ("still_on_it", "no_compilation_left"),
        ("Incoming", "manual_lane"),
        ("For Review", "manual_lane"),
        ("single_album", "single_album_folder"),
    ],
)
def test_folders_that_keep_their_art(tmp_path: Path, layout: str, reason: str) -> None:
    service, library = _service(tmp_path)
    if reason == "manual_lane":
        intake = library / layout
        folder = _compilation_folder(intake)
        service.update_settings({"intake_folders": [str(intake)]})
    elif layout == "single_album":
        folder = library / "Now 5 single"
        for name in ("A.mp3", "B.mp3"):
            write_track(folder / name, album="Own Album One", artist="A", title=name)
        (folder / "Folder.jpg").write_bytes(_SLEEVE)
    else:
        folder = _compilation_folder(library, still_on_it=True)
    before = sorted(path.name for path in folder.iterdir())
    try:
        result = service._folder_art().quarantine_compilation_sleeves(
            [(path, _NOW, "Various Artists", "Own Album One") for path in folder.glob("*.mp3")],
            recovery_directory=tmp_path / "Recovery",
        )
    finally:
        service.close()

    assert result["status"] == "none" and result["moved_count"] == 0
    assert result["folders"][0]["status"] == "skipped"
    assert result["folders"][0]["reason"] == reason
    assert sorted(path.name for path in folder.iterdir()) == before


def test_full_auto_reads_the_moves_and_needs_a_backup_folder(tmp_path: Path) -> None:
    service, library = _service(tmp_path)
    folder = _compilation_folder(library)
    service.add_root(library)
    service.scan(roots=[library])
    items: list[dict[str, Any]] = [
        {
            "path": str(folder / "A - One.mp3"),
            "applied": True,
            "current": {"album": _NOW, "album_artist": "Various Artists"},
        },
        # Not written, or not off a compilation: not a move.
        {"path": str(folder / "B - Two.mp3"), "applied": False, "current": {"album": _NOW}},
        {
            "path": str(folder / "C - Three.mp3"),
            "applied": True,
            "current": {"album": "Own Album Three", "album_artist": "C"},
        },
    ]
    try:
        none = service._full_auto_quarantine_compilation_sleeves(items[1:], backup_directory="x")
        no_backup = service._full_auto_quarantine_compilation_sleeves(items, backup_directory=None)
        moved = service._full_auto_quarantine_compilation_sleeves(
            items, backup_directory=str(tmp_path / "Recovery")
        )
    finally:
        service.close()

    assert none is None
    assert no_backup is not None and no_backup["reason"] == "no_backup_directory"
    assert moved is not None and moved["status"] == "moved"
    assert moved["moved_folders"] == [str(folder)]
    assert json.dumps(moved)  # a JSON result


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0770-sleeves")


@pytest.mark.parametrize("enabled", [True, False])
def test_full_auto_binds_the_setting_and_reports_the_move(
    seeded: Any, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    from unittest.mock import Mock

    calls: list[dict[str, Any]] = []
    report = {
        "status": "moved",
        "moved_count": 1,
        "folder_count": 1,
        "folders": [],
        "moved_folders": [str(seeded.source_path.parent)],
        "undo": {"operation": "library.folder_art.restore", "operation_id": "b" * 32},
    }

    def quarantine(items: Any, *, backup_directory: str | None) -> dict[str, Any]:
        calls.append({"items": list(items), "backup_directory": backup_directory})
        return report

    _use_artwork(monkeypatch, _NoDiscovery(Mock(), None))
    service = AutomationService.open(seeded.app_paths)
    try:
        monkeypatch.setattr(service, "_full_auto_quarantine_compilation_sleeves", quarantine)
        run = _full_auto(
            service,
            seeded,
            monkeypatch,
            None,
            full_auto_quarantine_compilation_folder_art=enabled,
        )
    finally:
        service.close()

    settings = run["preview"]["preview"]["settings"]
    assert settings["full_auto_quarantine_compilation_folder_art"] is enabled
    if enabled:
        assert calls and calls[0]["backup_directory"] == str(seeded.backup_directory)
        assert run["result"]["folder_art_quarantine"] == report
        (event,) = [item for item in run["events"] if item["event"] == "folder_art_quarantined"]
        assert event["undo"]["operation"] == "library.folder_art.restore"
    else:
        assert calls == [] and run["result"]["folder_art_quarantine"] is None


# --- the second delayed poster check -------------------------------------------------------------


def _rechecks(
    monkeypatch: pytest.MonkeyPatch, *, repairs: list[int] | None = None
) -> tuple[AutomationService, list[str]]:
    service = object.__new__(AutomationService)
    log: list[str] = []

    def wait(delay: float, _cancelled: Any) -> bool:
        log.append(f"wait {delay:g}")
        return True

    checks = iter(
        [
            {"status": "resynchronized", "checked_count": 2, "reverted_count": 1},
            {"status": "converged", "checked_count": 2, "reverted_count": 0},
        ]
    )

    def recheck(paths: list[Path], *, is_cancelled: Any) -> dict[str, Any]:
        log.append(f"posters {len(paths)}")
        return next(checks)

    pending = iter(repairs or [])

    def regroup(paths: list[Path], **_kwargs: Any) -> tuple[None, dict[str, Any]]:
        log.append("metadata")
        return None, {"status": "converged", "repaired_count": next(pending, 0)}

    monkeypatch.setattr(service, "_wait_for_plex_recheck_delay", wait)
    monkeypatch.setattr(service, "_plex_artwork_recheck_now", recheck)
    monkeypatch.setattr(service, "_plex_regroup_pass", regroup)
    return service, log


def test_the_posters_are_checked_a_second_time_one_delay_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, log = _rechecks(monkeypatch)
    posters = [Path("C:/Music/a.mp3"), Path("C:/Music/b.mp3")]

    artwork, metadata, _lanes = service._delayed_plex_rechecks(
        artwork_paths=posters,
        metadata_paths=[],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=45,
        second_poster_recheck=True,
    )

    assert log == ["wait 45", "posters 2", "wait 45", "posters 2"]
    assert artwork is not None and artwork["status"] == "resynchronized"
    assert artwork["second_recheck"]["status"] == "converged"
    assert metadata is None


def test_a_second_metadata_round_shares_its_delay_with_the_second_poster_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, log = _rechecks(monkeypatch, repairs=[1, 0])

    artwork, _metadata, _lanes = service._delayed_plex_rechecks(
        artwork_paths=[Path("C:/Music/a.mp3")],
        metadata_paths=[Path("C:/Music/a.mp3")],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=45,
        second_poster_recheck=True,
    )

    assert log == ["wait 45", "metadata", "posters 1", "wait 45", "metadata", "posters 1"]
    assert artwork is not None and "second_recheck" in artwork


def test_without_the_setting_one_poster_check_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    service, log = _rechecks(monkeypatch)

    artwork, _metadata, _lanes = service._delayed_plex_rechecks(
        artwork_paths=[Path("C:/Music/a.mp3")],
        metadata_paths=[],
        metadata_fields_by_path=None,
        is_cancelled=None,
        delay_seconds=45,
    )

    assert log == ["wait 45", "posters 1"]
    assert artwork is not None and "second_recheck" not in artwork

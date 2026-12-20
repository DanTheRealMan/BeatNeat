"""0.8.37 (part LA): a moved file's former folder is scanned too.

A write that moved a file to another folder synchronized only the new folder, so Plex kept the old
item (and its playlist entry) until another scan of the folder it left. Now the former folders are
scanned after the sync (``rescan_former_plex_folders``, setting ``plex_rescan_former_folders``),
requested without waiting. The fake Plex of the 0.7.86 tests scans folders like Plex does.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0786_removed_folder_rescan import (  # noqa: F401
    ScanningPlex,
    plexed,
)

from beatneat.automation.service import AutomationService


def _move(source: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target)
    return target


def test_the_former_folder_is_scanned_without_waiting(
    plexed: tuple[AutomationService, Path, ScanningPlex],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music, plex = plexed
    service.update_settings({"plex_sync_mode": "automatic"})
    old = _track(music / "Unsorted" / "Artist - Title.mp3", title="Title", number=1)
    plex.index(old)
    new = _move(old, music / "Artist" / "Album" / "01 Title.mp3")
    waited: list[object] = []
    monkeypatch.setattr(service, "_wait_for_plex_scan", lambda *a, **k: waited.append(a))

    report = service.rescan_former_plex_folders([old], covered=[new.parent])

    assert report is not None
    assert report["kind"] == "moved"
    assert report["status"] == "requested" and report["verified"] is None
    assert plex.scans == ["/music/Unsorted"]
    assert waited == []  # requested only: the sync already waited for its own scan
    assert not plex.listed(old)  # Plex dropped the old item when it scanned the folder


def test_a_rename_in_place_or_the_setting_off_scans_nothing(
    plexed: tuple[AutomationService, Path, ScanningPlex],  # noqa: F811
) -> None:
    service, music, plex = plexed
    service.update_settings({"plex_sync_mode": "automatic"})
    old = _track(music / "Album" / "track01.mp3", title="Title", number=1)
    new = _move(old, music / "Album" / "Artist - Title.mp3")

    covered: Any = service.rescan_former_plex_folders([old], covered=[new.parent])
    assert covered["status"] == "skipped" and covered["covered_by_sync"] == [str(old.parent)]
    assert plex.scans == []

    service.update_settings({"plex_rescan_former_folders": False})
    assert service.rescan_former_plex_folders([old]) is None
    service.update_settings({"plex_rescan_former_folders": True, "plex_sync_mode": "manual"})
    assert service.rescan_former_plex_folders([old]) is None
    assert plex.scans == []


def test_full_auto_scans_the_folders_its_moves_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0772b_store_graphic_hold import _full_auto_approves_itself

    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0837la-moves")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "standardized",
                "naming_template": "{album_artist}/{album}/{disc_track} - {title}.mp3",
            }
        )
        _full_auto_approves_itself(service, monkeypatch, "loop")
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        monkeypatch.setattr(
            service, "_automatic_plex_after_full_auto", lambda **_kwargs: {"status": "completed"}
        )
        asked: list[tuple[list[Path], list[Path], str]] = []

        def former(paths: list[Path], *, covered: Any = (), origin: str = "") -> dict[str, Any]:
            asked.append((list(paths), list(covered), origin))
            return {"kind": "moved", "status": "requested", "scan_count": 1}

        monkeypatch.setattr(service, "rescan_former_plex_folders", former)
        source = Path(seeded.source_path)
        preview = service.preview_full_auto([source])
        result = service.execute_full_auto(
            [source], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    (item,) = result["items"]
    target = Path(item["target_path"])
    assert target.parent != source.parent, item
    assert asked == [([source], [target.parent], "full_auto")]
    assert result["plex_former_folder_rescan"]["status"] == "requested"

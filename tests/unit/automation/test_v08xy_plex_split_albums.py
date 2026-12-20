"""BeatNeat's batched writes keep Plex albums whole (0.8.x, unreleased; part Y9).

Example: the genre repair wrote Kitaro's "Dream" folder across two batches, each
batch re-synchronized half the folder, and Plex created three unmatched albums for it within three
minutes; ``plex.album_duplicates.audit`` found 304 folders split into 2-4 containers. Write
batches now never cut a folder, a folder's re-sync waits for its last file, and after the run the
written folders are checked for same-folder splits, merged under
``plex_merge_split_albums_after_writes``. A fake Plex only.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_v08xp2_genre_repair import _genre, _tagged

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import genre_repair_operations
from beatneat.automation.genre_repair_operations import GenreRepairOperations
from beatneat.automation.plex_split_merge import (
    FolderSyncGate,
    folder_batches,
    merge_split_albums_after_writes,
    pending_line,
    read_pending,
)
from beatneat.automation.service import AutomationService


def test_batches_never_cut_a_folder() -> None:
    rows = [
        r"D:\Music\A\1.mp3",
        r"D:\Music\A\2.mp3",
        r"D:\Music\B\1.mp3",
        r"D:\Music\B\2.mp3",
        r"D:\Music\B\3.mp3",
        r"D:\Music\C\1.mp3",
        r"D:\Music\Big\1.mp3",
        r"D:\Music\Big\2.mp3",
        r"D:\Music\Big\3.mp3",
        r"D:\Music\Big\4.mp3",
        r"D:\Music\Big\5.mp3",
    ]

    batches = folder_batches(rows, 4, lambda row: row)

    assert (
        batches
        == [
            rows[0:2],  # A (B would not fit beside it)
            rows[2:6],  # B and C
            rows[6:10],  # Big, larger than a batch: batches of its own
            rows[10:11],
        ]
    )
    gate = FolderSyncGate(rows)
    assert gate.done(rows[0:2], rows[0:2]) == [Path(path) for path in rows[0:2]]
    assert gate.done(rows[6:10], rows[6:10]) == []  # Big is not complete yet
    assert gate.deferred == 4
    assert gate.done(rows[10:11], rows[10:11]) == [Path(path) for path in rows[6:11]]
    assert gate.flush() == []


class _SplittingPlex:
    """A fake Plex that splits a folder's album when the folder is re-synced in two parts."""

    def __init__(self) -> None:
        self.syncs: list[list[str]] = []
        self.split_folders: set[str] = set()

    def resync(self, paths: list[Path]) -> dict[str, Any]:
        folders = {str(Path(path).parent) for path in paths}
        for earlier in self.syncs:
            if folders & {str(Path(path).parent) for path in earlier}:
                self.split_folders |= folders & {str(Path(path).parent) for path in earlier}
        self.syncs.append([str(path) for path in paths])
        return {"status": "completed", "files": len(paths)}


def test_the_genre_repair_resyncs_each_folder_once_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-splits")
    service = AutomationService.open(seeded.app_paths)
    try:
        mirror = tmp_path / "mirror"
        album = [seeded.media_directory / "Album" / f"0{n} Song.mp3" for n in (1, 2, 3)]
        other = [seeded.media_directory / "Other" / "01 Song.mp3"]
        for path in (*album, *other):
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(seeded.source_path, path)
            _tagged(path, "BadMusic")
            copy = mirror / path.relative_to(seeded.media_directory)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            _tagged(copy, "Country")
        service.scan(selected_files=[*album, *other])
        service.update_settings(
            {
                "genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror}"],
                "plex_enabled": True,
                "plex_credential_ref": "keyring:synthetic",
                "plex_library_key": "1",
                "plex_windows_root": str(seeded.media_directory),
                "plex_server_root": "/music",
            }
        )
        plex = _SplittingPlex()
        monkeypatch.setattr(GenreRepairOperations, "_plex_step", plex.resync)
        merges: list[list[str]] = []

        def merge(_service: Any, paths: Any, *, origin: str) -> dict[str, Any]:
            merges.append([str(path) for path in paths])
            return {"status": "none", "origin": origin}

        monkeypatch.setattr(genre_repair_operations, "merge_split_albums_after_writes", merge)
        preview = service.preview_genre_repair(paths=[*album, *other])
        assert preview["file_count"] == 4

        result = service.execute_genre_repair(
            confirmation_id=preview["confirmation_id"], batch_size=2
        )

        assert result["written"] == 4 and all(_genre(path) == "Country" for path in album)
        # The three-file folder is larger than a batch: written in two batches, re-synced once.
        assert plex.split_folders == set()
        album_syncs = [sync for sync in plex.syncs if Path(sync[0]).parent == album[0].parent]
        assert len(album_syncs) == 1 and sorted(album_syncs[0]) == sorted(map(str, album))
        assert any(batch.get("plex_deferred") for batch in result["batches"])
        assert len(merges) == 1 and sorted(merges[0]) == sorted(map(str, [*album, *other]))
        assert result["plex_after"]["split_albums"]["status"] == "none"
    finally:
        service.close()


def _service(tmp_path: Path, mode: str, splits: list[dict[str, Any]]) -> Any:
    calls: dict[str, list[Any]] = {"preview": [], "execute": [], "check": []}

    def plex_check(paths: list[Path]) -> dict[str, Any]:
        calls["check"].append(paths)
        return {"album_splits": splits}

    def preview(group_ids: list[str], *, scope: str) -> dict[str, Any]:
        calls["preview"].append((list(group_ids), scope))
        return {"confirmation_id": "c" * 64}

    def execute(group_ids: list[str], *, confirmation_id: str, scope: str) -> dict[str, Any]:
        calls["execute"].append((list(group_ids), confirmation_id, scope))
        return {"status": "completed", "merged": len(group_ids)}

    return SimpleNamespace(
        _settings=lambda: SimpleNamespace(
            plex_merge_split_albums_after_writes=mode, plex_enabled=True
        ),
        plex_check=plex_check,
        preview_plex_album_consolidation=preview,
        execute_plex_album_consolidation=execute,
        paths=SimpleNamespace(data_dir=tmp_path),
        calls=calls,
    )


SAME_FOLDER = {
    "folder": r"D:\Music\Your Artist\Dream",
    "next_step": {
        "operation": "plex.album_duplicates.consolidate.preview",
        "arguments": {"group_ids": ["101:dream"], "scope": "same_folder"},
    },
}
# Containers with other artists or titles: the regroup's, never merged here.
OTHER_TITLES = {
    "folder": r"D:\Music\Your Artist\Mixed",
    "next_step": {"operation": "plex.regroup.preview", "arguments": {"paths": ["x"]}},
}


def test_a_split_after_the_resync_is_merged_within_its_folder(tmp_path: Path) -> None:
    service = _service(tmp_path, "automatic", [SAME_FOLDER, OTHER_TITLES])

    result = merge_split_albums_after_writes(service, [Path("a.mp3")], origin="test")

    assert result["status"] == "merged" and result["left_for_regroup"] == 1
    assert service.calls["preview"] == [(["101:dream"], "same_folder")]
    assert service.calls["execute"] == [(["101:dream"], "c" * 64, "same_folder")]
    assert read_pending(tmp_path) == {}


def test_ask_lists_the_splits_and_off_does_not_look(tmp_path: Path) -> None:
    asked = _service(tmp_path, "ask", [SAME_FOLDER])

    listed = merge_split_albums_after_writes(asked, [Path("a.mp3")], origin="test")

    assert listed["status"] == "listed" and asked.calls["execute"] == []
    assert listed["next_step"]["arguments"] == {"group_ids": ["101:dream"], "scope": "same_folder"}
    assert [item["group_id"] for item in read_pending(tmp_path)["groups"]] == ["101:dream"]
    assert pending_line(tmp_path) == "1 album is split in Plex after BeatNeat's writes"
    # Listed once, however often it is found again.
    merge_split_albums_after_writes(asked, [Path("a.mp3")], origin="test")
    assert len(read_pending(tmp_path)["groups"]) == 1

    off = _service(tmp_path / "off", "off", [SAME_FOLDER])
    assert merge_split_albums_after_writes(off, [Path("a.mp3")], origin="test")["status"] == "off"
    assert off.calls["check"] == []


def test_cross_folder_groups_and_other_titles_are_left_alone(tmp_path: Path) -> None:
    service = _service(tmp_path, "automatic", [OTHER_TITLES])

    result = merge_split_albums_after_writes(service, [Path("a.mp3")], origin="test")

    assert result["status"] == "none" and result["left_for_regroup"] == 1
    assert service.calls["preview"] == [] and service.calls["execute"] == []


def test_a_merge_made_later_clears_the_listed_split(tmp_path: Path) -> None:
    from beatneat.automation.plex_split_merge import forget_merged

    service = _service(tmp_path, "ask", [SAME_FOLDER])
    merge_split_albums_after_writes(service, [Path("a.mp3")], origin="test")

    forget_merged(service, ["101:dream"])

    assert pending_line(tmp_path) is None

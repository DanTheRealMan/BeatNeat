"""0.7.97 part B: partial consolidation under the duplicate-albums rule (merge only
same-folder splits; cross-folder groups wait for the duplicates pass).

Example: Plex listed "Blade Runner" three times under one artist, two containers in
Main Library/New American Orchestra/Blade Runner (one album Plex split inside its folder) and one in
Main Library/Vangelis/Blade Runner. The group was refused as a whole (two album artists), so the
same-folder split stayed. Now the folder's two containers merge and the third waits. A fake Plex
only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0744_plex_album_duplicates import (
    FakeAlbumPlex,
    Mapper,
    write_track,
)

from beatneat.application.plex_album_duplicates import group_id_for
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.plex_album_duplicate_operations import (
    PlexAlbumDuplicateOperations,
    invalidate_album_catalog_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.plex_album_merge_repository import PlexAlbumMergeEventStore
from beatneat.domain.plex_album_duplicates import album_title_identity

NAO = "Main Library/New American Orchestra/Blade Runner"
VANGELIS = "Main Library/Vangelis/Blade Runner"
GROUP = group_id_for("500", album_title_identity("Blade Runner").key)
REVOLVER = group_id_for("100", album_title_identity("Revolver").key)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_album_catalog_cache()
    monkeypatch.setattr(PlexAlbumDuplicateOperations, "verify_delays_seconds", (0.0, 0.0))


def _library(tmp_path: Path, **settings: Any) -> tuple[AutomationService, FakeAlbumPlex, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    plex = FakeAlbumPlex()
    plex.album("501", "500", "Vangelis", "Blade Runner", year=1982)
    plex.album("502", "500", "Vangelis", "Blade Runner", year=1982)
    plex.album("503", "500", "Vangelis", "Blade Runner", year=1994)
    # The Beatles' Revolver in three folders (a cross-folder group only).
    plex.album("201", "100", "The Beatles", "Revolver", year=1966)
    plex.album("202", "100", "The Beatles", "Revolver", year=1966)
    files = {
        "1": ("501", f"{NAO}/01 Love Theme.mp3", "New American Orchestra", "1982"),
        "2": ("501", f"{NAO}/02 Main Titles.mp3", "New American Orchestra", "1982"),
        "3": ("502", f"{NAO}/03 End Titles.mp3", "New American Orchestra", "1982"),
        "4": ("503", f"{VANGELIS}/01 Main Titles.mp3", "Vangelis", "1994"),
        "5": ("201", "Main Library/Beatles/Revolver/01 Taxman.mp3", "The Beatles", "1966"),
        "6": ("202", "Backups/Beatles/Revolver/02 Eleanor Rigby.mp3", "The Beatles", "1966"),
    }
    for key, (album, relative, album_artist, year) in files.items():
        write_track(
            library / relative,
            album=str(plex.albums[album]["title"]),
            album_artist=album_artist,
            title=Path(relative).stem,
            year=year,
        )
        plex.track(key, album, "/music/" + relative)
    service.add_root(library)
    service.scan(roots=[library])
    configured = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
        **settings,
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (configured, client, Mapper(library))  # type: ignore[method-assign]
    return service, plex, library


def test_a_mixed_group_merges_its_same_folder_split_and_holds_the_other_folder(
    tmp_path: Path,
) -> None:
    service, plex, library = _library(tmp_path)
    try:
        preview = service.invoke(
            "plex.album_duplicates.consolidate.preview", {"group_ids": [GROUP]}
        )
        result = service.invoke(
            "plex.album_duplicates.consolidate.execute",
            {"group_ids": [GROUP], "confirmation_id": preview["confirmation_id"]},
        )
        journal = PlexAlbumMergeEventStore(service.session_factory).list_recent(limit=10)
    finally:
        service.close()

    assert preview["plex_album_consolidation_mixed_groups"] == "same_folder_parts"
    (entry,) = preview["groups"]
    assert entry["primary"]["rating_key"] == "501"
    assert [item["rating_key"] for item in entry["duplicates"]] == ["502"]
    (folder,) = entry["part"]["folders"]
    assert Path(folder) == library / NAO
    assert entry["part"]["other_containers"] == ["503"]
    (held,) = preview["held_cross_folder"]
    assert held["rating_key"] == "503" and held["reason"] == "cross_folder_waits_for_duplicates"
    assert plex.merges == [("501", ["502"])]
    (outcome,) = result["groups"]
    assert outcome["outcome"] == "verified"
    assert outcome["verification"]["part_merged"] is True
    assert outcome["verification"]["other_containers"] == ["503"]
    assert "503" in plex.albums  # the other folder's container stays
    assert result["held_cross_folder_count"] == 1
    (operation,) = journal
    assert operation.state == "VERIFIED"
    assert operation.folder is not None and "New American Orchestra" in operation.folder


def test_whole_group_keeps_the_mixed_group_apart_as_before(tmp_path: Path) -> None:
    service, plex, _library_root = _library(
        tmp_path, plex_album_consolidation_mixed_groups="whole_group"
    )
    try:
        preview = service.preview_plex_album_consolidation([GROUP])
    finally:
        service.close()

    assert preview["groups"] == [] and preview["confirmation_id"] is None
    (refused,) = preview["refused"]
    assert refused["reason"] == "keep_separate"
    assert "album_artist_conflict" in refused["keep_separate_reasons"]
    assert plex.writes() == []


def test_same_folder_scope_never_merges_a_cross_folder_group(tmp_path: Path) -> None:
    service, plex, _library_root = _library(tmp_path)
    try:
        scoped = service.invoke(
            "plex.album_duplicates.consolidate.preview",
            {"group_ids": [REVOLVER], "scope": "same_folder"},
        )
        whole = service.preview_plex_album_consolidation([REVOLVER])
        mixed = service.preview_plex_album_consolidation([GROUP], scope="same_folder")
    finally:
        service.close()

    assert scoped["groups"] == [] and scoped["scope"] == "same_folder"
    assert scoped["refused"][0]["reason"] == "cross_folder_only"
    assert len(scoped["held_cross_folder"]) == 2
    # A group whose containers all sit in different folders is decided as one by default
    # (merges of albums split across folders stay possible).
    assert [entry["group_id"] for entry in whole["groups"]] == [REVOLVER]
    assert "part" not in whole["groups"][0]
    # The same-folder scope plans the mixed group's folder part too, bound to its scope.
    assert [entry["primary"]["rating_key"] for entry in mixed["groups"]] == ["501"]
    assert mixed["confirmation_id"] and mixed["confirmation_id"] != whole["confirmation_id"]
    assert plex.writes() == []


def test_the_stale_frames_rewrite_consolidates_same_folder_parts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.stale_frames_operations import StaleFramesRewriteOperations

    service, _plex, library = _library(tmp_path)
    calls: list[tuple[str, Any]] = []
    check = {
        "album_splits": [
            {
                "next_step": {
                    "operation": "plex.album_duplicates.consolidate.preview",
                    "arguments": {"group_ids": [GROUP], "scope": "same_folder"},
                }
            }
        ]
    }

    class _Check:
        def resync_paths(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"status": "completed"}

    def preview(group_ids: list[str], *, scope: str = "group") -> dict[str, Any]:
        calls.append(("preview", scope))
        return {"confirmation_id": "c"}

    def execute(group_ids: list[str], *, confirmation_id: str, scope: str = "group") -> Any:
        calls.append(("execute", scope))
        return {"status": "completed"}

    monkeypatch.setattr(service, "_plex_check", lambda: _Check())
    monkeypatch.setattr(service, "plex_check", lambda _paths: check)
    monkeypatch.setattr(service, "preview_plex_album_consolidation", preview)
    monkeypatch.setattr(service, "execute_plex_album_consolidation", execute)
    try:
        result = StaleFramesRewriteOperations(service)._plex_step(
            [library / NAO / "01 Love Theme.mp3"]
        )
    finally:
        service.close()

    assert UserSettings().stale_frames_rewrite_consolidate == "after_verify"
    assert result["consolidate_setting"] == "after_verify"
    assert calls == [("preview", "same_folder"), ("execute", "same_folder")]

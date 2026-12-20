"""0.8.64: on the automation server, a library folder the playlist search could not look in never
holds an Apply.

A saved library folder that no longer exists is listed in ``playlist_problems`` with ``kind``
``folder``; ``playlist_exception_confirmation_id`` is null and the execute runs without one (an id
an older client still sends is accepted), updating every playlist the search found. One inside
another saved folder that includes subfolders is not listed at all.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from beatneat.application.playlist_file_updates import MISSING_LIBRARY_FOLDER_REASON
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot

OPTIONS = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}


def _save_root(service: AutomationService, path: Path) -> None:
    with service.session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path, recursive=True), available=True)
        session.commit()


def _older_client_id(scope: str, problems: list[dict[str, object]]) -> str:
    """The id a 0.8.63 server gave for the same folder problems (a client may still send it)."""

    payload = {
        "operation": scope,
        "leave_playlist_problems": [
            {"path": problem["path"], "reason": problem["reason"]} for problem in problems
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def test_review_apply_with_only_a_missing_folder_executes_without_the_choice(
    tmp_path: Path,
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-folder-apply")
    source = seed.source_path
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(f"{source.name}\n".encode())
    gone = seed.app_paths.database_path.parent.parent / "Old share" / "Music"
    service = AutomationService.open(seed.app_paths)
    try:
        _save_root(service, gone)
        service.approve(source, seed.candidate_id)
        preview = service.preview_review_apply(source, seed.candidate_id, **OPTIONS)
        target = Path(preview["manifest"]["target_path"])
        assert preview["playlist_problems"] == [
            {"path": str(gone), "reason": MISSING_LIBRARY_FOLDER_REASON, "kind": "folder"}
        ]
        assert preview["playlist_exception_confirmation_id"] is None
        assert [edit["original"]["identity"]["path"] for edit in preview["playlist_edits"]] == [
            str(ready)
        ]
        # An older client still sends the id it was given for the folder: accepted.
        receipt = service.execute_review_apply(
            source,
            seed.candidate_id,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            playlist_exception_confirmation_id=_older_client_id(
                preview["confirmation_id"], preview["playlist_problems"]
            ),
            synchronize_plex=False,
            **OPTIONS,
        )
        assert receipt["operation_id"]
        assert not source.exists() and target.exists()
        assert ready.read_bytes() == f"{target.name}\n".encode()
    finally:
        service.close()


def test_rename_with_only_a_missing_folder_executes_without_an_id(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-folder-rename")
    source = seed.source_path
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(f"{source.name}\n".encode())
    gone = seed.app_paths.database_path.parent.parent / "Old share" / "Music"
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(OPTIONS)
        _save_root(service, gone)
        preview = service.preview_filename_rename([source])
        (problem,) = preview["playlist_problems"]
        assert problem["kind"] == "folder" and problem["path"] == str(gone)
        assert preview["playlist_exception_confirmation_id"] is None
        receipt = service.execute_filename_rename(
            [source], confirmation_id=preview["confirmation_id"]
        )
        target = Path(receipt["changes"][0]["target"])
        assert not source.exists() and target.exists()
        assert ready.read_bytes() == f"{target.name}\n".encode()
    finally:
        service.close()


def test_a_missing_folder_inside_the_library_folder_is_not_listed(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-covered-folder")
    source = seed.source_path
    service = AutomationService.open(seed.app_paths)
    try:
        service.update_settings(OPTIONS)
        with service.session_factory() as session:
            (library,) = [root.path for root in RootRepository(session).list_roots()]
        _save_root(service, library / "Old Rips")
        preview = service.preview_filename_rename([source])
        assert preview["playlist_problems"] == []
        assert preview["playlist_exception_confirmation_id"] is None
    finally:
        service.close()


def test_a_removal_with_only_a_missing_folder_executes_without_an_id(tmp_path: Path) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-folder-removal")
    source = seed.source_path
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(f"{source.name}\nOther.mp3\n".encode())
    gone = seed.app_paths.database_path.parent.parent / "Old share" / "Music"
    service = AutomationService.open(seed.app_paths)
    try:
        _save_root(service, gone)
        preview = service.preview_library_delete([source])
        (problem,) = preview["playlist_problems"]
        assert problem["kind"] == "folder"
        assert preview["playlist_exception_confirmation_id"] is None
        result = service.execute_library_delete(
            [source], confirmation_id=preview["confirmation_id"]
        )
        assert result["completed_count"] == 1
        assert not source.exists()
        assert ready.read_bytes() == b"Other.mp3\n"
    finally:
        service.close()

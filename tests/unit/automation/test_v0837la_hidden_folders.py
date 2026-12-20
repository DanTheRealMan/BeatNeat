"""0.8.37 (part LA): a setting that renames hidden folders to visible ones.

A file inside a folder whose name starts with "." (hidden on a NAS and to Plex) kept that folder
when it was written: BeatNeat never renamed folders, and Keep Current and flat file-name formats
do not render one. With ``hidden_folders`` = ``make_visible`` (default ``keep``) a write that keeps
the folder moves the file into the folder's visible spelling, each leading "." written as U+2024
(the convention hidden file names follow since 0.7.27); the hidden folder is left in place.
Synthetic UAT seed only.
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

import pytest

from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.over_long_paths import write_target
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.naming import NamingMetadata, with_visible_folders

_DOT = "\N{ONE DOT LEADER}"


def test_folders_get_their_visible_spelling_and_the_file_name_is_left_alone() -> None:
    path = PureWindowsPath(".Archive", "..Old", "Albums", ".Song.mp3")
    assert with_visible_folders(path) == PureWindowsPath(
        f"{_DOT}Archive", f"{_DOT}{_DOT}Old", "Albums", ".Song.mp3"
    )
    assert with_visible_folders(PureWindowsPath("Song.mp3")) == PureWindowsPath("Song.mp3")


@pytest.mark.parametrize(("visible", "folder"), [(False, ".Archive"), (True, f"{_DOT}Archive")])
def test_a_kept_folder_is_hidden_or_visible_by_the_setting(visible: bool, folder: str) -> None:
    root = Path("M:/Music")
    target = write_target(
        source=root / ".Archive" / "Artist - Title.mp3",
        library_root=root,
        mode="keep_current",
        template="{artist} - {title}.mp3",
        metadata=NamingMetadata(
            album_artist="Artist",
            album="Album",
            title="Title",
            disc_number=None,
            disc_total=None,
            track_number=None,
            track_total=None,
            artist="Artist",
        ),
        include_disc_when_single=False,
        visible_folders=visible,
    )
    assert target.relative == PureWindowsPath(folder, "Artist - Title.mp3")


def _hidden_seed(tmp_path: Path, name: str, **settings: object) -> tuple[AutomationService, Path]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    source = seeded.source_path
    hidden = source.parent / ".Archive" / source.name
    hidden.parent.mkdir()
    source.rename(hidden)
    stat = hidden.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).relocate_filename_only(
            source_path=source,
            target_path=hidden,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
        )
    service.update_settings({"backup_directory": str(seeded.backup_directory), **settings})
    service.approve(hidden, seeded.candidate_id)
    return service, hidden


@pytest.mark.parametrize("setting", ["keep", "make_visible"])
def test_a_keep_current_apply_moves_the_file_out_of_a_hidden_folder_only_when_set(
    tmp_path: Path, setting: str
) -> None:
    service, hidden = _hidden_seed(
        tmp_path, f"apply-{setting}", path_update_mode="keep_current", hidden_folders=setting
    )
    try:
        candidate = _candidate(service, hidden)
        preview = service.preview_review_apply(hidden, candidate)
        target = Path(preview["manifest"]["target_path"])
        result = service.execute_review_apply(
            hidden,
            candidate,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
        )
    finally:
        service.close()

    if setting == "keep":
        assert target == hidden
        assert hidden.is_file()
    else:
        visible = hidden.parent.parent / f"{_DOT}Archive" / hidden.name
        assert target == visible
        assert Path(result["target_path"]) == visible and visible.is_file()
        assert not hidden.exists() and hidden.parent.is_dir()  # the hidden folder stays


def test_a_rename_with_a_flat_format_moves_the_file_to_the_visible_folder(tmp_path: Path) -> None:
    service, hidden = _hidden_seed(tmp_path, "rename", hidden_folders="make_visible")
    try:
        plan = FilenameRenameService(service.session_factory).preview(
            (hidden,),
            naming_template="{artist} - {title}.mp3",
            include_disc_when_single=False,
            backup_root=Path(service._settings().backup_directory or ""),
        )
    finally:
        service.close()

    (member,) = plan.plan.members
    assert member.target_path.parent == hidden.parent.parent / f"{_DOT}Archive"


def _candidate(service: AutomationService, path: Path) -> str:
    item = service._review_queue_item(path)
    assert item is not None and item.top_candidate_id is not None
    return str(item.top_candidate_id)

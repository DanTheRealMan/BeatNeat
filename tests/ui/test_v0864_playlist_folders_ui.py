"""0.8.64: a library folder the playlist search could not look in never holds Review's Apply.

On 2026-12-03 every move or rename Apply showed "1 library folder can't be searched for
playlists: tick “Leave these playlists unchanged” …" and kept Apply disabled until the box was
ticked. Owner: one folder read error should not prevent the other playlists' updates. The folder
is now an information line; a playlist that cannot be read or changed still asks for the choice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _select_and_approve
from tests.ui.test_v0863_bulk_apply_hardening_ui import _idle, _window

from beatneat.application.playlist_file_updates import (
    LEAVE_PLAYLISTS_UNCHANGED,
    MISSING_LIBRARY_FOLDER_REASON,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui import review_apply_controller
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_dialog_fields,
)
from beatneat.ui.write_confirmation import (
    SHOW_THE_LIST,
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationSpec,
)

_FOLDER_LINE = (
    "1 library folder couldn't be searched for playlists, so any playlists there weren't checked."
)
_FOLDER = {
    "path": "C:/Music/Old Rips",
    "reason": MISSING_LIBRARY_FOLDER_REASON,
    "kind": "folder",
}
_PLAYLIST = {
    "path": "C:/Music/Broken.m3u8",
    "reason": "The playlist is not valid UTF-8.",
    "kind": "playlist",
}


def _spec(**fields: Any) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        title="Apply 1 change",
        summary="The file moves.",
        rows=(ChangeRow("Old Song.mp3", "File name", "Old Song.mp3", "New Song.mp3"),),
        steps=("Back up the file.", "Move and verify it."),
        **fields,
    )


def test_a_folder_alone_is_information_and_asks_for_nothing() -> None:
    fields = playlist_exception_dialog_fields([_FOLDER])
    assert fields["required_acknowledgement"] == ""
    assert fields["details_problem"] == _FOLDER_LINE
    assert fields["problems"] == (_FOLDER_LINE,)
    assert fields["extra_details"] == f"C:/Music/Old Rips - {MISSING_LIBRARY_FOLDER_REASON}"
    assert fields["extra_details_name"] == "Library folders the playlist search could not look in"
    two = playlist_exception_dialog_fields([_FOLDER, {**_FOLDER, "path": "C:/Music/Other"}])
    assert two["details_problem"].startswith("2 library folders couldn't be searched")
    more = playlist_exception_dialog_fields(
        [_FOLDER, {"path": None, "reason": "More library folders…", "kind": "folder"}]
    )
    assert more["details_problem"].startswith("More than 1 library folders couldn't be searched")
    assert more["required_acknowledgement"] == ""


def test_a_playlist_problem_still_asks_and_a_mixed_one_names_both() -> None:
    playlist = playlist_exception_dialog_fields([_PLAYLIST])
    assert playlist["required_acknowledgement"] == LEAVE_PLAYLISTS_UNCHANGED
    assert playlist["details_problem"] == (
        f"1 local playlist can't be updated: tick “{LEAVE_PLAYLISTS_UNCHANGED}” to apply without "
        "changing it."
    )
    mixed = playlist_exception_dialog_fields([_FOLDER, _PLAYLIST], ("Left out: A.mp3.",))
    assert mixed["required_acknowledgement"] == LEAVE_PLAYLISTS_UNCHANGED
    assert mixed["details_problem"] == f"{playlist['details_problem']} {_FOLDER_LINE}"
    assert mixed["problems"] == ("Left out: A.mp3.", mixed["details_problem"])
    assert mixed["extra_details_name"] == (
        "Local playlists and library folders that cannot be updated or searched"
    )
    # The "more problems" line of a playlist (no path, not a folder) asks too.
    other = playlist_exception_dialog_fields(
        [{"path": None, "reason": "More playlist problems were found.", "kind": "other"}]
    )
    assert other["required_acknowledgement"] == LEAVE_PLAYLISTS_UNCHANGED
    # Already chosen in a removal: nothing to tick, and the folder line stays information.
    chosen = playlist_removal_dialog_fields(
        {"playlist_problems": [_FOLDER, _PLAYLIST], "playlist_removal_choice": "leave_playlists"}
    )
    assert chosen["required_acknowledgement"] == ""
    assert chosen["details_problem"] == (
        f"1 local playlist can't be updated: as you chose, it stays unchanged. {_FOLDER_LINE}"
    )


def test_the_write_button_is_enabled_with_a_folder_alone(qtbot: Any) -> None:
    dialog = StructuredWriteDialog(_spec(**playlist_exception_dialog_fields([_FOLDER])))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    panel = dialog.panel
    assert panel.acknowledgement_box is None
    assert panel.confirm_button.isEnabled()
    assert panel.blocked_reason() == ""
    # The line links to the folders' list.
    assert SHOW_THE_LIST in panel.problems_label.text()


def test_reviews_apply_goes_ahead_with_a_missing_saved_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-review-folder")
    source = seeded.source_path
    ready = source.with_name("Ready.m3u8")
    ready.write_bytes(f"{source.name}\n".encode())
    gone = tmp_path / "Old share" / "Music"
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(gone, recursive=True), available=True)
        session.commit()
    settings = {
        "path_update_mode": "standardized",
        "naming_template": "{artist} - {title}.mp3",
        "playlist_files_follow_changes": True,
        "apply_changes_immediately": False,
    }
    shown: list[WriteConfirmationSpec] = []

    def confirm(parent: Any, spec: WriteConfirmationSpec, **_options: object) -> bool:
        shown.append(spec)
        dialog = StructuredWriteDialog(spec, parent)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)
        enabled = dialog.panel.confirm_button.isEnabled()
        dialog.close()
        return enabled

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    window = _window(qtbot, seeded, **settings)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)

    (spec,) = shown
    assert spec.required_acknowledgement == ""
    assert _FOLDER_LINE in spec.problems
    assert str(gone) in spec.extra_details
    # Apply went ahead: the file moved and the playlist the search found follows it.
    assert not source.exists()
    (moved,) = [line for line in ready.read_text(encoding="utf-8").splitlines() if line]
    assert moved != source.name and (source.parent / moved).exists()


def test_with_apply_changes_immediately_a_folder_alone_opens_no_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """0.8.64 ruling: a folder-only notice does not force the confirmation open; it is said on
    Review's progress line and in the Apply's History line."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-immediate-folder")
    source = seeded.source_path
    gone = tmp_path / "Old share" / "Music"
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(gone, recursive=True), available=True)
        session.commit()
    settings = {
        "path_update_mode": "standardized",
        "naming_template": "{artist} - {title}.mp3",
        "playlist_files_follow_changes": True,
        "apply_changes_immediately": True,
    }
    shown: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec, **_options: object) -> bool:
        shown.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    window = _window(qtbot, seeded, **settings)
    recorded: list[tuple[str, str]] = []
    real_record = window._record_workflow_activity

    def record(**values: Any) -> Any:
        recorded.append((values["event_type"], values["message"]))
        return real_record(**values)

    monkeypatch.setattr(window, "_record_workflow_activity", record)
    details: list[str] = []
    window.review_apply_controller.steps.detail.connect(details.append)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)

    assert shown == []
    assert not source.exists()
    completed = [message for event, message in recorded if event == "COMPLETED"]
    assert completed and _FOLDER_LINE in completed[-1]
    qtbot.waitUntil(lambda: _FOLDER_LINE in details, timeout=5_000)

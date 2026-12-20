"""0.8.64: Kodi's playlist notes are information on the desktop, as library folders are.

A Kodi device whose **Kodi: Playlist folder** is blank gives the playlist review a plain note
("Living room's playlist files weren't checked: ..."). With Apply changes immediately on, the note
alone no longer opens Review's Apply or Bulk Apply confirmation, nor Rename's: it is said on the
progress line and in the Apply's History line, or in the rename's finished status. A Kodi playlist
file that cannot be read is a problem, and it still asks for "Leave these playlists unchanged".
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _select_and_approve
from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved, _idle, _window

from beatneat.application.playlist_file_updates import LEAVE_PLAYLISTS_UNCHANGED
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import filename_rename_controller as rename_module
from beatneat.ui import review_apply_controller
from beatneat.ui.filename_rename_controller import rename_job_conflict
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

BLANK = "Living room's playlist files weren't checked: Kodi: Playlist folder is blank."
_WAIT_MS = 30_000


def _kodi(music: Path, folder: Path | None) -> list[dict[str, object]]:
    return [
        {
            "enabled": True,
            "name": "Living room",
            "mappings": [{"local_root": str(music), "server_root": "smb://nas/Music"}],
            "playlist_folder": "" if folder is None else str(folder),
        }
    ]


def _settings(seeded: UatSeedResult, folder: Path | None, **more: Any) -> dict[str, Any]:
    return {
        "path_update_mode": "standardized",
        "naming_template": "{artist} - {title}.mp3",
        "playlist_files_follow_changes": True,
        "apply_changes_immediately": True,
        "media_server_kodi": _kodi(seeded.media_directory, folder),
        **more,
    }


def _record(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    recorded: list[tuple[str, str]] = []
    real_record = window._record_workflow_activity

    def record(**values: Any) -> Any:
        recorded.append((values["event_type"], values["message"]))
        return real_record(**values)

    monkeypatch.setattr(window, "_record_workflow_activity", record)
    return recorded


def _confirmations(
    monkeypatch: pytest.MonkeyPatch, module: Any, answer: bool
) -> list[WriteConfirmationSpec]:
    shown: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: Any, **_options: object) -> bool:
        shown.append(spec)
        return answer

    monkeypatch.setattr(module, "confirm_write", confirm)
    return shown


def test_a_kodi_note_alone_opens_no_apply_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-kodi-note-apply")
    source = seeded.source_path
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    window = _window(qtbot, seeded, **_settings(seeded, None))
    recorded = _record(window, monkeypatch)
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
    assert completed and BLANK in completed[-1]
    qtbot.waitUntil(lambda: BLANK in details, timeout=5_000)


def test_a_kodi_note_alone_opens_no_bulk_apply_confirmation(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-kodi-note-bulk")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        first = _approved(service, seeded, "Note A.mp3", "Note A Title", "Note Album")
        second = _approved(service, seeded, "Note B.mp3", "Note B Title", "Note Album")
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    window = _window(qtbot, seeded, **_settings(seeded, None))
    recorded = _record(window, monkeypatch)
    window.review_apply_controller.start_bulk_apply((first, second), scope="selected")
    _idle(qtbot, window)

    assert shown == []
    assert not first.exists() and not second.exists()
    completed = [message for event, message in recorded if event == "COMPLETED"]
    assert completed and BLANK in completed[-1]


def test_an_unreadable_kodi_playlist_still_asks_for_the_choice(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-kodi-unreadable")
    source = seeded.source_path
    folder = tmp_path / "Kodi" / "userdata" / "playlists" / "music"
    folder.mkdir(parents=True)
    (folder / "Broken.m3u8").write_bytes(b"#EXTM3U\n\xff\xfe not text\n")
    shown = _confirmations(monkeypatch, review_apply_controller, False)
    window = _window(qtbot, seeded, **_settings(seeded, folder))
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None
    apply_button.click()
    _idle(qtbot, window)

    (spec,) = shown
    assert spec.required_acknowledgement == LEAVE_PLAYLISTS_UNCHANGED
    assert "Broken.m3u8" in spec.extra_details
    assert source.exists()  # declined: nothing changed


def test_a_kodi_note_alone_opens_no_rename_confirmation_and_is_said_when_it_finishes(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-0864-kodi-note-rename")
    source = seeded.source_path
    settings = _settings(seeded, None)
    # The rename's preview reads the saved settings, as the desktop saves them.
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory.begin() as session:
        repository = UserSettingsRepository(session)
        repository.save(UserSettings.model_validate({**repository.load().model_dump(), **settings}))
    shown = _confirmations(monkeypatch, rename_module, True)
    window = _window(qtbot, seeded, **settings)
    controller = window.filename_rename_controller
    qtbot.waitUntil(
        lambda: window.database_writer_state == "ready" and not rename_job_conflict(window),
        timeout=_WAIT_MS,
    )
    controller._rename((source,), "Library")
    status = window.status_label
    qtbot.waitUntil(
        lambda: (
            status.text().startswith("Filename update completed")
            and controller.mutation_job.thread is None
        ),
        timeout=_WAIT_MS,
    )

    assert shown == []
    assert not source.exists()
    assert status.toolTip().startswith(BLANK)

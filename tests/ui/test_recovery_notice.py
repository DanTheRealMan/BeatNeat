"""An unsupported tool discloses the limit before confirmation."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v0920_rename_albums import window as window

from beatneat.config import UserSettings
from beatneat.ui.run_capacity import cover_allowance, recovery_question
from beatneat.ui.write_confirmation import WriteConfirmationPanel, WriteConfirmationSpec


def test_local_rename_rebuilds_and_requires_one_confirmation(
    window: Any, qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    root, second = tmp_path / "backups", tmp_path / "other"
    root.mkdir(exist_ok=True)
    (root / "saved").write_bytes(b"old")
    second.mkdir()
    path = next((tmp_path / "library").rglob("old.mp3"))
    before = path.read_bytes()
    window._user_settings = window._user_settings.model_copy(
        update={
            "full_auto_recovery_response": "secondary",
            "secondary_recovery_directory": str(second),
            "recovery_max_file_count": 1,
            "apply_changes_immediately": True,
        }
    )
    answers = []
    refused = []

    def accept(parent: Any, spec: Any, **kwargs: Any) -> bool:
        answers.append(spec.scope)
        return True

    monkeypatch.setattr("beatneat.ui.filename_rename_controller.confirm_write", accept)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args: refused.append(args))
    monkeypatch.setattr(
        window.library_actions_controller, "selected_inventory_paths", lambda: (path,)
    )
    window.filename_rename_controller.rename_library_selection((path,))
    qtbot.waitUntil(
        lambda: (
            window._filename_preflight_thread is None and window._filename_mutation_thread is None
        ),
        timeout=15000,
    )
    assert not refused and len(answers) == 1, (
        window.status_label.text(),
        window.status_label.toolTip(),
        window._user_settings.full_auto_recovery_response,
        window._user_settings.recovery_max_file_count,
    )
    assert str(second) in answers[0]
    assert not path.exists()
    assert any(p.read_bytes() == before for p in second.rglob("*") if p.is_file())
    assert [p.name for p in root.iterdir()] == ["saved"]


def test_cleanup_opens_preview_for_saved_folder_only(
    window: Any, qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    root = tmp_path / "backups"
    root.mkdir(exist_ok=True)
    window._user_settings = window._user_settings.model_copy(
        update={
            "full_auto_recovery_response": "cleanup",
            "recovery_max_file_count": 1,
        }
    )
    opened = []
    controls = window.backup_controls
    monkeypatch.setattr(controls, "free_recovery_space", lambda **kw: opened.append(kw))
    assert not controls.assess_recovery_capacity(
        root, planned_file_count=2, planned_bytes=300
    ).allowed
    qtbot.waitUntil(lambda: bool(opened), timeout=1500)
    assert opened == [{"for_paused_run": True}]


def test_fixed_destination_before_start(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    spec = WriteConfirmationSpec(title="Update", summary="Update", steps=(), rows=())
    for response in ("current", "secondary", "pause", "cleanup"):
        parent._user_settings = UserSettings(full_auto_recovery_response=response)
        panel = WriteConfirmationPanel(spec, parent)
        note = panel.findChild(QLabel, "recoveryResponse")
        if response == "current":
            assert note is None
        else:
            assert note is not None
            assert ("second folder" in note.text()) == (response == "secondary")
            assert ("cleanup" in note.text()) == (response == "cleanup")


def test_tool_confirmation_keeps_the_checked_destination() -> None:
    spec = WriteConfirmationSpec(title="Update", summary="Update", steps=(), rows=())
    asked = recovery_question(spec, {"recovery_notice": "Copies in Other"})
    assert "Copies in Other" in asked.problems


def test_combined_preview_respects_saved_limits_before_the_first_part() -> None:
    part = {
        "recovery_capacity": {
            "planned_file_count": 1,
            "planned_bytes": 10,
            "current_file_count": 0,
            "current_bytes": 0,
            "maximum_file_count": 1,
            "maximum_bytes": 100,
            "disk_free_bytes": 1000,
        }
    }
    assert cover_allowance([part, part]) is not None
    for response in ("secondary", "pause", "cleanup"):
        with pytest.raises(ValueError, match="preview"):
            cover_allowance([part, part], response=response)

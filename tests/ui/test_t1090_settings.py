"""Settings search and direct links use the same names, including unloaded pages."""

from pathlib import Path
from typing import Any

import pytest

from beatneat.automation.duplicate_copy_operations import REFUSAL_MESSAGES
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner


def test_missing_recovery_path_names_the_right_setting() -> None:
    message = REFUSAL_MESSAGES["backup_directory_required"]
    assert "Settings → Backups and recovery → Backups and Undo → Recovery folder" in message


@pytest.mark.parametrize("deferred", [True, False])
def test_settings_search_titles_and_focus(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deferred: bool
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "library.sqlite3")),
        defer_startup_work=deferred,
    )
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace

    def search(query: str, title: str) -> None:
        workspace.search_box.setText(query)
        assert workspace.search_results.count() > 0
        assert workspace.search_results.item(0).text().endswith(f"→  {title}")
        workspace._open_current_search_result()
        assert workspace.search_status.text().endswith(f"→ {title}")

    search("Tag editor", "Tag editor")
    editor = workspace.open_field("tag_editor_enabled")
    assert editor.objectName() == "tagEditorEnabledCheckBox"
    assert workspace.search_status.text().endswith("→ Tag editor")
    search("Enforced safety policies", "Enforced safety policies")
    workspace.open_setting("safety", "requiredSafetyPolicies")
    assert workspace.search_status.text().endswith("→ Enforced safety policies")
    assert SETTINGS_BY_FIELD["backup_directory"].topic == "Recovery folder"
    for term in ("recovery folder", "backup folder", "backup directory"):
        search(term, "Recovery folder")
        assert "Backups and recovery" in workspace.search_status.text()
        assert window.focusWidget() is window.settings_controls.backup_directory_setting
    assert (
        workspace.open_field("backup_directory")
        is window.settings_controls.backup_directory_setting
    )
    assert workspace.search_status.text().endswith("→ Recovery folder")
    window.close()

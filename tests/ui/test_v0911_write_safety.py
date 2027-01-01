"""The Writes panel links to existing editors. Its preview edits only the settings draft."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QPushButton

from beatneat.application.recovery_capacity import RecoveryUsageMeasurement
from beatneat.application.settings_presets import write_safety_changes
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "library.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.settings_workspace.open_setting("safety", "requiredSafetyPolicies")
    window.settings_change_tracker.refresh()
    return window


def test_recovery_edit_and_discard(window: MainWindow, tmp_path: Path) -> None:
    controls = window.settings_controls
    response = controls.full_auto_recovery_response_setting
    second = controls.secondary_recovery_directory_setting
    assert response.currentData() == "current"
    response.setCurrentIndex(response.findData("secondary"))
    second.setText(str(tmp_path / "Copies"))
    draft = window.settings_form.settings_from_controls()
    assert draft.full_auto_recovery_response == "secondary"
    assert draft.secondary_recovery_directory == second.text()
    window.settings_form.discard_settings_changes()
    assert response.currentData() == "current" and not second.text()


def test_space_pause_saves_large_queue_before_delivery(window: MainWindow, tmp_path: Path) -> None:
    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    controller = window.full_auto_controller
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(300_000))
    worker = FullAutoWorker(window._create_ui_automation_service(), paths, ScanCancellationToken())
    worker.capacity_store = controller.durable.store
    result = dict(
        count=len(paths),
        cancelled=True,
        stop_reason="recovery_capacity_blocked",
        capacity_offset=256,
        recovery_capacity_block={"planned_bytes": 20},
        capacity_items=[
            dict(path=str(paths[256]), applied=True),
            dict(path=str(paths[257]), applied=False, outcome="recovery_capacity_required"),
        ],
    )
    worker.keep_capacity_queue(result)
    saved = controller.durable.store.load(controller.job.key)
    assert saved and saved.done == 257 and saved.remaining[0] == str(paths[257])
    assert saved.remaining[-1] == str(paths[-1])
    assert result["capacity_left"] == paths[257:]


def test_recovery_pause_keeps_the_unwritten_song_and_opens_only_a_preview(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.ui.free_recovery_space import FreeRecoverySpaceDialog

    controller = window.full_auto_controller
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(3))
    controller._full_auto_batch = paths
    controller._full_auto_done = set(paths[:2])
    controller.job.begin(3)
    opened = []
    monkeypatch.setattr(
        FreeRecoverySpaceDialog, "start_preview", lambda self: opened.append(self.scope)
    )
    window._user_settings = window._user_settings.model_copy(
        update={"full_auto_recovery_response": "cleanup", "backup_directory": str(tmp_path)}
    )
    window.settings_controls.backup_directory_setting.setText(str(tmp_path / "Unsaved"))
    controller._on_full_auto_finished(
        dict(
            cancelled=True,
            count=3,
            applied_count=1,
            stop_reason="recovery_capacity_blocked",
            recovery_capacity_block=dict(
                planned_bytes=80, disk_free_bytes=31, planned_file_count=1
            ),
            items=[dict(path=str(paths[1]), outcome="recovery_capacity_required", applied=False)],
        )
    )
    assert controller._full_auto_left == paths[1:]
    assert "80" in window.status_label.text() and "31" in window.status_label.text()
    assert not opened
    controller._on_full_auto_thread_finished()
    assert opened == ["no_longer_needed"]
    assert window.backup_controls.free_space_dialog._root == tmp_path
    assert controller.job.state == "stopped"
    assert controller.job.progress.done == 1


def test_protections_fold_without_changing_settings(window: MainWindow, qtbot: Any) -> None:
    panel = window.findChild(QFrame, "requiredSafetyPolicies")
    toggle = panel.findChild(QPushButton, "safetyDetailsButton")
    assert toggle and toggle.isVisible() and toggle.accessibleName()
    rows = panel.findChildren(QFrame, "safetyPolicyRow")
    assert len(rows) == 5 and all(not row.isVisible() for row in rows)
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    assert all(row.isVisible() for row in rows)
    toggle.click()
    assert all(not row.isVisible() for row in rows)
    window.settings_change_tracker.refresh()
    assert not window.settings_change_tracker.pending


def test_write_links_have_one_value_and_one_destination_per_setting(window: MainWindow) -> None:
    panel = window.findChild(QFrame, "requiredSafetyPolicies")
    links = [
        button.objectName().split("_", 1)[1]
        for button in panel.findChildren(QPushButton)
        if button.objectName().startswith(("safetyLink_", "safetyOpen_"))
    ]
    assert "confirm_artwork_replacement" in links
    assert len(links) == len(set(links))
    for field in links:
        assert field in SETTINGS_BY_FIELD
        assert len(panel.findChildren(QLabel, f"safetyValue_{field}")) == 1, field


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_writes_and_settings_search_name_the_same_choices(language: str) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import content_preferences, write_safety_panel
    from beatneat.ui.settings_captions import field_caption

    with using_catalog(load_catalog(language)):
        captions = content_preferences._LABELS | write_safety_panel._LABELS
        assert {field: label() for field, label in captions.items()} == {
            field: field_caption(field, SETTINGS_BY_FIELD[field].topic) for field in captions
        }


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_external_edit_choices_and_help_are_localized(language: str) -> None:
    from beatneat.config import UserSettings
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_write_safety as words
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.setting_details.render import details_html
    from beatneat.ui.write_safety_settings import FileWritePolicySettingsGroup

    field = "external_edit_response"
    with using_catalog(load_catalog(language)):
        group = FileWritePolicySettingsGroup(UserSettings(), fields=(field,))
        combo = group.controls[field]
        assert combo.accessibleName() == words.EDIT_LABEL()
        assert combo.currentData() == "skip"
        help_text = details_html(SETTINGS_BY_FIELD[field], SETTING_DETAILS[field])
        for value, label in words.EDIT_CHOICES.items():
            combo.setCurrentIndex(combo.findData(value))
            assert label() == combo.currentText() and label() in help_text
            assert group.values()[field] == value
            if language != "en":
                assert label() != label.text


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_taken_name_choices_have_one_translated_label(language: str) -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import messages_write_safety, write_safety_panel
    from beatneat.ui.settings_captions import choice_caption
    from beatneat.ui.v0797a_settings import CHOICES

    field = "tranche_filename_collisions"
    with using_catalog(load_catalog(language)):
        labels = {v: choice_caption(field, v, "") for _, v in CHOICES[field]}
        assert set(labels) == {
            "report_duplicates",
            "attention_only",
            "skip",
            "number",
            "compare",
            "ask",
        }
        assert all(labels.values()) and len(set(labels.values())) == len(labels)
        for message in messages_write_safety.NAME_EFFECTS.values():
            assert "?" not in message()
        assert all("?" not in label for label in labels.values())
        for value, caption in labels.items():
            assert write_safety_panel._value(field, value) == caption
            if language != "en":
                with using_catalog(load_catalog("en")):
                    assert choice_caption(field, value, "") != caption


def test_links_show_the_draft_and_focus_real_editors(window: MainWindow) -> None:
    workspace = window.settings_workspace
    panel = window.findChild(QFrame, "requiredSafetyPolicies")
    more = panel.findChild(QPushButton, "safetyAdvancedButton")
    assert more
    more.click()
    fields = (
        "backup_strategy",
        "backup_directory",
        "backup_retention_days",
        "recovery_limit_mode",
        "full_auto_recovery_response",
        "secondary_recovery_directory",
        "recovery_max_file_count",
        "recovery_max_bytes",
        "recovery_min_free_percent",
        "recovery_limit_sizing",
        "full_auto_album_move_undo",
        "recovery_restore_whole_albums",
        "tranche_filename_collisions",
        "external_edit_response",
        "path_update_mode",
        "naming_template",
        "batch_failure_policy",
        "batch_failure_limit",
        "tranche_gate_max_failures",
        "isolate_failure_class",
        "write_confirmation_policy",
        "apply_changes_immediately",
        "confirm_full_auto_processing",
        "confirm_artwork_replacement",
    )
    for field in fields:
        workspace.open_setting("safety", "requiredSafetyPolicies")
        link = panel.findChild(QPushButton, f"safetyLink_{field}")
        assert link and link.isVisible() and link.accessibleName(), field
        assert panel.findChild(QLabel, f"safetyValue_{field}").text(), field
        link.click()
        editor = workspace.find_control(SETTINGS_BY_FIELD[field].control)
        assert editor is not None and editor.isVisible(), field
        if field == "naming_template" and not editor.isEnabled():
            # Only a custom pattern has an editable template.
            assert window.focusWidget() is workspace.find_control("namingPresetComboBox")
            continue
        if not editor.isEnabled():
            assert field in {"confirm_full_auto_processing", "confirm_artwork_replacement"}
            continue
        assert window.focusWidget() is editor or editor.isAncestorOf(window.focusWidget()), field
    workspace.open_setting("safety", "requiredSafetyPolicies")
    panel.findChild(QPushButton, "safetyCleanupButton").click()
    assert window.focusWidget() is window.settings_controls.review_backup_retention_button
    days = window.settings_controls.backup_retention_setting
    days.setValue(47)
    window.settings_change_tracker.refresh()
    value = panel.findChild(QLabel, "safetyValue_backup_retention_days")
    assert value.text() == "47"
    workspace.discard_button.click()
    assert value.text() == "30"


def test_live_limits_follow_the_measurement_and_do_not_claim_inactive_caps(
    window: MainWindow,
) -> None:
    panel = window.findChild(QFrame, "requiredSafetyPolicies")
    size = panel.findChild(QLabel, "safetyValue_recovery_max_bytes")
    count = panel.findChild(QLabel, "safetyValue_recovery_max_file_count")
    assert size.text() == "5 GiB"
    group = window.settings_controls.recovery_limit_settings
    group.sizing.setCurrentIndex(group.sizing.findData("follow_proposal"))
    window.settings_change_tracker.refresh()
    group.show_measurement(
        RecoveryUsageMeasurement(
            root_key="recovery",
            file_count=1000,
            total_bytes=8 * 1024**3,
            disk_total_bytes=100 * 1024**3,
            disk_free_bytes=45 * 1024**3,
            started_monotonic=0.0,
            finished_monotonic=0.0,
        )
    )
    assert size.text() == "28 GiB"
    group.show_measurement(None)
    assert size.text() == "5 GiB"
    mode = window.settings_controls.recovery_limit_mode_setting
    mode.setCurrentIndex(mode.findData("disabled"))
    window.settings_change_tracker.refresh()
    assert size.text() == count.text() == "Disabled"


def test_preview_is_optional_and_customizable_before_save(window: MainWindow) -> None:
    panel = window.findChild(QFrame, "requiredSafetyPolicies")
    combo = panel.findChild(QComboBox, "safetyProfile")
    assert combo
    stage = panel.findChild(QPushButton, "safetyUseButton")
    preview = panel.findChild(QLabel, "safetyPreview")
    controls = window.settings_controls
    workspace = window.settings_workspace
    controls.recovery_max_file_count_setting.setValue(27)
    window.settings_change_tracker.refresh()
    combo.setCurrentIndex(combo.findData("careful"))
    assert "30 → 90" in preview.text() and "Off → On" in preview.text()
    assert controls.backup_retention_setting.value() == 30
    assert workspace.profile_combo.currentData() == "recommended"
    stage.click()
    assert controls.backup_retention_setting.value() == 90
    assert controls.recovery_max_file_count_setting.value() == 27
    assert not stage.isEnabled()
    workspace.discard_button.click()
    assert controls.backup_retention_setting.value() == 30
    assert stage.isEnabled()
    stage.click()
    controls.backup_retention_setting.setValue(45)
    window.settings_change_tracker.refresh()
    workspace.save_button.click()
    with window._session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.backup_retention_days == 45
    assert saved.confirm_artwork_replacement
    assert saved.settings_starting_profile == "recommended"
    assert not saved.full_auto_processing_enabled


def test_unseen_edit_or_read_only_window_never_stages_the_old_preview(window: MainWindow) -> None:
    combo = window.findChild(QComboBox, "safetyProfile")
    combo.setCurrentIndex(combo.findData("careful"))
    stage = window.findChild(QPushButton, "safetyUseButton")
    window.settings_controls.backup_retention_setting.setValue(61)
    # Click before the change tracker's debounce has fired.
    stage.click()
    assert window.settings_controls.backup_retention_setting.value() == 61
    assert "61 → 90" in window.findChild(QLabel, "safetyPreview").text()
    window.settings_workspace.set_read_only(True)
    stage.click()
    assert not stage.isEnabled()
    assert window.settings_controls.backup_retention_setting.value() == 61


def test_staged_groups_match_every_preview_entry_even_before_editors_load(
    window: MainWindow,
) -> None:
    form = window.settings_form
    draft = form.settings_from_controls().model_copy(
        update={
            "backup_strategy": "database_history",
            "backup_retention_days": 12,
            "apply_changes_immediately": True,
            "confirm_full_auto_processing": False,
            "batch_failure_policy": "continue",
            "rehearse_tag_writes": False,
            "tranche_gate_max_failures": 2,
            "tranche_filename_collisions": "attention_only",
        }
    )
    combo = window.findChild(QComboBox, "safetyProfile")
    stage = window.findChild(QPushButton, "safetyUseButton")
    for key in ("tags_only", "hands_off", "recommended", "careful"):
        form._set_settings_controls(draft)
        window.settings_change_tracker.refresh()
        combo.setCurrentIndex(combo.findData(key))
        before = form.settings_from_controls()
        stage.click()
        expected = before.model_copy(update=write_safety_changes(before, key))
        assert form.settings_from_controls() == expected
        assert not stage.isEnabled()

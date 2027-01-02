"""0.8.11: groups, essentials first, profiles and the save bar.

The workspace shows the eight groups with a section index, each group's essential
settings first and the rest folded under Advanced (``ui/settings_layout.py`` decides, nothing
else); Always show advanced is sticky. The profile card names the starting profile and counts
the settings changed from it; each one is marked and can be reset. Nothing saves by itself: the
save bar lists every unsaved change, old value to new, with Discard and Save, and leaving Settings
or closing the window with unsaved changes asks first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QCloseEvent, QFontMetrics, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_presets import apply_preset
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import settings_controls
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_info import row_has_info_button
from beatneat.ui.settings_layout import (
    GROUP_KEYS,
    SETTINGS_GROUPS,
    WORKSPACE_FIELDS,
    placement,
)
from beatneat.ui.settings_marks import ChipRow
from beatneat.ui.settings_row_label import BRANCH_INDENT, SettingsRowLabel, branch_depth
from beatneat.ui.settings_workspace import group_page_name, section_form_name

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _window(qtbot: Any, database: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    return window


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    return _window(qtbot, tmp_path / "inventory.sqlite3")


def _saved(window: MainWindow) -> UserSettings:
    with window._session_factory() as session:
        return UserSettingsRepository(session).load()


def _control(window: MainWindow, field: str) -> QWidget:
    control = window.settings_workspace.find_control(SETTINGS_BY_FIELD[field].control)
    assert control is not None, field
    return control


def _open_settings(window: MainWindow) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)


def test_categories_and_their_index(window: MainWindow) -> None:
    workspace = window.settings_workspace
    index = workspace.group_index
    assert [index.item(row).text() for row in range(index.count())] == [
        group.label for group in SETTINGS_GROUPS
    ]
    for position, key in enumerate(GROUP_KEYS):
        index.setCurrentRow(position)
        assert workspace.group_stack.currentIndex() == position
        assert workspace.current_group() == key
        assert workspace.page(position).objectName() == group_page_name(key)
    assert workspace.search_box.placeholderText().startswith("Search all ")


def test_every_setting_sits_where_the_table_says(window: MainWindow) -> None:
    workspace = window.settings_workspace
    for reference in SETTINGS_REFERENCE:
        control = _control(window, reference.field)
        if reference.field in WORKSPACE_FIELDS:
            assert workspace.profile_card.isAncestorOf(control) or workspace.isAncestorOf(control)
            continue
        place = placement(reference.field)
        page = workspace.group_page(place.group)
        assert page is not None and page.isAncestorOf(control), reference.field
        section = section_form_name(place.group, place.section, advanced=not place.essential)
        form = page.findChild(QWidget, section)
        assert form is not None and form.isAncestorOf(control), reference.field


def test_a_fresh_window_has_nothing_unsaved_and_matches_its_profile(window: MainWindow) -> None:
    window.settings_change_tracker.refresh()
    workspace = window.settings_workspace
    assert window.settings_change_tracker.problem == ""
    assert workspace.pending_changes == ()
    assert workspace.unsaved_summary.text() == "No unsaved changes"
    assert not workspace.discard_button.isEnabled()
    assert workspace.save_button.text() == "Save"
    assert workspace.changed_from_profile == ()
    assert workspace.profile_combo.currentText() == "Recommended"
    assert workspace.profile_change_count.text() == "Every setting matches Recommended"


def test_controls_round_trip_every_profile(window: MainWindow) -> None:
    """Discard and Change profile set the controls from settings; reading them gives the same."""

    base = UserSettings(
        theme="light",
        backup_retention_days=45,
        flac_compression_level=5,
        featured_artist_join_style="ft.",
        settings_show_advanced=True,
    )
    for key in ("careful", "hands_off", "tags_only", "recommended"):
        settings = apply_preset(base, key)
        window.settings_form._set_settings_controls(settings)
        assert window.settings_form.settings_from_controls() == settings, key


def test_startup_defers_offscreen_editors_until_their_category_opens(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    database = create_database(tmp_path / "deferred.sqlite3")
    settings = UserSettings(decode_verify_workers=3)
    window = MainWindow(
        create_session_factory(database),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    worker_name = SETTINGS_BY_FIELD["decode_verify_workers"].control
    provider_name = SETTINGS_BY_FIELD["ai_cover_reading_provider"].control
    pilot_name = SETTINGS_BY_FIELD["duplicate_copies_pattern_pilot_groups"].control

    assert workspace.findChild(QWidget, worker_name) is None
    assert workspace.findChild(QWidget, provider_name) is None
    assert workspace.findChild(QWidget, pilot_name) is None
    assert workspace.findChild(QWidget, "duplicateExclusionsOpen") is None
    for field in ("assistant_provider", "sqlite_library", "cache_space_warning_percent"):
        assert workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is None
    draft = settings.model_copy(
        update={"decode_verify_workers": 4, "duplicate_copies_pattern_pilot_groups": 27}
    )
    window.settings_form._set_settings_controls(draft)
    assert window.settings_form.settings_from_controls().decode_verify_workers == 4
    assert window.settings_form.settings_from_controls().duplicate_copies_pattern_pilot_groups == 27
    assert workspace.findChild(QWidget, worker_name) is None

    control = workspace.open_field("decode_verify_workers")
    assert isinstance(control, QSpinBox)
    assert control.value() == 4
    assert workspace.findChild(QWidget, provider_name) is None
    control.setValue(5)
    window.settings_change_tracker.refresh()
    assert window.settings_form.settings_from_controls().decode_verify_workers == 5
    assert any(change.field == "decode_verify_workers" for change in workspace.pending_changes)
    workspace.search_box.setText("AI cover reading provider")
    assert workspace.findChild(QWidget, provider_name) is None
    assert workspace.search_results.count()
    workspace.search_results.setCurrentRow(0)
    workspace._open_current_search_result()
    assert isinstance(workspace.findChild(QWidget, provider_name), QComboBox)
    assert workspace.current_group() == "ai"
    pilot = workspace.open_field("duplicate_copies_pattern_pilot_groups")
    assert isinstance(pilot, QSpinBox) and pilot.value() == 27
    assert workspace.findChild(QWidget, "duplicateExclusionsOpen") is not None
    edited = window.settings_form.settings_from_controls()
    workspace.forms()
    assert all(workspace.findChild(QWidget, reference.control) for reference in SETTINGS_REFERENCE)
    assert window.settings_form.settings_from_controls() == edited


def test_dependent_path_is_marked_when_the_token_file_is_disabled(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.open_field("automation_token_file")
    button = next(
        button
        for button in workspace.install_info_buttons("automation")
        if button.references[0].field == "automation_token_file"
    )
    label = button.parentWidget()
    # 0.8.60: it hangs from API token file, indented in the names column, with chips.
    assert isinstance(label, SettingsRowLabel) and branch_depth(label) == 1
    assert label.contentsMargins().left() == BRANCH_INDENT
    badges = label.findChild(ChipRow)
    assert badges is not None and "Restart needed" in badges.texts()
    enabled = _control(window, "automation_token_file_enabled")
    assert isinstance(enabled, QCheckBox)
    assert enabled.isChecked()
    assert label.property("settingsInert") is False
    enabled.setChecked(False)
    assert label.property("settingsInert") is True
    enabled.setChecked(True)
    assert label.property("settingsInert") is False


def test_legacy_release_rules_wait_for_their_own_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "release-rules.sqlite3")),
        user_settings=UserSettings(),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    album = "album_choice_single_before_hits_collection"
    credit = "album_artist_featured_credit"
    recording = "album_choice_other_act_recording"
    album_name, credit_name, recording_name = (
        SETTINGS_BY_FIELD[field].control for field in (album, credit, recording)
    )

    for name in (album_name, credit_name, recording_name):
        assert workspace.findChild(QWidget, name) is None
    workspace.search_box.setText("release rules")
    assert workspace.search_results.count()
    assert workspace.findChild(QWidget, album_name) is None
    album_editor = workspace.open_field(album)
    assert isinstance(album_editor, QComboBox)
    assert workspace.current_group() == "albums"
    album_editor.setCurrentIndex((album_editor.currentIndex() + 1) % album_editor.count())
    draft = window.settings_form.settings_from_controls()
    assert getattr(draft, album) == album_editor.currentData()
    assert workspace.findChild(QWidget, credit_name) is None
    assert workspace.findChild(QWidget, recording_name) is None
    assert isinstance(workspace.open_field(credit), QComboBox)
    assert workspace.current_group() == "names"
    assert workspace.findChild(QWidget, recording_name) is None
    assert isinstance(workspace.open_field(recording), QComboBox)
    assert workspace.current_group() == "identification"
    assert window.settings_form.settings_from_controls() == draft


def test_accuracy_editors_keep_mixed_fields_unbuilt(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "evidence.sqlite3")),
        user_settings=UserSettings(),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    fields = (
        "discogs_release_proof_requests",
        "album_choice_earliest_release_lookups",
        "album_choice_version_tolerance_seconds",
        "credit_model_composer_names",
    )
    requests, lookups, tolerance, composers = (SETTINGS_BY_FIELD[field].control for field in fields)
    for name in (requests, lookups, tolerance, composers):
        assert workspace.findChild(QWidget, name) is None

    requests_editor = workspace.open_field(fields[0])
    assert isinstance(requests_editor, QSpinBox)
    assert isinstance(workspace.findChild(QWidget, lookups), QSpinBox)
    assert workspace.findChild(QWidget, tolerance) is None
    assert workspace.findChild(QWidget, composers) is None
    requests_editor.setValue(requests_editor.minimum())
    assert isinstance(workspace.open_field(fields[2]), QSpinBox)
    assert workspace.findChild(QWidget, composers) is None
    assert isinstance(workspace.open_field(fields[3]), QPlainTextEdit)
    assert (
        window.settings_form.settings_from_controls().discogs_release_proof_requests
        == requests_editor.minimum()
    )


def test_cover_facts_and_run_preferences_open_in_their_own_categories(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(cover_facts_at_write="skip", operation_run_retention_days=90)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "preferences.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    facts_at_scan = "cover_facts_at_scan"
    facts_at_write = "cover_facts_at_write"
    research_lane = "research_lane_concurrent"
    run_retention = "operation_run_retention_days"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (facts_at_scan, facts_at_write, research_lane, run_retention):
        assert not is_built(field), field

    assert isinstance(workspace.open_field(facts_at_scan), QComboBox)
    assert workspace.current_group() == "covers"
    assert is_built(facts_at_write)
    assert not is_built(run_retention)
    assert isinstance(workspace.open_field(research_lane), QCheckBox)
    assert workspace.current_group() == "identification"
    assert not is_built(run_retention)
    assert window.settings_form.settings_from_controls() == settings

    at_write = workspace.open_field(facts_at_write)
    assert isinstance(at_write, QComboBox)
    assert workspace.current_group() == "covers"
    assert at_write.currentData() == "skip"
    at_write.setCurrentIndex(at_write.findData("record"))
    retention = workspace.open_field(run_retention)
    assert isinstance(retention, QSpinBox)
    assert workspace.current_group() == "automation"
    assert retention.value() == 90
    assert window.settings_form.settings_from_controls().cover_facts_at_write == "record"


def test_curation_text_editors_wait_for_their_categories_and_mark_a_refused_save(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "curation.sqlite3")),
        user_settings=UserSettings(),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    charity_field = "album_choice_charity_ensemble_names"
    spelling_field = "artist_name_preferred_spellings"
    charity_name = SETTINGS_BY_FIELD[charity_field].control
    spelling_name = SETTINGS_BY_FIELD[spelling_field].control

    assert workspace.findChild(QWidget, charity_name) is None
    assert workspace.findChild(QWidget, spelling_name) is None
    charity = workspace.open_field(charity_field)
    assert isinstance(charity, QPlainTextEdit)
    charity.setPlainText("Northern Lights")
    assert workspace.findChild(QWidget, spelling_name) is None
    spelling = workspace.open_field(spelling_field)
    assert isinstance(spelling, QPlainTextEdit)
    spelling.setPlainText("First Artist = Second Artist\nSecond Artist = First Artist")
    assert window.settings_form.settings_from_controls().album_choice_charity_ensemble_names == (
        "Northern Lights"
    )

    workspace.open_field(charity_field)
    window.save_settings()
    assert workspace.current_group() == SETTINGS_BY_FIELD[spelling_field].group
    assert "Invalid:" in spelling.accessibleDescription()
    assert "rules without a winner" in window.settings_save_status.text()


def test_rule_conflict_status_retains_the_refusal_before_albums_is_built(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "rules.sqlite3")),
        user_settings=UserSettings(),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    conflict_name = SETTINGS_BY_FIELD["rule_conflict_evidence"].control
    assert workspace.findChild(QWidget, conflict_name) is None
    spelling = workspace.open_field("artist_name_preferred_spellings")
    assert isinstance(spelling, QPlainTextEdit)
    spelling.setPlainText("First Artist = Second Artist\nSecond Artist = First Artist")
    workspace.open_group("covers")
    window.save_settings()
    assert "Invalid:" in spelling.accessibleDescription()
    assert "rules without a winner" in window.settings_save_status.text()
    assert workspace.findChild(QWidget, conflict_name) is None
    assert isinstance(workspace.open_field("rule_conflict_evidence"), QComboBox)
    status = workspace.findChild(QLabel, "ruleConflictStatusLabel")
    assert status is not None and "without a winner" in status.text()
    assert status.property("tone") == "danger"


def test_reviewed_cover_and_full_auto_hold_editors_wait_for_their_categories(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(reviewed_cover_min_pixels=0)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "quality.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    min_pixels = "reviewed_cover_min_pixels"
    cover_store = "full_auto_reviewed_cover_store"
    fingerprint_hold = "full_auto_fingerprint_disagrees_release"
    single_proof = "full_auto_single_album_proof"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (min_pixels, cover_store, fingerprint_hold, single_proof):
        assert not is_built(field), field
    pixels = workspace.open_field(min_pixels)
    assert isinstance(pixels, QSpinBox)
    assert workspace.current_group() == "covers"
    assert pixels.text() == "No minimum"
    assert is_built(cover_store)
    assert not is_built(fingerprint_hold)
    assert not is_built(single_proof)

    fingerprint = workspace.open_field(fingerprint_hold)
    assert isinstance(fingerprint, QComboBox)
    assert workspace.current_group() == "identification"
    assert not is_built(single_proof)
    fingerprint.setCurrentIndex(fingerprint.findData("allow"))
    assert isinstance(workspace.open_field(single_proof), QCheckBox)
    assert workspace.current_group() == "albums"
    assert (
        window.settings_form.settings_from_controls().full_auto_fingerprint_disagrees_release
        == "allow"
    )


def test_planned_batch_editors_wait_for_their_categories(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(recovery_restore_batch_size=17, batch_failure_policy="continue")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "planned.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    full_auto = "full_auto_batch_size"
    restore = "recovery_restore_batch_size"
    failure = "batch_failure_policy"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (full_auto, restore, failure):
        assert not is_built(field), field
    full_auto_editor = workspace.open_field(full_auto)
    assert isinstance(full_auto_editor, QSpinBox)
    assert workspace.current_group() == "automation"
    assert not is_built(restore)
    assert is_built(failure)
    full_auto_editor.setValue(33)
    draft = window.settings_form.settings_from_controls()
    assert draft.full_auto_batch_size == 33
    assert draft.recovery_restore_batch_size == 17
    assert draft.batch_failure_policy == "continue"

    restore_editor = workspace.open_field(restore)
    assert isinstance(restore_editor, QSpinBox)
    assert workspace.current_group() == "safety"
    assert restore_editor.value() == 17
    failure_editor = workspace.open_field(failure)
    assert isinstance(failure_editor, QComboBox)
    assert failure_editor.currentData() == "continue"
    assert window.settings_form.settings_from_controls() == draft


def test_throughput_editors_from_several_forms_wait_for_the_right_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "throughput.sqlite3")),
        user_settings=UserSettings(tranche_pilot_auto_continue="when_clean"),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    cover = "cover_retry_verification"
    tranche = "tranche_pilot_auto_continue"
    full_auto = "full_auto_preview_identity_reuse"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (cover, tranche, full_auto):
        assert not is_built(field), field
    assert isinstance(workspace.open_field(cover), QComboBox)
    assert workspace.current_group() == "covers"
    assert not is_built(tranche)
    assert not is_built(full_auto)
    assert window.settings_form.settings_from_controls().tranche_pilot_auto_continue == "when_clean"

    pilot = workspace.open_field(tranche)
    assert isinstance(pilot, QComboBox)
    assert workspace.current_group() == "automation"
    assert pilot.currentData() == "when_clean"
    assert is_built(full_auto)


def test_provider_rates_and_fixed_id_cache_wait_for_identification(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(musicbrainz_fixed_id_cache_days=365)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "rates.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    rate_name = SETTINGS_BY_FIELD["musicbrainz_requests_per_second"].control
    cache_field = "musicbrainz_fixed_id_cache_days"
    cache_name = SETTINGS_BY_FIELD[cache_field].control

    assert workspace.findChild(QWidget, rate_name) is None
    assert workspace.findChild(QWidget, cache_name) is None
    workspace.open_group("covers")
    assert workspace.findChild(QWidget, rate_name) is None
    assert workspace.findChild(QWidget, cache_name) is None
    workspace.search_box.setText("recording cache")
    assert any(
        SETTINGS_BY_FIELD[cache_field].label in workspace.search_results.item(index).text()
        for index in range(workspace.search_results.count())
    )
    assert workspace.findChild(QWidget, cache_name) is None
    assert window.settings_form.settings_from_controls().musicbrainz_fixed_id_cache_days == 365

    cache = workspace.open_field(cache_field)
    assert isinstance(cache, QSpinBox)
    assert workspace.current_group() == "identification"
    assert cache.value() == 365
    assert workspace.findChild(QWidget, rate_name) is not None


def test_processing_editors_build_only_in_the_open_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(full_auto_reviewed_cover_resolution="discover_first")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "processing.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    delay = "plex_recheck_delay_seconds"
    rechecks = "tranche_plex_rechecks"
    lanes = "processing_lanes_deep_research"
    cover = "full_auto_reviewed_cover_resolution"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (delay, rechecks, lanes, cover):
        assert not is_built(field), field
    plex_editor = workspace.open_field(delay)
    assert isinstance(plex_editor, QSpinBox)
    assert workspace.current_group() == "plex"
    assert plex_editor.suffix() == " s"
    assert not is_built(rechecks)
    assert not is_built(lanes)
    assert not is_built(cover)

    assert isinstance(workspace.open_field(lanes), QSpinBox)
    assert workspace.current_group() == "identification"
    assert not is_built(cover)
    assert not is_built(rechecks)
    assert window.settings_form.settings_from_controls() == settings


def test_preferences_from_legacy_forms_defer_without_cross_category_editors(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        kept_release_follow_up="audit_only", duplicate_copies_carry_user_data="off"
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "legacy-choices.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    fields = (
        "content_mismatch_files",
        "fingerprint_retry_outdated_failures",
        "kept_release_follow_up",
        "plex_merge_split_albums_after_writes",
        "duplicate_copies_carry_user_data",
    )

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in fields:
        assert not is_built(field), field
    for index, field in enumerate(fields):
        control = workspace.open_field(field)
        assert isinstance(control, QComboBox)
        assert is_built(field)
        assert control.currentData() == getattr(settings, field)
        assert all(not is_built(unopened) for unopened in fields[index + 1 :])
    assert window.settings_form.settings_from_controls() == settings


def test_older_release_preferences_build_only_the_open_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(riff_wrapped_mp3_repair="off", musicbrainz_mirror_fallback="wait")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "legacy-release.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    fields = (
        "riff_wrapped_mp3_repair",
        "musicbrainz_mirror_fallback",
        "duplicates_audit_album_scope",
        "plex_check_unfetchable_poster",
    )

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in fields:
        assert not is_built(field), field
    for index, field in enumerate(fields):
        control = workspace.open_field(field)
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(settings, field)
        assert all(not is_built(unopened) for unopened in fields[index + 1 :])
    assert window.settings_form.settings_from_controls() == settings


def test_legacy_write_path_and_identification_preferences_defer_by_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(plex_regroup_verify_attempts=4)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "write-path.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    fields = (
        ("mp2_in_mp3_container", QComboBox),
        ("fingerprint_decode_fallback", QComboBox),
        ("album_choice_fingerprint_edit", QComboBox),
        ("frames_only_backup", QComboBox),
        ("plex_regroup_verify_attempts", QSpinBox),
    )

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field, _type in fields:
        assert not is_built(field), field
    for index, (field, control_type) in enumerate(fields):
        assert isinstance(workspace.open_field(field), control_type)
        assert all(not is_built(unopened) for unopened, _type in fields[index + 1 :])
    assert window.settings_form.settings_from_controls() == settings


def test_integrity_schedule_and_machine_local_folder_wait_for_their_categories(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(intake_check_time="04:15", library_manifest_check_time="07:30")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "integrity.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    intake = "intake_check_time"
    manifest = "library_manifest_check_time"
    folder = "plex_database_folder"
    spelling = "research_punctuation"

    def is_built(field: str) -> bool:
        return workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is not None

    for field in (intake, manifest, folder, spelling):
        assert not is_built(field), field
    time = workspace.open_field(intake)
    assert isinstance(time, QLineEdit) and time.text() == "04:15"
    time.setText("04:")
    assert not is_built(manifest)
    assert not is_built(folder)
    assert window.settings_form.settings_from_controls() == settings

    check = workspace.open_field(manifest)
    assert isinstance(check, QLineEdit) and check.text() == "07:30"
    assert not is_built(folder)
    assert not is_built(spelling)
    assert isinstance(workspace.open_field(spelling), QComboBox)
    assert not is_built(folder)
    path = workspace.open_field(folder)
    assert isinstance(path, QLineEdit) and not path.text()
    assert window.settings_form.settings_from_controls() == settings


def test_non_music_content_editors_and_help_wait_for_identification(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    addon_checks: list[str] = []

    def addon_available(name: str) -> bool:
        addon_checks.append(name)
        return False

    monkeypatch.setattr(settings_controls, "addon_available", addon_available)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "content.sqlite3")),
        user_settings=UserSettings(content_grouping_min_clips=7),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    clips = SETTINGS_BY_FIELD["content_grouping_min_clips"]
    speech = SETTINGS_BY_FIELD["content_speech_model"]
    assert addon_checks == ["speech"]
    assert workspace.findChild(QWidget, clips.control) is None
    assert workspace.findChild(QWidget, speech.control) is None
    workspace.search_box.setText("own album")
    assert any(
        clips.label in workspace.search_results.item(index).text()
        for index in range(workspace.search_results.count())
    )
    assert workspace.findChild(QWidget, clips.control) is None
    assert window.settings_form.settings_from_controls().content_grouping_min_clips == 7

    editor = workspace.open_field(clips.field)
    assert isinstance(editor, QSpinBox) and editor.value() == 7
    assert workspace.current_group() == "identification"
    assert isinstance(workspace.open_field(speech.field), QLineEdit)
    assert addon_checks == ["speech"]
    assert any(
        button.accessibleName() == "Add or remove add-ons"
        for button in workspace.findChildren(QPushButton)
    )


def test_cover_source_preferences_build_when_covers_opens(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(artwork_storefront_country="JP", artwork_max_parallel_sources=7)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "sources.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    storefront = SETTINGS_BY_FIELD["artwork_storefront_country"]
    parallel = SETTINGS_BY_FIELD["artwork_max_parallel_sources"]

    assert workspace.findChild(QWidget, storefront.control) is None
    workspace.open_group("identification")
    assert workspace.findChild(QWidget, storefront.control) is None
    assert workspace.findChild(QWidget, parallel.control) is None
    assert window.settings_form.settings_from_controls() == settings

    country = workspace.open_field(storefront.field)
    assert isinstance(country, QLineEdit)
    assert country.text() == "JP" and country.maxLength() == 2
    assert workspace.current_group() == "covers"
    spin = workspace.findChild(QSpinBox, parallel.control)
    assert spin is not None and (spin.minimum(), spin.maximum(), spin.value()) == (1, 8, 7)
    country.setText("de")
    assert window.settings_form.settings_from_controls().artwork_storefront_country == "DE"


def test_cover_write_preferences_and_guidance_build_when_covers_opens(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(artwork_max_dimension=4500, artwork_save_back_cover=True)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "cover-write.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    maximum = SETTINGS_BY_FIELD["artwork_max_dimension"]
    guidance = "artworkSizeGuidance"
    assert workspace.findChild(QWidget, maximum.control) is None
    assert workspace.findChild(QWidget, guidance) is None
    assert window.settings_form.settings_from_controls() == settings

    editor = workspace.open_field(maximum.field)
    assert isinstance(editor, QSpinBox) and editor.value() == 4500
    assert workspace.current_group() == "covers"
    assert (
        editor.isAccelerated()
        and editor.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.PlusMinus
    )
    assert workspace.findChild(QWidget, guidance) is not None
    assert window.settings_form.settings_from_controls() == settings


def test_appearance_preferences_are_deferred_while_theme_remains_bound(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        duration_display="minutes_seconds",
        font_size="large",
        table_row_height_mode="spacious",
        reduced_motion=True,
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "appearance.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    for field in ("duration_display", "font_size", "table_row_height_mode", "reduced_motion"):
        assert workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is None
    assert workspace.findChild(QLabel, "reducedMotionAvailabilityLabel") is None
    assert window.top_bar.theme_switch.currentData() == settings.theme
    assert window.settings_form.settings_from_controls() == settings

    size = workspace.open_field("font_size")
    assert isinstance(size, QComboBox) and size.currentData() == "large"
    assert workspace.current_group() == "appearance"
    assert window.settings_controls.row_height_setting.currentData() == "spacious"
    assert workspace.findChild(QLabel, "reducedMotionAvailabilityLabel") is not None
    assert window.settings_form.settings_from_controls() == settings


def test_library_scan_and_cache_preferences_wait_for_library_and_scanning(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(cache_ttl_days=43, scan_batch_size=2300, default_recursive=False)
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "library-defaults.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    workspace.open_group("appearance")
    for field in ("cache_ttl_days", "scan_batch_size", "default_recursive"):
        assert workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is None
    assert window.settings_form.settings_from_controls() == settings

    retention = workspace.open_field("cache_ttl_days")
    assert isinstance(retention, QComboBox) and retention.currentData() == 43
    assert retention.currentText() == "43 days · current"
    assert workspace.current_group() == "library"
    updated = settings.model_copy(update={"cache_ttl_days": 67})
    window.settings_form._set_settings_controls(updated)
    assert retention.currentData() == 67 and retention.currentText() == "67 days · imported"
    assert window.settings_form.settings_from_controls() == updated


def test_write_policy_preferences_wait_for_safety_without_changing_the_draft(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        backup_strategy="database_history",
        duration_header_handling="skip",
        apply_changes_immediately=True,
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "write-policy.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    for field in ("backup_strategy", "duration_header_handling", "apply_changes_immediately"):
        assert workspace.findChild(QWidget, SETTINGS_BY_FIELD[field].control) is None
    assert window.settings_form.settings_from_controls() == settings

    backup = workspace.open_field("backup_strategy")
    assert isinstance(backup, QComboBox) and backup.currentData() == "database_history"
    assert workspace.current_group() == "safety"
    apply = workspace.open_field("apply_changes_immediately")
    assert isinstance(apply, QCheckBox) and apply.isChecked()
    assert window.settings_form.settings_from_controls() == settings


@pytest.mark.parametrize("cover_first", (False, True))
def test_full_auto_and_held_cover_editors_follow_the_same_draft_across_categories(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cover_first: bool
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    defaults = UserSettings()
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "full-auto.sqlite3")),
        user_settings=defaults,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    processing = SETTINGS_BY_FIELD["full_auto_processing_enabled"]
    cover = SETTINGS_BY_FIELD["full_auto_reviewed_cover_on_held_tracks"]
    assert workspace.findChild(QWidget, processing.control) is None
    assert workspace.findChild(QWidget, cover.control) is None

    if cover_first:
        cover_editor = workspace.open_field(cover.field)
        assert isinstance(cover_editor, QCheckBox) and not cover_editor.isEnabled()
        assert workspace.findChild(QWidget, processing.control) is None
        window.settings_form._set_settings_controls(
            defaults.model_copy(update={"full_auto_processing_enabled": True})
        )
        assert cover_editor.isEnabled()
        window.settings_form._set_settings_controls(defaults)
        assert not cover_editor.isEnabled()

    processing_editor = workspace.open_field(processing.field)
    assert isinstance(processing_editor, QCheckBox)
    processing_editor.setChecked(True)
    if not cover_first:
        assert workspace.findChild(QWidget, cover.control) is None
    enabled_cover = workspace.open_field(cover.field)
    assert isinstance(enabled_cover, QCheckBox) and enabled_cover.isEnabled()
    processing_editor.setChecked(False)
    assert not enabled_cover.isEnabled()
    assert window.settings_form.settings_from_controls() == defaults


def test_plex_policy_editors_defer_while_discovery_remains_bound(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(plex_playlist_carry=False, plex_rename_user_data_carry="off")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "plex-policies.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    carry = SETTINGS_BY_FIELD["plex_rename_user_data_carry"]
    assert workspace.findChild(QWidget, carry.control) is None
    assert workspace.findChild(QLineEdit, "plexServerUrlEdit") is not None
    assert window.settings_form.settings_from_controls() == settings

    mode = workspace.open_field(carry.field)
    assert isinstance(mode, QComboBox) and mode.currentData() == "off"
    assert workspace.current_group() == "plex"
    assert window.settings_controls.plex_rename_user_data_carry_setting is mode
    assert window.settings_form.settings_from_controls() == settings


def test_artist_naming_editors_keep_the_featured_style_dependency(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(featured_artist_join_style="ft.")
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "artist-naming.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    featured = SETTINGS_BY_FIELD["featured_artist_policy"]
    style_reference = SETTINGS_BY_FIELD["featured_artist_join_style"]
    assert workspace.findChild(QWidget, featured.control) is None
    assert workspace.findChild(QWidget, style_reference.control) is None
    assert window.settings_form.settings_from_controls() == settings

    policy = workspace.open_field(featured.field)
    assert isinstance(policy, QComboBox)
    assert workspace.current_group() == "names"
    style = workspace.findChild(QComboBox, style_reference.control)
    assert style is not None and not style.isEnabled() and style.currentData() == "ft."
    policy.setCurrentIndex(policy.findData("include_featured"))
    assert style.isEnabled()
    assert window.settings_form.settings_from_controls().featured_artist_join_style == "ft."


def test_path_naming_editors_defer_with_their_live_preview(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        path_update_mode="keep_current",
        naming_template="{album}/{artist} - {title}.mp3",
        include_disc_when_single=True,
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "path-naming.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    assert workspace.findChild(QWidget, "namingTemplateEdit") is None
    assert workspace.findChild(QWidget, "namingPresetList") is None
    assert workspace.findChild(QWidget, "namingPatternPreview") is None
    assert window.settings_form.settings_from_controls() == settings

    template = workspace.open_field("naming_template")
    assert isinstance(template, QLineEdit)
    assert workspace.current_group() == "names"
    assert template.text() == settings.naming_template and not template.isEnabled()
    preview = workspace.findChild(QLabel, "namingPatternPreview")
    assert preview is not None and "will be kept" in preview.text()

    mode = workspace.findChild(QComboBox, "namingPresetComboBox")
    assert mode is not None
    mode.setCurrentIndex(mode.findData("custom"))
    assert template.isEnabled()
    assert "Reorganize from library root" in preview.text()
    template.setText("{artist} - {title}.mp3")
    assert "Example Artist - Example Song.mp3" in preview.text()
    assert window.settings_form.settings_from_controls() == settings.model_copy(
        update={"path_update_mode": "standardized", "naming_template": template.text()}
    )


def test_remaining_pure_preferences_construct_only_for_their_category(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        album_change_track_numbers="keep",
        original_album_policy="prefer_user_edition",
        automatic_fingerprinting=True,
        acoustid_contributions_enabled=True,
        provider_requests_per_second=1.7,
        diagnostics_enabled=False,
        database_compression="off",
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "preference-rows.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    categories = {
        "albums": ("album_change_track_numbers", "original_album_policy"),
        "identification": (
            "automatic_fingerprinting",
            "acoustid_contributions_enabled",
            "provider_requests_per_second",
        ),
        "updates": ("diagnostics_enabled",),
        "safety": ("database_compression",),
    }
    remaining = {field for fields in categories.values() for field in fields}
    expected = settings.model_copy(update={"original_album_policy": "earliest_album"})
    for category, fields in categories.items():
        for field in remaining:
            reference = SETTINGS_BY_FIELD[field]
            assert workspace.findChild(QWidget, reference.control) is None, field
        assert window.settings_form.settings_from_controls() == expected
        assert workspace.open_field(fields[0]) is not None
        assert workspace.current_group() == category
        for field in fields:
            reference = SETTINGS_BY_FIELD[field]
            assert workspace.findChild(QWidget, reference.control) is not None, field
        remaining.difference_update(fields)
    assert window.settings_form.settings_from_controls() == expected
    assert window.settings_controls.database_size_settings.size_status.text()


@pytest.mark.parametrize(
    "categories",
    [("identification", "names"), ("names", "identification")],
)
def test_content_and_reviewer_editors_survive_deferred_form_deletion(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, categories: tuple[str, str]
) -> None:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        content_class_detection="names_only",
        content_grouping_min_clips=5,
        content_speech_model="medium.en",
        reviewer_values_clear="refuse",
    )
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "deferred-content.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    workspace = window.settings_workspace
    fields = {"identification": "content_class_detection", "names": "reviewer_values_clear"}
    controls = {category: SETTINGS_BY_FIELD[field].control for category, field in fields.items()}
    assert all(workspace.findChild(QWidget, name) is None for name in controls.values())
    assert window.settings_form.settings_from_controls() == settings

    for index, category in enumerate(categories):
        assert workspace.open_group(category) is not None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        window.settings_change_tracker.refresh()
        assert window.settings_change_tracker.candidate == settings
        editor = workspace.findChild(QComboBox, controls[category])
        assert editor is not None
        assert editor.currentData() == getattr(settings, fields[category])
        if index == 0:
            assert workspace.findChild(QWidget, controls[categories[1]]) is None

    reviewer = workspace.findChild(QComboBox, controls["names"])
    assert reviewer is not None
    reviewer.setCurrentIndex(reviewer.findData("allow"))
    window.settings_change_tracker.refresh()
    assert window.settings_change_tracker.candidate == settings.model_copy(
        update={"reviewer_values_clear": "allow"}
    )


def test_audio_leveling_settings_round_trip_with_informationals(window: MainWindow) -> None:
    defaults = UserSettings()
    settings = defaults.model_copy(
        update={
            "audio_leveling_method": "reencode",
            "audio_leveling_mode": "both",
            "audio_leveling_target_lufs": -23,
            "audio_leveling_missing_only": False,
            "audio_leveling_allow_lossy_reencode": True,
            "audio_leveling_physical_both": "tags_only",
            "audio_leveling_aac_gain": "tags_only",
        }
    )
    window.settings_form._set_settings_controls(settings)
    assert window.settings_form.settings_from_controls() == settings
    fields = {field for field in UserSettings.model_fields if field.startswith("audio_leveling_")}
    info = {
        field
        for button in window.settings_workspace.install_info_buttons()
        for field in button.property("settingFields")
    }
    # 0.8.61: rows whose informational adds only the default have no button (F1 opens it).
    explained = {field for field in fields if row_has_info_button((SETTINGS_BY_FIELD[field],))}
    assert len(fields) == 7 and explained <= info and not (fields - explained) & info
    audio = window.settings_workspace.group_page("audio")
    assert audio is not None
    for field in fields:
        control = _control(window, field)
        assert audio.isAncestorOf(control), field
        assert SETTINGS_BY_FIELD[field].details is not None, field
    window.settings_form._set_settings_controls(defaults)
    assert window.settings_form.settings_from_controls() == defaults


def test_advanced_folds_and_always_show_advanced_is_sticky(
    qtbot: Any, tmp_path: Path, window: MainWindow
) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    toggle = workspace.advanced_toggle("albums", "album_choice")
    duet = _control(window, "album_choice_duet_album")
    assert not toggle.isChecked()
    workspace.open_group("albums")
    assert not duet.isVisible()
    toggle.click()
    assert duet.isVisible()
    toggle.click()
    workspace.show_advanced_box.click()
    assert all(
        card.toggle.isChecked()
        for group in workspace._groups
        for card in group.sections.values()
        if card.toggle is not None
    )
    assert duet.isVisible()
    assert _saved(window).settings_show_advanced is True
    # Saved at once, never an unsaved change.
    window.settings_change_tracker.refresh()
    assert workspace.pending_changes == ()
    window.close()

    reopened = _window(qtbot, tmp_path / "inventory.sqlite3")
    assert reopened.settings_workspace.show_advanced
    assert reopened.settings_workspace.advanced_toggle("plex", "sync").isChecked()


def test_sections_fold_independently(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.open_group("albums")
    main = workspace.advanced_toggle("albums", "album_choice")
    editions = workspace.advanced_toggle("albums", "editions")
    duet = _control(window, "album_choice_duet_album")
    assert not main.isChecked()
    assert not editions.isChecked()
    main.click()
    assert duet.isVisible()
    assert not editions.isChecked()
    albums = workspace.group_page("albums")
    assert albums is not None
    headings = albums.findChildren(QLabel, "settingsSectionHeading")
    topics = [heading.text() for heading in headings]
    assert len(topics) == len(set(topics))


def test_album_mode_search_and_old_link_open_the_review_section(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.search_box.setText("Album mode in Review")
    item = next(
        workspace.search_results.item(index)
        for index in range(workspace.search_results.count())
        if workspace.search_results.item(index).text().endswith("→  Album mode in Review")
    )
    workspace._open_search_result(item)
    assert workspace.current_group() == "identification"
    assert placement("review_album_mode").section == "review"
    editor = workspace.open_setting("appearance_diagnostics", "reviewAlbumModeComboBox")
    assert editor is _control(window, "review_album_mode")
    assert workspace.current_group() == "identification"
    assert editor is not None and editor.isVisible()


def test_search_opens_an_advanced_setting_unfolded(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.search_box.setText("Duet")
    labels = [
        workspace.search_results.item(row).text() for row in range(workspace.search_results.count())
    ]
    assert any("Albums and releases · Advanced" in label for label in labels)
    row = next(row for row, label in enumerate(labels) if label.endswith("→  Duet"))
    workspace._open_search_result(workspace.search_results.item(row))
    duet = _control(window, "album_choice_duet_album")
    assert workspace.current_group() == "albums"
    assert workspace.advanced_toggle("albums", "album_choice").isChecked()
    assert duet.isVisible() and window.focusWidget() is duet


def test_search_shows_the_sentence_from_the_setting_explanation(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.search_box.setText("leave the song and its cover alone")
    item = next(
        workspace.search_results.item(row)
        for row in range(workspace.search_results.count())
        if workspace.search_results.item(row).text().endswith("→  Moderate evidence")
    )
    sentence = item.data(Qt.ItemDataRole.UserRole + 1)
    assert isinstance(sentence, str) and sentence.startswith(
        "Skip the song and say why: When only some fields are certain, "
    )
    assert sentence in item.toolTip()


def test_open_setting_accepts_group_and_former_tab_keys(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    focus = workspace.open_setting("naming", "namingTemplateEdit")
    assert focus is _control(window, "naming_template")
    assert workspace.current_group() == "names"
    assert workspace.open_setting("plex") is workspace.group_page("plex")
    assert workspace.open_setting("unknown-group") is None
    assert workspace.open_field("rule_conflict_updates") is not None
    assert workspace.current_group() == "albums"
    assert workspace.advanced_toggle("albums", "conflicts").isChecked()


def test_the_save_bar_lists_changes_and_discard_puts_them_back(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    theme = _control(window, "theme")
    retention = _control(window, "backup_retention_days")
    assert isinstance(theme, QComboBox) and isinstance(retention, QSpinBox)
    theme.setCurrentIndex(theme.findData("light"))
    retention.setValue(60)
    window.settings_change_tracker.refresh()
    texts = [change.text for change in workspace.pending_changes]
    assert texts == ["Retention (days): 30 → 60", "Theme: Follow Windows → Daylight"] or set(
        texts
    ) == {"Retention (days): 30 → 60", "Theme: Follow Windows → Daylight"}
    assert workspace.unsaved_summary.text() == "2 unsaved changes"
    assert "Theme: Follow Windows → Daylight" in workspace.unsaved_preview.full_text()
    assert workspace.save_button.text() == "Save 2 changes"
    assert workspace.discard_button.isEnabled()
    assert workspace.unsaved_list.count() == 2

    workspace.discard_button.click()
    assert theme.currentData() == "system"
    assert retention.value() == 30
    assert workspace.pending_changes == ()
    assert _saved(window).theme == "system"


def test_save_keeps_the_changes_and_ctrl_enter_saves(qtbot: Any, window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(75)
    workspace.save_button.click()
    assert _saved(window).backup_retention_days == 75
    assert workspace.pending_changes == ()
    assert workspace.save_status.text() == "Settings saved just now"

    retention.setValue(76)
    qtbot.waitUntil(lambda: bool(workspace.pending_changes))
    assert workspace.save_status.isHidden() and not workspace.save_status.text()
    assert not workspace.save_status.accessibleDescription()
    shortcuts = [
        shortcut
        for shortcut in workspace.findChildren(QShortcut)
        if shortcut.key().toString() in {"Ctrl+Return", "Ctrl+Enter"}
    ]
    assert len(shortcuts) == 2
    assert {shortcut.context() for shortcut in shortcuts} == {
        Qt.ShortcutContext.WidgetWithChildrenShortcut
    }
    shortcuts[0].activated.emit()
    assert _saved(window).backup_retention_days == 76


def test_saving_an_intake_drive_root_warns_in_the_save_bar(
    window: MainWindow, tmp_path: Path
) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    root = tmp_path.anchor
    intake = _control(window, "intake_folders")
    assert isinstance(intake, QPlainTextEdit)
    intake.setPlainText(root)
    workspace.save_button.click()
    assert _saved(window).intake_folders == [root]
    assert "whole drive" in workspace.save_status.text()
    assert "whole drive" in workspace.save_status.accessibleDescription()


def test_many_changes_fold_into_a_review_list(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    window.settings_form.change_settings_profile("careful")
    count = len(workspace.pending_changes)
    assert count > 3
    assert "and " in workspace.unsaved_preview.full_text()
    assert workspace.unsaved_review_button.isVisibleTo(window)
    workspace.unsaved_review_button.click()
    assert workspace.unsaved_list.isVisibleTo(window)
    # Its words show beside any icon the window gives it.
    assert workspace.unsaved_review_button.text() == "Hide changes"
    assert (
        workspace.unsaved_review_button.toolButtonStyle()
        == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    assert workspace.unsaved_list.count() == count
    item = next(
        workspace.unsaved_list.item(row)
        for row in range(workspace.unsaved_list.count())
        if workspace.unsaved_list.item(row).text().startswith("Retention (days)")
    )
    workspace._open_change(item)
    assert workspace.current_group() == "safety"


def test_change_profile_sets_its_values_as_unsaved_changes(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    combo = workspace.profile_combo
    combo.setCurrentIndex(combo.findData("careful"))
    combo.activated.emit(combo.currentIndex())
    texts = [change.text for change in workspace.pending_changes]
    assert "Starting profile: Recommended → Careful" in texts
    assert "Retention (days): 30 → 90" in texts
    assert workspace.changed_from_profile == ()
    assert workspace.profile_change_count.text() == "Every setting matches Careful"
    # Nothing is saved until Save.
    assert _saved(window).settings_starting_profile == "recommended"
    workspace.save_button.click()
    saved = _saved(window)
    assert saved.settings_starting_profile == "careful"
    assert saved.backup_retention_days == 90
    assert saved.duplicate_copies_required_proof == "identical_audio"


def test_profile_menu_and_category_links_keep_the_unsaved_draft(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.open_group("safety")
    controls = window.settings_controls
    controls.backup_retention_setting.setValue(61)
    window.settings_change_tracker.refresh()
    assert workspace.profile_card.height() <= 48
    assert "1 changed" in workspace.profile_button.text()
    controls.recovery_database_link.click()
    assert workspace.current_group() == "updates"
    assert workspace.unsaved_summary.isVisible()
    assert "1 unsaved change" in workspace.unsaved_summary.text()
    controls.maintenance_recovery_link.click()
    assert workspace.current_group() == "safety"
    assert workspace.search_box.isVisible() and workspace.unsaved_summary.isVisible()
    assert controls.backup_retention_setting.value() == 61
    assert window._user_settings.backup_retention_days == 30
    workspace._profile_actions()
    careful = next(
        action for action in workspace.profile_menu.actions() if action.text() == "Careful"
    )
    careful.trigger()
    assert workspace.profile_combo.currentData() == "careful"
    assert window._user_settings.settings_starting_profile == "recommended"


def test_a_setting_changed_from_the_profile_is_marked_and_reset(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    workspace.open_group("safety")
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(60)
    window.settings_change_tracker.refresh()
    assert workspace.changed_from_profile == ("backup_retention_days",)
    assert workspace.profile_change_count.text() == "1 setting changed from it"
    mark = workspace.profile_mark("backup_retention_days")
    assert mark is not None and mark.marked and mark.isVisible()
    assert mark.chip.text() == "Changed from profile"
    assert "30" in mark.toolTip()
    assert workspace.profile_reset_button.isEnabled()

    mark.reset_button.click()
    assert retention.value() == 30
    window.settings_change_tracker.refresh()
    assert workspace.changed_from_profile == ()
    assert not mark.marked and not mark.isVisible()

    retention.setValue(61)
    _control(window, "flac_compression_level").setValue(4)  # type: ignore[attr-defined]
    window.settings_change_tracker.refresh()
    assert workspace.profile_reset_button.text() == "Reset 2 to the profile"
    workspace.profile_reset_button.click()
    assert workspace.changed_from_profile == ()
    assert retention.value() == 30


def test_personal_preferences_are_never_changes_from_the_profile(window: MainWindow) -> None:
    theme = _control(window, "theme")
    assert isinstance(theme, QComboBox)
    theme.setCurrentIndex(theme.findData("light"))
    window.settings_change_tracker.refresh()
    assert window.settings_workspace.changed_from_profile == ()
    assert len(window.settings_workspace.pending_changes) == 1


def test_the_assistant_section_of_ai_providers(window: MainWindow) -> None:
    """The Assistant's rows: switch, provider and privacy first, then its key row; the models
    and the endpoint under Advanced; no heading row of its own; its choices are consent, never
    changes from the profile."""

    assert_placed(window, "assistant_enabled", "assistant_provider", "assistant_privacy")
    assert_placed(window, "assistant_claude_model", "assistant_model", "assistant_endpoint_url")
    essentials = window.findChild(QWidget, section_form_name("ai", "assistant"))
    assert essentials is not None
    key_row = window.findChild(QWidget, "assistantKeyRow")
    assert key_row is not None and essentials.isAncestorOf(key_row)
    assert window.findChild(QWidget, "assistantSettingsHeading") is None
    provider = _control(window, "assistant_provider")
    assert isinstance(provider, QComboBox)
    provider.setCurrentIndex(provider.findData("ollama"))
    window.settings_change_tracker.refresh()
    assert window.settings_workspace.changed_from_profile == ()
    assert [change.field for change in window.settings_workspace.pending_changes] == [
        "assistant_provider"
    ]
    _open_settings(window)
    window.settings_workspace.open_field("assistant_endpoint_url")
    assert window.settings_workspace.current_group() == "ai"
    assert window.settings_workspace.advanced_toggle("ai", "assistant").isChecked()
    assert _control(window, "assistant_endpoint_url").isVisible()


def test_duplicates_why_kept_link_opens_the_duplicate_copies_row(window: MainWindow) -> None:
    """The Duplicate copies link opens the ranking choices in Settings > Duplicates."""

    window.show()
    # 0.8.x: Duplicates is built when it is first opened.
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    link = window.findChild(QPushButton, "duplicatesOrderSettingButton")
    assert link is not None
    assert link.text() == "Change the order in Settings"
    link.click()
    workspace = window.settings_workspace
    assert window.navigation.currentRow() == Workspace.SETTINGS
    assert workspace.current_group() == "duplicates"
    control = _control(window, "duplicate_copies_location_priority")
    assert placement("duplicate_copies_location_priority").section == "duplicates"
    assert_placed(window, "duplicate_copies_location_priority")
    assert control.isVisible() and window.focusWidget() is control


def test_an_invalid_value_is_named_in_the_save_bar(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    window.settings_controls.naming_template_setting.setText("{nope}")
    window.settings_change_tracker.refresh()
    assert window.settings_change_tracker.problem
    assert workspace.unsaved_summary.text() == "A value cannot be saved yet"
    assert window.settings_change_tracker.problem in workspace.unsaved_preview.full_text()


def test_an_invalid_value_is_named_under_its_row(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    editor = workspace.open_field("naming_template")
    assert isinstance(editor, QLineEdit)
    editor.setText("{nope}")
    window.settings_change_tracker.refresh()
    error = editor.parentWidget().findChild(QLabel, "settingsInlineValidation")
    assert error is not None and error.isVisible()
    assert "BeatNeat has no part named {nope}" in error.text()
    assert editor.property("invalid") is True
    assert "needs attention" in workspace.group_index.currentItem().toolTip()

    editor.setText("{artist} - {title}.mp3")
    window.settings_change_tracker.refresh()
    assert not error.isVisible()
    assert editor.property("invalid") is False


def test_the_menu_marks_settings_while_it_asks_to_save(qtbot: Any, window: MainWindow) -> None:
    """0.9.10: a click on Review marked Review, although Settings was still open."""

    _open_settings(window)
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(62)
    menu = window.navigation
    row = menu.item(Workspace.REVIEW)
    qtbot.mouseClick(
        menu.viewport(), Qt.MouseButton.LeftButton, pos=menu.visualItemRect(row).center()
    )
    prompt = window._settings_leave_prompt
    assert prompt is not None and prompt.isVisible()
    qtbot.waitUntil(
        lambda: [menu.row(item) for item in menu.selectedItems()] == [Workspace.SETTINGS]
    )
    assert menu.currentRow() == window.workspace_stack.currentIndex() == Workspace.SETTINGS

    discard = prompt.findChild(QWidget, "settingsUnsavedDiscardButton")
    discard.click()  # type: ignore[union-attr]
    assert [menu.row(item) for item in menu.selectedItems()] == [Workspace.REVIEW]


def test_leaving_settings_with_unsaved_changes_asks(window: MainWindow) -> None:
    workspace = window.settings_workspace
    _open_settings(window)
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(62)

    window.navigation.setCurrentRow(Workspace.HOME)
    assert window.workspace_stack.currentIndex() == Workspace.SETTINGS
    assert window.navigation.currentRow() == Workspace.SETTINGS
    prompt = window._settings_leave_prompt
    assert prompt is not None and prompt.isVisible()
    assert "1 setting changed and not saved." in prompt.text()
    assert "Retention (days): 30 → 62" in prompt.detailedText()

    # Keep editing: Settings stays, the change too.
    keep = prompt.findChild(QWidget, "settingsUnsavedKeepButton")
    assert keep is not None
    keep.click()  # type: ignore[attr-defined]
    assert window.workspace_stack.currentIndex() == Workspace.SETTINGS
    assert retention.value() == 62

    # Discard: the change goes and Home opens.
    window.navigation.setCurrentRow(Workspace.HOME)
    prompt = window._settings_leave_prompt
    assert prompt is not None
    discard = prompt.findChild(QWidget, "settingsUnsavedDiscardButton")
    discard.click()  # type: ignore[union-attr]
    assert window.workspace_stack.currentIndex() == Workspace.HOME
    assert retention.value() == 30

    # Save: the change is saved and the workspace asked for opens.
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    retention.setValue(63)
    window.navigation_controller.go_to_workspace(Workspace.DOCUMENTATION)
    prompt = window._settings_leave_prompt
    assert prompt is not None
    prompt.findChild(QWidget, "settingsUnsavedSaveButton").click()  # type: ignore[union-attr]
    assert _saved(window).backup_retention_days == 63
    assert window.workspace_stack.currentIndex() == Workspace.DOCUMENTATION
    assert workspace.pending_changes == ()


def test_closing_the_window_with_unsaved_changes_asks(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_settings(window)
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(64)
    answers: list[str] = []

    def answer(box: QMessageBox) -> int:
        answers.append(box.text())
        box.findChild(QWidget, "settingsUnsavedKeepButton").click()  # type: ignore[union-attr]
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    event = QCloseEvent()
    event.setAccepted(True)
    event.spontaneous = lambda: True  # type: ignore[method-assign]
    window.closeEvent(event)
    assert answers == ["1 setting changed and not saved."]
    assert not event.isAccepted()
    assert window.settings_change_tracker._timer is not None

    # A close by code (a finished job's, a test's) does not ask.
    window.close()
    assert answers == ["1 setting changed and not saved."]
    # And the window's refresh timer stopped with it.
    window.settings_change_tracker.schedule()
    assert not window.settings_change_tracker._timer.isActive()


def test_safe_mode_cannot_save_discard_or_reset(window: MainWindow) -> None:
    window.set_safe_mode(True)
    workspace = window.settings_workspace
    retention = _control(window, "backup_retention_days")
    assert isinstance(retention, QSpinBox)
    retention.setValue(65)
    window.settings_change_tracker.refresh()
    assert not workspace.save_button.isEnabled()
    assert not workspace.discard_button.isEnabled()
    assert not workspace.profile_reset_button.isEnabled()
    # No question traps the window in Settings: nothing could be saved.
    _open_settings(window)
    window.navigation.setCurrentRow(Workspace.HOME)
    assert window.workspace_stack.currentIndex() == Workspace.HOME


def test_the_workspace_settings_have_info_buttons(window: MainWindow) -> None:
    fields = {
        field
        for button in window.settings_workspace.install_info_buttons()
        for field in button.property("settingFields")
    }
    assert fields >= WORKSPACE_FIELDS
    # 0.8.61: every setting but those whose informational adds only the default (their rows
    # show it; tests/ui/test_v0861_info_button_rows.py).
    assert {
        reference.field
        for reference in SETTINGS_REFERENCE
        if reference.details is None or not reference.details.row_only
    } == fields


@pytest.mark.parametrize("font_size", ["small", "large"])
def test_the_group_index_fits_its_labels_at_every_text_size(
    qtbot: Any, tmp_path: Path, font_size: str
) -> None:
    database = tmp_path / "inventory.sqlite3"
    factory = create_session_factory(create_database(database))
    with factory() as session:
        UserSettingsRepository(session).save(
            UserSettings(font_size=font_size, table_row_height_mode="spacious")
        )
        session.commit()
    window = _window(qtbot, database)
    workspace = window.settings_workspace
    workspace.group_index.ensurePolished()
    metrics = QFontMetrics(workspace.group_index.font())
    widest = max(metrics.horizontalAdvance(group.label) for group in SETTINGS_GROUPS)
    assert workspace._side_column.width() >= widest + 40
    workspace.changeEvent(QEvent(QEvent.Type.FontChange))
    assert workspace._side_column.width() >= widest + 40


def test_switch_controls_count_as_changes(window: MainWindow) -> None:
    embed = _control(window, "embed_artwork")
    assert isinstance(embed, QCheckBox)
    embed.setChecked(True)
    window.settings_change_tracker.refresh()
    assert [change.text for change in window.settings_workspace.pending_changes] == [
        "Embedding: Off → On"
    ]


def test_help_lists_the_settings_keys_and_the_tour_stops_at_the_new_controls(
    window: MainWindow,
) -> None:
    from beatneat.ui.help_topics import CONTROL_TOPICS, TOPIC_KEYS
    from beatneat.ui.tour_steps import TOUR_STEPS

    keys = {spec.text: spec.action for spec in TOPIC_KEYS["settings"]}
    assert "Ctrl+Enter" in keys and "Up" in keys
    stops = [step.key for step in TOUR_STEPS]
    position = stops.index("settings")
    assert stops[position + 1 : position + 4] == [
        "settings-groups",
        "settings-profile",
        "settings-save-bar",
    ]
    for step in TOUR_STEPS[position + 1 : position + 4]:
        target = window.findChild(QWidget, step.target)
        assert target is not None, step.target
        assert window.settings_workspace.isAncestorOf(target)
    # Focus in a section of Identification and research or Plex opens its own Help topic.
    for name in (
        "identificationFingerprintsSettings",
        "identificationSourcesSettings",
        "plexSettingsGroup",
    ):
        assert name in CONTROL_TOPICS
        assert window.findChild(QWidget, name) is not None


def test_leaving_with_a_value_that_cannot_be_saved_asks_too(window: MainWindow) -> None:
    _open_settings(window)
    window.settings_controls.naming_template_setting.setText("{nope}")
    window.navigation.setCurrentRow(Workspace.HOME)
    prompt = window._settings_leave_prompt
    assert prompt is not None and prompt.isVisible()
    assert prompt.text() == "A changed setting cannot be saved as it is."
    assert window.settings_change_tracker.problem in prompt.detailedText()
    discard = prompt.findChild(QWidget, "settingsUnsavedDiscardButton")
    discard.click()  # type: ignore[union-attr]
    assert window.workspace_stack.currentIndex() == Workspace.HOME
    assert window.settings_controls.naming_template_setting.text() != "{nope}"

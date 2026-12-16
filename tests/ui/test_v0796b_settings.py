"""Desktop for 0.7.96 part B: rules (cn)-(cu), speech recognition and
clearing fields in Settings > Naming below the rule conflicts; short clips in Settings >
Fingerprinting; cover keywords and same-name acts in Settings > Artwork; Plex regrouping in
Settings > Integrations. Saved, reloaded, in the settings reference with their informationals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import (
    V0796B_MACHINE_LOCAL_FIELDS,
    V0796B_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.v0796b_settings import (
    CONTENT_ROWS,
    COVER_ROWS,
    FINGERPRINT_ROWS,
    PLEX_ROWS,
    ROW_LABELS,
)

_CHANGED: dict[str, str] = {
    "content_class_detection": "names_only",
    "content_grouping_shape": "own_album_per_source",
    "content_grouping_date": "keep_file_dates",
    "content_comedy_genre": "comedy_performance",
    "content_unidentified_artist": "various_artists",
    "content_no_artist_credit": "no_artist",
    "content_personal_recordings": "hold",
    "content_clip_credit": "performer",
    "reviewer_values_clear": "refuse",
    "content_speech_recognition": "local_whisper",
    "fingerprint_short_clip_containment": "off",
    "fingerprint_too_short": "failed",
    "representative_cover_same_name_acts": "first_match",
    "plex_regroup_after_write": "off",
    "plex_regroup_missing_album": "report",
    "plex_regroup_scope": "tags_agree",
    "plex_regroup_ignored_tags": "report",
    "plex_post_scan_sweep": "report",
    "stale_frames_rewrite_consolidate": "confirm",
}


def test_every_setting_has_a_row_a_reference_and_details() -> None:
    rows = (*CONTENT_ROWS, *FINGERPRINT_ROWS, *COVER_ROWS, *PLEX_ROWS)
    assert set(ROW_LABELS) == set(V0796B_PROFILE_FIELDS) | set(V0796B_MACHINE_LOCAL_FIELDS)
    assert {row.field for row in rows} == set(_CHANGED)
    for field, label in ROW_LABELS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        assert reference.label == label, field
        assert getattr(UserSettings(), field) is not None
        assert SETTING_DETAILS[field].decides
    for row in rows:
        reference = SETTINGS_BY_FIELD[row.field]
        details = SETTING_DETAILS[row.field]
        assert reference.control == row.object_name
        assert {value for _label, value in row.choices} == details.option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]
    for row in CONTENT_ROWS[:8]:
        assert len(SETTING_DETAILS[row.field].example) >= 80, row.field


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    groups = (
        window.settings_controls.non_music_content_settings,
        window.settings_controls.short_clip_fingerprint_settings,
        window.settings_controls.representative_cover_keyword_settings,
        window.settings_controls.plex_regroup_settings,
    )
    controls: dict[str, QComboBox] = {}
    for group in groups:
        controls.update(group.controls)
    previous = _form_row(
        window.settings_controls.rule_conflict_settings.controls["rule_conflict_evidence"]
    )
    first = _form_row(
        window.settings_controls.non_music_content_settings.controls["content_class_detection"]
    )
    assert previous is not None and first is not None
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, "rule_conflict_evidence", "content_class_detection")
    for field, control in controls.items():
        assert control.currentData() == getattr(UserSettings(), field), field
        control.setCurrentIndex(control.findData(_CHANGED[field]))
    window.settings_controls.non_music_content_settings.min_clips.setValue(5)
    window.settings_controls.non_music_content_settings.speech_model.setText("medium.en")
    window.settings_controls.representative_cover_keyword_settings.keywords.setPlainText(
        "Budweiser = Budweiser neon sign\nCaddyshack = golf course"
    )

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    assert saved.content_grouping_min_clips == 5
    assert saved.content_speech_model == "medium.en"
    assert saved.representative_cover_keyword_overrides == (
        "Budweiser = Budweiser neon sign; Caddyshack = golf course"
    )
    reloaded, _factory = _window(qtbot, tmp_path)
    values = {
        **reloaded.settings_controls.non_music_content_settings.values(),
        **reloaded.settings_controls.short_clip_fingerprint_settings.values(),
        **reloaded.settings_controls.representative_cover_keyword_settings.values(),
        **reloaded.settings_controls.plex_regroup_settings.values(),
    }
    assert {field: values[field] for field in _CHANGED} == _CHANGED
    assert values["content_grouping_min_clips"] == 5

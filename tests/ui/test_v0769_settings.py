"""Desktop for 0.7.69: the Plex scan-wait and parent-folder rows (Settings > Integrations), the
per-provider rates and the MusicBrainz id-lookup retention (Settings > Providers): saved,
reloaded, found by the Settings search; and every numeric control's range equals its setting's
validated range (SET-4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from annotated_types import Ge, Gt, Le, Lt
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QSpinBox,
)

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.main_window import MainWindow
from beatneat.ui.plex_batch_sync_settings import (
    END_ON_ACTIVITY_ROW,
    PARENT_SIBLINGS_ROW,
    PARENT_SUBFOLDERS_ROW,
)
from beatneat.ui.provider_rate_settings import FIXED_ID_ROW, RATE_ROWS

# Controls that show their setting in another unit (the setting's unit per control unit).
_CONTROL_UNITS = {
    "ai_evidence_monthly_ceiling_usd": 1,  # Dollars with a separate None step below zero.
    "recovery_max_bytes": 1024**3,
    "commercial_recognition_invoice_microunits": 1_000_000,
    "commercial_recognition_spending_limit_microunits": 1_000_000,
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def test_the_plex_scan_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.plex_batch_sync_settings
    assert group.end_on_activity.objectName() == "plexScanEndOnActivityCheckBox"
    assert group.end_on_activity.isChecked() and "activity" in group.end_on_activity.toolTip()
    assert group.parent_siblings.value() == 3 and group.parent_subfolders.value() == 40
    assert group.parent_siblings.specialValueText() == "Off: scan each folder"
    assert _form_label(window, group.end_on_activity) == END_ON_ACTIVITY_ROW
    assert _form_label(window, group.parent_siblings) == PARENT_SIBLINGS_ROW
    assert _form_label(window, group.parent_subfolders) == PARENT_SUBFOLDERS_ROW
    for widget in (group.end_on_activity, group.parent_siblings, group.parent_subfolders):
        assert widget.accessibleName()

    group.end_on_activity.setChecked(False)
    group.parent_siblings.setValue(0)
    group.parent_subfolders.setValue(120)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.plex_scan_end_on_activity is False
    assert (saved.plex_scan_parent_min_siblings, saved.plex_scan_parent_max_subfolders) == (0, 120)
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.plex_batch_sync_settings.end_on_activity.isChecked()
    assert reloaded.settings_controls.plex_batch_sync_settings.parent_subfolders.value() == 120


def test_the_provider_rate_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.provider_rate_settings
    defaults = UserSettings()
    for field, object_name, label, _accessible, maximum, _note in RATE_ROWS:
        spin = group.rates[field]
        assert spin.objectName() == object_name and spin.accessibleName()
        assert (spin.minimum(), spin.maximum()) == (0.1, maximum)
        assert spin.value() == getattr(defaults, field)
        assert _form_label(window, spin) == label
        assert SETTINGS_BY_FIELD[field].control == object_name
        assert SETTINGS_BY_FIELD[field].label == label
    assert _form_label(window, group.fixed_id_days) == FIXED_ID_ROW
    assert group.fixed_id_days.value() == 180
    assert SETTINGS_BY_FIELD["musicbrainz_fixed_id_cache_days"].default == "180 days"

    group.rates["deezer_requests_per_second"].setValue(1.5)
    group.rates["acoustid_requests_per_second"].setValue(0.5)
    group.fixed_id_days.setValue(365)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.deezer_requests_per_second == 1.5
    assert saved.acoustid_requests_per_second == 0.5
    assert saved.musicbrainz_fixed_id_cache_days == 365
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert (
        reloaded.settings_controls.provider_rate_settings.rates[
            "deezer_requests_per_second"
        ].value()
        == 1.5
    )
    assert reloaded.settings_controls.provider_rate_settings.fixed_id_days.value() == 365


def test_audd_opt_in_and_spending_limit_are_saved_only_after_exact_confirmation(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, sessions = _window(qtbot, tmp_path)
    group = window.settings_controls.hard_track_settings
    mode = group.controls["commercial_recognition"]
    mode.setCurrentIndex(mode.findData("on"))
    group.recognition_limit.setValue(0.075001)
    answers = iter(
        (
            QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Yes,
        )
    )
    prompts: list[str] = []

    def ask(_parent, _title, message, _buttons, default):
        assert default == QMessageBox.StandardButton.No
        prompts.append(message)
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", ask)
    window.save_settings()
    assert len(prompts) == 1 and "US$0.075001" in prompts[0]
    assert "Offer in the Library menu" in prompts[0]
    assert "US$0.005 per lookup" in prompts[0] and "15 more lookups" in prompts[0]
    with sessions() as session:
        saved = UserSettingsRepository(session).load()
        assert saved.commercial_recognition == "off"
        assert saved.commercial_recognition_spending_limit_microunits == 0

    window.save_settings()
    assert prompts == [prompts[0], prompts[0]]
    with sessions() as session:
        saved = UserSettingsRepository(session).load()
        assert saved.commercial_recognition == "on"
        assert saved.commercial_recognition_spending_limit_microunits == 75_001

    window.save_settings()
    assert len(prompts) == 2

    group.recognition_invoice.setValue(0.015001)
    window.save_settings()
    assert len(prompts) == 3
    assert "US$0.015001 per lookup" in prompts[2] and "4 more lookups" in prompts[2]
    with sessions() as session:
        assert UserSettingsRepository(session).load().commercial_recognition_invoice_microunits == (
            15_001
        )


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        ("plex activities", f"Plex and media servers · Advanced  →  {END_ON_ACTIVITY_ROW}"),
        ("End the wait when Plex", f"Plex and media servers · Advanced  →  {END_ON_ACTIVITY_ROW}"),
        ("Scan a shared parent", f"Plex and media servers · Advanced  →  {PARENT_SIBLINGS_ROW}"),
        (
            "MusicBrainz requests per second",
            "Identification and research · Advanced  →  MusicBrainz requests per second",
        ),
        (
            "AcoustID requests per second",
            "Identification and research · Advanced  →  AcoustID requests per second",
        ),
        ("musicbrainz cache", f"Identification and research · Advanced  →  {FIXED_ID_ROW}"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert results.count() >= 1
    assert results.item(0).text() == entry


def test_every_numeric_control_allows_exactly_its_settings_range(
    qtbot: Any, tmp_path: Path
) -> None:
    """SET-4: a desktop spin box may not allow what the setting refuses, nor refuse what it
    allows (provider_requests_per_second was > 0 in code and 0.1-3.0 on the desktop)."""

    window, _factory = _window(qtbot, tmp_path)
    checked = []
    for reference in SETTINGS_REFERENCE:
        widget: QSpinBox | QDoubleSpinBox | None = window.findChild(QSpinBox, reference.control)
        if widget is None:
            widget = window.findChild(QDoubleSpinBox, reference.control)
        if widget is None:
            continue
        field = UserSettings.model_fields[reference.field]
        metadata = field.metadata
        lower = next((item.ge for item in metadata if isinstance(item, Ge)), None)
        upper = next((item.le for item in metadata if isinstance(item, Le)), None)
        assert not any(isinstance(item, Gt | Lt) for item in metadata), reference.field
        if lower is None or upper is None:
            continue
        checked.append(reference.field)
        unit = _CONTROL_UNITS.get(reference.field)
        if unit is not None:
            # Check the display unit and, where present, the step reserved for None.
            assert widget.maximum() * unit == upper, reference.field
            if field.default is None and widget.specialValueText():
                # The sentinel stores None. The next step must reach the actual lower bound.
                assert widget.minimum() * unit < lower, reference.field
                assert (widget.minimum() + widget.singleStep()) * unit == lower, reference.field
            else:
                assert widget.minimum() * unit >= lower, reference.field
            continue
        assert (widget.minimum(), widget.maximum()) == (lower, upper), reference.field
    assert {"provider_requests_per_second", "musicbrainz_fixed_id_cache_days"} <= set(checked)
    assert len(checked) >= 20


def test_a_custom_evidence_price_can_be_zero_or_unset(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    controls = window.settings_controls.ai_evidence_settings
    controls.report_provider.setCurrentIndex(controls.report_provider.findData("openai_compatible"))
    field = "ai_evidence_custom_input_price_usd"
    edit = window.findChild(QLineEdit, "aiEvidenceCustomInputPriceEdit")
    assert edit is not None and edit.isEnabled()
    assert controls.values()[field] is None
    edit.setText("0")
    assert edit.hasAcceptableInput()
    assert controls.values()[field] == 0.0
    edit.setText("10001")
    assert not edit.hasAcceptableInput()
    edit.clear()
    assert controls.values()[field] is None


def _form_label(window: MainWindow, widget: Any) -> str:
    for form in window.settings_workspace.forms():
        layout = form.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
    raise AssertionError("no form row for the control")

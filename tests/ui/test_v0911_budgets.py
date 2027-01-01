"""A limit can only narrow what the individual services allow."""

import pytest
from PySide6.QtWidgets import QDoubleSpinBox, QPushButton, QTableWidget

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.ui.main_window import MainWindow


def test_budget_comparison_and_zero_are_distinct_from_off(qtbot, tmp_path):
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        assert UserSettings().ai_evidence_monthly_ceiling_usd is None
        initial = service.invoke("library.ai_evidence.spend")
        assert initial["combined"]["month_left_usd"] is None
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        spin = window.findChild(QDoubleSpinBox, "paidMonthlyCeiling")
        assert spin.value() == spin.minimum() < 0
        spin.setValue(0)
        draft = window.settings_form.settings_from_controls()
        assert draft.ai_evidence_monthly_ceiling_usd == 0
        assert draft.commercial_recognition == "off" and draft.ai_research_report_provider == "off"
        window.findChild(QPushButton, "paidServiceBudgets").click()
        table = window.findChild(QTableWidget, "paidBudgetComparison")
        qtbot.waitUntil(lambda: table.item(3, 2) is not None)
        assert table.item(2, 3).text() == "Never"
        assert table.item(3, 2).text() == "$0.00"
        window.settings_form.discard_settings_changes()
        window.close()
    finally:
        service.close()


@pytest.mark.parametrize("bad", [-1.0, 0.00001, True, float("nan")])
def test_invalid_limit_is_not_treated_as_no_ceiling(bad):
    with pytest.raises(ValueError):
        UserSettings(ai_evidence_monthly_ceiling_usd=bad)


def test_a_common_ceiling_never_travels_or_enables_paid_lookups(tmp_path):
    from beatneat.application.settings_profile import SettingsProfileService

    profiles = SettingsProfileService()
    default = UserSettings()
    protected = UserSettings(ai_evidence_monthly_ceiling_usd=1.0)
    doc = profiles.portable_document(default)
    assert "ai_evidence_monthly_ceiling_usd" not in doc["settings"]
    assert profiles.preview_document(doc, protected).settings == protected
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        service.invoke("settings.update", {"changes": {"ai_evidence_monthly_ceiling_usd": 1.0}})
        assert service.invoke("library.ai_evidence.spend")["combined"]["month_left_usd"] == 1.0
        assert service.invoke("settings.get")["commercial_recognition"] == "off"
        service.invoke("settings.update", {"changes": {"ai_evidence_monthly_ceiling_usd": None}})
        assert service.invoke("library.ai_evidence.spend")["combined"]["month_left_usd"] is None
    finally:
        service.close()


def test_audd_confirmation_does_not_promise_lookups_over_the_joint_limit(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox, QWidget

    from beatneat.ui.recognition_settings import confirm_recognition_settings

    parent = QWidget()
    qtbot.addWidget(parent)
    seen = []

    def question(_parent, _title, text, *_args):
        seen.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    settings = UserSettings(
        commercial_recognition_spending_limit_microunits=50000, ai_evidence_monthly_ceiling_usd=0.0
    )
    assert not confirm_recognition_settings(parent, settings, held_microunits=0)
    assert "combined monthly limit" in seen[0] and "covers 10 more lookups" not in seen[0]

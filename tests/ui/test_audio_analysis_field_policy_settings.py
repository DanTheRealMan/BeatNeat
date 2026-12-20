"""The desktop uses the shared policies and informationals for analyzed fields."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget
from pytestqt.qtbot import QtBot

from beatneat.config import UserSettings
from beatneat.domain.field_policies import POLICIES
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.field_policy_settings import FieldPolicySettingsGroup


@pytest.mark.parametrize(
    ("field", "object_name"),
    (
        ("field_policy_bpm", "fieldPolicyBPMComboBox"),
        ("field_policy_initial_key", "fieldPolicyInitialKeyComboBox"),
    ),
)
def test_analysis_field_policy_row_roundtrips(qtbot: QtBot, field: str, object_name: str) -> None:
    settings = UserSettings()
    group = FieldPolicySettingsGroup(settings)
    panel = QWidget()
    qtbot.addWidget(panel)
    group.add_rows(QFormLayout(panel))

    combo = panel.findChild(QComboBox, object_name)
    assert combo is not None
    assert combo.accessibleName()
    assert combo.currentData() == "fill_if_empty"
    assert combo.currentText() == "Fill only if empty · Recommended"
    assert {combo.itemData(index) for index in range(combo.count())} == set(POLICIES)
    reference = SETTINGS_BY_FIELD[field]
    assert reference.details is not None
    assert reference.details.option_values() == frozenset(POLICIES)

    combo.setCurrentIndex(combo.findData("strong_evidence_only"))
    saved = UserSettings.model_validate({**settings.model_dump(), **group.values()})
    assert getattr(saved, field) == "strong_evidence_only"

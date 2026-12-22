"""A keyboard-accessible opt-in even when work and movement tags are disabled."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.accuracy_evidence_settings import AccuracyEvidenceSettingsGroup


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_conductor_checkbox_is_independent_and_translated(qtbot, language):
    with using_catalog(load_catalog(language)):
        parent = QWidget()
        qtbot.addWidget(parent)
        form = QFormLayout(parent)
        editors = AccuracyEvidenceSettingsGroup(UserSettings())
        editors.add_rows(form)
        box = editors.controls["fill_missing_conductor"]
        assert isinstance(box, QCheckBox)
        assert box.isEnabled() and not box.isChecked()
        caption = form.labelForField(box).text()
        hint = "Use one confirmed conductor from the approved recording in manual Apply and Fill."
        assert caption and (caption == "Fill missing conductor") == (language == "en")
        assert box.text() and (box.text() == hint) == (language == "en")
        assert caption in box.accessibleName()
        qtbot.keyClick(box, Qt.Key.Key_Space)
        assert editors.values()["fill_missing_conductor"] is True
        assert editors.values()["classical_work_tags"] is False
        editors.set_values(UserSettings(classical_work_tags=True))
        assert not box.isChecked()
        assert editors.values()["classical_work_tags"] is True

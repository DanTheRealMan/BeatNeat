"""The informationals reveal the script name only through an explicit copy action."""

from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QPushButton, QTextBrowser

from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SettingReference
from beatneat.ui.help_panel import HelpPanel
from beatneat.ui.help_widgets import HelpFold
from beatneat.ui.setting_info import SettingDetailsDialog, SettingInfoButton


def _clipboard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    copied: list[str] = []
    monkeypatch.setattr(
        QGuiApplication, "clipboard", staticmethod(lambda: SimpleNamespace(setText=copied.append))
    )
    return copied


def test_copy_script_names_for_one_or_several_settings(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    copied = _clipboard(monkeypatch)
    label = QLabel("Settings")
    qtbot.addWidget(label)
    view = SettingDetailsDialog(label, lambda _location: None)

    def show(references: tuple[SettingReference, ...]) -> tuple[QTextBrowser, QPushButton]:
        button = SettingInfoButton(references, label, view.show_for)
        view.show_for(button)
        body = view.findChild(QTextBrowser)
        copy = view.findChild(QPushButton, "settingDetailsScriptNameButton")
        assert body is not None and copy is not None
        return body, copy

    single = SETTINGS_BY_FIELD["duration_display"]
    body, copy = show((single,))

    assert single.field not in body.toPlainText()
    assert copy.text() == "Copy name for scripts"
    assert copy.menu() is None
    copy.click()
    assert copied == [single.field]

    rows = (SETTINGS_BY_FIELD["fanarttv_enabled"], SETTINGS_BY_FIELD["fanarttv_credential_ref"])
    body, copy = show(rows)
    actions = copy.menu().actions()
    assert [action.text() for action in actions] == [row.topic for row in rows]
    assert all(row.field not in body.toPlainText() for row in rows)
    actions[1].trigger()
    assert copied == [single.field, rows[1].field]


def test_help_keeps_script_names_in_a_folded_for_scripts(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.59: Help's setting page names a setting for scripts only under For scripts, folded
    away; each setting of a row has its own fold and its own copy button."""

    copied = _clipboard(monkeypatch)
    label = QLabel("Settings")
    qtbot.addWidget(label)
    panel = HelpPanel(label)

    def folds(references: tuple[SettingReference, ...]) -> list[HelpFold]:
        panel.show_setting(references)
        panel.ensure_built()
        found = panel.content.findChildren(HelpFold, "helpScriptsFold")
        assert [fold.title for fold in found] == ["For scripts"] * len(references)
        assert not any(fold.is_open for fold in found)
        prose = [
            text.text()
            for text in panel.content.findChildren(QLabel)
            if not any(fold.isAncestorOf(text) for fold in found)
        ]
        for reference in references:
            assert all(reference.field not in words for words in prose), reference.field
        return found

    single = SETTINGS_BY_FIELD["duration_display"]
    (fold,) = folds((single,))
    fold.set_open(True)
    copy = fold.findChild(QPushButton, "settingDetailsScriptNameButton")
    assert copy is not None and copy.text() == "Copy name for scripts" and copy.menu() is None
    copy.click()
    assert copied == [single.field]

    rows = (SETTINGS_BY_FIELD["fanarttv_enabled"], SETTINGS_BY_FIELD["fanarttv_credential_ref"])
    for fold, row in zip(folds(rows), rows, strict=True):
        fold.set_open(True)
        button = fold.findChild(QPushButton, "settingDetailsScriptNameButton")
        assert button is not None
        button.click()
        assert copied[-1] == row.field
    assert copied == [single.field, rows[0].field, rows[1].field]

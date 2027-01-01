from PySide6.QtWidgets import QPushButton

from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.home_settings import HomeSettingsGroup


def test_home_sections_and_movements_are_translated(qtbot):
    with using_catalog(load_catalog("fr")):
        group = HomeSettingsGroup(UserSettings())
        panel = group._sections.parentWidget()
        qtbot.addWidget(panel)
        assert "Check a section" not in group._sections.accessibleName()
        assert "shown on Home" not in group._version.accessibleName()
        for button in panel.findChildren(QPushButton):
            assert "Move " not in button.text()
            assert "selected Home" not in button.accessibleName()

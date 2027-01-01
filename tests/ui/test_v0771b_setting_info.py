"""0.7.71 part B: every Settings row has an accessible informational.

The round info button beside a setting's name (``ui/setting_info.py``): one per Settings row of
``SETTINGS_REFERENCE`` (rows the group helpers build included; 0.8.61: except the rows whose
informational adds nothing beyond the default, ``tests/ui/test_v0861_info_button_rows.py``), named
"About <setting>",
keyboard reachable just before the row's control, at least 24 x 24, opening the verbose text
(0.8.4: in the Help panel); What's This help and a tooltip on the control; the Settings search finds
a setting by its details; Documentation > Settings in detail lists them all.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QWhatsThis,
    QWidget,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import (
    SETTINGS_BY_FIELD,
    SETTINGS_DETAILS_SECTION,
    SETTINGS_REFERENCE,
)
from beatneat.ui.documentation_model import DocCollapsible
from beatneat.ui.documentation_rendering import CollapsibleWidget, RichLabel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_info import (
    INFO_BUTTON_SIZE,
    SEARCH_DETAILS_PROPERTY,
    SETTING_FIELDS_PROPERTY,
    SettingInfoButton,
    info_button_name,
    row_has_info_button,
)
from beatneat.ui.settings_layout import GROUP_KEYS


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    # 0.8.x: a group's info buttons are added when it is first shown; these tests read them all.
    window.settings_workspace.install_info_buttons()
    return window


def _buttons(window: MainWindow) -> dict[str, SettingInfoButton]:
    """Every info button, by each field it explains."""

    by_field: dict[str, SettingInfoButton] = {}
    for button in window.settings_workspace.setting_info_buttons:
        for field in button.property(SETTING_FIELDS_PROPERTY):
            assert field not in by_field, f"{field} has two info buttons"
            by_field[field] = button
    return by_field


def _control(window: MainWindow, field: str) -> QWidget:
    reference = SETTINGS_BY_FIELD[field]
    control = window.settings_workspace.find_control(reference.control)
    assert control is not None, reference.control
    return control


def test_every_setting_has_an_info_button_on_its_row(window: MainWindow) -> None:
    buttons = _buttons(window)

    assert set(buttons) == {reference.field for reference in _BUTTON_REFERENCES}
    assert set(window.findChildren(SettingInfoButton)) == set(buttons.values())
    for reference in _BUTTON_REFERENCES:
        button = buttons[reference.field]
        assert window.findChild(SettingInfoButton, info_button_name(button.references[0].control))
        assert button.objectName() == info_button_name(button.references[0].control)
        # The button sits on the row's own label; the label and the control keep their roles.
        label = button.parentWidget()
        assert isinstance(label, QLabel) and label.text() == reference.label
        # The Settings refresh: the row's form is a section form of its group (or the header).
        form = label.parentWidget().layout()
        assert isinstance(form, QFormLayout)
        control = _control(window, reference.field)
        row, _role = form.getWidgetPosition(label)
        field_item = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
        assert field_item is not None and field_item.widget() is not None
        assert field_item.widget() is control or field_item.widget().isAncestorOf(control)
        # Named, keyboard focusable, a 24 x 24 pointer target, explained on hover.
        assert button.accessibleName() == f"About {button.topic}"
        assert button.focusPolicy() & Qt.FocusPolicy.TabFocus
        assert button.isEnabled()
        assert button.width() >= 24 and button.height() >= 24
        assert button.width() == INFO_BUTTON_SIZE
        assert not button.icon().isNull()
        assert button.toolTip() == f"More about {button.topic}"
        assert button.accessibleDescription() and button.whatsThis()
        # The control: What's This help (Shift+F1), a tooltip, and its details for the search.
        assert control.whatsThis()
        assert control.toolTip().strip()
        assert str(control.property(SEARCH_DETAILS_PROPERTY) or "").strip(), reference.field


def test_a_row_of_two_settings_has_one_button_naming_both(window: MainWindow) -> None:
    buttons = _buttons(window)
    button = buttons["fanarttv_enabled"]

    assert buttons["fanarttv_credential_ref"] is button
    assert button.accessibleName() == "About Fanart.tv"
    assert [reference.field for reference in button.references] == [
        "fanarttv_enabled",
        "fanarttv_credential_ref",
    ]
    for reference in button.references:
        assert reference.topic in button.whatsThis()


# Walking the focus chain makes PySide keep wrappers of Qt's internal widgets alive after Qt
# deletes them; a later window whose widget reuses such an address is then found as the wrong
# type (the 0.7.71 matrix: a Safety label missing from the next test's window). The walk runs in
# its own process.
_TAB_ORDER_SCRIPT = """
import os, sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFormLayout, QWidget
application = QApplication([])
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
window = MainWindow(create_session_factory(create_database(Path(sys.argv[1]))))
window.settings_workspace.install_info_buttons()
def focusable(widget):
    return bool(widget.focusPolicy() & Qt.FocusPolicy.TabFocus)
problems = []
buttons = window.settings_workspace.setting_info_buttons
for button in buttons:
    label = button.parentWidget()
    form = label.parentWidget().layout()
    row, _role = form.getWidgetPosition(label)
    field = form.itemAt(row, QFormLayout.ItemRole.FieldRole).widget()
    first = next(w for w in (field, *field.findChildren(QWidget)) if focusable(w))
    following = button.nextInFocusChain()
    while not focusable(following):
        following = following.nextInFocusChain()
    preceding = first.previousInFocusChain()
    while not focusable(preceding):
        preceding = preceding.previousInFocusChain()
    if following is not first or preceding is not button:
        problems.append(button.objectName())
# 0.8.61: a row without a button: its control follows the row above (or the divider), never
# another row's button.
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.setting_info import SettingInfoButton
plain = [r for r in SETTINGS_REFERENCE if r.details is not None and r.details.row_only]
for reference in plain:
    control = window.settings_workspace.find_control(reference.control)
    first = next(w for w in (control, *control.findChildren(QWidget)) if focusable(w))
    preceding = first.previousInFocusChain()
    while not focusable(preceding):
        preceding = preceding.previousInFocusChain()
    following = preceding.nextInFocusChain()
    while not focusable(following):
        following = following.nextInFocusChain()
    if isinstance(preceding, SettingInfoButton) or following is not first:
        problems.append(reference.control)
print("checked", len(buttons), "plain", len(plain), "misordered", ",".join(problems) or "none")
"""


# The subprocess builds the whole window (up to 300 s on a loaded test machine); the lane's
# 180 s limit killed it mid-build in the 0.7.94 release matrix.
@pytest.mark.timeout(480)
def test_tab_reaches_the_button_just_before_its_control(tmp_path: Path) -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    completed = subprocess.run(
        [sys.executable, "-c", _TAB_ORDER_SCRIPT, str(tmp_path / "inventory.sqlite3")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=300,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr[-2000:]
    last = completed.stdout.strip().splitlines()[-1]
    assert last == f"checked {len(_BUTTON_ROWS)} plain 26 misordered none", last


# The settings explained by an info button, and the Settings rows that have one (the five
# provider rows hold two settings each); 0.8.61: a row whose informational adds nothing beyond
# its default has none.
_BUTTON_REFERENCES = tuple(
    reference for reference in SETTINGS_REFERENCE if row_has_info_button((reference,))
)
_BUTTON_ROWS = {(reference.tab, reference.label) for reference in _BUTTON_REFERENCES}


def test_a_second_window_finds_every_widget_by_type(qtbot: Any, tmp_path: Path) -> None:
    """The install never walks the focus chain, so a later window is intact (see above)."""

    for index in range(2):
        session_factory = create_session_factory(
            create_database(tmp_path / f"inventory-{index}.sqlite3")
        )
        window = MainWindow(session_factory)
        qtbot.addWidget(window)
        for name in (
            "requiredApicConfirmation",
            "requiredOccupiedDestinationRefusal",
            "requiredSourceRemovalAuthorization",
        ):
            label = window.findChild(QLabel, name)
            assert label is not None and label.text().startswith("Required"), (index, name)
        assert len(window.settings_workspace.install_info_buttons()) == len(_BUTTON_ROWS)
        window.close()
        window.deleteLater()
        QApplication.processEvents()


def test_the_keyboard_opens_and_closes_the_details(qtbot: Any, window: MainWindow) -> None:
    """0.8.4: the explanation opens in the Help panel beside Settings (no separate window)."""

    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    button = _buttons(window)["full_auto_moderate_evidence"]
    button.setFocus()

    qtbot.keyClick(button, Qt.Key.Key_Space)
    open_help = window.findChild(QPushButton, "settingsInspectorHelpButton")
    assert open_help is not None and open_help.isVisible()
    open_help.click()
    panel = window.help_panel

    qtbot.waitUntil(panel.isVisible)
    assert window.settings_workspace.setting_details_dialog is None
    assert panel.page_kind == "setting"
    assert panel.page_title == "About Moderate evidence"
    assert [reference.field for reference in panel.setting_references] == [
        "full_auto_moderate_evidence"
    ]
    # 0.8.59: the setting's card: its choices (the value now marked), what never changes and
    # where it lives (the header's place); the keyboard lands on Go to this setting.
    panel.ensure_built()
    details = SETTINGS_BY_FIELD["full_auto_moderate_evidence"].details
    assert details is not None
    choices = [choice.name for choice in panel.content.findChildren(QWidget, "helpChoice")]
    assert "Write confident fields; keep uncertain ones" in choices
    never = panel.findChild(QLabel, "helpCalloutText")
    assert never is not None and never.accessibleName().startswith("Never changes:")
    place = f"{panel.crumb_place.text()} {panel.crumb_rest.text()}"
    assert place.split(f" {chr(0x203A)} ") == ["Settings", "Automation", "Full Auto"]
    go_to = panel.findChild(QPushButton, "helpOpenSettingLink")
    assert go_to is not None and window.focusWidget() is go_to

    qtbot.keyClick(go_to, Qt.Key.Key_Escape)

    qtbot.waitUntil(lambda: not panel.isVisible())
    # Escape returns to the info button, as the details window did.
    assert window.focusWidget() is button

    # Enter opens it too (a push button outside a dialog ignores Enter by default).
    other = _buttons(window)["scan_batch_size"]
    qtbot.keyClick(other, Qt.Key.Key_Return)
    qtbot.waitUntil(open_help.isVisible)
    open_help.click()

    qtbot.waitUntil(panel.isVisible)
    assert panel.page_title == "About Database batch size"


def test_the_details_window_opens_the_documentation(qtbot: Any, window: MainWindow) -> None:
    button = _buttons(window)["plex_sync_mode"]
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    panel = window.help_panel
    assert not panel.isHidden() and panel.page_kind == "setting"

    # 0.8.58: the footer's Open the full guide opens the setting's own entry.
    panel.full_guide_button.click()

    assert window.current_workspace() == Workspace.DOCUMENTATION
    current = window.documentation_workspace.contents.currentItem()
    assert current is not None
    assert current.data(0, Qt.ItemDataRole.UserRole) == "settings-details/plex"


def test_one_window_follows_the_last_button(qtbot: Any, window: MainWindow) -> None:
    buttons = _buttons(window)
    buttons["theme"].click()
    panel = window.help_panel
    assert panel.page_title == "About Theme"
    buttons["brave_image_search_enabled"].click()

    assert window.settings_workspace.setting_details_dialog is None
    assert panel.page_title == "About Brave Image Search"
    # 0.8.59: a row of two settings shows each under its own name.
    panel.ensure_built()
    names = [label.text() for label in panel.findChildren(QLabel, "helpSettingSubtitle")]
    assert names[0] == "Brave Image Search source"
    assert names[1].startswith("Brave Image Search credential")


def test_the_details_window_still_serves_a_settings_shell_without_help(qtbot: Any) -> None:
    """Without a Help panel callback (a Settings shell on its own) the window is kept."""

    from beatneat.ui.settings_workspace import (
        SettingsCallbacks,
        SettingsTabFactories,
        SettingsWorkspace,
    )

    opened: list[str] = []
    workspace = SettingsWorkspace(
        SettingsCallbacks(show_documentation=opened.append, save_settings=lambda: None),
        SettingsTabFactories(
            library=QWidget,
            fingerprinting=QWidget,
            providers=QWidget,
            naming=QWidget,
            artwork=QWidget,
            safety=QWidget,
            appearance_diagnostics=QWidget,
        ),
    )
    qtbot.addWidget(workspace)
    label = QLabel("Theme")
    qtbot.addWidget(label)
    button = SettingInfoButton((SETTINGS_BY_FIELD["theme"],), label, workspace.show_setting_details)

    button.click()

    dialog = workspace.setting_details_dialog
    assert dialog is not None and dialog.isVisible()
    assert dialog.windowTitle() == "About Theme"
    dialog.documentation_button.click()
    # 0.8.37 (part LE): the setting's own paragraph, not its group's heading.
    assert opened == ["settings-details/appearance/theme"]


def test_the_settings_search_finds_a_phrase_of_the_details(window: MainWindow) -> None:
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText("a proven album with a disputed date")

    entries = [results.item(row).text() for row in range(results.count())]
    assert "Automation  →  Moderate evidence" in entries
    item = results.item(entries.index("Automation  →  Moderate evidence"))
    assert item.toolTip().startswith("Found in the setting's details.")

    # A query its topic matches still ranks that setting first.
    search.setText("moderate evidence")
    assert results.item(0).text() == "Automation  →  Moderate evidence"
    assert not results.item(0).toolTip().startswith("Found in the setting's details.")


def test_the_documentation_shows_every_setting_in_detail(window: MainWindow) -> None:
    workspace = window.documentation_workspace
    workspace.build_all()

    assert "settings-details" in workspace.section_ids
    for group in GROUP_KEYS:
        assert f"settings-details/{group}" in workspace.section_ids
    every_group = workspace.findChildren(CollapsibleWidget)
    # One Show/Hide group per Settings group (other pages have groups of their own).
    titles = {
        f"Show or hide {block.title}."
        for block in SETTINGS_DETAILS_SECTION.blocks
        if isinstance(block, DocCollapsible)
    }
    groups = [group for group in every_group if group.toggle.toolTip() in titles]
    assert len(groups) == len(GROUP_KEYS)
    # Collapsed and unbuilt until opened: the long texts cost nothing at start-up.
    assert not any(group.expanded for group in every_group)
    assert not any(group.body.findChildren(RichLabel) for group in every_group)

    window.show_documentation("settings-details/covers")

    current = workspace.contents.currentItem()
    assert current is not None
    assert current.data(0, Qt.ItemDataRole.UserRole) == "settings-details/covers"
    expanded = [group for group in groups if group.expanded]
    assert len(expanded) == 1
    # 0.8.x: a long group shows its first settings at once and the rest while it is open.
    expanded[0].build_rest()
    labels = expanded[0].body.findChildren(RichLabel)
    artwork = [reference for reference in SETTINGS_REFERENCE if reference.group == "covers"]
    assert len(labels) == len(artwork)
    assert expanded[0].toggle.text() == f"Hide the {len(artwork)} Covers and art settings"
    details = SETTINGS_BY_FIELD["embed_artwork"].details
    assert details is not None
    assert any("embedArtworkCheckBox" in label.markup for label in labels)

    expanded[0].toggle.click()

    assert not expanded[0].expanded and expanded[0].body.isHidden()
    assert expanded[0].toggle.text() == f"Show the {len(artwork)} Covers and art settings"


def test_shift_f1_on_a_setting_shows_its_details(qtbot: Any, window: MainWindow) -> None:
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    control = _control(window, "plex_sync_mode")

    qtbot.keyClick(control, Qt.Key.Key_F1, Qt.KeyboardModifier.ShiftModifier)

    popups = [
        widget
        for widget in QApplication.topLevelWidgets()
        if widget.isVisible() and widget.metaObject().className() == "QWhatsThat"
    ]
    assert popups, "Shift+F1 shows the setting's What's This help"
    assert "What never changes" in control.whatsThis()
    QWhatsThis.hideText()

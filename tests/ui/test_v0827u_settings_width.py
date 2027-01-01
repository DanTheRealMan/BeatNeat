"""0.8.x (unreleased), part U (U3): no Settings group scrolls sideways.

0.8.26 left two long check boxes in the Library and Plex groups wider than the pane with Help
open. Measured on 0.8.26: at the minimum window width (1080 px) with Help open the Settings
workspace is about 480 px wide and the group beside the left column had 186 px (166 at Large);
every group needed 513-977 px. Now check boxes wrap (``WrappingCheckBox``), a row too wide puts
its control under its name, and below ``NARROW_WIDTH`` the workspace takes its narrow layout:
the profile card as one row and a one-line Group choice box above the group. Wide windows are
unchanged. A synthetic database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QCheckBox, QFormLayout, QLabel, QWidget
from tests.ui.lazy_pages import build_everything

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.settings_workspace import NARROW_WIDTH, SettingsWorkspace
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tour import _targets
from beatneat.ui.tour_steps import TOUR_STEPS
from beatneat.ui.wrapping_check_box import MIN_CHARACTERS, WrappingCheckBox

LONG = "Carry the removed copy's ratings, plays, collections and labels to the copy that is kept"


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _settle(qtbot: Any, ms: int = 30) -> None:
    for _ in range(3):
        QApplication.processEvents()
        qtbot.wait(ms)


def _settings(
    qtbot: Any, factory: SessionFactory, width: int, *, help_open: bool, font_size: str = "medium"
) -> MainWindow:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    # The desktop's own fonts, as the application registers them (Qt's fallback fonts on the
    # offscreen platform are much wider than the bundled ones).
    register_bundled_fonts()
    application.setStyleSheet(stylesheet_for_theme("midnight", font_size))
    window = MainWindow(factory, user_settings=UserSettings(font_size=font_size))
    qtbot.addWidget(window)
    window.resize(width, 768)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    if help_open:
        window.guidance.toggle_help()
    _settle(qtbot)
    return window


# -- the wrapping check box ------------------------------------------------------------------


def test_with_room_it_is_a_check_box(qtbot: Any) -> None:
    plain = QCheckBox(LONG)
    wrapping = WrappingCheckBox(LONG)
    for box in (plain, wrapping):
        qtbot.addWidget(box)
        box.ensurePolished()
    natural = plain.sizeHint()
    # Its size hint follows its width: at its line's width, a QCheckBox's.
    wrapping.resize(natural)
    assert wrapping.sizeHint() == natural
    assert wrapping.heightForWidth(natural.width()) == natural.height()
    # Painted by the style, exactly as a QCheckBox, when its line fits.
    for box in (plain, wrapping):
        box.resize(natural.width() + 20, natural.height())
    first: QImage = plain.grab().toImage()
    second: QImage = wrapping.grab().toImage()
    assert first == second
    # A form gives it its taller row's height: drawn in its line at the top, where a QCheckBox
    # of its line's height sits.
    wrapping.resize(natural.width() + 20, natural.height() + 6)
    top = QRect(0, 0, natural.width() + 20, natural.height())
    assert wrapping.grab(top).toImage() == first


def test_narrower_it_wraps_under_its_first_line_and_stays_clickable(qtbot: Any) -> None:
    box = WrappingCheckBox(LONG)
    qtbot.addWidget(box)
    box.ensurePolished()
    natural = box.sizeHint()
    minimum = box.minimumSizeHint()
    assert minimum.width() < natural.width() / 2
    assert minimum.width() >= MIN_CHARACTERS * box.fontMetrics().averageCharWidth()
    width = natural.width() // 3
    height = box.heightForWidth(width)
    assert height >= natural.height() + 2 * box.fontMetrics().lineSpacing()
    box.resize(width, height)
    box.show()
    qtbot.waitExposed(box)
    image = box.grab().toImage()
    assert not image.isNull()
    # A click on its last line toggles it, as a click on its one line would.
    qtbot.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(width - 4, height - 4))
    assert box.isChecked()
    box.setFocus()
    qtbot.keyClick(box, Qt.Key.Key_Space)
    assert not box.isChecked()


def test_every_settings_check_box_wraps(qtbot: Any, session_factory: SessionFactory) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    build_everything(window)
    settings = window.settings_workspace
    boxes = [
        box
        for group in settings._groups
        for box in group.page.findChildren(QCheckBox)
        if box.text()
    ]
    assert len(boxes) > 60
    assert all(isinstance(box, WrappingCheckBox) for box in boxes), [
        box.objectName() for box in boxes if not isinstance(box, WrappingCheckBox)
    ]
    # The narrow layout puts every control under its name; the wide one as before.
    forms = [form for group in settings._groups for form in group.forms + group.advanced_forms]
    layouts = [form.layout() for form in forms]
    assert all(isinstance(layout, QFormLayout) for layout in layouts)
    before = [layout.rowWrapPolicy() for layout in layouts if isinstance(layout, QFormLayout)]
    settings._set_narrow(True)
    assert all(
        layout.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows
        for layout in layouts
        if isinstance(layout, QFormLayout)
    )
    settings._set_narrow(False)
    assert [
        layout.rowWrapPolicy() for layout in layouts if isinstance(layout, QFormLayout)
    ] == before
    window.close()


# -- no group scrolls sideways ---------------------------------------------------------------


def _sideways(window: MainWindow, qtbot: Any) -> dict[str, tuple[int, int]]:
    """Each group (Advanced open) that needs a horizontal scroll bar: (its width, the view's)."""

    settings = window.settings_workspace
    settings.set_show_advanced(True)
    wide: dict[str, tuple[int, int]] = {}
    for index, key in enumerate(GROUP_KEYS):
        settings.open_group(key)
        _settle(qtbot)
        group = settings._groups[index]
        bar = group.scroll.horizontalScrollBar()
        if bar.maximum() > 0:
            wide[key] = (group.page.minimumSizeHint().width(), group.scroll.viewport().width())
    return wide


@pytest.mark.parametrize("font_size", ["medium", "large"])
def test_no_group_scrolls_sideways_at_the_minimum_window_width_with_help_open(
    qtbot: Any, session_factory: SessionFactory, font_size: str
) -> None:
    window = _settings(qtbot, session_factory, 1024, help_open=True, font_size=font_size)
    assert window.width() == window.minimumWidth()  # 1024 asked: the window's minimum
    assert not window.help_panel.isHidden()
    settings = window.settings_workspace
    assert settings.width() < NARROW_WIDTH and settings.narrow
    assert _sideways(window, qtbot) == {}
    window.close()


@pytest.mark.parametrize(
    ("width", "help_open", "font_size"),
    [
        (1366, True, "medium"),
        (1366, False, "medium"),
        (1024, False, "medium"),
        (1366, True, "large"),
        (1366, False, "large"),
        (1024, False, "large"),
    ],
)
def test_no_group_scrolls_sideways_at_1366_and_1024(
    qtbot: Any, session_factory: SessionFactory, width: int, help_open: bool, font_size: str
) -> None:
    window = _settings(qtbot, session_factory, width, help_open=help_open, font_size=font_size)
    assert _sideways(window, qtbot) == {}
    window.close()


# -- the narrow layout -----------------------------------------------------------------------


def test_the_narrow_layout_puts_the_profile_and_a_group_choice_above_the_group(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _settings(qtbot, session_factory, 1024, help_open=True)
    settings: SettingsWorkspace = window.settings_workspace
    choice = settings.group_choice
    assert settings.narrow and settings.group_chooser() is choice
    assert choice.isVisible() and not settings.group_index.isVisible()
    assert choice.count() == len(GROUP_KEYS)
    # Above the group, which has the workspace's width.
    card = settings.profile_card
    stack = settings.group_stack
    assert card.mapTo(settings, QPoint(0, 0)).y() < stack.mapTo(settings, QPoint(0, 0)).y()
    assert choice.mapTo(settings, QPoint(0, 0)).y() < stack.mapTo(settings, QPoint(0, 0)).y()
    assert stack.width() > settings.width() - 80
    # The profile card in two short rows: Profile beside its choice, then the count beside
    # Reset; the search on its own row under the title.
    combo_y = settings.profile_combo.mapTo(card, QPoint(0, 0)).y()
    reset = settings.profile_reset_button.mapTo(card, QPoint(0, 0))
    count = settings.profile_change_count.mapTo(card, QPoint(0, 0))
    assert reset.y() > combo_y and count.x() < reset.x()
    assert reset.y() < count.y() + settings.profile_change_count.height()
    # The three links share one line.
    links = (settings.saved_profiles_button, settings.pins_button, settings.try_rules_link)
    assert len({link.mapTo(card, QPoint(0, 0)).y() for link in links}) == 1
    assert settings.profile_reset_button.width() >= settings.profile_reset_button.sizeHint().width()
    search = settings.search_box.mapTo(settings, QPoint(0, 0))
    title = settings.findChild(QWidget, "settingsTitle")
    assert title is not None and search.y() > title.mapTo(settings, QPoint(0, 0)).y()

    # The choice box and the list follow each other, and both open the group.
    choice.setCurrentIndex(GROUP_KEYS.index("plex"))
    assert (
        settings.current_group() == "plex"
        and settings.group_index.currentRow() == GROUP_KEYS.index("plex")
    )
    settings.open_group("covers")
    assert choice.currentData() == "covers"
    # Keyboard: Up and Down move between categories. Both lists are in the profile card.
    choice.setFocus()
    qtbot.keyClick(choice, Qt.Key.Key_Down)
    assert settings.current_group() == GROUP_KEYS[GROUP_KEYS.index("covers") + 1]
    settings.profile_reset_button.setEnabled(True)
    assert settings.profile_change_count.nextInFocusChain() is settings.profile_reset_button
    assert settings.profile_reset_button.nextInFocusChain() is settings.saved_profiles_button
    assert settings.saved_profiles_button.nextInFocusChain() is settings.pins_button
    assert settings.pins_button.nextInFocusChain() is settings.try_rules_link
    assert settings.try_rules_link.nextInFocusChain() is choice
    # A search result in another group opens that group in the choice box.
    settings.search_box.setText("Retain full albums")
    _settle(qtbot)
    assert settings.search_results.count() > 0
    settings.search_box.returnPressed.emit()
    _settle(qtbot)
    assert choice.currentData() == settings.current_group()
    # Opening a group without a control focuses the choice box.
    settings.open_setting("plex")
    assert QApplication.focusWidget() is choice

    # Wide again: the left column comes back, as it was.
    window.guidance.toggle_help()
    window.resize(1920, 1000)
    _settle(qtbot)
    assert not settings.narrow and settings.group_chooser() is settings.group_index
    assert settings.group_index.isVisible() and not choice.isVisible()
    assert settings._side_column.width() == settings._side_column.minimumWidth() >= 230
    window.close()


def test_the_help_key_hint_names_the_group_list_and_the_group_box(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    from beatneat.ui.help_topics import TOPIC_KEYS

    up = next(spec for spec in TOPIC_KEYS["settings"] if spec.keys == ("Up",))
    assert "on the left" not in up.action
    assert "group list" in up.action and "Group box" in up.action
    # The narrow layout's choice box is captioned Group, as the hint names it.
    window = _settings(qtbot, session_factory, 1024, help_open=True)
    settings = window.settings_workspace
    assert settings.narrow
    caption = settings.findChild(QLabel, "settingsGroupChoiceCaption")
    assert caption is not None and caption.text() == "Group"
    window.close()


def test_the_tour_points_at_the_group_choice_in_a_narrow_window(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    step = next(step for step in TOUR_STEPS if step.key == "settings-groups")
    assert _targets(step) == ("settingsGroupIndex", "settingsGroupChoice")
    window = _settings(qtbot, session_factory, 1024, help_open=True)
    settings = window.settings_workspace
    assert settings.narrow
    tour = window.guidance.tour
    assert tour.start("settings-groups")
    QApplication.processEvents()
    assert tour.current_step is not None and tour.current_step.key == "settings-groups"
    target: QWidget | None = tour._target
    assert settings.narrow
    assert target is settings.group_choice and target.isVisible()
    tour.skip()
    window.close()

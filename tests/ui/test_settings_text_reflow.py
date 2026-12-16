"""Settings labels, summaries and controls fit across the desktop appearance options."""

from __future__ import annotations

from collections.abc import Iterator
from html import unescape
from itertools import combinations
from pathlib import Path
from typing import Any, get_args

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QScrollArea,
    QStyle,
    QStyleOptionComboBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.setting_info import SettingInfoButton
from beatneat.ui.settings_layout import GROUP_KEYS

WIDTHS = ((1024, 768), (1366, 768), (1920, 1080))
TEXT_SIZES = get_args(UserSettings.model_fields["font_size"].annotation)
ROW_HEIGHTS = get_args(UserSettings.model_fields["table_row_height_mode"].annotation)
WRAPPED_TEXT = {
    "settingsGroupDescription",
    "settingsRowSummary",
    "settingsRowBadges",
    "settingsInspectorLiveExample",
}


def flush_layout() -> None:
    for _ in range(3):
        QApplication.processEvents()


def text_layout_issues(root: QWidget) -> list[str]:
    issues: list[str] = []
    for label in root.findChildren(QLabel):
        if not label.isVisibleTo(root) or not label.text() or not label.pixmap().isNull():
            continue
        name = label.objectName() or label.text()
        if name in WRAPPED_TEXT and not label.wordWrap():
            issues.append(f"{name} does not wrap: {label.text()}")
        if label.wordWrap():
            if label.heightForWidth(label.width()) > label.height() + 2:
                issues.append(f"{name} does not fit vertically: {label.text()}")
            continue
        if label.textFormat() == Qt.TextFormat.RichText or label.text().startswith("<"):
            continue
        available = label.contentsRect().width() - 2 * label.margin() - max(0, label.indent())
        flags = Qt.TextFlag.TextShowMnemonic.value
        actual = label.fontMetrics().size(flags, label.text()).width()
        if actual > available + 2:
            issues.append(f"{name} is {actual}px wide in {available}px: {label.text()}")
    return issues


def choice_layout_issues(root: QWidget) -> list[str]:
    issues: list[str] = []
    for combo in root.findChildren(QComboBox):
        if not combo.isVisibleTo(root) or combo.isEditable():
            continue
        selected = combo.currentText()
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        text_area = combo.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            combo,
        )
        if combo.fontMetrics().horizontalAdvance(
            selected
        ) > text_area.width() + 3 and selected not in unescape(combo.toolTip()):
            issues.append(f"{combo.objectName()} does not give its full value in a tooltip")
    return issues


def _painted(widget: QWidget) -> QRegion:
    """Where ``widget`` paints in its parent: its geometry, or its mask there."""

    mask = widget.mask()
    if mask.isEmpty():
        return QRegion(widget.geometry())
    return mask.translated(widget.pos())


def layout_overlap_issues(root: QWidget) -> list[str]:
    issues: list[str] = []
    for parent in (root, *root.findChildren(QWidget)):
        if not parent.isVisibleTo(root):
            continue
        children = parent.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
        children = [child for child in children if child.isVisibleTo(root) and not child.isWindow()]
        # Each child's painted region is built once, and pairs whose bounding boxes cannot
        # overlap by more than 2 px skip the region intersection (the check ran ~90 s per theme).
        painted = [
            (child, region, region.boundingRect())
            for child in children
            for region in (_painted(child),)
        ]
        for (left, left_region, left_box), (right, right_region, right_box) in combinations(
            painted, 2
        ):
            box = left_box.intersected(right_box)
            if box.width() <= 2 or box.height() <= 2:
                continue
            # 0.8.58: a widget with a mask (the Settings column divider) paints only inside it.
            overlap = left_region.intersected(right_region).boundingRect()
            if overlap.width() > 2 and overlap.height() > 2:
                left_name = left.objectName() or type(left).__name__
                right_name = right.objectName() or type(right).__name__
                issues.append(f"{left_name} overlaps {right_name} in {parent.objectName()}")
    return issues


@pytest.fixture
def window(
    qtbot: Any, qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MainWindow]:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    register_bundled_fonts()
    engine = create_database(tmp_path / "inventory.sqlite3")
    stylesheet = qapp.styleSheet()
    window = MainWindow(
        create_session_factory(engine),
        user_settings=UserSettings(cover_facts_at_write="skip", operation_run_retention_days=90),
    )
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.settings_workspace.set_show_advanced(True)
    window.settings_workspace.install_info_buttons()
    flush_layout()
    try:
        yield window
    finally:
        window.close()
        qapp.setStyleSheet(stylesheet)
        engine.dispose()


# 0.8.58: one case per theme and window size (the whole sweep in one case took ~80 s per theme,
# too close to the 180 s per-test limit on a loaded machine); the coverage is unchanged.
# 0.8.65: one case still takes 80 to 180 s there, as in 0.8.64, so it has a limit of its own.
@pytest.mark.timeout(480)
@pytest.mark.parametrize("size", WIDTHS, ids=[f"{width}x{height}" for width, height in WIDTHS])
@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_each_settings_category_wraps_without_overlap(
    window: MainWindow, qapp: QApplication, theme: str, size: tuple[int, int]
) -> None:
    workspace = window.settings_workspace
    failures: dict[tuple[str, str], str] = {}
    for font_size in TEXT_SIZES:
        apply_appearance(qapp, theme, font_size)
        flush_layout()
        for row_height in ROW_HEIGHTS:
            window.settings_form.apply_display_scale(font_size, row_height)
            for width, height in (size,):
                window.resize(width, height)
                for key in GROUP_KEYS:
                    page = workspace.open_group(key)
                    assert page is not None
                    flush_layout()
                    target = workspace if key == GROUP_KEYS[0] else page
                    issues = (
                        text_layout_issues(target)
                        + choice_layout_issues(target)
                        + layout_overlap_issues(target)
                    )
                    scroll = page.parentWidget().parentWidget()
                    assert isinstance(scroll, QScrollArea)
                    if scroll.horizontalScrollBar().maximum() > 0:
                        issues.append("the category scrolls horizontally")
                    for issue in issues:
                        failures.setdefault((key, issue), f"{width}/{font_size}/{row_height}")
    first = list(failures.items())[:45]
    assert not failures, "\n".join(
        [f"{len(failures)} distinct issues in {theme}"]
        + [f"{key} at {profile}: {issue}" for (key, issue), profile in first]
    )


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_details_popout_can_scroll_the_complete_content(
    window: MainWindow, qapp: QApplication, qtbot: Any, theme: str
) -> None:
    window.resize(1024, 768)
    workspace = window.settings_workspace
    workspace.open_field("naming_template")
    info = workspace.findChild(SettingInfoButton, "namingTemplateEditInfoButton")
    assert info is not None
    info.click()
    flush_layout()
    panel = workspace.findChild(QWidget, "settingsInspector")
    assert panel is not None and panel.isVisible()
    scroll = panel.findChild(QScrollArea)
    assert scroll is not None and scroll.widget() is not None
    example = panel.findChild(QLabel, "settingsInspectorLiveExample")
    help_button = panel.findChild(QWidget, "settingsInspectorHelpButton")
    assert example is not None and scroll.isAncestorOf(example)
    assert help_button is not None and scroll.isAncestorOf(help_button)
    for font_size in TEXT_SIZES:
        apply_appearance(qapp, theme, font_size)
        for row_height in ROW_HEIGHTS:
            window.settings_form.apply_display_scale(font_size, row_height)
            for width, height in WIDTHS:
                window.resize(width, height)
                flush_layout()
                profile = (theme, font_size, row_height, width)
                assert scroll.horizontalScrollBar().maximum() == 0, profile

                def text_fits(profile: tuple[str, str, str, int] = profile) -> None:
                    assert not (issues := text_layout_issues(panel)), (profile, issues)

                qtbot.waitUntil(text_fits)
                assert not (issues := layout_overlap_issues(panel)), (profile, issues)

    window.resize(1024, 768)
    example.setText("Long synthetic example " * 125)
    flush_layout()
    assert scroll.verticalScrollBar().maximum() > 0
    scroll.ensureWidgetVisible(help_button)
    assert scroll.verticalScrollBar().value() > 0

"""Rich in-app documentation: rendering, theming, anchors, and Settings deep links."""

from __future__ import annotations

from collections.abc import Iterator
from os import environ
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
)
from tests.ui.lazy_pages import build_everything

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.documentation_model import (
    SETTINGS_TAB_KEYS,
    DocDiagram,
    DocSettingsLinks,
    DocTable,
)
from beatneat.ui.documentation_rendering import (
    DiagramWidget,
    RichLabel,
    SettingsLinkButton,
    diagram_widget,
    documentation_theme,
)
from beatneat.ui.documentation_workspace import (
    DOCUMENTATION_SECTIONS,
    SECTION_ANCHORS,
    SECTION_IDS,
    DocumentationLinkButton,
    DocumentationWorkspace,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.related_settings_widgets import RelatedSettings
from beatneat.ui.settings_layout import GROUP_KEYS
from beatneat.ui.theme import TEXT_SIZE_FACTORS, THEME_TOKENS, stylesheet_for_theme


@pytest.fixture
def themed_application() -> Iterator[QApplication]:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    original = application.styleSheet()
    application.setStyleSheet(stylesheet_for_theme("midnight"))
    try:
        yield application
    finally:
        application.setStyleSheet(original)


def _blocks(kind: type) -> list[object]:
    return [
        block
        for section in DOCUMENTATION_SECTIONS
        for block in section.blocks
        if isinstance(block, kind)
    ]


def test_documentation_grows_with_the_window_and_uses_the_room_for_tables(
    qtbot: Any, themed_application: QApplication
) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.resize(1366, 768)
    workspace.show()
    workspace.open_section("overview")
    table = workspace.findChild(QFrame, "documentationTable")
    summary = workspace.findChild(QLabel, "documentationSummary")
    assert table is not None and summary is not None

    contents_width = workspace.contents.width()
    columns: list[int] = []
    summaries: list[int] = []
    tables: list[int] = []
    for width, height in ((1366, 768), (1920, 1080), (2560, 1440)):
        workspace.resize(width, height)
        qtbot.waitUntil(
            lambda: workspace._content.width() == workspace.content_scroll.viewport().width()
        )
        themed_application.processEvents()
        assert workspace.contents.width() == contents_width
        assert table.width() >= workspace._content.width() - 135
        columns.append(workspace._content.width())
        summaries.append(summary.width())
        tables.append(table.width())

    assert columns[0] < columns[1] < columns[2]
    assert tables[0] < tables[1] < tables[2]
    average = max(1, workspace.fontMetrics().averageCharWidth())
    expected = [
        min(width - 124, chars * average)
        for width, chars in zip(columns, (90, 90, 90), strict=True)
    ]
    assert all(
        abs(actual - target) <= 2 for actual, target in zip(summaries, expected, strict=True)
    )
    assert summaries[0] <= summaries[1] == summaries[2] < tables[2]
    workspace.set_width_mode("wide")
    qtbot.waitUntil(lambda: summary.width() == 140 * average)
    workspace.set_width_mode("automatic")
    qtbot.waitUntil(lambda: summary.width() == 90 * average)

    workspace.contents_toggle.click()
    qtbot.waitUntil(lambda: workspace._content.width() > columns[-1])
    assert workspace.contents.isHidden()
    workspace.contents_toggle.click()
    qtbot.waitUntil(lambda: workspace._content.width() == columns[-1])
    assert workspace.contents.isVisible()

    workspace.set_width_mode("comfortable")
    qtbot.waitUntil(lambda: summary.width() == 90 * average)
    workspace.set_width_mode("full")
    qtbot.waitUntil(lambda: summary.width() == table.width())


def test_documentation_width_is_saved_and_applied(main_window: MainWindow) -> None:
    settings = main_window.settings_controls.documentation_width_setting
    assert settings.currentData() == "automatic"
    settings.setCurrentIndex(settings.findData("full"))
    main_window.save_settings()
    assert main_window._user_settings.documentation_width == "full"
    assert main_window.documentation_workspace.width_mode == "full"
    with main_window._session_factory() as session:
        restored = UserSettingsRepository(session).load()
    assert restored.documentation_width == "full"
    main_window.settings_form._set_settings_controls(restored)
    assert settings.currentData() == "full"


def test_workspace_renders_every_block_and_contents_anchor(
    qtbot: object, themed_application: QApplication
) -> None:
    from PySide6.QtWidgets import QTreeWidgetItemIterator

    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    # 0.8.x: the sections are built when the guide is first opened (build_all: every one now).
    workspace.build_all()

    assert set(workspace.section_ids) == SECTION_IDS | SECTION_ANCHORS
    contents = set()
    iterator = QTreeWidgetItemIterator(workspace.contents)
    while (item := iterator.value()) is not None:
        anchor = item.data(0, Qt.ItemDataRole.UserRole)
        if anchor is not None:
            contents.add(anchor)
        iterator += 1
    assert contents == SECTION_IDS | SECTION_ANCHORS
    assert len(workspace.findChildren(DiagramWidget)) == len(_blocks(DocDiagram))
    assert len(workspace.findChildren(QFrame, "documentationTable")) == len(_blocks(DocTable))
    chips = workspace.findChildren(SettingsLinkButton)
    # The inline settings in How it works keep their chips. End-of-section lists are grouped.
    expected_chips = sum(len(block.links) for block in _blocks(DocSettingsLinks))
    assert len(chips) == expected_chips
    assert len(workspace.findChildren(RelatedSettings)) == sum(
        bool(section.settings_links) for section in DOCUMENTATION_SECTIONS
    )
    assert all(chip.toolTip() and chip.property("documentationLink") for chip in chips)
    assert all(button.toolTip().strip() for button in workspace.findChildren(QPushButton))


def test_rich_text_and_diagrams_follow_the_active_theme(
    qtbot: object, themed_application: QApplication
) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.build_all()
    label = next(label for label in workspace.findChildren(RichLabel) if "href=" in label.markup)
    diagram = workspace.findChildren(DiagramWidget)[0]

    # 0.8.34 (part SC): a label renders its rich text for the theme when it is painted.
    themed_application.processEvents()
    assert not label.grab().isNull()
    assert documentation_theme(diagram) == "midnight"
    assert THEME_TOKENS["midnight"]["accent2"] in label.text()
    assert diagram.heightForWidth(480) < diagram.heightForWidth(960)

    themed_application.setStyleSheet(stylesheet_for_theme("light"))
    themed_application.processEvents()

    assert not label.grab().isNull()
    assert documentation_theme(diagram) == "light"
    assert THEME_TOKENS["light"]["accent2"] in label.text()
    assert diagram.grab().width() > 0


def test_diagram_enlarges_in_a_dialog(qtbot: object, themed_application: QApplication) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.build_all()
    diagram = workspace.findChildren(DiagramWidget)[0]

    dialog = diagram.open_enlarged()
    qtbot.addWidget(dialog)

    assert dialog.isVisible()
    assert dialog.findChild(DiagramWidget) is not None
    dialog.close()


@pytest.mark.parametrize("text_size", TEXT_SIZE_FACTORS)
def test_inline_diagram_respects_reading_width_and_dpi(
    qtbot: Any, themed_application: QApplication, text_size: str
) -> None:
    themed_application.setStyleSheet(stylesheet_for_theme("midnight", text_size))
    figure = diagram_widget(DocDiagram("pipeline", "Scan to a safe write", "The library workflow."))
    qtbot.addWidget(figure)
    figure.show()
    diagram = figure.findChild(DiagramWidget)
    assert diagram is not None
    natural = diagram.natural_size

    for width in (360, 720, 1260):
        figure.resize(width, 1000)
        themed_application.processEvents()
        target = diagram._target()
        assert target.width() == min(figure.width(), natural.width(), 720)
        assert target.height() / target.width() == pytest.approx(natural.height() / natural.width())
        painted = diagram.grab()
        scale = float(environ.get("QT_SCALE_FACTOR", "1"))
        assert painted.devicePixelRatio() == pytest.approx(scale)
        assert painted.width() == pytest.approx(diagram.width() * scale, abs=1)


def test_small_packaged_raster_is_not_upscaled(
    qtbot: Any, themed_application: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.ui import documentation_rendering

    png = QPixmap(120, 60)
    png.fill(Qt.GlobalColor.red)
    assert png.save(str(tmp_path / "example.png"))
    monkeypatch.setattr(documentation_rendering, "DIAGRAM_DIRECTORY", tmp_path)
    figure = diagram_widget(DocDiagram("example.png", "Screenshot", "An example screenshot."))
    qtbot.addWidget(figure)
    figure.resize(780, 300)
    figure.show()
    themed_application.processEvents()
    diagram = figure.findChild(DiagramWidget)
    assert diagram is not None
    assert diagram._target().width() == 120
    assert diagram._target().height() == 60
    assert diagram.grab().toImage().pixelColor(20, 20) == QColor(Qt.GlobalColor.red)


def test_diagram_caption_opens_keyboard_zoom_controls(
    qtbot: Any, themed_application: QApplication
) -> None:
    description = "The library workflow. The diagram follows identification to Apply."
    figure = diagram_widget(DocDiagram("pipeline", "Scan to a safe write", description))
    qtbot.addWidget(figure)
    figure.show()
    caption = figure.findChild(QLabel, "documentationCaption")
    assert caption is not None and caption.text() == "The library workflow."
    assert caption.toolTip() == description
    open_button = figure.findChild(QPushButton, "documentationDiagramOpen")
    assert open_button is not None and open_button.text() == "Open full size"
    assert abs(open_button.geometry().center().y() - caption.geometry().center().y()) <= 1
    assert open_button.x() > caption.x()
    assert figure.minimumSizeHint().width() <= 320
    qtbot.keyClick(open_button, Qt.Key.Key_Space)
    dialog = figure.findChild(QDialog, "documentationDiagramDialog")
    assert dialog is not None and dialog.isVisible()
    scroll = dialog.findChild(QScrollArea)
    diagram = dialog.findChild(DiagramWidget)
    zoom = dialog.findChild(QComboBox)
    assert scroll is not None and diagram is not None and zoom is not None
    assert zoom.currentText() == "100%"
    assert diagram.size() == diagram.natural_size
    qtbot.keyClick(zoom, Qt.Key.Key_End)
    assert diagram.width() > diagram.natural_size.width()
    assert scroll.horizontalScrollBar().maximum() > 0
    qtbot.keyClick(zoom, Qt.Key.Key_Home)
    assert zoom.currentText() == "Fit to window"
    for width, height in ((640, 400), (420, 340)):
        dialog.resize(width, height)
        themed_application.processEvents()
        assert diagram.width() <= scroll.viewport().width()
        assert diagram.height() <= scroll.viewport().height()
        assert scroll.horizontalScrollBar().maximum() == 0
        assert scroll.verticalScrollBar().maximum() == 0
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_documentation_links_emit_exact_settings_targets(
    qtbot: object, themed_application: QApplication
) -> None:
    workspace = DocumentationWorkspace()
    qtbot.addWidget(workspace)
    workspace.build_all()
    requested: list[tuple[str, str]] = []
    workspace.settings_requested.connect(lambda tab, control: requested.append((tab, control)))

    chip = next(
        chip
        for chip in workspace.findChildren(SettingsLinkButton)
        if chip.link.control == "truncatedFrameHandlingComboBox"
    )
    chip.click()
    workspace.open_link("settings:providers/providerRateSpinBox")
    workspace.open_link("settings:naming")
    workspace.open_link("doc:business-logic/full-auto")

    assert requested == [
        ("safety", "truncatedFrameHandlingComboBox"),
        ("providers", "providerRateSpinBox"),
        ("naming", ""),
    ]
    assert (
        workspace.contents.currentItem().data(0, Qt.ItemDataRole.UserRole)
        == "business-logic/full-auto"
    )


@pytest.fixture
def main_window(qtbot: object, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_every_documented_setting_control_exists_in_settings(main_window: MainWindow) -> None:
    workspace = main_window.settings_workspace
    links = [item.link for item in SETTINGS_REFERENCE]
    for section in DOCUMENTATION_SECTIONS:
        links.extend(section.settings_links)
    assert all(link.tab in SETTINGS_TAB_KEYS or link.tab in GROUP_KEYS for link in links)
    missing = [
        link.href for link in links if link.control and workspace.find_control(link.control) is None
    ]

    assert missing == []
    # A link displays the group that shows its control.
    duet = SETTINGS_BY_FIELD["album_choice_duet_album"].link
    assert duet.display == "Albums and releases → Duet"


def test_documentation_opens_settings_on_the_exact_control(main_window: MainWindow) -> None:
    main_window.show_documentation("business-logic")
    main_window.documentation_workspace.open_link("settings:safety/truncatedFrameHandlingComboBox")

    assert main_window.navigation.currentRow() == Workspace.SETTINGS
    assert main_window.settings_workspace.current_group() == "safety"
    assert "Truncated final MP3 frame" in main_window.settings_workspace.search_status.text()

    focus = main_window.settings_workspace.open_setting("providers", "providerRateSpinBox")
    assert focus is not None and focus.objectName() == "providerRateSpinBox"
    assert main_window.settings_workspace.open_setting("unknown-tab") is None

    main_window.show_documentation("fingerprinting")
    action = next(
        button
        for button in main_window.documentation_workspace.findChildren(QPushButton)
        if button.text() == "Open Identification and research settings"
    )
    action.click()
    assert main_window.navigation.currentRow() == Workspace.SETTINGS
    assert main_window.settings_workspace.current_group() == "identification"


def test_every_documentation_button_in_the_window_resolves(main_window: MainWindow) -> None:
    build_everything(main_window)
    buttons = main_window.findChildren(DocumentationLinkButton)

    assert buttons
    assert {button.section_id for button in buttons} <= SECTION_IDS

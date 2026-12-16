"""0.8.x (unreleased, part X): the code block, the example cards and the AI chapter on screen.

A ``DocCode`` block shows a command or a file exactly, with a Copy action that puts the exact text
on the clipboard, and wraps inside the guide's column so a long path or URL never needs a
sideways scroll bar. The chapter's examples are cards that open in place and build their body on
first open; an opened card's list items get their full height (a section's Maximum size policy
squeezed them). A synthetic database only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtWidgets import QApplication, QFrame, QSizePolicy, QVBoxLayout, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance, style_sheet_notifier
from beatneat.ui.documentation_ai_examples import (
    AI_EXAMPLES_SECTION,
    CLAUDE_CODE_SETUP,
    COMMAND_RECIPES,
    EXAMPLE_GOALS,
    SECTION_ID,
    operation_chip,
    recipe_card,
    scenario_card,
)
from beatneat.ui.documentation_model import DocCode
from beatneat.ui.documentation_rendering import (
    CODE_TONE_TOKENS,
    CodeBlockWidget,
    CollapsibleWidget,
    RichLabel,
    _chevron_icons,
    render_rich_text,
)
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS, DocumentationWorkspace
from beatneat.ui.main_window import MainWindow
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

LONG = DocCode(
    "beatneat automation call library.inventory.list --input-file "
    '"D:\\Music\\Incoming\\a very long folder name without any spaces at all\\list.json"\n'
    "Invoke-RestMethod http://127.0.0.1:8765/v1/operations/"
    "plex.playlists.duplicate_removals.repair.preview\n"
    "$x = 1   # a comment with 'quotes' and \"double quotes\"",
    "PowerShell",
)


@pytest.fixture
def themed(request: Any) -> Iterator[QApplication]:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    theme, size = getattr(request, "param", ("midnight", "medium"))
    application.setStyleSheet(stylesheet_for_theme(theme, size))
    yield application


def _in_section(qtbot: Any, widget: QWidget, width: int) -> QFrame:
    """``widget`` in a documentation section frame of ``width`` (the stylesheet's context)."""

    frame = QFrame()
    frame.setObjectName("documentationSection")
    layout = QVBoxLayout(frame)
    layout.addWidget(widget)
    qtbot.addWidget(frame)
    frame.resize(width, 1600)
    frame.show()
    qtbot.waitExposed(frame)
    QApplication.processEvents()
    return frame


# -- the code block ----------------------------------------------------------------------------


def test_copy_puts_the_exact_text_on_the_clipboard(qtbot: Any, themed: QApplication) -> None:
    widget = CodeBlockWidget(LONG)
    frame = _in_section(qtbot, widget, 700)
    assert frame.isVisible()
    clipboard = QGuiApplication.clipboard()
    clipboard.setText("something else")

    qtbot.mouseClick(widget.copy_button, Qt.MouseButton.LeftButton)

    assert clipboard.text() == LONG.text
    assert widget.copy_button.text() == "Copied"
    assert widget.copy_button.toolTip() and widget.copy_button.accessibleName() == (
        "Copy the PowerShell"
    )
    qtbot.waitUntil(lambda: widget.copy_button.text() == "Copy", timeout=5_000)
    # A selection copies the shown text exactly too: no break marks, the same line breaks.
    clipboard.setText("something else")
    widget.text_view.selectAll()
    widget.text_view.copy()
    assert clipboard.text() == LONG.text
    assert widget.language.text() == "PowerShell"
    assert widget.text_view.isReadOnly()


@pytest.mark.parametrize("themed", [("midnight", "large"), ("light", "large")], indirect=True)
def test_a_code_block_wraps_inside_a_narrow_column(qtbot: Any, themed: QApplication) -> None:
    widget = CodeBlockWidget(LONG)
    frame = _in_section(qtbot, widget, 360)
    view = widget.text_view

    # No sideways scroll bar and nothing wider than the column, whatever the longest word.
    assert widget.width() <= frame.contentsRect().width()
    assert view.horizontalScrollBar().maximum() == 0
    assert view.minimumSizeHint().width() < 200
    # Exactly as tall as its wrapped lines: nothing clipped, no vertical scroll of its own.
    assert view.verticalScrollBar().maximum() == 0
    assert view.height() >= view.document().size().height()
    assert view.heightForWidth(300) > view.heightForWidth(900)
    narrow = view.height()
    frame.resize(900, 400)
    QApplication.processEvents()
    assert view.height() < narrow


# -- the example cards -------------------------------------------------------------------------


def test_a_card_opens_in_place_and_builds_on_first_open(qtbot: Any, themed: QApplication) -> None:
    scenario = EXAMPLE_GOALS[0].scenarios[0]
    group = CollapsibleWidget(scenario_card(scenario), lambda _href: None)
    frame = _in_section(qtbot, group, 720)
    assert frame.isVisible()

    assert group.property("variant") == "card"
    assert group.title_label is not None and group.title_label.text() == scenario.title
    assert group.summary_label is not None and scenario.prompt in group.summary_label.text()
    assert not group.expanded and not group.body.isVisible()
    assert group.body.findChildren(RichLabel) == []  # nothing built until it is opened
    closed = group.toggle.icon().cacheKey()
    assert group.toggle.accessibleName() == f"Show {scenario.title}"

    header = group.findChild(QWidget, "documentationDisclosureHeader")
    assert header is not None
    qtbot.mouseClick(header, Qt.MouseButton.LeftButton, pos=QPoint(200, 8))

    assert group.expanded and group.built and group.body.isVisible()
    assert group.toggle.accessibleName() == f"Hide {scenario.title}"
    assert group.toggle.icon().cacheKey() != closed
    labels = group.body.findChildren(RichLabel)
    assert any(
        operation_chip(name, "read") in label.markup
        for label in labels
        for name in ("library.duplicates.audit",)
    )
    QApplication.processEvents()
    # Every item shows whole (each label as tall as its wrapped text).
    for label in labels:
        assert label.height() >= label.heightForWidth(label.width()), label.markup[:60]
    group.toggle.setFocus()
    qtbot.keyClick(group.toggle, Qt.Key.Key_Space)
    assert not group.expanded and not group.body.isVisible()


def test_a_recipe_card_holds_its_code_block(qtbot: Any, themed: QApplication) -> None:
    recipe = COMMAND_RECIPES[3]
    group = CollapsibleWidget(recipe_card(recipe), lambda _href: None)
    frame = _in_section(qtbot, group, 720)
    group.set_expanded(True)
    assert frame.isVisible()

    blocks = group.body.findChildren(CodeBlockWidget)
    assert len(blocks) == 1 and blocks[0].text == recipe.code


def test_operation_chips_take_the_tones_colours(qtbot: Any) -> None:
    # The chevrons are pixmaps: the application must exist (qtbot), also when this test is a
    # worker's first (it crashed the worker before any other test had made the application).
    for theme in ("midnight", "light"):
        tokens = THEME_TOKENS[theme]
        for tone, (background, text) in CODE_TONE_TOKENS.items():
            markup = render_rich_text(operation_chip("library.scan", tone), tokens)  # type: ignore[arg-type]
            assert tokens[background] in markup and tokens[text] in markup
            assert "tone=" not in markup
    assert _chevron_icons()[0].cacheKey() != _chevron_icons()[1].cacheKey()


# -- the chapter in the guide ------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1366, 800)
    window.show()
    qtbot.waitExposed(window)
    yield window
    window.close()


def _settled(qtbot: Any, docs: DocumentationWorkspace) -> None:
    """No piece is being built and no reflow holds the column, and it stays so once the layout
    of what was just built has run (that layout can ask for another turn of building).

    0.8.64: it waited for the builder alone. A restyle's reflow keeps the panels at their old
    measure (unlaid: 1 px high) until its new layout is ready, without building meanwhile, and
    the layout after the last build can start the builder again: measured then, every part of
    the guide, or a few, were "short" (the large-text test on its own, and in a Qt lane)."""

    def quiet() -> bool:
        return not docs._filler.isActive() and not docs._column_held()

    def stays_quiet() -> bool:
        if not quiet():
            return False
        QApplication.processEvents()
        return quiet()

    qtbot.waitUntil(stays_quiet, timeout=60_000)
    QApplication.processEvents()


def test_the_chapter_opens_complete_and_renders_its_blocks(qtbot: Any, window: MainWindow) -> None:
    docs = window.documentation_workspace
    window.show_documentation(SECTION_ID)
    _settled(qtbot, docs)

    assert docs.is_built(SECTION_ID)
    top = [block for block in AI_EXAMPLES_SECTION.blocks if isinstance(block, DocCode)]
    codes = docs.findChildren(CodeBlockWidget)
    assert [code.text for code in codes] == [block.text for block in top]
    assert CLAUDE_CODE_SETUP in [code.text for code in codes]
    window.show_documentation(f"{SECTION_ID}/cli")
    _settled(qtbot, docs)
    assert docs.contents.currentItem().data(0, Qt.ItemDataRole.UserRole) == f"{SECTION_ID}/cli"


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_the_chapter_never_scrolls_sideways_in_a_narrow_window(
    qtbot: Any, window: MainWindow, theme: str
) -> None:
    QApplication.instance().setStyleSheet(stylesheet_for_theme(theme, "large"))  # type: ignore[union-attr]
    window.resize(1024, 768)  # the window's minimum is about 1080
    docs = window.documentation_workspace
    window.show_documentation(SECTION_ID)
    # The whole chapter, every card opened (its body built).
    index = [section.section_id for section in DOCUMENTATION_SECTIONS].index(SECTION_ID)
    for position in range(-1, len(docs._sections[index].pieces)):
        docs._build_piece(index, position)
    panel = docs._sections[index].panel
    assert panel is not None
    groups = [
        group
        for group in panel.findChildren(CollapsibleWidget)
        if group.property("variant") == "card"
    ]
    # One card per example and per command recipe (36 in 0.8.28; each new example adds one).
    scenarios = sum(len(goal.scenarios) for goal in EXAMPLE_GOALS)
    assert len(groups) == scenarios + len(COMMAND_RECIPES)
    for group in groups:
        group.set_expanded(True)
        group.build_rest()
    window.show_documentation(f"{SECTION_ID}/cli")
    _settled(qtbot, docs)
    QApplication.processEvents()

    viewport = docs.content_scroll.viewport()
    # Nothing in the chapter needs more width than the column has (so nothing widens the page
    # and is cut off): its title row and every block. The Settings chips are left out: their
    # width is their words' (as in every section) and the box glyphs of a platform without
    # fonts make them several times wider than on screen.
    column = viewport.width() - 18 - 24 - 16 - 16
    body = panel.findChild(QWidget, "documentationBody")
    assert body is not None
    assert panel.layout().itemAt(0).minimumSize().width() <= column
    inside = column - 42 - 8
    checked = 0
    for position in range(body.layout().count()):
        item = body.layout().itemAt(position)
        widget = item.widget()
        if widget is None or widget.objectName() == "documentationSettingsLinks":
            continue
        assert item.minimumSize().width() <= inside, (
            widget.objectName()
            or [child.objectName() for child in widget.findChildren(QWidget)][:10]
        )
        checked += 1
    assert checked > 40
    for code in panel.findChildren(CodeBlockWidget):
        if not code.isVisible():
            continue
        assert code.minimumSizeHint().width() <= inside - 30, code.text[:40]
        assert code.text_view.horizontalScrollBar().maximum() == 0
        assert code.text_view.height() >= code.text_view.document().size().height()
    for label in panel.findChildren(RichLabel):
        if label.isVisible():
            assert label.height() >= label.heightForWidth(label.width()), label.markup[:60]


def test_the_wheel_over_a_code_block_scrolls_the_guide(qtbot: Any, window: MainWindow) -> None:
    docs = window.documentation_workspace
    window.show_documentation(f"{SECTION_ID}/setup")
    _settled(qtbot, docs)
    code = next(code for code in docs.findChildren(CodeBlockWidget) if code.isVisible())
    bar = docs.content_scroll.verticalScrollBar()
    bar.setValue(code.mapTo(docs._content, QPoint(0, 0)).y() - 40)
    QApplication.processEvents()
    before = bar.value()
    assert 0 < before < bar.maximum()
    target = code.text_view.viewport()
    centre = QPointF(target.rect().center())
    event = QWheelEvent(
        centre,
        QPointF(target.mapToGlobal(target.rect().center())),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(target, event)
    QApplication.processEvents()

    assert bar.value() > before


def _short_sections(qtbot: Any, window: MainWindow) -> list[tuple[str, int, int]]:
    docs = window.documentation_workspace
    window.show_documentation("overview")
    # A restyle after the build lets go of the guide (it is built again as it is read; a window
    # restyles in turns after it is shown): build it again until a laid-out build stays, then
    # measure every part.
    for _ in range(10):
        docs.build_all()
        _settled(qtbot, docs)
        QApplication.processEvents()  # the layout of what was just built
        if all(build.panel is not None for build in docs._sections):
            break
    _settled(qtbot, docs)  # the layout of the build that stayed
    short = []
    for index, build in enumerate(docs._sections):
        panel = build.panel
        assert panel is not None
        needed = panel.heightForWidth(panel.width())
        if needed - panel.height() > 2:
            short.append((DOCUMENTATION_SECTIONS[index].section_id, panel.height(), needed))
    return short


def test_no_section_of_the_guide_is_shorter_than_its_text(qtbot: Any, window: MainWindow) -> None:
    """A section with a diagram was held to its size hint, its height at the diagram's 960 px:
    in a narrower column its paragraphs were cut off (How it works 8,854 px short at 1366).
    0.8.62: so was a very long paragraph (Portable settings profiles, 42 px short)."""

    docs = window.documentation_workspace
    assert _short_sections(qtbot, window) == []
    policies = {
        section.section_id: build.panel.sizePolicy().verticalPolicy()
        for section, build in zip(DOCUMENTATION_SECTIONS, docs._sections, strict=True)
        if build.panel is not None
    }
    assert policies[SECTION_ID] == QSizePolicy.Policy.Preferred
    assert policies["business-logic"] == QSizePolicy.Policy.Preferred  # it has diagrams
    assert policies["settings-details"] == QSizePolicy.Policy.Maximum
    # 0.8.62: the very long paragraph of Portable settings profiles sizes it like a diagram.
    assert policies["settings-profiles"] == QSizePolicy.Policy.Preferred


def test_no_section_of_the_guide_is_shorter_than_its_text_at_large_text(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.62: the same at Large text, where paragraphs wrap into more lines."""

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    font = application.font()
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(font_size="large"),
    )
    qtbot.addWidget(window)
    apply_appearance(application, "light", "large")
    try:
        window.resize(1366, 800)
        window.show()
        qtbot.waitExposed(window)
        # A restyle that comes after the guide is built lets go of it, as a window restyled in
        # turns after it is shown does (Linux CI 46276042633: a panel let go after build_all).
        notifier = style_sheet_notifier()
        QTimer.singleShot(0, lambda: (notifier.changing.emit(), notifier.changed.emit()))
        assert _short_sections(qtbot, window) == []
    finally:
        window.close()
        application.setFont(font)

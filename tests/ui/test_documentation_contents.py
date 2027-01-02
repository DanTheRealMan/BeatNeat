"""Chapter hierarchy, keyboard navigation, and search in the full guide."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractSlider,
    QApplication,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
)

from beatneat.ui.documentation_workspace import SECTION_IDS, DocumentationWorkspace


def _chapter(tree: QTreeWidget, title: str) -> QTreeWidgetItem:
    return next(
        tree.topLevelItem(row)
        for row in range(tree.topLevelItemCount())
        if tree.topLevelItem(row).text(0) == title
    )


def _section(chapter: QTreeWidgetItem, anchor: str) -> QTreeWidgetItem:
    return next(
        chapter.child(row)
        for row in range(chapter.childCount())
        if _address(chapter.child(row)) == anchor
    )


def _address(item: QTreeWidgetItem) -> str | None:
    return item.data(0, Qt.ItemDataRole.UserRole)


def _reading(item: QTreeWidgetItem) -> bool:
    return item.data(0, Qt.ItemDataRole.AccessibleDescriptionRole) == "Currently reading"


def test_contents_chapters_and_current_subheading(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(1366, 768)
    guide.show()
    guide.open_section("review/deciding")
    tree = guide.contents
    assert isinstance(tree, QTreeWidget)
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == [
        "Home",
        "Library",
        "Review",
        "Duplicates",
        "Tools",
        "Covers, names and genres",
        "Files and sound",
        "Songs and albums",
        "Plex and players",
        "Activity",
        "Analytics",
        "Settings",
        "Documentation",
        "Reference",
    ]
    chapters = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    sections = [
        _address(chapter.child(i)) for chapter in chapters for i in range(chapter.childCount())
    ]
    assert len(sections) == len(SECTION_IDS)
    assert set(sections) == SECTION_IDS
    chapter = _chapter(tree, "Review")
    review = _section(chapter, "review")
    fingerprinting = _section(_chapter(tree, "Library"), "fingerprinting")
    deciding = _section(review, "review/deciding")
    assert chapter.isExpanded()
    assert review.isExpanded()
    assert not deciding.isHidden()
    assert _reading(deciding)
    assert all(fingerprinting.child(i).isHidden() for i in range(fingerprinting.childCount()))


def test_contents_items_expose_full_titles(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(880, 768)
    guide.show()
    guide.open_section("review")

    iterator = QTreeWidgetItemIterator(guide.contents)
    while (item := iterator.value()) is not None:
        title = item.text(0)
        assert item.toolTip(0).splitlines()[:1] == [title]
        assert item.data(0, Qt.ItemDataRole.AccessibleTextRole) == title
        iterator += 1


def test_contents_arrows_focus_and_enter_navigates(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.show()
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    tree = guide.contents
    assert isinstance(tree, QTreeWidget)
    chapter = _chapter(tree, "Review")
    overview = _section(_chapter(tree, "Home"), "overview")
    review = _section(chapter, "review")
    tree.setFocus()
    tree.setCurrentItem(chapter)

    qtbot.keyClick(tree, Qt.Key.Key_Right)
    assert chapter.isExpanded()
    qtbot.keyClick(tree, Qt.Key.Key_Down)
    assert tree.currentItem() is chapter.child(0)
    assert _reading(overview)
    qtbot.keyClick(tree, Qt.Key.Key_Left)
    assert tree.currentItem() is chapter
    qtbot.keyClick(tree, Qt.Key.Key_Left)
    assert not chapter.isExpanded()
    qtbot.keyClick(tree, Qt.Key.Key_Return)
    assert chapter.isExpanded()
    tree.setCurrentItem(review)
    qtbot.keyClick(tree, Qt.Key.Key_Return)
    assert _reading(review)
    assert review.isExpanded()


def test_contents_filter_reveals_heading_and_restores_expansion(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.show()
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    tree = guide.contents
    search = guide.findChild(QLineEdit, "documentationContentsSearch")
    assert search is not None
    assert isinstance(tree, QTreeWidget)
    starting = _chapter(tree, "Home")
    chapter = _chapter(tree, "Review")
    review = _section(chapter, "review")
    heading = _section(review, "review/covers")
    assert starting.isExpanded()
    assert not chapter.isExpanded()

    search.setText("  cOvErS  in review ")
    assert starting.isHidden()
    assert not chapter.isHidden() and chapter.isExpanded()
    assert review.isExpanded() and not heading.isHidden()
    assert _section(review, "review/deciding").isHidden()
    tree.setCurrentItem(heading)
    qtbot.keyClick(tree, Qt.Key.Key_Return)
    assert _reading(heading)

    search.setText("zzzzz no documentation matches")
    assert all(tree.topLevelItem(i).isHidden() for i in range(tree.topLevelItemCount()))
    search.clear()
    assert starting.isExpanded() and chapter.isExpanded()
    assert not heading.isHidden() and _reading(heading)
    chapter.setExpanded(False)
    search.setText("Covers in Review")
    assert chapter.isExpanded()
    search.clear()
    assert not chapter.isExpanded()
    guide.hide()
    guide.show()
    assert not chapter.isExpanded()


def test_chapter_clicks_and_find_shortcut(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(1366, 768)
    guide.show()
    guide.activateWindow()
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    tree = guide.contents
    chapter = _chapter(tree, "Home")
    assert chapter.isExpanded()

    row = tree.visualItemRect(chapter)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=row.center())
    assert not chapter.isExpanded()
    disclosure = row.center()
    disclosure.setX(row.left() - 8)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=disclosure)
    assert chapter.isExpanded()

    guide.contents_toggle.click()
    guide.contents_toggle.setFocus()
    QApplication.processEvents()
    qtbot.keyClick(guide.contents_toggle, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert guide.contents_toggle.isChecked()
    assert guide.contents_search.hasFocus()


def test_scrolling_marks_the_visible_heading(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.resize(1366, 768)
    guide.show()
    guide.open_section("review/covers")
    guide.open_section("review/deciding")
    QApplication.processEvents()
    tree = guide.contents
    review = _section(_chapter(tree, "Review"), "review")
    deciding = _section(review, "review/deciding")
    covers = _section(review, "review/covers")
    assert _reading(deciding)

    destination = guide._section_widgets["review/covers"].mapTo(guide._content, QPoint()).y()
    bar = guide.content_scroll.verticalScrollBar()
    bar.setTracking(False)
    # Read within the subsection so a neighboring lazy layout can settle around it.
    bar.setSliderPosition(destination + 64)
    bar.triggerAction(QAbstractSlider.SliderAction.SliderMove)

    qtbot.waitUntil(lambda: _reading(covers))
    assert not _reading(deciding)

"""The full guide's chapter tree and its in-session reading position."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from html import unescape
from typing import cast

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
)

from beatneat.ui import messages_help_routes as routes
from beatneat.ui.documentation_model import (
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocTable,
    DocText,
    DocumentationSection,
)
from beatneat.ui.documentation_rendering import documentation_theme
from beatneat.ui.navigation_map import NAV_ENTRIES, workspace_label
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.tool_places import GROUP_NAMES

DOCUMENTATION_CHAPTERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Home", ("overview",)),
    ("Library", ("library", "albums", "fingerprinting", "full-auto", "tool-plex-sidecars")),
    (
        "Review",
        (
            "review",
            "inbox",
            "damaged-sources",
            "reviewer-decisions",
            "tool-rolled-back-approvals",
            "apply",
            "review-in-a-browser",
        ),
    ),
    ("Duplicates", ("duplicates", "tool-look-alikes")),
    ("Tools", ("tools",)),
    (
        GROUP_NAMES["covers"].text,
        ("tool-folder-art", "cover-facts", "cover-only", "tool-artist-names", "tool-genres"),
    ),
    (
        GROUP_NAMES["audio"].text,
        (
            "audio-integrity",
            "tool-decode-verify",
            "tool-changed-files",
            "tool-repair-files",
            "tool-content-mismatch",
            "tool-backup-compare",
            "tool-sound-workshop",
            "lossless-conversion",
            "tool-audio-leveling",
            "trim-songs",
            "tool-tempo-key",
            "tool-mood",
        ),
    ),
    (
        GROUP_NAMES["review"].text,
        ("deep-research", "musicbrainz-recheck", "tool-missing-albums", "split-albums"),
    ),
    (
        GROUP_NAMES["plex"].text,
        ("plex", "tool-plex-artists", "tool-album-duplicates", "tool-playlists", "media-servers"),
    ),
    (
        "Activity",
        ("activity", "history", "tool-release-ids", "tool-credits", "tool-comment-frames"),
    ),
    ("Analytics", ("analytics",)),
    ("Settings", ("settings", "providers", "settings-profiles")),
    ("Documentation", ("documentation",)),
    (
        routes.REFERENCE.text,
        (
            "settings-details",
            "business-logic",
            "assistant",
            "maintenance",
            "your-data",
            "plugins",
            "plugin-authoring",
            "ai-and-cli-examples",
            "glossary",
        ),
    ),
)


def _chapter_label(english: str) -> str:
    for entry in NAV_ENTRIES:
        if entry.label == english:
            return workspace_label(entry.workspace)
    for name in GROUP_NAMES.values():
        if name.text == english:
            return name()
    return routes.REFERENCE()


_ADDRESS = Qt.ItemDataRole.UserRole
_CHAPTER = Qt.ItemDataRole.UserRole + 1
_CURRENT = Qt.ItemDataRole.AccessibleDescriptionRole


def _contents_item(
    parent: QTreeWidget | QTreeWidgetItem, title: str, *, summary: str = ""
) -> QTreeWidgetItem:
    item = QTreeWidgetItem(parent, [title])
    item.setData(0, Qt.ItemDataRole.AccessibleTextRole, title)
    item.setToolTip(0, f"{title}\n{summary}" if summary else title)
    return item


class _ContentsDelegate(QStyledItemDelegate):
    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        super().initStyleOption(option, index)
        chapter = bool(index.data(_CHAPTER))
        if chapter or index.data(_CURRENT):
            option.font.setWeight(QFont.Weight.DemiBold)
        # The uniform rows stay compact. Let Qt wrap a chapter only if two lines fit.
        if chapter and option.rect.height() >= 2 * option.fontMetrics.lineSpacing() + 4:
            option.features |= QStyleOptionViewItem.ViewItemFeature.WrapText

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        super().paint(painter, option, index)
        if not index.data(_CURRENT):
            return
        tree = self.parent()
        if not isinstance(tree, QTreeWidget):
            return
        colour = QColor(THEME_TOKENS[documentation_theme(tree)]["accent"])
        rect = option.rect
        painter.fillRect(rect.left(), rect.top() + 4, 2, rect.height() - 8, colour)


def _entries(items: Iterable[DocItem]) -> Iterator[str]:
    for item in items:
        yield item.text
        yield from _entries(item.children)


def _paragraphs(blocks: Iterable[object]) -> Iterator[str]:
    for block in blocks:
        if isinstance(block, (DocText, DocCode, DocCallout)):
            if isinstance(block, DocCallout):
                yield block.title
            yield block.text
        elif isinstance(block, DocList):
            yield from _entries(block.items)
        elif isinstance(block, DocTable):
            yield block.caption
            yield from block.headers
            for row in block.rows:
                yield " ".join(row)
        elif isinstance(block, DocCollapsible):
            yield block.title
            yield block.summary
            yield from _paragraphs(block.blocks)
        elif isinstance(block, DocDiagram):
            yield block.title
            yield block.description


def _sentences(section: DocumentationSection) -> tuple[str, ...]:
    result = []
    for part in (section.summary, *section.details, *_paragraphs(section.blocks)):
        plain = " ".join(unescape(re.sub(r"<[^>]+>", "", part)).split())
        result.extend(re.split(r"(?<=[.!?]) +", plain))
    return tuple(result)


class DocumentationContents(QTreeWidget):
    """Browse or filter chapters without moving the guide until a destination is activated."""

    open_requested = Signal(str)
    match_count_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("documentationContents")
        self.setAccessibleName("Documentation contents")
        self.setToolTip(
            "Use the arrow keys to move through the contents and Enter to open an item."
        )
        self.setHeaderHidden(True)
        self.setIndentation(16)
        self.setUniformRowHeights(True)
        self.setExpandsOnDoubleClick(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_ContentsDelegate(self))
        self.itemClicked.connect(self._activate)
        self.itemExpanded.connect(self._remember_expansion)
        self.itemCollapsed.connect(self._remember_expansion)
        self._chapters: dict[str, QTreeWidgetItem] = {}
        self._sections: dict[str, DocumentationSection] = {}
        self._body: dict[str, tuple[str, ...]] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._expanded: set[str] = {_chapter_label(DOCUMENTATION_CHAPTERS[0][0])}
        self._collapsed_sections: set[str] = set()
        self._terms: tuple[str, ...] = ()
        self._reading: QTreeWidgetItem | None = None
        self._reading_section: QTreeWidgetItem | None = None

    def populate(self, sections: tuple[DocumentationSection, ...]) -> None:
        by_id = self._sections = {section.section_id: section for section in sections}
        for title, section_ids in DOCUMENTATION_CHAPTERS:
            title = _chapter_label(title)
            chapter = _contents_item(self, title)
            chapter.setData(0, _CHAPTER, True)
            self._chapters[title] = chapter
            for section_id in section_ids:
                section = by_id[section_id]
                item = _contents_item(chapter, section.title, summary=section.summary)
                item.setData(0, _ADDRESS, section_id)
                self._items[section_id] = item
                for heading in section.blocks:
                    if not isinstance(heading, DocHeading) or not heading.anchor:
                        continue
                    child = _contents_item(item, heading.text)
                    child.setData(0, _ADDRESS, heading.anchor)
                    self._items[heading.anchor] = child
        self.mark_reading(sections[0].section_id, select=True)

    def mark_reading(self, address: str, *, select: bool = False) -> None:
        # Addresses name sections and headings, each under a chapter.
        item = self._items[address]
        parent = cast(QTreeWidgetItem, item.parent())
        section = item if parent.data(0, _CHAPTER) else parent
        chapter = cast(QTreeWidgetItem, section.parent())
        section_changed = section is not self._reading_section
        if self._reading is not item:
            if self._reading is not None:
                self._reading.setData(0, _CURRENT, None)
            item.setData(0, _CURRENT, "Currently reading")
            self._reading = item
            self._reading_section = section

        if select or section_changed:
            self._expanded.add(chapter.text(0))
            if select and item is not section:
                self._collapsed_sections.discard(section.data(0, _ADDRESS))
            self._apply_visibility()
        if select and not item.isHidden():
            self.setCurrentItem(item)
        if (select or section_changed) and not item.isHidden():
            self.scrollToItem(item)

    def filter(self, text: str) -> None:
        terms = tuple(text.casefold().split())
        if terms == self._terms:
            return
        self.setUniformRowHeights(not terms)
        self.setWordWrap(bool(terms))
        self._terms = terms
        self._apply_visibility()

    def found(self) -> list[QTreeWidgetItem]:
        """The pages and headings that the search shows, in the order of the contents."""

        return [
            item
            for item in self._items.values()
            if not item.isHidden() and self._matches(item.text(0))
        ]

    def best(self, found: Iterable[QTreeWidgetItem]) -> QTreeWidgetItem:
        """The one to open first: a page by its name, then a heading, then a sentence."""

        return min(found, key=self._rank)

    def _rank(self, item: QTreeWidgetItem) -> int:
        name = item.text(0).partition("\n")[0]
        if not self._matches(name):
            return 5
        parent = item.parent()
        if parent is None or not parent.data(0, _CHAPTER):
            return 4
        phrase, name = " ".join(self._terms), name.casefold()
        if name == phrase:
            return 0
        # The page's short name ("plex" for "Plex synchronization") also beats a
        # partial title such as "Plex music sidecars" earlier in the contents.
        if item.data(0, _ADDRESS) == phrase:
            return 1
        return 2 if name.startswith(phrase) else 3

    def _matches(self, text: str) -> bool:
        normalized = text.casefold()
        return all(term in normalized for term in self._terms)

    def _apply_visibility(self) -> None:
        filtering = bool(self._terms)
        count = 0
        with QSignalBlocker(self):
            for title, chapter in self._chapters.items():
                chapter_matches = filtering and self._matches(title)
                visible_sections = 0
                for row in range(chapter.childCount()):
                    section = cast(QTreeWidgetItem, chapter.child(row))
                    own_headings = section is self._reading_section
                    address = section.data(0, _ADDRESS)
                    topic = self._sections[address]
                    title_matches = chapter_matches or self._matches(topic.title)
                    sentence = ""
                    if not title_matches:
                        if address not in self._body:
                            self._body[address] = _sentences(topic)
                        sentence = next(filter(self._matches, self._body[address]), "")
                    label = f"{topic.title}\n{sentence}" if sentence else topic.title
                    if section.text(0) != label:
                        section.setText(0, label)
                        section.setData(0, Qt.ItemDataRole.AccessibleTextRole, label)
                        section.setToolTip(
                            0, label if sentence else f"{topic.title}\n{topic.summary}"
                        )
                    visible_headings = 0
                    for index in range(section.childCount()):
                        heading = cast(QTreeWidgetItem, section.child(index))
                        show = (own_headings and title_matches) or (
                            filtering and self._matches(heading.text(0))
                        )
                        heading.setHidden(not show)
                        visible_headings += show
                    visible = title_matches or bool(sentence) or visible_headings > 0
                    section.setHidden(not visible)
                    section.setChildIndicatorPolicy(
                        QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator
                        if visible_headings
                        else QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator
                    )
                    section.setExpanded(
                        visible_headings > 0
                        and (filtering or section.data(0, _ADDRESS) not in self._collapsed_sections)
                    )
                    visible_sections += visible
                chapter.setHidden(visible_sections == 0)
                chapter.setExpanded(
                    bool(visible_sections) if filtering else title in self._expanded
                )
                count += visible_sections
        self.match_count_changed.emit(count)

    def _remember_expansion(self, item: QTreeWidgetItem) -> None:
        if self._terms:
            return
        if item.data(0, _CHAPTER):
            if item.isExpanded():
                self._expanded.add(item.text(0))
            else:
                self._expanded.discard(item.text(0))
        elif item is self._reading_section:
            address = item.data(0, _ADDRESS)
            if item.isExpanded():
                self._collapsed_sections.discard(address)
            else:
                self._collapsed_sections.add(address)

    def _activate(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        if item.data(0, _CHAPTER):
            item.setExpanded(not item.isExpanded())
        else:
            address = item.data(0, _ADDRESS)
            if isinstance(address, str):
                self.open_requested.emit(address)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        item = self.currentItem()
        if item is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._activate(item)
        else:
            super().keyPressEvent(event)

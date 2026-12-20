"""Keyboard-operable related links at the end of a guide section."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QResizeEvent, QTransform
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_model import DocRelated, RelatedSection
from beatneat.ui.documentation_related import SETTINGS
from beatneat.ui.documentation_rendering import FlowLayout, navigation_icon
from beatneat.ui.related_settings_widgets import RelatedSettings


class _ElidedLabel(QLabel):
    def __init__(self, text: str, name: str) -> None:
        self._full_text = text
        super().__init__(text)
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def _update_text(self) -> None:
        self.setText(
            self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideRight, self.width()
            )
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_text()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._update_text()


def _open_button(
    name: str, title: str, target: str, open_section: Callable[[str], None]
) -> QPushButton:
    button = QPushButton(title.replace("&", "&&"))
    button.setObjectName(name)
    # Qt centres a button icon over the child labels on cards and page links.
    button.setProperty("actionIcon", NO_ACTION_ICON)
    button.setProperty("sectionId", target)
    button.setMinimumHeight(28)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda _checked=False: open_section(target))
    return button


def _card(destination: RelatedSection, open_section: Callable[[str], None]) -> QPushButton:
    button = _open_button("documentationRelatedCard", "", destination.section_id, open_section)
    button.setAccessibleName(destination.title)
    button.setAccessibleDescription(destination.summary)
    button.setToolTip(destination.summary)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    row = QHBoxLayout(button)
    row.setContentsMargins(10, 7, 10, 7)
    row.setSpacing(8)
    tile = QLabel()
    tile.setObjectName("documentationRelatedIcon")
    tile.setFixedSize(30, 30)
    tile.setPixmap(navigation_icon(destination.icon_name).pixmap(QSize(20, 20)))
    tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(tile)

    title = _ElidedLabel(destination.title, "documentationRelatedTitle")
    summary = _ElidedLabel(destination.summary, "documentationRelatedSummary")
    labels = QVBoxLayout()
    labels.setSpacing(1)
    labels.addWidget(title)
    labels.addWidget(summary)
    row.addLayout(labels, 1)
    arrow = QLabel()
    arrow.setFixedWidth(12)
    arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
    down = navigation_icon("chevron-down").pixmap(QSize(16, 12))
    arrow.setPixmap(
        down.transformed(QTransform().rotate(-90), Qt.TransformationMode.SmoothTransformation)
    )
    row.addWidget(arrow)
    for child in (tile, title, summary, arrow):
        child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    button.setMinimumHeight(max(46, row.minimumSize().height()))
    return button


class _Groups(QWidget):
    """Pack only non-empty groups, preserving their order when the column narrows."""

    def __init__(self, groups: list[QWidget], settings: QWidget | None = None) -> None:
        super().__init__()
        self.setObjectName("documentationRelatedGroups")
        self._groups = groups
        self._settings = settings
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(12)
        self._columns = 0
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        self._arrange(1)

    def _arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for index, group in enumerate(self._groups):
            self._grid.removeWidget(group)
            row, column = divmod(index, columns)
            self._grid.addWidget(group, row, column, Qt.AlignmentFlag.AlignTop)
        if self._settings is not None:
            self._grid.removeWidget(self._settings)
            start = (len(self._groups) + columns - 1) // columns
            self._grid.addWidget(self._settings, start, 0, 1, columns)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, int(columns == 2))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _follow_width(self) -> None:
        minimums = [0, 0]
        for index, group in enumerate(self._groups):
            column = index % 2
            minimums[column] = max(
                minimums[column], group.minimumWidth(), group.minimumSizeHint().width()
            )
        spacing = self._grid.horizontalSpacing() if len(self._groups) > 1 else 0
        wide = max(540, sum(minimums) + spacing)
        self._arrange(2 if self.width() >= wide else 1)


def _group(title: str) -> tuple[QWidget, QVBoxLayout]:
    group = QWidget()
    layout = QVBoxLayout(group)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(title)
    label.setObjectName("documentationRelatedGroupTitle")
    layout.addWidget(label)
    return group, layout


class _PageTitle(_ElidedLabel):
    """Size the page link from its full, styled title even while the row is narrow."""

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() in (QEvent.Type.Polish, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            button = self.parentWidget()
            if isinstance(button, QPushButton):
                button.setMaximumWidth(self.fontMetrics().horizontalAdvance(self._full_text) + 32)
        return handled


def _page_button(
    name: str, title: str, destination: RelatedSection, open_section: Callable[[str], None]
) -> QPushButton:
    button = _open_button(name, "", destination.section_id, open_section)
    button.setAccessibleName(title)
    button.setAccessibleDescription(destination.title)
    button.setToolTip(destination.title)
    button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    layout = QHBoxLayout(button)
    layout.setContentsMargins(10, 4, 10, 4)
    label = _PageTitle(title, f"{name}Title")
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    layout.addWidget(label)
    return button


def related_widget(
    block: DocRelated,
    open_section: Callable[[str], None],
    *,
    settings: UserSettings | None = None,
    open_link: Callable[[str], None] | None = None,
) -> QWidget:
    widget = QFrame()
    widget.setObjectName("documentationRelated")
    widget.setProperty("sectionId", block.section_id)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 14, 0, 2)
    layout.setSpacing(12)
    heading = QLabel("Where to go from here")
    heading.setObjectName("documentationHeading")
    heading.setWordWrap(True)
    layout.addWidget(heading)

    groups = []
    settings_cards: tuple[RelatedSection, ...] = ()
    for title, links in block.groups:
        if (
            title == SETTINGS
            and block.settings_links
            and settings is not None
            and open_link is not None
        ):
            settings_cards = links
            continue
        group, entries = _group(title)
        for link in links:
            entries.addWidget(_card(link, open_section))
        groups.append(group)
    if block.words:
        group, entries = _group("Words used here")
        chips = QWidget()
        flow = FlowLayout(chips, spacing=6, fit_width=True)
        for word, anchor in block.words:
            chip = _open_button("documentationRelatedWord", word, anchor, open_section)
            chip.setToolTip(f"Look up {word} in the glossary.")
            flow.addWidget(chip)
        entries.addWidget(chips)
        groups.append(group)
    settings_group = None
    if block.settings_links and settings is not None and open_link is not None:
        settings_group, entries = _group(SETTINGS)
        entries.addWidget(
            RelatedSettings(
                block.section_id,
                block.settings_links,
                settings,
                lambda item: open_link(item.link.href),
                direct=True,
            )
        )
        for link in settings_cards:
            entries.addWidget(_card(link, open_section))
    layout.addWidget(_Groups(groups, settings_group))

    controls = QHBoxLayout()
    if block.previous:
        previous = _page_button(
            "documentationRelatedPrevious",
            "\u2039 Previous section",
            block.previous,
            open_section,
        )
        controls.addWidget(previous, 1)
    controls.addStretch()
    if block.following:
        following = _page_button(
            "documentationRelatedNext",
            f"Next: {block.following.title} \u203a",
            block.following,
            open_section,
        )
        following.setProperty("kind", "primary")
        controls.addWidget(following, 1)
    layout.addLayout(controls)
    return widget

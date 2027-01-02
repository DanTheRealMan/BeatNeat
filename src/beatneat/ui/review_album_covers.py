"""Review's album page. Selecting a tile only updates the preview."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.review_album_covers import songs_by_path
from beatneat.automation.standing_decision_contract import MAX_STANDING_BATCH
from beatneat.config import UserSettings
from beatneat.ui import messages_review as words
from beatneat.ui import review_messages as shared
from beatneat.ui.action_icons import action_icon
from beatneat.ui.cover_chooser import CoverChooser
from beatneat.ui.cover_views import dimensions
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.page_parts import show_part
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


def _label(name: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    return label


def _button(text: str, kind: str = "quiet") -> QPushButton:
    button = QPushButton(text)
    button.setProperty("kind", kind)
    button.setProperty("actionIcon", "none")
    button.setAccessibleName(text)
    button.setMinimumHeight(36)
    return button


class _SongGroups(QTreeWidget):
    """Separate the cover headings, leaving the songs within each group together."""

    def drawRow(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        super().drawRow(painter, option, index)
        if not index.parent().isValid():
            rect = option.rect
            painter.fillRect(
                0, rect.top(), self.viewport().width(), 1, QColor(theme_tokens(self)["line"])
            )


class AlbumCoverView(QWidget):
    navigate = Signal(int)
    decide = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None,
        *,
        service: Callable[[], AutomationService],
        settings: UserSettings,
    ) -> None:
        super().__init__(parent)
        self.album: dict[str, Any] = {}
        self.search_path: Path | None = None
        self._held: tuple[object, ...] | None = None
        self._keep_paths: tuple[str, ...] = ()
        self._ready = False
        self.setAccessibleName(words.ALBUM_WHICH())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(12)
        self.back = _button("\u2039  " + words.ALBUM_BACK())
        self.back.setObjectName("albumCoverBack")
        self.title = _label("albumCoverTitle")
        self.detail = _label("albumCoverDetail")
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.position = _label("albumCoverPosition")
        self.previous = _button("\u2039")
        self.next = _button("\u203a")
        for button, label, step in (
            (self.previous, words.ALBUM_PREVIOUS(), -1),
            (self.next, words.ALBUM_NEXT(), 1),
        ):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setFixedWidth(36)
            button.clicked.connect(lambda checked=False, delta=step: self.navigate.emit(delta))
        for part in (self.back, self.title, self.detail, self.position, self.previous, self.next):
            header.addWidget(part, 1 if part is self.detail else 0)
        layout.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(10)
        self.left = QFrame()
        self.left.setObjectName("albumCoverSongs")
        self.left.setFixedWidth(262)
        left = QVBoxLayout(self.left)
        left.setContentsMargins(1, 1, 1, 1)
        left.setSpacing(0)
        heading = _label("albumCoverHeading")
        heading.setText(words.ALBUM_WHICH())
        heading.setWordWrap(True)
        heading.setMinimumHeight(48)
        left.addWidget(heading)
        self.songs = _SongGroups()
        self.songs.setHeaderHidden(True)
        self.songs.setAccessibleName(words.ALBUM_WHICH())
        self.songs.setIconSize(QSize(34, 34))
        self.songs.setRootIsDecorated(False)
        self.songs.setItemsExpandable(False)
        self.songs.setIndentation(12)
        self.songs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left.addWidget(self.songs)
        body.addWidget(self.left)
        self.chooser = CoverChooser(self, service=service, settings=settings)
        side = self.chooser.side.widget()
        if side is not None and (panel := side.layout()) is not None:
            panel.setSpacing(5)
        self.chooser.changed.connect(self._update)
        self.chooser._pictures.ready.connect(self._icons)
        body.addWidget(self.chooser, 1)
        layout.addLayout(body, 1)

        self.bar = QFrame()
        self.bar.setObjectName("albumCoverBar")
        row = WrappingRowLayout(self.bar)
        row.setContentsMargins(14, 9, 12, 9)
        row.setSpacing(8)
        caption = QWidget()
        caption.setObjectName("albumCoverCaption")
        lines = QVBoxLayout(caption)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        self.scope = _label("albumCoverScope")
        self.scope.setText(words.REVIEW_ALBUM_SCOPE())
        self.scope.setWordWrap(True)
        caption.setMinimumWidth(
            min(295, max(237, self.scope.fontMetrics().horizontalAdvance(self.scope.text()) + 10))
        )
        self.note = _label("albumCoverNote")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.note.setWordWrap(True)
        lines.addWidget(self.scope)
        lines.addWidget(self.note)
        row.addWidget(caption)
        row.let_shrink(caption)
        row.addStretch(1)
        self.use = _button(words.ALBUM_USE(), "primary")
        self.keep = _button(words.ALBUM_KEEP())
        self.skip = _button("→  " + shared.SKIP())
        self.skip.clicked.connect(lambda: self.navigate.emit(1))
        self.use.setObjectName("albumCoverUse")
        for secondary in (self.previous, self.next, self.keep, self.skip):
            secondary.setObjectName("albumCoverSecondary")
        for action in (self.use, self.keep, self.skip):
            row.addWidget(action)
        self.use.pressed.connect(self._press)
        self.keep.pressed.connect(self._press)
        self.use.clicked.connect(lambda: self._release(False))
        self.keep.clicked.connect(lambda: self._release(True))
        layout.addWidget(self.bar)
        self.clear_album()

    def _selection(self) -> tuple[object, ...]:
        return id(self.album), self.chooser.choice, self.chooser.target_paths(), self._keep_paths

    def _press(self) -> None:
        self._held = self._selection()

    def _release(self, keep: bool) -> None:
        held, self._held = self._held, None
        if held != self._selection():
            self.note.setText(words.ALBUM_CHANGED())
            return
        self.decide.emit(keep)

    def clear_album(self) -> None:
        self._ready = False
        self._held = None
        self.album = {}
        self._keep_paths = ()
        self.search_path = None
        self.title.clear()
        self.detail.clear()
        self.songs.clear()
        self.chooser.set_album({}, {})
        self.chooser.setEnabled(False)
        self.note.setText(shared.CHOOSER_CHECKING())

    def display(
        self,
        album: dict[str, Any],
        pictures: dict[str, bytes],
        *,
        tracks: dict[int, int | None] | None = None,
        year: int | None = None,
    ) -> None:
        self._numbers = tracks or {}
        self.clear_album()
        self.title.setText(album["album"])
        self.title.setToolTip(album["album"])
        if album["tracks"] > MAX_STANDING_BATCH:
            self.note.setText(words.ALBUM_LIMIT())
            return
        self.album = album
        songs = songs_by_path(album)
        self._keep_paths = tuple(
            path for path, s in songs.items() if not s.get("kept") and not s.get("reviewed")
        )
        self.search_path = next((Path(p) for p in songs), None)
        self.detail.setText(
            " · ".join(
                str(i)
                for i in (album.get("album_artist"), year, words.ALBUM_SONGS(n=len(songs)))
                if i
            )
        )
        self.detail.setToolTip(self.detail.text())
        self.chooser.set_album(album, pictures, path=self.search_path)
        self.chooser.setEnabled(True)
        self._ready = album["complete"] and all(c.data for c in self.chooser.choices)
        for c in self.chooser.choices:
            label = shared.CHOOSER_ON(n=len(c.songs)) + "\n" + dimensions(c.width, c.height)
            if any(s.get("kept") for s in c.songs):
                label += " · " + shared.CHOOSER_KEPT()
            self._group(label, c.songs)
        for checked in (True, False):
            missing = [
                s for s in album["without_picture"] if (s["status"] == "no_picture") == checked
            ]
            if missing:
                self._group(words.ALBUM_NONE() if checked else words.ALBUM_UNCHECKED(), missing)
        self.songs.expandAll()
        self._icons()
        self._update()

    def _group(self, title: str, songs: Any) -> None:
        group = QTreeWidgetItem(self.songs, [title])
        group.setSizeHint(0, QSize(0, 51))
        group.setToolTip(0, title)
        c = theme_tokens(self)
        font = self.songs.font()
        font.setWeight(QFont.Weight.DemiBold)
        group.setFont(0, font)
        group.setBackground(0, QColor(c["raised"]))
        for song in songs:
            name = song.get("title") or Path(song["path"]).stem
            number = self._numbers.get(song.get("record_id", 0))
            text = f"{number}   {name}" if number else name
            item = QTreeWidgetItem(group, [text])
            item.setToolTip(0, text)
            item.setSizeHint(0, QSize(0, 28))

    def _icons(self) -> None:
        for index, choice in enumerate(self.chooser._album_choices):
            item = self.songs.topLevelItem(index)
            if item is not None and (picture := self.chooser.pixmap(choice, 34)):
                item.setIcon(0, QIcon(picture))

    def _update(self) -> None:
        selected = self.chooser.choice
        store_off = bool(
            selected
            and selected.source in ("album", "store")
            and not self.chooser.settings.full_auto_reviewed_cover_store
        )
        self.use.setEnabled(
            self._ready
            and not store_off
            and 0 < len(self.chooser.target_paths()) <= MAX_STANDING_BATCH
        )
        self.keep.setEnabled(self._ready and 0 < len(self._keep_paths) <= MAX_STANDING_BATCH)
        self.note.setText(
            words.ALBUM_INCOMPLETE()
            if not self._ready
            else words.ALBUM_NO_STORE()
            if store_off
            else words.ALBUM_EXISTING()
            if any(s["reviewed"] for s in songs_by_path(self.album).values())
            else words.ALBUM_PROMISE()
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        show_part(self.left, self.width() >= 1150)
        self.title.setMaximumWidth(max(110, self.width() // 3))
        show_part(self.position, self.width() >= 680)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.apply_theme()

    def apply_theme(self) -> None:
        c = theme_tokens(self)
        self.use.setIcon(action_icon("approve", size=16, color=QColor(c["accent_ink"])))
        self.setStyleSheet(f"""
            QFrame#albumCoverSongs, QFrame#albumCoverBar {{
                border:1px solid {c["line"]};border-radius:10px;background:{c["surface"]}; }}
            QFrame#albumCoverBar {{background:{c["raised"]};}}
            QWidget#albumCoverCaption, QFrame#albumCoverBar QLabel,
            QLabel#albumCoverHeading {{background:transparent;}}
            QPushButton#albumCoverSecondary {{border:1px solid {c["line_strong"]};
                min-height:34px;font-size:13px;color:{c["text"]};background:transparent;
                padding:0 10px;}}
            QPushButton#albumCoverSecondary:hover {{background:{c["raised2"]};}}
            QPushButton#albumCoverSecondary:disabled {{color:{c["text2"]};}}
            QPushButton#albumCoverSecondary:focus {{border:2px solid {c["accent"]};}}
            QTreeWidget {{border:none;background:transparent;font-size:13px;}}
            QTreeWidget::item {{padding:0 12px; border:none;}}
            QLabel#albumCoverHeading {{font-size:16px;font-weight:600;padding:0 14px;}}
            QLabel#albumCoverTitle {{font-size:24px;font-weight:600;}}
            QLabel#albumCoverScope {{font-size:13px;font-weight:600;}}
            QLabel#albumCoverDetail,QLabel#albumCoverPosition {{font-size:13px;color:{c["text2"]};}}
            QLabel#albumCoverNote {{font-size:11px;color:{c["text2"]};}}
            QPushButton#albumCoverBack {{border:none;color:{c["accent"]};
                background:transparent;padding:0;font-weight:600;}}
            QPushButton#albumCoverUse {{background:{c["accent"]};
                color:{c["accent_ink"]};font-weight:600;}}
            QPushButton#albumCoverUse:disabled {{background:{c["line"]};color:{c["text2"]};}}
        """)
        self.chooser.apply_theme()

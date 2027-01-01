"""The right side of the Arrange view: one playlist with its picture, numbers and songs, or
several playlists with one row each (0.9.11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_contract import SpreadBy
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_model import (
    ALL,
    ARTIST,
    BESIDE,
    COLUMN_AFTER,
    COLUMN_ARTIST,
    COLUMN_GROUP,
    COLUMN_KEEP,
    COLUMN_NOW,
    COLUMN_SONG,
    KEPT,
    LEAVE,
    ReadPlaylist,
    ShownPlaylist,
    SongsModel,
    TickTable,
    change_words,
    notice_text,
    song_name,
)
from beatneat.ui.playlist_builder_parts import note
from beatneat.ui.playlist_picker import words_over
from beatneat.ui.playlist_picture import PictureLegend, PlaylistPictureView, group_icons
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_chips import CountChip, CountChips

_FIT: Final = TableFit(
    elastic={COLUMN_SONG: 12.0, COLUMN_ARTIST: 10.0, COLUMN_GROUP: 8.0},
    compact={COLUMN_AFTER: "10,000", COLUMN_NOW: "10,000", COLUMN_KEEP: "✓"},
    weights={COLUMN_SONG: 3.0, COLUMN_ARTIST: 2.0, COLUMN_GROUP: 1.0},
)


def song_line(entry: Mapping[str, Any]) -> str:
    artist = str(entry.get("artist") or "")
    return f"{song_name(entry)} · {artist}" if artist else song_name(entry)


class Figures(QWidget):
    """A few numbers side by side, each over what it counts."""

    MOST = 4

    def __init__(self) -> None:
        super().__init__()
        grid = self._grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(0)
        self.values: list[QLabel] = []
        self.captions: list[QLabel] = []
        for column in range(self.MOST):
            value, caption = QLabel(), note()
            value.setProperty("typeStyle", "title")
            value.setTextFormat(Qt.TextFormat.PlainText)
            grid.addWidget(value, 0, column, Qt.AlignmentFlag.AlignBaseline)
            grid.addWidget(caption, 1, column, Qt.AlignmentFlag.AlignTop)
            self.values.append(value)
            self.captions.append(caption)

    def show_figures(self, figures: Sequence[tuple[str, str]]) -> None:
        for column, (value, caption) in enumerate(zip(self.values, self.captions, strict=True)):
            there = column < len(figures)
            self._grid.setColumnStretch(column, int(there))
            value.setVisible(there)
            caption.setVisible(there)
            if there:
                value.setText(figures[column][0])
                caption.setText(figures[column][1])
                value.setAccessibleName(" ".join(figures[column]))

    @property
    def texts(self) -> list[tuple[str, str]]:
        return [
            (value.text(), caption.text())
            for value, caption in zip(self.values, self.captions, strict=True)
            if not value.isHidden()
        ]


def _change(before: int, after: int, *, arranged: bool) -> str:
    if not arranged:
        return display_number(before)
    return words.LISTS_FIGURE_CHANGE(before=display_number(before), after=display_number(after))


class OnePlaylist(QWidget):
    """The picture, what the new order reaches, and every song with its tick."""

    kept = Signal(str, bool)

    def __init__(self, factory: SessionFactory | None = None) -> None:
        super().__init__()
        self.setObjectName("onePlaylist")
        self.item: ShownPlaylist | None = None
        self._after = False
        self._field: SpreadBy = ARTIST
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self.card = QFrame()
        self.card.setObjectName("toolPageWhy")
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.setSpacing(8)
        self.picture = PlaylistPictureView()
        self.picture.describe = self._describe
        inside.addWidget(self.picture)
        self.bars_note = note()
        inside.addWidget(self.bars_note)
        self.legend = PictureLegend()
        inside.addWidget(self.legend)
        self.figures = Figures()
        inside.addWidget(self.figures)
        self.facts = note()
        inside.addWidget(self.facts)
        column.addWidget(self.card)
        self.chips = CountChips(
            (
                CountChip(ALL, words.LISTS_SHOW_ALL()),
                CountChip(LEAVE, words.LISTS_SHOW_LEAVE()),
                CountChip(BESIDE, words.LISTS_SHOW_BESIDE()),
                CountChip(KEPT, words.LISTS_SHOW_KEPT()),
            )
        )
        column.addWidget(self.chips)
        self.table = TickTable(words.LISTS_SONGS_LIST(), COLUMN_KEEP)
        self.table.setObjectName("playlistSongs")
        self.songs = SongsModel(self.table)
        self.table.setModel(self.songs)
        self.table.setMinimumHeight(240)
        fit_table(self.table, _FIT)
        remember_table_layout(self.table, factory, "playlist-songs")
        column.addWidget(self.table, 1)
        self.empty = words_over(self.table)
        self.empty.setText(words.LISTS_SHOW_NONE())
        self.chips.chosen.connect(self._show_kind)
        self.songs.kept.connect(self.kept)

    def set_locked(self, locked: bool) -> None:
        self.songs.locked = locked

    def show_item(self, item: ShownPlaylist, field: SpreadBy, *, after: bool) -> None:
        """``after=False``: no switch is on, so there is only the playlist as it is."""

        self.item, self._after, self._field = item, after, field
        artist = field == ARTIST
        beside = words.LISTS_LEGEND_BESIDE_ARTIST if artist else words.LISTS_LEGEND_BESIDE_OTHER
        self.picture.set_picture(item.picture, after=after)
        self.legend.set_picture(item.picture, after=after, beside=beside())
        self._show_figures(item, artist=artist, after=after)
        self._show_facts(item, artist=artist)
        self._show_bars_note()
        kind = self.chips.value()
        keep = self.table.currentIndex()
        place = self.songs.rows[keep.row()].place if keep.isValid() else None
        column = keep.column()
        self.songs.icons = group_icons(self)
        self.songs.show_songs(item, field, kind)
        counts = self.songs.counts
        self.chips.set_counts(counts)
        for value in (LEAVE, BESIDE, KEPT):
            self.chips.buttons[value].setVisible(bool(counts[value]) or value == kind)
        self.table.setColumnHidden(COLUMN_GROUP, artist)
        self.table.setColumnHidden(COLUMN_AFTER, not after)
        self._show_empty()
        # The focus stays on its song: a tick must not throw the person back to the top.
        if place is not None:
            for row, song in enumerate(self.songs.rows):
                if song.place == place:
                    self.table.setCurrentIndex(self.songs.index(row, column))
                    break

    def _show_figures(self, item: ShownPlaylist, *, artist: bool, after: bool) -> None:
        now, then, figures = item.before, item.after, []
        if now.between is not None and then.between is not None:
            apart = words.LISTS_FIGURE_APART_ARTIST if artist else words.LISTS_FIGURE_APART_OTHER
            figures.append((_change(now.between, then.between, arranged=after), apart()))
        beside = words.LISTS_FIGURE_BESIDE_ARTIST if artist else words.LISTS_FIGURE_BESIDE_OTHER
        figures.append((_change(now.side_by_side, then.side_by_side, arranged=after), beside()))
        if after:
            figures.append((display_number(item.moved), words.LISTS_FIGURE_MOVES()))
            if item.leaves:
                figures.append((display_number(item.leaves), words.LISTS_FIGURE_LEAVES()))
        self.figures.show_figures(figures)

    def _show_facts(self, item: ShownPlaylist, *, artist: bool) -> None:
        playlist = item.playlist
        lines = item.moved_pins
        if playlist.unknown:
            unknown = words.LISTS_UNKNOWN_ARTIST if artist else words.LISTS_UNKNOWN_OTHER
            lines.append(unknown(n=playlist.unknown))
        if playlist.outside:
            lines.append(words.LISTS_OUTSIDE(n=playlist.outside))
        lines += [notice_text(notice) for notice in playlist.document.get("notes") or ()]
        self.facts.setText("\n".join(lines))
        self.facts.setVisible(bool(lines))

    def _show_bars_note(self) -> None:
        per_bar = self.picture.per_bar
        self.bars_note.setVisible(per_bar > 1)
        self.bars_note.setText(words.LISTS_PICTURE_BARS(n=per_bar) if per_bar > 1 else "")

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.item is not None:
            self._show_bars_note()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange} and self.item:
            self.songs.icons = group_icons(self)
            self.table.viewport().update()

    def _show_kind(self, kind: str) -> None:
        self.songs.show_kind(kind)
        self._show_empty()

    def _show_empty(self) -> None:
        self.empty.setVisible(not self.songs.rows)

    def _describe(self, after: bool, place: int) -> str:
        if self.item is None:
            return ""
        entries = self.item.playlist.entries
        entry = entries[self.item.arranged.order[place] if after else place]
        return f"{display_number(place + 1)}. {song_line(entry)}"


class _Row(QFrame):
    opened = Signal(str)

    def __init__(self, playlist: ReadPlaylist) -> None:
        super().__init__()
        self.setObjectName("toolPageWhy")
        self.ref = playlist.ref
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(14, 10, 14, 10)
        self._grid.setHorizontalSpacing(16)
        self._names = QWidget()
        self._names.setObjectName("toolPageWhyBody")  # it has no background of its own
        names = QVBoxLayout(self._names)
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(2)
        self.name = QLabel(playlist.name)
        self.name.setProperty("typeStyle", "bodyStrong")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setWordWrap(True)
        self.about = note()
        names.addWidget(self.name)
        names.addWidget(self.about)
        self.picture = PlaylistPictureView(small=True)
        self.open_button = QPushButton(words.LISTS_OPEN())
        self.open_button.setProperty("actionIcon", "none")
        self.open_button.setAccessibleName(words.LISTS_OPEN_NAMED(name=playlist.name))
        self.open_button.clicked.connect(lambda _checked=False: self.opened.emit(self.ref))
        self._wide: bool | None = None
        self._place(wide=True)

    def show_item(self, item: ShownPlaylist, *, after: bool) -> None:
        blocked = item.playlist.blocked
        # What stays as it is has no other order here.
        self.picture.set_picture(item.picture, after=after and blocked is None)
        self.picture.setAccessibleName(f"{item.playlist.name}: {words.LISTS_PICTURE()}")
        self.picture.setVisible(bool(item.playlist.entries))
        if blocked is not None:
            self.about.setText(notice_text(blocked))
            return
        parts = [words.PLEX_PLAYLISTS_SONGS(n=len(item.playlist.entries))]
        if after:
            parts.append(change_words([item]))
        self.about.setText(". ".join(parts))

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._place(wide=event.size().width() >= 78 * self.fontMetrics().averageCharWidth())
        super().resizeEvent(event)

    def _place(self, *, wide: bool) -> None:
        if wide == self._wide:
            return
        self._wide = wide
        for part in (self._names, self.picture, self.open_button):
            self._grid.removeWidget(part)
        middle = Qt.AlignmentFlag.AlignVCenter
        self._grid.addWidget(self._names, 0, 0, middle)
        self._grid.addWidget(self.open_button, 0, 2, middle)
        self._grid.addWidget(self.picture, *((0, 1) if wide else (1, 0, 1, 3)))
        self._grid.setColumnStretch(0, 2 if wide else 1)
        self._grid.setColumnStretch(1, 5 if wide else 0)


class ManyPlaylists(QWidget):
    """The same switches for several playlists: a row for each, with a way into it."""

    opened = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("manyPlaylists")
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(8)
        self._column.addStretch(1)
        self.rows: dict[str, _Row] = {}

    def show_items(self, items: Sequence[ShownPlaylist], *, after: bool) -> None:
        if list(self.rows) != [item.playlist.ref for item in items]:
            for row in self.rows.values():
                row.hide()
                self._column.removeWidget(row)
                row.deleteLater()
            self.rows = {}
            for item in items:
                row = _Row(item.playlist)
                row.opened.connect(self.opened)
                self._column.insertWidget(self._column.count() - 1, row)
                self.rows[item.playlist.ref] = row
        for item in items:
            self.rows[item.playlist.ref].show_item(item, after=after)


__all__ = ["ManyPlaylists", "OnePlaylist", "song_line"]

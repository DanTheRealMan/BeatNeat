"""Paste a track list and Copy album details (0.9.8): two Library dialogs for albums that no
database knows (bootlegs, private pressings, rare releases).

Both live in Library's Tags and names group and in the right-click menu, beside Edit tags and
Fill release details: they act on the Library selection, as the tag editor does, and they write
through its preview and transaction. The tag editor's own dialog edits fields one action at a
time; these two each take one album-shaped job and keep their own short window.

* **Paste a track list** (``TrackListDialog``): the person pastes the list. The dialog reads it
  as it is typed (``domain/track_list.py``, no service call) and shows which line goes with each
  song, how it was paired (or why not) and both lengths; a song's line can be changed or set to
  "No line".
  Preview sends the parsed entries and every shown pair to ``library.tags.track_list.preview``,
  so what is shown is what is previewed. The write confirmation lists every old and new value;
  ``library.tags.apply`` writes them with one Undo.
* **Copy album details** (``AlbumDetailsDialog``): the person picks the song to copy from among
  the selected songs and ticks fields (each shows that song's value). The other selected songs
  receive them through ``library.tags.album_details.preview`` and ``.execute``; the confirmation
  lists every old and new value, the cover as its size.

Every service call runs on a worker (``TaskRunner``); the confirmation is spent on the service
that made the preview.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from pydantic import ValidationError
from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.album_details import ALBUM_DETAIL_FIELDS, DEFAULT_ALBUM_DETAIL_FIELDS
from beatneat.domain.track_list import (
    TRACK_LIST_FIELDS,
    AlbumFieldValues,
    ParsedTrackList,
    TrackListEntry,
    TrackListPair,
    TrackListSong,
    match_track_list,
    parse_track_list,
    positions,
    song_disc,
)
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.local_choices import SearchCombo
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.tool_server_service import ToolService

type Document = dict[str, Any]
type Confirm = Callable[[QWidget, WriteConfirmationSpec], bool]
type Blocker = Callable[[Sequence[Path]], str | None]

TRACK_LIST_PREVIEW: Final = "library.tags.track_list.preview"
TAG_APPLY: Final = "library.tags.apply"
DETAILS_PREVIEW: Final = "library.tags.album_details.preview"
DETAILS_EXECUTE: Final = "library.tags.album_details.execute"
_PARSE_DELAY_MS: Final = 200

FIELD_WORDS: Final[Mapping[str, Message]] = {
    "title": words.FIELD_TITLE,
    "artist": words.PASTE_LIST_ARTIST,
    "track_number": words.PASTE_LIST_TRACK_NUMBER,
    "track_total": words.PASTE_LIST_TRACK_TOTAL,
    "album": words.FIELD_ALBUM,
    "album_artist": words.FIELD_ALBUM_ARTIST,
    "date": words.PASTE_LIST_DATE,
    "genre": words.FIELD_GENRE,
    "publisher": words.COPY_DETAILS_LABEL,
    "disc_number": words.FIELD_DISC,
    "disc_total": words.PASTE_LIST_DISCS,
    "cover": words.COPY_DETAILS_COVER,
}
HOW_WORDS: Final[Mapping[str, Message]] = {
    "chosen": words.PASTE_LIST_BY_CHOICE,
    "title": words.PASTE_LIST_BY_TITLE,
    "file_name": words.PASTE_LIST_BY_FILE,
    "track_number": words.PASTE_LIST_BY_NUMBER,
    "length": words.PASTE_LIST_BY_LENGTH,
    "file_order": words.PASTE_LIST_BY_ORDER,
}


def field_label(field: str) -> str:
    message = FIELD_WORDS.get(field)
    return message() if message is not None else field


def _value(values: Sequence[str]) -> str | None:
    return "; ".join(values) or None


def _clock(seconds: float | int | None) -> str:
    if seconds is None:
        return ""
    whole = round(float(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _refusal(result: Document) -> str:
    rows = [*result.get("refusals", ()), *((result.get("cover") or {}).get("refusals", ()))]
    return "\n".join(f"{Path(str(row['path'])).name}: {row['reason']}" for row in rows[:5])


def song_names(paths: Sequence[str | Path]) -> dict[str, str]:
    """Each file's name, with its folder when two files share a name (CD1\\01.mp3)."""

    found = [Path(str(path)) for path in paths]
    counts: dict[str, int] = {}
    for path in found:
        counts[path.name.casefold()] = counts.get(path.name.casefold(), 0) + 1
    return {
        str(path): str(Path(path.parent.name) / path.name)
        if counts[path.name.casefold()] > 1
        else path.name
        for path in found
    }


def tag_rows(result: Document, names: Mapping[str, str] | None = None) -> list[ChangeRow]:
    """Every previewed tag change: old (struck through) and new."""

    items = result.get("items", ())
    shown = dict(names or {}) or song_names([str(item["path"]) for item in items])
    return [
        ChangeRow(
            shown.get(str(Path(str(item["path"]))), Path(str(item["path"])).name),
            field_label(str(change["field"])),
            _value(change["before"]),
            _value(change["after"]),
            str(item["path"]),
        )
        for item in items
        for change in item.get("changes", ())
    ]


def line_label(entry: TrackListEntry, number: int) -> str:
    """A line as the pairing table lists it: its disc and number, artist and title."""

    position = f"{entry.disc}-{number:02d}" if entry.disc is not None else str(number)
    text = f"{entry.artist} \u2013 {entry.title}" if entry.artist else entry.title
    return f"{position}. {text}"


class _ServiceDialog(QDialog):
    """One worker call at a time; the apply goes to the service that made the preview."""

    changed = Signal(object)

    def __init__(
        self,
        factory: Callable[[], ToolService],
        *,
        confirm: Confirm,
        write_blocker: Blocker,
        parent: QWidget | None,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._service: ToolService | None = None
        self._confirm = confirm
        self._blocker = write_blocker
        self._pending_paths: list[Path] = []
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._busy_changed)
        self.status = QLabel(self)
        self.status.setObjectName("albumTextStatus")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_button = QPushButton(words.AUDIO_GAIN_PREVIEW(), self)
        self.preview_button.setObjectName("albumTextPreview")
        self.preview_button.clicked.connect(self._preview)
        self.close_button = QPushButton(words.AUDIO_GAIN_CLOSE(), self)
        self.close_button.setObjectName("albumTextClose")
        self.close_button.clicked.connect(self.reject)

    def _footer(self, layout: QVBoxLayout) -> None:
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.preview_button)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def _call(self, phase: str, operation: str, arguments: Document) -> None:
        saved, factory = self._service, self._factory

        def work(_progress: Progress) -> tuple[ToolService, Document]:
            service = saved or factory()
            if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
                raise ValueError(words.PASTE_LIST_WRITER())
            return service, service.invoke(operation, arguments)

        self._runner.start(phase, work)
        self._refresh()

    @Slot(str, object)
    def _succeeded(self, phase: str, outcome: object) -> None:
        self._service, result = cast("tuple[ToolService, Document]", outcome)
        if phase == "preview":
            self._previewed(result)
        else:
            self._written(result)
        self._refresh()

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        self.status.setText(message)
        self._refresh()

    def _write(self, spec: WriteConfirmationSpec, paths: Sequence[Path], call: Document) -> None:
        if problem := self._blocker(paths):
            self.status.setText(problem)
            return
        if not self._confirm(self, spec):
            return
        if problem := self._blocker(paths):
            self.status.setText(problem)
            return
        operation = str(call.pop("operation"))
        self._call("write", operation, call)

    @Slot(bool)
    def _busy_changed(self, _busy: bool) -> None:
        # A write runs to its end: the window stays open until it reports.
        self.close_button.setEnabled(not self._writing())
        self._refresh()

    def _writing(self) -> bool:
        return self._runner.busy and self._runner.phase == "write"

    def reject(self) -> None:
        if self._writing():
            return
        self._runner.close()
        super().reject()

    def _refresh(self) -> None:
        raise NotImplementedError

    def _preview(self) -> None:
        raise NotImplementedError

    def _previewed(self, result: Document) -> None:
        raise NotImplementedError

    def _written(self, result: Document) -> None:
        raise NotImplementedError


class TrackListDialog(_ServiceDialog):
    """Paste a track list for the selected songs of one album (see the module)."""

    def __init__(
        self,
        songs: Sequence[TrackListSong],
        factory: Callable[[], ToolService],
        *,
        confirm: Confirm = confirm_write,
        write_blocker: Blocker = lambda _paths: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(factory, confirm=confirm, write_blocker=write_blocker, parent=parent)
        self.setObjectName("trackListDialog")
        self.setWindowTitle(words.PASTE_LIST_TITLE())
        self.resize(860, 640)
        self._songs = tuple(songs)
        self._parsed: ParsedTrackList | None = None
        self._pairs: tuple[TrackListPair, ...] = ()
        self._chosen: dict[int, int | None] = {}
        self._artist_choice: bool | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_PARSE_DELAY_MS)
        self._timer.timeout.connect(self._read_text)

        layout = QVBoxLayout(self)
        title = QLabel(words.PASTE_LIST_TITLE(), self)
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        intro = QLabel(words.PASTE_LIST_INTRO(), self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        text_label = QLabel(words.PASTE_LIST_TEXT(), self)
        layout.addWidget(text_label)
        self.text = QPlainTextEdit(self)
        self.text.setObjectName("pasteListText")
        self.text.setAccessibleName(words.PASTE_LIST_TEXT())
        self.text.setTabChangesFocus(True)
        text_label.setBuddy(self.text)
        self.text.textChanged.connect(self._timer.start)
        layout.addWidget(self.text, 2)
        self.artist_first = QCheckBox(words.PASTE_LIST_ARTIST_FIRST(), self)
        self.artist_first.setObjectName("pasteListArtistFirst")
        self.artist_first.clicked.connect(self._artist_clicked)
        layout.addWidget(self.artist_first)

        fields_row = QHBoxLayout()
        fields_row.addWidget(QLabel(words.PASTE_LIST_FROM_LINES(), self))
        self.fields: dict[str, QCheckBox] = {}
        for field in TRACK_LIST_FIELDS:
            box = QCheckBox(field_label(field), self)
            box.setObjectName(f"pasteListField_{field}")
            box.setChecked(True)
            box.toggled.connect(lambda _on: self._refresh())
            self.fields[field] = box
            fields_row.addWidget(box)
        fields_row.addStretch(1)
        layout.addLayout(fields_row)

        layout.addWidget(QLabel(words.PASTE_LIST_ALBUM(), self))
        form = QFormLayout()
        self.album_edits: dict[str, QLineEdit] = {}
        for album_field in ("album", "album_artist", "date", "disc_number", "disc_total"):
            edit = QLineEdit(self)
            edit.setObjectName(f"pasteListAlbum_{album_field}")
            edit.setAccessibleName(field_label(album_field))
            if album_field in {"disc_number", "disc_total"}:
                edit.setValidator(QIntValidator(1, 9999, edit))
                edit.setMaximumWidth(90)
            self.album_edits[album_field] = edit
            form.addRow(field_label(album_field), edit)
        layout.addLayout(form)

        self.counts = QLabel(self)
        self.counts.setObjectName("pasteListCounts")
        layout.addWidget(self.counts)
        self.table = QTableWidget(len(self._songs), 4, self)
        self.table.setObjectName("pasteListPairs")
        self.table.setAccessibleName(words.PASTE_LIST_TITLE())
        self.table.setHorizontalHeaderLabels(
            [
                words.WHY_SONG(),
                words.PASTE_LIST_LINE(),
                words.PASTE_LIST_PAIRED_BY(),
                words.LIBRARY_LENGTH(),
            ]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        explain_cut_titles(header)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lines: list[QComboBox] = []
        self._names = song_names([song.path for song in self._songs])
        for row, song in enumerate(self._songs):
            name = QTableWidgetItem(self._names[str(Path(song.path))])
            name.setToolTip(song.path)
            self.table.setItem(row, 0, name)
            combo = SearchCombo(self.table)
            combo.setObjectName(f"pasteListLine{row}")
            combo.setAccessibleName(self._names[str(Path(song.path))])
            combo.currentIndexChanged.connect(
                lambda _index, key=song.inventory_id, box=combo: self._line_chosen(key, box)
            )
            self.lines.append(combo)
            self.table.setCellWidget(row, 1, combo)
            self.table.setItem(row, 2, QTableWidgetItem())
            self.table.setItem(row, 3, QTableWidgetItem(_clock(song.duration_seconds)))
        layout.addWidget(self.table, 3)
        self._footer(layout)
        self._show_pairs()

    # -- reading and pairing (no service call) --------------------------------------------

    @Slot(bool)
    def _artist_clicked(self, checked: bool) -> None:
        self._artist_choice = checked
        self._read_text()

    @Slot()
    def _read_text(self) -> None:
        self._timer.stop()
        text = self.text.toPlainText()
        self._chosen.clear()
        self._parsed = None
        self.status.clear()
        if text.strip():
            try:
                self._parsed = parse_track_list(text, artist_first=self._artist_choice)
            except ValueError as exc:
                self.status.setText(str(exc))
        if self._parsed is not None:
            with QSignalBlocker(self.artist_first):
                self.artist_first.setChecked(self._parsed.artist_first)
        self._show_pairs()

    def _line_chosen(self, inventory_id: int, combo: QComboBox) -> None:
        if self._parsed is None:
            return
        data = combo.currentData()
        line = None if data is None else int(data)
        if line is not None:
            # The newest choice of a line wins: the song that had it is paired afresh.
            for key in [key for key, chosen in self._chosen.items() if chosen == line]:
                del self._chosen[key]
        self._chosen[inventory_id] = line
        # Free the chosen line from any other song the automatic pairing gave it to.
        try:
            self._show_pairs()
        except ValueError as exc:
            self.status.setText(str(exc))

    def _show_pairs(self) -> None:
        entries = self._parsed.entries if self._parsed is not None else ()
        chosen: dict[int, int | None] = {
            key: line for key, line in self._chosen.items() if line is None
        }
        taken: set[int] = set()
        for key, line in self._chosen.items():
            if line is not None and line not in taken:
                chosen[key] = line
                taken.add(line)
        self._pairs = match_track_list(entries, self._songs, chosen) if entries else ()
        numbers = positions(entries)
        by_song = {pair.inventory_id: pair for pair in self._pairs}
        for row, song in enumerate(self._songs):
            combo = self.lines[row]
            pair = by_song.get(song.inventory_id)
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(words.PASTE_LIST_NO_LINE(), None)
                for line, entry in enumerate(entries, start=1):
                    label = line_label(entry, numbers[line - 1])
                    combo.addItem(label, line)
                    combo.setItemData(line, f"{line} · {label}", SearchCombo.detail_role)
                combo.setCurrentIndex(0 if pair is None or pair.line is None else pair.line)
            how = HOW_WORDS.get(pair.how or "") if pair is not None else None
            cell = self.table.item(row, 2)
            if cell is not None:
                text, tip = "", ""
                if how is not None and pair and pair.line:
                    text = how()
                elif pair is not None and pair.why_unpaired == "numbers_not_by_disc":
                    # A list numbered through the whole album: never paired by number.
                    text = words.PASTE_LIST_NOT_BY_DISC()
                    tip = words.PASTE_LIST_NOT_BY_DISC_TIP(disc=song_disc(song) or 2)
                cell.setText(text)
                cell.setToolTip(tip)
            length = self.table.item(row, 3)
            if length is not None:
                listed = (
                    entries[pair.line - 1].length_seconds
                    if pair is not None and pair.line is not None
                    else None
                )
                file = _clock(song.duration_seconds)
                if listed is None:
                    length.setText(file)
                elif pair is not None and pair.length_differs:
                    length.setText(words.PASTE_LIST_DIFFERS(file=file, listed=_clock(listed)))
                else:
                    length.setText(words.PASTE_LIST_LENGTHS(file=file, listed=_clock(listed)))
        paired = sum(1 for pair in self._pairs if pair.line is not None)
        self.counts.setText(
            words.PASTE_LIST_COUNTS(lines=len(entries), paired=paired, songs=len(self._songs))
            if entries
            else ""
        )
        self._refresh()

    # -- preview and write ----------------------------------------------------------------

    def _refresh(self) -> None:
        busy = self._runner.busy
        paired = any(pair.line is not None for pair in self._pairs)
        chosen = any(box.isChecked() for box in self.fields.values()) or any(
            edit.text().strip() for edit in self.album_edits.values()
        )
        self.preview_button.setEnabled(not busy and paired and chosen)
        self.text.setReadOnly(busy)

    def arguments(self) -> Document:
        """The request this dialog previews: the parsed list and every shown pair."""

        if self._parsed is None:
            raise ValueError(words.PASTE_LIST_EMPTY())
        values: dict[str, Any] = {}
        for field, edit in self.album_edits.items():
            text = edit.displayText().strip()
            if text:
                values[field] = int(text) if field in {"disc_number", "disc_total"} else text
        album = AlbumFieldValues.model_validate(values)
        request: Document = {
            "tracks": [
                {"inventory_id": song.inventory_id, "path": song.path} for song in self._songs
            ],
            "entries": [
                entry.model_dump(mode="json", exclude_none=True) for entry in self._parsed.entries
            ],
            "matches": [
                {"inventory_id": pair.inventory_id, "line": pair.line} for pair in self._pairs
            ],
            "fields": [field for field, box in self.fields.items() if box.isChecked()],
        }
        if album.values():
            request["album_fields"] = album.model_dump(mode="json", exclude_none=True)
        return request

    @Slot()
    def _preview(self) -> None:
        if self._timer.isActive():
            # The text changed since it was last read: read it now, so the preview is the list
            # and the pairs the table shows.
            self._read_text()
        try:
            arguments = self.arguments()
        except (ValueError, ValidationError) as exc:
            self.status.setText(str(exc))
            return
        self.status.clear()
        self._call("preview", TRACK_LIST_PREVIEW, arguments)

    def _previewed(self, result: Document) -> None:
        status = result.get("status")
        if status == "refused":
            self.status.setText(_refusal(result))
            return
        if status != "ready" or not result.get("confirmation_id"):
            self.status.setText(words.PASTE_LIST_NOTHING())
            return
        rows = tag_rows(result)
        paths = [Path(str(item["path"])) for item in result.get("items", ())]
        spec = WriteConfirmationSpec(
            title=words.PASTE_LIST_CONFIRM(n=len(paths)),
            summary=words.PASTE_LIST_SUMMARY(),
            rows=tuple(rows),
            steps=(words.PASTE_LIST_STEPS(),),
            confirm_label=words.PASTE_LIST_WRITE(),
            reversibility=words.PASTE_LIST_UNDO(),
        )
        self._pending_paths = paths
        self._write(
            spec,
            paths,
            {"operation": TAG_APPLY, "confirmation_id": result["confirmation_id"]},
        )

    def _written(self, result: Document) -> None:
        self.status.setText(words.PASTE_LIST_WRITTEN())
        self.changed.emit(tuple(self._pending_paths))


@dataclass(frozen=True, slots=True)
class DetailsSong:
    """What Copy album details shows of one selected song (the Library's record)."""

    inventory_id: int
    path: str
    title: str | None = None
    values: Mapping[str, str] | None = None
    has_cover: bool = False


class AlbumDetailsDialog(_ServiceDialog):
    """Copy album details from one selected song to the others (see the module)."""

    def __init__(
        self,
        songs: Sequence[DetailsSong],
        factory: Callable[[], ToolService],
        *,
        confirm: Confirm = confirm_write,
        write_blocker: Blocker = lambda _paths: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(factory, confirm=confirm, write_blocker=write_blocker, parent=parent)
        self.setObjectName("albumDetailsDialog")
        self.setWindowTitle(words.COPY_DETAILS_TITLE())
        self.resize(640, 520)
        self._songs = tuple(songs)
        layout = QVBoxLayout(self)
        title = QLabel(words.COPY_DETAILS_TITLE(), self)
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        intro = QLabel(words.COPY_DETAILS_INTRO(), self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.source = SearchCombo(self)
        self.source.setObjectName("copyDetailsSource")
        self.source.setAccessibleName(words.COPY_DETAILS_SOURCE())
        for index, song in enumerate(self._songs):
            name = Path(song.path).name
            self.source.addItem(f"{song.title} ({name})" if song.title else name, index)
            self.source.setItemData(
                index, " · ".join(filter(None, (song.title, song.path))), SearchCombo.detail_role
            )
        form.addRow(words.COPY_DETAILS_SOURCE(), self.source)
        layout.addLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        rows = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.fields: dict[str, QCheckBox] = {}
        self.values: dict[str, QLabel] = {}
        for field in ALBUM_DETAIL_FIELDS:
            box = QCheckBox(field_label(field), self)
            box.setObjectName(f"copyDetailsField_{field}")
            box.setChecked(field in DEFAULT_ALBUM_DETAIL_FIELDS)
            box.toggled.connect(lambda _on: self._refresh())
            self.fields[field] = box
            rows.addWidget(box)
            label = self.values[field] = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setIndent(24)
            rows.addWidget(label)
        rows.addStretch(1)
        self.targets = QLabel(self)
        self.targets.setObjectName("copyDetailsTargets")
        layout.addWidget(self.targets)
        self._footer(layout)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.source.setCurrentIndex(self._default_source())
        self._source_changed()

    def _default_source(self) -> int:
        for index, song in enumerate(self._songs):
            if (song.values or {}).get("album"):
                return index
        return 0

    def _source_song(self) -> DetailsSong:
        return self._songs[int(self.source.currentData() or 0)]

    @Slot()
    def _source_changed(self) -> None:
        song = self._source_song()
        values = song.values or {}
        for field, box in self.fields.items():
            value = values.get(field) if field != "cover" else None
            box.setAccessibleDescription(value or "")
            self.values[field].setText(value or "")
            self.values[field].setVisible(bool(value))
        self.targets.setText(words.COPY_DETAILS_TARGETS(n=max(0, len(self._songs) - 1)))
        self.status.clear()
        self._refresh()

    def _refresh(self) -> None:
        ticked = any(box.isChecked() for box in self.fields.values())
        self.preview_button.setEnabled(not self._runner.busy and ticked and len(self._songs) > 1)
        self.source.setEnabled(not self._runner.busy)

    def arguments(self) -> Document:
        source = self._source_song()
        return {
            "source": {"inventory_id": source.inventory_id, "path": source.path},
            "tracks": [
                {"inventory_id": song.inventory_id, "path": song.path}
                for song in self._songs
                if song.inventory_id != source.inventory_id
            ],
            "fields": [field for field, box in self.fields.items() if box.isChecked()],
        }

    @Slot()
    def _preview(self) -> None:
        arguments = self.arguments()
        if not arguments["tracks"]:
            self.status.setText(words.COPY_DETAILS_PICK())
            return
        if not arguments["fields"]:
            self.status.setText(words.COPY_DETAILS_NO_FIELD())
            return
        self.status.clear()
        self._call("preview", DETAILS_PREVIEW, arguments)

    def _previewed(self, result: Document) -> None:
        skipped = [field_label(str(row["field"])) for row in result.get("skipped_fields", ())]
        skipped_text = words.COPY_DETAILS_SKIPPED(fields=", ".join(skipped)) if skipped else ""
        status = result.get("status")
        if status == "refused":
            self.status.setText(_refusal(result))
            return
        if status != "ready" or not result.get("confirmation_id"):
            self.status.setText("\n".join(filter(None, [words.PASTE_LIST_NOTHING(), skipped_text])))
            return
        cover = result.get("cover") or {}
        names = song_names(
            [str(item["path"]) for item in (*result.get("items", ()), *cover.get("items", ()))]
        )
        rows = tag_rows(result, names)
        for item in cover.get("items", ()):
            before = item.get("before")
            after = item["after"]
            rows.append(
                ChangeRow(
                    names[str(Path(str(item["path"])))],
                    field_label("cover"),
                    None
                    if before is None
                    else words.FOLDER_ART_SIZE(width=before["width"], height=before["height"]),
                    words.FOLDER_ART_SIZE(width=after["width"], height=after["height"]),
                    str(item["path"]),
                    kind="covers",
                )
            )
        paths = list(
            dict.fromkeys(
                Path(str(item["path"]))
                for item in (*result.get("items", ()), *cover.get("items", ()))
            )
        )
        spec = WriteConfirmationSpec(
            title=words.COPY_DETAILS_CONFIRM(n=len(paths)),
            summary="\n".join(filter(None, [words.PASTE_LIST_SUMMARY(), skipped_text])),
            rows=tuple(rows),
            steps=(words.PASTE_LIST_STEPS(),),
            confirm_label=words.COPY_DETAILS_WRITE(),
            reversibility=words.COPY_DETAILS_UNDO(),
        )
        self._pending_paths = paths
        self._write(
            spec,
            paths,
            {"operation": DETAILS_EXECUTE, "confirmation_id": result["confirmation_id"]},
        )

    def _written(self, result: Document) -> None:
        if result.get("status") == "partly_written":
            self.status.setText(partly_written(result))
        else:
            self.status.setText(words.PASTE_LIST_WRITTEN())
        self.changed.emit(tuple(self._pending_paths))


def partly_written(result: Document) -> str:
    """What a copy wrote when a cover was not written: the tags and how many covers, and why."""

    cover = result.get("cover") or {}
    covers = int(cover.get("written") or 0)
    planned = int(cover.get("planned") or covers)
    reason = str(cover.get("reason") or "")
    tags = result.get("tags")
    if tags:
        return words.COPY_DETAILS_PARTLY(
            tags=int(tags.get("written") or 0), covers=covers, planned=planned, reason=reason
        )
    return words.COPY_DETAILS_COVER_PARTLY(covers=covers, planned=planned, reason=reason)


__all__ = [
    "AlbumDetailsDialog",
    "DetailsSong",
    "TrackListDialog",
    "field_label",
    "line_label",
    "partly_written",
    "song_names",
    "tag_rows",
]

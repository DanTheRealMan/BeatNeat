"""Edit and preview saved views with the same operation contract as automation."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSize,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select

from beatneat.db.custom_tag_values import (
    CUSTOM_TAG_VALUES,
    custom_tag_identity_match,
    decode_custom_tag_document,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.saved_views import (
    DEFAULT_ALBUM_COLUMNS,
    DEFAULT_TRACK_COLUMNS,
    AlbumViewLayout,
    ReviewViewLayout,
    SavedViewInput,
    TrackViewLayout,
    ViewColumn,
    ViewLayout,
    resolve_view_column,
)
from beatneat.domain.tag_editor import CUSTOM_PREFIX, custom_tag_name
from beatneat.ui import messages_saved_views as msg
from beatneat.ui import messages_settings as captions
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import waits_for
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.local_choices import Choice, Read, SearchCombo, Suggestions, matching
from beatneat.ui.notices import show_notice
from beatneat.ui.page_controls import PageControls
from beatneat.ui.review_labels import displayed_facets
from beatneat.ui.review_rail import state_label
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.window_text import safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.saved_view_export_job import SavedViewExportJob
    from beatneat.ui.tool_server_service import ToolService

_OPERATION = "library.saved_views"
_PAGE_ROWS = 100
_INVALID_INDEX = QModelIndex()
_STATE_COLUMNS = frozenset(
    {
        "audio_integrity",
        "fingerprint_state",
        "identification_state",
        "metadata_state",
        "review_state",
        "cover_state",
        "edition_status",
    }
)


_COLUMN_WORDS = {
    label.text: label
    for label in (
        msg.SAVED_VIEWS_COLUMN_TAGS,
        msg.SAVED_VIEWS_COLUMN_TITLE,
        msg.SAVED_VIEWS_COLUMN_ARTIST,
        msg.SAVED_VIEWS_COLUMN_ALBUM,
        msg.SAVED_VIEWS_COLUMN_ALBUM_ARTIST,
        msg.SAVED_VIEWS_COLUMN_DATE,
        msg.SAVED_VIEWS_COLUMN_YEAR,
        msg.SAVED_VIEWS_COLUMN_TRACK_NUMBER,
        msg.SAVED_VIEWS_COLUMN_TRACK_TOTAL,
        msg.SAVED_VIEWS_COLUMN_DISC_NUMBER,
        msg.SAVED_VIEWS_COLUMN_DISC_TOTAL,
        msg.SAVED_VIEWS_COLUMN_GENRES,
        msg.SAVED_VIEWS_COLUMN_COMPOSER,
        msg.SAVED_VIEWS_COLUMN_PRODUCER,
        msg.SAVED_VIEWS_COLUMN_PUBLISHER,
        msg.SAVED_VIEWS_COLUMN_WORK,
        msg.SAVED_VIEWS_COLUMN_MOVEMENT,
        msg.SAVED_VIEWS_COLUMN_MOVEMENT_NUMBER,
        msg.SAVED_VIEWS_COLUMN_BPM,
        msg.SAVED_VIEWS_COLUMN_MUSICAL_KEY,
        msg.SAVED_VIEWS_COLUMN_MOOD,
        msg.SAVED_VIEWS_COLUMN_LYRICS,
        msg.SAVED_VIEWS_COLUMN_FILE_FACTS,
        msg.SAVED_VIEWS_COLUMN_FILENAME,
        msg.SAVED_VIEWS_COLUMN_TRACK_ID,
        msg.SAVED_VIEWS_COLUMN_FORMAT,
        msg.SAVED_VIEWS_COLUMN_SIZE_BYTES,
        msg.SAVED_VIEWS_COLUMN_LENGTH_SECONDS,
        msg.SAVED_VIEWS_COLUMN_BITRATE_BITS_S,
        msg.SAVED_VIEWS_COLUMN_SAMPLE_RATE_HZ,
        msg.SAVED_VIEWS_COLUMN_CHANNELS,
        msg.SAVED_VIEWS_COLUMN_EMBEDDED_PICTURES,
        msg.SAVED_VIEWS_COLUMN_AUDIT_RESULTS,
        msg.SAVED_VIEWS_COLUMN_AUDIO_INTEGRITY,
        msg.SAVED_VIEWS_COLUMN_AUDIO_AUDIT_DETAIL,
        msg.SAVED_VIEWS_COLUMN_FINGERPRINT_STATE,
        msg.SAVED_VIEWS_COLUMN_IDENTIFICATION_STATE,
        msg.SAVED_VIEWS_COLUMN_TAG_READ_STATE,
        msg.SAVED_VIEWS_COLUMN_REVIEW_STATE,
        msg.SAVED_VIEWS_COLUMN_CONFIDENCE_SCORE,
        msg.SAVED_VIEWS_COLUMN_CACHED_PLEX_FACTS,
        msg.SAVED_VIEWS_COLUMN_PLEX_TRACK_ID,
        msg.SAVED_VIEWS_COLUMN_PLEX_ALBUM_ID,
        msg.SAVED_VIEWS_COLUMN_PLEX_RATING,
        msg.SAVED_VIEWS_COLUMN_PLEX_PLAYS,
        msg.SAVED_VIEWS_COLUMN_PLEX_PLAYLISTS,
        msg.SAVED_VIEWS_COLUMN_ALBUM_FACTS,
        msg.SAVED_VIEWS_COLUMN_YEARS,
        msg.SAVED_VIEWS_COLUMN_MOST_COMMON_GENRE,
        msg.SAVED_VIEWS_COLUMN_FORMATS,
        msg.SAVED_VIEWS_COLUMN_TRACKS,
        msg.SAVED_VIEWS_COLUMN_DISCS,
        msg.SAVED_VIEWS_COLUMN_LAST_TRACK_ADDED,
        msg.SAVED_VIEWS_COLUMN_SINGLE_TRACK_TITLE,
        msg.SAVED_VIEWS_COLUMN_TRACKS_WITH_COVERS,
        msg.SAVED_VIEWS_COLUMN_TRACKS_WITHOUT_COVERS,
        msg.SAVED_VIEWS_COLUMN_TRACKS_IN_REVIEW,
        msg.SAVED_VIEWS_COLUMN_COVER_STATE,
        msg.SAVED_VIEWS_COLUMN_COVER_FINDING,
        msg.SAVED_VIEWS_COLUMN_LIVE_SHOW,
        msg.SAVED_VIEWS_COLUMN_UNIDENTIFIED_TRACKS,
        msg.SAVED_VIEWS_COLUMN_EDITION_COMPLETENESS,
        msg.SAVED_VIEWS_COLUMN_MISSING_EDITION_TRACKS,
        msg.SAVED_VIEWS_COLUMN_PLEX_ALBUM_IDS,
    )
}


def _column_label(key: str, source: str) -> str:
    if key.startswith(CUSTOM_PREFIX):
        return source
    word = _COLUMN_WORDS.get(source)
    return word() if word is not None else source


class _ViewRows(QAbstractTableModel):
    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.keys: tuple[str, ...] = ()
        self.labels: tuple[str, ...] = ()
        self.rows: tuple[tuple[object, ...], ...] = ()
        # 0.8.64: per row, the columns measured from the audio (BPM, Musical key).
        self.measured: tuple[frozenset[str], ...] = ()
        self.retained: tuple[frozenset[str], ...] = ()

    def set_page(self, page: dict[str, Any]) -> None:
        self.beginResetModel()
        self.keys = tuple(column["key"] for column in page["columns"])
        self.labels = tuple(
            _column_label(column["key"], column["label"]) for column in page["columns"]
        )
        self.rows = tuple(tuple(row) for row in page["rows"])
        self.measured = tuple(frozenset(keys) for keys in page.get("measured") or ())
        self.retained = tuple(frozenset(keys) for keys in page.get("retained") or ())
        self.endResetModel()

    def _measured(self, row: int, key: str) -> bool:
        return row < len(self.measured) and key in self.measured[row]

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _INVALID_INDEX) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _INVALID_INDEX) -> int:
        return 0 if parent.isValid() else len(self.labels)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            return None
        value = self.rows[index.row()][index.column()]
        key = self.keys[index.column()]
        if isinstance(value, str) and key in _STATE_COLUMNS:
            return value.replace("_", " ").capitalize()
        if (
            value is not None
            and index.row() < len(self.retained)
            and key in self.retained[index.row()]
        ):
            return (
                msg.SAVED_VIEWS_RETAINED()
                if role == Qt.ItemDataRole.ToolTipRole
                else msg.SAVED_VIEWS_UNCONFIRMED(value=str(value))
            )
        if value is not None and self._measured(index.row(), key):
            # As the playlists' preview marks it: measured, because the file has no such tag.
            if role == Qt.ItemDataRole.ToolTipRole:
                return msg.SAVED_VIEWS_BPM() if key == "bpm" else msg.SAVED_VIEWS_KEY()
            return msg.SAVED_VIEWS_MEASURED(value=str(value))
        return "" if value is None else str(value)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(self.labels)
        ):
            return self.labels[section]
        return None


class SavedViewsDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        current: ViewLayout,
        *,
        invoke: Callable[[str, dict[str, Any]], dict[str, Any]],
        apply: Callable[[ViewLayout], None],
        writable: bool,
        session_factory: SessionFactory | None = None,
        export_job: SavedViewExportJob | None = None,
        export_writer: Callable[[], ToolService] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("savedViewsDialog")
        self.setWindowTitle(
            {
                "tracks": msg.SAVED_VIEWS_TRACKS,
                "albums": msg.SAVED_VIEWS_ALBUMS,
                "review": msg.SAVED_VIEWS_REVIEW,
            }[current.source]()
        )
        self.setMinimumWidth(520)
        self.resize(870, 500)
        self._current = current
        self._layout = current
        self._invoke = invoke
        self._apply = apply
        self._writable = writable
        self._export_job = export_job
        self._export_writer = export_writer
        self._last_export_message = ""
        self._selected_id: str | None = None
        self._items: tuple[dict[str, Any], ...] = ()
        self._catalog: dict[str, ViewColumn] = {}
        self._offset = self._total = 0
        self._session_factory = session_factory
        self._preview_id = f"saved-view-{current.source}-preview"
        self._preview_layout: PersistentTableBehavior | None = None
        self._page_size = _PAGE_ROWS
        if session_factory is not None and isinstance(current, (TrackViewLayout, AlbumViewLayout)):
            defaults = (
                DEFAULT_TRACK_COLUMNS
                if isinstance(current, TrackViewLayout)
                else DEFAULT_ALBUM_COLUMNS
            )
            saved = layout_store(session_factory).list_layout(
                session_factory, self._preview_id, current.columns or defaults
            )
            if saved is not None and saved.page_size is not None:
                self._page_size = saved.page_size
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._result)
        self._runner.failed.connect(self._error)
        self._runner.busy_changed.connect(lambda _busy: self._update_controls())

        root = QVBoxLayout(self)
        root.setSpacing(12)
        self._controls = QWidget(self)
        form = QFormLayout(self._controls)
        form.setContentsMargins(0, 0, 0, 0)
        self._picker = SearchCombo()
        self._picker.setObjectName("savedViewPicker")
        self._picker.setAccessibleName(msg.SAVED_VIEWS_VIEW())
        self._picker.currentIndexChanged.connect(self._pick)
        form.addRow(msg.SAVED_VIEWS_VIEW_LABEL(), self._picker)
        self._name = QLineEdit()
        self._name.setObjectName("savedViewName")
        self._name.setAccessibleName(msg.SAVED_VIEWS_NAME())
        self._name.setMaxLength(120)
        self._name.textChanged.connect(lambda _text: self._update_controls())
        form.addRow(msg.SAVED_VIEWS_NAME_LABEL(), self._name)
        root.addWidget(self._controls)

        self._preview = QWidget(self)
        self._build_preview()
        root.addWidget(self._preview, 1)
        self._preview.setVisible(not isinstance(current, ReviewViewLayout))

        self._status = QLabel()
        self._status.setObjectName("savedViewStatus")
        self._status.setAccessibleName(msg.SAVED_VIEWS_STATUS())
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        self._columns_notice = QLabel()
        self._columns_notice.setObjectName("savedViewColumnsNotice")
        self._columns_notice.setTextFormat(Qt.TextFormat.PlainText)
        self._columns_notice.setWordWrap(True)
        self._columns_notice.hide()
        root.addWidget(self._columns_notice)
        self._export_bar = JobControlBar(
            "savedViewExport",
            lambda: (export_job.job,) if export_job is not None else (),
            parent=self,
        )
        root.addWidget(self._export_bar)
        actions = QHBoxLayout()
        self._remove = self._button(msg.SAVED_VIEWS_REMOVE(), "removeSavedViewButton", self._delete)
        self._remove.setProperty("kind", "quiet")
        actions.addWidget(self._remove)
        actions.addStretch(1)
        self._export = self._button(
            msg.SAVED_VIEWS_EXPORT(), "exportSavedViewButton", self._write_csv
        )
        self._export.setVisible(not isinstance(current, ReviewViewLayout))
        if export_writer is None:
            self._export.setToolTip(msg.SAVED_VIEWS_EXPORT_BLOCK())
        actions.addWidget(self._export)
        self._save = self._button(msg.SAVED_VIEWS_SAVE(), "saveNamedViewButton", self._save_view)
        if not writable:
            self._save.setToolTip(msg.SAVED_VIEWS_SAVE_BLOCK())
            self._remove.setToolTip(self._save.toolTip())
        actions.addWidget(self._save)
        self._open = self._button(words.QUEUE_USE(), "applySavedViewButton", self._open_view)
        self._open.setProperty("kind", "primary")
        actions.addWidget(self._open)
        self._close = self._button(msg.SAVED_VIEWS_CLOSE(), "closeSavedViewsButton", self.reject)
        actions.addWidget(self._close)
        root.addLayout(actions)
        self._run("list", {"source": current.source}, msg.SAVED_VIEWS_READING())
        if export_job is not None:
            export_job.changed.connect(self._show_export)
            self._show_export()
            if export_writer is not None:
                export_job.attach(export_writer)

    def _button(self, text: str, identity: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(identity)
        button.setAccessibleName(text.rstrip("…"))
        button.setMinimumHeight(24)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def _build_preview(self) -> None:
        panel = QVBoxLayout(self._preview)
        panel.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        panel.addWidget(split)
        order = QWidget()
        group = QVBoxLayout(order)
        group.setContentsMargins(0, 0, 8, 0)
        self._columns = QListWidget()
        self._columns.setObjectName("savedViewColumns")
        self._columns.setAccessibleName(captions.ORDER())
        self._columns.currentRowChanged.connect(lambda _row: self._update_controls())
        group.addWidget(QLabel(captions.COLUMNS()))
        group.addWidget(self._columns, 1)
        changes = QHBoxLayout()
        self._up = self._button(captions.MOVE_UP(), "savedViewColumnUp", lambda: self._move(-1))
        self._down = self._button(
            captions.MOVE_DOWN(), "savedViewColumnDown", lambda: self._move(1)
        )
        self._drop = self._button(
            captions.DROP_COLUMN(), "savedViewColumnRemove", self._drop_column
        )
        for button in (self._up, self._down, self._drop):
            changes.addWidget(button)
        group.addLayout(changes)
        add_row = QHBoxLayout()
        self._available = SearchCombo()
        self._available.setAccessibleName(msg.SAVED_VIEWS_AVAILABLE())
        self._available.currentIndexChanged.connect(lambda _index: self._update_controls())
        self._available.setObjectName("savedViewAvailableColumn")
        add_row.addWidget(self._available, 1)
        self._add = self._button(msg.SAVED_VIEWS_ADD(), "savedViewColumnAdd", self._add_column)
        add_row.addWidget(self._add)
        group.addLayout(add_row)
        if isinstance(self._current, TrackViewLayout):
            custom_row = QHBoxLayout()
            self._custom_name = QLineEdit()
            self._custom_name.setObjectName("savedViewCustomColumn")
            self._custom_name.setAccessibleName(msg.SAVED_VIEWS_CUSTOM())
            self._custom_name.setPlaceholderText(msg.SAVED_VIEWS_FIELD())
            self._custom_name.setMaxLength(128)
            self._custom_name.setMinimumHeight(24)
            self._known_custom: list[set[str]] = []
            Suggestions(self._custom_name, self._suggest_custom, delay=75, reuse_read=True)
            self._custom_name.returnPressed.connect(self._add_custom_column)
            self._custom_name.textChanged.connect(lambda _text: self._update_controls())
            custom_row.addWidget(self._custom_name, 1)
            self._add_custom = self._button(
                msg.SAVED_VIEWS_ADD_CUSTOM(), "savedViewCustomAdd", self._add_custom_column
            )
            custom_row.addWidget(self._add_custom)
            group.addLayout(custom_row)
        split.addWidget(order)

        right = QWidget()
        preview = QVBoxLayout(right)
        preview.setContentsMargins(8, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(QLabel(msg.SAVED_VIEWS_MATCHING()))
        heading.addStretch(1)
        self._refresh = self._button(
            msg.SAVED_VIEWS_PREVIEW(), "previewSavedViewButton", lambda: self._read(0)
        )
        heading.addWidget(self._refresh)
        preview.addLayout(heading)
        self._table = QTableView()
        self._table.setObjectName("savedViewRows")
        self._table.setAccessibleName(msg.SAVED_VIEWS_ROWS())
        self._table.setAlternatingRowColors(True)
        self._model = _ViewRows(self._table)
        proxy = QSortFilterProxyModel(self._table)
        proxy.setSourceModel(self._model)
        proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._table.setModel(proxy)
        self._table.horizontalHeader().setDefaultSectionSize(140)
        self._table.verticalHeader().hide()
        preview.addWidget(self._table, 1)
        self._pager = PageControls()
        self._pager.page_requested.connect(lambda page: self._read(page * self._page_size))
        self._pager.page_size_changed.connect(self._change_page_size)
        panel.addWidget(self._pager)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 590])
        split.setChildrenCollapsible(False)

    def _item(self) -> dict[str, Any] | None:
        index = self._picker.currentIndex() - 1
        return self._items[index] if 0 <= index < len(self._items) else None

    def _pick(self, _index: int) -> None:
        item = self._item()
        self._layout = self._current
        if item is None:
            self._name.clear()
        else:
            saved = SavedViewInput.model_validate({"name": item["name"], "layout": item["layout"]})
            self._layout = saved.layout
            self._name.setText(saved.name)
        if isinstance(self._layout, ReviewViewLayout):
            labels = [label for _, label in displayed_facets(self._layout.facets)]
            if self._layout.text:
                labels.append(words.QUEUE_SEARCH(text=self._layout.text))
            self._status.setText(" · ".join((state_label(self._layout.state), *labels)))
            self._update_controls()
            return
        self._columns.clear()
        hidden = set(self._hidden_columns())
        visible = tuple(key for key in self._layout.columns if key not in hidden)
        defaults = (
            DEFAULT_TRACK_COLUMNS
            if isinstance(self._layout, TrackViewLayout)
            else DEFAULT_ALBUM_COLUMNS
        )
        for column in visible or defaults:
            self._insert_column(column)
        self._fill_available()
        self._read(0)

    def _insert_column(self, key: str) -> None:
        column = self._catalog.get(key) or resolve_view_column(self._current.source, key)
        item = QListWidgetItem(_column_label(key, column.label))
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setSizeHint(QSize(24, 24))
        self._columns.addItem(item)

    def _add_custom_column(self) -> None:
        if self._runner.busy:
            self._status.setText(waits_for(msg.SAVED_VIEWS_REQUEST()))
            return
        if self._columns.count() + len(self._hidden_columns()) >= 40:
            self._status.setText(msg.SAVED_VIEWS_LIMIT())
            return
        key = CUSTOM_PREFIX + self._custom_name.text().strip()
        try:
            resolve_view_column("tracks", key)
            if key.casefold() in {column.casefold() for column in self._keys()}:
                raise ValueError(msg.SAVED_VIEWS_DUPLICATE())
        except ValueError as exc:
            self._status.setText(str(exc))
            return
        self._insert_column(key)
        self._custom_name.clear()
        self._read(0)

    def _suggest_custom(self, query: str) -> Read:
        factory = self._session_factory
        known = self._known_custom
        names = set(self._custom_names())

        def read(stop: Event) -> list[Choice]:
            if factory is not None and not known:
                columns = CUSTOM_TAG_VALUES.c
                after = 0
                indexed: set[str] = set()
                with factory() as session:
                    while not stop.is_set():
                        page = session.execute(
                            select(columns.inventory_record_id, columns.document)
                            .join_from(
                                CUSTOM_TAG_VALUES, InventoryRecordModel, custom_tag_identity_match()
                            )
                            .where(columns.inventory_record_id > after)
                            .order_by(columns.inventory_record_id)
                            .limit(128)
                        ).all()
                        for _, document in page:
                            indexed.update(decode_custom_tag_document(document))
                        if len(page) < 128:
                            break
                        after = page[-1][0]
                if not stop.is_set():
                    known.append(indexed)
            return matching(query, sorted(names.union(*known), key=str.casefold))

        return read

    def _custom_names(self) -> list[str]:
        if not isinstance(self._current, TrackViewLayout):
            return []
        keys = set(self._catalog).union(self._keys(), self._current.columns)
        for item in self._items:
            keys.update(item["layout"].get("columns", ()))
        names = {name for key in keys if (name := custom_tag_name(key))}
        settings = getattr(self.parentWidget(), "_user_settings", None)
        if settings is not None:
            names.update(settings.tag_editor_custom_fields)
        return sorted(names, key=str.casefold)

    def _fill_available(self) -> None:
        ordered = set(self._keys())
        self._available.clear()
        for column in self._catalog.values():
            if column.key not in ordered:
                group = _column_label(column.key, column.group)
                title = _column_label(column.key, column.label)
                self._available.addItem(f"{group} · {title}", column.key)
        self._update_controls()

    def _keys(self) -> tuple[str, ...]:
        return tuple(
            str(self._columns.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(self._columns.count())
        )

    def _move(self, direction: int) -> None:
        index = self._columns.currentRow()
        target = index + direction
        if 0 <= index < self._columns.count() and 0 <= target < self._columns.count():
            item = self._columns.takeItem(index)
            self._columns.insertItem(target, item)
            self._columns.setCurrentRow(target)
            self._read(0)

    def _drop_column(self) -> None:
        index = self._columns.currentRow()
        if index >= 0 and self._columns.count() > 1:
            self._columns.takeItem(index)
            self._fill_available()
            self._read(0)

    def _add_column(self) -> None:
        key = self._available.currentData()
        if isinstance(key, str) and self._columns.count() < 40:
            self._insert_column(key)
            self._columns.setCurrentRow(self._columns.count() - 1)
            self._fill_available()
            self._read(0)

    def _draft(self) -> ViewLayout:
        if not isinstance(self._layout, (TrackViewLayout, AlbumViewLayout)):
            return self._layout
        # Views saved on a build with Plex facts keep those choices when edited here.
        return self._layout.model_copy(update={"columns": self._keys() + self._hidden_columns()})

    def _hidden_columns(self) -> tuple[str, ...]:
        if isinstance(self._layout, ReviewViewLayout):
            return ()
        return tuple(
            key
            for key in self._layout.columns
            if key not in self._catalog and custom_tag_name(key) is None
        )

    def _read(self, offset: int) -> None:
        if isinstance(self._layout, ReviewViewLayout):
            return
        self._run(
            "read",
            {
                "layout": self._draft().model_dump(mode="json"),
                "limit": self._page_size,
                "offset": offset,
            },
            msg.SAVED_VIEWS_LOADING(),
        )

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._preview_layout is not None:
            self._preview_layout.set_page_size(size)
        self._read(0)

    def _set_preview_page(self, data: dict[str, Any]) -> None:
        keys = tuple(column["key"] for column in data["columns"])
        schema_changed = keys != self._model.keys
        if schema_changed and self._preview_layout is not None:
            self._preview_layout.release()
            self._preview_layout = None
        self._model.set_page(data)
        if schema_changed and keys and self._session_factory is not None:
            header = self._table.horizontalHeader()
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
            self._preview_layout = PersistentTableBehavior(
                self._table,
                self._session_factory,
                table_id=self._preview_id,
                default_widths=(140,) * len(keys),
                default_sort_column=-1,
                remember_order=True,
                column_ids=keys,
                default_page_size=self._page_size,
            )

    def _save_view(self) -> None:
        item = self._item()
        arguments: dict[str, Any] = {
            "view": {"name": self._name.text(), "layout": self._draft().model_dump(mode="json")}
        }
        if item is not None:
            arguments.update(view_id=item["view_id"], expected_revision=item["revision"])
        self._run("save", arguments, msg.SAVED_VIEWS_SAVING())

    def _delete(self) -> None:
        item = self._item()
        if item is None:
            return
        answer = show_notice(
            "question",
            self,
            msg.SAVED_VIEWS_DELETE(),
            msg.SAVED_VIEWS_QUESTION(name=item["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run(
                "delete",
                {"view_id": item["view_id"], "expected_revision": item["revision"]},
                msg.SAVED_VIEWS_REMOVING(),
            )

    def _write_csv(self) -> None:
        export = self._export_job
        if export is None or self._export_writer is None:
            return
        replace = False
        if export.can_continue:
            # 0.8.61: Start asks first when the last export is paused.
            from beatneat.ui.job_choices import run_start_choice

            choice = run_start_choice(self, msg.SAVED_VIEWS_EXPORTING(), export.run, unit="rows")
            if choice == "continue":
                export.job.continue_()
                return
            if choice != "start_over":
                return
            replace = True
        path, _filter = QFileDialog.getSaveFileName(
            self, msg.SAVED_VIEWS_EXPORT_TITLE(), "library-view.csv", "CSV files (*.csv)"
        )
        if path:
            export.start(
                self._export_writer,
                {"target": path, "layout": self._draft().model_dump(mode="json")},
                replace_paused=replace,
            )

    def _show_export(self) -> None:
        self._export_bar.refresh()
        if self._export_job is not None:
            message = self._export_job.message
            if message and self._last_export_message != message:
                self._status.setText(safe_status_error(message))
            self._last_export_message = message
        self._update_controls()

    def _open_view(self) -> None:
        try:
            self._apply(self._draft())
        except ValueError as exc:
            self._error("apply", str(exc))
        else:
            self.accept()

    def _run(self, operation: str, arguments: dict[str, Any], message: str) -> None:
        invoke = self._invoke
        if self._runner.start(
            operation, lambda _progress: invoke(f"{_OPERATION}.{operation}", arguments)
        ):
            self._status.setText(message)

    def _result(self, operation: str, data: object) -> None:
        if not isinstance(data, dict):
            self._error(operation, msg.SAVED_VIEWS_ERROR())
            return
        if operation == "list":
            self._items = tuple(data["items"])
            self._catalog = {
                entry["key"]: ViewColumn(entry["key"], entry["label"], entry["group"])
                for entry in data["columns"]
            }
            notice = data.get("columns_message", "")
            self._columns_notice.setText(notice)
            self._columns_notice.setVisible(bool(notice))
            self._picker.blockSignals(True)
            self._picker.clear()
            self._picker.addItem(msg.SAVED_VIEWS_FILTERS(), None)
            for item in self._items:
                self._picker.addItem(item["name"], item["view_id"])
            if self._selected_id is not None:
                self._picker.setCurrentIndex(max(0, self._picker.findData(self._selected_id)))
            self._picker.blockSignals(False)
            self._pick(self._picker.currentIndex())
        elif operation in ("save", "delete"):
            self._selected_id = data["view_id"] if operation == "save" else None
            self._run("list", {"source": self._current.source}, msg.SAVED_VIEWS_REFRESH())
        elif operation == "read":
            self._offset, self._total = int(data["offset"]), int(data["total"])
            if self._offset and self._offset >= self._total:
                self._read(max(0, (self._total - 1) // self._page_size) * self._page_size)
                return
            self._set_preview_page(data)
            last = self._offset + self._model.rowCount()
            count = (
                msg.SAVED_VIEWS_RANGE(start=self._offset + 1, last=last, total=self._total)
                if last
                else msg.SAVED_VIEWS_EMPTY()
            )
            pending = int(data.get("unindexed_custom_tags", 0))
            if pending:
                count += msg.SAVED_VIEWS_PENDING(n=pending, count=pending)
            self._status.setText(data["message"] or count)
        self._update_controls()

    def _error(self, _operation: str, message: str) -> None:
        self._status.setText(safe_status_error(message))
        self._update_controls()

    def _update_controls(self) -> None:
        if not hasattr(self, "_save"):
            return
        ready = not self._runner.busy
        self._controls.setEnabled(ready)
        self._preview.setEnabled(ready)
        self._close.setEnabled(ready or self._runner.phase == "read")
        self._remove.setEnabled(ready and self._writable and self._item() is not None)
        self._save.setEnabled(ready and self._writable and bool(self._name.text().strip()))
        self._open.setEnabled(ready and self._item() is not None)
        export = self._export_job
        self._export.setEnabled(
            ready and export is not None and self._export_writer is not None and not export.active
        )
        row, count = self._columns.currentRow(), self._columns.count()
        self._up.setEnabled(row > 0)
        self._down.setEnabled(0 <= row < count - 1)
        self._drop.setEnabled(row >= 0 and count > 1)
        room = count + len(self._hidden_columns()) < 40
        self._add.setEnabled(room and self._available.count() > 0)
        if isinstance(self._current, TrackViewLayout):
            self._add_custom.setEnabled(ready and room and bool(self._custom_name.text().strip()))
        self._pager.set_state(self._offset // self._page_size, self._page_size, self._total)
        self._pager.setEnabled(bool(self._model.keys))

    def reject(self) -> None:
        if self._runner.phase == "read":
            auto_delete = Qt.WidgetAttribute.WA_DeleteOnClose
            if self.testAttribute(auto_delete):
                # Keep the dialog alive until its read worker has returned.
                self.setAttribute(auto_delete, False)
                self._runner.replace_when_idle(self.deleteLater)
            elif self.isVisible():
                self._runner.discard()
        elif self._runner.busy:
            self._status.setText(waits_for(msg.SAVED_VIEWS_REQUEST()))
            return
        super().reject()

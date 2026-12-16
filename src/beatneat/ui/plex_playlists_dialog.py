"""Review and confirm exact Plex playlist recipes from the desktop."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from secrets import randbits
from threading import Event
from typing import Any, cast

from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPalette, QResizeEvent, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select

from beatneat.application.genre_taxonomy import bundled_genre_taxonomy
from beatneat.application.job_progress import run_line, time_left_text
from beatneat.application.playlist_audio_facts import tag_key
from beatneat.audio.mood_calibration import MOOD_CONFIDENCE_BAR
from beatneat.audio.mood_profile import CALIBRATION
from beatneat.automation.desktop_server import DesktopRunUnconfirmed
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.measurement_notes import RETAINED_NOTE
from beatneat.domain.musical_tag_values import MOODS
from beatneat.domain.playlist_order import CAMELOT_KEYS
from beatneat.domain.playlist_recipe_fields import PLAYLIST_FIELD_LABELS, PlaylistRecipeSort
from beatneat.domain.playlist_source_filters import PlaylistSourceFilter
from beatneat.domain.plex_playlist_recipe import (
    AXIS_RANGE_INFORMATIONAL,
    NO_CONFIRMED_BAND_INFORMATIONAL,
    NO_CONFIRMED_BAND_LABEL,
    PlaylistAxisRange,
)
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.action_icons import action_icon, set_action_icon, state_glyph_pixmap
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.playlist_metadata_editor import PlaylistMetadataEditor
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.setting_info import INFO_BUTTON_SIZE
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import STEP_APPLY, STEP_AUDIT, STEP_PREVIEW, STEP_REVIEW, STEP_UNDO
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

type Document = dict[str, Any]

_OPERATIONS = "plex.playlists.recipes."
_FILE_TARGET = "file"
_TAG_READ = "plex.playlists.tags.read"
_RECIPE_JOB_LABELS = {
    "preview": "Preparing the playlist preview on the automation server…",
    "execute": "Applying the confirmed playlist on the automation server…",
    "undo": "Restoring the playlist on the automation server…",
    "delete_preview": "Preparing the recipe deletion on the automation server…",
    "delete": "Deleting the recipe on the automation server…",
}
_ORDER_FIT = TableFit(elastic={1: 10, 2: 6}, weights={1: 2.0, 2: 1.0})
_NUMERIC_RANGE = "numeric_range"
_ACTIVE = frozenset({"queued", "running"})
_LOADING_PLAYLISTS = "Reading Plex playlists…"
_CHANGE_ICONS = {
    "Added": ("add", "ok"),
    "Removed": ("remove", "danger"),
    "Kept": ("check", "muted"),
    "Moved": ("sync", "accent2"),
}
_EMPTY_ORDERS = {
    "before": ("Preview to see the current playlist.", "The current playlist is empty."),
    "after": ("Preview to see the proposed playlist.", "No tracks match this recipe."),
    "create": ("Preview to see the playlist order.", "No tracks match this recipe."),
}
_PLAYLIST_COLUMNS = ("Position", "Track", "Artist", "Change")
_MEASUREMENT_COLUMNS = ("Key", "BPM", "Energy")


class PlexPlaylistsDialog(QDialog):
    """One saved recipe with the previous order, the proposed order and its change history."""

    step_changed = Signal(int)
    availability_changed = Signal(bool)

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        paths: tuple[Path, ...] = (),
        from_selection: bool = False,
        source_filter: PlaylistSourceFilter | None = None,
        show_help: Callable[[str], None] = lambda _topic: None,
        shuffle_seed: Callable[[], int] = lambda: randbits(63),
        blocker: Callable[[], str | None] = lambda: None,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        parent: QWidget | None = None,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self._embedded = embedded
        self._layout_factory = (
            getattr(parent.window(), "_session_factory", None) if parent else None
        )
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("plexPlaylistsDialog")
        self.setWindowTitle("Plex playlists")
        self.resize(1150, 700)
        self._factory = service_factory
        self._paths = paths
        self._from_selection = from_selection
        self._pending_scope: (
            tuple[tuple[Path, ...], bool, Callable[[], str | None], PlaylistSourceFilter | None]
            | None
        ) = None
        self._initial_filter = source_filter
        self._source_filter: Document | None = None
        self._show_help = show_help
        self._shuffle_seed = shuffle_seed
        self._seed: int | None = None
        self._selection_tracks: tuple[Document, ...] = ()
        self._blocker = blocker
        self._confirm = confirm
        self._service: ToolService | None = None
        self._recipes: dict[str, Document] = {}
        self._draft_ids: tuple[int, ...] = ()
        self._default_file_folder = ""
        self._preview: Document = {}
        self._orders_timer = deferred_layout_timer(self, self._layout_orders)
        self._run: Document = {}
        self._updating = self._dirty = False
        self._showing_change = False
        self._empty_orders: dict[str, QLabel] = {}
        self._order_cards: dict[str, QWidget] = {}
        self._recipe_cancel = Event()
        self._recipe_can_cancel = Event()
        self._closing = Event()
        self._runner = TaskRunner(self)
        self._runner.progress.connect(self._recipe_progress)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._controls)
        self._genre_loader = TaskRunner(self)
        self._genre_loader.succeeded.connect(self._fill_genre_branches)
        self._genre_loader.failed.connect(self._failed)
        self._initial_read = QTimer(self, singleShot=True)
        self._initial_read.timeout.connect(self._load_initial_lists)
        self._timer = QTimer(self, interval=800)
        self._timer.timeout.connect(lambda: self._run_action("get"))

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        if embedded:
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout.setContentsMargins(24, 18, 24, 18)
            heading = self._label("Plex playlists")
            heading.setProperty("typeStyle", "title")
            layout.addWidget(heading)
        content = QHBoxLayout()
        content.setSpacing(20)
        layout.addLayout(content, 1)
        self.editor = QWidget(self)
        self.editor.setObjectName("plexPlaylistEditor")
        self.editor.setMinimumWidth(270)
        self.editor.setMaximumWidth(365)
        form = QFormLayout(self.editor)
        self._form = form
        form.setContentsMargins(14, 12, 14, 12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(6)
        self.recipe = QComboBox(self)
        self.recipe.setAccessibleName("Saved playlist recipe")
        self.recipe.setPlaceholderText("Choose a saved recipe")
        self.recipe.setMinimumContentsLength(12)
        self.recipe.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recipe.currentIndexChanged.connect(self._choose)
        recipe_controls = QHBoxLayout()
        recipe_controls.setSpacing(6)
        recipe_controls.addWidget(self.recipe, 1)
        self.new_recipe_button = self._button(recipe_controls, "New recipe", self._new_recipe)
        self.delete_recipe_button = self._button(
            recipe_controls, "Delete recipe…", self._preview_delete
        )
        recipe_heading = self._label("Recipe")
        recipe_heading.setProperty("typeStyle", "heading")
        form.addRow(recipe_heading)
        form.addRow(recipe_controls)
        self.name = self._text_field(form, "Playlist name")
        self.target = QComboBox(self)
        self.target.setAccessibleName("Playlist destination")
        self.target.currentIndexChanged.connect(self._edited)
        form.addRow("Destination", self.target)
        self.file_target_row = QWidget(self)
        file_target_layout = QHBoxLayout(self.file_target_row)
        file_target_layout.setContentsMargins(0, 0, 0, 0)
        self.file_target = QLineEdit(self.file_target_row)
        self.file_target.setAccessibleName("Playlist file path")
        self.file_target.setPlaceholderText("Choose an .m3u file")
        self.file_target.textChanged.connect(self._edited)
        file_target_layout.addWidget(self.file_target, 1)
        self._button(file_target_layout, "Browse…", self._browse_file_target)
        form.addRow("Playlist file", self.file_target_row)
        self.source = QComboBox(self)
        self.source.setAccessibleName("Track source")
        self.source.addItem("Match rules", "rules")
        self.source.addItem("Approved Library selection", "selection")
        self.source.currentIndexChanged.connect(self._edited)
        form.addRow("Tracks", self.source)
        self.selection_count = self._label("")
        form.addRow("", self.selection_count)
        self.source_filter_label = self._label("")
        self.source_filter_label.setAccessibleName("Imported playlist filter")
        form.addRow(self.source_filter_label)
        divider = QFrame(self)
        divider.setFrameShape(QFrame.Shape.HLine)
        form.addRow(divider)
        self.rules_heading = self._label("Rules")
        self.rules_heading.setProperty("typeStyle", "heading")
        form.addRow(self.rules_heading)
        rules = form
        self.playlist_order = QComboBox(self)
        self.playlist_order.setAccessibleName("Playlist order")
        self.playlist_order.addItem("As listed", "as_listed")
        self.playlist_order.addItem("By key and energy", "key_and_energy")
        self.playlist_order.setToolTip(
            "Prefer compatible keys and gradual changes in BPM and measured Energy."
        )
        self.playlist_order.currentIndexChanged.connect(self._edited)
        self.order_fields = QWidget(self)
        order_row = QHBoxLayout(self.order_fields)
        order_row.setContentsMargins(0, 0, 0, 0)
        order_choices = QVBoxLayout()
        order_choices.addWidget(self.playlist_order)
        self.create_order = QComboBox(self)
        self._create_order_model = QStandardItemModel(self.create_order)
        self.create_order.setModel(self._create_order_model)
        self.create_order.setObjectName("newPlaylistOrder")
        self.create_order.setAccessibleName("Playlist order")
        self.create_order.addItem("As listed", "as_listed")
        self.create_order.addItem("Randomize", "random")
        self.create_order.addItem("By key and energy", "key_and_energy")
        for field, label in PLAYLIST_FIELD_LABELS.items():
            self.create_order.addItem(label, field)
        self.create_order.currentIndexChanged.connect(self._edited)
        self.create_order.activated.connect(self._choose_new_order)
        order_choices.addWidget(self.create_order)
        self.order_direction = QComboBox(self)
        self.order_direction.setAccessibleName("Playlist order direction")
        self.order_direction.addItem("Ascending", False)
        self.order_direction.addItem("Descending", True)
        self.order_direction.currentIndexChanged.connect(self._edited)
        order_choices.addWidget(self.order_direction)
        order_row.addLayout(order_choices, 1)
        self.order_info = QPushButton(self.order_fields)
        self.order_info.setObjectName("playlistOrderInfoButton")
        self.order_info.setProperty("settingInfo", True)
        self.order_info.setFixedSize(INFO_BUTTON_SIZE, INFO_BUTTON_SIZE)
        self.order_info.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.order_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.order_info.setAccessibleName("About playlist order")
        self.order_info.setToolTip("About playlist order")
        set_action_icon(self.order_info, "setting info", size=18)
        self.order_info.setIconSize(QSize(16, 16))
        self.order_info.clicked.connect(lambda: self._show_help("plex"))
        order_row.addWidget(self.order_info)
        rules.addRow("Playlist order", self.order_fields)
        self.rule_text = {
            "genre_branch": self._picker(rules, "Genre branch", ()),
            "musical_key": self._picker(
                rules,
                "Musical key",
                (
                    (f"{key} · {index}{mode}", key)
                    for index, pair in enumerate(CAMELOT_KEYS, 1)
                    for mode, spellings in zip(("A", "B"), pair, strict=True)
                    for key in spellings.split()
                ),
            ),
            "mood": self._picker(rules, "Mood", ((mood, mood) for mood in MOODS)),
        }
        self.range_fields: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self._range_rows: dict[str, QWidget] = {}
        for label, lower, upper, split in (
            ("Energy", "Low", "High", CALIBRATION.energy_sign_split),
            ("Valence", "Negative", "Positive", CALIBRATION.valence_sign_split),
        ):
            axis = label.lower()
            picker = self._picker(
                rules,
                label,
                (
                    (f"{lower} · < {split:.2f}", lower),
                    (f"{upper} · > {split:.2f}", upper),
                    (NO_CONFIRMED_BAND_LABEL, "Unknown"),
                    ("Numeric range", _NUMERIC_RANGE),
                ),
            )
            picker.setToolTip(
                f"Named bands match confirmed {label}. The split is shown rounded. "
                f"The model requires at least {MOOD_CONFIDENCE_BAR:.0%} confidence."
            )
            picker.setItemData(
                picker.findData("Unknown"),
                NO_CONFIRMED_BAND_INFORMATIONAL,
                Qt.ItemDataRole.ToolTipRole,
            )
            self.rule_text[axis] = picker
            picker.currentIndexChanged.connect(
                lambda _index, selected=picker: self._update_axis_chip(selected)
            )
            self._update_axis_chip(picker)
            self._add_range_fields(rules, axis, label)
        self.range_note = self._label(AXIS_RANGE_INFORMATIONAL)
        rules.addRow(self.range_note)
        self.no_band_note = self._label(NO_CONFIRMED_BAND_INFORMATIONAL)
        rules.addRow(self.no_band_note)
        self.decade = self._picker(rules, "Decade", ())
        self.rule_number = {
            "bpm_min": self._bpm_field(rules, "Minimum BPM"),
            "bpm_max": self._bpm_field(rules, "Maximum BPM"),
        }
        self.fixed = QCheckBox("Recently fixed", self)
        self.fixed.toggled.connect(self._edited)
        rules.addRow("", self.fixed)
        self.days = self._spin(rules, "Days since fix", 3650, minimum=1, value=30)
        self.metadata_rules = PlaylistMetadataEditor(self)
        self.metadata_rules.changed.connect(self._edited)
        rules.addRow(self.metadata_rules)
        editor_scroll = QScrollArea(self)
        editor_scroll.setAccessibleName("Playlist recipe editor")
        editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scrollbar_width = editor_scroll.verticalScrollBar().sizeHint().width()
        editor_scroll.setMinimumWidth(self.editor.minimumWidth() + scrollbar_width)
        editor_scroll.setMaximumWidth(self.editor.maximumWidth() + scrollbar_width)
        editor_scroll.setWidget(self.editor)
        content.addWidget(editor_scroll)

        comparison = QVBoxLayout()
        self.warning = QWidget(self)
        self.warning.setObjectName("plexPlaylistWarning")
        warning_row = QHBoxLayout(self.warning)
        warning_row.setContentsMargins(10, 6, 10, 6)
        self.warning_icon = self._label("")
        self.warning_icon.setAccessibleName("Warning")
        warning_row.addWidget(self.warning_icon)
        self.warning_text = self._label("")
        self.warning_text.setAccessibleName("Playlist tag read note")
        warning_row.addWidget(self.warning_text, 1)
        self.read_button = self._button(
            warning_row, "Read BPM, key and mood tags", self._start_read
        )
        self.warning.hide()
        comparison.addWidget(self.warning)
        self.change_summary = self._label("")
        self.change_summary.setAccessibleName("Playlist changes")
        self.change_summary.setProperty("typeStyle", "heading")
        self.change_summary.hide()
        comparison.addWidget(self.change_summary)
        self.order_summary = self._label("")
        self.order_summary.setAccessibleName("Playlist transitions")
        self.order_summary.hide()
        comparison.addWidget(self.order_summary)
        tables = QHBoxLayout()
        self._tables = tables
        self.before = self._order(tables, "Current order", "before")
        self.after = self._order(tables, "Proposed order", "after")
        comparison.addLayout(tables, 1)
        history = QHBoxLayout()
        self.changes = QComboBox(self)
        self.changes.setAccessibleName("Playlist change history")
        self.changes.setPlaceholderText("No changes to undo")
        self.changes.currentIndexChanged.connect(self._controls)
        history.addWidget(self._label("Change history"))
        history.addWidget(self.changes, 1)
        self.undo_button = self._button(history, "Undo change…", self._undo)
        comparison.addLayout(history)
        content.addLayout(comparison, 1)

        self.status = self._label("")
        self.status.setAccessibleName("Playlist status")
        layout.addWidget(self.status)
        self.progress = QProgressBar(self)
        self.progress.setAccessibleName("Playlist progress")
        self.progress.hide()
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        self.pause_button = self._button(actions, "Pause", lambda: self._run_action("pause"))
        self.resume_button = self._button(actions, "Continue", lambda: self._run_action("resume"))
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the read's progress.
        self.cancel_button = self._button(actions, "Cancel…", self._cancel_read)
        self.cancel_button.setObjectName("plexPlaylistsCancelButton")
        self.cancel_button.setAccessibleName("Cancel: Reading BPM, key and mood tags")
        self.recipe_cancel_button = self._button(
            actions, "Cancel playlist request", self._cancel_recipe
        )
        self.recipe_cancel_button.setObjectName("plexPlaylistRecipeCancelButton")
        actions.addStretch(1)
        self.save_button = self._button(actions, "Save recipe", self._save)
        self.preview_button = self._button(actions, "Preview", self._make_preview)
        self.apply_button = self._button(actions, "Apply playlist…", self._apply)
        self.preview_button.setProperty("kind", "primary")
        self.apply_button.setProperty("kind", "write")
        self.close_button = self._button(actions, "Close", self.reject)
        self.close_button.setHidden(embedded)
        layout.addLayout(actions)
        self.status.setText(_LOADING_PLAYLISTS)
        self._initial_read.start(0)
        self._controls()

    @Slot()
    def _load_initial_lists(self) -> None:
        self._genre_loader.start(
            "genres", lambda _progress: bundled_genre_taxonomy().hierarchy.canonical_names()
        )
        self._refresh()

    @property
    def available(self) -> bool:
        return (
            not self._initial_read.isActive()
            and not self._runner.busy
            and not self._genre_loader.busy
            and self._run.get("status") not in _ACTIVE
        )

    def _playlist_busy_task(self) -> str:
        if self._runner.busy:
            job = {
                "list": "the playlist list",
                "save": "saving the playlist recipe",
                "preview": "the playlist preview",
                "delete_preview": "the recipe deletion preview",
                "execute": "the confirmed playlist change",
                "undo": "restoring the earlier playlist",
                "run": "the playlist tag-read request",
            }.get(self._runner.phase, "the playlist request")
            return job
        if self._initial_read.isActive():
            return "the playlist list"
        if self._genre_loader.busy:
            return "the genre list"
        if self._run.get("status") in _ACTIVE:
            return "reading tags for the playlist recipes"
        return ""

    def _playlist_busy_reason(self) -> str:
        task = self._playlist_busy_task()
        return waits_for(task) if task else ""

    @property
    def writing(self) -> bool:
        return self._runner.phase in {"execute", "undo", "save", "delete"}

    def reload_scope(
        self,
        paths: tuple[Path, ...],
        *,
        from_selection: bool,
        blocker: Callable[[], str | None],
        source_filter: PlaylistSourceFilter | None = None,
    ) -> None:
        """Read fresh recipes and acquire a fresh writer before starting a different scope."""
        if not self.available:
            self._pending_scope = (paths, from_selection, blocker, source_filter)
            self.status.setText(
                f"Your new selection waits until {self._playlist_busy_task()} finishes."
            )
            return
        self._pending_scope = None
        self._release_service()
        self._paths = paths
        self._from_selection = from_selection
        self._initial_filter = source_filter
        self._selection_tracks = ()
        self._blocker = blocker
        self._run = {}
        self._showing_change = False
        self._new_recipe()
        self.status.clear()
        self._refresh()

    def _label(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _text_field(self, form: QFormLayout, text: str) -> QLineEdit:
        field = QLineEdit(self)
        field.setAccessibleName(text)
        field.setMaxLength(120)
        field.textChanged.connect(self._edited)
        form.addRow(text, field)
        return field

    def _picker(
        self, form: QFormLayout, label: str, options: Iterable[tuple[str, str]]
    ) -> QComboBox:
        field = QComboBox(self)
        field.setAccessibleName(label)
        field.setMaxVisibleItems(16)
        field.setMinimumContentsLength(9)
        field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        field.addItem("Any", None)
        for name, key in options:
            field.addItem(name, key)
        field.currentIndexChanged.connect(self._edited)
        form.addRow(label, field)
        return field

    @staticmethod
    def _update_axis_chip(picker: QComboBox) -> None:
        choice = picker.currentData()
        picker.setAccessibleDescription(picker.currentText())
        picker.setProperty(
            "moodBand", "known" if choice not in (None, "Unknown", _NUMERIC_RANGE) else "unknown"
        )
        picker.style().unpolish(picker)
        picker.style().polish(picker)
        picker.update()

    @Slot(str, object)
    def _fill_genre_branches(self, _phase: str, result: object) -> None:
        # The recipe may have supplied its saved genre before the picker loaded.
        picker = self.rule_text["genre_branch"]
        present = {tag_key(picker.itemData(index)) for index in range(1, picker.count())}
        for name in cast(tuple[str, ...], result):
            if tag_key(name) not in present:
                picker.addItem(name, name)
        self._controls()

    def _add_range_fields(self, form: QFormLayout, axis: str, label: str) -> None:
        row = QWidget(self.editor)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        minimum, maximum = QLineEdit(row), QLineEdit(row)
        for field, bound in ((minimum, "Minimum"), (maximum, "Maximum")):
            field.setAccessibleName(f"{bound} {label} score")
            field.setPlaceholderText(bound)
            field.setMaxLength(32)
            field.textChanged.connect(self._edited)
            layout.addWidget(field)
        self.range_fields[axis] = minimum, maximum
        self._range_rows[axis] = row
        form.addRow(f"{label} range", row)

    def _spin(
        self, form: QFormLayout, label: str, maximum: int, *, minimum: int, value: int = 0
    ) -> QSpinBox:
        field = QSpinBox(self)
        field.setAccessibleName(label)
        field.setRange(minimum, maximum)
        field.setValue(value)
        if minimum == 0:
            field.setSpecialValueText("Any")
        field.valueChanged.connect(self._edited)
        form.addRow(label, field)
        return field

    def _bpm_field(self, form: QFormLayout, label: str) -> QDoubleSpinBox:
        field = QDoubleSpinBox(self)
        field.setAccessibleName(label)
        field.setDecimals(1)
        field.setRange(0, 999)
        field.setSpecialValueText("Any")
        field.valueChanged.connect(self._edited)
        form.addRow(label, field)
        return field

    def _order(self, boxes: QHBoxLayout, title: str, role: str) -> QTableWidget:
        card = QWidget(self)
        self._order_cards[role] = card
        column = QVBoxLayout(card)
        column.setContentsMargins(0, 0, 0, 0)
        heading = self._label(title)
        heading.setProperty("typeStyle", "heading")
        column.addWidget(heading)
        columns = _PLAYLIST_COLUMNS + _MEASUREMENT_COLUMNS
        table = QTableWidget(0, len(columns), self)
        table.setObjectName("plexPlaylistOrder")
        table.setAccessibleName(title)
        table.setHorizontalHeaderLabels(columns)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().hide()
        table.setColumnWidth(0, 65)
        table.setColumnWidth(3, 105)
        for section, width in enumerate((48, 63, 66), start=len(_PLAYLIST_COLUMNS)):
            table.setColumnWidth(section, width)
        fit_table(table, _ORDER_FIT)
        remember_table_layout(table, self._layout_factory, f"plex-playlist-order-{role}")
        for section in range(len(_PLAYLIST_COLUMNS), len(columns)):
            table.setColumnHidden(section, True)
        empty = self._label(_EMPTY_ORDERS[role][0])
        empty.setParent(table.viewport())
        empty.setProperty("typeStyle", "caption")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        overlay = QVBoxLayout(table.viewport())
        overlay.addWidget(empty)
        self._empty_orders[role] = empty
        column.addWidget(table, 1)
        boxes.addWidget(card, 1)
        return table

    def _button(self, row: QHBoxLayout, text: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(text, self, autoDefault=False)
        button.setMinimumHeight(24)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def _invoke(
        self,
        phase: str,
        operation: str,
        args: Document,
        *,
        then: tuple[str, Document] | None = None,
    ) -> None:
        """One call off the GUI thread (``then``: a second call after it, whose answer is
        shown)."""

        saved, factory, paths = self._service, self._factory, self._paths
        show_selection = self._from_selection and bool(paths)
        recipe_job = phase in _RECIPE_JOB_LABELS
        cancel, can_cancel, closing = self._recipe_cancel, self._recipe_can_cancel, self._closing
        if recipe_job and isinstance(saved, ToolServerService):
            cancel.clear()
            can_cancel.clear()
            self.status.setText(_RECIPE_JOB_LABELS[phase])

        def observe(run: Mapping[str, Any]) -> None:
            controls = run.get("controls")
            if isinstance(controls, Mapping) and controls.get("cancel"):
                can_cancel.set()
            else:
                can_cancel.clear()

        def work(progress: Progress) -> tuple[ToolService, Document]:
            service = saved or factory()
            if not isinstance(service, ToolServerService):
                permits_write = getattr(service, "derived_writes_allowed", None)
                if phase != "list" and callable(permits_write) and not permits_write():
                    raise ValueError("The database writer changed. Reopen Plex playlists.")
                service.operation_runs.background = True
            if (
                phase == "save"
                and not args["recipe"].get("rule")
                and not args["recipe"].get("track_ids")
            ):
                args["recipe"]["track_ids"] = _selected_ids(service, paths)
            if recipe_job and isinstance(service, ToolServerService):
                try:
                    answer = service.follow_playlist_recipe(
                        operation,
                        args,
                        progress=progress,
                        control=lambda: "cancel" if cancel.is_set() else None,
                        on_document=observe,
                        reconnect_while=lambda: not closing.is_set(),
                    )
                except DesktopRunUnconfirmed as error:
                    answer = {"unconfirmed": str(error)}
            else:
                answer = service.invoke(operation, args)
            if phase == "list" and show_selection:
                answer["selection_tracks"] = _selected_tracks(service, paths)
            if then is not None:
                answer = service.invoke(*then)
            return service, answer

        self._runner.start(phase, work)

    @Slot(str, int, int, str)
    def _recipe_progress(self, phase: str, done: int, total: int, message: str) -> None:
        if phase in _RECIPE_JOB_LABELS:
            self.status.setText(message)
            self.progress.setVisible(total > 0)
            if total > 0:
                self.progress.setValue(round(100 * max(0, min(done, total)) / total))
            self._controls()

    @Slot()
    def _cancel_recipe(self) -> None:
        if self._recipe_can_cancel.is_set():
            self._recipe_cancel.set()
            self.status.setText("Asking the automation server to cancel before the write.")
            self._controls()

    def _refresh(self) -> None:
        self._invoke("list", _OPERATIONS + "list", {"include_targets": True})

    @Slot()
    def _choose(self) -> None:
        if self._updating:
            return
        self._showing_change = False
        self._updating = True
        data = self._recipes.get(self.recipe.currentData(), {})
        self.name.setText(data.get("name", ""))
        self._draft_ids = tuple(data.get("track_ids", ()))
        self.source.setCurrentIndex(
            1 if self._draft_ids or (self._from_selection and self._paths and not data) else 0
        )
        default_filter = (
            None if self._initial_filter is None else self._initial_filter.model_dump(mode="json")
        )
        self._source_filter = (
            (data.get("rule") or {}).get("source_filter") if data else default_filter
        )
        rule = data.get("rule") or {}
        sort = data.get("sort") or {}
        self._seed = sort.get("seed")
        order = sort.get("field") or (rule.get("order") if not data.get("playlist_key") else None)
        self.create_order.setCurrentIndex(max(0, self.create_order.findData(order)))
        self.order_direction.setCurrentIndex(1 if sort.get("descending") else 0)
        file_path = data.get("file_path")
        self.file_target.setText(file_path or "")
        key = _FILE_TARGET if file_path else data.get("playlist_key")
        index = self.target.findData(key)
        if key and index < 0:
            label = "Playlist file" if file_path else f"Unavailable playlist #{key}"
            self.target.addItem(label, key)
            index = self.target.count() - 1
        self.target.setCurrentIndex(max(0, index))
        for field, widget in self.rule_text.items():
            value = (
                _NUMERIC_RANGE
                if field in self.range_fields and rule.get(f"{field}_range") is not None
                else rule.get(field)
            )
            index = 0
            if value:
                index = next(
                    (
                        item
                        for item in range(1, widget.count())
                        if tag_key(widget.itemData(item)) == tag_key(value)
                    ),
                    -1,
                )
                if index < 0:
                    widget.addItem(value, value)
                    index = widget.count() - 1
            widget.setCurrentIndex(index)
        for axis, (minimum, maximum) in self.range_fields.items():
            bounds = rule.get(f"{axis}_range")
            minimum.setText(str(bounds["min"]) if bounds is not None else "")
            maximum.setText(str(bounds["max"]) if bounds is not None else "")
        decade = rule.get("decade")
        index = self.decade.findData(decade)
        if decade and index < 0:
            self.decade.addItem(f"{decade}s", decade)
            index = self.decade.count() - 1
        self.decade.setCurrentIndex(max(0, index))
        for field, editor in self.rule_number.items():
            editor.setValue(float(rule.get(field) or 0))
        self.fixed.setChecked(bool(rule.get("recently_fixed")))
        self.days.setValue(rule.get("fixed_days", 30))
        self.metadata_rules.set_rules(rule.get("metadata", []))
        self.playlist_order.setCurrentIndex(
            max(0, self.playlist_order.findData(rule.get("order", "as_listed")))
        )
        self._updating = False
        self._dirty = False
        self._clear_preview()

    def _new_recipe(self) -> None:
        if self.recipe.currentIndex() < 0:
            self._choose()
        else:
            self.recipe.setCurrentIndex(-1)
        self.name.setFocus()

    @Slot()
    def _edited(self) -> None:
        if self._updating:
            return
        self._dirty = True
        self._showing_change = False
        self._clear_preview()

    def _clear_preview(self) -> None:
        self._preview = {}
        self.before.setRowCount(0)
        self.after.setRowCount(0)
        self._layout_orders()
        creating = self.target.currentData() is None
        for role, empty in self._empty_orders.items():
            empty.setText(_EMPTY_ORDERS["create" if creating and role == "before" else role][0])
            empty.show()
        self.change_summary.hide()
        self.order_summary.hide()
        self._show_fixed_selection()
        self._controls()

    @Slot(int)
    def _choose_new_order(self, index: int) -> None:
        if self.create_order.itemData(index) == "random":
            self._seed = self._shuffle_seed()
        self._edited()

    def _browse_file_target(self) -> None:
        start = self.file_target.text().strip() or self._default_file_folder
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Choose playlist file",
            start,
            "M3U playlist (*.m3u)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self.file_target.setText(path if Path(path).suffix else f"{path}.m3u")

    def _show_field_order(self) -> bool:
        return (
            self.target.currentData() in {None, _FILE_TARGET}
            or self.create_order.currentData() != "as_listed"
        )

    def _show_fixed_selection(self) -> None:
        creating = self.target.currentData() is None
        if not creating or self.source.currentData() != "selection":
            return
        selected = self._selection_tracks
        if self._draft_ids and self._draft_ids != tuple(row["id"] for row in selected):
            return
        self.before.setRowCount(len(selected))
        self._empty_orders["before"].setVisible(not selected)
        for index, track in enumerate(selected):
            for column, value in enumerate((str(index + 1), track["title"], track["artist"] or "")):
                self.before.setItem(index, column, QTableWidgetItem(value))

    def _save(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        data: Document = {"name": self.name.text()}
        if self.target.currentData() == _FILE_TARGET:
            file_path = self.file_target.text().strip()
            if not Path(file_path).is_absolute() or Path(file_path).suffix.lower() != ".m3u":
                self.status.setText("Choose an absolute path ending in .m3u.")
                return
            data["file_path"] = file_path
        else:
            data["playlist_key"] = self.target.currentData()
        by_rule = self.source.currentData() == "rules"
        order = (
            self.create_order.currentData()
            if self._show_field_order()
            else self.playlist_order.currentData()
        )
        if order not in {"as_listed", "key_and_energy"}:
            if order == "random" and self._seed is None:
                self._seed = self._shuffle_seed()
            data["sort"] = PlaylistRecipeSort.model_validate(
                {
                    "field": order,
                    "descending": order != "random" and bool(self.order_direction.currentData()),
                    "seed": self._seed if order == "random" else None,
                }
            ).model_dump(mode="json")
        if by_rule:
            data["rule"] = {
                **{
                    key: widget.currentData()
                    for key, widget in self.rule_text.items()
                    if widget.currentData() is not None
                },
                **{
                    key: widget.value()
                    for key, widget in self.rule_number.items()
                    if widget.value()
                },
                "decade": self.decade.currentData(),
                "recently_fixed": self.fixed.isChecked(),
                "fixed_days": self.days.value(),
            }
            if order == "key_and_energy":
                data["rule"]["order"] = "key_and_energy"
            if self._source_filter is not None:
                data["rule"]["source_filter"] = self._source_filter
            try:
                metadata = self.metadata_rules.rules()
            except ValueError as error:
                self.status.setText(str(error))
                return
            if metadata:
                data["rule"]["metadata"] = metadata
            for axis, (minimum, maximum) in self.range_fields.items():
                if data["rule"].get(axis) != _NUMERIC_RANGE:
                    continue
                try:
                    bounds = PlaylistAxisRange(min=float(minimum.text()), max=float(maximum.text()))
                except (OverflowError, ValueError):
                    self.status.setText(
                        f"Enter finite {axis} bounds with the minimum at or below the maximum."
                    )
                    return
                del data["rule"][axis]
                data["rule"][f"{axis}_range"] = bounds.model_dump(mode="json")
        else:
            data["track_ids"] = list(self._draft_ids)
        self._invoke(
            "save",
            _OPERATIONS + "save",
            {
                "recipe": data,
                "recipe_id": self.recipe.currentData(),
            },
        )

    def _make_preview(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        self._invoke("preview", _OPERATIONS + "preview", {"recipe_id": self.recipe.currentData()})

    def _preview_delete(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        self._invoke(
            "delete_preview",
            _OPERATIONS + "delete.preview",
            {"recipe_id": self.recipe.currentData()},
        )

    def _confirm_delete(self, preview: Document) -> None:
        if self._embedded and not self.isVisible():
            self.status.setText("Return to Plex playlists and preview the recipe deletion again.")
            return
        self._clear_preview()
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title="Delete recipe",
                summary=f"Remove {preview['name']} from your saved recipes?",
                rows=(),
                steps=("Keep the Plex playlist and its change history.",),
                reversibility="You can create the recipe again.",
                confirm_label="Delete recipe",
                eyebrow="Changes saved recipes",
            ),
        ):
            self._invoke(
                "delete",
                _OPERATIONS + "delete",
                {"recipe_id": preview["recipe_id"], "confirmation_id": preview["confirmation_id"]},
            )

    def _apply(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        preview = self._preview
        if not preview.get("confirmation_id"):
            self.status.setText("Preview the playlist order before applying it.")
            return
        recipe = self.recipe.currentData()
        before, after = preview["before"], preview["after"]
        file_path = preview.get("file_path")
        steps = (
            ["Verify the current file and confirm the saved order after writing."]
            if file_path
            else ["Verify the current order, then read back each Plex change."]
        )
        change_rows = [ChangeRow("Playlist", "Track count", str(len(before)), str(len(after)))]
        if file_path:
            change_rows.insert(0, ChangeRow("Playlist", "File", "", file_path))
            steps.append(preview["note"])
        if omitted := preview.get("omitted_tracks"):
            steps.append(f"Leave out {plural(omitted, 'matching track')} beyond the preview.")
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title="Apply playlist file" if file_path else "Apply Plex playlist",
                summary=f"Confirm the proposed order for {preview['name']}.",
                rows=tuple(change_rows),
                steps=tuple(steps),
                reversibility="The change history can restore the previous playlist.",
                confirm_label="Apply playlist",
                eyebrow="Changes a playlist file" if file_path else "Changes a Plex playlist",
            ),
        ):
            if report_blocker(self._playlist_busy_reason(), self.status.setText):
                return
            if self._preview is not preview or self.recipe.currentData() != recipe:
                self.status.setText("The recipe changed. Preview it again.")
                return
            if reason := self._blocker():
                self.status.setText(reason)
                return
            self.status.setText(
                "Writing the confirmed playlist file."
                if file_path
                else "Applying the confirmed order in Plex."
            )
            self._invoke(
                "execute",
                _OPERATIONS + "execute",
                {
                    "recipe_id": recipe,
                    "confirmation_id": preview["confirmation_id"],
                },
            )

    def _undo(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        item = self.changes.currentData()
        if not item:
            self.status.setText("Choose a playlist change to undo.")
            return
        file_path = item["started"].get("file_path")
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title="Undo playlist file change" if file_path else "Undo Plex playlist change",
                summary=file_path or item["started"]["title"],
                rows=(),
                steps=("Verify the current playlist before restoring its prior contents.",),
                confirm_label="Undo change",
                eyebrow="Changes a playlist file" if file_path else "Changes a Plex playlist",
            ),
        ):
            if report_blocker(self._playlist_busy_reason(), self.status.setText):
                return
            if self.changes.currentData() != item:
                self.status.setText("The selected change is different. Choose it again.")
                return
            if reason := self._blocker():
                self.status.setText(reason)
                return
            self._invoke("undo", _OPERATIONS + "undo", {"change_id": item["id"]})

    def _start_read(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if self._from_selection:
            self.status.setText("Open Plex playlists from Tools to read tags across the Library.")
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        if (self._run.get("controls") or {}).get("resume") and "run_id" in self._run:
            # 0.8.61: Start asks first when the last tag read is paused.
            choice = run_start_choice(
                self, "Reading BPM, key and mood tags", self._run, unit="files"
            )
            if choice == "continue":
                self._run_action("resume")
                return
            if choice != "start_over":
                return
            if report_blocker(self._playlist_busy_reason(), self.status.setText):
                return
            # Start over: the paused read's progress is discarded first.
            self._invoke(
                "run",
                "operations.runs.cancel",
                {"run_id": str(self._run["run_id"])},
                then=(_TAG_READ, {}),
            )
            return
        self._invoke("run", _TAG_READ, {})

    def _run_action(self, action: str) -> None:
        if self._runner.busy:
            self.status.setText(self._playlist_busy_reason())
            return
        if "run_id" not in self._run:
            self.status.setText("There is no playlist tag read to control.")
            return
        self._invoke("run", f"operations.runs.{action}", {"run_id": self._run["run_id"]})

    def _cancel_read(self) -> None:
        """0.8.61: Cancel asks first, then discards the tag read's progress."""

        if confirm_run_cancel(self, "Reading BPM, key and mood tags", self._run, unit="files"):
            self._run_action("cancel")

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        self._service, result = cast("tuple[ToolService, Document]", outcome)
        if phase in _RECIPE_JOB_LABELS:
            self.progress.hide()
            self._recipe_can_cancel.clear()
            if message := result.get("unconfirmed"):
                if phase == "execute":
                    self._clear_preview()
                self.status.setText(str(message))
                self._controls()
                return
            if result.get("cancelled"):
                self.status.setText("The playlist request was cancelled.")
                self._controls()
                return
        if phase == "list":
            self._fill_lists(result)
        elif phase == "preview":
            self._show_preview(result)
        elif phase == "delete_preview":
            self._confirm_delete(result)
        elif phase == "delete":
            del self._recipes[result["recipe_id"]]
            self.recipe.removeItem(self.recipe.findData(result["recipe_id"]))
            self.recipe.setCurrentIndex(-1)
            self.status.setText(
                "Recipe deleted. The Plex playlist and its history are still available."
            )
        elif phase == "run":
            self._show_run(result)
        else:
            message = {
                "save": "Recipe saved. Preview its current playlist.",
                "execute": "Plex verified the playlist order.",
                "undo": "Plex playlist change was restored.",
            }[phase]
            if result.get("file_path"):
                message = (
                    "Playlist file verified. Navidrome picks it up at its next scan."
                    if phase == "execute"
                    else "Playlist file change was restored."
                    if phase == "undo"
                    else message
                )
            if result.get("check_new_playlist_in_plex"):
                message = "Plex did not return the new playlist identity. Check its name in Plex."
            if phase == "save":
                self._recipes[result["recipe_id"]] = result
                self.recipe.blockSignals(True)
                index = self.recipe.findData(result["recipe_id"])
                if index < 0:
                    self.recipe.addItem(result["name"], result["recipe_id"])
                    self.recipe.show()
                    index = self.recipe.count() - 1
                else:
                    self.recipe.setItemText(index, result["name"])
                self.recipe.setCurrentIndex(index)
                self.recipe.blockSignals(False)
                self._choose()
            else:
                change_id = result.get("change_id")
                if phase == "execute" and isinstance(change_id, str):
                    title = str(self._preview.get("name") or "Confirmed playlist change")
                    item: Document = {"id": change_id, "started": {"title": title}}
                    if file_path := result.get("file_path"):
                        item["started"]["file_path"] = file_path
                    self.changes.insertItem(0, f"{title} · Applied", item)
                    self.changes.setCurrentIndex(0)
                self._clear_preview()
                self._showing_change = True
                self._refresh()
            self.status.setText(message)
        self._controls()

    def _fill_lists(self, result: Document) -> None:
        if self.status.text() == _LOADING_PLAYLISTS:
            self.status.clear()
            if result.get("plex_targets_unavailable"):
                self.status.setText("Plex targets are unavailable. You can choose a playlist file.")
        old = self.recipe.currentData()
        self._updating = True
        self.recipe.clear()
        self._selection_tracks = tuple(result.get("selection_tracks", ()))
        self._recipes = {item["recipe_id"]: item for item in result["recipes"]}
        for recipe_id, data in self._recipes.items():
            self.recipe.addItem(data["name"], recipe_id)
        self.target.clear()
        self.target.addItem("New playlist", None)
        self._default_file_folder = result.get("default_file_folder", "")
        if result.get("file_destination_available"):
            self.target.addItem("Playlist file", _FILE_TARGET)
        for target in result["targets"]:
            self.target.addItem(
                f"{target['title']} · #{target['rating_key']}", target["rating_key"]
            )
        self.decade.clear()
        self.decade.addItem("Any", None)
        for decade in result.get("decades", ()):
            self.decade.addItem(f"{decade}s", decade)
        self.changes.clear()
        for item in result["changes"]:
            if item["state"] not in {"UNDONE", "ABANDONED"}:
                state = "Applied" if item["state"] == "EDITED" else "Needs recovery"
                self.changes.addItem(f"{item['started']['title']} · {state}", item)
        if self.changes.count():
            self.changes.setCurrentIndex(0)
        self.recipe.setCurrentIndex(self.recipe.findData(old) if old else -1)
        self.recipe.setVisible(bool(self._recipes))
        self._updating = False
        showing_change = self._showing_change
        self._choose()
        self._showing_change = showing_change

    def _show_preview(self, result: Document) -> None:
        self._preview = result
        before, after = result.get("before", ()), result.get("after", ())
        rows, counts = _playlist_changes(before, after)
        ready = result["status"] in {"ready", "unchanged"}
        has_counts = "match_count" in result and "kept_count" in result
        summary = (
            [
                f"{plural(result['match_count'], 'match', 'matches')}, "
                f"{result['kept_count']:,} in "
                + ("playlist order" if self.target.currentData() is None else "proposed order")
            ]
            if has_counts
            else []
        )
        if ready:
            summary.extend(f"{count:,} {kind}" for kind, count in counts.items())
        summary.extend(
            f"No confirmed {name} band on {plural(result[key], 'track')}"
            for name, key in (("Energy", "unknown_energy"), ("Valence", "unknown_valence"))
            if key in result
        )
        summary.extend(
            f"{name} score unavailable on {plural(result[key], 'track')}"
            for name, key in (("Energy", "unmeasured_energy"), ("Valence", "unmeasured_valence"))
            if key in result
        )
        self.change_summary.setText(" · ".join(summary))
        self.change_summary.setVisible(ready or has_counts)
        ordering = result.get("order_summary")
        self.order_summary.setVisible(ready and ordering is not None)
        self._layout_orders()
        if ordering is not None:
            self.order_summary.setText(
                _ordering_summary(
                    ordering,
                    result["omitted_tracks"],
                    int(result.get("measured_order_facts") or 0),
                )
            )
        self.ensurePolished()
        dark = self.palette().color(QPalette.ColorRole.WindowText).lightnessF() >= 0.5
        tokens = THEME_TOKENS["midnight" if dark else "light"]
        icons = {
            label: action_icon(name, color=QColor(tokens[tone]), size=16)
            for label, (name, tone) in _CHANGE_ICONS.items()
        }
        creating = self.target.currentData() is None
        displays: tuple[tuple[QTableWidget, str, str], ...] = (
            (self.before, "before", "after" if creating else "before"),
        )
        if not creating:
            displays += ((self.after, "after", "after"),)
        for table, role, name in displays:
            tracks = result.get(name, ())
            table.setRowCount(len(tracks))
            empty = self._empty_orders[role]
            empty.setText(_EMPTY_ORDERS["create" if creating else name][int(ready)])
            empty.setVisible(not tracks)
            for index, item in enumerate(tracks):
                words: tuple[str, ...] = (
                    str(index + 1),
                    item.get("title") or _playlist_row_key(item),
                    item.get("artist") or "",
                    rows[_playlist_row_key(item)],
                )
                if name == "after" and ordering is not None:
                    words += (
                        item.get("camelot_key") or "Unknown",
                        _measured_number(item.get("bpm")),
                        _measured_number(item.get("energy")),
                    )
                for column, word in enumerate(words):
                    cell = QTableWidgetItem(word)
                    tooltip = word
                    if column == 1:
                        reference = (
                            f"Plex #{item['rating_key']}" if "rating_key" in item else item["path"]
                        )
                        tooltip = f"{word}\n{reference}"
                    if column == 4 and item.get("camelot_key") and item.get("musical_key"):
                        tooltip = f"{word}\nStored key: {item['musical_key']}"
                    # 0.8.64: a value measured from the audio because the file has no tag.
                    measured_value = {4: "key", 5: "bpm"}.get(column)
                    if (
                        name == "after"
                        and measured_value
                        and measured_value in (item.get("retained") or ())
                    ):
                        tooltip = f"{word}\n{RETAINED_NOTE}"
                        cell.setText(f"{word} (unconfirmed)")
                    elif (
                        name == "after"
                        and measured_value is not None
                        and measured_value in (item.get("measured") or ())
                    ):
                        what = "key" if measured_value == "key" else "BPM"
                        tooltip = f"{tooltip}\nMeasured from the audio: the file has no {what} tag."
                        word = f"{word} (measured)"
                        cell.setText(word)
                    if column >= 5:
                        cell.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    cell.setToolTip(tooltip)
                    if column == 3:
                        cell.setIcon(icons[word])
                    table.setItem(index, column, cell)
        unindexed = result.get("unindexed", 0)
        missing_order_tags = result.get("missing_order_tags", 0)
        if unindexed or missing_order_tags:
            # The attention style (amber is only for controls that change files).
            self.warning_icon.setPixmap(state_glyph_pixmap("warning", QColor(tokens["text2"]), 18))
            if unindexed:
                text = (
                    f"Unread tags on {plural(unindexed, 'track')} could affect this recipe. "
                    "Read the tags to confirm which tracks belong."
                )
            else:
                text = (
                    f"BPM or key is unavailable for {plural(missing_order_tags, 'track')}. "
                    "Read any still-unread tags, then preview again."
                )
            self.warning_text.setText(text)
            self.status.clear()
        elif result.get("reason"):
            self.status.setText(result["reason"])
        elif result["status"] == "unchanged":
            self.status.setText("The playlist already matches this recipe.")
        elif result.get("file_path"):
            self.status.setText(f"{result['file_path']}\n{result['note']}")
        else:
            self.status.clear()

    def _layout_orders(self) -> None:
        measured = self._preview.get("order_summary") is not None
        measured_table = self.before if self.target.currentData() is None else self.after
        for table in (self.before, self.after):
            for column in range(len(_PLAYLIST_COLUMNS), table.columnCount()):
                table.setColumnHidden(column, not (measured and table is measured_table))
        # Leave room for all three measurement columns beside both titles on a wide display.
        stacked = measured and self.width() < 1400
        direction = (
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        if self._tables.direction() != direction:
            self._tables.setDirection(direction)
        self._tables.setStretch(0, 2 if measured else 1)
        self._tables.setStretch(1, 3 if measured else 1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._preview.get("order_summary") is not None:
            self._orders_timer.start()

    def _show_run(self, result: Document) -> None:
        self._run = result
        active = result.get("status") in _ACTIVE
        if active:
            self._timer.start()
        else:
            self._timer.stop()
        progress = result.get("progress") or {}
        self.progress.setVisible(active)
        self.progress.setValue(round(progress.get("percent") or 0))
        if active:
            # 0.8.61: "X of Y files done · N%" and the time left ("Estimating…" at first).
            line = run_line(
                progress.get("done"),
                progress.get("total"),
                unit="files",
                eta_seconds=progress.get("eta_seconds"),
                running=result.get("status") == "running",
            )
            eta = progress.get("eta_seconds")
            if not line and isinstance(eta, int | float):
                line = time_left_text(float(eta))
            self.status.setText(f"Reading file tags · {line}" if line else "Reading file tags")
        elif result.get("status") == "completed":
            self.status.setText("Tag read complete. Preview the recipe again.")
        elif result.get("status") == "paused":
            self.status.setText("Tag read paused. Continue goes on where it paused.")
        elif result.get("status") == "cancelled":
            self.status.setText("Tag read cancelled. The next read starts from the beginning.")
        else:
            self.status.setText(f"Tag read {result.get('status', 'finished')}.")
        self._controls()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase in _RECIPE_JOB_LABELS:
            self.progress.hide()
            self._recipe_can_cancel.clear()
        if phase == "list" and self._showing_change and self.status.text():
            self.status.setText(f"{self.status.text()} The rest of change history is unavailable.")
        else:
            self.status.setText(message)
        if phase in {"execute", "undo"}:
            self._refresh()
        if phase == "run":
            self._timer.stop()
        self._controls()

    @Slot()
    def _controls(self) -> None:
        active = self._run.get("status") in _ACTIVE
        controls = self._run.get("controls") or {}
        available = self.available
        if self._pending_scope is not None:
            if available:
                # The runner emits busy_changed before delivering its result. Finish that
                # callback first so it cannot repopulate the new scope with old values.
                QTimer.singleShot(0, self, self._reload_waiting_scope)
                available = False
            else:
                self.status.setText(
                    f"Your new selection waits until {self._playlist_busy_task()} finishes."
                )
        self.editor.setEnabled(available)
        self._form.setRowVisible(self.file_target_row, self.target.currentData() == _FILE_TARGET)
        by_rule = self.source.currentData() == "rules"
        for field in (
            self.rules_heading,
            *self.rule_text.values(),
            *self.rule_number.values(),
            self.decade,
            self.fixed,
            self.metadata_rules,
            self.order_fields,
        ):
            self._form.setRowVisible(field, by_rule)
        creating = self.target.currentData() is None
        self._order_cards["after"].setVisible(not creating)
        legacy_index = self.create_order.findData("key_and_energy")
        self._create_order_model.item(legacy_index).setEnabled(by_rule)
        if not by_rule and self.create_order.currentIndex() == legacy_index:
            self.create_order.setCurrentIndex(0)
        field_order = self._show_field_order()
        self._form.setRowVisible(self.order_fields, field_order or by_rule)
        self.create_order.setVisible(field_order)
        self.playlist_order.setVisible(not field_order and by_rule)
        self.order_direction.setVisible(field_order)
        self.order_direction.setEnabled(
            available
            and self.create_order.currentData() not in {"as_listed", "random", "key_and_energy"}
        )
        imported = self._source_filter
        self.source_filter_label.setVisible(by_rule and imported is not None)
        if imported is not None:
            origin = "Library" if imported["source"] == "library" else "Review"
            self.source_filter_label.setText(
                f"Uses the {origin} filter from when you opened this recipe."
            )
        numeric = False
        for axis, row in self._range_rows.items():
            show_range = by_rule and self.rule_text[axis].currentData() == _NUMERIC_RANGE
            self._form.setRowVisible(row, show_range)
            numeric |= show_range
        self._form.setRowVisible(self.range_note, numeric)
        self._form.setRowVisible(
            self.no_band_note,
            by_rule
            and any(self.rule_text[axis].currentData() == "Unknown" for axis in self._range_rows),
        )
        show_days = by_rule and self.fixed.isChecked()
        self._form.setRowVisible(self.days, show_days)
        self.days.setEnabled(available and show_days)
        self.selection_count.setVisible(not by_rule)
        self.selection_count.setText(
            f"{len(self._draft_ids or self._paths):,} selected Library tracks"
        )
        reason = self._playlist_busy_reason()
        set_action_blocker(self.save_button, reason, enabled=bool(self.name.text().strip()))
        set_action_blocker(
            self.delete_recipe_button, reason, enabled=bool(self.recipe.currentData())
        )
        set_action_blocker(
            self.preview_button, reason, enabled=bool(self.recipe.currentData()) and not self._dirty
        )
        set_action_blocker(
            self.apply_button, reason, enabled=bool(self._preview.get("confirmation_id"))
        )
        self.changes.setEnabled(available and self.changes.count() > 0)
        set_action_blocker(self.undo_button, reason, enabled=self.changes.currentIndex() >= 0)
        self.warning.setVisible(
            bool(self._preview.get("unindexed") or self._preview.get("missing_order_tags"))
        )
        # 0.8.61: a paused read's Read asks Continue or Start over.
        self.read_button.setEnabled(available and not self._from_selection)
        self.read_button.setToolTip(
            reason
            or (
                "Open Plex playlists from Tools to read tags across the Library."
                if self._from_selection
                else "Read tags used by playlist recipes across the Library."
            )
        )
        self.pause_button.setVisible(active)
        self.pause_button.setEnabled(not self._runner.busy and bool(controls.get("pause")))
        self.cancel_button.setVisible(active or bool(controls.get("resume")))
        self.cancel_button.setEnabled(
            not self._runner.busy
            and bool(controls.get("cancel"))
            and self._run.get("control") != "cancel"
        )
        following_recipe = self._runner.phase in _RECIPE_JOB_LABELS and isinstance(
            self._service, ToolServerService
        )
        self.recipe_cancel_button.setVisible(following_recipe)
        self.recipe_cancel_button.setEnabled(
            following_recipe
            and self._recipe_can_cancel.is_set()
            and not self._recipe_cancel.is_set()
        )
        self.resume_button.setVisible(bool(controls.get("resume")))
        self.resume_button.setEnabled(available)
        self.close_button.setEnabled(available)
        self.availability_changed.emit(available)
        self.step_changed.emit(self._current_step())

    def _reload_waiting_scope(self) -> None:
        if self._pending_scope is not None and self.available:
            paths, from_selection, blocker, source_filter = self._pending_scope
            self.reload_scope(
                paths, from_selection=from_selection, blocker=blocker, source_filter=source_filter
            )

    def _current_step(self) -> int:
        phase = self._runner.phase
        if phase == "undo" or self._showing_change:
            return STEP_UNDO
        if phase == "execute":
            return STEP_APPLY
        if phase in {"preview", "delete_preview"} or self._preview:
            return STEP_PREVIEW
        if self.recipe.currentData() or self.name.text():
            return STEP_REVIEW
        return STEP_AUDIT

    def _release_service(self) -> None:
        self._timer.stop()
        service, self._service = self._service, None
        if service is not None and not isinstance(service, ToolServerService):
            service.operation_runs.stop()

    def shutdown(self) -> None:
        self._closing.set()
        self._pending_scope = None
        self._initial_read.stop()
        self._genre_loader.discard()
        self._runner.discard()
        self._release_service()

    def reject(self) -> None:
        if self.available and not self._embedded:
            self.shutdown()
            super().reject()


def _measured_number(value: float | None) -> str:
    return f"{value:.4g}" if value is not None else "Unknown"


def _ordering_summary(order: Document, omitted: int, measured: int = 0) -> str:
    transitions = order["measured_transitions"]
    parts = [
        (
            f"Compatible keys on {order['compatible_transitions']:,} of "
            f"{plural(transitions, 'measured transition')}"
        )
        if transitions
        else "No transitions with all measurements"
    ]
    if order["max_bpm_change"] is not None:
        parts.append(f"Largest tempo change {order['max_bpm_change']:.4g} BPM")
    if order["max_energy_change"] is not None:
        parts.append(f"Largest Energy change {order['max_energy_change']:.4g}")
    if missing := order["missing_tracks"]:
        parts.append(
            f"Missing key, BPM or confident Energy on {plural(missing, 'track')} at the end"
        )
    if omitted:
        parts.append(f"{plural(omitted, 'track')} left out by the 500-track limit")
    if measured:
        # 0.8.64: tracks without a BPM or key tag are ordered by their measurement.
        parts.append(f"BPM or key measured from the audio on {plural(measured, 'track')}")
    return " · ".join(parts)


def _playlist_row_key(track: Document) -> str:
    return track["rating_key"] if "rating_key" in track else normalize_path(track["path"])


def _playlist_changes(
    before: tuple[Document, ...] | list[Document],
    after: tuple[Document, ...] | list[Document],
) -> tuple[dict[str, str], dict[str, int]]:
    old = tuple(_playlist_row_key(row) for row in before)
    new = tuple(_playlist_row_key(row) for row in after)
    common = set(old) & set(new)
    old_positions = {key: index for index, key in enumerate(k for k in old if k in common)}
    new_positions = {key: index for index, key in enumerate(k for k in new if k in common)}
    moved = {key for key in common if old_positions[key] != new_positions[key]}
    added, removed, kept = set(new) - common, set(old) - common, common - moved
    markers = {
        **dict.fromkeys(added, "Added"),
        **dict.fromkeys(removed, "Removed"),
        **dict.fromkeys(kept, "Kept"),
        **dict.fromkeys(moved, "Moved"),
    }
    return markers, {
        "added": len(added),
        "removed": len(removed),
        "kept": len(kept),
        "moved": len(moved),
    }


def _selected_ids(service: ToolService, paths: tuple[Path, ...]) -> list[int]:
    return [int(row["id"]) for row in _selected_tracks(service, paths)]


def _selected_tracks(service: ToolService, paths: tuple[Path, ...]) -> list[Document]:
    if not 1 <= len(paths) <= 500:
        raise ValueError("Select 1 to 500 scanned tracks in Library.")
    model = InventoryRecordModel
    selected = [normalize_path(path) for path in paths]
    with service.session_factory() as session:
        found = {
            row.normalized_path: {
                "id": row.id,
                "title": row.title or Path(row.path).stem,
                "artist": row.artist,
            }
            for row in session.execute(
                select(
                    model.normalized_path, model.id, model.path, model.title, model.artist
                ).where(model.normalized_path.in_(selected))
            )
        }
    if len(found) != len(selected):
        raise ValueError("A selected Library track is no longer available.")
    return [found[key] for key in selected]

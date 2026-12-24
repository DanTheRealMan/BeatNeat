"""Review and confirm exact Plex playlist recipes from the desktop."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from secrets import randbits
from threading import Event
from typing import Any, cast

from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QPalette,
    QResizeEvent,
    QStandardItemModel,
)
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
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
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
from beatneat.domain.musical_tag_values import MOODS
from beatneat.domain.playlist_order import CAMELOT_KEYS
from beatneat.domain.playlist_recipe_fields import PLAYLIST_FIELD_LABELS, PlaylistRecipeSort
from beatneat.domain.playlist_source_filters import PlaylistSourceFilter
from beatneat.domain.plex_playlist_recipe import PlaylistAxisRange
from beatneat.messages import current_catalog, display_number, using_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.action_icons import action_icon, set_action_icon, state_glyph_pixmap
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.m3u_playlist_panel import M3uPanel, m3u_confirmation, skipped_lines
from beatneat.ui.playlist_metadata_editor import PlaylistMetadataEditor, field_label
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.setting_info import INFO_BUTTON_SIZE
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.theme_restyle import repolish
from beatneat.ui.tool_run import STEP_APPLY, STEP_AUDIT, STEP_PREVIEW, STEP_REVIEW, STEP_UNDO
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

type Document = dict[str, Any]

_OPERATIONS = "plex.playlists.recipes."
_M3U = "plex.playlists.m3u."
_M3U_SOURCE = "m3u"
_FILE_TARGET = "file"
_TAG_READ = "plex.playlists.tags.read"
_RECIPE_JOB_LABELS = {
    "preview": words.RECIPE_EDITOR_PREVIEW_JOB,
    "execute": words.RECIPE_EDITOR_EXECUTE_JOB,
    "undo": words.RECIPE_EDITOR_UNDO_JOB,
    "delete_preview": words.RECIPE_EDITOR_DELETE_PREVIEW_JOB,
    "delete": words.RECIPE_EDITOR_DELETE_JOB,
}
_ORDER_FIT = TableFit(elastic={1: 10, 2: 6}, weights={1: 2.0, 2: 1.0})
_NUMERIC_RANGE = "numeric_range"
_ACTIVE = frozenset({"queued", "running"})
_CHANGE_ICONS = {
    "Added": ("add", "ok"),
    "Removed": ("remove", "danger"),
    "Kept": ("check", "muted"),
    "Moved": ("sync", "accent2"),
}
_EMPTY_ORDERS = {
    "before": (words.RECIPE_EDITOR_BEFORE_HINT, words.RECIPE_EDITOR_EMPTY),
    "after": (words.RECIPE_EDITOR_AFTER_HINT, words.RECIPE_EDITOR_NONE),
    "create": (words.RECIPE_EDITOR_ORDER_HINT, words.RECIPE_EDITOR_NONE),
}
_PLAYLIST_COLUMNS = (
    words.RECIPE_EDITOR_POSITION,
    words.RECIPE_EDITOR_TRACK,
    words.RECIPE_EDITOR_ARTIST,
    words.RECIPE_EDITOR_CHANGE,
)
_MEASUREMENT_COLUMNS = (
    words.RECIPE_EDITOR_KEY,
    words.RECIPE_EDITOR_BPM,
    words.RECIPE_EDITOR_ENERGY,
)


_CHANGE_NAMES = {
    "Added": words.RECIPE_PREVIEW_ADDED,
    "Removed": words.RECIPE_PREVIEW_REMOVED,
    "Kept": words.RECIPE_PREVIEW_KEPT,
    "Moved": words.RECIPE_PREVIEW_MOVED,
}
_CHANGE_COUNTS = {
    "added": words.RECIPE_PREVIEW_COUNT_ADDED,
    "removed": words.RECIPE_PREVIEW_COUNT_REMOVED,
    "kept": words.RECIPE_PREVIEW_COUNT_KEPT,
    "moved": words.RECIPE_PREVIEW_COUNT_MOVED,
}
_BANDS = {
    "Low": words.RECIPE_PREVIEW_LOW,
    "High": words.RECIPE_PREVIEW_HIGH,
    "Negative": words.RECIPE_PREVIEW_NEGATIVE,
    "Positive": words.RECIPE_PREVIEW_POSITIVE,
}
_MOODS = {
    "Upbeat": words.RECIPE_PREVIEW_UPBEAT,
    "Tense": words.RECIPE_PREVIEW_TENSE,
    "Calm": words.RECIPE_PREVIEW_CALM,
    "Melancholy": words.RECIPE_PREVIEW_MELANCHOLY,
}
_AXES = {"energy": words.RECIPE_FIELD_ENERGY, "valence": words.RECIPE_FIELD_VALENCE}


def _playlist_note(original: str) -> str:
    """Only the built-in recipe notices have translations. Keep other evidence verbatim."""
    for message in (
        words.SYNC_DIALOG_FILE_NOTE,
        words.SYNC_DIALOG_TOO_MANY,
        words.SYNC_DIALOG_FILE_TAGS,
        words.SYNC_DIALOG_RECIPE_TAGS,
    ):
        if original == message.text:
            return message()
    return original


class _WarningRow(QWidget):
    """0.9.7: a warning with its button beside it, or under the text when the row is too
    narrow for both, so the button stays on screen in a narrow window. The row never asks for
    more width than the button and a short line of text."""

    _TEXT_MIN = 160
    _TEXT_BESIDE = 280

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(10, 6, 10, 6)
        self._grid.setColumnStretch(1, 1)
        self._parts: tuple[QLabel, QLabel, QPushButton] | None = None
        self._beside: bool | None = None

    def set_parts(self, icon: QLabel, text: QLabel, button: QPushButton) -> None:
        self._parts = icon, text, button
        self._grid.addWidget(icon, 0, 0, Qt.AlignmentFlag.AlignTop)
        self._grid.addWidget(text, 0, 1)
        self._place(beside=True)

    @property
    def button_beside(self) -> bool:
        return bool(self._beside)

    def _fixed_width(self) -> int:
        if self._parts is None:
            return 0
        icon, _text, _button = self._parts
        margins = self._grid.contentsMargins()
        spacing = max(0, self._grid.horizontalSpacing())
        return margins.left() + margins.right() + icon.sizeHint().width() + spacing

    def _place(self, *, beside: bool) -> None:
        if self._parts is None or beside == self._beside:
            return
        self._beside = beside
        button = self._parts[2]
        self._grid.removeWidget(button)
        if beside:
            self._grid.addWidget(button, 0, 2, Qt.AlignmentFlag.AlignVCenter)
        else:
            self._grid.addWidget(button, 1, 1, Qt.AlignmentFlag.AlignLeft)
        self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        if self._parts is None:
            return hint
        button = self._parts[2].sizeHint().width()
        return QSize(self._fixed_width() + max(self._TEXT_MIN, button), hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        if self._parts is not None:
            spacing = max(0, self._grid.horizontalSpacing())
            needed = (
                self._fixed_width()
                + self._TEXT_BESIDE
                + spacing
                + self._parts[2].sizeHint().width()
            )
            self._place(beside=event.size().width() >= needed)
        super().resizeEvent(event)


class _PlaylistStatus(QLabel):
    """The first list response can retire its own notice only."""

    _loading = False
    # 0.9.8: a line about how the page opened that its first list response shows again.
    notice = ""

    def setText(self, text: str, /) -> None:
        self._loading = False
        super().setText(text)

    def clear(self) -> None:
        self._loading = False
        super().clear()

    def show_loading(self) -> None:
        self._loading = True
        super().setText(words.PLAYLISTS_LOADING())

    def finish_loading(self, *, targets_unavailable: bool) -> None:
        if self._loading:
            self.clear()
            if targets_unavailable:
                self.setText(words.RECIPE_EDITOR_UNAVAILABLE())
            elif self.notice:
                self.setText(self.notice)
            self.notice = ""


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
        self.setWindowTitle(words.RECIPE_EDITOR_TITLE())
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
        # 0.9.8: each order's heading (a new playlist's order is not its "Current order").
        self._order_headings: dict[str, QLabel] = {}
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
            heading = self._label(words.RECIPE_EDITOR_TITLE())
            heading.setProperty("typeStyle", "title")
            layout.addWidget(heading)
        setup = self._setup_row = QHBoxLayout()
        self.setup_prompt = self._label(words.RECIPE_EDITOR_CONNECT())
        self.setup_prompt.setProperty("typeStyle", "bodyStrong")
        self.setup_prompt.setContentsMargins(14, 0, 0, 0)
        self.setup_prompt.setWordWrap(False)
        setup.addWidget(self.setup_prompt)
        self.setup_button = QPushButton(words.LIBRARY_PLEX_SETUP(), self, autoDefault=False)
        self.setup_button.setAccessibleName(words.LIBRARY_PLEX_SETUP_NAME())
        self.setup_button.setMinimumHeight(28)
        self.setup_button.setProperty("kind", "primary")
        self.setup_button.setProperty("actionIcon", "settings")
        setup.addWidget(self.setup_button)
        setup.addStretch()
        layout.addLayout(setup)
        self._show_setup(False)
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
        self.recipe.setAccessibleName(words.RECIPE_EDITOR_SAVED())
        self.recipe.setPlaceholderText(words.RECIPE_EDITOR_CHOOSE_SAVED())
        self.recipe.setMinimumContentsLength(12)
        self.recipe.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recipe.currentIndexChanged.connect(self._choose)
        recipe_controls = QHBoxLayout()
        recipe_controls.setSpacing(6)
        recipe_controls.addWidget(self.recipe, 1)
        self.new_recipe_button = self._button(
            recipe_controls, words.RECIPE_EDITOR_NEW(), self._new_recipe
        )
        self.delete_recipe_button = self._button(
            recipe_controls, words.RECIPE_EDITOR_DELETE_PROMPT(), self._preview_delete
        )
        recipe_heading = self._label(words.RECIPE_EDITOR_RECIPE())
        recipe_heading.setProperty("typeStyle", "heading")
        form.addRow(recipe_heading)
        form.addRow(recipe_controls)
        self._recipe_rows = recipe_heading, recipe_controls
        self.name = self._text_field(form, words.RECIPE_EDITOR_NAME())
        self.target = QComboBox(self)
        self.target.setAccessibleName(words.RECIPE_EDITOR_DESTINATION())
        self.target.currentIndexChanged.connect(self._edited)
        form.addRow(words.RECIPE_EDITOR_TARGET(), self.target)
        self.file_target_row = QWidget(self)
        file_target_layout = QHBoxLayout(self.file_target_row)
        file_target_layout.setContentsMargins(0, 0, 0, 0)
        self.file_target = QLineEdit(self.file_target_row)
        self.file_target.setAccessibleName(words.RECIPE_EDITOR_PATH())
        self.file_target.setPlaceholderText(words.RECIPE_EDITOR_CHOOSE_FILE())
        self.file_target.textChanged.connect(self._edited)
        file_target_layout.addWidget(self.file_target, 1)
        self._button(file_target_layout, words.RECIPE_EDITOR_BROWSE(), self._browse_file_target)
        form.addRow(words.RECIPE_EDITOR_FILE_TARGET(), self.file_target_row)
        self.source = QComboBox(self)
        self.source.setAccessibleName(words.RECIPE_EDITOR_SOURCE())
        self.source.addItem(words.RECIPE_EDITOR_RULES_SOURCE(), "rules")
        self.source.addItem(words.RECIPE_EDITOR_APPROVED(), "selection")
        self.source.addItem(words.M3U_FROM(), _M3U_SOURCE)
        self.source.currentIndexChanged.connect(self._edited)
        form.addRow(words.M3U_SOURCE(), self.source)
        self._m3u: M3uPanel | None = None
        self.setAcceptDrops(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self._open_m3u = self.addAction(words.M3U_OPEN())
        self._open_m3u.triggered.connect(self._choose_m3u)
        self.selection_count = self._label("")
        form.addRow("", self.selection_count)
        self.source_filter_label = self._label("")
        self.source_filter_label.setAccessibleName(words.RECIPE_EDITOR_FILTER())
        form.addRow(self.source_filter_label)
        divider = QFrame(self)
        self._divider = divider
        divider.setFrameShape(QFrame.Shape.HLine)
        form.addRow(divider)
        self.rules_heading = self._label(words.RECIPE_EDITOR_RULES())
        self.rules_heading.setProperty("typeStyle", "heading")
        form.addRow(self.rules_heading)
        rules = form
        self.playlist_order = QComboBox(self)
        self.playlist_order.setAccessibleName(words.RECIPE_EDITOR_ORDER())
        self.playlist_order.addItem(words.RECIPE_EDITOR_LISTED(), "as_listed")
        self.playlist_order.addItem(words.RECIPE_EDITOR_KEY_ORDER(), "key_and_energy")
        self.playlist_order.setToolTip(words.RECIPE_EDITOR_PREFER())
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
        self.create_order.setAccessibleName(words.RECIPE_EDITOR_ORDER())
        self.create_order.addItem(words.RECIPE_EDITOR_LISTED(), "as_listed")
        self.create_order.addItem(words.RECIPE_EDITOR_RANDOM(), "random")
        self.create_order.addItem(words.RECIPE_EDITOR_KEY_ORDER(), "key_and_energy")
        for field in PLAYLIST_FIELD_LABELS:
            self.create_order.addItem(field_label(field), field)
        self.create_order.currentIndexChanged.connect(self._edited)
        self.create_order.activated.connect(self._choose_new_order)
        order_choices.addWidget(self.create_order)
        self.order_direction = QComboBox(self)
        self.order_direction.setAccessibleName(words.RECIPE_EDITOR_DIRECTION())
        self.order_direction.addItem(words.RECIPE_EDITOR_ASCENDING(), False)
        self.order_direction.addItem(words.RECIPE_EDITOR_DESCENDING(), True)
        self.order_direction.currentIndexChanged.connect(self._edited)
        order_choices.addWidget(self.order_direction)
        order_row.addLayout(order_choices, 1)
        self.order_info = QPushButton(self.order_fields)
        self.order_info.setObjectName("playlistOrderInfoButton")
        self.order_info.setProperty("settingInfo", True)
        self.order_info.setFixedSize(INFO_BUTTON_SIZE, INFO_BUTTON_SIZE)
        self.order_info.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.order_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.order_info.setAccessibleName(words.RECIPE_EDITOR_ABOUT_ORDER())
        self.order_info.setToolTip(words.RECIPE_EDITOR_ABOUT_ORDER())
        set_action_icon(self.order_info, "setting info", size=18)
        self.order_info.setIconSize(QSize(16, 16))
        self.order_info.clicked.connect(lambda: self._show_help("plex"))
        order_row.addWidget(self.order_info)
        rules.addRow(words.RECIPE_EDITOR_ORDER(), self.order_fields)
        self.rule_text = {
            "genre_branch": self._picker(rules, words.RECIPE_EDITOR_BRANCH(), ()),
            "musical_key": self._picker(
                rules,
                words.RECIPE_EDITOR_MUSICAL_KEY(),
                (
                    (f"{key} · {index}{mode}", key)
                    for index, pair in enumerate(CAMELOT_KEYS, 1)
                    for mode, spellings in zip(("A", "B"), pair, strict=True)
                    for key in spellings.split()
                ),
            ),
            "mood": self._picker(
                rules, words.RECIPE_EDITOR_MOOD(), ((_MOODS[mood](), mood) for mood in MOODS)
            ),
        }
        self.range_fields: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self._range_rows: dict[str, QWidget] = {}
        for axis, lower, upper, split in (
            ("energy", "Low", "High", CALIBRATION.energy_sign_split),
            ("valence", "Negative", "Positive", CALIBRATION.valence_sign_split),
        ):
            label = _AXES[axis]()
            threshold = display_number(split, decimals=2)
            picker = self._picker(
                rules,
                label,
                (
                    (f"{_BANDS[lower]()} · < {threshold}", lower),
                    (f"{_BANDS[upper]()} · > {threshold}", upper),
                    (words.RECIPE_PREVIEW_NO_BAND(), "Unknown"),
                    (words.RECIPE_EDITOR_NUMERIC(), _NUMERIC_RANGE),
                ),
            )
            picker.setToolTip(
                words.RECIPE_PREVIEW_BAND(axis=label, confidence=f"{MOOD_CONFIDENCE_BAR:.0%}")
            )
            picker.setItemData(
                picker.findData("Unknown"),
                words.RECIPE_PREVIEW_NO_BAND_HINT(),
                Qt.ItemDataRole.ToolTipRole,
            )
            self.rule_text[axis] = picker
            picker.currentIndexChanged.connect(
                lambda _index, selected=picker: self._update_axis_chip(selected)
            )
            self._update_axis_chip(picker)
            self._add_range_fields(rules, axis, label)
        self.range_note = self._label(words.RECIPE_PREVIEW_RANGE_HINT())
        rules.addRow(self.range_note)
        self.no_band_note = self._label(words.RECIPE_PREVIEW_NO_BAND_HINT())
        rules.addRow(self.no_band_note)
        self.decade = self._picker(rules, words.RECIPE_EDITOR_DECADE(), ())
        self.rule_number = {
            "bpm_min": self._bpm_field(rules, words.RECIPE_EDITOR_MIN_BPM()),
            "bpm_max": self._bpm_field(rules, words.RECIPE_EDITOR_MAX_BPM()),
        }
        self.fixed = QCheckBox(words.RECIPE_EDITOR_FIXED(), self)
        self.fixed.toggled.connect(self._edited)
        rules.addRow("", self.fixed)
        self.days = self._spin(rules, words.RECIPE_EDITOR_DAYS(), 3650, minimum=1, value=30)
        self.metadata_rules = PlaylistMetadataEditor(self)
        self.metadata_rules.changed.connect(self._edited)
        rules.addRow(self.metadata_rules)
        editor_scroll = QScrollArea(self)
        self._editor_scroll = editor_scroll
        editor_scroll.setAccessibleName(words.RECIPE_EDITOR_EDITOR())
        editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scrollbar_width = editor_scroll.verticalScrollBar().sizeHint().width()
        editor_scroll.setMinimumWidth(self.editor.minimumWidth() + scrollbar_width)
        editor_scroll.setMaximumWidth(self.editor.maximumWidth() + scrollbar_width)
        editor_scroll.setWidget(self.editor)
        editor_scroll.verticalScrollBar().rangeChanged.connect(self._editor_width)
        content.addWidget(editor_scroll)

        comparison = QVBoxLayout()
        # 0.9.7: the button moves under the text when the row is narrow (_WarningRow).
        self.warning = _WarningRow(self)
        self.warning.setObjectName("plexPlaylistWarning")
        self.warning_icon = self._label("")
        self.warning_icon.setAccessibleName(words.RECIPE_EDITOR_WARNING())
        self.warning_text = self._label("")
        self.warning_text.setAccessibleName(words.RECIPE_EDITOR_READ_NOTE())
        self.read_button = QPushButton(
            words.RECIPE_EDITOR_READ_BUTTON(), self.warning, autoDefault=False
        )
        self.read_button.setMinimumHeight(24)
        self.read_button.clicked.connect(self._start_read)
        self.warning.set_parts(self.warning_icon, self.warning_text, self.read_button)
        self.warning.hide()
        comparison.addWidget(self.warning)
        self.change_summary = self._label("")
        self.change_summary.setAccessibleName(words.RECIPE_EDITOR_CHANGES())
        self.change_summary.setProperty("typeStyle", "heading")
        self.change_summary.hide()
        comparison.addWidget(self.change_summary)
        self.order_summary = self._label("")
        self.order_summary.setAccessibleName(words.RECIPE_EDITOR_TRANSITIONS())
        self.order_summary.hide()
        comparison.addWidget(self.order_summary)
        tables = QHBoxLayout()
        self._tables = tables
        self.before = self._order(tables, words.RECIPE_EDITOR_CURRENT(), "before")
        self.after = self._order(tables, words.RECIPE_EDITOR_PROPOSED(), "after")
        comparison.addLayout(tables, 1)
        history = QHBoxLayout()
        self.changes = QComboBox(self)
        self.changes.setMinimumWidth(112)
        self.changes.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.changes.currentTextChanged.connect(self.changes.setToolTip)
        self.changes.setAccessibleName(words.RECIPE_EDITOR_PLAYLIST_HISTORY())
        self.changes.setPlaceholderText(words.RECIPE_EDITOR_NO_UNDO())
        self.changes.currentIndexChanged.connect(self._controls)
        history.addWidget(self._label(words.RECIPE_EDITOR_HISTORY()))
        history.addWidget(self.changes, 1)
        self.undo_button = self._button(history, words.RECIPE_EDITOR_UNDO_PROMPT(), self._undo)
        comparison.addLayout(history)
        self.keep_button = QPushButton(words.M3U_KEEP(), self, autoDefault=False)
        self.keep_button.setMinimumHeight(24)
        self.keep_button.clicked.connect(self._keep)
        self.keep_button.hide()
        comparison.addWidget(self.keep_button, 0, Qt.AlignmentFlag.AlignRight)
        content.addLayout(comparison, 1)

        self.status = _PlaylistStatus(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName(words.RECIPE_EDITOR_STATUS())
        layout.addWidget(self.status)
        self.progress = QProgressBar(self)
        self.progress.setAccessibleName(words.RECIPE_EDITOR_PROGRESS())
        self.progress.hide()
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        self.pause_button = self._button(
            actions, words.RECIPE_EDITOR_PAUSE(), lambda: self._run_action("pause")
        )
        self.resume_button = self._button(
            actions, words.RECIPE_EDITOR_CONTINUE(), lambda: self._run_action("resume")
        )
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the read's progress.
        self.cancel_button = self._button(actions, words.RECIPE_EDITOR_CANCEL(), self._cancel_read)
        self.cancel_button.setObjectName("plexPlaylistsCancelButton")
        self.cancel_button.setAccessibleName(words.RECIPE_EDITOR_CANCEL_READ())
        self.recipe_cancel_button = self._button(
            actions, words.RECIPE_EDITOR_CANCEL_REQUEST(), self._cancel_recipe
        )
        self.recipe_cancel_button.setObjectName("plexPlaylistRecipeCancelButton")
        actions.addStretch(1)
        self.save_button = self._button(actions, words.RECIPE_EDITOR_SAVE(), self._save)
        self.preview_button = self._button(
            actions, words.RECIPE_EDITOR_PREVIEW(), self._make_preview
        )
        self.create_reason = self._label("")
        self.create_reason.setMinimumWidth(310)
        self.create_reason.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        actions.addWidget(self.create_reason)
        self.apply_button = self._button(actions, words.RECIPE_EDITOR_APPLY_PROMPT(), self._apply)
        self.preview_button.setProperty("kind", "primary")
        self.apply_button.setProperty("kind", "write")
        self.close_button = self._button(actions, words.RECIPE_EDITOR_CLOSE(), self.reject)
        self.close_button.setHidden(embedded)
        layout.addLayout(actions)
        self.status.show_loading()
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
                "list": words.RECIPE_PREVIEW_JOB_LIST(),
                "save": words.RECIPE_PREVIEW_JOB_SAVE(),
                "preview": words.RECIPE_PREVIEW_JOB_PREVIEW(),
                "delete_preview": words.RECIPE_PREVIEW_JOB_DELETION(),
                "execute": words.RECIPE_PREVIEW_JOB_EXECUTE(),
                "undo": words.RECIPE_PREVIEW_JOB_UNDO(),
                "run": words.RECIPE_PREVIEW_JOB_TAG(),
            }.get(self._runner.phase, words.RECIPE_PREVIEW_JOB_REQUEST())
            return job
        if self._initial_read.isActive():
            return words.RECIPE_PREVIEW_JOB_LIST()
        if self._genre_loader.busy:
            return words.RECIPE_PREVIEW_JOB_GENRE()
        if self._run.get("status") in _ACTIVE:
            return words.RECIPE_PREVIEW_JOB_READ()
        return ""

    def _playlist_busy_reason(self) -> str:
        task = self._playlist_busy_task()
        if task and viewing_draft():
            return words.RECIPE_PREVIEW_WAIT(job=task)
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
            self.status.setText(words.RECIPE_PREVIEW_PENDING(job=self._playlist_busy_task()))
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

    def show_notice(self, text: str) -> None:
        """0.9.8: say how the page opened (more tracks were selected than a playlist of selected
        tracks takes). The line stays past the page's first read."""

        self.status.notice = text
        self.status.setText(text)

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
        field.addItem(words.RECIPE_EDITOR_ANY(), None)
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
        for field, bound in (
            (minimum, words.RECIPE_EDITOR_MINIMUM()),
            (maximum, words.RECIPE_EDITOR_MAXIMUM()),
        ):
            field.setAccessibleName(words.RECIPE_PREVIEW_SCORE(bound=bound, axis=label))
            field.setPlaceholderText(bound)
            field.setMaxLength(32)
            field.textChanged.connect(self._edited)
            layout.addWidget(field)
        self.range_fields[axis] = minimum, maximum
        self._range_rows[axis] = row
        form.addRow(words.RECIPE_PREVIEW_RANGE(axis=label), row)

    def _spin(
        self, form: QFormLayout, label: str, maximum: int, *, minimum: int, value: int = 0
    ) -> QSpinBox:
        field = QSpinBox(self)
        field.setAccessibleName(label)
        field.setRange(minimum, maximum)
        field.setValue(value)
        if minimum == 0:
            field.setSpecialValueText(words.RECIPE_EDITOR_ANY())
        field.valueChanged.connect(self._edited)
        form.addRow(label, field)
        return field

    def _bpm_field(self, form: QFormLayout, label: str) -> QDoubleSpinBox:
        field = QDoubleSpinBox(self)
        field.setAccessibleName(label)
        field.setDecimals(1)
        field.setRange(0, 999)
        field.setSpecialValueText(words.RECIPE_EDITOR_ANY())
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
        self._order_headings[role] = heading
        column.addWidget(heading)
        columns = _PLAYLIST_COLUMNS + _MEASUREMENT_COLUMNS
        table = QTableWidget(0, len(columns), self)
        table.setObjectName("plexPlaylistOrder")
        table.setAccessibleName(title)
        table.setHorizontalHeaderLabels([label() for label in columns])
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
        empty = self._label(_EMPTY_ORDERS[role][0]())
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

        catalog = current_catalog()
        saved, factory, paths = self._service, self._factory, self._paths
        show_selection = self._from_selection and bool(paths)
        recipe_job = phase in _RECIPE_JOB_LABELS
        cancel, can_cancel, closing = self._recipe_cancel, self._recipe_can_cancel, self._closing
        if recipe_job and isinstance(saved, ToolServerService):
            cancel.clear()
            can_cancel.clear()
            self.status.setText(_RECIPE_JOB_LABELS[phase]())

        def observe(run: Mapping[str, Any]) -> None:
            controls = run.get("controls")
            if isinstance(controls, Mapping) and controls.get("cancel"):
                can_cancel.set()
            else:
                can_cancel.clear()

        def work(progress: Progress) -> tuple[ToolService, Document]:
            service = saved or factory()
            unsaved_preview = phase == "preview" and "recipe" in args
            if not isinstance(service, ToolServerService):
                permits_write = getattr(service, "derived_writes_allowed", None)
                if (
                    phase != "list"
                    and not unsaved_preview
                    and callable(permits_write)
                    and not permits_write()
                ):
                    raise ValueError(catalog.render(words.RECIPE_EDITOR_WRITER_CHANGED))
                service.operation_runs.background = True
            if (
                (phase == "save" or unsaved_preview)
                and not args["recipe"].get("rule")
                and not args["recipe"].get("track_ids")
            ):
                with using_catalog(catalog):
                    args["recipe"]["track_ids"] = _selected_ids(service, paths)
            if phase == "m3u_review":
                with using_catalog(catalog):
                    lines = skipped_lines(service, args, is_cancelled=closing.is_set)
                    return service, {"preview": args, "spec": m3u_confirmation(args, lines)}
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
            if operation == _M3U + "preview" and "path" in args and answer.get("first_skipped"):
                # On a fresh preview, open the first page that needs attention. A deliberate
                # request for the first page must still show the beginning of the file.
                first, size = answer["first_skipped"], answer["limit"]
                if first >= size:
                    answer = service.invoke(
                        operation,
                        {"preview_id": answer["preview_id"], "offset": first // size * size},
                    )
            if phase == "list" and show_selection:
                with using_catalog(catalog):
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
            self.status.setText(words.RECIPE_EDITOR_REQUEST_CANCEL())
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
            label = (
                words.RECIPE_EDITOR_FILE_TARGET()
                if file_path
                else words.RECIPE_PREVIEW_MISSING(id=str(key))
            )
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
            self.decade.addItem(words.RECIPE_PREVIEW_DECADE(year=str(decade)), decade)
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
        self._select_recipe_change()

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
        if self._m3u is not None:
            self._m3u.clear()
        self.before.setRowCount(0)
        self.after.setRowCount(0)
        self._layout_orders()
        creating = self.target.currentData() is None
        for role, empty in self._empty_orders.items():
            empty.setText(_EMPTY_ORDERS["create" if creating and role == "before" else role][0]())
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
            words.RECIPE_EDITOR_CHOOSE_PATH(),
            start,
            words.RECIPE_EDITOR_EXTENSION(),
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
            for column, value in enumerate(
                (display_number(index + 1), track["title"], track["artist"] or "")
            ):
                self.before.setItem(index, column, QTableWidgetItem(value))

    def _save(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        data = self._recipe_document()
        if data is None:
            return
        self._invoke(
            "save",
            _OPERATIONS + "save",
            {
                "recipe": data,
                "recipe_id": self.recipe.currentData(),
            },
        )

    def _recipe_document(self) -> Document | None:
        """The editor's current recipe (None: a field is invalid, said in the status line);
        Save stores it and (0.9.7) Preview shows it before Save."""

        data: Document = {"name": self.name.text()}
        if self.target.currentData() == _FILE_TARGET:
            file_path = self.file_target.text().strip()
            if not Path(file_path).is_absolute() or Path(file_path).suffix.lower() != ".m3u":
                self.status.setText(words.RECIPE_EDITOR_ABSOLUTE())
                return None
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
                return None
            if metadata:
                data["rule"]["metadata"] = metadata
            for axis, (minimum, maximum) in self.range_fields.items():
                if data["rule"].get(axis) != _NUMERIC_RANGE:
                    continue
                try:
                    bounds = PlaylistAxisRange(min=float(minimum.text()), max=float(maximum.text()))
                except (OverflowError, ValueError):
                    self.status.setText(
                        words.RECIPE_PREVIEW_BOUNDS(axis=_AXES[axis]() if viewing_draft() else axis)
                    )
                    return None
                del data["rule"][axis]
                data["rule"][f"{axis}_range"] = bounds.model_dump(mode="json")
        else:
            data["track_ids"] = list(self._draft_ids)
        return data

    @property
    def _from_m3u(self) -> bool:
        return bool(self.source.currentData() == _M3U_SOURCE)

    @property
    def step_names(self) -> tuple[str, ...]:
        second = words.TOOL_RUN_CHOOSE_FILE if self._from_m3u else words.TOOL_RUN_RECIPE
        return ("Scope", second.text, "Preview", "Apply", "Undo if needed")

    @property
    def m3u(self) -> M3uPanel:
        """Build these controls only when the person first chooses the file source."""
        if self._m3u is None:
            panel = self._m3u = M3uPanel(self)
            row, _ = cast(
                tuple[int, QFormLayout.ItemRole], self._form.getWidgetPosition(self.source)
            )
            self._form.insertRow(row + 1, panel.editor)
            self._tables.addWidget(panel.review, 1)
            panel.edited.connect(self._edited)
            panel.requested.connect(self._m3u_preview)
        return self._m3u

    def _choose_m3u(self) -> None:
        if self.available:
            self.source.setCurrentIndex(self.source.findData("m3u"))
            self.m3u.choose_file()

    def _dropped_playlist(self, event: QDropEvent) -> Path | None:
        urls = event.mimeData().urls()
        if not self.available or len(urls) != 1 or not urls[0].isLocalFile() or urls[0].host():
            return None
        source = Path(urls[0].toLocalFile())
        return (
            source
            if source.is_absolute() and source.suffix.casefold() in {".m3u", ".m3u8"}
            else None
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._dropped_playlist(event):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if source := self._dropped_playlist(event):
            self.source.setCurrentIndex(self.source.findData("m3u"))
            self.m3u.choose(source)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def _m3u_preview(self, offset: int) -> None:
        if not self._from_m3u or not self.available:
            return
        self._preview = {}
        if reason := self._blocker():
            self.status.setText(reason)
            self._controls()
            return
        self.status.clear()
        self._invoke("preview", _M3U + "preview", self.m3u.arguments(offset))

    def _make_preview(self) -> None:
        if self._from_m3u:
            self._m3u_preview(-1)
            return
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        recipe_id = self.recipe.currentData()
        if recipe_id and not self._dirty:
            self._invoke("preview", _OPERATIONS + "preview", {"recipe_id": recipe_id})
            return
        # 0.9.7: the unsaved rules, previewed as they are (as edits of the saved recipe when
        # there is one); nothing is saved.
        data = self._recipe_document()
        if data is not None:
            arguments: Document = {"recipe": data}
            if recipe_id:
                arguments["recipe_id"] = recipe_id
            self._invoke("preview", _OPERATIONS + "preview", arguments)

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
            self.status.setText(words.RECIPE_EDITOR_PREVIEW_AGAIN())
            return
        self._clear_preview()
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.RECIPE_EDITOR_DELETE(),
                summary=words.RECIPE_PREVIEW_REMOVE(name=preview["name"]),
                rows=(),
                steps=(words.RECIPE_EDITOR_KEEP(),),
                reversibility=words.RECIPE_EDITOR_RECREATE(),
                confirm_label=words.RECIPE_EDITOR_DELETE(),
                eyebrow=words.RECIPE_EDITOR_CHANGES_RULES(),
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
            self.status.setText(words.RECIPE_EDITOR_PREVIEW_ORDER())
            return
        if self._from_m3u:
            skipped = [row for row in preview["entries"] if row["position"] is None]
            if len(skipped) == preview["missing"] + preview["repeats"]:
                self._confirm_m3u(preview, m3u_confirmation(preview, skipped))
            else:
                self._invoke("m3u_review", _M3U + "preview", preview)
            return
        recipe = self.recipe.currentData()
        before, after = preview["before"], preview["after"]
        file_path = preview.get("file_path")
        steps = (
            [words.RECIPE_EDITOR_VERIFY_FILE()]
            if file_path
            else [words.RECIPE_EDITOR_VERIFY_PLEX()]
        )
        change_rows = [
            ChangeRow(
                words.RECIPE_EDITOR_PLAYLIST(),
                words.RECIPE_EDITOR_TRACK_COUNT(),
                str(len(before)),
                str(len(after)),
            )
        ]
        if file_path:
            change_rows.insert(
                0,
                ChangeRow(
                    words.RECIPE_EDITOR_PLAYLIST(), words.RECIPE_EDITOR_FILE(), "", file_path
                ),
            )
            steps.append(_playlist_note(preview["note"]))
        if omitted := preview.get("omitted_tracks"):
            steps.append(words.RECIPE_PREVIEW_LEAVE(n=omitted))
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.RECIPE_EDITOR_APPLY_FILE()
                if file_path
                else words.RECIPE_EDITOR_APPLY_PLEX(),
                summary=words.RECIPE_PREVIEW_CONFIRM(name=preview["name"]),
                rows=tuple(change_rows),
                steps=tuple(steps),
                reversibility=words.RECIPE_EDITOR_RESTORE_HISTORY(),
                confirm_label=words.RECIPE_EDITOR_APPLY(),
                kind="write" if file_path else "change",
                eyebrow=words.RECIPE_EDITOR_CHANGES_FILE()
                if file_path
                else words.RECIPE_EDITOR_CHANGES_PLEX(),
            ),
        ):
            if report_blocker(self._playlist_busy_reason(), self.status.setText):
                return
            if self._preview is not preview or self.recipe.currentData() != recipe:
                self.status.setText(words.RECIPE_EDITOR_CHANGED())
                return
            if reason := self._blocker():
                self.status.setText(reason)
                return
            self.status.setText(
                words.RECIPE_EDITOR_WRITING() if file_path else words.RECIPE_EDITOR_APPLYING()
            )
            self._invoke(
                "execute",
                _OPERATIONS + "execute",
                {
                    "recipe_id": recipe,
                    "confirmation_id": preview["confirmation_id"],
                },
            )

    def _confirm_m3u(self, preview: Document, spec: WriteConfirmationSpec) -> None:
        if self._preview is not preview or not self._from_m3u or not self.available:
            self.status.setText(words.RECIPE_EDITOR_CHANGED())
            return
        if not self._confirm(self, spec):
            return
        if self._preview is not preview or not self.available:
            self.status.setText(words.RECIPE_EDITOR_CHANGED())
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        self.status.setText(words.M3U_WRITING())
        self._invoke("execute", _M3U + "execute", {"confirmation_id": preview["confirmation_id"]})

    def _keep(self) -> None:
        item = self.changes.currentData()
        if (
            not item
            or "keep" not in item.get("recovery", ())
            or report_blocker(
                self._playlist_busy_reason() or self._blocker() or "", self.status.setText
            )
        ):
            return
        operation = _M3U if item["started"].get("source") == "m3u" else _OPERATIONS
        self._invoke("undo", operation + "undo", {"change_id": item["id"], "mode": "preview_keep"})

    def _confirm_keep(self, result: Document) -> None:
        item = self.changes.currentData()
        if not item or item["id"] != result["change_id"] or "keep" not in item.get("recovery", ()):
            self.status.setText(words.RECIPE_EDITOR_OTHER_CHANGE())
            return
        if not self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.M3U_KEEP(),
                summary=words.M3U_KEEP_WARNING(),
                scope=item["started"]["title"],
                rows=(),
                steps=(words.M3U_KEPT(),),
                show_details=True,
                kind="change",
                eyebrow=words.M3U_CLOSE_CHANGE(),
            ),
        ):
            self.status.setText(words.RECIPE_EDITOR_CANCELLED())
            return
        if self.changes.currentData() != item:
            self.status.setText(words.RECIPE_EDITOR_OTHER_CHANGE())
            return
        if report_blocker(
            self._playlist_busy_reason() or self._blocker() or "", self.status.setText
        ):
            return
        operation = _M3U if item["started"].get("source") == "m3u" else _OPERATIONS
        self._invoke(
            "undo",
            operation + "undo",
            {
                "change_id": item["id"],
                "mode": "keep",
                "confirmation_id": result["confirmation_id"],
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
            self.status.setText(words.RECIPE_EDITOR_CHOOSE_UNDO())
            return
        file_path = item["started"].get("file_path")
        m3u = item["started"].get("source") == "m3u"
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.M3U_REMOVE()
                if m3u
                else words.RECIPE_EDITOR_UNDO_FILE()
                if file_path
                else words.RECIPE_EDITOR_UNDO_PLEX(),
                summary=file_path or item["started"]["title"],
                rows=(
                    ChangeRow(
                        words.RECIPE_EDITOR_PLAYLIST(),
                        words.RECIPE_EDITOR_NAME(),
                        item["started"]["title"],
                        None,
                    ),
                )
                if m3u
                else (),
                steps=(words.M3U_UNDO() if m3u else words.RECIPE_EDITOR_VERIFY_RESTORE(),),
                confirm_label=words.RECIPE_EDITOR_UNDO(),
                kind="write" if file_path else "change",
                eyebrow=words.RECIPE_EDITOR_CHANGES_FILE()
                if file_path
                else words.RECIPE_EDITOR_CHANGES_PLEX(),
            ),
        ):
            if report_blocker(self._playlist_busy_reason(), self.status.setText):
                return
            if self.changes.currentData() != item:
                self.status.setText(words.RECIPE_EDITOR_OTHER_CHANGE())
                return
            if reason := self._blocker():
                self.status.setText(reason)
                return
            self._invoke("undo", (_M3U if m3u else _OPERATIONS) + "undo", {"change_id": item["id"]})

    def _start_read(self) -> None:
        if report_blocker(self._playlist_busy_reason(), self.status.setText):
            return
        if self._from_selection:
            self.status.setText(words.RECIPE_EDITOR_TOOLS())
            return
        if reason := self._blocker():
            self.status.setText(reason)
            return
        if (self._run.get("controls") or {}).get("resume") and "run_id" in self._run:
            # 0.8.61: Start asks first when the last tag read is paused.
            choice = run_start_choice(self, words.RECIPE_EDITOR_READING(), self._run, unit="files")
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
            self.status.setText(words.RECIPE_EDITOR_NO_RUN())
            return
        self._invoke("run", f"operations.runs.{action}", {"run_id": self._run["run_id"]})

    def _cancel_read(self) -> None:
        """0.8.61: Cancel asks first, then discards the tag read's progress."""

        if confirm_run_cancel(self, words.RECIPE_EDITOR_READING(), self._run, unit="files"):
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
            if result.get("cancelled") or result.get("status") == "cancelled":
                self.status.setText(words.RECIPE_EDITOR_CANCELLED())
                self._controls()
                return
        if phase == "list":
            self._fill_lists(result)
        elif phase == "undo" and result.get("status") == "confirm_keep":
            self._confirm_keep(result)
        elif phase == "m3u_review":
            self._confirm_m3u(result["preview"], result["spec"])
        elif phase == "preview" and self._from_m3u:
            self._preview = result
            self.m3u.show_preview(result)
            self.status.clear()
        elif phase == "preview":
            self._show_preview(result)
        elif phase == "delete_preview":
            self._confirm_delete(result)
        elif phase == "delete":
            del self._recipes[result["recipe_id"]]
            self.recipe.removeItem(self.recipe.findData(result["recipe_id"]))
            self.recipe.setCurrentIndex(-1)
            self.status.setText(words.RECIPE_EDITOR_DELETED())
        elif phase == "run":
            self._show_run(result)
        else:
            message = {
                "save": words.RECIPE_EDITOR_SAVED_NOW(),
                "execute": words.RECIPE_EDITOR_VERIFIED(),
                "undo": words.RECIPE_EDITOR_RESTORED(),
            }[phase]
            if result.get("file_path"):
                message = (
                    words.RECIPE_EDITOR_NAVIDROME()
                    if phase == "execute"
                    else words.RECIPE_EDITOR_FILE_RESTORED()
                    if phase == "undo"
                    else message
                )
            if result.get("check_new_playlist_in_plex"):
                message = words.RECIPE_EDITOR_CHECK_NAME()
            m3u_applied = phase == "execute" and self._from_m3u
            if m3u_applied:
                message = (
                    words.M3U_STOPPED()
                    if result.get("status") == "interrupted"
                    else words.M3U_SAME_NAME(name=self._preview["name"])
                    if result.get("same_name")
                    else words.M3U_VERIFIED(name=self._preview["name"])
                )
            elif result.get("status") == "gone":
                message = words.M3U_GONE()
            elif result.get("status") == "kept":
                message = words.M3U_KEPT()
            elif (
                phase == "undo"
                and (self.changes.currentData() or {}).get("started", {}).get("source") == "m3u"
            ):
                message = (
                    words.RECIPE_EDITOR_CHECK_NAME()
                    if result.get("status") == "abandoned"
                    else words.M3U_REMOVED()
                )
            if phase == "save":
                # 0.9.8: Save kept what the preview showed: the saved recipe is previewed again
                # at once (now it can be applied), instead of an emptied comparison.
                previewed = bool(self._preview)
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
                if previewed:
                    QTimer.singleShot(0, self, self._make_preview)
            else:
                change_id = result.get("change_id")
                if phase == "execute" and isinstance(change_id, str):
                    title = str(self._preview.get("name") or words.RECIPE_EDITOR_CONFIRMED())
                    item: Document = {
                        "id": change_id,
                        "started": {"title": title, "recipe_id": self._preview.get("recipe_id")},
                    }
                    if m3u_applied:
                        item["started"]["source"] = "m3u"
                    if file_path := result.get("file_path"):
                        item["started"]["file_path"] = file_path
                    state = (
                        words.RECIPE_EDITOR_RECOVER()
                        if result.get("status") == "interrupted"
                        else words.RECIPE_EDITOR_APPLIED()
                    )
                    self.changes.insertItem(0, f"{title} · {state}", item)
                    self.changes.setCurrentIndex(0)
                self._clear_preview()
                self._showing_change = True
                self._refresh()
            self.status.setText(message)
        self._controls()

    def _show_setup(self, visible: bool) -> None:
        self._setup_row.setContentsMargins(0, 12 if visible and self._embedded else 0, 0, 0)
        self.setup_prompt.setVisible(visible)
        self.setup_button.setVisible(visible)

    def _fill_lists(self, result: Document) -> None:
        self._show_setup(False)
        self.status.finish_loading(targets_unavailable=bool(result.get("plex_targets_unavailable")))
        old = self.recipe.currentData()
        self._updating = True
        self.recipe.clear()
        self._selection_tracks = tuple(result.get("selection_tracks", ()))
        self._recipes = {item["recipe_id"]: item for item in result["recipes"]}
        for recipe_id, data in self._recipes.items():
            self.recipe.addItem(data["name"], recipe_id)
        self.target.clear()
        self.target.addItem(words.RECIPE_EDITOR_NEW_TARGET(), None)
        self._default_file_folder = result.get("default_file_folder", "")
        if result.get("file_destination_available"):
            self.target.addItem(words.RECIPE_EDITOR_FILE_TARGET(), _FILE_TARGET)
        for target in result["targets"]:
            self.target.addItem(
                f"{target['title']} · #{target['rating_key']}", target["rating_key"]
            )
        self.decade.clear()
        self.decade.addItem(words.RECIPE_EDITOR_ANY(), None)
        for decade in result.get("decades", ()):
            self.decade.addItem(words.RECIPE_PREVIEW_DECADE(year=str(decade)), decade)
        self.changes.clear()
        for item in result["changes"]:
            if item["state"] not in {"UNDONE", "ABANDONED"}:
                state = (
                    words.RECIPE_EDITOR_APPLIED()
                    if item["state"] == "EDITED"
                    else words.RECIPE_EDITOR_RECOVER()
                )
                self.changes.addItem(f"{item['started']['title']} · {state}", item)
        self.recipe.setCurrentIndex(self.recipe.findData(old) if old else -1)
        self.recipe.setVisible(bool(self._recipes))
        self._updating = False
        showing_change = self._showing_change
        m3u = self._from_m3u
        self._choose()
        if m3u:
            self.source.setCurrentIndex(self.source.findData("m3u"))
        self._showing_change = showing_change
        self._select_recipe_change()

    def _select_recipe_change(self) -> None:
        """0.9.8: Undo change… acts on the history's current change. By default that is the
        newest change of the recipe shown (of an M3U import: the newest import), never another
        playlist's newest finished change; without one, an unfinished change (it waits for Undo
        or Keep), else nothing. Another change is chosen in the history list, where its playlist
        is named."""

        recipe_id = self.recipe.currentData()
        # 0.9.8 (review): a list with changes never says that there are none.
        self.changes.setPlaceholderText(
            (
                words.RECIPE_EDITOR_CHOOSE_UNDO
                if self.changes.count()
                else words.RECIPE_EDITOR_NO_UNDO
            )()
        )
        unfinished = -1
        for index in range(self.changes.count()):
            item = self.changes.itemData(index) or {}
            started = item.get("started", {})
            if (self._from_m3u and started.get("source") == "m3u") or (
                recipe_id and started.get("recipe_id") == recipe_id
            ):
                self.changes.setCurrentIndex(index)
                return
            if unfinished < 0 and item.get("state") != "EDITED":
                unfinished = index
        # 0.9.8 (review): an unfinished change waits here for Undo or Keep (the guide sends
        # people here to settle it): it is chosen, and the list names its playlist.
        self.changes.setCurrentIndex(unfinished)

    def _show_preview(self, result: Document) -> None:
        self._preview = result
        before, after = result.get("before", ()), result.get("after", ())
        rows, counts = _playlist_changes(before, after)
        ready = result["status"] in {"ready", "unchanged"}
        has_counts = "match_count" in result and "kept_count" in result
        summary: list[str] = []
        if has_counts:
            describe = (
                words.RECIPE_PREVIEW_MATCHES
                if self.target.currentData() is None
                else words.RECIPE_PREVIEW_PROPOSED
            )
            summary.append(describe(n=result["match_count"], count=result["kept_count"]))
        if ready:
            summary.extend(_CHANGE_COUNTS[kind](count=count) for kind, count in counts.items())
        for prefix, message in (
            ("unknown", words.RECIPE_PREVIEW_UNCONFIRMED),
            ("unmeasured", words.RECIPE_PREVIEW_UNMEASURED),
        ):
            for axis, axis_label in _AXES.items():
                key = f"{prefix}_{axis}"
                if key in result:
                    summary.append(message(axis=axis_label(), n=result[key]))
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
            empty.setText(_EMPTY_ORDERS["create" if creating else name][int(ready)]())
            empty.setVisible(not tracks)
            for index, item in enumerate(tracks):
                change = rows[_playlist_row_key(item)]
                cell_words: tuple[str, ...] = (
                    display_number(index + 1),
                    item.get("title") or _playlist_row_key(item),
                    item.get("artist") or "",
                    _CHANGE_NAMES[change](),
                )
                if name == "after" and ordering is not None:
                    cell_words += (
                        item.get("camelot_key") or words.RECIPE_PREVIEW_UNKNOWN(),
                        _measured_number(item.get("bpm")),
                        _measured_number(item.get("energy")),
                    )
                for column, word in enumerate(cell_words):
                    cell = QTableWidgetItem(word)
                    tooltip = word
                    if column == 1:
                        reference = (
                            f"Plex #{item['rating_key']}" if "rating_key" in item else item["path"]
                        )
                        tooltip = f"{word}\n{reference}"
                    if column == 4 and item.get("camelot_key") and item.get("musical_key"):
                        tooltip = f"{word}\n" + words.RECIPE_PREVIEW_STORED(key=item["musical_key"])
                    # 0.8.64: a value measured from the audio because the file has no tag.
                    measured_value = {4: "key", 5: "bpm"}.get(column)
                    if (
                        name == "after"
                        and measured_value
                        and measured_value in (item.get("retained") or ())
                    ):
                        tooltip = f"{word}\n{words.RECIPE_PREVIEW_RETAINED()}"
                        cell.setText(words.RECIPE_PREVIEW_UNVERIFIED(value=word))
                    elif (
                        name == "after"
                        and measured_value is not None
                        and measured_value in (item.get("measured") or ())
                    ):
                        what = (
                            (words.RECIPE_EDITOR_KEY() if viewing_draft() else "key")
                            if measured_value == "key"
                            else words.RECIPE_EDITOR_BPM()
                        )
                        tooltip = f"{tooltip}\n" + words.RECIPE_PREVIEW_MEASURED(tag=what)
                        word = words.RECIPE_PREVIEW_MEASUREMENT(value=word)
                        cell.setText(word)
                    if column >= 5:
                        cell.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    cell.setToolTip(tooltip)
                    if column == 3:
                        cell.setIcon(icons[change])
                    table.setItem(index, column, cell)
        unindexed = result.get("unindexed", 0)
        missing_order_tags = result.get("missing_order_tags", 0)
        if unindexed or missing_order_tags:
            # The attention style (amber is only for controls that change files).
            self.warning_icon.setPixmap(state_glyph_pixmap("warning", QColor(tokens["text2"]), 18))
            if unindexed:
                # 0.9.7: the warning names the button beside it.
                text = words.RECIPE_PREVIEW_UNREAD(
                    n=unindexed, button=words.RECIPE_EDITOR_READ_BUTTON()
                )
            else:
                text = words.RECIPE_PREVIEW_MISSING_ORDER(n=missing_order_tags)
            self.warning_text.setText(text)
            self.status.clear()
        elif result.get("reason"):
            self.status.setText(_playlist_note(result["reason"]))
        elif result["status"] == "unchanged":
            self.status.setText(words.RECIPE_EDITOR_UNCHANGED())
        elif result.get("file_path"):
            self.status.setText(f"{result['file_path']}\n{_playlist_note(result['note'])}")
        else:
            self.status.clear()
        if result.get("unsaved"):
            # 0.9.7: a preview of unsaved rules can't be applied: Save, then Preview again.
            self.status.setText(words.RECIPE_EDITOR_UNSAVED_PREVIEW())

    def _layout_orders(self) -> None:
        # 0.9.8: a new playlist has no current order: its first table shows the order it gets.
        creating = self.target.currentData() is None
        heading = (words.RECIPE_EDITOR_PROPOSED if creating else words.RECIPE_EDITOR_CURRENT)()
        before = self._order_headings.get("before")
        if before is not None:
            before.setText(heading)
            self.before.setAccessibleName(heading)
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
        self._editor_width()
        if self._preview.get("order_summary") is not None:
            self._orders_timer.start()

    def _editor_width(self) -> None:
        width = self.editor.maximumWidth()
        if self._from_m3u:
            self.m3u.table.set_compact(self.width() < 900)
            width = min(width, max(self.editor.minimumWidth(), self.width() // 3))
        bar = self._editor_scroll.verticalScrollBar()
        self._editor_scroll.setMaximumWidth(
            width + (bar.sizeHint().width() if bar.maximum() or not self._from_m3u else 0)
        )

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
            self.status.setText(
                f"{words.RECIPE_EDITOR_READ_TAGS()} · {line}"
                if line
                else words.RECIPE_EDITOR_READ_TAGS()
            )
        elif result.get("status") == "completed":
            self.status.setText(words.RECIPE_EDITOR_READ_DONE())
        elif result.get("status") == "paused":
            self.status.setText(words.RECIPE_EDITOR_PAUSED())
        elif result.get("status") == "cancelled":
            self.status.setText(words.RECIPE_EDITOR_READ_CANCELLED())
        else:
            self.status.setText(
                words.RECIPE_PREVIEW_READ_STATUS(status=str(result.get("status", "finished")))
            )
        self._controls()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase in _RECIPE_JOB_LABELS:
            self.progress.hide()
            self._recipe_can_cancel.clear()
        # Only the built-in refusal to list targets is a setup prompt. A mapped file
        # destination can still work without Plex, and other failures keep their detail.
        setup = phase == "list" and message == (
            "Enable Plex integration in Settings before synchronizing."
        )
        if phase == "list":
            self._show_setup(setup)
        if setup:
            self.status.finish_loading(targets_unavailable=False)
        elif phase == "list" and self._showing_change and self.status.text():
            self.status.setText(words.RECIPE_PREVIEW_HISTORY(detail=self.status.text()))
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
                self.status.setText(words.RECIPE_PREVIEW_PENDING(job=self._playlist_busy_task()))
        self.editor.setEnabled(available)
        m3u = self._from_m3u
        self._editor_width()
        self._open_m3u.setEnabled(available)
        if self._m3u is not None:
            self._m3u.review.setEnabled(available)
            self._m3u.review.setVisible(m3u)
            self._form.setRowVisible(self._m3u.editor, m3u)
        for part in (*self._recipe_rows, self.name, self.target, self._divider):
            self._form.setRowVisible(part, not m3u)
        self.recipe.setVisible(not m3u and bool(self._recipes))
        self._form.setRowVisible(
            self.file_target_row, not m3u and self.target.currentData() == _FILE_TARGET
        )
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
        self._order_cards["before"].setVisible(not m3u)
        self._order_cards["after"].setVisible(not creating and not m3u)
        legacy_index = self.create_order.findData("key_and_energy")
        self._create_order_model.item(legacy_index).setEnabled(by_rule)
        if not by_rule and self.create_order.currentIndex() == legacy_index:
            self.create_order.setCurrentIndex(0)
        field_order = not m3u and self._show_field_order()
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
            origin = words.NAV_LIBRARY() if imported["source"] == "library" else words.REVIEW_NAME()
            self.source_filter_label.setText(words.RECIPE_PREVIEW_ORIGIN(origin=origin))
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
        self.selection_count.setVisible(not by_rule and not m3u)
        self.selection_count.setText(
            words.RECIPE_PREVIEW_SELECTED(n=len(self._draft_ids or self._paths))
        )
        reason = self._playlist_busy_reason()
        self.save_button.setVisible(not m3u)
        self.apply_button.setText(words.M3U_CREATE() if m3u else words.RECIPE_EDITOR_APPLY_PROMPT())
        set_action_blocker(self.save_button, reason, enabled=bool(self.name.text().strip()))
        set_action_blocker(
            self.delete_recipe_button, reason, enabled=bool(self.recipe.currentData())
        )
        set_action_blocker(
            self.preview_button,
            reason,
            enabled=bool(self.m3u.source and self.m3u.name.text().strip())
            if m3u
            else bool(self.recipe.currentData() or self.name.text().strip()),
        )
        blocked = self.m3u.blocked if m3u and self._preview else ""
        self.create_reason.setText(blocked)
        self.create_reason.setVisible(bool(blocked))
        set_action_blocker(
            self.apply_button, reason or blocked, enabled=bool(self._preview.get("confirmation_id"))
        )
        ready = m3u and self.apply_button.isEnabled()
        for button, kind in (
            (self.preview_button, "" if ready else "primary"),
            (self.apply_button, "primary" if ready else "" if m3u else "write"),
        ):
            if button.property("kind") != kind:
                button.setProperty("kind", kind)
                repolish(button)
        self.changes.setEnabled(available and self.changes.count() > 0)
        set_action_blocker(self.undo_button, reason, enabled=self.changes.currentIndex() >= 0)
        can_keep = "keep" in (self.changes.currentData() or {}).get("recovery", ())
        self.keep_button.setVisible(can_keep)
        set_action_blocker(self.keep_button, reason, enabled=can_keep)
        self.warning.setVisible(
            bool(self._preview.get("unindexed") or self._preview.get("missing_order_tags"))
        )
        # 0.8.61: a paused read's Read asks Continue or Start over.
        self.read_button.setEnabled(available and not self._from_selection)
        self.read_button.setToolTip(
            reason
            or (
                words.RECIPE_EDITOR_TOOLS()
                if self._from_selection
                else words.RECIPE_EDITOR_READ_ALL()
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
        if self._from_m3u:
            return STEP_REVIEW if self.m3u.source else STEP_AUDIT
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
    if value is None:
        return words.RECIPE_PREVIEW_UNKNOWN()
    formatted = f"{value:.4g}"
    if viewing_draft() and "." in formatted and "e" not in formatted:
        return display_number(value, decimals=len(formatted.partition(".")[2]))
    return formatted


def _ordering_summary(order: Document, omitted: int, measured: int = 0) -> str:
    transitions = order["measured_transitions"]
    parts = [
        words.RECIPE_PREVIEW_COMPATIBLE(count=order["compatible_transitions"], n=transitions)
        if transitions
        else words.RECIPE_EDITOR_NO_TRANSITIONS()
    ]
    if order["max_bpm_change"] is not None:
        parts.append(words.RECIPE_PREVIEW_TEMPO(value=_measured_number(order["max_bpm_change"])))
    if order["max_energy_change"] is not None:
        parts.append(
            words.RECIPE_PREVIEW_ENERGY(value=_measured_number(order["max_energy_change"]))
        )
    if missing := order["missing_tracks"]:
        parts.append(words.RECIPE_PREVIEW_MISSING_TAIL(n=missing))
    if omitted:
        parts.append(words.RECIPE_PREVIEW_OMITTED(n=omitted))
    if measured:
        parts.append(words.RECIPE_PREVIEW_FROM_AUDIO(n=measured))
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
        raise ValueError(words.RECIPE_EDITOR_SELECT())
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
        raise ValueError(words.RECIPE_EDITOR_GONE())
    return [found[key] for key in selected]

"""Build, preview and confirm Plex playlist recipes on one page (Tools > Plex playlists).

0.9.9: the page is a recipe builder on the shared tool frame. The preview follows the edits and
stores nothing (0.9.7: a preview of unsaved rules). The amber button saves the recipe with its
edits and changes the playlist after one confirmation, and only when the playlist and the matching
tracks are still what the page showed. A window that only reads opens the page too; a click that
writes asks first.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from secrets import randbits
from threading import Event
from time import monotonic
from typing import Any, Final, cast
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QHideEvent,
    QPalette,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QComboBox,
    QFrame,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select

from beatneat.application.job_progress import run_line, time_left_text
from beatneat.automation.desktop_server import DesktopRunUnconfirmed
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.playlist_recipe_fields import PlaylistRecipeSort
from beatneat.domain.playlist_source_filters import PlaylistSourceFilter
from beatneat.domain.plex_playlist_recipe import RECIPE_LIMIT, PlaylistRecipeInput, PlexTrackKeys
from beatneat.messages import current_catalog, using_catalog, viewing_draft
from beatneat.ui import messages_tools_plex as menus
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker, waits_for
from beatneat.ui.action_icons import state_glyph_pixmap
from beatneat.ui.closing import window_closing
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.m3u_playlist_panel import M3uPanel, m3u_confirmation, skipped_lines
from beatneat.ui.playlist_builder_parts import (
    BY_KEY,
    LISTED,
    RANDOM,
    TO_EXISTING,
    TO_FILE,
    PlaylistDestination,
    PlaylistOrder,
    WarningRow,
    ask_to_leave,
    heading,
    note,
    searchable,
    shrinking,
)
from beatneat.ui.playlist_comparison import PlaylistComparison, compare_orders, ordering_words
from beatneat.ui.playlist_history import PlaylistHistory, can_keep, playlist_title, unfinished
from beatneat.ui.playlist_rule_rows import AXES, PlaylistRules
from beatneat.ui.program_undo import playlist_answer, playlist_question
from beatneat.ui.segmented_choice import SourceChoice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

type Document = dict[str, Any]
type Scope = tuple[tuple[Path, ...], bool, PlaylistSourceFilter | None]

RULES: Final = "rules"
SELECTED: Final = "selected"
M3U_FILE: Final = "m3u"
_BUILDER: Final = "builder"
_HISTORY: Final = "history"
_OPERATIONS: Final = "plex.playlists.recipes."
_M3U: Final = "plex.playlists.m3u."
_TAG_READ: Final = "plex.playlists.tags.read"
_ACTIVE: Final = frozenset({"queued", "running"})
# A pause this long after an edit starts the preview (Plex is asked for its playlist each time).
LIVE_DELAY_MS: Final = 650
# Plex reads the paths of all its files for each folder it is asked about. A preview that needs
# more folders than this waits for a longer pause; an edit meanwhile ends it unasked.
MANY_FOLDERS: Final = 40
MANY_FOLDERS_PAUSE: Final = 2.5
_PAUSE: Final = "pause"
# The list of all changes holds this many; a recipe's own earlier ones are read when it is chosen.
_NEWEST: Final = 50
_NEEDS_SETUP: Final = "Enable Plex integration in Settings before synchronizing."
# Steps a server follows as one of its runs, so they can be cancelled before they write.
_FOLLOWED: Final = frozenset({"preview", "execute", "undo", "delete_preview", "delete"})
_WRITES: Final = frozenset({"execute", "undo", "save", "delete", "recover"})
_BUSY: Final = {
    "list": words.RECIPE_PREVIEW_JOB_LIST,
    "save": words.RECIPE_PREVIEW_JOB_SAVE,
    "preview": words.RECIPE_PREVIEW_JOB_PREVIEW,
    "delete_preview": words.RECIPE_PREVIEW_JOB_DELETION,
    "execute": words.RECIPE_PREVIEW_JOB_EXECUTE,
    "undo": words.RECIPE_PREVIEW_JOB_UNDO,
    "run": words.RECIPE_PREVIEW_JOB_TAG,
}


def _playlist_note(original: str) -> str:
    """Only the built-in recipe notices have translations. Keep other evidence verbatim."""

    if original in {words.SYNC_DIALOG_TOO_MANY.text, words.PLEX_PLAYLISTS_RECIPE_LIMIT.text}:
        return words.PLEX_PLAYLISTS_RECIPE_LIMIT()
    if original == "The recipe matches more songs than Plex can check in one list.":
        return words.PLEX_PLAYLISTS_RECIPE_LIMIT()
    for message in (
        words.LISTS_NONE_IN_PLEX,
        words.SYNC_DIALOG_FILE_NOTE,
        words.SYNC_DIALOG_FILE_TAGS,
        words.SYNC_DIALOG_RECIPE_TAGS,
    ):
        if original == message.text:
            return message()
    return original


def _left_out(report: Mapping[str, Any]) -> str:
    return "\n".join(
        (words.PLAYLIST_AMBIGUOUS() if row["reason"] == "ambiguous" else words.PLAYLIST_MISSING())
        + f" · {row['title']} · {row['path']}"
        for row in report.get("skipped", ())
    )


def _shown_order(report: Mapping[str, Any]) -> tuple[object, ...]:
    """What a confirmation is about: the playlist or file, and its songs now and after.
    When the fresh preview differs in any of it, nothing is written."""

    return (
        report.get("playlist_key"),
        tuple(row["path"] for row in report.get("unmatched", ())),
        report.get("file_path"),
        report.get("name"),
        report.get("skipped"),
        *(
            tuple(str(row.get("rating_key") or row.get("path")) for row in report.get(side) or ())
            for side in ("before", "after")
        ),
    )


def _tags_left(result: object) -> tuple[int, int]:
    """Of a finished tag read, the files whose tags nobody could read (now or lately), and the
    files the last scan left out."""

    counts = result if isinstance(result, Mapping) else {}
    return (
        sum(int(counts.get(key) or 0) for key in ("unavailable", "tried_before")),
        sum(int(counts.get(key) or 0) for key in ("scan_errors", "not_found")),
    )


def _every_tag_read(result: object) -> bool:
    return (
        isinstance(result, Mapping)
        and "total" in result
        and not result.get("stopped")
        and not any(_tags_left(result))
    )


def _tags_left_text(result: object) -> str:
    """How a tag read that left files unread ended (0.9.9)."""

    unread, left_out = _tags_left(result)
    total = int(result.get("total") or 0) if isinstance(result, Mapping) else 0
    if unread:
        text = words.PLEX_PLAYLISTS_TAGS_UNREAD(n=unread, total=max(total, unread))
    elif left_out:  # every file it could open was read
        text = words.RECIPE_EDITOR_READ_DONE()
    else:  # it said nothing about its files
        text = words.RECIPE_PREVIEW_READ_STATUS(status="completed")
    if left_out:
        text += " " + words.PLEX_PLAYLISTS_TAGS_LEFT_OUT(n=left_out)
    return text


def _adds_playlist(started: Mapping[str, Any]) -> bool:
    """Whether Undo removes a playlist from Plex: this change put it there."""

    return started.get("source") == "m3u" or bool(
        started.get("created") and not started.get("file_path")
    )


@dataclass(frozen=True, slots=True)
class _PreviewControls:
    """What a preview takes from this page: when to stop asking Plex, and how far it is. A look
    at the edits also waits before many questions and takes the answers Plex gave before."""

    is_cancelled: Callable[[], bool]
    position: Callable[[int, int, str], None]
    before_lookups: Callable[[int], None] | None = None
    track_keys: PlexTrackKeys | None = None

    def hooks(self, kind: str) -> dict[str, Any]:
        if kind == "playlist_recipe":
            return {
                "position": self.position,
                "is_cancelled": self.is_cancelled,
                "begin_write": lambda _: not self.is_cancelled(),
            }
        if kind != "playlist_preview":
            return {}
        hooks: dict[str, Any] = {"is_cancelled": self.is_cancelled, "position": self.position}
        if self.track_keys is not None:
            hooks |= {"before_lookups": self.before_lookups, "track_keys": self.track_keys}
        return hooks


def _show(part: QWidget, visible: bool) -> None:
    """Show or hide a part. Qt styles everything in a part when it is shown, and again when the
    page moves into the window, so a part that was never hidden waits for the page."""

    if not visible or part.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
        part.setVisible(visible)


class _Builder(QWidget):
    """The recipe on the left and what it makes on the right; in a narrow window below it."""

    WIDE_LETTERS = 108

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("playlistBuilder")
        self.recipe, self.results = QFrame(self), QWidget(self)
        self._line = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._line.setContentsMargins(0, 0, 0, 0)
        self._line.setSpacing(16)
        self._line.addWidget(self.recipe, 0, Qt.AlignmentFlag.AlignTop)
        self._line.addWidget(self.results, 1)
        self._settle = deferred_layout_timer(self, self._arrange)

    @property
    def wide(self) -> bool:
        return self._line.direction() == QBoxLayout.Direction.LeftToRight

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle.start()

    def _arrange(self) -> None:
        letter = self.fontMetrics().averageCharWidth()
        wide = self.width() >= self.WIDE_LETTERS * letter
        self.recipe.setFixedWidth(max(300, 46 * letter)) if wide else self._free()
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self._line.direction() != direction:
            self._line.setDirection(direction)
            self._line.setAlignment(
                self.recipe, Qt.AlignmentFlag.AlignTop if wide else Qt.AlignmentFlag(0)
            )

    def _free(self) -> None:
        self.recipe.setMinimumWidth(0)
        self.recipe.setMaximumWidth(16_777_215)


class PlexPlaylistsDialog(ToolShell):
    """The recipe builder. (Its name is from the time it was a window of its own.)"""

    history_chosen = Signal(bool)

    # The Plex panel's buttons: open Settings at this field.
    settings_requested = Signal(str)
    library_requested = Signal()
    repeats_requested = Signal(str)
    sync_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        paths: tuple[Path, ...] = (),
        from_selection: bool = False,
        source_filter: PlaylistSourceFilter | None = None,
        shuffle_seed: Callable[[], int] = lambda: randbits(63),
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        live_delay: int = LIVE_DELAY_MS,
        leave: Callable[[QWidget, str, str], str] = ask_to_leave,
    ) -> None:
        super().__init__(
            words.RECIPE_EDITOR_TITLE(),
            "plex",
            description=words.PLEX_PLAYLISTS_SUBTITLE(),
            touches=("plex", "can_undo"),
            writing=lambda: self._runner.phase in _WRITES,
            running=lambda: self._runner.busy or self._reading_tags,
        )
        self.setAcceptDrops(True)
        self._factory = service_factory
        self._music_folder = ""
        self._started_at = monotonic()
        self._last_position = (0, 0)
        self.current_selection: Callable[[], tuple[Path, ...] | None] = tuple
        self._paths = paths
        self._from_selection = from_selection
        self._initial_filter = source_filter
        self._source_filter: Document | None = None
        self._pending_scope: Scope | None = None
        self._shuffle_seed = shuffle_seed
        self._seed: int | None = None
        self.default_order: Callable[[], str] = lambda: LISTED
        self._confirm = confirm
        self._leave = leave
        self._after_save: Callable[[], None] | None = None
        self._stand_in = f"BeatNeat {uuid4().hex}"
        # A tag read keeps the service that runs it; every other step takes a fresh one, so a
        # window that became the writer needs no reopening. The preview reads on its own.
        self._run_service: ToolService | None = None
        self._look_service: ToolService | None = None
        self._recipes: dict[str, Document] = {}
        self._recipe_id: str | None = None
        self._selection: tuple[Document, ...] = ()
        self._fixed_ids: tuple[int, ...] = ()
        self._loaded = self._needs_setup = self._list_failed = False
        self._opening = True
        self._updating = self._dirty = False
        self._notice = ""
        # Any edit; and the edits the preview belongs to (a new name is not one of those).
        self._revision = self._look_revision = 0
        self._check_revision: int | None = None
        self._look_stop = Event()
        self._look_note = ""
        self._look_later = False
        self._on_screen: bool | None = None  # (None: never shown yet, so nobody left)
        self._track_keys = PlexTrackKeys()
        self._recipe_source = RULES
        self._preview: Document = {}
        self._previewed_at: datetime | None = None
        self._problem = ""
        self._run: Document = {}
        self._writing_name = ""
        self._done_id = ""
        self._announced: set[str] = set()
        self._cancel = Event()
        self._can_cancel = Event()
        self._apply_after_check = False
        self._focus: QWidget | None = None
        self._done_item: Document = {}
        self._undoing: Document = {}
        self._closing = Event()
        self._runner = TaskRunner(self)
        self._runner.progress.connect(self._show_progress)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh_page)
        self._live = TaskRunner(self)
        self._live.progress.connect(self._show_looking)
        self._live.succeeded.connect(self._looked)
        self._live.failed.connect(self._look_failed)
        self._live.busy_changed.connect(self._refresh_page)
        self._own_changes = TaskRunner(self, asked=False)
        self._own_changes.succeeded.connect(self._add_own_changes)
        self._own_read: set[str] = set()
        self._first_read = QTimer(self, singleShot=True)
        self._first_read.timeout.connect(self._load)
        self._live_timer = QTimer(self, singleShot=True, interval=live_delay)
        self._live_timer.timeout.connect(self._look)
        self._run_timer = QTimer(self, interval=800)
        self._run_timer.timeout.connect(lambda: self._run_action("get"))

        self._build_scope()
        # From the outside in: Qt restyles everything inside a widget that moves into another
        # one, so the frames stand in the page before they are filled.
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        self.set_body(body)
        self.setup_panel = QFrame(body)
        column.addWidget(self.setup_panel, 0, Qt.AlignmentFlag.AlignTop)
        self._build_setup()
        self._build_recovery(column)
        self.builder = _Builder(body)
        column.addWidget(self.builder, 1)
        self._build_recipe()
        self._results = QVBoxLayout(self.builder.results)
        self._results.setContentsMargins(0, 0, 0, 0)
        self._results.setSpacing(10)
        self.warning = WarningRow(self.builder.results)
        self._results.addWidget(self.warning)
        self.unmatched = QPlainTextEdit()
        self.unmatched.setReadOnly(True)
        self.unmatched.setMaximumHeight(104)
        self.unmatched.setAccessibleName(words.LISTS_OMITTED())
        self.go_sync = QPushButton(words.LISTS_SYNC())
        self.go_sync.clicked.connect(lambda: self.sync_requested.emit())
        self._results.addWidget(self.unmatched)
        self._results.addWidget(self.go_sync)
        self.comparison = PlaylistComparison(session_factory, self.builder.results)
        self._results.addWidget(self.comparison, 1)
        self.history = PlaylistHistory(session_factory, body, named=self._playlist_name)
        self.history.selected.connect(self._refresh_page)
        column.addWidget(self.history, 1)

        self.save_button = QPushButton(words.PLEX_PLAYLISTS_SAVE_ONLY())
        self.save_button.setObjectName("playlistSaveButton")
        self.save_button.setProperty("actionIcon", "none")
        self.save_button.setAutoDefault(False)
        buttons = cast(WrappingRowLayout, self.bar.buttons.layout())
        self.repeats_button = QPushButton(words.PLAYLIST_OPEN_REPEATS())
        self.repeats_button.setAutoDefault(False)
        self.repeats_button.clicked.connect(self._open_repeats)
        buttons.addWidget(self.repeats_button)
        buttons.addWidget(self.name_button)
        buttons.addWidget(self.save_button)
        # Apply stays the last button of the bar.
        buttons.removeWidget(self.bar.apply_button)
        buttons.addWidget(self.bar.apply_button)
        self.apply_button = self.bar.apply_button
        self.bar.done.hint_label.setText(words.PLEX_PLAYLISTS_DONE_HINT())
        self._open_file = self.addAction(words.M3U_OPEN())
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self._open_file.triggered.connect(self._choose_file)

        self.on_write(self.save_button, "save playlist recipes", self._save, self._shown_now)
        self.on_write(self.apply_button, "change Plex playlists", self._apply, self._shown_now)
        self.on_write(self.delete_button, "delete playlist recipes", self._delete, self._shown_now)
        self.on_write(
            self.history.undo_button, "undo a playlist change", self._undo_selected, self._chosen_id
        )
        self.on_write(
            self.history.keep_button,
            "close a playlist change",
            self._keep_selected,
            self._chosen_id,
        )
        self.on_write(
            self.bar.undo_button, "undo a playlist change", self._undo_done, lambda: self._done_id
        )
        self.on_write(self.warning.button, "read playlist tags", self._start_read)
        self.summary.check_button.clicked.connect(self._check)
        self.run_line.pause_button.clicked.connect(lambda: self._run_action("pause"))
        self.run_line.continue_button.clicked.connect(lambda: self._run_action("resume"))
        self.run_line.cancel_button.clicked.connect(self._cancel_step)
        self.setup_button.clicked.connect(lambda: self.settings_requested.emit("plex_enabled"))
        self.setup_file_button.clicked.connect(
            lambda: self.settings_requested.emit("media_server_navidrome")
        )
        self._load_recipe(None)
        self._first_read.start(0)
        self._refresh_page()

    # The page's parts -------------------------------------------------------------------------

    def _build_scope(self) -> None:
        bar = QWidget()
        bar.setObjectName("playlistRecipeBar")
        row = WrappingRowLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.recipe_label = QLabel(words.RECIPE_EDITOR_RECIPE())
        self.recipe_label.setProperty("typeStyle", "bodyStrong")
        row.addWidget(self.recipe_label)
        self.recipe = searchable(shrinking(QComboBox()))
        self.recipe.setMinimumContentsLength(18)
        self.recipe.setAccessibleName(words.RECIPE_EDITOR_SAVED())
        self.recipe.setPlaceholderText(words.RECIPE_EDITOR_CHOOSE_SAVED())
        self.recipe.currentIndexChanged.connect(self._choose_recipe)
        row.addWidget(self.recipe)
        self.badge = QLabel()
        self.badge.setObjectName("toolPageTouch")
        self.badge.setProperty("touch", "records")
        row.addWidget(self.badge)
        self.new_button = QPushButton(words.RECIPE_EDITOR_NEW())
        self.new_button.setProperty("actionIcon", "none")
        self.new_button.setAutoDefault(False)
        self.new_button.clicked.connect(self._new_recipe)
        row.addWidget(self.new_button)
        self.delete_button = QPushButton(words.RECIPE_EDITOR_DELETE_PROMPT())
        self.delete_button.setProperty("kind", "quiet")
        self.delete_button.setProperty("actionIcon", "none")
        self.delete_button.setAutoDefault(False)
        row.addWidget(self.delete_button)
        row.addStretch()
        self.view = SourceChoice(
            words.PLEX_PLAYLISTS_VIEW(),
            (
                (_BUILDER, words.PLEX_PLAYLISTS_BUILDER()),
                (_HISTORY, words.PLEX_PLAYLISTS_HISTORY()),
            ),
        )
        self.view.chosen.connect(lambda _view: self._refresh_page())
        row.addWidget(self.view)
        self.add_scope(bar)

    def _set_view(self, value: str) -> None:
        self.view.set_value(value)
        self.history_chosen.emit(value == _HISTORY)

    def _build_recipe(self) -> None:
        self.recipe_panel = self.builder.recipe
        self.recipe_panel.setObjectName("toolPageWhy")
        self.recipe_panel.setAccessibleName(words.RECIPE_EDITOR_EDITOR())
        self._recipe_column = column = QVBoxLayout(self.recipe_panel)
        column.setContentsMargins(14, 12, 14, 14)
        column.setSpacing(8)
        self.source_heading = heading(menus.LIST_SOURCE())
        column.addWidget(self.source_heading)
        self.source = SourceChoice(
            words.RECIPE_EDITOR_SOURCE(),
            (
                (RULES, words.PLEX_PLAYLISTS_SOURCE_RULES()),
                (SELECTED, words.PLEX_PLAYLISTS_SOURCE_SELECTED()),
                (M3U_FILE, words.PLEX_PLAYLISTS_SOURCE_FILE()),
            ),
        )
        self.source.chosen.connect(self._choose_source)
        column.addWidget(self.source)
        self.use_current = QPushButton(words.LISTS_USE_CURRENT())
        self.use_current.clicked.connect(self._use_current)
        column.addWidget(self.use_current)
        column.addWidget(note(words.LISTS_SNAPSHOT()))
        self.source_note = note()
        column.addWidget(self.source_note)
        self.library_button = QPushButton(words.NAV_LIBRARY())
        self.library_button.clicked.connect(self.library_requested)
        column.addWidget(self.library_button)
        self.rules_heading = heading(menus.LIST_ALL_RULES())
        column.addWidget(self.rules_heading)
        self.rules = PlaylistRules(self.recipe_panel)
        self.rules.changed.connect(self._edited)
        column.addWidget(self.rules)
        self.order_heading = heading(words.PLEX_PLAYLISTS_ORDER())
        column.addWidget(self.order_heading)
        self.order = PlaylistOrder(self.recipe_panel)
        self.order.changed.connect(self._edited)
        self.order.shuffled.connect(self._shuffle)
        column.addWidget(self.order)
        self.order_settings = QPushButton(menus.LIST_NEW_ORDER())
        self.order_settings.setProperty("kind", "quiet")
        self.order_settings.clicked.connect(
            lambda: self.settings_requested.emit("tool_playlist_order")
        )
        column.addWidget(self.order_settings)
        self.order_help = note(words.PLAYLIST_ORDER_HINT())
        self.order_help.hide()
        column.addWidget(self.order_help)
        self.order.info_button.clicked.connect(
            lambda: self.order_help.setVisible(self.order_help.isHidden())
        )
        self.save_heading = heading(words.PLEX_PLAYLISTS_SAVE_TO())
        column.insertWidget(0, self.save_heading)
        self.destination = PlaylistDestination(parent=self.recipe_panel)
        self.destination.plex_setup.clicked.connect(
            lambda: self.settings_requested.emit("plex_playlist_refresh_existing")
        )
        self.destination.file_setup.clicked.connect(
            lambda: self.settings_requested.emit("media_server_navidrome")
        )
        self.destination.changed.connect(self._edited)
        self.destination.renamed.connect(self._renamed)
        column.insertWidget(1, self.destination)
        self.file_settings = self.destination.file_setup
        self.name_button = QPushButton(words.PLAYLIST_GO_NAME())
        self.name_button.clicked.connect(self._focus_name)
        self._m3u: M3uPanel | None = None

    def _focus_name(self) -> None:
        self.page_scroll.ensureWidgetVisible(self.destination.name)
        self.destination.name.setFocus()

    def _build_recovery(self, column: QVBoxLayout) -> None:
        self.recovery = QWidget()
        column.addWidget(self.recovery)
        self.recovery.hide()
        column_layout = QVBoxLayout(self.recovery)
        self.recovery_label = QLabel()
        self.recovery_label.setTextFormat(Qt.TextFormat.PlainText)
        self.recovery_label.setWordWrap(True)
        column_layout.addWidget(self.recovery_label)
        actions = QWidget()
        column_layout.addWidget(actions)
        layout = WrappingRowLayout(actions)
        self.recovery_row = QComboBox()
        self.recovery_row.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.recovery_row.setMinimumContentsLength(24)
        self.bring_back = QPushButton(words.PLAYLIST_BRING_BACK())
        self.leave = QPushButton(words.PLAYLIST_LEAVE())
        layout.addWidget(self.recovery_row)
        for button in (self.bring_back, self.leave):
            button.setAutoDefault(False)
            button.setMinimumHeight(24)
            layout.addWidget(button)
        self.recovery_row.currentIndexChanged.connect(self._show_recovery)
        self.on_write(
            self.bring_back,
            "change Plex playlists",
            self._restore_list,
            self.recovery_row.currentData,
        )
        self.on_write(
            self.leave,
            "close a playlist change",
            lambda: self._choose_recovery("leave"),
            self.recovery_row.currentData,
        )

    def _show_recovery(self) -> None:
        row = self.recovery_row.currentData()
        self.recovery.setVisible(bool(row))
        if not row:
            return
        label = self.recovery_row.currentText()
        if row.get("unconfirmed_add"):
            label = f"{label} {words.PLAYLIST_ADD_UNCONFIRMED()}"
        self.recovery_label.setText(label)
        self.recovery_row.setVisible(self.recovery_row.count() > 1)
        self.recovery_row.setAccessibleName(label)
        undo = "undo" in row["choices"]
        self.leave.setVisible("leave" in row["choices"])
        self.bring_back.setVisible(undo or "restore" in row["choices"])
        self.bring_back.setText(
            words.PLEX_PLAYLISTS_UNDO() if undo else words.PLAYLIST_BRING_BACK()
        )

    def _restore_list(self) -> None:
        row = self.recovery_row.currentData()
        if row:
            self._choose_recovery("undo" if "undo" in row["choices"] else "restore")

    def _choose_recovery(self, choice: str) -> None:
        row = self.recovery_row.currentData()
        if row and self.available and choice in row["choices"]:
            self._invoke(
                "recover_preview",
                "plex.playlists.carry.preview",
                {"carry_ids": [row["carry_id"]], "settle": choice},
            )

    def _confirm_recovery(self, preview: Document) -> None:
        row = self.recovery_row.currentData()
        choice = preview["settle"]
        if (
            self._left_page()
            or not row
            or [row["carry_id"]] != preview["carry_ids"]
            or choice not in row["choices"]
        ):
            return
        title = self.leave.text() if choice == "leave" else self.bring_back.text()
        waiting = preview.get("waiting")
        if waiting:
            summary = words.PLAYLIST_LEAVE_WAITING(n=waiting)
        elif choice == "leave":
            summary = words.PLAYLIST_LEAVE_WARNING()
        elif choice == "undo":
            summary = words.PLAYLIST_UNDO_WARNING(before=str(len(preview["before"])))
        else:
            summary = words.PLAYLIST_RESTORE_WARNING(
                now=str(len(preview["current"])), before=str(len(preview["before"]))
            )
        spec = WriteConfirmationSpec(
            title=title,
            summary=summary,
            scope=preview["name"],
            rows=tuple(
                ChangeRow(entry, preview["name"], None, title)
                for entry in preview.get("entries", ())
            ),
            steps=(),
            kind="change",
            no_undo=choice == "leave",
            can_undo=choice == "restore",
        )
        if (
            self._confirm(self, spec)
            and self.available
            and self.recovery_row.currentData() == row
            and not self._left_page()
            and not self.write_refused(
                "close a playlist change" if choice == "leave" else "change Plex playlists",
                lambda: self._choose_recovery(choice),
                title,
                self.recovery_row.currentData,
            )
        ):
            self._invoke(
                "recover",
                "plex.playlists.carry.execute",
                {k: preview[k] for k in ("carry_ids", "settle", "confirmation_id")},
            )

    def _build_setup(self) -> None:
        self.setup_panel.setObjectName("toolPageReadOnly")
        column = QVBoxLayout(self.setup_panel)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(8)
        column.addWidget(heading(words.PLEX_PLAYLISTS_SETUP()))
        column.addWidget(note(words.PLEX_PLAYLISTS_SETUP_NOTE()))
        self.setup_reason = note(words.PLAYLIST_SETUP())
        column.addWidget(self.setup_reason)
        actions = QWidget()
        actions.setProperty("settingsTransparent", True)
        row = WrappingRowLayout(actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.setup_button = QPushButton(words.PLAYLIST_TEST())
        self.setup_button.setProperty("kind", "primary")
        self.setup_button.setAccessibleName(words.LIBRARY_PLEX_SETUP_NAME())
        self.setup_file_button = QPushButton(words.PLEX_PLAYLISTS_SETUP_FILE())
        self.retry = QPushButton(words.TOOL_PAGE_CHECK_AGAIN())
        self.retry.clicked.connect(self._read_lists)
        for button in (self.setup_button, self.setup_file_button, self.retry):
            button.setAutoDefault(False)
            button.setProperty("actionIcon", "none")
            row.addWidget(button)
        column.addWidget(actions)
        self.setup_panel.hide()

    @property
    def m3u(self) -> M3uPanel:
        """Build these controls only when the person first chooses the file source."""

        if self._m3u is None:
            panel = self._m3u = M3uPanel(self)
            panel.last_folder = self._music_folder
            buttons = cast(WrappingRowLayout, self.bar.buttons.layout())
            buttons.insertWidget(buttons.indexOf(self.apply_button), panel.only_matches)
            buttons.let_shrink(panel.only_matches)
            self._recipe_column.insertWidget(
                self._recipe_column.indexOf(self.source_note) + 1, panel.editor
            )
            self._results.addWidget(panel.review, 1)
            panel.chosen.connect(self._file_chosen)
            panel.edited.connect(self._file_edited)
            panel.requested.connect(self._check_file)
        return self._m3u

    # Opening ----------------------------------------------------------------------------------

    @Slot()
    def _load(self) -> None:
        self._read_lists()

    def _use_current(self) -> None:
        if not self.available:
            return
        paths = self.current_selection()
        if paths is None:  # The Library already explained why it cannot supply the selection.
            return
        if not paths:
            self.outcome.show_outcome(words.LISTS_SELECT_FIRST())
            return
        self._paths, self._selection, self._fixed_ids = paths, (), ()
        self._track_keys = PlexTrackKeys()
        self._recipe_source = SELECTED
        self.source.set_value(SELECTED)
        self._dirty = True
        self._outdate()
        self._read_lists()

    def _read_lists(self, *, check: bool = False) -> None:
        self._check_revision = self._look_revision if check else None
        self._invoke("list", _OPERATIONS + "list", {"include_targets": True})

    @property
    def _reading_tags(self) -> bool:
        return self._run.get("status") in _ACTIVE

    @property
    def available(self) -> bool:
        """Whether nothing but the preview runs, so that a new step can begin."""

        return not self._first_read.isActive() and not self._runner.busy and not self._reading_tags

    def _busy_task(self) -> str:
        if self._runner.busy:
            return _BUSY.get(self._runner.phase, words.RECIPE_PREVIEW_JOB_REQUEST)()
        if self._first_read.isActive():
            return words.RECIPE_PREVIEW_JOB_LIST()
        return words.RECIPE_PREVIEW_JOB_READ() if self._reading_tags else ""

    def _busy_reason(self) -> str:
        task = self._busy_task()
        if task and viewing_draft():
            return words.RECIPE_PREVIEW_WAIT(job=task)
        return waits_for(task) if task else ""

    def reload_scope(
        self,
        paths: tuple[Path, ...],
        *,
        from_selection: bool,
        source_filter: PlaylistSourceFilter | None = None,
    ) -> None:
        """Start again with other tracks; a running step ends first. Edits that are not saved
        stay when the page opens as it was, and are asked about when it gets other tracks."""

        self._notice = ""
        self._take_scope((paths, from_selection, source_filter))

    def _take_scope(self, scope: Scope) -> None:
        if not self.available:
            self._pending_scope = scope
            self.outcome.show_outcome(words.RECIPE_PREVIEW_PENDING(job=self._busy_task()))
            return
        self._pending_scope = None
        if self._has_edits and scope == (self._paths, self._from_selection, self._initial_filter):
            self._open_again()
            self._read_lists()
            return
        self._leave_edits(lambda: self._start_scope(scope))

    def _open_again(self) -> None:
        """The page is opened: what it announces on opening is said again."""

        self._announced.clear()
        self._opening = True
        self._track_keys = PlexTrackKeys()
        self.outcome.show_outcome(self._notice)

    def _start_scope(self, scope: Scope) -> None:
        self._release_services()
        self._paths, self._from_selection, self._initial_filter = scope
        self._selection = ()
        self._run = {}
        self._forget_done()
        self._open_again()
        self._set_view(_BUILDER)
        self._load_recipe(None)
        self._read_lists()

    def show_notice(self, text: str) -> None:
        """0.9.8: say how the page opened (more tracks were selected than a playlist of selected
        tracks takes). The line stays past the page's first read."""

        self._notice = text
        self.outcome.show_outcome(text)

    def _fill_lists(self, result: Document) -> None:
        check = self._check_revision == self._look_revision
        self._check_revision = None
        if self._list_failed:
            self.outcome.show_outcome("")
        self._loaded, self._needs_setup, self._list_failed = True, False, False
        self._selection = tuple(result.get("selection_tracks", ()))
        self._recipes = {item["recipe_id"]: item for item in result["recipes"]}
        with QSignalBlocker(self.recipe):
            self.recipe.clear()
            for recipe_id, data in self._recipes.items():
                self.recipe.addItem(data["name"], recipe_id)
            if self._recipe_id not in self._recipes:
                self._recipe_id = None
            self.recipe.setCurrentIndex(self.recipe.findData(self._recipe_id))
        self._updating = True
        self._music_folder = result.get("music_folder", "")
        self.rules.music_folder = self._music_folder
        if "rule_counts" in result:
            self.rules.set_counts(result["rule_counts"])
        else:
            self.rules.set_decades(result.get("decades", ()))
        self.destination.set_targets(
            result["targets"],
            file_available=bool(result.get("file_destination_available")),
            default_folder=result.get("default_file_folder", ""),
        )
        if result.get("plex_targets_unavailable"):
            self.destination.existing_note.hide()
        self._updating = False
        with QSignalBlocker(self.recovery_row):
            self.recovery_row.clear()
            for row in result.get("recoveries", ()):
                label = (
                    words.PLAYLIST_STILL_WAITING(name=row["name"], n=row["waiting"])
                    if row.get("waiting")
                    else words.PLAYLIST_UNDO_RESTORE(name=row["name"])
                    if "undo" in row["choices"]
                    else words.PLAYLIST_CARRY_INTERRUPTED(
                        name=row["name"], position=str(row["position"])
                    )
                )
                self.recovery_row.addItem(label, row)
        self._show_recovery()
        self.history.set_changes(result["changes"])
        self._own_read.clear()
        if not self._dirty:
            # Edits that are not saved stay; else the recipe is shown as it is stored now (an
            # Undo can have taken its playlist away).
            source = self.source.value()
            self._load_recipe(self._recipe_id)
            if source == M3U_FILE:
                self.source.set_value(M3U_FILE)
        self._follow_history()
        opening, self._opening = self._opening, False
        if opening or self.outcome.isHidden():
            # A later re-read never replaces what the card says about an Apply or an Undo.
            if opening and self._notice:
                self.outcome.show_outcome(self._notice)
            elif result.get("plex_targets_unavailable"):
                self.outcome.show_outcome(
                    words.PLAYLIST_UNREACHABLE(),
                    "danger",
                    (
                        (words.TOOL_PAGE_CHECK_AGAIN(), self._read_lists),
                        (
                            words.PLAYLIST_TEST(),
                            lambda: self.settings_requested.emit("plex_enabled"),
                        ),
                    ),
                )
            elif problem := result.get("selection_problem"):
                self.outcome.show_outcome(str(problem), "danger")
        self._announce_unfinished()
        self._live_timer.stop()
        self._look(at_once=check)

    def _announce_unfinished(self) -> None:
        """An unfinished change waits for Undo or Keep. Say so once whenever the page opens, and
        as soon as a change of this page ends that way, below what the card says already."""

        waiting = [item for item in self.history.changes if unfinished(item)]
        item = next((item for item in waiting if str(item["id"]) not in self._announced), None)
        if item is None:
            return
        self._announced.update(str(item["id"]) for item in waiting)
        change = str(item["id"])
        if item.get("unconfirmed_add") and self._choice_index(change) >= 0:
            # Ordinary Undo cannot identify this entry. Take the person to the two
            # separately previewed choices, even if several lists were interrupted.
            self.outcome.show_outcome(
                words.PLAYLIST_ADD_UNCONFIRMED(),
                "danger",
                ((words.PLAYLIST_SHOW_CHOICES(), lambda: self._focus_choices(change)),),
            )
            return
        actions: list[tuple[str, Callable[[], object]]] = [
            (words.PLEX_PLAYLISTS_UNDO(), lambda: self._settle_unfinished(change, keep=False))
        ]
        if can_keep(item):
            actions.append(
                (words.PLEX_PLAYLISTS_KEEP(), lambda: self._settle_unfinished(change, keep=True))
            )
        text = words.PLEX_PLAYLISTS_UNFINISHED(name=self._playlist_name(item))
        if not self.outcome.isHidden():
            text = f"{self.outcome.message_label.text()}\n{text}"
        self.outcome.show_outcome(text, "danger", tuple(actions))

    def _choice_index(self, change: str) -> int:
        for index in range(self.recovery_row.count()):
            row = self.recovery_row.itemData(index)
            if row.get("carry_id") == change and row.get("unconfirmed_add"):
                return index
        return -1

    def _focus_choices(self, change: str) -> None:
        index = self._choice_index(change)
        if index < 0:
            self._read_lists()
            return
        self.recovery_row.setCurrentIndex(index)
        self.page_scroll.ensureWidgetVisible(self.recovery)
        self.leave.setFocus()

    def _settle_unfinished(self, change: str, *, keep: bool) -> None:
        self._set_view(_HISTORY)
        self.history.select(change)
        button = self.history.keep_button if keep else self.history.undo_button
        button.click()

    def _follow_history(self) -> None:
        self.history.show_for(self._recipe_id, from_file=self.source.value() == M3U_FILE)
        self.view.set_words(
            _HISTORY,
            words.PLEX_PLAYLISTS_HISTORY_COUNT(n=len(self.history.changes))
            if self.history.changes
            else words.PLEX_PLAYLISTS_HISTORY(),
        )
        recipe_id = self._recipe_id
        if (
            recipe_id is not None
            and recipe_id not in self._own_read
            and len(self.history.changes) >= _NEWEST
        ):
            self._own_changes.replace_when_idle(lambda: self._read_own_changes(recipe_id))

    def _read_own_changes(self, recipe_id: str) -> None:
        """This recipe's own changes: newer ones of other playlists can have pushed them out of
        the list of all. A read beside the page's steps."""

        if self._closing.is_set() or recipe_id != self._recipe_id:
            return
        factory = self._factory

        def work(_progress: Progress) -> tuple[str, object]:
            answer = _reader(factory()).invoke(_OPERATIONS + "list", {"recipe_id": recipe_id})
            return recipe_id, answer["changes"]

        self._own_changes.start("own", work)

    @Slot(str, object)
    def _add_own_changes(self, _phase: str, result: object) -> None:
        recipe_id, changes = cast("tuple[str, list[Document]]", result)
        self._own_read.add(recipe_id)
        chosen = self.history.current() if self.view.value() == _HISTORY else None
        self.history.add_changes(changes)
        if recipe_id == self._recipe_id:
            self._follow_history()
            if chosen is not None:
                self.history.select(str(chosen["id"]))
        self._refresh_page()

    def _playlist_name(self, change: Mapping[str, Any]) -> str:
        """What a change's playlist is called; with its number when two share the title."""

        started, outcome = change.get("started") or {}, change.get("outcome") or {}
        key = outcome.get("playlist_key") or started.get("playlist_key")
        return self.destination.named(playlist_title(change), key)

    # The recipe -------------------------------------------------------------------------------

    @Slot()
    def _choose_recipe(self) -> None:
        chosen = self.recipe.currentData()
        self._leave_edits(lambda: self._go_to(chosen))

    @Slot()
    def _new_recipe(self) -> None:
        self.outcome.show_outcome("")
        self._leave_edits(self._go_to_new)

    def _go_to_new(self) -> None:
        self._go_to(None)
        self.rules.add_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _go_to(self, recipe_id: str | None) -> None:
        self._forget_done()
        self._load_recipe(recipe_id)
        self._show_choice()
        self._follow_history()
        self._look_soon(now=True)

    def _show_choice(self) -> None:
        with QSignalBlocker(self.recipe):
            self.recipe.setCurrentIndex(self.recipe.findData(self._recipe_id))

    @property
    def _has_edits(self) -> bool:
        """Whether leaving the recipe would lose something the person entered."""

        return self._dirty and not (
            self._recipe_id is None
            and self._nothing_to_look_at
            and not self.destination.name.text().strip()
        )

    def _leave_edits(self, then: Callable[[], None]) -> None:
        """Go on to something else. Edits that are not saved are asked about first."""

        if not self._has_edits:
            then()
            return
        if self.source.value() == M3U_FILE:
            # The question is about the recipe, so the page shows it.
            self.source.set_value(self._recipe_source)
            self._outdate()
            self._follow_history()
        saved = self._recipes.get(self._recipe_id or "", {})
        answer = self._leave(self, str(saved.get("name") or ""), self._why_not_saved(True))
        if answer == "drop":
            self._dirty = False
            then()
            return
        self._show_choice()
        if answer == "save":
            self._save_and(then)
        elif not self._preview:
            self._look_soon(now=True)

    def _save_and(self, then: Callable[[], None]) -> None:
        """Save the recipe, then go on; when it can't be saved, the page stays as it is."""

        if not self.available or self.write_refused(
            "save playlist recipes",
            lambda: self._save_and(then),
            self.save_button.text(),
            self._shown_now,
        ):
            return
        self._after_save = then
        self._save()

    def _load_recipe(self, recipe_id: str | None) -> None:
        """Show a saved recipe, or a new one for what the page was opened with."""

        self._updating = True
        self._recipe_id = recipe_id
        data = self._recipes.get(recipe_id or "", {})
        self._fixed_ids = tuple(data.get("track_ids", ()))
        fixed = bool(self._fixed_ids) or (self._from_selection and bool(self._paths) and not data)
        self._recipe_source = SELECTED if fixed else RULES
        self.source.set_value(self._recipe_source)
        rule = data.get("rule") or {}
        opened_with = (
            None if self._initial_filter is None else self._initial_filter.model_dump(mode="json")
        )
        self._source_filter = rule.get("source_filter") if data else opened_with
        self.rules.set_rule(rule)
        sort = data.get("sort") or {}
        self._seed = sort.get("seed")
        self.order.set_value(
            (sort.get("field") or rule.get("order")) if data else self.default_order(),
            descending=bool(sort.get("descending")),
            then_by=sort.get("then_by"),
            then_descending=bool(sort.get("then_descending")),
        )
        self.destination.set_value(
            playlist_key=data.get("playlist_key"),
            file_path=data.get("file_path"),
            name=data.get("name", ""),
        )
        self._updating = self._dirty = False
        self._outdate()

    @Slot(str)
    def _choose_source(self, source: str) -> None:
        self._forget_done()
        self.outcome.show_outcome("")
        if source == M3U_FILE:
            self._outdate()
            self._follow_history()
            self._refresh_page()
            return
        self._recipe_source = source
        self._edited()
        self._follow_history()

    @Slot()
    def _shuffle(self) -> None:
        self._seed = self._shuffle_seed()
        self._edited()

    @Slot()
    def _edited(self) -> None:
        if self._updating:
            return
        self._dirty = True
        self._forget_done()
        # The shown rows stay, without an Apply, until the new preview replaces them.
        self._outdate(refresh=False)
        self._look_soon()

    @Slot()
    def _renamed(self) -> None:
        """Another name is an edit, but the songs and their order are what they were."""

        if self._updating:
            return
        self._dirty = True
        self._revision += 1
        self._forget_done()
        self._refresh_page()

    def _outdate(self, *, refresh: bool = True) -> None:
        """What the page shows no longer belongs to its choices: nothing can be applied, and a
        preview that runs asks Plex nothing more."""

        self._revision += 1
        self._look_revision += 1
        self._preview = {}
        self._problem = self._look_note = ""
        self._look_later = False
        self._live_timer.stop()
        self._look_stop.set()
        self._live.discard()
        if refresh:
            self._refresh_page()

    def _forget_done(self) -> None:
        self._done_id = ""
        self.bar.done.hide()

    def _shown_now(self) -> object:
        """What a click acts on; a click that had to wait for writing checks it again."""

        return self._recipe_id, self.source.value(), self._revision

    def _chosen_id(self) -> object:
        item = self.history.current()
        return None if item is None else item["id"]

    @property
    def _track_ids(self) -> tuple[int, ...]:
        return self._fixed_ids or tuple(int(row["id"]) for row in self._selection)

    def _document(self, *, name: str | None = None) -> Document:
        """The recipe as the page shows it. ValueError, in words, for a value that can't be
        used. ``name`` stands in while the preview is made and the name is not settled."""

        data: Document = {"name": self.destination.name.text() if name is None else name}
        if self.destination.kind == TO_FILE:
            data["file_path"] = self.destination.path.text().strip()
        else:
            data["playlist_key"] = self.destination.playlist_key
            if data["playlist_key"]:
                data["review_existing"] = True
        if self.order.incomplete():
            raise ValueError(menus.LIST_PICK_FIELD())
        order, descending = self.order.value()
        if order not in {LISTED, BY_KEY}:
            if order == RANDOM and self._seed is None:
                self._seed = self._shuffle_seed()
            data["sort"] = PlaylistRecipeSort.model_validate(
                {
                    "field": order,
                    **self.order.secondary(),
                    "descending": descending,
                    "seed": self._seed if order == RANDOM else None,
                }
            ).model_dump(mode="json")
        if self.source.value() == SELECTED:
            ids = self._track_ids
            if not ids:
                raise ValueError(words.RECIPE_EDITOR_SELECT())
            if len(ids) > RECIPE_LIMIT:
                raise ValueError(words.PLEX_PLAYLISTS_RECIPE_LIMIT())
            data["track_ids"] = list(ids)
            return data
        if self.rules.incomplete:
            raise ValueError(self.rules.incomplete)
        data["rule"] = self.rules.rule()
        if order == BY_KEY:
            data["rule"]["order"] = BY_KEY
        if self._source_filter is not None:
            data["rule"]["source_filter"] = self._source_filter
        if self._nothing_to_look_at:
            raise ValueError(words.PLEX_PLAYLISTS_NO_RULES())
        return data

    def _checked_document(self, *, name: str | None = None) -> Document:
        """The recipe as the service takes it: what it would refuse is said in the page's words,
        never in those of the check itself."""

        data = self._document(name=name)
        try:
            PlaylistRecipeInput.model_validate(data)
        except ValueError as error:
            raise ValueError(words.PLEX_PLAYLISTS_NOT_USABLE()) from error
        return data

    # The preview that follows the edits ---------------------------------------------------------

    @property
    def _nothing_to_look_at(self) -> bool:
        """Rules without a value would list the whole library; an order alone is no rule."""

        return self.source.value() == RULES and not self.rules.count and self._source_filter is None

    def _look_soon(self, *, now: bool = False) -> None:
        if self._loaded and not self._needs_setup and self.source.value() != M3U_FILE:
            if now:
                self._live_timer.stop()
                self._look()
                return
            self._live_timer.start()
        self._refresh_page()

    @Slot()
    def _look(self, *, at_once: bool = False) -> None:
        """Preview the page's recipe as it is, saved or not. This reads and stores nothing.
        ``at_once``: the person asked for it, so many questions to Plex wait for no pause."""

        if self._on_screen is False:
            self._look_later = True
            return
        if self._closing.is_set() or self.source.value() == M3U_FILE or self._nothing_to_look_at:
            self._refresh_page()
            return
        if self.destination.file_missing:
            self._refresh_page()
            return
        try:
            data = self._checked_document(
                name=self._stand_in if self.destination.missing() else None
            )
        except ValueError as error:
            self._problem = str(error)
            self._refresh_page()
            return
        arguments: Document = {"recipe": data}
        if self._recipe_id:
            arguments["recipe_id"] = self._recipe_id
        revision = self._look_revision
        pause = 0.0 if at_once else MANY_FOLDERS_PAUSE
        self._look_stop.set()
        self._live.replace_when_idle(lambda: self._start_look(revision, arguments, pause))

    def _start_look(self, revision: int, arguments: Document, seconds: float) -> None:
        if revision != self._look_revision or self._closing.is_set():
            return
        saved, factory, known = self._look_service, self._factory, self._track_keys
        stop = self._look_stop = Event()

        def work(progress: Progress) -> tuple[ToolService, int, Document]:
            def pause(folders: int) -> None:
                if folders > MANY_FOLDERS and seconds:
                    progress(0, folders, _PAUSE)
                    stop.wait(seconds)

            # The server would keep every preview as a run. This window's own service reads as
            # well, also while another program writes.
            reader = saved or _reader(factory())
            controls = _PreviewControls(stop.is_set, progress, pause, known)
            report = reader.invoke(_OPERATIONS + "preview", arguments, controls=controls)
            if not stop.is_set() and not _stopped(report):
                report = dict(report)
                report["_comparison"] = compare_orders(
                    report.get("before") or (), report.get("after") or ()
                )
            return reader, revision, report

        self._started_at = monotonic()
        self._last_position = (0, 0)
        self._live.start("look", work)
        self._refresh_page()

    @Slot(str, int, int, str)
    def _show_looking(self, _phase: str, done: int, total: int, message: str) -> None:
        """What a preview that takes long is doing."""

        self._look_note = (
            words.PLEX_PLAYLISTS_MANY_FOLDERS(n=total)
            if message == _PAUSE
            else words.PLAYLIST_LOOKUP()
            if total > 500
            else words.PLEX_PLAYLISTS_ASKING(done=done, total=total)
        )
        if total and message != _PAUSE:
            if total > 500 and done > 0:
                self._round_trip = (monotonic() - self._started_at) / max(1, done / 1000)
            self._look_note = self._progress_text(done, total, self._look_note)
            self.run_line.progress_bar.setRange(0, total)
            self.run_line.progress_bar.setValue(done)
        self.summary.note_label.setText(self._look_note)
        self.run_line.progress_label.setText(self._look_note)

    def _progress_text(self, done: int, total: int, message: str) -> str:
        if not total:
            return message
        if self._last_position[1] != total or self._last_position[0] > done:
            self._started_at = monotonic()
        self._last_position = (done, total)
        seconds = (monotonic() - self._started_at) * (total - done) / done if done else None
        part = words.PLAYLIST_PROGRESS(
            done=f"{done:,}",
            total=f"{total:,}",
            percent=str(100 * done // total),
            left=time_left_text(seconds, clock=False),
        )
        return f"{message} · {part}"

    def hideEvent(self, event: QHideEvent) -> None:
        """Nobody looks: a preview that runs asks Plex nothing more until the page is back."""

        super().hideEvent(event)
        if event.spontaneous() or not self._on_screen:
            return  # (Qt hides a page on its way into a window as well.)
        self._on_screen = False
        if self._live.busy or self._live_timer.isActive():
            self._outdate(refresh=False)
            self._look_later = True

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if event.spontaneous():
            return
        self._on_screen = True
        # Plex may have scanned while this page was hidden, even on a list refresh.
        self._track_keys.forget_missing()
        if (
            (self._loaded or self._list_failed)
            and self.available
            and self.source.value() != M3U_FILE
        ):
            self._outdate()
            self._read_lists()
            return
        if self._look_later:
            self._look_later = False
            self._look_soon(now=True)

    @Slot(str, object)
    def _looked(self, _phase: str, outcome: object) -> None:
        self._look_service, revision, report = cast("tuple[ToolService, int, Document]", outcome)
        self._look_note = ""
        if revision == self._look_revision and not _stopped(report):
            self._preview = report
            self._previewed_at = datetime.now(UTC)
            self._problem = ""
            self._show_orders()
        self._refresh_page()

    @Slot(str, str)
    def _look_failed(self, _phase: str, message: str) -> None:
        self._look_service = None
        self._preview = {}
        self._problem = message
        self._refresh_page()

    @Slot()
    def _check(self) -> None:
        """Check again: the preview once more, or the chosen file."""

        if self._list_failed:
            self._read_lists()
        elif self.source.value() == M3U_FILE:
            self._check_file(-1)
        elif self.available:
            self._track_keys = PlexTrackKeys()
            self._outdate()
            if self._loaded and not self._needs_setup:
                self._read_lists(check=True)

    def _show_orders(self) -> None:
        report = self._preview
        ready = report.get("status") in {"ready", "unchanged"}
        creating = report.get("mode") == "create" or (
            "mode" not in report and self.destination.kind != TO_EXISTING
        )
        ordering = report.get("order_summary")
        self.comparison.show_orders(
            report.get("before") or (),
            report.get("after") or (),
            heading=(
                words.PLEX_PLAYLISTS_NEW_ORDER
                if creating
                else words.PLEX_PLAYLISTS_NOW_AFTER_FILE
                if report.get("file_path")
                else words.PLEX_PLAYLISTS_NOW_AFTER
            )(),
            empty=(words.RECIPE_EDITOR_NONE if ready else words.PLEX_PLAYLISTS_STOPPED)(),
            creating=creating,
            prepared=report.get("_comparison"),
            left_out=_left_out(report),
            ordering=""
            if ordering is None or not ready
            else ordering_words(
                ordering, report["omitted_tracks"], int(report.get("measured_order_facts") or 0)
            ),
        )

        if "missing_bpm" in report:
            from beatneat.ui.playlist_comparison import BPM

            self.comparison.table.setColumnHidden(BPM, False)

    # Steps on a worker --------------------------------------------------------------------------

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

        if window_closing(self):
            return
        catalog, factory, paths = current_catalog(), self._factory, self._paths
        saved = self._run_service if phase == "run" else None
        cancel, can_cancel, closing = self._cancel, self._can_cancel, self._closing
        cancel.clear()
        can_cancel.clear()

        def work(progress: Progress) -> tuple[ToolService, Document]:
            service = saved or factory()
            if phase != "list":
                _require_writer(service, catalog.render(words.RECIPE_EDITOR_WRITER_CHANGED))
            if phase == "run" and not isinstance(service, ToolServerService):
                service.operation_runs.background = True
            if phase == "m3u_review":
                with using_catalog(catalog):
                    lines = skipped_lines(service, args, is_cancelled=closing.is_set)
                    return service, {"preview": args, "spec": m3u_confirmation(args, lines)}
            if phase in _FOLLOWED:
                answer = _follow(service, operation, args, progress, cancel, can_cancel, closing)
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
            if phase == "list" and paths:
                with using_catalog(catalog):
                    try:
                        answer["selection_tracks"] = _selected_tracks(service, paths)
                    except ValueError as error:
                        answer["selection_problem"] = str(error)
            if then is not None:
                answer = service.invoke(*then)
            return service, answer

        self._runner.start(phase, work)
        self._refresh_page()

    @Slot(str, int, int, str)
    def _show_progress(self, phase: str, done: int, total: int, message: str) -> None:
        if phase in _FOLLOWED:
            self.run_line.progress_label.setText(self._progress_text(done, total, message))
            self.run_line.progress_bar.setRange(0, max(0, total))
            self.run_line.progress_bar.setValue(max(0, min(done, total)))
            self._refresh_page()

    @Slot()
    def _cancel_step(self) -> None:
        if self._live.busy and not self._runner.busy:
            self._outdate()
            self._problem = words.RECIPE_EDITOR_CANCELLED()
            self._refresh_page()
        elif self._runner.phase in _FOLLOWED:
            # Every click counts. Between the fresh preview and the change nothing can be
            # cancelled for a moment: the change is then not started, or the server gets the
            # request as soon as it takes one. A write that began goes on and is reported.
            self._cancel.set()
            self.run_line.progress_label.setText(words.RECIPE_EDITOR_REQUEST_CANCEL())
            self._refresh_page()
        # 0.8.61: Cancel asks first, then discards the tag read's progress.
        elif confirm_run_cancel(self, words.RECIPE_EDITOR_READING(), self._run, unit="files"):
            self._run_action("cancel")

    # Saving and changing the playlist -----------------------------------------------------------

    def _save(self) -> None:
        try:
            data = self._checked_document()
        except ValueError as error:
            self._after_save = None
            self.outcome.show_outcome(str(error), "danger")
            return
        self._invoke("save", _OPERATIONS + "save", {"recipe": data, "recipe_id": self._recipe_id})

    def _keep_saved(self, saved: Document) -> None:
        """The recipe on the page is stored now, with this ID."""

        recipe_id = str(saved["recipe_id"])
        self._recipes[recipe_id] = saved
        self._recipe_id = recipe_id
        self._dirty = False
        with QSignalBlocker(self.recipe):
            index = self.recipe.findData(recipe_id)
            if index < 0:
                self.recipe.addItem(saved["name"], recipe_id)
                index = self.recipe.count() - 1
            else:
                self.recipe.setItemText(index, saved["name"])
            self.recipe.setCurrentIndex(index)

    def _apply(self) -> None:
        """Confirm the shown change once, then save the recipe and change the playlist."""

        if self.source.value() == M3U_FILE:
            self._apply_file()
            return
        shown, revision = self._preview, self._revision
        if shown.get("status") != "ready":
            return
        try:
            data = self._checked_document()
        except ValueError as error:
            self.outcome.show_outcome(str(error), "danger")
            return
        if self.destination.kind != TO_EXISTING:
            # What is made gets the name that stands here now, typed after the preview or not.
            shown = {**shown, "name": data["name"].strip()}
        saves = self._dirty or self._recipe_id is None
        if not self._confirm(self, self._apply_spec(shown, data["name"] if saves else "")):
            self.outcome.show_outcome(words.PLEX_PLAYLISTS_DECLINED())
            return
        if self._revision != revision or not self.available:
            self.outcome.show_outcome(words.RECIPE_EDITOR_CHANGED(), "danger")
            return
        if self._refused_apply():
            return
        self._writing_name = self.destination.title or data["name"]
        self._start_apply(data if saves else None, shown)

    def _refused_apply(self) -> bool:
        return self.write_refused(
            "change Plex playlists", self._apply, self.apply_button.text(), self._shown_now
        )

    def _start_apply(self, data: Document | None, shown: Document) -> None:
        if window_closing(self):
            return
        factory, recipe_id, catalog = self._factory, self._recipe_id, current_catalog()
        cancel, can_cancel, closing = self._cancel, self._can_cancel, self._closing
        cancel.clear()
        can_cancel.set()

        def work(progress: Progress) -> tuple[ToolService, Document]:
            service = factory()
            _require_writer(service, catalog.render(words.RECIPE_EDITOR_WRITER_CHANGED))
            result: Document = {}
            chosen = recipe_id
            if data is not None:
                saved = service.invoke(
                    _OPERATIONS + "save", {"recipe": data, "recipe_id": recipe_id}
                )
                result["saved"], chosen = saved, saved["recipe_id"]
            try:
                fresh = _follow(
                    service,
                    _OPERATIONS + "preview",
                    {"recipe_id": chosen},
                    progress,
                    cancel,
                    can_cancel,
                    closing,
                )
                if _stopped(fresh) or cancel.is_set():
                    return service, {**result, "status": "cancelled"}
                if fresh.get("unconfirmed"):
                    # Only this check is unknown; the change was not started.
                    return service, {**result, "status": "no_answer"}
                if not fresh.get("confirmation_id") or _shown_order(fresh) != _shown_order(shown):
                    return service, {**result, "status": "outdated"}
                answer = _follow(
                    service,
                    _OPERATIONS + "execute",
                    {"recipe_id": chosen, "confirmation_id": fresh["confirmation_id"]},
                    progress,
                    cancel,
                    can_cancel,
                    closing,
                )
            except Exception as error:  # the saved recipe is kept; the page says both
                return service, {**result, "status": "failed", "error": str(error)}
            return service, {**result, **answer}

        self._runner.start("execute", work)
        self._refresh_page()

    def _apply_spec(self, shown: Document, saved_as: str) -> WriteConfirmationSpec:
        file_path = shown.get("file_path")
        creating = shown.get("mode") == "create" or (file_path and not shown["before"])
        name = str(self.destination.title or shown.get("name") or "")
        before, after = len(shown["before"]), len(shown["after"])
        counts = self.comparison.counts
        rows = (
            [
                ChangeRow(name, kind(), None, str(counts[key]))
                for key, kind in (
                    ("added", words.RECIPE_PREVIEW_ADDED),
                    ("removed", words.RECIPE_PREVIEW_REMOVED),
                    ("moved", words.RECIPE_PREVIEW_MOVED),
                )
                if counts.get(key)
            ]
            if not creating
            else []
        )
        rows.append(
            ChangeRow(
                name,
                words.RECIPE_EDITOR_TRACK_COUNT(),
                None if creating else str(before),
                str(after),
            )
        )
        if file_path:
            rows.insert(0, ChangeRow(name, words.RECIPE_EDITOR_FILE(), None, file_path))
        steps = [words.PLEX_PLAYLISTS_SAVES_RECIPE(name=saved_as)] if saved_as else []
        steps.append(
            words.RECIPE_EDITOR_VERIFY_FILE() if file_path else words.RECIPE_EDITOR_VERIFY_PLEX()
        )
        if file_path and shown.get("note"):
            steps.append(_playlist_note(shown["note"]))
        if counts.get("removed") and not creating:
            steps.append(words.PLEX_PLAYLISTS_LEAVES_OUT())
        if omitted := shown.get("omitted_tracks"):
            steps.append(words.RECIPE_PREVIEW_LEAVE(n=omitted))
        songs = words.PLEX_PLAYLISTS_SONGS
        summary = (
            words.PLEX_PLAYLISTS_SUMMARY_NEW(after=songs(n=after))
            if creating
            else words.PLEX_PLAYLISTS_SUMMARY_CHANGE(before=songs(n=before), after=songs(n=after))
        )
        if (
            not creating
            and not file_path
            and counts.get("moved")
            and not counts.get("added")
            and not counts.get("removed")
        ):
            summary = words.PLAYLIST_REORDER(count=f"{after:,}")
        if shown.get("skipped"):
            summary += "\n" + words.PLAYLIST_SKIPPED(
                good=f"{after:,}", other=f"{len(shown['skipped']):,}"
            )
        if saved_as and self._recipe_id is not None:
            # Undo knows the playlist only, so the recipe as it was is gone: said in view.
            saved = str(self._recipes.get(self._recipe_id, {}).get("name") or saved_as)
            summary = f"{summary}\n{words.PLEX_PLAYLISTS_SAVES_OVER(name=saved)}"
        title, button = (
            (words.PLEX_PLAYLISTS_CONFIRM_FILE, words.PLEX_PLAYLISTS_FILE_BUTTON)
            if file_path
            else (words.PLEX_PLAYLISTS_CONFIRM_CREATE, words.PLEX_PLAYLISTS_CREATE_BUTTON)
            if creating
            else (words.PLEX_PLAYLISTS_CONFIRM_UPDATE, words.PLEX_PLAYLISTS_UPDATE_BUTTON)
        )
        return WriteConfirmationSpec(
            title=title(name=name),
            summary=summary,
            show_details=bool(shown.get("skipped")),
            extra_details=_left_out(shown),
            extra_details_name=words.PLAYLIST_SKIPPED_TITLE(),
            rows=tuple(rows),
            steps=tuple(steps),
            reversibility=words.PLEX_PLAYLISTS_UNDO_NEW()
            if creating and not file_path
            else words.PLEX_PLAYLISTS_UNDO_LATER(),
            can_undo=True,
            unchanged=(words.EFFECT_FILES(),),
            confirm_label=button(),
            kind="write" if file_path else "change",
            item_heading=words.RECIPE_EDITOR_PLAYLIST(),
            eyebrow=words.RECIPE_EDITOR_CHANGES_FILE()
            if file_path
            else words.RECIPE_EDITOR_CHANGES_PLEX(),
        )

    def _applied(self, result: Document) -> None:
        saved = result.get("saved")
        if saved is not None:
            self._keep_saved(saved)
        status = result.get("status")
        if status in {"outdated", "no_answer", "failed", "cancelled", "stopped"} or result.get(
            "unconfirmed"
        ):
            text = {
                "stopped": words.PLAYLIST_INTERRUPTED(),
                "outdated": words.PLEX_PLAYLISTS_OUTDATED(),
                "no_answer": words.PLEX_PLAYLISTS_NO_ANSWER(),
                "cancelled": words.RECIPE_EDITOR_CANCELLED(),
            }.get(str(status)) or str(result.get("error") or result.get("unconfirmed"))
            if saved is not None and status not in {"outdated", "no_answer"}:
                # (The other two say it themselves.)
                text = f"{text}\n{words.PLEX_PLAYLISTS_RECIPE_SAVED()}"
            self.outcome.show_outcome(text, "neutral" if status == "cancelled" else "danger")
            self._track_keys = PlexTrackKeys()
            self._outdate()
            # The change may have begun: the history shows it with its Undo.
            self._read_lists()
            return
        name = self._writing_name
        created = self._preview.get("mode") == "create"
        self._show_done(
            result,
            name,
            {
                "recipe_id": self._recipe_id,
                "created": created,
                "before_count": len(self._preview.get("before", ())),
            },
        )
        if result.get("file_path"):
            self.outcome.show_outcome(words.RECIPE_EDITOR_NAVIDROME(), "ok")
        else:
            count = int(result.get("tracks") or len(self._preview.get("after") or ()))
            self.outcome.show_outcome(words.PLEX_PLAYLISTS_DONE(name=name, n=count), "ok")
        self._outdate()
        self._read_lists()

    def _show_done(self, result: Document, name: str, started: Document) -> None:
        """Offer Undo for exactly the change that was just made."""

        change = result.get("change_id")
        if not isinstance(change, str):
            return
        if file_path := result.get("file_path"):
            started["file_path"] = file_path
        self._done_id = change
        self.bar.done.hint_label.setText(f"{name} · {words.PLEX_PLAYLISTS_DONE_HINT()}")
        self._done_item = {"id": change, "started": {"title": name, **started}}
        self.bar.done.show()

    # An M3U file --------------------------------------------------------------------------------

    def _choose_file(self) -> None:
        if self.available:
            self._show_file_source()
            self.m3u.choose_file()

    def _show_file_source(self) -> None:
        self._set_view(_BUILDER)
        self.source.set_value(M3U_FILE)
        self._choose_source(M3U_FILE)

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
            self._show_file_source()
            self.m3u.choose(source)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    @Slot()
    def _file_edited(self) -> None:
        self._forget_done()
        self._outdate()

    @Slot()
    def _file_chosen(self) -> None:
        """Check a file as soon as it is chosen, unless this window would have to ask first (the
        check keeps its lines, so that the confirmed ones are created)."""

        self._file_edited()
        self.m3u.clear()
        may_write = self.write_blocker is None or not self.write_blocker(
            "check a playlist file", self._check
        )
        if may_write and self.available:
            self._check_file(-1)

    @Slot(int)
    def _check_file(self, offset: int, *, then_apply: bool = False) -> None:
        if self.source.value() != M3U_FILE or not self.available or not self.m3u.source:
            return
        if self.write_refused(
            "check a playlist file",
            self._check,
            self.summary.check_button.text(),
            lambda: (self.source.value(), str(self.m3u.source)),
        ):
            return
        if not self._preview:
            offset = -1  # the shown lines are of an earlier name: no page of them can be applied
        self._outdate()
        self._apply_after_check = then_apply
        self.outcome.show_outcome("")
        self._invoke("preview", _M3U + "preview", self.m3u.arguments(offset))

    def _apply_file(self) -> None:
        """Create the playlist from the checked lines; an entered name is checked first."""

        preview = self._preview
        if not preview:
            self._check_file(-1, then_apply=True)
            return
        if self.m3u.blocked or not preview.get("confirmation_id"):
            return
        skipped = [row for row in preview["entries"] if row["position"] is None]
        if len(skipped) == preview["missing"] + preview["repeats"]:
            self._confirm_file(preview, m3u_confirmation(preview, skipped))
        else:
            self._invoke("m3u_review", _M3U + "preview", preview)

    def _left_page(self) -> bool:
        """A step that ends in a question ended while another page is open: ask nothing there."""

        if self.isVisible():
            return False
        self.outcome.show_outcome(words.PLEX_PLAYLISTS_LEFT())
        return True

    def _confirm_file(self, preview: Document, spec: WriteConfirmationSpec) -> None:
        if self._preview is not preview or self.source.value() != M3U_FILE or not self.available:
            self.outcome.show_outcome(words.RECIPE_EDITOR_CHANGED(), "danger")
            return
        if self._left_page() or self.write_refused(
            "change Plex playlists", self._apply, self.apply_button.text(), self._shown_now
        ):
            return
        if not self._confirm(self, spec):
            self.outcome.show_outcome(words.PLEX_PLAYLISTS_DECLINED())
            return
        if self._preview is not preview or not self.available:
            self.outcome.show_outcome(words.RECIPE_EDITOR_CHANGED(), "danger")
            return
        if self._refused_apply():
            return
        self._writing_name = str(preview["name"])
        self._invoke("execute", _M3U + "execute", {"confirmation_id": preview["confirmation_id"]})

    def _file_applied(self, result: Document) -> None:
        name = self._writing_name
        if result.get("status") == "cancelled" or result.get("unconfirmed"):
            text = result.get("unconfirmed") or words.RECIPE_EDITOR_CANCELLED()
            self.outcome.show_outcome(str(text))
        elif result.get("status") == "interrupted":
            self.outcome.show_outcome(words.M3U_STOPPED(), "danger")
        else:
            message = words.M3U_SAME_NAME if result.get("same_name") else words.M3U_VERIFIED
            self.outcome.show_outcome(message(name=name), "ok")
        self._show_done(result, name, {"source": "m3u"})
        self._outdate()
        self._read_lists()

    # Deleting a recipe --------------------------------------------------------------------------

    def _delete(self) -> None:
        self._invoke(
            "delete_preview", _OPERATIONS + "delete.preview", {"recipe_id": self._recipe_id}
        )

    def _confirm_delete(self, preview: Document) -> None:
        if not self.isVisible():
            self.outcome.show_outcome(words.RECIPE_EDITOR_PREVIEW_AGAIN())
            return
        if self.write_refused(
            "delete playlist recipes", self._delete, self.delete_button.text(), self._shown_now
        ):
            return
        if self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.RECIPE_EDITOR_DELETE(),
                summary=words.RECIPE_PREVIEW_REMOVE(name=preview["name"]),
                rows=(),
                steps=(words.RECIPE_EDITOR_KEEP(),),
                reversibility=words.PLEX_PLAYLISTS_DELETE_NO_UNDO(),
                no_undo=True,
                confirm_label=words.RECIPE_EDITOR_DELETE(),
                eyebrow=words.RECIPE_EDITOR_CHANGES_RULES(),
            ),
        ):
            self._invoke(
                "delete",
                _OPERATIONS + "delete",
                {"recipe_id": preview["recipe_id"], "confirmation_id": preview["confirmation_id"]},
            )

    def _deleted(self, recipe_id: str) -> None:
        self._recipes.pop(recipe_id, None)
        with QSignalBlocker(self.recipe):
            self.recipe.removeItem(self.recipe.findData(recipe_id))
            self.recipe.setCurrentIndex(-1)
        self._load_recipe(None)
        self._follow_history()
        self.outcome.show_outcome(words.RECIPE_EDITOR_DELETED(), "ok")

    # Undo and Keep ------------------------------------------------------------------------------

    def _undo_selected(self) -> None:
        if item := self.history.current():
            self._confirm_undo(item, self.history.current, self._undo_selected, self._chosen_id)

    def _undo_done(self) -> None:
        """Undo the change this page has just made, whatever the history shows."""

        change = self._done_id
        if change:
            self._confirm_undo(
                self.history.change(change) or self._done_item,
                lambda: item_of(self.history.change(change), self._done_item, self._done_id),
                self._undo_done,
                lambda: self._done_id,
            )

    def _confirm_undo(
        self,
        item: Document,
        current: Callable[[], Document | None],
        again: Callable[[], None],
        about: Callable[[], object],
    ) -> None:
        """``again`` and ``about``: the button that was clicked and the change it stands for,
        when writing is lost during the question (the retry took the change of the history)."""

        started = item.get("started") or {}
        file_path = started.get("file_path")
        m3u, new = started.get("source") == "m3u", _adds_playlist(started)
        title = self._playlist_name(item)
        spec = playlist_question(file_path or title, file=bool(file_path), new=new)
        if not new and not file_path and not m3u:
            count = started.get("before_count", len(started.get("before_order", ())))
            if not count and item.get("id") == self._done_id:
                count = self._done_item["started"].get("before_count")
            if count:
                spec = replace(
                    spec, summary=words.PLAYLIST_UNDO_ORDER(count=f"{count:,}", name=title)
                )
        if not self._confirm(self, spec):
            return
        now = current()
        if now is None or now["id"] != item["id"] or not self.available:
            self.outcome.show_outcome(words.RECIPE_EDITOR_OTHER_CHANGE(), "danger")
            return
        if self.write_refused("undo a playlist change", again, words.PLEX_PLAYLISTS_UNDO(), about):
            return
        self._writing_name = title
        self._undoing = item
        self._announced.discard(str(item["id"]))
        self._invoke("undo", (_M3U if m3u else _OPERATIONS) + "undo", {"change_id": item["id"]})

    def _keep_selected(self) -> None:
        item = self.history.current()
        if item is None or not can_keep(item):
            return
        self._writing_name = self._playlist_name(item)
        self._undoing = item
        operation = _M3U if item["started"].get("source") == "m3u" else _OPERATIONS
        self._invoke("undo", operation + "undo", {"change_id": item["id"], "mode": "preview_keep"})

    def _confirm_keep(self, result: Document) -> None:
        item = self.history.current()
        if item is None or item["id"] != result["change_id"] or not can_keep(item):
            self.outcome.show_outcome(words.RECIPE_EDITOR_OTHER_CHANGE(), "danger")
            return
        if self._left_page() or self.write_refused(
            "close a playlist change",
            self._keep_selected,
            words.PLEX_PLAYLISTS_KEEP(),
            self._chosen_id,
        ):
            return
        started = item["started"]
        if not self._confirm(
            self,
            WriteConfirmationSpec(
                title=words.M3U_KEEP(),
                summary=words.M3U_KEEP_WARNING(),
                scope=self._playlist_name(item),
                rows=(),
                steps=(words.M3U_KEPT(),),
                show_details=True,
                kind="change",
                eyebrow=words.M3U_CLOSE_CHANGE(),
            ),
        ):
            self.outcome.show_outcome(words.RECIPE_EDITOR_CANCELLED())
            return
        if self.history.current() != item or not self.available:
            self.outcome.show_outcome(words.RECIPE_EDITOR_OTHER_CHANGE(), "danger")
            return
        operation = _M3U if started.get("source") == "m3u" else _OPERATIONS
        self._announced.discard(str(item["id"]))
        self._invoke(
            "undo",
            operation + "undo",
            {
                "change_id": item["id"],
                "mode": "keep",
                "confirmation_id": result["confirmation_id"],
            },
        )

    def _undone(self, result: Document) -> None:
        if result.get("status") == "stopped":
            self.outcome.show_outcome(words.PLAYLIST_INTERRUPTED(), "danger")
            self._read_lists()
            return
        if result.get("status") == "cancelled" or result.get("unconfirmed"):
            text = result.get("unconfirmed") or words.RECIPE_EDITOR_CANCELLED()
            self.outcome.show_outcome(str(text))
            self._read_lists()
            return
        started = self._undoing.get("started") or {}
        m3u = started.get("source") == "m3u"
        text = playlist_answer(result, new=_adds_playlist(started), m3u=m3u).text
        if self._done_id == self._undoing.get("id"):
            self._forget_done()
        if (
            not result.get("kept_other_entries")
            and not m3u
            and _adds_playlist(started)
            and result.get("status") in {"undone", "gone"}
        ):
            text = words.PLAYLIST_RETURN(name=self._writing_name)
            self._dirty = False
        self.outcome.show_outcome(text, "ok")
        self._outdate()
        self._read_lists()

    # Reading tags -------------------------------------------------------------------------------

    def _start_read(self) -> None:
        if self._from_selection:
            self.outcome.show_outcome(words.RECIPE_EDITOR_TOOLS())
            return
        if (self._run.get("controls") or {}).get("resume") and "run_id" in self._run:
            # 0.8.61: Start asks first when the last tag read is paused.
            choice = run_start_choice(self, words.RECIPE_EDITOR_READING(), self._run, unit="files")
            if choice == "continue":
                self._run_action("resume")
                return
            if choice != "start_over" or not self.available:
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
        if not self._runner.busy and "run_id" in self._run:
            self._invoke("run", f"operations.runs.{action}", {"run_id": self._run["run_id"]})

    def _show_run(self, result: Document) -> None:
        self._run = result
        status = result.get("status")
        if status in _ACTIVE:
            self._run_timer.start()
            progress = result.get("progress") or {}
            percent = round(progress.get("percent") or 0)
            self.run_line.progress_bar.setRange(0, 100)
            self.run_line.progress_bar.setValue(percent)
            # 0.8.61: "X of Y files done · N%" and the time left ("Estimating…" at first).
            eta = progress.get("eta_seconds")
            line = run_line(
                progress.get("done"),
                progress.get("total"),
                unit="files",
                eta_seconds=eta,
                running=status == "running",
            )
            if not line and isinstance(eta, int | float):
                line = time_left_text(float(eta))
            self.run_line.progress_label.setText(line)
            self._refresh_page()
            return
        self._run_timer.stop()
        known = {
            "completed": words.RECIPE_EDITOR_READ_DONE,
            "paused": words.RECIPE_EDITOR_PAUSED,
            "cancelled": words.RECIPE_EDITOR_READ_CANCELLED,
        }.get(str(status))
        text = (
            known()
            if known is not None
            else words.RECIPE_PREVIEW_READ_STATUS(status=str(status or "finished"))
        )
        every = status == "completed" and _every_tag_read(result.get("result"))
        if status == "completed" and not every:
            text = _tags_left_text(result.get("result"))
        # Green only when the tags of every file were read (0.9.9).
        self.outcome.show_outcome(text, "ok" if every else "neutral")
        if status != "paused":
            self._outdate()
            self._look_soon(now=True)
        self._refresh_page()

    # How a step ended ---------------------------------------------------------------------------

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        service, result = cast("tuple[ToolService, Document]", outcome)
        self._can_cancel.clear()
        if phase == "run":
            self._run_service = service
            self._show_run(result)
        elif phase == "list":
            self._fill_lists(result)
        elif phase == "recover_preview":
            self._confirm_recovery(result)
        elif phase == "recover":
            if result.get("status") == "settled":
                self.outcome.show_outcome(words.PLAYLIST_CLOSED(), "ok")
            else:
                self.outcome.show_outcome(words.RECIPE_EDITOR_OTHER_CHANGE(), "danger")
            self._read_lists()
        elif phase == "save":
            self._keep_saved(result)
            self.outcome.show_outcome(words.PLEX_PLAYLISTS_SAVED(name=result["name"]), "ok")
            self._follow_history()
            then, self._after_save = self._after_save, None
            if then is not None:
                then()
        elif phase == "execute" and self.source.value() == M3U_FILE:
            self._file_applied(result)
        elif phase == "execute":
            self._applied(result)
        elif phase == "undo" and result.get("status") == "confirm_keep":
            self._confirm_keep(result)
        elif phase == "undo":
            self._undone(result)
        elif phase == "m3u_review":
            self._confirm_file(result["preview"], result["spec"])
        elif result.get("status") == "cancelled" or result.get("unconfirmed"):
            text = result.get("unconfirmed") or words.RECIPE_EDITOR_CANCELLED()
            self.outcome.show_outcome(str(text))
        elif phase == "preview":
            self._preview = result
            self.m3u.show_preview(result)
            if self._apply_after_check:
                self._apply_file()
        elif phase == "delete_preview":
            self._confirm_delete(result)
        elif phase == "delete":
            self._deleted(str(result["recipe_id"]))
        self._refresh_page()
        if phase in {"execute", "undo"}:
            self.page_scroll.verticalScrollBar().setValue(0)

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        self._can_cancel.clear()
        if phase in {"recover", "recover_preview"}:
            for notice in (words.PLAYLIST_INCOMPLETE_COPY, words.DUP_RESTORE_PLEX_PLACE):
                if message == notice.text:
                    message = notice()
        if phase == "list":
            # Only the built-in refusal to list targets is a setup prompt; other failures keep
            # their detail.
            self._needs_setup = message in {
                _NEEDS_SETUP,
                "Discover and select a Plex music library first.",
                "Configure the Windows-to-Plex music root mapping first.",
            }
            self._list_failed = True
            if self._needs_setup:
                if self.outcome.message_label.text() != self._notice:
                    self.outcome.show_outcome("")
            else:
                self.outcome.show_outcome(
                    message,
                    "danger",
                    (
                        (words.TOOL_PAGE_CHECK_AGAIN(), self._read_lists),
                        (
                            words.PLAYLIST_TEST(),
                            lambda: self.settings_requested.emit("plex_enabled"),
                        ),
                    ),
                )
        else:
            self._after_save = None
            if phase == "undo" and words.PLAYLIST_ADD_UNCONFIRMED.text in message:
                message = words.PLAYLIST_ADD_UNCONFIRMED()
            self.outcome.show_outcome(message, "danger")
        if phase in {"execute", "undo", "recover"}:
            self._outdate()
            self._read_lists()
        if phase == "run":
            self._run_timer.stop()
            self._run = {}
        self._refresh_page()

    # What the page shows ------------------------------------------------------------------------

    @Slot()
    def _refresh_page(self) -> None:
        if not hasattr(self, "save_button"):
            return  # the first signals arrive while the page is built
        available = self.available
        if self._pending_scope is not None and available:
            # The runner emits busy_changed before delivering its result. Finish that callback
            # first so it cannot repopulate the new scope with old values.
            QTimer.singleShot(0, self, self._reload_waiting_scope)
            available = False
        source, shown = self.source.value(), self.view.value()
        self.setup_panel.setVisible(self._needs_setup)
        self.retry.setEnabled(available)
        self.recovery.setEnabled(available)
        self.set_touches(
            ("files", "can_undo")
            if source != M3U_FILE and self.destination.kind == TO_FILE
            else ("plex", "can_undo")
        )
        _show(self.scope, not self._needs_setup)
        _show(self.builder, not self._needs_setup and shown == _BUILDER)
        self.history.setVisible(not self._needs_setup and shown == _HISTORY)
        _show(self.summary, not self._needs_setup and shown == _BUILDER)
        self._lock_recipe(not available)
        self._show_recipe_bar(available, source)
        self._show_sources(source)
        self._show_summary(available, source)
        self._show_running()
        reason = self._busy_reason()
        self.history.refresh_actions(reason)
        self.bar.undo_button.setEnabled(not reason)
        _show(self.bar, not self._needs_setup)
        self._show_bar(available, source)
        self._show_steps(source)

    def _lock_recipe(self, locked: bool) -> None:
        """Lock the recipe during a step; the field that had the keyboard gets it back."""

        if locked != self.recipe_panel.isEnabled():
            return
        if locked:
            focus = QApplication.focusWidget()
            inside = focus is not None and self.recipe_panel.isAncestorOf(focus)
            self._focus = focus if inside else None
        self.recipe_panel.setEnabled(not locked)
        if not locked and self._focus is not None:
            focus = QApplication.focusWidget()
            if focus is None or self.isAncestorOf(focus):
                self._focus.setFocus(Qt.FocusReason.OtherFocusReason)
            self._focus = None

    def _reload_waiting_scope(self) -> None:
        if self._pending_scope is not None and self.available:
            self._take_scope(self._pending_scope)

    def _show_recipe_bar(self, available: bool, source: str) -> None:
        by_recipe = source != M3U_FILE
        self.recipe.setVisible(by_recipe and bool(self._recipes))
        self.recipe_label.setVisible(by_recipe)
        self.recipe.setEnabled(available)
        new = self._recipe_id is None
        self.badge.setText(
            words.PLEX_PLAYLISTS_NOT_SAVED() if new else words.PLEX_PLAYLISTS_UNSAVED()
        )
        self.badge.setVisible(by_recipe and (new or self._dirty))
        self.new_button.setVisible(by_recipe)
        self.new_button.setEnabled(available)
        self.delete_button.setVisible(by_recipe and not new)
        self.delete_button.setEnabled(available and not new)

    def _show_sources(self, source: str) -> None:
        if not self._loaded or self._list_failed or self._needs_setup:
            self.destination.existing_note.hide()
        self.use_current.setEnabled(self.available)
        count = len(self._track_ids) or len(self._paths)
        self.source.set_words(
            SELECTED,
            words.PLEX_PLAYLISTS_SOURCE_SELECTED_COUNT(n=count)
            if count
            else words.PLEX_PLAYLISTS_SOURCE_SELECTED(),
        )
        self.source.set_choice_off(
            SELECTED,
            "" if count or source == SELECTED else words.PLEX_PLAYLISTS_SELECT_FIRST(),
        )
        text = ""
        if source == SELECTED and count:
            text = words.PLEX_PLAYLISTS_FIXED_LIST(n=count)
        elif source == RULES and self._source_filter is not None:
            library = self._source_filter["source"] == "library"
            text = words.RECIPE_PREVIEW_ORIGIN(
                origin=words.NAV_LIBRARY() if library else words.REVIEW_NAME()
            )
        elif not count and source == SELECTED:
            text = words.PLEX_PLAYLISTS_SELECT_FIRST()
        self.library_button.setVisible(not count and source == SELECTED)
        if source == RULES:
            limit = (
                words.PLEX_PLAYLISTS_FILE_LIMIT
                if self.destination.kind == TO_FILE
                else words.PLEX_PLAYLISTS_RECIPE_LIMIT
            )
            text = " ".join(filter(None, (text, limit())))
        self.source_note.setText(text)
        self.source_note.setVisible(bool(text))
        by_rule, from_file = source == RULES, source == M3U_FILE
        _show(self.rules_heading, by_rule)
        _show(self.rules, by_rule)
        self.order.allow_by_key(by_rule)
        self.save_heading.setText(menus.LIST_DESTINATION())
        self.source_heading.setText(
            words.PLEX_PLAYLISTS_SOURCE() if from_file else menus.LIST_SOURCE()
        )
        self.order_heading.setText(
            menus.LIST_RULE_ORDER() if by_rule else words.PLEX_PLAYLISTS_ORDER()
        )
        self.order_settings.setVisible(not from_file)
        for part in (self.order_heading, self.order, self.save_heading, self.destination):
            _show(part, not from_file)
        _show(self.comparison, not from_file)
        if from_file or self._m3u is not None:
            self.m3u.only_matches.setVisible(
                from_file and self.view.value() == _BUILDER and self.m3u.requires_choice
            )
            self.m3u.only_matches.setEnabled(self.available)
            self.m3u.editor.setVisible(from_file)
            self.m3u.review.setVisible(from_file)

    def _show_summary(self, available: bool, source: str) -> None:
        check = self.summary.check_button
        looking = self._live.busy or self._live_timer.isActive()
        report = self._preview
        if source == M3U_FILE:
            chosen = self.m3u.source is not None
            title = (words.M3U_REVIEW if chosen else words.M3U_FILE)()
            text = words.M3U_SAFE() if chosen else words.M3U_CHOOSE()
            check.setText(words.PLEX_PLAYLISTS_FILE_CHECK())
            can_check = available and chosen
        else:
            check.setText(words.TOOL_PAGE_CHECK_AGAIN())
            can_check = available and self._loaded and not self._nothing_to_look_at
            if self._list_failed and self._runner.phase != "list":
                title, text = words.PLEX_PLAYLISTS_STOPPED(), self.outcome.message_label.text()
                can_check = available
            elif not self._loaded:
                title, text = words.PLAYLISTS_LOADING(), words.PLEX_PLAYLISTS_START_NOTE()
            elif self._problem:
                title, text = words.PLEX_PLAYLISTS_STOPPED(), self._problem
            elif looking or (not report and self._runner.phase == "list"):
                title = words.PLEX_PLAYLISTS_CHECKING()
                text = self._look_note or words.PLEX_PLAYLISTS_LIVE_NOTE()
            elif report:
                title, text = self._report_words(report)
            elif self.rules.incomplete and source == RULES:
                title, text = words.PLEX_PLAYLISTS_START(), self.rules.incomplete
            elif self._nothing_to_look_at and self._recipe_id is not None:
                title, text = words.PLEX_PLAYLISTS_STOPPED(), words.PLEX_PLAYLISTS_NO_RULES()
            elif self._nothing_to_look_at:
                title, text = words.PLEX_PLAYLISTS_START(), words.PLEX_PLAYLISTS_START_NOTE()
            else:
                title = words.PLEX_PLAYLISTS_STOPPED()
                text = self.destination.missing() or words.PLEX_PLAYLISTS_START_NOTE()
        check.setAccessibleName(check.text())
        # The line above says why, too.
        set_action_blocker(check, "" if can_check else text, enabled=can_check)
        # The check is the next step only while a chosen file has not been checked.
        kind = "primary" if source == M3U_FILE and check.isEnabled() and not report else ""
        if check.property("kind") != kind:
            check.setProperty("kind", kind)
            restyle(check)
        self.summary.headline_label.setText(title)
        self.summary.note_label.setText(text)
        if source != M3U_FILE and not report and not looking:
            self.comparison.clear(
                (self.rules.incomplete or words.PLEX_PLAYLISTS_NO_RULES())
                if self._nothing_to_look_at
                else ""
            )
        unread = int(report.get("unindexed") or 0)
        missing = report.get("unmatched") or []
        self.unmatched.setVisible(bool(missing) and source != M3U_FILE)
        self.go_sync.setVisible(bool(missing) and source != M3U_FILE)
        if missing:
            detail = "\n".join([words.LISTS_OMITTED(), *(row["path"] for row in missing)])
            if detail != self.unmatched.toPlainText():
                self.unmatched.setPlainText(detail)
        untimed = int(report.get("missing_order_tags") or report.get("missing_bpm") or 0)
        self.warning.setVisible(source != M3U_FILE and bool(unread or untimed))
        if unread or untimed:
            # The attention style (amber is only for controls that change files). 0.9.7: the
            # warning names the button beside it.
            dark = self.palette().color(QPalette.ColorRole.WindowText).lightnessF() >= 0.5
            tone = QColor(THEME_TOKENS["midnight" if dark else "light"]["text2"])
            self.warning.icon.setPixmap(state_glyph_pixmap("warning", tone, 18))
            self.warning.text.setText(
                words.RECIPE_PREVIEW_UNREAD(n=unread, button=words.RECIPE_EDITOR_READ_BUTTON())
                if unread
                else words.LISTS_TEMPO(count=str(untimed))
                if report.get("missing_bpm")
                else words.RECIPE_PREVIEW_MISSING_ORDER(n=untimed)
            )
            self.warning.button.setEnabled(available and not self._from_selection)
            self.warning.button.setToolTip(
                self._busy_reason()
                or (
                    words.RECIPE_EDITOR_TOOLS()
                    if self._from_selection
                    else words.RECIPE_EDITOR_READ_ALL()
                )
            )

    def _repeated_destination(self) -> str:
        report = self._preview
        key = self.destination.playlist_key
        if (
            key
            and self.destination.kind == TO_EXISTING
            and self.source.value() != M3U_FILE
            and report.get("status") == "blocked"
            and report.get("playlist_key") == key
            and report.get("repeated_songs")
        ):
            return key
        return ""

    @Slot()
    def _open_repeats(self) -> None:
        if self.available and (key := self._repeated_destination()):
            self.repeats_requested.emit(key)

    def _report_words(self, report: Document) -> tuple[str, str]:
        """The preview's headline and what else it found."""

        if self._repeated_destination():
            return words.PLEX_PLAYLISTS_STOPPED(), (
                words.PLAYLIST_ONE_REPEAT()
                if report["extra_entries"] == 1
                else words.PLAYLIST_REPEATS(n=report["repeated_songs"])
            )
        status, changes = report["status"], self.comparison.changes
        found = int(report.get("match_count") or len(report.get("after") or ()))
        listed = self.source.value() == SELECTED
        head = [(words.PLEX_PLAYLISTS_LISTED if listed else words.PLEX_PLAYLISTS_MATCH)(n=found)]
        parts: list[str] = []
        if (
            self.source.value() == RULES
            and (others := int(report.get("half_double_tempo_matches") or 0))
            and "bpm" in self.rules.shown
            and not self.rules.bpm_variants.isChecked()
        ):
            parts.append(words.PLAYLIST_BPM_HINT(n=others, choice=words.PLAYLIST_BPM_VARIANTS()))
        good = len(report.get("after", ()))
        if skipped := report.get("skipped"):
            head = [words.PLAYLIST_SKIPPED(good=f"{good:,}", other=f"{len(skipped):,}")]
        if max(good, len(report.get("before", ()))) > 500 and status == "ready":
            # One round trip per removal and several per verified addition page.
            requests = len(report["before"]) + 4 * ((good + 249) // 250)
            minutes = max(1, round(requests * getattr(self, "_round_trip", 0.25) / 60))
            parts.append(words.PLAYLIST_SLOW(time=words.PLAYLIST_MINUTES(minutes=str(minutes))))
        if status == "unchanged":
            head.append(words.RECIPE_EDITOR_UNCHANGED())
        elif status == "ready" and not self.comparison.creating:
            head.append(words.PLEX_PLAYLISTS_CHANGES(n=changes))
        elif status not in {"ready", "unchanged"} and report.get("reason"):
            parts.append(_playlist_note(report["reason"]))
        for prefix, message in (
            ("unknown", words.RECIPE_PREVIEW_UNCONFIRMED),
            ("unmeasured", words.RECIPE_PREVIEW_UNMEASURED),
        ):
            for axis, name in AXES.items():
                if (key := f"{prefix}_{axis}") in report:
                    parts.append(message(axis=name(), n=report[key]))
        if omitted := report.get("omitted_tracks"):
            parts.append(words.RECIPE_PREVIEW_OMITTED(n=omitted))
        if report.get("new_random_order"):
            parts.append(words.PLEX_PLAYLISTS_NEW_RANDOM())
        if report.get("file_path"):
            parts.append(str(report["file_path"]))
            if report.get("note"):
                parts.append(_playlist_note(report["note"]))
        parts.append(words.PLEX_PLAYLISTS_CHECKED(when=ago(self._previewed_at)))
        return " · ".join(head), " · ".join(parts)

    def _show_running(self) -> None:
        phase, line = self._runner.phase, self.run_line
        controls = self._run.get("controls") or {}
        paused = not self._reading_tags and bool(controls.get("resume"))
        if self._reading_tags or paused:
            line.set_step(words.RECIPE_EDITOR_READING(), "", writes=False)
            idle = not self._runner.busy
            line.pause_button.setVisible(self._reading_tags)
            line.pause_button.setEnabled(idle and bool(controls.get("pause")))
            line.continue_button.setVisible(paused)
            line.continue_button.setEnabled(idle and self.available)
            line.cancel_button.setVisible(True)
            line.cancel_button.setEnabled(
                idle and bool(controls.get("cancel")) and self._run.get("control") != "cancel"
            )
            line.progress_bar.setVisible(True)
            line.show()
            return
        if self._live.busy and not self._runner.busy:
            line.set_step(words.PLEX_PLAYLISTS_CHECKING(), "", writes=False)
            done, total = self._last_position
            line.progress_bar.setRange(0, total)
            line.progress_bar.setValue(done)
            line.progress_label.setText(self._look_note)
            line.pause_button.hide()
            line.continue_button.hide()
            line.cancel_button.show()
            line.cancel_button.setEnabled(True)
            line.show()
            return
        if phase not in _FOLLOWED:
            line.hide()
            return
        writes = phase in {"execute", "undo"}
        if line.isHidden():
            line.progress_bar.setRange(0, 0)
            line.progress_label.setText("")
        line.set_step(
            words.PLEX_PLAYLISTS_WRITING(name=self._writing_name)
            if writes
            else words.PLEX_PLAYLISTS_FILE_CHECKING()
            if phase == "preview"
            else words.PLEX_PLAYLISTS_DELETING(),
            words.PLEX_PLAYLISTS_WRITING_NOTE() if writes else "",
            writes=writes,
        )
        line.pause_button.hide()
        line.continue_button.hide()
        line.cancel_button.show()
        line.cancel_button.setEnabled(self._can_cancel.is_set() and not self._cancel.is_set())
        line.show()

    def _why_not_file(self) -> str:
        """Why the chosen file can't become a playlist yet, in words; empty when it can."""

        report = self._preview
        if busy := self._busy_reason():
            return busy
        if self._done_id:
            return words.PLAYLIST_CREATED()
        if self.m3u.source is None:
            return words.PLEX_PLAYLISTS_WHY_CHOOSE_FILE()
        if not self.m3u.name.text().strip():
            return words.PLEX_PLAYLISTS_NAME_FIRST()
        if report and self.m3u.blocked:
            return self.m3u.blocked
        if report and not report.get("confirmation_id"):
            return words.PLEX_PLAYLISTS_WHY_PREVIEW()
        return ""

    def _why_not_recipe(self) -> str:
        """Why the recipe can't change its playlist yet, in words; empty when it can."""

        report = self._preview
        if busy := self._busy_reason():
            return busy
        if self.order.incomplete():
            return menus.LIST_PICK_FIELD()
        if self.source.value() == RULES and self.rules.incomplete:
            return self.rules.incomplete
        if self._nothing_to_look_at:
            return words.PLEX_PLAYLISTS_NO_RULES()
        if self._live.busy or self._live_timer.isActive():
            return words.PLEX_PLAYLISTS_WHY_WAIT()
        if missing := self.destination.missing():
            return missing
        if report.get("unindexed"):
            return words.PLEX_PLAYLISTS_WHY_TAGS()
        if report.get("status") == "unchanged":
            return words.RECIPE_EDITOR_UNCHANGED()
        return "" if report.get("status") == "ready" else words.PLEX_PLAYLISTS_WHY_PREVIEW()

    def _why_not_saved(self, edited: bool) -> str:
        """Why the recipe alone can't be saved, in words; empty when it can. A name that a Plex
        playlist has already is no reason: a recipe may keep it."""

        if not edited:
            return words.PLEX_PLAYLISTS_SAVED_SAME()
        if not self.destination.name_taken and (missing := self.destination.missing()):
            return missing
        return words.PLEX_PLAYLISTS_NO_RULES() if self._nothing_to_look_at else ""

    def _show_bar(self, available: bool, source: str) -> None:
        report, destination = self._preview, self.destination
        self.repeats_button.setVisible(
            bool(self._repeated_destination()) and self.view.value() == _BUILDER
        )
        self.repeats_button.setEnabled(available)
        self.name_button.setVisible(
            source != M3U_FILE and not destination.name.text().strip() and bool(report)
        )
        if source == M3U_FILE:
            self.save_button.hide()
            why = self._why_not_file()
            self.bar.set_selection(
                words.PLEX_PLAYLISTS_NEW_IN_PLEX(name=report["name"], n=report["tracks"])
                if report and "tracks" in report
                else ""
            )
            self.bar.set_apply(
                words.M3U_CREATE(), why or words.PLEX_PLAYLISTS_WHY_UPDATE(), enabled=not why
            )
            return
        saves = self._dirty or self._recipe_id is None
        name = destination.title or destination.name.text().strip()
        ready = report.get("status") == "ready"
        creating = self.comparison.creating
        text = (
            (words.PLEX_PLAYLISTS_SAVE_FILE, words.PLEX_PLAYLISTS_WRITE_FILE)
            if destination.kind == TO_FILE
            else (words.PLEX_PLAYLISTS_SAVE_UPDATE, words.PLEX_PLAYLISTS_UPDATE)
            if destination.kind == TO_EXISTING
            else (words.PLEX_PLAYLISTS_SAVE_CREATE, words.PLEX_PLAYLISTS_CREATE)
        )[0 if saves else 1]()
        why = self._why_not_recipe()
        self.bar.set_apply(
            text,
            why
            or (
                words.PLEX_PLAYLISTS_WHY_SAVE_UPDATE()
                if saves
                else words.PLEX_PLAYLISTS_WHY_UPDATE()
            ),
            enabled=not why,
        )
        chosen_words = name
        if ready and name:
            if creating:
                chosen_words = words.PLEX_PLAYLISTS_NEW_IN_PLEX(name=name, n=len(report["after"]))
            elif report.get("file_path"):
                chosen_words = words.PLEX_PLAYLISTS_CHANGES_IN_FILE(
                    name=name, n=self.comparison.changes
                )
            else:
                chosen_words = words.PLEX_PLAYLISTS_CHANGES_IN_PLEX(
                    name=name, n=self.comparison.changes
                )
        self.bar.set_selection(chosen_words)
        self.save_button.show()
        unsaved = self._why_not_saved(saves)
        self.save_button.setEnabled(available and self._loaded and not unsaved)
        self.save_button.setToolTip(unsaved or words.PLEX_PLAYLISTS_SAVE_ONLY_TIP())
        self.save_button.setAccessibleDescription(self.save_button.toolTip())

    def _show_steps(self, source: str) -> None:
        report, facts = self._preview, {}
        if source == RULES:
            facts[PAGE_SCOPE] = words.PLEX_PLAYLISTS_FACT_RULES(n=self.rules.count)
        elif source == SELECTED:
            facts[PAGE_SCOPE] = words.PLEX_PLAYLISTS_FACT_TRACKS(
                n=len(self._track_ids) or len(self._paths)
            )
        elif self.m3u.source is not None:
            facts[PAGE_SCOPE] = self.m3u.source.name
        if source == M3U_FILE:
            if "tracks" in report:
                facts[PAGE_CHECK] = words.PLEX_PLAYLISTS_FILE_FACT(n=report["tracks"])
        elif report:
            facts[PAGE_CHECK] = words.PLEX_PLAYLISTS_FACT_LIVE(
                n=int(report.get("match_count") or 0)
            )
            if report["status"] in {"ready", "unchanged"} and not self.comparison.creating:
                facts[PAGE_REVIEW] = words.PLEX_PLAYLISTS_CHANGES(n=self.comparison.changes)
        facts[PAGE_DONE] = words.PLEX_PLAYLISTS_FACT_UNDO()
        self.steps.set_facts(facts)
        if self._runner.phase in {"execute", "undo"}:
            step = PAGE_APPLY
        elif self._done_id:
            step = PAGE_DONE
        elif self._problem:
            step = PAGE_CHECK
        elif report:
            step = PAGE_REVIEW
        elif self._live.busy or self._live_timer.isActive() or self._runner.phase == "preview":
            step = PAGE_CHECK
        else:
            step = PAGE_SCOPE
        self.steps.set_current(step, stopped=bool(self._problem) and step == PAGE_CHECK)

    # Closing ------------------------------------------------------------------------------------

    def _release_services(self) -> None:
        self._run_timer.stop()
        service, self._run_service = self._run_service, None
        self._look_service = None
        if service is not None and not isinstance(service, ToolServerService):
            service.operation_runs.stop()

    def shutdown(self) -> None:
        self._closing.set()
        self._pending_scope = None
        self._first_read.stop()
        self._live_timer.stop()
        self._look_stop.set()
        for runner in (self._live, self._own_changes, self._runner):
            runner.discard()
        self._release_services()


def item_of(listed: Document | None, made: Document, still: str) -> Document | None:
    """The change this page made, as long as it is still the one its Undo is about."""

    item = listed or made
    return item if item["id"] == still else None


def _reader(service: ToolService) -> ToolService:
    """This window's own service for a read, also while the background server writes."""

    return service._local if isinstance(service, ToolServerService) else service


def _stopped(answer: Mapping[str, Any]) -> bool:
    return answer.get("status") == "cancelled" or bool(answer.get("cancelled"))


def _require_writer(service: ToolService, refusal: str) -> None:
    """This window's service writes only while the window holds writing."""

    if not isinstance(service, ToolServerService):
        permits = getattr(service, "derived_writes_allowed", None)
        if callable(permits) and not permits():
            raise ValueError(refusal)


def _follow(
    service: ToolService,
    operation: str,
    args: Document,
    progress: Progress,
    cancel: Event,
    can_cancel: Event,
    closing: Event,
) -> Document:
    """One step of a playlist change. The automation server runs it as a run that reports its
    progress and can be cancelled until it writes."""

    if not isinstance(service, ToolServerService):
        if operation in {_OPERATIONS + "execute", _OPERATIONS + "undo"}:
            can_cancel.set()
            return service.invoke(
                operation, args, controls=_PreviewControls(cancel.is_set, progress)
            )
        if not operation.endswith("preview"):
            can_cancel.clear()
            progress(0, 0, "")
        if operation == _OPERATIONS + "preview":
            controls = _PreviewControls(cancel.is_set, progress)
            return service.invoke(operation, args, controls=controls)
        return service.invoke(operation, args)

    def observe(run: Mapping[str, Any]) -> None:
        controls = run.get("controls")
        if isinstance(controls, Mapping) and controls.get("cancel"):
            can_cancel.set()
        else:
            can_cancel.clear()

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
        return {"unconfirmed": str(error)}
    return {**answer, "status": "cancelled"} if _stopped(answer) else answer


def _selected_tracks(service: ToolService, paths: tuple[Path, ...]) -> list[Document]:
    if not paths:
        raise ValueError(words.RECIPE_EDITOR_SELECT())
    if len(paths) > RECIPE_LIMIT:
        raise ValueError(words.PLEX_PLAYLISTS_RECIPE_LIMIT())
    model = InventoryRecordModel
    selected = [normalize_path(path) for path in paths]
    with service.session_factory() as session:
        found = {
            row.normalized_path: {
                "id": row.id,
                "title": row.title or Path(row.path).stem,
                "artist": row.artist,
            }
            for start in range(0, len(selected), 900)
            for row in session.execute(
                select(
                    model.normalized_path, model.id, model.path, model.title, model.artist
                ).where(model.normalized_path.in_(selected[start : start + 900]))
            )
        }
    if len(found) != len(selected):
        raise ValueError(words.RECIPE_EDITOR_GONE())
    return [found[key] for key in selected]


__all__ = ["LIVE_DELAY_MS", "M3U_FILE", "RULES", "SELECTED", "PlexPlaylistsDialog"]

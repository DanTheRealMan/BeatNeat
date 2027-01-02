"""Settings for all Inbox folders and overrides for one folder."""

import re
from collections.abc import Sequence
from dataclasses import fields, replace
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.inbox_rules import missing_choice
from beatneat.application.inbox_wider import wider_choices
from beatneat.config import UserSettings
from beatneat.domain.inbox import FOLDER_CHOICES, InboxChoices, InboxFolder, checked_choice
from beatneat.messages import Message, display_date, display_number
from beatneat.ui import messages_inbox as m
from beatneat.ui.focus_order import one_tab_stop
from beatneat.ui.genre_settings import _Row
from beatneat.ui.inbox_choices import (
    PROGRAMS,
    MenuContext,
    caption,
    explained,
    options,
    playlist_place,
    program_name,
    program_names,
    tag_words,
)
from beatneat.ui.inbox_followed import FOLLOW, NOW
from beatneat.ui.inbox_look import (
    Badge,
    Button,
    Card,
    Columns,
    InfoButton,
    Link,
    Marked,
    Parts,
    Pick,
    Plain,
    Sheet,
    Tick,
    Words,
    bold,
    clear,
    column,
    fill,
    joined,
    line,
    mono,
    table_head,
    table_row,
)
from beatneat.ui.inbox_permission import PermissionDialog, Rules
from beatneat.ui.inbox_setup import InboxSetup, folder_access
from beatneat.ui.layout_items import layout_widgets
from beatneat.ui.messages_inbox_run import REASONS
from beatneat.ui.notices import show_notice
from beatneat.ui.playlist_switches import ToggleSwitch
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_marks import PendingChange
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import WrappingRowLayout

INBOX_ROWS = (
    _Row(
        "intake_playlist",
        m.INBOX_PLAYLIST.text,
        "intakePlaylistEdit",
        m.INBOX_PLAYLIST.text,
        terms=("inbox",),
    ),
    _Row(
        "intake_playlist_programs",
        m.INBOX_PLAYLIST_PROGRAMS.text,
        "intakePlaylistProgramsEdit",
        m.INBOX_PLAYLIST_PROGRAMS.text,
        terms=("inbox",),
    ),
    _Row(
        "intake_playlist_folder",
        m.INBOX_PLAYLIST_FOLDER.text,
        "intakePlaylistFolderEdit",
        m.INBOX_PLAYLIST_FOLDER.text,
        terms=("inbox",),
    ),
    _Row(
        "intake_pause_full_screen",
        m.INBOX_PAUSE_FULL_SCREEN.text,
        "intakePauseFullScreenComboBox",
        m.INBOX_PAUSE_FULL_SCREEN.text,
        (("Off", "off"), ("On", "on")),
        terms=("inbox",),
    ),
    _Row(
        "intake_remove_empty",
        m.INBOX_REMOVE_EMPTY.text,
        "intakeRemoveEmptyComboBox",
        m.INBOX_REMOVE_EMPTY.text,
        (("Off", "off"), ("On", "on")),
        terms=("inbox",),
    ),
    _Row(
        "intake_playlist_wait_hours",
        m.INBOX_PLAYLIST_WAIT_HOURS.text,
        "intakePlaylistWaitHoursComboBox",
        m.INBOX_PLAYLIST_WAIT_HOURS.text,
        (("6", "6"), ("24", "24"), ("72", "72")),
        terms=("inbox",),
    ),
    _Row(
        "intake_source_retry_days",
        m.INBOX_SOURCE_RETRY_DAYS.text,
        "intakeSourceRetryDaysComboBox",
        m.INBOX_SOURCE_RETRY_DAYS.text,
        (("1", "1"), ("3", "3"), ("7", "7")),
        terms=("inbox",),
    ),
    _Row(
        "intake_settle_minutes",
        m.INBOX_SETTLE_MINUTES.text,
        "intakeSettleMinutesComboBox",
        m.INBOX_SETTLE_MINUTES.text,
        (("2", "2"), ("5", "5"), ("10", "10"), ("30", "30")),
        terms=("inbox",),
    ),
    _Row(
        "intake_daily_limit",
        m.INBOX_DAILY_LIMIT.text,
        "intakeDailyLimitComboBox",
        m.INBOX_DAILY_LIMIT.text,
        (("250", "250"), ("500", "500"), ("1000", "1000"), ("5000", "5000")),
        terms=("inbox",),
    ),
    _Row(
        "intake_run_songs",
        m.INBOX_RUN_SONGS.text,
        "intakeRunSongsComboBox",
        m.INBOX_RUN_SONGS.text,
        (("25", "25"), ("50", "50"), ("100", "100"), ("250", "250")),
        terms=("inbox",),
    ),
    _Row(
        "intake_folders",
        "Intake folders",
        "intakeFoldersEdit",
        "Intake folders, one absolute folder per line",
        terms=("intake", "inbox", "incoming"),
    ),
    _Row(
        "intake_check_schedule",
        "Intake check schedule",
        "intakeCheckScheduleComboBox",
        "How often the server checks the intake folders",
        (
            (m.INBOX_MINUTES(n="15"), "every_15_minutes"),
            (m.INBOX_MINUTES(n="30"), "every_30_minutes"),
            (m.INBOX_HOURS(n="2"), "every_2_hours"),
            (m.INBOX_HOURS(n="6"), "every_6_hours"),
            (m.INBOX_HOURS(n="12"), "every_12_hours"),
            ("Daily", "daily"),
            ("Hourly", "hourly"),
            ("At server start", "at_start"),
            ("Off", "off"),
        ),
        terms=("intake", "inbox", "schedule"),
    ),
    _Row(
        "intake_check_time",
        "Intake check time",
        "intakeCheckTimeEdit",
        "Local time for the intake check, in 24-hour HH:MM",
        terms=("intake", "inbox", "schedule", "time"),
    ),
    _Row(
        "intake_full_auto",
        "Full Auto for intake files",
        "intakeFullAutoComboBox",
        "Allow explicitly submitted Full Auto for intake files",
        (("Off", "off"), ("On", "on")),
        terms=("intake", "inbox", "full auto"),
    ),
)

# From this width on the controls have the wide column of the drawings.
WIDE = 880
SECTIONS = {
    "check_schedule": (m.INBOX_WHEN, m.INBOX_WHEN_HINT),
    "mode": (m.INBOX_STEPS, m.INBOX_STEPS_HINT),
    "copies": (m.INBOX_DUPES, m.INBOX_DUPES_HINT),
    "playlist": (m.INBOX_LIST, m.INBOX_LIST_HINT),
    "run_songs": (m.INBOX_LIMITS, m.INBOX_LIMITS_HINT),
    "daily_limit": (m.INBOX_LIMITS, m.INBOX_LIMITS_HINT),
}
ABOUT = {
    "check_schedule": m.INBOX_SCHEDULE_HINT,
    "check_time": m.INBOX_TIME_HINT,
    "settle_minutes": m.INBOX_SETTLE_HINT,
    "album_wait_minutes": m.INBOX_ALBUM_HINT,
    "source_retry_days": m.INBOX_RETRY_HINT,
    "mode": m.INBOX_MODE_HINT,
    "repair": m.INBOX_REPAIR_HINT,
    "loudness": m.INBOX_LOUDNESS_HINT,
    "tags": m.INBOX_TAGS_HINT,
    "move": m.INBOX_MOVE_HINT,
    "remove_empty": m.INBOX_EMPTY_HINT,
    "copies": m.INBOX_GO_HINT,
    "destination": m.INBOX_ROOT_HINT,
    "playlist": m.INBOX_END_HINT,
    "playlist_programs": m.INBOX_PROGRAMS_HINT,
    "playlist_wait_hours": m.INBOX_KNOWS_HINT,
    "run_songs": m.INBOX_RUN_HINT,
    "daily_limit": m.INBOX_MANY_HINT,
    "pause_full_screen": m.INBOX_GAMES_HINT,
    "full_auto": m.INBOX_AUTO_HINT,
}
FIELD_POLICIES = tuple(
    name for name in UserSettings.model_fields if name.startswith("field_policy_")
)


# The folder and the IDs belong to the playlist selection. They have no independent
# editor, and must not be interpreted as switches when displaying an existing choice.
_PLAYLIST_DETAILS = {"playlist_folder", "playlist_ids"}


def search_rows() -> dict[str, str]:
    return {
        f.name: getattr(m, "INBOX_" + f.name.upper())()
        for f in fields(InboxChoices)
        if f.name not in _PLAYLIST_DETAILS
    } | {key: word() for key, (word, _place) in FOLLOW.items()}


def _bullets() -> Marked:
    return joined(
        *(
            Marked("• " + joined(bold(name() + ":"), about()))
            for name, about in (
                (m.INBOX_OLD_ONES, m.INBOX_OLD_TAGS_LONG),
                (m.INBOX_NEW_ONES, m.INBOX_NEW_TAGS_LONG),
                (m.INBOX_NEW_GAPS, m.INBOX_GAPS_LONG),
            )
        ),
        by="<br>",
    )


def _play(window: Any, paths: Sequence[Path]) -> None:
    """One file, or the start of each in turn."""

    window._playback_surface = "library"
    player = window._desktop_playback()
    if len(paths) == 1:
        player.play(paths[0])
    else:
        player.play_samples(paths)


def context(window: Any) -> MenuContext:
    from importlib.util import find_spec

    from beatneat.audio.mood_signal import mood_addon_available

    settings = window._user_settings
    connected: list[str] = []
    if find_spec("beatneat.automation.playlist_add_operations") is not None:
        if settings.plex_enabled:
            connected.append("plex")
        if any(d.enabled and d.playlist_folder for d in settings.media_server_kodi):
            connected.append("kodi")
        for key in ("jellyfin", "emby", "navidrome", "jriver"):
            if getattr(settings, "media_server_" + key).enabled:
                connected.append(key)
        connected.append("playlist_file")
    return MenuContext(
        settings,
        tuple(root.path for root in window.scan_controller.roots_from_model()),
        connected=tuple(connected),
        mood_available=mood_addon_available(),
        open_setting=window.navigation_controller.setup_open_settings,
        writable=not window._safe_mode and window.database_writer_state == "ready",
        access=lambda: not window._safe_mode and window.database_writer_state == "ready",
        help=partial(window.navigation_controller.show_documentation, "review.inbox-folders"),
        play=partial(_play, window),
    )


class _Tab(QPushButton):
    """A folder's tab: its path, and how many choices of its own it has."""

    def __init__(self, text: str, own: str = "") -> None:
        super().__init__()
        self.setCheckable(True)
        self.setProperty("inboxButton", "tab")
        self.setProperty("actionIcon", "none")
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.name = Words(text, "monoStrong" if own else "strong")
        self.own = Words(own, "hint")
        if not own:
            self.own.hide()
        self.row = Parts(Columns(1), line(self.name, self.own, spacing=8))
        self.row.setContentsMargins(14, 6, 14, 6)
        self.setLayout(self.row)
        for label in (self.name, self.own):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        words = " · ".join(part for part in (text, own) if part)
        self.setAccessibleName(words)
        self.setToolTip(words)
        self.toggled.connect(self._mark)
        policy = QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _mark(self, chosen: bool) -> None:
        self.setProperty("inboxButton", "chosenTab" if chosen else "tab")
        restyle(self)

    def sizeHint(self) -> QSize:
        return self.row.sizeHint().expandedTo(QSize(0, 36))

    def minimumSizeHint(self) -> QSize:
        return self.row.minimumSize().expandedTo(QSize(0, 36))

    def heightForWidth(self, width: int) -> int:
        return max(36, self.row.heightForWidth(width))


class FolderTabs(Plain):
    """All folders, then one tab for each. They go on in the next line, so none is hidden."""

    currentChanged = Signal(int)  # as Qt's own tab bar says it

    def __init__(self, add: QWidget) -> None:
        self.row = line(spacing=7)
        super().__init__(self.row)
        self._add = add
        self.buttons: list[_Tab] = []
        self.group = QButtonGroup(self)
        self.group.idToggled.connect(self._chosen)
        self.row.addWidget(add)

    def show_folders(self, tabs: Sequence[tuple[str, str]]) -> None:
        for button in self.buttons:
            self.group.removeButton(button)
            self.row.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.buttons = []
        for index, (text, own) in enumerate(tabs):
            button = _Tab(text, own)
            self.group.addButton(button, index)
            self.row.insertWidget(index, button)
            button.show()
            self.buttons.append(button)
        QWidget.setTabOrder(self.buttons[-1], self._add)

    def _chosen(self, index: int, on: bool) -> None:
        if on:
            one_tab_stop(self.buttons)
            self.currentChanged.emit(index)

    def count(self) -> int:
        return len(self.buttons)

    def currentIndex(self) -> int:
        return self.group.checkedId()

    def setCurrentIndex(self, index: int) -> None:
        if 0 <= index < len(self.buttons):
            self.buttons[index].setChecked(True)


class RowHelp(Sheet):
    """What a row means and what each of its choices does."""

    def __init__(
        self, parent: QWidget, title: str, about: str, choices: Sequence[tuple[str, str]]
    ) -> None:
        super().__init__(parent, title, about)
        for name, note in choices:
            text = joined(bold(name), note) if note else bold(name)
            self.main.addWidget(Tick(text, "check", "accent"))
        self.body.setVisible(bool(choices))
        close = Button(m.INBOX_CLOSE(), self.accept)
        close.setDefault(True)
        self.foot.add(close)


class InboxSettings(QWidget):
    """Keep unsaved folder edits separate from the shared UserSettings form."""

    def __init__(
        self,
        rules: Rules,
        ctx: MenuContext,
        *,
        window: Any = None,
        controls: dict[str, QWidget] | None = None,
    ) -> None:
        super().__init__()
        self._host = window
        self._save_ok = True
        self.rules = rules
        self.ctx = ctx
        self.controls = controls or {}
        self.pending: dict[Path, dict[str, Any]] = {}
        self.paths: list[Path] = []
        self.saved_paths: set[Path] = set()
        self._feedback: dict[str, Words] = {}
        self._refused: dict[Path, tuple[str, str]] = {}
        self.folder: Path | None = None
        self.rows: dict[str, QWidget] = {}
        self._columns: tuple[QVBoxLayout, QVBoxLayout] | None = None
        self.setProperty("inboxPlain", True)
        self.setAccessibleName(m.INBOX_HEADING())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 8, 0)
        layout.setSpacing(12)
        self.add = Button(m.INBOX_ADD(), self._add, size="addTab")
        self.tabs = FolderTabs(self.add)
        self.tabs.setAccessibleName(m.INBOX_FOLDERS())
        layout.addWidget(self.tabs)
        self.note = Words("", "soft")
        layout.addWidget(self.note)
        self.warning = Words("", "hint")
        self.warning.hide()
        layout.addWidget(self.warning)
        self.body = column(spacing=14)
        layout.addLayout(self.body)
        self.tabs.currentChanged.connect(self._tab)
        self._access = TaskRunner(self, asked=False)
        self._access.succeeded.connect(self._show_access)
        self._reader = TaskRunner(self, asked=False)
        self._reader.succeeded.connect(self._received)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._refresh)
        self._poll.start(1500)
        self.reload()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._refresh()

    def _refresh(self) -> None:
        if self.isVisible() and not self._reader.busy:
            rules = self.rules
            self._reader.start("folders", lambda _: rules.folders())

    def _received(self, phase: str, folders: tuple[InboxFolder, ...]) -> None:
        # Keep local additions, removals and edits when a different window changes permission.
        saved = {f.path: f for f in folders}
        if saved == {p: self.folders[p] for p in self.saved_paths}:
            return
        if self._host is not None:
            self.ctx = context(self._host)
        removed = self.saved_paths - set(saved)
        for path in removed.intersection(self.pending):
            self.folders[path] = replace(self.folders[path], permission="ended", given_at=None)
            self._refused[path] = "destination", m.INBOX_NO_SAVE()
        if set(self.paths) == self.saved_paths:
            self.paths = [*saved, *(p for p in self.paths if p in removed and p in self.pending)]
        self.folders.update(saved)
        self.saved_paths = set(saved)
        self._tabs()
        if self._host is not None:
            self._host.settings_change_tracker.schedule()

    def reload(self) -> None:
        self._reader.discard()
        if self._host is not None:
            self.ctx = context(self._host)
        self.folders = {f.path: f for f in self.rules.folders()}
        self.paths = list(self.folders)
        self.saved_paths = set(self.paths)
        self._tabs()

    def _tabs(self) -> None:
        self.tabs.blockSignals(True)
        tabs = [(m.INBOX_ALL(), "")]
        for path in self.paths:
            own = len(self.folders[path].own)
            tabs.append((str(path), m.INBOX_OWN_COUNT(n=own)))
        self.tabs.show_folders(tabs)
        self.add.setEnabled(self.ctx.writable and len(self.paths) < 32)
        index = self.paths.index(self.folder) + 1 if self.folder in self.paths else 0
        self.tabs.setCurrentIndex(index)
        self.tabs.blockSignals(False)
        self._tab(index)

    def _general(self, *, saved: bool = False) -> InboxChoices:
        values = {}
        for f in fields(InboxChoices):
            key = "intake_" + f.name
            if hasattr(self.ctx.settings, key):
                value = getattr(self.ctx.settings, key)
                control = None if saved else self.controls.get(key)
                if isinstance(control, QComboBox):
                    value = control.currentData()
                    if isinstance(f.default, bool):
                        value = value in {"on", True}
                    elif isinstance(f.default, int):
                        value = int(value)
                elif isinstance(control, QLineEdit):
                    value = control.text()
                elif isinstance(control, QPlainTextEdit):
                    value = control.toPlainText().splitlines()
                if f.name in {"playlist", "playlist_folder", "playlist_programs"}:
                    try:
                        if f.name == "playlist_folder" and not value:
                            value = None
                        value = checked_choice(f.name, value)
                    except ValueError:
                        value = f.default
                values[f.name] = value
        return InboxChoices(destination=next(iter(self.ctx.roots), None), **values)

    def _draft(self, path: Path, general: InboxChoices) -> InboxChoices:
        item = self.folders[path]
        saved = self._general(saved=True)
        updates = {
            key: getattr(general, key)
            for key in FOLDER_CHOICES
            if key not in item.own
            and "intake_" + key in self.controls
            and getattr(saved, key) != getattr(general, key)
        }
        for key, value in self.pending.get(path, {}).items():
            updates[key] = value if value is not None else getattr(general, key)
        return replace(item.choices, **updates)

    def _tab(self, index: int) -> None:
        self.folder = self.paths[index - 1] if index > 0 else None
        clear(self.body)
        self.rows.clear()
        self._feedback.clear()
        self._columns = None
        self.access_line: Tick | None = None
        general = self._general()
        c = general
        own: set[str] = set()
        self.note.say(m.INBOX_ALL_HINT())
        if self.folder:
            path = self.folder
            self.note.say(fill(m.INBOX_ONE_HINT, folder=mono(path)))
            item = self.folders[path]
            c = self._draft(path, general)
            own = set(item.own)
            for key, value in self.pending.get(path, {}).items():
                if value is None:
                    own.discard(key)
                else:
                    own.add(key)
            self._this_folder(item, c)
        else:
            self._folder_table()
        section: tuple[Message, Message] | None = None
        for f in fields(c):
            key = f.name
            if (
                key in _PLAYLIST_DETAILS
                or key == "destination"
                or (self.folder and key not in FOLDER_CHOICES)
            ):
                continue
            if SECTIONS.get(key, section) != section:
                section = SECTIONS[key]
                card = self._section(*section)
            self._row(card, key, c, own)
        if self.folder:
            self._same_for_all()
        else:
            self._followed()
        self.changes()

    def _section(self, title: Message, about: Message | None = None) -> Card:
        card = Card("", (0, 0, 0, 0), 0)
        head = line(Words(title(), "section"), spacing=12)
        head.setContentsMargins(16, 12, 16, 10)
        if about is not None:
            head.addWidget(Words(about(), "soft"))
        card.column.addLayout(head)
        self.body.addWidget(card)
        return card

    def _folder_table(self) -> None:
        card = self._section(m.INBOX_FOLDERS, m.INBOX_FOLDER_LIMIT)
        if not self.paths:
            empty = Words(m.INBOX_NO_FOLDERS(), "soft")
            empty.setContentsMargins(16, 0, 16, 14)
            card.column.addWidget(empty)
            return
        columns = Columns(2.3, 1.8, 3, 0)
        table_head(card, columns, (m.INBOX_FOLDER(), m.INBOX_DESTINATION(), m.INBOX_HAPPENS(), ""))
        for path in self.paths:
            item = self.folders[path]
            state = line(self._state(item), Words(self._since(item), "hint"), spacing=6)
            table_row(
                card,
                columns,
                Words(str(path), "mono"),
                Words(caption("destination", item.choices, self.ctx), "mono"),
                state,
                self._folder_actions(item, True),
            )

    def _state(self, item: InboxFolder) -> Badge:
        given = item.permission == "given" and item.choices.mode != "prepare_only"
        words = m.INBOX_GIVEN() if given else m.INBOX_APPROVE()
        if item.permission == "asks":
            words = m.INBOX_ASKS_FIRST()
        return Badge(words, "ok" if given else "", "check" if given else "")

    def _since(self, item: InboxFolder) -> str:
        if item.permission != "given" or item.choices.mode == "prepare_only":
            return m.INBOX_ONLY_PREPARES()
        given = getattr(item, "given_at", None)
        return m.INBOX_SINCE(day=display_date(given.date())) if given is not None else ""

    def _this_folder(self, item: InboxFolder, c: InboxChoices) -> None:
        path = item.path
        card = self._section(m.INBOX_THIS)
        self.access_line = Tick(m.INBOX_CHECKING(), "clock", "text2", style="hint")
        shown = QLineEdit(str(path))
        shown.setReadOnly(True)
        shown.setProperty("inboxField", "mono")
        shown.setAccessibleName(m.INBOX_SOURCE())
        shown.setToolTip(str(path))
        other = Button(m.INBOX_CHOOSE(), self._other_place)
        other.setAccessibleName(m.INBOX_CHOOSE_OTHER())
        other.setEnabled(self.ctx.writable)
        place = Plain(Parts(Columns(1, 0), shown, other, spacing=10))
        self._line(card, Words(m.INBOX_SOURCE(), "strong"), self.access_line, place)
        self._access.replace_when_idle(lambda: self._ask_access(path))
        self._row(card, "destination", c, set())
        name = line(Words(m.INBOX_PERM_NAME(), "strong"), spacing=8)
        given = item.permission == "given" and item.choices.mode != "prepare_only"
        since = getattr(item, "given_at", None)
        name.addWidget(self._state(item))
        c = item.choices
        what = [caption("mode", c, self.ctx)]
        if given:
            if since:
                what.insert(0, m.INBOX_GIVEN_ON(day=display_date(since.date())))
            what.append(m.INBOX_COPIES_SAID(choice=caption("copies", c, self.ctx)))
            if c.playlist:
                what.append(
                    m.INBOX_LIST_IN(name=c.playlist, programs=program_names(c.playlist_programs))
                    if c.playlist_programs
                    else c.playlist
                )
        about = m.INBOX_WIDER_HINT() if given else m.INBOX_MODE_HINT()
        if item.permission == "asks":
            about = m.INBOX_UNTIL_SAVE()
        self._line(
            card,
            Plain(name),
            Words(joined(", ".join(what) + ".", about), "hint"),
            Plain(self._folder_actions(item, False)),
        )

    def _other_place(self) -> None:
        """Another folder takes this one's place and its choices when the settings are saved.
        The permission stays behind: it belongs to the old folder."""

        old = self.folder
        chosen = QFileDialog.getExistingDirectory(self, m.INBOX_SOURCE(), str(old or ""))
        path = Path(chosen) if chosen else old
        if old is None or path is None or path in self.paths or not self.ctx.may_write():
            return
        c = self.rules.choices(old) if old in self.saved_paths else self.folders[old].choices
        own = {key: getattr(c, key) for key in self.folders[old].own}
        self.paths[self.paths.index(old)] = path
        self.pending[path] = own | self.pending.pop(old, {})
        self.folders[path] = InboxFolder(path, c)
        self.folder = path
        self._sync_paths()

    def _ask_access(self, path: Path) -> None:
        self._access.start("access", lambda _progress: (path, folder_access(path)))

    def _show_access(self, phase: str, answer: tuple[Path, bool]) -> None:
        path, fine = answer
        if path == self.folder and self.access_line is not None:
            self.access_line.show_state(
                m.INBOX_ACCESS() if fine else m.INBOX_NO_ACCESS(),
                "check" if fine else "warning",
                "ok" if fine else "danger",
            )

    def _folder_actions(self, item: InboxFolder, summary: bool) -> WrappingRowLayout:
        path = item.path
        small = "small" if summary else "body"
        show = Button(
            m.INBOX_PERM() if summary else m.INBOX_SHOW(),
            lambda: self._permission(path),
            size=small,
        )
        show.setAccessibleName(f"{m.INBOX_PERM()} · {path}")
        show.setEnabled(path in self.saved_paths and self.ctx.writable)
        row = line(show, spacing=10)
        action: QPushButton
        if summary:
            action = Link(m.INBOX_REMOVE(), lambda: self._remove(path))
            action.setAccessibleName(f"{m.INBOX_REMOVE()} · {path}")
        elif item.permission in {"given", "asks"}:
            action = Button(m.INBOX_REVOKE(), lambda: self._withdraw(path))
        else:
            return row
        action.setEnabled(self.ctx.writable)
        row.addWidget(action)
        return row

    def column_widths(self) -> tuple[int, int]:
        """Measure the displayed names and choices, also when a narrow row stacks."""
        if self._columns is None:
            return (0, 0)
        names, controls = (part.geometry() for part in self._columns)
        return (names.width(), controls.width()) if controls.left() > names.left() else (0, 0)

    def _line(
        self,
        card: Card,
        name: QWidget,
        about: QWidget | None,
        control: QWidget,
        below: Sequence[QWidget] = (),
        *,
        own: bool = False,
    ) -> None:
        """A row: its name and what it means, and its control in the column all rows share."""

        row = Card("ownRow" if own else "row", (0, 0, 0, 0), 0)
        rows = [row for row in layout_widgets(card.column) if isinstance(row, Card)]
        if rows:
            before = rows[-1]
            before.setProperty("last", False)
            row.setProperty("again", before.property("inboxCard") == "ownRow")
        row.setProperty("last", True)
        left = column(name, about, spacing=2)
        right = column(control, *below, spacing=4)
        self._columns = left, right
        left.addStretch(1)
        right.addStretch(1)
        parts = Parts(
            Columns(1, 290 if self.width() >= WIDE else 262), left, right, spacing=20, top=True
        )
        parts.setContentsMargins(16, 9, 16, 10)
        row.column.addLayout(parts)
        card.column.addWidget(row)

    def _row(self, card: Card, key: str, c: InboxChoices, own: set[str]) -> None:
        title = getattr(m, "INBOX_" + key.upper())()
        editor = self._editor(key, c)
        setting = "intake_" + key
        enabled = self.ctx.writable and (
            bool(self.folder)
            or setting in self.controls
            or key in {"playlist", "playlist_programs"}
        )
        if key == "mood" and not self.ctx.mood_available:
            enabled = False
            editor.setToolTip(m.INBOX_NO_MOOD())
        editor.setAccessibleName(title)
        editor.setObjectName("inboxRow_" + key)
        editor.setEnabled(enabled)
        if not enabled and not editor.toolTip():
            editor.setToolTip(m.INBOX_NO_GENERAL())
        self.rows[key] = editor
        about, link = self._about(key)
        name = line(Words(title, "strong"), self._help(key, title, about, c), spacing=8)
        below: list[QWidget] = []
        feedback = self._feedback[key] = Words("", "danger")
        feedback.hide()
        below.append(feedback)
        if key in own:
            name.addWidget(Words(m.INBOX_OWN(), "accent"))
            below.append(Link(m.INBOX_RESET(), lambda: self._reset(key)))
        elif self.folder is not None and key != "destination":
            below.append(Words(m.INBOX_AS_ALL(), "hint"))
        elif self.folder is None and key not in FOLDER_CHOICES:
            name.addWidget(Tick(m.INBOX_SAME(), "lock", "text2", style="hint"))
        elif self.folder is None:
            below.extend(self._own_choices(key))
        text: QWidget | None = None
        if key == "copy_tags":
            text = Words(_bullets(), "hint")
            text.setProperty("inboxText", "hint")
        elif about and link is not None:
            text = Plain(line(Words(about, "hint"), link, spacing=4))
        elif about:
            text = Words(about, "hint")
        self._line(card, Plain(name), text, editor, below, own=key in own)

    def _own_choices(self, key: str) -> list[QWidget]:
        """Which folders have a choice of their own here."""

        found = [path for path in self.paths if key in self.folders[path].own]
        lines: list[QWidget] = [
            Words(
                joined(
                    mono(path),
                    self._own_words(key, self.folders[path].choices),
                    by=": ",
                ),
                "hint",
            )
            for path in found[:3]
        ]
        if len(found) > 3:
            lines.append(Words(m.INBOX_MORE_FOLDERS(n=len(found) - 3), "hint"))
        return lines

    def _own_words(self, key: str, c: InboxChoices) -> str:
        if key == "copy_tags":
            return tag_words()[c.copy_tags]
        if key == "playlist":
            return c.playlist or m.INBOX_NONE()
        if key == "playlist_programs":
            return program_names(c.playlist_programs) or m.INBOX_NO_PROGRAM()
        return caption(key, c, self.ctx)

    def _about(self, key: str) -> tuple[str, Link | None]:
        """One line on what the row does, and the link that belongs to it."""

        word = ABOUT.get(key)
        link = None
        if key == "mood" and not self.ctx.mood_available:
            word = m.INBOX_NEEDS_ADDON
            link = Link(m.INBOX_GET(), lambda: self.ctx.open_setting("mood_model_directory"))
            link.setAccessibleName(f"{m.INBOX_MOOD()} · {m.INBOX_GET()}")
        elif key == "playlist_programs":
            link = Link(m.INBOX_SERVERS(), lambda: self.ctx.open_setting("plex_enabled"))
        elif key == "mode" and any(
            item.permission == "given"
            for item in self.folders.values()
            if self.folder is None or item.path == self.folder
        ):
            word = m.INBOX_WIDER_HINT
        elif key == "destination":
            link = Link(
                m.INBOX_ADD_ONE(), lambda: self.ctx.open_setting("default_library_location")
            )
            link.setAccessibleName(m.INBOX_ADD_ROOT())
        return (word() if word is not None else "", link)

    def _help(self, key: str, title: str, about: str, c: InboxChoices) -> QPushButton:
        choices = [
            (name, explained(key, value, self.ctx)) for value, name in self._words(key, c).items()
        ]
        return InfoButton(title, lambda: self._explain(title, about, choices))

    def _explain(self, title: str, about: str, choices: Sequence[tuple[str, str]]) -> None:
        dialog = RowHelp(self, title, about, choices)
        dialog.exec()
        dialog.deleteLater()

    def _words(self, key: str, c: InboxChoices) -> dict[Any, str]:
        return tag_words() if key == "copy_tags" else options(c, self.ctx).get(key, {})

    def _editor(self, key: str, c: InboxChoices) -> QWidget:
        value = getattr(c, key)
        setting = "intake_" + key
        if isinstance(value, bool):
            switch = ToggleSwitch("")
            switch.setChecked(value)
            switch.toggled.connect(lambda state: self._edit(key, state))
            return switch
        if key == "check_time":
            time = QLineEdit(str(value))
            time.setInputMask("99:99")
            time.setProperty("inboxField", "plain")
            time.textEdited.connect(lambda text: self._edit(key, text))
            return time
        if key == "playlist_programs":
            return self._programs(c)
        combo = Pick()
        for v, text in self._words(key, c).items():
            combo.addItem(text, v)
            if (
                key == "loudness"
                and v == "playback_tags"
                and not self.ctx.settings.loudness_tags_enabled
            ) or (
                not self.folder
                and isinstance(self.controls.get(setting), QComboBox)
                and self._unavailable(setting, v)
            ):
                item = combo.model().index(combo.count() - 1, 0)
                combo.setItemData(
                    item.row(),
                    m.INBOX_NO_TAGS() if key == "loudness" else m.INBOX_NO_GENERAL(),
                    Qt.ItemDataRole.ToolTipRole,
                )
                model: Any = combo.model()
                model.item(item.row()).setEnabled(False)
        if key == "playlist":
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if key == "destination" and (not c.move or c.destination is None):
            value = False
        # Qt compares Python objects such as two equal Paths by identity.
        index = next((i for i in range(combo.count()) if combo.itemData(i) == value), 0)
        if key == "destination" and value and combo.itemData(index) != value:
            combo.addItem(str(value), value)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        combo.activated.connect(lambda idx: self._edit(key, combo.itemData(idx)))
        if key == "playlist" and (edit := combo.lineEdit()) is not None:
            edit.textEdited.connect(lambda text: self._edit(key, text))
        return combo

    def _unavailable(self, setting: str, value: object) -> bool:
        control = self.controls.get(setting)
        return isinstance(control, QComboBox) and control.findData(value) < 0

    def _edit(self, key: str, value: Any) -> None:
        if self.folder is not None:
            path = self.folder
            item = self.folders[path]
            edits = self.pending.setdefault(path, {})
            self._refused.pop(path, None)
            changes = {key: value}
            if key == "destination":
                changes = {"move": value is not False}
                if value is not False:
                    changes["destination"] = value
                else:
                    edits.pop("destination", None)
            for name, choice in changes.items():
                original = getattr(item.choices, name)
                same = (choice is None and name not in item.own) or (
                    choice is not None
                    and (choice == original or (choice == "" and original is None))
                )
                if same and path in self.saved_paths:
                    edits.pop(name, None)
                else:
                    edits[name] = choice
            if not edits:
                self.pending.pop(path, None)
            if self._host is not None:
                self._host.settings_change_tracker.schedule()
            else:
                self.changes()
            return
        editor = self.controls.get("intake_" + key)
        if isinstance(editor, QComboBox):
            if isinstance(value, bool):
                value = "on" if value else "off"
            editor.setCurrentIndex(editor.findData(str(value)))
        elif isinstance(editor, QLineEdit):
            editor.setText(str(value or ""))
        elif isinstance(editor, QPlainTextEdit):
            editor.setPlainText("\n".join(value))

    def changes(self) -> tuple[PendingChange, ...]:
        """Count each edited choice once, including invalid edits on a different tab."""
        general = self._general()
        found: list[PendingChange] = []
        problems: dict[tuple[Path | None, str], str] = {}
        wider = False
        for path in self.paths:
            item = self.folders[path]
            edits = self.pending.get(path, {})
            draft = self._draft(path, general)
            more = (
                item.permission == "given"
                and draft.mode != "prepare_only"
                and (
                    item.choices.mode == "prepare_only" or bool(wider_choices(item.choices, draft))
                )
            )
            wider |= more
            for key, value in edits.items():
                label = getattr(m, "INBOX_" + key.upper())()
                if value is not None:
                    try:
                        checked_choice(key, value)
                    except ValueError:
                        problems[path, key] = (
                            m.INBOX_BAD_TIME(value=str(value))
                            if key == "check_time"
                            else m.INBOX_BAD_VALUE(field=label, value=str(value))
                        )
                if key == "move" and "destination" in edits:
                    continue
                before = self._own_words(key, item.choices)
                after = self._own_words(key, draft) if value is not None else m.INBOX_AS_ALL()
                if key == "playlist_folder":
                    before = str(item.choices.playlist_folder or m.INBOX_NONE())
                    after = str(draft.playlist_folder or m.INBOX_AS_ALL())
                title = f"{path.name} · {label}"
                if more:
                    title = f"{m.INBOX_MORE_PERMISSION()} {title}"
                found.append(PendingChange("intake_folders", title, before, after))
            if path in self._refused:
                key, reason = self._refused[path]
                problems[path, key] = reason
            if edits and (missing := missing_choice(draft)):
                key = "destination" if missing == "destination" else "playlist_programs"
                problems[path, key] = REASONS[missing]()
        for key in ("check_time", "playlist"):
            editor = self.controls.get("intake_" + key)
            if isinstance(editor, QLineEdit):
                try:
                    checked_choice(key, editor.text())
                except ValueError:
                    problems[None, key] = (
                        m.INBOX_BAD_TIME(value=editor.text())
                        if key == "check_time"
                        else m.INBOX_BAD_VALUE(field=m.INBOX_PLAYLIST(), value=editor.text())
                    )
        if general.playlist and (missing := missing_choice(replace(general, move=False))):
            problems[None, "playlist_programs"] = REASONS[missing]()
        self.warning.say(m.INBOX_MORE_PERMISSION() if wider else "")
        self.warning.setVisible(wider)
        for key, feedback in self._feedback.items():
            text = problems.get((self.folder, key), "")
            feedback.say(text)
            feedback.setVisible(bool(text))
            self.rows[key].setAccessibleDescription(text)
        self.problem = next(iter(problems.values()), "")
        self._invalid = next(iter(problems), None)
        return tuple(found)

    def ready(self) -> bool:
        self.changes()
        if self._invalid is None:
            return True
        path, key = self._invalid
        self.tabs.setCurrentIndex(self.paths.index(path) + 1 if path else 0)
        if self._host is not None and key in self.rows:
            self._host.settings_workspace.reveal(self.rows[key])
        return False

    def discard(self) -> None:
        self.pending.clear()
        self._refused.clear()

    def _programs(self, c: InboxChoices) -> QWidget:
        row = line(spacing=14)
        boxes: dict[str, WrappingCheckBox] = {}
        place = c.playlist_folder
        shown = Words("", "mono")
        shown.setAccessibleName(m.INBOX_PLAYLIST_FOLDER())
        change = Button(m.INBOX_CHANGE(), lambda: choose())
        details = Plain(column(shown, change, spacing=4))

        def display() -> None:
            details.setVisible(boxes["playlist_file"].isChecked())
            shown.say(str(place or ""))
            change.setText(m.INBOX_CHANGE() if place else m.INBOX_CHOOSE_FOLDER())
            change.setAccessibleName(f"{m.INBOX_PLAYLIST_FOLDER()} · {change.text()}")

        def choose() -> bool:
            nonlocal place
            folder = playlist_place(self, place)
            if not folder or not self.ctx.may_write():
                return False
            place = folder
            self._edit("playlist_folder", place)
            display()
            return True

        def toggle(program: str, on: bool) -> None:
            if program == "playlist_file" and on and not choose():
                with QSignalBlocker(boxes[program]):
                    boxes[program].setChecked(False)
                return
            self._edit("playlist_programs", tuple(p for p, box in boxes.items() if box.isChecked()))
            display()

        for program in PROGRAMS:
            use = boxes[program] = WrappingCheckBox(program_name(program))
            use.setChecked(program in c.playlist_programs)
            use.setEnabled(program in self.ctx.connected)
            if not use.isEnabled():
                use.setToolTip(m.INBOX_NOT_CONNECTED())
            use.toggled.connect(partial(toggle, program))
            row.addWidget(use)
        display()
        panel = Plain(column(Plain(row), details, spacing=4))
        panel.setFocusProxy(change if details.isVisibleTo(panel) else boxes["playlist_file"])
        return panel

    def _reset(self, key: str) -> None:
        self._edit(key, None)
        self._tab(self.tabs.currentIndex())

    def _same_for_all(self) -> None:
        card = self._section(m.INBOX_SAME, m.INBOX_SAME_HINT)
        names = [
            getattr(m, "INBOX_" + f.name.upper())()
            for f in fields(InboxChoices)
            if f.name not in FOLDER_CHOICES
        ]
        words = Words(joined(" · ".join(names) + ".", m.INBOX_SAME_REST()), "soft")
        words.setContentsMargins(16, 0, 16, 14)
        card.column.addWidget(words)

    def _followed(self) -> None:
        card = self._section(m.INBOX_FOLLOW, m.INBOX_FOLLOW_HINT)
        columns = Columns(1.17, 1.24, 1)
        table_head(card, columns, (m.INBOX_SETTING_NAME(), m.INBOX_NOW(), m.INBOX_WHERE()))
        settings = self.ctx.settings
        for key, (word, place) in FOLLOW.items():
            value = getattr(settings, key)
            text = NOW[value]() if value in NOW else str(value)
            if key == "naming_template":
                # The pattern without its signs: "album artist \\ album \\ disc track - title".
                text = re.sub(r"[{}]", "", str(value)).replace("_", " ").replace("/", " \\ ")
            elif key == "field_policy_title":
                policies = {getattr(settings, name) for name in FIELD_POLICIES}
                text = NOW[value]() if len(policies) == 1 else m.INBOX_NOW_FIELDS()
            elif key == "embed_artwork":
                size = display_number(settings.artwork_max_dimension)
                text = m.INBOX_COVERS_NOW(size=size) if value else m.INBOX_OFF()
            elif key == "audio_leveling_target_lufs":
                text = f"{value:g} LUFS" if settings.loudness_tags_enabled else m.INBOX_OFF()
            elif key == "backup_retention_days":
                text = m.INBOX_BACKUPS_NOW(
                    days=str(value), size=f"{settings.recovery_max_bytes / 1024**3:g} GB"
                )
            elif key == "plex_enabled":
                names = program_names(self.ctx.connected)
                text = m.INBOX_CONNECTED(names=names) if names else m.INBOX_NOT_CONNECTED()
            link = Link(place(), partial(self.ctx.open_setting, key), style="body")
            link.setAccessibleName(f"{word()} · {place()}")
            self.rows[key] = link
            table_row(card, columns, Words(word()), Words(text), link)

    def _permission(self, path: Path) -> None:
        preview = self.rules.preview_permission(path)
        if PermissionDialog(self.rules, path, preview, self, writable=self.ctx.may_write).exec():
            self.reload()

    def _withdraw(self, path: Path) -> None:
        if not self.ctx.may_write():
            return
        self.rules.withdraw_permission(path)
        self.reload()

    def _sync_paths(self) -> None:
        control = self.controls.get("intake_folders")
        if isinstance(control, QPlainTextEdit):
            control.setPlainText("\n".join(map(str, self.paths)))
        self._tabs()

    def _remove(self, path: Path) -> None:
        if (
            show_notice(
                "question",
                self,
                m.INBOX_FOLDERS(),
                m.INBOX_REMOVE_ASK() + "\n" + str(path),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.paths.remove(path)
            self.pending.pop(path, None)
            self._sync_paths()

    def _add(self) -> None:
        """The page of a new folder stands in the Inbox; only a panel on its own opens a window."""

        setup = InboxSetup(
            self.ctx,
            save=self._stage,
            rules=self.rules,
            current=self._general(),
            can_preview=self._host is not None,
        )
        host = self._host
        if host is None:
            setup.exec_in(self)
            return
        setup.finished.connect(lambda accepted: self.reload() if accepted else None)
        host.review_page.open_inbox_page(setup)

    def _stage(self, path: Path, c: InboxChoices) -> bool:
        if not path.is_absolute() or path in self.paths or len(self.paths) >= 32:
            return False
        if self._host is not None and not context(self._host).writable:
            return False
        self.paths.append(path)
        self.folders[path] = InboxFolder(path, c)
        self.pending[path] = {
            k: getattr(c, k)
            for k in FOLDER_CHOICES
            if k == "mode" or getattr(c, k) != getattr(self._general(), k)
        }
        self.pending[path]["mode"] = c.mode
        self.folder = path
        self._sync_paths()
        if self._host is not None:
            self._save_ok = False
            self._host.settings_form.save_settings()
            return self._save_ok and path in self.saved_paths and not self.pending
        return True

    def saved(self) -> bool:
        if self._host is not None and not context(self._host).writable:
            return False
        for item in self.rules.folders():
            edits = self.pending.get(item.path, {})
            if edits:
                if not self.ctx.may_write():
                    break
                try:
                    change = self.rules.change(
                        item.path, edits, in_window=True, save_before_asking=True
                    )
                except (ValueError, RuntimeError, OSError) as exc:
                    key = "destination" if "destination" in edits else next(iter(edits))
                    self._refused[item.path] = key, str(exc)
                    continue
                if not change.saved.issuperset(edits):
                    continue
                item = change.folder
            self.pending.pop(item.path, None)
            if item.asks:
                preview = self.rules.preview_permission(item.path)
                if preview.new == item.asks:
                    PermissionDialog(
                        self.rules,
                        item.path,
                        preview,
                        self,
                        settings=True,
                        writable=self.ctx.may_write,
                    ).exec()
        self.reload()
        self._save_ok = not self.pending
        return self._save_ok

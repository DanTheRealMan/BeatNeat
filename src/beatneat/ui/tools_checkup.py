"""The Library check-up's page: what the tools found, as one list that is read top to bottom.

0.9.9: the largest finding stands first, each with its number, what it counts, the tool behind it
and when that tool checked. A result older than changes in the library says so and offers that one
check again. Tools without a finding take one line. The page opens from Tools
(``ui/tools_workspace.py``), which shows its summary above the list of tools.

The check-up reads saved facts. The deep check reads files and asks Plex for hours, so it asks
first; it has its own panel at the end of the page.

0.8.58: when the newest accuracy report suggests refitting the confidence model, the list starts
with that suggestion (**Preview refit** opens the refit preview); it leaves when a refit is applied
or a later report keeps up with the target.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QLocale, QSize, Qt, QTime, Signal, Slot
from PySide6.QtGui import QFont, QFontMetrics, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.deep_check_facts import DeepCheckFacts
from beatneat.application.job_progress import duration_text
from beatneat.application.library_checkup import (
    CHECKUP_TOOLS,
    CheckupRunOverview,
)
from beatneat.application.tool_findings import ToolFindings, tool_findings
from beatneat.application.tool_states import ToolState
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.messages import Message, display_locale, display_number
from beatneat.ui import review_messages as m
from beatneat.ui.action_availability import (
    ask_at_click,
    report_blocker,
    set_action_blocker,
    waits_for,
)
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.closing import accepted
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.home_running import eta_words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.toast import announce
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_header import touch_words
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tool_read_only import ReadOnlyNotice
from beatneat.ui.tool_words import open_words, tool_name
from beatneat.ui.tool_words import tool_age as ago
from beatneat.ui.tools_list import (
    ListBanner,
    RowBadge,
    action_button,
    button_box,
    check_now,
    make_badge,
    moment_words,
)
from beatneat.ui.window_widgets import set_counted_progress
from beatneat.ui.words_first_layout import WordsFirstLayout
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.automation.checkup_operations import DeepCheckPlan

_MEASUREMENT_TOOLS = ("audio_leveling", "tempo_key", "mood")
Finding = tuple[str, ToolAuditRecord, bool]
WriteBlocker = Callable[[str, Callable[[], None]], str | None]

REFIT_FINDING: Final = "confidence_refit"
# The list shows this many rows; "Show N more" shows the rest.
MAX_ROWS: Final = 8
# Damage is never behind "Show N more", however small its number is.
_ALWAYS_SHOWN: Final = frozenset({"integrity", "decode_verify"})
# A deep check that reads this many tracks whole keeps a network drive busy for a day or more.
MANY_TRACKS: Final = 50_000

# What each check counts: the words after its number.
_FINDS: Final[Mapping[str, Message]] = {
    "look_alikes": m.CHECKUP_FINDS_LOOK_ALIKES,
    "integrity": m.CHECKUP_FINDS_INTEGRITY,
    "genres": m.CHECKUP_FINDS_GENRES,
    "cover_facts": m.CHECKUP_FINDS_COVER_FACTS,
    "artist_names": m.CHECKUP_FINDS_ARTIST_NAMES,
    "release_ids": m.CHECKUP_FINDS_RELEASE_IDS,
    "credits": m.CHECKUP_FINDS_CREDITS,
    "comment_frames": m.CHECKUP_FINDS_COMMENT_FRAMES,
    "folder_art": m.CHECKUP_FINDS_FOLDER_ART,
    "backup_compare": m.CHECKUP_FINDS_BACKUP_COMPARE,
    "plex_artists": m.CHECKUP_FINDS_PLEX_ARTISTS,
    "album_duplicates": m.CHECKUP_FINDS_ALBUM_DUPLICATES,
    "plex_sidecars": m.CHECKUP_FINDS_PLEX_SIDECARS,
    "media_servers": m.CHECKUP_FINDS_MEDIA_SERVERS,
    "research": m.CHECKUP_FINDS_RESEARCH,
    "lossless": m.CHECKUP_FINDS_LOSSLESS,
    "cover_only": m.CHECKUP_FINDS_COVER_ONLY,
    "decode_verify": m.CHECKUP_FINDS_DECODE_VERIFY,
    "plex_sync": m.CHECKUP_FINDS_PLEX_SYNC,
    "content_mismatch": m.CHECKUP_FINDS_CONTENT_MISMATCH,
    "final_frames": m.CHECKUP_FINDS_FINAL_FRAMES,
    "duration_header": m.CHECKUP_FINDS_DURATION_HEADER,
    "flac_rebuild": m.CHECKUP_FINDS_FLAC_REBUILD,
}


def desktop_findings(
    states: Mapping[str, ToolState],
    *,
    plex_enabled: bool,
    tool_enabled: Callable[[str], bool] = lambda _key: True,
    overview: CheckupRunOverview | None = None,
    duplicates: int | None = 0,
    approvals: int | None = 0,
) -> ToolFindings:
    """Use the directory order and the same live evidence as the desktop badges."""
    return tool_findings(
        states,
        TOOL_PLACES,
        current=check_now,
        plex_enabled=plex_enabled,
        tool_enabled=tool_enabled,
        overview=overview,
        duplicates=duplicates,
        approvals=approvals,
    )


def _tool(key: str) -> str:
    return tool_name(key, TOOLS_BY_KEY[key].name)


def _check_name(key: str) -> str:
    """A check in the lines under the findings. The one of Write a cover looks for small covers
    only, so its clean result never reads as "Write a cover: all clear"."""

    return m.TOOLS_CHECK_SMALL() if key == "cover_only" else _tool(key)


def _fresh_and_clear(audit: ToolAuditRecord, stale: bool) -> bool:
    """Whether the tool looked at everything it can check as it is now, and found nothing."""

    return audit.clear and not stale


def _finds(key: str, count: int) -> str:
    return _FINDS.get(key, m.CHECKUP_FINDS_OTHER)(n=count)


def _label(text: str, name: str, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def _took(elapsed_seconds: int) -> str:
    if elapsed_seconds < 60:
        return "<1 s" if elapsed_seconds == 0 else f"{elapsed_seconds} s"
    return duration_text(elapsed_seconds)


def schedule_clock(schedule: str) -> str:
    """The setting's hour ("03:00") as this reader writes a time."""

    hour, _colon, minute = schedule.partition(":")
    if not (hour.isdecimal() and minute.isdecimal()):
        return schedule
    clock = QTime(int(hour), int(minute))
    return display_locale().toString(clock, QLocale.FormatType.ShortFormat)


class _FindingRow(QFrame):
    """One line of the list: a number, what it counts, when it was checked, and its button."""

    def __init__(self, key: str) -> None:
        super().__init__()
        self.key = key
        self.setObjectName(f"toolsFinding_{key}")
        self.setProperty("toolsFinding", True)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        self.count: QLabel = _label("", "toolsFindingCount")
        row.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        self.what = _label("", "toolsFindingWhat", wrap=True)
        words.addWidget(self.what)
        self.name = _label("", "toolsFindingName", wrap=True)
        words.addWidget(self.name)
        row.addLayout(words, 1)
        self.when_box = QWidget()
        self.when_box.setObjectName("toolsFindingWhen")
        self._when_row = QHBoxLayout(self.when_box)
        self._when_row.setContentsMargins(0, 0, 0, 0)
        self.when: QLabel = _label("", "toolsFindingChecked")
        self._when_row.addWidget(self.when, 0, Qt.AlignmentFlag.AlignLeft)
        self._when_row.addStretch(1)
        row.addWidget(self.when_box, 0, Qt.AlignmentFlag.AlignVCenter)
        self.action_box = QWidget()
        self.action_box.setObjectName("toolsFindingAction")
        action = QHBoxLayout(self.action_box)
        action.setContentsMargins(0, 0, 0, 0)
        self.button = action_button("toolsFindingReview", "")
        action.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        action.addStretch(1)
        row.addWidget(self.action_box, 0, Qt.AlignmentFlag.AlignVCenter)
        self._tool = ""
        self._when_text = ""
        self._narrow = False

    def set_words(self, what: str, tool: str, when: str, *, outdated: bool = False) -> None:
        self.what.setText(what)
        self._tool, self._when_text = tool, when
        self._when_row.removeWidget(self.when)
        self.when.hide()
        self.when.deleteLater()
        if outdated:
            self.when = make_badge(RowBadge("hint", when))
        else:
            self.when = _label(when, "toolsFindingChecked")
        self._when_row.insertWidget(0, self.when, 0, Qt.AlignmentFlag.AlignLeft)
        self._show_name()

    def set_columns(self, found: int, when: int, action: int, *, narrow: bool) -> None:
        """The columns' widths, the same in every row. ``narrow`` has no column for the time:
        it stands after the tool's name."""

        self.count.setMinimumWidth(found)
        self.when_box.setMinimumWidth(when)
        self.action_box.setMinimumWidth(action)
        self.when_box.setVisible(not narrow)
        self._narrow = narrow
        self._show_name()

    def when_width(self) -> int:
        return self.when.sizeHint().width()

    def _show_name(self) -> None:
        text = self._tool
        if self._narrow and self._when_text:
            text += f"{' ' if text.endswith('.') else ' · '}{self._when_text}"
        self.name.setText(text)


class _ToolRow(_FindingRow):
    """A tool's finding: Review opens the tool, whose check runs again."""

    def __init__(self, key: str, review: Callable[[str], None]) -> None:
        super().__init__(key)
        self._title = _tool(key)
        self.button.clicked.connect(lambda: review(key))

    def show_audit(
        self, audit: ToolAuditRecord, now: datetime, *, stale: bool, checks: bool
    ) -> None:
        """``checks``: opening the tool starts its check, so the button of an old finding may
        promise one. A check that found nothing to change, but leaves items open, shows their
        number."""

        left = audit.not_checked if audit.unread else audit.unsolved
        count, partly = audit.found or left, not audit.found
        again = m.CHECKUP_AGAIN_ONE() if checks else m.TOOLS_HUB_OPEN()
        again_name = m.CHECKUP_AGAIN_NAME if checks else m.TOOLS_HUB_OPEN_TOOL
        unsolved = (
            m.BACKUPS_CHECKUP_GONE if self.key == "backup_compare" else m.CHECKUP_FINDS_UNSOLVED
        )
        what = (
            _finds(self.key, count)
            if not partly
            else (m.CHECKUP_FINDS_UNREAD if audit.unread else unsolved)(n=count)
        )
        checked = moment_words(audit.at, now)
        when = m.CHECKUP_OUT_OF_DATE(when=checked) if stale else ago(audit.at, now)
        self.count.setText(display_number(count))
        self.set_words(what, self._title, when, outdated=stale)
        self.button.setText(again if stale or partly else m.TOOLS_CHECK_REVIEW(count=count))
        self.button.setAccessibleName(
            again_name(name=self._title)
            if stale or partly
            else m.CHECKUP_REVIEW_NAME(count=count, what=what)
        )
        self.setAccessibleName(m.CHECKUP_ROW(count=count, what=what, tool=self._title, when=when))
        self.setAccessibleDescription(audit.summary)
        self.setToolTip(audit.summary or m.TOOLS_CHECK_CHECKED(when=checked))


class _RefitRow(_FindingRow):
    """The accuracy report's refit suggestion, first in the list."""

    def __init__(self, open_refit: Callable[[], None]) -> None:
        super().__init__(REFIT_FINDING)
        self.count.setObjectName("toolsSuggestionBadge")
        self.count.setText(m.CHECKUP_SUGGESTION())
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.button.setText(m.CHECKUP_PREVIEW_REFIT())
        self.button.setAccessibleName(m.TOOLS_CHECK_REFIT_NAME())
        self.button.clicked.connect(lambda: open_refit())
        self.setToolTip(m.TOOLS_CHECK_REFIT_TIP())

    def show_suggestion(self, suggestion: Mapping[str, Any], now: datetime) -> None:
        when = suggestion.get("created_at")
        moment = None
        if isinstance(when, str):
            try:
                moment = datetime.fromisoformat(when)
            except ValueError:
                moment = None
        reason = str(suggestion.get("reason") or m.TOOLS_CHECK_REASON())
        self.set_words(
            m.CHECKUP_MODEL(),
            f"{reason} {m.CHECKUP_MODEL_NOTE()}",
            "" if moment is None else m.CHECKUP_REPORT(when=ago(moment, now)),
        )
        self.setAccessibleName(f"{m.CHECKUP_SUGGESTION()}. {m.CHECKUP_MODEL()}. {reason}")


class _FactWords(QLabel):
    """Words that ask for one line, and wrap where they get less."""

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(self.text()) + 4, metrics.height())


class _FactLine(QWidget):
    """A badge, then plain words and, where they help, buttons."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(8)
        self._row.setLineSpacing(4)
        self.badge: QLabel | None = None
        self.words = _FactWords()
        self.words.setObjectName("toolsFactWords")
        self.words.setTextFormat(Qt.TextFormat.PlainText)
        self.words.setWordWrap(True)
        self.buttons: list[QPushButton] = []
        self._row.addWidget(self.words)
        self.hide()

    def show_line(
        self, badge: RowBadge | None, words: str, buttons: Sequence[QPushButton] = ()
    ) -> None:
        for old in (self.badge, *self.buttons):
            if old is not None:
                self._row.removeWidget(old)
                old.hide()
                old.deleteLater()
        self.badge = None
        self.buttons = list(buttons)
        self.setVisible(badge is not None)
        if badge is None:
            return
        self.badge = make_badge(badge)
        self._row.removeWidget(self.words)
        self.words.setText(words)
        self._row.addWidget(self.badge)
        self._row.addWidget(self.words)
        for button in self.buttons:
            self._row.addWidget(button)


def deep_check_lines(plan: DeepCheckPlan) -> list[str]:
    """What a deep check would do now, with its numbers."""

    return [
        m.CHECKUP_DEEP_READS(n=plan.tracks) if plan.tracks else m.CHECKUP_DEEP_READS_NONE(),
        *([m.CHECKUP_DEEP_COVERS(n=plan.covers)] if plan.covers else ()),
        *([m.CHECKUP_DEEP_BACKUP(n=plan.backup_folders)] if plan.backup_folders else ()),
        m.CHECKUP_DEEP_TAGS(),
        *([m.CHECKUP_DEEP_PLEX()] if plan.plex else ()),
    ]


def deep_check_time(plan: DeepCheckPlan) -> str:
    """How long it takes, as far as BeatNeat knows."""

    if plan.seconds is None:
        many = plan.tracks >= MANY_TRACKS
        return m.CHECKUP_DEEP_MANY() if many else m.CHECKUP_DEEP_LONG()
    hours = plan.seconds / 3600
    if hours < 1:
        return m.CHECKUP_DEEP_SHORT()
    if hours < 48:
        return m.CHECKUP_DEEP_HOURS(n=round(hours))
    return m.CHECKUP_DEEP_DAYS(n=round(hours / 24))


class DeepCheckDialog(QDialog):
    """The question before the deep check: it only reads, but for hours. It says what there is to
    read before the person can say yes (``show_plan``, or ``show_no_count``)."""

    def __init__(self, parent: QWidget | None, *, server: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("deepCheckDialog")
        self.setWindowTitle(m.CHECKUP_DEEP_ASK())
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(10)
        text, tip = touch_words("reads")
        chip = _label(text, "toolPageTouch")
        chip.setProperty("touch", "reads")
        chip.setToolTip(tip)
        column.addWidget(chip, 0, Qt.AlignmentFlag.AlignLeft)
        column.addWidget(_label(m.CHECKUP_DEEP_ASK(), "toolsDialogTitle", wrap=True))
        self._lines = QVBoxLayout()
        self._lines.setSpacing(4)
        column.addLayout(self._lines)
        self.time = _label("", "toolsDialogText", wrap=True)
        column.addWidget(self.time)
        where = m.CHECKUP_DEEP_ON_SERVER() if server else m.CHECKUP_DEEP_HERE()
        self._notes = f"{where} {m.CHECKUP_DEEP_SAFE()}"
        column.addWidget(_label(self._notes, "toolsFindingName", wrap=True))
        column.addSpacing(6)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        later = action_button("deepCheckNotNow", m.CHECKUP_NOT_NOW())
        later.clicked.connect(self.reject)
        buttons.addWidget(later)
        self.start = action_button("deepCheckStart", m.CHECKUP_DEEP_START(), "primary")
        self.start.clicked.connect(self.accept)
        self.start.setDefault(True)
        buttons.addWidget(self.start)
        column.addLayout(buttons)
        self.setMinimumWidth(min(520, 72 * self.fontMetrics().averageCharWidth()))
        self.start.setEnabled(False)
        self._say([m.CHECKUP_DEEP_COUNTING()], "")

    def show_plan(self, plan: DeepCheckPlan) -> None:
        self._say([f"• {line}" for line in deep_check_lines(plan)], deep_check_time(plan))
        self.start.setEnabled(True)

    def show_no_count(self) -> None:
        self._say([m.CHECKUP_DEEP_NO_COUNT(), m.CHECKUP_DEEP_WHAT()], "")
        self.start.setEnabled(True)

    def _say(self, lines: Sequence[str], time: str) -> None:
        while (item := self._lines.takeAt(0)) is not None:
            if (old := item.widget()) is not None:
                old.hide()
                old.deleteLater()
        for line in lines:
            label = _label(line, "toolsDialogText", wrap=True)
            self._lines.addWidget(label)
            label.show()  # at once: ``_fit`` leaves out what does not show yet
        self.time.setText(time)
        self.time.setVisible(bool(time))
        said = " ".join((*lines, *([time] if time else ())))
        self.setAccessibleDescription(f"{said} {self._notes}")
        if self.isVisible():
            self._fit()
            announce(self, said)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit()

    def _fit(self) -> None:
        """As high as the wrapped words need in the fonts of the style."""

        for label in self.findChildren(QLabel):
            label.ensurePolished()
        layout = cast(QVBoxLayout, self.layout())
        layout.invalidate()
        layout.activate()
        width = max(self.minimumWidth(), self.width())
        self.resize(width, layout.totalHeightForWidth(width))


class LibraryCheckup(QWidget):
    """The check-up's page: its findings, and direct ways to the tools."""

    back_requested = Signal()
    # What it shows changed (a result, its progress): the panel above the tools follows.
    changed = Signal()

    # The column with the time needs this many average letters of width.
    WIDE_LETTERS = 104

    def __init__(
        self,
        refresh: Callable[[], None],
        review: Callable[[str], None],
        *,
        job: CheckupJob | None = None,
        automatic: Callable[[], bool] = lambda: False,
        tool_enabled: Callable[[str], bool] = lambda _key: True,
        open_refit: Callable[[], None] | None = None,
        open_missing_covers: Callable[[], None] | None = None,
        open_deep_settings: Callable[[], None] | None = None,
        write_blocker: WriteBlocker | None = None,
        server_writes: Callable[[], bool] = lambda: False,
        checks_on_opening: Callable[[str], bool] = lambda _key: True,
        later: bool = False,
    ) -> None:
        """``checks_on_opening``: whether opening a tool starts its check. ``later``: the page's
        widgets are made when it opens (``build``). What it knows, and so the panel on the Tools
        list, is there from the start."""

        super().__init__()
        self.setObjectName("toolsCheckup")
        self.setAccessibleName(m.TOOLS_CHECK_TITLE())
        self._refresh_results = refresh
        self._review = review
        self._job = job
        self._automatic = automatic
        self._tool_enabled = tool_enabled
        self._open_refit = open_refit
        self._open_deep_settings = open_deep_settings
        self._open_missing_covers = open_missing_covers
        # Why a check-up can't save here now (its reason may ask to switch this window to
        # writing), and whether the background server writes and so runs the check-up.
        self._write_blocker = write_blocker
        self._server_writes = server_writes
        self._checks_on_opening = checks_on_opening
        self.ask_deep_check: Callable[[QWidget | None], bool] = self._ask_with_numbers
        self._planner = TaskRunner(self)
        self._reading = False
        self._failed = False
        self._deep_due: datetime | None = None
        self._deep = DeepCheckFacts()
        self._refit: Mapping[str, Any] | None = None
        self.refit_card: _RefitRow | None = None
        self._cards: dict[str, _ToolRow] = {}
        self._findings: tuple[Finding, ...] = ()
        self._states: Mapping[str, ToolState] = {}
        self.has_results = False
        self._duplicates: int | None = 0
        self._approvals: int | None = 0
        self._current = self._displayed = desktop_findings({}, plex_enabled=False)
        self._all_clear: tuple[str, ...] = ()
        self._old_clear: tuple[str, ...] = ()
        self._first_waits: tuple[tuple[str, int], ...] = ()
        # The tools whose checks cover the whole Library, and those of them that are clear.
        self._covering: tuple[str, ...] = ()
        self._covered: frozenset[str] = frozenset()
        self._outside: tuple[tuple[str, ...], ...] = ()
        self._audits: dict[str, tuple[ToolAuditRecord, bool]] = {}
        self._covers: ToolState | None = None
        self._plex = False
        self._latest: datetime | None = None
        self._overview: CheckupRunOverview | None = None
        self._tracks: int | None = None
        self._show_all = False
        self._narrow: bool | None = None
        self._width_timer = deferred_layout_timer(self, self._arrange)
        self._built = False
        if job is not None:
            job.changed.connect(self._show_job)
        if not later:
            self.build()

    def build(self) -> bool:
        """Make the page's widgets, once, and show what is known. Whether it did."""

        if self._built:
            return False
        self._built = True
        self._build(self._open_missing_covers)
        self._show_deep()
        self.refresh_write_access()
        if self._refit is not None:
            self._show_refit_row()
        if self._overview is not None or self._audits:
            self._show_findings()
        if self._failed:
            self._show_trouble()
        self._show_job()
        return True

    def shutdown(self) -> None:
        self._planner.discard()

    # Building --------------------------------------------------------------------------------

    def _build(self, open_missing_covers: Callable[[], None] | None) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.back_button = action_button("toolsCheckupBack", m.TOOL_RUN_BACK(), "quiet")
        self.back_button.clicked.connect(self.back_requested)
        outer.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        head = QWidget()
        head.setObjectName("toolsCheckupHead")
        row = WordsFirstLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        words = QWidget()
        words.setObjectName("toolsCheckupHeadWords")
        column = QVBoxLayout(words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addWidget(_label(m.TOOLS_CHECK_TITLE(), "toolsCheckupPageTitle"))
        self._status = _label(m.TOOLS_CHECK_READING(), "toolsCheckupStatus", wrap=True)
        column.addWidget(self._status)
        row.addWidget(words)
        buttons, button_row = button_box()
        row.addWidget(buttons)
        job = self._job
        self._refresh = action_button(
            "toolsRefreshResults",
            m.TOOLS_CHECK_REFRESH() if job is None else m.TOOLS_CHECK_AGAIN(),
            "primary",
        )
        self._refresh.setToolTip(
            m.TOOLS_CHECK_REFRESH_TIP() if job is None else m.TOOLS_CHECK_AGAIN_TIP()
        )
        self._refresh.clicked.connect(self.check_again)
        button_row.addWidget(self._refresh)
        self._deep_ask_button = action_button("toolsDeepCheck", m.CHECKUP_DEEP_BUTTON())
        self._deep_ask_button.clicked.connect(self._ask_deep)
        button_row.addWidget(self._deep_ask_button)
        self._deep_ask_button.setVisible(job is not None)
        outer.addWidget(head)

        scroll = QScrollArea()
        scroll.setObjectName("toolsCheckupScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("toolsCheckupContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(12)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        self.notice = ReadOnlyNotice()
        self.notice.switch_requested.connect(self._ask_for_writing)
        layout.addWidget(self.notice)
        self._trouble = ListBanner("toolsCheckupTrouble", "danger")
        self._trouble.add_button("toolsCheckupRetry", m.CHECKUP_TRY_AGAIN(), self._refresh_results)
        layout.addWidget(self._trouble)
        self._stopped = ListBanner("toolsCheckupStopped", "danger")
        layout.addWidget(self._stopped)
        layout.addWidget(self._progress_box())
        layout.addWidget(self._first_visit())
        self._changed = ListBanner("toolsCheckupChanged")
        layout.addWidget(self._changed)
        self._clear_banner = ListBanner("toolsCheckupAllGood", "ok")
        layout.addWidget(self._clear_banner)
        self._so_far = ListBanner("toolsCheckupSoFar")
        layout.addWidget(self._so_far)

        self._heading = _label("", "toolsCheckupHeading")
        self._heading.hide()
        layout.addWidget(self._heading)
        self._list = QFrame()
        self._list.setObjectName("toolsFindingList")
        self._rows = QVBoxLayout(self._list)
        self._rows.setContentsMargins(1, 1, 1, 1)
        self._rows.setSpacing(0)
        self._columns = QFrame()
        self._columns.setObjectName("toolsFindingColumns")
        names = QHBoxLayout(self._columns)
        names.setContentsMargins(12, 6, 12, 6)
        names.setSpacing(12)
        self._found_name = _label(m.CHECKUP_FOUND(), "toolsFindingColumn")
        names.addWidget(self._found_name)
        names.addWidget(_label(m.CHECKUP_WHAT(), "toolsFindingColumn"), 1)
        self._when_name = _label(m.CHECKUP_WHEN(), "toolsFindingColumn")
        names.addWidget(self._when_name)
        self._action_name = QWidget()
        self._action_name.setObjectName("toolsFindingActionColumn")
        names.addWidget(self._action_name)
        self._rows.addWidget(self._columns)
        self._list.hide()
        layout.addWidget(self._list)
        self._more = action_button("toolsFindingsMore", "", "quiet")
        self._more.clicked.connect(self._show_the_rest)
        self._more.hide()
        layout.addWidget(self._more, 0, Qt.AlignmentFlag.AlignLeft)

        self._missing = ListBanner("toolsMissingCovers")
        self._show_missing = self._missing.add_button(
            "toolsShowMissingCovers", "", open_missing_covers or (lambda: None)
        )
        self._show_missing.setAccessibleName(m.TOOLS_CHECK_TRACKS_NAME())
        self._show_missing.setToolTip(m.TOOLS_CHECK_TRACKS_TIP())
        self._show_missing.setEnabled(open_missing_covers is not None)
        layout.addWidget(self._missing)
        self._clear_row = _FactLine("toolsClear")
        self._first_waits_row = _FactLine("toolsNeverChecked")
        self._old_row = _FactLine("toolsOldClear")
        self._outside_row = _FactLine("toolsOutside")
        for line in (self._clear_row, self._first_waits_row, self._old_row, self._outside_row):
            layout.addWidget(line)
        layout.addWidget(self._deep_panel())
        layout.addStretch(1)

    def _progress_box(self) -> QFrame:
        self._job_bar = QFrame()
        self._job_bar.setObjectName("toolsCheckupProgress")
        self._job_bar.setProperty("toolsBanner", "accent")
        column = QVBoxLayout(self._job_bar)
        column.setContentsMargins(14, 10, 14, 10)
        column.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(12)
        self._job_line = _label("", "toolsCheckupProgressTitle", wrap=True)
        line.addWidget(self._job_line, 1)
        self._job_left = _label("", "toolsFindingName")
        line.addWidget(self._job_left)
        column.addLayout(line)
        self._job_progress = QProgressBar()
        self._job_progress.setObjectName("toolsCheckupBar")
        self._job_progress.setTextVisible(False)
        self._job_progress.setAccessibleName(m.TOOLS_CHECK_TITLE())
        column.addWidget(self._job_progress)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self._job_detail = _label("", "toolsFindingName", wrap=True)
        buttons.addWidget(self._job_detail, 1)
        self._job_buttons: list[QPushButton] = []
        job = self._job
        if job is not None:
            # 0.8.61: Pause, Continue and Cancel (it asks first); no Stop.
            for name, label, callback in (
                ("toolsCheckupPause", m.TOOLS_CHECK_PAUSE(), job.pause),
                ("toolsCheckupContinue", m.TOOLS_CHECK_RESUME(), job.resume),
                ("toolsCheckupCancel", m.TOOLS_CHECK_CANCEL(), self._cancel_checkup),
            ):
                button = action_button(name, label)
                button.setAccessibleName(m.TOOLS_CHECK_CONTROL(action=label.rstrip("…")))
                button.clicked.connect(lambda _checked=False, run=callback: run())
                buttons.addWidget(button)
                self._job_buttons.append(button)
            job.start_refused.connect(self._status.setText)
        column.addLayout(buttons)
        self._job_bar.hide()
        return self._job_bar

    def _first_visit(self) -> QFrame:
        self._empty = QFrame()
        self._empty.setObjectName("toolsCheckupFirst")
        column = QVBoxLayout(self._empty)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(10)
        self._empty_words = _label("", "toolsDialogText", wrap=True)
        column.addWidget(self._empty_words)
        self._first_button = action_button("toolsCheckupFirstRun", m.CHECKUP_FIRST_RUN(), "primary")
        self._first_button.clicked.connect(self.check_again)
        column.addWidget(self._first_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._by_itself = _label(m.CHECKUP_BY_ITSELF(), "toolsFindingName", wrap=True)
        column.addWidget(self._by_itself)
        self._empty.hide()
        return self._empty

    def _deep_panel(self) -> QFrame:
        self._deep_box = QFrame()
        self._deep_box.setObjectName("toolsDeepCheckPanel")
        row = WordsFirstLayout(self._deep_box)
        row.setContentsMargins(16, 12, 16, 12)
        words = QWidget()
        words.setObjectName("toolsDeepCheckWords")
        column = QVBoxLayout(words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self._deep_title = _label("", "toolsFindingWhat", wrap=True)
        column.addWidget(self._deep_title)
        self._deep_text = _label("", "toolsFindingName", wrap=True)
        column.addWidget(self._deep_text)
        row.addWidget(words)
        buttons, button_row = button_box()
        row.addWidget(buttons)
        self._deep_button = action_button("toolsDeepCheckNow", m.TOOLS_CHECK_NOW())
        self._deep_button.setAccessibleName(m.TOOLS_CHECK_DEEP_START())
        self._deep_button.clicked.connect(self._start_due_check)
        self._deep_button.hide()
        button_row.addWidget(self._deep_button)
        settings = action_button("toolsDeepSettings", m.CHECKUP_DEEP_SETTINGS(), "quiet")
        settings.clicked.connect(
            lambda: self._open_deep_settings() if self._open_deep_settings else None
        )
        button_row.addWidget(settings)
        settings.setVisible(self._open_deep_settings is not None)
        if self._job is None:
            self._deep_box.hide()
        return self._deep_box

    # Starting --------------------------------------------------------------------------------

    def check_again(self) -> None:
        """Run the check-up (a paused one asks Continue or Start over); without a job, read the
        saved results again."""

        if self._job is None:
            self._refresh_results()
        elif not self._asked_to_write(self.check_again):
            self._job.start_or_continue(self)

    def check_changes(self) -> None:
        """Check outstanding or outdated results. The normal quick check reuses saved ranges."""
        job = self._job
        if job is None or job.can_continue or not self._audits:
            self.check_again()
            return
        if self._asked_to_write(self.check_changes):
            return
        pending = [
            key
            for key in CHECKUP_TOOLS
            if key in self._covering or key in self._audits
            if key not in self._audits or not _fresh_and_clear(*self._audits[key])
        ]
        job.start(checks=pending or None)

    def set_deep_due(self, scheduled_for: datetime | None) -> None:
        self._deep_due = scheduled_for
        self._show_deep()

    def set_deep_facts(self, facts: DeepCheckFacts) -> None:
        """The deep check's weekly time and when it last ended."""

        self._deep = facts
        self._show_deep()

    def _show_deep(self) -> None:
        if not self._built:
            return
        due = self._deep_due is not None
        self._deep_button.setVisible(due)
        if due:
            title = m.CHECKUP_DEEP_DUE()
        elif self._deep.schedule == "off":
            title = m.CHECKUP_DEEP_TITLE()
        else:
            title = m.CHECKUP_DEEP_AT(time=schedule_clock(self._deep.schedule))
        self._deep_title.setText(title)
        text = m.CHECKUP_DEEP_WHAT()
        if self._deep.finished_at is not None:
            text += " " + m.CHECKUP_DEEP_LAST(when=moment_words(self._deep.finished_at))
        self._deep_text.setText(text)

    def _cancel_checkup(self) -> None:
        job = self._job
        if job is None:
            return
        from beatneat.ui.job_choices import confirm_run_cancel

        if confirm_run_cancel(self, m.TOOLS_CHECK_TITLE(), job.run, unit=job.job.unit):
            job.cancel()

    def _deep_check_blocker(self) -> str:
        job = self._job
        if job is None:
            return ""
        if job.can_continue and not job.active:
            return m.TOOLS_CHECK_BLOCKED()
        return job.start_blocker

    def _start_due_check(self) -> None:
        if report_blocker(self._deep_check_blocker(), self._status.setText):
            return
        if self._deep_due is not None and self._job is not None:
            self._job.start(deep_due=self._deep_due)

    def _ask_deep(self) -> None:
        job = self._job
        if job is None:
            return
        blocker = self._deep_check_blocker()
        if blocker:
            if self._built:
                report_blocker(blocker, self._status.setText)
            return
        if self._asked_to_write(self._ask_deep):
            return
        # The check-up may have started while the question was open: start() then does nothing.
        if self.ask_deep_check(self):
            job.start(deep=True)

    def _ask_with_numbers(self, parent: QWidget | None) -> bool:
        """The question, with what a deep check would read now counted off the window's thread."""

        job = self._job
        if job is None:
            return False
        dialog = DeepCheckDialog(parent, server=self._server_writes())
        counted = self._planner.succeeded.connect(lambda _phase, plan: dialog.show_plan(plan))
        failed = self._planner.failed.connect(lambda _phase, _why: dialog.show_no_count())
        # A question closed before it was counted leaves its count to the next one.
        self._planner.start("deep check", lambda _progress: job.deep_plan())
        try:
            return accepted(dialog)
        finally:
            self._planner.succeeded.disconnect(counted)
            self._planner.failed.disconnect(failed)
            dialog.deleteLater()

    # Writing ---------------------------------------------------------------------------------

    def _read_only_reason(self, retry: Callable[[], None]) -> str | None:
        if self._write_blocker is None:
            return None
        return self._write_blocker(m.CHECKUP_WRITE_ACTION(), retry)

    def _asked_to_write(self, retry: Callable[[], None]) -> bool:
        """A check-up saves what it finds. Where nothing can write, the click asks to switch this
        window to writing, and ``retry`` runs once it does."""

        reason = self._read_only_reason(retry)
        if reason is None:
            return False
        if self._built:
            self._status.setText(str(reason))
            self._status.show()
        ask_at_click(reason)
        return True

    def refresh_write_access(self) -> None:
        """Say so when this window only reads; the background server then runs the check-up when
        it writes. It asks nothing."""

        if not self._built:
            return
        reason = self._read_only_reason(self.refresh_write_access)
        by_server = reason is None and self._server_writes()
        if by_server:
            self.notice.set_reason(m.CHECKUP_READ_ONLY(), can_switch=False)
        else:
            can_switch = getattr(reason, "ask", None) is not None
            self.notice.set_reason(reason, can_switch=can_switch)
            if can_switch and self._job is not None:
                self.notice.note.setText(m.CHECKUP_NEEDS_WRITING())
                spoken = f"{self.notice.title.text()} {self.notice.note.text()}"
                self.notice.setAccessibleName(spoken)
        if self._job is not None:
            words = m.CHECKUP_ASK_SERVER if by_server else m.TOOLS_CHECK_AGAIN
            self._refresh.setText(words())

    def _ask_for_writing(self) -> None:
        ask_at_click(self._read_only_reason(self.refresh_write_access))
        self.refresh_write_access()

    # Progress --------------------------------------------------------------------------------

    def set_reading(self, reading: bool) -> None:
        self._reading = reading
        self._show_job()

    def read_failed(self) -> None:
        """The saved results could not be read; the last good list stays, with its time."""

        self._failed = True
        if self._built:
            self._show_trouble()
            self._clear_banner.hide()
        self.changed.emit()

    def _show_trouble(self) -> None:
        parts = [m.CHECKUP_UNREADABLE_NOTE()]
        if self._latest is not None:
            parts.append(m.CHECKUP_STILL(when=moment_words(self._latest)))
        self._trouble.set_words(m.CHECKUP_UNREADABLE(), " ".join(parts))
        self._trouble.show()
        if not self._audits:
            self._status.setText("")

    def progress_words(self) -> str:
        """The running or paused check-up in a few words, "" while none is."""

        job = self._job
        if job is None or not (job.active or job.can_continue):
            return ""
        paused = job.can_continue and not job.active
        if (job.run.get("arguments") or {}).get("deep") is True:
            return m.CHECKUP_DEEP_PAUSED() if paused else m.CHECKUP_DEEP_CHECKING()
        progress = job.run.get("progress") or {}
        total = progress.get("total")
        if not isinstance(total, int) or total <= 0:
            return m.CHECKUP_STARTING()
        done = min(total, int(progress.get("done") or 0))
        words = m.CHECKUP_PAUSED if paused else m.CHECKUP_CHECKING
        return words(done=done, total=total)

    @property
    def start_blocker(self) -> str:
        """Why the check-up can't start now ("" when it can)."""

        if self._job is None:
            return ""
        read_wait = waits_for(m.TOOLS_CHECK_WAITING()) if self._reading else ""
        return read_wait or self._job.start_blocker

    @Slot()
    def _show_job(self) -> None:
        job = self._job
        if not self.progress_words():
            self._displayed = self._current
        if not self._built:
            self.changed.emit()
            return
        self._clear_banner.setVisible(self.all_good)
        if job is None:
            self._refresh.setEnabled(not self._reading)
            self.changed.emit()
            return
        # Check again can resume a paused check-up.
        blocker = self.start_blocker
        set_action_blocker(self._refresh, blocker)
        set_action_blocker(self._first_button, blocker)
        read_wait = waits_for(m.TOOLS_CHECK_WAITING()) if self._reading else ""
        for button in (self._deep_button, self._deep_ask_button):
            set_action_blocker(button, read_wait or self._deep_check_blocker())
        words = self.progress_words()
        self._job_bar.setVisible(bool(words))
        self._stopped.setVisible(bool(job.error))
        if job.error:
            self._stopped.set_words(job.error)
        deep = (job.run.get("arguments") or {}).get("deep") is True
        self._job_line.setText(words)
        progress = job.job.progress
        total = progress.total or 0
        set_counted_progress(
            self._job_progress, progress.done if progress.started else 0, total, live=job.active
        )
        running = job.active and progress.started and progress.done < total
        self._job_left.setText(eta_words(progress.eta_seconds(), None) or "" if running else "")
        # The deep check names the stage it is in and how far it is.
        detail = str((job.run.get("progress") or {}).get("message") or "") if deep else ""
        self._job_detail.setText(detail)
        controls = job.run.get("controls") or {}
        for button, control in zip(self._job_buttons, ("pause", "resume", "cancel"), strict=True):
            button.setVisible(bool(controls.get(control)))
            button.setEnabled(not job.command_pending)
        self._show_first()
        self.changed.emit()

    # Results ---------------------------------------------------------------------------------

    @property
    def findings(self) -> ToolFindings:
        """The landing card, Need you, the row badges and Home all use these lines."""
        result = self._displayed
        if result.clear and (
            self._failed
            or self._reading
            or self._refit is not None
            or self.progress_words()
            or (self._job and self._job.error)
        ):
            return replace(result, clear=False)
        return result

    def set_duplicates(self, groups: int | None) -> None:
        """Open groups only. Past removals are history."""
        if groups != self._duplicates:
            self._duplicates = groups
            self._update_queues()

    def set_approvals(self, waiting: int | None) -> None:
        if waiting != self._approvals:
            self._approvals = waiting
            self._update_queues()

    def _update_queues(self) -> None:
        self._project()
        if self._built:
            self._show_overview(datetime.now(UTC))
        self.changed.emit()

    def _project(self) -> None:
        self._current = desktop_findings(
            self._states,
            plex_enabled=self._plex,
            tool_enabled=self._tool_enabled,
            overview=self._overview,
            duplicates=self._duplicates,
            approvals=self._approvals,
        )
        self._displayed = (
            self._current.during(self._displayed) if self.progress_words() else self._current
        )

    @property
    def needs(self) -> int:
        """How many rows the list has: the findings and the refit suggestion."""

        return len(self._findings) + int(self._refit is not None)

    @property
    def unreadable(self) -> bool:
        """Whether the saved results could not be read last time."""

        return self._failed

    @property
    def found_tools(self) -> int:
        return len(self._findings)

    @property
    def tracks(self) -> int | None:
        """How many tracks the Library has (None: not read yet)."""

        return self._tracks

    @property
    def checked_tracks(self) -> int | None:
        """Only a completed library check has a saved scope at the time of the run."""
        run = self._overview
        return run.scope_tracks if run is not None and run.finished_at is not None else None

    @property
    def last_checked(self) -> datetime | None:
        overview = self._overview
        if overview is not None and overview.finished_at is not None:
            return overview.finished_at
        return self._latest

    @property
    def coverage(self) -> tuple[int, int]:
        """0.9.9: of how many tools the last check covered the whole Library as it is now and
        found nothing, and how many tools check the whole Library."""

        return len(self._covered), len(self._covering)

    @property
    def all_good(self) -> bool:
        """Whether nothing needs the person, and that is known: every tool checked the whole
        Library, nothing changed since, and no track is without a cover."""

        return self.findings.clear

    @property
    def files_changed(self) -> int:
        """Files changed after the last whole check-up (0 when that is not known)."""

        return 0 if self._overview is None else self._overview.files_changed or 0

    def show_results(
        self,
        states: Mapping[str, ToolState],
        *,
        plex_enabled: bool,
        overview: CheckupRunOverview | None = None,
    ) -> None:
        self._failed = False
        self.has_results = True
        self._overview = overview
        cover = states.get("cover_facts")
        self._tracks = (
            cover.scope_tracks
            if cover is not None and cover.scope_tracks is not None
            else (None if overview is None else overview.scope_tracks)
        )
        self._states = dict(states)
        self._plex = plex_enabled
        self._project()
        self._audits = audited = dict(self._current.audits)
        self._covering = self._current.covering
        self._covered = self._current.covered
        self._latest = max((audit.at for audit, _stale in audited.values()), default=None)
        self._findings = tuple(
            sorted(
                ((key, audit, stale) for key, (audit, stale) in audited.items() if audit.attention),
                key=lambda item: (
                    -item[1].found,
                    -(item[1].not_checked if item[1].unread else item[1].unsolved),
                    TOOLS_BY_KEY[item[0]].name.casefold(),
                ),
            )
        )
        self._covers = states.get("cover_only")
        if self._built:
            self._show_findings()
        self.changed.emit()

    def _show_findings(self) -> None:
        """The list and everything under it, from the results read last."""

        now = datetime.now(UTC)
        self._trouble.hide()
        findings = self._findings
        for key in self._cards.keys() - {key for key, _, _ in findings}:
            card = self._cards.pop(key)
            self._rows.removeWidget(card)
            card.hide()
            card.deleteLater()
        for key, audit, stale in findings:
            if key not in self._cards:
                self._cards[key] = _ToolRow(key, self._review)
            checks = self._checks_on_opening(key)
            self._cards[key].show_audit(audit, now, stale=stale, checks=checks)
        self._place_rows()
        self._show_covers(self._covers)
        self._show_quiet_tools(self._audits, self._plex)
        self._show_overview(now)
        self._show_first()

    def show_refit(self, suggestion: Mapping[str, Any] | None) -> None:
        """The accuracy report's standing refit suggestion (None: none), first in the list."""

        if suggestion is not None and self._open_refit is None:
            suggestion = None
        if suggestion == self._refit:
            return
        self._refit = None if suggestion is None else dict(suggestion)
        if self._built:
            self._show_refit_row()
            self._place_rows()
            self._show_overview(datetime.now(UTC))
        self.changed.emit()

    def _show_refit_row(self) -> None:
        suggestion = self._refit
        if suggestion is None:
            if self.refit_card is not None:
                self._rows.removeWidget(self.refit_card)
                self.refit_card.hide()
                self.refit_card.deleteLater()
                self.refit_card = None
        else:
            if self.refit_card is None and self._open_refit is not None:
                self.refit_card = _RefitRow(self._open_refit)
            if self.refit_card is not None:
                self.refit_card.show_suggestion(suggestion, datetime.now(UTC))

    def _show_the_rest(self) -> None:
        hidden = self._visible_rows()[MAX_ROWS:]
        self._show_all = True
        self._place_rows()
        if hidden:
            hidden[0].button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _visible_rows(self) -> list[_FindingRow]:
        """The rows, largest number first; those that wait behind "Show N more" stand last."""

        first: list[_FindingRow] = [] if self.refit_card is None else [self.refit_card]
        rows = [*first, *(self._cards[key] for key, _, _ in self._findings)]
        if self._show_all or len(rows) <= MAX_ROWS:
            return rows
        others = [row for row in rows if row.key not in _ALWAYS_SHOWN]
        waiting = others[MAX_ROWS - (len(rows) - len(others)) :]
        return [*(row for row in rows if row not in waiting), *waiting]

    def _place_rows(self) -> None:
        rows = self._visible_rows()
        limit = len(rows) if self._show_all else MAX_ROWS
        for index, row in enumerate(rows):
            if self._rows.indexOf(row) != index + 1:
                self._rows.removeWidget(row)
                self._rows.insertWidget(index + 1, row)
            row.setProperty("last", index == min(limit, len(rows)) - 1)
            row.setVisible(index < limit)
        left = len(rows) - limit
        self._more.setVisible(left > 0)
        if left > 0:
            self._more.setText(m.CHECKUP_MORE(n=left))
        self._heading.setText(m.CHECKUP_NEEDS_YOU(count=len(rows)))
        self._heading.setVisible(bool(rows))
        self._list.setVisible(bool(rows))
        self._narrow = None
        self._arrange()

    def _show_covers(self, covers: ToolState | None) -> None:
        # A track count from the same inventory read, not another audit or an addition to the
        # small-cover count. A track with unread tags is not a finding.
        missing = covers.missing_covers or 0 if covers else 0
        unknown = covers.unknown_covers if covers else 0
        unread = m.CHECKUP_UNREAD(n=unknown) if unknown else ""
        if missing:
            self._missing.set_words(
                m.CHECKUP_NO_COVER(n=missing),
                " ".join(part for part in (unread, m.CHECKUP_COVER_STEPS()) if part),
            )
            self._show_missing.setText(m.CHECKUP_SHOW_IN_LIBRARY(n=missing))
        elif unknown:
            self._missing.set_words(unread)
        self._show_missing.setVisible(bool(missing))
        self._missing.setVisible(bool(missing or unknown))

    def _show_quiet_tools(
        self, audited: Mapping[str, tuple[ToolAuditRecord, bool]], plex_enabled: bool
    ) -> None:
        clear = tuple(
            sorted(
                (
                    _check_name(key)
                    for key, (audit, stale) in audited.items()
                    if _fresh_and_clear(audit, stale)
                ),
                key=str.casefold,
            )
        )
        if clear != self._all_clear:
            self._all_clear = clear
            badge = RowBadge("applied", m.TOOLS_CHECK_CLEAR(count=len(clear)))
            self._clear_row.show_line(badge if clear else None, ", ".join(clear))
        quiet = sorted(
            (key for key, (audit, _stale) in audited.items() if not audit.attention),
            key=lambda key: _check_name(key).casefold(),
        )
        waits = tuple(
            (key, audited[key][0].never)
            for key in quiet
            if audited[key][0].never and not audited[key][1]
        )
        if waits != self._first_waits:
            self._first_waits = waits
            self._first_waits_row.show_line(
                RowBadge("hint", m.CHECKUP_NEVER(count=len(waits))) if waits else None,
                m.CHECKUP_NEVER_NOTE(),
                [self._again_button(key, open_words(0, 0, never)) for key, never in waits],
            )
        old = tuple(key for key in quiet if audited[key][1])
        if old != self._old_clear:
            self._old_clear = old
            self._old_row.show_line(
                RowBadge("hint", m.CHECKUP_OLD_CLEAR(count=len(old))) if old else None,
                m.CHECKUP_OLD_CLEAR_NOTE(),
                [self._again_button(key) for key in old],
            )
        outside = self._excluded_tools(audited, plex_enabled) if audited else ()
        if outside != self._outside:
            self._outside = outside
            count = sum(len(names) for names in outside)
            words = (m.CHECKUP_MEASURE, m.CHECKUP_NOT_YET, m.CHECKUP_OFF)
            text = " ".join(
                message(tools=", ".join(names))
                for message, names in zip(words, outside, strict=False)
                if names
            )
            if not count:
                self._outside_row.show_line(None, "")
                return
            back = action_button("toolsOpenList", m.CHECKUP_OPEN_TOOLS(), "quiet")
            back.clicked.connect(self.back_requested)
            self._outside_row.show_line(
                RowBadge("hint", m.CHECKUP_NOT_HERE(count=count)), text, [back]
            )

    def _again_button(self, key: str, fact: str = "") -> QPushButton:
        name = _check_name(key)
        button = action_button(f"toolsAgain_{key}", f"{name} · {fact}" if fact else name, "quiet")
        says = m.CHECKUP_AGAIN_NAME if self._checks_on_opening(key) else m.TOOLS_HUB_OPEN_TOOL
        opens = says(name=name)
        button.setAccessibleName(f"{opens}. {fact}" if fact else opens)
        button.setToolTip(opens)
        button.clicked.connect(lambda: self._review(key))
        return button

    def _excluded_tools(
        self, audited: Mapping[str, object], plex_enabled: bool
    ) -> tuple[tuple[str, ...], ...]:
        """The tools without a result here: those that measure audio, those with no saved check
        yet and those that are turned off."""

        measure: list[str] = []
        waiting: list[str] = []
        off: list[str] = []
        for key in dict.fromkeys((*CHECKUP_TOOLS, *_MEASUREMENT_TOOLS)):
            if key in audited or key not in TOOLS_BY_KEY:
                continue
            entry = TOOLS_BY_KEY[key]
            if (entry.requires_plex and not plex_enabled) or not self._tool_enabled(key):
                off.append(_check_name(key))
            elif key in (*_MEASUREMENT_TOOLS, "decode_verify"):
                measure.append(_check_name(key))
            else:
                waiting.append(_check_name(key))
        return tuple(measure), tuple(waiting), tuple(off)

    def _show_overview(self, now: datetime) -> None:
        overview = self._overview
        finished = None if overview is None else overview.finished_at
        if overview is not None and finished is not None:
            self._status.setText(
                " · ".join(
                    (
                        m.CHECKUP_CHECKED(when=moment_words(finished, now)),
                        m.CHECKUP_TRACKS(n=overview.scope_tracks),
                        m.CHECKUP_NOTHING_WRITTEN(),
                    )
                )
            )
        elif self._latest is not None:
            self._status.setText(
                m.TOOLS_CHECK_SAVED(n=len(self._audits), when=ago(self._latest, now))
            )
        else:
            self._status.setText("")
        self._status.setVisible(bool(self._status.text()))
        changed = self.files_changed
        self._changed.setVisible(bool(changed))
        if changed and overview is not None:
            note = m.CHECKUP_OUTDATED_NOTE()
            if overview.elapsed_seconds:
                note += " " + m.CHECKUP_TOOK(time=_took(overview.elapsed_seconds))
            self._changed.set_words(m.CHECKUP_CHANGED(n=changed), note)
        # "Nothing needs you" only while that is known. Else, with nothing found, how far the
        # checks got.
        good = self.all_good
        self._clear_banner.setVisible(good)
        if good and overview is not None and finished is not None:
            note = m.CHECKUP_ALL_GOOD_NOTE(
                checks=overview.checks,
                tracks=overview.scope_tracks,
                when=moment_words(finished, now),
            )
            self._clear_banner.set_words(m.CHECKUP_ALL_GOOD(), note)
        missing = 0 if self._covers is None else self._covers.missing_covers
        partly = bool(self._audits) and not (good or self.needs or missing)
        self._so_far.setVisible(partly)
        if partly:
            clear, tools = self.coverage
            self._so_far.set_words(
                m.CHECKUP_SO_FAR(), m.CHECKUP_SO_FAR_NOTE(checked=clear, total=tools)
            )

    def _show_first(self) -> None:
        """Before any result, and while the Library has no track: what the check-up does, and its
        button."""

        finished = self._overview is not None and self._overview.finished_at is not None
        first = self._overview is not None and not self._audits and not (finished and self._tracks)
        busy = bool(self.progress_words())
        self._empty.setVisible(first and not busy)
        self._refresh.setVisible(not first or busy)
        if not first:
            return
        tracks = self._tracks or 0
        self._empty_words.setText(m.CHECKUP_FIRST(n=tracks) if tracks else m.TOOLS_CHECK_EMPTY())
        self._first_button.setVisible(bool(tracks))
        self._by_itself.setVisible(bool(tracks) and self._automatic())

    # Columns ---------------------------------------------------------------------------------

    def _arrange(self) -> None:
        """Give the columns their widths; without room for the time it joins the tool's name."""

        if not self._built:
            return
        narrow = self.width() < self.WIDE_LETTERS * self.fontMetrics().averageCharWidth()
        if narrow == self._narrow:
            return
        self._narrow = narrow
        rows = self._visible_rows()
        found = max((row.count.sizeHint().width() for row in rows), default=0)
        when = max((row.when_width() for row in rows), default=0)
        action = max((row.button.sizeHint().width() for row in rows), default=0)
        found = max(found, _text_width(self._found_name))
        when = max(when, _text_width(self._when_name))
        for row in rows:
            row.set_columns(found, when, action, narrow=narrow)
        self._found_name.setMinimumWidth(found)
        self._when_name.setMinimumWidth(when)
        self._when_name.setVisible(not narrow)
        self._action_name.setMinimumWidth(action)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()


def _text_width(label: QLabel) -> int:
    font: QFont = label.font()
    return QFontMetrics(font).horizontalAdvance(label.text()) + 4


__all__ = [
    "MAX_ROWS",
    "REFIT_FINDING",
    "DeepCheckDialog",
    "LibraryCheckup",
    "deep_check_lines",
    "deep_check_time",
    "schedule_clock",
]

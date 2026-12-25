"""A tool's running step: its progress, Pause, Continue and Cancel, and the job behind them.

0.9.9: moved out of ``tool_run.py`` (which still offers every name). The redesigned pages use
``CheckSummary`` (what the last check found, and Check), ``RunLine`` (the running step) and
``OutcomeCard`` (how it ended).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Literal

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_date, viewing_draft
from beatneat.ui import review_messages as labels
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.window_jobs import WindowJob
from beatneat.ui.wrapping_row import WrappingRowLayout

Tone = Literal["neutral", "ok", "danger"]


def ago(moment: datetime | None, now: datetime | None = None) -> str:
    """'just now', '2 min ago', '3 h ago', '4 days ago', '2 weeks ago'."""

    if moment is None:
        return ""
    current = now or datetime.now(UTC)
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    seconds = max(0, int((current - aware).total_seconds()))
    if seconds < 60:
        return labels.TOOL_RUN_NOW()
    if seconds < 3600:
        return labels.TOOL_RUN_MINUTES(minutes=seconds // 60)
    if seconds < 86400:
        return labels.TOOL_RUN_HOURS(hours=seconds // 3600)
    days = seconds // 86400
    if days < 14:
        return labels.TOOL_RUN_DAYS(n=days)
    weeks = days // 7
    if weeks < 9:
        return labels.TOOL_RUN_WEEKS(n=weeks)
    if viewing_draft():
        return display_date(aware.astimezone().date())
    return aware.astimezone().strftime("%Y-%m-%d")


class ToolRunJob(WindowJob[QObject]):
    """The strip controls for a job whose worker exits at a Pause boundary.

    0.8.61: Pause, Continue and Cancel; the page keeps its own state. Cancel here has asked
    already (the shared bar asks), so ``on_cancel`` cancels without asking again."""

    def pause(self) -> bool:
        if not self.can_pause() or self.on_pause is None:
            return False
        self.on_pause()
        return True

    def can_stop(self) -> bool:
        return self.can_pause()

    def stop(self) -> bool:
        return self.pause()

    def can_cancel(self) -> bool:
        if not self.controls.stop or self.on_cancel is None or self.state == "cancelling":
            return False
        return bool(self.busy is not None and self.busy()) or self.can_continue()

    def cancel(self) -> bool:
        if not self.can_cancel() or self.on_cancel is None:
            return False
        self.on_cancel()
        return True

    def can_continue(self) -> bool:
        return self.continue_ready is not None and self.continue_ready()

    def continue_(self) -> bool:
        return self.can_continue() and self.on_continue is not None and self.on_continue()


class ToolRunSummary(QHBoxLayout):
    """What the last audit found, when it ran, and Read more results."""

    def __init__(self) -> None:
        super().__init__()
        self.setSpacing(12)
        self.headline_label = QLabel()
        self.headline_label.setObjectName("toolRunHeadline")
        self.headline_label.setProperty("typeStyle", "bodyStrong")
        self.addWidget(self.headline_label)
        self.note_label = QLabel()
        self.note_label.setObjectName("toolRunNote")
        self.note_label.setProperty("typeStyle", "caption")
        self.note_label.setWordWrap(True)
        self.addWidget(self.note_label, 1)
        self.load_more_button = QPushButton(labels.TOOL_RUN_MORE_RESULTS())
        self.load_more_button.setObjectName("toolRunLoadMoreButton")
        self.load_more_button.setProperty("actionIcon", "none")
        self.load_more_button.setToolTip(labels.TOOL_RUN_MORE_RESULTS_TIP())
        self.load_more_button.hide()
        self.addWidget(self.load_more_button)


class ToolRunProgress(QWidget):
    """The running step's bar and words, with Pause, Continue and Cancel."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolRunProgressBox")
        row = QHBoxLayout(self)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("toolRunProgress")
        self.progress_bar.setAccessibleName(labels.TOOL_RUN_PROGRESS())
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(8)
        row.addWidget(self.progress_bar, 1)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("toolRunProgressText")
        self.progress_label.setProperty("typeStyle", "caption")
        row.addWidget(self.progress_label, 2)
        self.pause_button = QPushButton(labels.TOOL_RUN_PAUSE())
        self.pause_button.setObjectName("toolRunPauseButton")
        self.pause_button.setProperty("actionIcon", "none")
        self.pause_button.setToolTip(labels.TOOL_RUN_PAUSE_TIP())
        row.addWidget(self.pause_button)
        self.continue_button = QPushButton(labels.TOOL_RUN_CONTINUE())
        self.continue_button.setObjectName("toolRunContinueButton")
        self.continue_button.setProperty("actionIcon", "none")
        self.continue_button.setToolTip(labels.TOOL_RUN_CONTINUE_TIP())
        self.continue_button.hide()
        row.addWidget(self.continue_button)
        # 0.8.61: Pause, Continue and Cancel (no Stop); Cancel asks first.
        self.cancel_button = QPushButton(labels.TOOL_RUN_CANCEL())
        self.cancel_button.setObjectName("toolRunCancelButton")
        self.cancel_button.setProperty("actionIcon", "none")
        self.cancel_button.setAccessibleName(labels.TOOL_RUN_CANCEL_JOB())
        self.cancel_button.setToolTip(labels.TOOL_RUN_CANCEL_TIP())
        row.addWidget(self.cancel_button)
        self.hide()


def _button(name: str, text: str, tip: str = "", *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    if kind:
        button.setProperty("kind", kind)
    button.setProperty("actionIcon", "none")
    button.setAccessibleName(text)
    if tip:
        button.setToolTip(tip)
    return button


def _label(name: str, *, wrap: bool = True) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


class CheckSummary(QFrame):
    """What the last check found and when, or what a first check would do, with Check."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageSummary")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(0)
        self.headline_label = _label("toolPageHeadline")
        words.addWidget(self.headline_label)
        self.note_label = _label("toolPageNote")
        words.addWidget(self.note_label)
        # Stands in for the note when the list no longer fits what the page shows.
        self.stale_label = _label("toolPageStale")
        self.stale_label.hide()
        words.addWidget(self.stale_label)
        row.addLayout(words, 1)
        # Lists only what the check left open, and all results again.
        self.open_button = _button("toolPageOpenButton", labels.TOOL_PAGE_OPEN_SHOW())
        self.open_button.hide()
        row.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.load_more_button = _button(
            "toolPageLoadMoreButton",
            labels.TOOL_RUN_MORE_RESULTS(),
            labels.TOOL_RUN_MORE_RESULTS_TIP(),
        )
        self.load_more_button.hide()
        row.addWidget(self.load_more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.check_button = _button("toolPageCheckButton", labels.TOOL_PAGE_CHECK(), kind="primary")
        row.addWidget(self.check_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_stale(self, reason: str) -> None:
        """Say why the results are out of date ("": they are not)."""

        self.stale_label.setText(reason)
        self.stale_label.setVisible(bool(reason))
        self.note_label.setVisible(not reason)


class RunLine(QFrame):
    """The running step where its results will stand: words, bar, Pause, Continue and Cancel.
    It is amber while the step changes something, so a look is enough."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageRunLine")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(6)
        line = WrappingRowLayout()
        line.setSpacing(8)
        self.title_label = _label("toolPageRunTitle", wrap=False)
        line.addWidget(self.title_label)
        line.addStretch()
        self.pause_button = _button(
            "toolPagePauseButton", labels.TOOL_RUN_PAUSE(), labels.TOOL_PAGE_PAUSE_TIP()
        )
        line.addWidget(self.pause_button)
        self.continue_button = _button(
            "toolPageContinueButton",
            labels.TOOL_RUN_CONTINUE(),
            labels.TOOL_PAGE_CONTINUE_TIP(),
            kind="primary",
        )
        self.continue_button.hide()
        line.addWidget(self.continue_button)
        self.cancel_button = _button(
            "toolPageCancelButton", labels.TOOL_RUN_CANCEL(), labels.TOOL_PAGE_CANCEL_TIP()
        )
        self.cancel_button.setAccessibleName(labels.TOOL_RUN_CANCEL_JOB())
        line.addWidget(self.cancel_button)
        column.addLayout(line)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("toolPageProgress")
        self.progress_bar.setAccessibleName(labels.TOOL_RUN_PROGRESS())
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(8)
        column.addWidget(self.progress_bar)
        self.progress_label = _label("toolPageProgressText")
        column.addWidget(self.progress_label)
        self.note_label = _label("toolPageRunNote")
        column.addWidget(self.note_label)
        self.hide()

    def set_step(self, title: str, note: str, *, writes: bool) -> None:
        """Name the running step; ``writes`` draws it in amber."""

        self.title_label.setText(title)
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))
        if self.property("writes") != writes:
            for widget in (self, self.progress_bar):
                widget.setProperty("writes", writes)
                restyle(widget)


class _MessageLabel(QLabel):
    """The card's message. It keeps the width of a few words: the buttons beside it wrap
    before that (at 800 pixels two of them left it a column of one word)."""

    LETTERS = 34

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageMessage")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

    def keep_room(self) -> None:
        self.ensurePolished()
        metrics = self.fontMetrics()
        whole = metrics.horizontalAdvance(self.text()) + 2
        self.setMinimumWidth(min(whole, self.LETTERS * metrics.averageCharWidth()))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.keep_room()  # another Text size


class OutcomeCard(QFrame):
    """How a step ended, in a card with a mark and words: done, failed or cancelled. It can
    lead on ("Open Duplicate albums") and shows what each step did when asked."""

    log_toggled = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageOutcome")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tone: Tone = "neutral"
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.mark = QLabel()
        self.mark.setObjectName("toolPageOutcomeMark")
        self.mark.setFixedSize(20, 20)
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        self.message_label = _MessageLabel()
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.message_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self._actions = QWidget()
        self._actions.setObjectName("toolPageOutcomeActions")
        self._action_row = WrappingRowLayout(self._actions)
        self._action_row.setContentsMargins(0, 0, 0, 0)
        self._action_row.setSpacing(8)
        self.buttons: list[QPushButton] = []
        row.addWidget(self._actions, 0, Qt.AlignmentFlag.AlignVCenter)
        self.log_button = _button("toolPageLogButton", labels.TOOL_PAGE_LOG(), kind="quiet")
        self.log_button.setCheckable(True)
        self.log_button.toggled.connect(self._toggle_log)
        self.log_button.hide()
        self._action_row.addWidget(self.log_button)
        self.close_button = _button("toolPageDismissButton", labels.TOOL_PAGE_CLOSE(), kind="quiet")
        self.close_button.clicked.connect(self.hide)
        self._action_row.addWidget(self.close_button)
        self._mark("neutral")
        self.hide()

    def show_outcome(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        """Say how it ended (no text hides the card); ``actions`` are (words, what it does)."""

        self.message_label.setText(text)
        self.message_label.keep_room()
        self.setAccessibleName(text)
        if tone != self.tone:
            self._mark(tone)
        for button in self.buttons:
            self._action_row.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.buttons = []
        for words, run in actions:
            button = _button("toolPageNextButton", words)
            button.clicked.connect(lambda _checked=False, go=run: go())
            self.buttons.append(button)
        # The way on comes first, for the eye and for Tab; the last two stay at the end.
        before: QWidget = self
        for button in (*self.buttons, self.log_button, self.close_button):
            self._action_row.removeWidget(button)
            self._action_row.addWidget(button)
            QWidget.setTabOrder(before, button)
            before = button
        self.setVisible(bool(text))

    def set_tone(self, tone: Tone) -> None:
        """What followed changes how the same words are meant: the card is not green any more."""

        if tone != self.tone:
            self._mark(tone)

    def set_log(self, available: bool) -> None:
        """Offer "Show each step" while there is something to show."""

        self.log_button.setVisible(available)
        if not available:
            self.log_button.setChecked(False)

    def _toggle_log(self, shown: bool) -> None:
        text = labels.TOOL_PAGE_LOG_HIDE() if shown else labels.TOOL_PAGE_LOG()
        self.log_button.setText(text)
        self.log_button.setAccessibleName(text)
        self.log_toggled.emit(shown)

    def _mark(self, tone: Tone) -> None:
        self.tone = tone
        if tone == "danger":
            set_action_icon(self.mark, "")
            self.mark.setText("!")
        else:
            self.mark.setText("")
            set_action_icon(self.mark, "check" if tone == "ok" else "info", size=14)
        for widget in (self, self.mark, self.message_label):
            widget.setProperty("outcome", tone)
            restyle(widget)


__all__ = [
    "CheckSummary",
    "OutcomeCard",
    "RunLine",
    "Tone",
    "ToolRunJob",
    "ToolRunProgress",
    "ToolRunSummary",
    "ago",
]

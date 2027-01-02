"""The guided tour engine (0.8.4).

A tour is a list of stops (``ui/tour_steps.TOUR_STEPS``), each naming its target by
``objectName``. For each stop the tour asks the window to reveal the target (open its workspace
or tab), rings it in the accent colour and anchors a popover beside it: "Step n of N", a title, one
or two sentences, then Back, Skip tour and Next (Finish on the last stop). The ring and the
popover are plain child widgets of the window, so nothing is dimmed and the rest of the window
stays usable; the ring lets every click through to the control under it.

A stop may need its target staged first (``stage``): the completion-messages stop shows an
example message, because its target is hidden while no message shows. The tour stages a stop
before it reveals the target and releases the staging when the stop ends or the tour closes.

A stop whose target is missing or hidden when the tour reaches it is skipped. The tour remembers
where it stopped (``TourProgressStore``): "Take the tour again" and the next start offer to resume
there, unless "Don't show again" was chosen (Help still starts the tour).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import TourProgressRepository, TourProgressState
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.ui.tour_steps import TourStep

POPOVER_WIDTH = 360
_GAP = 12
_MARGIN = 8
_RING_PAD = 4


class TourProgressStore(Protocol):
    """Where the tour's progress lives (per-user interface state)."""

    def load(self) -> TourProgressState: ...

    def save(self, state: TourProgressState) -> None: ...


class MemoryTourProgressStore:
    """Progress kept for this session only."""

    def __init__(self, state: TourProgressState | None = None) -> None:
        self.state = state or TourProgressState()

    def load(self) -> TourProgressState:
        return self.state

    def save(self, state: TourProgressState) -> None:
        self.state = state


class DatabaseTourProgressStore:
    """Progress in the application database (``app_settings`` ``ui-guided-tour-v1``).

    A window that may not write (another process holds the writer lease) keeps the progress for
    this session instead: it is interface state, never worth an error.
    """

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory
        self._unsaved: TourProgressState | None = None

    def load(self) -> TourProgressState:
        if self._unsaved is not None:
            return self._unsaved
        try:
            with self._session_factory() as session:
                return TourProgressRepository(session).load()
        except SQLAlchemyError:
            return TourProgressState()

    def save(self, state: TourProgressState) -> None:
        try:
            with self._session_factory() as session:
                TourProgressRepository(session).save(state)
                session.commit()
        except (WriterLeaseUnavailableError, SQLAlchemyError):
            self._unsaved = state
            return
        self._unsaved = None


def apply_float_shadow(widget: QWidget) -> None:
    """The ``shadow-float`` elevation of a floating widget, in the palette's shadow colour."""

    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(24)
    shadow.setOffset(0, 8)
    colour = QColor(widget.palette().color(QPalette.ColorRole.Shadow))
    colour.setAlpha(115)
    shadow.setColor(colour)
    widget.setGraphicsEffect(shadow)


def _button(text: str, object_name: str, kind: str | None, tool_tip: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    if kind is not None:
        button.setProperty("kind", kind)
    button.setToolTip(tool_tip)
    return button


class TargetRing(QFrame):
    """The accent ring around the current stop's control; every click passes through."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tourTargetRing")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()


class TourStepPopover(QFrame):
    """One stop: the count, a title, the sentences, and Back / Skip tour / Next."""

    back_requested = Signal()
    next_requested = Signal()
    skip_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tourStep")
        self.setFixedWidth(POPOVER_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        self.count = QLabel()
        self.count.setObjectName("tourStepCount")
        layout.addWidget(self.count)
        self.title = QLabel()
        self.title.setObjectName("tourStepTitle")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.body = QLabel()
        self.body.setObjectName("tourStepBody")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.body)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.back_button = _button("Back", "tourBackButton", "quiet", "The previous stop.")
        self.back_button.clicked.connect(self.back_requested)
        actions.addWidget(self.back_button)
        actions.addStretch(1)
        self.skip_button = _button(
            "Skip tour",
            "tourSkipButton",
            "quiet",
            "Close the tour (Esc). Help can resume it where you stopped.",
        )
        self.skip_button.clicked.connect(self.skip_requested)
        actions.addWidget(self.skip_button)
        self.next_button = _button("Next", "tourNextButton", "primary", "The next stop.")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.next_requested)
        actions.addWidget(self.next_button)
        layout.addLayout(actions)
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.skip_requested)
        apply_float_shadow(self)
        self.hide()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            event.accept()
            self.skip_requested.emit()
            return
        super().keyPressEvent(event)

    def show_step(self, step: TourStep, position: int, total: int) -> None:
        self.count.setText(f"Step {position + 1} of {total}")
        self.title.setText(step.title)
        self.body.setText(step.displayed_body())
        self.back_button.setEnabled(position > 0)
        last = position + 1 >= total
        self.next_button.setText("Finish" if last else "Next")
        self.next_button.setToolTip("Finish the tour." if last else "The next stop.")
        self.setAccessibleName(f"Tour step {position + 1} of {total}: {step.title}")
        self.setAccessibleDescription(self.body.text())
        self.adjustSize()


class TourResumeOffer(QFrame):
    """ "Resume the tour?" with Resume, Start over, Not now and Don't show again."""

    resume_requested = Signal()
    start_over_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tourResumeOffer")
        self.setFixedWidth(POPOVER_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        caption = QLabel("Tour")
        caption.setObjectName("tourStepCount")
        layout.addWidget(caption)
        title = QLabel("Resume the tour?")
        title.setObjectName("tourStepTitle")
        layout.addWidget(title)
        self.body = QLabel()
        self.body.setObjectName("tourStepBody")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.body)
        self.dont_show_again = QCheckBox("Don't show again")
        self.dont_show_again.setObjectName("tourDontShowAgainCheckBox")
        self.dont_show_again.setToolTip(
            "Stop offering the tour when BeatNeat starts. To open it later, choose "
            "Help > More > Take the tour again."
        )
        layout.addWidget(self.dont_show_again)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.not_now_button = _button(
            "Not now", "tourNotNowButton", "quiet", "Close this offer; the tour waits in Help."
        )
        self.not_now_button.clicked.connect(self.dismissed)
        actions.addWidget(self.not_now_button)
        actions.addStretch(1)
        self.start_over_button = _button(
            "Start over", "tourStartOverButton", None, "Start the tour from its first stop."
        )
        self.start_over_button.clicked.connect(self.start_over_requested)
        actions.addWidget(self.start_over_button)
        self.resume_button = _button(
            "Resume", "tourResumeButton", "primary", "Continue where you stopped."
        )
        self.resume_button.setDefault(True)
        self.resume_button.clicked.connect(self.resume_requested)
        actions.addWidget(self.resume_button)
        layout.addLayout(actions)
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self.dismissed)
        self.setAccessibleName("Resume the tour?")
        apply_float_shadow(self)
        self.hide()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            event.accept()
            self.dismissed.emit()
            return
        super().keyPressEvent(event)

    def show_offer(self, position: int, total: int, title: str) -> None:
        self.body.setText(f"You stopped at step {position + 1} of {total}: {title}.")
        self.setAccessibleDescription(self.body.text())
        self.adjustSize()


# Prepares a stop's target (the example completion message) and returns what undoes it.
TourStage = Callable[[TourStep], Callable[[], None] | None]


class GuidedTour(QObject):
    """Runs the tour's stops over one window."""

    started = Signal()
    # "finished" or "stopped".
    ended = Signal(str)
    step_shown = Signal(str)

    def __init__(
        self,
        window: QWidget,
        steps: Sequence[TourStep],
        *,
        store: TourProgressStore,
        reveal: Callable[[QWidget], None],
        anchor_name: str = "helpButton",
        stage: TourStage | None = None,
        prepare: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._steps = tuple(steps)
        self._short = False
        self._store = store
        self._reveal = reveal
        self._anchor_name = anchor_name
        self._stage = stage
        # 0.8.x (faster start-up): builds the pages built on first open, so the stops on them
        # find their targets (the window's LazyPages.build_all), before the stops are listed.
        self._prepare = prepare
        # Undoes the current stop's staging (None: nothing staged).
        self._release_stage: Callable[[], None] | None = None
        self._active: tuple[TourStep, ...] = ()
        self._position = -1
        self._target: QWidget | None = None
        self._placing = False
        self._popover: TourStepPopover | None = None
        self._ring: TargetRing | None = None
        self._offer: TourResumeOffer | None = None
        # 0.8.37 (part UX): the window is watched only while a stop or the offer shows (its
        # events reached this filter all the time: thousands of calls into Python at start-up).
        self._watching_window = False

    # -- state --------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._position >= 0

    @property
    def position(self) -> int:
        """The current stop's index among the stops shown (-1: not running)."""

        return self._position

    @property
    def total(self) -> int:
        return len(self._active)

    @property
    def current_step(self) -> TourStep | None:
        return self._active[self._position] if self.running else None

    @property
    def popover(self) -> TourStepPopover:
        if self._popover is None:
            self._popover = TourStepPopover(self._window)
            self._popover.back_requested.connect(self.back)
            self._popover.next_requested.connect(self.next)
            self._popover.skip_requested.connect(self.skip)
        return self._popover

    @property
    def ring(self) -> TargetRing:
        if self._ring is None:
            self._ring = TargetRing(self._window)
        return self._ring

    @property
    def offer(self) -> TourResumeOffer:
        if self._offer is None:
            self._offer = TourResumeOffer(self._window)
            self._offer.resume_requested.connect(self._resume_from_offer)
            self._offer.start_over_requested.connect(self._start_over_from_offer)
            self._offer.dismissed.connect(self._dismiss_offer)
        return self._offer

    @property
    def offer_visible(self) -> bool:
        return self._offer is not None and not self._offer.isHidden()

    def progress(self) -> TourProgressState:
        return self._store.load()

    # -- entry points -------------------------------------------------------------------------

    def request(self, *, short: bool = False) -> None:
        """The user asked for the tour: offer to resume a stopped one, else start it."""

        state = self._store.load()
        stopped_at = self._resume_position(state)
        if stopped_at > 0:
            self._show_offer(stopped_at)
            return
        self.start(short=short)

    def offer_resume_at_start(self) -> bool:
        """At start: offer to resume a stopped tour unless "Don't show again" was chosen."""

        state = self._store.load()
        if state.dont_show_again or state.status != "stopped":
            return False
        stopped_at = self._resume_position(state)
        if stopped_at < 0:
            return False
        self._show_offer(stopped_at)
        return True

    def start(self, step_key: str | None = None, *, short: bool = False) -> bool:
        """Start at ``step_key`` (default: the first stop); False when no stop can be shown."""

        self._hide_offer()
        if self.running:
            # Started again while it runs (Help, the first-run setup): one tour at a time.
            self._end("stopped")
        self._short = short
        self._active = self._available_steps()
        if not self._active:
            self._position = -1
            return False
        keys = [step.key for step in self._active]
        index = keys.index(step_key) if step_key in keys else 0
        self._position = -1
        if not self._show(index, forward=True):
            return False
        self.started.emit()
        return True

    def next(self) -> None:
        if not self.running:
            return
        if self._position + 1 >= len(self._active):
            self.finish()
            return
        if not self._show(self._position + 1, forward=True):
            self.finish()

    def back(self) -> None:
        if self.running and self._position > 0:
            self._show(self._position - 1, forward=False)

    def skip(self) -> None:
        """Close the tour where it is; it can resume there."""

        step = self.current_step
        if step is None:
            return
        self._save(status="stopped", step=step.key)
        self._end("stopped")

    def finish(self) -> None:
        if not self.running:
            return
        self._save(status="finished", step="")
        self._end("finished")

    # -- stops --------------------------------------------------------------------------------

    def _available_steps(self) -> tuple[TourStep, ...]:
        if self._prepare is not None:
            self._prepare()
        steps = self._steps
        if self._short:
            order = (
                "navigation",
                "library-counts",
                "review-decide",
                "review-confirmation",
                "activity-undo",
                "home",
            )
            by_key = {step.key: step for step in steps}
            steps = tuple(by_key[key] for key in order if key in by_key)
        return tuple(
            step for step in steps if any(self._find(name) is not None for name in _targets(step))
        )

    def _find(self, name: str) -> QWidget | None:
        widget = self._window.findChild(QWidget, name)
        if widget is None or not shiboken6.isValid(widget) or widget.window() is not self._window:
            return None
        return widget

    def _resume_position(self, state: TourProgressState) -> int:
        """The stopped stop's index among the stops shown now; -1 when none applies."""

        if state.status != "stopped" or not state.step:
            return -1
        self._short = state.step.startswith("intro-")
        key = state.step.removeprefix("intro-")
        keys = [step.key for step in self._available_steps()]
        return keys.index(key) if key in keys else -1

    def _show(self, index: int, *, forward: bool) -> bool:
        """Show the stop at ``index``, or the nearest one in the direction of travel whose
        target can be shown. False (nothing changed) when there is none."""

        step_by = 1 if forward else -1
        while 0 <= index < len(self._active):
            step = self._active[index]
            release = self._stage(step) if self._stage is not None else None
            for name in _targets(step):
                target = self._find(name)
                if target is None:
                    continue
                self._reveal(target)
                if shiboken6.isValid(target) and target.isVisibleTo(self._window):
                    # The previous stop's staging ends as this stop takes over.
                    previous, self._release_stage = self._release_stage, release
                    if previous is not None:
                        previous()
                    self._present(index, step, target)
                    return True
            if release is not None:
                release()
            index += step_by
        return False

    def _present(self, index: int, step: TourStep, target: QWidget) -> None:
        if self._target is not None and shiboken6.isValid(self._target):
            self._target.removeEventFilter(self)
        self._position = index
        self._target = target
        target.installEventFilter(self)
        self._watch_window()
        popover = self.popover
        popover.show_step(step, index, len(self._active))
        self._save(status="stopped", step=step.key)
        self._place()
        popover.show()
        popover.raise_()
        self.ring.show()
        self.ring.raise_()
        popover.next_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.step_shown.emit(step.key)

    def _end(self, status: str) -> None:
        release, self._release_stage = self._release_stage, None
        if release is not None:
            release()
        if self._target is not None and shiboken6.isValid(self._target):
            self._target.removeEventFilter(self)
        self._target = None
        self._position = -1
        if self._popover is not None:
            self._popover.hide()
        if self._ring is not None:
            self._ring.hide()
        self._watch_window()
        self.ended.emit(status)

    def _save(self, *, status: str, step: str) -> None:
        previous = self._store.load()
        state = TourProgressState(
            status="finished" if status == "finished" else "stopped",
            step=f"intro-{step}" if self._short and step else step,
            dont_show_again=previous.dont_show_again,
        )
        if state != previous:
            self._store.save(state)

    # -- placement ----------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.LayoutRequest,
        ) and (self.running or self.offer_visible):
            self._schedule_place()
        return False

    def _watch_window(self) -> None:
        """Watch the window's moves and resizes while a stop or the offer shows, only then."""

        wanted = self.running or self.offer_visible
        if wanted == self._watching_window or not shiboken6.isValid(self._window):
            return
        if wanted:
            self._window.installEventFilter(self)
        else:
            self._window.removeEventFilter(self)
        self._watching_window = wanted

    def _schedule_place(self) -> None:
        if self._placing:
            return
        self._placing = True
        QTimer.singleShot(0, self._place)

    def _place(self) -> None:
        self._placing = False
        # 0.8.59: a placement scheduled just before the window closed finds it gone.
        if not shiboken6.isValid(self) or not shiboken6.isValid(self._window):
            return
        bounds = self._window.rect()
        if self.offer_visible:
            self._place_offer(bounds)
        if not self.running or self._popover is None:
            return
        target = self._target
        ring = self.ring
        if target is None or not shiboken6.isValid(target) or not target.isVisibleTo(self._window):
            # The user went elsewhere: the step waits at the top of the window, unringed.
            ring.hide()
            size = _floating_size(self._popover)
            self._popover.move(max(_MARGIN, bounds.width() - size.width() - _MARGIN), 64)
            return
        area = QRect(target.mapTo(self._window, QPoint(0, 0)), target.size())
        if not bounds.contains(area.center()):
            # 0.8.59: a layout change after the stop showed (Home's cards filling in as its read
            # lands) moved the control out of view: lay out what is pending and scroll it back.
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self._reveal(target)
            area = QRect(target.mapTo(self._window, QPoint(0, 0)), target.size())
        ring.setGeometry(
            area.adjusted(-_RING_PAD, -_RING_PAD, _RING_PAD, _RING_PAD).intersected(bounds)
        )
        ring.show()
        ring.raise_()
        self._popover.move(_popover_position(area, _floating_size(self._popover), bounds))
        self._popover.raise_()

    def _place_offer(self, bounds: QRect) -> None:
        offer = self.offer
        size = _floating_size(offer)
        anchor = self._find(self._anchor_name)
        if anchor is not None and anchor.isVisibleTo(self._window):
            area = QRect(anchor.mapTo(self._window, QPoint(0, 0)), anchor.size())
            offer.move(_popover_position(area, size, bounds, prefer_below=True))
        else:
            offer.move(max(_MARGIN, bounds.width() - size.width() - _MARGIN), 64)
        offer.raise_()

    # -- the resume offer ---------------------------------------------------------------------

    def _show_offer(self, position: int) -> None:
        steps = self._available_steps()
        offer = self.offer
        offer.dont_show_again.setChecked(self._store.load().dont_show_again)
        offer.show_offer(position, len(steps), steps[position].title)
        offer.show()
        self._watch_window()
        self._place_offer(self._window.rect())
        offer.resume_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _hide_offer(self) -> None:
        if self._offer is not None and not self._offer.isHidden():
            self._remember_dont_show_again()
            self._offer.hide()
        self._watch_window()

    def _remember_dont_show_again(self) -> None:
        if self._offer is None:
            return
        state = self._store.load()
        chosen = self._offer.dont_show_again.isChecked()
        if chosen != state.dont_show_again:
            self._store.save(
                TourProgressState(status=state.status, step=state.step, dont_show_again=chosen)
            )

    def _resume_from_offer(self) -> None:
        step = self._store.load().step
        self._hide_offer()
        self.start(step.removeprefix("intro-") or None, short=self._short)

    def _start_over_from_offer(self) -> None:
        self._hide_offer()
        self.start(short=self._short)

    def _dismiss_offer(self) -> None:
        self._hide_offer()


def _floating_size(widget: QWidget) -> QSize:
    """A popover's size at its fixed width (its height follows the wrapped text)."""

    widget.adjustSize()
    return widget.size()


def _popover_position(
    area: QRect, size: QSize, bounds: QRect, *, prefer_below: bool = False
) -> QPoint:
    """Beside ``area``: right, below, left or above (the first that fits), kept in ``bounds``."""

    right = QPoint(area.right() + _GAP, area.top())
    below = QPoint(area.left(), area.bottom() + _GAP)
    left = QPoint(area.left() - _GAP - size.width(), area.top())
    above = QPoint(area.left(), area.top() - _GAP - size.height())
    candidates = (below, right, left, above) if prefer_below else (right, below, left, above)
    inner = bounds.adjusted(_MARGIN, _MARGIN, -_MARGIN, -_MARGIN)
    for point in candidates:
        if inner.contains(QRect(point, size)):
            return point
    for point in candidates:
        # Clamped into the window: the side whose free space reaches the stop.
        clamped = QPoint(
            min(max(point.x(), inner.left()), max(inner.left(), inner.right() - size.width())),
            min(max(point.y(), inner.top()), max(inner.top(), inner.bottom() - size.height())),
        )
        if not QRect(clamped, size).intersects(area):
            return clamped
    return QPoint(
        max(inner.left(), inner.right() - size.width()),
        max(inner.top(), inner.bottom() - size.height()),
    )


def _targets(step: TourStep) -> tuple[str, ...]:
    """The stop's target, then its fallback (0.8.x unreleased: shown when the target is hidden)."""

    return (step.target, step.fallback) if step.fallback else (step.target,)


__all__ = [
    "DatabaseTourProgressStore",
    "GuidedTour",
    "MemoryTourProgressStore",
    "TargetRing",
    "TourProgressStore",
    "TourResumeOffer",
    "TourStage",
    "TourStepPopover",
    "apply_float_shadow",
]

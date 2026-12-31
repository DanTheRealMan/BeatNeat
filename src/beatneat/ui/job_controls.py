"""Pause, Continue and Cancel, and the progress line, for any long job (0.8.22, 0.8.61).

All long-running operations and tools have Start, Pause, Continue and Cancel (never "Stop" or
"Restart"), and show "X of Y files done · N%" against the whole scope with the time left from
the measured rate.

``JobControlBar`` is the one control set every job shows: a progress line ("54,321 of 147,907
files done · 37% · about 1 h 20 min left · done around 15:40") and three buttons, **Pause**,
**Continue** and **Cancel**, bound to whichever of its jobs (``WindowJob``) runs, or was paused
last. Start is each job's own button (``ui/job_choices.guard_start`` asks Continue or Start
over when the job is paused). Cancel asks first (``ui/job_choices.confirm_job_cancel``). Each
job's page carries one bar for its own jobs, and the activity strip carries one for the first
running job. A job that cannot pause part-way, or cannot be cancelled part-way, keeps the button
disabled with a tooltip that says why (``JobControls``). The bar has no timer of its own:
``refresh`` is called by the activity strip's timer (``JobSurfaceController``), which stops when
the window closes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, cast

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from beatneat.application.job_progress import STATE_WORDS, progress_text, time_left_text
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.activity_jobs import job_name, job_state
from beatneat.ui.layout_items import nested_layouts
from beatneat.ui.window_jobs import (
    JobControls,
    WindowJob,
)


def current_job(jobs: Sequence[WindowJob[Any]]) -> WindowJob[Any] | None:
    """The job a bar acts on: the first running (or paused) one, else the first that paused
    with items left to continue."""

    for job in jobs:
        if job.active():
            return job
    for job in jobs:
        if job.can_continue():
            return job
    return None


# The property that marks a job's controls (Pause, Stop and Continue in its place).
JOB_CONTROLS_PROPERTY = "jobControls"


class JobControlBar(QFrame):
    """A progress line and Pause, Continue and Cancel for one place's jobs (see the module)."""

    changed = Signal()

    def __init__(
        self,
        prefix: str,
        jobs: Callable[[], Sequence[WindowJob[Any]]],
        *,
        show_line: bool = True,
        parent: QWidget | None = None,
        clock: Callable[[], datetime] | None = None,
        open_for_continue: Callable[[WindowJob[Any]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._prefix = prefix
        self._jobs = jobs
        self._clock = clock
        self._open_for_continue = open_for_continue
        self._target: WindowJob[Any] | None = None
        self.setObjectName(f"{prefix}Controls")
        # A form row the window adds to a place built before it (Settings > Safety): the Settings
        # info buttons never follow it in the Tab order (ui/setting_info.py).
        self.setProperty(JOB_CONTROLS_PROPERTY, True)
        self.setAccessibleName(msg.ACTIVITY_CONTROL_NAME())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        # 0.8.x: a child from the start (it was shown before it had a parent: a page built
        # after the window showed it as a window of its own for a moment, which took the
        # window's focus).
        self.line_label = QLabel("", self)
        self.line_label.setObjectName(f"{prefix}ProgressLine")
        self.line_label.setAccessibleName(msg.ACTIVITY_CONTROL_PROGRESS())
        self.line_label.setProperty("typeStyle", "caption")
        self.line_label.setTextFormat(Qt.TextFormat.PlainText)
        self.line_label.setWordWrap(True)
        self.line_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.line_label.setVisible(show_line)
        self._show_line = show_line
        layout.addWidget(self.line_label, 1)
        self.pause_button = self._button("PauseButton", msg.HOME_PAUSE(), self.pause)
        continue_text = (
            msg.HOME_CONTINUE() if open_for_continue is None else msg.HOME_CONTINUE_OPEN()
        )
        self.continue_button = self._button("ContinueButton", continue_text, self.continue_)
        self.cancel_button = self._button("CancelButton", msg.HOME_CANCEL(), self.cancel)
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def _button(self, suffix: str, text: str, slot: Callable[[], bool]) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(f"{self._prefix}{suffix}")
        # Named before the first refresh too (the job's name is added once it runs).
        button.setAccessibleName(msg.ACTIVITY_CONTROL_INITIAL(action=text.rstrip("…")))
        button.setProperty("kind", "quiet")
        button.clicked.connect(lambda _checked=False: slot())
        return button

    @property
    def target(self) -> WindowJob[Any] | None:
        return self._target

    def text(self) -> str:
        return self.line_label.text()

    def refresh(self) -> None:
        """Follow the jobs: show the current one's line and what its controls can do now."""

        try:
            jobs = tuple(self._jobs())
        except (AttributeError, RuntimeError):
            # Read during construction or teardown: nothing to show yet.
            return
        target = current_job(jobs)
        self._target = target
        if target is None:
            self.hide()
            return
        controls = target.controls
        now = None if self._clock is None else self._clock()
        line = target.line(now=now)
        name = job_name(target.label) if target.label else msg.ACTIVITY_CONTROL_THE_JOB()
        if self._show_line:
            self.line_label.setText(f"{name} · {line}" if line else name)
        self.pause_button.setEnabled(target.can_pause())
        self.pause_button.setToolTip(controls.pause_tooltip())
        self.pause_button.setAccessibleName(msg.ACTIVITY_CONTROL_PAUSE(name=name))
        self.continue_button.setEnabled(target.can_continue())
        self.continue_button.setToolTip(
            controls.continue_tooltip()
            if self._open_for_continue is None
            else msg.ACTIVITY_CONTROL_SEE(name=name)
        )
        self.continue_button.setAccessibleName(msg.ACTIVITY_CONTROL_CONTINUE(name=name))
        self.cancel_button.setEnabled(target.can_cancel())
        self.cancel_button.setToolTip(controls.cancel_tooltip())
        self.cancel_button.setAccessibleName(msg.ACTIVITY_CONTROL_CANCEL(name=name))
        # Each place shows only the controls its jobs have at all: a job that can neither pause
        # nor be cancelled part-way shows Pause disabled, with its tooltip saying why.
        resume = target.can_continue()
        self.pause_button.setVisible(not resume and (controls.can_pause or not controls.cancel))
        self.continue_button.setVisible(resume)
        self.cancel_button.setVisible(True)
        self.show()

    def pause(self) -> bool:
        target = self._target
        done = target is not None and target.pause()
        self._after_action()
        return done

    def cancel(self) -> bool:
        """Cancel asks first (``ui/job_choices``), then ends the job and discards its
        progress (0.8.64, T1017c: only what the question was about)."""

        from beatneat.ui.job_choices import cancel_after_asking

        target = self._target
        done = (
            target is not None
            and target.can_cancel()
            and cancel_after_asking(self.window(), target)
        )
        self._after_action()
        return bool(done)

    def continue_(self) -> bool:
        target = self._target
        if self._open_for_continue is not None:
            done = target is not None and target.can_continue()
            if target is not None and done:
                self._open_for_continue(target)
        else:
            done = target is not None and target.continue_()
        self._after_action()
        return done

    def _after_action(self) -> None:
        self.refresh()
        self.changed.emit()


class OperationRunJob(WindowJob[QObject]):
    """Use the page's controls and the saved progress of its operation run in the strip.

    0.8.61: the page has Pause, Continue and Cancel. Its Cancel button asks first and then sends
    the run's cancel (``send_cancel``); the strip's Cancel, which has asked already, sends it
    directly."""

    def __init__(
        self,
        key: str,
        label: str,
        *,
        pause: QPushButton,
        continue_: QPushButton,
        cancel: QPushButton,
        send_cancel: Callable[[], None],
        unit: str = "tracks",
        writes_files: bool = False,
    ) -> None:
        controls = JobControls(
            pause=True, stop=True, continue_after_stop=True, writes_files=writes_files
        )
        super().__init__(key, label=label, controls=controls, unit=unit)
        self._pause_button = pause
        self._continue_button = continue_
        self._cancel_button = cancel
        self._send_cancel = send_cancel
        self._run: Mapping[str, Any] = {}

    def update(self, run: Mapping[str, Any]) -> None:
        new_run = run.get("run_id") != self._run.get("run_id")
        self._run = run
        state = run.get("status")
        if state in {"queued", "running", "pausing", "cancelling"}:
            control = run.get("control")
            if control == "pause" or state == "pausing":
                self.state = "pausing"
            elif control == "cancel" or state == "cancelling":
                self.state = "cancelling"
            else:
                self.state = "running"
        elif state in {"paused", "interrupted"}:
            self.state = "paused"
        else:
            self.state = "finished" if state else "idle"
        progress = run.get("progress") or {}
        self.follow_progress(progress)
        done, total = int(progress.get("done") or 0), progress.get("total")
        if not run:
            self.progress.reset()
            return
        if new_run or not self.progress.started:
            self.progress.start(total, done=done)
        else:
            self.progress.set_total(total)
            self.progress.advance(done, total)
        if self.state in {"paused", "finished"}:
            self.progress.pause()
        else:
            self.progress.resume()

    def show_buttons(
        self, *, pause: bool, continue_: bool, cancel: bool, continue_reason: str = ""
    ) -> None:
        """0.9.9: the page's three buttons, for the run that ``update`` was given and what each
        can do now. Only those the run has a use for are there: Pause while it runs, Continue
        while it is paused, Cancel in both, none of them before and after. One that waits says
        for what, in its tooltip, which a screen reader reads too."""

        asked = self.state in {"pausing", "cancelling"}
        wait = self._what_it_waits_for()
        for button, enabled, used, reason in (
            (self._pause_button, pause, asked or self.state == "running", wait),
            (self._continue_button, continue_, self.state == "paused", continue_reason or wait),
            (self._cancel_button, cancel, self.active(), wait),
        ):
            set_action_blocker(button, "" if enabled else reason)
            button.setVisible(enabled or used)

    def say_why_off(self, *others: QPushButton) -> None:
        """0.9.10: for a page that shows its buttons itself: each that is off now says for what it
        waits. ``others``: buttons beside them that wait for the same, such as Undo."""

        wait = self._what_it_waits_for()
        for button in (self._pause_button, self._continue_button, self._cancel_button, *others):
            set_action_blocker(button, "" if button.isEnabled() else wait)

    def _what_it_waits_for(self) -> str:
        asked = self.state in {"pausing", "cancelling"}
        return msg.HOME_WAITING_SAFE() if asked else msg.AUDIO_RUN_WAIT()

    def active(self) -> bool:
        return self.state in {"running", "pausing", "stopping", "paused", "cancelling"}

    def can_pause(self) -> bool:
        return self.state == "running" and self._pause_button.isEnabled()

    def can_stop(self) -> bool:
        return self.can_pause()

    def can_cancel(self) -> bool:
        return bool(self._run) and self._cancel_button.isEnabled()

    def can_continue(self) -> bool:
        return bool(self._run) and self._continue_button.isEnabled()

    def pause(self) -> bool:
        if not self.can_pause():
            return False
        self._pause_button.click()
        return True

    def stop(self) -> bool:
        return self.pause()

    def cancel(self) -> bool:
        if not self.can_cancel():
            return False
        self._send_cancel()
        return True

    def continue_(self) -> bool:
        if not self.can_continue():
            return False
        self._continue_button.click()
        return True

    def line(self, *, now: datetime | None = None) -> str:
        progress = self._run.get("progress") or {}
        if self.server_line or self._run:
            line = self.server_progress()
            if line:
                return line
        live = self.state != "finished"
        percent = progress.get("percent")
        if live and percent is not None:
            percent = min(99, percent)
        if viewing_draft():
            from beatneat.ui.home_running import _progress, eta_words

            count = (
                _progress(self.progress.done, self.progress.total, self.unit, live=live)
                if self.progress.total is not None or percent is None
                else msg.ACTIVITY_STRIP_PERCENT(percent=round(percent))
            )
            state = (
                msg.ACTIVITY_JOB_WAITING()
                if self._run.get("status") == "queued" and self.state == "running"
                else job_state(self.state)
            )
            eta = ""
            if self.state == "running" and self.progress.total is not None:
                eta = eta_words(progress.get("eta_seconds"), now) or msg.HOME_ESTIMATING()
            return " · ".join(part for part in (state, count, eta) if part)
        if self.progress.total is not None or percent is None:
            count = progress_text(self.progress.done, self.progress.total, self.unit, live=live)
        else:
            count = f"{round(percent)}%"
        state = STATE_WORDS.get(self.state, "")
        if self._run.get("status") == "queued" and self.state == "running":
            state = "Waiting to start"
        eta = ""
        if self.state == "running" and self.progress.total is not None:
            eta = time_left_text(progress.get("eta_seconds"), now=now)
        return " · ".join(part for part in (state, count, eta) if part)


def _layout_holding(layout: QLayout, widget: QWidget) -> tuple[QLayout, int] | None:
    if isinstance(layout, QFormLayout):
        position = cast(tuple[int, Any], layout.getWidgetPosition(widget))
        if position[0] >= 0:
            return layout, position[0]
    index = layout.indexOf(widget)
    if index >= 0 and isinstance(layout, QBoxLayout):
        return layout, index
    for nested in nested_layouts(layout):
        found = _layout_holding(nested, widget)
        if found is not None:
            return found
    return None


def place_after(anchor: QWidget, bar: QWidget) -> bool:
    """Put ``bar`` right after ``anchor`` in the box or form layout that holds it (a job's own
    place: its status line or progress bar); False when no such layout holds ``anchor``."""

    parent = anchor.parentWidget()
    layout = None if parent is None else parent.layout()
    found = None if layout is None else _layout_holding(layout, anchor)
    if found is None:
        return False
    holder, index = found
    if isinstance(holder, QFormLayout):
        holder.insertRow(index + 1, "", bar)
    elif isinstance(holder, QBoxLayout):
        holder.insertWidget(index + 1, bar)
    return True


def _camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(part.capitalize() for part in rest)


def _main_window_of(owner: QObject | None) -> QObject | None:
    current = owner
    while current is not None:
        if hasattr(current, "register_tool_job"):
            return current
        current = current.parent()
    return None


def tool_job(
    owner: QWidget,
    key: str,
    label: str,
    *,
    busy: Callable[[], bool],
    controls: JobControls,
    unit: str = "files",
    on_stop: Callable[[], None] | None = None,
    window: QObject | None = None,
    anchor: QWidget | None = None,
) -> WindowJob[Any]:
    """A tool window's long job on the job base (0.8.23): a ``WindowJob`` that follows
    ``busy``, the shared controls (``<key>JobControls`` …) after ``anchor`` (else at the end of
    ``owner``'s layout), and the main window's activity strip (``register_tool_job``)."""

    job: WindowJob[Any] = WindowJob(
        key, label=label, unit=unit, controls=controls, busy=busy, on_stop=on_stop
    )
    bar = JobControlBar(f"{_camel(key)}Job", lambda: [job], parent=owner)
    placed = anchor is not None and place_after(anchor, bar)
    layout = owner.layout()
    if not placed and isinstance(layout, QBoxLayout):
        layout.addWidget(bar)
        placed = True
    elif not placed and isinstance(layout, QGridLayout):
        layout.addWidget(bar, layout.rowCount(), 0, 1, -1)
        placed = True
    elif not placed and isinstance(layout, QFormLayout):
        layout.addRow(bar)
        placed = True
    if placed:
        job.bar = bar
    else:
        # An unmanaged child would float over the page at (0, 0).
        # The main strip still offers this job's controls.
        bar.deleteLater()
    target = window if window is not None else _main_window_of(owner)
    register = getattr(target, "register_tool_job", None)
    if callable(register):
        register(job, bar if placed else None)
    return job


def track_progress(job: WindowJob[Any], done: int, total: int | None) -> None:
    """A tool window's progress report: the job's line follows it (a new run starts over)."""

    scope = total if total is not None and total > 0 else None
    progress = job.progress
    if not progress.started or scope != progress.total or done < progress.done:
        job.begin(scope)
    job.advance(done, scope)


__all__ = ["JobControlBar", "current_job", "place_after", "tool_job", "track_progress"]

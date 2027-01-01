"""Home's Running and next card (0.8.59, lanes).

Three lanes side by side, each with its own heading and count:

* **Now** holds every job that has started and not finished: running, pausing or being
  cancelled, and paused or interrupted ones (a job paused in a window that was closed since, or
  one whose program ended, waits here with **Continue**). Each shows its plain name, where it
  runs (this computer or the automation server), "Changes files" when it writes, a bar with a
  tick per page for a paged run, the percentage, "X of Y files done · N%" in its own unit with
  the time left and the local finish time ("Estimating…" at first), the current file in a small
  monospace line, and its own **Pause**, **Continue** and **Cancel** (0.8.61: no Stop, never
  Restart; Cancel asks first and discards the job's progress). With nothing started it says so
  for this computer and the server, and gives the next scheduled check with a countdown.
  **Done today** lists the runs that finished today.
* **Next** holds the server runs waiting in the queue and, in a new library, its first step
  with its own button (0.9.11: ``home_workspace.first_step_for``).
* **Later** lists the scheduled checks by time (four rows, the rest under "N more"), each with
  how often it runs, where, and its settings.

Windows narrower than 850 px stack the lanes; narrower than 600 px each item is one dense row
(chips shrink to their icon, the three controls to icon buttons with their words kept in the
tooltip and the accessible name). Times are local ("Tonight 03:00", "Sunday", "Tue 1 Dec").

The card reads nothing itself: ``HomeWorkspace`` hands it ``JobView``s (built here from the
window's jobs and the server's run cards) and the runtime facts, and it emits what the user
asked for (``control_requested``, ``destination_requested``, ``next_step_requested``).
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPalette,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_status import HomeRuntime, ScheduledCheck
from beatneat.application.job_progress import (
    ESTIMATING_TEXT,
    duration_left_text,
    percent_of,
    progress_text,
)
from beatneat.application.run_names import run_kind
from beatneat.db.operation_run_repository import RunCard
from beatneat.messages import inline_field, viewing_draft
from beatneat.ui import messages_settings_overviews as overview
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, action_icon, icon_key, set_action_icon
from beatneat.ui.activity_jobs import live_detail
from beatneat.ui.deferred_layout import (
    DeferredSteps,
    deferred_layout_timer,
    showing_together,
    width_with_scrollbar_room,
)
from beatneat.ui.journal_time import short_time_text
from beatneat.ui.path_words import path_end
from beatneat.ui.theme import THEME_TOKENS
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.widget_paint import widget_painter

# The lanes sit side by side from this card width, and each item is one dense row below the
# second (the canvas's 850 px and 600 px).
LANES_FROM: Final = 850
DENSE_BELOW: Final = 600
# Later shows this many schedule rows (three in dense rows); the rest fold under "N more".
LATER_ROWS: Final = 4
DENSE_LATER_ROWS: Final = 3
SERVER_TRANSPORTS: Final = frozenset({"http", "mcp", "schedule", "desktop_review"})
API_SERVER: Final = "automation API server"
SERVER_SUFFIX: Final = " · Running on the background server"

NOW_STATES: Final = frozenset(
    {"running", "pausing", "stopping", "cancelling", "paused", "stopped", "interrupted", "failed"}
)
ACTIVE_STATES: Final = frozenset({"running", "pausing", "stopping", "cancelling"})
# 0.8.61: "stopping" and "stopped" are a Pause that ends the work and keeps it (no Stop).
_STATE_WORDS: Final = {
    "running": msg.HOME_RUNNING,
    "pausing": msg.HOME_PAUSING,
    "stopping": msg.HOME_PAUSING,
    "cancelling": msg.HOME_CANCELLING,
    "paused": msg.HOME_PAUSED,
    "stopped": msg.HOME_PAUSED,
    "interrupted": msg.HOME_PAUSED,
    "failed": msg.HOME_FAILED,
    "queued": msg.HOME_QUEUED,
}
_STATE_TONES: Final = {
    "running": "accent",
    "pausing": "hold",
    "stopping": "hold",
    "cancelling": "hold",
    "paused": "hold",
    "stopped": "hold",
    "interrupted": "hold",
    "failed": "hold",
    "queued": "neutral",
}
_STATE_ICONS: Final = {
    "running": "sync",
    "pausing": "pause",
    "stopping": "pause",
    "cancelling": "stop",
    "paused": "pause",
    "stopped": "pause",
    "interrupted": "pause",
    "failed": "warning",
    "queued": "layers",
}

PAUSE_NOTE: Final = msg.HOME_PAUSE_NOTE.text
CANCEL_NOTE: Final = msg.HOME_CANCEL_NOTE.text
CONTINUE_NOTE: Final = msg.HOME_CONTINUE_NOTE.text
SAFE_POINT_NOTE: Final = msg.HOME_SAFE_NOTE.text
DISMISS_NOTE: Final = msg.HOME_DISMISS_NOTE.text


@dataclass(frozen=True, slots=True)
class JobView:
    """One job as the card shows it: from a window job or a server's run card."""

    key: str
    name: str
    state: str
    where: str = "computer"
    icon: str = "sync"
    writes: bool = False
    done: int | None = None
    total: int | None = None
    unit: str = "files"
    eta_seconds: float | None = None
    steps: tuple[int, int] | None = None
    detail: str = ""
    current: str = ""
    since: datetime | None = None
    can_pause: bool = False
    can_cancel: bool = False
    can_continue: bool = False
    pause_tip: str = field(default_factory=msg.HOME_PAUSE_NOTE)
    cancel_tip: str = field(default_factory=msg.HOME_CANCEL_NOTE)
    continue_tip: str = field(default_factory=msg.HOME_CONTINUE_NOTE)
    # Continue… opens the job's own page (a window job); else Continue acts at once.
    continue_opens: bool = False
    # A server run waiting while the automation server is not running.
    waits_for_server: bool = False
    # A server run: "Open in Activity" opens its row.
    run_id: str = ""
    # A queued run: the job it waits for ("starts after re-auditing past removals").
    after: str = ""
    # 0.8.59: a paused run that can't be cancelled offers Dismiss,
    # which hides it from Home only (the run is untouched).
    can_dismiss: bool = False
    waiting: bool = False

    @property
    def lane(self) -> str:
        return "now" if self.state in NOW_STATES else "next"

    @property
    def percent(self) -> int | None:
        return (
            None
            if self.done is None or self.waiting
            else percent_of(self.done, self.total, live=self.state in ACTIVE_STATES)
        )


def clock_text(at: datetime) -> str:
    """The local time of day in the user's Windows short time format ("3:00 AM", or "03:00"
    with a 24-hour clock), like the rest of Home (0.8.59)."""

    return short_time_text(at)


def day_words(at: datetime, now: datetime | None = None) -> str:
    """When a time falls, in words: Today, Tonight, Tomorrow, a weekday, else "Tue 1 Dec"."""

    local = at.astimezone()
    today = (now or datetime.now(UTC)).astimezone()
    days = (local.date() - today.date()).days
    if days <= 0:
        return msg.HOME_TONIGHT() if local.hour >= 18 else msg.HOME_TODAY().capitalize()
    if days == 1 and local.hour < 6:
        return msg.HOME_TONIGHT()
    if days == 1:
        return msg.HOME_TOMORROW()
    if viewing_draft():
        return msg.HOME_DATE(date=local.date())
    if days < 7:
        return local.strftime("%A")
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b')}"


def countdown(at: datetime, now: datetime | None = None) -> str:
    """ "in 12 h 33 min", "in 4 min", "in 3 days"; "now" when due."""

    seconds = (at - (now or datetime.now(UTC))).total_seconds()
    if seconds < 60:
        return msg.HOME_LANE_NOW().lower()
    minutes = int(seconds // 60)
    if minutes < 60:
        return msg.HOME_IN_MINUTES(minutes=minutes)
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return (
            msg.HOME_IN_HOURS_MINUTES(hours=hours, minutes=minutes)
            if minutes
            else msg.HOME_IN_HOURS(hours=hours)
        )
    return msg.HOME_IN_DAYS(days=hours // 24)


def ago(at: datetime, now: datetime | None = None) -> str:
    """ "30 s ago", "4 min ago", "2 h ago", "3 days ago"."""

    seconds = max(0, int(((now or datetime.now(UTC)) - at).total_seconds()))
    if seconds < 60:
        return msg.HOME_SECONDS_AGO(seconds=seconds)
    if seconds < 3600:
        return msg.HOME_MINUTES_AGO(count=seconds // 60)
    if seconds < 86400:
        return msg.HOME_HOURS_AGO(count=seconds // 3600)
    days = seconds // 86400
    if not viewing_draft():
        return f"{days} day{'s' if days != 1 else ''} ago"
    return msg.HOME_DAYS_AGO(n=days)


def _stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def eta_words(seconds: float | None, now: datetime | None = None) -> str:
    """ "about 8 min left · done around 14:35" (local; a weekday when not today)."""

    if seconds is None:
        return ""
    current = (now or datetime.now(UTC)).astimezone()
    finish = current + timedelta(seconds=max(0.0, seconds))
    when = clock_text(finish)
    if viewing_draft():
        if finish.date() != current.date():
            when = f"{msg.HOME_DATE(date=finish.date())} {when}"
        hours, minutes = divmod(round(seconds / 60), 60)
        if seconds < 60:
            duration = msg.HOME_MINUTE_LEFT()
        elif not hours:
            duration = msg.HOME_MINUTES_LEFT(minutes=minutes)
        elif not minutes:
            duration = msg.HOME_HOURS_LEFT(hours=hours)
        else:
            duration = msg.HOME_BOTH_LEFT(hours=hours, minutes=minutes)
        return msg.HOME_FINISH(duration=duration, when=when)
    if finish.date() != current.date():
        when = f"{finish.strftime('%a')} {when}"
    return f"{duration_left_text(seconds)} · done around {when}"


_TAG_RUN_NAMES = {
    message.text: message
    for message in (
        msg.HOME_TAG_RUN_UNDO_TAGS,
        msg.HOME_TAG_RUN_TAGS_UNDONE,
        msg.HOME_TAG_RUN_REPAIR_LETTERS,
        msg.HOME_TAG_RUN_LETTERS_REPAIRED,
        msg.HOME_TAG_RUN_CHECK_FILL,
        msg.HOME_TAG_RUN_FILL_PREVIEW,
        msg.HOME_TAG_RUN_FILL_TAGS,
        msg.HOME_TAG_RUN_TAGS_FILLED,
    )
}


def run_label(name: str) -> str:
    message = _TAG_RUN_NAMES.get(name)
    return message() if message else name


def _unit(unit: str) -> str:
    names = {
        "files": msg.HOME_FILES,
        "backup folders": msg.RECOVERY_BACKUP_FOLDERS,
        "items": msg.HOME_ITEMS,
        "tracks": msg.HOME_TRACKS,
        "songs": msg.HOME_TAG_RUN_SONGS,
        "changes": msg.HOME_CHANGES,
        # 0.9.8: Missing albums counts release groups.
        "release groups": msg.HOME_RELEASE_GROUPS,
    }
    return inline_field(names[unit]()) if viewing_draft() and unit in names else unit


def _progress(
    done: int, total: int | None, unit: str, *, live: bool = True, waiting: bool = False
) -> str:
    if waiting and total is not None:
        return msg.WORK_COUNT(done=done, total=total, unit=_unit(unit))
    if not viewing_draft():
        return progress_text(done, total, unit, live=live)
    if total is None:
        return msg.HOME_COUNTING(done=max(0, done), unit=_unit(unit))
    return msg.HOME_PROGRESS(
        done=max(0, done),
        total=max(0, total),
        unit=_unit(unit),
        percent=percent_of(done, total, live=live) or 0,
    )


def count_line(view: JobView, now: datetime | None = None) -> str:
    """ "524 of 845 files done · 62% · about 8 min left · done around 14:35" while running
    ("Estimating…" until about 3% or 20 items are done); "1,204 of 3,254 files done · 37% ·
    2,050 left" once paused; "Counting… 12 files so far" before the scope is known (0.8.61, the
    shared words of ``application/job_progress``)."""

    parts: list[str] = []
    quiet = 0
    if view.since and view.state in {*ACTIVE_STATES, "queued"} and view.where == "server":
        quiet = max(0, int(((now or datetime.now(UTC)) - view.since).total_seconds()))
    if view.state == "queued" and not view.done and view.total is not None:
        parts.append(f"{msg.HOME_NUMBER(value=view.total)} {_unit(view.unit)}")
    elif view.done is not None and view.total is not None:
        parts.append(
            _progress(
                view.done,
                view.total,
                view.unit,
                live=view.state in ACTIVE_STATES,
                waiting=view.waiting,
            )
        )
        if view.state not in ACTIVE_STATES and view.state != "queued":
            parts.append(msg.HOME_REMAINING(left=max(0, view.total - view.done)))
    elif view.done is not None and view.state in ACTIVE_STATES:
        parts.append(_progress(view.done, None, view.unit))
    elif view.total is not None and view.state == "queued":
        parts.append(f"{msg.HOME_NUMBER(value=view.total)} {_unit(view.unit)}")
    if quiet >= 15:
        parts.append(msg.WORK_QUIET(n=quiet))
    elif (
        not view.waiting
        and view.state == "running"
        and view.total is not None
        and (view.done or 0) < view.total
    ):
        parts.append(
            eta_words(view.eta_seconds, now)
            or (msg.HOME_ESTIMATING() if viewing_draft() else ESTIMATING_TEXT)
        )
    return " · ".join(parts)


def step_line(view: JobView) -> str:
    """The job's step: what it reports doing, and its page ("page 9 of 13")."""

    parts = [view.detail] if view.detail else []
    if view.steps is not None:
        done, total = view.steps
        page = min(total, done + 1) if view.state in ACTIVE_STATES else min(total, max(1, done))
        parts.append(msg.HOME_PAGE(number=page, total=total))
    return " · ".join(parts)


def _lower_day(words: str) -> str:
    """ "today", "tonight", "tomorrow" inside a sentence; a weekday or date keeps its capital."""

    return (
        words
        if viewing_draft()
        else words.lower()
        if words in {"Today", "Tonight", "Tomorrow"}
        else words
    )


def _looks_like_path(text: str) -> bool:
    return ("\\" in text or "/" in text) and " · " not in text and len(text) > 3


def server_view(
    card: RunCard,
    *,
    current: str = "",
    server_up: bool = True,
) -> JobView:
    """A run card (``application.home_status``) as one item of the card."""

    kind = run_kind(card.operation)
    status = card.status
    on_server = card.transport in SERVER_TRANSPORTS
    state = status
    if status == "running":
        state = {"pause": "pausing", "cancel": "cancelling"}.get(card.control or "", "running")
    detail, path = "", ""
    if current:
        if _looks_like_path(current):
            path = current
        else:
            detail = current
    if not detail and card.note:
        # 0.8.64 review (T1013d): what it waits for ("2 reads still finishing"), or why it
        # waits ("Paused by you; Continue to let the nightly window carry on").
        detail = card.note
    waits = on_server and not server_up and status in {"queued", "running"}
    pause_tip = msg.HOME_PAUSE_NOTE()
    if state in {"paused", "stopped", "interrupted"}:
        pause_tip = msg.HOME_ALREADY_PAUSED()
    elif state in {"pausing", "stopping"}:
        pause_tip = msg.HOME_WAITING_SAFE()
    elif not card.can_pause:
        pause_tip = msg.HOME_CANNOT_PAUSE()
    cancel_tip = msg.HOME_REMOVE_QUEUE() if status == "queued" else msg.HOME_CANCEL_NOTE()
    if status == "interrupted":
        cancel_tip = msg.HOME_CANCEL_INTERRUPTED()
    elif state == "cancelling":
        cancel_tip = msg.HOME_CANCEL_SAFE()
    elif not card.can_cancel and status == "running":
        cancel_tip = msg.HOME_CANNOT_CANCEL()
    if card.writes or kind.writes:
        cancel_tip += " " + msg.HOME_WRITTEN_STAY()
    continue_tip = msg.HOME_CONTINUE_NOTE()
    if card.continue_needs_preview:
        continue_tip = msg.HOME_CONTINUE_CONFIRM()
    elif status == "queued":
        continue_tip = msg.HOME_NOT_STARTED()
    elif state in ACTIVE_STATES:
        continue_tip = msg.HOME_RESUME_AFTER()
    return JobView(
        key=f"run:{card.run_id}",
        name=run_label(card.name or kind.name),
        state=state,
        where="server" if on_server else "computer",
        icon=kind.icon,
        writes=card.writes or kind.writes,
        done=card.done,
        total=card.total,
        unit=card.unit or kind.unit,
        eta_seconds=card.estimated_seconds,
        steps=None
        if card.steps_done is None or card.steps_total is None
        else (card.steps_done, card.steps_total),
        detail=detail,
        current=path,
        since=_stamp(card.updated_at),
        can_pause=card.can_pause and not waits,
        can_cancel=card.can_cancel,
        can_continue=card.can_continue and not card.continue_needs_preview,
        pause_tip=pause_tip,
        cancel_tip=cancel_tip,
        continue_tip=continue_tip,
        waits_for_server=waits,
        run_id=card.run_id,
        can_dismiss=status in {"paused", "interrupted", "failed"} and not card.can_cancel,
    )


# The window's jobs (MainWindow.job_thread keys and tool jobs): their icon, and those that write.
_LOCAL_ICONS: Final = {
    "scan": "scan",
    "fingerprint": "fingerprint",
    "identification": "identify",
    "audio_integrity": "shield",
    "library_processing": "cohort",
    "full_auto": "spark",
    "exact_duplicate": "duplicate",
    "library_delete": "delete",
    "auto_deduplicate": "duplicate",
    "duplicate_pattern_removal": "duplicate",
    "cover_art": "artwork",
    "artwork_preflight": "artwork",
    "artwork_mutation": "artwork",
    "review_approval": "approve",
    "file_preflight": "apply",
    "file_mutation": "apply",
    "filename_preflight": "rename",
    "filename_mutation": "rename",
    "maintenance": "settings",
    "plex_sync": "plex",
    "plex_removal_rescan": "plex",
    "library_checkup": "check",
    "accuracy_report": "chart",
}
_LOCAL_WRITES: Final = frozenset(
    {
        "file_mutation",
        "artwork_mutation",
        "filename_mutation",
        "library_delete",
        "auto_deduplicate",
        "duplicate_pattern_removal",
        "full_auto",
    }
)


def local_view(job: Any, *, operation: str = "", now: datetime | None = None) -> JobView:
    """A window job (``ui.window_jobs.WindowJob``) as one item of the card. ``operation`` names
    the run it follows, when it follows one (its icon, unit and whether it writes)."""

    del now
    shown = job.shown_state()
    state = (
        shown if shown in {"running", "pausing", "stopping", "cancelling", "paused"} else "stopped"
    )
    if shown == "finished" or (shown == "idle" and not job.can_continue()):
        state = "stopped"
    label = str(job.label or "A job")
    where = "computer"
    if label.endswith(SERVER_SUFFIX):
        label, where = label.removesuffix(SERVER_SUFFIX), "server"
    label = run_label(label)
    kind = run_kind(operation) if operation else None
    progress = job.progress
    started = bool(progress.started)
    eta = progress.eta_seconds() if started and state == "running" else None
    controls = job.controls
    continue_tip = (
        f"Open {label} to see what remains before choosing Continue."
        if job.can_continue()
        else controls.continue_tooltip()
    )
    return JobView(
        key=f"job:{job.key}",
        name=label,
        state=state,
        where=where,
        icon=kind.icon if kind is not None else _LOCAL_ICONS.get(job.key, "sync"),
        writes=kind.writes if kind is not None else job.key in _LOCAL_WRITES,
        done=int(progress.done) if started else None,
        total=progress.total if started else None,
        unit=str(job.unit or "files"),
        eta_seconds=eta,
        detail=_local_step(progress) if started and state in ACTIVE_STATES else "",
        waiting=bool(started and state in ACTIVE_STATES and progress.snapshot().waiting),
        can_pause=job.can_pause(),
        can_cancel=job.can_cancel(),
        can_continue=job.can_continue(),
        pause_tip=msg.HOME_ALREADY_PAUSED() if state == "paused" else controls.pause_tooltip(),
        cancel_tip=controls.cancel_tooltip(),
        continue_tip=continue_tip,
        continue_opens=True,
    )


def _local_step(progress: Any) -> str:
    snapshot = progress.snapshot()
    detail = live_detail(snapshot) if viewing_draft() else snapshot.detail()
    return " · ".join(part for part in (snapshot.current, detail) if part)


def other_view(key: str, label: str, detail: str, done: int | None, total: int | None) -> JobView:
    """A running window job without controls of its own (``RunningJob``)."""

    current, words = ("", detail) if not _looks_like_path(detail) else (detail, "")
    return JobView(
        key=f"other:{key or label}",
        name=label,
        state="running",
        icon=_LOCAL_ICONS.get(key, "sync"),
        writes=key in _LOCAL_WRITES,
        done=done,
        total=total if total else None,
        detail=words,
        current=current,
        pause_tip=msg.HOME_PAUSE_OWN(),
        cancel_tip=msg.HOME_CANCEL_OWN(),
        continue_tip=msg.HOME_RESUME_AFTER(),
    )


# -- painting ---------------------------------------------------------------------------------


def _tokens(widget: QWidget) -> Mapping[str, str]:
    text = widget.palette().color(QPalette.ColorRole.WindowText)
    return THEME_TOKENS["midnight" if text.lightnessF() >= 0.5 else "light"]


def paint_icon(painter: QPainter, key: str, box: QRectF, colour: QColor) -> None:
    """One line icon in ``colour``: the app's drawn icons, plus the few this card adds (the
    server, this computer, the queue, the schedules' kinds)."""

    drawn = icon_key(key)
    if drawn is not None:
        pixels = round(min(box.width(), box.height()))
        pixmap = action_icon(drawn, size=pixels, color=colour).pixmap(QSize(pixels, pixels))
        painter.drawPixmap(round(box.left()), round(box.top()), pixmap)
        return
    side = min(box.width(), box.height())
    left, top = box.left() + (box.width() - side) / 2, box.top() + (box.height() - side) / 2

    def q(x: float, y: float) -> QPointF:
        return QPointF(left + x * side / 24.0, top + y * side / 24.0)

    def r(x: float, y: float, w: float, h: float) -> QRectF:
        return QRectF(left + x * side / 24.0, top + y * side / 24.0, w * side / 24, h * side / 24)

    def path_of(*points: tuple[float, float]) -> QPainterPath:
        path = QPainterPath(q(*points[0]))
        for point in points[1:]:
            path.lineTo(q(*point))
        return path

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(colour, max(1.2, side / 12.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    radius = side / 12.0
    if key == "server":
        painter.drawRoundedRect(r(3, 4, 18, 7), radius, radius)
        painter.drawRoundedRect(r(3, 13, 18, 7), radius, radius)
        painter.drawPoint(q(7, 7.5))
        painter.drawPoint(q(7, 16.5))
    elif key == "computer":
        painter.drawRoundedRect(r(3, 4, 18, 12), radius, radius)
        painter.drawLine(q(8, 20), q(16, 20))
        painter.drawLine(q(12, 16), q(12, 20))
    elif key == "layers":
        painter.drawPath(path_of((12, 3), (21, 8), (12, 13), (3, 8), (12, 3)))
        painter.drawPath(path_of((3, 13), (12, 18), (21, 13)))
    elif key == "pulse":
        painter.drawPath(path_of((3, 12), (7, 12), (9.5, 6), (14.5, 18), (17, 12), (21, 12)))
    elif key == "inbox":
        painter.drawPath(path_of((4, 13), (8.5, 13), (10, 15.5), (14, 15.5), (15.5, 13), (20, 13)))
        painter.drawPath(
            path_of(
                (6.2, 5),
                (17.8, 5),
                (20, 13),
                (20, 18),
                (19, 20),
                (5, 20),
                (4, 18),
                (4, 13),
                (6.2, 5),
            )
        )
    elif key == "list":
        for y in (6.0, 12.0, 18.0):
            painter.drawLine(q(10, y), q(20, y))
            painter.drawPath(path_of((4, y), (5.2, y + 1.2), (7.5, y - 1)))
    elif key == "report":
        painter.drawPath(path_of((7, 3), (14, 3), (19, 8), (19, 21), (6, 21), (6, 3), (7, 3)))
        for x, top_y in ((9.5, 14.5), (12.5, 12.0), (15.5, 13.5)):
            painter.drawLine(q(x, 17), q(x, top_y))
    elif key == "clock":
        painter.drawEllipse(r(3, 3, 18, 18))
        painter.drawPath(path_of((12, 7), (12, 12), (15, 14)))
    elif key == "arrow":
        painter.drawLine(q(5, 12), q(19, 12))
        painter.drawPath(path_of((13, 6), (19, 12), (13, 18)))
    elif key == "done":
        painter.drawEllipse(r(3, 3, 18, 18))
        painter.drawPath(path_of((8, 12.5), (11, 15.5), (16, 9.5)))
    elif key == "sliders":
        painter.drawLine(q(4, 7), q(13, 7))
        painter.drawLine(q(17, 7), q(20, 7))
        painter.drawLine(q(4, 17), q(7, 17))
        painter.drawLine(q(11, 17), q(20, 17))
        painter.drawEllipse(r(13, 5, 4, 4))
        painter.drawEllipse(r(7, 15, 4, 4))
    elif key == "edit":
        painter.drawPath(path_of((4, 20), (8, 20), (18.5, 9.5), (14.5, 5.5), (4, 16), (4, 20)))
    painter.restore()


def _plain(widget: QWidget, name: str = "homeRunBox") -> QWidget:
    """A transparent, borderless part of the card (the app's widgets default to its window
    background: the grey band the card used to show)."""

    widget.setObjectName(name)
    widget.setProperty("homeRun", True)
    return widget


def _label(text: str = "", name: str = "homeRunText", *, style: str = "") -> QLabel:
    label = QLabel(text)
    _plain(label, name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if style:
        label.setProperty("typeStyle", style)
    return label


class ElidedLabel(QLabel):
    """One line that ends in "…" (or loses its middle) when it does not fit; the whole text is
    in its tooltip."""

    def __init__(
        self,
        name: str,
        *,
        style: str = "",
        mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
    ) -> None:
        super().__init__()
        _plain(self, name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        if style:
            self.setProperty("typeStyle", style)
        self._full = ""
        self._mode = mode
        # As wide as its whole text when there is room (a badge after it sits beside the
        # words), down to a few letters when there is not.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    def full_text(self) -> str:
        return self._full

    def set_full_text(self, text: str) -> None:
        if text == self._full:
            return
        self._full = text
        self.setToolTip(text if text else "")
        self.updateGeometry()
        self._fit()

    def set_path(self, path: str) -> None:
        """Show the end of a path (0.9.10: its start is the same in every row); the whole path
        is the tooltip and the accessible name."""

        self.set_full_text(path_end(path))
        self.setToolTip(path)
        self.setAccessibleName(path)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        margins = self.contentsMargins()
        width = QFontMetrics(self.font()).horizontalAdvance(self._full) + 2
        return QSize(width + margins.left() + margins.right(), hint.height())

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(16, hint.height())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self.updateGeometry()
            self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        width = max(16, self.contentsRect().width())
        shown = QFontMetrics(self.font()).elidedText(self._full, self._mode, width)
        if shown != self.text():
            self.setText(shown)


class WrappedLabel(QLabel):
    """Text on as many lines as it needs, down to the width of its longest word."""

    def __init__(self, text: str, name: str, *, style: str = "") -> None:
        super().__init__(text)
        _plain(self, name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        if style:
            self.setProperty("typeStyle", style)

    def minimumSizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        width = max((metrics.horizontalAdvance(word) for word in self.text().split()), default=0)
        return QSize(width + 2, metrics.height())


class IconLabel(QLabel):
    """A line of text after a painted icon (a badge or a chip). The word is the accessible name;
    in a dense row the word can hide (``compact``) and stays in the tooltip."""

    ICON_GAP: Final = 5

    def __init__(
        self,
        text: str,
        icon: str,
        *,
        name: str = "homeRunBadge",
        tone: str = "",
        shrinks: bool = False,
    ) -> None:
        super().__init__()
        _plain(self, name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        # A chip that shrinks shows only its icon when its row is short of room.
        self._shrinks = shrinks
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred if shrinks else QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Fixed,
        )
        # Unset, so the first set_word always lays the badge out (an icon alone, too).
        self._icon = ""
        self._word = ""
        self._compact = False
        self._squeezed = False
        # What a compact badge still says beside its icon (a header count keeps its number).
        self.compact_text = ""
        self.set_word(text, icon, tone)

    def set_word(self, text: str, icon: str, tone: str = "") -> None:
        if (text, icon, tone) == (self._word, self._icon, self.property("tone") or ""):
            return
        self._word, self._icon = text, icon
        self.setProperty("tone", tone)
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.style().unpolish(self)
        self.style().polish(self)
        self._reserve()
        self._show_words()
        self.updateGeometry()

    def word(self) -> str:
        return self._word

    def set_compact(self, compact: bool) -> None:
        if compact != self._compact:
            self._compact = compact
            self._show_words()
            self.updateGeometry()

    def _show_words(self) -> None:
        if self._compact:
            shown = self.compact_text
        elif self._squeezed:
            # Short of room: the words end in "…", down to the icon alone.
            margins = self.contentsMargins()
            room = self.width() - margins.left() - margins.right() - 4
            metrics = self.fontMetrics()
            shown = metrics.elidedText(self._word, Qt.TextElideMode.ElideRight, room)
            if room < metrics.horizontalAdvance("Wai…"):
                shown = self.compact_text
        else:
            shown = self._word
        if shown != self.text():
            self.setText(shown)

    def _width_for(self, words: str) -> int:
        margins = self.contentsMargins()
        return margins.left() + margins.right() + self.fontMetrics().horizontalAdvance(words) + 4

    def _height(self) -> int:
        # A line high even without words (an icon alone, such as a lane's heading icon).
        margins = self.contentsMargins()
        line = self.fontMetrics().height() + margins.top() + margins.bottom()
        return max(super().sizeHint().height(), line)

    def sizeHint(self) -> QSize:
        words = self.compact_text if self._compact else self._word
        return QSize(self._width_for(words), self._height())

    def minimumSizeHint(self) -> QSize:
        if not self._shrinks:
            return self.sizeHint()
        return QSize(self._width_for(self.compact_text), self._height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._shrinks:
            self._squeezed = event.size().width() < self._width_for(self._word)
            self._show_words()

    def _icon_side(self) -> int:
        return max(10, round(self.fontMetrics().height() * 0.8))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # 0.9.9: the style sheet and the Text size set the font later: the icon's room follows it.
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            if self.contentsMargins().left() < getattr(self, "_glyph_reserve", 0):
                # Qt takes the room away when the label is still too narrow for a bigger icon.
                self._glyph_reserve = 0
            self._reserve()

    def _reserve(self) -> None:
        from beatneat.ui.design_system import reserve_glyph_margin

        reserve_glyph_margin(self, self._icon_side() + self.ICON_GAP)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        side = self._icon_side()
        contents = self.contentsRect()
        gap = self.ICON_GAP
        box = QRectF(
            contents.left() - gap - side,
            contents.top() + (contents.height() - side) / 2,
            side,
            side,
        )
        with widget_painter(self) as painter:
            paint_icon(painter, self._icon, box, self.palette().color(self.foregroundRole()))


class Tile(QLabel):
    """A job's icon on a soft square (indigo for a running job, amber for one that writes)."""

    def __init__(self, icon: str, *, side: int = 32, tone: str = "") -> None:
        super().__init__()
        _plain(self, "homeRunTile")
        self._icon = icon
        self.setFixedSize(side, side)
        self.setProperty("tone", tone)
        self.setAccessibleName("")

    def set_icon(self, icon: str, tone: str) -> None:
        changed = tone != (self.property("tone") or "")
        if changed:
            self.setProperty("tone", tone)
            self.style().unpolish(self)
            self.style().polish(self)
        if changed or icon != self._icon:
            self._icon = icon
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        side = self.width() * 0.56
        box = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        with widget_painter(self) as painter:
            paint_icon(painter, self._icon, box, self.palette().color(self.foregroundRole()))


class RunBar(QProgressBar):
    """A job's bar: indigo progress, a hatched grey bar while paused, a gap per page."""

    def __init__(self, *, slim: bool = False) -> None:
        super().__init__()
        _plain(self, "homeRunBar")
        self.setTextVisible(False)
        self.setRange(0, 1000)
        self._paused = False
        self._steps = 0
        self.setFixedHeight(6 if slim else 8)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_progress(self, percent: int | None, *, paused: bool, steps: int) -> None:
        value = 0 if percent is None else max(0, min(1000, percent * 10))
        if percent is None and not paused:
            self.setRange(0, 0)
        else:
            self.setRange(0, 1000)
            self.setValue(value)
        if (paused, steps) != (self._paused, self._steps):
            self._paused, self._steps = paused, steps
            self.update()

    def steps(self) -> int:
        return self._steps

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = _tokens(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            radius = rect.height() / 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens["sunk"]))
            painter.drawRoundedRect(rect, radius, radius)
            busy = self.maximum() == 0
            fraction = 0.35 if busy else (self.value() - self.minimum()) / 1000
            filled = QRectF(
                rect.left(), rect.top(), rect.width() * max(0.0, fraction), rect.height()
            )
            if filled.width() > 0:
                if self._paused:
                    brush = QBrush(QColor(tokens["line_strong"]), Qt.BrushStyle.BDiagPattern)
                    painter.setBrush(QColor(tokens["line"]))
                    painter.drawRoundedRect(filled, radius, radius)
                    painter.setBrush(brush)
                else:
                    painter.setBrush(QColor(tokens["accent"]))
                painter.drawRoundedRect(filled, radius, radius)
            if 1 < self._steps <= 60:
                painter.setBrush(QColor(tokens["surface"]))
                gap = 2.0
                for index in range(1, self._steps):
                    x = rect.left() + rect.width() * index / self._steps
                    painter.drawRect(QRectF(x - gap / 2, rect.top(), gap, rect.height()))


class IconButton(QPushButton):
    """A quiet button whose icon this card draws (the schedules' sliders), in its text colour,
    so it follows the theme; its words stay in the tooltip and the accessible name."""

    def __init__(self, icon: str, text: str = "", *, name: str) -> None:
        super().__init__(text)
        self.setObjectName(name)
        self.setProperty("kind", "quiet")
        self.setProperty("homeRunLink", True)
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self._icon = icon
        self._side = 14
        # Room for the icon before the words (home_running_styles).
        self.setProperty("homeRunIcon", "text" if text else "only")

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        extra = self._side + (6 if self.text() else 0)
        return QSize(hint.width() + extra, max(hint.height(), self._side + 8))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        text = self.text()
        super().paintEvent(event)
        with widget_painter(self) as painter:
            colour = self.palette().color(self.foregroundRole())
            left = 6 if text else (self.width() - self._side) / 2
            box = QRectF(left, (self.height() - self._side) / 2, self._side, self._side)
            paint_icon(painter, self._icon, box, colour)


def _control_button(
    text: str, icon: str, position: str, slot: Callable[[], None], name: str
) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("homeRunControl", True)
    button.setProperty("segmentPosition", position)
    button.setProperty("actionIcon", icon)
    set_action_icon(button, icon, size=14)
    button.clicked.connect(lambda _checked=False: slot())
    return button


def _link(text: str, name: str, slot: Callable[[], None]) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("kind", "quiet")
    button.setProperty("homeRunLink", True)
    button.setProperty("actionIcon", NO_ACTION_ICON)
    button.clicked.connect(lambda _checked=False: slot())
    return button


def _object_key(key: str) -> str:
    """``job:scan`` → ``Scan`` and ``run:ab12…`` → ``RunAb12…``: object names for tests and
    tools (the window jobs keep their 0.8.22 names, ``homeJobScanContinueButton``)."""

    head, _, tail = key.partition(":")
    if head == "job":
        return tail.title()
    return head.title() + tail[:8].title()


# -- one job ----------------------------------------------------------------------------------


class JobCard(QFrame):
    """One job: a card in Now; a row in Next (a queued run)."""

    action = Signal(str, str)

    def __init__(self, view: JobView, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeRunningJob")
        self.setProperty("homeRun", True)
        self.view = view
        self._dense = False
        self._now: datetime | None = None
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.tile = Tile(view.icon)
        top.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.name_label = ElidedLabel("homeRunName")
        name_row.addWidget(self.name_label)
        self.state_badge = IconLabel("", "sync")
        name_row.addWidget(self.state_badge, 0)
        name_row.addStretch(1)
        words.addLayout(name_row)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.where_chip = IconLabel("", "server", name="homeRunChip", tone="where", shrinks=True)
        self.writes_chip = IconLabel(
            msg.HOME_CHANGES_FILES(), "edit", name="homeRunChip", tone="write", shrinks=True
        )
        chips.addWidget(self.where_chip)
        chips.addWidget(self.writes_chip)
        chips.addStretch(1)
        self.chips = _plain(QWidget())
        self.chips.setLayout(chips)
        chips.setContentsMargins(0, 0, 0, 0)
        words.addWidget(self.chips)
        top.addLayout(words, 1)
        self.open_link = _link(msg.HOME_RUN_ACTIVITY(), "homeRunOpenButton", self._open)
        self.open_link.setToolTip(msg.HOME_RUN_TIP())
        top.addWidget(self.open_link, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        self.body = _plain(QWidget())
        body = QVBoxLayout(self.body)
        body.setContentsMargins(42, 0, 0, 0)
        body.setSpacing(4)
        self.step_label = ElidedLabel("homeRunStep")
        body.addWidget(self.step_label)
        bar_row = QHBoxLayout()
        bar_row.setSpacing(10)
        self.bar = RunBar()
        bar_row.addWidget(self.bar, 1)
        self.percent_label = _label("", "homeRunPercent")
        bar_row.addWidget(self.percent_label)
        body.addLayout(bar_row)
        self.count_label = ElidedLabel("homeRunCount", style="caption")
        body.addWidget(self.count_label)
        self.current_label = ElidedLabel(
            "homeRunCurrent", style="mono", mode=Qt.TextElideMode.ElideMiddle
        )
        body.addWidget(self.current_label)
        controls = QHBoxLayout()
        controls.setSpacing(0)
        prefix = f"homeJob{_object_key(view.key)}"
        self.pause_button = _control_button(
            msg.HOME_PAUSE(),
            "pause",
            "first",
            lambda: self.action.emit(self.view.key, "pause"),
            f"{prefix}PauseButton",
        )
        self.continue_button = _control_button(
            msg.HOME_CONTINUE(),
            "play",
            "middle",
            lambda: self.action.emit(self.view.key, "continue"),
            f"{prefix}ContinueButton",
        )
        # 0.8.61: Cancel (it asks first) instead of Stop; Stop's keep-the-work is Pause's now.
        self.cancel_button = _control_button(
            msg.HOME_CANCEL(),
            "stop",
            "last",
            lambda: self.action.emit(self.view.key, "cancel"),
            f"{prefix}CancelButton",
        )
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            controls.addWidget(button)
        # 0.8.59: a paused run that can't be cancelled can leave Home (the run is kept).
        self.dismiss_button = _link(
            msg.HOME_DISMISS(),
            f"{prefix}DismissButton",
            lambda: self.action.emit(self.view.key, "dismiss"),
        )
        self.dismiss_button.setToolTip(msg.HOME_DISMISS_NOTE())
        controls.addSpacing(8)
        controls.addWidget(self.dismiss_button)
        controls.addSpacing(10)
        controls.addStretch(1)
        self.note_label = ElidedLabel("homeRunNote", style="caption")
        self.note_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        controls.addWidget(self.note_label)
        self.row_link = _link(msg.HOME_RUN_ACTIVITY(), "homeRunRowOpenButton", self._open)
        self.row_link.setToolTip(msg.HOME_RUN_TIP())
        controls.addWidget(self.row_link)
        body.addLayout(controls)
        self.error_label = _label("", "homeRunError", style="caption")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        body.addWidget(self.error_label)
        layout.addWidget(self.body)
        self.update_view(view)

    def _open(self) -> None:
        self.action.emit(self.view.key, "open")

    def set_dense(self, dense: bool) -> None:
        if dense != self._dense:
            self._dense = dense
            self.update_view(self.view, force=True)

    def show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def update_view(
        self, view: JobView, *, now: datetime | None = None, force: bool = False
    ) -> None:
        previous, self.view = self.view, view
        self._now = now
        dense = self._dense
        lane = view.lane
        if force or previous.state != view.state or self.property("lane") != lane:
            self.setProperty("lane", lane)
            self.setProperty("state", view.state)
            self.setProperty("writes", view.writes)
            self.setProperty("dense", dense)
            self.style().unpolish(self)
            self.style().polish(self)
        margins = (0, 4, 0, 8) if dense or lane == "next" else (13, 12, 14, 12)
        self._layout.setContentsMargins(*margins)
        self.tile.set_icon(
            view.icon, "write" if view.writes else "accent" if view.state == "running" else ""
        )
        self.tile.setFixedSize(*(28, 28) if lane == "next" or dense else (32, 32))
        self.name_label.set_full_text(view.name)
        self.state_badge.set_word(
            _STATE_WORDS[view.state]() if view.state in _STATE_WORDS else view.state.title(),
            _STATE_ICONS.get(view.state, "sync"),
            _STATE_TONES.get(view.state, "neutral"),
        )
        self.state_badge.set_compact(False)
        where = (
            msg.HOME_WAIT_SERVER()
            if view.waits_for_server
            else msg.HOME_RUNNING_SERVER()
            if view.where == "server" and view.state in ACTIVE_STATES
            else msg.HOME_AUTOMATION_SERVER()
            if view.where == "server"
            else msg.HOME_COMPUTER()
        )
        self.where_chip.set_word(where, "server" if view.where == "server" else "computer", "where")
        self.where_chip.set_compact(dense)
        self.writes_chip.setVisible(view.writes)
        self.writes_chip.set_compact(dense)
        self.chips.setVisible(lane == "now" or dense or view.writes)
        self.open_link.setVisible(bool(view.run_id) and not dense and lane == "now")
        self.row_link.setVisible(bool(view.run_id) and not dense and lane == "next")
        step = step_line(view)
        self.step_label.set_full_text(f"└ {step}" if step else "")
        self.step_label.setVisible(bool(step) and not dense and lane == "now")
        percent = view.percent
        show_bar = lane == "now" and (view.done is not None or view.state in ACTIVE_STATES)
        self.bar.setVisible(show_bar)
        self.bar.set_progress(
            percent,
            paused=view.state not in ACTIVE_STATES,
            steps=0 if view.steps is None else view.steps[1],
        )
        self.bar.setAccessibleName(msg.HOME_FILE_PROGRESS(name=view.name))
        self.bar.setAccessibleDescription(
            msg.HOME_PERCENT_SPOKEN(percent=percent)
            if percent is not None
            else msg.HOME_COUNTING_SCOPE()
        )
        self.percent_label.setText("" if percent is None else msg.HOME_PERCENT(value=percent))
        self.percent_label.setVisible(show_bar and percent is not None)
        count = count_line(view, now)
        if lane == "next":
            pieces = [count] if count else []
            if view.state == "queued" and view.after:
                pieces.append(msg.HOME_STARTS_AFTER(job=view.after))
            pieces.append("server" if view.where == "server" else "this computer")
            if view.waits_for_server:
                pieces.append("waits for the server")
            count = " · ".join(pieces)
        elif view.state == "interrupted":
            count = " · ".join(p for p in (count, msg.HOME_PAUSED_CLOSED()) if p)
        elif view.state in {"paused", "stopped"} and view.since is not None:
            count = " · ".join(
                p for p in (count, msg.HOME_PAUSED_AT(when=clock_text(view.since))) if p
            )
        self.count_label.set_full_text(count)
        self.count_label.setVisible(bool(count))
        self.current_label.set_full_text(view.current)
        self.current_label.setVisible(bool(view.current) and not dense and lane == "now")
        self.current_label.setAccessibleName(
            msg.HOME_CURRENT_FILE(file=view.current) if view.current else ""
        )
        self._update_controls(view, dense=dense, lane=lane)
        self.setAccessibleName(
            ". ".join(
                part
                for part in (
                    view.name,
                    _STATE_WORDS[view.state]() if view.state in _STATE_WORDS else view.state,
                    where,
                    msg.HOME_CHANGES_FILES().lower() if view.writes else "",
                    msg.HOME_PERCENT_SPOKEN(percent=percent) if percent is not None else "",
                    count,
                )
                if part
            )
        )

    def _update_controls(self, view: JobView, *, dense: bool, lane: str) -> None:
        small = dense or lane == "next"
        continue_word = msg.HOME_CONTINUE_OPEN() if view.continue_opens else msg.HOME_CONTINUE()
        for button, word, enabled, tip in (
            (self.pause_button, msg.HOME_PAUSE(), view.can_pause, view.pause_tip),
            (self.continue_button, continue_word, view.can_continue, view.continue_tip),
            (self.cancel_button, msg.HOME_CANCEL(), view.can_cancel, view.cancel_tip),
        ):
            # Icon-only where space is short or the control can't act now; the word stays in
            # the tooltip and the accessible name.
            icon_only = dense or (small and not enabled)
            text = "" if icon_only else word
            if button.text() != text:
                button.setText(text)
            button.setEnabled(enabled)
            button.setToolTip(tip if enabled else f"{word}: {tip}")
            button.setAccessibleName(f"{word.rstrip('…')}: {view.name}")
            button.setProperty("small", small)
        primary = view.can_continue and view.state not in ACTIVE_STATES
        if bool(self.continue_button.property("primary")) != primary:
            self.continue_button.setProperty("primary", primary)
            self.continue_button.style().unpolish(self.continue_button)
            self.continue_button.style().polish(self.continue_button)
        note = ""
        show_note = lane == "now" and not dense and view.state in ACTIVE_STATES
        if show_note:
            note = msg.HOME_SAFE_POINT() if view.can_pause or view.can_cancel else msg.HOME_TO_END()
        self.note_label.set_full_text(note)
        self.note_label.setToolTip(msg.HOME_SAFE_NOTE() if show_note else "")
        self.note_label.setVisible(show_note)
        self.dismiss_button.setVisible(view.can_dismiss)
        self.dismiss_button.setAccessibleName(msg.HOME_DISMISS_NAME(name=view.name))


# -- the lanes ----------------------------------------------------------------------------------


class Lane(QFrame):
    """One lane: its heading and count, its items, and its foot."""

    def __init__(self, key: str, title: str, icon: str) -> None:
        super().__init__()
        self.setObjectName("homeRunningLane")
        self.setProperty("homeRun", True)
        self.setProperty("lane", key)
        self.setAccessibleName(title)
        self.key = key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.icon = IconLabel("", icon, name="homeRunLaneIcon")
        head.addWidget(self.icon)
        self.title = _label(title.upper(), "homeRunLaneTitle", style="label")
        self.title.setAccessibleName(title)
        head.addWidget(self.title)
        self.count = _label("0", "homeRunLaneCount")
        self.count.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        head.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        self.head = head
        layout.addLayout(head)
        self.items = QVBoxLayout()
        self.items.setSpacing(10)
        layout.addLayout(self.items)
        layout.addStretch(1)
        self.foot = QVBoxLayout()
        self.foot.setSpacing(2)
        layout.addLayout(self.foot)

    def set_count(self, count: int) -> None:
        self.count.setText(msg.HOME_NUMBER(value=count))
        self.count.setAccessibleName(msg.HOME_LANE_COUNT(count=count, name=self.accessibleName()))

    def set_divider(self, divider: str) -> None:
        if self.property("divider") != divider:
            self.setProperty("divider", divider)
            # 0.9.9: a frame takes the room of its new border only when it hears of the change.
            restyle(self)


# 0.8.61: how many finished jobs' cards Running and next keeps for the next jobs.
SPARE_CARDS = 6


def _clear(layout: QVBoxLayout, keep: Sequence[QWidget] = ()) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = None if item is None else item.widget()
        if widget is not None and widget not in keep:
            widget.hide()
            widget.deleteLater()
        elif widget is not None:
            widget.hide()


_SCHEDULE_LABELS = {
    item.text: item
    for item in (
        msg.HOME_MANIFEST,
        msg.HOME_INTAKE_CHECK,
        msg.HOME_APPLICATION_CHECK,
        msg.HOME_SQLITE_CHECK,
        msg.HOME_DEEP_CHECK,
        msg.HOME_ACCURACY_CHECK,
        overview.PLAYER_HISTORY,
        overview.PLAYER_RETRY,
        msg.HOME_MOOD_KEY,
        msg.HOME_TEMPO_KEY,
        msg.HOME_MOOD,
        msg.HOME_DAILY,
        msg.HOME_WEEKLY_CADENCE,
        msg.HOME_HOURLY,
        msg.HOME_HASHES,
        msg.HOME_READS_ONLY,
    )
}


def _schedule_text(source: str) -> str:
    item = _SCHEDULE_LABELS.get(source)
    return item() if item is not None else source


def _where_label(where: str) -> str:
    if not viewing_draft():
        return where
    return {
        "server": msg.HOME_SERVER,
        "this computer": msg.HOME_COMPUTER,
        "waits for the server": msg.HOME_WAIT_SERVER,
    }[where]()


class ScheduleRow(QFrame):
    """One scheduled check under Later: its kind, how often and where, and when."""

    _ICONS: Final = {
        "Intake check": "inbox",
        "Deep check-up": "pulse",
        "Library manifest check": "list",
        "Monthly accuracy report": "report",
        "Application update check": "sync",
        "SQLite update check": "sync",
        # 0.8.64: the overnight measurement (named by what it measures).
        "Mood, tempo and key": "spark",
        "Tempo and key": "spark",
        "Mood": "spark",
    }

    def __init__(
        self,
        check: ScheduledCheck,
        *,
        where: str,
        now: datetime,
        on_settings: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.setObjectName("homeScheduleRow")
        self.setProperty("homeRun", True)
        self.check = check
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(10)
        layout.addWidget(Tile(self._ICONS.get(check.label, "clock"), side=28))
        words = QVBoxLayout()
        words.setSpacing(1)
        label = _schedule_text(check.label)
        words.addWidget(WrappedLabel(label, "homeScheduleName"))
        detail = " · ".join(
            p
            for p in (
                _schedule_text(check.cadence),
                _schedule_text(check.note),
                _where_label(where),
            )
            if p
        )
        words.addWidget(WrappedLabel(detail, "homeScheduleDetail", style="caption"))
        layout.addLayout(words, 1)
        when = QVBoxLayout()
        when.setSpacing(0)
        self.time_label = _label(clock_text(check.at), "homeScheduleTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.day_label = _label(day_words(check.at, now), "homeScheduleDay", style="caption")
        self.day_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        when.addWidget(self.time_label)
        when.addWidget(self.day_label)
        when.addStretch(1)
        layout.addLayout(when)
        settings = IconButton("sliders", name="homeScheduleSettingsButton")
        settings.setToolTip(msg.HOME_SCHEDULE_FOR(name=label))
        settings.setAccessibleName(msg.HOME_SCHEDULE_FOR(name=label))
        settings.clicked.connect(lambda _checked=False: on_settings(check.destination))
        layout.addWidget(settings)
        self.setAccessibleName(
            msg.HOME_SCHEDULE_NAME(
                name=label,
                day=day_words(check.at, now),
                time=clock_text(check.at),
                detail=detail,
            )
        )


# -- the card -----------------------------------------------------------------------------------


class RunningPanel(QFrame):
    """Home's Running and next card (see the module)."""

    control_requested = Signal(str, str)
    destination_requested = Signal(str)
    next_step_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._defer_rows = False
        self._job_frames = DeferredSteps(self)
        self._runtime_frames = DeferredSteps(self)
        self.setObjectName("homeRunningJobs")
        self.setAccessibleName(msg.HOME_JOBS())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.header = _plain(QWidget(), "homeRunningHeader")
        head = QHBoxLayout(self.header)
        head.setContentsMargins(20, 14, 16, 12)
        head.setSpacing(8)
        heading = QLabel(msg.HOME_JOBS())
        heading.setObjectName("homePanelHeading")
        head.addWidget(heading)
        self.badges: dict[str, IconLabel] = {}
        for key, icon, tone in (
            ("running", "sync", "accent"),
            ("paused", "pause", "hold"),
            ("queued", "layers", "neutral"),
            ("idle", "check", "ok"),
        ):
            badge = IconLabel("", icon, tone=tone)
            badge.hide()
            self.badges[key] = badge
            head.addWidget(badge)
        head.addStretch(1)
        self.server_label = ElidedLabel("homeRunServer", style="caption")
        self.server_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.server_label, 2)
        self.activity_button = QPushButton(msg.HOME_ACTIVITY())
        self.activity_button.setObjectName("homeRunActivityButton")
        self.activity_button.setProperty("kind", "quiet")
        self.activity_button.setProperty("actionIcon", "history")
        set_action_icon(self.activity_button, "history", size=16)
        self.activity_button.setToolTip(msg.HOME_OPEN_JOBS())
        self.activity_button.setAccessibleName(msg.HOME_RECENT_JOBS())
        self.activity_button.clicked.connect(lambda: self.destination_requested.emit("server_runs"))
        head.addWidget(self.activity_button)
        outer.addWidget(self.header)

        self.lanes_box = _plain(QWidget(), "homeRunningLanes")
        # The lanes never hold Home wider than its window: the card is as narrow as its widest
        # lane (stacked), and the lanes sit side by side only when all three fit.
        self.lanes_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.grid = QGridLayout(self.lanes_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(0)
        self.now_lane = Lane("now", msg.HOME_LANE_NOW(), "sync")
        self.next_lane = Lane("next", msg.HOME_LANE_NEXT(), "arrow")
        self.later_lane = Lane("later", msg.HOME_LATER(), "clock")
        self.schedules_link = IconButton(
            "sliders", msg.HOME_SCHEDULES(), name="homeRunSchedulesButton"
        )
        self.schedules_link.clicked.connect(self._schedules)
        self.schedules_link.setToolTip(msg.HOME_SCHEDULES_OPEN() + ".")
        self.schedules_link.setAccessibleName(msg.HOME_SCHEDULES_OPEN())
        self.later_lane.head.addWidget(self.schedules_link)
        outer.addWidget(self.lanes_box)

        # Now's quiet state: nothing started, here or on the server.
        self.calm = _plain(QFrame(), "homeRunCalm")
        calm = QHBoxLayout(self.calm)
        calm.setContentsMargins(14, 12, 14, 12)
        calm.setSpacing(12)
        calm.addWidget(Tile("done", side=40, tone="ok"))
        calm_words = QVBoxLayout()
        calm_words.setSpacing(2)
        self.calm_title = _label(msg.HOME_NO_JOBS(), "homeRunCalmTitle")
        calm_words.addWidget(self.calm_title)
        self.calm_detail = ElidedLabel("homeRunCalmDetail", style="caption")
        calm_words.addWidget(self.calm_detail)
        calm.addLayout(calm_words, 1)
        self.calm.setAccessibleName(msg.HOME_NO_JOBS())
        self.soon = _plain(QWidget(), "homeRunSoon")
        soon = QHBoxLayout(self.soon)
        soon.setContentsMargins(14, 0, 2, 0)
        soon.setSpacing(10)
        soon_icon = IconLabel("", "clock", name="homeRunSoonIcon")
        soon.addWidget(soon_icon, 0, Qt.AlignmentFlag.AlignTop)
        soon_words = QVBoxLayout()
        soon_words.setSpacing(1)
        self.soon_title = ElidedLabel("homeRunSoonTitle")
        soon_words.addWidget(self.soon_title)
        self.soon_detail = ElidedLabel("homeRunSoonDetail", style="caption")
        soon_words.addWidget(self.soon_detail)
        soon.addLayout(soon_words, 1)

        # Next's quiet state: a new library's first step as a card, and nothing queued.
        # A child from the start (0.9.11), so its button keeps its place in the tab order.
        self.step_card = _plain(QFrame(self), "homeRunStepCard")
        self.step_card.hide()
        step = QVBoxLayout(self.step_card)
        step.setContentsMargins(14, 12, 14, 12)
        step.setSpacing(6)
        self.step_caption = _label(msg.HOME_STEP_CAPTION(), "homeRunStepCaption", style="label")
        step.addWidget(self.step_caption)
        step_row = QHBoxLayout()
        step_row.setSpacing(10)
        self.step_tile = Tile("identify", side=32, tone="accent")
        step_row.addWidget(self.step_tile, 0, Qt.AlignmentFlag.AlignTop)
        step_words = QVBoxLayout()
        step_words.setSpacing(2)
        # 0.9.11: whole sentences, on as many lines as they need (what a lookup sends, too).
        self.step_title = _label("", "homeRunStepTitle")
        self.step_title.setWordWrap(True)
        step_words.addWidget(self.step_title)
        self.step_detail = _label("", "homeRunStepDetail", style="caption")
        self.step_detail.setWordWrap(True)
        step_words.addWidget(self.step_detail)
        step_row.addLayout(step_words, 1)
        step.addLayout(step_row)
        button_row = QHBoxLayout()
        button_row.setContentsMargins(42, 0, 0, 0)
        self.step_button = QPushButton()
        self.step_button.setObjectName("homeRunNextStepButton")
        self.step_button.clicked.connect(self.next_step_requested)
        button_row.addWidget(self.step_button)
        button_row.addStretch(1)
        step.addLayout(button_row)
        self.empty_queue = _plain(QWidget(), "homeRunEmptyQueue")
        empty = QHBoxLayout(self.empty_queue)
        empty.setContentsMargins(2, 0, 2, 0)
        empty.setSpacing(10)
        empty.addWidget(
            IconLabel("", "layers", name="homeRunEmptyIcon"), 0, Qt.AlignmentFlag.AlignTop
        )
        empty_words = QVBoxLayout()
        empty_words.setSpacing(1)
        empty_words.addWidget(_label(msg.HOME_EMPTY_QUEUE(), "homeRunEmptyTitle"))
        empty_note = _label(
            msg.HOME_EMPTY_QUEUE_NOTE(),
            "homeRunEmptyDetail",
            style="caption",
        )
        empty_note.setWordWrap(True)
        empty_words.addWidget(empty_note)
        empty.addLayout(empty_words, 1)

        self.later_more = _link("", "homeRunLaterMoreButton", self._toggle_later)
        self.done_title = _plain(QWidget(), "homeRunDoneHead")
        done_head = QHBoxLayout(self.done_title)
        done_head.setContentsMargins(0, 0, 0, 0)
        done_head.setSpacing(6)
        done_head.addWidget(IconLabel("", "check", name="homeRunLaneIcon"))
        done_head.addWidget(_label(msg.HOME_DONE_TODAY(), "homeRunLaneTitle", style="label"))
        self.done_count = _label("0", "homeRunLaneCount")
        done_head.addWidget(self.done_count)
        done_head.addStretch(1)

        self._cards: dict[str, JobCard] = {}
        self._order: tuple[str, ...] = ()
        self._views: tuple[JobView, ...] = ()
        self._runtime: HomeRuntime | None = None
        self._runtime_read = False
        self._step: Any = None
        # 0.8.61: how often the lanes' cards were placed again and how many cards were built
        # (tests count them), and the cards kept for the next jobs.
        self.rebuilds = 0
        self.cards_built = 0
        self._spare_cards: list[JobCard] = []
        self._later_open = False
        self._quiet_shape: tuple[object, ...] = ()
        self._dense = False
        self._available = 0
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        self._columns = 3
        self._arranged = -1
        self._arrange(3)
        self._render_runtime()
        self._render_jobs()

    # -- facts in ---------------------------------------------------------------------------

    @property
    def views(self) -> tuple[JobView, ...]:
        return self._views

    def set_jobs(self, views: Sequence[JobView], now: datetime | None = None) -> None:
        views = tuple(views)
        if views == self._views:
            self.tick(now)
            return
        self._views = views
        self._render_jobs(now)

    def set_runtime(self, runtime: HomeRuntime | None, now: datetime | None = None) -> None:
        self._runtime = runtime
        self._runtime_read = runtime is not None
        self._render_runtime(now)
        self._render_jobs(now)

    def refresh_runtime(self, runtime: HomeRuntime, now: datetime | None = None) -> None:
        """A new read whose schedule and Done today are unchanged: only the header follows."""

        self._runtime = runtime
        self._runtime_read = True
        self._render_header(now)

    def set_next_step(self, step: Any) -> None:
        """A new library's first step (``home_workspace.NextStep``), None for any other.

        0.8.61: the same step draws nothing (each Library summary hands the counts over)."""

        if step == self._step:
            return
        self._step = step
        self._render_jobs()

    def show_error(self, key: str, text: str) -> None:
        card = self._cards.get(key)
        if card is not None:
            card.show_error(text)

    def tick(self, now: datetime | None = None) -> None:
        """Refresh what moves with the clock: ages, countdowns and the time left."""

        for card in self._cards.values():
            if card.view.state in {*ACTIVE_STATES, "queued"} and (
                card.view.eta_seconds is not None or card.view.since is not None
            ):
                card.update_view(card.view, now=now)
        self._render_header(now)

    def card(self, key: str) -> JobCard | None:
        return self._cards.get(key)

    def cards(self) -> tuple[JobCard, ...]:
        return tuple(self._cards[key] for key in self._order if key in self._cards)

    @property
    def dense(self) -> bool:
        return self._dense

    @property
    def stacked(self) -> bool:
        return self._columns == 1

    # -- layout -----------------------------------------------------------------------------

    def set_available_width(self, width: int) -> None:
        """The width Home has for the card (its window's, not its own: a card's widest parts
        could otherwise hold it wider than the window and never let it go dense)."""

        if width != self._available:
            self._available = width
            self._width_timer.start()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _follow_width(self) -> None:
        width = self.width()
        if self._available > 0:
            width = min(width, self._available) if width > 0 else self._available
        self._apply_width(width)

    def _apply_width(self, width: int) -> None:
        threshold = width_with_scrollbar_room(self, DENSE_BELOW) if self._dense else DENSE_BELOW
        dense = width < threshold
        self._fit_columns(width)
        if dense != self._dense:
            self._dense = dense
            for card in self._cards.values():
                card.set_dense(dense)
            for badge in self.badges.values():
                badge.set_compact(dense)
            self._render_runtime()
            self._render_jobs()

    def _lanes_need(self) -> int:
        """The width the three lanes need side by side (each at its narrowest)."""

        return sum(
            lane.minimumSizeHint().width()
            for lane in (self.now_lane, self.next_lane, self.later_lane)
        )

    def _fit_columns(self, width: int | None = None) -> None:
        if width is None:
            width = self.width() if self._available <= 0 else min(self.width(), self._available)
        lanes = (self.now_lane, self.next_lane, self.later_lane)
        widest = max(lane.minimumSizeHint().width() for lane in lanes)
        if self.lanes_box.minimumWidth() != widest:
            self.lanes_box.setMinimumWidth(widest)
        columns = 3 if width >= max(LANES_FROM, self._lanes_need()) else 1
        if columns != self._columns:
            self._arrange(columns)

    def _arrange(self, columns: int) -> None:
        if columns == self._arranged:
            return
        self._arranged = self._columns = columns
        for lane in (self.now_lane, self.next_lane, self.later_lane):
            self.grid.removeWidget(lane)
        if columns == 3:
            for index, (lane, stretch) in enumerate(
                ((self.now_lane, 3), (self.next_lane, 2), (self.later_lane, 2))
            ):
                self.grid.addWidget(lane, 0, index)
                self.grid.setColumnStretch(index, stretch)
                lane.set_divider("left" if index else "none")
        else:
            for index, lane in enumerate((self.now_lane, self.next_lane, self.later_lane)):
                self.grid.addWidget(lane, index, 0)
                lane.set_divider("top" if index else "none")
            for index in range(3):
                self.grid.setColumnStretch(index, int(index == 0))
        for lane in (self.now_lane, self.next_lane, self.later_lane):
            lane.show()

    # -- rendering --------------------------------------------------------------------------

    def _server_up(self) -> bool:
        runtime = self._runtime
        return runtime is not None and runtime.writer == API_SERVER

    def _render_header(self, now: datetime | None = None) -> None:
        views = self._views
        counts = {
            "running": sum(view.state in ACTIVE_STATES for view in views),
            "paused": sum(view.state in {"paused", "stopped", "interrupted"} for view in views),
            "queued": sum(view.state == "queued" for view in views),
        }
        words = {key: _STATE_WORDS[key]().lower() for key in counts}
        for key, count in counts.items():
            badge = self.badges[key]
            badge.compact_text = msg.HOME_NUMBER(value=count)
            badge.set_word(
                f"{msg.HOME_NUMBER(value=count)} {words[key]}",
                badge._icon,
                badge.property("tone") or "",
            )
            badge.setVisible(count > 0)
        idle = self.badges["idle"]
        idle.set_word(msg.HOME_NOTHING_RUNNING(), "check", "ok")
        idle.setVisible(not any(counts.values()) and self._runtime_read)
        runtime = self._runtime
        if runtime is None:
            text = msg.HOME_READING_SERVER()
        else:
            checked = msg.HOME_CHECKED(age=ago(runtime.checked_at, now))
            if runtime.writer == API_SERVER:
                parts = [msg.HOME_CONNECTED()]
                if runtime.server_version:
                    parts.append(f"v{runtime.server_version}")
                if not runtime.runs:
                    parts.append(msg.HOME_IDLE())
                parts.append(checked)
            else:
                parts = [msg.HOME_SERVER_INACTIVE(), checked]
            text = " · ".join(parts)
        self.server_label.set_full_text(text)
        self.server_label.setVisible(not self._dense or runtime is None)
        if self._dense:
            self.activity_button.setText("")
        else:
            self.activity_button.setText(msg.HOME_ACTIVITY())

    def _render_runtime(self, now: datetime | None = None) -> None:
        steps = self._runtime_steps(now)
        if self._defer_rows and self.isVisible():
            self._runtime_frames.replace(steps)
        else:
            self._runtime_frames.clear()
            for _ in steps:
                pass

    def _runtime_steps(self, now: datetime | None) -> Generator[None, None, None]:
        moment = now or datetime.now(UTC)
        runtime = self._runtime
        scheduled = () if runtime is None else runtime.scheduled
        server_up = self._server_up()
        rows = DENSE_LATER_ROWS if self._dense else LATER_ROWS
        shown = scheduled if self._later_open else scheduled[:rows]
        box = _plain(QWidget())
        published = False
        try:
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(0)
            for index, check in enumerate(shown):
                row = ScheduleRow(
                    check,
                    where=self._where_words(check, server_up),
                    now=moment,
                    on_settings=self.destination_requested.emit,
                )
                row.setProperty("last", index == len(shown) - 1)
                box_layout.addWidget(row)
                yield
            with showing_together(self.later_lane, enabled=True):
                _clear(self.later_lane.items)
                _clear(self.later_lane.foot, keep=(self.later_more,))
                if runtime is None:
                    placeholder = _label(
                        msg.HOME_READING_SCHEDULE(), "homeRunReading", style="caption"
                    )
                    self.later_lane.items.addWidget(placeholder)
                elif not scheduled:
                    none = _label(msg.HOME_NONE_SCHEDULED(), "homeRunReading", style="caption")
                    none.setWordWrap(True)
                    self.later_lane.items.addWidget(none)
                if shown:
                    self.later_lane.items.addWidget(box)
                    box.show()
                    published = True
        finally:
            if not published:
                with suppress(RuntimeError):
                    box.deleteLater()
        self.later_lane.set_count(len(scheduled))
        rest = scheduled[rows:]
        if rest and not self._later_open:
            first = rest[0]
            self.later_more.setText(
                msg.HOME_MORE_JOBS(
                    n=len(rest),
                    name=_schedule_text(first.label),
                    day=_lower_day(day_words(first.at, moment)),
                    time=clock_text(first.at),
                )
            )
            self.later_more.setAccessibleName(msg.HOME_MORE_SCHEDULED(n=len(rest)))
        elif self._later_open and len(scheduled) > rows:
            self.later_more.setText(msg.HOME_FEWER() + " ▴")
            self.later_more.setAccessibleName(msg.HOME_FEWER_SCHEDULED())
        if len(scheduled) > rows:
            self.later_lane.foot.addWidget(self.later_more)
            self.later_more.show()
        else:
            self.later_more.hide()
        yield
        yield from self._done_steps(moment)
        self._render_header(now)

    def _where_words(self, check: ScheduledCheck, server_up: bool) -> str:
        if check.runs_on == "this_computer":
            return "this computer"
        if check.runs_on == "writer":
            return "server" if server_up else "this computer"
        return "server" if server_up else "waits for the server"

    def _done_steps(self, now: datetime) -> Generator[None, None, None]:
        foot = self.now_lane.foot
        _clear(foot, keep=(self.done_title,))
        done = () if self._runtime is None else self._runtime.done_today
        if not done:
            self.done_title.hide()
            return
        self.done_count.setText(msg.HOME_NUMBER(value=len(done)))
        foot.addWidget(self.done_title)
        self.done_title.show()
        for card in done:
            finished = _stamp(card.finished_at) or now
            row = _plain(QWidget(), "homeRunDoneRow")
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            layout.addWidget(IconLabel("", "done", name="homeRunDoneIcon"))
            layout.addWidget(_label(clock_text(finished), "homeRunDoneTime", style="caption"))
            name = run_label(card.name or run_kind(card.operation).done_title)
            title = _label(name, "homeRunDoneName")
            title.setWordWrap(True)
            layout.addWidget(title, 2)
            where = _where_label(
                "server" if card.transport in SERVER_TRANSPORTS else "this computer"
            )
            amount = (
                f"{msg.HOME_NUMBER(value=card.total)} {_unit(card.unit)}"
                if card.total is not None and card.unit
                else ""
            )
            detail = _label(
                " · ".join(filter(None, (amount, where))), "homeRunDoneDetail", style="caption"
            )
            detail.setWordWrap(True)
            layout.addWidget(detail, 1)
            row.setAccessibleName(
                msg.HOME_DONE_AT(time=clock_text(finished), name=name, amount=amount, where=where)
            )
            foot.addWidget(row)
            row.show()
            yield

    def defer_updates(self) -> None:
        self._defer_rows = True

    def cancel_updates(self) -> None:
        self._job_frames.clear()
        self._runtime_frames.clear()

    def _render_jobs(self, now: datetime | None = None) -> None:
        steps = self._job_steps(now)
        if self._defer_rows and self.isVisible():
            self._job_frames.replace(steps)
        else:
            self._job_frames.clear()
            for _ in steps:
                pass

    def _job_steps(self, now: datetime | None) -> Generator[None, None, None]:
        moment = now or datetime.now(UTC)
        views = self._views
        now_views = [view for view in views if view.lane == "now"]
        next_views = [view for view in views if view.lane == "next"]
        order = tuple(view.key for view in now_views) + tuple(view.key for view in next_views)
        lanes = {view.key: view.lane for view in views}
        rebuild = order != self._order or any(
            self._cards[key].view.lane != lanes[key] for key in order if key in self._cards
        )
        # 0.8.61: cards and quiet parts that move are shown together, so Home is laid out once,
        # not once per card (each follow of the window rebuilt the lanes while start-up jobs
        # came and went: up to 3.9 s on a 300k library).
        moves = rebuild or self._quiet_shape_of(now_views, next_views) != self._quiet_shape
        prepared: dict[str, JobCard] = {}
        try:
            if self._defer_rows and rebuild and self.isVisible():
                retained = {
                    key for key, card in self._cards.items() if lanes.get(key) == card.view.lane
                }
                reusable = min(
                    SPARE_CARDS, len(self._spare_cards) + len(self._cards) - len(retained)
                )
                for view in (*now_views, *next_views):
                    if view.key in retained:
                        continue
                    if reusable:
                        reusable -= 1
                    else:
                        prepared[view.key] = self._create_job_card(view)
                        yield
            with showing_together(self.lanes_box, enabled=moves):
                if rebuild:
                    self._rebuild(now_views, next_views, prepared)
                for view in views:
                    card = self._cards.get(view.key)
                    if card is not None:
                        card.set_dense(self._dense)
                        card.update_view(view, now=moment)
                self._render_quiet(now_views, next_views, moment)
        finally:
            for unused in prepared.values():
                with suppress(RuntimeError):
                    unused.deleteLater()
        self.rebuilds += int(rebuild)
        self._fit_columns()
        self.now_lane.set_count(len(now_views))
        step_shown = self._step is not None
        self.next_lane.set_count(len(next_views) + int(step_shown))
        self._render_header(now)

    def _create_job_card(self, view: JobView) -> JobCard:
        card = JobCard(view)
        card.action.connect(self.control_requested)
        card.set_dense(self._dense)
        self.cards_built += 1
        return card

    def _rebuild(
        self, now_views: list[JobView], next_views: list[JobView], prepared: dict[str, JobCard]
    ) -> None:
        # The cards that stay are moved, never deleted (only those no longer wanted are).
        keep = (self.calm, self.soon, self.step_card, self.empty_queue, *self._cards.values())
        _clear(self.now_lane.items, keep=keep)
        _clear(self.next_lane.items, keep=keep)
        wanted = {view.key for view in (*now_views, *next_views)}
        for key in tuple(self._cards):
            card = self._cards[key]
            if key not in wanted or card.view.lane != next(
                (view.lane for view in (*now_views, *next_views) if view.key == key), card.view.lane
            ):
                card.hide()
                del self._cards[key]
                # 0.8.61: kept for the next job instead of built again (a new card is polished
                # widget by widget when shown: start-up's jobs came and went every second).
                if len(self._spare_cards) < SPARE_CARDS:
                    self._spare_cards.append(card)
                else:
                    card.deleteLater()
        for lane, views in ((self.now_lane, now_views), (self.next_lane, next_views)):
            for view in views:
                existing = self._cards.get(view.key)
                if existing is None:
                    if self._spare_cards:
                        card = self._spare_cards.pop()
                        card.show_error("")
                        card.set_dense(self._dense)
                        card.update_view(view, force=True)
                    elif view.key in prepared:
                        card = prepared.pop(view.key)
                    else:
                        card = self._create_job_card(view)
                    self._cards[view.key] = card
                else:
                    card = existing
                lane.items.addWidget(card)
                card.show()
        self._order = tuple(view.key for view in (*now_views, *next_views))
        self._quiet_shape = ()

    def _quiet_shape_of(
        self, now_views: list[JobView], next_views: list[JobView]
    ) -> tuple[object, ...]:
        """Which quiet parts Now and Next show, and where (``_render_quiet``)."""

        runtime = self._runtime
        upcoming = () if runtime is None else runtime.scheduled
        first = upcoming[0] if upcoming and not now_views and self._runtime_read else None
        return (bool(now_views), first is not None, self._step, not next_views)

    def _render_quiet(
        self, now_views: list[JobView], next_views: list[JobView], now: datetime
    ) -> None:
        """Now's and Next's quiet parts. Their place changes only when the lanes' shape does;
        each follow of the window refreshes only their words (the countdown, the age)."""

        runtime = self._runtime
        upcoming = () if runtime is None else runtime.scheduled
        first = upcoming[0] if upcoming and not now_views and self._runtime_read else None
        step = self._step
        shape = self._quiet_shape_of(now_views, next_views)
        if shape != self._quiet_shape:
            self._quiet_shape = shape
            now_items = self.now_lane.items
            next_items = self.next_lane.items
            for layout, widget in (
                (now_items, self.calm),
                (now_items, self.soon),
                (next_items, self.step_card),
                (next_items, self.empty_queue),
            ):
                layout.removeWidget(widget)
                widget.hide()
            if not now_views:
                now_items.addWidget(self.calm)
                self.calm.show()
                if first is not None:
                    now_items.addWidget(self.soon)
                    self.soon.show()
            if step is not None:
                self._show_step(step, highlighted=not next_views)
                next_items.addWidget(self.step_card)
                self.step_card.show()
            if not next_views:
                next_items.addWidget(self.empty_queue)
                self.empty_queue.show()
        if not now_views:
            if not self._runtime_read:
                # This window's jobs are known at once; the server's after the first read.
                self.calm_detail.set_full_text(msg.HOME_CHECKING_SERVER())
            else:
                quiet = msg.HOME_EMPTY_SERVER() if self._server_up() else msg.HOME_EMPTY_DOWN()
                checked = (
                    ""
                    if runtime is None
                    else " · " + msg.HOME_CHECKED(age=ago(runtime.checked_at, now))
                )
                self.calm_detail.set_full_text(quiet + checked)
        if first is not None:
            where = self._where_words(first, self._server_up())
            self.soon_title.set_full_text(
                msg.HOME_NEXT_SCHEDULED(
                    name=_schedule_text(first.label),
                    day=_lower_day(day_words(first.at, now)),
                    time=clock_text(first.at),
                )
            )
            on = (
                msg.HOME_ON_SERVER()
                if where == "server"
                else msg.HOME_ON_COMPUTER()
                if where == "this computer"
                else msg.HOME_WAITS_AUTOMATION()
            )
            self.soon_detail.set_full_text(
                " · ".join(p for p in (countdown(first.at, now), on, first.note) if p)
            )

    def _show_step(self, step: Any, *, highlighted: bool) -> None:
        from beatneat.ui.home_workspace import next_step_icon

        icon = next_step_icon(step)
        self.step_title.setText(step.title)
        self.step_detail.setText(
            step.detail if highlighted else msg.HOME_NEXT_BEST(detail=step.detail)
        )
        self.step_tile.set_icon(icon, "accent")
        self.step_button.setText(step.button)
        self.step_button.setProperty("actionIcon", icon)
        set_action_icon(self.step_button, icon, size=16)
        self.step_button.setAccessibleName(msg.HOME_STEP_NAME(button=step.button))
        self.step_button.setToolTip(step.detail)
        self.step_caption.setVisible(highlighted)
        kind = "primary" if highlighted else ""
        if self.step_button.property("kind") != kind:
            self.step_button.setProperty("kind", kind)
            self.step_button.style().unpolish(self.step_button)
            self.step_button.style().polish(self.step_button)
        if self.step_card.property("highlighted") != highlighted:
            self.step_card.setProperty("highlighted", highlighted)
            self.step_card.style().unpolish(self.step_card)
            self.step_card.style().polish(self.step_card)

    def _toggle_later(self) -> None:
        self._later_open = not self._later_open
        self._render_runtime()

    def _schedules(self) -> None:
        scheduled = () if self._runtime is None else self._runtime.scheduled
        self.destination_requested.emit(scheduled[0].destination if scheduled else "manifest")


__all__ = [
    "DENSE_BELOW",
    "LANES_FROM",
    "ElidedLabel",
    "JobCard",
    "JobView",
    "RunBar",
    "RunningPanel",
    "ago",
    "clock_text",
    "count_line",
    "countdown",
    "day_words",
    "eta_words",
    "local_view",
    "other_view",
    "server_view",
    "step_line",
]

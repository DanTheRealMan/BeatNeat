"""How far one Inbox folder is: the numbers of its run, the way of its songs and what stopped it.

The run may count the songs that have a step behind them (``path``), or the songs that stand at
each step (``folder``). Both become the same numbers here, so the page never adds them up itself.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QLabel, QProgressBar

from beatneat.messages import display_number, display_time
from beatneat.ui import messages_inbox as m
from beatneat.ui.activity_strip import StripStatusLabel
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.inbox_look import (
    Badge,
    Button,
    Card,
    Node,
    Path,
    Plain,
    Words,
    bold,
    column,
    joined,
    led,
    level,
    line,
)
from beatneat.ui.wrapping_row import EqualColumnsLayout

type Row = Mapping[str, Any]
type Kind = Literal["", "away", "paused", "stopped", "many"]


class InboxStrip(Plain):
    """The current check only, even when another page is open."""

    def __init__(self, status: StripStatusLabel) -> None:
        super().__init__()
        self._status = status
        self._hid_ready = False
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumWidth(140)
        self.bar.setMinimumWidth(44)
        self.waits = QLabel()
        self.waits.setWordWrap(True)
        self.setLayout(line(self.label, self.bar, self.waits, spacing=10))
        self.hide()

    def refresh(self) -> None:
        from beatneat.automation.inbox_run import live_progress

        self.update_run(live_progress())

    def update_run(self, state: Row) -> None:
        ready = self._status.property("initialReady") and self._status.revision == 0
        if ready and state.get("total") and not self._status.isHidden():
            self._status.hide()
            self._hid_ready = True
        elif self._hid_ready and (not ready or not state.get("total")):
            self._status.show()
            self._hid_ready = False
        if not state.get("total"):
            self.hide()
            return
        waits = int(state.get("waits", 0))
        filed = int(state.get("filed", 0))
        total = int(state["total"]) - waits - int(state.get("removed", 0))
        text = m.INBOX_STRIP_FILED(n=display_number(filed), total=display_number(total))
        self.label.setText(text)
        self.bar.setAccessibleName(text)
        self.bar.setVisible(total > 0)
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(filed)
        self.waits.setText(m.INBOX_COUNT_WAITS(n=waits))
        self.waits.setVisible(waits > 0)
        self.show()


STAGES: Final = (
    ("landed", m.INBOX_ARRIVED, "arrive"),
    ("name", m.INBOX_IDENTIFIED, "identify"),
    ("compare", m.INBOX_COMPARED, "copies"),
    ("measure", m.INBOX_MEASURED, "measure"),
    ("write", m.INBOX_TAGS, "tags"),
    ("file", m.INBOX_DONE, "folder"),
    ("playlist", m.INBOX_IN_LIST, "playlist"),
)
_PAUSES: Final = frozenset({"person", "screen"})
_STOPS: Final = frozenset({"failed", "failures", "space", "permission", "interrupted", "stopped"})


def clock(value: object) -> str:
    """A moment of the run as the time of day; words of the service stay as they are."""

    text = str(value or "")
    try:
        return display_time(datetime.fromisoformat(text).astimezone()) if len(text) > 8 else text
    except ValueError:
        return text


@dataclass(frozen=True)
class Progress:
    """One folder's status in the numbers and words of the page."""

    kind: Kind = ""
    reason: str = ""
    message: str = ""
    total: int = 0
    # Songs that have a step behind them, and songs that wait for an answer at it.
    reached: Mapping[str, int] = field(default_factory=dict)
    held: Mapping[str, int] = field(default_factory=dict)
    waits: int | None = None
    filed: int = 0
    way: int = 0
    left: str = ""
    next: str = ""
    since: str = ""
    running: bool = False
    live: bool = False
    can_file: bool = False
    percent: int | None = None

    @property
    def counted(self) -> bool:
        return bool(self.reached)


def progress(info: Row) -> Progress:
    counts = {str(key): int(value) for key, value in (info.get("counts") or {}).items()}
    live = "states" in info
    states = info.get("states") or {}
    if live:
        # A song standing at "file" might still need the playlist. Step counts include
        # earlier checks and skipped steps, so they cannot tell us how many were filed.
        counts = {}
    total = int(info.get("total") or counts.get("landed") or max(counts.values(), default=0))
    filed = counts.get("file", 0)
    waits = info.get("waits")
    way = info.get("way")
    if live:
        waits = int(states.get("waits", 0))
        way = int(states.get("working", 0)) + int(states.get("arriving", 0))
        filed = int(states.get("filed", 0))
    reason = str(info.get("reason") or "")
    kind: Kind = ""
    if reason == "away":
        kind = "away"
    elif reason == "daily_limit":
        kind = "many"
    elif reason in _STOPS:
        kind = "stopped"
    elif info.get("paused") or reason in _PAUSES:
        kind = "paused"
    left = str(info.get("time_left") or "")
    seconds = info.get("seconds_left")
    if not left and isinstance(seconds, int | float) and seconds > 0:
        minutes = round(seconds / 60)
        left = m.INBOX_LEFT_MINUTES(n=minutes) if minutes else m.INBOX_LEFT_SOON()
    meter = info.get("progress") or {}
    percent = None
    if meter.get("total") and isinstance(meter.get("done"), int):
        percent = 100 * meter["done"] // meter["total"]
    if live and not info.get("running"):
        left = ""
    return Progress(
        kind,
        reason,
        str(info.get("message") or ""),
        total,
        counts,
        {str(key): int(value) for key, value in (info.get("held") or {}).items()},
        int(waits) if waits is not None else None,
        filed,
        int(way) if way is not None else max(0, total - filed - int(waits or 0)),
        left,
        clock(info.get("next_check") or info.get("next")),
        clock(info.get("since")),
        bool(info.get("running")),
        live,
        info.get("can_file") is True,
        percent,
    )


def badge_of(state: Progress, permission: str) -> Badge:
    """The state at the right of a folder's card."""

    match state.kind:
        case "away":
            return Badge(m.INBOX_AWAY(), "danger", "stop")
        case "paused":
            return Badge(m.INBOX_PAUSED())
        case "stopped":
            return Badge(m.INBOX_STOPPED(), "danger", "stop")
        case "many":
            return Badge(m.INBOX_WAIT(), "accent")
    if state.running:
        return Badge(m.INBOX_CHECKING(), "accent")
    if permission == "given":
        return Badge(m.INBOX_GIVEN(), "ok", "check")
    if permission == "asks":
        return Badge(m.INBOX_WAIT(), "accent")
    return Badge(m.INBOX_APPROVE())


def below(state: Progress, mode: str) -> str:
    """The line below a folder's path: what it does and when it looks again, or since when it
    does not."""

    if state.kind == "away" and state.since:
        return m.INBOX_SINCE_TIME(time=state.since)
    if state.kind == "paused":
        by_person = state.reason != "screen"
        if state.since:
            words = m.INBOX_PAUSED_BY_YOU if by_person else m.INBOX_PAUSED_BY_APP
            return words(time=state.since)
        return m.INBOX_PAUSED_YOU() if by_person else m.INBOX_PAUSED_APP()
    if state.kind == "stopped" and state.since:
        return m.INBOX_STOPPED_AT(time=state.since)
    if state.running:
        return mode
    if state.kind == "many":
        return f"{mode} · {m.INBOX_SONGS_TODAY(n=state.total)}" if state.total else mode
    return f"{mode} · {m.INBOX_NEXT_AT(time=state.next)}" if state.next else mode


class _Stage(Plain):
    """A step of the run: its circle, its name and how many songs have it behind them."""

    def __init__(self, name: str, mark: str) -> None:
        box = column(spacing=2)
        super().__init__(box)
        self.node = Node(mark, 32)
        self.name = Words(name, "strong")
        self.count = Words("", "hint")
        box.addWidget(self.node, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addSpacing(2)
        for words in (self.name, self.count):
            words.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            box.addWidget(words)
        box.addStretch(1)


class RunCard(Card):
    """The run under way: how many songs, how long it still takes, and the way they go."""

    def __init__(self, pause: Callable[[], object]) -> None:
        super().__init__("accent", (16, 12, 16, 14), 10)
        self.title = Words("", "section")
        self.summary = Words("", "soft")
        self.left = Words("", "strong")
        self.pause = Button(m.INBOX_PAUSE(), pause, size="small")
        self.column.addLayout(line(self.title, self.summary, 1, self.left, self.pause, spacing=12))
        steps = EqualColumnsLayout(minimum=84)
        steps.setSpacing(6)
        self.way = Path(steps)
        self.stages: dict[str, _Stage] = {}
        for key, name, mark in STAGES:
            stage = self.stages[key] = _Stage(name(), mark)
            steps.addWidget(stage)
            self.way.nodes.append(stage.node)
        self.column.addWidget(self.way)

    def show_run(self, state: Progress, *, playlist: bool, writable: bool) -> None:
        self.way.setVisible(not state.live)
        self.pause.setText(m.INBOX_STOP_CHECK() if state.live else m.INBOX_PAUSE())
        if state.live:
            self.title.say(m.INBOX_CHECKING())
            self.summary.say(f"{state.percent}%" if state.percent is not None else "")
            self.left.say(state.left or m.INBOX_WAITING_TIME())
            self.left.show()
            self.pause.setVisible(state.running and state.kind != "paused")
            self.pause.setEnabled(writable)
            return
        self.title.say(m.INBOX_NEW_SONGS(n=state.total))
        parts = [m.INBOX_COUNT_FILED(count=display_number(state.filed))]
        if state.way:
            parts.append(m.INBOX_COUNT_WAY(count=display_number(state.way)))
        if state.waits:
            parts.append(m.INBOX_COUNT_WAITS(n=state.waits))
        self.summary.say(", ".join(parts))
        self.left.say(state.left)
        self.left.setVisible(bool(state.left))
        self.pause.setVisible(state.running and not state.kind)
        self.pause.setEnabled(writable)
        waits = state.waits or 0
        ahead = max(0, state.total - waits)
        before = 0
        for key, stage in self.stages.items():
            done = state.reached.get(key, 0)
            held = state.held.get(key)
            full = state.total if key in {"landed", "name", "compare"} else ahead
            if key == "playlist" and not playlist:
                stage.node.show_state("off")
                stage.count.say(m.INBOX_NOT_USED())
                continue
            if held is not None and key == "name":
                count = m.INBOX_SURE_COUNT(sure=str(done), wait=str(held))
            elif held is not None and key == "compare":
                count = m.INBOX_NEW_COUNT(new=str(done), wait=str(held))
            elif key == "playlist" and not done:
                count = m.INBOX_AT_END()
            else:
                count = m.INBOX_PART_OF(n=display_number(done), total=display_number(full))
            finished = done >= (ahead if key != "landed" else state.total)
            stage.node.show_state(
                "done" if state.total and finished else "on" if done or before else "next"
            )
            if key == "playlist" and not done:
                stage.node.show_state("next")
            stage.count.say(count)
            stage.setAccessibleName(f"{stage.name.said}: {count}")
            before = done
        self._level()
        self.way.update()

    def _level(self) -> None:
        width = min((stage.width() for stage in self.stages.values()), default=0)
        if width > 40:
            level((stage.name for stage in self.stages.values()), width)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self._level()


class StateBox(Card):
    """What keeps a folder from going on, and what the person can do about it."""

    KINDS: Final[dict[str, str]] = {
        "away": "danger",
        "paused": "dashed",
        "stopped": "danger",
        "many": "soft",
    }

    def __init__(self, acts: Mapping[str, Callable[[], object]]) -> None:
        super().__init__("dashed", (14, 10, 14, 10), 8)
        self._acts = acts
        self.words = Words()
        self.more = Words("", "soft")
        self.column.addWidget(self.words)
        self.column.addWidget(self.more)
        self.answers = line()
        self.column.addLayout(self.answers)
        self.buttons: dict[str, Button] = {}
        self.shown: tuple[object, ...] = ()

    def show_state(self, state: Progress, *, writable: bool) -> None:
        self.setVisible(bool(state.kind))
        key = (state.kind, state.waits, writable, state.reason, state.can_file, state.running)
        if not state.kind:
            return
        self.set_kind(self.KINDS[state.kind])
        many = display_number(state.way)
        more = ""
        match state.kind:
            case "away":
                self.words.say(joined(bold(m.INBOX_CANT_REACH()), m.INBOX_DRIVE_OFF()))
                more = m.INBOX_TRIES_AT(time=state.next) if state.next else ""
            case "paused":
                first = m.INBOX_STILL_WAY(n=state.way) if many != "0" else m.INBOX_IS_PAUSED()
                self.words.say(joined(bold(first), m.INBOX_GO_ON_FROM()))
                more = m.INBOX_FULL_SCREEN()
            case "stopped":
                self.words.say(led(state.message or m.INBOX_STOPPED_SAID()))
                more = m.INBOX_MAKE_ROOM() if state.reason == "space" else m.INBOX_LOOK_FIRST()
            case "many":
                first = m.INBOX_MANY(n=state.total) if state.total else state.message
                self.words.say(joined(bold(first), m.INBOX_MANY_SAID()))
        if state.live and state.message:
            self.words.say(led(state.message))
            if state.kind in {"paused", "many"}:
                more = ""
        self.more.say(more)
        self.more.setVisible(bool(more))
        if key == self.shown:
            return
        self.shown = key
        self._buttons(state, writable)

    def _buttons(self, state: Progress, writable: bool) -> None:
        from beatneat.ui.inbox_look import clear

        clear(self.answers)
        self.buttons = {}
        wanted: dict[str, tuple[str, str]]
        match state.kind:
            case "away":
                wanted = {"try": (m.INBOX_TRY_NOW(), ""), "choose": (m.INBOX_CHOOSE_OTHER(), "")}
            case "paused":
                wanted = {"go_on": (m.INBOX_RESUME(), "primary")}
            case "stopped":
                wanted = {"go_on": (m.INBOX_RESUME(), "")}
                if state.waits:
                    wanted["look"] = (m.INBOX_SHOW_SONGS(n=state.waits), "")
            case _:
                wanted = {
                    "file": (m.INBOX_FILE_THEM(), "write"),
                    "look": (m.INBOX_LOOK_THROUGH(), ""),
                }
        if state.live:
            if not state.can_file:
                wanted.pop("file", None)
            if state.reason not in {"person", "failures"}:
                wanted.pop("go_on", None)
            if state.running:
                wanted.clear()
        for name, (text, kind) in wanted.items():
            button = self.buttons[name] = Button(text, self._acts[name], kind=kind)
            button.setEnabled(writable or name in {"look", "choose"})
            self.answers.addWidget(button)


def home_needs(folders: Sequence[Row]) -> tuple[StatusRow, ...]:
    rows = []
    for info in folders:
        state = progress(info)
        waits = state.waits or 0
        if (
            not waits
            and state.kind not in {"away", "stopped", "many"}
            and state.reason not in {"offline", "unknown"}
        ):
            continue
        path = str(info["folder"])
        why = state.message or (m.INBOX_COUNT_WAITS(n=waits) if waits else m.INBOX_UNREAD())
        rows.append(
            StatusRow(
                m.INBOX_HEADING(),
                path,
                why,
                "attention",
                destination="intake:" + path,
                need=path,
                why=why,
                action=m.INBOX_HEADING(),
            )
        )
    return tuple(rows)


__all__ = ["STAGES", "Progress", "RunCard", "StateBox", "badge_of", "below", "clock", "progress"]

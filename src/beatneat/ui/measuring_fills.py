"""The Undo of Mood and of BPM and key (0.9.10): a whole Apply, however large and long ago.

A fill is everything that one Apply wrote. The page keeps nothing itself: the tool's ``writes``
operation tells which fills still stand, so their Undo is there after a second Apply, on another
opening and after a restart. An Undo is one run. When its answer is lost or it ends early, the
journal says what it restored, never the page.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import PureWindowsPath
from threading import Event
from typing import Any, Final

from PySide6.QtCore import QPoint, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QMenu, QWidget

from beatneat.automation.desktop_server import DesktopRunUnconfirmed, DesktopServerDisconnected
from beatneat.db.engine import SessionFactory
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import install_menu_painting
from beatneat.ui.home_workspace import format_when
from beatneat.ui.measuring_page import (
    Document,
    MeasureSteps,
    MeasureUndone,
    MeasuringPage,
    Stage,
    submit_run,
    writer,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_server_service import ToolService, look_at_run, stop_run
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

# How many fills the menu lists, the newest first.
MOST_FILLS: Final = 20
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
# Paused counts: its write goes on, and its files must not be undone under it.
_UNFINISHED: Final = _ACTIVE | {"paused"}
_FOLLOW_SECONDS: Final = 0.25
# How many answers in a row may be lost before Undo says that it can no longer follow its run.
_MISSED_ANSWERS: Final = 40
# After a lost answer the run may begin a moment later: look for it a few times.
_LOOKS: Final = 3
# The request may have arrived although nobody answered.
NO_ANSWER: Final = (OSError, DesktopServerDisconnected, DesktopRunUnconfirmed)
# So many files that stay are named, each with its reason.
_NAMED: Final = 3


@dataclass(frozen=True, slots=True)
class FillKind:
    """A tool's own operations, and its question before an Undo."""

    writes: str
    undo: str
    question: Message


@dataclass(frozen=True, slots=True)
class Fill:
    """What one Apply wrote and can still be undone: ``standing`` of its ``written`` files, and
    the title of the first of those. ``ended`` is False while it can still write."""

    run_id: str
    when: datetime
    written: int
    standing: int
    first: str
    ended: bool = True

    def tracks(self) -> str:
        """Such as "Harbour Lights and 2 more": several Applies of one minute differ only here."""

        if self.standing < 2:
            return self.first
        return words.TOOL_APPLIED_TRACKS(track=self.first, n=self.standing - 1)

    def text(self) -> str:
        """Its line in the menu."""

        parts = [format_when(self.when, capital=True), self.tracks()]
        if self.standing < self.written:
            parts.append(words.TOOL_APPLIED_PART(n=self.standing, total=self.written))
        return " · ".join(part for part in parts if part)


@dataclass(frozen=True, slots=True)
class FillUndone(MeasureUndone):
    """``behind``: these many files are restored, but Library has not read them again yet.
    ``already``: these were undone before. ``stands``: how many files keep their tag.
    ``unknown``: nobody could say what became of the others. ``operations``: the writes that this
    Undo was for. A file may have a newer one, which stands."""

    behind: int = 0
    already: tuple[str, ...] = ()
    stands: int = 0
    unknown: bool = False
    operations: frozenset[str] = frozenset()


def read_fills(service: ToolService, kind: FillKind) -> tuple[Fill, ...]:
    """The fills with something left to undo, the newest first."""

    found = service.invoke(kind.writes, {"standing": True, "limit": MOST_FILLS})["writes"]
    return tuple(map(_fill, found))


def _fill(item: Mapping[str, Any]) -> Fill:
    written_at = item["written_at"]
    return Fill(
        str(item["run_id"]),
        # The server sends it as text.
        written_at if isinstance(written_at, datetime) else datetime.fromisoformat(str(written_at)),
        int(item["written_count"]),
        int(item["standing_count"]),
        str((item.get("first_track") or {}).get("title") or ""),
        item["status"] not in _UNFINISHED,
    )


def undo_question(fill: Fill, kind: FillKind) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(
        kind.question(n=fill.standing),
        words.TOOL_APPLIED_UNDO_SUMMARY(when=format_when(fill.when), tracks=fill.tracks()),
        (),
        (words.AUDIO_TEMPO_GUARD(),),
        confirm_label=words.TOOL_MEASURE_UNDO_CONFIRM(),
    )


def undo_fill(
    service: ToolService,
    kind: FillKind,
    fill: Fill,
    steps: MeasureSteps,
    waiting: Event,
    shown: Mapping[str, str],
) -> FillUndone:
    """Undo what still stands of this fill, in one run with progress. Cancel keeps what is
    restored."""

    found, before, operations, standing = _files(service, kind, fill)
    if standing != shown or found.standing != fill.standing or not found.ended:
        raise ValueError(words.TOOL_APPLIED_GREW())
    run = _follow(service, kind.undo, {"run_id": fill.run_id}, steps, waiting)
    state, result = run.get("status"), run.get("result") or {}
    # Without an answer the Undo may still begin, or go on.
    unknown = state is None or state in _ACTIVE
    try:
        _now, after, written, _remaining = _files(service, kind, fill)
        operations |= written  # the Undo may have finished a write that no list held before
    except Exception:
        if not result:
            return FillUndone((), stands=found.standing, unknown=True, operations=operations)
        restored = set(map(str, result["restored"]))
        after = {path: undone or path in restored for path, undone in before.items()}
    reasons = _reasons(result)
    stands = [path for path, undone in after.items() if not undone]
    stands += [path for path in reasons if path not in after]
    if not unknown and state != "cancelled":
        why = _error(run) or words.TOOL_APPLIED_UNDO_ENDED()
        reasons = {path: reasons.get(path, why) for path in stands}
    return FillUndone(
        tuple(path for path, undone in after.items() if undone and not before.get(path)),
        reasons,
        stopped=state == "cancelled",
        behind=len(result.get("library_behind") or ()),
        already=tuple(path for path, undone in before.items() if undone),
        stands=len(stands),
        unknown=unknown,
        operations=operations,
    )


def undo_songs(
    service: ToolService,
    kind: FillKind,
    operations: Sequence[str],
    steps: MeasureSteps,
    waiting: Event,
) -> FillUndone:
    """Undo single songs, by the IDs that the Apply on this page gave them."""

    named = frozenset(operations)
    run = _follow(service, kind.undo, {"operation_ids": list(operations)}, steps, waiting)
    state, result = run.get("status"), run.get("result") or {}
    if state is None or state in _ACTIVE:
        return FillUndone((), stands=len(operations), unknown=True, operations=named)
    if not result:
        raise ValueError(_error(run) or words.TOOL_APPLIED_UNDO_ENDED())
    restored = tuple(map(str, result["restored"]))
    already = tuple(map(str, result["already_undone"]))
    return FillUndone(
        restored,
        _reasons(result),
        stopped=state == "cancelled",
        behind=len(result.get("library_behind") or ()),
        already=already,
        stands=len(operations) - len(restored) - len(already),
        operations=named,
    )


def _reasons(result: Mapping[str, Any]) -> dict[str, str]:
    return {str(item["path"]): str(item["reason"]) for item in result.get("left_out") or ()}


def _error(run: Mapping[str, Any]) -> str:
    return str((run.get("error") or {}).get("message") or "")


def _files(
    service: ToolService, kind: FillKind, fill: Fill
) -> tuple[Fill, dict[str, bool], frozenset[str], dict[str, str]]:
    """What the journal says of this fill now, of each of its files whether it is undone, and
    their writes."""

    answer = service.invoke(kind.writes, {"run_id": fill.run_id})
    items = answer["items"]
    return (
        _fill(answer["writes"][0]),
        {str(item["path"]): bool(item["undone"]) for item in items},
        frozenset(str(item["operation_id"]) for item in items),
        {str(item["path"]): str(item["operation_id"]) for item in items if not item["undone"]},
    )


def _follow(
    service: ToolService,
    operation: str,
    arguments: Mapping[str, Any],
    steps: MeasureSteps,
    waiting: Event,
) -> Document:
    """Start the Undo and wait for its end. It goes on without this window, so one lost answer is
    not its end. Nothing: nobody answered, and no such run is known."""

    known = {str(run["run_id"]) for run in _undo_runs(service, operation)}
    try:
        run = submit_run(service, operation, arguments)
    except NO_ANSWER:
        run = _started(service, operation, arguments, known, waiting)
    missed = 0
    while run.get("status") in _ACTIVE and missed <= _MISSED_ANSWERS:
        progress = run.get("progress") or {}
        steps.report(int(progress.get("done") or 0), int(progress.get("total") or 0))
        waiting.wait(_FOLLOW_SECONDS)
        try:
            run = look_at_run(service, run["run_id"])
            if steps.stopped and run.get("status") in _ACTIVE and run.get("control") != "cancel":
                run = stop_run(service, run["run_id"], "cancel")
            missed = 0
        except Exception:
            missed += 1
    return run


def _undo_runs(service: ToolService, operation: str) -> Iterable[Mapping[str, Any]]:
    runs: Iterable[Mapping[str, Any]] = service.list_operation_runs(operation=operation, limit=10)[
        "runs"
    ]
    return runs


def _started(
    service: ToolService,
    operation: str,
    arguments: Mapping[str, Any],
    known: set[str],
    waiting: Event,
) -> Document:
    """The run that this request began although its answer was lost, or nothing."""

    for look in range(_LOOKS):
        if look:
            waiting.wait(4 * _FOLLOW_SECONDS)
        try:
            for run in _undo_runs(service, operation):
                if str(run["run_id"]) not in known:
                    found = look_at_run(service, run["run_id"])
                    if dict(found.get("arguments") or {}) == dict(arguments):
                        return found
        except Exception:  # nosec B112 - it looks again; without an answer the page says so
            continue
    return {}


def left_text(left_out: Mapping[str, str], names: Mapping[str, str]) -> list[str]:
    """The first tracks that are left out, each by its name with its own reason."""

    told = [
        words.TOOL_MOOD_LEFT_TRACK(
            name=names.get(path) or PureWindowsPath(path).stem, reason=why.rstrip(".")
        )
        for path, why in list(left_out.items())[:_NAMED]
    ]
    if (more := len(left_out) - _NAMED) > 0:
        told.append(words.TOOL_MOOD_LEFT_MORE(n=more))
    return told


def left_sentence(left_out: Mapping[str, str], names: Mapping[str, str]) -> str:
    return f"{'; '.join(left_text(left_out, names))}."


class FillsPage(MeasuringPage):
    """A measuring page whose Applies are recorded runs. It offers the Undo of each that still
    stands, also of those that an earlier window wrote."""

    fill_kind: FillKind

    # Lets a waiting Undo look at its run again. Never set, so it only waits.
    _pause: Final = Event()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        title: str,
        help_topic: str,
        description: str = "",
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        parent: QWidget | None = None,
    ) -> None:
        # The fills that can still be undone, the newest first, and whether to read them again.
        self.fills: tuple[Fill, ...] = ()
        self._fills_old = False
        super().__init__(
            service_factory,
            title=title,
            help_topic=help_topic,
            description=description,
            confirm=confirm,
            session_factory=session_factory,
            parent=parent,
        )
        self._fills_reader = TaskRunner(self, asked=False)
        self._fills_reader.succeeded.connect(self._fills_arrived)
        self._fills_reader.failed.connect(self._fills_failed)
        self.fill_menu = QMenu(self)
        self.fill_menu.setObjectName("toolFillMenu")
        install_menu_painting(self.fill_menu)
        self.bar.done.hint_label.setText(words.TOOL_APPLIED_HINT())
        self.bar.done.hint_label.setWordWrap(True)

    # Reading them -----------------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._read_fills()

    def _read_fills(self) -> None:
        """Ask the journal which fills can still be undone. Not only those of this page: also
        after a restart, and after an Undo in Activity."""

        if self._closed:
            return
        self._fills_old = self._fills_reader.busy
        if not self._fills_old:
            kind = self.fill_kind
            self._fills_reader.start(
                "fills", self._with_service(lambda service: read_fills(service, kind))
            )

    @Slot(str, object)
    def _fills_arrived(self, _phase: str, outcome: object) -> None:
        if self._closed or not isinstance(outcome, tuple):
            return
        if self._fills_old:
            self._read_fills()
            return
        found: tuple[Fill, ...] = outcome[1]
        self.fills = tuple(fill for fill in found if fill.ended)
        if not found and self.changes and self.stage in {"setup", "review"}:
            # All of them are undone, perhaps in Activity. A running job reads again at its end.
            self._no_longer_written(MeasureUndone(tuple(self.changes)))
            self._read_again({})
        self._update()

    @Slot(str, str)
    def _fills_failed(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        if self._fills_old:
            self._read_fills()
        elif self.outcome.isHidden():
            self.outcome.show_outcome(words.TOOL_APPLIED_UNREAD(detail=message), "danger")

    def _write_ended(self) -> None:
        run_id = str(self.write_run.get("run_id") or "")
        before = dict(self.changes)
        super()._write_ended()
        written = [path for path, change in self.changes.items() if before.get(path) != change]
        if written and run_id:
            # Its Undo is there at once. The journal tells the rest.
            n, name = len(written), PureWindowsPath(written[0]).stem
            others = (fill for fill in self.fills if fill.run_id != run_id)
            self.fills = (Fill(run_id, datetime.now(UTC), n, n, name), *others)
        self._read_fills()

    # Undo -------------------------------------------------------------------------------------

    def undo(self) -> None:
        """Undo a whole fill. When several stand, the person chooses which."""

        if len(self.fills) < 2:
            for fill in self.fills:
                self._ask_undo_fill(fill)
            return
        menu, button = self.fill_menu, self.bar.undo_button
        menu.clear()
        for fill in self.fills:
            action = menu.addAction(fill.text().replace("&", "&&"))
            action.triggered.connect(partial(self._chosen_fill, fill))
        if len(self.fills) >= MOST_FILLS:
            menu.addAction(words.TOOL_APPLIED_OLDER()).setEnabled(False)
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))

    def _chosen_fill(self, fill: Fill, _checked: bool = False) -> None:
        self._ask_undo_fill(fill)

    def _ask_undo_fill(self, fill: Fill) -> None:
        if self._runner.phase == "count":
            self._runner.replace_when_idle(lambda: self._ask_undo_fill(fill))
            return
        if self._closed or self._runner.busy or self.stage not in {"setup", "review"}:
            return
        kind = self.fill_kind

        def preview(service: ToolService) -> tuple[Fill, dict[str, str]]:
            found, _before, _operations, paths = _files(service, kind, fill)
            if not found.ended or found.standing > fill.standing or found.standing != len(paths):
                raise ValueError(words.TOOL_APPLIED_GREW())
            return found, paths

        self._count_timer.stop()
        self.outcome.show_outcome("")
        self._start("undo_preview", preview)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if phase != "undo_preview":
            super()._finished(phase, outcome)
            return
        if self._closed or not isinstance(outcome, tuple):
            return
        fill, paths = outcome[1]
        if not paths:
            self._read_fills()
            self._count_again()
            self._update()
            return
        kind = self.fill_kind
        self.ask_undo(
            undo_question(fill, kind).for_files(paths, undo=True),
            lambda service, steps: undo_fill(
                writer(service), kind, fill, steps, self._pause, paths
            ),
        )

    def undo_changes(
        self, service: ToolService, changes: Sequence[tuple[str, str]], steps: MeasureSteps
    ) -> MeasureUndone:
        """Undo single tracks that this page wrote, in one run. Cancel keeps what is restored."""

        operations = [operation for _path, operation in changes]
        return undo_songs(service, self.fill_kind, operations, steps, self._pause)

    def _undone(self, result: MeasureUndone) -> None:
        if not isinstance(result, FillUndone):
            super()._undone(result)
            self._read_fills()
            return
        # A track that was written again since keeps its newer tag, and that one's Undo.
        back = tuple(
            path
            for path in (*result.restored, *result.already)
            if self.changes.get(path, "") in {"", *result.operations}
        )
        self._no_longer_written(replace(result, restored=back))
        text = []
        if result.restored or not (
            result.already or result.left_out or result.unknown or result.stopped
        ):
            text.append(words.TOOL_MEASURE_RESTORED(n=len(result.restored)))
        if result.already:
            text.append(words.TOOL_APPLIED_ALREADY(n=len(result.already)))
        if result.stopped:
            text.append(words.TOOL_MEASURE_UNDO_STOPPED(n=result.stands))
        if result.left_out:
            why = left_sentence(result.left_out, {})
            text.append(words.TOOL_APPLIED_STAY(n=len(result.left_out), tracks=why))
        if result.unknown:
            text.append(words.TOOL_MEASURE_GONE_ON())
        if result.behind:
            text.append(words.TOOL_APPLIED_BEHIND(n=result.behind))
        self.outcome.show_outcome(
            " ".join(text),
            "danger" if result.left_out or result.unknown else "ok",
            ((words.TOOL_MEASURE_ACTIVITY(), self.activity_requested.emit),),
        )
        self.outcome.show_files(result.restored)
        self._read_again(result.left_out)
        self._read_fills()
        if result.restored or result.unknown:
            self.wrote.emit()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        super()._failed(phase, message)
        if phase in {"undo", "undo_preview"}:
            self._count_again()
            self._read_fills()

    def _update_bar(self, stage: Stage, busy: bool) -> None:
        super()._update_bar(stage, busy)
        # Each fill keeps its Undo: also before anything is measured or listed here.
        self.bar.done.setVisible(bool(self.fills))
        if self.fills:
            self.bar.undo_button.setText(
                words.TOOL_PAGE_UNDO_COUNT(n=self.fills[0].standing)
                if len(self.fills) == 1
                else words.TOOL_APPLIED_WHICH()
            )

    def shutdown(self) -> None:
        self._fills_reader.close()
        super().shutdown()


__all__ = [
    "MOST_FILLS",
    "NO_ANSWER",
    "Fill",
    "FillKind",
    "FillUndone",
    "FillsPage",
    "left_sentence",
    "left_text",
    "read_fills",
    "undo_fill",
    "undo_question",
    "undo_songs",
]

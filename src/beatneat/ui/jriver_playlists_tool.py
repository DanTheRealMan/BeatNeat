"""Tools > Media servers > JRiver: give the places of removed copies to the kept ones (0.8.64).

* **Check** previews the repair (``media_servers.jriver.playlists.repair.preview``, read-only): each
  place in a static playlist that a past removal left on a removed copy's old entry, the kept copy
  that takes it, and whether it is replaced at the same position or dropped (the playlist holds the
  kept copy already). It also lists the places that can't move, and why. Smartlists are never
  touched. While the JRiver build is not verified for playlist edits, the page says that the repair
  waits and offers no button.
* **Repair** shows one confirmation and runs ``.repair.execute`` as a job in Activity, with the
  playlists done, the time left, Pause, Continue and Cancel.
* **Undo** (the newest repair, from ``.journal``) names its date and every playlist, and rebuilds
  each one exactly from its journaled order (``.repair.undo``).
* A repair that stopped comes first: JRiver may hold a playlist without its songs. The page says
  so above the list, names it, and offers **Continue the repair**, then Undo.

The repair changes JRiver's library only, never a file.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.messages import display_date, display_time
from beatneat.ui import messages_tools_plex as server_text
from beatneat.ui import review_messages as words
from beatneat.ui.kodi_library_tool import job_outcome, started_job
from beatneat.ui.media_servers_page import (
    JRIVER_PLACES,
    OUTSIDE,
    CheckControls,
    ServerPlaces,
    ServerTask,
    file_and_folder,
    was_stopped,
)
from beatneat.ui.path_words import path_ends
from beatneat.ui.program_undo import jriver_question, jriver_restored
from beatneat.ui.server_job_watch import JobEnd
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import UNREADABLE
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    Change,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

PREVIEW: Final = "media_servers.jriver.playlists.repair.preview"
EXECUTE: Final = "media_servers.jriver.playlists.repair.execute"
UNDO: Final = "media_servers.jriver.playlists.repair.undo"
JOURNAL: Final = "media_servers.jriver.playlists.journal"
WAITS: Final = words.TOOL_JRIVER_WAITS.text
# The chips, by what the repair does with a place.
_KEPT: Final = "replace"
_DROPPED: Final = "remove_stale"
_STUCK: Final = "stuck"
# How many short playlists the page names, and how far back it looks for a stopped repair.
_NAMED: Final = 5
_LOOKS_BACK: Final = 50
_UNDOING: Final = frozenset({"UNDO_STARTED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"})

_WHY_STUCK: Final = {
    "target_not_in_jriver": words.JRIVER_WHY_MISSING,
    "too_many_changes": words.JRIVER_WHY_MANY,
}
_COUNTS: Final = (
    "stale_entries",
    "playlists",
    "replace",
    "remove_stale",
    "target_not_in_jriver",
    "no_retained_copy",
)


@dataclass(frozen=True, slots=True)
class _Plan:
    """One check's repair: it takes every place, also those beyond the rows it lists."""

    confirmation: str
    listed: int
    count: int


@dataclass(frozen=True, slots=True)
class _Place:
    action: str
    removed: str
    kept: str
    reason: str = ""
    plan: _Plan | None = None


def _name(path: str) -> str:
    return file_and_folder(path)[0]


def _in_chip(row: ToolRow, value: str) -> bool:
    return bool(row.payload.action == value)


@dataclass(frozen=True, slots=True)
class _Repaired:
    """A repair in the journal: when it ran, and what its Undo puts back: each playlist, how
    many places changed, and whether BeatNeat left it without some of its songs.
    ``confirmation`` is what a stopped repair goes on with. ``undoing``: its Undo began and
    isn't finished. ``former``: JRiver had another address then."""

    operation: str
    when: datetime | None
    playlists: tuple[tuple[str, int, bool], ...]
    confirmation: str = ""
    undoing: bool = False
    former: bool = False

    @property
    def short(self) -> tuple[str, ...]:
        return tuple(name for name, _places, short in self.playlists if short)

    @property
    def stopped(self) -> bool:
        return bool(self.confirmation or self.short or self.undoing)

    @property
    def date(self) -> str:
        when = self.when
        return f"{display_date(when.date())}, {display_time(when)}" if when is not None else "?"

    def lines(self) -> tuple[str, ...]:
        """What the page says of a stopped one."""

        short = ", ".join(self.short[:_NAMED]) + (" \u2026" if len(self.short) > _NAMED else "")
        said = words.JRIVER_UNDO_OPEN() if self.undoing else words.JRIVER_STOPPED(when=self.date)
        return (
            said,
            *((words.JRIVER_SHORT(names=short),) if short else ()),
            *((words.JRIVER_FORMER(),) if self.former else ()),
        )

    def offered(self) -> ApplyOutcome:
        count = len(self.playlists)
        return ApplyOutcome(
            f"The last JRiver playlist repair ({plural(count, 'playlist')})",
            self.operation if count else None,
            count,
            context=self,
        )


def _repaired(repair: Mapping[str, Any]) -> _Repaired:
    try:
        when = datetime.fromisoformat(str(repair.get("started_at"))).astimezone()
    except ValueError:
        when = None
    # The journal says of each playlist whether Undo puts it back.
    back = [item for item in entries(repair.get("playlists")) if item.get("undo")]
    return _Repaired(
        str(repair.get("operation_id")),
        when,
        tuple(
            (
                str(item.get("name") or ""),
                int(item.get("changes") or 0),
                item.get("state") == "cut_off" or item.get("short") is True,
            )
            for item in back
        ),
        str(mapping(repair.get("continue")).get("confirmation_id") or ""),
        any(item.get("state") in _UNDOING for item in entries(repair.get("follow_ups"))),
        repair.get("former_address") is True,
    )


def _runs(service: Any, status: str) -> list[Mapping[str, Any]]:
    """The repair's jobs in Activity with ``status``, by what they are confirmed with."""

    listed = getattr(service, "list_operation_runs", None)
    return entries(listed(operation=EXECUTE, status=status).get("runs")) if listed else []


def _recent_repair(service: Any, progress: Progress | None = None) -> _Repaired | None:
    """The repair the page offers: one that stopped, else the newest that Undo can put back.
    None while a repair still runs: it isn't stopped, and Undo has to wait for its end."""

    try:
        journal = service.invoke(JOURNAL, {"limit": _LOOKS_BACK})
        if progress is not None:
            progress(2, 3, server_text.SERVERS_JRIVER_JOBS())
        running = _runs(service, "queued,running")
    except (RuntimeError, ValueError):
        return None
    found = [_repaired(repair) for repair in entries(journal.get("repairs"))]
    found = [repair for repair in found if repair.playlists or repair.confirmation]
    if running or not found:
        return None
    stopped = sorted((item for item in found if item.stopped), key=lambda item: item.former)
    return stopped[0] if stopped else found[0]


def _go_on(service: Any, confirmation: str) -> str:
    """Continue a stopped repair: its paused job, or a new one when Activity has none."""

    for run in _runs(service, "paused"):
        if mapping(run.get("arguments")).get("confirmation_id") == confirmation:
            return str(service.resume_operation_run(str(run.get("run_id"))).get("run_id") or "")
    arguments = {"confirmation_id": confirmation, "all_removals": False}
    return started_job(service, EXECUTE, arguments) or ""


class StoppedRepair(QWidget):
    """Above the list: a repair that stopped, the playlists it left without their songs, and the
    ways on. Hidden when there is none."""

    def __init__(self, tool: JRiverPlaylistsTool, page: ToolRunPage) -> None:
        super().__init__()
        self.setObjectName("jriverStoppedRepair")
        self._tool, self._page = tool, page
        self._places = ServerPlaces.of(page)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 0, 12, 0)
        column.setSpacing(6)
        self.text = QLabel()
        self.text.setObjectName("jriverStoppedText")
        self.text.setProperty("tone", "danger")
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setWordWrap(True)
        self.go_on = QPushButton(words.JRIVER_CONTINUE())
        self.go_on.setObjectName("jriverContinue")
        self.go_on.clicked.connect(self._continue)
        self.undo = QPushButton(words.KODI_ENTRIES_UNDO())
        self.undo.setObjectName("jriverUndoStopped")
        self.undo.clicked.connect(page.undo)
        row = QHBoxLayout()
        for button in (self.go_on, self.undo):
            set_kind(button, "write")
            row.addWidget(button)
        row.addStretch(1)
        column.addWidget(self.text)
        column.addLayout(row)
        page.busy_changed.connect(self._later)
        page.audited.connect(self.refresh)
        self.refresh()

    @Slot()
    def _later(self) -> None:
        """The page takes over a result right after this signal."""

        QTimer.singleShot(0, self, self.refresh)

    @Slot()
    def refresh(self) -> None:
        repair = self._tool.repair
        self.setVisible(repair is not None and repair.stopped)
        if repair is None or not repair.stopped:
            return
        self.text.setText("\n".join(repair.lines()))
        free = not (self._page.busy or self._places.starting)
        self.go_on.setVisible(bool(repair.confirmation))
        self.go_on.setAccessibleDescription(self.text.text())
        self.go_on.setEnabled(free)
        self.undo.setVisible(bool(repair.playlists))
        self.undo.setAccessibleDescription(self.text.text())
        self.undo.setEnabled(free)

    @Slot()
    def _continue(self) -> None:
        """The rest of what was confirmed: no second question, but it needs whoever writes."""

        page, repair = self._page, self._tool.repair
        if page._tool_command_blocked():  # the click can come again, once the window may write
            return
        if self._places.starting or repair is None or not repair.confirmation:
            return
        if page._write_refused("continue this repair", self._continue, words.JRIVER_CONTINUE()):
            return
        confirmation = repair.confirmation
        self._places.start_job(
            self._tool, lambda service: _go_on(service, confirmation), words.JRIVER_STARTED()
        )
        self.refresh()


class JRiverPlaylistsTool(ServerTask):
    key = "jriver_playlists"
    task = JRIVER_PLACES
    takes_all = words.JRIVER_TICK_ALL
    description = words.JRIVER_START.text
    start_text = words.JRIVER_START.text
    apply_progress = words.EFFECT_JR_REPAIR.text
    undo_progress = words.EFFECT_JR_RESTORE.text
    touches = ("server", "can_undo")
    server_name = "JRiver"
    columns: tuple[str, ...] = (
        words.KODI_PLAYLIST.text,
        words.JRIVER_PLACE.text,
        words.JRIVER_CHANGE.text,
    )
    change_column = words.JRIVER_CHANGE.text
    column_widths = (220, 70, 480)
    item_heading = words.KODI_PLAYLIST.text
    noun = "place"
    cancellable = True
    # The repair runs as a job in Activity: the page itself writes nothing to a file.
    apply_kind = "read"
    # 0.9.8: the repair changes JRiver's playlists (with Undo): the amber write button.
    apply_style = "write"
    undo_text = words.KODI_ENTRIES_UNDO.text
    filters = (
        ToolFilter(
            "removals",
            words.JRIVER_REMOVALS.text,
            kind="choice",
            choices=(
                (words.JRIVER_SINCE.text, "since_last_repair"),
                (words.JRIVER_EVERY.text, "all"),
            ),
            tooltip=words.JRIVER_REMOVALS_TIP.text,
        ),
        ToolFilter(
            "show",
            words.SERVERS_SHOW.text,
            kind="chips",
            choices=(
                (words.JRIVER_ALL.text, ""),
                (words.JRIVER_KEPT.text, _KEPT),
                (words.JRIVER_DROPPED.text, _DROPPED),
                (words.JRIVER_STUCK.text, _STUCK),
            ),
            match=_in_chip,
            tooltip=words.KODI_COVERS_HELD_TIP.text,
        ),
    )

    def __init__(self) -> None:
        # The repair that the page offers to undo or continue, as last read from the journal.
        self.repair: _Repaired | None = None
        self._note: StoppedRepair | None = None

    def result_note(self, page: ToolRunPage) -> StoppedRepair:
        self._note = StoppedRepair(self, page)
        return self._note

    def job_read(self, service: Any) -> None:
        """A repair's job stopped or ended: read what the journal says of it now."""

        self.repair = _recent_repair(service)

    def scope_text(self, query: Mapping[str, Any]) -> str:
        every = query.get("removals") == "all"
        return (words.JRIVER_EVERY if every else words.JRIVER_SINCE)()

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        all_removals = mapping(query).get("removals") == "all"
        progress(0, 3, server_text.SERVERS_JRIVER_PREVIEW())
        controls = CheckControls(
            lambda d, t, _: progress(d, t, server_text.SERVERS_JRIVER_PREVIEW()), is_cancelled
        )
        result = service.invoke(PREVIEW, {"all_removals": all_removals}, controls=controls)
        if was_stopped(result):
            return controls.stopped()
        self._sent = None  # an equal list has an equal confirmation; it may be sent again
        progress(1, 3, server_text.SERVERS_JRIVER_HISTORY())
        self.repair = _recent_repair(service, progress)
        progress(3, 3, server_text.SERVERS_JRIVER_DONE())
        counts = mapping(result.get("counts"))
        number = {name: int(counts.get(name) or 0) for name in _COUNTS}
        items = entries(result.get("items"))
        confirmation = result.get("confirmation_id")
        # The service lists the first places only and counts them all.
        count = max(number["replace"] + number["remove_stale"], len(items))
        plan = _Plan(confirmation, len(items), count) if isinstance(confirmation, str) else None
        stuck = entries(result.get("not_changed"))
        gone = words.TOOL_PAGE_REMOVED_VALUE()
        rows = (
            *(self._row(item, plan, gone) for item in items),
            *(self._stuck_row(at, item) for at, item in enumerate(stuck)),
        )
        smartlists = [str(item.get("name")) for item in entries(result.get("smartlists"))]
        notes = [words.JRIVER_READ()]
        if plan is not None and items:
            notes.append(words.JRIVER_HOW())
        if result.get("status") == "waits_for_verification":
            notes.append(words.TOOL_JRIVER_WAITS())
        if smartlists:
            notes.append(words.JRIVER_SMART(names=", ".join(smartlists)))
        unread = [str(name) for name in result.get("unreadable_playlists") or ()]
        if skipped := [*unread, *(str(name) for name in result.get("too_many_changes") or ())]:
            notes.append(words.JRIVER_SKIPPED(names=", ".join(skipped)))
        if outside := int(counts.get("removals_not_mapped") or 0):
            notes.append(words.JRIVER_OUTSIDE(n=outside))
        cant = max(
            number["target_not_in_jriver"]
            + number["no_retained_copy"]
            + int(counts.get("too_many_changes") or 0),
            len(stuck),
        )
        # A playlist that BeatNeat itself left short of songs shows nothing to compare.
        cut_off = [str(name) for name in result.get("unfinished_playlists") or ()]
        if cut_off:
            notes.append(words.JRIVER_UNFINISHED(names=", ".join(cut_off)))
        # The saved record of the last check, and the steps' log, stay in English.
        headline = (
            f"{plural(number['stale_entries'], 'place')} of removed copies in "
            f"{plural(number['playlists'], 'static playlist')}: "
            f"{number['replace']:,} to the kept copy, "
            f"{number['remove_stale']:,} dropped (held already), "
            f"{number['target_not_in_jriver']:,} kept copies not in JRiver, "
            f"{number['no_retained_copy']:,} without a kept copy"
        )
        return self.ended(
            AuditOutcome(
                rows,
                headline,
                " ".join(notes),
                count,
                lines=(headline, *((str(note),) if (note := result.get("removals_note")) else ())),
                recent_undo=self.repair.offered() if self.repair is not None else None,
                counts={
                    "": count + cant,
                    _KEPT: number["replace"],
                    _DROPPED: number["remove_stale"],
                    _STUCK: cant,
                },
            ),
            unread={UNREADABLE: len(unread), OUTSIDE: outside, "cut_off": len(cut_off)},
            unsolved=cant,
        )

    @staticmethod
    def _row(item: Mapping[str, Any], plan: _Plan | None, gone: str) -> ToolRow:
        removed, kept = str(item.get("removed_path") or ""), str(item.get("target_path") or "")
        action = str(item.get("action") or "")
        now, end = path_ends(removed, kept)  # both copies often have the same file name
        after = None if action == _DROPPED else end
        return ToolRow(
            f"{item.get('playlist_id')}:{item.get('position')}",
            (
                str(item.get("playlist_name") or ""),
                str(item.get("position") or ""),
                f"{now} → {gone if after is None else after}",
            ),
            "",
            selectable=plan is not None,
            tooltip=f"{removed} → {kept}",
            change=Change(now, after, f"{removed} → {gone if after is None else kept}"),
            payload=_Place(action, removed, kept, plan=plan),
        )

    @staticmethod
    def _stuck_row(at: int, item: Mapping[str, Any]) -> ToolRow:
        removed, kept = str(item.get("removed_path") or ""), str(item.get("target_path") or "")
        reason = _WHY_STUCK.get(str(item.get("action")), words.JRIVER_WHY_NO_COPY)
        return ToolRow(
            f"stuck:{at}",
            (str(item.get("playlist_name") or ""), str(item.get("position") or ""), ""),
            "",
            selectable=False,
            tooltip=removed,
            payload=_Place(_STUCK, removed, kept, reason()),
            left_out=words.JRIVER_STUCK(),
            unsolved=True,
        )

    def found_text(self, found: int) -> str:
        return words.JRIVER_FOUND(n=found) if found else self.nothing_found(words.JRIVER_NONE)

    def why(self, row: ToolRow) -> Why:
        place: _Place = row.payload
        facts = [(words.JRIVER_PLACE(), row.cells[1]), (words.JRIVER_REMOVED(), place.removed)]
        if place.kept:
            facts.append((words.JRIVER_KEPT_COPY(), place.kept))
        return Why(
            title=row.cells[0],
            text=place.reason
            or (words.JRIVER_WHY_DROPPED if place.action == _DROPPED else words.JRIVER_WHY_KEPT)(),
            facts=tuple(facts),
        )

    def apply_label(self, count: int) -> str:
        return words.JRIVER_APPLY(n=count)

    def preview(
        self, service: Any, rows: Sequence[ToolRow], *, query: Mapping[str, Any] | None = None
    ) -> PreviewOutcome:
        del service
        all_removals = mapping(query).get("removals") == "all"
        if not rows:
            return PreviewOutcome(None, 0, words.TOOL_JRIVER_NONE())
        plan = rows[0].payload.plan
        if plan is None:
            return PreviewOutcome(None, 0, words.TOOL_JRIVER_WAITS())
        if plan.confirmation == self._sent:
            return PreviewOutcome(None, 0, words.SERVERS_SENT())
        if any(row.payload.plan is not plan for row in rows) or len(rows) != plan.listed:
            return PreviewOutcome(None, 0, words.JRIVER_TICK_ALL())
        title = words.TOOL_JRIVER_TITLE(n=plan.count)
        spec = WriteConfirmationSpec(
            title=title,
            eyebrow=words.TOOL_JRIVER_CHANGES(),
            kind="change",
            summary=words.TOOL_JRIVER_SUMMARY(),
            rows=tuple(
                ChangeRow(
                    row.cells[0],
                    words.TOOL_JRIVER_PLACE(value=row.cells[1]),
                    path_ends(row.payload.removed, row.payload.kept)[0],
                    # A place that is dropped holds no copy afterwards.
                    words.TOOL_PAGE_REMOVED_VALUE()
                    if row.payload.action == _DROPPED
                    else path_ends(row.payload.removed, row.payload.kept)[1],
                    tooltip=row.tooltip,
                )
                for row in rows
            ),
            steps=(
                words.TOOL_JRIVER_REREAD(),
                words.TOOL_JRIVER_JOURNAL(),
                words.TOOL_JRIVER_REBUILD(),
                words.TOOL_JRIVER_WAITING(),
            ),
            problems=(
                (words.JRIVER_FIRST(limit=plan.listed, n=plan.count),)
                if plan.count > plan.listed
                else ()
            ),
            unchanged=(words.TOOL_JRIVER_MEDIA(), "Smartlists", words.TOOL_JRIVER_OTHER()),
            reversibility=words.TOOL_JRIVER_REVERSIBLE(),
            confirm_label=title,
        )
        return PreviewOutcome(
            spec,
            plan.count,
            words.TOOL_JRIVER_READY(n=plan.count),
            context={"confirmation_id": plan.confirmation, "all_removals": all_removals},
        )

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del progress
        context = mapping(preview.context)
        confirmation = context.get("confirmation_id")
        if preview.spec is None or not isinstance(confirmation, str):
            return ApplyOutcome(words.SERVERS_CHECK_AGAIN(), None)
        arguments = {
            "confirmation_id": confirmation,
            "all_removals": bool(context.get("all_removals")),
        }
        started = started_job(service, EXECUTE, arguments)
        if started is not None:
            if started:
                self._sent, self.repair = confirmation, None
            return job_outcome(started, words.JRIVER_STARTED())
        try:
            result = service.invoke(EXECUTE, arguments)
        except ValueError as error:
            if str(error) == words.JRIVER_REPAIR_ADDRESS.text:
                raise ValueError(words.JRIVER_REPAIR_ADDRESS()) from error
            raise
        undo = mapping(result.get("undo"))
        count = int(result.get("repaired_count") or 0)
        return ApplyOutcome(
            words.JRIVER_REPAIRED(n=count),
            str(undo.get("operation_id")) if undo.get("available") else None,
            count,
        )

    def job_ended(self, page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
        if self.repair is not None:
            page.restore_recent_undo(self.repair.offered())
        if self._note is not None:
            self._note.refresh()
        end = super().job_ended(page, run)
        result, counts = (
            mapping(run.get("result")),
            mapping(mapping(run.get("result")).get("counts")),
        )
        if run.get("status") == "paused":
            # The service says why it stopped; the ways on stand above the list.
            return replace(end, text=str(result.get("message") or "") or end.text)
        if run.get("status") != "completed" or result.get("status") not in {"completed", "partial"}:
            return end
        text = words.JRIVER_REPAIRED(n=int(counts.get("repaired") or 0))
        if left := int(counts.get("refused") or 0) + int(counts.get("failed") or 0):
            return replace(end, text=f"{text} {words.JRIVER_NOT_DONE(n=left)}")
        return JobEnd(text, "ok")

    def undo(self, service: Any, operation_id: str) -> ActionOutcome:
        try:
            result = service.invoke(UNDO, {"operation_id": operation_id})
        except ValueError as error:
            if str(error) == words.JRIVER_REPAIR_ADDRESS.text:
                raise ValueError(words.JRIVER_REPAIR_ADDRESS()) from error
            raise
        if result.get("cancelled"):
            raise ValueError(words.JRIVER_UNDO_CANCELLED())
        left = entries(result.get("left_alone"))
        opened = result.get("status") == "stopped"
        self.repair = _recent_repair(service) if opened else None
        message = jriver_restored(result)
        if opened:
            message = " ".join(
                (message, *(self.repair.lines() if self.repair else (words.JRIVER_UNDO_OPEN(),)))
            )
        return ActionOutcome(
            message,
            tuple(
                f"Left alone: {item.get('file') or item.get('name') or ''} {item.get('reason')}"
                for item in (*left, *entries(result.get("unfinished")))
            ),
            reaudit=True,
            keep_undo=opened,
        )

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        context = outcome.context
        repaired = self.repair or context
        if not isinstance(repaired, _Repaired):
            repaired = _Repaired("", None, ())
        return jriver_question(
            repaired.date if repaired.when is not None else "", repaired.playlists
        )

    def choose(self, _service: Any, _row: ToolRow, _value: str) -> str:
        return words.JRIVER_TICK_ALL()


__all__ = ["JRiverPlaylistsTool"]

"""Check matched tracks against MusicBrainz: a page in Tools (0.8.61; a page since 0.9.9).

Tools > Tags and names opens it. It says how many Library tracks are matched to MusicBrainz and
how many are due, where the requests go and about how long the check takes. The drop-down
chooses how old a match must be; it is the setting ``musicbrainz_recheck_age``.

* The check is an operation run of the window (``ui/operation_run_job.OperationRunJob``, owned by
  ``ToolsWiring``): it runs in this window's automation service while it holds the database
  writer, else on the automation server. Leaving the page keeps it running; Home and the
  activity strip list it with the same controls. The page also follows the check an earlier
  session left paused or interrupted, so **Continue** goes on.
* **Pause** ends it before the next track and **Continue** goes on with the tracks left.
  **Cancel…** and **Start over…** ask first. A status read never holds a control up.
* What the check found waits in Review: the result card sums up what changed, field by field,
  and opens exactly those proposals. Nothing is written to a file here.
* "MusicBrainz has nothing new" and a finished Check step mean that every track that was due was
  compared. One that was not (the check ended before it, its file can't be found, it changed or
  got no usable answer) is counted and named with its reason instead.
* The page follows the run only (``operations.runs.get``); it counts the Library when it is
  shown and when a check ends. Review is refreshed with the new proposals when the check ends or
  pauses, and at most every :data:`REVIEW_REFRESH_MS` while it runs.

Every service call runs off the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QTimer, Signal, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QComboBox, QLabel, QWidget

from beatneat.application.lookup_consent import UNREADABLE
from beatneat.automation.musicbrainz_recheck_runs import RECHECK_STATUS
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import messages_joined_tools as joined
from beatneat.ui import review_messages as msg
from beatneat.ui.review_handoff_card import ReviewHandoffCard, change_rows, set_kind, time_text
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_scope import SongScope
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import OutcomeCard, Tone, ago
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.ui.operation_run_job import OperationCall, OperationRunJob

AGE_SETTING: Final = "musicbrainz_recheck_age"
# How often Review is refreshed with new proposals while a check runs.
REVIEW_REFRESH_MS: Final = 30_000
# 0.9.8: how soon the counts are read again after they could not be read.
_COUNT_RETRY_MS: Final = 15_000
_ACTIVE: Final = frozenset({"queued", "running"})
_PAGE: Final = 256
# What the question about writing says this window can't do now.
_ACTION: Final = "check matched tracks"
_AGE_TEXT: Final[Mapping[str, Message]] = {
    "every_match": msg.RECHECK_EVERY_MATCH,
    "30_days": msg.RECHECK_30_DAYS,
    "90_days": msg.RECHECK_90_DAYS,
    "180_days": msg.RECHECK_180_DAYS,
    "365_days": msg.RECHECK_365_DAYS,
}
_STATES: Final[Mapping[str, Message]] = {
    "queued": msg.RECHECK_QUEUED,
    "running": msg.RECHECK_RUNNING,
    "completed": msg.RECHECK_COMPLETED,
    "paused": msg.RECHECK_PAUSED,
    # 0.9.9: a cancelled check has nothing to continue (its text still offered it).
    "cancelled": msg.MATCHES_CANCELLED,
    "stopped": msg.RECHECK_STOPPED,
    "interrupted": msg.RECHECK_INTERRUPTED,
    "failed": msg.RECHECK_FAILED,
    "musicbrainz_unavailable": msg.RECHECK_MUSICBRAINZ_UNAVAILABLE,
    "lookups_off": msg.RECHECK_ENABLE,
    "writer_unavailable": msg.RECHECK_WRITER_UNAVAILABLE,
}
# Why a checked track got no proposal, besides "unchanged" (said above) and a merged or removed
# recording (its own card).
_LEFT: Final[tuple[tuple[Message, tuple[str, ...]], ...]] = (
    (msg.MATCHES_LEFT_OFFERED, ("offered_before",)),
    (msg.MATCHES_LEFT_FIRST, ("no_match_data",)),
    (msg.MATCHES_LEFT_REVIEW, ("in_review", "research_running")),
    (msg.MATCHES_LEFT_UNSURE, ("below_review_floor",)),
    (msg.MATCHES_LEFT_ANSWER, ("invalid_answer",)),
    (
        msg.MATCHES_LEFT_MOVED,
        (
            "source_changed",
            "changed_since_read",
            "matched_again",
            "not_matched",
            "not_due",
            "unavailable",
        ),
    ),
)


# The outcomes of a track that was compared with MusicBrainz as it is now.
_COMPARED: Final = frozenset(
    {
        "unchanged",
        "proposed",
        "offered_before",
        "below_review_floor",
        "not_found",
        "recording_merged",
    }
)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def age_text(value: str) -> str:
    """'Matches older than 90 days'."""

    return _capital(_AGE_TEXT.get(value, msg.RECHECK_MATCHES)())


def overview_text(status: Mapping[str, Any], *, selected: bool = False) -> str:
    """'1,234 tracks are matched to MusicBrainz; 456 are due (matches older than 90 days).
    Requests go to musicbrainz.org at 1 request per second: about 8 min.' And how many matched
    tracks are left out."""

    library = status.get("library") or {}
    matched = int(library.get("matched_count") or 0)
    due = int(library.get("due_count") or 0)
    age = _AGE_TEXT.get(str(status.get("match_age") or ""), msg.RECHECK_MATCHES)
    where = status.get("destination") or {}
    rate = where.get("requests_per_second")
    target = msg.RECHECK_DESTINATION() if where.get("service") == "mirror" else "musicbrainz.org"
    text = (
        msg.MATCHES_SELECTED(target=target)
        if selected
        else msg.RECHECK_SUMMARY(n=matched, due=display_number(due), age=age(), target=target)
    )
    if isinstance(rate, int | float) and not isinstance(rate, bool) and rate > 0:
        requests = msg.RECHECK_RATE_ONE if rate == 1 else msg.RECHECK_RATE_MANY
        text += requests(rate=display_number(rate) if viewing_draft() else f"{rate:g}")
        if due and not selected:
            # One request a track (a recording with many releases takes a few more).
            text = msg.MATCHES_TAKES(requests=text, time=time_text(due / rate))
    return text + "." if selected else " ".join((text + ".", *_left_out_lines(library)))


def _left_out_lines(library: Mapping[str, Any]) -> list[str]:
    """How many matched tracks can't be found, and how many files somebody deleted or moved. The
    second is only named: nobody has to check them (``db/left_out_files``)."""

    away = int(library.get("unavailable_count") or 0)
    gone = int(library.get("gone_count") or 0)
    return [
        *([msg.DECODE_RESULT_GONE(n=away)] if away else []),
        *([msg.TAGS_GONE(n=gone)] if gone else []),
    ]


def run_text(run: Mapping[str, Any]) -> str:
    """One plain sentence about a check (an operation run's document)."""

    state = str(run.get("status") or "")
    if not state:
        return msg.RECHECK_IDLE()
    reason = str(run.get("stop_reason") or "")
    caption = (None if state == "cancelled" else _STATES.get(reason)) or _STATES.get(state)
    text = caption() if caption else ""
    if state != "cancelled" and reason == "settings_unreadable":
        text = UNREADABLE
    result = run.get("result") or run.get("counts") or {}
    if isinstance(result, Mapping) and "checked_count" in result:
        checked = int(result.get("checked_count") or 0)
        proposed = int(result.get("proposed_count") or 0)
        due = int(result.get("due_count") or 0)
        text += " " + msg.RECHECK_COUNTS(done=checked, total=due, n=proposed)
    return text.strip()


def _moment(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


# Saves how old a match must be, then answers (see ``MusicBrainzRecheckPage``).
type SaveAge = Callable[[str, Callable[[str | None], None]], None]


class MusicBrainzRecheckPage(ToolShell):
    """The Check matched tracks against MusicBrainz page (see the module)."""

    # The paths of newly proposed tracks (Review reloads them).
    proposals_changed = Signal(object)
    # The paths of the check's proposals, to open in Review.
    open_review = Signal(object)
    # The paths of the tracks whose recording is gone from MusicBrainz.
    research_requested = Signal(object)
    settings_requested = Signal()
    lookup_requested = Signal()

    def __init__(
        self,
        job: OperationRunJob,
        counts_call: OperationCall,
        proposals_call: OperationCall,
        paths_call: OperationCall,
        *,
        save_age: SaveAge = lambda _value, answer: answer(None),
    ) -> None:
        """``save_age`` saves how old a match must be, and answers why it could not (None:
        it is saved; "": a question said it)."""

        super().__init__(
            msg.TOOLS_CATALOG_MUSICBRAINZ_RECHECK_NAME(),
            "musicbrainz-recheck",
            description=msg.MATCHES_SUBTITLE(),
            touches=("reads",),
        )
        # The check stores its proposals, so a window that only reads can't run it (0.9.7).
        self.check_writes = True
        from beatneat.ui.joined_tool_parts import research_parts

        self.parts = research_parts(self, 1, self.lookup_requested.emit)
        self._job = job
        # Home and the activity strip open the page of this job (``ToolsWorkspace.show_job``).
        self.job = job.job
        self._counts = counts_call
        self._proposals = proposals_call
        self._paths = paths_call
        self._save_age = save_age
        self._status: dict[str, Any] = {}
        # The followed run when the counts were read: a newer check than it may have ended.
        self._counted_run: object = None
        self._seen: dict[str, int] = {}
        self._read_offsets: dict[str, int] = {}
        # The proposals to open in Review, and how many of the check's were read.
        self._opening: list[Path] = []
        self._opening_read = 0
        self._told: tuple[str, Tone] = ("", "neutral")
        self._closed = False
        self._unread = False  # the counts could not be read
        self._whole = False  # the check on the card compared every track that was due
        # A read asked for while one runs is queued once, never dropped (0.8.61).
        self._counts_again = False
        self._saving_age = False
        self._proposals_again = False
        # Showing the page follows the check again from where it lives now.
        self._reattach = False
        job.changed.connect(self._show_job)
        job.finished.connect(self._run_ended)
        counts_call.succeeded.connect(self._on_counts)
        counts_call.failed.connect(self._on_failed)
        proposals_call.succeeded.connect(self._on_proposals)
        proposals_call.failed.connect(self._on_proposals_failed)
        paths_call.succeeded.connect(self._on_paths)
        paths_call.failed.connect(self._on_paths_failed)
        self._review_timer = QTimer(self, interval=REVIEW_REFRESH_MS)
        self._review_timer.timeout.connect(self._read_proposals)

        self.songs = SongScope()
        self.songs.changed.connect(self._show_job)
        self.add_scope(self.songs, self._age_row())
        self.start_button = self.summary.check_button
        self.start_button.clicked.connect(self._start)
        self.pause_button = self.run_line.pause_button
        self.pause_button.setToolTip(msg.RECHECK_PAUSE())
        self.pause_button.clicked.connect(job.pause)
        self.continue_button = self.run_line.continue_button
        self.continue_button.setToolTip(msg.RECHECK_RESUME())
        self.continue_button.clicked.connect(self._continue)
        self.cancel_button = self.run_line.cancel_button
        self.cancel_button.setToolTip(msg.RECHECK_CANCEL())
        self.cancel_button.clicked.connect(self._cancel)
        self.run_line.progress_bar.setRange(0, 100)
        self.run_line.progress_bar.setAccessibleName(msg.RECHECK_PROGRESS())
        self.card = ReviewHandoffCard()
        self.card.open_requested.connect(self._open_review)
        self.replaced = OutcomeCard()
        self.replaced.close_button.hide()
        # Above the page's free space, where long words get the height they need.
        self.add_filters(self.card, self.replaced)
        QWidget.setTabOrder(self.header.help_button, self.age)
        self._show_job()

    def _age_row(self) -> QWidget:
        row = QWidget()
        row.setObjectName("toolPageScopeCards")  # transparent, like the scope cards
        layout = WrappingRowLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        caption = QLabel(msg.MATCHES_AGE())
        layout.addWidget(caption)
        self.age = QComboBox()
        self.age.setObjectName("matchesAgeComboBox")
        self.age.setAccessibleName(msg.MATCHES_AGE())
        self.age.setToolTip(msg.MATCHES_AGE_TIP())
        for value in _AGE_TEXT:
            self.age.addItem(age_text(value), value)
        self.age.setCurrentIndex(-1)  # unknown until the counts are read
        caption.setBuddy(self.age)
        self.age.setEnabled(False)
        self.age.activated.connect(lambda _index: self._choose_age())
        layout.addWidget(self.age)
        return row

    # -- how old a match must be ----------------------------------------------------------------

    def _choose_age(self) -> None:
        """Save the choice (Settings shows it too), then count again."""

        value = str(self.age.currentData())
        if value == self._status.get("match_age"):
            return
        self._saving_age = True
        self._show_job()
        self._save_age(value, partial(self._age_saved, value))

    def _age_saved(self, value: str, problem: str | None) -> None:
        if self._closed:
            return
        self._saving_age = False
        if problem is not None:
            self._show_age()
            self._show_job()
            if problem:
                self._tell(msg.MATCHES_AGE_FAILED(error=problem), "danger")
            return
        self._status["match_age"] = value
        self._status["library"] = None
        self.refresh_counts()
        self._show_job()

    def choose_age(self, value: str) -> None:
        """Choose an age as the drop-down does (once this window may write)."""

        self.age.setCurrentIndex(self.age.findData(value))
        self._choose_age()

    def _show_age(self) -> None:
        index = self.age.findData(self._status.get("match_age"))
        if index >= 0 and index != self.age.currentIndex():
            self.age.setCurrentIndex(index)

    # -- reads (off the GUI thread) -------------------------------------------------------------

    def refresh_counts(self) -> None:
        """Count the Library's matched and due tracks and read the latest check (when the page
        is shown, when a check ends and when the age changes)."""

        if self._closed:
            return
        self._unread = False
        if self._counts.busy or not self._counts.call(RECHECK_STATUS, {"limit": 1}):
            self._counts_again = True

    @Slot()
    def _read_proposals(self) -> None:
        run_id = self._job.run.get("run_id")
        if self._closed or not isinstance(run_id, str):
            return
        if self._proposals.busy:
            self._proposals_again = True
            return
        started = self._proposals.call(
            RECHECK_STATUS, _proposed_page(run_id, self._read_offsets.get(run_id, 0))
        )
        if not started:
            self._proposals_again = True

    def _counts_follow_up(self) -> None:
        if self._counts_again and not self._closed:
            self._counts_again = False
            QTimer.singleShot(0, self.refresh_counts)

    def _proposals_follow_up(self) -> None:
        if self._proposals_again and not self._closed:
            self._proposals_again = False
            QTimer.singleShot(0, self._read_proposals)

    @Slot(str, object)
    def _on_counts(self, _phase: str, result: object) -> None:
        superseded = self._counts_again
        self._counts_follow_up()
        if self._closed or self._saving_age or not isinstance(result, Mapping) or superseded:
            return
        self._status = dict(result)
        self._counted_run = self._job.run.get("run_id")
        self._show_age()
        run_id = result.get("run_id")
        reattach, self._reattach = self._reattach, False
        if (
            isinstance(run_id, str)
            and not self._job.active
            and (reattach or self._job.run.get("run_id") != run_id)
            and result.get("status") in _ACTIVE | {"paused", "cancelled", "interrupted"}
        ):
            # A check this window did not start (an earlier session's): follow it.
            self._seen.setdefault(run_id, _count(result, "proposed_count"))
            self._read_offsets.setdefault(run_id, self._seen[run_id])
            self._job.attach(run_id)
        self._show_job()

    @Slot(str, object)
    def _on_proposals(self, _phase: str, result: object) -> None:
        self._proposals_follow_up()
        if self._closed or not isinstance(result, Mapping):
            return
        run_id = result.get("run_id")
        items = result.get("items") or []
        if not isinstance(run_id, str) or not items:
            return
        self._read_offsets[run_id] = self._read_offsets.get(run_id, 0) + len(items)
        paths = _paths_of(result)
        self._seen[run_id] = self._seen.get(run_id, 0) + len(paths)
        if paths:
            self.proposals_changed.emit(tuple(paths))
        self._show_job()
        if len(items) == _PAGE:
            QTimer.singleShot(0, self._read_proposals)

    @Slot(str, str)
    def _on_proposals_failed(self, _phase: str, _message: str) -> None:
        self._proposals_follow_up()

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        self._counts_follow_up()
        if self._closed:
            return
        self._unread = True
        self._show_job()
        self._tell(
            msg.RECHECK_ERROR(error=message), "danger", msg.MATCHES_TRY_AGAIN, self._read_again
        )
        # 0.9.8: the counts are read again (Start waited for them, and nothing tried again).
        QTimer.singleShot(_COUNT_RETRY_MS, self, self._retry_counts)

    def _retry_counts(self) -> None:
        if not self._closed and self.isVisible():
            self.refresh_counts()

    # -- the check ------------------------------------------------------------------------------

    def open_selection(self, paths: tuple[Path, ...]) -> None:
        if not self._job.active and not self._job.can_continue:
            self.songs.offer(paths)

    def _start(self) -> None:
        """Start a check; while one is paused it asks Continue or Start over first."""

        if lost := self._job.lost_run_id:
            # Its service stopped answering: look how far that check is, and offer Continue. A
            # new one would go through the same tracks again.
            self._tell("", "neutral")
            self._job.attach(lost)
            return
        name = self.start_button.text().rstrip("…")
        if self.write_refused(_ACTION, self._start, name, self._what):
            return
        self._told = ("", "neutral")
        self.outcome.show_outcome("")
        paths = self.songs.paths
        scope = {"paths": [str(p) for p in paths]} if paths else {"library": True}
        self._job.start_or_continue(self, {"scope": scope})
        self._show_job()

    def _continue(self) -> None:
        name = self.continue_button.text()
        if self.write_refused(_ACTION, self._continue, name, self._what):
            return
        self._job.resume()
        self._show_job()

    def _what(self) -> object:
        """What a click acts on: a repeated click after the switch must mean the same."""

        return self._status.get("match_age"), self._job.run.get("run_id"), self.songs.paths

    @Slot()
    def _cancel(self) -> None:
        from beatneat.ui.job_choices import confirm_run_cancel

        job = self._job
        if confirm_run_cancel(self, "Checking matched tracks", job.run, unit="tracks"):
            job.cancel()

    @Slot(object)
    def _run_ended(self, _run: object) -> None:
        """A check ended or paused: Review gets its new proposals, and the counts."""

        self._read_proposals()
        self.refresh_counts()

    # -- what the page shows --------------------------------------------------------------------

    @Slot()
    def _show_job(self) -> None:
        if self._closed:
            return
        job = self._job
        state = str(job.run.get("status") or "")
        if state in _ACTIVE:
            if not self._review_timer.isActive():
                self._review_timer.start()
        else:
            self._review_timer.stop()
        # A status read alone (the page opens) is not a running check.
        paused = job.can_continue and state not in _ACTIVE
        running = state in _ACTIVE or (job.command_pending and not paused)
        self._show_run(running, paused)
        self._show_summary(running, paused)
        self._show_results(running, paused)
        self._show_steps(running, paused)
        self._show_message(running, state)

    def _show_run(self, running: bool, paused: bool) -> None:
        job, line = self._job, self.run_line
        line.setVisible(running or paused)
        if not running and not paused:
            for button in (line.pause_button, line.continue_button, line.cancel_button):
                button.setEnabled(False)
            return
        run = job.run
        progress, controls = run.get("progress") or {}, run.get("controls") or {}
        done, total = int(progress.get("done") or 0), int(progress.get("total") or 0)
        percent = progress.get("percent")
        known = isinstance(percent, int | float) and not isinstance(percent, bool)
        line.progress_bar.setRange(0, 100 if known or paused else 0)
        line.progress_bar.setValue(round(float(percent or 0)) if known else 0)
        so_far = self._proposed()
        parts = [job.job.line()] if run else []
        if so_far and not paused:
            parts.append(msg.HANDOFF_SO_FAR(n=so_far))
        line.progress_label.setText(" · ".join(part for part in parts if part))
        if paused:
            title = msg.HANDOFF_PAUSED_AT(done=done, total=total)
            note = run_text(run)
            started, chosen = self._started_with(), str(self._status.get("match_age") or "")
            if started and chosen and started != chosen:
                age = _AGE_TEXT.get(started, msg.RECHECK_MATCHES)
                note += " " + msg.MATCHES_STARTED_WITH(age=age())
        else:
            asked = run.get("control")
            title = (
                msg.TOOL_RUN_PAUSING()
                if asked == "pause"
                else msg.TOOL_RUN_CANCELLING()
                if asked == "cancel"
                else msg.RECHECK_STARTING()
                if not run
                else msg.RECHECK_QUEUED()
                if run.get("status") == "queued"
                else msg.MATCHES_RUNNING()
            )
            where, leave = (
                (msg.RECHECK_ON_SERVER, msg.MATCHES_LEAVE)
                if job.on_server
                else (msg.RECHECK_HERE, msg.MATCHES_LEAVE_HERE)
            )
            # 0.9.8: where the check runs (this window, or the background server).
            note = f"{where()} {leave()}" if run else ""
        line.set_step(title, note, writes=False)
        pending = job.command_pending
        line.pause_button.setVisible(not paused)
        line.pause_button.setEnabled(not pending and bool(controls.get("pause")))
        line.continue_button.setVisible(paused)
        line.continue_button.setEnabled(not pending and paused)
        line.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))

    def _show_summary(self, running: bool, paused: bool) -> None:
        job, summary = self._job, self.summary
        summary.setVisible(not running and not self._unread)
        status = self._status
        library = status.get("library")
        self.songs.setEnabled(not running and not paused)
        self.age.setEnabled(bool(status) and not running and not self._saving_age)
        due = int((library or {}).get("due_count") or 0)
        matched = int((library or {}).get("matched_count") or 0)
        # Matched tracks whose file can't be found are left out, and named.
        left_out = int((library or {}).get("unavailable_count") or 0)
        if library is None:
            headline, note = joined.COUNTING(), ""
        elif not matched and not left_out:
            headline = msg.MATCHES_NONE_MATCHED()
            note = " ".join((msg.MATCHES_NONE_MATCHED_NOTE(), *_left_out_lines(library)))
        else:
            headline = (
                msg.MATCHES_AGAIN(n=due)
                if due
                and status.get("match_age") == "every_match"
                and status.get("status") == "completed"
                else msg.MATCHES_DUE(n=due)
                if due
                else msg.MATCHES_NONE_FOUND()
                if library.get("unavailable_due_count") or not matched
                else msg.MATCHES_NONE_DUE()
            )
            note = overview_text(status) if matched else " ".join(_left_out_lines(library))
        if self.songs.paths:
            headline = self.songs.describe(headline)
            note = overview_text(status, selected=True) if library is not None else ""
        summary.headline_label.setText(headline)
        summary.note_label.setText(note)
        summary.note_label.setVisible(bool(note))
        # 0.9.9: Start over beside a paused check (it had to be cancelled first).
        text = msg.MATCHES_START_OVER() if paused else msg.MATCHES_CHECK(n=due)
        if self.songs.paths and not paused:
            text = msg.TOOL_PAGE_CHECK()
        button = summary.check_button
        button.setText(text)
        button.setAccessibleName(text)
        button.setToolTip(msg.MATCHES_START_OVER_TIP() if paused else msg.MATCHES_CHECK_TIP())
        button.setVisible(library is not None and matched > 0)
        lookups = bool(status.get("lookups_enabled", False))
        button.setEnabled(
            not self._saving_age and not job.command_pending and not running and lookups and due > 0
        )

    def _result_status(self) -> Mapping[str, Any]:
        # The job counts are scoped. The separate Library totals and gaps never are.
        return {**self._status, "library": {}} if self.songs.paths else self._status

    def _show_results(self, running: bool, paused: bool) -> None:
        """The card of the latest check: what waits in Review and what else it found."""

        job, status = self._job, self._result_status()
        counts = status.get("counts") or {}
        run_id = job.run.get("run_id")
        # The latest check: the one followed, or a newer one that ended elsewhere.
        latest = run_id in {None, status.get("run_id")} or (
            not paused and run_id == self._counted_run
        )
        if self.songs.paths:
            latest = bool(
                run_id
                and run_id == status.get("run_id")
                and (job.run.get("arguments") or {}).get("scope", {}).get("paths")
                == [str(p) for p in self.songs.paths]
            )
        # Library totals can enable Check even when none of the chosen tracks is due.
        none_due = bool(
            self.songs.paths
            and status.get("status") == "completed"
            and counts.get("checked_count") == 0
            and counts.get("due_count") == 0
        )
        shown = bool(not running and latest and (_count(status, "checked_count") or none_due))
        proposed = _count(status, "proposed_count")
        waiting = int(status.get("waiting_count") or 0) if shown else 0
        self._whole = (
            shown
            and _checked_all(status)
            and (not self.songs.paths or _compared(status) == len(self.songs.paths))
        )
        # Tracks matched since, or back from a drive that was away, are part of the total.
        matched = int((status.get("library") or {}).get("matched_count") or 0)
        self.card.setVisible(shown)
        replaced = status.get("replaced_recordings") or {}
        paths = tuple(Path(path) for path in replaced.get("paths") or ())
        self.replaced.show_outcome(
            msg.MATCHES_REPLACED(n=int(replaced["count"])) if shown and paths else "",
            "neutral",
            (
                (
                    msg.MATCHES_RESEARCH(n=len(paths)),
                    lambda: self.research_requested.emit(paths),
                ),
            ),
        )
        # One main button at a time: Continue, then the proposals, then a new check.
        self.card.set_primary(not paused)
        set_kind(self.start_button, "" if paused or waiting else "primary")
        if not shown:
            return
        if none_due:
            title = (
                msg.MATCHES_SELECTED_NONE()
                if counts.get("matched_count") == 0
                else msg.MATCHES_NONE_DUE()
            )
            self.card.show_result(title, msg.HANDOFF_NO_FILE())
            return
        title = (
            msg.HANDOFF_WAIT(n=waiting)
            if waiting
            else msg.HANDOFF_DECIDED(n=proposed)
            if proposed
            else msg.MATCHES_NOTHING()
            if self._whole and _nothing_new(status)
            else msg.MATCHES_NO_NEW()  # some could not be compared: the reasons say why
        )
        note = (
            msg.MATCHES_CHECKED(
                done=_compared(status),
                total=max(_count(status, "matched_count"), matched),
            ),
            ago(_moment(status.get("finished_at"))),
            msg.MATCHES_SAME(n=_count(status, "unchanged_count")),
            msg.HANDOFF_NO_FILE(),
        )
        rows = change_rows(
            (
                field["field"],
                int(field["tracks"]),
                field["example"]["current"] or "",
                field["example"]["proposed"] or "",
            )
            for field in status.get("changed_fields") or ()
        )
        self.card.show_result(
            title,
            " · ".join(part for part in note if part),
            waiting=waiting,
            rows=rows,
            left=_left_text(status),
            hint=msg.MATCHES_NEVER_AGAIN(),
        )

    def _show_steps(self, running: bool, paused: bool) -> None:
        status = self._result_status()
        checking = running or paused
        failed = not checking and bool(self._job.error)
        found = not checking and not failed and self.card.isVisibleTo(self)
        step = PAGE_CHECK if checking or failed else PAGE_REVIEW if found else PAGE_SCOPE
        # Checked only when every track that was due got its answer.
        partly = found and not self._whole
        self.steps.set_current(
            step, stopped=failed, partial=frozenset({PAGE_CHECK}) if partly else frozenset()
        )
        age = (self._started_with() if checking else "") or str(status.get("match_age") or "")
        facts = {PAGE_SCOPE: self.songs.describe(age_text(age) if age else "")}
        if checking:
            facts[PAGE_CHECK] = msg.TOOL_PAGE_FACT_PAUSED() if paused else msg.MATCHES_RUNNING()
        elif found:
            fact = msg.MATCHES_FACT_TRACKS(n=_compared(status))
            left = _left_open(status).words()
            facts[PAGE_CHECK] = f"{fact} · {left}" if left else fact
            facts[PAGE_REVIEW] = msg.MATCHES_FACT_PROPOSALS(n=_count(status, "proposed_count"))
        self.steps.set_facts(facts)

    def _show_message(self, running: bool, state: str) -> None:
        """What needs saying besides the running line: an error, a cancelled check, or that the
        lookups are off."""

        status = self._status
        if self._job.error:
            self._tell(self._job.error, "danger", msg.MATCHES_TRY_AGAIN, self._start)
        elif status and not status.get("lookups_enabled", True):
            self._tell(
                msg.RECHECK_ENABLE(),
                "neutral",
                msg.MATCHES_SETTINGS,
                self.settings_requested.emit,
            )
        elif state == "cancelled" and not running:
            self._tell(msg.MATCHES_CANCELLED(), "neutral")
        elif running or (status.get("library") is not None and not self._unread):
            self._tell("", "neutral")

    def _tell(
        self,
        text: str,
        tone: Tone,
        words: Message | None = None,
        run: Callable[[], object] | None = None,
    ) -> None:
        """Show a message card, with one button or none. The same message is shown once: a card
        the person closed stays closed."""

        if (text, tone) == self._told:
            return
        self._told = (text, tone)
        actions = ((words(), run),) if words is not None and run is not None else ()
        self.outcome.show_outcome(text, tone, actions)

    def _read_again(self) -> None:
        self._tell("", "neutral")
        self.refresh_counts()

    def _started_with(self) -> str:
        """The age the followed check was started with: its list of tracks stays the same."""

        return str((self._job.run.get("arguments") or {}).get("_match_age") or "")

    def _proposed(self) -> int:
        """How many proposals the followed check made, as far as this page knows."""

        run = self._job.run
        result = run.get("result")
        if isinstance(result, Mapping) and "proposed_count" in result:
            return int(result["proposed_count"] or 0)
        return self._seen.get(str(run.get("run_id") or ""), 0)

    # -- Review ---------------------------------------------------------------------------------

    @Slot()
    def _open_review(self) -> None:
        """Open Review with the check's proposals that wait there selected (their paths are
        read first)."""

        run_id = self._status.get("run_id")
        if self._paths.busy or not isinstance(run_id, str):
            return
        self._opening, self._opening_read = [], 0
        self._tell("", "neutral")
        if self._paths.call(RECHECK_STATUS, _proposed_page(run_id, 0)):
            self.card.set_opening(bool(self._paths.busy))

    @Slot(str, object)
    def _on_paths(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        run_id, items = result.get("run_id"), result.get("items") or []
        # Decided ones, and those Review does not show, are no part of "Open N".
        self._opening += [Path(str(item["path"])) for item in items if item.get("waiting")]
        self._opening_read += len(items)
        if len(items) == _PAGE and isinstance(run_id, str):
            offset = self._opening_read
            QTimer.singleShot(
                0, self, lambda: self._paths.call(RECHECK_STATUS, _proposed_page(run_id, offset))
            )
            return
        self.card.set_opening(False)
        found, self._opening = tuple(self._opening), []
        if found:
            self.open_review.emit(found)
        else:
            self.refresh_counts()  # decided meanwhile: the card says so

    @Slot(str, str)
    def _on_paths_failed(self, _phase: str, message: str) -> None:
        """Say so: Review without these proposals selected would look as if none waited."""

        if not self._closed:
            self._opening = []
            self.card.set_opening(False)
            self._told = ("", "neutral")
            self._tell(
                msg.RESEARCH_UNREAD(error=message),
                "danger",
                msg.MATCHES_TRY_AGAIN,
                self._open_review,
            )

    # -- the page -------------------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.resuming_part or self._unread:
            self._reattach = True
            self.refresh_counts()
        self._show_job()

    def shutdown(self) -> None:
        """The main window is closing: later results go nowhere (the job's owner stops it)."""

        self._closed = True
        self._review_timer.stop()


def _count(status: Mapping[str, Any], name: str) -> int:
    return int((status.get("counts") or {}).get(name) or 0)


def _proposed_page(run_id: str, offset: int) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "proposed_only": True,
        "include_library": False,
        "offset": offset,
        "limit": _PAGE,
    }


def _paths_of(result: Mapping[str, Any]) -> list[Path]:
    return [
        Path(str(item["path"]))
        for item in result.get("items") or []
        if item.get("path") and item.get("outcome") != "in_review"
    ]


def _left_due(status: Mapping[str, Any]) -> int:
    """The due tracks a check can't reach now: their file can't be found. One that somebody
    deleted is not among them."""

    return int((status.get("library") or {}).get("unavailable_due_count") or 0)


def _checked_all(status: Mapping[str, Any]) -> bool:
    """The latest check compared every track that was due with MusicBrainz: none is left, none
    was skipped or got no usable answer, and none was away then or is now."""

    library = status.get("library") or {}
    # Tracks are due that the check did not know: they were away, or are matched since.
    more = int(library.get("matched_count") or 0) > _count(status, "matched_count")
    return not (more and library.get("due_count")) and not _left_open(status)


def _outcomes(status: Mapping[str, Any], *, still_there: bool = False) -> dict[str, int]:
    """The check's tracks by outcome (``remaining``: not reached). ``still_there`` leaves out the
    ones it did not compare whose file somebody deleted since: nobody can check them."""

    counts = status.get("counts") or {}
    gone = (status.get("gone_since") or {}) if still_there else {}
    found = {**(counts.get("outcomes") or {}), "remaining": counts.get("remaining_count")}
    return {name: int(count or 0) - int(gone.get(name) or 0) for name, count in found.items()}


def _skipped(outcomes: Mapping[str, int]) -> int:
    """The tracks the check went through without comparing them."""

    known = {*_COMPARED, "remaining"}
    return sum(count for name, count in outcomes.items() if name not in known)


def _compared(status: Mapping[str, Any]) -> int:
    """The job counts skipped tracks as processed. Neither result label should count them."""

    return max(0, _count(status, "checked_count") - _skipped(_outcomes(status)))


def _nothing_new(status: Mapping[str, Any]) -> bool:
    """Every track the check compared is as MusicBrainz has it, and there was one."""

    outcomes = _outcomes(status, still_there=True)
    others = (count for name, count in outcomes.items() if name not in {"unchanged", "remaining"})
    return bool(outcomes.get("unchanged")) and not any(others)


def _left_open(status: Mapping[str, Any]) -> LeftOpen:
    """How many of the due tracks were not compared: skipped, not reached, or away."""

    outcomes = _outcomes(status, still_there=True)
    return LeftOpen(unread=_skipped(outcomes) + outcomes["remaining"] + _left_due(status))


def _left_text(status: Mapping[str, Any]) -> str:
    """Why the other due tracks got no proposal, one sentence a reason."""

    outcomes = _outcomes(status, still_there=True)
    # Earlier proposals in the Open button have already been accounted for.
    outcomes["in_review"] = max(
        0, outcomes.get("in_review", 0) - int(status.get("earlier_waiting_count") or 0)
    )
    sentences = []
    if remaining := outcomes["remaining"]:
        sentences.append(msg.MATCHES_LEFT_REST(n=remaining))
    if left_out := _left_due(status):
        sentences.append(msg.DECODE_RESULT_GONE(n=left_out))
    for words, names in _LEFT:
        tracks = sum(outcomes.get(name, 0) for name in names)
        if tracks:
            sentences.append(words(n=tracks))
    return " ".join(sentences)


__all__ = [
    "AGE_SETTING",
    "REVIEW_REFRESH_MS",
    "MusicBrainzRecheckPage",
    "age_text",
    "overview_text",
    "run_text",
]

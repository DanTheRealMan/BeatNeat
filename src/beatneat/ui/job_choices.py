"""The two questions a long job asks (0.8.61): Cancel's, and Start's when a paused job exists.

Every long-running operation has Start, Pause, Continue and Cancel (never
"Stop" or "Restart").

* **Cancel asks first** (``confirm_cancel``): the job ends at its next safe point and its
  progress and saved position are discarded, so the next Start begins fresh. For a job that
  writes files the question says plainly that no more files are written and that the files
  already written stay written, with their Undo. "Keep it" is the default answer.
* **Start asks when a paused job exists** (``start_choice``): "Continue from N of M" (the
  default) or "Start over" (which discards the paused job's progress first). ``guard_start``
  puts that in front of a job's own Start button: it answers whether the caller starts a fresh
  run.

Both questions are plain words with the job's name and counts, never an id. Tests answer them
through ``answer_with`` instead of a dialog.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.notices import show_notice

if TYPE_CHECKING:
    from beatneat.ui.window_jobs import WindowJob

type StartChoice = Literal["continue", "start_over"]

# The same words as ``ui/window_jobs.START_OVER_TEXT`` (kept import-free: this module is
# imported by pages that ``ui/window_jobs`` imports through its workers).
START_OVER_TEXT = words.DIALOG_START_OVER.text
CANCEL_CONFIRM_TEXT = words.DIALOG_CANCEL_JOB.text
CANCEL_KEEP_TEXT = words.DIALOG_KEEP_JOB.text
START_NOT_NOW_TEXT = words.DIALOG_NOT_NOW.text


@dataclass(frozen=True, slots=True)
class CancelQuestion:
    title: str
    text: str
    detail: str
    confirm: str = field(default_factory=words.DIALOG_CANCEL_JOB)
    keep: str = field(default_factory=words.DIALOG_KEEP_JOB)


@dataclass(frozen=True, slots=True)
class StartQuestion:
    title: str
    text: str
    detail: str
    continue_label: str
    start_over: str = field(default_factory=words.DIALOG_START_OVER)
    not_now: str = field(default_factory=words.DIALOG_NOT_NOW)


# Translate known operation units only when building the prompt. A custom unit stays intact.
_UNIT_WORDS = {
    unit.text: unit
    for unit in (
        words.DIALOG_FILES,
        words.JOB_CHOICE_TRACKS,
        words.JOB_CHOICE_FOLDERS,
        words.JOB_CHOICE_COVERS,
        words.JOB_CHOICE_CHANGE,
        words.JOB_CHOICE_RECORDS,
        words.JOB_CHOICE_STEPS,
        words.JOB_CHOICE_ROWS,
        words.JOB_CHOICE_REQUESTS,
        words.JOB_CHOICE_CHECKS,
        words.JOB_CHOICE_SWAPS,
        words.JOB_CHOICE_CHANGES,
        words.JOB_CHOICE_GROUPS,
        words.JOB_CHOICE_ALBUMS,
        words.JOB_CHOICE_PROPOSALS,
        words.JOB_CHOICE_ITEMS,
        words.JOB_CHOICE_ARTISTS,
        words.JOB_CHOICE_PICTURES,
    )
}


def _unit(unit: str, count: int) -> str:
    label = _UNIT_WORDS.get(unit)
    return label(n=count) if label is not None else unit


def _counted(done: int, total: int | None, unit: str) -> str:
    completed = max(0, done)
    if total is not None and total > 0:
        return words.JOB_CHOICE_COUNT(done=completed, total=total, unit=_unit(unit, total))
    return words.JOB_CHOICE_COUNT_OPEN(done=completed, unit=_unit(unit, completed))


def _name(name: str) -> str:
    cleaned = " ".join(str(name or "").split())
    if not cleaned or cleaned == words.ACTIVITY_CONTROL_THE_JOB.text:
        return words.ACTIVITY_CONTROL_THE_JOB()
    return job_name(cleaned)


def cancel_question(
    name: str,
    *,
    done: int = 0,
    total: int | None = None,
    unit: str = "files",
    writes_files: bool = False,
    paused: bool = False,
) -> CancelQuestion:
    """The words of Cancel's question (see the module)."""

    job = _name(name)
    sentence = words.JOB_CHOICE_CANCEL_NOW if paused else words.JOB_CHOICE_CANCEL_LATER
    progress = ""
    if done > 0:
        completed = words.JOB_CHOICE_PROGRESS(counted=_counted(done, total, unit))
        progress = f" ({completed})"
    return CancelQuestion(
        title=words.JOB_CHOICE_CANCEL_TITLE(job=job),
        text=sentence(job=job, progress=progress),
        detail=words.JOB_CHOICE_WRITE() if writes_files else words.JOB_CHOICE_READ(),
    )


def start_question(
    name: str, *, done: int, total: int | None, unit: str = "files", writes_files: bool = False
) -> StartQuestion:
    """The words of Start's question when a paused job exists (see the module)."""

    job = _name(name)
    counted = _counted(done, total, unit)
    detail = words.JOB_CHOICE_RESTART()
    if writes_files:
        detail += " " + words.JOB_CHOICE_RETAIN()
    completed = max(0, done)
    size = total if total is not None and total > 0 else None
    shown_unit = _unit(unit, size or completed)
    resume = (
        words.DIALOG_CONTINUE_OF(done=completed, total=size, unit=shown_unit)
        if size is not None
        else words.DIALOG_CONTINUE_FROM(done=completed, unit=shown_unit)
    )
    return StartQuestion(
        title=words.JOB_CHOICE_PAUSED(job=job),
        text=words.JOB_CHOICE_START(job=job, counted=counted),
        detail=detail,
        continue_label=resume,
    )


def _ask_cancel_box(parent: QWidget | None, question: CancelQuestion) -> bool:
    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(question.title)
    box.setText(question.text)
    box.setInformativeText(question.detail)
    confirm = box.addButton(question.confirm, QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton(question.keep, QMessageBox.ButtonRole.RejectRole)
    confirm.setObjectName("jobCancelConfirmButton")
    keep.setObjectName("jobCancelKeepButton")
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    return box.clickedButton() is confirm


def _ask_start_box(parent: QWidget | None, question: StartQuestion) -> StartChoice | None:
    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(question.title)
    box.setText(question.text)
    box.setInformativeText(question.detail)
    resume = box.addButton(question.continue_label, QMessageBox.ButtonRole.AcceptRole)
    over = box.addButton(question.start_over, QMessageBox.ButtonRole.DestructiveRole)
    later = box.addButton(question.not_now, QMessageBox.ButtonRole.RejectRole)
    resume.setObjectName("jobStartContinueButton")
    over.setObjectName("jobStartOverButton")
    later.setObjectName("jobStartNotNowButton")
    box.setDefaultButton(resume)
    box.setEscapeButton(later)
    box.exec()
    clicked = box.clickedButton()
    if clicked is resume:
        return "continue"
    if clicked is over:
        return "start_over"
    return None


# What answers the questions (tests replace them through ``answer_with``).
_cancel_answer: Callable[[QWidget | None, CancelQuestion], bool] = _ask_cancel_box
_start_answer: Callable[[QWidget | None, StartQuestion], StartChoice | None] = _ask_start_box
# The questions asked while ``answer_with`` is in effect (newest last).
asked: list[CancelQuestion | StartQuestion] = []


@contextmanager
def answer_with(
    *, cancel: bool | None = None, start: StartChoice | Literal["ask"] | None = "ask"
) -> Iterator[list[CancelQuestion | StartQuestion]]:
    """Answer the questions without a dialog (tests): ``cancel`` True or False, ``start`` a
    choice or None ("Not now"); yields the questions asked."""

    global _cancel_answer, _start_answer
    saved = (_cancel_answer, _start_answer)
    asked.clear()

    def answer_cancel(_parent: QWidget | None, question: CancelQuestion) -> bool:
        asked.append(question)
        return bool(cancel)

    def answer_start(_parent: QWidget | None, question: StartQuestion) -> StartChoice | None:
        asked.append(question)
        return None if start == "ask" else start

    if cancel is not None:
        _cancel_answer = answer_cancel
    if start != "ask":
        _start_answer = answer_start
    try:
        yield asked
    finally:
        _cancel_answer, _start_answer = saved


def confirm_cancel(
    parent: QWidget | None,
    name: str,
    *,
    done: int = 0,
    total: int | None = None,
    unit: str = "files",
    writes_files: bool = False,
    paused: bool = False,
) -> bool:
    """Ask before a Cancel (see the module); True: cancel it."""

    question = cancel_question(
        name, done=done, total=total, unit=unit, writes_files=writes_files, paused=paused
    )
    return bool(_cancel_answer(parent, question))


def ask_cancel(parent: QWidget | None, question: CancelQuestion) -> bool:
    """0.8.64 (review T1011g): ask a Cancel question of the caller's own words (True: cancel
    it); "Keep it" (``question.keep``) stays the default answer, and ``answer_with`` answers it
    in tests."""

    return bool(_cancel_answer(parent, question))


def start_choice(
    parent: QWidget | None,
    name: str,
    *,
    done: int,
    total: int | None,
    unit: str = "files",
    writes_files: bool = False,
) -> StartChoice | None:
    """Ask Start's question (see the module): "continue", "start_over" or None (not now)."""

    question = start_question(name, done=done, total=total, unit=unit, writes_files=writes_files)
    return _start_answer(parent, question)


def confirm_job_cancel(parent: QWidget | None, job: WindowJob[Any]) -> bool:
    """Cancel's question for one job (its name, counts, unit and whether it writes files)."""

    progress = job.progress
    return confirm_cancel(
        parent,
        job.label or "The job",
        done=progress.done if progress.started else 0,
        total=progress.total,
        unit=job.unit,
        writes_files=job.controls.writes_files,
        paused=job.state in {"stopped", "paused"} or not job.active(),
    )


def cancel_after_asking(
    parent: QWidget | None, job: WindowJob[Any], *, question: CancelQuestion | None = None
) -> bool:
    """Cancel's question for ``job``, then its Cancel, bound to what the question was about
    (0.8.64, T1017c: ``WindowJob.subject``): a job that moved on while the question was open
    is not cancelled. True when the job took the Cancel."""

    asked_about = job.cancel_subject()
    token = job.cancellation
    hold = (
        not job.controls.discard_read
        and job.key == "identification"
        and token is not None
        and not token.is_pause_requested()
        and job.active()
    )
    if hold and token is not None:
        token.request_pause()
    try:
        accepted = (
            ask_cancel(parent, question)
            if question is not None
            else job.controls.discard_read or confirm_job_cancel(parent, job)
        )
        return accepted and job.cancel_asked_about(asked_about)
    finally:
        if hold and token is not None:
            token.request_resume()


def _run_counts(run: Mapping[str, Any]) -> tuple[int, int | None]:
    progress = run.get("progress")
    progress = progress if isinstance(progress, Mapping) else {}
    done, total = progress.get("done"), progress.get("total")
    count = done if isinstance(done, int) and not isinstance(done, bool) else 0
    scope = total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else None
    return max(0, count), scope


def confirm_run_cancel(
    parent: QWidget | None,
    name: str,
    run: Mapping[str, Any],
    *,
    unit: str = "files",
    writes_files: bool = False,
) -> bool:
    """Cancel's question for a page that follows an operation run (its document): the run's
    counts, and whether it is paused (it ends at once then)."""

    done, total = _run_counts(run)
    progress = run.get("progress")
    named = progress.get("unit_name") if isinstance(progress, Mapping) else None
    return confirm_cancel(
        parent,
        name,
        done=done,
        total=total,
        unit=named if isinstance(named, str) and named else unit,
        writes_files=writes_files,
        paused=run.get("status") in {"paused", "interrupted", "queued"},
    )


def run_start_choice(
    parent: QWidget | None,
    name: str,
    run: Mapping[str, Any],
    *,
    unit: str = "files",
    writes_files: bool = False,
) -> StartChoice | None:
    """Start's question for a page whose last run is paused (its document's counts). Ask it only
    when that run can continue (its ``controls.resume``); "start_over" means cancel that run,
    then start fresh."""

    done, total = _run_counts(run)
    progress = run.get("progress")
    named = progress.get("unit_name") if isinstance(progress, Mapping) else None
    return start_choice(
        parent,
        name,
        done=done,
        total=total,
        unit=named if isinstance(named, str) and named else unit,
        writes_files=writes_files,
    )


def paused_with_work(job: WindowJob[Any]) -> bool:
    """The job is paused with its work kept, so Start asks Continue or Start over."""

    return job.state in {"stopped", "paused"} and job.can_continue()


def guard_start(parent: QWidget | None, job: WindowJob[Any]) -> bool:
    """Put Start's question in front of a job's own Start button (see the module).

    True: the caller starts a fresh run (nothing was paused, or the user chose Start over and
    the paused job's progress was discarded). False: the caller does nothing (the user chose
    Continue, which went on with the paused job, or Not now)."""

    if not paused_with_work(job):
        return True
    progress = job.progress
    choice = start_choice(
        parent,
        job.label or "The job",
        done=progress.done if progress.started else 0,
        total=progress.total,
        unit=job.unit,
        writes_files=job.controls.writes_files,
    )
    if choice == "continue":
        job.continue_()
        return False
    if choice == "start_over":
        job.cancel()
        return True
    return False


__all__ = [
    "CANCEL_CONFIRM_TEXT",
    "CANCEL_KEEP_TEXT",
    "START_NOT_NOW_TEXT",
    "CancelQuestion",
    "StartChoice",
    "StartQuestion",
    "answer_with",
    "ask_cancel",
    "cancel_after_asking",
    "cancel_question",
    "confirm_cancel",
    "confirm_job_cancel",
    "confirm_run_cancel",
    "guard_start",
    "paused_with_work",
    "run_start_choice",
    "start_choice",
    "start_question",
]

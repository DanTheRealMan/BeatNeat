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
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from PySide6.QtWidgets import QMessageBox, QWidget

if TYPE_CHECKING:
    from beatneat.ui.window_jobs import WindowJob

type StartChoice = Literal["continue", "start_over"]

# The same words as ``ui/window_jobs.START_OVER_TEXT`` (kept import-free: this module is
# imported by pages that ``ui/window_jobs`` imports through its workers).
START_OVER_TEXT = "Start over"
CANCEL_CONFIRM_TEXT = "Cancel the job"
CANCEL_KEEP_TEXT = "Keep it"
START_NOT_NOW_TEXT = "Not now"


@dataclass(frozen=True, slots=True)
class CancelQuestion:
    title: str
    text: str
    detail: str
    confirm: str = CANCEL_CONFIRM_TEXT
    keep: str = CANCEL_KEEP_TEXT


@dataclass(frozen=True, slots=True)
class StartQuestion:
    title: str
    text: str
    detail: str
    continue_label: str
    start_over: str = START_OVER_TEXT
    not_now: str = START_NOT_NOW_TEXT


def _counted(done: int, total: int | None, unit: str) -> str:
    if total is not None and total > 0:
        return f"{max(0, done):,} of {total:,} {unit}"
    return f"{max(0, done):,} {unit}"


def _name(name: str) -> str:
    cleaned = " ".join(str(name or "").split())
    return cleaned or "The job"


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
    when = "now" if paused else "at its next safe point"
    progress = f" ({_counted(done, total, unit)} done)" if done > 0 else ""
    text = (
        f"{job} ends {when} and its progress{progress} is discarded. "
        "The next Start begins from the beginning."
    )
    if writes_files:
        detail = (
            "No more files are written. The files already written stay written, and Undo can "
            "still put them back."
        )
    else:
        detail = "Nothing it has already finished is undone."
    return CancelQuestion(title=f"Cancel: {job}", text=text, detail=detail)


def start_question(
    name: str, *, done: int, total: int | None, unit: str = "files", writes_files: bool = False
) -> StartQuestion:
    """The words of Start's question when a paused job exists (see the module)."""

    job = _name(name)
    counted = _counted(done, total, unit)
    detail = "Start over discards the paused progress and goes over the whole scope again."
    if writes_files:
        detail += " Files already written stay written, with their Undo."
    return StartQuestion(
        title=f"{job} is paused",
        text=f"{job} is paused at {counted} done.",
        detail=detail,
        continue_label=f"Continue from {counted}",
    )


def _ask_cancel_box(parent: QWidget | None, question: CancelQuestion) -> bool:
    box = QMessageBox(parent)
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
    box = QMessageBox(parent)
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


def cancel_after_asking(parent: QWidget | None, job: WindowJob[Any]) -> bool:
    """Cancel's question for ``job``, then its Cancel, bound to what the question was about
    (0.8.64, T1017c: ``WindowJob.subject``): a job that moved on while the question was open
    is not cancelled. True when the job took the Cancel."""

    asked_about = job.cancel_subject()
    return confirm_job_cancel(parent, job) and job.cancel_asked_about(asked_about)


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

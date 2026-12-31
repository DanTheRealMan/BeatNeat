"""How a job that a Media servers task started ended, on the page that started it (0.9.9).

Activity shows a job's title and how much it did. It doesn't say why a Clean sent nothing, or that a
playlist still waits for its songs. So the page follows the job of its last Apply until it ends and
says it in the result card, with the way on ("Check again"). It asks the service that has the run:
this window's own, or the background server. It stops when the person checks again or opens another
task: the list the job was for is gone then.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QElapsedTimer, QObject, QTimer

from beatneat.ui import review_messages as words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_common import mapping

if TYPE_CHECKING:
    from beatneat.ui.tool_page_view import ToolPageView
    from beatneat.ui.tool_run import ToolRunPage
    from beatneat.ui.tool_status_line import Tone

ACTIVITY: Final = "kodi_playlist_activity"
_POLL_MS: Final = 1_000
# A server that starts again answers within a minute; after that the page stops asking.
_MISSED: Final = 60
_WORKING: Final = frozenset({"queued", "running", "pausing", "cancelling"})


@dataclass(frozen=True, slots=True)
class JobEnd:
    """What the result card says. ``ways`` are its buttons: (words, what it does)."""

    text: str
    tone: Tone = "neutral"
    ways: tuple[tuple[str, Callable[[], object]], ...] = ()


@dataclass(frozen=True, slots=True)
class _Followed:
    run_id: str
    tool: Any
    check: int

    def look(self, service: Any, told: str) -> dict[str, Any]:
        """The run now. Once it stops, also what its tool reads with it (``job_read``)."""

        run = dict(service.get_operation_run(self.run_id, items_limit=0))
        read = getattr(self.tool, "job_read", None)
        if callable(read) and run.get("status") not in {*_WORKING, told}:
            read(service)
        return run


class JobWatch(QObject):
    """Follows the job of the page's last Apply. A tool says how it ended with
    ``job_ended(page, run)``."""

    def __init__(self, page: ToolRunPage) -> None:
        super().__init__(page)
        self._page = page
        self._job: _Followed | None = None
        self._told = ""  # the state the card shows: a paused job is told once
        self._missed = 0
        self._elapsed = QElapsedTimer()
        self._last_answer = 0
        self._line = ""
        self._runner = TaskRunner(page, asked=False)
        self._runner.succeeded.connect(self._read)
        self._runner.failed.connect(self._no_answer)
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._ask)

    def follow(self, run_id: str) -> None:
        self._runner.leave_read()
        self._job = _Followed(run_id, self._page.adapter, self._page._check_number)
        self._told, self._missed = "", 0
        self._elapsed.start()
        self._line, self._last_answer = "", 0
        view = cast("ToolPageView", self._page._view)
        view.done = False
        view.following_check = self._job.check
        view.shell.outcome.set_tone("neutral")
        self._page._update()
        self._timer.start()

    def _current(self) -> _Followed | None:
        job, page = self._job, self._page
        if job is None or page.adapter is not job.tool or page._check_number != job.check:
            self._job = None
            self._timer.stop()
        return self._job

    def _ask(self) -> None:
        job = self._current()
        if job is None:
            return
        if not (self._told or self._page.busy or self._page.confirming):
            elapsed = self._elapsed.elapsed() // 1000
            if elapsed >= 2:
                view = cast("ToolPageView", self._page._view)
                card = view.shell.outcome
                line = self._line if elapsed - self._last_answer < 3 else ""
                text = f"{line or words.WORK_SERVER()} · {words.WORK_ELAPSED(n=elapsed)}"
                card.message_label.setText(text)
                card.message_label.keep_room()
                card.setAccessibleName(text)
        if self._runner.busy:
            return
        factory, told = self._page.service_factory, self._told
        self._runner.start(job.run_id, lambda _progress: job.look(factory(), told))

    def _no_answer(self, _run_id: str, _message: str) -> None:
        self._missed += 1
        if self._missed >= _MISSED:
            self._timer.stop()
            if self._current() is not None and not self._page.busy:
                cast("ToolPageView", self._page._view).following_check = None
                self._page._set_message(words.WORK_SERVER_LOST(), "neutral")
                self._page._update()

    def _read(self, run_id: str, answer: object) -> None:
        job, run = self._current(), mapping(cast("Mapping[str, Any]", answer))
        status = str(run.get("status") or "")
        if job is None or job.run_id != run_id or status == self._told:
            return
        self._missed = 0
        if status in _WORKING:
            self._last_answer = self._elapsed.elapsed() // 1000
            progress = mapping(run.get("progress"))
            describe = getattr(job.tool, "job_progress", None)
            self._line = (
                describe(progress) if callable(describe) else str(progress.get("line") or "")
            )
            self._told = ""
            return
        page = self._page
        if page.busy or page.confirming:
            return  # the next look tells it
        self._told = status
        if status != "paused":
            self._job = None
            self._timer.stop()
        cancelled = status == "cancelled"
        end: JobEnd = job_end(page, run) if cancelled else job.tool.job_ended(page, run)
        view = cast("ToolPageView", page._view)
        view.following_check = None
        view.done = end.tone == "ok" and status == "completed"
        view.shell.outcome.show_outcome(end.text, end.tone, end.ways)
        if status == "completed" and page.whole_list:
            page.refresh_after_change()
        else:
            page._update()


def _all_done(run: Mapping[str, Any], result: Mapping[str, Any]) -> bool:
    """Whether the job did everything it was started for."""

    if run.get("status") != "completed" or result.get("status") != "completed":
        return False
    counts = {**result, **mapping(result.get("counts"))}
    return not any(counts.get(left) for left in ("refused", "failed"))


def job_end(page: ToolRunPage, run: Mapping[str, Any]) -> JobEnd:
    """How any job of a server ended, when its tool has no words of its own for it: the service's
    own words first. Red only when something is left to look at."""

    activity = (words.SERVERS_OPEN_ACTIVITY(), lambda: page.open_requested.emit(ACTIVITY))
    if run.get("status") == "cancelled":
        return JobEnd(words.WORK_CANCELLED_CHANGE(), "neutral", (activity,))
    if run.get("status") == "paused":
        return JobEnd(words.SERVERS_JOB_PAUSED(), "neutral", (activity,))
    from beatneat.ui.tool_page_view import check_again_words

    result = mapping(run.get("result"))
    said = check_again_words(str(result.get("message") or ""))
    if _all_done(run, result):
        return JobEnd(said or words.AUDIO_CONVERT_FINISHED(), "ok")
    return JobEnd(
        said or words.SERVERS_JOB_UNFINISHED(),
        "danger",
        ((words.TOOL_PAGE_CHECK_AGAIN(), page.audit), activity),
    )


__all__ = ["ACTIVITY", "JobEnd", "JobWatch", "job_end"]

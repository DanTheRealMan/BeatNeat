"""How the tracks on the Research page stand, read off the GUI thread (0.9.9).

* :meth:`ResearchResults.refresh` reads the whole list: when the page opens or is in view again,
  when a run starts, and when a Cancel lets go of the tracks it had not reached.
* :meth:`ResearchResults.read_finished` reads only the tracks research finished since the last
  read (:meth:`ResearchResults.finished`). Reading a whole library again after each of them
  blocked the window for seconds at a time.

One read runs at a time. A newer request for the whole list replaces the one before; the tracks
that finish while it runs are read right after it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Signal, Slot

from beatneat.application.marker_names import plain_summary
from beatneat.application.research_outcomes import read_report, read_tracks
from beatneat.ui import review_messages as words
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_text import safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_LIST: Final = "research_results"
_FINISHED: Final = "research_finished_tracks"

# What makes the set of tracks research has not reached, in the thread that reads.
type Waiting = Callable[[], frozenset[Path]]


def error_sentence(text: str) -> str:
    """A worker's error as one plain sentence."""

    clean = " ".join((plain_summary(safe_status_error(text)) or "").split())
    return clean if clean.endswith((".", "!", "?")) else f"{clean}."


class ResearchResults(QObject):
    """Reads the results of the window's list (``_research_paths``) for the Research page."""

    # The page shows everything research has found so far.
    settled = Signal()

    def __init__(self, window: MainWindow, waiting: Callable[[], Waiting]) -> None:
        super().__init__(window)
        self._window = window
        self._waiting = waiting
        self._runner = TaskRunner(window)
        self._runner.succeeded.connect(self._ready)
        self._runner.failed.connect(self._failed)
        self._unread: dict[Path, None] = {}
        # The tracks the last run could not go through, and why: a record has no word about it.
        self.left_out: dict[Path, str] = {}

    def finished(self, paths: Iterable[Path]) -> None:
        """Research is done with these tracks: the next :meth:`read_finished` reads them."""

        self._unread.update(dict.fromkeys(paths))

    def refresh(self) -> None:
        """Read the whole list."""

        self._unread.clear()  # what finished until now is read with the list
        window = self._window
        factory, paths = window._session_factory, window._research_paths
        plain, waiting = self._plain_punctuation(), self._waiting()
        left_out = dict(self.left_out)

        def read() -> object:
            with long_lived_build():
                return read_report(
                    factory, paths, waiting(), plain_punctuation=plain, left_out=left_out
                )

        if not window._defer_startup_work:
            self._ready(_LIST, read())
            return

        def start() -> None:
            self._runner.start(_LIST, lambda _report: read())

        self._runner.replace_when_idle(start)

    @Slot()
    def read_finished(self) -> None:
        """Read the tracks that finished since the last read, if there are any."""

        if self._runner.busy:
            return  # they are read right after it
        if not self._unread:
            self.settled.emit()
            return
        window = self._window
        factory, paths, plain = (
            window._session_factory,
            tuple(self._unread),
            self._plain_punctuation(),
        )
        left_out = dict(self.left_out)
        self._unread.clear()

        def read() -> object:
            return read_tracks(factory, paths, plain_punctuation=plain, left_out=left_out)

        if not window._defer_startup_work:
            self._ready(_FINISHED, read())
            return
        self._runner.start(_FINISHED, lambda _report: read())

    def _plain_punctuation(self) -> bool:
        return self._window._user_settings.research_punctuation == "plain"

    @Slot(str, object)
    def _ready(self, phase: str, result: Any) -> None:
        page = self._window.research_workspace
        if phase == _LIST:
            page.set_report(result)
        else:
            page.update_tracks(result)
        self.read_finished()

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        self._window.research_workspace.tell(
            words.RESEARCH_UNREAD(error=error_sentence(message)),
            "danger",
            ((words.MATCHES_TRY_AGAIN(), self.refresh),),
        )

    def shutdown(self) -> None:
        self._runner.discard()


__all__ = ["ResearchResults", "Waiting", "error_sentence"]

"""Read a Review snapshot's spelling proofs without delaying the queue or its controls."""

from __future__ import annotations

from threading import Event
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.application.field_policies import policies_of
from beatneat.application.gui_yield import pause_for_gui
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory
    from beatneat.db.review_read_observer import ReviewReadObserver
    from beatneat.ui.review_queue_index import ReviewQueueIndex


class LetterFilter(QObject):
    """Keep only the newest request. A small queue uses the background reader too."""

    changed = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._read)
        self._runner.failed.connect(self._failed)
        self._cancel = Event()
        self._request: tuple[object, ...] | None = None
        self._bits: int | None = None
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._refresh)
        self._refresh_due = False
        self.failed = False

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def close(self) -> None:
        self._retry.stop()
        self._cancel.set()
        self._request = None
        self._runner.close()

    @staticmethod
    def _stamp(
        index: ReviewQueueIndex | None, generation: int, settings: UserSettings
    ) -> tuple[object, ...] | None:
        if index is None or not settings.review_garbled_letters:
            return None
        return id(index), generation, policies_of(settings), settings.research_punctuation

    def bits(
        self, index: ReviewQueueIndex | None, generation: int, settings: UserSettings
    ) -> int | None:
        return self._bits if self._request == self._stamp(index, generation, settings) else None

    def request(
        self,
        index: ReviewQueueIndex,
        generation: int,
        settings: UserSettings,
        factory: SessionFactory,
        observer: ReviewReadObserver,
    ) -> None:
        stamp = self._stamp(index, generation, settings)
        if self._request == stamp and not self._refresh_due:
            return
        self._refresh_due = False
        self._retry.stop()
        self._cancel.set()
        self._runner.discard()
        if self._request != stamp:
            self._bits = None
        self._request = stamp
        self.failed = False
        if stamp is None or not index.items:
            self._bits = 0
            return
        cancel = self._cancel = Event()
        items = index.items

        def pause() -> None:
            if cancel.is_set():
                raise InterruptedError
            pause_for_gui()

        def work(_progress: object) -> tuple[Event, int, bool]:
            from beatneat.application.letter_filter import letter_bits

            with long_lived_build(), factory() as session:
                version = observer.version(session)
                bits = letter_bits(session, settings, items, pause=pause)
                return cancel, bits, observer.version(session) != version

        def start() -> None:
            self._runner.start("review_letters", work)

        self._runner.replace_when_idle(start)

    @Slot()
    def _refresh(self) -> None:
        # Ask the rail for its current inputs again. A closed window never restarts work.
        if not self._cancel.is_set():
            self._refresh_due = True
            self.changed.emit()

    @Slot(str, object)
    def _read(self, _phase: str, result: object) -> None:
        cancel, bits, changed = cast("tuple[Event, int, bool]", result)
        if cancel is not self._cancel or cancel.is_set():
            return
        self._bits = bits
        if changed:
            # The observer notices even unrelated writes. Show this count now, then
            # check again after a pause. Preview always reads the current evidence.
            self._retry.start(120_000)
        self.changed.emit()

    @Slot(str, str)
    def _failed(self, _phase: str, _message: str) -> None:
        if not self._cancel.is_set():
            self.failed = True
            self.changed.emit()

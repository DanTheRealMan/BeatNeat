"""The desktop's cover facts read after its writes (0.8.15; ``cover_facts_at_write``).

``CoverFactsAtWrite`` owns the window's :class:`automation.cover_facts_at_write
.CoverFactsRefresher`. The window calls :meth:`CoverFactsAtWrite.data_changed` whenever its data
changed (``MainWindow._refresh_summary``: after every write job, Undo, restore, scan or removal);
on the GUI thread it notes whether a media write of the window still runs and whether the window
may write (it holds the writer lease, outside Safe Mode), and asks the refresher to read the
stale cover facts once no write runs. The refresher reads on its own thread and never blocks the
window; when it stored facts, :attr:`CoverFactsAtWrite.stored` is emitted on the GUI thread (the
window forwards it to ``cover_facts_changed``, so the Albums view reads its summaries again).

:meth:`shutdown` (the window's close) stops the refresher between files and waits for it; a
deleted window's object stops it too.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal
from sqlalchemy.orm import Session, sessionmaker

from beatneat.automation.cover_facts_at_write import CoverFactsRefresher


class CoverFactsAtWrite(QObject):
    """See the module."""

    # How many files' facts were stored (emitted on the GUI thread).
    stored = Signal(int)
    _stored_elsewhere = Signal(int)

    def __init__(
        self,
        *,
        factory: Callable[[], sessionmaker[Session]],
        settings: Callable[[], Any],
        writes_running: Callable[[], bool],
        may_write: Callable[[], bool],
        parent: QObject,
    ) -> None:
        super().__init__(parent)
        self._writes_running_now = writes_running
        self._may_write_now = may_write
        # Read by the refresher's thread; written here on the GUI thread only.
        self._busy = False
        self._may_write = False
        self._closed = False
        # Emitted from the refresher's thread; queued to this object's (the GUI) thread.
        self._stored_elsewhere.connect(self.stored)
        self.refresher = CoverFactsRefresher(
            factory,
            settings=settings,
            writes_running=lambda: self._busy,
            may_write=lambda: self._may_write,
            on_stored=self._stored_elsewhere.emit,
            name="mp3-cleaner-desktop-cover-facts-at-write",
        )
        refresher = self.refresher
        self.destroyed.connect(lambda *_object: refresher.stop())

    def data_changed(self) -> None:
        """The window's data changed: read the stale cover facts once no write runs."""

        if self._closed:
            return
        try:
            self._busy = bool(self._writes_running_now())
            self._may_write = bool(self._may_write_now())
        except Exception:  # a window still being built: nothing now
            return
        if not self._busy and self._may_write:
            self.refresher.request()

    def shutdown(self) -> None:
        """The window is closing: stop between files and wait (what was read is kept)."""

        self._closed = True
        self.refresher.stop()


__all__ = ["CoverFactsAtWrite"]

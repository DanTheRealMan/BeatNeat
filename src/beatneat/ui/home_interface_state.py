"""Home's remembered interface choices, read and saved off the GUI thread (0.8.59).

Keep two Home choices across restarts, as interface
state (``db/ui_state_repository.HomeInterfaceStateRepository``, ``ui-home-v1``), never as
settings: settings profiles do not carry them and no operation reads them.

* Library quality's **Show N** fold (its healthy checks shown as rows with their details).
* The paused runs **Dismiss** hid from Running and next (paused runs that can't be stopped; the
  runs themselves are untouched).

The store reads the document once when Home is built and writes it each time a choice changes.
In the desktop application both happen on a worker thread (``TaskRunner``); a newer choice made
while one is written waits for it. A choice the user makes before the read arrives wins over the
remembered one. A read-only window keeps its choices for the session.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from PySide6.QtCore import QObject

from beatneat.db.ui_state_repository import (
    HomeInterfaceState,
    HomeInterfaceStateRepository,
    kept_dismissed_runs,
)
from beatneat.ui.service_task import TaskRunner


class HomeInterfaceStore(QObject):
    """Reads Home's interface state once and saves each change (see the module)."""

    def __init__(self, window: Any, home: Any) -> None:
        super().__init__(window)
        self._window = window
        self._home = home
        self._state = HomeInterfaceState()
        self._chosen: set[str] = set()
        self._waiting: HomeInterfaceState | None = None
        self._closed = False
        self._read_runner = TaskRunner(self)
        self._read_runner.succeeded.connect(self._on_read)
        self._save_runner = TaskRunner(self)
        self._save_runner.succeeded.connect(lambda _phase, _result: self._save_waiting())
        self._save_runner.failed.connect(lambda _phase, _message: self._save_waiting())
        home.quality_details_toggled.connect(self._quality_toggled)
        home.run_dismissed.connect(self._run_dismissed)
        self._read()

    @property
    def state(self) -> HomeInterfaceState:
        return self._state

    def _background(self) -> bool:
        return bool(getattr(self._window, "_defer_startup_work", False))

    def _read(self) -> None:
        factory = self._window._session_factory

        def work(_progress: object) -> object:
            try:
                with factory() as session:
                    return HomeInterfaceStateRepository(session).load()
            except Exception:  # an unreadable database keeps the defaults
                return HomeInterfaceState()

        if not self._background():
            self._on_read("read", work(None))
            return
        self._read_runner.start("read", work)

    def _on_read(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, HomeInterfaceState):
            return
        # A choice made before the read arrived wins over the remembered one.
        if "quality" not in self._chosen:
            self._state = replace(self._state, quality_details_open=result.quality_details_open)
            self._home.set_quality_details_open(result.quality_details_open)
        # Runs dismissed before the read arrived join the remembered ones.
        runs = kept_dismissed_runs((*result.dismissed_runs, *self._state.dismissed_runs))
        self._state = replace(self._state, dismissed_runs=runs)
        self._home.set_dismissed_runs(frozenset(runs))
        if "runs" in self._chosen:
            self._save()

    def _run_dismissed(self, run_id: str) -> None:
        if run_id in self._state.dismissed_runs:
            return
        self._chosen.add("runs")
        runs = kept_dismissed_runs((*self._state.dismissed_runs, run_id))
        self._state = replace(self._state, dismissed_runs=runs)
        self._save()

    def _quality_toggled(self, open_: bool) -> None:
        if open_ == self._state.quality_details_open:
            return
        self._chosen.add("quality")
        self._state = replace(self._state, quality_details_open=open_)
        self._save()

    def _save(self) -> None:
        state = self._state
        factory = self._window._session_factory

        def work(_progress: object) -> object:
            try:
                with factory.begin() as session:
                    HomeInterfaceStateRepository(session).save(state)
            except Exception:  # read-only or unwritable: this session keeps the choice
                return False
            return True

        if not self._background():
            work(None)
            return
        if not self._save_runner.start("save", work):
            self._waiting = state

    def _save_waiting(self) -> None:
        if self._waiting is not None and not self._closed:
            self._waiting = None
            self._save()

    def shutdown(self) -> None:
        self._closed = True
        self._read_runner.discard()

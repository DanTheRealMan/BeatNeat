"""A BeatNeat that ends in the middle of taking a moved folder over, or of its Undo, or that stays
there until it is told to go on: a process of its own (``test_moved_folder_takeover``). It opens
only the made-up library it is given."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

from beatneat.application import moved_folder_takeover
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.writer_lease import WriterLease


def _end() -> None:
    print("reached", flush=True)
    os._exit(9)


def _wait(go_on: Path) -> None:
    """The change is in the middle of its transaction."""

    print("reached", flush=True)
    until = time.monotonic() + 120
    while not go_on.exists() and time.monotonic() < until:
        time.sleep(0.05)


def main(
    base: str, what: str, move_id: str, confirmation_id: str, at: str, go_on: str = ""
) -> None:
    service = AutomationService.open(AppPaths.from_base(Path(base)))
    lease = WriterLease(service.engine, kind="desktop app") if go_on else None
    if lease is not None:
        assert lease.start()
    takeover = moved_folder_takeover.FolderTakeover(
        service.session_factory,
        service._settings(),
        database_path=service.paths.database_path,
        data_dir=service.paths.data_dir,
    )
    if at != "after":
        real = getattr(moved_folder_takeover, at)

        def step(*values: Any, **more: Any) -> None:
            real(*values, **more)
            _wait(Path(go_on)) if go_on else _end()

        setattr(moved_folder_takeover, at, step)
    getattr(takeover, what)(move_id, confirmation_id)
    if lease is None:
        _end()
    else:
        lease.stop()
        service.close()


if __name__ == "__main__":
    main(*sys.argv[1:])

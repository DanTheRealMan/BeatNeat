"""Select and prepare the data family before the application opens SQLite."""

from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING

from beatneat import platform_paths
from beatneat.application.data_cutover import DataFolderCutover
from beatneat.application.data_cutover_copy import CutoverCancelled
from beatneat.application.data_cutover_state import (
    CutoverBlocked,
    CutoverLayout,
    CutoverNeeded,
    CutoverPhase,
    CutoverStore,
)
from beatneat.platform_paths import AppPaths

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


def _store() -> CutoverStore:
    legacy, current = platform_paths.platform_data_families()
    # Application startup has never selected a database from an environment URL.
    return CutoverStore(CutoverLayout(legacy, current))


def resolved_data_folder() -> AppPaths:
    store = _store()
    paths = store.select()
    receipt = store.read()
    if receipt is not None and receipt.phase == CutoverPhase.READY:
        raise CutoverNeeded("Finish the data folder startup before opening the new database.")
    return paths


def _size(size: int) -> str:
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.1f} GB"
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    return f"{size:,} bytes"


def move_detail(phase: str, done: int, total: int | None) -> str:
    if phase == "space":
        return (
            f"The move needs {_size(done)} free. {_size(total or 0)} is available. "
            "The original data folder is kept in place."
        )
    if phase == "copying":
        return f"Copying the database — {_size(done)} of {_size(total or 0)}"
    if phase == "verifying":
        return "Verifying the copied database and journal"
    if phase == "migrating":
        return "Applying database updates to the copy"
    if phase == "promoting":
        return "Putting the verified data folder in place"
    return "Preparing the data folder"


def retained_copy_detail(cutover: DataFolderCutover) -> str:
    receipt = cutover.store.read()
    if receipt is None or receipt.source is None:
        return ""
    return (
        f"The original data folder is kept at {receipt.legacy_root}. "
        f"Its database is {_size(receipt.source.size_bytes)}."
    )


class _ConsoleCopy:
    def __init__(self) -> None:
        self.phase = ""
        self.last = 0.0

    def __call__(self, phase: str, done: int, total: int | None) -> None:
        now = time.monotonic()
        if phase != self.phase or now - self.last >= 1 or (phase == "copying" and done == total):
            self.phase, self.last = phase, now
            print(move_detail(phase, done, total), file=sys.stderr, flush=True)


def prepare_data_folder(*, desktop: bool, admit_writes: bool) -> tuple[bool, QApplication | None]:
    """Bind one prepared path selection before any normal startup step."""
    application = None
    try:
        store = _store()
        cutover = DataFolderCutover(store)
        receipt = store.read()
        retained = receipt is not None or (
            store.layout.external_database and store.layout.legacy.database_path.is_file()
        )
        needs_move = False
        try:
            store.select()
        except CutoverNeeded:
            needs_move = True
        if needs_move and not admit_writes and not desktop:
            platform_paths.admit_platform_paths(store.layout.legacy, retained_root=True)
            return True, None
        if desktop and (
            needs_move or (receipt is not None and receipt.phase == CutoverPhase.READY)
        ):
            from beatneat.ui.data_cutover_dialog import run_cutover_dialog

            proceed, application = run_cutover_dialog(cutover)
            if not proceed:
                return False, application
        progress = _ConsoleCopy() if needs_move and not desktop else None
        selected = cutover.prepare(progress=progress, admit_writes=admit_writes)
        if progress is not None and (detail := retained_copy_detail(cutover)):
            print(detail, file=sys.stderr, flush=True)
    except (CutoverCancelled, KeyboardInterrupt):
        return False, application
    except CutoverBlocked as exc:
        if desktop:
            from beatneat.ui.data_cutover_dialog import show_cutover_error

            show_cutover_error(str(exc))
        raise
    platform_paths.admit_platform_paths(
        selected, retained_root=retained or store.read() is not None
    )
    return True, application

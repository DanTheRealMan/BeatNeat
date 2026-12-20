"""Verification probes for held starts (synthetic data, fake jobs only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QThread


def _window(qtbot: Any, tmp_path: Path) -> Any:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    return window


def test_every_conflicting_job_has_a_plain_name() -> None:
    from beatneat.ui.action_availability import _JOB_NAMES
    from beatneat.ui.main_window import MainWindow

    assert set(MainWindow._CONFLICTING_JOBS) <= _JOB_NAMES.keys()


@pytest.mark.parametrize(
    ("controller", "job", "name"),
    [
        ("audio_tools_controller", "integrity_job", "audio check"),
        ("library_processing_controller", "job", "library processing"),
    ],
)
def test_a_start_held_by_a_listed_job_names_it_plainly(
    qtbot: Any, tmp_path: Path, controller: str, job: str, name: str
) -> None:
    window = _window(qtbot, tmp_path)
    held = getattr(getattr(window, controller), job)
    held.thread = QThread(window)
    try:
        assert window._reject_start_while_busy()
        assert window.status_label.text() == f"Available when the {name} finishes."
    finally:
        held.thread = None

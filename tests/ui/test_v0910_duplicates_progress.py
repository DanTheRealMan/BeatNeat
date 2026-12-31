"""A keeper preference survives either way back, including a fresh window."""

from typing import Any

import pytest
from tests.ui.test_t1090_duplicates import Comparison, _open
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.ui.main_window import MainWindow


def test_removal_progress_reports_actual_work(window: MainWindow, qtbot: Any) -> None:
    service = Comparison(1)
    _open(window, qtbot, service)
    controller = window.duplicates_controller
    controller._show_removal_progress(1, 2, "Copies removed.")
    assert window.duplicates_workspace.progress_bar.value() == 1
    assert "50" in window.duplicates_workspace.status_label.text()


def test_preparation_progress_can_interrupt_before_any_group() -> None:
    from beatneat.application.duplicate_copies import candidate_clusters

    def stop(done: int, total: int, words: str) -> None:
        assert total and words
        raise InterruptedError

    with pytest.raises(InterruptedError):
        candidate_clusters([None] * 5000, tolerance=1, progress=stop)

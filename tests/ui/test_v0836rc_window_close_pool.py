"""0.8.36 (part RC): closing the window ends the shared worker processes
(``ui/main_window.closeEvent``), not only the interpreter's exit."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


def test_closing_the_window_ends_the_shared_workers(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        "beatneat.ui.main_window.shutdown_worker_pool",
        lambda **options: calls.append(options),
    )
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    assert calls == []
    window.close()
    assert calls == [{"wait_seconds": 1.0}]

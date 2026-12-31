"""Large desktop reads share one collector, even when the window opens without launch_app."""

from __future__ import annotations

import gc
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import gui_thread_priority as priority
from beatneat.ui.background_workers import LibraryProcessingWorker, ScanCancellationToken
from beatneat.ui.main_window import MainWindow


@pytest.mark.parametrize("first", [0, 1])
def test_direct_desktop_windows_share_until_the_last_close(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: int
) -> None:
    monkeypatch.setattr(priority, "_TUNED", [False])
    before = gc.get_threshold()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    windows = [MainWindow(factory, defer_startup_work=True) for _ in range(2)]
    try:
        qapp.processEvents()
        assert len(priority._COLLECTOR) == 1
        collector = priority._COLLECTOR[0]
        assert windows[first].close()
        assert windows[first].close()
        assert [collector] == priority._COLLECTOR
        for _ in range(2):
            with pytest.raises(InterruptedError), priority.long_lived_build():
                assert gc.get_threshold()[2] > before[2]
                assert priority._FULL_PAUSES[0] == 2
                raise InterruptedError
            assert priority._FULL_PAUSES[0] == 1
    finally:
        # Qt can delete a window without an accepted close.
        for window in windows:
            window.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not priority._COLLECTOR
    assert gc.get_threshold() == before
    assert not priority._TUNED[0]


def test_large_build_collects_survivors_in_smaller_batches(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    with priority.collections_in_the_event_loop(qapp):
        collector = priority._COLLECTOR[0]
        monkeypatch.setattr(priority, "_collect", calls.append)
        monkeypatch.setattr(gc, "get_count", lambda: (100_000, 2, 100))
        collector.collect_young()
        assert calls == [0]
        with priority.long_lived_build():
            collector.collect_young()
            assert calls == [0, 1]
        collector.collect_young()  # finish the build on the next timer turn
        collector.collect_young()
        assert calls == [0, 1, 1, 0]


@pytest.mark.parametrize("interrupted", [False, True])
def test_identify_protects_only_the_inventory_build(qapp: QApplication, interrupted: bool) -> None:
    paths = (Path("second.mp3"), Path("first.mp3"))
    pauses = []
    prepared = []
    failures = []

    def read() -> tuple[Path, ...]:
        pauses.append(priority._FULL_PAUSES[0])
        if interrupted:
            raise InterruptedError("Counting stopped")
        return paths

    service = Mock()
    service.process.side_effect = lambda *_args, **_kwargs: pauses.append(priority._FULL_PAUSES[0])
    worker = LibraryProcessingWorker(service, read, ScanCancellationToken())
    worker.prepared.connect(lambda scope, n: prepared.append((scope, n)))
    worker.failed.connect(failures.append)
    with priority.collections_in_the_event_loop(qapp):
        worker.run()
        assert priority._FULL_PAUSES[0] == 1
    if interrupted:
        assert failures and not prepared
        service.process.assert_not_called()
        assert pauses == [2]
    else:
        assert not failures and prepared == [(frozenset(paths), 2)]
        assert service.process.call_args.args[0] == paths
        assert pauses == [2, 1]

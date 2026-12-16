"""v0.7.56: the desktop single Apply refuses a write its rehearsal predicts would fail."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.application import uat_seed
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.ui.main_window import MainWindow

ITUNNORM = " 0000009A 00000078 00000165 00000129 000054CE 000054CE 0000203D 00001EBE 00002A44"


@pytest.fixture(autouse=True)
def _itunes_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        tags = ID3(path)
        tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunNORM", text=[ITUNNORM, ""]))
        tags.save(path, v2_version=4)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)


@pytest.mark.parametrize("rehearse", [True, False])
def test_the_apply_preflight_refuses_before_the_confirmation(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rehearse: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-rehearsal-ui")
    original = seeded.source_path.read_bytes()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    settings = UserSettings(
        backup_directory=str(seeded.backup_directory), rehearse_tag_writes=rehearse
    )
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        MainWindow,
        "_show_operation_warning",
        lambda _self, title, message: warnings.append((title, message)),
    )
    # The 0.7.54 writer: the comment's empty last value is lost, so the write is refused.
    monkeypatch.setattr(id3_writer_module, "store_values_exactly", lambda *_args: ())

    window = MainWindow(session_factory, user_settings=settings)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=5_000,
    )

    status = window.findChild(QLabel, "reviewActionStatus")
    assert seeded.source_path.read_bytes() == original
    events = FileTransactionEventStore(session_factory).list_recent(limit=10)
    if rehearse:
        assert status.text() == "Apply refused: the write would fail"
        assert "Found by rehearsing the write in memory" in status.toolTip()
        assert confirmations == []  # refused before the confirmation
        assert warnings and warnings[0][0] == "Apply refused before any write"
        assert events == ()
    else:
        # Confirmed, then refused by the writer's own staged-copy check (rolled back).
        assert confirmations  # the Apply (and the move) were confirmed
        assert not any(event.event_type == "COMMITTED" for event in events)

"""A larger restore says which original is still in recovery, and why (see the application test)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import duplicate_recycle
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.repositories import InventoryRepository


def test_a_restore_names_the_copy_that_had_to_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    songs = [tmp_path / name for name in ("one.mp3", "two.mp3")]
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        with service.session_factory.begin() as session:
            for song in songs:
                song.write_bytes(song.name.encode())
                found = song.stat()
                InventoryRepository(session).upsert_discovered_file(
                    path=song,
                    size_bytes=found.st_size,
                    modified_time_ns=found.st_mtime_ns,
                    status="ok",
                )
        service.update_settings({"backup_directory": str(recovery)})
        removal = service.preview_library_delete(songs)
        run = service.execute_library_delete(songs, confirmation_id=removal["confirmation_id"])
        project = duplicate_recycle.project_restored_removal

        def saved_right_after(factory: Any, path: Path, *args: Any, **options: Any) -> None:
            project(factory, path, *args, **options)
            if path == songs[0]:
                path.write_bytes(b"someone else's edit")

        monkeypatch.setattr(duplicate_recycle, "project_restored_removal", saved_right_after)
        preview = service.preview_recovery_restore(run_ids=[run["run_id"]])
        result = service.execute_recovery_restore(
            run_ids=[run["run_id"]], confirmation_id=preview["confirmation_id"]
        )
        rows = {Path(row["path"]): row for row in result["restored"]}
        (copy,) = recovery.rglob("one.mp3")
        assert copy.read_bytes() == b"one.mp3" and not list(recovery.rglob("two.mp3"))
        notice = rows[songs[0]]["notice"]
        assert f'"{copy}"' in notice and "notice" not in rows[songs[1]]
        store = DuplicateRecoveryEventStore(service.session_factory)
        messages = [
            str(event.payload["message"])
            for event in store.load_operation(rows[songs[0]]["restore_operation_id"])
            if event.event_type == "COMPLETED"
        ]
        assert len(messages) == 1 and messages[0].endswith(notice)

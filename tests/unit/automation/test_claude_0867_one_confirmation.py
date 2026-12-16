"""Claude's second file-safety review of the server-owned Review (0.8.67): an assistant (the public
operation) is writing the very Apply that a window confirms too. One write happens. The window is
told that the confirmation was used, never to restart the program in the middle of that write."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import uuid4

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def test_a_window_meets_an_apply_an_assistant_is_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-one-confirmation")
    reached, go = Event(), Event()
    append = FileTransactionEventStore.append

    def hold_after_the_intent(self: Any, *args: Any, **kwargs: Any) -> Any:
        event = append(self, *args, **kwargs)
        if not reached.is_set() and event.event_type == "INTENT_RECORDED":
            reached.set()
            assert go.wait(60)
        return event

    monkeypatch.setattr(FileTransactionEventStore, "append", hold_after_the_intent)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_directory": str(seed.backup_directory)})
        service.approve(seed.source_path, seed.candidate_id)
        choice = {"path": str(seed.source_path), "candidate_id": seed.candidate_id}
        preview = service.invoke("review.apply.preview", choice)
        arguments = {
            **choice,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        }
        assistant = Thread(target=service.invoke, args=("review.apply.execute", arguments))
        assistant.start()
        try:
            assert reached.wait(60)
            manager = service.operation_runs
            manager.serve()
            run = manager.submit_identified(
                "review.apply.execute",
                arguments,
                transport="desktop_review",
                request_id=uuid4().hex,
            )
            for _ in range(100):
                document = manager.document(run["run_id"], items_limit=0)
                if document["status"] not in {"queued", "running"}:
                    break
                go.wait(0.05)
        finally:
            go.set()
            assistant.join(60)
        for _ in range(200):
            document = manager.document(run["run_id"], items_limit=0)
            if document["status"] not in {"queued", "running"}:
                break
            Event().wait(0.05)
        commits = [
            event.operation_id
            for event in FileTransactionEventStore(service.session_factory).list_recent(limit=20)
            if event.event_type == "COMMITTED"
        ]
        assert len(commits) == 1
        message = str((document["error"] or {}).get("message"))
        assert "Restart" not in message, message

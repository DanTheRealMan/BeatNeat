"""Review shows the exact lyrics and waits for separate write consent."""

from pathlib import Path
from typing import Any

import pytest
from pytestqt.qtbot import QtBot


@pytest.mark.parametrize("with_sidecar", [False, True])
def test_lyrics_dialog_previews_plain_text_then_confirms_exactly(
    qtbot: QtBot,
    with_sidecar: bool,
    tmp_path: Path,
) -> None:
    from beatneat.ui.lyrics_dialog import LyricsDialog

    calls: list[tuple[str, dict[str, Any]]] = []
    path = tmp_path / "song.mp3"
    sidecar = path.with_suffix(".lrc")
    lyrics = "<b>A lantern</b>\nUnder snow"
    synced_lyrics = "[00:01.00]<b>A lantern</b>\n[00:02.00]Under snow"

    class ServiceStub:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            if operation == "review.lyrics.preview":
                return {
                    "status": "ready",
                    "source_url": "https://lrclib.net/tracks/42",
                    "confirmation_id": "a" * 64,
                    "lyrics": lyrics,
                    "sidecar": (
                        {"path": str(sidecar), "synced_lyrics": synced_lyrics}
                        if with_sidecar
                        else None
                    ),
                }
            if operation == "review.lyrics.execute":
                return {"status": "written", "operation_id": "a" * 32}
            return {"status": "undone"}

    dialog = LyricsDialog(ServiceStub, path)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.lookup.click()
    qtbot.waitUntil(dialog.write.isEnabled)
    assert dialog.lyrics.toPlainText() == (
        f"{lyrics}\n\nSynced lyrics\n{synced_lyrics}" if with_sidecar else lyrics
    )
    if with_sidecar:
        assert str(sidecar) in dialog.status.text()
    assert calls == [("review.lyrics.preview", {"path": str(path)})]
    with qtbot.waitSignal(dialog.changed, timeout=3000):
        dialog.write.click()
    assert calls[-1] == (
        "review.lyrics.execute",
        {"path": str(path), "confirmation_id": "a" * 64},
    )
    assert dialog.undo.isEnabled()
    with qtbot.waitSignal(dialog.changed, timeout=3000):
        dialog.undo.click()
    assert calls[-1] == ("review.undo", {"operation_id": "a" * 32})


def test_bulk_lyrics_dialog_requires_approval_and_undo_is_for_the_whole_batch(
    qtbot: QtBot, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from beatneat.ui.lyrics_batch_dialog import LyricsBatchDialog
    from beatneat.ui.write_confirmation import WriteConfirmationSpec

    calls: list[tuple[str, dict[str, Any]]] = []
    confirmations: list[WriteConfirmationSpec] = []
    run_id = "1" * 32
    operation_id = "2" * 32
    confirmation_id = "3" * 64
    lyrics = "A lantern\nUnder snow"
    files = [tmp_path / "first.mp3", tmp_path / "second.mp3"]

    class ServiceStub:
        operation_runs = SimpleNamespace(background=False, stop=lambda: None)

        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            if operation == "operations.runs.list":
                return {"runs": []}
            if operation == "library.lyrics.batch.lookup":
                return {
                    "run_id": run_id,
                    "status": "completed",
                    "result": {"examined": 2, "matched": 2, "batch_count": 1},
                }
            if operation == "library.lyrics.batch.preview":
                return {
                    "confirmation_id": confirmation_id,
                    "items": [
                        {
                            "path": str(path),
                            "source_url": "https://lrclib.net/tracks/42",
                            "lyrics": lyrics,
                            "sidecar": {
                                "path": str(path.with_suffix(".lrc")),
                                "synced_lyrics": "[00:01.00]A lantern",
                            },
                        }
                        for path in files
                    ],
                }
            return {
                "status": "written",
                "undo_operation": "review.bulk_undo",
                "operation_id": operation_id,
                "written": 2,
            }

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return len(confirmations) > 1

    dialog = LyricsBatchDialog(ServiceStub, confirm=confirm)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.scope.isEnabled())
    dialog.scope.setCurrentIndex(1)
    dialog.lookup.click()
    qtbot.waitUntil(dialog.preview.isEnabled)
    dialog.preview.click()
    qtbot.waitUntil(dialog.write.isEnabled)
    assert lyrics in dialog.evidence.toPlainText()
    assert all(str(path.with_suffix(".lrc")) in dialog.evidence.toPlainText() for path in files)
    dialog.write.click()
    assert calls[-1][0] == "library.lyrics.batch.preview"
    with qtbot.waitSignal(dialog.changed, timeout=3000):
        dialog.write.click()
    assert calls[-1] == (
        "library.lyrics.batch.execute",
        {"run_id": run_id, "batch": 1, "confirmation_id": confirmation_id},
    )
    with qtbot.waitSignal(dialog.changed, timeout=3000):
        dialog.undo.click()
    assert calls[-1] == ("review.bulk_undo", {"operation_id": operation_id})


@pytest.mark.parametrize("choice", ["continue", "start_over"])
def test_the_lyrics_lookup_has_pause_continue_and_cancel_and_start_asks_when_paused(
    qtbot: QtBot, choice: str
) -> None:
    """0.8.61: no Stop. Cancel asks first and sends the run's cancel; Look up lyrics on a
    paused lookup asks Continue or Start over."""

    from types import SimpleNamespace

    from beatneat.ui.job_choices import answer_with
    from beatneat.ui.lyrics_batch_dialog import LyricsBatchDialog

    calls: list[tuple[str, dict[str, Any]]] = []
    run_id = "1" * 32
    paused = {
        "run_id": run_id,
        "status": "paused",
        "stop_reason": "paused",
        "progress": {"percent": 40, "done": 4, "total": 10, "unit_name": "tracks"},
        "controls": {"pause": False, "cancel": True, "resume": True},
    }

    class ServiceStub:
        operation_runs = SimpleNamespace(background=False, stop=lambda: None)

        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            if operation == "operations.runs.list":
                return {"runs": [{"run_id": run_id}]}
            if operation == "operations.runs.get":
                return paused
            if operation == "operations.runs.cancel":
                return {**paused, "status": "cancelled", "controls": {}}
            return {"run_id": run_id, "status": "completed", "controls": {}}

    dialog = LyricsBatchDialog(ServiceStub)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.continue_run.isEnabled)
    assert not hasattr(dialog, "stop")
    assert dialog.cancel.text() == "Cancel…" and dialog.cancel.isEnabled()
    assert "paused" in dialog.status.text().lower()
    with answer_with(cancel=False) as asked:
        dialog.cancel.click()
    assert "4 of 10 tracks done" in asked[0].text
    assert not any(operation == "operations.runs.cancel" for operation, _ in calls)
    dialog.scope.setCurrentIndex(1)
    with answer_with(start=choice) as asked:  # type: ignore[arg-type]
        dialog.lookup.click()
    assert asked[0].continue_label == "Continue from 4 of 10 tracks"
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    if choice == "continue":
        assert calls[-1] == ("operations.runs.resume", {"run_id": run_id})
    else:
        assert calls[-2] == ("operations.runs.cancel", {"run_id": run_id})
        assert calls[-1] == ("library.lyrics.batch.lookup", {"scope": {"library": True}})

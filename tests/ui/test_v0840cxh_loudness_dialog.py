"""The loudness dialog shows the audit and asks before submitting an exact write."""

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from beatneat.domain.loudness import TRACK_GAIN
from beatneat.ui.loudness_dialog import LoudnessDialog


def test_loudness_dialog_confirms_the_displayed_preview(
    qapp: QApplication,
    qtbot: QtBot,
    monkeypatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "Synthetic Track.flac"
    calls = []

    class Service:
        operation_runs = SimpleNamespace(background=False, stop=lambda: None)

        def derived_writes_allowed(self) -> bool:
            return True

        def submit_operation_run(self, operation, arguments, *, transport):
            calls.append((operation, arguments, transport))
            if operation.endswith(".audit"):
                result = {
                    "items": [{"path": str(path), "findings": ["Missing track gain or peak"]}]
                }
            elif operation.endswith(".preview"):
                result = {
                    "executable": True,
                    "confirmation_id": "test-confirmation",
                    "items": [{"path": str(path), "before": {}, "after": {TRACK_GAIN: "-3.00 dB"}}],
                }
            else:
                result = {
                    "written_files": 1,
                    "items": [{"path": str(path), "status": "written"}],
                    "units": [{"bulk_operation_id": None, "file_operation_ids": ["receipt"]}],
                }
            return {"status": "completed", "operation": operation, "result": result}

    service = Service()
    parent = QWidget()
    qtbot.addWidget(parent)
    changed = []
    dialog = LoudnessDialog(parent, lambda: service, lambda: changed.append(True))
    dialog.set_scope([path])
    assert not dialog.preview_button.isEnabled()
    assert not dialog.write_button.isEnabled()
    dialog.audit_button.click()
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    assert dialog.table.item(0, 1).text() == "Missing track gain or peak"
    dialog.preview_button.click()
    qtbot.waitUntil(dialog.write_button.isEnabled)
    assert dialog.table.item(0, 3).text() == "-3.00 dB"

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    dialog.write_button.click()
    assert len(calls) == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog.write_button.click()
    qtbot.waitUntil(dialog.undo_button.isEnabled)
    assert calls[-1] == (
        "library.loudness_tags.execute",
        {"paths": [str(path)], "confirmation_id": "test-confirmation"},
        "desktop",
    )
    assert changed == [True]


def test_loudness_runs_have_pause_continue_and_cancel_and_start_asks_when_paused(
    qapp: QApplication, qtbot: QtBot, tmp_path: Path
) -> None:
    """0.8.61: no Stop. Cancel asks first (a write's Cancel says written files stay, with
    Undo); Audit on a paused audit asks Continue or Start over, and Start over cancels it."""

    from beatneat.ui.job_choices import answer_with

    path = tmp_path / "Synthetic Track.flac"
    calls: list[tuple[str, object]] = []
    paused = {
        "run_id": "r" * 32,
        "operation": "library.loudness_tags.audit",
        "status": "paused",
        "progress": {"done": 3, "total": 8},
        "controls": {"pause": False, "cancel": True, "resume": True},
    }

    class Service:
        operation_runs = SimpleNamespace(background=False, stop=lambda: None)

        def derived_writes_allowed(self) -> bool:
            return True

        def cancel_operation_run(self, run_id):
            calls.append(("cancel", run_id))
            return {**paused, "status": "cancelled", "controls": {}}

        def submit_operation_run(self, operation, arguments, *, transport):
            calls.append((operation, arguments))
            return {"status": "completed", "operation": operation, "result": {"items": []}}

    service = Service()
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = LoudnessDialog(parent, lambda: service, lambda: None)
    dialog.set_scope([path])
    assert not hasattr(dialog, "stop_button")
    dialog._service = service  # type: ignore[assignment]
    dialog._run = dict(paused)
    dialog._update_buttons()
    assert dialog.cancel_button.text() == "Cancel…" and dialog.cancel_button.isEnabled()
    assert dialog.audit_button.isEnabled()
    with answer_with(cancel=False) as asked:
        dialog.cancel_button.click()
    assert "3 of 8 files done" in asked[0].text and "Undo" not in asked[0].detail
    dialog._run = {**paused, "operation": "library.loudness_tags.execute"}
    with answer_with(cancel=False) as asked:
        dialog.cancel_button.click()
    assert "Undo" in asked[0].detail
    assert calls == []
    dialog._run = dict(paused)
    with answer_with(start="start_over") as asked:
        dialog.audit_button.click()
    assert asked[0].continue_label == "Continue from 3 of 8 files"
    qtbot.waitUntil(lambda: len(calls) == 2)
    assert calls[0] == ("cancel", "r" * 32)
    assert calls[1] == ("library.loudness_tags.audit", {"paths": [str(path)]})

"""Accuracy refit labels, comparisons and confirmations retain their original identities."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget

from beatneat.messages import display_date, display_number, load_catalog, using_catalog
from beatneat.ui import refit_dialog as refit
from beatneat.ui.accuracy_controller import AccuracyController
from beatneat.ui.operation_run_job import OperationCall, OperationRunJob
from beatneat.ui.write_confirmation import WriteConfirmationPanel, WriteConfirmationSpec


def _offline() -> Any:
    pytest.fail("This preview uses synthetic results. It must not start a service.")


def _preview() -> dict[str, Any]:
    def side(precision: float) -> dict[str, Any]:
        return {
            "song": {
                "confident": {
                    "count": 12500,
                    "share": 0.5,
                    "precision": precision,
                    "low": precision - 0.02,
                    "high": precision + 0.02,
                },
                "auc": 0.975,
                "calibration_error": 0.021,
            }
        }

    return {
        "confirmation_id": "preview-{selection}",
        "examples": 15234,
        "folds": 5,
        "model": "internal-model-384",
        "before": side(0.80),
        "after": side(0.95),
        "current_model_facts": {"shipped": True, "decisions": 24789},
        "model_facts": {"decisions": 15234, "fitted_at": "2026-12-03T10:00:00+00:00"},
        "improves": True,
    }


@pytest.mark.parametrize(
    ("language", "decision", "music", "apply_title"),
    [
        ("de", "Entscheidung", "Musikdateien", "Anpassung anwenden"),
        ("fr", "décision", "fichiers musicaux", "Appliquer le réajustement"),
        ("es", "decisión", "archivos de música", "Aplicar el reajuste"),
    ],
)
def test_model_facts_and_confirmation_in_the_reader_language(
    qtbot: Any, language: str, decision: str, music: str, apply_title: str
) -> None:
    preview = _preview()
    with using_catalog(load_catalog(language)):
        facts = preview["model_facts"]
        fitted = datetime.fromisoformat(facts["fitted_at"]).astimezone()
        assert decision in refit.model_text({"decisions": 1})
        assert refit.model_text({}) != "the model"
        assert refit.model_text({}, "") == ""
        assert refit.model_text({"fitted_at": "unknown"}, "A {model}") == "A {model}"
        name = refit.model_text(facts)
        assert display_number(15234) in name
        assert display_date(fitted.date()) in name
        shipped = refit.model_text(preview["current_model_facts"])
        assert "BeatNeat" in shipped and display_number(24789) in shipped
        apply = refit.apply_spec(preview)
        assert apply.title == apply_title
        assert display_number(15234) in apply.summary
        assert len(apply.rows) == 3
        assert apply.rows[0].before == "80 %" and apply.rows[0].after == "95 %"
        assert apply.rows[0].track != refit.FIELD_NAMES["song"]
        undo = refit.undo_spec(name)
        assert undo.scope == name[:1].upper() + name[1:]
        for spec in (apply, undo):
            panel = WriteConfirmationPanel(spec)
            qtbot.addWidget(panel)
            assert spec.kind == "change"
            assert panel.confirm_button.property("kind") == "primary"
            assert music in spec.unchanged
            assert preview["model"] not in spec.plain_text()
            assert spec.eyebrow != refit.EYEBROW
            assert "stored confidence" not in spec.plain_text()


@pytest.mark.parametrize(
    ("language", "field", "apply_label", "undo_label"),
    [
        ("de", "Feld", "Anpassung anwenden…", "Anpassung rückgängig machen…"),
        ("fr", "Champ", "Appliquer le réajustement…", "Annuler le réajustement…"),
        ("es", "Campo", "Aplicar el reajuste…", "Deshacer reajuste…"),
    ],
)
def test_refit_compares_then_asks_before_each_change(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    field: str,
    apply_label: str,
    undo_label: str,
) -> None:
    calls: list[tuple[str, dict[str, str]]] = []
    questions: list[WriteConfirmationSpec] = []
    answers = iter([False, True, False, True])
    columns: dict[str, tuple[str, ...]] = {}

    def remember(table: Any, factory: Any, key: str, *, column_ids: tuple[str, ...] = ()) -> None:
        columns[key] = tuple(column_ids)

    monkeypatch.setattr(refit, "remember_table_layout", remember)

    def confirm(parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        questions.append(spec)
        return next(answers)

    with using_catalog(load_catalog(language)):
        owner = QWidget()
        qtbot.addWidget(owner)
        job = OperationRunJob(
            owner,
            _offline,
            "library.evidence_confidence.refit.preview",
            key="confidence_refit",
            label="Refit preview",
            unit="fits",
        )
        refresh = OperationRunJob(
            owner,
            _offline,
            "library.evidence_confidence.refresh",
            key="confidence_refresh",
            label="Stored confidence",
            unit="candidates",
        )
        call = OperationCall(owner, _offline)
        monkeypatch.setattr(
            call, "call", lambda operation, arguments: calls.append((operation, arguments))
        )
        dialog = refit.RefitDialog(
            owner, preview_job=job, refresh_job=refresh, call=call, confirm=confirm
        )
        qtbot.addWidget(dialog)
        assert dialog.apply_button.text() == apply_label
        assert dialog.undo_button.text() == undo_label
        assert dialog.table.horizontalHeaderItem(0).text() == field
        assert columns["confidence-refit-results"] == ("Field", "Measure", "Now", "After the refit")
        assert [control for _, control in dialog._job_buttons] == ["pause", "resume", "cancel"]
        assert all(
            "refit preview" not in button.accessibleName() for button, _ in dialog._job_buttons
        )
        preview = _preview()
        dialog.show_preview(preview)
        assert dialog.table.rowCount() == 12
        assert dialog.table.item(0, 2).text().startswith("80 %")
        assert dialog.table.item(1, 2).text().startswith(display_number(12500))
        assert dialog.table.item(2, 2).text() == "0,975"
        assert dialog.table.item(3, 3).text() == "0,021"
        assert "No value" not in dialog.table.item(6, 2).text()
        assert display_number(24789) in dialog.status.text()
        assert preview["model"] not in dialog.status.text()
        assert "right more often" not in dialog.verdict.text()
        dialog.apply()
        assert calls == []
        dialog.apply()
        assert calls == [(refit.EXECUTE, {"confirmation_id": preview["confirmation_id"]})]
        call.succeeded.emit(
            refit.EXECUTE,
            {
                "operation_id": "keep-{id}",
                "model_facts": preview["model_facts"],
                "refresh": {"selected": 0},
            },
        )
        assert "research now uses" not in dialog.status.text()
        assert dialog.undo_button.isEnabled()
        dialog.undo()
        assert len(calls) == 1
        dialog.undo()
        assert calls[-1] == (refit.UNDO, {"operation_id": "keep-{id}"})
        assert len(questions) == 4 and all(q.kind == "change" for q in questions)
        assert display_number(15234) in questions[-1].scope
        call.succeeded.emit(refit.UNDO, {"model_facts": {"shipped": True}})
        assert "BeatNeat" in dialog.status.text()
        assert dialog.undo_button.isHidden()
        call.failed.emit(refit.EXECUTE, "Supplied details {id} & Ä")
        assert dialog.status.text() == "Supplied details {id} & Ä"


def test_accuracy_controller_offers_the_last_active_model_without_renaming_the_job(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_create_ui_automation_service", _offline, raising=False)
    monkeypatch.setattr(window, "register_tool_job", lambda job: None, raising=False)
    with using_catalog(load_catalog("de")):
        controller = AccuracyController(window)  # type: ignore[arg-type]
        monkeypatch.setattr(
            controller,
            "_last_refit",
            lambda: {
                "status": "active",
                "fitted_on": 15234,
                "operation_id": "op-ä",
                "model": "private-model",
            },
        )
        controller.open_refit("undo")
        dialog = controller._dialog
        assert dialog is not None
        assert dialog._undo_operation == "op-ä"
        assert "15.234 Entscheidungen" in dialog._undo_model
        assert "private-model" not in dialog._undo_model
        assert controller.preview_job().operation == "library.evidence_confidence.refit.preview"
        assert controller.preview_job().job.label == "Refit preview"
        dialog.close()
        controller.shutdown()


def test_refit_progress_preserves_unrecognized_service_messages(qtbot: Any) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    job = OperationRunJob(
        owner,
        _offline,
        "library.evidence_confidence.refit.preview",
        key="confidence_refit",
        label="Refit preview",
        unit="fits",
    )
    refresh = OperationRunJob(
        owner,
        _offline,
        "library.evidence_confidence.refresh",
        key="confidence_refresh",
        label="Stored confidence",
        unit="candidates",
    )
    with using_catalog(load_catalog("de")):
        dialog = refit.RefitDialog(
            owner, preview_job=job, refresh_job=refresh, call=OperationCall(owner, _offline)
        )
        qtbot.addWidget(dialog)
        job.run = {"status": "running", "progress": {"message": "Reading the decided proposals"}}
        job.job.begin(19)
        dialog._show_job()
        assert "Reading" not in dialog.status.text() and "fits" not in dialog.status.text()
        assert "Entscheidungen" in dialog.status.text()
        assert job.job.unit == "fits" and not dialog.preview_button.isEnabled()
        assert "Available when" not in dialog.preview_button.toolTip()
        refresh.run = {
            "status": "running",
            "progress": {"done": 3, "total": 13005, "message": "Worked out 3 of 13,005 candidates"},
        }
        refresh.job.begin(13005, done=3)
        dialog._show_refresh()
        assert "13.005" in dialog.verdict.text() and "candidates" not in dialog.verdict.text()
        refresh.run["progress"]["message"] = "Worked out 7 of 13,005 candidates"
        dialog._show_refresh()
        assert dialog.verdict.text().startswith("Worked out 7 of 13,005 candidates")
        assert refresh.job.unit == "candidates"

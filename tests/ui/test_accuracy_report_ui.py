"""Analytics > Accuracy, the check-up's refit finding and the refit preview dialog."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QPushButton
from tests.accuracy_report_fixtures import NOW, Track, build_library

from beatneat.application import accuracy_report
from beatneat.application.evidence_confidence import default_model
from beatneat.application.library_analytics import compute_tab, filter_options
from beatneat.config import UserSettings
from beatneat.ui.accuracy_report_panel import ACCURACY_TAB, AccuracyReportPanel, read_accuracy
from beatneat.ui.analytics_workspace import AnalyticsWorkspace
from beatneat.ui.operation_run_job import OperationRunJob
from beatneat.ui.refit_dialog import (
    EXECUTE,
    UNDO,
    RefitDialog,
    apply_spec,
    comparison_rows,
    model_text,
    undo_spec,
)
from beatneat.ui.tools_checkup import REFIT_FINDING, LibraryCheckup
from beatneat.ui.tools_workspace import ToolsCallbacks, ToolsWorkspace


def _measure(count: int, right: int, status: str = "behind") -> dict[str, Any]:
    low, high = accuracy_report.wilson_interval(right, count) or (None, None)
    return {
        "count": count,
        "right": right,
        "kept": 1,
        "corrected": count - right - 1,
        "accuracy": right / count,
        "low": low,
        "high": high,
        "status": status,
        "status_text": accuracy_report.STATUS_WORDS[status],
    }


def _document(*, suggested: bool = True) -> dict[str, Any]:
    report = {
        "id": "a" * 32,
        "created_at": "2026-12-01T04:00:00+00:00",
        "window_days": 30,
        "model": "shipped",
        "target": 0.95,
        "decisions": {"judged": 120, "accepted": 100, "kept": 5, "corrected": 15},
        "confident": _measure(100, 85),
        "not_confident": _measure(20, 12, "too_few"),
        "fields": [
            {"field": "title", "label": "Title", "confident": _measure(100, 97, "on_target")},
            {"field": "date", "label": "Date", "confident": _measure(90, 80)},
        ],
        "kinds": [
            {
                "kind": "fingerprint",
                "label": "the file's audio fingerprint",
                "confident": _measure(60, 55, "near"),
            }
        ],
        "not_measured": [
            {"field": "cover", "label": "Cover", "reason": "Covers are not measured."}
        ],
        "refit": {"suggested": suggested, "reason": "Below the 95 % target."},
    }
    history = [
        {"created_at": "2026-12-01T04:00:00+00:00", "accuracy": 0.85, "too_few": False},
        {"created_at": "2026-11-01T04:00:00+00:00", "accuracy": 0.97, "too_few": False},
        {"created_at": "2026-10-01T04:00:00+00:00", "accuracy": 1.0, "too_few": True},
    ]
    return {
        "latest": {
            "report": report,
            "refit": {"reason": "Below the 95 % target.", "accuracy": 0.85} if suggested else None,
            "last_refit": None,
        },
        "history": {"items": history},
    }


def test_the_panel_shows_the_report_tables_sparkline_and_refit_offer(qtbot: Any) -> None:
    opened: list[str] = []
    panel = AccuracyReportPanel(
        _document,
        open_refit=opened.append,
        schedule_text=lambda: "Monthly, on the 1st at 04:00",
        background=lambda: False,
    )
    qtbot.addWidget(panel)
    panel.resize(900, 900)
    panel.show()
    panel.shown()
    assert panel.headline_value.text() == "85 %"
    assert "100 confident proposals" in panel.headline_detail.text()
    assert "target 95 %" in panel.headline_detail.text()
    assert panel.headline_status.text() == "Behind the target"
    assert panel.headline_status.property("tone") == "danger"
    assert panel.fields_table.rowCount() == 2
    assert panel.fields_table.item(0, 0).text() == "Title"
    assert panel.fields_table.item(0, 1).text() == "97 %"
    assert panel.fields_table.item(0, 4).text() == "On target"
    assert panel.kinds_table.rowCount() == 1
    assert panel.kinds_table.item(0, 4).text() == "Below the target, within the error bars"
    # Oldest first; the report with too few decisions is marked.
    points = panel.sparkline.points()
    assert [value for _label, value, _few in points] == [1.0, 0.97, 0.85]
    assert [few for _label, _value, few in points] == [True, False, False]
    assert "Covers are not measured." in panel.not_measured.text()
    assert panel.refit_banner.isVisibleTo(panel)
    panel.refit_button.click()
    assert opened == ["preview"]
    assert panel.findChild(QPushButton, "accuracyRunButton") is not None


def test_the_panel_says_when_there_is_no_report_yet(qtbot: Any) -> None:
    panel = AccuracyReportPanel(
        lambda: {"latest": {"report": None, "refit": None}, "history": {"items": []}},
        schedule_text=lambda: "Monthly, on the 1st at 04:00",
        background=lambda: False,
    )
    qtbot.addWidget(panel)
    panel.shown()
    assert panel.status.text().startswith("No report yet.")
    assert "monthly, on the 1st at 04:00" in panel.status.text()
    assert not panel.headline_card.isVisibleTo(panel)
    assert not panel.refit_banner.isVisibleTo(panel)


def test_reopening_accuracy_while_reading_uses_the_same_answer(qtbot: Any) -> None:
    reads = []

    def read() -> dict[str, Any]:
        reads.append(1)
        return _document()

    panel = AccuracyReportPanel(read)
    qtbot.addWidget(panel)
    panel.shown()
    panel.shown()
    qtbot.waitUntil(lambda: not panel._runner.busy)
    assert reads == [1]
    panel.shutdown()


def test_analytics_has_an_accuracy_tab_that_reads_the_stored_reports(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = build_library(
        tmp_path, [*(Track() for _ in range(20)), *(Track(outcome="title") for _ in range(20))]
    )
    accuracy_report.run_report(factory, UserSettings(), model=default_model(), now=NOW)
    reads: list[int] = []

    def read() -> dict[str, Any]:
        reads.append(1)
        return read_accuracy(factory)

    panel = AccuracyReportPanel(read, open_refit=lambda _mode: None, background=lambda: False)
    workspace = AnalyticsWorkspace(
        lambda tab_id, filters: compute_tab(factory, tab_id, filters),
        lambda: filter_options(factory),
        background=lambda: False,
        accuracy_panel=panel,
    )
    qtbot.addWidget(workspace)
    workspace.resize(1200, 900)
    workspace.show()
    workspace.show_tab(ACCURACY_TAB)
    assert workspace.tab_bar.tabText(workspace.tab_bar.currentIndex()) == "Quality"
    assert workspace.page_bar.tabText(workspace.page_bar.currentIndex()) == "Accuracy"
    assert workspace.pages.currentWidget() is panel
    assert reads == [1]
    assert not workspace.export_button.isVisibleTo(workspace)
    assert panel.headline_value.text() == "50 %"
    assert panel.refit_banner.isVisibleTo(panel)
    # Back to a Library tab: its figures again.
    workspace.show_tab("overview")
    assert workspace.pages.currentWidget() is workspace.page("overview")
    assert workspace.export_button.isVisibleTo(workspace)
    workspace.shutdown()


def test_the_checkup_shows_the_refit_suggestion_first_and_opens_the_preview(qtbot: Any) -> None:
    opened: list[bool] = []
    panel = LibraryCheckup(lambda: None, lambda _key: None, open_refit=lambda: opened.append(True))
    qtbot.addWidget(panel)
    panel.resize(1140, 680)
    panel.show()
    panel.show_results({}, plex_enabled=True)
    panel.show_refit(
        {
            "accuracy": 0.85,
            "reason": "Proposals shown as confident were right 85 % of the time.",
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    first = panel._visible_rows()[0]
    assert first.objectName() == f"toolsFinding_{REFIT_FINDING}"
    assert first.findChild(QLabel, "toolsSuggestionBadge").text() == "Suggestion"
    assert "right 85 % of the time" in first.name.text()
    assert panel.findChild(QLabel, "toolsCheckupHeading").text() == "Needs you · 1"
    button = first.findChild(QPushButton, "toolsFindingReview")
    assert button.text() == "Preview refit"
    button.click()
    assert opened == [True]
    panel.show_refit(None)
    assert panel.refit_card is None
    assert not panel.findChild(QLabel, "toolsCheckupHeading").isVisibleTo(panel)


def test_the_tools_hub_reads_the_standing_suggestion(qtbot: Any, tmp_path: Path) -> None:
    factory = build_library(
        tmp_path, [*(Track() for _ in range(20)), *(Track(outcome="title") for _ in range(20))]
    )
    accuracy_report.run_report(factory, UserSettings(), model=default_model(), now=NOW)
    opened: list[bool] = []
    workspace = ToolsWorkspace(
        factory,
        lambda: object(),
        ToolsCallbacks(
            lambda _key: None,
            lambda _topic: None,
            lambda: None,
            lambda _key: None,
            open_refit_preview=lambda: opened.append(True),
        ),
        plex_enabled=lambda: False,
        defer_reads=lambda: False,
    )
    qtbot.addWidget(workspace)
    workspace.resize(1140, 680)
    workspace.show()
    workspace.refresh_states()
    checkup = workspace.findChild(LibraryCheckup)
    assert checkup is not None and checkup.refit_card is not None
    checkup.refit_card.button.click()
    assert opened == [True]
    workspace.shutdown()


class _Call(QObject):
    succeeded = Signal(str, object)
    failed = Signal(str, str)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.busy = False

    def call(self, operation: str, arguments: dict[str, Any]) -> bool:
        self.calls.append((operation, dict(arguments)))
        return True


def _side(precision: float, count: int) -> dict[str, Any]:
    confident = {
        "count": count,
        "right": round(precision * count),
        "share": 0.5,
        "precision": precision,
        "low": precision - 0.03,
        "high": precision + 0.02,
    }
    return {
        name: {"auc": 0.8, "calibration_error": 0.02, "confident": confident}
        for name in ("song", "album", "date")
    }


def test_the_refit_dialog_compares_applies_on_confirmation_and_offers_undo(qtbot: Any) -> None:
    def no_service() -> Any:
        raise AssertionError("no run is started in this test")

    preview_job = OperationRunJob(
        None,
        no_service,
        "library.evidence_confidence.refit.preview",
        key="p",
        label="Refit preview",
    )  # type: ignore[arg-type]
    refresh_job = OperationRunJob(
        None, no_service, "library.evidence_confidence.refresh", key="r", label="Stored confidence"
    )  # type: ignore[arg-type]
    call = _Call()
    answers = iter([False, True, True])
    specs: list[Any] = []

    def confirm(_parent: Any, spec: Any) -> bool:
        specs.append(spec)
        return next(answers)

    dialog = RefitDialog(
        None,
        preview_job=preview_job,
        refresh_job=refresh_job,
        call=call,  # type: ignore[arg-type]
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    preview = {
        "confirmation_id": "c" * 32,
        "examples": 2500,
        "folds": 5,
        "current_model": "shipped",
        "model": "evidence-v1-2500-abcd1234",
        "current_model_facts": {"decisions": 22630, "fitted_at": None, "shipped": True},
        "model_facts": {
            "decisions": 2500,
            "fitted_at": "2026-12-03T10:00:00+00:00",
            "shipped": False,
        },
        "before": _side(0.88, 1000),
        "after": _side(0.96, 900),
        "improves": True,
    }
    assert len(comparison_rows(preview)) == 12
    dialog.show_preview(preview)
    assert dialog.table.rowCount() == 12
    assert dialog.table.item(0, 2).text().startswith("88 %")
    assert dialog.table.item(0, 3).text().startswith("96 %")
    assert "right more often" in dialog.verdict.text()
    # 0.8.58: plain words for each model, never its internal name.
    assert "evidence-v1" not in dialog.status.text()
    assert "the model that came with BeatNeat, fitted from 22,630 decisions" in (
        dialog.status.text()
    )
    assert "from 2,500 decisions" in dialog.status.text()
    assert dialog.apply_button.isEnabled()
    dialog.apply()  # the confirmation is declined: nothing is applied
    assert call.calls == []
    dialog.apply()
    assert call.calls == [(EXECUTE, {"confirmation_id": "c" * 32})]
    call.succeeded.emit(
        EXECUTE,
        {
            "operation_id": "d" * 32,
            "model": preview["model"],
            "model_facts": preview["model_facts"],
            "refresh": {"selected": 0},
        },
    )
    assert dialog.undo_button.isVisibleTo(dialog)
    assert "research now uses the model fitted on" in dialog.status.text()
    assert "evidence-v1" not in dialog.status.text()
    dialog.undo()
    assert call.calls[-1] == (UNDO, {"operation_id": "d" * 32})
    # The refit changes no file: both confirmations use the normal accent, not amber.
    assert [spec.kind for spec in specs] == ["change", "change", "change"]
    assert "evidence-v1" not in specs[-1].plain_text()
    assert specs[-1].scope.startswith("The model fitted on")


def test_the_refit_confirmations_change_no_file_and_name_no_model(qtbot: Any) -> None:
    from beatneat.ui.write_confirmation import WriteConfirmationPanel

    preview = {"examples": 2500, "before": _side(0.88, 1000), "after": _side(0.96, 900)}
    for spec in (apply_spec(preview), undo_spec(model_text({"decisions": 2500}))):
        panel = WriteConfirmationPanel(spec)
        qtbot.addWidget(panel)
        assert spec.kind == "change"
        assert panel.confirm_button.property("kind") == "primary"
        assert "music files" in spec.plain_text()
    assert model_text({}, "the current model") == "the current model"
    assert model_text({"decisions": 1, "fitted_at": None, "shipped": False}) == (
        "the model fitted from 1 decision"
    )


def test_the_research_settings_hold_the_report_day_time_and_window(qtbot: Any) -> None:
    from PySide6.QtWidgets import QFormLayout, QWidget

    from beatneat.ui.hard_track_settings import HardTrackSettingsGroup

    group = HardTrackSettingsGroup(
        UserSettings(accuracy_report_day=12, accuracy_report_time="22:45")
    )
    holder = QWidget()
    qtbot.addWidget(holder)
    form = QFormLayout(holder)
    group.add_rows(form)
    widgets = group.field_widgets()
    assert widgets["accuracy_report_day"].objectName() == "accuracyReportDaySpinBox"
    assert widgets["accuracy_report_time"].objectName() == "accuracyReportTimeEdit"
    values = group.values()
    assert (values["accuracy_report_day"], values["accuracy_report_time"]) == (12, "22:45")
    assert values["accuracy_report_schedule"] == "monthly"
    assert values["accuracy_report_window_days"] == 30
    # An unfinished time keeps the saved one.
    group.report_time.setText("2")
    assert group.values()["accuracy_report_time"] == "22:45"
    group.report_time.setText("06:05")
    group.report_day.setValue(28)
    assert (group.values()["accuracy_report_day"], group.values()["accuracy_report_time"]) == (
        28,
        "06:05",
    )
    UserSettings(
        **{key: value for key, value in group.values().items() if key.startswith("accuracy_")}
    )


def test_the_refit_preview_has_pause_continue_and_cancel_and_asks_when_paused(
    qtbot: Any, monkeypatch: Any
) -> None:
    """0.8.61: no Stop. Cancel asks first; Preview refit on a paused preview asks Continue or
    Start over."""

    from beatneat.ui.job_choices import answer_with

    def no_service() -> Any:
        raise AssertionError("no run is started in this test")

    preview_job = OperationRunJob(
        None,
        no_service,
        "library.evidence_confidence.refit.preview",
        key="p",
        label="Refit preview",
    )  # type: ignore[arg-type]
    refresh_job = OperationRunJob(
        None, no_service, "library.evidence_confidence.refresh", key="r", label="Stored confidence"
    )  # type: ignore[arg-type]
    dialog = RefitDialog(
        None,
        preview_job=preview_job,
        refresh_job=refresh_job,
        call=_Call(),  # type: ignore[arg-type]
    )
    qtbot.addWidget(dialog)
    preview_job.run = {"status": "running"}
    dialog._show_job()
    assert not dialog.preview_button.isEnabled()
    assert (
        dialog.preview_button.toolTip() == "Available when the confidence refit preview finishes."
    )
    dialog.start_preview()
    assert dialog.status.text() == dialog.preview_button.toolTip()
    assert [button.text() for button, _control in dialog._job_buttons] == [
        "Pause",
        "Continue",
        "Cancel…",
    ]
    preview_job.run = {
        "run_id": "p" * 32,
        "status": "paused",
        "progress": {"done": 2, "total": 5},
        "controls": {"pause": False, "cancel": True, "resume": True},
    }
    preview_job.job.begin(5, done=2)
    preview_job.job.state = "paused"
    dialog._show_job()
    assert dialog.preview_button.isEnabled()
    continued: list[bool] = []
    cancelled: list[bool] = []
    monkeypatch.setattr(preview_job, "resume", lambda: continued.append(True) or True)
    monkeypatch.setattr(preview_job, "cancel", lambda: cancelled.append(True))
    with answer_with(start="continue") as asked:
        dialog.preview_button.click()
    assert asked[0].continue_label == "Continue from 2 of 5 items"
    assert continued == [True]
    cancel_button = next(button for button, control in dialog._job_buttons if control == "cancel")
    with answer_with(cancel=False):
        cancel_button.click()
    assert cancelled == []
    with answer_with(cancel=True):
        cancel_button.click()
    assert cancelled == [True]

"""The window's accuracy report and model refit: Analytics > Accuracy and the refit preview.

One controller owns the report run, the refit preview run, the stored-confidence refresh run
and the apply and undo calls (``ui/operation_run_job``), so Analytics, the Tools check-up and the
activity strip share them. Each runs in this window's automation service while it holds the
database writer, else on the automation server holding it. Built lazily: nothing is imported or
read until Analytics or the check-up asks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.accuracy_report_panel import AccuracyReportPanel
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.operation_run_job import OperationCall, OperationRunJob
    from beatneat.ui.refit_dialog import RefitDialog


class AccuracyController(WindowController):
    """Build the Accuracy tab and open the refit preview (see the module)."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._jobs: dict[str, OperationRunJob] = {}
        self._call: OperationCall | None = None
        self._dialog: RefitDialog | None = None
        self.panel: AccuracyReportPanel | None = None
        self._closed = False

    # -- the shared runs ------------------------------------------------------------------------

    def _server(self) -> Any:
        return self._window.writer_lease_controller.connect_tool_server()

    def _job(self, operation: str, key: str, label: str, unit: str) -> OperationRunJob:
        job = self._jobs.get(key)
        if job is None:
            from beatneat.ui.operation_run_job import OperationRunJob

            window = self._window
            job = OperationRunJob(
                self,
                window._create_ui_automation_service,
                operation,
                key=key,
                label=label,
                unit=unit,
                server_factory=self._server,
            )
            window.register_tool_job(job.job)
            self._jobs[key] = job
        return job

    def report_job(self) -> OperationRunJob:
        return self._job(
            "library.accuracy_report.run", "accuracy_report", "Accuracy report", "decisions"
        )

    def preview_job(self) -> OperationRunJob:
        return self._job(
            "library.evidence_confidence.refit.preview", "confidence_refit", "Refit preview", "fits"
        )

    def refresh_job(self) -> OperationRunJob:
        return self._job(
            "library.evidence_confidence.refresh",
            "confidence_refresh",
            "Stored confidence",
            "candidates",
        )

    def _operation_call(self) -> OperationCall:
        if self._call is None:
            from beatneat.ui.operation_run_job import OperationCall

            self._call = OperationCall(
                self, self._window._create_ui_automation_service, server_factory=self._server
            )
        return self._call

    # -- Analytics > Accuracy -------------------------------------------------------------------

    def build_panel(self, parent: QWidget | None = None) -> AccuracyReportPanel:
        from beatneat.application.accuracy_report import describe_schedule
        from beatneat.ui.accuracy_report_panel import AccuracyReportPanel, read_accuracy

        window = self._window
        factory = window._session_factory
        panel = AccuracyReportPanel(
            lambda: read_accuracy(factory),
            job=self.report_job(),
            open_refit=self.open_refit,
            schedule_text=lambda: describe_schedule(window._user_settings),
            background=lambda: bool(getattr(window, "_defer_startup_work", False)),
            parent=parent,
        )
        self.panel = panel
        return panel

    # -- the refit preview ----------------------------------------------------------------------

    def open_refit(self, mode: str = "preview") -> None:
        """Open the refit preview (``preview``: and start it) or offer Undo (``undo``)."""

        if self._closed:
            return
        from beatneat.ui.refit_dialog import RefitDialog, model_text

        dialog = self._dialog
        if dialog is None:
            dialog = RefitDialog(
                self._window,
                preview_job=self.preview_job(),
                refresh_job=self.refresh_job(),
                call=self._operation_call(),
                changed=self._refit_changed,
            )
            self._dialog = dialog
        if mode == "undo":
            applied = self._last_refit()
            operation = applied.get("operation_id")
            if isinstance(operation, str) and applied.get("status") == "active":
                facts = {
                    "decisions": applied.get("fitted_on"),
                    "fitted_at": applied.get("fitted_at"),
                }
                dialog.offer_undo(operation, model_text(facts, ""))
        elif dialog.preview is None:
            dialog.start_preview()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _last_refit(self) -> dict[str, Any]:
        from beatneat.application.accuracy_report import latest_report

        try:
            last = latest_report(self._window._session_factory).get("last_refit")
        except Exception:
            return {}
        return dict(last) if isinstance(last, dict) else {}

    def _refit_changed(self) -> None:
        if self.panel is not None:
            self.panel.mark_stale(reload=True)
        tools = getattr(self._window, "tools_workspace", None)
        if tools is not None:
            tools.refresh_states()

    def shutdown(self) -> None:
        self._closed = True
        for job in self._jobs.values():
            job.shutdown()
        if self._call is not None:
            self._call.shutdown()
        if self.panel is not None:
            self.panel.shutdown()
        super().shutdown()


__all__ = ["AccuracyController"]

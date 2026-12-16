"""Settings > Integrations: the research lane and the operation runs.

Research beside writes (``research_lane_concurrent``): whether the automation API or MCP server
runs a research operation (``library.process``, ``library.deep_research`` ...) beside a media
write when the files they name differ (``automation/lanes.py``). Run retention
(``operation_run_retention_days``): how long a finished operation run (``operations.runs.*``) is
kept. Runs a drain paused (``operation_runs_resume_after_restart``): whether the restarted API
server resumes the runs ``automation drain --stop-runs`` paused. Unreachable storage wait
(``source_outage_wait_seconds``) and Runs paused by an outage
(``operation_runs_resume_after_outage``): how long a run waits for storage that stopped answering
before it pauses, and whether the server resumes it when the storage answers again
(``ui/setting_details/production_fixes_0793.py``). All are read by the servers; the rows sit
below Automation access. Each row's info button and search text come from its settings-reference
row and its informational (``ui/setting_details/operation_runs.py``,
``ui/setting_details/production_fixes_0792.py``).
"""

from __future__ import annotations

from typing import Final, cast

from PySide6.QtWidgets import QComboBox, QSpinBox

from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.wrapping_check_box import WrappingCheckBox

# 0.7.92: what the restarted API server does with the runs a drain paused.
RESUME_AFTER_RESTART_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Continue them when the server is back · Recommended", "automatic"),
    ("Leave paused for Continue", "manual"),
)
RESUME_AFTER_RESTART_LABEL: Final = "Runs a drain paused"
# 0.7.93: how long a run waits for storage that stopped answering, and
# what the server does with a run such an outage paused.
OUTAGE_WAIT_LABEL: Final = "Unreachable storage wait"
RESUME_AFTER_OUTAGE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Continue them when the storage answers · Recommended", "automatic"),
    ("Leave paused for Continue", "manual"),
)
RESUME_AFTER_OUTAGE_LABEL: Final = "Runs paused by an outage"


class OperationRunSettingsGroup(ScalarSettingsEditors):
    """Automation run and identification concurrency preferences."""

    rows = (
        ScalarSettingRow(
            "research_lane_concurrent",
            "Research beside writes",
            "researchLaneConcurrentCheckBox",
            "Let the automation server research other files while it writes media",
            "switch",
            text="Run research beside media writes on other files",
            tooltip=(
                "On by default. The automation API or MCP server runs Library processing or Deep "
                "Research beside a Full Auto batch or another media write when they name different "
                "files, sharing the provider rate limits; research of a file being written waits. "
                "Off: research and media writes take turns."
            ),
        ),
        ScalarSettingRow(
            "operation_run_retention_days",
            "Run retention",
            "operationRunRetentionDaysSpinBox",
            "Days a finished operation run is kept",
            "number",
            minimum=1,
            maximum=3650,
            suffix=" days",
            tooltip=(
                "How long the server keeps a finished job's items, per-track receipts and "
                "result. Default 30 days. Paused jobs are kept until resumed or "
                "cancelled."
            ),
        ),
        ScalarSettingRow(
            "operation_runs_resume_after_restart",
            RESUME_AFTER_RESTART_LABEL,
            "operationRunsResumeAfterRestartComboBox",
            "What the restarted automation API server does with the runs a drain paused",
            "choice",
            RESUME_AFTER_RESTART_CHOICES,
            tooltip=(
                "When an update hands over writing, each run pauses at its next safe "
                "boundary. Continue lets the restarted server resume runs once it can "
                "write. Leave paused waits for you to choose Continue."
            ),
        ),
        ScalarSettingRow(
            "source_outage_wait_seconds",
            OUTAGE_WAIT_LABEL,
            "sourceOutageWaitSecondsSpinBox",
            "Seconds a run waits for storage that stopped answering before it pauses",
            "number",
            minimum=0,
            maximum=1800,
            step=30,
            suffix=" s",
            tooltip=(
                "A tranche job that meets a network error or an unavailable volume checks "
                "the storage four times over this many seconds before trying those files "
                "again. If storage still does not answer, the run pauses with its "
                "progress saved."
            ),
        ),
        ScalarSettingRow(
            "operation_runs_resume_after_outage",
            RESUME_AFTER_OUTAGE_LABEL,
            "operationRunsResumeAfterOutageComboBox",
            "What the automation server does with a run a storage outage paused",
            "choice",
            RESUME_AFTER_OUTAGE_CHOICES,
            tooltip=(
                "If a run paused because storage stopped answering, Continue lets the "
                "server check every 30 seconds and resume when the storage responds. "
                "Leave paused waits for you to choose Continue."
            ),
        ),
    )

    @property
    def research_lane(self) -> WrappingCheckBox:
        return cast(WrappingCheckBox, self.controls["research_lane_concurrent"])

    @property
    def retention_days(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["operation_run_retention_days"])

    @property
    def resume_after_restart(self) -> QComboBox:
        return cast(QComboBox, self.controls["operation_runs_resume_after_restart"])

    @property
    def outage_wait(self) -> QSpinBox:
        return cast(QSpinBox, self.controls["source_outage_wait_seconds"])

    @property
    def resume_after_outage(self) -> QComboBox:
        return cast(QComboBox, self.controls["operation_runs_resume_after_outage"])

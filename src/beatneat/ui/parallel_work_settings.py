"""Settings > Library and scanning > Folders and scanning: worker processes and the share's read
lanes (0.8.35).

Per-item Python work (classifying every track, parsing the tags a scan reads) runs in worker
processes (``application/parallel_work``). The rows, both machine-local:

* Worker processes (``worker_processes``): 0 is Automatic (the physical cores minus two, fewer
  when free memory is short); 1 keeps the work in the program's own process.
* Network share: files read at once (``nas_read_lanes``): how many files the work that reads one
  file per item reads from the share at once.

The rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/parallel_work.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.settings_presets import workload_choices
from beatneat.config import UserSettings
from beatneat.ui import review_messages as words
from beatneat.ui.settings_workspace import set_search_terms

WORKERS_ROW: Final = "Worker processes"
LANES_ROW: Final = "Network share: files read at once"
ROW_LABELS: Final[dict[str, str]] = {
    "worker_processes": WORKERS_ROW,
    "nas_read_lanes": LANES_ROW,
}


class ParallelWorkSettingsGroup:
    """Build, load and read the worker-process rows of the Library settings form."""

    def __init__(
        self, settings: UserSettings, *, compare: Callable[[], None] | None = None
    ) -> None:
        self.compare = QPushButton(words.WORKLOAD())
        self.compare.setObjectName("workloadPreview")
        self.compare.setAccessibleName(self.compare.text())
        self.compare.setMinimumHeight(28)
        set_search_terms(self.compare, "quiet", "balanced", "fast", "preset", "speed", "load")
        if compare is not None:
            self.compare.clicked.connect(compare)
        self.workers = QSpinBox()
        self.workers.setObjectName("workerProcessesSpinBox")
        self.workers.setAccessibleName(
            "How many worker processes share the work of classifying tracks and reading tags"
        )
        self.workers.setRange(0, 32)
        self.workers.setSpecialValueText("Automatic")
        self.workers.setSuffix(" processes")
        set_search_terms(
            self.workers, "parallel", "processes", "cores", "CPU", "speed", "performance"
        )
        self.lanes = QSpinBox()
        self.lanes.setObjectName("nasReadLanesSpinBox")
        self.lanes.setAccessibleName("How many files are read from the network share at once")
        self.lanes.setRange(1, 32)
        self.lanes.setSuffix(" files")
        set_search_terms(self.lanes, "parallel", "network share", "NAS", "reads", "performance")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(self.compare)
        form.addRow(WORKERS_ROW, self.workers)
        form.addRow(LANES_ROW, self.lanes)

    def set_values(self, settings: UserSettings) -> None:
        self.workers.setValue(settings.worker_processes)
        self.lanes.setValue(settings.nas_read_lanes)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "worker_processes": self.workers.value(),
            "nas_read_lanes": self.lanes.value(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {"worker_processes": self.workers, "nas_read_lanes": self.lanes}


def compare_workloads(
    parent: QWidget, current: UserSettings, stage: Callable[[dict[str, int]], None]
) -> None:
    """Show values, never infer a preset from an existing configuration."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(words.WORKLOAD())
    dialog.setAccessibleName(dialog.windowTitle())
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    layout = QVBoxLayout(dialog)
    note = QLabel(words.WORKLOAD_INTRO())
    note.setWordWrap(True)
    layout.addWidget(note)
    choices = workload_choices(current)
    labels = {
        "own": words.WORKLOAD_OWN(),
        "quiet": words.WORKLOAD_QUIET(),
        "balanced": words.WORKLOAD_BALANCED(),
        "fast": words.WORKLOAD_FAST(),
    }
    rows = {
        "worker_processes": words.WORKLOAD_WORKERS(),
        "nas_read_lanes": words.WORKLOAD_READS(),
        "duplicate_copies_analysis_workers": words.WORKLOAD_DUPLICATES(),
        "conversion_workers": words.WORKLOAD_CONVERSION(),
        "decode_verify_workers": words.WORKLOAD_DECODE(),
    }
    from beatneat.ui.table_fit import explain_cut_titles

    table = QTableWidget(len(rows), len(choices))
    explain_cut_titles(table.horizontalHeader())
    table.setObjectName("workloadComparison")
    table.setAccessibleName(dialog.windowTitle())
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setHorizontalHeaderLabels(list(labels.values()))
    table.setVerticalHeaderLabels(list(rows.values()))
    for column, key in enumerate(labels):
        for row, field in enumerate(rows):
            value = choices[key][field]
            item = QTableWidgetItem(str(value) if value else words.WORKLOAD_AUTO())
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, column, item)
    table.resizeColumnsToContents()
    table.verticalHeader().setMinimumSectionSize(28)
    layout.addWidget(table)
    actions = QHBoxLayout()
    layout.addLayout(actions)

    def choose(key: str) -> None:
        dialog.accept()
        stage(choices[key])

    for key, label in labels.items():
        button = QPushButton(label)
        button.setObjectName("workload_" + key)
        button.setAccessibleName(label)
        button.setMinimumHeight(28)
        if key == "own":
            button.clicked.connect(dialog.reject)
            button.setDefault(True)
        else:
            button.clicked.connect(lambda _checked=False, name=key: choose(name))
        actions.addWidget(button)
    dialog.resize(700, 340)
    dialog.open()


__all__ = [
    "LANES_ROW",
    "ROW_LABELS",
    "WORKERS_ROW",
    "ParallelWorkSettingsGroup",
    "compare_workloads",
]

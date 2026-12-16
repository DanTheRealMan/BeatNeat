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

from typing import Any, Final

from PySide6.QtWidgets import QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

WORKERS_ROW: Final = "Worker processes"
LANES_ROW: Final = "Network share: files read at once"
ROW_LABELS: Final[dict[str, str]] = {
    "worker_processes": WORKERS_ROW,
    "nas_read_lanes": LANES_ROW,
}


class ParallelWorkSettingsGroup:
    """Build, load and read the worker-process rows of the Library settings form."""

    def __init__(self, settings: UserSettings) -> None:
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


__all__ = ["LANES_ROW", "ROW_LABELS", "WORKERS_ROW", "ParallelWorkSettingsGroup"]

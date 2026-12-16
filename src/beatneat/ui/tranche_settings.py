"""Settings > Integrations: the tranche jobs.

A tranche job (``library.tranche.execute``, automation only) writes a reviewed decisions document
end to end: a pilot first, verified at a gate, then the rest in planned Full Auto batches
(``full_auto_batch_size``). Pilot size (``tranche_pilot_size``) and Gate failures
(``tranche_gate_max_failures``) are read when a job is created and bound into it. The rows sit
below Run retention; each row's info button and search text come from its settings-reference row
and its informational (``ui/setting_details/tranche_jobs.py``).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFormLayout, QSpinBox

from beatneat.config import UserSettings


class TrancheSettingsGroup:
    """Build, load and read the tranche-job rows of a Settings form."""

    def __init__(self, settings: UserSettings) -> None:
        self.pilot_size = QSpinBox()
        self.pilot_size.setObjectName("tranchePilotSizeSpinBox")
        self.pilot_size.setAccessibleName("Tracks a tranche job writes and verifies first")
        self.pilot_size.setRange(0, 256)
        self.pilot_size.setSuffix(" tracks")
        self.pilot_size.setSpecialValueText("No pilot")
        self.pilot_size.setToolTip(
            "How many tracks a tranche writes and verifies first when its decisions "
            "document has no pilot. It takes tracks in turn from each kind of decision. "
            "Default 40. Set 0 to write the confirmed batch without a pilot."
        )
        self.gate_failures = QSpinBox()
        self.gate_failures.setObjectName("trancheGateMaxFailuresSpinBox")
        self.gate_failures.setAccessibleName("Pilot failures a tranche job's gate accepts")
        self.gate_failures.setRange(0, 256)
        self.gate_failures.setSpecialValueText("None (any failure stops)")
        self.gate_failures.setToolTip(
            "How many pilot tracks may fail verification before a tranche job stops at its gate "
            "(status gate_failed; continue_after_gate goes on). Default 0: any failure stops."
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Tranche pilot", self.pilot_size)
        form.addRow("Tranche gate failures", self.gate_failures)

    def set_values(self, settings: UserSettings) -> None:
        self.pilot_size.setValue(settings.tranche_pilot_size)
        self.gate_failures.setValue(settings.tranche_gate_max_failures)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "tranche_pilot_size": self.pilot_size.value(),
            "tranche_gate_max_failures": self.gate_failures.value(),
        }

"""Settings > Plugins (plugins that propose): the rows of the Plugins group.

* Plugins (``plugins_allowed``), Automation may install plugins (``plugin_automation_installs``),
  Plugin evidence in Deep Research (``plugin_evidence_in_deep_research``), Developer mode
  (``plugins_developer_mode``) and the Plugin folder (``plugin_folder``);
* Limits: proposals per run and per day, time per batch, memory and processor share per plugin;
* Installed plugins: a note on where plugins are listed and installed, and what removing one
  does with its waiting proposals (``plugin_removal_proposals``).

No control here changes a library file, so none is amber. The rows' info buttons and search text
come from their settings-reference rows and their informationals
(``ui/setting_details/plugins.py``). Nothing here reads the database or a file.
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

ROW_LABELS: Final[dict[str, str]] = {
    "plugins_allowed": "Plugins allowed",
    "plugin_automation_installs": "Automation may install plugins",
    "plugin_evidence_in_deep_research": "Plugin evidence in Deep Research",
    "plugins_developer_mode": "Developer mode",
    "plugin_folder": "Plugin folder",
    "plugin_proposals_per_run": "Proposals per run",
    "plugin_proposals_per_day": "Proposals per day",
    "plugin_batch_time_limit_seconds": "Time per batch",
    "plugin_memory_limit_mb": "Memory per plugin",
    "plugin_cpu_limit_percent": "Processor share per plugin",
    "plugin_removal_proposals": "When a plugin is removed",
}
INSTALLED_NOTE: Final = (
    "Install, update, grant and remove plugins below, or through the API, MCP and the command "
    "line: each shows the plugin, its version and every permission first, and asks you to "
    "confirm exactly that. Plugins cannot run in this version yet."
)
_TERMS: Final = ("plugin", "plugins", "extension", "add-on", "reviewed", "sandbox")


def _spin(name: str, accessible: str, minimum: int, maximum: int, suffix: str = "") -> QSpinBox:
    spin = QSpinBox()
    spin.setObjectName(name)
    spin.setAccessibleName(accessible)
    spin.setRange(minimum, maximum)
    spin.setGroupSeparatorShown(True)
    if suffix:
        spin.setSuffix(suffix)
    set_search_terms(spin, *_TERMS)
    return spin


class PluginSettingsGroup:
    """Build, load and read the Plugins group's rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.allowed = QComboBox()
        self.allowed.setObjectName("pluginsAllowedComboBox")
        self.allowed.setAccessibleName("Plugins allowed on this computer")
        self.allowed.addItem("Off", "off")
        self.allowed.addItem("Reviewed plugins only", "reviewed")
        set_search_terms(self.allowed, *_TERMS)
        self.automation_installs = WrappingCheckBox(
            "Let the API, MCP and command line install plugins and grant permissions"
        )
        self.automation_installs.setObjectName("pluginAutomationInstallsCheckBox")
        self.automation_installs.setAccessibleName("Automation may install plugins")
        set_search_terms(self.automation_installs, *_TERMS, "automation", "mcp", "api")
        self.deep_research = WrappingCheckBox(
            "Plugin sources add evidence to Deep Research, labelled with the plugin"
        )
        self.deep_research.setObjectName("pluginEvidenceInDeepResearchCheckBox")
        self.deep_research.setAccessibleName("Plugin evidence in Deep Research")
        set_search_terms(self.deep_research, *_TERMS, "research", "evidence")
        self.developer_mode = WrappingCheckBox(
            "Allow unsigned plugins in development from the development folder"
        )
        self.developer_mode.setObjectName("pluginsDeveloperModeCheckBox")
        self.developer_mode.setAccessibleName("Plugin developer mode")
        set_search_terms(self.developer_mode, *_TERMS, "developer", "unsigned")
        self.folder = QLineEdit()
        self.folder.setObjectName("pluginFolderEdit")
        self.folder.setAccessibleName("Plugin folder")
        self.folder.setPlaceholderText("Empty: the data folder's plugins folder")
        set_search_terms(self.folder, *_TERMS, "folder")
        self.per_run = _spin(
            "pluginProposalsPerRunSpinBox", "Proposals one plugin may send in one run", 1, 5000
        )
        self.per_day = _spin(
            "pluginProposalsPerDaySpinBox",
            "Proposals one plugin may send in 24 hours",
            1,
            20000,
        )
        self.batch_seconds = _spin(
            "pluginBatchTimeLimitSpinBox", "Time per plugin batch in seconds", 5, 600, " s"
        )
        self.memory_mb = _spin(
            "pluginMemoryLimitSpinBox", "Memory per plugin in megabytes", 256, 2048, " MB"
        )
        self.memory_mb.setSingleStep(64)
        self.cpu_percent = _spin(
            "pluginCpuLimitSpinBox", "Processor share per plugin in percent", 10, 100, " %"
        )
        self.cpu_percent.setSingleStep(10)
        self.removal = QComboBox()
        self.removal.setObjectName("pluginRemovalProposalsComboBox")
        self.removal.setAccessibleName("When a plugin is removed: its waiting proposals")
        self.removal.addItem("Withdraw its waiting proposals", "withdraw")
        self.removal.addItem("Keep them", "keep")
        set_search_terms(self.removal, *_TERMS, "remove", "withdraw")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABELS["plugins_allowed"], self.allowed)
        form.addRow(ROW_LABELS["plugin_automation_installs"], self.automation_installs)
        form.addRow(ROW_LABELS["plugin_evidence_in_deep_research"], self.deep_research)
        form.addRow(ROW_LABELS["plugins_developer_mode"], self.developer_mode)
        form.addRow(ROW_LABELS["plugin_folder"], self.folder)
        form.addRow(ROW_LABELS["plugin_proposals_per_run"], self.per_run)
        form.addRow(ROW_LABELS["plugin_proposals_per_day"], self.per_day)
        form.addRow(ROW_LABELS["plugin_batch_time_limit_seconds"], self.batch_seconds)
        form.addRow(ROW_LABELS["plugin_memory_limit_mb"], self.memory_mb)
        form.addRow(ROW_LABELS["plugin_cpu_limit_percent"], self.cpu_percent)
        form.addRow(ROW_LABELS["plugin_removal_proposals"], self.removal)

    def set_values(self, settings: UserSettings) -> None:
        self.allowed.setCurrentIndex(max(0, self.allowed.findData(settings.plugins_allowed)))
        self.automation_installs.setChecked(bool(settings.plugin_automation_installs))
        self.deep_research.setChecked(bool(settings.plugin_evidence_in_deep_research))
        self.developer_mode.setChecked(bool(settings.plugins_developer_mode))
        self.folder.setText(settings.plugin_folder or "")
        self.per_run.setValue(int(settings.plugin_proposals_per_run))
        self.per_day.setValue(int(settings.plugin_proposals_per_day))
        self.batch_seconds.setValue(int(settings.plugin_batch_time_limit_seconds))
        self.memory_mb.setValue(int(settings.plugin_memory_limit_mb))
        self.cpu_percent.setValue(int(settings.plugin_cpu_limit_percent))
        removal = self.removal.findData(settings.plugin_removal_proposals)
        self.removal.setCurrentIndex(max(0, removal))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "plugins_allowed": self.allowed.currentData(),
            "plugin_automation_installs": self.automation_installs.isChecked(),
            "plugin_evidence_in_deep_research": self.deep_research.isChecked(),
            "plugins_developer_mode": self.developer_mode.isChecked(),
            "plugin_folder": self.folder.text().strip() or None,
            "plugin_proposals_per_run": self.per_run.value(),
            "plugin_proposals_per_day": self.per_day.value(),
            "plugin_batch_time_limit_seconds": self.batch_seconds.value(),
            "plugin_memory_limit_mb": self.memory_mb.value(),
            "plugin_cpu_limit_percent": self.cpu_percent.value(),
            "plugin_removal_proposals": self.removal.currentData(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "plugins_allowed": self.allowed,
            "plugin_automation_installs": self.automation_installs,
            "plugin_evidence_in_deep_research": self.deep_research,
            "plugins_developer_mode": self.developer_mode,
            "plugin_folder": self.folder,
            "plugin_proposals_per_run": self.per_run,
            "plugin_proposals_per_day": self.per_day,
            "plugin_batch_time_limit_seconds": self.batch_seconds,
            "plugin_memory_limit_mb": self.memory_mb,
            "plugin_cpu_limit_percent": self.cpu_percent,
            "plugin_removal_proposals": self.removal,
        }


def isolation_note() -> QLabel:
    """The sandbox row's note (``@pluginsIsolationNote``): the layers around a plugin here, or
    the notice that it runs in WebAssembly alone."""

    from beatneat.application.plugin_process import isolation_note as note_text

    note = QLabel(note_text())
    note.setObjectName("pluginsIsolationNote")
    note.setWordWrap(True)
    note.setAccessibleName("Plugin sandbox")
    return note


def installed_note() -> QLabel:
    """The Installed plugins row's note (a row without a setting, ``@pluginsInstalledNote``)."""

    note = QLabel(INSTALLED_NOTE)
    note.setObjectName("pluginsInstalledNote")
    note.setWordWrap(True)
    note.setAccessibleName("Installed plugins")
    return note


__all__ = [
    "INSTALLED_NOTE",
    "ROW_LABELS",
    "PluginSettingsGroup",
    "installed_note",
    "isolation_note",
]

"""Settings > Plugins > Installed plugins: the plugins on this computer and their dialogs (0.8.62).

Two rows without a setting, beside the Installed plugins note:

* ``@pluginsInstalledList`` (:class:`InstalledPluginsPanel`): the installed plugins (name,
  version, state, what each may do, proposals waiting in Review) and **Install…**,
  **Update…**, **Permissions…**, **Enable**, **Disable**, **Remove…**, **Run…** (phase 5
  part 2: the selected enabled plugin's checks, sources and reports, on the shared job
  controls: ``ui/plugin_run_dialog``) and **Refresh**;
* ``@pluginSandboxRemoval`` (:class:`PluginSandboxRow`): **Remove plugin sandbox…**, which
  lists every plugin AppContainer profile the app made and the plugin-host runtime folder,
  removes them after a confirmation and says what it removed
  (``application/plugin_sandbox_cleanup``).

Install, Update and Permissions open :class:`PluginPreviewDialog`: the plugin, its version,
author, trust and every permission as a check box with its explanation (network hosts and
reading audio start unticked), the warnings and what it needs of Memory per plugin. Each change
of a tick previews again, and **Install**, **Update** or **Grant** uses exactly the confirmation
of the preview on screen (stored, single-use, bound to the plugin's revision:
``application/plugin_service``). Unticking alone is a revoke: it needs no confirmation and ends
every earlier one. Remove opens :class:`PreviewConfirmDialog` with where the package goes and
how many proposals wait. Enable and Disable act at once (Enable checks the package and the
reviewed list again).

Everything is the desktop's own :class:`~beatneat.application.plugin_service.PluginService`
(``origin="desktop"``) and runs off the GUI thread on the shared task runner
(:class:`BackgroundCalls`, 0.8.65). While this window may not write the database (beside an
automation server that writes), the actions say why and change nothing. No control here changes a
library file.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import shiboken6
from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    fit_table_contents,
    remember_table_layout,
)
from beatneat.ui.thread_lifetime import DestructionGuard, release_threads_before_destruction

LIST_LABEL: Final = "Plugins on this computer"
SANDBOX_LABEL: Final = "Plugin sandbox profiles"
SANDBOX_TEXT: Final = "Remove plugin sandbox…"
SANDBOX_NOTE: Final = (
    "Removes every plugin's Windows AppContainer profile and the plugin-host runtime folder. "
    "Installed plugins stay; the next plugin start makes them again."
)
COLUMNS: Final = ("Plugin", "Version", "State", "May", "Waiting in Review")
STATE_WORDS: Final = {
    "enabled": "Enabled",
    "disabled": "Disabled",
    "needs_update": "Needs an update",
    "revoked": "Revoked by the reviewed list",
    "removed": "Removed",
}
PACKAGE_FILTER: Final = "Plugin packages (*.mp3cplugin)"
_TERMS: Final = ("plugin", "plugins", "install", "permissions", "sandbox", "remove")
ServiceFactory = Callable[[], Any]
Blocked = Callable[[], str]


class BackgroundCalls(QObject):
    """One call at a time off the GUI thread; its answer comes back on the GUI thread.

    0.8.65: the call runs on the shared task runner (``ui/service_task.TaskRunner``) and under
    the ``ui/thread_lifetime`` rules. Before, each call had a ``QThread`` of its own, without a
    parent, and a worker that was never deleted on its own thread: the GUI thread dropped it, so
    Shiboken deleted it there (the access violation in PySide's ``retrieveMetaObject``). The
    answer of a call let go of early (a dialog closed, a preview superseded) also reached the
    callbacks of the next call. Now:

    * the worker deletes itself on its own thread, and the answer arrives once that thread has
      ended, so a callback may start the next call at once;
    * :meth:`release` makes the running call's answer go nowhere;
    * the thread belongs to the owner, and a deferred delete of the owner first waits for it or
      sets it aside (``thread_lifetime.DestructionGuard``), as the main window does for all its
      threads;
    * so does a deferred delete of any of the owner's parents, guarded when a call starts: a
      parent that is deleted deletes the owner directly, with no deferred delete of its own, and
      the running thread went with it (the process ended, 0xC0000409).
    """

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._owner = parent
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(self._failed)
        self._done: Callable[[Any], None] | None = None
        self._refused: Callable[[str], None] | None = None
        self._guard = DestructionGuard(parent, self._before_owner_deleted)
        self._parent_guards: list[DestructionGuard] = []

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def start(
        self,
        action: Callable[[], object],
        done: Callable[[Any], None],
        refused: Callable[[str], None],
    ) -> bool:
        if not self._runner.start("call", lambda _progress: action()):
            return False
        self._done, self._refused = done, refused
        self._guard_parents()
        return True

    def _guard_parents(self) -> None:
        """Guard each of the owner's parents now (the same release as the owner's own guard),
        once each; a guard goes with its parent."""

        self._parent_guards = [guard for guard in self._parent_guards if shiboken6.isValid(guard)]
        guarded = [guard.parent() for guard in self._parent_guards]
        parent = self._owner.parent()
        while parent is not None:
            if not any(parent is seen for seen in guarded):
                self._parent_guards.append(DestructionGuard(parent, self._before_owner_deleted))
            parent = parent.parent()

    def release(self) -> None:
        """The owner no longer wants the running call's answer (it closes): the answer goes
        nowhere, and the call's thread is waited for briefly; one that takes longer ends on its
        own and is then deleted."""

        self._done = self._refused = None
        self._runner.close()

    def _before_owner_deleted(self) -> None:
        if not shiboken6.isValid(self):
            return  # the owner went before its parent, and its own guard released the thread
        self.release()
        release_threads_before_destruction(self._owner, workers=[self._runner.worker])

    @Slot(str, object)
    def _succeeded(self, _phase: str, result: object) -> None:
        done, self._done, self._refused = self._done, None, None
        if done is not None:
            done(result)

    @Slot(str, str)
    def _failed(self, _phase: str, reason: str) -> None:
        refused, self._done, self._refused = self._refused, None, None
        if refused is not None:
            refused(reason)


def _wrapped(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class PluginPreviewDialog(QDialog):
    """Install, Update or Permissions: every permission, previewed again at each change."""

    def __init__(
        self,
        title: str,
        action_text: str,
        preview: Callable[[list[str] | None], dict[str, Any]],
        execute: Callable[[list[str], str | None], dict[str, Any]],
        *,
        grants: Sequence[str] | None = None,
        revoke_needs_no_confirmation: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pluginPreviewDialog")
        self.setWindowTitle(title)
        self._preview_call = preview
        self._execute_call = execute
        self._action_text = action_text
        self._revoke_free = revoke_needs_no_confirmation
        self._calls = BackgroundCalls(self)
        self._again = False
        self.preview: dict[str, Any] | None = None
        self.result_document: dict[str, Any] | None = None
        self.boxes: dict[str, QCheckBox] = {}
        layout = QVBoxLayout(self)
        self.heading = _wrapped("Reading the plugin…", "pluginPreviewHeading")
        layout.addWidget(self.heading)
        self.details = _wrapped("", "pluginPreviewDetails")
        layout.addWidget(self.details)
        permissions = QLabel("Permissions (tick what it may do)")
        permissions.setObjectName("pluginPreviewPermissionsTitle")
        layout.addWidget(permissions)
        self.permissions = QWidget()
        self.permissions.setObjectName("pluginPreviewPermissions")
        self._permissions_layout = QVBoxLayout(self.permissions)
        self._permissions_layout.setContentsMargins(12, 0, 0, 0)
        layout.addWidget(self.permissions)
        self.warnings = _wrapped("", "pluginPreviewWarnings")
        layout.addWidget(self.warnings)
        self.status = _wrapped("", "pluginPreviewStatus")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.action = QPushButton(action_text)
        self.action.setObjectName("pluginPreviewActionButton")
        self.action.setEnabled(False)
        self.action.clicked.connect(self.confirm)
        buttons.addButton(self.action, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(620, 520)
        self._start_preview(list(grants) if grants is not None else None)

    @property
    def busy(self) -> bool:
        return self._calls.busy

    def ticked(self) -> list[str]:
        return [grant for grant, box in self.boxes.items() if box.isChecked()]

    def _start_preview(self, grants: list[str] | None) -> None:
        self.action.setEnabled(False)
        self.status.setText("Checking the plugin and its permissions…")
        if not self._calls.start(
            lambda: self._preview_call(grants), self._previewed, self._refused
        ):
            self._again = True

    def _changed(self, *_: object) -> None:
        self.preview = None
        self._start_preview(self.ticked())

    def _refused(self, reason: str) -> None:
        self.preview = None
        self.status.setText(f"Refused: {reason}")
        self.action.setEnabled(False)
        self._follow_up()

    def _follow_up(self) -> None:
        if self._again:
            self._again = False
            self._start_preview(self.ticked())

    def _previewed(self, document: dict[str, Any]) -> None:
        if self._again:
            self._follow_up()
            return
        self.preview = document
        plugin = document.get("plugin", {})
        self.heading.setText(
            f"<b>{plugin.get('name', '')}</b> {plugin.get('version', '')}"
            + (f" (now {document['previous_version']})" if document.get("previous_version") else "")
        )
        lines = [str(plugin.get("badge") or "")]
        if plugin.get("summary"):
            lines.append(str(plugin["summary"]))
        if plugin.get("author"):
            lines.append(f"By {plugin['author']} · licence {plugin.get('license', '')}")
        trust = document.get("trust") or {}
        if trust.get("level") == "reviewed_list":
            lines.append(
                f"On the reviewed list (sequence {trust.get('reviewed_list_sequence')}), signed "
                "by its author."
            )
        elif trust.get("level") == "in_development":
            lines.append("In development: not reviewed and not signed.")
        self.details.setText("\n".join(line for line in lines if line))
        self._rebuild(document.get("permissions", []))
        warnings = [str(item) for item in document.get("warnings", [])]
        self.warnings.setText("\n".join(f"⚠ {item}" for item in warnings))
        self.warnings.setVisible(bool(warnings))
        needs = document.get("needs_confirmation", True)
        # A permissions preview says what changes; an install or update always does something.
        changed = bool(document["added"] or document["removed"]) if "added" in document else True
        if self._revoke_free and not needs:
            self.action.setText("Revoke" if document.get("removed") else self._action_text)
            self.status.setText(
                "Revoking takes effect at once and needs no confirmation; it ends every earlier "
                "confirmation, so granting again needs a new preview."
                if document.get("removed")
                else "Nothing changes."
            )
        else:
            self.action.setText(self._action_text)
            self.status.setText(
                f"{self._action_text} exactly what this preview shows: the confirmation is "
                "used once, within ten minutes."
            )
        self.action.setEnabled(changed)

    def _rebuild(self, lines: Sequence[Mapping[str, Any]]) -> None:
        for box in self.boxes.values():
            self._permissions_layout.removeWidget(box)
            box.deleteLater()
        self.boxes = {}
        for line in lines:
            grant = str(line["grant"])
            box = QCheckBox(f"{line['label']}: {line['detail']}")
            box.setObjectName(f"pluginGrant:{grant}")
            box.setAccessibleName(str(line["label"]))
            box.setChecked(bool(line.get("granted")))
            if line.get("warning"):
                box.setToolTip(str(line["warning"]))
            box.toggled.connect(self._changed)
            self._permissions_layout.addWidget(box)
            self.boxes[grant] = box

    def confirm(self) -> None:
        preview = self.preview
        if preview is None or self.busy:
            return
        grants = list(preview.get("grants", self.ticked()))
        needs = preview.get("needs_confirmation", True) or not self._revoke_free
        confirmation = str(preview["confirmation_id"]) if needs else None
        self.action.setEnabled(False)
        self.status.setText("Saving…")
        self._calls.start(
            lambda: self._execute_call(grants, confirmation), self._executed, self._refused
        )

    def _executed(self, document: dict[str, Any]) -> None:
        self.result_document = document
        self.accept()

    def done(self, result: int) -> None:
        self._calls.release()
        super().done(result)


class PreviewConfirmDialog(QDialog):
    """Remove…: what the preview says, then the action with its confirmation."""

    def __init__(
        self,
        title: str,
        action_text: str,
        preview: Callable[[], dict[str, Any]],
        describe: Callable[[dict[str, Any]], str],
        execute: Callable[[str], dict[str, Any]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pluginConfirmDialog")
        self.setWindowTitle(title)
        self._describe = describe
        self._execute_call = execute
        self._calls = BackgroundCalls(self)
        self.preview: dict[str, Any] | None = None
        self.result_document: dict[str, Any] | None = None
        layout = QVBoxLayout(self)
        self.text = _wrapped("Reading…", "pluginConfirmText")
        layout.addWidget(self.text)
        self.status = _wrapped("", "pluginConfirmStatus")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.action = QPushButton(action_text)
        self.action.setObjectName("pluginConfirmActionButton")
        self.action.setEnabled(False)
        self.action.clicked.connect(self.confirm)
        buttons.addButton(self.action, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, 260)
        self._calls.start(preview, self._previewed, self._refused)

    @property
    def busy(self) -> bool:
        return self._calls.busy

    def _previewed(self, document: dict[str, Any]) -> None:
        self.preview = document
        self.text.setText(self._describe(document))
        self.action.setEnabled(True)

    def _refused(self, reason: str) -> None:
        self.status.setText(f"Refused: {reason}")
        self.action.setEnabled(False)

    def confirm(self) -> None:
        if self.preview is None or self.busy:
            return
        confirmation = str(self.preview["confirmation_id"])
        self.action.setEnabled(False)
        self._calls.start(lambda: self._execute_call(confirmation), self._executed, self._refused)

    def _executed(self, document: dict[str, Any]) -> None:
        self.result_document = document
        self.accept()

    def done(self, result: int) -> None:
        self._calls.release()
        super().done(result)


def removal_text(preview: Mapping[str, Any]) -> str:
    plugin = preview.get("plugin", {})
    waiting = int(preview.get("waiting_proposals", 0))
    lines = [
        f"Remove {plugin.get('name', '')} {plugin.get('version', '')}?",
        f"Its package moves to {preview.get('folder_destination')}; nothing is deleted, and its "
        "history stays in the plugin journal.",
    ]
    if waiting:
        lines.append(
            f"{waiting} of its proposals wait in Review; they are "
            + ("withdrawn." if preview.get("withdraw_proposals") else "kept.")
            + " (When a plugin is removed, in Settings > Plugins.)"
        )
    return "\n\n".join(lines)


class _ShowingPanel(QWidget):
    """The panel's widget: it reads the plugins the first time it is shown."""

    def __init__(self, shown: Callable[[], None]) -> None:
        super().__init__()
        self._shown = shown
        self._seen = False

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._seen:
            self._seen = True
            self._shown()


class InstalledPluginsPanel:
    """The ``@pluginsInstalledList`` row: the installed plugins and their actions."""

    def __init__(
        self,
        service: ServiceFactory,
        blocked: Blocked | None = None,
        run: Callable[[Mapping[str, Any]], object] | None = None,
    ) -> None:
        self._service = service
        self._blocked: Blocked = blocked or (lambda: "")
        # Opens the Run a plugin window for a plugin (the main window's; None: no Run…).
        self._run = run
        self._allowed = False
        self.plugins: list[dict[str, Any]] = []
        self.dialog: QDialog | None = None
        # What the last action did, shown before the listing that follows it.
        self._notice = ""
        self.widget = _ShowingPanel(self.refresh)
        self.widget.setObjectName("pluginsInstalledList")
        self._calls = BackgroundCalls(self.widget)
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("installedPluginsTable")
        self.table.setAccessibleName("Installed plugins")
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self._table_layout: PersistentTableBehavior | None = None
        self.table.setMaximumHeight(180)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        set_search_terms(self.table, *_TERMS)
        layout.addWidget(self.table)
        self.buttons: dict[str, QPushButton] = {}
        # Two short rows (phase 5 part 2: with Run… one row no longer fits a narrow Settings
        # view with large text): what is installed, then using it.
        for actions in (
            (
                ("install", "Install…", self.install),
                ("update", "Update…", self.update),
                ("permissions", "Permissions…", self.permissions),
                ("remove", "Remove…", self.remove),
            ),
            (
                ("enable", "Enable", self.enable),
                ("disable", "Disable", self.disable),
                ("run", "Run…", self.run),
                ("refresh", "Refresh", self.refresh),
            ),
        ):
            row = QHBoxLayout()
            row.setSpacing(6)
            for key, text, handler in actions:
                button = QPushButton(text)
                button.setObjectName(f"plugin{key.capitalize()}Button")
                button.clicked.connect(lambda _checked=False, act=handler: act())
                set_search_terms(button, *_TERMS)
                row.addWidget(button)
                self.buttons[key] = button
            row.addStretch(1)
            layout.addLayout(row)
        self.status = _wrapped("", "installedPluginsStatus")
        layout.addWidget(self.status)
        self._selection_changed()

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(LIST_LABEL, self.widget)

    # -- reading ---------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._calls.busy

    def refresh(self) -> None:
        self._calls.start(lambda: self._service().list_plugins(), self._listed, self._refused)

    def _listed(self, document: dict[str, Any]) -> None:
        selected = self.selected()
        self.plugins = list(document.get("plugins", []))
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.plugins))
        for index, plugin in enumerate(self.plugins):
            granted = [line["label"] for line in plugin.get("permissions", []) if line["granted"]]
            values = (
                str(plugin.get("name", "")),
                str(plugin.get("version", "")),
                STATE_WORDS.get(str(plugin.get("state")), str(plugin.get("state"))),
                "; ".join(granted) or "Nothing granted",
                str(plugin.get("waiting_proposals", 0)),
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(str(plugin.get("badge", "")) if column == 0 else value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, str(plugin.get("id", "")))
                self.table.setItem(index, column, cell)
        self.table.setSortingEnabled(True)
        fit_table_contents(self.table)
        if self._table_layout is None:
            self._table_layout = remember_table_layout(
                self.table,
                getattr(self.widget.window(), "_session_factory", None),
                "installed-plugins",
            )
        if selected is not None:
            self.select(str(selected.get("id", "")))
        runtime = document.get("runtime") or {}
        allowed = document.get("plugins_allowed") == "reviewed"
        self._allowed = allowed and bool(runtime.get("available", True))
        parts = [
            f"{len(self.plugins)} installed."
            if self.plugins
            else "No plugin is installed. Install… opens a reviewed .mp3cplugin package."
        ]
        if not allowed:
            parts.append("Plugins allowed is off, so none can run.")
        if runtime and not runtime.get("available", False):
            parts.append(str(runtime.get("reason", "")))
        notice, self._notice = self._notice, ""
        self.status.setText(" ".join(part for part in (notice, *parts) if part))
        self._selection_changed()

    def _refused(self, reason: str) -> None:
        self.status.setText(f"Refused: {reason}")
        self._selection_changed()

    def selected(self) -> dict[str, Any] | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        return self._by_id(self._row_id(rows[0].row()))

    def _row_id(self, row: int) -> str:
        cell = self.table.item(row, 0)
        return "" if cell is None else str(cell.data(Qt.ItemDataRole.UserRole) or "")

    def _by_id(self, plugin_id: str) -> dict[str, Any] | None:
        return next((plugin for plugin in self.plugins if plugin.get("id") == plugin_id), None)

    def select(self, plugin_id: str) -> None:
        for row in range(self.table.rowCount()):
            if plugin_id and self._row_id(row) == plugin_id:
                self.table.selectRow(row)
                return

    def _selection_changed(self) -> None:
        plugin = self.selected()
        state = None if plugin is None else plugin.get("state")
        present = plugin is not None and state != "removed"
        self.buttons["update"].setEnabled(present)
        self.buttons["permissions"].setEnabled(present)
        self.buttons["remove"].setEnabled(present)
        self.buttons["enable"].setEnabled(present and state in ("disabled", "needs_update"))
        self.buttons["disable"].setEnabled(present and state == "enabled")
        runnable = (
            self._run is not None
            and self._allowed
            and plugin is not None
            and state == "enabled"
            and bool(plugin.get("contributions"))
        )
        self.buttons["run"].setEnabled(runnable)
        self.buttons["run"].setVisible(self._run is not None)
        self.buttons["run"].setToolTip(
            "Run the selected plugin's check, source or report over your tracks; its proposals "
            "wait in Review."
            if runnable
            else "Select an enabled plugin, with Plugins allowed on, to run it."
        )

    # -- the actions ---------------------------------------------------------------------------

    def _may_change(self) -> bool:
        reason = self._blocked()
        if reason:
            self.status.setText(reason)
        return not reason

    def _opened(self, dialog: QDialog) -> QDialog:
        self.dialog = dialog
        dialog.finished.connect(lambda _code: self._closed(dialog))
        dialog.open()
        return dialog

    def _closed(self, dialog: QDialog) -> None:
        result = getattr(dialog, "result_document", None)
        if result:
            self._notice = _receipt_text(result)
        self.refresh()

    def _package(self, title: str) -> Path | None:
        name, _ = QFileDialog.getOpenFileName(self.widget, title, "", PACKAGE_FILTER)
        return Path(name) if name else None

    def install(self, package: Path | None = None) -> QDialog | None:
        if not self._may_change():
            return None
        package = package or self._package("Install a plugin")
        if package is None:
            return None
        service = self._service
        return self._opened(
            PluginPreviewDialog(
                "Install a plugin",
                "Install",
                lambda grants: service().preview_install(package, grants=grants, origin="desktop"),
                lambda grants, confirmation: service().execute_install(
                    package, grants=grants, confirmation_id=confirmation, origin="desktop"
                ),
                parent=self.widget.window(),
            )
        )

    def update(self, package: Path | None = None) -> QDialog | None:
        plugin = self.selected()
        if plugin is None or not self._may_change():
            return None
        package = package or self._package(f"Update {plugin['name']}")
        if package is None:
            return None
        plugin_id = str(plugin["id"])
        service = self._service
        return self._opened(
            PluginPreviewDialog(
                f"Update {plugin['name']}",
                "Update",
                lambda grants: service().preview_update(
                    plugin_id, package, grants=grants, origin="desktop"
                ),
                lambda grants, confirmation: service().execute_update(
                    plugin_id,
                    package,
                    grants=grants,
                    confirmation_id=confirmation,
                    origin="desktop",
                ),
                parent=self.widget.window(),
            )
        )

    def permissions(self) -> QDialog | None:
        plugin = self.selected()
        if plugin is None or not self._may_change():
            return None
        plugin_id = str(plugin["id"])
        service = self._service
        return self._opened(
            PluginPreviewDialog(
                f"Permissions of {plugin['name']}",
                "Grant",
                lambda grants: service().preview_permissions(
                    plugin_id,
                    grants if grants is not None else list(plugin.get("grants", [])),
                    origin="desktop",
                ),
                lambda grants, confirmation: service().set_permissions(
                    plugin_id, grants, confirmation_id=confirmation, origin="desktop"
                ),
                grants=list(plugin.get("grants", [])),
                revoke_needs_no_confirmation=True,
                parent=self.widget.window(),
            )
        )

    def _switch(self, enable: bool) -> None:
        plugin = self.selected()
        if plugin is None or not self._may_change():
            return
        plugin_id = str(plugin["id"])
        service = self._service

        def action() -> dict[str, Any]:
            if enable:
                return dict(service().enable(plugin_id, origin="desktop"))
            return dict(service().disable(plugin_id, origin="desktop"))

        def done(result: dict[str, Any]) -> None:
            self._notice = f"{plugin['name']}: {'enabled' if enable else 'disabled'}."
            self.refresh()

        if not self._calls.start(action, done, self._refused):
            self.status.setText("Wait a moment: the plugins are still being read.")

    def run(self) -> object:
        """Open Run a plugin for the selected enabled plugin (its run is the main window's)."""

        plugin = self.selected()
        if self._run is None or plugin is None or plugin.get("state") != "enabled":
            return None
        # No writer check here: a window that may not write runs it on the automation server.
        return self._run(plugin)

    def enable(self) -> None:
        self._switch(True)

    def disable(self) -> None:
        self._switch(False)

    def remove(self) -> QDialog | None:
        plugin = self.selected()
        if plugin is None or not self._may_change():
            return None
        plugin_id = str(plugin["id"])
        service = self._service
        return self._opened(
            PreviewConfirmDialog(
                f"Remove {plugin['name']}",
                "Remove",
                lambda: service().preview_remove(plugin_id, origin="desktop"),
                removal_text,
                lambda confirmation: service().execute_remove(
                    plugin_id, confirmation_id=confirmation, origin="desktop"
                ),
                parent=self.widget.window(),
            )
        )


def _receipt_text(result: Mapping[str, Any]) -> str:
    plugin = result.get("plugin") or {}
    name = f"{plugin.get('name', '')} {plugin.get('version', '')}".strip()
    if result.get("installed"):
        return f"Installed {name}."
    if result.get("updated"):
        return f"Updated to {name}."
    if "recovery_folder" in result:
        return f"Removed; its package is in {result['recovery_folder']}."
    if "added" in result or "removed" in result:
        return "Permissions saved."
    return "Done."


READ_ONLY: Final = (
    "This window does not write the library database now (the background server does), so "
    "plugins are changed there: through the API, MCP or beatneat automation call, or take "
    "over writing in Settings > Automation > Automation access."
)


def desktop_plugin_service(session_factory: Any) -> Any:
    """The desktop's own plugin service over the window's database (``origin="desktop"`` at
    each call), with the saved settings read afresh for every call."""

    from beatneat.application.plugin_service import PluginService
    from beatneat.config import AppPaths
    from beatneat.db.engine import database_path_of
    from beatneat.db.settings_repository import UserSettingsRepository

    database = database_path_of(session_factory) or AppPaths.from_platform().database_path

    def settings() -> Any:
        with session_factory() as session:
            return UserSettingsRepository(session).load()

    return PluginService(session_factory, settings=settings, data_dir=database.parent)


class PluginSandboxRow:
    """The ``@pluginSandboxRemoval`` row: Remove plugin sandbox…"""

    def __init__(self, service: ServiceFactory, blocked: Blocked | None = None) -> None:
        self._service = service
        self._blocked: Blocked = blocked or (lambda: "")
        self.actions = QWidget()
        self.actions.setObjectName("pluginSandboxRemoval")
        self._calls = BackgroundCalls(self.actions)
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.note = _wrapped(SANDBOX_NOTE, "pluginSandboxRemovalNote")
        self.note.setAccessibleName("Remove plugin sandbox")
        set_search_terms(self.note, *_TERMS, "appcontainer", "uninstall", "clean up")
        layout.addWidget(self.note, 1)
        self.button = QPushButton(SANDBOX_TEXT)
        self.button.setObjectName("removePluginSandboxButton")
        self.button.setToolTip("List the plugin sandbox, then remove it after you confirm.")
        self.button.clicked.connect(self.start)
        set_search_terms(self.button, *_TERMS, "appcontainer")
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        self.last_message = ""

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SANDBOX_LABEL, self.actions)

    @property
    def busy(self) -> bool:
        return self._calls.busy

    def start(self) -> None:
        reason = self._blocked()
        if reason:
            self._tell("Remove plugin sandbox", reason)
            return
        self.button.setEnabled(False)
        self._calls.start(
            lambda: self._service().preview_sandbox_removal(), self._previewed, self._refused
        )

    def _tell(self, title: str, text: str) -> None:
        self.last_message = text
        show_notice("information", self.actions, title, text)

    def _refused(self, reason: str) -> None:
        self.button.setEnabled(True)
        self._tell("Remove plugin sandbox", f"Nothing was removed: {reason}")

    def _previewed(self, preview: dict[str, Any]) -> None:
        if preview.get("empty"):
            self.button.setEnabled(True)
            self._tell("Remove plugin sandbox", str(preview["summary"]))
            return
        names = "".join(f"\n  • {name}" for name in preview.get("profiles", []))
        answer = show_notice(
            "question",
            self.actions,
            "Remove plugin sandbox",
            f"{preview['summary']}{names}\n\nRemove them now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.button.setEnabled(True)
            return
        confirmation = str(preview["confirmation_id"])
        self._calls.start(
            lambda: self._service().remove_sandbox(confirmation_id=confirmation),
            self._removed,
            self._refused,
        )

    def _removed(self, result: dict[str, Any]) -> None:
        self.button.setEnabled(True)
        self._tell("Plugin sandbox removed", str(result["message"]))


__all__ = [
    "COLUMNS",
    "LIST_LABEL",
    "READ_ONLY",
    "SANDBOX_LABEL",
    "SANDBOX_TEXT",
    "BackgroundCalls",
    "InstalledPluginsPanel",
    "PluginPreviewDialog",
    "PluginSandboxRow",
    "PreviewConfirmDialog",
    "desktop_plugin_service",
    "removal_text",
]

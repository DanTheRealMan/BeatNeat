"""The window's maintenance: database backup and restore, updates, SQLite, cache, credentials.

``MaintenanceController`` runs Settings > Appearance & diagnostics' and Settings > Safety's
maintenance actions and the checks the window paces:

* **Database.** Back up the database now, and schedule a restore from a backup for the next start;
  export and clear the crash report.
* **Updates and SQLite.** Manual and scheduled update checks (``DesktopUpdateScheduler``; only a
  verified release page is ever opened) and the bundled SQLite library's status and checks
  (``DesktopSqliteMonitor``), with their notices.
* **Cache volume.** The cache statistics (read off the GUI thread in the desktop application),
  the disk-free line and its alert, and the prune after a shorter retention.
* **Credentials.** Storing the AcoustID, artwork provider and Plex credentials in the Windows
  credential store, and their status lines. Secrets are never written to settings or logs.
  0.8.58: a read-only window stores them too; a changed reference is saved through the
  automation server when it holds the writer lease (``ui/credential_writes``).

The maintenance job (``MaintenanceWorker``) runs off the GUI thread on the job base (``WindowJob``
key ``maintenance``, 0.8.22), where ``closeEvent`` waits for it. Clear all backups can be
cancelled between two transactions' backups (what was handled is cleared, the rest is listed); a
database backup or restore can be cancelled before its copy is published.
"""

from __future__ import annotations

import errno
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox

from beatneat.application.backup_retention import send2trash
from beatneat.application.cache_maintenance import CachePruneResult
from beatneat.application.database_maintenance import (
    BackupDestination,
    DatabaseBackupCancelled,
    DatabaseBackupReceipt,
    DatabaseBackupRecord,
    DatabaseMaintenanceError,
    DatabaseRestoreCancelled,
    PendingRestore,
    UnusedRestoreCopy,
)
from beatneat.application.home_overview import plural
from beatneat.application.maintenance_activity import (
    RECORD_MAINTENANCE_ACTIVITY,
    MaintenanceActivity,
)
from beatneat.application.plex_integration import PlexLibrary, PlexServerStatus
from beatneat.application.sqlite_updates import status_document as sqlite_update_status_document
from beatneat.application.update_check import (
    NEWER_RELEASE_STATUSES,
    ReleaseUpdateChecker,
    UpdateCheckError,
    UpdateCheckResult,
    github_token_source,
)
from beatneat.application.update_schedule import (
    failure_cause,
    failure_kind,
    newer_than_running,
    utc_now,
)
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.db.workflow_activity_repository import WorkflowEventType
from beatneat.providers.acoustid import (
    ACOUSTID_APPLICATION_KEY_LABEL,
    ACOUSTID_APPLICATION_KEY_URL,
    ACOUSTID_SAME_KEYS_MESSAGE,
    ACOUSTID_USER_KEY_LABEL,
    ACOUSTID_USER_KEY_URL,
    acoustid_key_matches_stored,
)
from beatneat.providers.acoustid_keys import (
    matches_packaged_application_key,
    packaged_application_key_state,
)
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialStorageError,
    SecureCredentialResolver,
    keyring_target,
    store_keyring_secret,
)
from beatneat.ui import messages_acoustid_link as link
from beatneat.ui import messages_pages as words
from beatneat.ui import messages_settings as tasks
from beatneat.ui import thread_lifetime
from beatneat.ui.acoustid_link_dialog import (
    AcoustIdLinkDialog,
    AcoustIdLinkService,
    ask_acoustid_user_key,
)
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.background_workers import MaintenanceWorker, ScanCancellationToken
from beatneat.ui.messages_tools_shared import PLEX_ANSWER_UNREADABLE
from beatneat.ui.notices import show_notice
from beatneat.ui.page_parts import show_part
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_credentials import CredentialStatusLabel, writable_reference
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.storage_sizes import storage_size, two_sizes
from beatneat.ui.update_checks import ManualCheckFailure
from beatneat.ui.window_banners import BACKUP_PROBLEM
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, local_time_text, safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.first_run import FirstRunDialog
    from beatneat.ui.main_window import MainWindow

type MaintenanceAction = Literal[
    "backup", "restore", "update", "plex", "cache_prune", "crash_export", "crash_clear"
]


# 0.8.22: what the maintenance job's controls can do, per action.
_ONE_STEP = JobControls(
    pause_note="An update or connection check is one request and cannot pause part-way.",
    stop_note="This is one database step or one request: it can't be cancelled part-way.",
)
_BACKUP_CONTROLS = JobControls(
    stop=True,
    pause_note="The database copy runs as one verification and publication.",
    stop_note="Cancel the backup and discard its partial copy. It asks first.",
)
_RESTORE_CONTROLS = JobControls(
    stop=True,
    pause_note="The restore needs one complete, verified copy before it can be scheduled.",
    stop_note="Cancel scheduling the restore and discard its partial copy. It asks first.",
)
# 0.8.58: the settings reference of each online source's key (ui/credential_writes).
_SOURCE_REFERENCE_FIELDS: dict[str, str] = {
    "discogs": "discogs_credential_ref",
    "fanarttv": "fanarttv_credential_ref",
    "theaudiodb": "theaudiodb_credential_ref",
    "lastfm": "lastfm_credential_ref",
    "brave": "brave_search_credential_ref",
}


@dataclass(frozen=True, slots=True)
class CacheSpaceDisplay:
    summary: str = "Cache space · Measuring…"
    progress_format: str = "Disk free · %p%"
    progress_value: int | None = None


@dataclass(frozen=True, slots=True)
class _MaintenanceFailure:
    detail: str
    recorded: bool
    update: ManualCheckFailure | None = None


def _backup_problem(destination: Path, error: Exception) -> str:
    """Keep the chosen folder and a safe reason even when the copy service wrapped the error."""
    cause = error.__cause__ or error
    if isinstance(cause, PermissionError):
        reason = words.BACKUP_DENIED()
    elif isinstance(cause, OSError) and cause.errno == errno.ENOSPC:
        reason = words.BACKUP_SPACE()
    elif isinstance(cause, (NotADirectoryError, FileNotFoundError)):
        reason = words.BACKUP_MISSING()
    elif isinstance(error, DatabaseMaintenanceError):
        reason = safe_status_error(str(error))
    else:
        reason = words.BACKUP_CHECK()
    home = Path.home()
    return words.BACKUP_FOLDER(
        folder=str(destination.parent),
        reason=reason,
        other=str(home / "Documents" if home == destination.parent else home),
    )


class MaintenanceController(JobController):
    """Runs the window's database, update, SQLite, cache and credential maintenance."""

    database_copy_progress = Signal(str, object, object)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the maintenance job on the job base; its controls follow the action.
        self.job: WindowJob[MaintenanceWorker] = WindowJob(
            "maintenance",
            closing_status="Waiting for maintenance to finish before exit...",
            disables_cancel_button=False,
            label="Maintenance",
            controls=_ONE_STEP,
        )
        self._maintenance_action: MaintenanceAction | None = None
        self._acoustid_link_dialog: AcoustIdLinkDialog | None = None
        self._cache_prune_days: int | None = None
        self._crash_report_available = False
        self._sqlite_manual_started: float | None = None
        self._sqlite_job: WindowJob[Any] = WindowJob(
            "manual_sqlite_check",
            label="Checking SQLite releases",
            busy=lambda: self._sqlite_manual_started is not None,
            controls=_ONE_STEP,
        )
        self._window.register_tool_job(self._sqlite_job)
        self._backup_check = TaskRunner(self)
        self._backup_check.succeeded.connect(self._backup_destination_checked)
        self._backup_check.failed.connect(self._backup_destination_failed)
        self._backup_destination: Path | None = None
        self._verified_at: datetime | None = None
        self._restore_copies: tuple[UnusedRestoreCopy, ...] = ()
        self._restore_copy_notice = ""
        self._restore_copy_runner = TaskRunner(self)
        self._restore_copy_runner.succeeded.connect(self._restore_copy_action_done)
        self._restore_copy_runner.failed.connect(self._restore_copy_action_failed)
        self._maintenance_destination: Path | None = None
        self.backup_phase = ""
        self._database_copy_phase = ""
        self.maintenance_detail = ""
        self.database_copy_progress.connect(self._show_database_copy_progress)
        self._cache_status_runner = TaskRunner(self._window)
        self._cache_status_runner.succeeded.connect(self._on_cache_status_measured)
        self._cache_status_runner.failed.connect(self._on_cache_status_failed)
        self._cache_status_pending = False
        self._cache_status_show_alert = False
        self.cache_space_display = CacheSpaceDisplay()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def activity(self, title: str, scope: str) -> MaintenanceActivity:
        if self._window.database_writer_state == "ready":
            return MaintenanceActivity(self._window._session_factory, title, scope)
        lease = self._window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None:
            return MaintenanceActivity(None, title, scope)

        def send(operation_id: str, event: WorkflowEventType, message: str) -> bool:
            try:
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    return False
                recorded = server.call(
                    RECORD_MAINTENANCE_ACTIVITY,
                    {
                        "operation_id": operation_id,
                        "scope": scope,
                        "event": event,
                        "message": safe_status_error(message, limit=4096),
                    },
                )
            except DesktopServerUnavailable:
                return False
            return recorded.get("recorded") is True

        return MaintenanceActivity(None, title, scope, remote_record=send)

    def shutdown(self) -> None:
        if self._acoustid_link_dialog is not None:
            self._acoustid_link_dialog.reject()
        self._backup_check.close()
        self._restore_copy_runner.close()

    def refresh_cache_status(self, *, show_alert: bool) -> None:
        if self._window._cache_maintenance is None:
            self._set_cache_space_display(
                CacheSpaceDisplay(
                    "Cache space · Available when launched with the packaged application paths.",
                    "Disk free · unavailable",
                    0,
                )
            )
            return
        if self._window._defer_startup_work:
            # 0.7.74: the statistics read every cache record and file; measured in the
            # background (production: 6-75 s, twice at each start, on the GUI thread).
            if not self._window._window_constructed:
                self._window._when_constructed(
                    lambda: self.refresh_cache_status(show_alert=show_alert)
                )
                return
            self._cache_status_show_alert = self._cache_status_show_alert or show_alert
            if self._cache_status_runner.busy:
                self._cache_status_pending = True
                return
            maintenance = self._window._cache_maintenance
            self._cache_status_runner.start(
                "cache_status", lambda _progress: maintenance.statistics()
            )
            return
        try:
            statistics = self._window._cache_maintenance.statistics()
        except OSError as exc:
            self._show_cache_status_unavailable(str(exc))
            return
        self._show_cache_status(statistics, show_alert=show_alert)

    @Slot(str, object)
    def _on_cache_status_measured(self, _phase: str, statistics: object) -> None:
        show_alert, self._cache_status_show_alert = self._cache_status_show_alert, False
        self._show_cache_status(statistics, show_alert=show_alert)
        if self._cache_status_pending:
            self._cache_status_pending = False
            self.refresh_cache_status(show_alert=False)

    @Slot(str, str)
    def _on_cache_status_failed(self, _phase: str, message: str) -> None:
        self._cache_status_show_alert = False
        self._cache_status_pending = False
        self._show_cache_status_unavailable(message)

    def _show_cache_status_unavailable(self, detail: str) -> None:
        self._set_cache_space_display(
            CacheSpaceDisplay(f"Cache space · Unavailable: {detail}", "Disk free · unavailable", 0)
        )

    def _show_cache_status(self, statistics: Any, *, show_alert: bool) -> None:
        free_percent = round(statistics.disk_free_percent)
        self._set_cache_space_display(
            CacheSpaceDisplay(
                f"Cache space · {format_bytes(statistics.total_cache_bytes)} total · "
                f"{statistics.record_count:,} records · {statistics.cache_file_count:,} files",
                f"Disk free · {statistics.disk_free_percent:.1f}%",
                max(0, min(100, free_percent)),
            )
        )
        # 0.8.15: a banner (a modal box before) below cache_space_warning_percent free (15 %;
        # danger below cache_space_danger_percent, 5 %), with Open cache settings and Show disk
        # space; dismissed, it returns only below the next step (ui/window_banners.py).
        self._window.banners.cache_space(statistics.disk_free_percent, alert=show_alert)

    def _set_cache_space_display(self, display: CacheSpaceDisplay) -> None:
        self.cache_space_display = display
        self._window.settings_controls.render_cache_space(display)

    def cache_free_percent(self) -> float | None:
        """The cache volume's free share for the banner's periodic check (one volume query)."""

        measure = getattr(self._window._cache_maintenance, "disk_free_percent", None)
        return float(measure()) if callable(measure) else None

    def _prune_cache_after_retention_reduction(
        self, previous: int | None, current: int | None
    ) -> None:
        if current is None or (previous is not None and current >= previous):
            return
        if self._window._cache_maintenance is not None:
            self._cache_prune_days = current
            if not self._start_pending_cache_prune():
                self._window.status_label.setText("Cache cleanup will start after the running job.")

    def _start_pending_cache_prune(self) -> bool:
        current = self._cache_prune_days
        if current is None or self.busy_reason():
            return False
        self._cache_prune_days = None
        maintenance = self._window._cache_maintenance
        settings = self._window._user_settings
        if maintenance is None or settings.cache_ttl_days != current or self._window._safe_mode:
            return False
        fixed_id_days = settings.musicbrainz_fixed_id_cache_days
        return self.start_maintenance(
            "cache_prune",
            lambda: maintenance.prune(current, fixed_id_retention_days=fixed_id_days),
            f"Pruning cache data older than {current} days",
        )

    @staticmethod
    def _cache_prune_message(result: CachePruneResult) -> str:
        failure = (
            f" {result.failed_file_count:,} cache files could not be removed."
            if result.failed_file_count
            else ""
        )
        return (
            f"Removed {result.file_count:,} cache files and "
            f"{result.record_count:,} provider-cache records. "
            f"Reclaimed {format_bytes(result.byte_count)} of logical cache data.{failure}"
        )

    def _cache_prune_finished(self, result: CachePruneResult) -> None:
        message = self._cache_prune_message(result)
        self._window.shell.announce(
            "Pruned the cache.", message, elapsed_seconds=time.monotonic() - self.job.started_at
        )
        self.refresh_cache_status(show_alert=False)

    def _forget_rejected_key(self, provider: str) -> None:
        """A new key was stored (0.8.x unreleased): the provider's rejection is over, its paused
        lookups may run again and the banner goes (``providers.credential_health``).

        0.8.58: a read-only window forgets it in memory only; the writer clears the stored record
        on its next successful request (``ui/credential_writes``)."""

        from beatneat.providers.credential_health import CREDENTIALS

        CREDENTIALS.forget(provider, cache=self._window.credential_references.cache())
        banners = getattr(self._window, "banners", None)
        if banners is not None and hasattr(banners, "provider_credentials"):
            banners.provider_credentials(CREDENTIALS.snapshot(cache=None))

    @Slot()
    def open_acoustid_user_key_page(self) -> None:
        QDesktopServices.openUrl(QUrl(ACOUSTID_USER_KEY_URL))

    @Slot()
    def open_acoustid_application_page(self) -> None:
        """0.8.61: AcoustID's page for registering an application, whose API key is the
        application API key."""

        QDesktopServices.openUrl(QUrl(ACOUSTID_APPLICATION_KEY_URL))

    def _same_as_other_acoustid_key(self, label: str, secret: str, *references: str) -> bool:
        """0.8.61: refuse a key that is already stored as the other AcoustID key (the most common
        mix-up). Compared in memory as hashes (``acoustid_key_matches_stored``); never shown."""

        built_in = (
            label == ACOUSTID_USER_KEY_LABEL
            and not all(references)
            and matches_packaged_application_key(secret)
        )
        if not built_in and not any(
            acoustid_key_matches_stored(secret, reference) for reference in references
        ):
            return False
        self._window._show_operation_warning(
            label, f"{ACOUSTID_SAME_KEYS_MESSAGE} Nothing was stored."
        )
        return True

    def _acoustid_link_blocker(self) -> str:
        if self._window._safe_mode:
            return "Connecting an AcoustID account is off in Safe Mode."
        if reason := self._acoustid_key_conflict():
            return reason
        return self._window.writer_lease_controller.account_connection_hint()

    def refresh_acoustid_link_control(self) -> None:
        controls = self._window.settings_controls
        if not hasattr(controls, "connect_acoustid_account_button"):
            return
        reason = self._acoustid_link_blocker()
        set_action_blocker(controls.connect_acoustid_account_button, reason)
        controls.connect_acoustid_account_action.setEnabled(not reason)
        controls.connect_acoustid_account_action.setToolTip(reason)
        controls.acoustid_account_link_blocked.setText(reason)
        controls.acoustid_account_link_blocked.setVisible(bool(reason))
        if reason and self._acoustid_link_dialog is not None:
            self._acoustid_link_dialog.reject()

    @Slot()
    def connect_acoustid_account(self) -> None:
        if reason := self.begin_acoustid_connection():
            self._window._show_operation_warning(link.ACOUSTID_LINK_TITLE(), reason)

    def setup_connection_problem(self, application_key: str) -> str:
        if reason := self._acoustid_link_blocker():
            return reason
        if len(application_key) > 256:
            return f"The {ACOUSTID_APPLICATION_KEY_LABEL} is too long."
        if application_key and acoustid_key_matches_stored(
            application_key, ACOUSTID_USER_KEY_REFERENCE
        ):
            return ACOUSTID_SAME_KEYS_MESSAGE
        return ""

    def begin_acoustid_connection(self, setup: FirstRunDialog | None = None) -> str:
        if reason := self._acoustid_link_blocker():
            return reason
        if self._acoustid_link_dialog is not None:
            return "An AcoustID connection is already open."
        try:
            service = cast(AcoustIdLinkService, self._window._create_ui_automation_service())
        except RuntimeError:
            return "Could not start the AcoustID connection. Try again."
        dialog = AcoustIdLinkDialog(setup or self._window, service)
        self._acoustid_link_dialog = dialog
        dialog.finished.connect(self._acoustid_link_finished)
        dialog.approved.connect(self._acoustid_user_key_stored)
        if setup is not None:
            dialog.approved.connect(setup.account_connected)
            setup.finished.connect(dialog.reject)
        dialog.open()
        dialog.begin()
        return ""

    @Slot(int)
    def _acoustid_link_finished(self, _result: int) -> None:
        self._acoustid_link_dialog = None

    def _acoustid_key_conflict(self) -> str:
        user_target = keyring_target(ACOUSTID_USER_KEY_REFERENCE)
        current_reference = self._window.settings_controls.acoustid_credential_setting.text()
        saved_reference = self._window._user_settings.acoustid_credential_ref
        if user_target in (
            keyring_target(current_reference.strip()),
            keyring_target(saved_reference or ""),
        ):
            return (
                f"Give the {ACOUSTID_APPLICATION_KEY_LABEL} its own keyring reference and save "
                "Settings before storing your user API key."
            )
        return ""

    @Slot()
    def store_acoustid_user_key(self) -> None:
        if self._window._safe_mode:
            return
        if reason := self._acoustid_key_conflict():
            self._window._show_operation_warning(ACOUSTID_USER_KEY_LABEL, reason)
            return
        secret, accepted = ask_acoustid_user_key(self._window, self.open_acoustid_user_key_page)
        if not accepted:
            return
        current_reference = self._window.settings_controls.acoustid_credential_setting.text()
        saved_reference = self._window._user_settings.acoustid_credential_ref
        if self._same_as_other_acoustid_key(
            ACOUSTID_USER_KEY_LABEL, secret, current_reference, saved_reference or ""
        ):
            return
        try:
            if len(secret.strip()) > 256:
                raise ValueError(f"The {ACOUSTID_USER_KEY_LABEL} is too long.")
            store_keyring_secret(ACOUSTID_USER_KEY_REFERENCE, secret)
        except (CredentialStorageError, ValueError) as error:
            self._window._show_operation_warning(ACOUSTID_USER_KEY_LABEL, str(error))
        else:
            self._acoustid_user_key_stored()

    @Slot()
    def _acoustid_user_key_stored(self) -> None:
        self._forget_rejected_key("acoustid")
        controls = self._window.settings_controls
        controls.acoustid_user_key_status.credential_changed.emit()
        controls.acoustid_user_key_status.set_rejected(False)
        controls.acoustid_user_key_status.set_available(
            True, f"{ACOUSTID_USER_KEY_LABEL}: set. Lookups use it at once."
        )
        self._window.shell.acoustid_key_stored()
        self._window.banners.refresh_provider_credentials()
        self._window.banners.success(
            f"Stored the {ACOUSTID_USER_KEY_LABEL}.",
            "AcoustID can use this key for fingerprint lookups and confirmed contributions.",
        )

    @Slot()
    def _store_acoustid_credential(self) -> None:
        controls = self._window.settings_controls
        editor = controls.acoustid_credential_setting
        status = controls.acoustid_credential_status
        reference = writable_reference(editor.text(), "keyring:beatneat/acoustid")
        if keyring_target(reference) == keyring_target(ACOUSTID_USER_KEY_REFERENCE):
            self._window._show_operation_warning(
                ACOUSTID_APPLICATION_KEY_LABEL,
                f"Use a separate credential reference for the {ACOUSTID_APPLICATION_KEY_LABEL}.",
            )
            return
        secret, accepted = QInputDialog.getText(
            self._window,
            f"Store {ACOUSTID_APPLICATION_KEY_LABEL}",
            "The API key of the application you registered at acoustid.org (not the key on "
            "the API key page)",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        if self._same_as_other_acoustid_key(
            ACOUSTID_APPLICATION_KEY_LABEL, secret, ACOUSTID_USER_KEY_REFERENCE
        ):
            return
        try:
            store_keyring_secret(reference, secret)
        except (CredentialStorageError, ValueError):
            status.show_detail(
                f"The credential store could not save the {ACOUSTID_APPLICATION_KEY_LABEL}."
            )
        else:
            editor.setText(reference)
            self._forget_rejected_key("acoustid")
            status.credential_changed.emit()
            status.set_rejected(False)
            status.set_available(True)
            # 0.8.58: a read-only window saves a changed reference through the server.
            self._window.credential_references.settle(
                "acoustid_credential_ref",
                reference,
                show=status.show_detail,
                saved_text="Lookups use this application API key at once.",
                unsaved_text="Save Settings to use this application API key.",
            )

    @Slot()
    def refresh_acoustid_credential_status(self) -> None:
        controls = self._window.settings_controls
        reference = controls.acoustid_credential_setting.text().strip()
        built_in = not reference and packaged_application_key_state() == "built_in"
        controls.acoustid_credential_status.set_built_in(built_in)
        try:
            available = built_in or bool(
                reference and SecureCredentialResolver().resolve(reference)
            )
        except CredentialResolutionError:
            controls.acoustid_credential_status.set_available(False, "The store is unavailable.")
        else:
            controls.acoustid_credential_status.set_available(available)

    def _store_artwork_provider_credential(
        self,
        provider_key: str,
        provider_name: str,
        reference_edit: QLineEdit,
        status: CredentialStatusLabel,
    ) -> None:
        reference = writable_reference(reference_edit.text(), f"keyring:beatneat/{provider_key}")
        secret, accepted = QInputDialog.getText(
            self._window,
            f"Store {provider_name} API key",
            f"{provider_name} API key",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        try:
            store_keyring_secret(reference, secret)
        except (CredentialStorageError, ValueError) as exc:
            self._window.settings_form.set_settings_save_status(
                f"{provider_name} key not stored", tone="danger", detail=str(exc)
            )
        else:
            reference_edit.setText(reference)
            self._forget_rejected_key(provider_key)
            status.credential_changed.emit()
            status.set_rejected(False)
            status.set_available(True)
            field = _SOURCE_REFERENCE_FIELDS.get(provider_key)
            test_hint = (
                "Test checks your Last.fm key. Your choice about covers stays the same."
                if provider_key == "lastfm"
                else ""
            )
            if field is None:
                status.show_detail("Save Settings to use this key.")
            else:
                # 0.8.58: a read-only window saves a changed reference through the server.
                self._window.credential_references.settle(
                    field,
                    reference,
                    show=status.show_detail,
                    saved_text=test_hint or "This source uses the key at once.",
                    unsaved_text="Save Settings to use this key.",
                )
            self._window.settings_form.set_settings_save_status(
                f"{provider_name} key stored securely",
                tone="ok",
                detail=test_hint or "Save settings to enable this source.",
            )

    @Slot()
    def _store_plex_credential(self) -> None:
        controls = self._window.settings_controls
        editor = controls.plex_credential_setting
        reference = writable_reference(editor.text(), "keyring:beatneat/plex")
        token, accepted = QInputDialog.getText(
            self._window,
            "Store Plex token",
            "Plex authentication token",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        try:
            store_keyring_secret(reference, token)
        except (CredentialStorageError, ValueError) as exc:
            self._window.settings_controls.plex_connection_status.setText(
                f"Token not stored · {exc}"
            )
            self._window.settings_controls.plex_connection_status.setProperty("tone", "danger")
        else:
            editor.setText(reference)
            self._forget_rejected_key("plex")
            references = self._window.credential_references
            controls.plex_credential_status.credential_changed.emit()
            controls.plex_credential_status.set_rejected(False)
            controls.plex_credential_status.set_available(True, "Use Test & Discover, then Save.")
            # 0.8.58: a read-only window cannot clear the stored live-test proof; the token is
            # still tested again in this session before a sync.
            self._window.plex_sync_controller.invalidate_plex_verification(
                persist=not references.read_only()
            )
            self._window.settings_controls.plex_connection_status.setText(
                "Token stored securely · use Test & Discover, then Save."
            )
            self._window.settings_controls.plex_connection_status.setProperty("tone", "ok")
            references.settle(
                "plex_credential_ref",
                reference,
                show=controls.plex_credential_status.show_detail,
                saved_text="Use Test & Discover with the new token.",
                unsaved_text="Use Test & Discover, then Save.",
            )

    def busy_reason(self) -> str:
        key = self._window._blocking_job_key(ignore_identification=True)
        if key == "duplicate_write":
            return "Available when removing duplicate copies finishes."
        if key == "full_auto_end":
            return "Available when Full Auto finishes."
        if key is not None:
            shell = getattr(self._window, "shell", None)
            blocker = (
                next(
                    (job.label for job in shell.running_jobs() if job.key == key),
                    "the active job",
                )
                if shell is not None
                else "the active job"
            )
            return f"Available when {blocker} finishes."
        if self._backup_check.busy:
            return "Available when the backup destination check finishes."
        return ""

    def refresh_busy_controls(self, *, dispatch: bool = False) -> None:
        self.refresh_acoustid_link_control()
        controls = self._window.settings_controls
        if hasattr(controls, "refresh_program_controls"):
            controls.refresh_program_controls()
        if not hasattr(controls, "database_maintenance_blocked"):
            return
        if dispatch:
            self._start_pending_cache_prune()
        reason = self.busy_reason()
        backup_reason = reason or self._database_access_blocker(restore=False)
        restore_reason = reason or self._database_access_blocker(restore=True)
        available = self._window._database_maintenance is not None
        controls.database_backup_button.setEnabled(available and not backup_reason)
        controls.backup_failure.retry.setEnabled(available and not backup_reason)
        controls.database_restore_button.setEnabled(available and not restore_reason)
        controls.database_maintenance_blocked.setText(restore_reason)
        controls.database_maintenance_blocked.setVisible(bool(restore_reason))
        self._show_unused_restore_copies()
        if hasattr(controls, "crash_report_blocked"):
            controls.export_crash_report_button.setEnabled(
                self._crash_report_available and not reason
            )
            controls.clear_crash_report_button.setEnabled(
                self._crash_report_available and not reason
            )
            crash_reason = reason if self._crash_report_available else ""
            controls.crash_report_blocked.setText(crash_reason)
            controls.crash_report_blocked.setVisible(bool(crash_reason))
        if hasattr(controls, "manual_update_blocked"):
            update_reason = (
                "Update checks are off in Safe Mode." if self._window._safe_mode else reason
            )
            controls.check_updates_button.setEnabled(not update_reason)
            controls.manual_update_blocked.setText(update_reason)
            controls.manual_update_blocked.setVisible(bool(update_reason))
        if hasattr(controls, "sqlite_check_blocked"):
            sqlite_running = getattr(
                getattr(self._window, "_sqlite_monitor", None), "running", False
            )
            sqlite_reason = (
                "SQLite update checks are off in Safe Mode."
                if self._window._safe_mode
                else "Available when the SQLite check finishes."
                if sqlite_running
                else reason
            )
            controls.check_sqlite_button.setEnabled(not sqlite_reason)
            controls.sqlite_check_blocked.setText(sqlite_reason)
            controls.sqlite_check_blocked.setVisible(bool(sqlite_reason))
        size = getattr(controls, "database_size_settings", None)
        if size is not None:
            size_reason = (
                "Database compression is off in Safe Mode." if self._window._safe_mode else reason
            )
            size.make_smaller_button.setEnabled(not size_reason)
            size.blocked.setText(size_reason)
            size.blocked.setVisible(bool(size_reason))

    def _database_access_blocker(self, *, restore: bool) -> str:
        state = self._window.database_writer_state
        if state == "ready":
            return ""
        if state == "recovering":
            return "Available when start-up recovery finishes."
        if not restore:
            return ""
        if state == "recovery_failed":
            return "Restart BeatNeat before scheduling a database restore."
        lease = self._window.writer_lease_controller
        reason = lease.read_only_change_reason("restore the database")
        if lease.tool_server_holder() is not None:
            reason += " A restore staged here would wait until the server restarts."
        return reason

    def _database_maintenance_blocked(self, *, restore: bool) -> bool:
        if self._blocked():
            return True
        reason = self._database_access_blocker(restore=restore)
        if not reason:
            return False
        self._window.status_label.setText(reason)
        self._window.settings_controls.database_maintenance_status.setText(reason)
        if restore:
            # 0.9.7: while another program writes, the click asks whether to switch.
            self._window.writer_lease_controller.ask_to_write("restore the database")
        return True

    def _blocked(self, status: Callable[[str], None] | None = None) -> bool:
        reason = self.busy_reason()
        if not reason:
            return False
        if status is None:
            status = self._window.settings_controls.database_maintenance_status.setText
        status(reason)
        self._window.status_label.setText(reason)
        return True

    def _refresh_maintenance_status(
        self, *, preserve_database_message: bool = False, preserve_crash_message: bool = False
    ) -> None:
        service = self._window._database_maintenance
        if service is None and not preserve_database_message:
            self._window.settings_controls.database_maintenance_status.setText(
                "Database maintenance is unavailable for an in-memory test database."
            )
        elif service is not None and not preserve_database_message:
            try:
                pending = service.pending_restore()
            except DatabaseMaintenanceError:
                self._window.settings_controls.database_maintenance_status.setText(
                    "A pending restore plan is invalid; the current database will be retained."
                )
            else:
                self._window.settings_controls.database_maintenance_status.setText(
                    "Database restore staged · restart to validate, rescue current state, and apply"
                    if pending is not None
                    else tasks.NO_RESTORE()
                )
        report_available = bool(
            self._window._crash_report_store is not None
            and self._window._crash_report_store.report_path.is_file()
            and not self._window._crash_report_store.report_path.is_symlink()
        )
        self._crash_report_available = report_available
        self.refresh_busy_controls()
        if not preserve_crash_message:
            self._window.settings_controls.crash_report_status.setText(
                "Local crash report available · messages, locals, credentials, "
                "and full paths excluded"
                if report_available
                else tasks.NO_CRASH()
            )

    def refresh_unused_restore_copies(self) -> None:
        service = self._window._database_maintenance
        if service is not None:
            self._restore_copy_runner.start(
                "list", lambda _progress: service.unused_restore_copies()
            )

    def _restore_copy_blocker(self) -> str:
        if self._window._safe_mode:
            return "Recycling unused restore copies is off in Safe Mode."
        if self._window.database_writer_state == "recovering":
            return "Available when start-up recovery finishes."
        if self._restore_copy_runner.busy:
            return "Available when the restore copy check finishes."
        return self.busy_reason()

    def _show_unused_restore_copies(self) -> None:
        controls = self._window.settings_controls
        if not hasattr(controls, "unused_restore_copies_button"):
            return
        copies = self._restore_copies
        reason = self._restore_copy_blocker() if copies else ""
        summary = (
            f"Unused restore copies: {len(copies):,} · "
            f"{format_bytes(sum(copy.size_bytes for copy in copies))}."
            if copies
            else ""
        )
        notice = " ".join(filter(None, (self._restore_copy_notice, summary, reason)))
        controls.unused_restore_copies_status.setText(notice)
        controls.unused_restore_copies_status.setVisible(bool(notice))
        controls.unused_restore_copies_button.setVisible(bool(copies))
        controls.unused_restore_copies_button.setEnabled(bool(copies) and not reason)

    @Slot()
    def _confirm_unused_restore_copies(self) -> None:
        service = self._window._database_maintenance
        copies = self._restore_copies
        reason = self._restore_copy_blocker()
        if service is None or not copies or reason:
            self._window.status_label.setText(reason or "No unused restore copies are available.")
            return
        dialog = show_notice("box", self._window)
        dialog.setWindowTitle("Recycle unused restore copies?")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        selection = (
            "this unused restore copy" if len(copies) == 1 else f"these {len(copies):,} copies"
        )
        dialog.setText(f"Move {selection} to the Recycle Bin?")
        dialog.setDetailedText(
            "\n".join(f"{copy.path.name} · {format_bytes(copy.size_bytes)}" for copy in copies)
        )
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return
        if reason := self._restore_copy_blocker():
            self._window.status_label.setText(reason)
            return
        self._restore_copy_runner.start(
            "recycle",
            lambda _progress: service.recycle_unused_restore_copies(copies, send2trash),
        )
        self._show_unused_restore_copies()

    @Slot(str, object)
    def _restore_copy_action_done(self, phase: str, result: object) -> None:
        if phase == "list":
            self._restore_copies = cast("tuple[UnusedRestoreCopy, ...]", result)
        elif isinstance(result, int):
            copies = "1 unused restore copy" if result == 1 else f"{result:,} unused restore copies"
            self._restore_copy_notice = f"Moved {copies} to the Recycle Bin."
            self.refresh_unused_restore_copies()
        self._show_unused_restore_copies()

    @Slot(str, str)
    def _restore_copy_action_failed(self, phase: str, message: str) -> None:
        self._restore_copy_notice = safe_status_error(message)
        if phase == "recycle":
            self.refresh_unused_restore_copies()
        self._show_unused_restore_copies()

    @Slot()
    def _create_database_backup(self) -> None:
        service = self._window._database_maintenance
        if service is None or self._database_maintenance_blocked(restore=False):
            return
        selected, _filter = QFileDialog.getSaveFileName(
            self._window,
            "Create application database backup",
            "beatneat-database-backup.sqlite3",
            "SQLite database (*.sqlite3)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not selected:
            return
        if self._database_maintenance_blocked(restore=False):
            return
        destination = Path(selected)
        self._backup_destination = destination
        show_part(self._window.settings_controls.database_maintenance_status, True)
        self._window.settings_controls.database_maintenance_status.setText(
            f"Checking the backup destination · {destination}"
        )

        def check(_progress: object) -> BackupDestination | _MaintenanceFailure:
            try:
                return service.check_backup_destination(destination)
            except (DatabaseMaintenanceError, OSError) as exc:
                return _MaintenanceFailure(_backup_problem(destination, exc), False)

        self._backup_check.start("backup_destination", check)
        self.refresh_busy_controls()

    @property
    def checking_destination(self) -> bool:
        return self._backup_destination is not None

    def show_verified_backup(self, record: DatabaseBackupRecord, path: Path | None = None) -> None:
        """Home may finish reading an earlier receipt after this window verified a new copy."""
        if self._verified_at is not None and record.completed_at <= self._verified_at:
            return
        self._verified_at = record.completed_at
        label = self._window.settings_controls.backup_verified
        text = tasks.LAST_VERIFIED(
            time=local_time_text(record.completed_at), size=storage_size(record.size_bytes)
        )
        label.setText("✓  " + text + (f" · {path}" if path is not None else ""))
        show_part(label, True)

    def _backup_failed(self, detail: str) -> None:
        controls = self._window.settings_controls
        controls.database_maintenance_status.setText(f"{words.BACKUP_FAILED()} · {detail}")
        controls.database_maintenance_status.hide()
        controls.backup_failure.report(local_time_text(datetime.now(UTC)), detail)
        self._window.job_surface_controller.strip_jobs.failed(tasks.DATABASE_COPY(), detail)

    @Slot(str, str)
    def _backup_destination_failed(self, _phase: str, message: str) -> None:
        destination = self._backup_destination
        self._backup_destination = None
        if destination is not None:
            message = _backup_problem(destination, RuntimeError())
            self._backup_failed(message)
            self._window._show_operation_warning(words.BACKUP_FAILED(), message, key=BACKUP_PROBLEM)
        self.refresh_busy_controls()

    @Slot(str, object)
    def _backup_destination_checked(self, _phase: str, result: object) -> None:
        destination, self._backup_destination = self._backup_destination, None
        service = self._window._database_maintenance
        self.refresh_busy_controls()
        if isinstance(result, _MaintenanceFailure):
            self._backup_failed(result.detail)
            self._window._show_operation_warning(
                words.BACKUP_FAILED(), result.detail, key=BACKUP_PROBLEM
            )
            return
        if destination is None or service is None or not isinstance(result, BackupDestination):
            return
        if self._database_maintenance_blocked(restore=False):
            return
        if result.available_bytes < result.required_bytes:
            needed, free = two_sizes(result.required_bytes, result.available_bytes)
            message = words.BACKUP_LOW_SPACE(
                folder=str(destination.parent),
                needed=needed,
                free=free,
            )
            self._backup_failed(message)
            self._window._show_operation_warning(
                "Backup destination has too little space", message, key=BACKUP_PROBLEM
            )
            return
        warnings = []
        if result.same_volume:
            warnings.append(
                "The backup is on the same disk as the database. "
                "Both could be lost if that disk fails."
            )
        if result.target_exists:
            warnings.append(f"The verified copy will replace the existing file at {destination}.")
        if (
            warnings
            and show_notice(
                "question",
                self._window,
                "Create the database backup?",
                "\n\n".join(warnings),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            self._window.settings_controls.database_maintenance_status.setText(
                "Database backup cancelled before copying."
            )
            return
        if self._database_maintenance_blocked(restore=False):
            return
        token = ScanCancellationToken()
        self.start_maintenance(
            "backup",
            lambda: service.create_backup(
                destination,
                replace=result.target_exists,
                progress=self.database_copy_progress.emit,
                cancelled=token.is_cancelled,
            ),
            "Copying the database",
            cancellation=token,
            total=result.required_bytes,
            destination=destination,
        )

    @Slot(str, object, object)
    def _show_database_copy_progress(self, phase: str, done: int, total: int | None) -> None:
        action = self._maintenance_action
        if action not in {"backup", "restore"}:
            return
        label = {
            ("backup", "copying"): "Copying the database",
            ("backup", "verifying"): "Checking the copy",
            ("restore", "copying"): "Staging the restore copy",
            ("restore", "verifying"): "Checking the selected backup",
        }[action, phase]
        phase_changed = self._database_copy_phase != phase
        if phase_changed or (self.job.progress.total is None and total is not None):
            self.job.progress.start(total)
        self._database_copy_phase = phase
        if action == "backup":
            self.backup_phase = label
            if phase_changed:
                self._window.shell._show_home_status()
        self.job.advance(done, total)
        if total is not None:
            self.maintenance_detail = f"{label} · {format_bytes(done)} of {format_bytes(total)}"
        else:
            self.maintenance_detail = (
                f"{label}. This can take a few minutes. Cancel takes effect after the check."
            )
        self._window.settings_controls.database_maintenance_status.setText(self.maintenance_detail)

    @Slot()
    def _schedule_database_restore(self) -> None:
        service = self._window._database_maintenance
        show_part(self._window.settings_controls.database_maintenance_status, True)
        if service is None or self._database_maintenance_blocked(restore=True):
            return
        selected, _filter = QFileDialog.getOpenFileName(
            self._window,
            "Select application database backup",
            "",
            "SQLite database (*.sqlite3);;All files (*)",
        )
        if not selected:
            return
        answer = show_notice(
            "question",
            self._window,
            "Schedule verified database restore?",
            "The selected backup will be copied and validated now. On the next launch, "
            "BeatNeat will create a rescue backup of current application state before replacing "
            "the database. BeatNeat checks free space for both copies before it starts.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._window.settings_controls.database_maintenance_status.setText(
                "Database restore cancelled · state unchanged"
            )
            return
        if self._database_maintenance_blocked(restore=True):
            return
        source = Path(selected)
        token = ScanCancellationToken()
        self.start_maintenance(
            "restore",
            lambda: service.schedule_restore(
                source, progress=self.database_copy_progress.emit, cancelled=token.is_cancelled
            ),
            "Checking free space for the restore and rescue backup",
            cancellation=token,
            destination=source,
        )

    @Slot()
    def _export_crash_report(self) -> None:
        status = self._window.settings_controls.crash_report_status
        if self._blocked(status.setText):
            return
        store = self._window._crash_report_store
        if store is None or not self._crash_report_available:
            status.setText("No local crash report is present")
            return
        selected, _filter = QFileDialog.getSaveFileName(
            self._window,
            "Export privacy-filtered crash report",
            "beatneat-crash-report.json",
            "JSON document (*.json)",
        )
        if not selected:
            return
        destination = Path(selected)

        def export() -> Path:
            if store.report_path.is_symlink() or destination.is_symlink():
                raise DatabaseMaintenanceError("Crash report export refused a symbolic link.")
            shutil.copyfile(store.report_path, destination)
            return destination

        self.start_maintenance(
            "crash_export", export, "Exporting the crash report", destination=destination
        )

    @Slot()
    def _clear_crash_report(self) -> None:
        if self._blocked(self._window.settings_controls.crash_report_status.setText):
            return
        store = self._window._crash_report_store
        if store is None:
            return
        answer = show_notice(
            "question",
            self._window,
            "Clear local crash report?",
            "Remove the privacy-filtered local crash report? This does not change the database, "
            "settings, or MP3 files.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.start_maintenance(
                "crash_clear", store.clear_report, "Clearing the local crash report"
            )

    @Slot()
    def _check_for_updates(self) -> None:
        if self._window._safe_mode:
            self._window.settings_controls.update_check_status.setText(
                "Update checks are disabled in Safe Mode"
            )
            return
        if self._blocked(self._window.settings_controls.update_check_status.setText):
            return
        # 0.7.72: the user's check supersedes a running scheduled one.
        self._window._update_scheduler.yield_to_manual_check()
        self._window._verified_update_url = None
        self._window.settings_controls.open_update_page_button.setEnabled(False)
        self._window.job_surface_controller.update_notice_button.hide()
        self.start_maintenance(
            "update",
            self._run_manual_update_check,
            "Checking GitHub for a newer release (an installer only when immutable, "
            "digest-bound and attested)…",
        )

    def update_checker(self, channel: str) -> Any:
        """The checker of ``channel`` (tests inject a factory; the module name is looked up
        at call time so a test may replace ``ReleaseUpdateChecker``). 0.7.72 part C: the saved
        GitHub token reference; the token is resolved on the checking thread."""

        if self._window._update_checker_factory is not None:
            return self._window._update_checker_factory(channel)
        return ReleaseUpdateChecker(
            releases=cast(Literal["prerelease", "final"], channel),
            github_token=github_token_source(self._window._user_settings.github_credential_ref),
        )

    def _run_manual_update_check(self) -> object:
        """The explicit check (maintenance thread); recorded in the shared state (0.7.72)."""

        channel = self._window._user_settings.update_check_releases
        reference = self._window._user_settings.github_credential_ref
        store = self._window._update_scheduler.store
        try:
            result = self.update_checker(channel).check()
        except UpdateCheckError as exc:
            # 0.7.72 part C: a refused token, a rate limit or a token that cannot be read is
            # shown with its cause (never the token), not as a network failure.
            store.record_failure(channel, failure_kind(exc), at=utc_now())
            return ManualCheckFailure(str(exc), exc.kind, reference)
        except Exception as exc:
            store.record_failure(channel, failure_kind(exc), at=utc_now())
            raise
        if isinstance(result, UpdateCheckResult):
            store.record_success(channel, result, at=utc_now(), trigger="manual")
        return result

    def show_update_result(
        self, result: UpdateCheckResult, *, trigger: str, at: datetime | None
    ) -> None:
        """Show a check's result in Maintenance; a newer release also gets the notice."""

        newer = result.status in NEWER_RELEASE_STATUSES and result.release_url is not None
        if trigger != "manual":
            # A remembered or scheduled result is news only while it is newer than this
            # installation (an upgrade since makes it old).
            newer = newer and newer_than_running(result)
        if trigger == "manual":
            text = result.summary
        else:
            stamp = "" if at is None else f" · checked {local_time_text(at)}"
            source = "scheduled check" if trigger == "scheduled" else "last check"
            text = f"{result.summary}{stamp} ({source})"
        self._window.settings_controls.update_check_status.setText(text)
        self._window.settings_controls.update_check_status.setToolTip("")
        if newer and result.release_url is not None:
            self._window._verified_update_url = result.release_url
            self._window.settings_controls.open_update_page_button.setEnabled(True)
            self._show_update_notice(result)
        elif trigger != "remembered":
            self._window._verified_update_url = None
            self._window.settings_controls.open_update_page_button.setEnabled(False)
            self._window.job_surface_controller.update_notice_button.hide()

    def _show_update_notice(self, result: UpdateCheckResult) -> None:
        version = result.latest_version or ""
        if result.installer_url is not None:
            label = f"Update available · v{version}"
        elif result.prerelease:
            label = f"Pre-release v{version} available"
        else:
            label = f"Release v{version} available"
        self._window.job_surface_controller.update_notice_button.setText(label)
        self._window.job_surface_controller.update_notice_button.setAccessibleName(
            f"{label}: show the update details"
        )
        self._window.job_surface_controller.update_notice_button.setToolTip(
            f"{result.summary} Opens Settings > Updates and diagnostics, where Open Release "
            "Page shows it; nothing is downloaded or installed."
        )
        self._window.job_surface_controller.update_notice_button.show()
        if not self._window._has_active_job():
            self._window.status_label.setText(f"{label} · see Settings > Updates and diagnostics")

    @Slot()
    def open_update_notice(self) -> None:
        self._window._open_documented_setting("appearance_diagnostics", "openUpdatePageButton")

    def _sqlite_status_document(self) -> dict[str, Any]:
        settings = self._window._user_settings
        return sqlite_update_status_document(
            store=self._window._sqlite_monitor.updates.store,
            folder=self._window._sqlite_folder,
            schedule=settings.update_check_schedule,
            auto_update=settings.sqlite_auto_update,
        )

    def refresh_sqlite_status(self) -> None:
        """The Maintenance SQLite line and the strip's SQLite notice (no network)."""

        try:
            status = self._sqlite_status_document()
        except Exception as exc:  # a status line must not fail the window
            self._window.settings_controls.sqlite_status_label.setText(
                f"SQLite status unavailable ({type(exc).__name__})"
            )
            return
        running = status["running"]
        parts = [
            f"SQLite {running['sqlite_version']}",
            (
                f"bundled {running['package']} {running['package_version']}"
                if running["library"] == "bundled"
                else "Python's own library"
            ),
            f"Python's own {running['python_sqlite_version']}",
        ]
        if status["latest_sqlite"]:
            parts.append(f"latest SQLite {status['latest_sqlite']}")
        if status["last_check_at"]:
            parts.append(
                f"checked {local_time_text(datetime.fromisoformat(status['last_check_at']))}"
            )
        text = " · ".join(parts)
        notice = status.get("notice")
        if running.get("fallback_reason"):
            text += f" · fallback: {running['fallback_reason']}"
        if status["library"].get("pending_restart"):
            text += " · the saved SQLite library applies after a restart"
        self._window.settings_controls.sqlite_status_label.setText(text)
        self._window.settings_controls.sqlite_status_label.setToolTip(
            str(notice or status.get("network") or "")
        )
        if notice:
            label = (
                "SQLite update ready"
                if status.get("staged_for_next_start")
                else "SQLite on Python's own library"
                if running.get("fallback_reason")
                else "SQLite update available"
            )
            self._window.job_surface_controller.sqlite_notice_button.setText(label)
            self._window.job_surface_controller.sqlite_notice_button.setToolTip(
                f"{notice} Opens Settings > Updates and diagnostics."
            )
            self._window.job_surface_controller.sqlite_notice_button.setAccessibleName(
                f"{label}: {notice}"
            )
            self._window.job_surface_controller.sqlite_notice_button.show()
        else:
            self._window.job_surface_controller.sqlite_notice_button.hide()

    @Slot()
    def _check_sqlite_now(self) -> None:
        if self._window._safe_mode:
            self._window.settings_controls.sqlite_status_label.setText(
                "SQLite checks are disabled in Safe Mode"
            )
            return
        if self._blocked(self._window.settings_controls.sqlite_status_label.setText):
            return
        if self._window._sqlite_monitor.check_now(
            self.activity("Check for SQLite updates", "SQLite releases")
        ):
            self._sqlite_job.begin(None)
            self._sqlite_manual_started = time.monotonic()
            self.refresh_busy_controls()
            self._window.settings_controls.sqlite_status_label.setText(
                "Checking SQLite's releases…"
            )
        else:
            self._window.settings_controls.sqlite_status_label.setText(
                "A SQLite check or a job is running; try again when it has finished"
            )

    @Slot(object)
    def on_sqlite_check_changed(self, outcome: object) -> None:
        controls = self._window.settings_controls
        self.refresh_sqlite_status()
        started, self._sqlite_manual_started = self._sqlite_manual_started, None
        self.refresh_busy_controls()
        if isinstance(outcome, dict) and outcome.get("failure"):
            controls.sqlite_status_label.setText(
                f"{controls.sqlite_status_label.text()} · last check failed: {outcome['failure']}"
            )
            if started is not None:
                self._window._show_operation_failure(
                    "SQLite check failed", safe_status_error(str(outcome["failure"]))
                )
        elif started is not None:
            self._window.shell.announce(
                "SQLite check finished",
                controls.sqlite_status_label.text(),
                elapsed_seconds=time.monotonic() - started,
            )

    @Slot()
    def open_sqlite_notice(self) -> None:
        self._window._open_documented_setting("appearance_diagnostics", "checkSqliteButton")

    @Slot(object, object)
    def on_scheduled_update_completed(self, result: object, at: object) -> None:
        if isinstance(result, UpdateCheckResult):
            self.show_update_result(
                result, trigger="scheduled", at=at if isinstance(at, datetime) else None
            )

    @Slot(str, object, object)
    def on_scheduled_update_failed(
        self, kind: str, next_at: object, credential_reference: object
    ) -> None:
        """A failed scheduled check is quiet: the Maintenance status only, never a dialog."""

        if kind == "token_refused" and isinstance(credential_reference, str):
            self._window.settings_controls.update_check_settings.show_credential_rejection(
                credential_reference
            )
        when = f"at {local_time_text(next_at)}" if isinstance(next_at, datetime) else "later"
        if self._window._verified_update_url is None:
            # 0.7.72 part C: a cause the user can act on (the GitHub token) is named.
            cause = failure_cause(kind)
            self._window.settings_controls.update_check_status.setText(
                f"Scheduled update check unavailable · trying again {when}"
                if cause is None
                else f"{cause} · scheduled check, trying again {when}"
            )
        self._window.settings_controls.update_check_status.setToolTip(kind)

    @Slot()
    def _open_verified_update_page(self) -> None:
        if self._window._verified_update_url is not None:
            QDesktopServices.openUrl(QUrl(self._window._verified_update_url))

    def is_testing_plex(self) -> bool:
        return self._maintenance_action == "plex"

    def start_maintenance(
        self,
        action: MaintenanceAction,
        callback: Callable[..., object],
        status: str,
        *,
        accepts_progress: bool = False,
        cancellation: ScanCancellationToken | None = None,
        total: int | None = None,
        destination: Path | None = None,
    ) -> bool:
        controls = self._window.settings_controls
        status_widget = (
            controls.update_check_status
            if action == "update"
            else controls.crash_report_status
            if action.startswith("crash_")
            else controls.plex_connection_status
            if action == "plex"
            else controls.database_maintenance_status
        )
        if self._blocked(status_widget.setText):
            return False
        self._maintenance_action = action
        self._maintenance_destination = destination
        # 0.8.62: Clear all backups is its own job (``ui/backup_controls.clear_job``).
        copy_controls = {"backup": _BACKUP_CONTROLS, "restore": _RESTORE_CONTROLS}
        self.job.controls = copy_controls.get(action, _ONE_STEP) if cancellation else _ONE_STEP
        self.job.label = {
            "backup": "Backing up the database",
            "restore": "Scheduling database restore",
            "update": "Checking for updates",
            "plex": "Testing the Plex connection",
            "cache_prune": "Pruning the cache",
            "crash_export": "Exporting the crash report",
            "crash_clear": "Clearing the local crash report",
        }[action]
        self.job.cancellation = cancellation
        self.job.unit = "bytes" if action in copy_controls else "steps"
        self.maintenance_detail = status
        if action == "backup":
            self.backup_phase = status
        callback = self._tracked_action(action, callback, destination)
        self.job.begin(total)
        self.job.thread = QThread(self._window)
        self.job.worker = MaintenanceWorker(callback, accepts_progress=accepts_progress)
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.finished.connect(self._on_maintenance_finished)
        self.job.worker.failed.connect(self._on_maintenance_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_maintenance_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window.settings_controls.database_backup_button.setEnabled(False)
        self._window.settings_controls.database_restore_button.setEnabled(False)
        self._window.settings_controls.check_updates_button.setEnabled(False)
        if action != "cache_prune":
            status_widget.setText(status)
            # The timer belongs to this job, and stops before a result can
            # replace the last stage. It never advances a worker's position.
            pulse = QTimer(self.job.thread)
            pulse.setInterval(1_000)

            def show_time() -> None:
                if self._maintenance_action == action and self.maintenance_detail:
                    status_widget.setText(f"{self.maintenance_detail} · {self.job.line()}")

            pulse.timeout.connect(show_time)
            self.job.worker.finished.connect(pulse.stop)
            self.job.worker.failed.connect(pulse.stop)
            pulse.start()
        self.refresh_busy_controls()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)
        if action == "backup":
            self._window.shell._show_home_status()
        self._window.job_surface_controller.strip_jobs.refresh()
        return True

    def _tracked_action(
        self,
        action: MaintenanceAction,
        callback: Callable[..., object],
        destination: Path | None,
    ) -> Callable[..., object]:
        if action == "plex":
            return callback
        title, scope = {
            "backup": ("Database backup", "Application database"),
            "restore": ("Schedule database restore", "Application database"),
            "update": ("Check for verified updates", "Available releases"),
            "cache_prune": ("Cache cleanup", "Provider cache"),
            "crash_export": ("Export crash report", "Local crash report"),
            "crash_clear": ("Clear crash report", "Local crash report"),
        }[action]
        activity = self.activity(title, str(destination) if destination is not None else scope)

        def run(*args: object) -> object:
            activity.record("STARTED")
            try:
                result = callback(*args)
            except (DatabaseBackupCancelled, DatabaseRestoreCancelled) as exc:
                activity.record("CANCELLED", str(exc))
                return exc
            except Exception as exc:
                detail = (
                    _backup_problem(destination, exc)
                    if action == "backup" and destination is not None
                    else self._maintenance_failure_detail(action, exc)
                )
                # MaintenanceWorker's default reports the exception type only. This result carries
                # the safe explanation without passing arbitrary worker exception text to the UI.
                return _MaintenanceFailure(detail, activity.record("FAILED", detail))
            if isinstance(result, DatabaseBackupReceipt):
                activity.record("COMPLETED", f"Verified {format_bytes(result.size_bytes)}")
            elif isinstance(result, PendingRestore):
                activity.record("COMPLETED", "Restore verified and staged for the next launch")
            elif isinstance(result, CachePruneResult):
                detail = self._cache_prune_message(result)
                if result.failed_file_count:
                    return _MaintenanceFailure(detail, activity.record("FAILED", detail))
                activity.record("COMPLETED", detail)
            elif isinstance(result, ManualCheckFailure):
                detail = safe_status_error(result.cause)
                return _MaintenanceFailure(detail, activity.record("FAILED", detail), result)
            else:
                activity.record(
                    "COMPLETED",
                    {
                        "crash_export": "Privacy-filtered crash report exported",
                        "crash_clear": "Local crash report cleared",
                        "update": "Checked for available releases",
                    }.get(action, "Maintenance finished"),
                )
            return result

        return run

    @staticmethod
    def _maintenance_failure_detail(action: MaintenanceAction, exc: Exception) -> str:
        if isinstance(exc, DatabaseMaintenanceError):
            return safe_status_error(str(exc))
        if isinstance(exc, FileNotFoundError):
            return "The selected file or folder is unavailable."
        if action in {"backup", "restore"}:
            return (
                "The database could not be copied and checked. Check disk space and folder access."
            )
        if action == "cache_prune":
            return "The retention policy was saved. Check access to the cache folder and database."
        if action == "update":
            return "The update check could not finish. Check the connection and try again."
        return "Check access to the selected folder, then try again."

    @property
    def activity_detail(self) -> str:
        return " · ".join(
            part
            for part in (
                self.maintenance_detail,
                str(self._maintenance_destination) if self._maintenance_destination else "",
            )
            if part
        )

    @Slot(object)
    def _on_maintenance_finished(self, result: object) -> None:
        if isinstance(result, (DatabaseBackupCancelled, DatabaseRestoreCancelled)):
            self._window.settings_controls.database_maintenance_status.setText(str(result))
            title = (
                "Database restore cancelled"
                if isinstance(result, DatabaseRestoreCancelled)
                else "Database backup cancelled"
            )
            self._window.job_surface_controller.strip_jobs.finished(title)
        elif isinstance(result, _MaintenanceFailure):
            failure = result.update
            if failure is not None and failure.kind == "token_refused":
                self._window.settings_controls.update_check_settings.show_credential_rejection(
                    failure.credential_reference
                )
            if self._maintenance_action == "update":
                self._window.settings_controls.update_check_status.setToolTip(result.detail)
            elif self._maintenance_action == "cache_prune":
                self.refresh_cache_status(show_alert=False)
            self._show_maintenance_failure(result.detail, recorded=result.recorded)
        elif isinstance(result, CachePruneResult):
            self._cache_prune_finished(result)
        elif self._maintenance_action in {"crash_export", "crash_clear"}:
            exported = self._maintenance_action == "crash_export"
            title = "Crash report exported" if exported else "Local crash report cleared"
            self._window.settings_controls.crash_report_status.setText(title)
            if not exported:
                self._crash_report_available = False
            open_export: Callable[[], None] | None = None
            if exported and isinstance(result, Path):

                def open_report() -> None:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(result)))

                open_export = open_report
            self._window.shell.announce(
                title,
                view=open_export,
                view_label="Open report",
                elapsed_seconds=time.monotonic() - self.job.started_at,
            )
        elif isinstance(result, DatabaseBackupReceipt):
            self._window.settings_controls.backup_failure.hide()
            show_part(self._window.settings_controls.database_maintenance_status, True)
            self.show_verified_backup(
                DatabaseBackupRecord(datetime.now(UTC), result.size_bytes, result.schema_revision),
                result.path,
            )

            def open_folder() -> None:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.path.parent)))

            self._window.settings_controls.database_maintenance_status.setText(
                words.BACKUP_VERIFIED_SIZE(
                    size=storage_size(result.size_bytes), digest=result.sha256[:12]
                )
            )
            self._window.shell.announce(
                "Database backup verified",
                f"{format_bytes(result.size_bytes)} · {result.path}",
                view=open_folder,
                view_label="Open folder",
                elapsed_seconds=time.monotonic() - self.job.started_at,
            )
        elif isinstance(result, PendingRestore):
            self._window.settings_controls.database_maintenance_status.setText(
                "Database restore verified and staged · restart to apply with a rescue backup"
            )
            self._window.shell.announce(
                "Database restore scheduled",
                "The verified copy is ready for the next launch.",
                elapsed_seconds=time.monotonic() - self.job.started_at,
            )
        elif isinstance(result, UpdateCheckResult):
            # 0.7.72: a newer pre-release is announced too (its verified page; no installer).
            self.show_update_result(result, trigger="manual", at=None)
            self._window._update_scheduler.reschedule()
            self._window.shell.announce(
                "Checked for verified updates",
                result.summary,
                elapsed_seconds=time.monotonic() - self.job.started_at,
            )
        elif isinstance(result, dict) and result.get("kind") == "plex":
            self._window.plex_sync_controller.end_discovery()
            if self._window.plex_sync_controller.discovery_cancelled:
                return
            self._window._plex_verified_configuration = None
            status = result.get("status")
            libraries = result.get("libraries")
            if not isinstance(status, PlexServerStatus) or not isinstance(libraries, tuple):
                self._window.plex_sync_controller.invalidate_plex_verification(persist=True)
                self._window.settings_controls.plex_connection_status.setText(
                    PLEX_ANSWER_UNREADABLE()
                )
                return
            typed_libraries = tuple(
                library for library in libraries if isinstance(library, PlexLibrary)
            )
            selected_key = result.get("selected_key")
            self._window.settings_controls.plex_library_setting.blockSignals(True)
            self._window.settings_controls.plex_library_setting.clear()
            for library in typed_libraries:
                locations = ", ".join(library.locations) or "location unavailable"
                self._window.settings_controls.plex_library_setting.addItem(
                    f"{library.title} · {locations}", library.key
                )
            selected_index = self._window.settings_controls.plex_library_setting.findData(
                selected_key
            )
            self._window.settings_controls.plex_library_setting.setCurrentIndex(
                max(0, selected_index)
            )
            self._window.settings_controls.plex_library_setting.blockSignals(False)
            mapping = result.get("mapping")
            if (
                isinstance(mapping, tuple)
                and len(mapping) == 2
                and all(isinstance(value, str) for value in mapping)
            ):
                self._window.settings_controls.plex_windows_root_setting.setText(mapping[0])
                self._window.settings_controls.plex_server_root_setting.setText(mapping[1])
                mapping_text = f" · mapped {mapping[0]} to {mapping[1]}"
            else:
                mapping_text = " · choose or verify the Windows and Plex roots"
            verified_configuration = result.get("verified_configuration")
            if (
                isinstance(verified_configuration, tuple)
                and len(verified_configuration) == 5
                and all(isinstance(value, str) and value for value in verified_configuration)
            ):
                self._window._plex_verified_configuration = cast(
                    tuple[str, str, str, str, str], verified_configuration
                )
                authentication = "secure token verified"
                completion = (
                    " · Sync to Plex can run"
                    if self._window.plex_sync_controller.remember_verification()
                    else " · save these settings to enable Sync to Plex"
                )
            else:
                authentication = "token required"
                completion = " · store a valid token and test again"
            self._window.settings_controls.plex_connection_status.setText(
                f"Connected · {status.name} {status.version} · "
                f"{plural(len(typed_libraries), 'music library', 'music libraries')} · "
                f"{authentication}{mapping_text}"
                f"{completion}"
            )
            self._window.settings_controls.plex_connection_status.setProperty(
                "tone", "ok" if self._window._plex_verified_configuration is not None else "accent"
            )
            self._window.library_actions_controller.update_library_actions()

    @Slot(str)
    def _on_maintenance_failed(self, error_kind: str) -> None:
        if self._maintenance_action == "update":
            self._window.settings_controls.update_check_status.setText(
                "Update check unavailable · verify the network connection and try again"
            )
            self._window.settings_controls.update_check_status.setToolTip(error_kind)
            self._window._update_scheduler.reschedule()
        elif self._maintenance_action == "plex":
            from beatneat.ui.plex_sync_controller import discovery_problem

            self._window.plex_sync_controller.end_discovery()
            if self._window.plex_sync_controller.discovery_cancelled:
                return
            self._window.plex_sync_controller.invalidate_plex_verification(persist=True)
            self._window.settings_controls.plex_connection_status.setText(
                discovery_problem(error_kind)
            )
            self._window.settings_controls.plex_connection_status.setToolTip(error_kind)
            self._window.settings_controls.plex_connection_status.setProperty("tone", "danger")
        else:
            self._show_maintenance_failure("The maintenance job could not start.")

    def _show_maintenance_failure(self, detail: str, *, recorded: bool = False) -> None:
        title = {
            "backup": words.BACKUP_FAILED(),
            "restore": "Database restore could not be scheduled",
            "cache_prune": "Cache cleanup incomplete",
            "crash_export": "Crash report could not be exported",
            "crash_clear": "Local crash report could not be cleared",
            "update": "Update check unavailable",
        }.get(self._maintenance_action or "", "Maintenance could not finish")
        if self._maintenance_action in {"crash_export", "crash_clear"}:
            self._window.settings_controls.crash_report_status.setText(f"{title} · {detail}")
        elif self._maintenance_action in {"backup", "restore"}:
            self._window.settings_controls.database_maintenance_status.setText(
                f"{title} · {detail}"
            )
        elif self._maintenance_action == "update":
            self._window.settings_controls.update_check_status.setText(f"{title} · {detail}")
            self._window._update_scheduler.reschedule()
        if self._maintenance_action == "backup":
            self._backup_failed(detail)
        else:
            self._window.job_surface_controller.strip_jobs.failed(title, detail)
        # 0.9.13: the main menu names a failed backup with the age of the last one.
        show = self._window._show_operation_failure
        if self._maintenance_action == "backup":
            show = partial(show, key=BACKUP_PROBLEM)
        if recorded:
            show(
                title,
                detail,
                actions=(
                    BannerAction(
                        "Open Activity",
                        self._window.job_surface_controller.open_activity_from_strip,
                    ),
                ),
            )
        else:
            location = (
                "in this notice"
                if self._maintenance_action == "cache_prune"
                else "beside the maintenance control in Settings"
            )
            show(title, f"{detail} See the result {location}.")

    @Slot()
    def _on_maintenance_thread_finished(self) -> None:
        close_after = self._window._close_after_scan
        completed_action = self._maintenance_action
        self.job.release()
        self._maintenance_action = None
        self._maintenance_destination = None
        self.maintenance_detail = ""
        self.backup_phase = ""
        self._database_copy_phase = ""
        self._window._close_after_scan = False
        self._window.settings_controls.check_updates_button.setEnabled(not self._window._safe_mode)
        if hasattr(self._window.settings_controls, "clear_all_backups_button"):
            self._window.settings_controls.clear_all_backups_button.setEnabled(
                not self._window._safe_mode
            )
        if hasattr(self._window.settings_controls, "plex_test_button"):
            self._window.settings_controls.plex_test_button.setEnabled(not self._window._safe_mode)
        self._refresh_maintenance_status(
            preserve_database_message=True,
            preserve_crash_message=completed_action in {"crash_export", "crash_clear"},
        )
        if completed_action in {"backup", "restore"}:
            self._window.shell._show_home_status()
            self._window.shell.mark_home_stale()
        if completed_action == "restore":
            self.refresh_unused_restore_copies()
        if completed_action != "plex":
            self._window.activity_controller.mark_stale()
        self._start_pending_cache_prune()
        self._window.library_actions_controller.update_library_actions()
        if close_after:
            self._window.close()

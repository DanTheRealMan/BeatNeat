"""Scheduled update checks in the desktop (0.7.72, part A).

Update checks run whenever necessary and on a schedule, not only when clicked.

* :class:`UpdateCheckSettingsGroup`: Settings > Appearance & diagnostics, the rows *Update
  checks* (``update_check_schedule``) and *Releases to check* (``update_check_releases``), and
  (part C) *GitHub token* (``github_credential_ref``): Change… asks for the token with a
  password field and stores it in the Windows Credential Manager (only its keyring reference is
  a setting); Remove Token removes it there after a confirmation. The token is never shown,
  logged or saved in settings.
* :class:`DesktopUpdateScheduler`: decides on the GUI thread with one single-shot ``QTimer``
  (:func:`application.update_schedule.plan_next_check`) and runs a due check off the GUI
  thread on a :class:`ui.service_task.TaskRunner` (its ``QThread`` ends before the outcome is
  delivered; ``thread_lifetime`` releases it). The check and its record in the shared state run
  on that thread. It never blocks the UI, a job or a maintenance action: while one runs (or
  Safe Mode is on) a due check waits and is tried again in five minutes; the user's buttons are
  not disabled for it. A failed scheduled check is quiet (the Maintenance status, no dialog)
  and retried after the bounded backoff. Nothing is animated (reduced motion needs nothing
  more), downloaded or installed.
"""

from __future__ import annotations

import inspect
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Protocol

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.application.update_check import (
    GITHUB_CREDENTIAL_REFERENCE,
    UpdateCheckResult,
    UpdateReleaseChannel,
    is_github_token,
)
from beatneat.application.update_schedule import (
    BUSY_RETRY,
    IDLE_RECHECK,
    MINIMUM_GAP,
    UpdateCheckStateStore,
    failure_kind,
    newer_than_running,
    plan_next_check,
    utc_now,
)
from beatneat.config import UserSettings
from beatneat.installer import MAX_DOWNLOAD_RETENTION_DAYS
from beatneat.providers.credentials import (
    CredentialStorageError,
    delete_keyring_secret,
    github_reference_problem,
    keyring_target,
    store_keyring_secret,
)
from beatneat.ui import messages_pages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_credentials import (
    CHANGE_CREDENTIAL,
    add_credential_status,
    mark_key_control,
)
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import (
    clear_invalid,
    mark_invalid,
    set_search_terms,
)

UPDATE_SCHEDULE_ROW: Final = "Update checks"
UPDATE_RELEASES_ROW: Final = "Releases to check"
# 0.7.72 part C: the optional GitHub token (a higher rate limit, and releases an anonymous check
# cannot see, such as those of a private repository or fork).
GITHUB_TOKEN_ROW: Final = "GitHub token"
GITHUB_TOKEN_STATUS_ROW: Final = "GitHub token status"
GITHUB_TOKEN_HINT: Final = (
    "Create a fine-grained personal access token on GitHub (Settings > Developer settings > "
    "Fine-grained tokens): Repository access: Only select repositories > "
    "DanTheRealMan/beatneat; Repository permissions: Contents: Read-only (Metadata: "
    "Read-only comes with it). Nothing else."
)
SCHEDULE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Only when I check", "on_request"),
    ("At each start", "startup"),
    ("Daily", "daily"),
    ("Weekly", "weekly"),
)
RELEASE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Pre-releases too (announced only)", "prerelease"),
    ("Final releases only", "final"),
)
# The first decision waits a little after the window opened, so a due check never competes
# with the start itself (recovery notices, resumed jobs).
STARTUP_DELAY_MS: Final = 10_000


def schedule_text(schedule: str) -> str:
    """The Maintenance line that says when checks run (the default status text)."""

    from beatneat.ui import messages_settings as words

    if schedule == "on_request":
        return words.UPDATES_MANUAL()
    when = {
        "startup": "once at each start and when you check",
        "daily": "daily (at start when due) and when you check",
        "weekly": "weekly (at start when due) and when you check",
    }.get(schedule, "when you check")
    return (
        f"Updates are checked {when}. BeatNeat checks only GitHub's API for new versions. "
        "SQLite has a separate check and can update automatically in a source installation. "
        "Neither check sends library data."
    )


class DiagnosticsPreferencesSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            "diagnostics_enabled",
            "Diagnostics",
            "diagnosticsEnabledCheckBox",
            "",
            "switch",
            text="Enable redacted diagnostic logging",
        ),
        ScalarSettingRow(
            "diagnostics_file_kib",
            words.LOG_SIZE.text,
            "diagnosticsFileKiB",
            words.LOG_SIZE.text,
            "number",
            minimum=256,
            maximum=8192,
            suffix=" KiB",
            terms=("retention", "size", "log", "diagnostics", "rotate"),
        ),
    )

    def __init__(self, settings: UserSettings, *, path: Path | None = None) -> None:
        super().__init__(settings)
        size = self.controls["diagnostics_file_kib"]
        size.setAccessibleName(words.LOG_SIZE())
        size.setToolTip(words.LOG_LIMIT())
        self.preview = QPushButton(words.LOG_PREVIEW())
        self.preview.setObjectName("diagnosticsPreview")
        self.preview.setAccessibleName(self.preview.text())
        self.preview.setMinimumHeight(28)
        self.preview.setToolTip(words.LOG_SAFE())
        self.preview.setEnabled(path is not None)
        if path is not None:
            from beatneat.ui.tray_report import preview_summaries

            self.preview.clicked.connect(lambda: preview_summaries(self.preview, path.parent))

    def add_rows(self, form: QFormLayout) -> None:
        super().add_rows(form)
        form.addRow(self.preview)


class UpdateCheckSettingsGroup:
    """Settings > Appearance & diagnostics: when and for which releases BeatNeat checks."""

    def __init__(
        self,
        settings: UserSettings,
        *,
        credential_changed: Callable[[], None] = lambda: None,
        credential_rejection_changed: Callable[[bool], None] = lambda _rejected: None,
        settle_reference: Callable[..., None] | None = None,
    ) -> None:
        self._credential_changed = credential_changed
        self._credential_rejection_changed = credential_rejection_changed
        # 0.8.58 (ui/credential_writes.CredentialReferences.settle): what happens to a changed
        # reference; a read-only window saves it through the automation server.
        self._settle_reference = settle_reference
        self.schedule = QComboBox()
        self.schedule.setObjectName("updateCheckScheduleComboBox")
        self.schedule.setAccessibleName("When BeatNeat checks GitHub for a newer release")
        for label, value in SCHEDULE_CHOICES:
            self.schedule.addItem(label, value)
        self.schedule.setToolTip(
            "Choose when to check for BeatNeat and SQLite updates. The BeatNeat check contacts "
            "only GitHub's API and announces new versions. Use SQLite updates to choose whether "
            "a source installation can download a new SQLite package. Neither check sends "
            "library data or depends on Network privacy."
        )
        set_search_terms(
            self.schedule, "update check", "updates", "new version", "scheduled", "github"
        )
        self.releases = QComboBox()
        self.releases.setObjectName("updateCheckReleasesComboBox")
        self.releases.setAccessibleName("Which releases the update check reports")
        for label, value in RELEASE_CHOICES:
            self.releases.addItem(label, value)
        self.releases.setToolTip(
            "Pre-releases too (default; every BeatNeat release is published as a GitHub "
            "pre-release): a newer pre-release is announced with its release page, never "
            "offered as an installer. Final releases only: only final releases are reported."
        )
        set_search_terms(self.releases, "pre-release", "prerelease", "final release", "beta")
        self.download_retention = QSpinBox()
        self.download_retention.setObjectName("installerDownloadRetentionSpinBox")
        self.download_retention.setAccessibleName("Days to keep saved installer downloads")
        self.download_retention.setRange(1, MAX_DOWNLOAD_RETENTION_DAYS)
        self.download_retention.setMinimumHeight(24)
        set_search_terms(self.download_retention, "saved download", "installer", "Mood add-on")
        # 0.7.72 part C: the GitHub token's keyring reference, Change… and Remove Token.
        self.github_token_row = QWidget()
        self.github_token_row.setObjectName("githubTokenRow")
        self.github_row_layout = row_layout = QHBoxLayout(self.github_token_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        self.github_reference = QLineEdit()
        self.github_reference.setObjectName("githubCredentialRefEdit")
        self.github_reference.setAccessibleName(
            "GitHub token reference in the Windows Credential Manager"
        )
        self.github_reference.setPlaceholderText(GITHUB_CREDENTIAL_REFERENCE)
        self.github_reference.setToolTip(
            "Optional. The keyring reference of the GitHub token update checks send to "
            "api.github.com: it raises GitHub's rate limit and lets a check see releases an "
            "anonymous check cannot (those of a private repository or fork). The token itself "
            "is stored in the Windows Credential Manager, never here. " + GITHUB_TOKEN_HINT
        )
        set_search_terms(
            self.github_reference,
            "github token",
            "personal access token",
            "private repository",
            "update credential",
        )
        self.store_github_token = QPushButton(CHANGE_CREDENTIAL)
        self.store_github_token.setObjectName("storeGithubTokenButton")
        self.store_github_token.setAccessibleName("Store the GitHub token securely")
        self.store_github_token.setToolTip(
            "Asks for the token (hidden as you type) and stores it in the Windows Credential "
            "Manager; save settings afterwards to use it. " + GITHUB_TOKEN_HINT
        )
        self.store_github_token.clicked.connect(self._store_github_token)
        self.remove_github_token = QPushButton("Remove Token")
        self.remove_github_token.setObjectName("removeGithubTokenButton")
        mark_key_control(self.store_github_token, self.remove_github_token)
        self.remove_github_token.setAccessibleName("Remove the GitHub token")
        self.remove_github_token.setToolTip(
            "Removes the token from the Windows Credential Manager after a confirmation and "
            "clears the reference; save settings afterwards. Update checks are then anonymous."
        )
        self.remove_github_token.clicked.connect(self._remove_github_token)
        self.github_token_status = add_credential_status(
            self.github_token_row,
            row_layout,
            self.github_reference,
            label="GitHub",
            object_name="githubTokenStatusLabel",
            change_button="storeGithubTokenButton",
        )
        row_layout.addWidget(self.store_github_token)
        row_layout.addWidget(self.remove_github_token)
        self._saved_reference: str | None = None
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(UPDATE_SCHEDULE_ROW, self.schedule)
        form.addRow(UPDATE_RELEASES_ROW, self.releases)
        form.addRow(GITHUB_TOKEN_ROW, self.github_token_row)
        form.addRow("Days to keep saved installer downloads", self.download_retention)

    def set_values(self, settings: UserSettings) -> None:
        for combo, value in (
            (self.schedule, settings.update_check_schedule),
            (self.releases, settings.update_check_releases),
        ):
            combo.setCurrentIndex(max(combo.findData(value), 0))
        self.github_reference.setText(settings.github_credential_ref or "")
        self.download_retention.setValue(settings.installer_download_retention_days)
        self.show_github_token_state(saved=settings.github_credential_ref)

    def field_widgets(self) -> dict[str, QWidget]:
        """The editor of each setting of this group (a refused save highlights it; 0.7.74)."""

        return {
            "update_check_schedule": self.schedule,
            "update_check_releases": self.releases,
            "github_credential_ref": self.github_reference,
            "installer_download_retention_days": self.download_retention,
        }

    def values(self) -> dict[str, Any]:
        reference = self.github_reference.text().strip()
        return {
            "update_check_schedule": str(self.schedule.currentData()),
            "update_check_releases": str(self.releases.currentData()),
            "github_credential_ref": reference or None,
            "installer_download_retention_days": self.download_retention.value(),
        }

    def show_github_token_state(self, *, saved: str | None) -> None:
        """The status row from the saved reference (the credential store is not read here)."""

        changed = self._saved_reference != saved
        if changed:
            self.clear_credential_rejection()
        self._saved_reference = saved
        if saved:
            self.github_token_status.set_available(
                True,
                "Update checks send the token to api.github.com only.",
                verified=self.github_token_status.test_available and not changed,
            )
        else:
            self.github_token_status.set_available(
                False,
                "Update checks are anonymous. " + GITHUB_TOKEN_HINT + " Then choose Change… "
                "and save Settings.",
            )

    def show_credential_rejection(self, reference: str | None) -> None:
        if reference and self.github_reference.text().strip() == reference:
            self.github_token_status.set_rejected(True)
            self._credential_rejection_changed(True)

    def clear_credential_rejection(self) -> None:
        self.github_token_status.set_rejected(False)
        self._credential_rejection_changed(False)

    def _store_github_token(self) -> None:
        reference = self.github_reference.text().strip() or GITHUB_CREDENTIAL_REFERENCE
        # 0.7.74: the settings model's rule (a keyring:<service>/<name> reference, never a
        # token); a token pasted into the box is pointed to this dialog, never echoed.
        problem = github_reference_problem(reference)
        if problem is not None:
            mark_invalid(self.github_reference, problem)
            self.github_token_status.show_detail(problem)
            return
        clear_invalid(self.github_reference)
        secret, accepted = QInputDialog.getText(
            self.github_reference.window(),
            "Store GitHub token",
            "GitHub token (fine-grained, read-only, DanTheRealMan/beatneat only)",
            QLineEdit.EchoMode.Password,
        )
        if not accepted:
            return
        if not is_github_token(secret):
            # Never echoed: only its required form is named.
            self.github_token_status.show_detail(
                "The token was not stored. Enter 20 to 255 letters, digits and underscores."
            )
            return
        try:
            store_keyring_secret(reference, secret)
        except (CredentialStorageError, ValueError):
            self.github_token_status.show_detail("The credential store could not save the token.")
            return
        self.github_reference.setText(reference)
        self.clear_credential_rejection()
        saved_text = "The next update check sends the token to api.github.com only."
        unsaved_text = "Save Settings to use this token for update checks."
        self.github_token_status.credential_changed.emit()
        self.github_token_status.set_available(
            True, saved_text if reference == self._saved_reference else unsaved_text
        )
        self._settle(reference, saved_text=saved_text, unsaved_text=unsaved_text)
        self._credential_changed()

    def _settle(self, reference: str | None, *, saved_text: str, unsaved_text: str) -> None:
        if self._settle_reference is None:
            return

        def saved() -> None:
            self._saved_reference = reference

        self._settle_reference(
            "github_credential_ref",
            reference,
            show=self.github_token_status.show_detail,
            saved_text=saved_text,
            unsaved_text=unsaved_text,
            on_saved=saved,
        )

    def _remove_github_token(self) -> None:
        reference = self.github_reference.text().strip()
        if not reference:
            self.github_token_status.set_available(False)
            return
        if keyring_target(reference) is None:
            self.github_reference.clear()
            self.clear_credential_rejection()
            self.github_token_status.set_available(
                False, "The invalid reference was cleared. Save Settings to finish."
            )
            return
        answer = show_notice(
            "question",
            self.github_reference.window(),
            "Remove GitHub token?",
            "Remove the GitHub token from the system credential store "
            "and clear the reference?\n\nUpdate checks are then anonymous: the private "
            "repository's releases are not visible to them. Save settings afterwards.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_keyring_secret(reference)
        except (CredentialStorageError, ValueError):
            self.github_token_status.show_detail("The credential store could not remove the token.")
            return
        self.github_reference.clear()
        self.clear_credential_rejection()
        unsaved_text = "The reference was cleared. Save Settings to finish."
        self.github_token_status.set_available(False, unsaved_text)
        self._settle(None, saved_text="Update checks are anonymous now.", unsaved_text=unsaved_text)
        self._credential_changed()


class UpdateChecker(Protocol):
    def check(self) -> UpdateCheckResult: ...


@dataclass(frozen=True, slots=True)
class ScheduledCheckFailure:
    """A scheduled check that did not complete (its body-free kind and the next attempt)."""

    kind: str
    credential_reference: str | None


@dataclass(frozen=True, slots=True)
class ManualCheckFailure:
    """0.7.72 part C: the user's own check could not complete for a cause they can act on (a
    refused token, a rate limit, a token that cannot be read): ``cause`` is its sentence."""

    cause: str
    kind: str
    credential_reference: str | None


class UpdateCheckCancellation:
    """``request_cancel`` stops the running scheduled check (Safe Mode, closing the window).

    ``MainWindow._release_background_threads`` asks every ``*_cancellation`` attribute.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def renew(self) -> threading.Event:
        self._event = threading.Event()
        return self._event

    def request_cancel(self) -> None:
        self._event.set()


class DesktopUpdateScheduler(QObject):
    """The desktop's scheduled checks: a ``QTimer`` decides, a ``TaskRunner`` checks.

    ``completed(result, at)`` and ``check_failed(kind, next_at, credential_reference)``
    are emitted on the GUI thread
    after the check's thread has ended; the state is recorded before either.
    """

    completed = Signal(object, object)
    check_failed = Signal(str, object, object)
    deferred = Signal(object)

    def __init__(
        self,
        parent: QObject,
        *,
        store: UpdateCheckStateStore,
        settings: Callable[[], UserSettings],
        busy: Callable[[], bool],
        checker_factory: Callable[[UpdateReleaseChannel], UpdateChecker],
        cancellation: UpdateCheckCancellation,
        now: Callable[[], datetime] = utc_now,
        startup_delay_ms: int = STARTUP_DELAY_MS,
        busy_retry_ms: int = int(BUSY_RETRY.total_seconds() * 1000),
    ) -> None:
        super().__init__(parent)
        self.store = store
        self._settings = settings
        self._busy = busy
        self._checker_factory = checker_factory
        self._cancellation = cancellation
        self._now = now
        self._startup_delay_ms = max(0, startup_delay_ms)
        self._busy_retry_ms = max(1, busy_retry_ms)
        self.started_at: datetime | None = None
        self._enabled = False
        self._last_attempt: float | None = None
        self.checks_started = 0
        self._timer = QTimer(self)
        self._timer.setObjectName("updateCheckScheduleTimer")
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timer)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_runner_failed)
        # A run whose outcome was discarded (the user's own check superseded it) delivers
        # nothing: planning resumes when its thread has ended.
        self._runner.busy_changed.connect(self._on_busy_changed)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def running(self) -> bool:
        return self._runner.busy

    @property
    def next_decision_ms(self) -> int | None:
        """Milliseconds until the timer fires (None: no scheduled check is planned)."""

        return self._timer.remainingTime() if self._timer.isActive() else None

    def start(self) -> None:
        """Begin scheduling (once the window exists; never in Safe Mode)."""

        if self._enabled:
            return
        self._enabled = True
        self.started_at = self._now()
        self._plan(minimum_ms=self._startup_delay_ms)

    def stop(self) -> None:
        """Stop scheduling and drop a running check's outcome (Safe Mode)."""

        self._enabled = False
        self._timer.stop()
        self._cancellation.request_cancel()
        self._runner.discard()

    def shutdown(self, *, wait_ms: int = 2_000) -> None:
        """Closing the window: stop, cancel a running check and release its thread.

        The check is cancelled (the transport stops waiting at once); its ``QThread`` is waited
        for a bounded time and otherwise detached by ``thread_lifetime``, so closing never
        waits for GitHub and deleting the window never destroys a running thread.
        """

        self.stop()
        if self._runner.busy:
            thread_lifetime.release_threads_before_destruction(self, wait_ms=wait_ms)

    def reschedule(self) -> None:
        """Plan again (after Settings were saved or a check the user started completed)."""

        if self._enabled and not self._runner.busy:
            self._plan()

    def yield_to_manual_check(self) -> None:
        """The user's own check supersedes a running scheduled one (its outcome is ignored)."""

        if self._runner.busy:
            self._runner.discard()

    def remembered_result(self) -> tuple[UpdateCheckResult, datetime] | None:
        """The last completed check of the selected channel while it still names a newer
        release than this installation (shown at start)."""

        channel = self._settings().update_check_releases
        record = self.store.load().record(channel)
        if record.result is None or record.checked_at is None:
            return None
        if not newer_than_running(record.result):
            return None
        return record.result, record.checked_at

    def _plan(self, *, minimum_ms: int = 0) -> None:
        if not self._enabled:
            return
        settings = self._settings()
        now = self._now()
        plan = plan_next_check(
            settings.update_check_schedule,
            settings.update_check_releases,
            self.store.load(),
            started_at=self.started_at,
            now=now,
            authenticated=bool(settings.github_credential_ref),
        )
        if plan.due_at is None:
            self._timer.stop()
            return
        remaining_ms = int((plan.due_at - now).total_seconds() * 1000)
        # Wake at least every 15 minutes: another process (the API server) may have checked,
        # and a sleeping computer delays a long timer.
        delay = min(max(remaining_ms, minimum_ms, 0), int(IDLE_RECHECK.total_seconds() * 1000))
        self._timer.start(delay)

    @Slot()
    def _on_timer(self) -> None:
        if not self._enabled or self._runner.busy:
            return
        settings = self._settings()
        now = self._now()
        plan = plan_next_check(
            settings.update_check_schedule,
            settings.update_check_releases,
            self.store.load(),
            started_at=self.started_at,
            now=now,
            authenticated=bool(settings.github_credential_ref),
        )
        if plan.due_at is None or plan.due_at > now:
            self._plan()
            return
        if self._busy():
            # A job or a maintenance action runs: try again later, quietly.
            self._timer.start(self._busy_retry_ms)
            self.deferred.emit(now)
            return
        if self._last_attempt is not None:
            since = time.monotonic() - self._last_attempt
            if since < MINIMUM_GAP.total_seconds():
                self._timer.start(int((MINIMUM_GAP.total_seconds() - since) * 1000) + 1)
                return
        self._last_attempt = time.monotonic()
        self.checks_started += 1
        channel: UpdateReleaseChannel = settings.update_check_releases
        cancelled = self._cancellation.renew()
        checker_factory = self._checker_factory
        store = self.store
        clock = self._now

        def work(_progress: object) -> object:
            try:
                checker = checker_factory(channel)
                result = _run_check(checker, cancelled.is_set)
            except Exception as exc:
                if cancelled.is_set():
                    return None
                kind = failure_kind(exc)
                store.record_failure(channel, kind, at=clock())
                return ScheduledCheckFailure(kind, settings.github_credential_ref)
            if cancelled.is_set():
                return None
            at = clock()
            store.record_success(channel, result, at=at, trigger="scheduled")
            return (result, at)

        self._runner.start("scheduled_update_check", work)

    @Slot(bool)
    def _on_busy_changed(self, busy: bool) -> None:
        if not busy and self._enabled and not self._timer.isActive():
            self._plan()

    @Slot(str, object)
    def _on_succeeded(self, _phase: str, outcome: object) -> None:
        if isinstance(outcome, ScheduledCheckFailure):
            self._plan()
            self.check_failed.emit(outcome.kind, self._next_due(), outcome.credential_reference)
        elif isinstance(outcome, tuple) and len(outcome) == 2:
            result, at = outcome
            self._plan()
            self.completed.emit(result, at)
        else:
            self._plan()

    @Slot(str, str)
    def _on_runner_failed(self, _phase: str, _message: str) -> None:
        # The work catches every failure itself; this is defensive (never a tight loop).
        self._timer.start(self._busy_retry_ms)

    def _next_due(self) -> datetime | None:
        settings = self._settings()
        return plan_next_check(
            settings.update_check_schedule,
            settings.update_check_releases,
            self.store.load(),
            started_at=self.started_at,
            now=self._now(),
            authenticated=bool(settings.github_credential_ref),
        ).due_at


def _run_check(checker: Any, is_cancelled: Callable[[], bool]) -> UpdateCheckResult:
    """``checker.check``, with cancellation when the checker takes it (never called twice)."""

    parameters: Mapping[str, inspect.Parameter]
    try:
        parameters = inspect.signature(checker.check).parameters
    except (TypeError, ValueError):
        parameters = {}
    takes_cancellation = "is_cancelled" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    result = checker.check(is_cancelled=is_cancelled) if takes_cancellation else checker.check()
    if not isinstance(result, UpdateCheckResult):
        raise TypeError("The update checker returned no result.")
    return result


__all__ = [
    "GITHUB_TOKEN_HINT",
    "GITHUB_TOKEN_ROW",
    "GITHUB_TOKEN_STATUS_ROW",
    "RELEASE_CHOICES",
    "SCHEDULE_CHOICES",
    "STARTUP_DELAY_MS",
    "UPDATE_RELEASES_ROW",
    "UPDATE_SCHEDULE_ROW",
    "DesktopUpdateScheduler",
    "DiagnosticsPreferencesSettingsGroup",
    "ManualCheckFailure",
    "ScheduledCheckFailure",
    "UpdateCheckCancellation",
    "UpdateCheckSettingsGroup",
    "schedule_text",
]

"""Present named Settings profiles without reading the database on the GUI thread."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QThread, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from beatneat.application.named_settings_profiles import (
    NamedProfileLoadPreview,
    NamedProfileRepository,
    NamedProfilesReport,
    NamedSettingsProfile,
    NamedSettingsProfiles,
    differing_settings,
)
from beatneat.application.settings_profile import SettingsProfileError
from beatneat.config import UserSettings
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import MaintenanceWorker
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.messages_pages import PROFILE_MIRROR
from beatneat.ui.naming_errors import profile_naming_error
from beatneat.ui.settings_marks import NAMED_PROFILE_CHANGE, PendingChange
from beatneat.ui.window_controller import WindowController

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.ui.main_window import MainWindow

type _Baseline = tuple[NamedSettingsProfile, UserSettings]


@dataclass(frozen=True, slots=True)
class _Reply:
    value: object | None = None
    refusal: str = ""


@dataclass(frozen=True, slots=True)
class _Selection:
    preview: NamedProfileLoadPreview
    baseline: _Baseline


class SavedProfilesDialog(QDialog):
    """Choose a stored profile, compare it, or put its settings in the draft."""

    def __init__(self, controller: NamedProfilesController) -> None:
        super().__init__(controller.window)
        self.setObjectName("settingsSavedProfilesDialog")
        self.setWindowTitle("Saved profiles")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(650, 550)
        self._controller = controller
        self._busy = False
        self._writable = True
        layout = QVBoxLayout(self)
        self.profiles = QListWidget()
        self.profiles.setAccessibleName("Saved profiles")
        self.profiles.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.profiles, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Profile status")
        layout.addWidget(self.status)
        self.changes = QListWidget()
        self.changes.setAccessibleName("Settings changed from the profile")
        self.changes.hide()
        layout.addWidget(self.changes, 1)

        actions = QHBoxLayout()
        self.save_button = QPushButton("Save as a new profile…")
        self.save_button.clicked.connect(controller.save_snapshot)
        actions.addWidget(self.save_button)
        actions.addStretch(1)
        self.compare_button = QPushButton("Compare")
        self.compare_button.clicked.connect(lambda: self._compare(load=False))
        actions.addWidget(self.compare_button)
        self.load_button = QPushButton("Load to draft")
        self.load_button.setProperty("kind", "primary")
        self.load_button.clicked.connect(lambda: self._compare(load=True))
        actions.addWidget(self.load_button)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.set_busy(False)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        has_selection = self.profiles.currentItem() is not None and not busy
        self.profiles.setEnabled(not busy)
        self.compare_button.setEnabled(has_selection)
        self.load_button.setEnabled(has_selection and self._writable)
        self.save_button.setEnabled(not busy and self._writable)

    def show_profiles(self, report: NamedProfilesReport) -> None:
        selected = self.profiles.currentItem()
        name = selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None
        self.profiles.clear()
        for profile in report.profiles:
            current = report.active == profile
            item = QListWidgetItem(
                f"{profile.name} · {profile.created_at.date():%Y-%m-%d}"
                + (" · Loaded" if current else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, profile.name)
            self.profiles.addItem(item)
            if profile.name == name or (name is None and current):
                self.profiles.setCurrentItem(item)
        if self.profiles.currentItem() is None and self.profiles.count():
            self.profiles.setCurrentRow(0)
        self.status.setText(
            f"{report.active.name} is loaded. {len(report.changed_from_profile):,} differ."
            if report.active is not None
            else "Choose a saved profile to compare or load into the draft."
            if report.profiles
            else "Save your current settings to create your first profile."
        )
        self.set_busy(False)

    def show_comparison(self, name: str, current: UserSettings, baseline: UserSettings) -> None:
        tracker = self._controller.window.settings_change_tracker
        fields = differing_settings(current, baseline)
        self.changes.clear()
        for field in fields:
            reference = SETTINGS_BY_FIELD[field]
            current_value = (
                ("Set" if getattr(current, field) else "Not set")
                if field.endswith("_credential_ref")
                else tracker.value_text(field, getattr(current, field))
            )
            profile_value = (
                ("Set" if getattr(baseline, field) else "Not set")
                if field.endswith("_credential_ref")
                else tracker.value_text(field, getattr(baseline, field))
            )
            self.changes.addItem(f"{reference.topic} · {current_value} → {profile_value}")
        self.status.setText(
            f"{len(fields):,} settings differ from {name}." if fields else f"Matches {name}."
        )
        self.changes.setVisible(bool(fields))
        self.set_busy(False)

    def _selection_changed(self) -> None:
        self.changes.hide()
        self.set_busy(self._busy)

    def _compare(self, *, load: bool) -> None:
        item = self.profiles.currentItem()
        if item is not None:
            self._controller.compare(item.data(Qt.ItemDataRole.UserRole), load=load)


class NamedProfilesController(WindowController):
    """Own the transient profile selection and the database requests for its dialog."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._service = NamedSettingsProfiles(window._session_factory)
        self._dialog: SavedProfilesDialog | None = None
        self._request_thread: QThread | None = None
        self._request_worker: MaintenanceWorker | None = None
        self._completion: Callable[[object | None], None] | None = None
        self._reply: _Reply | None = None
        self._dialog_epoch = 0
        self._refresh_dialog = False
        self._loaded = False
        self._closed = False
        self._committed: _Baseline | None = None
        self._draft: _Baseline | None = None
        self._draft_changed = False

    @property
    def window(self) -> MainWindow:
        return self._window

    @property
    def chosen(self) -> _Baseline | None:
        return self._draft if self._draft_changed else self._committed

    def draft_change(self) -> PendingChange | None:
        if not self._draft_changed:
            return None
        prior = self._committed[0].name if self._committed is not None else "Starting profile"
        choice = self._draft[0].name if self._draft is not None else "Starting profile"
        if prior == choice:
            return None
        return PendingChange(NAMED_PROFILE_CHANGE, "Loaded profile", prior, choice)

    def use_starting_profile(self) -> None:
        self._draft = None
        self._draft_changed = True

    def discard(self) -> None:
        self._draft = None
        self._draft_changed = False

    def persist_selection(self, session: Session) -> None:
        if self._draft_changed:
            NamedProfileRepository(session).set_active(
                self._draft[0].name if self._draft is not None else None
            )

    def saved_selection(self) -> None:
        self._committed = self.chosen
        self.discard()

    def load_baseline(self) -> None:
        if self._loaded or self._closed or self._request_thread is not None:
            return
        self._run(self._service.baseline, self._set_committed)

    def _set_committed(self, baseline: object | None) -> None:
        if (
            isinstance(baseline, tuple)
            and len(baseline) == 2
            and isinstance(baseline[0], NamedSettingsProfile)
            and isinstance(baseline[1], UserSettings)
        ):
            self._committed = (baseline[0], baseline[1])
        else:
            self._committed = None
        self._loaded = True
        self._window.settings_change_tracker.refresh()
        if self._dialog is not None and self._dialog.isVisible():
            self._reload()

    def open(self) -> None:
        if self._dialog is None:
            self._dialog = SavedProfilesDialog(self)
            self._dialog.finished.connect(self._closed_dialog)
        dialog = self._dialog
        if dialog.isVisible():
            dialog.raise_()
            return
        self._dialog_epoch += 1
        dialog._writable = not self._window._safe_mode
        dialog.set_busy(True)
        dialog.status.setText("Reading saved profiles…")
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if self._request_thread is None:
            self._reload()
        else:
            self._refresh_dialog = True

    @Slot()
    def _closed_dialog(self) -> None:
        self._dialog_epoch += 1
        self._refresh_dialog = False

    def _reload(self) -> None:
        dialog = self._dialog
        if dialog is None or not dialog.isVisible():
            return
        self._run(self._service.report, self._show_report)

    def _show_report(self, value: object | None) -> None:
        dialog = self._dialog
        if dialog is not None and dialog.isVisible() and isinstance(value, NamedProfilesReport):
            dialog.show_profiles(value)

    @Slot()
    def save_snapshot(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        current = self._window.settings_form._settings_for_profile_change()
        if current is None:
            dialog.status.setText("Fix the highlighted setting first.")
            return
        name, accepted = QInputDialog.getText(dialog, "Save settings profile", "Profile name")
        if accepted:
            self._run(lambda: self._service.save(name, current), lambda _result: self._reload())

    def compare(self, name: str, *, load: bool) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        epoch = self._dialog_epoch
        current = self._window.settings_form._settings_for_profile_change()
        if current is None:
            dialog.status.setText("Fix the highlighted setting first.")
            return

        def read() -> _Selection:
            baseline = self._service.baseline(name)
            if baseline is None:
                raise SettingsProfileError("That saved profile could not be found.")
            return _Selection(self._service.preview_load(name, current=current), baseline)

        def ready(value: object | None) -> None:
            if (
                epoch != self._dialog_epoch
                or not dialog.isVisible()
                or not isinstance(value, _Selection)
            ):
                return
            if load:
                self._draft = value.baseline
                self._draft_changed = True
                self._window.settings_form._set_settings_controls(value.preview.settings)
                self._window.settings_change_tracker.refresh()
                if value.preview.warnings:
                    self._window.settings_form.set_settings_save_status(
                        " ".join(value.preview.warnings), tone="neutral"
                    )
                dialog.accept()
            else:
                dialog.show_comparison(value.preview.profile.name, current, value.baseline[1])
                if value.baseline[1].lastfm_enabled and not current.lastfm_enabled:
                    dialog.status.setText(
                        dialog.status.text()
                        + " Loading this profile will leave Last.fm covers off."
                    )
                if value.preview.musicbrainz_left_off:
                    dialog.status.setText(dialog.status.text() + " " + PROFILE_MIRROR())

        self._run(read, ready)

    def _run(self, action: Callable[[], object], on_done: Callable[[object | None], None]) -> None:
        if self._closed or self._request_thread is not None:
            return
        if self._dialog is not None and self._dialog.isVisible():
            self._dialog.set_busy(True)

        def work() -> _Reply:
            try:
                return _Reply(action())
            except SettingsProfileError as exc:
                return _Reply(refusal=str(exc))
            except WriterLeaseUnavailableError:
                return _Reply(refusal="Another process is writing the database.")

        thread = QThread(self)
        worker = MaintenanceWorker(work)
        worker.moveToThread(thread)
        self._request_thread = thread
        self._request_worker = worker
        self._completion = on_done
        worker.finished.connect(self._remember_reply)
        worker.failed.connect(self._remember_failure)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._finish_request)
        self._reply = None
        thread_lifetime.start_worker(thread, worker)

    @Slot(object)
    def _remember_reply(self, reply: object) -> None:
        if isinstance(reply, _Reply):
            self._reply = reply

    @Slot(str)
    def _remember_failure(self, _name: str) -> None:
        self._reply = _Reply(refusal="The profile could not be read or saved.")

    @Slot()
    def _finish_request(self) -> None:
        thread, self._request_thread = self._request_thread, None
        worker, self._request_worker = self._request_worker, None
        if thread is not None:
            thread_lifetime.release_worker(thread, worker)
            thread.deleteLater()
        callback, self._completion = self._completion, None
        reply = self._reply
        if self._closed:
            return
        dialog = self._dialog
        if dialog is not None and dialog.isVisible():
            dialog.set_busy(False)
        if reply is not None and reply.refusal:
            if dialog is not None and dialog.isVisible():
                dialog.status.setText(profile_naming_error(reply.refusal))
        elif callback is not None:
            callback(reply.value if reply is not None else None)
        if self._refresh_dialog:
            self._refresh_dialog = False
            if self._request_thread is None:
                self._reload()

    def shutdown(self) -> None:
        self._closed = True
        self._completion = None
        if self._request_thread is not None:
            self._request_thread.quit()
            thread_lifetime.release_worker(self._request_thread, self._request_worker)

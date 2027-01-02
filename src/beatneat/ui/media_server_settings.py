"""Settings rows for the optional Jellyfin, Emby, Navidrome, Lidarr, JRiver Media Center and
Kodi connections (JRiver and Kodi since 0.8.63; their own controls are in
``ui/jriver_settings.py`` and ``ui/kodi_settings.py``)."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event
from typing import Any

from pydantic import ValidationError
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.media_server_settings import (
    JRiverConnection,
    KodiConnection,
    MediaServerConnection,
    MediaServerPathMapping,
    NavidromeConnection,
    NavidromePathMapping,
    NetworkPathMapping,
    TrustedCertificate,
    trusted_certificate_for,
)
from beatneat.application.mka_names import SKIPPING_SERVERS
from beatneat.application.mka_names import settings_note as matroska_settings_note
from beatneat.config import UserSettings
from beatneat.providers.credentials import (
    CredentialStorageError,
    delete_keyring_secret,
    store_keyring_secret,
)
from beatneat.providers.media_server_http import (
    MediaServerKind,
    media_server_credential_reference,
)
from beatneat.providers.media_server_jriver import encode_jriver_credential
from beatneat.providers.media_server_navidrome import valid_navidrome_api_key
from beatneat.ui import messages_tools_plex as notes
from beatneat.ui.jriver_settings import JRiverControls, approved_certificate
from beatneat.ui.kodi_settings import KodiControls, KodiDevicesRow
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.settings_credentials import (
    CHANGE_CREDENTIAL,
    CredentialStatusLabel,
    mark_key_control,
    set_key_control_enabled,
)
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.wrapping_check_box import WrappingCheckBox

type _Connection = MediaServerConnection | NavidromeConnection | JRiverConnection | KodiConnection
type _Mapping = MediaServerPathMapping | NavidromePathMapping | NetworkPathMapping
type _MappingValues = dict[str, str | int]

_SERVERS: dict[MediaServerKind, str] = {
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "navidrome": "Navidrome",
    "lidarr": "Lidarr",
    "jriver": "JRiver Media Center",
}
# 0.8.63: the address each server's row suggests (JRiver's default port on this computer).
_PLACEHOLDERS: dict[MediaServerKind, str] = {
    "navidrome": "Server URL, such as http://192.168.1.20:4533",
    "jriver": "http://127.0.0.1:52199",
    # Kodi usually runs on another device; its web server's default port.
    "kodi": "http://<device>:8080",
}
_USERS: dict[MediaServerKind, str] = {
    "navidrome": "Navidrome administrator username",
    "kodi": "Web-server user",
}


def _mapping_values(mapping: _Mapping) -> _MappingValues:
    if isinstance(mapping, NavidromePathMapping):
        return {
            "local_root": str(mapping.local_root),
            "library_id": mapping.library_id,
            "server_folder": mapping.server_folder,
        }
    return {"local_root": str(mapping.local_root), "server_root": str(mapping.server_root)}


def _status(name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.hide()
    return label


def _show_status(label: QLabel, message: str) -> None:
    label.setText(message)
    label.setVisible(bool(message))


def _button(label: str, accessible_name: str, object_name: str) -> QPushButton:
    button = QPushButton(label)
    button.setAccessibleName(accessible_name)
    button.setObjectName(object_name)
    button.setMinimumHeight(24)
    return button


class _FolderMappingsDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        name: str,
        navidrome: bool,
        values: Sequence[_MappingValues],
        *,
        server: str,
        network: bool = False,
        addresses: bool = False,
    ) -> None:
        super().__init__(parent)
        self._network = network
        # 0.8.63: Kodi names files by smb:// or nfs:// address too; JRiver never does.
        self._addresses = addresses
        self.setWindowTitle(f"{name} folders")
        self.resize(610, 320)
        self._navidrome = navidrome
        self._fields = (
            ("local_root", "library_id", "server_folder")
            if navidrome
            else ("local_root", "server_root")
        )
        headers = (
            ("BeatNeat folder", "Library ID", "Folder within library (optional)")
            if navidrome
            else ("BeatNeat folder", f"{name} folder")
        )
        self._values: list[_MappingValues] = []
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, len(headers))
        self.table.setObjectName("mediaServerFolderMappings")
        self.table.setAccessibleName(f"{name} folder mappings")
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        if navidrome:
            self.table.horizontalHeader().setSectionResizeMode(
                1, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for value in values:
            self._append(value)
        remember_table_layout(
            self.table,
            getattr(parent.window(), "_session_factory", None),
            f"{server}-folder-mappings",
        )
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        add = _button("Add folder", "Add a folder mapping", "mediaServerAddFolderMapping")
        remove = _button(
            "Remove selected", "Remove selected folder mappings", "mediaServerRemoveFolderMapping"
        )
        add.clicked.connect(self._add)
        remove.clicked.connect(self._remove)
        remove.setEnabled(False)
        self.table.itemSelectionChanged.connect(
            lambda: remove.setEnabled(bool(self.table.selectedItems()))
        )
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addStretch()
        layout.addLayout(actions)
        self.problem = _status("mediaServerFolderMappingProblem")
        self.problem.setAccessibleName("Folder mapping problem")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def values(self) -> list[_MappingValues]:
        return self._values

    def _append(self, value: _MappingValues) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, field in enumerate(self._fields):
            self.table.setItem(row, column, QTableWidgetItem(str(value.get(field, ""))))

    @Slot()
    def _add(self) -> None:
        self._append({})
        item = self.table.item(self.table.rowCount() - 1, 0)
        if item is not None:
            self.table.setCurrentItem(item)
            self.table.editItem(item)

    @Slot()
    def _remove(self) -> None:
        for row in sorted({item.row() for item in self.table.selectedItems()}, reverse=True):
            self.table.removeRow(row)

    @Slot()
    def _validate_and_accept(self) -> None:
        values = []
        model: type[_Mapping] = (
            NavidromePathMapping
            if self._navidrome
            else NetworkPathMapping
            if self._network
            else MediaServerPathMapping
        )
        for row in range(self.table.rowCount()):
            columns: dict[str, str | int] = {}
            for column, field in enumerate(self._fields):
                item = self.table.item(row, column)
                columns[field] = item.text() if item is not None else ""
            try:
                if self._navidrome:
                    columns["library_id"] = int(str(columns["library_id"]))
                mapping = model.model_validate(columns)
                if (
                    isinstance(mapping, NetworkPathMapping)
                    and mapping.network
                    and not self._addresses
                ):
                    raise ValueError(
                        "JRiver names files by drive or network path, never by an smb:// or "
                        "nfs:// address."
                    )
                values.append(_mapping_values(mapping))
            except ValueError as error:
                if isinstance(error, ValidationError):
                    detail = error.errors(include_input=False)[0]["msg"].removeprefix(
                        "Value error, "
                    )
                else:
                    detail = "Enter the positive number shown for the Navidrome library."
                _show_status(self.problem, f"Folder mapping {row + 1} needs attention. {detail}")
                self.table.setCurrentCell(row, 0)
                self.table.setFocus()
                return
        self._values = values
        self.accept()


class _ConnectionRow(QWidget):
    changed = Signal()
    # 0.8.63: whether a credential is stored for the typed address (JRiver's Test needs one).
    credential_available = Signal(bool)

    def __init__(
        self, server: MediaServerKind, name: str, can_store_credentials: Callable[[], bool]
    ) -> None:
        super().__init__()
        self.server = server
        self.name = name
        self._can_store_credentials = can_store_credentials
        self._reference: str | None = None
        self._mappings: list[_MappingValues] = []
        self.setObjectName(f"{server}MediaServerSettings")
        self.setAccessibleName(f"{name} connection")
        set_search_terms(self, name, f"{name} connection", f"{name} folders", f"{name} credential")
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
        navidrome = server == "navidrome"

        address = QHBoxLayout()
        self.enabled = WrappingCheckBox("Enabled")
        self.enabled.setObjectName(f"{server}MediaServerEnabled")
        self.enabled.setAccessibleName(f"Enable {name} integration")
        self.enabled.setMinimumHeight(24)
        self.url = QLineEdit()
        self.url.setObjectName(f"{server}MediaServerUrl")
        self.url.setAccessibleName(f"{name} server URL")
        self.url.setPlaceholderText(_PLACEHOLDERS.get(server, "Server URL"))
        self.url.setMinimumHeight(24)
        address.addWidget(self.enabled)
        self.rows.addLayout(address)
        detail_rows = self.rows
        if navidrome:
            details = QWidget()
            detail_rows = QVBoxLayout(details)
            detail_rows.setContentsMargins(0, 0, 0, 0)
            detail_rows.setSpacing(4)
            self.rows.addWidget(details)
            details.hide()
            self.enabled.toggled.connect(details.setVisible)
            self.enabled.toggled.connect(self._address_changed)
            detail_rows.addWidget(self.url)
        else:
            address.addWidget(self.url, 1)

        self.username: QLineEdit | None = None
        if server in _USERS:
            self.username = QLineEdit()
            self.username.setObjectName(f"{server}MediaServerUsername")
            self.username.setAccessibleName(f"{name} {_USERS[server].split(' ', 1)[-1]}")
            self.username.setPlaceholderText(_USERS[server])
            self.username.setMinimumHeight(24)
            self.username.textChanged.connect(lambda _text: self.changed.emit())
            detail_rows.addWidget(self.username)

        self.playlist_user: QLineEdit | None = None
        if server in {"jellyfin", "emby"}:
            from beatneat.ui.messages_playlist_additions import ADD_USER

            self.playlist_user = QLineEdit()
            self.playlist_user.setObjectName(f"{server}PlaylistUser")
            self.playlist_user.setAccessibleName(f"{name} {ADD_USER()}")
            self.playlist_user.setPlaceholderText(ADD_USER())
            self.playlist_user.setMinimumHeight(24)
            self.playlist_user.textChanged.connect(lambda _text: self.changed.emit())
            detail_rows.addWidget(self.playlist_user)

        self.cover_file: WrappingCheckBox | None = None
        if navidrome:
            self.cover_file = WrappingCheckBox("Save approved album covers as files")
            self.cover_file.setObjectName("navidromeSaveCoverFile")
            self.cover_file.setAccessibleName("Save approved album covers as Navidrome files")
            self.cover_file.setMinimumHeight(24)
            self.cover_file.setToolTip(
                "Include cover.jpg or cover.png in the mapped album's cover preview."
            )
            self.cover_file.toggled.connect(lambda _checked: self.changed.emit())
            detail_rows.addWidget(self.cover_file)
            instructions = QLabel(
                "Enter the address and an administrator's username. Create a player API key "
                "under Players & API keys in Navidrome, then choose Change… to store it. "
                "Without HTTPS the key travels readably, so that works in your home network only."
            )
            instructions.setTextFormat(Qt.TextFormat.PlainText)
            instructions.setWordWrap(True)
            instructions.setProperty("typeStyle", "caption")
            detail_rows.addWidget(instructions)

        self.credential_actions = actions = QHBoxLayout()
        actions.setSpacing(4)
        self.folders = _button("Folders…", f"Edit {name} folders", f"{server}MediaServerFolders")
        noun = {"jriver": "credentials", "kodi": "password"}.get(server, "key")
        self.credential_name = (
            {
                "jriver": "Media Network credentials",
                "kodi": "password",
                "navidrome": "player API key",
            }
        ).get(server, "API key")
        self.store = _button(
            CHANGE_CREDENTIAL,
            f"Store {name} {self.credential_name} securely",
            f"{server}MediaServerStoreCredential",
        )
        self.remove = _button(
            f"Remove {noun}…",
            f"Remove stored {name} {self.credential_name}",
            f"{server}MediaServerRemoveCredential",
        )
        self.store.setToolTip("The credential is stored only for this server address.")
        mark_key_control(self.store, self.remove)
        self.remove.setToolTip("Removes the credential stored for this server address.")
        for button in (self.folders, self.store, self.remove):
            actions.addWidget(button)
        actions.addStretch()
        detail_rows.addLayout(actions)
        self.status = CredentialStatusLabel(f"{server}MediaServerCredentialStatus", name)
        detail_rows.addWidget(self.status)
        # 0.8.62: a server that skips .webm and audio-only .mkv files points to the setting
        # that proposes their .mka names, while it is enabled (application/mka_names.py).
        self.matroska_note: QLabel | None = None
        if server in SKIPPING_SERVERS:
            self.matroska_note = _status(f"{server}MatroskaNamesNote")
            self.matroska_note.setAccessibleName(f"{name} and .webm or .mkv files")
            self.matroska_note.setText(matroska_settings_note(name))
            self.matroska_note.setProperty("typeStyle", "caption")
            detail_rows.addWidget(self.matroska_note)
            self.enabled.toggled.connect(self.matroska_note.setVisible)
        self.enabled.toggled.connect(lambda _checked: self.changed.emit())
        self.url.textChanged.connect(self._address_changed)
        self.folders.clicked.connect(self._edit_folders)
        self.store.clicked.connect(self._store_credential)
        self.remove.clicked.connect(self._remove_credential)
        self._address_changed()

    def credential_test_overrides(self, window: object) -> dict[str, object]:
        """The draft connection a key test uses: its address picks the stored credential, and
        the server counts as on only while it is on both here and in the saved settings."""

        saved = getattr(
            getattr(window, "_user_settings", None), f"media_server_{self.server}", None
        )
        try:
            enabled = self.enabled.isChecked() and bool(getattr(saved, "enabled", False))
            if self.username is None:
                connection: _Connection = MediaServerConnection(
                    enabled=enabled, url=self.url.text()
                )
            else:
                connection = NavidromeConnection(
                    enabled=enabled, url=self.url.text(), username=self.username.text()
                )
        except ValueError:
            raise ValueError("Enter a valid server address and username in Settings.") from None
        return {f"media_server_{self.server}": connection}

    def set_values(self, connection: _Connection) -> None:
        self._mappings = [_mapping_values(mapping) for mapping in connection.mappings]
        self.enabled.setChecked(connection.enabled)
        self.url.setText(connection.url)
        if self.playlist_user is not None and isinstance(connection, MediaServerConnection):
            self.playlist_user.setText(connection.playlist_user_id)
        if self.username is not None and isinstance(
            connection, NavidromeConnection | KodiConnection
        ):
            self.username.setText(connection.username)
        if self.cover_file is not None and isinstance(connection, NavidromeConnection):
            self.cover_file.setChecked(connection.save_cover_file)
        self._set_folder_count()
        self.changed.emit()

    def value(self) -> dict[str, object]:
        result: dict[str, object] = {
            "enabled": self.enabled.isChecked(),
            "url": self.url.text(),
            "mappings": self._mappings,
        }
        if self.playlist_user is not None:
            result["playlist_user_id"] = self.playlist_user.text().strip()
        if self.username is not None:
            result["username"] = self.username.text()
        if self.cover_file is not None:
            result["save_cover_file"] = self.cover_file.isChecked()
        return result

    @Slot()
    def _address_changed(self) -> None:
        try:
            reference: str | None = media_server_credential_reference(self.server, self.url.text())
        except ValueError:
            reference = None
        if reference != self._reference:
            self.status.set_available(False)
            self.credential_available.emit(False)
        self._reference = reference
        usable = reference is not None and self._credential_changes_allowed()
        set_key_control_enabled(self.store, usable)
        set_key_control_enabled(self.remove, usable)
        self.changed.emit()

    def show_credential_availability(self, availability: object) -> None:
        if (
            isinstance(availability, tuple)
            and len(availability) == 2
            and availability[0] == self._reference
        ):
            self.status.set_available(bool(availability[1]))
            self.credential_available.emit(bool(availability[1]))

    def _set_folder_count(self) -> None:
        count = len(self._mappings)
        self.folders.setText(f"Folders ({count})…" if count else "Folders…")

    @Slot()
    def _edit_folders(self) -> None:
        dialog = _FolderMappingsDialog(
            self,
            self.name,
            self.server == "navidrome",
            self._mappings,
            server=self.server,
            network=self.server in {"jriver", "kodi"},
            addresses=self.server == "kodi",
        )
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._mappings = dialog.values
                self._set_folder_count()
                self.changed.emit()
        finally:
            dialog.deleteLater()

    @Slot()
    def _store_credential(self) -> None:
        reference = self._reference
        if reference is None or not self._credential_changes_allowed():
            return
        username = ""
        if self.server == "jriver":
            username, accepted = QInputDialog.getText(
                self, "Store JRiver Media Network credentials", "Media Network user"
            )
            if not accepted or self._reference != reference:
                return
        secret, accepted = QInputDialog.getText(
            self,
            f"Store {self.name} {self.credential_name}",
            "Media Network password"
            if self.server == "jriver"
            else f"{self.name} {self.credential_name}",
            QLineEdit.EchoMode.Password,
        )
        if not accepted or self._reference != reference or not self._credential_changes_allowed():
            return
        if self.server == "navidrome":
            secret = secret.strip()
            if not valid_navidrome_api_key(secret):
                self.status.show_test("Use a player API key from Players & API keys in Navidrome.")
                return
        elif not secret.strip():
            self.status.show_detail("Enter a credential to store it for this address.")
            return
        try:
            if self.server == "jriver":
                secret = encode_jriver_credential(username, secret)
            store_keyring_secret(reference, secret)
        except (CredentialStorageError, ValueError):
            self.status.show_detail("The credential store could not save the credential.")
        else:
            self.status.credential_changed.emit()
            self.status.set_available(True, "The credential was saved for this address.")
            self.credential_available.emit(True)
            self.changed.emit()

    @Slot()
    def _remove_credential(self) -> None:
        reference = self._reference
        if reference is None or not self._credential_changes_allowed():
            return
        choice = show_notice(
            "question",
            self,
            f"Remove {self.name} {self.credential_name}",
            "Remove the credential stored for this server address?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if (
            choice != QMessageBox.StandardButton.Yes
            or self._reference != reference
            or not self._credential_changes_allowed()
        ):
            return
        try:
            delete_keyring_secret(reference)
        except (CredentialStorageError, ValueError):
            self.status.show_detail("The credential store could not remove the credential.")
        else:
            self.status.set_available(False)
            self.credential_available.emit(False)
            self.changed.emit()

    def _credential_changes_allowed(self) -> bool:
        return self._can_store_credentials() and (
            self.server != "navidrome" or self.enabled.isChecked()
        )

    def add_mapping(self, local_root: str, server_root: str) -> None:
        """0.8.63: a mapping the Test suggested and the user chose to use."""

        if not any(value.get("local_root") == local_root for value in self._mappings):
            self._mappings.append({"local_root": local_root, "server_root": server_root})
            self._set_folder_count()
            self.changed.emit()


@dataclass(frozen=True, slots=True)
class _Address:
    url: str


class _CertificateView:
    """An address and the certificate trusted for it, as ``certificate_document`` reads them."""

    def __init__(self, url: str, pinned: str | None) -> None:
        self.connection = _Address(url)
        self.pinned_sha256 = pinned


class _ShownFilter(QObject):
    """Reads a row's state each time its page shows it, in the next turn."""

    def __init__(self, row: QWidget, read: Callable[[], None]) -> None:
        super().__init__(row)
        self._read = read
        row.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and not event.spontaneous():
            QTimer.singleShot(0, self, self._read)
        return super().eventFilter(watched, event)


class MediaServerSettingsGroup:
    def __init__(
        self,
        settings: UserSettings,
        *,
        can_store_credentials: Callable[[], bool],
        mark_changed: Callable[[], None],
        saved_lidarr: Callable[[], MediaServerConnection],
        check_lidarr: Callable[[], Callable[[], dict[str, Any]]],
        ui_service: Callable[[], Any] | None = None,
        saved_jriver: Callable[[], JRiverConnection] | None = None,
        saved_kodi: Callable[[], Sequence[KodiConnection]] | None = None,
    ) -> None:
        self._rows = {
            server: _ConnectionRow(server, name, can_store_credentials)
            for server, name in _SERVERS.items()
        }
        jriver = self._rows["jriver"]
        self.jriver = JRiverControls(
            jriver,
            service=ui_service,
            saved_connection=saved_jriver or (lambda: settings.media_server_jriver),
            pending_connection=self._pending_jriver,
            add_mapping=jriver.add_mapping,
        )
        jriver.credential_available.connect(self.jriver.set_credential_available)
        jriver.changed.connect(self.jriver.discard)
        # 0.8.63: Kodi's devices share one connection row, edited one device at a time.
        self.kodi_devices = KodiDevicesRow(_ConnectionRow("kodi", "Kodi", can_store_credentials))
        self.kodi = KodiControls(
            self.kodi_devices,
            service=ui_service,
            saved_devices=saved_kodi or (lambda: settings.media_server_kodi),
            trust=self.jriver.certificates.trust,
        )
        self.set_values(settings)
        for row in self._rows.values():
            row.changed.connect(mark_changed)
        self.jriver.changed.connect(mark_changed)
        self.kodi_devices.changed.connect(mark_changed)
        self.kodi.changed.connect(mark_changed)

        lidarr = self._rows["lidarr"]
        self._saved_lidarr = saved_lidarr
        self._check_lidarr = check_lidarr
        self._runner = TaskRunner(lidarr)
        self._check = _button("Check Lidarr", "Check Lidarr tag settings", "checkLidarrTagSettings")
        self._check.setToolTip("Check the saved Lidarr connection for overlapping tag writes.")
        self._check_status = _status("lidarrTagSettingsStatus")
        self._runner.time_label(self._check_status)
        self._check_status.setAccessibleName("Lidarr tag check status")
        lidarr.rows.addWidget(self._check, 0, Qt.AlignmentFlag.AlignLeft)
        lidarr.rows.addWidget(self._check_status)
        lidarr.changed.connect(self._discard_lidarr_check)
        self._check.clicked.connect(self._start_lidarr_check)
        self._runner.busy_changed.connect(lambda busy: self._check.setEnabled(not busy))
        self._runner.succeeded.connect(self._show_lidarr_check)
        self._runner.failed.connect(
            lambda _phase, _message: _show_status(self._check_status, "The Lidarr check failed.")
        )

        self._ui_service = ui_service
        navidrome = self._rows["navidrome"]
        self._navidrome_runner = TaskRunner(navidrome)
        self._navidrome_status = _status("navidromeScanStatus")
        self._navidrome_runner.time_label(self._navidrome_status)
        self._navidrome_status.setAccessibleName("What Navidrome hasn't read yet")
        self._scan_stop = Event()
        self._scan_clock = QTimer(navidrome)
        self._scan_clock.setInterval(500)
        self._scan_clock.timeout.connect(self._scan_elapsed)
        self._navidrome_runner.progress.connect(self._scan_progress)
        self._navidrome_scan = _button(
            notes.NAVIDROME_SCAN(), "Scan now in Navidrome", "navidromeScanNow"
        )
        self._navidrome_scan.setToolTip(
            "Navidrome reads what changed. BeatNeat asks for this by itself after each change."
        )
        self._navidrome_scan.setEnabled(ui_service is not None)
        self._navidrome_scan.setVisible(navidrome.enabled.isChecked())
        navidrome.enabled.toggled.connect(self._navidrome_scan.setVisible)
        navidrome.rows.addWidget(self._navidrome_scan, 0, Qt.AlignmentFlag.AlignLeft)
        navidrome.rows.addWidget(self._navidrome_status)
        self._navidrome_scan.clicked.connect(self._start_navidrome_scan)
        self._navidrome_runner.succeeded.connect(self._navidrome_finished)
        self._navidrome_runner.failed.connect(
            lambda _phase, message: _show_status(self._navidrome_status, message)
        )
        self._navidrome_runner.busy_changed.connect(self._scan_busy)
        navidrome.changed.connect(self._scan_stop.set)
        navidrome.destroyed.connect(self._scan_stop.set)
        navidrome.changed.connect(self._navidrome_runner.discard)
        # Only a certificate this computer doesn't trust needs this button.
        self._navidrome_certificate = _button(
            "Show certificate…", "Show Navidrome's certificate", "navidromeShowCertificate"
        )
        self._navidrome_certificate.hide()
        navidrome.credential_actions.insertWidget(
            navidrome.credential_actions.count() - 1, self._navidrome_certificate
        )
        self._navidrome_certificate.clicked.connect(self._read_navidrome_certificate)
        navidrome.url.textChanged.connect(self._navidrome_certificate.hide)
        self._navidrome_watch = _ShownFilter(navidrome, self.read_navidrome)

    def read_navidrome(self) -> None:
        """What Navidrome hasn't read yet, when the page shows its row. No network."""

        service = self._ui_service
        if service is None or not self._rows["navidrome"].enabled.isChecked():
            return
        self._navidrome_runner.start(
            "waiting", lambda _progress: service().media_servers_waiting()["servers"]
        )

    def _start_navidrome_scan(self) -> None:
        service = self._ui_service
        if service is None:
            return
        if self._navidrome_runner.busy:
            self._scan_stop.set()
            self._scan_clock.stop()
            self._navidrome_scan.setEnabled(False)
            _show_status(self._navidrome_status, notes.NAVIDROME_STOPPED())
            return
        self._scan_started = time.monotonic()
        self._last_answer = notes.NAVIDROME_NONE()
        stop = self._scan_stop
        stop.clear()
        self._scan_clock.start()
        self._scan_elapsed()

        def follow(progress: Progress) -> object:
            api = service()
            run = api.submit_operation_run("media_servers.navidrome.scan", {}, transport="desktop")
            run_id = run.get("run_id")
            if not run_id:
                return run
            while True:
                if stop.is_set():
                    api.cancel_operation_run(run_id)
                    return {"status": "stopped"}
                run = api.get_operation_run(run_id)
                if run.get("status") not in {
                    "running",
                    "queued",
                    "starting",
                    "submitted",
                    "cancelling",
                }:
                    return run.get("result") or run.get("error") or run
                message = (run.get("progress") or {}).get("message")
                if message:
                    progress(0, 1, str(message))
                stop.wait(0.5)

        self._navidrome_runner.start("scan", follow)

    def _scan_elapsed(self) -> None:
        _show_status(
            self._navidrome_status,
            notes.NAVIDROME_WAIT(
                seconds=int(time.monotonic() - self._scan_started), answer=self._last_answer
            ),
        )

    def _scan_progress(self, phase: str, _done: int, _total: int, answer: str) -> None:
        if phase == "scan" and not self._scan_stop.is_set():
            self._last_answer = answer
            self._scan_elapsed()

    def _scan_busy(self, busy: bool) -> None:
        waiting = busy and self._scan_clock.isActive()
        if not busy:
            self._scan_clock.stop()
        label = notes.NAVIDROME_STOP() if waiting else notes.NAVIDROME_SCAN()
        self._navidrome_scan.setText(label)
        self._navidrome_scan.setAccessibleName(label)
        self._navidrome_scan.setEnabled((waiting or not busy) and self._ui_service is not None)

    @Slot(bool)
    def navidrome_tested(self, certificate_problem: bool) -> None:
        self._navidrome_certificate.setVisible(certificate_problem)

    def _read_navidrome_certificate(self) -> None:
        address = self._rows["navidrome"].url.text()
        trusted = trusted_certificate_for(
            [TrustedCertificate.model_validate(v) for v in self.jriver.certificates.values()],
            "navidrome",
            address,
        )
        view = _CertificateView(address, None if trusted is None else trusted.sha256)

        def read(_progress: object) -> object:
            from beatneat.application.jriver_library import certificate_document

            return {"address": address, **(certificate_document(view, datetime.now(UTC)) or {})}

        _show_status(self._navidrome_status, "Reading the certificate…")
        self._navidrome_runner.start("certificate", read)

    def _show_navidrome_certificate(self, document: Mapping[str, Any]) -> str:
        """Ask once about this exact certificate. What the row says afterwards."""

        if not document.get("fingerprint"):
            return "Navidrome's certificate could not be read. Check the address."
        names = ", ".join(str(name) for name in document.get("names") or ()) or "none"
        box = show_notice("box", self._rows["navidrome"])
        box.setObjectName("navidromeCertificate")
        box.setWindowTitle("Navidrome's certificate")
        box.setText(
            "Trust exactly this certificate for Navidrome? Compare the fingerprint with the one "
            "on your server."
            if document.get("can_trust")
            else "This certificate can't be trusted: it isn't valid now."
        )
        other = (
            "\nIt was issued for another name than the address. Trusting it accepts that name."
            if document.get("host_name_matches") is False
            else ""
        )
        box.setInformativeText(
            f"SHA-256 fingerprint: {document['fingerprint']}\n"
            f"Issued for: {names}\n"
            f"Valid from {document.get('not_before')} to {document.get('not_after')}{other}"
        )
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        trust = (
            box.addButton("Trust this certificate", QMessageBox.ButtonRole.AcceptRole)
            if document.get("can_trust")
            else None
        )
        close = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(close)
        try:
            box.exec()
            chosen = trust is not None and box.clickedButton() is trust
        finally:
            box.deleteLater()
        if not chosen:
            return ""
        try:
            trusted = approved_certificate("navidrome", str(document["address"]), document)
        except ValueError:
            return "That certificate could not be trusted."
        self.jriver.certificates.trust(trusted)
        self._navidrome_certificate.hide()
        return "Certificate trusted. Save the settings, then check the connection again."

    def _navidrome_finished(self, phase: str, result: object) -> None:
        document = result if isinstance(result, Mapping) else {}
        if phase == "certificate":
            message = self._show_navidrome_certificate(document)
        elif phase == "scan":
            message = (
                notes.NAVIDROME_CONFIRMED()
                if document.get("status") == "proven"
                else notes.NAVIDROME_STOPPED()
                if document.get("status") == "stopped"
                else notes.NAVIDROME_TIMEOUT()
                if document.get("accepted")
                else str(document.get("message") or notes.NAVIDROME_UNKNOWN())
            )
        else:
            state = document.get("navidrome")
            message = str(state.get("message") or "") if isinstance(state, Mapping) else ""
            # The setup lines above already say what is missing.
            if isinstance(state, Mapping) and state.get("status") == "not_configured":
                message = ""
        _show_status(self._navidrome_status, message)

    def add_rows(self, form: QFormLayout) -> None:
        for server, row in self._rows.items():
            form.addRow(_SERVERS[server], row)
        form.addRow("Kodi", self.kodi_devices)
        # 0.8.63: the trusted certificate and JRiver's and Kodi's behaviour rows (used when the
        # program is on).
        form.addRow("Trusted certificate", self.jriver.certificates)
        form.addRow("JRiver: Update mode", self.jriver.update_mode)
        form.addRow("JRiver: Moved and renamed files", self.jriver.moved_files)
        # 0.8.64 (JRiver phase 2).
        form.addRow("JRiver: History to carry", self.jriver.history_to_carry)
        form.addRow("JRiver: My own fields", self.jriver.own_fields)
        form.addRow("JRiver: Old entries of removed copies", self.jriver.old_entries)
        form.addRow("Keep a copy of ratings and plays", self.jriver.history_copy)
        form.addRow("Request pace", self.jriver.pace)
        for label, widget in self.kodi.rows():
            form.addRow(label, widget)

    def _pending_jriver(self) -> JRiverConnection | None:
        try:
            return JRiverConnection.model_validate(self._rows["jriver"].value())
        except ValidationError:
            return None

    def credential_test_rows(self) -> tuple[_ConnectionRow, ...]:
        return tuple(self._rows.values())

    def show_credential_availability(self, availability: Mapping[str, object]) -> None:
        for server, row in self._rows.items():
            row.show_credential_availability(availability.get(server))
        self.kodi_devices.show_credential_availability(availability)

    def set_values(self, settings: UserSettings) -> None:
        self._rows["jellyfin"].set_values(settings.media_server_jellyfin)
        self._rows["emby"].set_values(settings.media_server_emby)
        self._rows["navidrome"].set_values(settings.media_server_navidrome)
        self._rows["lidarr"].set_values(settings.media_server_lidarr)
        self._rows["jriver"].set_values(settings.media_server_jriver)
        self.jriver.set_values(settings)
        self.kodi_devices.set_values(settings.media_server_kodi)
        self.kodi.set_values(settings)

    def values(self) -> dict[str, Any]:
        return {
            **{f"media_server_{server}": row.value() for server, row in self._rows.items()},
            **self.jriver.values(),
            "media_server_kodi": self.kodi_devices.value(),
            **self.kodi.values(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            **{f"media_server_{server}": row for server, row in self._rows.items()},
            **self.jriver.field_widgets(),
            "media_server_kodi": self.kodi_devices,
            **self.kodi.field_widgets(),
        }

    def _discard_lidarr_check(self) -> None:
        self._runner.discard()
        _show_status(self._check_status, "")

    def _start_lidarr_check(self) -> None:
        try:
            pending = MediaServerConnection.model_validate(self._rows["lidarr"].value())
        except ValidationError:
            _show_status(self._check_status, "Save a valid Lidarr connection before checking it.")
            return
        if pending != self._saved_lidarr():
            _show_status(
                self._check_status, "Save the Lidarr settings before checking the connection."
            )
            return

        try:
            check = self._check_lidarr()
        except RuntimeError:
            _show_status(self._check_status, "The Lidarr check could not start.")
            return
        if self._runner.start("lidarr", lambda _progress: check()):
            _show_status(self._check_status, "Checking Lidarr…")

    def _show_lidarr_check(self, _phase: str, result: object) -> None:
        message = result.get("message") if isinstance(result, dict) else None
        _show_status(
            self._check_status, message if isinstance(message, str) else "The Lidarr check failed."
        )

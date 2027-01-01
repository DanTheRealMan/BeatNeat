"""Settings > Plex and media servers > Other media servers: the Kodi rows (0.8.63).

Kodi usually runs on a TV box, and a home can have several. The **Kodi** row lists the devices
(Device, Add device…, Remove device…) and edits the chosen one with the same connection
controls as the other servers (Enabled, its web server's address, the web-server user, the
password's Change… and Remove…, Folders…, which take paths or smb:// and nfs:// addresses).
What only Kodi has in phase 1:

* **Test** (enabled once a password is stored): the address, the version and its tested range,
  the web-server user, a suggested folder mapping (Use this mapping) and, for an HTTPS address,
  the certificate's fingerprint, subject, dates and names with **Trust this certificate**;
* **Check Kodi**: a long job submitted as an operation run, so Activity shows its progress, time
  left and its Pause, Continue and Cancel;
* **Send waiting changes…**: the exact preview of what waits for every program, then Send;
* Kodi's behaviour rows. Kodi's Clean and a folder's cover refresh are in Tools > Media servers.

0.8.64 (phase 2): **Kodi: Playlist folder** (with Browse…) belongs to the chosen device, like its
Folders. Its playlist files are then edited by the writes that edit the library's playlist
files, behind their own amber confirmations; the row's "Changes files" chip says so.

A change to Kodi's library alone uses the normal button style: amber is kept for controls that
change files. Every control is keyboard-operable, named for screen readers and at least 24 px.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.application.kodi_follow_up import history_from_values, stars_label
from beatneat.application.media_server_settings import (
    KODI_MAX_DEVICES,
    KodiConnection,
    TrustedCertificate,
)
from beatneat.ui import review_messages as words
from beatneat.ui.closing import accepted, window_closing
from beatneat.ui.job_choices import ask_cancel, cancel_question
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_server_service import submit_run

_UPDATE_MODES = (("On request", "on_request"), ("With each Apply", "with_apply"))
_CARRY = (("Carry them to the new song", "carry"), ("Off", "off"))
_RATING_FIELDS = (("User rating", "userrating"), ("Rating", "rating"))
_CLEAN = (("On request", "on_request"), ("Never", "never"))
_ON_OFF = (("On", True), ("Off", False))
_REASONS = {
    "unmapped": "The file is outside this Kodi device's folders.",
    "removed": "Removed files are reported; Kodi's Clean in Tools removes their songs.",
    "old_song_stays": "The old song stays in Kodi until a Clean in Tools removes it.",
    "no_history": "Kodi has no song for the old file and the copy of ratings and plays has none.",
    "carry_off": "Kodi: Ratings and plays after a rename is Off.",
    "shared": "This device shares its library: the change goes through the first device.",
    # 0.8.64 (phase 2): removed duplicate copies and their restores.
    "copy_song_scanned": (
        "The scan that lists the kept copy drops the removed copy's song too; its history is "
        "journaled here first."
    ),
    "copy_song_stays": (
        "The removed copy's song stays in Kodi until Clean the library in Tools removes it: "
        "Kodi's remote control can't remove one song."
    ),
    "copy_back": "The removed copy is back on disk, so nothing is carried.",
    "copy_carry_off": "Duplicate copies: user data is Off, so nothing is carried.",
    "carried_already": "This removal's ratings and plays went to the kept copy already.",
    "kept_unmapped": "The kept copy is outside this Kodi device's folders.",
    "kept_gone": "Kodi no longer lists the kept copy, so nothing is given back.",
    "not_given_back": "Nothing is given back:",
    # 0.8.64: Kodi keeps one song for two files with the same tags (album, disc, track, title).
    "same_song": (
        "Kodi keeps one song for both files (the same tags), and its history stays on it, so "
        "nothing is carried."
    ),
    "same_song_restored": (
        "Kodi keeps one song for both files; BeatNeat doesn't scan the restored copy, so the "
        "song and its history stay with the kept copy (a scan would move it and clear it). "
        "Nothing is given back."
    ),
}


def _given_back_words(values: object, field: str) -> str:
    """A give-back line's values (as Kodi holds them) in plain words."""

    if not isinstance(values, Mapping):
        return ""
    return history_words(history_from_values(values, field))


def _button(label: str, accessible: str, name: str) -> QPushButton:
    button = QPushButton(label)
    button.setAccessibleName(accessible)
    button.setObjectName(name)
    button.setMinimumHeight(24)
    return button


def _show(label: QLabel, text: str) -> None:
    label.setText(text)
    label.setVisible(bool(text))


def _combo(name: str, accessible: str, choices: Sequence[tuple[str, object]]) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(name)
    combo.setAccessibleName(accessible)
    combo.setMinimumHeight(24)
    for text, value in choices:
        combo.addItem(text, value)
    return combo


def _select(combo: QComboBox, value: object) -> None:
    combo.setCurrentIndex(max(0, combo.findData(value)))


def history_words(value: object) -> str:
    if not isinstance(value, Mapping):
        return ""
    plays = int(value.get("plays") or 0)
    last = str(value.get("last_played") or "") or "never"
    return f"rating {stars_label(value.get('rating'))}, {plays:,} plays, last played {last}"


def line_text(line: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """One preview line in plain words: the file, what changes, its value now and new value."""

    action = line.get("action")
    file = str(line.get("file") or line.get("folder") or "")
    server = line.get("server")
    if server == "jriver":
        from beatneat.ui.jriver_settings import line_text as jriver_line

        return jriver_line(line)
    if action == "scan":
        role = line.get("role")
        # 0.8.64 (T1018): the scan of the folder above is previewed and goes only when needed.
        words = {
            "new": "Scan again",
            "parent": "Scan only if Kodi skips the scan of the folder in it",
        }.get(str(role), "Scan the old folder")
        return file, "Folder", "", words
    if action == "carry":
        now = line.get("now")
        # 0.8.64 (phase 2): a removed duplicate copy's history goes to the kept copy.
        copy = bool(line.get("removed_copy"))
        unlisted = "Kept copy, not in Kodi yet" if copy else "New song, not scanned yet"
        return (
            file,
            "A removed copy's rating, plays and last played"
            if copy
            else "Rating, plays and last played",
            unlisted if now is None else history_words(now),
            history_words(line.get("new")),
        )
    if action == "cover":
        count = len(line.get("textures") or ())
        return (
            file,
            "Cached cover",
            f"{count:,} cached",
            "Refresh for a replacement. Scan the folder for a new picture.",
        )
    stays = " ".join(str(item.get("message")) for item in line.get("not_reversed") or ())
    if action == "give_back":
        field = str(line.get("field") or "userrating")
        if line.get("nothing_to_change"):
            # 0.8.64 (T1018w): the carry is taken back; nothing on the kept song changes.
            words = (
                "Nothing on the kept copy needs changing; this copy's carry is taken back, so a "
                "later give-back counts it as returned."
            )
            return (
                file,
                "Give back the removed copy's history",
                _given_back_words(line.get("now"), field),
                f"{words} {stays}" if stays else words,
            )
        new = _given_back_words(line.get("new"), field)
        if line.get("old_values") is not None:
            new += "; the restored copy gets its history again"
        return (
            file,
            "Give back the removed copy's history",
            _given_back_words(line.get("now"), field),
            f"{new}. {stays}" if stays else new,
        )
    reason = str(line.get("reason"))
    words = _REASONS.get(reason, "Reported only")
    if reason == "shared" and line.get("through"):
        words = f"Sent through {line['through']}, which shares this library."
    if stays:
        words = f"{words} {stays}"
    return file, "Reported", "", words


class _LinesDialog(QDialog):
    """The exact preview of the waiting changes, with Send."""

    def __init__(self, parent: QWidget, preview: Mapping[str, Any]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Send waiting changes")
        self.resize(780, 400)
        layout = QVBoxLayout(self)
        headline = QLabel(str(preview.get("headline") or "Nothing to change."))
        headline.setObjectName("kodiPreviewHeadline")
        headline.setWordWrap(True)
        layout.addWidget(headline)
        lines = list(preview.get("lines") or ())
        table = QTableWidget(len(lines), 4)
        table.setObjectName("kodiPreviewLines")
        table.setAccessibleName("Kodi changes: file, what changes, value now and new value")
        table.setHorizontalHeaderLabels(("File", "What", "Now", "New"))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, line in enumerate(lines):
            for column, text in enumerate(line_text(line)):
                table.setItem(row, column, QTableWidgetItem(text))
        remember_table_layout(
            table, getattr(parent.window(), "_session_factory", None), "kodi-waiting-changes"
        )
        layout.addWidget(table, 1)
        note = QLabel(
            "Each song is read again just before its change and backed up; Undo restores it. "
            "Kodi scans one folder at a time and never while it is scanning. Files are not "
            "changed."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox()
        self.send = buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        self.send.setObjectName("kodiSendWaitingButton")
        self.send.setMinimumHeight(24)
        self.send.setEnabled(bool(preview.get("confirmation_id")) and bool(lines))
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class _TestDialog(QDialog):
    """The Test's result: version, notes, a suggested mapping and an untrusted certificate."""

    def __init__(self, parent: QWidget, result: Mapping[str, Any]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kodi test")
        self.trust_requested = False
        self.mapping_requested = False
        layout = QVBoxLayout(self)
        message = QLabel(str(result.get("message") or "The test finished."))
        message.setObjectName("kodiTestMessage")
        message.setWordWrap(True)
        layout.addWidget(message)
        for note in result.get("notes") or ():
            extra = QLabel(str(note))
            extra.setWordWrap(True)
            layout.addWidget(extra)
        certificate = result.get("certificate")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if isinstance(certificate, Mapping) and certificate.get("fingerprint"):
            names = ", ".join(str(name) for name in certificate.get("names") or ()) or "none"
            details = QLabel(
                "Certificate\n"
                f"SHA-256 fingerprint: {certificate.get('fingerprint')}\n"
                f"Subject: {certificate.get('subject') or 'none'}\n"
                f"Issued for: {names}\n"
                f"Valid from {certificate.get('not_before')} to {certificate.get('not_after')}"
            )
            details.setObjectName("kodiCertificateDetails")
            details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            details.setWordWrap(True)
            layout.addWidget(details)
            if certificate.get("host_name_matches") is False:
                other = QLabel(
                    "This certificate was issued for another name than the address. Trusting "
                    "it accepts that name for this connection."
                )
                other.setWordWrap(True)
                layout.addWidget(other)
            if certificate.get("can_trust"):
                trust = buttons.addButton(
                    "Trust this certificate", QDialogButtonBox.ButtonRole.ActionRole
                )
                trust.setObjectName("kodiTrustCertificateButton")
                trust.setMinimumHeight(24)
                trust.clicked.connect(self._trust)
        mapping = result.get("suggested_mapping")
        if isinstance(mapping, Mapping) and mapping.get("local_root"):
            suggestion = QLabel(
                f"Suggested folder: {mapping.get('local_root')} is "
                f"{mapping.get('server_root')} in Kodi."
            )
            suggestion.setObjectName("kodiSuggestedMapping")
            suggestion.setWordWrap(True)
            layout.addWidget(suggestion)
            use = buttons.addButton("Use this mapping", QDialogButtonBox.ButtonRole.ActionRole)
            use.setObjectName("kodiUseSuggestedMappingButton")
            use.setMinimumHeight(24)
            use.clicked.connect(self._use_mapping)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _trust(self) -> None:
        self.trust_requested = True
        self.accept()

    def _use_mapping(self) -> None:
        self.mapping_requested = True
        self.accept()


def _blank_device(number: int) -> dict[str, Any]:
    return {
        "enabled": False,
        "name": f"Kodi {number}",
        "url": "",
        "username": "kodi",
        "mappings": [],
        "playlist_folder": "",
    }


def _device_values(device: KodiConnection) -> dict[str, Any]:
    return {
        "enabled": device.enabled,
        "name": device.name,
        "url": device.url,
        "username": device.username,
        "mappings": [
            {"local_root": mapping.local_root, "server_root": mapping.server_root}
            for mapping in device.mappings
        ],
        "playlist_folder": device.playlist_folder,
    }


# 0.8.64: the help text of Kodi: Playlist folder (its informational is the Kodi row's).
PLAYLIST_FOLDER_HELP = (
    "Kodi's music playlist folder, when reachable from this computer. Blank: Kodi's playlist "
    "files are only reported."
)


class KodiDevicesRow(QWidget):
    """The Kodi row: the device list and the chosen device's connection controls."""

    changed = Signal()
    credential_available = Signal(bool)

    def __init__(self, connection_row: Any) -> None:
        super().__init__()
        self.setObjectName("kodiMediaServerDevices")
        self.setAccessibleName("Kodi devices")
        set_search_terms(
            self,
            "Kodi",
            "Kodi devices",
            "LibreELEC",
            "JSON-RPC",
            "web server",
            "Kodi: Playlist folder",
            "Kodi playlists",
        )
        self.connection = connection_row
        self._devices: list[dict[str, Any]] = []
        self._current = -1
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.selector = QComboBox()
        self.selector.setObjectName("kodiDeviceComboBox")
        self.selector.setAccessibleName("Kodi device")
        self.selector.setMinimumHeight(24)
        self.name = QLineEdit()
        self.name.setObjectName("kodiDeviceName")
        self.name.setAccessibleName("Kodi device name")
        self.name.setPlaceholderText("Device name, such as Living room")
        self.name.setMinimumHeight(24)
        self.add_button = _button("Add device…", "Add a Kodi device", "kodiAddDevice")
        self.remove_button = _button(
            "Remove device…", "Remove this Kodi device", "kodiRemoveDevice"
        )
        top.addWidget(self.selector, 1)
        top.addWidget(self.name, 1)
        top.addWidget(self.add_button)
        top.addWidget(self.remove_button)
        layout.addLayout(top)
        layout.addWidget(connection_row)
        # 0.8.64 (phase 2): Kodi: Playlist folder, the chosen device's own, like its Folders.
        playlists = QHBoxLayout()
        playlists.setSpacing(4)
        playlist_label = QLabel("Playlist folder")
        self.playlist_folder = QLineEdit()
        self.playlist_folder.setObjectName("kodiPlaylistFolderEdit")
        self.playlist_folder.setAccessibleName("Kodi: Playlist folder")
        self.playlist_folder.setAccessibleDescription(PLAYLIST_FOLDER_HELP)
        self.playlist_folder.setToolTip(PLAYLIST_FOLDER_HELP)
        self.playlist_folder.setPlaceholderText("Blank: Kodi's playlist files are only reported")
        self.playlist_folder.setMinimumHeight(24)
        playlist_label.setBuddy(self.playlist_folder)
        self.browse_playlist_folder = _button(
            "Browse…", "Choose Kodi's playlist folder", "kodiPlaylistFolderBrowse"
        )
        playlists.addWidget(playlist_label)
        playlists.addWidget(self.playlist_folder, 1)
        playlists.addWidget(self.browse_playlist_folder)
        connection_row.rows.addLayout(playlists)
        self.selector.currentIndexChanged.connect(self._choose)
        self.name.textChanged.connect(self._renamed)
        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        self.playlist_folder.textChanged.connect(lambda _text: self._row_changed())
        self.browse_playlist_folder.clicked.connect(self._browse_playlist_folder)
        connection_row.changed.connect(self._row_changed)
        connection_row.credential_available.connect(self.credential_available.emit)
        self._refresh()

    # ---- values ------------------------------------------------------------------------------
    def set_values(self, devices: Sequence[KodiConnection]) -> None:
        self._devices = [_device_values(device) for device in devices]
        self._current = -1
        self._refresh(0 if self._devices else -1)

    def value(self) -> list[dict[str, Any]]:
        self._store()
        return [dict(device) for device in self._devices]

    def current_name(self) -> str | None:
        if self._current < 0:
            return None
        return str(self._devices[self._current].get("name") or "") or None

    def show_credential_availability(self, availability: Mapping[str, object]) -> None:
        for item in availability.values():
            self.connection.show_credential_availability(item)

    # ---- editing -----------------------------------------------------------------------------
    def _store(self) -> None:
        if 0 <= self._current < len(self._devices) and not self._loading:
            values = dict(self.connection.value())
            values["name"] = self.name.text().strip()
            values["playlist_folder"] = self.playlist_folder.text()
            self._devices[self._current] = values

    def _refresh(self, choose: int | None = None) -> None:
        self._loading = True
        try:
            self.selector.clear()
            for index, device in enumerate(self._devices):
                self.selector.addItem(str(device.get("name") or "Kodi"), index)
            if not self._devices:
                self.selector.addItem("No Kodi device yet", -1)
            target = self._current if choose is None else choose
            self._current = target if 0 <= target < len(self._devices) else -1
            if self._current >= 0:
                self.selector.setCurrentIndex(self._current)
                device = self._devices[self._current]
                self.name.setText(str(device.get("name") or ""))
                self._load(device)
            else:
                self.name.clear()
                self._load(_blank_device(1) | {"name": ""})
        finally:
            self._loading = False
        has = self._current >= 0
        self.name.setEnabled(has)
        self.connection.setEnabled(has)
        self.playlist_folder.setEnabled(has)
        self.browse_playlist_folder.setEnabled(has)
        self.remove_button.setEnabled(has)
        self.add_button.setEnabled(len(self._devices) < KODI_MAX_DEVICES)

    def _load(self, device: Mapping[str, Any]) -> None:
        """Show one device's values as typed, valid or not (it is checked on Save)."""

        row = self.connection
        row._mappings = [dict(mapping) for mapping in device.get("mappings") or ()]
        row.enabled.setChecked(bool(device.get("enabled")))
        row.url.setText(str(device.get("url") or ""))
        if row.username is not None:
            row.username.setText(str(device.get("username") or ""))
        row._set_folder_count()
        self.playlist_folder.setText(str(device.get("playlist_folder") or ""))

    def _choose(self, index: int) -> None:
        if self._loading or index == self._current or index < 0:
            return
        self._store()
        self._refresh(index if index < len(self._devices) else -1)
        self.changed.emit()

    def _renamed(self, _text: str) -> None:
        if self._loading or self._current < 0:
            return
        self._store()
        self.selector.setItemText(self._current, self.name.text().strip() or "Kodi")
        self.changed.emit()

    def _row_changed(self) -> None:
        if self._loading:
            return
        self._store()
        self.changed.emit()

    def _browse_playlist_folder(self) -> None:
        if self._current < 0:
            return
        chosen = QFileDialog.getExistingDirectory(
            self, "Kodi: Playlist folder", self.playlist_folder.text()
        )
        if chosen:
            self.playlist_folder.setText(str(Path(chosen)))

    def _add(self) -> None:
        self._store()
        self._devices.append(_blank_device(len(self._devices) + 1))
        self._refresh(len(self._devices) - 1)
        self.changed.emit()

    def _remove(self) -> None:
        if self._current < 0:
            return
        name = str(self._devices[self._current].get("name") or "Kodi")
        choice = show_notice(
            "question",
            self,
            "Remove the Kodi device",
            f"Remove {name} from BeatNeat? Kodi itself is not changed. Save the settings to "
            "keep the change.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        del self._devices[self._current]
        self._current = -1
        self._refresh(0 if self._devices else -1)
        self.changed.emit()


class KodiControls(QObject):
    """The Kodi row's buttons and Kodi's behaviour rows."""

    changed = Signal()

    def __init__(
        self,
        devices: KodiDevicesRow,
        *,
        service: Callable[[], Any] | None,
        saved_devices: Callable[[], Sequence[KodiConnection]],
        trust: Callable[[TrustedCertificate], None],
    ) -> None:
        super().__init__(devices)
        self._devices = devices
        self._service = service
        self._saved = saved_devices
        self._trust_certificate = trust
        self._runner = TaskRunner(devices)
        self._cancel_covers = Event()
        self._cover_progress = ScopeProgress()
        self._credential_available = False
        connection = devices.connection
        self.test = _button(
            "Test", "Test the Kodi connection", f"{connection.status.objectName()}TestButton"
        )
        self.test.setMinimumWidth(24)
        connection.credential_actions.insertWidget(
            connection.credential_actions.count() - 1, self.test
        )
        self.check = _button("Check Kodi", "Check Kodi's library", "kodiMediaServerCheck")
        self.cover_check = _button(
            "Check saved covers", "Check saved Kodi album covers", "kodiSavedCoverCheck"
        )
        self.playlist_check = _button(
            "Check saved playlists", "Check saved Kodi playlists", "kodiSavedPlaylistCheck"
        )
        self.send = _button(
            "Send waiting changes…",
            "Preview and send the waiting Kodi changes",
            "kodiMediaServerSendWaiting",
        )
        self.status = QLabel()
        self.status.setObjectName("kodiMediaServerStatus")
        self._runner.time_label(self.status)
        self.status.setAccessibleName("Kodi status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        actions = QHBoxLayout()
        actions.setSpacing(4)
        for button in (self.check, self.send):
            actions.addWidget(button)
        actions.addStretch()
        devices.connection.rows.addLayout(actions)
        devices.connection.rows.addWidget(self.playlist_check, 0, Qt.AlignmentFlag.AlignLeft)
        devices.connection.rows.addWidget(self.cover_check, 0, Qt.AlignmentFlag.AlignLeft)
        devices.connection.rows.addWidget(self.status)
        self.update_mode = _combo("kodiUpdateModeComboBox", "Kodi: Update mode", _UPDATE_MODES)
        self.scan_old_folders = _combo(
            "kodiScanOldFoldersComboBox", "Kodi: Scan the folders moved files left", _ON_OFF
        )
        self.carry = _combo(
            "kodiCarryHistoryComboBox", "Kodi: Ratings and plays after a rename", _CARRY
        )
        self.rating_field = _combo(
            "kodiRatingFieldComboBox", "Kodi: Write ratings to", _RATING_FIELDS
        )
        self.clean = _combo("kodiCleanComboBox", "Kodi: Clean the library", _CLEAN)
        self.refresh_covers = _combo(
            "kodiRefreshCoversComboBox", "Kodi: Refresh cached covers", _ON_OFF
        )
        for combo in self._combos():
            combo.currentIndexChanged.connect(lambda _index: self.changed.emit())
        self.test.clicked.connect(self._start_test)
        self.check.clicked.connect(self._start_check)
        self.playlist_check.clicked.connect(self._start_playlist_check)
        self.cover_check.clicked.connect(self._start_cover_check)
        self.send.clicked.connect(self._start_preview)
        self._runner.busy_changed.connect(self._busy)
        self._runner.progress.connect(self._progress)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(
            lambda phase, message: _show(
                self.status,
                message
                if phase in {"playlist_check", "cover_check"}
                else "Kodi did not answer the request.",
            )
        )
        devices.credential_available.connect(self.set_credential_available)
        devices.changed.connect(self.discard)
        self.set_credential_available(False)

    def _combos(self) -> tuple[QComboBox, ...]:
        return (
            self.update_mode,
            self.scan_old_folders,
            self.carry,
            self.rating_field,
            self.clean,
            self.refresh_covers,
        )

    # ---- values ------------------------------------------------------------------------------
    def set_values(self, settings: Any) -> None:
        _select(self.update_mode, settings.kodi_update_mode)
        _select(self.scan_old_folders, settings.kodi_scan_old_folders)
        _select(self.carry, settings.kodi_carry_history)
        _select(self.rating_field, settings.kodi_rating_field)
        _select(self.clean, settings.kodi_clean)
        _select(self.refresh_covers, settings.kodi_refresh_covers)

    def values(self) -> dict[str, Any]:
        return {
            "kodi_update_mode": self.update_mode.currentData(),
            "kodi_scan_old_folders": self.scan_old_folders.currentData(),
            "kodi_carry_history": self.carry.currentData(),
            "kodi_rating_field": self.rating_field.currentData(),
            "kodi_clean": self.clean.currentData(),
            "kodi_refresh_covers": self.refresh_covers.currentData(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "kodi_update_mode": self.update_mode,
            "kodi_scan_old_folders": self.scan_old_folders,
            "kodi_carry_history": self.carry,
            "kodi_rating_field": self.rating_field,
            "kodi_clean": self.clean,
            "kodi_refresh_covers": self.refresh_covers,
        }

    def rows(self) -> tuple[tuple[str, QWidget], ...]:
        return (
            ("Kodi: Update mode", self.update_mode),
            ("Kodi: Scan the folders moved files left", self.scan_old_folders),
            ("Kodi: Ratings and plays after a rename", self.carry),
            ("Kodi: Write ratings to", self.rating_field),
            ("Kodi: Clean the library", self.clean),
            ("Kodi: Refresh cached covers", self.refresh_covers),
        )

    def set_credential_available(self, available: bool) -> None:
        # Test is enabled once a password is stored, as for every stored key.
        self._credential_available = available
        self.test.setEnabled(available and not self._runner.busy)

    def discard(self) -> None:
        if self._runner.phase == "cover_check":
            self._cancel_covers.set()
            self.cover_check.setEnabled(False)
        self._runner.discard()
        _show(self.status, "")

    # ---- actions -----------------------------------------------------------------------------
    def _ready(self) -> Any | None:
        if self._service is None:
            _show(self.status, "Kodi's tools are not available in this window.")
            return None
        try:
            pending = [KodiConnection.model_validate(item) for item in self._devices.value()]
        except ValueError:
            pending = None
        if pending is None or pending != list(self._saved()):
            _show(self.status, "Save the Kodi settings first.")
            return None
        try:
            return self._service()
        except RuntimeError:
            _show(self.status, "Kodi's tools could not start.")
            return None

    def _busy(self, busy: bool) -> None:
        for button in (self.check, self.send, self.playlist_check):
            button.setEnabled(not busy)
        checking = self._runner.phase == "cover_check"
        self.cover_check.setText("Cancel" if checking else "Check saved covers")
        self.cover_check.setAccessibleName(
            "Cancel the Kodi album cover check" if checking else "Check saved Kodi album covers"
        )
        self.cover_check.setEnabled(not busy or checking)
        self.test.setEnabled(not busy and self._credential_available)

    def _start_test(self) -> None:
        service = self._ready()
        device = self._devices.current_name()
        if service is not None and self._runner.start(
            "test", lambda _p: service.test_kodi(device=device)
        ):
            _show(self.status, "Testing Kodi…")

    def _start_check(self) -> None:
        device = self._devices.current_name()
        self._submit("media_servers.kodi.check", {} if device is None else {"device": device})

    def _start_cover_check(self) -> None:
        if self._runner.phase == "cover_check":
            worker = self._runner.worker
            question = cancel_question(
                "Kodi album cover check",
                done=self._cover_progress.done,
                total=self._cover_progress.total,
                unit="covers",
            )
            if not ask_cancel(self._devices, question) or worker is not self._runner.worker:
                return
            self._cancel_covers.set()
            self.cover_check.setEnabled(False)
            _show(self.status, "Cancelling the cover check…")
            return
        service = self._ready()
        device = self._devices.current_name() or "Kodi"
        self._cover_progress.start(None)
        self._cancel_covers.clear()
        cancelled = self._cancel_covers.is_set
        if service is not None and self._runner.start(
            "cover_check",
            lambda progress: service.check_kodi_album_covers(
                device, progress=progress, is_cancelled=cancelled
            ),
        ):
            _show(self.status, "Checking the saved pictures in the mapped folders…")

    def _progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase == "cover_check" and not self._cancel_covers.is_set():
            if total:
                self._cover_progress.advance(done, total)
                text = job_line(self._cover_progress, unit="covers")
            _show(self.status, text)

    def _start_playlist_check(self) -> None:
        service = self._ready()
        device = self._devices.current_name() or "Kodi"
        if service is not None and self._runner.start(
            "playlist_check",
            lambda _p: service.invoke(
                "media_servers.kodi.playlists.repair.preview", {"device": device}
            ),
        ):
            _show(self.status, "Checking saved playlists…")

    def _start_preview(self) -> None:
        service = self._ready()
        if service is not None and self._runner.start(
            "preview", lambda _p: service.preview_media_servers_waiting(server="kodi")
        ):
            _show(self.status, "Reading Kodi for the exact preview…")

    def _submit(self, operation: str, arguments: dict[str, Any]) -> None:
        service = self._ready()
        if service is None:
            return
        try:
            run = submit_run(service, operation, arguments)
        except (RuntimeError, ValueError) as error:
            _show(self.status, str(error) or "The job could not start.")
            return
        started = isinstance(run, Mapping) and run.get("run_id")
        _show(
            self.status,
            "Started. Activity shows its progress, with Pause, Continue and Cancel."
            if started
            else "The job could not start.",
        )

    def _finished(self, phase: str, result: object) -> None:
        document = result if isinstance(result, Mapping) else {}
        if phase == "test":
            self.test.setEnabled(self._credential_available)
            _show(self.status, str(document.get("message") or "The test finished."))
            dialog = _TestDialog(self._devices, document)
            try:
                dialog.exec()
                if window_closing(dialog):
                    return
                if dialog.trust_requested:
                    self._trust(document)
                if dialog.mapping_requested:
                    mapping = document.get("suggested_mapping") or {}
                    self._devices.connection.add_mapping(
                        str(mapping["local_root"]), str(mapping["server_root"])
                    )
                    _show(self.status, "Mapping added. Save the settings to use it.")
            finally:
                dialog.deleteLater()
            return
        if phase == "cover_check":
            rows = tuple(document.get("items") or ())
            if document.get("cancelled"):
                _show(self.status, "Cancelled the cover check. No files changed.")
                return
            ready = sum(row["state"] in {"new", "replace"} for row in rows)
            held = [row for row in rows if row["state"] == "held"]
            matched = len(rows) - ready - len(held)
            detail = f"{ready:,} available to save · {matched:,} already matching."
            if held:
                detail += f" {len(held):,} held. {held[0]['reason']}"
            _show(self.status, f"{detail} {words.KODI_COVERS_FULL()}")
            return
        if phase == "playlist_check":
            playlists = tuple(document.get("playlists") or ())
            problems = tuple(document.get("playlist_problems") or ())
            detail = f"Proposed repairs in {len(playlists)} playlists. {len(problems)} notices."
            if problems:
                detail += f" {problems[0]['reason']}"
            _show(self.status, f"{detail} {words.KODI_PLAYLISTS_FULL()}")
            return
        if phase == "preview":
            _show(self.status, str(document.get("headline") or document.get("message") or ""))
            if not document.get("lines"):
                return
            preview = _LinesDialog(self._devices, document)
            try:
                if accepted(preview):
                    self._submit(
                        "media_servers.waiting.send",
                        {"confirmation_id": document.get("confirmation_id")},
                    )
            finally:
                preview.deleteLater()

    def _trust(self, result: Mapping[str, Any]) -> None:
        from beatneat.ui.jriver_settings import approved_certificate

        certificate = result.get("certificate") or {}
        try:
            trusted = approved_certificate("kodi", str(result.get("address")), certificate)
        except ValueError:
            _show(self.status, "That certificate could not be trusted.")
            return
        self._trust_certificate(trusted)
        _show(self.status, "Certificate trusted. Save the settings, then test again.")


__all__ = ["KodiControls", "KodiDevicesRow", "line_text"]

"""Settings > Plex and media servers > Other media servers: JRiver's own controls (0.8.63).

The JRiver Media Center row is one of the connection rows (``ui/media_server_settings.py``:
Enabled, the address, the Media Network user, the password's Change… and Remove…, Folders…).
This module adds what only JRiver has in phase 1:

* **Test** (enabled once a password is stored): the address, the version and its tested range,
  the log-in, a suggested folder mapping (Use this mapping) and, for an HTTPS address, the
  certificate's fingerprint, subject, dates and names with **Trust this certificate**;
* **Check JRiver** and **Copy ratings and plays now**: long jobs submitted as operation runs, so
  Activity shows their progress, time left, Pause, Continue and Cancel;
* **Send waiting changes…**: the exact preview of what waits, then Send;
* the **Trusted certificate** row (Show… and Remove…) and JRiver's behaviour rows.

A change to JRiver's library alone uses the normal button style: amber is kept for controls that
change files. Every control is keyboard-operable, named for screen readers and at least 24 px.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.media_server_settings import TrustedCertificate
from beatneat.ui import review_messages as msg
from beatneat.ui.closing import accepted, window_closing
from beatneat.ui.exact_values import entered_names, show_names
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_server_service import submit_run

_UPDATE_MODES = (("On request", "on_request"), ("With each Apply", "with_apply"))
_MOVED_FILES = (
    ("Point the entry at the new file", "point"),
    ("Carry the history after JRiver's Auto-Import", "import_and_carry"),
    ("Report only", "report"),
)
_HISTORY_COPY = (("Daily at 03:00", "daily"), ("Weekly", "weekly"), ("Off", "off"))
# 0.8.64 (phase 2).
_HISTORY_TO_CARRY = (
    ("Rating, plays and last played", "history"),
    ("Also my own JRiver fields", "also_own_fields"),
)
_OLD_ENTRIES = (("Keep it", "keep"), ("Remove it after the history is carried", "remove"))
_PACES = (("20 per second", 20), ("5 per second", 5), ("50 per second", 50))
_REASONS = {
    "unmapped": "The file is outside JRiver's folders.",
    "removed": "Removed files are reported; only a removed duplicate copy's entry is tidied up.",
    # 0.8.64: removed duplicate copies.
    "carry_off": "Duplicate copies: user data is Off, so nothing is carried.",
    # 0.8.64 (bus 0109): an old entry is never removed with history it didn't give.
    "history_not_carried": (
        "Its history wasn't carried to the kept copy, so its JRiver entry stays."
    ),
    "changed_since_carry": "Its JRiver entry changed since its history was carried, so it stays.",
    "copy_back": "The removed copy is back at its old name.",
    # 0.8.64 (T1018): never carried twice, and never onto its own entry.
    "carried_already": "This removal's ratings and plays went to the kept copy already.",
    "same_entry": (
        "The removed and the kept copy are one JRiver entry (two folders map to one JRiver "
        "folder), so nothing is carried and the entry stays."
    ),
    "kept_unmapped": "The kept copy is outside JRiver's folders.",
    "delete_not_verified": (
        "Removing the old entry waits until this JRiver build is verified on a real install."
    ),
    "edit_not_verified": (
        "Playlist edits wait until this JRiver build is verified on a real install."
    ),
    "smartlists_not_edited": (
        "Never edited. Smartlist rules aren't read; check rules that name a folder yourself."
    ),
    "target_not_in_jriver": "The kept copy has no JRiver entry yet, so its places stay.",
    "playlist_unreadable": "JRiver did not give this playlist in a form BeatNeat reads.",
    "playlist_unfinished": (
        "An earlier change of this playlist stopped halfway. Continue or undo that one first."
    ),
    "too_many_changes": "Too many places for one change; Tools > Media servers > JRiver takes it.",
    "too_many_playlists": (
        "Too many playlists for one preview; Tools > Media servers > JRiver takes it."
    ),
    "report_only": "Moved files are only reported (JRiver: Moved and renamed files).",
    "no_history": "JRiver has no entry and the copy of ratings and plays has none either.",
    "version": "This JRiver version has not been tested yet.",
    "no_flag": "Field changes are unavailable on this JRiver build.",
    "connection_read_only": "This JRiver connection is read-only. Use a write user to send.",
    "old_entry_kept": "JRiver made a new entry first; the old entry stays for now.",
    # 0.8.64: a restored copy's carried history.
    "not_given_back": "The carried history can't be given back cleanly, so the kept copy keeps it.",
    "kept_gone": "The kept copy's JRiver entry is gone, so there is nothing to give back.",
    # 0.8.64 (bus 0121): a change whose write didn't record which tags it set.
    "fields_unknown": (
        "BeatNeat can't tell JRiver yet which tags this change set, so JRiver isn't asked "
        "to read the file again. JRiver reads it itself when its Auto-Import runs."
    ),
    "converted": (
        "BeatNeat converted this file, so JRiver will be told in a later version what "
        "changed. Until then JRiver reads it itself when its Auto-Import runs."
    ),
    "old_entry_gone": (
        "JRiver no longer lists the restored copy's old entry, so the kept copy keeps the history."
    ),
}


def _button(label: str, accessible: str, name: str) -> QPushButton:
    button = QPushButton(label)
    button.setAccessibleName(accessible)
    button.setObjectName(name)
    button.setMinimumHeight(24)
    return button


def _label(name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.hide()
    return label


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
    index = combo.findData(value)
    combo.setCurrentIndex(max(0, index))


# 0.8.64 (bus 0120): the preview's words for one file JRiver reads again.
IMPORT_LINE = (
    "JRiver reads this file again. BeatNeat then puts back JRiver's own rating and the "
    "other values this write didn't set"
)


def line_text(line: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """One preview line in plain words: the file, the field, its value now and its new value."""

    action = line.get("action")
    file = str(line.get("file") or line.get("folder") or "")
    if action == "point":
        return file, "File name", str(line.get("now", "")), str(line.get("new", ""))
    if action == "playlist":
        places = len(line.get("changes") or ())
        return (
            str(line.get("name") or file),
            "Playlist places",
            f"{places:,} {'place' if places == 1 else 'places'} of removed copies",
            "Given to the kept copies, at the same positions",
        )
    if action == "report" and line.get("reason") == "smartlists_not_edited":
        names = ", ".join(str(name) for name in line.get("playlists") or ())
        return names, "Smartlists", "", _REASONS["smartlists_not_edited"]
    if action == "forget":
        return (
            file,
            "Library entry",
            f"Old entry {line.get('key')}",
            "Removed from JRiver's library; no file is touched",
        )
    if action == "carry":
        now, new = line.get("now") or {}, line.get("new") or {}
        fields = [
            name
            for name in ("Rating", "Number Plays", "Last Played", *(line.get("fields") or ()))
            if str(now.get(name, "")) != str(new.get(name, ""))
        ]
        return (
            file,
            ", ".join(fields) or "History",
            ", ".join(f"{name} {now.get(name) or '-'}" for name in fields),
            ", ".join(f"{name} {new.get(name) or '-'}" for name in fields),
        )
    if action == "give_back" and line.get("nothing_to_change"):
        # 0.8.64 (T1018w): the carry is taken back; nothing on the kept entry changes.
        stays = " ".join(str(item.get("message")) for item in line.get("not_reversed") or ())
        words = (
            "Nothing on the kept copy needs changing; this copy's carry is taken back, so a later "
            "give-back counts it as returned."
        )
        return (
            file,
            "Give back the removed copy's history",
            "",
            f"{words} {stays}" if stays else words,
        )
    if action == "give_back":
        now, new = line.get("now") or {}, line.get("new") or {}
        fields = [
            name
            for name in ("Rating", "Number Plays", "Last Played", *(line.get("fields") or ()))
            if str(now.get(name, "")) != str(new.get(name, ""))
        ]
        stays = " ".join(str(item.get("message")) for item in line.get("not_reversed") or ())
        # 0.8.64 (bus 0108): and the places of the playlists it gives back.
        places = sum(int(item.get("places") or 0) for item in line.get("playlists") or ())
        playlists = len(line.get("playlists") or ())
        if places:
            fields.append("Playlist places")
        moved = [name for name in fields if name != "Playlist places"]
        return (
            file,
            ", ".join(fields),
            ", ".join(
                [f"{name} {now.get(name) or '-'}" for name in moved]
                + (
                    [f"{places:,} {'place' if places == 1 else 'places'} held by the kept copy"]
                    if places
                    else []
                )
            ),
            ", ".join(
                [f"{name} {new.get(name) or '-'}" for name in moved]
                + (
                    [f"places in {playlists:,} {'playlist' if playlists == 1 else 'playlists'}"]
                    if places
                    else []
                )
            )
            + ". Given back to the restored copy"
            + (f". {stays}" if stays else ""),
        )
    if action == "import":
        # 0.8.64 (bus 0120): one file, never its folder.
        if line.get("key") is None:
            return file, "Library entry", "", "JRiver adds the file"
        now = line.get("now") or {}
        held = ", ".join(f"{name} {value}" for name, value in now.items() if value)
        return (
            file,
            "Read again",
            held or "-",
            IMPORT_LINE,
        )
    if action == "report" and line.get("reason") == "put_back_unsafe":
        # 0.8.64 (bus 0124): the JRiver values BeatNeat couldn't put back after a read.
        names = ", ".join(str(name) for name in line.get("fields") or ())
        return (
            file,
            "Reported",
            "",
            f"JRiver's own {names} can't be put back by BeatNeat (a character it can't "
            "send, or too long for one request), so it doesn't ask JRiver to read this file "
            "again.",
        )
    reason = _REASONS.get(str(line.get("reason")), "Reported only")
    stays = " ".join(str(item.get("message")) for item in line.get("not_reversed") or ())
    return file, "Reported", "", f"{reason} {stays}" if stays else reason


def line_rows(line: Mapping[str, Any]) -> list[tuple[str, str, str, str]]:
    """One preview line's rows in the preview table (one per line)."""

    return [line_text(line)]


class _LinesDialog(QDialog):
    """The exact preview of JRiver's waiting changes, with Send."""

    def __init__(self, parent: QWidget, preview: Mapping[str, Any]) -> None:
        super().__init__(parent)
        # 0.8.64 (bus 0108): a paused batch is offered to Continue under its own confirmation.
        paused = preview.get("status") == "paused"
        self.setWindowTitle(
            "Continue the paused JRiver changes" if paused else "Send waiting changes to JRiver"
        )
        self.resize(760, 380)
        layout = QVBoxLayout(self)
        headline = QLabel(str(preview.get("headline") or "JRiver: nothing to change."))
        headline.setObjectName("jriverPreviewHeadline")
        headline.setWordWrap(True)
        layout.addWidget(headline)
        lines = list(preview.get("lines") or ())
        rows = [row for line in lines for row in line_rows(line)]
        table = QTableWidget(len(rows), 4)
        table.setObjectName("jriverPreviewLines")
        table.setAccessibleName("JRiver changes: file, field, value now and new value")
        table.setHorizontalHeaderLabels(("File", "Field", "Now", "New"))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, texts in enumerate(rows):
            for column, text in enumerate(texts):
                table.setItem(row, column, QTableWidgetItem(text))
        remember_table_layout(
            table, getattr(parent.window(), "_session_factory", None), "jriver-waiting-changes"
        )
        layout.addWidget(table, 1)
        note = QLabel(
            "Each entry is read again just before its change and backed up; Undo restores it. "
            "Files are not changed."
        )
        if paused:
            # A paused send retains the original confirmation, which can cover both programs.
            note.setText(f"{note.text()} {msg.SCOPE_PAUSED()}")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox()
        self.send = buttons.addButton(
            "Continue" if paused else "Start", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.send.setObjectName("jriverSendWaitingButton")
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
        self.setWindowTitle("JRiver Media Center test")
        self.trust_requested = False
        self.mapping_requested = False
        layout = QVBoxLayout(self)
        message = QLabel(str(result.get("message") or "The test finished."))
        message.setObjectName("jriverTestMessage")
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
            details.setObjectName("jriverCertificateDetails")
            details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            details.setWordWrap(True)
            layout.addWidget(details)
            if certificate.get("host_name_matches") is False:
                other = QLabel(
                    "This certificate was issued for another name than the address. Trusting "
                    "it accepts that name for this connection."
                )
                other.setObjectName("jriverCertificateOtherName")
                other.setWordWrap(True)
                layout.addWidget(other)
            if certificate.get("can_trust"):
                trust = buttons.addButton(
                    "Trust this certificate", QDialogButtonBox.ButtonRole.ActionRole
                )
                trust.setObjectName("jriverTrustCertificateButton")
                trust.setMinimumHeight(24)
                trust.clicked.connect(self._trust)
        mapping = result.get("suggested_mapping")
        if isinstance(mapping, Mapping) and mapping.get("local_root"):
            suggestion = QLabel(
                "Suggested folder: "
                f"{mapping.get('local_root')} is {mapping.get('server_root')} in JRiver."
            )
            suggestion.setObjectName("jriverSuggestedMapping")
            suggestion.setWordWrap(True)
            layout.addWidget(suggestion)
            use = buttons.addButton("Use this mapping", QDialogButtonBox.ButtonRole.ActionRole)
            use.setObjectName("jriverUseSuggestedMappingButton")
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


def approved_certificate(
    server: Literal["jriver", "kodi", "navidrome"], address: str, facts: Mapping[str, Any]
) -> TrustedCertificate:
    """The exact certificate a person looked at and trusted for one address, from a Test's
    ``certificate``. ``ValueError`` when its facts are incomplete."""

    return TrustedCertificate(
        server=server,
        url=address,
        sha256=str(facts.get("sha256")),
        subject=str(facts.get("subject") or ""),
        names=tuple(str(name) for name in facts.get("names") or ()),
        not_before=str(facts.get("not_before")),
        not_after=str(facts.get("not_after")),
        other_name=facts.get("host_name_matches") is False,
        approved_at=datetime.now(UTC).isoformat(),
    )


class TrustedCertificatesRow(QWidget):
    """The Trusted certificate row: what is trusted, Show… and Remove…."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("mediaServerTrustedCertificates")
        self.setAccessibleName("Trusted certificate")
        self._values: list[TrustedCertificate] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel()
        self.summary.setObjectName("mediaServerTrustedCertificatesSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.show_button = _button(
            "Show…", "Show the trusted certificate", "mediaServerShowTrustedCertificate"
        )
        self.remove_button = _button(
            "Remove…", "Remove the trusted certificate", "mediaServerRemoveTrustedCertificate"
        )
        layout.addWidget(self.summary, 1)
        layout.addWidget(self.show_button)
        layout.addWidget(self.remove_button)
        self.show_button.clicked.connect(self._show_details)
        self.remove_button.clicked.connect(self._remove)
        self._refresh()

    def values(self) -> list[dict[str, Any]]:
        return [item.model_dump() for item in self._values]

    def set_values(self, values: Sequence[TrustedCertificate]) -> None:
        self._values = list(values)
        self._refresh()

    def trust(self, certificate: TrustedCertificate) -> None:
        self._values = [
            item
            for item in self._values
            if (item.server, item.url) != (certificate.server, certificate.url)
        ] + [certificate]
        self._refresh()
        self.changed.emit()

    def _refresh(self) -> None:
        if not self._values:
            self.summary.setText("None")
        else:
            self.summary.setText(
                "; ".join(f"{item.url} ({item.sha256[:16].upper()}…)" for item in self._values)
            )
        self.show_button.setEnabled(bool(self._values))
        self.remove_button.setEnabled(bool(self._values))

    def _show_details(self) -> None:
        text = "\n\n".join(
            f"{item.url}\nSHA-256 fingerprint: {item.sha256.upper()}\n"
            f"Subject: {item.subject or 'none'}\nIssued for: {', '.join(item.names) or 'none'}\n"
            f"Valid from {item.not_before} to {item.not_after}"
            + ("\nApproved for another name than the address." if item.other_name else "")
            for item in self._values
        )
        show_notice("information", self, "Trusted certificate", text)

    def _remove(self) -> None:
        choice = show_notice(
            "question",
            self,
            "Remove the trusted certificate",
            "Forget the trusted certificate? Requests to that address stop until you trust a "
            "certificate again.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice == QMessageBox.StandardButton.Yes:
            self._values = []
            self._refresh()
            self.changed.emit()


class JRiverControls(QObject):
    """The JRiver row's buttons, its behaviour rows and the Trusted certificate row."""

    changed = Signal()

    def __init__(
        self,
        row: Any,
        *,
        service: Callable[[], Any] | None,
        saved_connection: Callable[[], Any],
        pending_connection: Callable[[], Any],
        add_mapping: Callable[[str, str], None],
    ) -> None:
        super().__init__(row)
        self._row = row
        self._service = service
        self._saved = saved_connection
        self._pending = pending_connection
        self._add_mapping = add_mapping
        self._runner = TaskRunner(row)
        self._credential_available = False
        self.test = _button(
            "Test", "Test the JRiver connection", f"{row.status.objectName()}TestButton"
        )
        self.test.setMinimumWidth(24)
        row.credential_actions.insertWidget(row.credential_actions.count() - 1, self.test)
        self.check = _button("Check JRiver", "Check JRiver's library", "jriverMediaServerCheck")
        self.send = _button(
            "Send waiting changes…",
            "Preview and send the waiting JRiver changes",
            "jriverMediaServerSendWaiting",
        )
        self.copy = _button(
            "Copy ratings and plays now",
            "Copy JRiver's ratings and plays now",
            "jriverMediaServerCopyHistory",
        )
        self.status = _label("jriverMediaServerStatus")
        self._runner.time_label(self.status)
        self.status.setAccessibleName("JRiver status")
        actions = QHBoxLayout()
        actions.setSpacing(4)
        for button in (self.check, self.send, self.copy):
            actions.addWidget(button)
        actions.addStretch()
        row.rows.addLayout(actions)
        row.rows.addWidget(self.status)
        self.certificates = TrustedCertificatesRow()
        self.update_mode = _combo("jriverUpdateModeComboBox", "JRiver: Update mode", _UPDATE_MODES)
        self.moved_files = _combo(
            "jriverMovedFilesComboBox", "JRiver: Moved and renamed files", _MOVED_FILES
        )
        self.history_copy = _combo(
            "mediaServerHistoryCopyComboBox", "Keep a copy of ratings and plays", _HISTORY_COPY
        )
        self.pace = _combo("mediaServerRequestPaceComboBox", "Request pace", _PACES)
        # 0.8.64: what a carry gives and a removed duplicate copy's old entry.
        self.history_to_carry = _combo(
            "jriverHistoryToCarryComboBox", "JRiver: History to carry", _HISTORY_TO_CARRY
        )
        self.own_fields = QPlainTextEdit()
        self.own_fields.setMinimumHeight(24)
        self.own_fields.setMaximumHeight(72)
        self.own_fields.setObjectName("jriverOwnFieldsLineEdit")
        self.own_fields.setAccessibleName("JRiver: My own fields")
        self.own_fields.setPlaceholderText("Names of fields you made in JRiver, one per line")
        self.own_fields.textChanged.connect(self.changed.emit)
        self.old_entries = _combo(
            "jriverOldEntriesComboBox", "JRiver: Old entries of removed copies", _OLD_ENTRIES
        )
        for combo in (
            self.update_mode,
            self.moved_files,
            self.history_copy,
            self.pace,
            self.history_to_carry,
            self.old_entries,
        ):
            combo.currentIndexChanged.connect(lambda _index: self.changed.emit())
        self.history_to_carry.currentIndexChanged.connect(lambda _index: self._own_fields_used())
        self._own_fields_used()
        self.certificates.changed.connect(self.changed.emit)
        self.test.clicked.connect(self._start_test)
        self.check.clicked.connect(lambda: self._submit("media_servers.jriver.check", {}))
        self.copy.clicked.connect(lambda: self._submit("media_servers.history_copy", {}))
        self.send.clicked.connect(self._start_preview)
        self._runner.busy_changed.connect(self._busy)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(
            lambda _phase, _message: _show(self.status, "JRiver did not answer the request.")
        )
        self.set_credential_available(False)

    # ---- values ------------------------------------------------------------------------------
    def set_values(self, settings: Any) -> None:
        _select(self.update_mode, settings.jriver_update_mode)
        _select(self.moved_files, settings.jriver_moved_files)
        _select(self.history_copy, settings.media_server_history_copy)
        pace = settings.media_server_request_pace
        if self.pace.findData(pace) < 0:
            # Another number, from the API or a profile, is listed too.
            self.pace.addItem(f"{pace} per second", pace)
        _select(self.pace, pace)
        _select(self.history_to_carry, settings.jriver_history_to_carry)
        show_names(self.own_fields, settings.jriver_own_fields)
        _select(self.old_entries, settings.jriver_old_entries)
        self.certificates.set_values(settings.media_server_trusted_certificates)
        self._own_fields_used()

    def _own_fields_used(self) -> None:
        # The field names are used under Also my own JRiver fields only.
        self.own_fields.setEnabled(self.history_to_carry.currentData() == "also_own_fields")

    def values(self) -> dict[str, Any]:
        return {
            "jriver_update_mode": self.update_mode.currentData(),
            "jriver_moved_files": self.moved_files.currentData(),
            "media_server_history_copy": self.history_copy.currentData(),
            "media_server_request_pace": self.pace.currentData(),
            "media_server_trusted_certificates": self.certificates.values(),
            "jriver_history_to_carry": self.history_to_carry.currentData(),
            "jriver_own_fields": entered_names(self.own_fields),
            "jriver_old_entries": self.old_entries.currentData(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "jriver_update_mode": self.update_mode,
            "jriver_moved_files": self.moved_files,
            "media_server_history_copy": self.history_copy,
            "media_server_request_pace": self.pace,
            "media_server_trusted_certificates": self.certificates,
            "jriver_history_to_carry": self.history_to_carry,
            "jriver_own_fields": self.own_fields,
            "jriver_old_entries": self.old_entries,
        }

    def set_credential_available(self, available: bool) -> None:
        # Test is enabled once a password is stored, as for every stored key.
        self._credential_available = available
        self.test.setEnabled(available and not self._runner.busy)

    def discard(self) -> None:
        self._runner.discard()
        _show(self.status, "")

    # ---- actions -----------------------------------------------------------------------------
    def _ready(self) -> Any | None:
        if self._service is None:
            _show(self.status, "JRiver's tools are not available in this window.")
            return None
        if self._pending() != self._saved():
            _show(self.status, "Save the JRiver settings first.")
            return None
        try:
            return self._service()
        except RuntimeError:
            _show(self.status, "JRiver's tools could not start.")
            return None

    def _busy(self, busy: bool) -> None:
        for button in (self.check, self.send, self.copy):
            button.setEnabled(not busy)
        self.test.setEnabled(not busy and self._credential_available)

    def _start_test(self) -> None:
        service = self._ready()
        if service is not None and self._runner.start("test", lambda _p: service.test_jriver()):
            _show(self.status, "Testing JRiver…")

    def _start_preview(self) -> None:
        service = self._ready()
        if service is not None and self._runner.start(
            "preview", lambda _p: service.preview_media_servers_waiting(server="jriver")
        ):
            _show(self.status, "Reading JRiver for the exact preview…")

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
            dialog = _TestDialog(self._row, document)
            try:
                dialog.exec()
                if window_closing(dialog):
                    return
                if dialog.trust_requested:
                    self._trust(document)
                if dialog.mapping_requested:
                    mapping = document.get("suggested_mapping") or {}
                    self._add_mapping(str(mapping["local_root"]), str(mapping["server_root"]))
                    _show(self.status, "Mapping added. Save the settings to use it.")
            finally:
                dialog.deleteLater()
            return
        if phase == "preview":
            _show(self.status, str(document.get("headline") or document.get("message") or ""))
            if not document.get("lines"):
                return
            preview = _LinesDialog(self._row, document)
            try:
                if accepted(preview):
                    self._submit(
                        "media_servers.waiting.send",
                        {"confirmation_id": document.get("confirmation_id")},
                    )
            finally:
                preview.deleteLater()

    def _trust(self, result: Mapping[str, Any]) -> None:
        certificate = result.get("certificate") or {}
        address = result.get("address")
        try:
            trusted = approved_certificate("jriver", str(address), certificate)
        except ValueError:
            _show(self.status, "That certificate could not be trusted.")
            return
        self.certificates.trust(trusted)
        _show(self.status, "Certificate trusted. Save the settings, then test again.")

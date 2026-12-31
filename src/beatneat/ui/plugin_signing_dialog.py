"""Settings > Plugins > Installed plugins > Reviewer signing: the reviewer's signing step (0.8.62).

Only the designated reviewer signs the list that lets plugin versions install. The row
``@pluginReviewerSigning`` offers, beside a line on where the key lives:

* **Create reviewer key…**: after a confirmation, an Ed25519 key in this computer's keyring
  (Windows: the Credential Manager), made once and never replaced
  (``application/plugin_signing.SigningKeys``); the window shows its public half only;
* **Export public key…**: the public key's file (its id and the line that pins it in
  ``application/plugin_trust.REVIEWER_KEYS``), never the private key;
* **Sign a reviewed list…**: :class:`ReviewedListDialog`. Name the reviewed packages, their
  authors' public keys, the list's sequence and date and a folder; **Preview** reads the
  packages on a worker thread and shows exactly what a signature would cover (each plugin's
  id, version, package, component and file list SHA-256, author key and permissions, and the
  list's SHA-256); **Sign** signs that list only, and any change to the choices needs a new
  preview. The same step is ``beatneat plugin key`` and ``plugin review`` on the terminal.

Nothing here changes a library file, the database or a setting.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_overview import plural
from beatneat.application.plugin_signing import (
    PublicKey,
    SigningError,
    SigningKeys,
    preview_list,
    read_public_key,
)
from beatneat.ui.notices import show_notice
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.thread_lifetime import release_worker, start_worker

ROW_LABEL: Final = "Reviewer signing"
ROW_NOTE: Final = (
    "For the designated reviewer only. The key stays in this computer's keyring and only "
    "its public half leaves it."
)
CREATE_TEXT: Final = "Create reviewer key…"
EXPORT_TEXT: Final = "Export public key…"
SIGN_TEXT: Final = "Sign a reviewed list…"
CREATE_QUESTION: Final = (
    "Create the reviewer key in this computer's keyring (Windows: the Credential Manager)?\n\n"
    "It signs the reviewed list that lets plugin versions install on every computer that runs "
    "this release. It is made once, never replaced and never shown; you can export its public "
    "key to pin it in the release."
)
COLUMNS: Final = (
    "Plugin",
    "Version",
    "Package SHA-256",
    "Component SHA-256",
    "File list SHA-256",
    "Author key",
    "Permissions",
)
_TERMS: Final = ("plugin", "reviewer", "signing", "sign", "key", "reviewed list", "keyring")
KeysFactory = Callable[[], SigningKeys]


def _permissions_text(permissions: Mapping[str, Any]) -> str:
    words = [f"metadata: {permissions.get('library_metadata', 'tags')}"]
    if permissions.get("read_audio"):
        words.append("reads audio")
    words += [f"network: {host}" for host in permissions.get("network", [])]
    if permissions.get("propose_tags"):
        words.append("proposes: " + ", ".join(permissions["propose_tags"]))
    if permissions.get("propose_covers"):
        words.append("proposes covers")
    if permissions.get("write_reports"):
        words.append("writes reports")
    return "; ".join(words)


class _Worker(QObject):
    """One preview or signature off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, action: Callable[[], object]) -> None:
        super().__init__()
        self._action = action

    @Slot()
    def run(self) -> None:
        try:
            result = self._action()
        except (SigningError, OSError, ValueError) as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.finished.emit(result)


class ReviewedListDialog(QDialog):
    """Preview, then sign, the reviewed list."""

    def __init__(self, keys: SigningKeys, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewedListDialog")
        self.setWindowTitle("Sign a reviewed list")
        self._keys = keys
        self._preview: dict[str, Any] | None = None
        # Each change of the choices raises it; a preview answers only for the revision it was
        # started on, so a preview of earlier choices never shows or enables Sign.
        self.revision = 0
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self._done: Callable[[Any], None] | None = None
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Signing lets exactly the plugin versions below install on every computer that runs "
            "this release. Preview, check each plugin's id, version and digests against your "
            "review, then Sign. Any change needs a new preview."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.packages = QListWidget()
        self.packages.setObjectName("reviewedListPackages")
        self.packages.setAccessibleName("Reviewed packages")
        add_packages = QPushButton("Add packages…")
        add_packages.setObjectName("reviewedListAddPackagesButton")
        add_packages.clicked.connect(self._choose_packages)
        form.addRow("Packages", self._with_button(self.packages, add_packages))
        self.author_keys = QListWidget()
        self.author_keys.setObjectName("reviewedListAuthorKeys")
        self.author_keys.setAccessibleName("Authors' public keys")
        add_keys = QPushButton("Add author key…")
        add_keys.setObjectName("reviewedListAddAuthorKeyButton")
        add_keys.clicked.connect(self._choose_author_keys)
        form.addRow("Author keys", self._with_button(self.author_keys, add_keys))
        self.sequence = QSpinBox()
        self.sequence.setObjectName("reviewedListSequenceSpinBox")
        self.sequence.setAccessibleName("The list's sequence number")
        self.sequence.setRange(1, 1_000_000)
        self.sequence.valueChanged.connect(self._invalidate)
        form.addRow("Sequence", self.sequence)
        self.issued = QLineEdit(date.today().isoformat())
        self.issued.setObjectName("reviewedListIssuedEdit")
        self.issued.setAccessibleName("The list's date, YYYY-MM-DD")
        self.issued.textChanged.connect(self._invalidate)
        form.addRow("Issued", self.issued)
        self.output = QLineEdit()
        self.output.setObjectName("reviewedListOutputEdit")
        self.output.setAccessibleName("The folder the signed list is written to")
        self.output.setPlaceholderText(
            "Where a new folder reviewed-list-<sequence> is made for the signed list"
        )
        browse = QPushButton("Browse…")
        browse.setObjectName("reviewedListBrowseButton")
        browse.clicked.connect(self._choose_output)
        form.addRow("Folder", self._with_button(self.output, browse))
        layout.addLayout(form)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("reviewedListPreviewTable")
        self.table.setAccessibleName("What signing covers")
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        factory = getattr(parent.window(), "_session_factory", None) if parent else None
        remember_table_layout(self.table, factory, "plugin-review-list-preview")
        layout.addWidget(self.table, 1)
        self.digest = QLabel("Preview to see the list's SHA-256.")
        self.digest.setObjectName("reviewedListDigest")
        self.digest.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.digest.setWordWrap(True)
        layout.addWidget(self.digest)
        self.status = QLabel("")
        self.status.setObjectName("reviewedListStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.preview_button = QPushButton("Preview")
        self.preview_button.setObjectName("reviewedListPreviewButton")
        self.preview_button.clicked.connect(self.start_preview)
        self.sign_button = QPushButton("Sign")
        self.sign_button.setObjectName("reviewedListSignButton")
        self.sign_button.setEnabled(False)
        self.sign_button.clicked.connect(self.start_signing)
        buttons.addButton(self.preview_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(self.sign_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.output.textChanged.connect(self._invalidate)
        self.resize(960, 560)

    @staticmethod
    def _with_button(field: QWidget, button: QPushButton) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(field, 1)
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        return holder

    # -- the choices ---------------------------------------------------------------------------

    def add_packages(self, paths: list[Path]) -> None:
        for path in paths:
            self.packages.addItem(str(path))
        self._invalidate()

    def add_author_keys(self, paths: list[Path]) -> None:
        for path in paths:
            self.author_keys.addItem(str(path))
        self._invalidate()

    def _choose_packages(self) -> None:
        names, _ = QFileDialog.getOpenFileNames(
            self, "Reviewed packages", "", "Plugin packages (*.mp3cplugin)"
        )
        self.add_packages([Path(name) for name in names])

    def _choose_author_keys(self) -> None:
        names, _ = QFileDialog.getOpenFileNames(
            self, "Authors' public keys", "", "Public keys (*.json)"
        )
        self.add_author_keys([Path(name) for name in names])

    def _choose_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder for the signed list")
        if folder:
            self.output.setText(folder)

    def _paths(self, widget: QListWidget) -> list[Path]:
        return [Path(widget.item(index).text()) for index in range(widget.count())]

    def _invalidate(self, *_: object) -> None:
        self.revision += 1
        self._preview = None
        self.sign_button.setEnabled(False)

    def target(self) -> Path | None:
        """The new folder the signed pair is published as (inside the chosen folder)."""

        folder = self.output.text().strip()
        return Path(folder) / f"reviewed-list-{self.sequence.value()}" if folder else None

    # -- preview and sign -------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def _run(self, action: Callable[[], object], done: Callable[[Any], None], text: str) -> None:
        if self.busy:
            return
        self.preview_button.setEnabled(False)
        self.sign_button.setEnabled(False)
        self.status.setText(text)
        thread = QThread(self)
        worker = _Worker(action)
        worker.moveToThread(thread)
        # Bound slots of this dialog, so each answer arrives on the GUI thread.
        worker.finished.connect(self._finished)
        worker.failed.connect(self._failed)
        self._thread, self._worker, self._done = thread, worker, done
        start_worker(thread, worker)

    def _release(self) -> Callable[[Any], None] | None:
        thread, worker, done = self._thread, self._worker, self._done
        self._thread = self._worker = self._done = None
        if thread is not None:
            release_worker(thread, worker)
        self.preview_button.setEnabled(True)
        return done

    @Slot(object)
    def _finished(self, result: object) -> None:
        done = self._release()
        if done is not None:
            done(result)

    @Slot(str)
    def _failed(self, reason: str) -> None:
        self._release()
        self._preview = None
        self.status.setText(f"Refused: {reason}")

    def start_preview(self) -> None:
        self._invalidate()
        packages, authors, sequence, issued = (
            self._paths(self.packages),
            self._paths(self.author_keys),
            self.sequence.value(),
            self.issued.text().strip(),
        )

        revision = self.revision

        def action() -> dict[str, Any]:
            keys = dict(read_public_key(path) for path in authors)
            return preview_list(packages, author_keys=keys, sequence=sequence, issued=issued)

        self._run(
            action, lambda preview: self._previewed(preview, revision), "Reading the packages…"
        )

    def _previewed(self, preview: dict[str, Any], revision: int | None = None) -> None:
        if revision is not None and revision != self.revision:
            # The choices changed while it read them: this preview describes earlier ones.
            self.status.setText("The choices changed while they were read; preview again.")
            return
        self._preview = preview
        self.table.setRowCount(len(preview["plugins"]))
        for row, item in enumerate(preview["plugins"]):
            values = (
                item["id"],
                item["version"],
                item["package_sha256"],
                item["component_sha256"],
                item["files_sha256"],
                item["author_key_id"],
                _permissions_text(item["permissions"]),
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value) if column else str(item["package"]))
                self.table.setItem(row, column, cell)
        self.digest.setText(
            f"List SHA-256: {preview['list_sha256']} (sequence {preview['sequence']}, issued "
            f"{preview['issued']})"
        )
        self.status.setText(
            f"{plural(len(preview['plugins']), 'plugin version')} would be signed. "
            "Check each one, then Sign."
        )
        self.sign_button.setEnabled(True)

    def start_signing(self) -> None:
        preview = self._preview
        target = self.target()
        if preview is None:
            self.status.setText("Preview first.")
            return
        if target is None:
            self.status.setText("Choose the folder for the signed list.")
            return
        packages, authors, sequence, issued = (
            self._paths(self.packages),
            self._paths(self.author_keys),
            self.sequence.value(),
            self.issued.text().strip(),
        )
        confirmation = str(preview["confirmation_id"])

        def action() -> dict[str, Any]:
            keys = dict(read_public_key(path) for path in authors)
            return self._keys.sign_list(
                packages,
                author_keys=keys,
                sequence=sequence,
                issued=issued,
                confirmation_id=confirmation,
                output=target,
            )

        self._run(action, self._signed, "Signing…")

    def _signed(self, signed: dict[str, Any]) -> None:
        self._preview = None
        self.status.setText(
            f"Signed with reviewer key {signed['reviewer_key_id']}: {signed['list']} and its "
            f"signature. List SHA-256 {signed['list_sha256']}."
        )

    def done(self, result: int) -> None:
        self._release()
        super().done(result)


class ReviewerSigningRow:
    """The Reviewer signing row: a note and the three buttons."""

    def __init__(self, keys: KeysFactory | None = None) -> None:
        self._keys_factory: KeysFactory = keys or SigningKeys
        self._keys: SigningKeys | None = None
        self.actions = QWidget()
        self.actions.setObjectName("pluginReviewerSigning")
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.note = QLabel(ROW_NOTE)
        self.note.setObjectName("pluginReviewerSigningNote")
        self.note.setWordWrap(True)
        self.note.setAccessibleName("Reviewer signing")
        set_search_terms(self.note, *_TERMS)
        layout.addWidget(self.note, 1)
        self.create_button = QPushButton(CREATE_TEXT)
        self.create_button.setObjectName("createReviewerKeyButton")
        self.create_button.setToolTip("Make the reviewer key in this computer's keyring, once.")
        self.create_button.clicked.connect(self.create_key)
        self.export_button = QPushButton(EXPORT_TEXT)
        self.export_button.setObjectName("exportReviewerKeyButton")
        self.export_button.setToolTip("Save the reviewer key's public half (never the key).")
        self.export_button.clicked.connect(self.export_key)
        self.sign_button = QPushButton(SIGN_TEXT)
        self.sign_button.setObjectName("signReviewedListButton")
        self.sign_button.setToolTip("Preview exactly what will be signed, then sign it.")
        self.sign_button.clicked.connect(self.open_signing)
        for button in (self.create_button, self.export_button, self.sign_button):
            set_search_terms(button, *_TERMS)
            layout.addWidget(button)
        self.dialog: ReviewedListDialog | None = None

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABEL, self.actions)

    def keys(self) -> SigningKeys:
        if self._keys is None:
            self._keys = self._keys_factory()
        return self._keys

    def _refused(self, title: str, exc: Exception) -> None:
        show_notice("warning", self.actions, title, str(exc))

    def _show_public(self, title: str, public: PublicKey, saved: Path | None = None) -> None:
        document = public.document()
        where = f"\n\nSaved to {saved}." if saved is not None else ""
        show_notice(
            "information",
            self.actions,
            title,
            f"Reviewer key {public.key_id}.\n\nTo pin it in the release, add this line to "
            f"REVIEWER_KEYS in application/plugin_trust.py:\n{document['pin']}{where}",
        )

    def create_key(self) -> PublicKey | None:
        answer = show_notice(
            "question",
            self.actions,
            "Create the reviewer key",
            CREATE_QUESTION,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
        try:
            public = self.keys().create("reviewer")
        except SigningError as exc:
            self._refused("Create the reviewer key", exc)
            return None
        self._show_public("Reviewer key created", public)
        return public

    def export_key(self) -> Path | None:
        try:
            public = self.keys().export("reviewer")
        except SigningError as exc:
            self._refused("Export the public key", exc)
            return None
        name, _ = QFileDialog.getSaveFileName(
            self.actions,
            "Export the reviewer's public key",
            "reviewer-public-key.json",
            "Public keys (*.json)",
        )
        if not name:
            return None
        path = Path(name)
        try:
            path.write_text(
                json.dumps(public.document(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            self._refused("Export the public key", exc)
            return None
        self._show_public("Public key exported", public, path)
        return path

    def open_signing(self) -> ReviewedListDialog:
        if self.dialog is None:
            self.dialog = ReviewedListDialog(self.keys(), self.actions.window())
        self.dialog.show()
        self.dialog.raise_()
        return self.dialog


__all__ = [
    "COLUMNS",
    "CREATE_TEXT",
    "EXPORT_TEXT",
    "ROW_LABEL",
    "SIGN_TEXT",
    "ReviewedListDialog",
    "ReviewerSigningRow",
]

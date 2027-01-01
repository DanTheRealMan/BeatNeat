"""Prepare the missing settings in one draft. Only Settings Save persists them."""

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.repositories import RootRepository
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_pages as pages
from beatneat.ui.closing import accepted
from beatneat.ui.local_choices import Suggestions, matching
from beatneat.ui.recovery_suggestion import suggested_undo_folder
from beatneat.ui.removal_recovery import recovery_folder_outside_library

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


def missing(settings: UserSettings) -> dict[str, str]:
    needs = {}
    if not settings.full_auto_processing_enabled:
        needs["full_auto_processing_enabled"] = auto.ENABLE()
    if not settings.online_lookup_enabled:
        needs["online_lookup_enabled"] = auto.ONLINE()
    if not settings.embed_artwork:
        needs["embed_artwork"] = auto.COVERS()
    if not settings.backup_directory:
        needs["backup_directory"] = auto.RECOVERY()
    return needs


def recovery_input(parent: QWidget, roots: list[Path], known: list[Path]) -> QLineEdit:
    edit = QLineEdit(parent)
    edit.setAccessibleName(auto.RECOVERY())
    edit.setMinimumWidth(210)
    # Consult only explicit directory hints, once. Never enumerate the typed path.
    folders = [
        str(p)
        for p in dict.fromkeys(known)
        if p.is_absolute() and p.is_dir() and recovery_folder_outside_library(p, roots)
    ]
    Suggestions(edit, lambda query: matching(query, folders))
    return edit


def ask(window: "MainWindow") -> bool:
    controls = window.settings_controls
    draft = window._user_settings.model_copy(
        update={
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": controls.online_lookup_setting.isChecked(),
            "embed_artwork": controls.artwork_write_settings.values()["embed_artwork"],
            "backup_directory": controls.backup_directory_setting.text().strip(),
        }
    )
    needs = missing(draft)
    if not needs:
        return True
    dialog = QDialog(window)
    dialog.setWindowTitle(auto.AUTO_SETUP())
    layout = QVBoxLayout(dialog)
    note = QLabel(auto.SETUP_NOTE(needs=", ".join(needs.values())))
    note.setWordWrap(True)
    layout.addWidget(note)
    with window._session_factory() as session:
        roots = [root.path for root in RootRepository(session).list_roots()]
    suggested = None if draft.backup_directory else suggested_undo_folder(roots, window._data_dir)
    known = [suggested] if suggested else []
    if not draft.backup_directory and window._user_settings.backup_directory:
        known.append(Path(window._user_settings.backup_directory))
    if not draft.backup_directory and window._data_dir is not None:
        known.append(window._data_dir / "Recovery")
    folder = recovery_input(dialog, roots, known)
    if not draft.backup_directory:
        folder.setText(str(suggested) if suggested else "")
        layout.addWidget(QLabel(auto.RECOVERY()))
        row = QHBoxLayout()
        row.addWidget(folder, 1)
        browse = QPushButton(pages.AUTO_RECOVERY_BROWSE())
        browse.setAutoDefault(False)

        def pick() -> None:
            chosen = QFileDialog.getExistingDirectory(dialog, auto.RECOVERY(), folder.text())
            if chosen:
                folder.setText(chosen)
                folder.setFocus()

        browse.clicked.connect(pick)
        row.addWidget(browse)
        layout.addLayout(row)
    else:
        folder.hide()
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No
    )
    buttons.button(QDialogButtonBox.StandardButton.No).setDefault(True)

    def accept() -> None:
        path = Path(folder.text().strip())
        if not draft.backup_directory and (
            not path.is_absolute()
            or path.is_file()
            or not recovery_folder_outside_library(path, roots)
        ):
            note.setText(auto.OUTSIDE())
            folder.setFocus()
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        if not accepted(dialog):
            return False
        if not draft.backup_directory:
            controls.backup_directory_setting.setText(folder.text().strip())
        if not draft.embed_artwork:
            covers = controls.artwork_write_settings
            covers.set_values(
                window._user_settings.model_copy(update={**covers.values(), "embed_artwork": True})
            )
        controls.online_lookup_setting.setChecked(True)
        return True
    finally:
        dialog.deleteLater()

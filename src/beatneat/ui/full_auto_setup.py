"""Prepare the missing settings in one draft. Only Settings Save persists them."""

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

from beatneat.config import UserSettings
from beatneat.db.repositories import RootRepository
from beatneat.ui import messages_full_auto as auto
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
    dialog.setWindowTitle(auto.SETUP())
    layout = QVBoxLayout(dialog)
    note = QLabel(auto.SETUP_NOTE(needs=", ".join(needs.values())))
    note.setWordWrap(True)
    layout.addWidget(note)
    with window._session_factory() as session:
        roots = [root.path for root in RootRepository(session).list_roots()]
    folder = QLineEdit()
    if not draft.backup_directory:
        suggested = suggested_undo_folder(roots, window._data_dir)
        folder.setText(str(suggested) if suggested else "")
        folder.setAccessibleName(auto.RECOVERY())
        folder.setMinimumWidth(330)
        layout.addWidget(QLabel(auto.RECOVERY()))
        layout.addWidget(folder)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No
    )
    buttons.button(QDialogButtonBox.StandardButton.No).setDefault(True)

    def accept() -> None:
        path = Path(folder.text().strip())
        if not draft.backup_directory and (
            not path.is_absolute() or not recovery_folder_outside_library(path, roots)
        ):
            note.setText(auto.OUTSIDE())
            folder.setFocus()
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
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

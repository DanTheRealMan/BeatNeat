"""Offer an explicit recovery location before the first removal."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from beatneat import platform_paths
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.application.recovery_capacity import RecoveryCapacityError, recovery_disk_space
from beatneat.application.recovery_root_names import suggested_folder
from beatneat.application.volume_reachability import volume_roots
from beatneat.config import UserSettings
from beatneat.ui.notices import show_notice
from beatneat.ui.window_text import format_bytes


@dataclass(frozen=True, slots=True)
class RecoveryLocationChoice:
    folder: Path | None = None


def recovery_folder_outside_library(folder: Path, roots: Sequence[Path]) -> bool:
    """Keep the recovery folder outside and separate from every music root."""

    if not folder.is_absolute():
        return False
    try:
        target = folder.resolve(strict=False)
        related = [root.resolve(strict=False) for root in roots]
    except (OSError, RuntimeError):
        return False
    return all(
        not target.is_relative_to(root) and not root.is_relative_to(target) for root in related
    )


def suggest_recovery_folder(paths: Sequence[Path], roots: Sequence[Path]) -> Path | None:
    """Suggest a single library volume, when its root permits a separate recovery directory."""

    volumes = volume_roots(path for path in paths if path.is_absolute())
    if len(volumes) != 1:
        return None
    volume = volumes[0]
    folder = suggested_folder(volume, retained=platform_paths.retained_legacy_data_root())
    if recovery_folder_outside_library(folder, roots):
        return folder
    return None


def recovery_limit_text(settings: UserSettings) -> str:
    mode = settings.recovery_limit_mode
    if mode != "disabled" and settings.recovery_limit_sizing == "follow_proposal":
        return (
            "Recovery capacity rule: follow the recommendation based on "
            f"{settings.recovery_limit_proposal_share_percent}% of the volume's free space"
        )
    limits: list[str] = []
    if mode in {"file_count", "both"}:
        limits.append(f"{settings.recovery_max_file_count:,} files")
    if mode in {"disk_space", "both"}:
        limits.append(format_bytes(settings.recovery_max_bytes))
    return "Recovery capacity rule: " + (" and ".join(limits) if limits else "no fixed limit")


def choose_recovery_location(
    parent: QWidget,
    paths: Sequence[Path],
    roots: Sequence[Path],
    *,
    capacity_rule: str,
) -> RecoveryLocationChoice | None:
    """Return the location the user explicitly chose. An empty folder means Recycle Bin."""

    dialog = show_notice("box", parent)
    dialog.setWindowTitle("Choose where removed files go")
    dialog.setText("Choose a recovery folder to restore verified removal batches from Activity.")
    suggested = suggest_recovery_folder(paths, roots)
    suggested_button = None
    notes = [capacity_rule]
    if suggested is not None:
        try:
            _, free_bytes = recovery_disk_space(suggested)
        except (OSError, RecoveryCapacityError):
            notes.append(f"Free space could not be read on {suggested.parent}.")
        else:
            notes.append(f"{format_bytes(free_bytes)} free on {suggested.parent}")
            suggested_button = dialog.addButton(
                f"Use {suggested}", QMessageBox.ButtonRole.AcceptRole
            )
    dialog.setInformativeText("\n".join(notes))
    alternate = dialog.addButton("Choose another folder…", QMessageBox.ButtonRole.ActionRole)
    recycle_button = None
    if paths and all(not is_network_path(path) for path in paths):
        recycle_button = dialog.addButton(
            "Use the Windows Recycle Bin instead (no app Undo)",
            QMessageBox.ButtonRole.ActionRole,
        )
    cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(cancel)
    dialog.exec()
    clicked = dialog.clickedButton()
    if clicked is None or clicked is cancel:
        return None
    if clicked is suggested_button:
        return RecoveryLocationChoice(suggested)
    if clicked is recycle_button:
        return RecoveryLocationChoice()
    if clicked is alternate:
        selected = QFileDialog.getExistingDirectory(
            parent, "Choose a recovery folder", str(suggested.parent) if suggested else ""
        )
        if selected:
            folder = Path(selected)
            if recovery_folder_outside_library(folder, roots):
                return RecoveryLocationChoice(folder)
            show_notice(
                "warning",
                parent,
                "Choose a separate folder",
                "Choose a recovery folder outside the Library.",
            )
    return None

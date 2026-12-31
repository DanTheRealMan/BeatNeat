"""One editable starting point for setup and tools that need Undo copies."""

from collections.abc import Sequence
from pathlib import Path

from beatneat.ui.removal_recovery import recovery_folder_outside_library, suggest_recovery_folder


def suggested_undo_folder(roots: Sequence[Path], data_dir: Path | None) -> Path | None:
    """Suggest only a separate folder. Nothing is created or reserved here."""
    if roots and (suggestion := suggest_recovery_folder(roots, roots)) is not None:
        return suggestion
    if data_dir is not None:
        fallback = data_dir / "Recovery"
        if recovery_folder_outside_library(fallback, roots):
            return fallback
    return None

"""The guided installer's data checks, using only the standard library."""

from __future__ import annotations

from pathlib import Path

from beatneat.data_folders import DataFolderStartupError, choose_data_folder, ensure_data_folder
from beatneat.installer.environment import Locations
from beatneat.installer.launcher import source_package
from beatneat.installer.options import AnswersError


def require_folder_support(locations: Locations, source: Path, version: str) -> None:
    """An older setup cannot start the target's own doctor to find this out.

    Check the selected source for support, including source builds that haven't
    acquired the next release number yet.
    """
    if locations.app_data_dir != locations.data_families[1]:
        return
    support = source_package(source / "src") / "data_folders.py"
    if support.is_symlink() or not support.is_file():
        raise AnswersError(
            f"Version {version} cannot open your BeatNeat data folder at "
            f"{locations.app_data_dir}. Keep a version that supports this folder."
        )


def prepare_database_folder(locations: Locations) -> None:
    """Recheck the choice at the point of use, before opening or reserving a database."""
    folder = locations.app_data_dir
    if choose_data_folder(*locations.data_families).path != folder:
        raise DataFolderStartupError("The selected data folder changed. Run setup again.")
    ensure_data_folder(folder)

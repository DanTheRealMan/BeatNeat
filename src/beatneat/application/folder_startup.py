"""Bind one library before starting a worker, loading SQLite or publishing a server."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from beatneat import data_folders, platform_paths
from beatneat.data_folders import DataFolderStartupError, FolderChoiceRequired

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

# Both library questions need a start without a server. Takeover alone normally
# restarts the server on close. Only the open desktop can verify and stop it.
SERVER_STOP_STEPS = (
    "1. Click Read-only in the top bar. Choose “Check the server” if offered. "
    "If the server answers on this computer, choose “Take over writing…” and then "
    "“Wait until idle, then take over”. Otherwise, stop the server where it runs.\n"
    "2. Once you can save changes, open Settings > Automation > Automation access > Advanced. "
    "Set “After a take-over, on close” to “Leave it stopped”. If you changed it, "
    "review the changes and click Save.\n"
    "3. Close BeatNeat. Open just the desktop again without signing out. "
    "You can change the setting back later."
)


def _ask_desktop(problem: FolderChoiceRequired) -> tuple[Path | None, QApplication]:
    from beatneat.ui.folder_choice import ask_desktop

    return ask_desktop(problem)


def ask_at_clean_start(old: Path, new: Path) -> QApplication | None:
    """Before our own shared lock, honor only an explicit request from Home."""
    from beatneat.application.other_library import ask_if_free

    application = None

    def choose(problem: FolderChoiceRequired) -> Path | None:
        nonlocal application
        answer, application = _ask_desktop(problem)
        return answer

    # A busy location leaves the question pending. Home explains how to try again.
    ask_if_free(old, new, choose)
    return application


def _inform_desktop(text: str, *, error: bool) -> QApplication:
    from beatneat.ui.folder_choice import inform_desktop

    return inform_desktop(text, error=error)


def _show_once(marker: Path, notice: str) -> QApplication | None:
    data_folders.verify_file_location(marker)
    try:
        with marker.open("xb"):
            pass
    except FileExistsError:
        return None
    except OSError:
        # A notice should not prevent starting a usable library.
        pass
    return _inform_desktop(notice, error=False)


def read_only_launch(options: list[str]) -> bool:
    return (
        options[:1] in (["doctor"], ["database-backup"], ["--native-uninstall-check"])
        or options[:2] == ["automation", "drain"]
        or (options[:3] == ["plugin", "sandbox", "remove"] and "--uninstall" in options)
    )


def _prepare(options: list[str]) -> tuple[bool, QApplication | None]:
    legacy, current = platform_paths.platform_data_families()
    old, new = legacy.data_dir, current.data_dir
    application = None
    explicit_choice = False
    blocked = False
    automatic = False
    read_only = read_only_launch(options)
    try:
        choice = data_folders.choose_data_folder(
            old, new, desktop=not options, remember=not read_only
        )
        selected, notice = choice.path, choice.notice
        blocked = choice.blocked_old_name
        automatic = bool(choice.automatic)
    except FolderChoiceRequired as exc:
        if options:
            raise
        chosen, application = _ask_desktop(exc)
        if chosen is None:
            return False, application
        if not any(item.path == chosen and not item.reason for item in (exc.legacy, exc.current)):
            raise DataFolderStartupError("BeatNeat could not verify both data folders.") from exc
        selected, notice = chosen, ""
        explicit_choice = not (exc.legacy.reason or exc.current.reason)
    paths = legacy if selected == old else current
    # Diagnostics, backups and uninstall keep the shared lock and placement probes.
    # Only an empty lock in an existing directory may remain. Never create a choice,
    # old-name blocker, directory, database, token or connection file for a check.
    if not read_only or selected.is_dir():
        data_folders.ensure_data_folder(selected)
        if not read_only or paths.cache_dir.is_dir():
            data_folders.ensure_folder_location(paths.cache_dir)
        # Discovery lives one level above the versioned data directory. Check existing files
        # as well as the write destination: Windows may overlay only part of a directory.
        for name in (
            "automation-api.json",
            "automation-api-token.txt",
            "automation-api-playback-token.txt",
        ):
            data_folders.verify_file_location(selected.parent / name)
        if not read_only:
            data_folders.ensure_folder_location(selected.parent)
            if explicit_choice:
                data_folders.remember_data_folder(old, new, selected)
    platform_paths.admit_platform_paths(
        paths, retained_root=False, blocked_old_name=blocked, automatic=automatic and not options
    )
    if blocked:
        message = platform_paths.library_location_notice()
        if not options:
            application = _show_once(selected / ".library-location-notice", message)
        elif options[:2] in (["automation", "api"], ["automation", "mcp"]):
            import logging

            logging.getLogger(__name__).warning(message)
    elif notice and not options:
        application = _show_once(selected / ".other-library-notice", notice)
    elif (
        options[:2] in (["automation", "api"], ["automation", "mcp"])
        and not automatic
        and old.is_dir()
        and new.is_dir()
        and data_folders._remembered(old, new) is None
    ):
        import logging

        logging.getLogger(__name__).warning(
            "No library choice is saved. The server is using %s. "
            "Restart the server after choosing a library in the desktop.",
            selected,
        )
    return True, application


def prepare_folder(options: list[str]) -> tuple[bool, QApplication | None]:
    """Only a desktop may ask a person. No launch can start or resume a data move."""
    try:
        return _prepare(options)
    except DataFolderStartupError as exc:
        if not options:
            _inform_desktop(str(exc), error=True)
        raise

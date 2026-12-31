"""Use the normal Plex comparison only for files a completed Undo restored."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.ui import messages_tools_plex as text

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.ui.main_window import MainWindow


def compare_label() -> str:
    return text.ACTIVITY_SYNC_NAME()


def follows_by_itself(settings: UserSettings) -> bool:
    """Whether the automatic update takes restored files: it compares them with Plex and sends
    the values that differ, as Sync to Plex does. That reaches a field in spite of its lock. The
    lock stays: a sync locks what it sends, and no journal says who locked a song's field first."""

    from beatneat.ui.plex_sync_controller import automatic_setup_gap

    return settings.plex_sync_mode == "automatic" and automatic_setup_gap(settings) is None


def question(window: MainWindow) -> tuple[str, ...]:
    settings = window._user_settings
    if not settings.plex_enabled:
        return ()
    if follows_by_itself(settings):
        return (text.PLEX_UNDO_AUTO(),)
    return (text.PLEX_UNDO_MANUAL(),)


def restored_pairs(document: Mapping[str, object]) -> tuple[tuple[Path, Path], ...]:
    """Use only verified Undo members. Refused and pending files never supply a path. A stopped
    Undo names the files that it had put back by then, and those count too."""
    restored: dict[Path, Path] = {}
    entries = document.get("undone")
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, Mapping):
                continue
            source, target = item.get("source"), item.get("target")
            if isinstance(source, str) and source and isinstance(target, str) and target:
                # The same song may have moved more than once, newest Undo first.
                restored[Path(source)] = restored.pop(Path(target), Path(target))
        return tuple(restored.items())
    paths = document.get("restored")
    if isinstance(paths, list):  # the Undo of a tag edit or a tag repair, which moves no file
        return tuple((Path(path), Path(path)) for path in paths if isinstance(path, str) and path)
    if document.get("cancelled") or document.get("status") in ("failed", "cancelled"):
        return ()
    members = document.get("member_receipts")
    for member in members if isinstance(members, list) else [document]:
        if not isinstance(member, Mapping):
            continue
        parent = member.get("parent_receipt")
        if isinstance(parent, Mapping):
            source, target = parent.get("source_path"), parent.get("target_path")
            if isinstance(source, str) and source and isinstance(target, str) and target:
                restored[Path(source)] = Path(target)
    return tuple(restored.items())


def after_restore(
    window: MainWindow, restored: Iterable[tuple[Path, Path]]
) -> tuple[str, Callable[[], None] | None]:
    """Pairs are (restored file, path before Undo). Never use the current selection."""
    pairs = tuple(restored)
    paths = tuple(dict.fromkeys(path for path, _ in pairs))
    settings = window._user_settings
    if not paths or not settings.plex_enabled:
        return "", None
    files = ", ".join(path.name for path in paths[:3])
    if len(paths) > 3:
        files = text.PLEX_UNDO_MORE(file=files, n=len(paths) - 3)
    controller = window.plex_sync_controller
    if follows_by_itself(settings):
        moved = [(path, old) for path, old in pairs if str(path) != str(old)]
        controller.queue_automatic_plex_sync(
            paths,
            scan_required=bool(moved),
            former_paths=tuple(old for path, old in moved if path.parent != old.parent),
            pending_discovery=tuple(path for path, _ in moved),
        )
        note = text.PLEX_UNDO_QUEUED(files=files)
    else:
        note = text.PLEX_UNDO_LEFT(files=files)
    return " " + note, lambda: controller.open_sync_page("tracks", paths)

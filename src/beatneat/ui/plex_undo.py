"""Explain and queue the Plex checks for exactly the files Undo restored."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.ui import messages_pages
from beatneat.ui import messages_tools_plex as text

if TYPE_CHECKING:
    from beatneat.config import UserSettings
    from beatneat.ui.main_window import MainWindow


def field_name(field: str) -> str:
    from beatneat.ui import review_messages as words

    names = {
        "title": words.FIELD_TITLE,
        "originalTitle": words.FIELD_ARTIST,
        "artist.title": text.PLEX_SYNC_ALBUM_ARTIST,
        "album.title": words.FIELD_ALBUM,
        "originallyAvailableAt": text.PLEX_SYNC_DATE,
        "titleSort": text.PLEX_ARTISTS_SORT_TITLE,
    }
    return names[field]() if field in names else field


def value_and_lock(value: str, locked: bool) -> str:
    lock = text.PLEX_ARTISTS_LOCKED() if locked else text.PLEX_ARTISTS_UNLOCKED()
    return f"{value} · {lock}" if value else lock


def field_result(result: Mapping[str, object]) -> str:
    left = result.get("left")
    details = []
    if isinstance(left, list) and left:
        labels = [f"{field['item']} · {field_name(field['field'])}" for field in left[:20]]
        if len(left) > len(labels):
            labels.append(f"+{len(left) - len(labels)}")
        details.append(text.PLEX_LOCK_LEFT(fields=", ".join(labels)))
    if result.get("unknown"):
        details.append(text.PLEX_LOCK_UNKNOWN())
    return " ".join(details) or text.PLEX_LOCK_DONE()


def compare_label() -> str:
    return text.ACTIVITY_SYNC_NAME()


def follows_by_itself(settings: UserSettings) -> bool:
    """Only an automatic connection follows a file Undo without another question."""

    from beatneat.ui.plex_sync_controller import automatic_setup_gap

    return settings.plex_sync_mode == "automatic" and automatic_setup_gap(settings) is None


def question(window: MainWindow) -> tuple[str, ...]:
    settings = window._user_settings
    if not settings.plex_enabled:
        return ()
    if settings.plex_sync_mode == "prepare":
        return (messages_pages.CONTENT_PREPARE_NOTE(),)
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
    if settings.plex_sync_mode == "prepare":
        return " " + messages_pages.CONTENT_PREPARE_NOTE(), None
    if follows_by_itself(settings):
        controller.queue_field_undo(pairs)
        note = text.PLEX_UNDO_QUEUED(files=files)
    else:
        note = text.PLEX_UNDO_LEFT(files=files)
    return " " + note, lambda: controller.open_sync_page("tracks", paths)

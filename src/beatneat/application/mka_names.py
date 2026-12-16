"""Audio-only Matroska under the names media servers skip (0.8.62, ``matroska_rename_to_mka``).

Plex, Jellyfin, Emby and Navidrome were checked with test files: none of them adds a ``.webm``
file or an audio-only ``.mkv`` file to a music library, and each adds the same file named
``.mka`` with every tag. WebM is Matroska, so the new name is enough: no byte changes. Lidarr
takes no Matroska file under any name.

While ``matroska_rename_to_mka`` is on, ``library.content_mismatch.audit`` proposes the ``.mka``
name of each ``.webm`` and ``.mkv`` Library file whose every track is audio, and
``library.content_mismatch.rename`` renames it (``automation/content_mismatch_operations``: the
filename-only transaction, with its verified backup, journal and Undo, the Plex playlist and
user-data carry and the media servers' refresh of the old and new paths). This module holds
what the proposal, the setting's notes and the Library's note share: the names, the servers
and their words, and the Library's count of such names. No widgets and no media reads.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePath
from typing import TYPE_CHECKING, Final

from sqlalchemy import func, or_, select

from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.models import InventoryRecordModel

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.config import UserSettings
    from beatneat.domain.library import InventoryFilter

MKA_SUFFIX: Final = ".mka"
# The extensions whose audio-only files are proposed the .mka name (compared ignoring case).
RENAMED_SUFFIXES: Final[frozenset[str]] = frozenset({".webm", ".mkv"})
# The media servers checked to skip those extensions in a music library, by settings key.
SKIPPING_SERVERS: Final[dict[str, str]] = {
    "plex": "Plex",
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "navidrome": "Navidrome",
}
SETTING_LABEL: Final = "Matroska: rename audio-only WebM and MKV to .mka"
SETTING_PATH: Final = f"Settings > Audio and formats > Formats and conversion > {SETTING_LABEL}"
# The proposal's reason, as Review and the tool show it.
REASON: Final = (
    "Audio only: Plex, Jellyfin, Emby and Navidrome skip .webm and .mkv files and add the same "
    "file named .mka. Only the extension changes."
)
NEW_ITEM_NOTE: Final = (
    "A media server may list the renamed file as a new item: its Plex playlist entries, stars "
    "and plays follow it, and other servers are told the old and new paths."
)


def is_renamed_name(path: str | PurePath) -> bool:
    """Whether ``path`` ends in an extension that is proposed the .mka name (.webm, .mkv)."""

    return PurePath(path).suffix.casefold() in RENAMED_SUFFIXES


def mka_path[PathType: PurePath](path: PathType) -> PathType:
    """``path`` in its folder with the same stem and the .mka extension."""

    return path.with_name(path.stem + MKA_SUFFIX)


def configured_skipping_servers(settings: UserSettings) -> tuple[str, ...]:
    """The names of the media servers set up here (enabled) that skip .webm and .mkv files."""

    enabled = {
        "plex": settings.plex_enabled,
        "jellyfin": settings.media_server_jellyfin.enabled,
        "emby": settings.media_server_emby.enabled,
        "navidrome": settings.media_server_navidrome.enabled,
    }
    return tuple(label for key, label in SKIPPING_SERVERS.items() if enabled[key])


def _joined(names: Sequence[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def settings_note(server: str) -> str:
    """The note beside a media server's connection in Settings (``server``: its name)."""

    return (
        f"{server} skips .webm files and audio-only .mkv files and adds them named .mka. "
        f"{SETTING_PATH} proposes that name for each of them, with a preview and Undo."
    )


def noted_names(session: Session, inventory_filter: InventoryFilter, settings: UserSettings) -> int:
    """How many current Library files of ``inventory_filter`` end in .webm or .mkv, counted only
    while a media server set up here skips them and ``matroska_rename_to_mka`` is off (else 0:
    the Library's note is not shown). One count of the inventory's file names."""

    if settings.matroska_rename_to_mka or not configured_skipping_servers(settings):
        return 0
    record = InventoryRecordModel
    name = func.lower(record.filename)
    found = session.scalar(
        select(func.count())
        .select_from(record)
        .where(
            *scope_expressions(inventory_filter),
            or_(*(name.like(f"%{suffix}") for suffix in sorted(RENAMED_SUFFIXES))),
        )
    )
    return int(found or 0)


def library_note(servers: Sequence[str], count: int) -> str:
    """The Library's note: ``count`` .webm and .mkv files that ``servers`` skip."""

    noun = "file" if count == 1 else "files"
    verb = "skips" if len(servers) == 1 else "skip"
    return (
        f"{_joined(servers)} {verb} the {count:,} .webm and .mkv {noun} here. Turn on "
        f"{SETTING_PATH} to have each audio-only one proposed the .mka name, which "
        f"{'it adds' if len(servers) == 1 else 'they add'}: Tools > Audio files > Files named "
        "as another format."
    )


__all__ = [
    "MKA_SUFFIX",
    "NEW_ITEM_NOTE",
    "REASON",
    "RENAMED_SUFFIXES",
    "SETTING_LABEL",
    "SETTING_PATH",
    "SKIPPING_SERVERS",
    "configured_skipping_servers",
    "is_renamed_name",
    "library_note",
    "mka_path",
    "noted_names",
    "settings_note",
]

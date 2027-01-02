"""The Tools catalog's exact-file routes. A folder or artist is never an exact selection."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from beatneat.ui import messages_pages as msg
from beatneat.ui.tool_model import ToolFilter

FILE_AUDITS: Final = frozenset(
    {
        "release_ids",
        "comment_frames",
        "credits",
        "content_mismatch",
        "rolled_back_approvals",
        "backup_compare",
    }
)
SONG_TOOLS: Final = FILE_AUDITS | {
    "plex_sync",
    "playlists",
    "sound_workshop",
    "split_album",
    "plex_sidecars",
    "research",
    "cover_only",
    "cover_facts",
    "musicbrainz_recheck",
    "genres",
    "look_alikes",
    "changed_files",
    "integrity",
    "decode_verify",
    "audio_leveling",
    "audio_trim",
    "tempo_key",
    "mood",
    "repair_files",
    "lossless",
}
EXCEPTIONS: Final = {
    "plex_artists": msg.LIBRARY_SERVER_SCOPE,
    "album_duplicates": msg.LIBRARY_ARTIST_HINT,
    "media_servers": msg.LIBRARY_SERVER_SCOPE,
    "artist_names": msg.LIBRARY_ARTIST_HINT,
    "missing_albums": msg.LIBRARY_ARTIST_HINT,
    "folder_art": msg.LIBRARY_FOLDER_HINT,
}


class FileSelection:
    """A fresh adapter owns the snapshot. The default catalog adapter never acquires it."""

    selected_files: tuple[Path, ...] = ()

    def named_files(self, query: Mapping[str, Any] | None) -> tuple[Path, ...]:
        if (query or {}).get("target") != "selected":
            return ()
        if not self.selected_files:
            from beatneat.ui import review_messages as words

            raise ValueError(words.LIBRARY_MENU_SOME())
        return self.selected_files

    def whole_scope(self, query: Mapping[str, Any]) -> bool:
        return query.get("target") != "selected" and not str(query.get("folder") or "").strip()


def for_tracks(template: Any, paths: tuple[Path, ...]) -> Any:
    adapter = type(template)()
    adapter.selected_files = paths
    other = msg.LIBRARY_SCOPE_OTHER()
    notes: tuple[str, ...] = ()
    if adapter.key == "backup_compare":
        from beatneat.ui import messages_tools_audio as audio

        # Both commands operate on the whole Library or the last restore.
        adapter.options = ()
        adapter.actions = ()
        other = audio.BACKUPS_SCOPE()
        notes = (audio.BACKUPS_SELECTED(), audio.BACKUPS_HELP_SCOPE())
        adapter.start_text = ""
    adapter.filters = (
        ToolFilter(
            "target",
            msg.LIBRARY_OPEN_IN_TOOL(),
            "cards",
            choices=(
                (msg.LIBRARY_SCOPE_NAMED(count=len(paths)), "selected"),
                (other, "all"),
            ),
            choices_are_data=True,
            notes=notes,
        ),
        *adapter.filters,
    )
    return adapter

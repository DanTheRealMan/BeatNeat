"""The Tools catalog's exact-file routes. A folder or artist is never an exact selection."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from beatneat.ui import messages_pages as msg
from beatneat.ui.tool_model import ToolFilter

FILE_AUDITS: Final = frozenset(
    {"release_ids", "comment_frames", "credits", "content_mismatch", "rolled_back_approvals"}
)
SONG_TOOLS: Final = FILE_AUDITS | {
    "plex_sync",
    "plex_playlists",
    "plex_sidecars",
    "research",
    "cover_only",
    "cover_facts",
    "musicbrainz_recheck",
    "genres",
    "look_alikes",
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
    "plex_artists": "Merges artists across the server.",
    "album_duplicates": "Compares whole albums on the server.",
    "plex_playlist_repeats": "Operates on a saved playlist.",
    "media_servers": "Server configuration and library maintenance.",
    "artist_names": "Changes an artist across recordings.",
    "missing_albums": "Searches an artist's catalog.",
    "folder_art": "Writes a shared folder picture.",
    "changed_files": "The saved scan compares folders.",
    "backup_compare": "The comparison indexes complete backup roots.",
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
    adapter.filters = (
        ToolFilter(
            "target",
            msg.LIBRARY_OPEN_IN_TOOL(),
            "cards",
            choices=(
                (msg.LIBRARY_SCOPE_NAMED(count=len(paths)), "selected"),
                (msg.LIBRARY_SCOPE_OTHER(), "all"),
            ),
            choices_are_data=True,
        ),
        *adapter.filters,
    )
    return adapter

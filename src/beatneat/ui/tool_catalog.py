"""Every maintenance tool the desktop offers, in Tools' groups (0.8.9, Activity and Tools).

``TOOL_GROUPS`` supplies the six directory sections in display order. Each entry retains its
original registration group for compatibility. A tool is either on the
shared tool page (``ui/tool_run.py``; its adapter is in ``ADAPTERS``) or opens today's window or
action from its group (``opens``). Nothing here invents a tool: every entry is a window or an
action the desktop already had (the automation operations are the inventory).

0.9.9: each group registers its tools in one file: ``tools_open_plex.py``, ``tools_open_tags.py``
and ``tools_open_audio.py`` (``*_TOOLS`` are the adapters, ``*_OPENERS`` what the other keys
open). The adapters are in ``ui/tool_adapters_tags.py``,
``ui/tool_adapters_duplicates.py``, ``ui/tool_adapters_folder_art.py`` and the files named after
one tool; the helpers they share are in ``ui/tool_common.py``.

``TOOL_ALIASES`` keeps an old key opening after two tools became one: a saved last check, a
check-up result, a search action or an Activity row can still name it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available
from beatneat.automation.mood_operations import mood_tool_name
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool
from beatneat.ui.artist_names_tool import ALPHABET_LOOKUP, ArtistNamesTool
from beatneat.ui.content_mismatch_tool import ContentMismatchTool
from beatneat.ui.earlier_writes_tools import CommentFramesTool, CreditsTool
from beatneat.ui.media_servers_page import (
    JRIVER_PLACES,
    KODI_CLEAN,
    KODI_COVERS,
    KODI_PLAYLISTS,
    REFRESH,
    TASK,
)
from beatneat.ui.plex_artists_tool import PlexArtistsTool
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_common import (
    MAX_FILES,
    change_rows,
    refused_lines,
    value_text,
)
from beatneat.ui.tool_run import (
    step_names,
)
from beatneat.ui.tools_open_audio import AUDIO_TOOLS
from beatneat.ui.tools_open_plex import PLEX_TOOLS
from beatneat.ui.tools_open_tags import TAG_TOOLS


@dataclass(frozen=True, slots=True)
class ToolShortcut:
    """An exact search phrase that opens a specific mode of the matching tool."""

    phrase: Message
    action: str


@dataclass(frozen=True, slots=True)
class ToolEntry:
    """One tool in the list: its words, its group, and how it opens."""

    key: str
    name: str
    what: str
    # Stable registration family. Only ToolGroup.tools determines placement.
    group: str
    # "run": a shared Tools page; "page", "dialog" or "settings": an existing opener.
    opens: str
    help_topic: str
    requires_plex: bool = False
    search_aliases: tuple[str, ...] = ()
    # 0.9.9: which of these words name one task of the tool, and the key that opens it
    # (``TOOL_ALIASES``).
    alias_keys: Mapping[str, str] = field(default_factory=dict, hash=False)
    # 0.8.58: False for a tool that writes nothing (no file, tag or Plex change): it shows the
    # three read-only steps (``tool_run.step_names``) instead of the five.
    writes: bool = True
    shortcut: ToolShortcut | None = None


def tool_steps(key: str) -> tuple[str, ...]:
    """The steps the catalog's tool ``key`` shows, from its ``writes`` declaration."""

    return step_names(writes=TOOLS_BY_KEY[key].writes)


@dataclass(frozen=True, slots=True)
class ToolGroup:
    key: str
    name: str
    note: str
    tools: tuple[ToolEntry, ...]


# Words for a task of Media servers. The names of the four tools it took in are among them.
_SERVER_TASKS: Final[dict[str, str]] = {
    "Refresh media servers": "media_servers_refresh",
    "Kodi library": "kodi_library",
    "Kodi clean": "kodi_library",
    "Clean library": "kodi_library",
    "Kodi album covers": "kodi_album_covers",
    "Kodi covers": "kodi_album_covers",
    "Kodi album art": "kodi_album_covers",
    "folder.jpg": "kodi_album_covers",
    "Kodi cover files": "kodi_album_covers",
    "Kodi playlists": "kodi_playlists",
    "Kodi saved playlists": "kodi_playlists",
    "Kodi playlist repair": "kodi_playlists",
    "JRiver playlists": "jriver_playlists",
    "JRiver playlist repair": "jriver_playlists",
    "Smartlist": "jriver_playlists",
}

# The same for Playlists: the names and words of the two tools it took in.
_PLAYLIST_TASKS: Final[dict[str, str]] = {
    words.DIR_BUILD.text: "plex_playlists",
    words.DIR_REPEATS.text: "plex_playlist_repeats",
    "Plex playlists": "plex_playlists",
    "Rule-based playlists": "plex_playlists",
    "Recently fixed": "plex_playlists",
    "Navidrome playlist file": "plex_playlists",
    "BPM key mood": "plex_playlists",
    "Plex playlist repeats": "plex_playlist_repeats",
    "Repeated tracks": "plex_playlist_repeats",
    "Playlist duplicate entries": "plex_playlist_repeats",
}

TOOL_GROUPS: Final[tuple[ToolGroup, ...]] = (
    ToolGroup(
        "covers",
        words.DIR_COVERS.text,
        "",
        (
            ToolEntry(
                "cover_facts",
                "Read cover facts",
                "Read each track's embedded picture for Albums' small and mixed covers; read-only",
                "tags",
                "run",
                "cover-facts",
                writes=False,
            ),
            ToolEntry(
                "folder_art",
                "Folder artwork",
                "Compare folder covers, move shared images to the recovery folder and repair "
                "Plex posters",
                "tags",
                "run",
                "plex",
            ),
            ToolEntry(
                "cover_only",
                "Write a cover",
                "Review current and new front covers for selected tracks and albums",
                "tags",
                "run",
                "cover-only",
            ),
        ),
    ),
    ToolGroup(
        "tags",
        words.TOOLS_CATALOG_TAGS_NAME.text,
        "",
        (
            ToolEntry(
                "artist_names",
                "Artist names",
                "One spelling per artist across your files and Plex",
                "tags",
                "run",
                "tool-artist-names",
            ),
            ToolEntry(
                "genres",
                "Genres",
                "Junk, missing and misspelled genres, and the real genre from MusicBrainz, "
                "backups or mirror copies",
                "tags",
                "run",
                "tool-genres",
            ),
            ToolEntry(
                "release_ids",
                "Release IDs",
                "MusicBrainz identifiers left from an older album",
                "tags",
                "run",
                "tool-release-ids",
            ),
            ToolEntry(
                "credits",
                "Credits",
                "Credits an older write dropped or joined",
                "tags",
                "run",
                "tool-credits",
            ),
            ToolEntry(
                "comment_frames",
                words.COPIED_COMMENTS_NAME.text,
                words.COPIED_COMMENTS_SUBTITLE.text,
                "tags",
                "run",
                "tool-comment-frames",
                search_aliases=("Comment frames", "ID3v1 comment", "Second comment"),
            ),
        ),
    ),
    ToolGroup(
        "review",
        words.DIR_RESEARCH.text,
        "",
        (
            ToolEntry(
                "research",
                "Research",
                "Look up selected tracks and review the evidence for their original releases",
                "tags",
                "run",
                "deep-research",
                writes=False,
            ),
            ToolEntry(
                "missing_albums",
                "Missing albums",
                "Albums, EPs and singles MusicBrainz lists for an artist that your library "
                "lacks; read-only, with a CSV export",
                "tags",
                "run",
                "tool-missing-albums",
                search_aliases=("Discography", "Missing albums of an artist"),
                writes=False,
            ),
            ToolEntry(
                "musicbrainz_recheck",
                "Check matched tracks against MusicBrainz",
                "Send what MusicBrainz corrected since a track was matched to Review as proposals",
                "tags",
                "page",
                "musicbrainz-recheck",
                search_aliases=("Recheck MusicBrainz", "MusicBrainz corrections"),
                writes=False,
            ),
            ToolEntry(
                "rolled_back_approvals",
                words.LOST_APPROVALS_NAME.text,
                words.LOST_APPROVALS_SUBTITLE.text,
                "tags",
                "run",
                "tool-rolled-back-approvals",
                search_aliases=(
                    "Approvals put back by a failed Apply",
                    "Lost approvals",
                    "Approved files missing",
                ),
            ),
        ),
    ),
    ToolGroup(
        "health",
        words.DIR_HEALTH.text,
        "",
        (
            ToolEntry(
                "integrity",
                words.INTEGRITY_CHECK_NAME.text,
                words.INTEGRITY_CHECK_SUBTITLE.text,
                "audio",
                "run",
                "audio-integrity",
                search_aliases=(
                    "Integrity audit",
                    "Check files again",
                    "Checked by an older version",
                    "Outdated integrity verdicts",
                ),
                writes=False,
            ),
            ToolEntry(
                "changed_files",
                words.CHANGED_TITLE.text,
                words.CHANGED_DESCRIPTION.text,
                "audio",
                "run",
                "audio-integrity",
                search_aliases=("SHA-256", "file comparison", "Remember these files"),
                writes=False,
            ),
            ToolEntry(
                "decode_verify",
                "Full decode check",
                words.TOOLS_CATALOG_DECODE_VERIFY_DESCRIPTION.text,
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "backup_compare",
                "Compare with backup copies",
                "Music missing or emptied since a backup copy was made, and its restore; "
                "read-only until you restore",
                "audio",
                "run",
                "tool-backup-compare",
            ),
            ToolEntry(
                "repair_files",
                words.REPAIR_FILES_NAME.text,
                words.REPAIR_FILES_SUBTITLE.text,
                "audio",
                "run",
                "audio-integrity",
                search_aliases=(
                    "Repair final frames",
                    "Repair MP3 duration headers",
                    "Repair FLAC files",
                    "Repair MP4 containers",
                    "Repair M4A",
                    "MP4 container size",
                ),
            ),
            ToolEntry(
                "content_mismatch",
                "Files named as another format",
                "AAC and other audio stored under an .mp3 name, renamed to their own extension",
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "lossless",
                "Format conversion",
                "Convert to a new audio format with a preview, verification and Undo",
                "audio",
                "page",
                "lossless-conversion",
                search_aliases=("Lossless", "FLAC"),
            ),
        ),
    ),
    ToolGroup(
        "audio",
        words.DIR_AUDIO.text,
        "",
        (
            ToolEntry(
                "look_alikes",
                "Fingerprint look-alikes",
                "Compare tracks that share an acoustic fingerprint",
                "audio",
                "page",
                "duplicates",
            ),
            ToolEntry(
                "audio_leveling",
                "Audio leveling",
                "Measure loudness and review track or album gains. Tags only writes ReplayGain.",
                "audio",
                "run",
                "audio-integrity",
                shortcut=ToolShortcut(words.TOOLS_SEARCH_LOUDNESS_TAGS, "audio_leveling_tags"),
            ),
            ToolEntry(
                "tempo_key",
                "BPM and key",
                "Measure tempo and opening key, then preview and write tags for a selected track",
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "mood",
                mood_tool_name(),
                words.TOOL_MOOD_DESCRIPTION.text if mood_addon_available() else ADDON_REQUIRED,
                "audio",
                "run",
                "audio-integrity",
            ),
            ToolEntry(
                "audio_trim",
                "Trim song starts and ends",
                "Find long silence and parts of other songs at the start and end, listen, and "
                "cut them off",
                "audio",
                "run",
                "trim-songs",
                search_aliases=("Silence", "Radio recordings", "Crossfade", "Cut"),
            ),
            ToolEntry(
                "sound_workshop",
                words.SOUND_TITLE.text,
                words.SOUND_DESCRIPTION.text,
                "audio",
                "run",
                "audio-integrity",
                search_aliases=(
                    "Recipes",
                    "Equalizer",
                    "Louder",
                    "Mono",
                    "Car",
                    "Phone",
                    "DJ",
                    "Lossless",
                ),
            ),
        ),
    ),
    ToolGroup(
        "plex",
        words.DIR_SERVERS.text,
        "",
        (
            ToolEntry(
                "plex_sync",
                "Sync to Plex",
                "Preview Plex updates for selected tracks or saved folders",
                "plex",
                "run",
                "plex",
                requires_plex=True,
                search_aliases=("Sync a folder to Plex",),
            ),
            ToolEntry(
                "plex_artists",
                "Plex artist items",
                "Artists that disagree with their tracks, and duplicate artists to merge",
                "plex",
                "run",
                "plex",
                requires_plex=True,
                search_aliases=("Plex artist names", "Artist names in Plex"),
            ),
            ToolEntry(
                "album_duplicates",
                "Duplicate albums",
                "The same album listed more than once in Plex, merged into one",
                "plex",
                "run",
                "plex",
                requires_plex=True,
                search_aliases=("Split albums",),
            ),
            ToolEntry(
                "plex_sidecars",
                "Plex music sidecars",
                "Preview an artist or album sidecar for one selected track",
                "plex",
                "run",
                "plex",
            ),
            ToolEntry(
                "playlists",
                words.LISTS_TITLE.text,
                words.LISTS_WHAT.text,
                "plex",
                "run",
                "plex",
                search_aliases=(
                    "Playlist shuffle",
                    "Mix a playlist",
                    "M3U PLS XSPF CSV",
                    *_PLAYLIST_TASKS,
                ),
                alias_keys=_PLAYLIST_TASKS,
            ),
            ToolEntry(
                "media_servers",
                words.SERVERS_NAME.text,
                words.SERVERS_ENTRY.text,
                "servers",
                "run",
                "media-servers",
                search_aliases=("Other media servers", "Navidrome", *_SERVER_TASKS),
                alias_keys=_SERVER_TASKS,
            ),
        ),
    ),
)
TOOLS_BY_KEY: Final[dict[str, ToolEntry]] = {
    tool.key: tool for group in TOOL_GROUPS for tool in group.tools
}


@dataclass(frozen=True, slots=True)
class ToolAlias:
    """What a retired key opens: the tool it became part of, with the scope it stood for."""

    key: str
    filters: Mapping[str, Any] = field(default_factory=dict)


# Retired key: what it opens now. A merge of two tools adds the old key here ("Check files again"
# in Integrity check, the four repairs in Repair files), so nothing that saved it stops working.
TOOL_ALIASES: Final[dict[str, ToolAlias]] = {
    # Media servers (0.9.9). Its refresh was the tool of this key before.
    "media_servers_refresh": ToolAlias("media_servers", {TASK: REFRESH}),
    "kodi_library": ToolAlias("media_servers", {TASK: KODI_CLEAN}),
    "kodi_album_covers": ToolAlias("media_servers", {TASK: KODI_COVERS}),
    "kodi_playlists": ToolAlias("media_servers", {TASK: KODI_PLAYLISTS}),
    "jriver_playlists": ToolAlias("media_servers", {TASK: JRIVER_PLACES}),
    # Integrity check (0.9.10).
    "integrity_recheck": ToolAlias("integrity", {"scope": "outdated"}),
    # Repair files (0.9.10): the page starts with that repair alone.
    "final_frames": ToolAlias("repair_files", {"repairs": "final_frames"}),
    "duration_header": ToolAlias("repair_files", {"repairs": "duration_header"}),
    "flac_rebuild": ToolAlias("repair_files", {"repairs": "flac_rebuild"}),
    "mp4_container": ToolAlias("repair_files", {"repairs": "mp4_container"}),
    # Playlists (0.9.11).
    "plex_playlists": ToolAlias("playlists", {"view": "build"}),
    "plex_playlist_repeats": ToolAlias("playlists", {"switch": "repeats"}),
}


def resolve_tool(key: str) -> tuple[str, dict[str, Any]]:
    """The tool a key opens now, and the filters it starts with ({} for a key that is current)."""

    alias = TOOL_ALIASES.get(key)
    return (key, {}) if alias is None else (alias.key, dict(alias.filters))


ADAPTERS: Final[dict[str, Any]] = {
    adapter.key: adapter for adapter in (*TAG_TOOLS, *AUDIO_TOOLS, *PLEX_TOOLS)
}


__all__ = [
    "ADAPTERS",
    "ALPHABET_LOOKUP",
    "MAX_FILES",
    "TOOLS_BY_KEY",
    "TOOL_ALIASES",
    "TOOL_GROUPS",
    "AlbumDuplicatesTool",
    "ArtistNamesTool",
    "CommentFramesTool",
    "ContentMismatchTool",
    "CreditsTool",
    "PlexArtistsTool",
    "ReleaseIdsTool",
    "ToolAlias",
    "ToolEntry",
    "ToolGroup",
    "change_rows",
    "refused_lines",
    "resolve_tool",
    "tool_steps",
    "value_text",
]

"""Display order and destinations. A key still identifies its own opener and saved results.

The group also locates the key in Open in Tool. Only rows on the Tools page are listed.
Keys in one block stay together but have separate rows until their pages are joined.
"""

from dataclasses import dataclass
from typing import Final

from beatneat.messages import Message
from beatneat.ui import messages_tool_places as m

GROUP_NAMES: Final = {
    "covers": m.PLACE_COVERS,
    "audio": m.PLACE_FILES,
    "review": m.PLACE_SONGS,
    "plex": m.PLACE_PLAYERS,
}
PAGE_NAMES: Final = {
    "activity": m.PLACE_ACTIVITY,
    "review": m.PLACE_REVIEW,
    "album_menu": m.PLACE_ALBUM,
}


@dataclass(frozen=True, slots=True)
class ToolPlace:
    """The key identifies the part. Only parts with a new name need a label."""

    group: str
    block: str
    row: str
    part: Message | None = None
    page: str = "tools"
    enabled: bool = True


TOOL_PLACES: Final = {
    "folder_art": ToolPlace("covers", "covers", "folder_art"),
    "cover_facts": ToolPlace("covers", "covers", "folder_art"),
    "cover_only": ToolPlace("covers", "covers", "cover_only"),
    "artist_names": ToolPlace("covers", "artist_names", "artist_names"),
    "genres": ToolPlace("covers", "genres", "genres"),
    "integrity": ToolPlace("audio", "file_health", "integrity"),
    "decode_verify": ToolPlace("audio", "file_health", "decode_verify"),
    "changed_files": ToolPlace("audio", "file_health", "changed_files"),
    "repair_files": ToolPlace("audio", "file_health", "repair_files"),
    "content_mismatch": ToolPlace("audio", "file_health", "content_mismatch"),
    "backup_compare": ToolPlace("audio", "backup_compare", "backup_compare"),
    "sound_workshop": ToolPlace("audio", "sound_workshop", "sound_workshop"),
    "lossless": ToolPlace("audio", "sound_workshop", "sound_workshop", m.PLACE_CONVERT),
    "audio_leveling": ToolPlace("audio", "sound_workshop", "sound_workshop", m.PLACE_LEVEL),
    "audio_trim": ToolPlace("audio", "sound_workshop", "sound_workshop", m.PLACE_TRIM),
    "tempo_key": ToolPlace("audio", "tempo_key_mood", "tempo_key"),
    "mood": ToolPlace("audio", "tempo_key_mood", "mood"),
    "research": ToolPlace("review", "research", "research"),
    "musicbrainz_recheck": ToolPlace("review", "research", "research", m.PLACE_RECHECK),
    "missing_albums": ToolPlace("review", "missing_albums", "missing_albums"),
    "duplicates": ToolPlace("review", "duplicates", "duplicates"),
    "look_alikes": ToolPlace("review", "duplicates", "duplicates", m.PLACE_ALIKE),
    "split_album": ToolPlace("review", "split_album", "split_album"),
    "plex_sync": ToolPlace("plex", "plex_sync", "plex_sync"),
    "plex_artists": ToolPlace("plex", "plex_artists_albums", "plex_artists"),
    "album_duplicates": ToolPlace("plex", "plex_artists_albums", "album_duplicates"),
    "playlists": ToolPlace("plex", "playlists", "playlists"),
    "media_servers": ToolPlace("plex", "media_servers", "media_servers"),
    "release_ids": ToolPlace("covers", "earlier_changes", "release_ids", page="activity"),
    "credits": ToolPlace("covers", "earlier_changes", "credits", page="activity"),
    "comment_frames": ToolPlace("covers", "earlier_changes", "comment_frames", page="activity"),
    "rolled_back_approvals": ToolPlace(
        "review", "other_lists", "rolled_back_approvals", page="review"
    ),
    "plex_sidecars": ToolPlace("plex", "album_menu", "plex_sidecars", page="album_menu"),
}


def row_key(key: str) -> str:
    """Project an opened key onto its row without changing the stored key."""

    place = TOOL_PLACES.get(key)
    return place.row if place else key


def group_keys(group: str, *, listed: bool) -> tuple[str, ...]:
    """Rows for the directory, or all destinations for a menu or search."""

    return tuple(
        key
        for key, place in TOOL_PLACES.items()
        if place.enabled
        and place.group == group
        and (not listed or (place.page == "tools" and place.row == key))
    )

"""Display labels for Tools. Stable step names, adapter metadata and row data stay intact."""

from __future__ import annotations

from beatneat.ui import review_messages as words
from beatneat.ui.cover_labels import cover_text
from beatneat.ui.tool_texts import is_tool_text, tool_text
from beatneat.ui.tool_words import tool_name


def tool_title(key: str, original: str) -> str:
    """The catalog key identifies the built-in tool. Keep custom names intact."""
    return tool_name(key, original)


_FORM_KEYS = {
    "Sync to Plex": "plex_sync",
    "Plex playlists": "plex_playlists",
    "Full decode check": "decode_verify",
    "Read cover facts": "cover_facts",
    words.CHANGED_TITLE.text: "changed_files",
}


def form_title(title: str) -> str:
    key = _FORM_KEYS.get(title)
    return tool_title(key, title) if key else title


def back_to(origin: str | None) -> str:
    if not origin or origin == "Tools":
        return words.TOOL_RUN_BACK()
    known = {
        message.text: message
        for message in (
            words.NAV_ACTIVITY,
            words.NAV_DUPLICATES,
            words.NAV_HOME,
            words.NAV_LIBRARY,
            words.REVIEW_NAME,
        )
    }
    return words.TOOL_RUN_ORIGIN(origin=known[origin]() if origin in known else origin)


_STEPS = {
    message.text: message
    for message in (
        words.TOOL_RUN_AUDIT,
        words.TOOL_RUN_REVIEW,
        words.TOOL_RUN_PREVIEW,
        words.TOOL_RUN_APPLY,
        words.TOOL_RUN_UNDO,
        words.TOOL_RUN_CHOOSE,
        words.TOOL_RUN_RUN,
        words.TOOL_RUN_RESULTS,
        words.TOOL_RUN_WRITE_FILES,
        words.TOOL_RUN_WRITE_PLEX,
        words.TOOL_RUN_WRITE_PLAYLIST,
        words.TOOL_RUN_SCOPE,
        words.TOOL_RUN_COMPARE,
        words.TOOL_RUN_REVIEW_CHANGES,
        words.TOOL_RUN_VERIFY,
        words.TOOL_RUN_RECIPE,
        words.TOOL_RUN_CHOOSE_FILE,
    )
}


def step_name(key: str) -> str:
    message = _STEPS.get(key)
    return message() if message else key


def preview_count(count: int, noun: str) -> str:
    message = {
        "artist": words.TOOL_RUN_PREVIEW_ARTIST,
        "file": words.TOOL_RUN_PREVIEW_FILE,
        "change": words.TOOL_RUN_PREVIEW_CHANGE,
        "artist item": words.TOOL_SERVER_ARTIST_COUNT,
        "group": words.TOOL_SERVER_GROUP_COUNT,
        "playlist": words.TOOL_SERVER_PLAYLIST_COUNT,
        "sidecar": words.TOOL_SERVER_SIDECAR_COUNT,
        "entry": words.TOOL_SERVER_ENTRY_COUNT,
        "song": words.TOOL_SERVER_SONG_COUNT,
        "cover": words.TOOL_SERVER_COVER_COUNT,
        "place": words.TOOL_SERVER_PLACE_COUNT,
        "receipt": words.TOOL_SERVER_RECEIPT_COUNT,
    }.get(noun)
    if message:
        return message(n=count)
    return words.TOOL_RUN_PREVIEW_OTHER(count=count, unit=noun if count == 1 else noun + "s")


# Only adapter declarations pass through this lookup. Results, user input, file names and
# provider evidence are data, even when they happen to match one of these labels.
_ADAPTERS = frozenset(
    {"artist_names", "release_ids", "credits", "comment_frames", "content_mismatch"}
)
_DECLARATIONS = {
    message.text: message
    for message in (
        words.TOOL_ADAPTER_ARTIST_INFO,
        words.TOOL_ADAPTER_SPELLING,
        words.TOOL_ADAPTER_SPELLINGS,
        words.TOOL_ADAPTER_FILES,
        words.TOOL_ADAPTER_WHY_SPELLING,
        words.TOOL_ADAPTER_TYPE,
        words.TOOL_ADAPTER_FIND,
        words.TOOL_ADAPTER_FIND_HINT,
        words.TOOL_ADAPTER_FIND_TIP,
        words.TOOL_ADAPTER_CLASS,
        words.TOOL_ADAPTER_CLASS_TIP,
        words.TOOL_ADAPTER_ALL_ARTISTS,
        words.TOOL_ADAPTER_AUTOMATIC,
        words.TOOL_ADAPTER_FEATURED,
        words.TOOL_ADAPTER_REVIEW,
        words.TOOL_ADAPTER_DECISION,
        words.TOOL_ADAPTER_SEPARATE,
        words.TOOL_ADAPTER_VARIANTS,
        words.TOOL_ADAPTER_VARIANTS_TIP,
        words.TOOL_ADAPTER_SYNC,
        words.TOOL_ADAPTER_SYNC_TIP,
        words.TOOL_ADAPTER_REMOVE,
        words.TOOL_ADAPTER_REMOVE_TIP,
        words.TOOL_ADAPTER_REMOVING,
        words.TOOL_ADAPTER_CHOICES,
        words.TOOL_ADAPTER_CHOICES_TIP,
        words.TOOL_ADAPTER_READING_CHOICES,
        words.TOOL_ADAPTER_JOURNAL,
        words.TOOL_ADAPTER_JOURNAL_TIP,
        words.TOOL_ADAPTER_READING_JOURNAL,
        words.TOOL_ADAPTER_ALPHABET,
        words.TOOL_ADAPTER_ALPHABET_LOOKUP,
        words.TOOL_ADAPTER_ALPHABET_LOOKUP_TIP,
        words.TOOL_ADAPTER_ALPHABET_COUNTING,
        words.TOOL_ADAPTER_RELEASE_INFO,
        words.TOOL_ADAPTER_FILE,
        words.TOOL_ADAPTER_ALBUM,
        words.TOOL_ADAPTER_IDS,
        words.TOOL_ADAPTER_WHY_CHANGE,
        words.TOOL_ADAPTER_AUDIT_FOLDER,
        words.TOOL_ADAPTER_AUDIT_FOLDER_HINT,
        words.TOOL_ADAPTER_AUDIT_FOLDER_TIP,
        words.TOOL_ADAPTER_STATUS,
        words.TOOL_ADAPTER_STATUS_TIP,
        words.TOOL_ADAPTER_REPAIR,
        words.TOOL_ADAPTER_SET_RELEASE,
        words.TOOL_ADAPTER_REMOVE_STALE,
        words.TOOL_ADAPTER_UNVERIFIED,
        words.TOOL_ADAPTER_EVERY_FILE,
        words.TOOL_ADAPTER_INCLUDE_UNVERIFIED,
        words.TOOL_ADAPTER_INCLUDE_UNVERIFIED_TIP,
        words.TOOL_ADAPTER_CREDITS_INFO,
        words.TOOL_ADAPTER_CREDITS,
        words.TOOL_ADAPTER_EVIDENCE,
        words.TOOL_ADAPTER_NOT_REPAIRED,
        words.TOOL_ADAPTER_WHY,
        words.TOOL_ADAPTER_CHECK_STATUS,
        words.TOOL_ADAPTER_CHECK_STATUS_TIP,
        words.TOOL_ADAPTER_LOST,
        words.TOOL_ADAPTER_ATTENTION,
        words.TOOL_ADAPTER_UNVERIFIABLE,
        words.TOOL_ADAPTER_CHANGED,
        words.TOOL_ADAPTER_UNREADABLE,
        words.TOOL_ADAPTER_FOLDER,
        words.TOOL_ADAPTER_FOLDER_HINT,
        words.TOOL_ADAPTER_FOLDER_TIP,
        words.TOOL_ADAPTER_COMMENT_INFO,
        words.TOOL_ADAPTER_FRAME,
        words.TOOL_ADAPTER_TRAILER,
        words.TOOL_ADAPTER_KEPT,
        words.TOOL_ADAPTER_COPIED,
        words.TOOL_ADAPTER_UNPROVEN,
        words.TOOL_ADAPTER_PRESENT,
        words.TOOL_ADAPTER_WITH_FRAME,
        words.TOOL_ADAPTER_MISMATCH_INFO,
        words.TOOL_ADAPTER_CONTENT,
        words.TOOL_ADAPTER_TARGET,
    )
}


_SERVER_ADAPTERS = frozenset(
    [
        "plex_artists",
        "album_duplicates",
        "plex_playlist_repeats",
        "plex_sidecars",
        "kodi_playlists",
        "kodi_library",
        "kodi_album_covers",
        "jriver_playlists",
        "media_servers",
    ]
)
_SERVER_DECLARATIONS = {
    message.text: message
    for message in (
        words.EFFECT_JR_REPAIR,
        words.EFFECT_JR_RESTORE,
        words.EFFECT_ARTISTS,
        words.EFFECT_ARTISTS_UNDO,
        words.EFFECT_ALBUMS,
        words.EFFECT_ENTRIES,
        words.EFFECT_ENTRIES_UNDO,
        words.TOOL_SERVER_ARTISTS_INTRO,
        words.TOOL_SERVER_PLEX_ARTIST,
        words.TOOL_SERVER_CLASS,
        words.TOOL_SERVER_CURRENT_TITLE,
        words.TOOL_SERVER_TRACKS,
        words.TOOL_SERVER_MATCH,
        words.TOOL_SERVER_REPAIR_REASON,
        words.TOOL_SERVER_ARTIST_CLASS,
        words.TOOL_SERVER_ARTIST_CLASS_TIP,
        words.TOOL_SERVER_TAG_MISMATCH,
        words.TOOL_SERVER_REPAIRABLE,
        words.TOOL_SERVER_TITLE_DIFFERS,
        words.TOOL_SERVER_OTHER_TRACKS,
        words.TOOL_SERVER_SEVERAL,
        words.TOOL_SERVER_DUPLICATES,
        words.TOOL_SERVER_EVERY,
        words.TOOL_SERVER_FILTER_ARTIST,
        words.TOOL_SERVER_FILTER_ARTIST_PROMPT,
        words.TOOL_SERVER_FILTER_ARTIST_HINT,
        words.TOOL_SERVER_MERGE,
        words.TOOL_SERVER_MERGE_TIP,
        words.TOOL_SERVER_READING_ARTISTS,
        words.TOOL_SERVER_ALBUMS_INTRO,
        words.TOOL_SERVER_ARTIST,
        words.TOOL_SERVER_ALBUM,
        words.TOOL_SERVER_ALBUMS,
        words.TOOL_SERVER_CAUSE,
        words.TOOL_SERVER_DIFFERENT_TAGS,
        words.TOOL_SERVER_PROPOSAL,
        words.TOOL_SERVER_ARTISTS,
        words.TOOL_SERVER_ARTIST_PROMPT,
        words.TOOL_SERVER_ARTIST_SCOPE,
        words.TOOL_SERVER_GROUPS,
        words.TOOL_SERVER_GROUPS_TIP,
        words.TOOL_SERVER_ALL_GROUPS,
        words.TOOL_SERVER_CONSOLIDATE,
        words.TOOL_SERVER_SEPARATE,
        words.TOOL_SERVER_MERGE_LOG,
        words.TOOL_SERVER_MERGE_LOG_TIP,
        words.TOOL_SERVER_MERGE_LOG_READ,
        words.TOOL_SERVER_SPLIT,
        words.TOOL_SERVER_SPLIT_TIP,
        words.TOOL_SERVER_SPLIT_READ,
        words.TOOL_SERVER_PILOT,
        words.TOOL_SERVER_PILOT_TIP,
        words.TOOL_SERVER_PILOT_PLAN,
        words.TOOL_SERVER_ALL_SPLIT,
        words.TOOL_SERVER_ALL_SPLIT_TIP,
        words.TOOL_SERVER_ALL_SPLIT_PLAN,
        words.TOOL_SERVER_REPEATS_INTRO,
        words.TOOL_SERVER_PLAYLIST,
        words.TOOL_SERVER_ENTRIES,
        words.TOOL_SERVER_PLAYLIST_ENTRIES,
        words.TOOL_SERVER_REMOVE_REPEATS,
        words.TOOL_SERVER_RESTORE_REPEATS,
        words.TOOL_SERVER_ORDER,
        words.TOOL_SERVER_ORDER_TIP,
        words.TOOL_SERVER_READING,
        words.TOOL_SERVER_VERIFY_REPEATS,
        words.TOOL_SERVER_VERIFY_REPEATS_TIP,
        words.TOOL_SERVER_SIDECAR_INTRO,
        words.TOOL_SERVER_DESTINATION,
        words.TOOL_SERVER_TYPE,
        words.TOOL_SERVER_CHANGE,
        words.TOOL_SERVER_FIELDS,
        words.TOOL_SERVER_WRITE_SIDECAR,
        words.TOOL_SERVER_SIDECAR_TYPE,
        words.TOOL_SERVER_INCLUDE_EXISTING,
        words.TOOL_SERVER_INCLUDE_EXISTING_TIP,
        words.TOOL_SERVER_KODI_PLAYLIST_INTRO,
        words.TOOL_SERVER_LINE,
        words.TOOL_SERVER_ENTRY_OLD,
        words.TOOL_SERVER_ENTRY_NEW,
        words.TOOL_SERVER_CHECK_FOUND,
        words.TOOL_SERVER_SET_KODI,
        words.TOOL_SERVER_REPAIR_LISTS,
        words.TOOL_SERVER_UNDO_LISTS,
        words.TOOL_SERVER_KODI_DEVICE,
        words.TOOL_SERVER_KODI_SAVED,
        words.TOOL_SERVER_KODI_UNNAMED,
        words.TOOL_SERVER_KODI_LIBRARY_INTRO,
        words.TOOL_SERVER_FILE,
        words.TOOL_SERVER_WHAT,
        words.TOOL_SERVER_KODI_KEEPS,
        words.TOOL_SERVER_RUN_KODI,
        words.TOOL_SERVER_KODI_TASK,
        words.TOOL_SERVER_KODI_TASK_TIP,
        words.TOOL_SERVER_KODI_CLEAN,
        words.TOOL_SERVER_KODI_REFRESH,
        words.TOOL_SERVER_KODI_OPTIONAL,
        words.TOOL_SERVER_KODI_FIRST,
        words.TOOL_SERVER_KODI_BLANK,
        words.TOOL_SERVER_KODI_FOLDER,
        words.TOOL_SERVER_KODI_PATH,
        words.TOOL_SERVER_KODI_COVER_TIP,
        words.TOOL_SERVER_KODI_COVER_INTRO,
        words.TOOL_SERVER_COVER_FILE,
        words.TOOL_SERVER_ACTION,
        words.TOOL_SERVER_SOURCE_TRACK,
        words.TOOL_SERVER_SAVE_COVERS,
        words.TOOL_SERVER_UNDO_COVER,
        words.TOOL_SERVER_SCAN_KODI,
        words.TOOL_SERVER_SCAN_KODI_TIP,
        words.TOOL_SERVER_CHECKING,
        words.TOOL_SERVER_JRIVER_INTRO,
        words.TOOL_SERVER_PLACE,
        words.TOOL_SERVER_REMOVED,
        words.TOOL_SERVER_KEPT,
        words.TOOL_SERVER_OUTCOME,
        words.TOOL_SERVER_SET_JRIVER,
        words.TOOL_SERVER_REPAIR,
        words.TOOL_SERVER_UNDO_REPAIR,
        words.TOOL_SERVER_REMOVALS,
        words.TOOL_SERVER_REMOVALS_TIP,
        words.TOOL_SERVER_SINCE,
        words.TOOL_SERVER_PAST,
        words.TOOL_SERVER_MEDIA_INTRO,
        words.TOOL_SERVER_WRITE,
        words.TOOL_SERVER_CHANGES,
        words.TOOL_SERVER_SERVERS,
        words.TOOL_SERVER_RECEIPT,
        words.TOOL_SERVER_SET_SERVERS,
        words.TOOL_SERVER_REFRESH,
        words.TOOL_SERVER_SCOPE,
        words.TOOL_SERVER_SCOPE_TIP,
        words.TOOL_SERVER_RECENT,
        words.TOOL_SERVER_ONE_WRITE,
        words.TOOL_SERVER_FOLDER,
        words.TOOL_SERVER_MAPPED,
        words.TOOL_SERVER_RECEIPT_ID,
        words.TOOL_SERVER_RECEIPT_HINT,
        words.TOOL_SERVER_ACTIVITY,
    )
}


_METADATA_DECLARATIONS = {
    message.text: message
    for message in (
        words.EFFECT_RESTORE,
        words.EFFECT_USED,
        words.FIELD_ARTIST,
        words.FIELD_ALBUM,
        words.TOOL_ADAPTER_WHY,
        words.TOOL_ADAPTER_FILE,
        words.TOOL_RUN_UNDO_BUTTON,
        words.ACTIVITY_COLUMN_STATE,
        words.LIBRARY_SHOW,
        words.TOOL_SERVER_CLASS,
        words.TOOL_META_ALBUM_INTRO,
        words.TOOL_META_ALBUM_TYPE,
        words.TOOL_META_ALBUM_DATE,
        words.TOOL_META_ALBUM_HELD,
        words.TOOL_META_ARTIST_HINT,
        words.TOOL_META_ARTIST_TIP,
        words.TOOL_META_YEARS,
        words.TOOL_META_YEARS_HINT,
        words.TOOL_META_YEARS_TIP,
        words.TOOL_META_TYPES,
        words.TOOL_META_TYPES_TIP,
        words.TOOL_META_TYPES_SETTINGS,
        words.TOOL_META_TYPES_TWO,
        words.TOOL_META_TYPES_ALBUM,
        words.TOOL_META_TYPES_FOUR,
        words.TOOL_META_TYPES_ALL,
        words.TOOL_META_TYPES_EP,
        words.TOOL_META_TYPES_SINGLE,
        words.TOOL_META_TYPES_LIVE,
        words.TOOL_META_TYPES_COMPILATION,
        words.TOOL_META_TYPES_OTHER,
        words.TOOL_META_RELEASES,
        words.TOOL_META_RELEASES_TIP,
        words.TOOL_META_RELEASES_SETTINGS,
        words.TOOL_META_RELEASES_OFFICIAL,
        words.TOOL_META_RELEASES_ALL,
        words.TOOL_META_OWNED,
        words.TOOL_META_OWNED_TIP,
        words.TOOL_META_USE,
        words.TOOL_META_USE_TIP,
        words.TOOL_META_USE_PROGRESS,
        words.TOOL_META_EXPORT,
        words.TOOL_META_EXPORT_TIP,
        words.TOOL_META_EXPORT_PROGRESS,
        words.TOOL_META_GIVE_INTRO,
        words.TOOL_META_APPROVED_VALUE,
        words.TOOL_META_STATE_TIP,
        words.TOOL_META_EVERY_FILE,
        words.TOOL_META_GIVE_BACK,
        words.TOOL_META_LEFT_OUT,
        words.TOOL_META_NOT_IN_LIBRARY,
        words.TOOL_META_GIVE_BUTTON,
        words.TOOL_META_BACKUP_INTRO,
        words.TOOL_META_HAPPENED,
        words.TOOL_META_RECOVERY,
        words.TOOL_META_CLASS_TIP,
        words.TOOL_META_CLASS_ALL,
        words.TOOL_META_CLASS_SURPRISE,
        words.TOOL_META_CLASS_REMOVED,
        words.TOOL_META_CLASS_DUPLICATE,
        words.TOOL_META_CLASS_BEFORE,
        words.TOOL_META_MANIFEST,
        words.TOOL_META_MANIFEST_TIP,
        words.TOOL_META_UNDO_RESTORE,
        words.TOOL_META_UNDO_LATEST,
        words.TOOL_META_UNDO_LATEST_TIP,
        words.TOOL_META_UNDO_CHECKING,
    )
}


def adapter_error(adapter: object, original: str) -> str:
    """Show the query hints without altering the exception recorded for support."""
    if getattr(adapter, "key", None) == "missing_albums":
        for message in (words.TOOL_META_ARTIST_ERROR, words.TOOL_META_YEARS_ERROR):
            if original == message.text:
                return message()
    return original


def adapter_text(adapter: object, original: str) -> str:
    """Localize built-in controls. User values and saved device names bypass the lookup."""
    if getattr(adapter, "page_style", "") == "scope" and is_tool_text(original):
        return tool_text(original)
    key = getattr(adapter, "key", None)
    if key in ("cover_only", "folder_art"):
        return cover_text(key, original)
    if key in ("missing_albums", "rolled_back_approvals", "backup_compare"):
        message = _METADATA_DECLARATIONS.get(original)
    elif key in _SERVER_ADAPTERS:
        message = _SERVER_DECLARATIONS.get(original)
    elif key in _ADAPTERS:
        message = _DECLARATIONS.get(original)
    else:
        return original
    return message() if message else original

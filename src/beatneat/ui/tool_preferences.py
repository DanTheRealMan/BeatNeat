"""Link to existing controls and use the same captions for current and saved choices."""

from __future__ import annotations

from typing import Any, Final, get_args

from beatneat.config import UserSettings
from beatneat.providers.media_server_http import MediaServerKind
from beatneat.ui import review_messages as words
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.messages_settings import TOOL_ON
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.tool_defaults import ROWS
from beatneat.ui.settings_captions import choice_caption, field_caption

CONNECTIONS = tuple(f"media_server_{kind}" for kind in get_args(MediaServerKind))
REPAIR = tuple(row.field for row in ROWS if row.field.startswith("tool_check_"))
TRIM = (
    "tool_trim_seconds",
    "audio_trim_silence_seconds",
    "audio_trim_keep_seconds",
    "audio_trim_silence_level_db",
)
LEVEL = (
    "audio_leveling_method",
    "audio_leveling_mode",
    "audio_leveling_target_lufs",
    "audio_leveling_missing_only",
    "audio_leveling_allow_lossy_reencode",
)
CONVERT = (
    "conversion_location",
    "conversion_export_by_album",
    "flac_compression_level",
    "conversion_cover_max_dimension",
    "lossless_conversion_enabled",
    "lossless_conversion_replace_originals",
    # The loudness tags of a converted copy. Leveling has its own target for every method.
    "loudness_tags_reference_lufs",
)
FIELDS: dict[str, tuple[str, ...]] = {
    "integrity": (
        "damaged_source_container",
        "zero_length_audio_report",
        "decode_verify_sensitivity",
    ),
    "decode_verify": (
        "decode_verify_sensitivity",
        "decode_verify_damaged_files",
        "decode_verify_workers",
    ),
    "cover_facts": ("cover_facts_at_scan", "cover_facts_at_write", "cover_facts_read_workers"),
    "cover_only": (
        "embed_artwork",
        "artwork_scope",
        "artwork_replacement",
        "artwork_max_dimension",
    ),
    "changed_files": (
        "library_manifest_scope",
        "library_manifest_check_depth",
        "library_manifest_decoded_md5",
    ),
    "content_mismatch": ("content_mismatch_files",),
    "genres": ("genre_spelling", "genre_values", "genre_multi_value_format"),
    "look_alikes": ("fingerprint_short_clip_containment", "fingerprint_window_compare"),
    "musicbrainz_recheck": ("musicbrainz_recheck_age", "musicbrainz_enabled"),
    "plex_artists": (
        "plex_artist_repair_lock_titles",
        "plex_artist_repair_refile_tracks",
        "plex_artist_merge_require_canonical_tags",
        "plex_artist_repair_joint_credits",
    ),
    "album_duplicates": ("plex_album_consolidation_mixed_groups", "plex_merge_sync_album_splits"),
    "repair_files": REPAIR,
    "folder_art": (
        "tool_folder_depth",
        "artwork_folder_image_format",
        "folder_art_find_album_folders_outside_audit",
    ),
    "artist_names": ("artist_name_canonical_source", "artist_name_preferred_spellings"),
    "missing_albums": ("musicbrainz_enabled",),
    "credits": ("credits_restore_genres", "credits_restore_id3v1_comment"),
    "comment_frames": ("comment_frames_restore_trailer",),
    "backup_compare": (
        "backup_compare_mirror_roots",
        "backup_compare_depth",
        "recovery_restore_whole_albums",
    ),
    "audio_leveling": LEVEL,
    "sound_leveling": LEVEL,
    "sound_workshop": (*CONVERT, *LEVEL, *TRIM),
    "split_album": (
        "naming_template",
        "flac_compression_level",
        "conversion_cover_max_dimension",
        "ffmpeg_executable",
    ),
    "tempo_key": ("field_policy_bpm", "field_policy_initial_key", "ffmpeg_executable"),
    "mood": ("mood_review_low_confidence", "mood_model_directory"),
    "research": ("tool_deep_after", "musicbrainz_enabled", "deep_research_complete_deferred"),
    "plex_sync": (
        "tool_sync_compare",
        "plex_refresh_metadata",
        "plex_empty_field_policy",
        "plex_poster_upload",
    ),
    "plex_sidecars": ("plex_music_nfo_enabled",),
    "playlists": (
        "tool_playlist_order",
        "plex_playlist_repeat_keep",
        "plex_playlist_repeat_write_enabled",
    ),
}


def preference_label(settings: UserSettings, field: str) -> str:
    ref = SETTINGS_BY_FIELD[field]
    label = field_caption(field, ref.label)
    value = getattr(settings, field)
    shown = preference_value(field, value)
    return label + " · " + shown if shown else label


def preference_value(field: str, value: object) -> str:
    if field in CONNECTIONS:
        # Show whether a connection is in use, never its address or sign-in details.
        devices = value if isinstance(value, list) else [value]
        value = any(getattr(device, "enabled", False) for device in devices)
    if isinstance(value, bool):
        shown = (TOOL_ON if value else words.HOME_OFF)()
    elif field.startswith("media_server_") or field in {
        "ffmpeg_executable",
        "mood_model_directory",
        "artist_name_preferred_spellings",
        "backup_compare_mirror_roots",
    }:
        # The paths and spelling lists themselves belong in their editors.
        return ""
    else:
        named = "analysis" if field in ("field_policy_bpm", "field_policy_initial_key") else field
        # A choice by its name in Settings. The mark behind it belongs to the list there.
        shown = choice_caption(named, str(value), _name(field, value)).split(" · ")[0]
        for row in ROWS:
            if row.field == field:
                for key, caption in row.choices:
                    if key == value:
                        shown = caption if isinstance(caption, str) else caption()
        if field.endswith("_lufs"):
            shown = f"{value} LUFS"
    return shown


def _name(field: str, value: object) -> str:
    """The English name of a choice in Settings. A number or a text is its own name."""

    details = SETTING_DETAILS.get(field)
    names = {option.value: option.name for option in details.options} if details else {}
    return names.get(str(value), str(value))


def adapter_fields(adapter: Any) -> tuple[str, ...]:
    from beatneat.ui.media_servers_page import OVERVIEW, REFRESH, ServerTask

    if isinstance(adapter, ServerTask):
        if adapter.task in (OVERVIEW, REFRESH):
            return CONNECTIONS
        return (adapter.connection_setting,)
    return FIELDS.get(adapter.key, ())


# The tools with a page of their own. Their classes are named here, not imported: loading eleven
# modules for this one question took a third of the Sound workshop's first opening.
_PAGE_KEYS: Final = {
    "beatneat.ui.changed_files_page.ChangedFilesPage": "changed_files",
    "beatneat.ui.cover_facts_dialog.CoverFactsPage": "cover_facts",
    "beatneat.ui.decode_verify_dialog.DecodeVerifyPage": "decode_verify",
    "beatneat.ui.genres_page.GenresPage": "genres",
    "beatneat.ui.integrity_check_page.IntegrityCheckPage": "integrity",
    "beatneat.ui.look_alikes_page.LookAlikesPage": "look_alikes",
    "beatneat.ui.musicbrainz_recheck_page.MusicBrainzRecheckPage": "musicbrainz_recheck",
    "beatneat.ui.research_page.ResearchPage": "research",
    "beatneat.ui.plex_sync_form.PlexSyncForm": "plex_sync",
    "beatneat.ui.plex_sidecars_page.PlexSidecarsPage": "plex_sidecars",
    "beatneat.ui.playlists_page.PlaylistsPage": "playlists",
}


def page_key(page: Any) -> str:
    """The tool that ``page`` belongs to. It loads no module."""

    for kind in type(page).__mro__:
        key = _PAGE_KEYS.get(f"{kind.__module__}.{kind.__qualname__}")
        if key is not None:
            return key
    return str(getattr(page, "key", ""))

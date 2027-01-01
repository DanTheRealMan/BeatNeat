"""Render built-in refusal reasons on demand in the current viewer's language."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

from beatneat.automation.duplicate_copy_operations import REFUSAL_MESSAGES
from beatneat.ui import review_messages as msg

_REASONS = {
    "reviewer_kept_apart": msg.DUP_REFUSAL_REVIEWER_KEPT_APART,
    "version_differs": msg.DUP_REFUSAL_VERSION_DIFFERS,
    "duration_differs": msg.DUP_REFUSAL_DURATION_DIFFERS,
    "mono_stereo": msg.DUP_REFUSAL_MONO_STEREO,
    "title_differs": msg.DUP_REFUSAL_TITLE_DIFFERS,
    "artist_differs": msg.DUP_REFUSAL_ARTIST_DIFFERS,
    "inconsistent_group": msg.DUP_REFUSAL_INCONSISTENT_GROUP,
    "too_many_candidates": msg.DUP_REFUSAL_TOO_MANY_CANDIDATES,
    "no_proof": msg.DUP_REFUSAL_NO_PROOF,
    "proof_below_required": msg.DUP_REFUSAL_PROOF_BELOW_REQUIRED,
    "kept_copy_damaged": msg.DUP_REFUSAL_KEPT_COPY_DAMAGED,
    "kept_copy_unreachable": msg.DUP_REFUSAL_KEPT_COPY_UNREACHABLE,
    "kept_copy_lossy": msg.DUP_REFUSAL_KEPT_COPY_LOSSY,
    "kept_copy_origin_unclear": msg.DUP_REFUSAL_KEPT_COPY_ORIGIN_UNCLEAR,
    "kept_copy_detail_unproven": msg.DUP_REFUSAL_KEPT_COPY_DETAIL_UNPROVEN,
    "kept_copy_flawed": msg.DUP_REFUSAL_KEPT_COPY_FLAWED,
    "kept_copy_unmeasured": msg.DUP_REFUSAL_KEPT_COPY_UNMEASURED,
    "sound_changed_copy": msg.DUP_REFUSAL_SOUND_CHANGED_COPY,
    "own_copies": msg.DUP_REFUSAL_OWN_COPIES,
    "fingerprint_differs": msg.DUP_REFUSAL_FINGERPRINT_DIFFERS,
    "other_mix": msg.DUP_REFUSAL_OTHER_MIX,
    "recording_unconfirmed": msg.DUP_REFUSAL_RECORDING_UNCONFIRMED,
    "carry_version_differs": msg.DUP_REFUSAL_CARRY_VERSION_DIFFERS,
    "carry_refused": msg.DUP_REFUSAL_CARRY_REFUSED,
    "carry_held_compilation": msg.DUP_REFUSAL_CARRY_HELD_COMPILATION,
    "hash_budget_exhausted": msg.DUP_REFUSAL_HASH_BUDGET_EXHAUSTED,
    "fingerprint_limit_reached": msg.DUP_REFUSAL_FINGERPRINT_LIMIT_REACHED,
    "unreadable": msg.DUP_REFUSAL_UNREADABLE,
    "audit_failed": msg.DUP_REFUSAL_AUDIT_FAILED,
    "different_albums": msg.DUP_REFUSAL_DIFFERENT_ALBUMS,
    "different_album_tracks": msg.DUP_REFUSAL_DIFFERENT_ALBUM_TRACKS,
    "numbered_title": msg.DUP_REFUSAL_NUMBERED_TITLE,
    "album_overlap_kept": msg.DUP_REFUSAL_ALBUM_OVERLAP_KEPT,
    "album_split_selection": msg.DUP_REFUSAL_ALBUM_SPLIT_SELECTION,
    "album_context_incomplete": msg.DUP_REFUSAL_ALBUM_CONTEXT_INCOMPLETE,
    "album_removal_blocked": msg.DUP_REFUSAL_ALBUM_REMOVAL_BLOCKED,
    "album_and_loose_kept": msg.DUP_REFUSAL_ALBUM_AND_LOOSE_KEPT,
    "album_kept_whole": msg.DUP_REFUSAL_ALBUM_KEPT_WHOLE,
    "not_current_inventory": msg.DUP_REFUSAL_NOT_CURRENT_INVENTORY,
    "video_track": msg.DUP_REFUSAL_VIDEO_TRACK,
    "video_track_unknown": msg.DUP_REFUSAL_VIDEO_TRACK_UNKNOWN,
    "not_a_duplicate": msg.DUP_REFUSAL_NOT_A_DUPLICATE,
    "not_selected": msg.DUP_REFUSAL_NOT_SELECTED,
    "group_changed": msg.DUP_REFUSAL_GROUP_CHANGED,
    "changed_since_scan": msg.DUP_REFUSAL_CHANGED_SINCE_SCAN,
    "unavailable": msg.DUP_REFUSAL_UNAVAILABLE,
    "backup_directory_required": msg.DUP_RECOVERY_FOR_UNDO,
    "playlist_carry_off": msg.DUP_REFUSAL_PLAYLIST_CARRY_OFF,
    "playlists_unreadable": msg.DUP_REFUSAL_PLAYLISTS_UNREADABLE,
    "kept_copy_outside_plex": msg.DUP_REFUSAL_KEPT_COPY_OUTSIDE_PLEX,
    "carry_failed": msg.DUP_REFUSAL_CARRY_FAILED,
    "same_file_as_kept": msg.DUP_REFUSAL_SAME_FILE_AS_KEPT,
    "keep_choice_whole_album": msg.DUP_REFUSAL_KEEP_CHOICE_WHOLE_ALBUM,
    "user_data_unreadable": msg.DUP_REFUSAL_USER_DATA_UNREADABLE,
    "user_data_target_not_in_plex": msg.DUP_REFUSAL_USER_DATA_TARGET_NOT_IN_PLEX,
    "user_data_file_unreadable": msg.DUP_REFUSAL_USER_DATA_FILE_UNREADABLE,
    "user_data_write_refused": msg.DUP_REFUSAL_USER_DATA_WRITE_REFUSED,
    "user_data_carry_failed": msg.DUP_REFUSAL_USER_DATA_CARRY_FAILED,
    "kept_copy_gone": msg.LOOK_ALIKES_KEPT_GONE,
}


class _DisplayReasons(Mapping[str, str]):
    def __getitem__(self, code: str) -> str:
        original = REFUSAL_MESSAGES[code]
        message = _REASONS.get(code)
        return message() if message is not None and message.text == original else original

    def __iter__(self) -> Iterator[str]:
        return iter(REFUSAL_MESSAGES)

    def __len__(self) -> int:
        return len(REFUSAL_MESSAGES)


display_reasons: Mapping[str, str] = _DisplayReasons()


def refusal_text(message: str) -> str:
    """A built-in reason that a result holds as its English text, in the viewer's language."""

    code = next((code for code, text in REFUSAL_MESSAGES.items() if text == message), "")
    return display_reasons.get(code, message)

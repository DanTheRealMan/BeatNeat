"""What counts as "allows more" for an Inbox folder with a permission (0.9.13).

A permission is given for exact choices, and for the values that the settings of other pages have
at that moment. :func:`wider` compares two such sets, one line for each thing that allows more now.
Then the person is asked again; until the answer the folder prepares only.

Three rules keep this on the safe side:

* A setting that this list follows but the permission doesn't name counts as wider.
* A value that this version doesn't know counts as wider, unless it is the one that was allowed.
* A setting that is a matter of taste (which name, which quality order) has no "less": any change of
  it is asked.

Only what matters is compared. Settings about copies say nothing while the folder asks about each
copy, and those about loudness nothing while loudness is off.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

from beatneat.domain.inbox import InboxChoices, Wider

# Raise this number when an update of BeatNeat makes a step do more than before. Every folder then
# asks once. Say in the changelog what is new.
STEPS_DO: Final = 1
# The value of a followed setting that this version couldn't read. It is never one that was allowed.
UNREADABLE: Final = "?unreadable"


@dataclass(frozen=True, slots=True)
class Terms:
    """Everything a permission is given for."""

    choices: InboxChoices
    # The settings of other pages, by key, as JSON values.
    followed: Mapping[str, object]
    steps_do: int = STEPS_DO


type _Rule = Callable[[object, object], bool]
type _When = Callable[[InboxChoices, Mapping[str, object]], bool]


def _any_change(allowed: object, now: object) -> bool:
    return allowed != now


def _ladder(*steps: object | frozenset[object]) -> _Rule:
    """Careful first. Values in one set are both different and equally careful: they are asked."""

    ranks: dict[object, int] = {}
    for number, step in enumerate(steps):
        for value in step if isinstance(step, frozenset) else (step,):
            ranks[value] = number

    def more(allowed: object, now: object) -> bool:
        if allowed == now:
            return False
        try:
            return ranks[now] >= ranks[allowed]
        except (KeyError, TypeError):  # a value this version doesn't know
            return True

    return more


def _number(more_when: int) -> _Rule:
    """1: a higher number allows more. -1: a lower one does."""

    def more(allowed: object, now: object) -> bool:
        if allowed == now:
            return False
        if not isinstance(allowed, (int, float)) or not isinstance(now, (int, float)):
            return True
        return (now - allowed) * more_when > 0

    return more


_ON_ASKS: Final = _ladder(False, True)
_OFF_ASKS: Final = _ladder(True, False)
_FIELD: Final = _ladder(
    "never_change", frozenset({"fill_if_empty", "strong_evidence_only"}), "propose"
)


def _writes(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return True


def _moves(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.move


def _tags(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.tags


def _tempo(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.tempo_key


def _covers(choices: InboxChoices, followed: Mapping[str, object]) -> bool:
    return choices.tags and followed.get("embed_artwork") is not False


def _copies(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.copies in ("better", "new")


def _better(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.copies == "better"


def _loudness(choices: InboxChoices, _followed: Mapping[str, object]) -> bool:
    return choices.loudness != "off"


def _loudness_tags(choices: InboxChoices, followed: Mapping[str, object]) -> bool:
    return choices.loudness != "off" and followed.get("loudness_tags_enabled") is not False


# The settings of other pages that the Inbox follows and that ask when they allow more: the rows
# with "Asks" in the plan's list, one key each. When each matters, and what "more" is.
# Everything else of those pages counts from the next run without a question.
FOLLOWED: Final[Mapping[str, tuple[_When, _Rule]]] = MappingProxyType(
    {
        # Tags and names > File and folder names.
        "naming_template": (_moves, _any_change),
        "path_update_mode": (_moves, _ladder("keep_current", "standardized")),
        "include_disc_when_single": (_moves, _any_change),
        # Tags and names > Which tags may change.
        **{
            f"field_policy_{name}": (_tags, _FIELD)
            for name in (
                "title",
                "artist",
                "album",
                "date",
                "genre",
                "composer",
                "producer",
                "publisher",
            )
        },
        "field_policy_bpm": (_tempo, _FIELD),
        "field_policy_initial_key": (_tempo, _FIELD),
        "field_policy_reviewer_values": (_tags, _ladder("apply", "exempt")),
        # Tags and names: more tags than those above, and artist names in another alphabet.
        **{
            key: (_tags, _ON_ASKS)
            for key in (
                "fill_missing_disc_titles",
                "fill_missing_sort_names",
                "fill_missing_song_artists",
                "fill_missing_conductor",
                "fill_missing_orchestra",
                "fill_missing_soloists",
                "song_artists_id3v24",
                "classical_work_tags",
                "artist_names_alphabet",
            )
        },
        # Automation > Full Auto: how sure BeatNeat must be.
        "full_auto_moderate_evidence": (
            _writes,
            _ladder("skip", "hold_track", "apply_confident_fields"),
        ),
        "full_auto_identity_mismatch": (_writes, _ladder("review", "write_confident_fields")),
        "full_auto_fingerprint_disagrees_release": (_writes, _ladder("review", "allow")),
        "full_auto_placeholder_title": (_writes, _ladder("review", "allow")),
        "full_auto_proposal_without_release": (_writes, _ladder("review", "identity_fields")),
        "full_auto_unreliable_header_duration": (_writes, _ladder("review", "decoded")),
        "full_auto_album_artist_variant": (_writes, _ladder("review", "write")),
        "full_auto_single_only_automatic_last_year": (_writes, _number(1)),
        # On: a look-alike settles it. Off: only the exact match does, and others wait. Either way
        # other songs go ahead than the person allowed.
        "full_auto_verify_va_originals": (_writes, _any_change),
        "full_auto_hold_compilation_albums": (_writes, _OFF_ASKS),
        "full_auto_single_album_proof": (_writes, _OFF_ASKS),
        # On: BeatNeat settles such a song by itself. Off: it stays in Review.
        "full_auto_keep_live_remix_sources": (_writes, _ON_ASKS),
        # How many songs of an album have to lie together before that proves the album.
        "full_auto_album_folder_min_tracks": (_writes, _number(-1)),
        "discogs_release_proof_full_auto": (_writes, _ladder("review_only", "automatic")),
        "credit_model_full_auto": (_writes, _ladder("review_only", "automatic")),
        "duration_mismatch_hold": (_writes, _ladder("hold_for_listen", "decoded_length")),
        "identity_fingerprint_conflict": (
            _writes,
            _ladder("hold_for_listen", frozenset({"fingerprint_identity", "tags"})),
        ),
        "research_embedded_identity_conflict": (_writes, _ladder("review", "off")),
        "research_confidence_routing": (_writes, _any_change),
        "research_confidence_threshold_percent": (_writes, _number(-1)),
        # Automation > Full Auto: what a person decided, plays kept elsewhere, cue sheets.
        "full_auto_reviewed_metadata": (_writes, _ladder("protect", "suggest", "automatic")),
        "reviewer_decisions_in_full_auto": (_writes, _OFF_ASKS),
        "reviewer_decision_covers_in_full_auto": (_covers, _OFF_ASKS),
        "reviewer_decision_stale_route": (
            _writes,
            _ladder("hold", "ordinary_attention", "ordinary"),
        ),
        "full_auto_media_server_history": (_writes, _ladder("review", "change_anyway")),
        "full_auto_cue_sheets": (_moves, _ladder("review", "change_anyway")),
        # Covers and art > Writing covers.
        "embed_artwork": (_tags, _ON_ASKS),
        "field_policy_cover": (_covers, _FIELD),
        "cover_write_keep_larger_existing": (_covers, _OFF_ASKS),
        "allow_web_artwork_in_full_auto": (_covers, _ON_ASKS),
        "full_auto_representative_covers": (
            _covers,
            _ladder("never", "pins_only", "automatic_when_none"),
        ),
        "confirm_artwork_replacement": (_covers, _OFF_ASKS),
        "full_auto_store_graphic_cover": (
            _covers,
            _ladder("hold", frozenset({"hold_cover", "keep_current", "never_embed"}), "embed"),
        ),
        # Duplicates: what counts as a copy.
        "duplicate_copies_required_proof": (
            _copies,
            _ladder("identical_audio", "fingerprint", "recording"),
        ),
        "duplicate_copies_recording_proof": (
            _copies,
            _ladder("fingerprints_agree", "recording_id"),
        ),
        "duplicate_copies_duration_tolerance_seconds": (_copies, _number(1)),
        "duplicate_copies_album_scope": (_copies, _ladder("same_album", "any_album")),
        "duplicate_copies_acoustic_match": (_copies, _any_change),
        "duplicate_copies_other_mix": (
            _copies,
            _ladder("different_recording", "same_recording"),
        ),
        "duplicate_copies_numbered_titles": (
            _copies,
            _ladder("distinct_performances", "copy_marker"),
        ),
        "duplicate_copies_video_tracks": (_copies, _ladder("leave_out", "include")),
        "duplicate_copies_sound_workshop": (_copies, _ladder("leave_alone", "like_any_other")),
        # Duplicates: whole albums stay together.
        "duplicate_copies_keep_whole_albums": (_copies, _OFF_ASKS),
        "duplicate_copies_whole_album_min_tracks": (_copies, _number(1)),
        # Duplicates: which copy is better.
        "duplicate_copies_analysis_enabled": (_better, _OFF_ASKS),
        "duplicate_copies_keep_per_format_class": (
            _better,
            _ladder("per_format_class", "single_best"),
        ),
        **{
            f"duplicate_copies_{name}": (_better, _any_change)
            for name in (
                "location_priority",
                "prefer_fitting_folders",
                "rank_sync_backups_last",
                "quality_order",
                "quality_model",
                "quality_factors",
                "quality_bitrate_band_percent",
                "quality_vbr_preference",
                "quality_vbr_credit_percent",
                "quality_codec_equivalence",
                "quality_clipping_per_minute",
                "quality_quiet_margin_lu",
                "quality_dr_margin_db",
                "quality_remaster",
                "transcode_sensitivity",
                "repairable_defects",
                "repair_bitrate_steps",
                "repair_over_transcode",
            )
        },
        # Duplicates: rating, plays and playlist places. These count too when the person answers
        # about a copy, because no second question follows.
        "duplicate_copies_carry_user_data": (
            _writes,
            _ladder("carry_or_refuse", "carry_best_effort", "off"),
        ),
        "duplicate_copies_user_data_rating": (_writes, _any_change),
        "duplicate_copies_user_data_play_counts": (
            _writes,
            _ladder(frozenset({"add", "highest"}), "off"),
        ),
        "duplicate_copies_user_data_tags": (_writes, _any_change),
        "duplicate_copies_user_data_file_frames": (_writes, _any_change),
        # Audio and formats > Playback loudness.
        "loudness_tags_enabled": (_loudness, _ON_ASKS),
        "audio_leveling_mode": (_loudness_tags, _any_change),
        "audio_leveling_target_lufs": (_loudness_tags, _any_change),
        "audio_leveling_missing_only": (_loudness_tags, _OFF_ASKS),
        "loudness_tags_reference_lufs": (_loudness_tags, _any_change),
        "loudness_tags_album": (_loudness_tags, _any_change),
        "loudness_tags_true_peak": (_loudness_tags, _any_change),
        "loudness_tags_write_mode": (_loudness_tags, _ladder("missing", "recompute")),
        # Backups and recovery: what Undo can bring back.
        "backup_strategy": (_writes, _ladder("full_file", "database_history")),
        "journal_tag_before_state": (_writes, _OFF_ASKS),
        "local_removal_destination": (
            _writes,
            _ladder("managed_recovery", "windows_recycle_bin"),
        ),
    }
)


def _same_place(first: object, second: object) -> bool:
    if first is None or second is None:
        return first is second
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def wider_choices(allowed: InboxChoices, now: InboxChoices) -> list[Wider]:
    """The folder's own steps. What isn't named here never asks: how often, waiting, pausing."""

    found: list[Wider] = []

    def more(name: str, before: object, after: object) -> None:
        found.append(Wider(name, _shown(before), _shown(after)))

    for name in ("repair", "tempo_key", "mood", "tags", "move"):
        if getattr(now, name) and not getattr(allowed, name):
            more(name, False, True)
    if now.move:
        # "Do not move" says nothing about a place, so with it a new place is new as well.
        if not _same_place(allowed.destination, now.destination) or not allowed.move:
            more("destination", allowed.destination if allowed.move else None, now.destination)
        if now.remove_empty and not (allowed.move and allowed.remove_empty):
            more("remove_empty", False, True)
    if now.loudness != "off" and allowed.loudness != now.loudness:
        more("loudness", allowed.loudness, now.loudness)
    if now.unsure_album != "whole_album" and allowed.unsure_album != now.unsure_album:
        more("unsure_album", allowed.unsure_album, now.unsure_album)
    if now.copies != "ask" and allowed.copies != now.copies:
        more("copies", allowed.copies, now.copies)
    if (
        now.copies in ("better", "new")
        and now.copy_tags != "old"
        and allowed.copy_tags != now.copy_tags
    ):
        more("copy_tags", allowed.copy_tags, now.copy_tags)
    if now.playlist is not None and now.playlist_programs:
        had = allowed.playlist_programs if allowed.playlist is not None else ()
        if set(now.playlist_programs) - set(had):
            more("playlist_programs", list(had), list(now.playlist_programs))
        if allowed.playlist != now.playlist:
            more("playlist", allowed.playlist, now.playlist)
        # An ID is the playlist itself, whatever its name says. Without one the name counts.
        before = dict(allowed.playlist_ids) if allowed.playlist is not None else {}
        ids = {
            program: number
            for program, number in now.playlist_ids
            if program in now.playlist_programs and before.get(program) != number
        }
        if ids:
            more("playlist_ids", {name: before.get(name, "") for name in ids}, ids)
        # The one program for which BeatNeat writes a file: only in the folder that was allowed.
        file = "playlist_file"
        if file in now.playlist_programs:
            place = allowed.playlist_folder if file in had else None
            if now.playlist_folder is not None and not _same_place(place, now.playlist_folder):
                more("playlist_folder", place, now.playlist_folder)
    if now.daily_limit > allowed.daily_limit:
        more("daily_limit", allowed.daily_limit, now.daily_limit)
    return found


def wider(allowed: Terms, now: Terms) -> tuple[Wider, ...]:
    """What ``now`` lets the folder do that ``allowed`` doesn't, one entry each. Empty: nothing.

    A folder that prepares only does nothing, so nothing can be wider.
    """

    if now.choices.mode == "prepare_only":
        return ()
    found: list[Wider] = []
    if allowed.choices.mode == "prepare_only":
        found.append(Wider("mode", _shown(allowed.choices.mode), _shown(now.choices.mode)))
    if now.steps_do > allowed.steps_do:
        found.append(Wider("steps_do", str(allowed.steps_do), str(now.steps_do)))
    found += wider_choices(allowed.choices, now.choices)
    for key, (matters, more) in FOLLOWED.items():
        if not matters(now.choices, now.followed):
            continue
        value = now.followed.get(key, UNREADABLE)
        if key not in allowed.followed or value == UNREADABLE:
            found.append(Wider(key, _shown(allowed.followed.get(key, "")), _shown(value)))
        elif more(allowed.followed[key], value):
            found.append(Wider(key, _shown(allowed.followed[key]), _shown(value)))
    return tuple(found)


def _shown(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


__all__ = ["FOLLOWED", "STEPS_DO", "UNREADABLE", "Terms", "wider", "wider_choices"]

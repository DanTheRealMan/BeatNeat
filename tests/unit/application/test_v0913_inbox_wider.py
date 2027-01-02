"""What allows more than a permission does: every choice and every followed setting, both ways."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import fields, replace
from itertools import combinations, product
from pathlib import Path
from typing import Any, get_args

import pytest

from beatneat.application.inbox_wider import (
    FOLLOWED,
    STEPS_DO,
    UNREADABLE,
    Terms,
    wider,
    wider_choices,
)
from beatneat.config import UserSettings
from beatneat.domain.inbox import (
    CHOICE_VALUES,
    SWITCHES,
    InboxChoices,
    checked_choice,
    choices_document,
    choices_of,
)

# Everything is on, so every followed setting matters.
ALL = InboxChoices(
    destination=Path("C:/Music").absolute(),
    mode="my_choice",
    mood=True,
    loudness="playback_tags",
    copies="better",
    copy_tags="new",
    playlist="New Music",
    playlist_programs=("plex",),
)
# What the followed settings have when the permission is given: each on a value from which
# "more" and "less" can be tried.
SAID: dict[str, object] = {
    key: UserSettings.model_fields[key].get_default(call_default_factory=True) for key in FOLLOWED
} | {"embed_artwork": True, "loudness_tags_enabled": True}

CODECS = {"mp2": 70, "aac": 130, "vorbis": 130, "opus": 160, "wma": 100}

# Careful value first, then one that allows more. The way back never asks.
MORE: tuple[tuple[str, Any, Any], ...] = (
    ("path_update_mode", "keep_current", "standardized"),
    *(
        (f"field_policy_{name}", careful, free)
        for name in ("title", "genre", "bpm", "cover")
        for careful, free in (
            ("never_change", "fill_if_empty"),
            ("never_change", "strong_evidence_only"),
            ("fill_if_empty", "propose"),
            ("strong_evidence_only", "propose"),
        )
    ),
    ("field_policy_reviewer_values", "apply", "exempt"),
    ("full_auto_moderate_evidence", "skip", "hold_track"),
    ("full_auto_moderate_evidence", "hold_track", "apply_confident_fields"),
    ("full_auto_identity_mismatch", "review", "write_confident_fields"),
    ("full_auto_fingerprint_disagrees_release", "review", "allow"),
    ("full_auto_placeholder_title", "review", "allow"),
    ("full_auto_proposal_without_release", "review", "identity_fields"),
    ("full_auto_unreliable_header_duration", "review", "decoded"),
    ("full_auto_album_artist_variant", "review", "write"),
    ("full_auto_single_only_automatic_last_year", 1966, 1990),
    ("full_auto_hold_compilation_albums", True, False),
    ("full_auto_single_album_proof", True, False),
    ("full_auto_keep_live_remix_sources", False, True),
    ("full_auto_album_folder_min_tracks", 3, 2),
    ("discogs_release_proof_full_auto", "review_only", "automatic"),
    ("credit_model_full_auto", "review_only", "automatic"),
    ("reviewer_decisions_in_full_auto", True, False),
    ("reviewer_decision_covers_in_full_auto", True, False),
    ("reviewer_decision_stale_route", "hold", "ordinary_attention"),
    ("reviewer_decision_stale_route", "ordinary_attention", "ordinary"),
    *(
        (key, False, True)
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
    ),
    ("backup_strategy", "full_file", "database_history"),
    ("journal_tag_before_state", True, False),
    ("duration_mismatch_hold", "hold_for_listen", "decoded_length"),
    ("identity_fingerprint_conflict", "hold_for_listen", "tags"),
    ("research_embedded_identity_conflict", "review", "off"),
    ("research_confidence_threshold_percent", 95, 90),
    ("full_auto_reviewed_metadata", "protect", "suggest"),
    ("full_auto_reviewed_metadata", "suggest", "automatic"),
    ("full_auto_media_server_history", "review", "change_anyway"),
    ("full_auto_cue_sheets", "review", "change_anyway"),
    ("embed_artwork", False, True),
    ("cover_write_keep_larger_existing", True, False),
    ("allow_web_artwork_in_full_auto", False, True),
    ("full_auto_representative_covers", "never", "pins_only"),
    ("full_auto_representative_covers", "pins_only", "automatic_when_none"),
    ("confirm_artwork_replacement", True, False),
    ("full_auto_store_graphic_cover", "hold", "keep_current"),
    ("full_auto_store_graphic_cover", "hold_cover", "embed"),
    ("duplicate_copies_analysis_enabled", True, False),
    ("duplicate_copies_required_proof", "identical_audio", "fingerprint"),
    ("duplicate_copies_required_proof", "fingerprint", "recording"),
    ("duplicate_copies_recording_proof", "fingerprints_agree", "recording_id"),
    ("duplicate_copies_duration_tolerance_seconds", 2.0, 5.0),
    ("duplicate_copies_album_scope", "same_album", "any_album"),
    ("duplicate_copies_other_mix", "different_recording", "same_recording"),
    ("duplicate_copies_numbered_titles", "distinct_performances", "copy_marker"),
    ("duplicate_copies_video_tracks", "leave_out", "include"),
    ("duplicate_copies_sound_workshop", "leave_alone", "like_any_other"),
    ("duplicate_copies_keep_whole_albums", True, False),
    ("duplicate_copies_whole_album_min_tracks", 4, 9),
    ("duplicate_copies_keep_per_format_class", "per_format_class", "single_best"),
    ("duplicate_copies_carry_user_data", "carry_or_refuse", "carry_best_effort"),
    ("duplicate_copies_carry_user_data", "carry_best_effort", "off"),
    ("duplicate_copies_user_data_play_counts", "add", "off"),
    ("loudness_tags_enabled", False, True),
    ("audio_leveling_missing_only", True, False),
    ("loudness_tags_write_mode", "missing", "recompute"),
    ("local_removal_destination", "managed_recovery", "windows_recycle_bin"),
)
# A matter of taste: any other value is asked, there and back.
TASTE: tuple[tuple[str, Any, Any], ...] = (
    ("full_auto_verify_va_originals", True, False),
    ("naming_template", "{artist}/{title}.mp3", "{album_artist}/{title}.mp3"),
    ("include_disc_when_single", True, False),
    ("field_policy_title", "fill_if_empty", "strong_evidence_only"),
    ("identity_fingerprint_conflict", "fingerprint_identity", "tags"),
    ("research_confidence_routing", "score", "calibrated"),
    ("duplicate_copies_acoustic_match", "measure", "off"),
    ("duplicate_copies_location_priority", ["*"], [str(Path("A").absolute()), "*"]),
    ("duplicate_copies_prefer_fitting_folders", True, False),
    ("duplicate_copies_rank_sync_backups_last", True, False),
    (
        "duplicate_copies_quality_order",
        "lossless_bitrate_integrity",
        "lossless_integrity_bitrate",
    ),
    ("duplicate_copies_quality_model", "detailed", "basic"),
    ("duplicate_copies_quality_factors", ["integrity"], ["bitrate", "integrity"]),
    ("duplicate_copies_quality_bitrate_band_percent", 10, 5),
    ("duplicate_copies_quality_vbr_preference", "comparable", "off"),
    ("duplicate_copies_quality_vbr_credit_percent", 25, 0),
    ("duplicate_copies_quality_codec_equivalence", {**CODECS, "mp3": 100}, {**CODECS, "mp3": 90}),
    ("duplicate_copies_quality_clipping_per_minute", 50.0, 1.0),
    ("duplicate_copies_quality_quiet_margin_lu", 10.0, 5.0),
    ("duplicate_copies_quality_dr_margin_db", 3.0, 1.0),
    ("duplicate_copies_quality_remaster", "after_measured", "off"),
    ("duplicate_copies_transcode_sensitivity", "balanced", "aggressive"),
    ("duplicate_copies_repairable_defects", "repair_better_copy", "prefer_no_repair"),
    ("duplicate_copies_repair_bitrate_steps", 1, 2),
    ("duplicate_copies_repair_over_transcode", True, False),
    ("duplicate_copies_user_data_rating", "prefer_kept", "prefer_highest"),
    ("duplicate_copies_user_data_play_counts", "add", "highest"),
    ("duplicate_copies_user_data_tags", "user_added", "off"),
    ("duplicate_copies_user_data_file_frames", "same_or_fmps", "off"),
    ("audio_leveling_mode", "track", "both"),
    ("audio_leveling_target_lufs", -18, -14),
    ("loudness_tags_reference_lufs", -18, -23),
    ("loudness_tags_album", True, False),
    ("loudness_tags_true_peak", True, False),
)
# Settings of the same pages that count from the next run without a question, and why.
NEXT_RUN: Mapping[str, str] = {
    # Full Auto by hand and its own runs. An Inbox run has its own steps and sizes.
    "full_auto_processing_enabled": "not needed for a folder",
    "confirm_full_auto_processing": "a run that a person starts by hand",
    "intake_full_auto": "a run that a person starts by hand",
    "reviewer_decision_pending_attention": "only says more or less",
    "reviewer_decisions_close_research": "what comes to Review again",
    "reviewer_values_clear": "values that a person enters",
    "full_auto_batch_size": "size of a run",
    "full_auto_plex_tail": "media servers",
    "full_auto_preview_identity_reuse": "speed only",
    "full_auto_album_move_undo": "how Undo groups songs",
    "full_auto_recovery_response": "stops before the first write",
    "full_auto_quarantine_compilation_folder_art": "leaves art out",
    "full_auto_cover_only_without_candidate": "songs that were held wait in the Inbox",
    "full_auto_reviewed_cover_on_held_tracks": "songs that were held wait in the Inbox",
    "full_auto_reviewed_cover_store": "covers a person reviewed",
    "full_auto_reviewed_cover_retry": "covers a person reviewed",
    "full_auto_reviewed_cover_resolution": "covers a person reviewed",
    "full_auto_store_graphic_album_change": "only says more or less about a cover",
    # Copies: what one looks like, and speed.
    "duplicate_copies_carry_metadata": "the Inbox has its own choice (tags and cover)",
    "duplicate_copies_carry_skip_compilations": "the Inbox has its own choice (tags and cover)",
    "duplicate_copies_compare_after_scan": "speed only",
    "duplicate_copies_collect_steps": "how the Duplicates page works",
    "duplicate_copies_remember_exclusions": "how the Duplicates page works",
    "duplicate_copies_offer_album_override": "how the Duplicates page works",
    "duplicate_copies_pattern_pilot_groups": "how the Duplicates page works",
    "duplicate_copies_compact_threshold": "how the Duplicates page works",
    "duplicate_copies_max_hashed_gb": "speed only",
    "duplicate_copies_analysis_seconds": "how much of a file is measured",
    "duplicate_copies_analysis_workers": "speed only",
    "duplicate_copies_analysis_on_preview": "speed only",
    "duplicate_copies_analysis_preview_max_files": "speed only",
    "duplicate_copies_analysis_skip_folders": "speed only",
    "duplicate_copies_repair_kept_copies": "the repair step has its own switch",
    "duplicate_copies_playlist_target": "media servers",
    "duplicate_copies_user_data_target": "media servers",
    # Loudness tags change no sound. These belong to the leveling of the sound itself.
    "audio_leveling_method": "changes the sound, which the Inbox never does",
    "audio_leveling_allow_lossy_reencode": "changes the sound, which the Inbox never does",
    "audio_leveling_physical_both": "changes the sound, which the Inbox never does",
    "audio_leveling_aac_gain": "changes the sound, which the Inbox never does",
}


def _asked(allowed: Terms, now: Terms) -> list[str]:
    return [row.name for row in wider(allowed, now)]


def _terms(choices: InboxChoices = ALL, **followed: object) -> Terms:
    return Terms(choices, {**SAID, **followed})


@pytest.mark.parametrize(("key", "careful", "free"), MORE)
def test_a_followed_setting_that_allows_more_is_asked(key: str, careful: Any, free: Any) -> None:
    assert _asked(_terms(**{key: careful}), _terms(**{key: free})) == [key]
    assert _asked(_terms(**{key: free}), _terms(**{key: careful})) == []
    assert _asked(_terms(**{key: free}), _terms(**{key: free})) == []


@pytest.mark.parametrize(("key", "one", "other"), TASTE)
def test_a_setting_of_taste_is_asked_both_ways(key: str, one: Any, other: Any) -> None:
    assert _asked(_terms(**{key: one}), _terms(**{key: other})) == [key]
    assert _asked(_terms(**{key: other}), _terms(**{key: one})) == [key]


def test_every_followed_setting_is_tried_above_with_values_the_settings_know() -> None:
    tried = {key for key, _one, _other in (*MORE, *TASTE)}
    policies = {key for key in FOLLOWED if key.startswith("field_policy_")}
    assert tried | policies == set(FOLLOWED)
    for key, *values in (*MORE, *TASTE):
        for value in values:
            assert getattr(UserSettings(**{key: value}), key) == value
    # A new value of a list has to get its place here before it is followed.
    for key, field in ((key, UserSettings.model_fields[key]) for key in FOLLOWED):
        known = [value for row in (*MORE, *TASTE) if row[0] == key for value in row[1:]]
        if (
            key not in policies
            and get_args(field.annotation)
            and "Literal" in str(field.annotation)
        ):
            for value in get_args(field.annotation):
                allowed, now = _terms(**{key: known[0]}), _terms(**{key: value})
                assert value == known[0] or _asked(allowed, now) or _asked(now, allowed), (
                    key,
                    value,
                )


def test_a_new_setting_of_these_pages_must_be_followed_or_named_as_harmless() -> None:
    pages = (
        "full_auto_",
        "field_policy_",
        "duplicate_copies_",
        "loudness_tags_",
        "audio_leveling_",
        "reviewer_",
        "fill_missing_",
    )
    keys = {key for key in UserSettings.model_fields if key.startswith(pages) or "full_auto" in key}
    alone = {key for key in FOLLOWED if not key.startswith(pages) and "full_auto" not in key}
    assert alone <= set(UserSettings.model_fields)
    assert keys - set(FOLLOWED) == set(NEXT_RUN)


def test_an_unknown_an_unreadable_and_a_missing_value_are_asked() -> None:
    key = "full_auto_reviewed_metadata"
    assert _asked(_terms(), _terms(**{key: "something new"})) == [key]
    assert _asked(_terms(**{key: "something new"}), _terms(**{key: "protect"})) == [key]
    assert _asked(_terms(), _terms(**{key: UNREADABLE})) == [key]
    assert _asked(_terms(**{key: UNREADABLE}), _terms(**{key: UNREADABLE})) == [key]
    without = {name: value for name, value in SAID.items() if name != key}
    assert _asked(Terms(ALL, without), _terms()) == [key]
    assert _asked(_terms(), Terms(ALL, without)) == [key]
    number = "research_confidence_threshold_percent"
    assert _asked(_terms(), _terms(**{number: "95"})) == [number]


def test_an_update_whose_steps_do_more_asks_once() -> None:
    assert _asked(replace(_terms(), steps_do=STEPS_DO - 1), _terms()) == ["steps_do"]
    assert _asked(replace(_terms(), steps_do=STEPS_DO + 1), _terms()) == []


CHOICES: tuple[tuple[dict[str, Any], dict[str, Any], list[str]], ...] = (
    ({"repair": False}, {"repair": True}, ["repair"]),
    ({"tempo_key": False}, {"tempo_key": True}, ["tempo_key"]),
    ({"mood": False}, {"mood": True}, ["mood"]),
    ({"tags": False}, {"tags": True}, ["tags"]),
    ({"loudness": "off"}, {"loudness": "playback_tags"}, ["loudness"]),
    ({"move": False}, {"move": True}, ["move", "destination", "remove_empty"]),
    ({"remove_empty": False}, {"remove_empty": True}, ["remove_empty"]),
    ({"unsure_album": "whole_album"}, {"unsure_album": "sure_songs"}, ["unsure_album"]),
    ({"daily_limit": 250}, {"daily_limit": 5_000}, ["daily_limit"]),
    ({"playlist": None}, {"playlist": "Party"}, ["playlist_programs", "playlist"]),
    (
        {"playlist_programs": ()},
        {"playlist_programs": ("plex", "kodi")},
        ["playlist_programs"],
    ),
    ({"copies": "ask"}, {"copies": "better"}, ["copies"]),
    ({"copies": "ask", "copy_tags": "old"}, {"copies": "new"}, ["copies", "copy_tags"]),
    ({"copy_tags": "old"}, {"copy_tags": "new"}, ["copy_tags"]),
    ({"mode": "prepare_only"}, {"mode": "clean_and_file"}, ["mode"]),
)


@pytest.mark.parametrize(("careful", "free", "names"), CHOICES)
def test_a_choice_of_the_folder_that_allows_more_is_asked(
    careful: dict[str, Any], free: dict[str, Any], names: list[str]
) -> None:
    less, more = _terms(replace(ALL, **careful)), _terms(replace(ALL, **free))
    assert _asked(less, more) == names
    assert _asked(more, less) == []


# Every value that is tried of each choice, against every other one.
DAILY = [number for number in CHOICE_VALUES["daily_limit"] if isinstance(number, int)]
VALUES: Mapping[str, tuple[Any, ...]] = {
    **{name: values for name, values in CHOICE_VALUES.items()},
    **{name: (False, True) for name in SWITCHES},
    "destination": (None, Path("C:/Music").absolute(), Path("D:/More").absolute()),
    "check_time": ("03:00", "12:00"),
    "playlist": (None, "New Music", "Party"),
    "playlist_programs": ((), ("plex",), ("kodi",), ("plex", "kodi"), ("playlist_file",)),
    "playlist_folder": (None, Path("C:/Lists").absolute(), Path("D:/Lists").absolute()),
    "playlist_ids": ((), (("plex", "7"),), (("plex", "8"),), (("plex", "7"), ("kodi", "1"))),
}
# With these around it, each choice is tried where it matters and where it doesn't.
AROUND: tuple[dict[str, Any], ...] = (
    {},
    {"mode": "prepare_only"},
    {"move": False, "tags": False, "loudness": "off", "playlist": None},
    {"copies": "ask", "playlist_programs": ()},
    {"playlist_programs": ("plex", "kodi", "playlist_file")},
    {"playlist_programs": ("playlist_file",), "playlist_folder": Path("C:/Lists").absolute()},
    {"copies": "both", "remove_empty": False},
    {"copies": "new", "copy_tags": "old", "daily_limit": 250},
)


def _powers(choices: InboxChoices) -> set[str]:
    """Everything the folder may do without a question, one word each. Written apart from the
    program: from the dialog and the list of choices, not from the comparison."""

    if choices.mode == "prepare_only":
        return set()
    may = {
        name for name in ("repair", "tempo_key", "mood", "tags", "move") if getattr(choices, name)
    }
    if choices.loudness == "playback_tags":
        may.add("loudness")
    if choices.unsure_album == "sure_songs":
        may.add("part of an album")
    if choices.move:
        may.add(f"to {choices.destination}")
        if choices.remove_empty:
            may.add("remove an empty folder")
    if choices.copies != "ask":
        may.add(f"copies: {choices.copies}")
    if choices.copies in ("better", "new") and choices.copy_tags != "old":
        may.add(f"tags of a copy: {choices.copy_tags}")
    if choices.playlist and choices.playlist_programs:
        may.add(f"playlist {choices.playlist}")
        may |= {f"playlist in {program}" for program in choices.playlist_programs}
        may |= {
            f"playlist {number} of {program}"
            for program, number in choices.playlist_ids
            if program in choices.playlist_programs
        }
        if "playlist_file" in choices.playlist_programs and choices.playlist_folder:
            may.add(f"files in {choices.playlist_folder}")
    return may | {f"song {number}" for number in DAILY if number <= choices.daily_limit}


def test_every_value_of_every_choice_against_every_other_one() -> None:
    """More is asked and nothing else: exactly when the folder may do something new."""

    assert set(VALUES) == {item.name for item in fields(InboxChoices)}
    tried = 0
    for around in AROUND:
        for name, values in VALUES.items():
            for before, after in product(values, repeat=2):
                allowed = replace(ALL, **{**around, name: before})
                now = replace(ALL, **{**around, name: after})
                new = _powers(now) - _powers(allowed)
                asked = _asked(_terms(allowed), _terms(now))
                assert bool(asked) == bool(new), (around, name, before, after, new, asked)
                tried += 1
    # Two choices at once, so that one can't hide the other.
    names = ("mode", "move", "destination", "copies", "copy_tags", "playlist", "remove_empty")
    pairs = [
        replace(ALL, **{first: one, second: two})
        for first, second in combinations(names, 2)
        for one, two in product(VALUES[first], VALUES[second])
    ]
    for allowed, now in product(pairs, repeat=2):
        assert bool(wider_choices(allowed, now)) == bool(
            _powers(replace(now, mode="my_choice")) - _powers(replace(allowed, mode="my_choice"))
        ), (allowed, now)
    assert tried > 1_000


@pytest.mark.parametrize(
    ("one", "other"),
    (
        ({"destination": Path("C:/Music").absolute()}, {"destination": Path("D:/More").absolute()}),
        ({"playlist": "New Music"}, {"playlist": "Party"}),
        ({"playlist_ids": (("plex", "7"),)}, {"playlist_ids": (("plex", "8"),)}),
        ({"copies": "better"}, {"copies": "new"}),
        ({"copies": "both"}, {"copies": "new"}),
        ({"copy_tags": "new"}, {"copy_tags": "new_fill_gaps"}),
    ),
)
def test_another_way_of_doing_the_same_is_asked_both_ways(
    one: dict[str, Any], other: dict[str, Any]
) -> None:
    first, second = _terms(replace(ALL, **one)), _terms(replace(ALL, **other))
    assert _asked(first, second) == list(one)
    assert _asked(second, first) == list(one)


def test_waiting_checking_and_pausing_are_never_asked() -> None:
    other = replace(
        ALL,
        check_schedule="off",
        check_time="12:00",
        settle_minutes=2,
        album_wait_minutes=0,
        source_retry_days=7,
        playlist_wait_hours=72,
        run_songs=25,
        pause_full_screen=False,
        full_auto=True,
        mode="clean_and_file",
    )
    assert _asked(_terms(), _terms(other)) == []
    assert _asked(_terms(other), _terms()) == []


def test_only_what_matters_is_compared() -> None:
    quiet = replace(ALL, copies="ask", loudness="off", move=False, tags=False, tempo_key=False)
    changed: dict[str, object] = {key: UNREADABLE for key in FOLLOWED}
    asked = set(_asked(_terms(quiet), _terms(quiet, **changed)))
    assert not {key for key in asked if key.startswith(("field_policy_", "loudness", "naming"))}
    # Rating and plays count although each copy is asked: no second question follows.
    assert {key for key in asked if key.startswith("duplicate_copies_")} == {
        "duplicate_copies_carry_user_data",
        "duplicate_copies_user_data_rating",
        "duplicate_copies_user_data_play_counts",
        "duplicate_copies_user_data_tags",
        "duplicate_copies_user_data_file_frames",
    }
    prepares = replace(ALL, mode="prepare_only")
    assert _asked(_terms(), _terms(prepares, **changed)) == []


def test_the_same_folder_in_other_letters_is_the_same_on_windows() -> None:
    low, high = Path("C:/Music").absolute(), Path("C:/MUSIC").absolute()
    first, second = replace(ALL, destination=low), replace(ALL, destination=high)
    same = os.path.normcase("A") == os.path.normcase("a")
    assert _asked(_terms(first), _terms(second)) == ([] if same else ["destination"])


def test_choices_come_back_from_a_saved_document_exactly() -> None:
    document = choices_document(ALL)
    assert choices_of(document) == ALL
    for broken in (
        {**document, "more": 1},
        {name: value for name, value in document.items() if name != "tags"},
        {**document, "tags": 1},
        {**document, "daily_limit": 9_999_999},
        {**document, "daily_limit": True},
        {**document, "destination": "Music"},
        {**document, "check_time": "24:00"},
        {**document, "playlist": "a\nb"},
        {**document, "playlist": "a" * 201},
        {**document, "playlist_programs": ["other"]},
    ):
        with pytest.raises(ValueError, match="Inbox"):
            choices_of(broken)


@pytest.mark.parametrize("name", CHOICE_VALUES)
def test_every_value_of_a_list_is_taken_and_nothing_else(name: str) -> None:
    for value in CHOICE_VALUES[name]:
        assert checked_choice(name, value) == value
    for wrong in ("", None, -1, 3.5, [], "clean"):
        with pytest.raises(ValueError, match=name):
            checked_choice(name, wrong)

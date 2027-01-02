"""Saved settings this version can't read never stop it (0.9.12).

After going back from a newer version the saved document can hold a setting this version doesn't
have, a choice it doesn't offer or a new part of a connection; a damaged value looks the same.
:func:`readable_settings` sorts the document out:

* a setting this version doesn't have, and a new part of a connection, are left out;
* a list keeps the entries this version knows;
* any other value it can't read gives way to the setting's default, or to its careful value
  (:data:`SAFE_VALUES`) when the setting protects files, backups, money or access.

The document itself is never changed by reading it. ``UserSettingsRepository.save`` writes what
could not be read back as it was (:meth:`ReadableSettings.kept`), until the person chooses another
value, so a version that knows it finds it again. A document that is no JSON object is kept aside
by the first save.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Final

from pydantic import ValidationError

from beatneat.config import RETIRED_SETTINGS, UserSettings

# Where an unreadable document goes when settings are saved over it, followed by its digest.
UNREADABLE_DOCUMENT_KEY: Final = "user-settings-unreadable-v1:"
# Both forms of remote access must stay off when their settings cannot be read.
_ENABLE_REMOTE_ACCESS_ON_READ_ERROR: Final = False

# What a protection falls back to when its saved value can't be read and its default is not the
# most careful choice: it may never end up weaker than what the person had chosen. Everything the
# Careful profile sets is here (tests/unit/test_v0912_safe_start.py). A setting that keeps what a
# person decided or arranged (reviewer decisions, reviewed values, Plex playlists) is careful when
# it is on, its default.
SAFE_VALUES: Final[Mapping[str, Any]] = MappingProxyType(
    {
        # A stopped run, an approved repair or a server follow-up can proceed without
        # another question. A broken choice cannot stand in for that permission.
        "operation_runs_resume_after_restart": "manual",
        "operation_runs_resume_after_outage": "manual",
        "tranche_plex_outage": "fail",
        "duplicates_plex_outage": "refuse",
        "ai_evidence_in_research": "off",
        "lossless_conversion_enabled": False,
        "wav_processing": "tag_in_place",
        "content_mismatch_files": "leave",
        "reviewer_values_clear": "refuse",
        "album_change_track_numbers": "keep",
        "over_long_paths": "skip",
        "plex_agent_mismatch_fix": "report",
        "musicbrainz_mirror_fallback": "wait",
        "musicbrainz_mirror_requests_per_second": 1.0,
        "approved_copy_contradictions": "report_only",
        "approved_longer_copy_no_fingerprint": "hold",
        "approved_damage_handling": "skip",
        "duration_header_handling": "skip",
        "truncated_frame_handling": "skip",
        "deep_research_complete_deferred": "off",
        "fingerprint_retry_outdated_failures": "off",
        "plex_regroup_ignored_tags": "report",
        "plex_regroup_shared_containers": "refuse",
        "full_auto_representative_covers": "never",
        "operation_run_retention_days": 3650,
        "full_auto_reviewed_cover_on_held_tracks": False,
        "full_auto_reviewed_cover_store": False,
        "full_auto_reviewed_cover_retry": False,
        "full_auto_cover_only_without_candidate": False,
        "full_auto_quarantine_compilation_folder_art": False,
        "approve_values_without_research": False,
        "copy_shared_album_images": False,
        "move_folder_rest": False,
        "credits_restore_genres": False,
        "credits_restore_id3v1_comment": False,
        "comment_frames_restore_trailer": False,
        "plugin_evidence_in_deep_research": False,
        "kodi_scan_old_folders": False,
        "kodi_refresh_covers": False,
        "plex_nightly_followup": False,
        "plex_refresh_metadata": False,
        "plex_rescan_former_folders": False,
        "plex_check_resync_not_in_plex": False,
        "recovery_restore_plex_sync": False,
        "plex_merge_sync_album_splits": False,
        "plex_artist_repair_lock_titles": False,
        "plex_artist_repair_unmatch_contradicting": False,
        "plex_artist_repair_refile_tracks": False,
        "plex_artist_merge_agent_match_canonical": False,
        "plex_various_artists_after_sync": False,
        "installer_download_retention_days": 3650,
        "musicbrainz_mirror_url": None,
        # Questions before a write.
        "write_confirmation_policy": "always",
        "confirm_artwork_replacement": True,
        # What research, Full Auto and standing repairs may change.
        "full_auto_moderate_evidence": "hold_track",
        "full_auto_recovery_response": "pause",
        "field_policy_title": "never_change",
        "field_policy_artist": "never_change",
        "field_policy_album": "never_change",
        "field_policy_date": "never_change",
        "field_policy_genre": "never_change",
        "field_policy_composer": "never_change",
        "field_policy_producer": "never_change",
        "field_policy_publisher": "never_change",
        "field_policy_cover": "never_change",
        "field_policy_bpm": "never_change",
        "field_policy_initial_key": "never_change",
        "field_policy_reviewer_values": "apply",
        "path_update_mode": "keep_current",
        "trusted_tag_folders": [],
        "mp2_in_mp3_container": "report",
        "stale_frames_rewrite_consolidate": "confirm",
        "plex_empty_field_policy": "review_plex",
        "plex_regroup_after_write": "report",
        "plex_post_scan_sweep": "report",
        "plex_merge_split_albums_after_writes": "ask",
        # Copies, originals and backups.
        "duplicate_copies_required_proof": "identical_audio",
        "duplicate_copies_duration_tolerance_seconds": 0.0,
        "lossless_conversion_replace_originals": False,
        "backup_retention_days": 3650,
        # Money.
        "ai_evidence_monthly_ceiling_usd": 0.0,
        "ai_research_report_track_budget_usd": 0.01,
        "ai_research_report_run_budget_usd": 0.0,
        "ai_research_report_monthly_budget_usd": 0.0,
        "ai_cover_reading_image_budget_usd": 0.001,
        "ai_cover_reading_run_budget_usd": 0.0,
        "ai_cover_reading_monthly_budget_usd": 0.0,
        # Who BeatNeat contacts, and who may reach it.
        "musicbrainz_enabled": False,
        "deezer_enabled": False,
        "wikidata_release_corroboration_enabled": False,
        "update_check_schedule": "on_request",
        "sqlite_auto_update": "notify",
        "plugin_automation_installs": False,
        "automation_token_file_enabled": _ENABLE_REMOTE_ACCESS_ON_READ_ERROR,
        "automation_playback_token_enabled": _ENABLE_REMOTE_ACCESS_ON_READ_ERROR,
    }
)


@dataclass(frozen=True, slots=True)
class UnreadSettings:
    """The names of what this version could not read, each with a digest of what is saved."""

    # Not in this version, or with a part it doesn't know.
    unknown: Mapping[str, str] = field(default_factory=dict)
    # The setting's default or careful value is used.
    replaced: Mapping[str, str] = field(default_factory=dict)
    # The digest of a document that can't be read at all.
    document: str = ""
    kept_lists: tuple[str, ...] = ()

    def choices(self) -> dict[str, list[str]]:
        """Describe stand-ins without sending any saved text or paths to a client."""
        careful = (
            set(SAFE_VALUES) if self.document else set(SAFE_VALUES).intersection(self.replaced)
        )
        return {
            "careful": sorted(careful),
            "default": sorted(set(self.replaced) - careful),
            "partial": sorted(set(self.unknown).intersection(UserSettings.model_fields)),
            "kept_lists": sorted(self.kept_lists),
        }

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.unknown, *self.replaced, *self.kept_lists)))


@dataclass(frozen=True, slots=True)
class ReadableSettings:
    """One saved document as this version reads it."""

    text: str | None
    problem: UnreadSettings | None = None

    def settings(self) -> UserSettings:
        """A new object each time (its lists can be changed)."""

        if self.text is None:
            return UserSettings()
        return UserSettings.model_validate_json(self.text, context="saved_settings")

    def kept(self, saved: str, before: UserSettings, after: UserSettings) -> dict[str, Any]:
        """The parts of ``saved`` that a save of ``after`` leaves as they are. ``before`` is the
        document as this version read it: a setting that is still the same was not chosen here."""

        if self.problem is None or self.problem.document:
            return {}
        stored = _values(saved)
        return {
            name: stored[name]
            for name in self.problem.names
            if name in stored
            and (
                name not in UserSettings.model_fields
                or getattr(before, name) == getattr(after, name)
            )
        }


def _values(text: str) -> dict[str, Any]:
    """The saved values. NaN and Infinity are no JSON for SQLite: they stay as words."""

    stored = json.loads(text, parse_constant=str)
    if not isinstance(stored, dict):
        raise ValueError("no settings document")
    return stored


def _digest(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _errors(document: Mapping[str, Any]) -> dict[str, list[tuple[Any, ...]]]:
    """The settings of ``document`` that don't validate, with the place of each unknown part (an
    empty place: the value itself is refused)."""

    try:
        UserSettings.model_validate_json(json.dumps(document), context="saved_settings")
    except ValidationError as error:
        found: dict[str, list[tuple[Any, ...]]] = {}
        for entry in error.errors(include_input=False, include_url=False):
            place = entry["loc"]
            if not place or place[0] not in document:
                if len(document) <= 1:
                    return {name: [()] for name in document}
                # The text as a whole is refused (half a letter in one value): ask one by one.
                return {
                    name: places
                    for key, value in document.items()
                    for name, places in _errors({key: value}).items()
                }
            unknown = entry["type"] == "extra_forbidden" and len(place) > 1
            found.setdefault(str(place[0]), []).append(tuple(place[1:]) if unknown else ())
        return found
    return {}


def _without(value: Any, places: list[tuple[Any, ...]]) -> Any:
    """``value`` without the unknown parts at ``places``."""

    result = copy.deepcopy(value)
    for place in places:
        part = result
        for step in place[:-1]:
            part = part[step]
        del part[place[-1]]
    return result


def _reads(name: str, value: Any) -> bool:
    return not _errors({name: value})


def _rest(name: str, value: Any, places: list[tuple[Any, ...]]) -> tuple[bool, Any]:
    """What of ``value`` this version can use beside the parts it doesn't know."""

    if name in SAFE_VALUES:
        return False, None
    if all(places):
        try:
            rest = _without(value, places)
        except (KeyError, IndexError, TypeError):
            return False, None
        if _reads(name, rest):
            return True, rest
    if isinstance(value, list) and len(value) <= 1_000:
        entries = [entry for entry in value if _reads(name, [entry])]
        if entries and _reads(name, entries):
            return True, entries
    return False, None


@lru_cache(maxsize=8)
def readable_settings(text: str | None) -> ReadableSettings:
    """``text`` (one saved document) as this version reads it; remembered, because the settings
    are read often and a document with something unknown is tried several times."""

    if text is None:
        return ReadableSettings(None)
    try:
        UserSettings.model_validate_json(text, context="saved_settings")
        return ReadableSettings(text)
    except ValidationError:
        pass
    try:
        return _sorted_out(_values(text))
    except (ValueError, RecursionError):
        # Nothing says what was chosen: every protection takes its careful value.
        return ReadableSettings(
            json.dumps(dict(SAFE_VALUES)), UnreadSettings(document=_digest(text))
        )


def _sorted_out(stored: dict[str, Any]) -> ReadableSettings:
    known = {
        name: value
        for name, value in stored.items()
        if name in UserSettings.model_fields or name in RETIRED_SETTINGS
    }
    unknown = {name: _digest(value) for name, value in stored.items() if name not in known}
    replaced: dict[str, str] = {}
    for name, places in _errors(known).items():
        value = known.pop(name)
        usable, rest = _rest(name, value, places)
        if usable:
            known[name] = rest
            unknown[name] = _digest(value)
            continue
        replaced[name] = _digest(value)
        if name in SAFE_VALUES:
            known[name] = SAFE_VALUES[name]
    if "musicbrainz_mirror_url" in replaced:
        # No usable mirror must never turn a private lookup into a public one.
        known["musicbrainz_enabled"] = False
        replaced.setdefault("musicbrainz_enabled", replaced["musicbrainz_mirror_url"])
    return ReadableSettings(json.dumps(known), UnreadSettings(unknown, replaced))


__all__ = [
    "SAFE_VALUES",
    "UNREADABLE_DOCUMENT_KEY",
    "ReadableSettings",
    "UnreadSettings",
    "readable_settings",
]

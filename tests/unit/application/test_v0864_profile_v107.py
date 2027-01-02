"""0.8.64: settings profile v107, the release's one profile version.

Four topics travel in profiles, joined in ``V0864_PROFILE_FIELDS``: measuring mood, tempo and
key overnight (``V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS``: whether, the window's start and end,
and what is measured), when the playlist index checks the whole library
(``V0864_PLAYLIST_CHECK_PROFILE_FIELDS``: ``playlist_index_check_mode``) and what JRiver gets
when Duplicates removes a copy (``V0864_JRIVER_PROFILE_FIELDS``), and how often Plex's
whole play history is read again on its own (``V0864_PLEX_PLAYS_PROFILE_FIELDS``). A v106 profile
(0.8.63) and a v105 profile (0.8.62) still import, and the receiving computer keeps its own
0.8.64 choices.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0863_PROFILE_FIELDS,
    V0864_JRIVER_PROFILE_FIELDS,
    V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS,
    V0864_PLAYLIST_CHECK_PROFILE_FIELDS,
    V0864_PLEX_PLAYS_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

# Every 0.8.64 portable choice away from its default.
_CHOSEN = {
    "overnight_measure": "nightly",
    "overnight_measure_start": "01:30",
    "overnight_measure_end": "05:00",
    "overnight_measure_tempo_key": False,
    "overnight_measure_mood": False,
    "playlist_index_check_mode": "manual",
    "jriver_history_to_carry": "also_own_fields",
    "jriver_own_fields": "Mood Notes, Listening Room",
    "jriver_old_entries": "remove",
    "plex_plays_read_all_again": "weekly",
}


def test_the_0864_profile_topics_keep_their_fields_in_the_current_profile() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert V0864_PROFILE_FIELDS == (
        V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS
        | V0864_PLAYLIST_CHECK_PROFILE_FIELDS
        | V0864_JRIVER_PROFILE_FIELDS
        | V0864_PLEX_PLAYS_PROFILE_FIELDS
    )
    assert len(V0864_PROFILE_FIELDS) == 10
    assert set(_CHOSEN) == V0864_PROFILE_FIELDS
    assert UserSettings().playlist_index_check_mode == "background"
    assert not V0864_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0864_PROFILE_FIELDS & V0863_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(UserSettings(**_CHOSEN))
    assert document["schema"] == PROFILE_SCHEMA
    values = document["settings"]
    assert isinstance(values, dict)
    for field, value in _CHOSEN.items():
        assert values[field] == value, field
    assert (
        set(settings_profile._V106_PORTABLE_FIELDS)
        == set(values)
        - V0864_PROFILE_FIELDS
        - V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        - V0910_PROFILE_FIELDS
        - V0920_PROFILE_FIELDS
        - V0940_PROFILE_FIELDS
        - V0950_PROFILE_FIELDS
        - V0960_PROFILE_FIELDS
        - V0980_PROFILE_FIELDS
        - V0990_PROFILE_FIELDS
        - V09100_PROFILE_FIELDS
        - V0911_PROFILE_FIELDS
        - V0913_PROFILE_FIELDS
    )


def test_every_0864_choice_round_trips(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(UserSettings(**_CHOSEN), path)
    imported = service.preview_import(path, UserSettings()).settings
    for field, value in _CHOSEN.items():
        assert getattr(imported, field) == value, field


def _older_document(schema: str, settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.63 (v106) or 0.8.62 (v105) exported them."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    values = document["settings"]
    assert isinstance(values, dict)
    stripped = (
        V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
        | (V0863_PROFILE_FIELDS if schema == "v105" else frozenset())
    )
    for field in stripped:
        values.pop(field)
    return document


@pytest.mark.parametrize("schema", ["v106", "v105"])
def test_an_older_profile_imports_and_keeps_this_computers_0864_choices(
    schema: str, tmp_path: Path
) -> None:
    here = UserSettings(**_CHOSEN)
    path = tmp_path / f"{schema}.json"
    path.write_text(
        json.dumps(_older_document(schema, UserSettings(lyrics_write_lrc=False))), encoding="utf-8"
    )
    preview = SettingsProfileService().preview_import(path, here)
    assert preview.settings.lyrics_write_lrc is False
    for field, value in _CHOSEN.items():
        assert getattr(preview.settings, field) == value, field
    assert not any(change.field in V0864_PROFILE_FIELDS for change in preview.changes)


def test_a_v106_profile_carries_its_0863_choices(tmp_path: Path) -> None:
    path = tmp_path / "v106.json"
    path.write_text(
        json.dumps(
            _older_document("v106", UserSettings(approved_layer_ii_handling="convert_first"))
        ),
        encoding="utf-8",
    )
    preview = SettingsProfileService().preview_import(path, UserSettings(**_CHOSEN))
    assert preview.settings.approved_layer_ii_handling == "convert_first"
    assert preview.settings.overnight_measure == "nightly"
    assert preview.settings.playlist_index_check_mode == "manual"


@pytest.mark.parametrize(
    ("field", "value"),
    [("overnight_measure", "nightly"), ("playlist_index_check_mode", "manual")],
)
def test_a_v106_profile_cannot_name_a_0864_choice_and_v107_must(field: str, value: str) -> None:
    older = _older_document("v106", UserSettings())
    values = older["settings"]
    assert isinstance(values, dict)
    values[field] = value
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(older, UserSettings())
    current = SettingsProfileService.portable_document(UserSettings())
    current_values = current["settings"]
    assert isinstance(current_values, dict)
    current_values.pop(field)
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(current, UserSettings())


def test_a_profile_cannot_carry_a_time_off_the_half_hour(tmp_path: Path) -> None:
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["overnight_measure_start"] = "02:15"
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_document(document, UserSettings())

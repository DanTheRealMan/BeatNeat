"""0.8.62: the Matroska setting travels with profiles; an older profile keeps the receiving value.

The setting is in ``V0862_MATROSKA_TAGS_PROFILE_FIELDS``, joined into ``V0862_PROFILE_FIELDS``
and exported by v105 (0.8.62's one profile version) and later.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0862_MATROSKA_TAGS_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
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

_CHOSEN = UserSettings(matroska_ffmpeg_names=False)


def test_the_setting_defaults_on_and_is_staged_for_the_release() -> None:
    assert UserSettings().matroska_ffmpeg_names is True
    with pytest.raises(ValueError):
        UserSettings(matroska_ffmpeg_names="sometimes")  # type: ignore[arg-type]
    assert {"matroska_ffmpeg_names"} == V0862_MATROSKA_TAGS_PROFILE_FIELDS
    # 0.8.62's other topics join their own sets (test_v0862_mka_rename_profile.py).
    assert V0862_MATROSKA_TAGS_PROFILE_FIELDS <= V0862_PROFILE_FIELDS
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert not V0862_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0862_PROFILE_FIELDS & settings_profile.V0861_PROFILE_FIELDS


def test_the_setting_exports_and_imports(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(_CHOSEN, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["schema"] == PROFILE_SCHEMA
    assert content["settings"]["matroska_ffmpeg_names"] is False
    assert service.preview_import(path, UserSettings()).settings.matroska_ffmpeg_names is False


def test_an_older_profile_keeps_the_receiving_value() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v103"
    for field in (
        settings_profile.V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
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
    ):
        document["settings"].pop(field)
    kept = service.preview_document(document, _CHOSEN).settings
    assert kept.matroska_ffmpeg_names is False
    # A v103 profile that names the new setting is refused.
    document["settings"]["matroska_ffmpeg_names"] = True
    with pytest.raises(SettingsProfileError):
        service.preview_document(document, UserSettings())


def test_the_write_plan_binds_the_choice_for_matroska_and_webm_only() -> None:
    from beatneat.application.mutation_plan import bind_wav_riff_info, matroska_choices
    from beatneat.audio.id3_writer import ManagedID3Values

    values = ManagedID3Values(
        title="t",
        artist=None,
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )
    assert bind_wav_riff_info(values, Path("a.mka"), _CHOSEN).matroska_ffmpeg_names is False
    assert bind_wav_riff_info(values, Path("a.WEBM"), _CHOSEN).matroska_ffmpeg_names is False
    assert bind_wav_riff_info(values, Path("a.flac"), _CHOSEN).matroska_ffmpeg_names is True
    assert matroska_choices(Path("a.mkv"), UserSettings()) == {"matroska_ffmpeg_names": True}


def test_the_manifest_carries_the_choice_only_when_off(tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.application.mutation_plan import managed_values_document
    from beatneat.audio.id3_writer import ManagedID3Values

    values = ManagedID3Values(
        title="t",
        artist=None,
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )
    assert "matroska_ffmpeg_names" not in managed_values_document(values, 3)
    off = managed_values_document(replace(values, matroska_ffmpeg_names=False), 3)
    assert off["matroska_ffmpeg_names"] is False

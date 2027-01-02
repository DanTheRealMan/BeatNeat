"""0.8.59: settings profile v102, the release's one profile version.

v102 exports every portable field 0.8.59 adds (``V0859_PROFILE_FIELDS``, one set per topic). A
v101 profile (0.8.58) names none of them: it still imports, and the receiving computer keeps its
own values for them. Display preferences never travel. 0.8.61 raised the export to v104
(``test_v0861_profile_v104``); the current export still carries every 0.8.59 field.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0859_EVIDENCE_NAMING_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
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


def test_v102_joins_every_topic_and_exports_them() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert V0859_EVIDENCE_NAMING_PROFILE_FIELDS <= V0859_PROFILE_FIELDS
    assert {
        "library_container_folders",
        "duplicate_reaudit_use_backup_copies",
        "review_album_agreement",
        "accuracy_report_min_decisions",
        "confidence_refit_min_examples",
        "tag_editor_custom_fields",
        "tag_names_allow_overwrite",
    } == V0859_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(
        UserSettings(library_container_folders="Bucket, Crates")
    )
    assert document["schema"] == PROFILE_SCHEMA
    assert set(document["settings"]) >= V0859_PROFILE_FIELDS
    assert document["settings"]["library_container_folders"] == "Bucket, Crates"
    # None of 0.8.59's fields is machine-local or a display preference.
    assert not V0859_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS


def test_a_v102_profile_round_trips_its_new_fields(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(UserSettings(library_container_folders="Bucket, Crates"), path)
    imported = service.preview_import(path, UserSettings()).settings
    assert imported.library_container_folders == "Bucket, Crates"


def _v101_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.58 exported it: v101, without any field 0.8.59 adds."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v101"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in (
        V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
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
        values.pop(field)
    return document


def test_a_v101_profile_imports_and_keeps_this_computers_new_values() -> None:
    service = SettingsProfileService()
    current = UserSettings(
        library_container_folders="Bucket, Crates",
        duplicate_reaudit_use_backup_copies="off",
        lyrics_write_lrc=False,
    )
    profile = UserSettings(lyrics_write_lrc=True)
    preview = service.preview_document(_v101_document(profile), current)
    # The fields v101 holds come from the profile...
    assert preview.settings.lyrics_write_lrc is True
    # ...and every field 0.8.59 adds keeps this computer's value (never the default).
    assert preview.settings.library_container_folders == "Bucket, Crates"
    assert preview.settings.duplicate_reaudit_use_backup_copies == "off"
    for field in V0859_PROFILE_FIELDS | V0860_PROFILE_FIELDS | V0862_PROFILE_FIELDS:
        assert getattr(preview.settings, field) == getattr(current, field), field
    assert not any(change.field in V0859_PROFILE_FIELDS for change in preview.changes)


def test_a_v101_profile_cannot_name_a_v102_field() -> None:
    service = SettingsProfileService()
    document = _v101_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["library_container_folders"] = "Bucket"
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_document(document, UserSettings())


def test_a_v102_profile_must_name_every_v102_field() -> None:
    service = SettingsProfileService()
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values.pop("library_container_folders")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_document(document, UserSettings())


def test_a_v101_profile_written_by_0858_reads_from_a_file(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "v101.json"
    path.write_text(json.dumps(_v101_document(UserSettings())), encoding="utf-8")
    current = UserSettings(library_container_folders="Bucket")
    assert service.preview_import(path, current).settings.library_container_folders == "Bucket"

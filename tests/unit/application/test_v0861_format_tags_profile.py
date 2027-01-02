"""The two WAV settings travel with profiles; an older profile keeps the receiving values."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0861_FORMAT_TAGS_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

_CHOSEN = UserSettings(
    wav_riff_info_tags=False, wav_riff_info_text="utf8", wav_processing="tag_in_place"
)


def test_the_wav_settings_default_and_are_validated() -> None:
    defaults = UserSettings()
    assert defaults.wav_riff_info_tags is True
    assert defaults.wav_processing == "convert_to_flac"
    with pytest.raises(ValueError):
        UserSettings(wav_processing="convert")  # type: ignore[arg-type]
    assert defaults.wav_riff_info_text == "windows_compatible"
    with pytest.raises(ValueError):
        UserSettings(wav_riff_info_text="cp1252")  # type: ignore[arg-type]
    assert {
        "wav_riff_info_tags",
        "wav_riff_info_text",
        "wav_processing",
    } == V0861_FORMAT_TAGS_PROFILE_FIELDS


def test_the_wav_settings_export_and_import(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(_CHOSEN, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["schema"] == PROFILE_SCHEMA
    assert content["settings"]["wav_riff_info_tags"] is False
    assert content["settings"]["wav_processing"] == "tag_in_place"
    imported = service.preview_import(path, UserSettings()).settings
    assert (imported.wav_riff_info_tags, imported.wav_processing) == (False, "tag_in_place")
    assert imported.wav_riff_info_text == "utf8"


def test_an_older_profile_keeps_the_receiving_wav_settings() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v100"
    document["preserved_on_import"].remove("mood_review_low_confidence")
    for field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    kept = service.preview_document(document, _CHOSEN).settings
    assert (kept.wav_riff_info_tags, kept.wav_processing) == (False, "tag_in_place")
    assert kept.wav_riff_info_text == "utf8"
    # A v100 profile that names a setting v100 does not have is refused.
    document["settings"]["wav_processing"] = "tag_in_place"
    with pytest.raises(SettingsProfileError):
        service.preview_document(document, UserSettings())


def test_remembered_wav_audio_digests_from_before_are_measured_again(tmp_path: Path) -> None:
    from sqlalchemy import text

    from beatneat.application.file_checks import FileCheckMemory, check_version
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.repositories import normalize_path

    assert check_version("audio_payload", "a.WAV") == check_version("audio_payload", "b.wave")
    assert check_version("audio_payload", "a.wav") > check_version("audio_payload", "a.flac")
    assert check_version("file_sha256", "a.wav") == check_version("file_sha256", "a.flac")
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        files = [tmp_path / "old.wav", tmp_path / "old.flac"]
        for path in files:
            path.write_bytes(b"synthetic")
            stat = path.stat()
            with factory.begin() as session:
                session.execute(
                    text(
                        "INSERT INTO file_check_memory (normalized_path, check_kind, size_bytes, "
                        "modified_time_ns, check_version, result, checked_at) VALUES (:path, "
                        "'audio_payload', :size, :mtime, 1, :result, "
                        "'2026-11-26T00:00:00.000000+00:00')"
                    ),
                    {
                        "path": normalize_path(path),
                        "size": stat.st_size,
                        "mtime": stat.st_mtime_ns,
                        "result": '{"digest": "ab"}',
                    },
                )
        memory = FileCheckMemory(factory, may_store=False)
        assert memory.recall(str(files[0]), "audio_payload")[0] is None
        assert memory.recall(str(files[1]), "audio_payload")[0] == {"digest": "ab"}
    finally:
        engine.dispose()

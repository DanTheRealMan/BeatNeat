"""0.8.36 part LM: migration 0093 adds ``inventory_records.genres`` (a JSON array, plain-SQL CHECK)
and the settings profile v81 carries ``genre_multi_value_format``."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from tests.migration_head import HEAD_REVISION, migration_scripts

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, register_sqlite_validation_functions

MIGRATION = next(
    script.module
    for script in migration_scripts().walk_revisions()
    if script.revision.endswith("_inventory_genres")
)


def _columns(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {str(row[1]) for row in connection.execute("PRAGMA table_xinfo(inventory_records)")}


def test_a_new_database_has_the_genres_column_with_a_plain_check(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    engine.dispose()
    assert "genres" in _columns(path)
    with sqlite3.connect(path) as connection:
        register_sqlite_validation_functions(connection)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            HEAD_REVISION,
        )
        connection.execute(
            "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, artwork_count, genres) VALUES "
            "('a', 'a', 'a', 1, 1, 'ok', '2026-01-01', 0, ?)",
            (json.dumps(["Rock", "Pop"]),),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE inventory_records SET genres = 'not json'")
    # A plain reader can check the file even though writes need the Review indexes' functions.
    with sqlite3.connect(path) as reader:
        assert reader.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_the_migration_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    create_database(path).dispose()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.downgrade(config, MIGRATION.down_revision)
    assert "genres" not in _columns(path)
    command.upgrade(config, "head")
    assert "genres" in _columns(path)
    assert MIGRATION.revision == f"{MIGRATION.NUMBER}_{MIGRATION.NAME}"
    assert MIGRATION.FOREIGN_KEY_CHECK_AFTER is False


def test_v80_profile_predates_the_several_genres_format(tmp_path: Path) -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {"genre_multi_value_format"} == settings_profile.V0836LM_PROFILE_FIELDS
    # One v81 for parts AC, LM and DQ (0.8.36): a v80 profile names none of their settings.
    v81_fields = (
        settings_profile.V08XAC_PROFILE_FIELDS
        | settings_profile.V0836LM_PROFILE_FIELDS
        | settings_profile.V0836DQ_PROFILE_FIELDS
        | settings_profile.V0837_PROFILE_FIELDS
    )
    assert set(settings_profile._V80_PORTABLE_FIELDS) == (
        set(settings_profile._V82_PORTABLE_FIELDS) - v81_fields
    )
    assert "genre_multi_value_format" not in settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().genre_multi_value_format == "plex"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(genre_multi_value_format="semicolon"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["settings"]["genre_multi_value_format"] == "semicolon"
    # As 0.8.35 wrote it: v80, without it.
    document["schema"] = "mp3-cleaner-settings-profile-v80"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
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
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in v81_fields:
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(genre_multi_value_format="separate")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.genre_multi_value_format == "separate"
    document["settings"]["genre_multi_value_format"] = "plex"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", ["slash", "", None])
def test_the_several_genres_format_refuses_unknown_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({"genre_multi_value_format": value})

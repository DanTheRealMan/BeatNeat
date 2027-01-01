"""Opening an older desktop cannot discard a newer desktop's saved choices."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from beatneat.application.startup_progress import StartupStep
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import (
    USER_SETTINGS_KEY,
    UserSettingsRepository,
    committed_screen_choices,
)
from beatneat.installer import native_backup
from beatneat.ui import app


def test_unknown_saved_choice_survives_edits_without_entering_live_settings(tmp_path):
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    future = {"choice": ["later", 42]}
    raw = json.dumps({"notification_sounds": "never", "future_option": future})
    with factory.begin() as session:
        session.add(AppSettingModel(key=USER_SETTINGS_KEY, value=raw, updated_at=datetime.now(UTC)))
    with factory.begin() as session:
        repo = UserSettingsRepository(session)
        current = repo.load()
        assert current.notification_sounds == "never"
        assert "future_option" not in current.model_dump()
        assert session.get(AppSettingModel, USER_SETTINGS_KEY).value == raw
        assert committed_screen_choices(session).unread
        repo.save_changes(current, current.model_copy(update={"theme": "midnight"}))
    with factory() as session:
        saved = json.loads(session.get(AppSettingModel, USER_SETTINGS_KEY).value)
        assert saved["future_option"] == future
        assert saved["theme"] == "midnight"
        repo = UserSettingsRepository(session)
        # 0.9.12: a value this version can't read uses the default (test_v0912_safe_start.py).
        assert not repo.parse(
            '{"future_option": true, "online_lookup_enabled": "yes"}'
        ).online_lookup_enabled
    with pytest.raises(ValidationError):
        UserSettings.model_validate_json(raw)


def test_windows_source_start_offers_verified_copy_and_names_it_on_failure(tmp_path, monkeypatch):
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(paths.database_path)) as db:
        db.execute("CREATE TABLE alembic_version(version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES ('0188_audio_trim_findings')")
        db.commit()
    monkeypatch.setattr(native_backup, "sys", Mock(platform="win32", frozen=False))
    monkeypatch.setattr(AppPaths, "from_platform", lambda: paths)
    monkeypatch.setattr(native_backup, "_prompt", lambda path: "cancel")
    assert native_backup.prepare_native_launch(["--safe-mode"]) == 0
    monkeypatch.setattr(native_backup, "_prompt", lambda path: "backup")
    assert native_backup.prepare_native_launch([]) is None
    (copy,) = paths.data_dir.glob("inventory-before-upgrade-*.sqlite3")
    presenter = Mock(failed_step=StartupStep.MIGRATIONS)
    store = Mock(report_path=tmp_path / "missing")
    monkeypatch.setattr(app, "diagnostic_event", lambda *a, **kw: None)
    app._handle_startup_failure(presenter, store, paths, RuntimeError(), safe_mode=False)
    assert str(copy) in presenter.failure.call_args.args[0]
    other = AppPaths.from_base(tmp_path / "other")
    app._handle_startup_failure(presenter, store, other, RuntimeError(), safe_mode=False)
    assert str(copy) not in presenter.failure.call_args.args[0]

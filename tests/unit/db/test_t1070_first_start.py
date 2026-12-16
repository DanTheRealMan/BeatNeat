"""A first start and its waiting guide belong to the same database transaction."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from tests.migration_head import migration_scripts

from beatneat.ai_app_choice import OFF, library_choice
from beatneat.db import sqlite_library
from beatneat.db.ui_state_repository import FIRST_START_KEY
from beatneat.installer import bridge, system

pytestmark = [pytest.mark.real_migrations, pytest.mark.ai_apps_default]


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Config, Path]:
    class NoAppsExpected:
        def names(self, _key: str) -> list[str]:
            pytest.fail("An empty library is unused, even when a guide is waiting.")

    monkeypatch.setattr(system, "apps_on_this_computer", NoAppsExpected)
    database = tmp_path / "example.sqlite3"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config, database


def _mark(path: Path) -> str | None:
    with closing(sqlite_library.connect(path)) as link:
        row = link.execute(
            "SELECT value FROM app_settings WHERE key = ?", (FIRST_START_KEY,)
        ).fetchone()
        return row[0] if row is not None else None


def test_interrupted_creation_can_restart_at_the_beginning(library: tuple[Config, Path]) -> None:
    config, database = library
    applied: list[str] = []

    def stop(**details: Any) -> None:
        if "0003_user_settings" in applied:
            raise RuntimeError("Stop after creating settings")
        applied.append(details["step"].up_revision_id)

    config.attributes["startup_version_applied"] = stop
    with pytest.raises(RuntimeError, match="Stop after"):
        command.upgrade(config, "head")
    assert applied[-1] == "0003_user_settings"
    with closing(sqlite_library.connect(database)) as link:
        assert link.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    del config.attributes["startup_version_applied"]
    command.upgrade(config, "head")
    assert _mark(database) == "waiting"
    assert library_choice(database) == OFF


def test_upgrading_an_older_library_does_not_start_a_guide(library: tuple[Config, Path]) -> None:
    config, database = library
    command.upgrade(config, "0179_playlist_file_events")
    assert _mark(database) is None
    command.upgrade(config, "head")
    assert _mark(database) is None and library_choice(database) == OFF


def test_finished_guide_stays_finished_on_reopen(library: tuple[Config, Path]) -> None:
    config, database = library
    command.upgrade(config, "head")
    assert _mark(database) == "waiting"
    with closing(sqlite_library.connect(database)) as link, link:
        link.execute("UPDATE app_settings SET value='finished' WHERE key=?", (FIRST_START_KEY,))
    command.upgrade(config, "head")
    assert _mark(database) == "finished"


def test_a_stale_installer_hint_does_not_mark_an_existing_library(
    library: tuple[Config, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, database = library
    command.upgrade(config, "0179_playlist_file_events")
    monkeypatch.setattr(bridge, "_paths", lambda: SimpleNamespace(database_path=database))
    assert bridge._db_check({"first_start": True})["at_head"]
    assert _mark(database) is None

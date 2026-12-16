"""Migration 0182: AI apps that were connected before 0.8.67 go on as they did."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from tests.migration_head import migration_scripts

from beatneat.application.ai_app_access import AiAppAccess, read_ai_app_access
from beatneat.db.engine import create_session_factory
from beatneat.installer import system

pytestmark = [pytest.mark.real_migrations, pytest.mark.ai_apps_default]
_BEFORE, _AFTER = "0181_pending_file_recovery", "0182_ai_app_access"
_USED = {
    "settings": "INSERT INTO app_settings VALUES ('user_settings', '{}', CURRENT_TIMESTAMP)",
    "folder": (
        "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
        "VALUES ('C:/Music', 'c:/music', 1, 1)"
    ),
}
_ASKED = (
    "INSERT INTO operation_runs (run_id, operation, lane, status, transport, arguments_document, "
    "progress_document, segments_document, segment, item_count, submitted_at, updated_at) VALUES "
    "('0123456789abcdef0123456789abcdef', 'library.scan', 'write', 'queued', 'mcp', "
    "json_object(), json_object(), json_array(), 1, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
)
_OFF, _ON = AiAppAccess(False, "off"), AiAppAccess(True, "connected_before")


class _Apps:
    """The AI apps of this computer, with or without BeatNeat in one's settings."""

    def __init__(self, connected: bool | None) -> None:
        self.connected = connected

    def names(self, key: str) -> list[str]:
        if self.connected is None:
            raise OSError("The profile can't be read.")
        return ["beatneat"] if self.connected and key == "codex" else []


@pytest.mark.parametrize(
    ("used", "connected", "asked", "expected"),
    [
        ("settings", True, False, _ON),
        ("folder", True, False, _ON),
        ("folder", False, True, _ON),
        ("folder", False, False, _OFF),
        ("folder", None, False, _OFF),
        (None, True, False, _OFF),
    ],
)
def test_only_an_app_that_was_connected_before_goes_on_applying(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    used: str | None,
    connected: bool | None,
    asked: bool,
    expected: AiAppAccess,
) -> None:
    monkeypatch.setattr(system, "apps_on_this_computer", lambda: _Apps(connected))
    database = tmp_path / "library.sqlite3"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    command.upgrade(config, _BEFORE)
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    try:
        with engine.begin() as connection:
            if used is not None:
                connection.execute(text(_USED[used]))
            if asked:
                connection.execute(text(_ASKED))
        command.upgrade(config, _AFTER)
        factory = create_session_factory(engine)
        with factory() as session:
            assert read_ai_app_access(session) == expected
        # An app that somebody connects later changes nothing: the update looked once.
        monkeypatch.setattr(system, "apps_on_this_computer", lambda: _Apps(True))
        with factory() as session:
            assert read_ai_app_access(session) == expected
        command.downgrade(config, _BEFORE)
        with factory() as session:
            assert read_ai_app_access(session) == _OFF
    finally:
        engine.dispose()

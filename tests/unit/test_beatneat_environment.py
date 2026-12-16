from pathlib import Path

import pytest

from beatneat.automation.access import resolve_api_tokens
from beatneat.automation.drain_client import resolve_target
from beatneat.config import AppSettings, UserSettings


def test_new_environment_name_wins_at_each_existing_source_tier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "settings.env"
    source.write_text(
        "MP3_CLEANER_SCHEMA_VERSION=old-file\nBEATNEAT_SCHEMA_VERSION=new-file\n",
        encoding="utf-8",
    )
    for key in ("MP3_CLEANER_SCHEMA_VERSION", "BEATNEAT_SCHEMA_VERSION"):
        monkeypatch.delenv(key, raising=False)
    assert AppSettings(_env_file=source).schema_version == "new-file"
    monkeypatch.setenv("MP3_CLEANER_SCHEMA_VERSION", "old-process")
    assert AppSettings(_env_file=source).schema_version == "new-file"
    monkeypatch.setenv("BEATNEAT_SCHEMA_VERSION", "new-process")
    assert AppSettings(_env_file=source).schema_version == "new-process"
    assert AppSettings(_env_file=source, schema_version="explicit").schema_version == "explicit"


def test_api_and_authenticated_cli_use_the_same_alias_order(tmp_path: Path) -> None:
    environment = {
        "MP3_CLEANER_API_TOKEN": "test-legacy",
        "BEATNEAT_API_TOKEN": "test-preferred",
        "MP3_CLEANER_API_PLAYBACK_TOKEN": "test-play-legacy",
        "BEATNEAT_API_PLAYBACK_TOKEN": "test-play-preferred",
    }
    settings = UserSettings(automation_playback_token_enabled=True)
    tokens = resolve_api_tokens(settings, environment=environment)
    assert tokens.full == "test-preferred"
    assert tokens.playback == "test-play-preferred"
    assert (
        resolve_api_tokens(settings, explicit="test-explicit", environment=environment).full
        == "test-explicit"
    )
    connection = tmp_path / "connection.json"
    assert (
        resolve_target(environment=environment, connection_file=connection).token
        == "test-preferred"
    )

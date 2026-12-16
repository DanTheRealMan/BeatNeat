"""Environment compatibility must preserve priority, isolation and client scope."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.automation.server_restart import RestartCommand, describe_process, start_detached
from beatneat.installer.environment import parse_faults, sandbox_environment, sandbox_locations


@pytest.mark.parametrize("prefix", ["MP3_CLEANER_", "BEATNEAT_"])
def test_legacy_notice_never_echoes_environment_values_or_pollutes_output(prefix: str) -> None:
    code = (
        "from beatneat.config import AppSettings\n"
        "assert AppSettings.model_config['env_prefix'] == 'BEATNEAT_'\n"
        "from beatneat.environment_names import environment_value\n"
        f"values = dict({prefix}SCHEMA_VERSION='example-setting')\n"
        "for _ in range(2):\n"
        "    assert environment_value('BEATNEAT_SCHEMA_VERSION', environment=values) "
        f"== {'None' if prefix == 'MP3_CLEANER_' else repr('example-setting')}\n"
        "print('done')\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], timeout=60, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "done"
    assert "example-setting" not in result.stderr
    assert result.stderr.count("BEATNEAT_") == (1 if prefix == "MP3_CLEANER_" else 0)


def test_both_sandbox_spellings_are_replaced_and_cannot_select_an_outside_database(
    tmp_path: Path,
) -> None:
    root = tmp_path / "fake"
    outside = str(tmp_path / "other")
    overrides = {
        prefix + name: outside
        for prefix in ("BEATNEAT_", "MP3_CLEANER_")
        for name in ("DATABASE_URL", "SANDBOX_ROOT", "WORKER_PROCESSES_CAP")
    }
    child = sandbox_environment(root, sandbox_locations(root), overrides)
    assert outside not in child.values()
    assert child["BEATNEAT_SANDBOX_ROOT"] == str(root)
    assert child["BEATNEAT_WORKER_PROCESSES_CAP"] == "2"
    assert parse_faults(
        {"BEATNEAT_SETUP_FAULTS": "current", "MP3_CLEANER_SETUP_FAULTS": "old"}
    ) == {"current"}


def test_restart_uses_the_recorded_scope_and_drops_shadowed_aliases(tmp_path: Path) -> None:
    document = describe_process(
        executable=sys.executable,
        arguments=["-m", "beatneat", "automation", "api"],
        cwd=str(tmp_path),
        environment={"BEATNEAT_API_TOKEN": "test-full", "BEATNEAT_API_PLAYBACK_TOKEN": "test-play"},
    )
    command = RestartCommand.from_connection({"restart": document})
    assert command is not None
    assert command.token_environment == ("BEATNEAT_API_TOKEN", "BEATNEAT_API_PLAYBACK_TOKEN")
    launched = {}

    def start(*args, **kwargs):
        launched.update(kwargs["env"])
        return SimpleNamespace(pid=42)

    assert start_detached(
        command,
        token="test-full",
        playback_token="test-play",
        environment={"MP3_CLEANER_API_TOKEN": "old", "MP3_CLEANER_API_PLAYBACK_TOKEN": "old"},
        popen=start,
        early_exit_seconds=0,
    ).started
    assert launched == {
        "BEATNEAT_API_TOKEN": "test-full",
        "BEATNEAT_API_PLAYBACK_TOKEN": "test-play",
    }


@pytest.mark.parametrize(
    "name",
    [
        "DATABASE_URL",
        "API_TOKEN",
        "API_PLAYBACK_TOKEN",
        "CONTAINER_PROFILE",
        "LIBRARY_DIR",
        "ACOUSTID_CREDENTIAL_REF",
        "ACOUSTID_CLIENT_KEY",
        "ACOUSTID_USER_API_KEY",
        "MUSICBRAINZ_USERNAME",
        "MUSICBRAINZ_PASSWORD",
        "FANARTTV_CREDENTIAL_REF",
        "THEAUDIODB_CREDENTIAL_REF",
        "LASTFM_CREDENTIAL_REF",
        "BRAVE_SEARCH_CREDENTIAL_REF",
        "DISCOGS_CREDENTIAL_REF",
    ],
)
def test_retired_critical_name_stops_before_any_library_or_guard(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat import __main__

    monkeypatch.setenv("MP3_CLEANER_" + name, "private-setting")
    monkeypatch.delenv("BEATNEAT_" + name, raising=False)
    monkeypatch.setattr(
        __main__.InstallationGuard, "capture", lambda *a, **k: pytest.fail("started")
    )
    assert __main__.main(["automation", "mcp"]) != 0
    out = capsys.readouterr()
    assert not out.out
    assert "BEATNEAT_" + name in out.err
    assert "private-setting" not in out.err


@pytest.mark.parametrize(
    ("replacements", "notices"),
    [
        pytest.param({}, 1, id="two-retired-options"),
        pytest.param({"BEATNEAT_WORKER_PROCESSES_CAP": "2"}, 1, id="one-retired-option"),
        pytest.param(
            {"BEATNEAT_WORKER_PROCESSES_CAP": "2", "BEATNEAT_SQLITE_LIBRARY": "bundled"},
            0,
            id="all-replaced",
        ),
    ],
)
def test_environment_notice_once_at_start_and_new_name_even_empty_wins(
    replacements: dict[str, str], notices: int
) -> None:
    # CI selects SQLite and conftest caps workers. Neither should choose the case we test.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("BEATNEAT_", "MP3_CLEANER_"))
    }
    env.update(
        MP3_CLEANER_DATABASE_URL="private-setting",
        BEATNEAT_DATABASE_URL="",
        MP3_CLEANER_SQLITE_LIBRARY="private-setting",
        MP3_CLEANER_WORKER_PROCESSES_CAP="private-setting",
        **replacements,
    )
    result = subprocess.run(
        [sys.executable, "-I", "-m", "beatneat", "--version"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 0 and result.stdout.startswith("BeatNeat ")
    assert result.stderr.count("BEATNEAT_") == notices
    assert "private-setting" not in result.stderr + result.stdout


def test_old_token_cannot_quietly_select_another_scope(tmp_path: Path) -> None:
    from beatneat.automation.access import resolve_api_tokens
    from beatneat.automation.drain_client import resolve_target
    from beatneat.config import UserSettings

    env = {"MP3_CLEANER_API_TOKEN": "private-setting"}
    with pytest.raises(ValueError, match="BEATNEAT_API_TOKEN"):
        resolve_api_tokens(UserSettings(), environment=env)
    with pytest.raises(ValueError, match="BEATNEAT_API_TOKEN"):
        resolve_target(environment=env, connection_file=tmp_path / "absent")


def test_optional_settings_file_refuses_old_only_then_recognizes_process_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.config import AppSettings

    path = tmp_path / "settings.env"
    path.write_text("mp3_cleaner_database_url=private-setting\n", encoding="utf-8")
    monkeypatch.delenv("BEATNEAT_DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="BEATNEAT_DATABASE_URL") as exc:
        AppSettings(_env_file=path)
    assert "private-setting" not in str(exc.value)
    monkeypatch.setenv("BEATNEAT_DATABASE_URL", "replacement")
    assert AppSettings(_env_file=path).database_url == "replacement"


def test_desktop_explains_the_problem_once_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat import environment_names
    from beatneat.ui import folder_choice

    messages = []
    monkeypatch.setattr(environment_names, "_notice_state", None)
    monkeypatch.setattr(
        folder_choice, "inform_desktop", lambda text, error: messages.append((text, error))
    )
    monkeypatch.setenv("MP3_CLEANER_SQLITE_LIBRARY", "private")
    monkeypatch.delenv("BEATNEAT_SQLITE_LIBRARY", raising=False)
    assert environment_names.startup_allowed(desktop=True)
    assert environment_names.environment_value("BEATNEAT_SQLITE_LIBRARY") is None
    assert messages == []
    line = environment_names.take_desktop_reminder()
    assert line and "BEATNEAT_" in line and "private" not in line
    assert environment_names.startup_allowed(desktop=True)
    assert environment_names.take_desktop_reminder() is None
    monkeypatch.setenv("MP3_CLEANER_API_TOKEN", "private")
    monkeypatch.delenv("BEATNEAT_API_TOKEN", raising=False)
    assert not environment_names.startup_allowed(desktop=True)
    assert len(messages) == 1 and messages[0][1] is True
    assert "private" not in messages[0][0] and "BEATNEAT_API_TOKEN" in messages[0][0]
    assert environment_names.take_desktop_reminder() is None

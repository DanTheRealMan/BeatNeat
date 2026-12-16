"""Configuration path and logging safety tests."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat import platform_paths
from beatneat.config import APP_AUTHOR, PATH_VERSION, AppPaths, AppSettings, UserSettings
from beatneat.logging import configure_logging, redact_sensitive_values
from beatneat.security import is_sensitive_key


def test_app_paths_are_versioned_and_side_effect_free(tmp_path: Path) -> None:
    """Derived app paths include the schema version but do not create folders."""
    paths = AppPaths.from_base(tmp_path)

    assert paths.data_dir == tmp_path / APP_AUTHOR / "MP3 Cleaner" / PATH_VERSION / "data"
    assert paths.cache_dir == tmp_path / APP_AUTHOR / "MP3 Cleaner" / PATH_VERSION / "cache"
    assert paths.log_dir == tmp_path / APP_AUTHOR / "MP3 Cleaner" / PATH_VERSION / "logs"
    assert paths.database_path == paths.data_dir / "inventory.sqlite3"
    assert not paths.data_dir.exists()
    assert not paths.cache_dir.exists()
    assert not paths.log_dir.exists()


def test_app_paths_from_platform_uses_versioned_platformdirs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Platform paths are read from platformdirs without creating directories."""

    class FakePlatformDirs:
        def __init__(self, appname: str, appauthor: str, version: str) -> None:
            assert appname in {"MP3 Cleaner", "BeatNeat"}
            assert appauthor == APP_AUTHOR
            assert version == PATH_VERSION
            self.user_data_dir = str(tmp_path / appname / "data")
            self.user_cache_dir = str(tmp_path / "cache")
            self.user_log_dir = str(tmp_path / "logs")

    monkeypatch.setattr(platform_paths, "PlatformDirs", FakePlatformDirs)

    paths = AppPaths.from_platform()

    assert paths.database_path == tmp_path / "BeatNeat" / "data" / "inventory.sqlite3"
    assert not paths.data_dir.exists()


def test_log_redaction_replaces_secret_like_values() -> None:
    """Structured log processors must not leak API keys or tokens."""
    event = redact_sensitive_values(
        None,
        "info",
        {
            "event": "provider configured",
            "api_key": "secret-api-key",
            "nested": {"access_token": "token-value", "ordinary": "visible"},
        },
    )

    assert event["api_key"] == "<redacted>"
    assert event["nested"]["access_token"] == "<redacted>"
    assert event["nested"]["ordinary"] == "visible"


def test_log_redaction_recurses_into_lists() -> None:
    """Nested mapping values inside lists are redacted too."""
    event = redact_sensitive_values(
        None,
        "info",
        {"matches": [{"credential_ref": "keyring:ok", "name": "visible"}]},
    )

    assert event["matches"][0]["credential_ref"] == "<redacted>"
    assert event["matches"][0]["name"] == "visible"


def test_log_redaction_covers_provider_credential_key_variants() -> None:
    event = redact_sensitive_values(
        None,
        "info",
        {
            "client": "synthetic-client-value",
            "acoustid_client_key": "synthetic-key-value",
            "Authorization": "Bearer synthetic-value",
            "cookie": "session=synthetic-value",
            "ordinary": "visible",
        },
    )

    assert event == {
        "client": "<redacted>",
        "acoustid_client_key": "<redacted>",
        "Authorization": "<redacted>",
        "cookie": "<redacted>",
        "ordinary": "visible",
    }


@pytest.mark.parametrize(
    "key",
    ("apiKey", "clientSecret", "accessToken", "authToken", "privateKey"),
)
def test_sensitive_key_classifier_covers_camel_case_credentials(key: str) -> None:
    assert is_sensitive_key(key)


def test_log_redaction_recurses_through_nested_sequences() -> None:
    event = redact_sensitive_values(
        None,
        "info",
        {
            "matrix": [[{"authorization": "synthetic"}]],
            "tuple": ({"apiKey": "synthetic"},),
        },
    )

    assert event == {
        "matrix": [[{"authorization": "<redacted>"}]],
        "tuple": ({"apiKey": "<redacted>"},),
    }


def test_settings_read_lightweight_environment(monkeypatch: object) -> None:
    """Settings can be loaded without importing a heavier settings framework."""
    monkeypatch.setenv("BEATNEAT_DATABASE_URL", "sqlite:///custom.sqlite3")
    monkeypatch.setenv("BEATNEAT_ACOUSTID_CREDENTIAL_REF", "keyring:acoustid")

    settings = AppSettings.from_environment()

    assert settings.database_url == "sqlite:///custom.sqlite3"
    assert settings.acoustid_credential_ref == "keyring:acoustid"


def test_settings_load_local_dotenv_credential_reference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A Git-ignored dotenv can point to keyring without containing a secret."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BEATNEAT_ACOUSTID_CREDENTIAL_REF", raising=False)
    (tmp_path / ".env").write_text(
        "BEATNEAT_ACOUSTID_CREDENTIAL_REF=keyring:mp3-cleaner/acoustid\n",
        encoding="utf-8",
    )

    settings = AppSettings.from_environment()

    assert settings.acoustid_credential_ref == "keyring:mp3-cleaner/acoustid"


def test_settings_are_strict_frozen_and_reject_raw_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings load BEATNEAT_ env vars but credential values must be references."""
    monkeypatch.setenv("BEATNEAT_ACOUSTID_CREDENTIAL_REF", "plain-raw-secret")

    with pytest.raises(ValidationError, match="credential reference"):
        AppSettings.from_environment()

    settings = AppSettings(acoustid_credential_ref="keyring:mp3-cleaner/acoustid")
    with pytest.raises(ValidationError):
        AppSettings(database_url=123)
    with pytest.raises(ValidationError):
        settings.database_url = "sqlite:///other.sqlite3"  # type: ignore[misc]


@pytest.mark.parametrize("settings_type", [AppSettings, UserSettings])
def test_settings_validation_errors_hide_rejected_credential_input(settings_type: type) -> None:
    synthetic_secret = "plain-SYNTHETIC-CREDENTIAL-123"

    with pytest.raises(ValidationError) as captured:
        settings_type(acoustid_credential_ref=synthetic_secret)

    assert synthetic_secret not in str(captured.value)


def test_configure_logging_is_side_effect_free() -> None:
    """Configuring structlog does not require a log path."""
    configure_logging()


def test_configure_logging_writes_rotating_json_file_with_secret_redaction(
    tmp_path: Path,
) -> None:
    """Structured file logs are JSON and recursively redact sensitive values."""
    import structlog

    log_path = tmp_path / "beatneat.jsonl"

    configure_logging(log_path=log_path)
    structlog.get_logger("beatneat.test").info(
        "provider configured",
        api_key="raw-secret",
        nested={"refresh_token": "token-value", "ordinary": "visible"},
    )

    event = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert event["event"] == "provider configured"
    assert event["api_key"] == "<redacted>"
    assert event["nested"]["refresh_token"] == "<redacted>"
    assert event["nested"]["ordinary"] == "visible"


def test_configure_logging_without_path_clears_file_handlers(tmp_path: Path) -> None:
    """Reconfiguring without a path closes the optional file handler."""
    import logging

    configure_logging(log_path=tmp_path / "beatneat.jsonl")
    assert logging.getLogger("beatneat").handlers

    configure_logging()

    assert logging.getLogger("beatneat").handlers == []


@pytest.mark.parametrize(
    "field",
    [
        "acoustid_application_key",
        "acoustid_app_key",
        "Acoustid-App-Key",
        "Acoustid-User-Key",
        "packaged_application_key",
        "applicationKey",
    ],
)
def test_installed_acoustid_identifier_and_headers_are_sensitive(field):
    from beatneat.security import contains_sensitive_key

    payload = {"headers": [{field: "A1b2C3d4E5"}]}
    assert contains_sensitive_key(payload)
    event = redact_sensitive_values(None, "info", payload)
    assert event["headers"][0][field] == "<redacted>"


def test_configured_log_filters_embedded_application_identifier_once(
    tmp_path, packaged_acoustid, monkeypatch
):
    import structlog

    from beatneat.providers import acoustid_keys

    packaged_acoustid.write_bytes(b"A1b2C3d4E5\n")
    path = tmp_path / "synthetic.jsonl"
    configure_logging(log_path=path)
    try:
        with monkeypatch.context() as local:
            local.setattr(
                acoustid_keys,
                "_application_key_file",
                lambda: pytest.fail("No file access per event"),
            )
            logger = structlog.get_logger("beatneat.test")
            logger.info("received A1b2C3d4E5", nested=[{"response": "header A1b2C3d4E5 echoed"}])
            logger.info("second A1b2C3d4E5", nested={"field-A1b2C3d4E5": "internal"})
        text = path.read_text(encoding="utf-8")
        assert "A1b2C3d4E5" not in text
        first, second = map(json.loads, text.splitlines())
        assert first["event"] == "received <redacted>"
        assert first["nested"] == [{"response": "header <redacted> echoed"}]
        assert second["event"] == "second <redacted>"
    finally:
        configure_logging()

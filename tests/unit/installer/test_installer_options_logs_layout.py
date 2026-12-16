"""Answers files, the redacted log, the pointer, the manifest and the launcher."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from tests.installer_fixtures import make_minimal_source

from beatneat.installer import launcher
from beatneat.installer.layout import (
    InstallLayout,
    LayoutError,
    Manifest,
    Pointer,
    ToolRecord,
    VersionRecord,
    new_version_id,
    read_source_version,
    valid_version_id,
    version_key,
)
from beatneat.installer.logs import REDACTED, OperationLog, Secrets
from beatneat.installer.options import (
    AnswersError,
    InstallOptions,
    load_answers,
    options_from_answers,
)

# Answers -----------------------------------------------------------------------------------------


def test_defaults_are_the_recommended_choices() -> None:
    options = InstallOptions()

    assert options.desktop and options.cli and options.add_to_path
    assert not options.speech and not options.start_server_at_sign_in
    assert {name: choice.action for name, choice in options.tools.items()} == {
        "fpcalc": "auto",
        "ffmpeg": "auto",
    }
    assert options.to_json()["credentials_from_env"] == {}


def test_answers_set_choices_and_tool_actions(tmp_path: Path) -> None:
    path = tmp_path / "answers.json"
    path.write_text(
        json.dumps(
            {
                "_comment": "ignored",
                "speech": True,
                "speech_model": "medium",
                "tools": {
                    "fpcalc": "skip",
                    "ffmpeg": {"action": "path", "path": "C:/ff/ffmpeg.exe"},
                },
                "library_folders": ["D:/Music"],
                "credentials_from_env": {"acoustid": "MY_ACOUSTID"},
            }
        ),
        encoding="utf-8",
    )

    options = load_answers(path)

    assert options.speech and options.speech_model == "medium"
    assert options.tools["fpcalc"].action == "skip"
    assert options.tools["ffmpeg"].path == "C:/ff/ffmpeg.exe"
    assert options.credentials_from_env == {"acoustid": "MY_ACOUSTID"}


@pytest.mark.parametrize(
    "answers",
    [
        {"credentials": {"acoustid": "abc"}},
        {"acoustid_key": "abcdef"},
        {"tools": {"fpcalc": {"action": "path", "token": "x"}}},
        {"plex_token": "secret-value"},
    ],
)
def test_an_answers_file_never_carries_a_secret(answers: dict[str, object]) -> None:
    with pytest.raises(AnswersError):
        options_from_answers(answers)


@pytest.mark.parametrize(
    "answers",
    [
        {"unknown": 1},
        {"desktop": "yes"},
        {"server_port": 80},
        {"server_port": True},
        {"tools": {"fpcalc": "teleport"}},
        {"tools": {"fpcalc": {"action": "path"}}},
        {"tools": {"vlc": "skip"}},
        {"speech_model": "gigantic"},
        {"credentials_from_env": {"nope": "VAR"}},
        {"credentials_from_env": {"acoustid": "not a variable"}},
        {"library_folders": "D:/Music"},
        {"plex_server_url": "ftp://plex"},
        {"register_mcp": "maybe"},
        {"ai_apps": "claude_code"},
        {"ai_apps": ["another_app"]},
        {"ai_apps_may_apply": "yes"},
    ],
)
def test_invalid_answers_are_refused(answers: dict[str, object]) -> None:
    with pytest.raises(AnswersError):
        options_from_answers(answers)


def test_unreadable_answers_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(AnswersError):
        load_answers(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(AnswersError):
        load_answers(broken)
    listed = tmp_path / "list.json"
    listed.write_text("[]", encoding="utf-8")
    with pytest.raises(AnswersError):
        load_answers(listed)


# Secrets and the log ------------------------------------------------------------------------------


def test_secrets_never_show_in_repr_and_come_from_named_variables() -> None:
    secrets = Secrets.from_environment(
        {"acoustid": "MY_KEY", "discogs": "UNSET"}, {"MY_KEY": "  key-12345  "}
    )

    assert secrets.get("acoustid") == "key-12345"
    assert secrets.get("discogs") is None
    assert "key-12345" not in repr(secrets)
    secrets.set("acoustid", "   ")
    assert not secrets


def test_the_log_redacts_registered_secrets_and_bearer_tokens(tmp_path: Path) -> None:
    log = OperationLog("install")
    log.register_secret("SUPER-SECRET-VALUE")
    log.register_secret("abc")  # too short to redact safely
    log.info("stored SUPER-SECRET-VALUE in the keyring")
    log.output("tool", "Authorization: Bearer ghp_abcdefghijklmnop\nok")
    path = tmp_path / "logs" / "setup.log"
    log.attach(path)
    log.warn("after attach SUPER-SECRET-VALUE")

    text = path.read_text(encoding="utf-8")
    assert "SUPER-SECRET-VALUE" not in text
    assert "ghp_abcdefghijklmnop" not in text
    assert text.count(REDACTED) == 3
    assert "STEP" not in text and "INFO" in text and "WARN" in text


def test_the_log_moves_with_a_rolled_back_install(tmp_path: Path) -> None:
    log = OperationLog("install")
    log.attach(tmp_path / "root" / "logs" / "a.log")
    log.info("hello")
    moved = log.move_to(tmp_path / "temp" / "a.log")

    assert moved.read_text(encoding="utf-8").count("hello") == 1
    assert not (tmp_path / "root" / "logs" / "a.log").exists()
    assert log.path == moved


# The pointer and the manifest -------------------------------------------------------------------


def test_pointer_round_trip_and_refusals() -> None:
    pointer = Pointer("0.8.36-20261121T120000Z", "0.8.35-20261101T000000Z")

    assert Pointer.parse(pointer.render()) == pointer
    assert Pointer.parse("0.8.36-a\n").previous is None
    for text in ("", "../evil\n", "a b\n", "0.8.36\nprevious=..\\x\n"):
        with pytest.raises(LayoutError):
            Pointer.parse(text)


def test_version_ids_and_keys() -> None:
    assert valid_version_id("0.8.36-20261121T120000Z")
    assert not valid_version_id("..") and not valid_version_id("a/b")
    assert new_version_id("0.8.36", "20261121T1200Z") == "0.8.36-20261121T1200Z"
    with pytest.raises(LayoutError):
        new_version_id("0.8 36", "x")
    assert version_key("0.8.100") > version_key("0.8.99") > version_key("0.8.36")


def test_manifest_round_trip_and_newer_schema_refused(tmp_path: Path) -> None:
    layout = InstallLayout(tmp_path / "root")
    manifest = Manifest(
        root=str(layout.root),
        python=sys.executable,
        active="0.8.36-x",
        versions={"0.8.36-x": VersionRecord("0.8.36-x", "0.8.36", "now")},
        tools={
            "fpcalc": ToolRecord(
                "fpcalc", "C:/fpcalc.exe", "1.5.1", True, "winget", "AcoustID.Chromaprint"
            )
        },
    )
    layout.write_manifest(manifest)

    loaded = layout.read_manifest()
    assert loaded is not None and loaded.to_json() == manifest.to_json()
    data = json.loads(layout.manifest_path.read_text(encoding="utf-8"))
    data["schema"] = 99
    layout.manifest_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(LayoutError, match="newer installer"):
        layout.read_manifest()
    layout.manifest_path.write_text(json.dumps({"product": "other"}), encoding="utf-8")
    with pytest.raises(LayoutError):
        layout.read_manifest()
    layout.manifest_path.write_text("{", encoding="utf-8")
    with pytest.raises(LayoutError):
        layout.read_manifest()


def test_source_version_must_be_stated_once(tmp_path: Path) -> None:
    source = make_minimal_source(tmp_path / "src", "0.8.36")
    assert read_source_version(source) == "0.8.36"
    (source / "pyproject.toml").write_text('version = "0.8.35"\n', encoding="utf-8")
    with pytest.raises(LayoutError, match="two versions"):
        read_source_version(source)
    with pytest.raises(LayoutError, match="not a BeatNeat source"):
        read_source_version(tmp_path)


# The launcher -----------------------------------------------------------------------------------


def _install_root(tmp_path: Path, version: str = "0.8.36-x") -> Path:
    root = tmp_path / "root"
    venv = root / "versions" / version / ".venv"
    scripts = venv / ("Scripts" if sys.platform == "win32" else "bin")
    scripts.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe") if sys.platform == "win32" else ("python",):
        (scripts / name).write_bytes(b"")
    (root / "current.txt").write_text(f"{version}\nprevious=\n", encoding="utf-8")
    return root


def test_launcher_commands_start_the_active_version(tmp_path: Path) -> None:
    root = _install_root(tmp_path)

    desktop, detached = launcher.command_for("desktop", [], root)
    assert detached and desktop[1:] == ["-m", "beatneat"]
    assert "0.8.36-x" in desktop[0]
    server, detached = launcher.command_for("server", ["--port", "8765"], root)
    assert detached and server[-4:] == ["automation", "api", "--port", "8765"]
    mcp, detached = launcher.command_for("mcp", [], root)
    assert not detached and mcp[-3:] == ["mcp", "--transport", "stdio"]
    cli, detached = launcher.command_for("cli", ["--version"], root)
    assert not detached and cli[-1] == "--version"
    with pytest.raises(launcher.LaunchError):
        launcher.command_for("teleport", [], root)


def test_launcher_refuses_a_broken_pointer_or_environment(tmp_path: Path) -> None:
    root = _install_root(tmp_path)
    (root / "current.txt").write_text("../../evil\n", encoding="utf-8")
    with pytest.raises(launcher.LaunchError, match="does not name"):
        launcher.command_for("cli", [], root)
    (root / "current.txt").write_text("0.8.99-gone\n", encoding="utf-8")
    with pytest.raises(launcher.LaunchError, match="no Python environment"):
        launcher.command_for("cli", [], root)
    (root / "current.txt").unlink()
    with pytest.raises(launcher.LaunchError, match="missing"):
        launcher.active_version(root)


def test_launcher_main_reports_a_broken_installation(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "root"
    (root / "bin").mkdir(parents=True)
    monkeypatch.setattr(launcher, "ROOT", root)

    assert launcher.main(["cli", "--version"]) == launcher.EXIT_BROKEN
    assert "repair" in capsys.readouterr().err


def test_setup_log_filters_packaged_identifier_without_adding_an_account(
    tmp_path, packaged_acoustid
):
    packaged_acoustid.write_bytes(b"A1b2C3d4E5\r\n")
    log = OperationLog("install")
    log.register_secret("longer-A1b2C3d4E5-account")
    log.output("tool", "received A1b2C3d4E5 twice A1b2C3d4E5")
    path = tmp_path / "installer.log"
    log.attach(path)
    log.warn("unexpected longer-A1b2C3d4E5-account")
    text = path.read_text(encoding="utf-8")
    assert "A1b2C3d4E5" not in text + repr(log.lines)
    assert "longer-" not in text and text.count(REDACTED) == 3
    assert "received" in text and "unexpected" in text

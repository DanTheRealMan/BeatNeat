from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from scripts.rename_tooling import main

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("path", "example"),
    [
        ("src/beatneat/domain/loudness.py", "MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP"),
        ("src/beatneat/installer/environment.py", "MP3_CLEANER_SANDBOX_ROOT"),
        ("tests/temp_directory_guard.py", "MP3_CLEANER_PYTEST_TEMP_ROOT"),
        ("src/beatneat/installer/ai_apps.py", 'startswith(("mp3-cleaner", "mp3_cleaner"))'),
        ("install.sh", "MP3_CLEANER_SETUP_UV_INSTALLER"),
        ("install.ps1", "MP3_CLEANER_SETUP_UV_INSTALLER"),
        ("src/beatneat/installer/steps.py", 'if name in {"beatneat", "mp3-cleaner"}'),
        ("src/beatneat/cli.py", 'print(f"MP3 Cleaner {__version__}")'),
    ],
)
def test_name_inventory_recognizes_saved_names_and_fixed_diagnostics(
    path: str, example: str
) -> None:
    from scripts.rename_tooling import _legacy_names, rules

    assert example in (ROOT / path).read_text(encoding="utf-8")
    applicable = tuple(rule for rule in rules() if rule.applies(path) and rule.review_by == "kept")
    assert not list(_legacy_names(path, [example], applicable))


@pytest.mark.parametrize(
    ("path", "example"),
    [
        ("pyproject.toml", 'mp3-cleaner = "beatneat.__main__:main"'),
        ("src/beatneat/ui/install_offers.py", "alongside mp3-cleaner."),
        ("src/beatneat/automation/playback_bridge.py", "mp3_cleaner_readiness"),
        ("src/beatneat/automation/mcp_server.py", "mp3-cleaner://status"),
        ("src/beatneat/automation/mcp_server.py", "mp3-cleaner://capabilities"),
        ("packaging/windows/beatneat.iss", 'DestName: "mp3-cleaner.exe"'),
        ("packaging/windows/brand-upgrade.ps1", "Join-Path $State.New 'mp3-cleaner.exe'"),
        ("scripts/verify_release_artifacts.py", '("beatneat", "mp3-cleaner")'),
        ("src/beatneat/installer/user_commands.py", '("mp3-cleaner", "beatneat")'),
        ("src/beatneat/installer/validation.py", "or 'mp3-cleaner'"),
        ("src/beatneat/__main__.py", '"mp3-cleaner"'),
        ("packaging/docker/Dockerfile", "ARG MP3_CLEANER_ADDONS"),
        ("packaging/docker/compose.yaml", "MP3_CLEANER_LIBRARY_DIR"),
        ("src/beatneat/application/update_check.py", "keyring:mp3-cleaner/github"),
        ("src/beatneat/application/plugin_broker.py", "MP3-Cleaner-plugin/"),
        ("src/beatneat/audio/fingerprint.py", "mp3-cleaner-decoded-"),
    ],
)
def test_the_retired_names_would_fail_the_audit(path: str, example: str) -> None:
    from scripts.rename_tooling import _legacy_names, rules

    assert example not in (ROOT / path).read_text(encoding="utf-8")
    applicable = tuple(rule for rule in rules() if rule.applies(path))
    assert list(_legacy_names(path, [example], applicable))


def test_the_command_transition_has_no_pending_review_entries() -> None:
    from scripts.rename_tooling import rules

    assert not [rule for rule in rules() if rule.review_by == "0.8.69"]


def test_the_icon_path_exemption_has_expired() -> None:
    from scripts.rename_tooling import _legacy_names, rules

    allow = rules()
    for name in ("mp3-cleaner.ico", "mp3-cleaner.svg"):
        path = f"src/beatneat/assets/{name}"
        matching = tuple(rule for rule in allow if rule.applies(path))
        assert list(_legacy_names(path, [name], matching))
        other = f"src/beatneat/assets/unrelated/{name}"
        other_rules = tuple(rule for rule in allow if rule.applies(other))
        assert list(_legacy_names(other, [name], other_rules))


def _track(root: Path, files: dict[str, bytes]) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    subprocess.run(["git", "-C", str(root), "add", "--", *files], check=True)


def test_report_mode_does_not_hide_pending_spellings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _track(
        tmp_path,
        {
            "mixed.md": (
                b"keyring:mp3-cleaner/github and MP3 Cleaner\n"
                b"mp3-cleaner, mp3_cleaner, MP3Cleaner, MP3_CLEANER_OTHER, mp3cleaner\n"
                b"DanTheRealMan and mp3c_plugin\n"
            ),
            "plugin.py": b"import mp3c_plugin\n",
            "binary.dat": b"\0MP3 Cleaner\xff",
        },
    )
    (tmp_path / "untracked.md").write_bytes(b"MP3 Cleaner")
    assert main(["--root", str(tmp_path), "check"]) == 1
    output = capsys.readouterr().out
    assert "mixed.md:1:9: mp3-cleaner" in output, "a saved key's name must not come back"
    assert "mixed.md:1:32: MP3 Cleaner" in output
    assert "mixed.md:2" in output
    assert "7 unapproved occurrences" in output
    assert "plugin.py" not in output
    assert "untracked.md" not in output
    assert "binary.dat" not in output
    assert main(["--root", str(tmp_path), "check", "--report-only"]) == 0
    (tmp_path / "mixed.md").write_bytes(b"Keep mp3-cleaner-desktop-v1 for BeatNeat.\n")
    assert main(["--root", str(tmp_path), "check"]) == 0


def test_diff_and_apply_preserve_technical_values_history_and_generated_text(
    tmp_path: Path, capsys
) -> None:
    docs = (
        b"# MP3 Cleaner\r\nUse MP3 Cleaner with `mp3-cleaner` and `MP3 Cleaner`."
        b"\r\n[Open MP3 Cleaner](https://example.invalid/mp3-cleaner)\r\n"
        b"<!-- settings-details:begin (generated by scripts/settings_details.py) -->\r\n"
        b"Generated MP3 Cleaner text\r\n<!-- settings-details:end -->\r\n"
        b"```text\r\nMP3 Cleaner\r\n```\r\n"
        b"MP3 Cleaner Recovery and MP3 Cleaner coexist.\r\n"
        b"Use M:\\Apps\\MP3 Cleaner\\v0 and MP3 Cleaner.\r\n"
        b"## Start MP3 Cleaner\r\n[Start MP3 Cleaner](#start-mp3-cleaner)\r\n"
        b"An MP3 Cleaner guide.\r\n"
    )
    archived = b"## 0.8.64 (2026-12-05)\nMP3 Cleaner and MP3_CLEANER_OLD\n"
    changelog = b"# Changelog\n\nMP3 Cleaner today.\n\n" + archived
    display = (
        b'window.setText("Open MP3 Cleaner")  # MP3 Cleaner comment\n'
        b'path = r"M:\\Apps\\MP3 Cleaner"\n'
        b'digest = b"MP3 Cleaner persisted digest"\n'
        b'text = f"MP3 Cleaner {version}"\n'
    )
    _track(
        tmp_path,
        {
            "docs/guide.md": docs,
            "CHANGELOG.md": changelog,
            "docs/changelog/0.8.0-0.8.19.md": archived,
            "tests/fixtures/recorded.md": archived,
            "src/mp3_cleaner/assets/docs/generated.svg": b"<text>MP3 Cleaner</text>\n",
            "src/beatneat/ui/example.py": display,
            "src/mp3_cleaner/__init__.py": b'APP_NAME = "MP3 Cleaner"\n',
        },
    )
    cli = ["--root", str(tmp_path), "rewrite"]
    assert main(cli) == 0
    diff = capsys.readouterr().out
    assert "+# BeatNeat" in diff
    assert "10 replacements in 3 files" in diff
    assert (tmp_path / "docs/guide.md").read_bytes() == docs
    assert main([*cli, "--apply"]) == 0
    result = (tmp_path / "docs/guide.md").read_bytes()
    assert result.count(b"\r\n") == docs.count(b"\r\n")
    assert b"# BeatNeat\r\n" in result
    assert b"[Open BeatNeat](https://example.invalid/mp3-cleaner)" in result
    assert b"`MP3 Cleaner`" in result
    assert b"Generated MP3 Cleaner text" in result
    assert b"```text\r\nMP3 Cleaner\r\n```" in result
    assert b"MP3 Cleaner Recovery and BeatNeat coexist." in result
    assert b"M:\\Apps\\MP3 Cleaner\\v0 and BeatNeat." in result
    assert b"## Start MP3 Cleaner\r\n[Start BeatNeat](#start-mp3-cleaner)" in result
    assert b"A BeatNeat guide." in result
    assert (tmp_path / "CHANGELOG.md").read_bytes() == changelog.replace(
        b"MP3 Cleaner today", b"BeatNeat today"
    )
    assert (tmp_path / "docs/changelog/0.8.0-0.8.19.md").read_bytes() == archived
    assert (tmp_path / "tests/fixtures/recorded.md").read_bytes() == archived
    assert (tmp_path / "src/mp3_cleaner/assets/docs/generated.svg").read_bytes() == (
        b"<text>MP3 Cleaner</text>\n"
    )
    assert (tmp_path / "src/mp3_cleaner/__init__.py").read_bytes() == (
        b'APP_NAME = "MP3 Cleaner"\n'
    )
    assert (tmp_path / "src/beatneat/ui/example.py").read_bytes() == display.replace(
        b"Open MP3 Cleaner", b"Open BeatNeat"
    ).replace(b"MP3 Cleaner {version}", b"BeatNeat {version}")
    capsys.readouterr()
    assert main([*cli, "--apply"]) == 0
    assert "0 replacements in 0 files" in capsys.readouterr().out


def test_checkout_inventory_has_an_explicit_nonfailing_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--root", str(ROOT), "check", "--report-only", "--summary"]) == 0
    assert "unapproved occurrences" in capsys.readouterr().out


def test_checker_protects_only_the_retained_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _track(
        tmp_path,
        {
            "README.md": b"Formerly MP3 Cleaner.\nMP3 Cleaner\n",
            "src/beatneat/ui/about_dialog.py": (
                b'QLabel("Formerly MP3 Cleaner")\nQLabel("MP3 Cleaner")\n'
            ),
            "src/beatneat/application/plex_integration.py": (
                b'{"X-Plex-Client-Identifier": "mp3-cleaner-desktop-v1"}\nprint("MP3 Cleaner")\n'
            ),
            "src/beatneat/__init__.py": (
                b'DATA_FOLDER_NAME = "MP3 Cleaner"\nAPP_NAME = "MP3 Cleaner"\n'
            ),
            "src/beatneat/ui/settings.py": b'print("mp3-cleaner")\n',
            "docs/user-guide.md": b"Formerly MP3 Cleaner\n",
        },
    )
    assert main(["--root", str(tmp_path), "check"]) == 1
    output = capsys.readouterr().out
    assert "8 unapproved occurrences" in output
    for name in ("README.md", "about_dialog.py", "plex_integration.py", "__init__.py"):
        assert f"{name}:2:" in output
        assert (f"{name}:1:" in output) == (name in {"README.md", "about_dialog.py"})


def test_name_checker_catches_twenty_two_display_spellings(tmp_path: Path) -> None:
    from scripts.rename_tooling import _scan

    examples = {
        "src/mp3_cleaner/ui/first.py": 'title = "MP3 " "Cleaner"',
        "src/mp3_cleaner/ui/second.py": 'title = (\n    "MP3 "\n    "Cleaner"\n)',
        "src/mp3_cleaner/ui/third.py": 'title = "MP3 " + "Cleaner"',
        "src/mp3_cleaner/ui/fourth.py": 'title = f"Open MP3{space}Cleaner {name}"',
        "src/mp3_cleaner/ui/fifth.py": 'title = f"MP3 " f"Cleaner {version}"',
        "docs/wrapped.md": "Open MP3\nCleaner now.",
        "docs/space.md": "MP3  Cleaner",
        "docs/fixed.md": "MP3\u00a0Cleaner",
        "docs/entity.html": "MP3&#160;Cleaner",
        "docs/nobreak.md": "MP3\u2011Cleaner",
        "docs/bold.md": "**MP3** **Cleaner**",
        "docs/vector.svg": "<text><tspan>MP3</tspan><tspan> Cleaner</tspan></text>",
        "docs/web.html": "MP3&nbsp;Cleaner",
        "docs/plural.md": "MP3 Cleaners",
        "docs/possessive.md": "MP3 Cleaner's",
        "docs/merged.md": "MP3Cleaner",
        "docs/MP3 Cleaner.pdf": "",
        "src/mp3_cleaner/installer/other_window.py": 'title = "Welcome to MP3 Cleaner setup"',
        "src/mp3_cleaner/ui/labels.py": 'label = "MP3 Cleaner rules for albums"',
        "src/mp3_cleaner/ui/audio.py": 'label = "MP3 Cleaner audio"',
        "src/mp3_cleaner/ui/server.py": 'help_text = "Run mp3-cleaner automation api"',
    }
    files = {name: text.encode("utf-8") for name, text in examples.items()}
    files["docs/wide.txt"] = "Open MP3 Cleaner".encode("utf-16")
    _track(tmp_path, files)
    findings, _ = _scan(tmp_path.resolve(), rewrite=False)
    assert len(files) == 22
    assert sorted(item.path for item in findings) == sorted(files)
    _, edits = _scan(tmp_path.resolve(), rewrite=True)
    assert not any(edit.path.name in {"first.py", "wide.txt", "MP3 Cleaner.pdf"} for edit in edits)


def test_exemptions_do_not_hide_new_instructions(tmp_path: Path) -> None:
    from scripts.rename_tooling import _scan

    files = {
        "docs/another.md": b"Your files are in DanTheRealMan\\MP3 Cleaner",
        "docs/news.md": b"Open MP3 Cleaner Recovery.",
        "src/mp3_cleaner/installer/setup_qt.py": b'title = "MP3 Cleaner setup"',
        "THIRD_PARTY_NOTICES.md": b"MP3 Cleaner",
        "docs/no.md": b"run mp3-cleaner serve",
        "docs/more.md": b"Run mp3-cleaner install",
        "src/mp3_cleaner/ui/title.py": b'title = "MP3 Cleaner transaction history"',
    }
    _track(tmp_path, files)
    findings, _ = _scan(tmp_path.resolve(), rewrite=False)
    assert sorted(item.path for item in findings) == sorted(files)

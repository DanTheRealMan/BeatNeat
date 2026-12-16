"""The new distribution, old migrations and real guided commands must agree."""

import importlib
import importlib.metadata
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.unit.installer.test_guided_commands import _context


def test_distribution_provides_one_implementation_for_shipped_migrations() -> None:
    dist = importlib.metadata.distribution("beatneat")
    assert {entry.name: entry.value for entry in dist.entry_points} == {
        "beatneat": "beatneat.__main__:main",
    }
    for module, symbol in (
        ("db.compressed_text", "decode"),
        ("db.review_spelling_index", "SPELLING_INDEXES"),
        ("db.migrations.atomic", "atomic_step"),
        ("installer.ai_apps", "APPS"),
        ("installer.system", "ShortcutSpec"),
    ):
        old = importlib.import_module(f"mp3_cleaner.{module}")
        current = importlib.import_module(f"beatneat.{module}")
        assert getattr(old, symbol) is getattr(current, symbol)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("mp3_cleaner.db.models")
    for module in ("0021_artwork_event_guards", "0181_pending_file_recovery"):
        old = importlib.import_module(f"mp3_cleaner.db.migrations.versions.{module}")
        assert old is importlib.import_module(f"beatneat.db.migrations.versions.{module}")


@pytest.mark.parametrize("module", ["beatneat", "mp3_cleaner"])
def test_only_the_current_module_can_start(module: str) -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-m", module, "--version"],
        text=True,
        timeout=60,
        capture_output=True,
    )
    if module == "beatneat":
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith("BeatNeat ")
    else:
        assert result.returncode != 0
        assert not result.stdout
        assert "No module named mp3_cleaner.__main__" in result.stderr


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_setup_publishes_only_current_names_and_refuses_a_foreign_name(
    tmp_path: Path, platform: str
) -> None:
    from beatneat.installer.steps import LaunchersWrite
    from beatneat.installer.transaction import StepFailed

    ctx = _context(tmp_path, platform)
    step = LaunchersWrite("write", {"python": str(ctx.env.python)})
    suffix = ".cmd" if ctx.env.windows else ""
    folder = ctx.layout.bin
    folder.mkdir(parents=True)
    foreign = folder / ("beatneat-setup" + suffix)
    foreign.write_bytes(b"mine")
    with pytest.raises(StepFailed, match="Another command"):
        step.apply(ctx, {})
    assert foreign.read_bytes() == b"mine"
    assert os.listdir(folder) == [foreign.name]
    foreign.unlink()
    record = {}
    step.apply(ctx, record)
    for ending in ("", "-setup"):
        assert not (folder / f"mp3-cleaner{ending}{suffix}").exists()
        assert b"0.8.68" not in (folder / f"beatneat{ending}{suffix}").read_bytes()
    if platform == "darwin":
        assert (folder / "beatneat-addons.command").is_file()
        assert not (folder / "mp3-cleaner-addons.command").exists()
    step.undo(ctx, record)
    assert not list(folder.iterdir())


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_retire_only_exact_068_wrappers_and_restore_them_on_failure(
    tmp_path: Path,
    platform: str,
) -> None:
    from beatneat.installer.steps import LaunchersWrite, launcher_files

    ctx = _context(tmp_path, platform)
    folder = ctx.layout.bin
    folder.mkdir(parents=True)
    step = LaunchersWrite("repair", {"python": str(ctx.env.python)})
    owned = {}
    for name, content in launcher_files(ctx, ctx.env.python).items():
        if not name.startswith("beatneat"):
            continue
        first, rest = content.split("\n", 1)
        message = f"Use {name.removesuffix('.cmd')}. The old command ends after 0.8.68."
        extra = f"@echo {message} 1>&2\r\n" if ctx.env.windows else f"echo '{message}' >&2\n"
        path = folder / name.replace("beatneat", "mp3-cleaner")
        owned[path] = (first + "\n" + extra + rest).encode()
        path.write_bytes(owned[path])
        path.chmod(0o755)
    # No ownership marker. Even byte-identical commands must survive.
    step.apply(ctx, {})
    assert {path: path.read_bytes() for path in owned} == owned
    ctx.layout.marker.write_bytes(
        b"This folder is a BeatNeat installation, managed by mp3-cleaner-setup.\n"
    )
    record = {}
    step.apply(ctx, record)
    assert all(not path.exists() for path in owned)
    step.undo(ctx, record)
    assert {path: path.read_bytes() for path in owned} == owned
    assert all(os.access(path, os.X_OK) for path in owned)
    # Refuse to overwrite an intervening personal replacement during rollback.
    record = {}
    step.apply(ctx, record)
    replaced = next(iter(owned))
    replaced.write_bytes(b"personal")
    step.undo(ctx, record)
    assert replaced.read_bytes() == b"personal"
    step.apply(ctx, {})
    assert replaced.read_bytes() == b"personal"


@pytest.mark.parametrize("kind", ["edited", "linked", "unmarked", "foreign mark", "changed"])
def test_retirement_cannot_delete_a_personal_or_redirected_command(
    tmp_path: Path, kind: str
) -> None:
    from unittest.mock import patch

    from beatneat.installer.steps import LaunchersWrite

    ctx = _context(tmp_path, "linux")
    folder = ctx.layout.bin
    folder.mkdir(parents=True)
    if kind != "unmarked":
        ctx.layout.marker.write_bytes(
            b"This folder is a BeatNeat installation, managed by mp3-cleaner-setup.\n"
        )
    if kind == "foreign mark":
        ctx.layout.marker.write_bytes(b"personal")
    path = folder / "mp3-cleaner"
    path.write_bytes(
        b"#!/bin/sh\n"
        b'ROOT="$(cd "$(dirname "$0")/.." && pwd)"\n'
        b'ACTIVE="$(head -n 1 "$ROOT/current.txt")"\n'
        b'exec "$ROOT/versions/$ACTIVE/.venv/bin/python" -m mp3_cleaner "$@"\n'
    )
    if kind == "linked":
        os.link(path, folder / "other")
    if kind == "edited":
        path.write_bytes(path.read_bytes() + b"# personal\n")
    expected = path.read_bytes()

    def change():
        if kind == "changed":
            path.write_bytes(b"personal")

    with patch.object(type(ctx), "checkpoint", lambda self: change()):
        LaunchersWrite("repair", {"python": str(ctx.env.python)}).apply(ctx, {})
    assert path.read_bytes() == (b"personal" if kind == "changed" else expected)

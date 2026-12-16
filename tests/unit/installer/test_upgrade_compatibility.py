"""Keep the old guided updater working without extra terminal output."""

import io
import re
import sys
from pathlib import Path

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
)
from tests.migration_head import HEAD_REVISION

from beatneat import __version__
from beatneat.cli import main
from beatneat.installer.native_backup import packaged_revision


@pytest.mark.parametrize("terminal", [False, True])
def test_version_lines(monkeypatch: pytest.MonkeyPatch, terminal: bool) -> None:
    output = io.StringIO()
    monkeypatch.setattr(output, "isatty", lambda: terminal)
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["--version"]) == 0
    expected = f"BeatNeat {__version__}\n"
    if not terminal:
        expected += f"MP3 Cleaner {__version__}\n"
    assert output.getvalue() == expected


def test_0867_reader_refuses_before_any_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze the old reader's literal path and patterns even if setup changes again."""
    from beatneat.installer import layout

    root = Path(__file__).resolve().parents[3]
    package = root / "src" / "mp3_cleaner"
    inputs = (package / "__init__.py", root / "pyproject.toml", root / "uv.lock")
    before = [path.read_bytes() for path in inputs]
    assert not (package / "installer" / "cli.py").exists()
    assert layout.read_source_version(root) == __version__
    monkeypatch.setattr(layout, "source_package", lambda src: src / "mp3_cleaner")
    monkeypatch.setattr(
        layout, "_VERSION_PATTERN", re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)
    )
    monkeypatch.setattr(
        layout, "_PYPROJECT_VERSION", re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
    )
    with pytest.raises(layout.LayoutError, match="does not state its version"):
        layout.read_source_version(root)
    assert [path.read_bytes() for path in inputs] == before


def test_simulated_old_program(tmp_path: Path) -> None:
    machine = FakeMachine(tmp_path)
    assert machine._cli("0.8.65", ["--version"]).stdout == "MP3 Cleaner 0.8.65\n"


def test_installer_head_matches_migration_scripts() -> None:
    assert packaged_revision() == HEAD_REVISION


@pytest.mark.parametrize("marker", [True, False])
def test_guided_setup_cannot_claim_an_existing_program(tmp_path: Path, marker: bool) -> None:
    from beatneat.installer.flows import EXIT_REFUSED, run_install
    from beatneat.installer.options import InstallOptions

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    session = make_session(make_environment(sandbox, FakeMachine(sandbox)))
    folder = session.layout.root
    folder.mkdir(parents=True)
    foreign = folder / "unins000.exe"
    foreign.write_bytes(b"another program")
    if marker:
        session.layout.marker.touch()
    before = sorted(folder.iterdir())
    source = make_minimal_source(sandbox / "v", "0.8.66")
    assert run_install(session, InstallOptions(), source=source) == EXIT_REFUSED
    assert sorted(folder.iterdir()) == before
    assert foreign.read_bytes() == b"another program"

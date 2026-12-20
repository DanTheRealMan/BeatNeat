"""Playback discovery is a client, even with two libraries and no active server."""

import io
import sys
from pathlib import Path

import pytest

from beatneat import file_locations
from beatneat.automation import playback_bridge as bridge


def test_discovery_is_file_only_and_refuses_an_unresolved_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    base = tmp_path / "DanTheRealMan"
    old, new = base / "MP3 Cleaner", base / "BeatNeat"
    (new / "v0").mkdir(parents=True)
    assert bridge.default_directory() == new
    (old / "v0").mkdir(parents=True)
    with pytest.raises(file_locations.DataFolderStartupError, match="Open BeatNeat"):
        bridge.default_directory()
    answer = base / ".beatneat-v0-data-folder"
    answer.write_bytes(b"legacy")
    assert bridge.default_directory() == old
    answer.write_bytes(b"current")
    assert bridge.default_directory() == new
    answer.write_bytes(b"../../escape")
    with pytest.raises(file_locations.DataFolderStartupError):
        bridge.default_directory()
    (old / "v0").rmdir()
    (old / "v0").write_text("old name", encoding="utf-8")
    assert bridge.default_directory() == new
    assert list((new / "v0").iterdir()) == []


def test_redirected_publications_are_refused_before_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_locations, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(file_locations, "_opened_path", lambda fd, path: tmp_path / "private")
    synthetic = tmp_path / "publication"
    synthetic.write_bytes(b"{}")
    client = bridge.PlaybackApiClient(connection_file=synthetic)
    with pytest.raises(file_locations.DataFolderStartupError):
        client._connection()
    with pytest.raises(file_locations.DataFolderStartupError):
        client._token(synthetic)


def test_exported_client_needs_no_installed_package_or_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.automation.bridge_export import standalone_source

    source = standalone_source()
    assert "from beatneat" not in source
    assert "import sqlite3" not in source
    assert "from .." not in source
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "DanTheRealMan" / "BeatNeat" / "v0"
    root.mkdir(parents=True)
    namespace = {"__name__": "isolated_bridge"}
    exec(compile(source, "isolated_bridge", "exec"), namespace)  # nosec B102 - packaged code
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert namespace["main"]([]) == 0
    assert not capsys.readouterr().err
    assert not list(root.iterdir())

"""Guided setup uses the same versioned data family as BeatNeat on every platform."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

import beatneat
from beatneat.installer.environment import sandbox_locations


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
@pytest.mark.parametrize("legacy", [False, True])
def test_setup_folders_ignore_the_display_name(tmp_path: Path, platform: str, legacy: bool) -> None:
    original = sandbox_locations(tmp_path, platform)
    parent = original.app_data_dir.parent.parent
    selected = parent / ("MP3 Cleaner" if legacy else "BeatNeat") / "v0"
    if legacy:
        selected.mkdir(parents=True)
    locations = sandbox_locations(tmp_path, platform)
    with (
        patch.object(beatneat, "APP_NAME", "Another display name"),
        patch("beatneat.installer.environment.APP_NAME", "Another display name", create=True),
        patch.dict("os.environ", {"MP3_CLEANER_DATABASE_URL": str(tmp_path / "unrelated")}),
    ):
        assert sandbox_locations(tmp_path, platform) == locations
    assert locations.app_data_dir == selected
    assert locations.database_path == selected / "inventory.sqlite3"
    assert locations.token_directory == selected.parent
    assert all(path.name == selected.parent.name for path in locations.app_data_roots)
    assert locations.default_install_root.name == "beatneat-app"
    program = Path(str(locations.default_install_root).casefold())
    for name in ("BeatNeat", "MP3 Cleaner"):
        data = Path(str(parent / name).casefold())
        assert not data.is_relative_to(program)
        assert not program.is_relative_to(data)
    assert selected.exists() == legacy
    assert not (tmp_path / "unrelated").exists()


def test_setup_and_bridge_hold_the_reader_before_choosing(tmp_path: Path) -> None:
    import io
    from contextlib import contextmanager

    from beatneat.data_folders import choose_data_folder
    from beatneat.installer import bridge, cli

    events = []

    @contextmanager
    def reader(legacy, current, *, create):
        assert legacy.parent.parent.is_relative_to(tmp_path)
        assert current.parent.parent.is_relative_to(tmp_path)
        events.append(("entered", create))
        yield
        events.append("left")

    def selected(legacy, current, *, remember):
        assert not remember
        events.append("chosen")
        return choose_data_folder(legacy, current, remember=remember)

    with (
        patch.object(cli, "library_reader", reader, create=True),
        patch.object(cli, "choose_data_folder", selected, create=True),
        patch.object(cli, "_run", side_effect=lambda *_: events.append("working") or 0),
        patch.object(cli, "find_uv", return_value=None),
    ):
        assert cli.main(["--sandbox", str(tmp_path), "--plain", "uninstall"]) == 0
    assert events == [("entered", False), "chosen", "working", "left"]
    events.clear()
    with (
        patch.object(bridge, "library_reader", reader, create=True),
        patch.object(
            bridge,
            "_data_families",
            return_value=sandbox_locations(tmp_path).data_families,
            create=True,
        ),
        patch.dict(bridge.COMMANDS, {"status": lambda _: events.append("working") or {}}),
        patch("sys.stdin", io.StringIO("{}")),
    ):
        assert bridge.main(["status"]) == 0
    assert events == [("entered", False), "working", "left"]

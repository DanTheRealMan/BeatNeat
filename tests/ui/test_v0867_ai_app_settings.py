"""Settings > AI providers > AI apps (0.8.67): a click connects or disconnects at once."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QPushButton
from sqlalchemy.orm import Session, sessionmaker

from beatneat.ai_app_choice import OFF, AiAppAccess
from beatneat.application.ai_app_access import (
    AI_APP_ACCESS_KEY,
    read_ai_app_access,
    restore_stored_choice,
    save_ai_app_access,
)
from beatneat.automation.ai_app_limits import THE_CHOICE
from beatneat.db.engine import create_database, create_session_factory
from beatneat.installer.ai_apps import AiApps
from beatneat.installer.environment import CommandResult
from beatneat.installer.launcher_command import installed_launcher
from beatneat.ui import ai_app_settings
from beatneat.ui.ai_app_settings import NO_WRITER, SAFE_MODE, AiAppSettings, tool_server_command
from beatneat.ui.settings_columns import ColumnDivider
from beatneat.ui.settings_layout import GROUPS_BY_KEY, PLACEMENTS

pytestmark = pytest.mark.ai_apps_default
_COMMAND = ["beatneat", "automation", "mcp"]
_UNDECIDED = '{"state": "undecided"}'


class _Computer:
    """A person's home folder with the Claude app and Antigravity."""

    def __init__(self, root: Path) -> None:
        self.claude = root / "roaming" / "Claude" / "claude_desktop_config.json"
        self.claude.parent.mkdir(parents=True)
        (root / ".gemini" / "config").mkdir(parents=True)
        self.root = root
        self.before_change: Any = None

    def apps(self) -> AiApps:
        def run(_argv: Sequence[str | Path]) -> CommandResult:
            raise AssertionError("no app here has its own command")

        return AiApps(
            home=self.root,
            roaming=self.root / "roaming",
            platform="win32",
            environ={},
            which=lambda _name: None,
            run=run,
        )

    def servers(self) -> dict[str, Any]:
        if not self.claude.is_file():
            return {}
        found = json.loads(self.claude.read_text(encoding="utf-8")).get("mcpServers", {})
        assert isinstance(found, dict)
        return found


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


@pytest.fixture
def computer(tmp_path: Path) -> _Computer:
    return _Computer(tmp_path / "person")


def _window(session_factory: sessionmaker[Session], **values: Any) -> Any:
    return SimpleNamespace(_session_factory=session_factory, _safe_mode=False, **values)


def _store(session_factory: sessionmaker[Session], value: str | None) -> None:
    with session_factory.begin() as session:
        restore_stored_choice(session, value)


def _stored(session_factory: sessionmaker[Session]) -> AiAppAccess:
    with session_factory() as session:
        return read_ai_app_access(session)


def _row(qtbot: Any, window: Any, computer: _Computer) -> AiAppSettings:
    row = AiAppSettings(window, apps=computer.apps, command=lambda: list(_COMMAND))
    qtbot.addWidget(row.panel)
    row.panel.show()
    qtbot.waitUntil(lambda: not row.busy)
    return row


def _box(row: AiAppSettings, key: str) -> QCheckBox:
    box = row.panel.findChild(QCheckBox, f"aiApp-{key}")
    assert box is not None
    return box


def test_earlier_commands_need_a_separate_confirmed_choice(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    from beatneat.ui.earlier_commands import EarlierCommands

    entry = {"command": "mp3-cleaner", "args": ["automation", "mcp"]}
    computer.claude.write_text(json.dumps({"mcpServers": {"personal": entry}}), encoding="utf-8")
    row = _row(qtbot, _window(session_factory), computer)
    review = row.panel.findChild(QPushButton, "reviewEarlierCommands")
    assert review is not None and review.isVisible() and review.isEnabled()
    review.setFocus()
    review.click()
    dialog = row.panel.findChild(EarlierCommands)
    assert dialog is not None
    qtbot.waitUntil(dialog.change.isEnabled)
    assert "mp3-cleaner" in dialog.notice.text() and "beatneat" in dialog.notice.text()
    assert computer.servers()["personal"] == entry
    dialog.change.click()
    qtbot.waitUntil(lambda: "Restart" in dialog.notice.text())
    assert computer.servers()["personal"] == {**entry, "command": "beatneat"}
    assert not review.isVisible()
    dialog.reject()
    qtbot.waitUntil(row.panel.look_again.hasFocus)
    row.close()


@pytest.mark.parametrize(
    "program,arguments,visible",
    [
        (None, [], False),
        ("beatneat", ["automation", "mcp"], False),
        ("mp3-cleaner", ["automation", "mcp", "--playback-only"], False),
        ("mp3-cleaner", ["automation", "mcp", "--custom"], True),
    ],
)
def test_earlier_commands_are_offered_only_for_older_full_connections(
    qtbot: Any,
    session_factory: sessionmaker[Session],
    computer: _Computer,
    program: str | None,
    arguments: list[str],
    visible: bool,
) -> None:
    if program:
        entry = {"command": program, "args": arguments}
        computer.claude.write_text(
            json.dumps({"mcpServers": {"personal": entry}}), encoding="utf-8"
        )
    row = _row(qtbot, _window(session_factory), computer)
    review = row.panel.findChild(QPushButton, "reviewEarlierCommands")
    assert review is not None and review.isVisible() is visible
    row.close()


def test_a_tick_connects_at_once_and_a_cleared_tick_disconnects(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    row = _row(qtbot, _window(session_factory), computer)
    assert list(row.panel.states()) == ["claude_app", "antigravity"]
    assert not row.panel.switch.isEnabled()
    _box(row, "claude_app").click()
    assert not _box(row, "claude_app").isEnabled() and not _box(row, "antigravity").isEnabled()
    assert _box(row, "claude_app").accessibleDescription().startswith("Connecting…")
    qtbot.waitUntil(lambda: not row.busy)
    assert computer.servers()["beatneat"]["args"][-1] == "mcp"
    described = _box(row, "claude_app").accessibleDescription()
    assert described.startswith("Connected. The Claude app is connected. Quit it completely")
    assert row.panel.switch.isEnabled() and not row.panel.switch.isChecked()
    _box(row, "claude_app").click()
    qtbot.waitUntil(lambda: not row.busy)
    assert computer.servers() == {}
    assert "The Claude app is no longer connected." in (
        _box(row, "claude_app").accessibleDescription()
    )


def test_the_switch_is_stored_at_once(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    assert computer.apps().connect("claude_app", _COMMAND).ok
    row = _row(qtbot, _window(session_factory), computer)
    assert _stored(session_factory) == OFF and not row.panel.switch.isChecked()
    row.panel.switch.click()
    qtbot.waitUntil(lambda: not row.busy)
    assert _stored(session_factory) == AiAppAccess(True, "chosen")
    assert row.panel.switch.isChecked()
    row.panel.switch.click()
    qtbot.waitUntil(lambda: not row.busy)
    assert _stored(session_factory) == AiAppAccess(False, "chosen")


def test_an_app_connected_before_the_update_keeps_its_permission(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    with session_factory.begin() as session:
        save_ai_app_access(session, True, why="connected_before")
    assert computer.apps().connect("claude_app", _COMMAND).ok
    row = _row(qtbot, _window(session_factory), computer)
    assert row.panel.switch.isChecked()
    assert row.panel.switch.accessibleDescription().startswith("On, because the Claude app could")
    _box(row, "antigravity").click()
    qtbot.waitUntil(lambda: not row.busy)
    assert row.panel.switch.isChecked()
    with session_factory() as session:
        assert read_ai_app_access(session).may_apply is True


class _Lease:
    """The automation server holds writing."""

    def __init__(self, session_factory: sessionmaker[Session], holder: object) -> None:
        self.session_factory, self.holder = session_factory, holder
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def tool_server_holder(self) -> object:
        return self.holder

    def connect_tool_server(self, *, expected_holder: object) -> Any:
        assert expected_holder is self.holder
        return SimpleNamespace(call=self._call)

    def _call(self, operation: str, arguments: dict[str, Any]) -> None:
        self.calls.append((operation, arguments))
        with self.session_factory.begin() as session:
            save_ai_app_access(session, arguments["may_apply"])


def test_a_read_only_window_stores_the_switch_through_the_server(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    assert computer.apps().connect("claude_app", _COMMAND).ok
    lease = _Lease(session_factory, object())
    window = _window(
        session_factory, database_writer_state="read_only", writer_lease_controller=lease
    )
    row = _row(qtbot, window, computer)
    row.panel.switch.click()
    qtbot.waitUntil(lambda: not row.busy)
    assert lease.calls == [(THE_CHOICE, {"may_apply": True})]
    assert row.panel.switch.isChecked()


def test_without_a_writer_the_switch_stays_and_says_why(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    assert computer.apps().connect("claude_app", _COMMAND).ok
    window = _window(
        session_factory,
        database_writer_state="read_only",
        writer_lease_controller=_Lease(session_factory, None),
    )
    row = _row(qtbot, window, computer)
    row.panel.switch.click()
    qtbot.waitUntil(lambda: not row.busy)
    assert not row.panel.switch.isChecked() and row.panel.switch.isEnabled()
    assert row.panel.switch.accessibleDescription() == f"This could not be saved. {NO_WRITER}"
    assert _stored(session_factory) == OFF


def test_a_settings_file_that_breaks_meanwhile_is_left_alone(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    row = _row(qtbot, _window(session_factory), computer)
    computer.claude.write_text("{ half a file", encoding="utf-8")
    _box(row, "claude_app").click()
    qtbot.waitUntil(lambda: not row.busy)
    assert computer.claude.read_text(encoding="utf-8") == "{ half a file"
    assert not _box(row, "claude_app").isEnabled() and not _box(row, "claude_app").isChecked()


def test_the_app_worker_failure_hides_exception_text(
    qtbot: Any,
    session_factory: sessionmaker[Session],
    computer: _Computer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = _row(qtbot, _window(session_factory), computer)

    def fail() -> None:
        raise RuntimeError("private-sample")

    monkeypatch.setattr(row, "_command", fail)
    _box(row, "claude_app").click()
    qtbot.waitUntil(lambda: not row.busy)
    description = _box(row, "claude_app").accessibleDescription()
    assert "private-sample" not in description and "Look again" in description


def test_an_unexpected_app_worker_result_releases_the_controls(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    row = _row(qtbot, _window(session_factory), computer)
    row.panel.show_working("claude_app", "Connecting…")
    row._done("claude_app", None)
    box = _box(row, "claude_app")
    assert box.isEnabled() and "Look again" in box.accessibleDescription()


def test_a_failed_app_search_leaves_connections_unknown(
    qtbot: Any,
    session_factory: sessionmaker[Session],
    computer: _Computer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = _row(qtbot, _window(session_factory), computer)

    def fail() -> None:
        raise RuntimeError("private-sample")

    monkeypatch.setattr(row.panel, "_look", fail)
    row.panel.look_again.click()
    qtbot.waitUntil(lambda: not row.busy)
    assert "private-sample" not in row.panel._none.text()
    assert row.panel.states().get("claude_app") == "blocked"
    assert not _box(row, "claude_app").isEnabled()


def test_safe_mode_shows_the_list_and_changes_nothing(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer
) -> None:
    assert computer.apps().connect("claude_app", _COMMAND).ok
    window = _window(session_factory)
    window._safe_mode = True
    row = _row(qtbot, window, computer)
    assert _box(row, "claude_app").isChecked()
    for widget in (_box(row, "claude_app"), _box(row, "antigravity"), row.panel.switch):
        assert not widget.isEnabled()
    assert row.panel.switch.accessibleDescription() == SAFE_MODE


def test_the_section_stands_below_the_assistant() -> None:
    sections = [section.label for section in GROUPS_BY_KEY["ai"].sections]
    assert sections == ["Assistant", "AI apps", "AI evidence"]
    assert PLACEMENTS["@aiAppsPanel"].section == "ai_apps"


def test_the_command_starts_the_installation_that_is_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tool_server_command()
    assert source[1:] == ["-m", "beatneat", "automation", "mcp"]
    assert not source[0].casefold().endswith("pythonw.exe")

    from beatneat.installer.layout import InstallLayout, Manifest

    root = tmp_path / "beatneat-app"
    module = root / "versions" / "0.8.67-x" / "src" / "beatneat" / "ui" / "window.py"
    module.parent.mkdir(parents=True)
    module.write_text("", encoding="utf-8")
    assert installed_launcher(module) is None
    layout = InstallLayout(root)
    layout.bin.mkdir()
    layout.marker.touch()
    (layout.bin / "launcher.py").write_text("", encoding="utf-8")
    layout.write_manifest(Manifest(root=str(layout.root), python=sys.executable))
    assert tool_server_command(module) == [
        sys.executable,
        str(layout.bin / "launcher.py"),
        "mcp",
    ]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    packaged = tool_server_command(module)
    assert Path(packaged[0]).stem == "beatneat" and packaged[1:] == ["automation", "mcp"]


def test_the_test_run_never_looks_at_this_computers_apps() -> None:
    from beatneat.installer import system

    assert system.apps_on_this_computer().look() == {}
    assert ai_app_settings.system is system and AI_APP_ACCESS_KEY == "ai_app_access"


def test_settings_shows_the_list_across_the_section_without_a_cut_button(
    qtbot: Any, session_factory: sessionmaker[Session], computer: _Computer, monkeypatch: Any
) -> None:
    from beatneat.config import UserSettings
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    monkeypatch.setattr(ai_app_settings.system, "apps_on_this_computer", computer.apps)
    window = MainWindow(session_factory, user_settings=UserSettings(), defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation_controller.go_to_workspace(Workspace.SETTINGS)
    workspace = window.settings_workspace
    assert workspace.open_setting("ai", "aiAppsPanel") is not None
    row = window.settings_controls.ai_app_settings
    qtbot.waitUntil(lambda: not row.busy and bool(row.panel.states()), timeout=20_000)
    assert workspace.search_status.text() == "Opened AI providers → AI apps"
    form = row.panel.parentWidget()
    assert form is not None
    qtbot.waitUntil(lambda: row.panel.width() > form.width() * 0.8)
    for divider in form.findChildren(ColumnDivider):
        assert not divider.isVisible() or not divider.mask().intersects(divider.rect())
    key_row = window.findChild(QPushButton, "storeAssistantKeyButton").parentWidget()
    for button in key_row.findChildren(QPushButton):
        assert button.width() >= button.sizeHint().width(), button.text()
    window.close()

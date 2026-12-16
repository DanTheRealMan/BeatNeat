"""Only invented libraries and launch entries. No app discovery on this machine."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_v0867_data_move import DB
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import platform_paths
from beatneat.application import data_move_start as start
from beatneat.installer.environment import sandbox_locations
from beatneat.installer.layout import InstallLayout, Manifest


def test_installed_starters_are_named_without_running_anything(tmp_path, monkeypatch):
    from beatneat.application import data_move_starters as starters

    places = sandbox_locations(tmp_path, "win32")
    for path in (
        places.desktop / "MP3 Cleaner.lnk",
        places.startup / "MP3 Cleaner automation server.lnk",
        places.start_menu / "MP3 Cleaner" / "MP3 Cleaner (guided install).lnk",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    layout = InstallLayout(places.default_install_root)
    layout.write_manifest(
        Manifest(
            root=str(layout.root),
            python="fake",
            mcp={
                "name": "mp3-cleaner",
                "command": ["python", str(layout.bin / "launcher.py"), "mcp"],
            },
        )
    )
    app_calls = []

    class Apps:
        def __init__(self, **kwargs):
            assert kwargs["home"] == places.home
            assert kwargs["environ"] == {}

        def entries(self, key):
            app_calls.append(key)
            return {"old": [key, "automation", "mcp"]}

    catalogue = SimpleNamespace(
        AiApps=Apps,
        APPS=(
            SimpleNamespace(key="mp3-cleaner", name="Earlier app"),
            SimpleNamespace(key="beatneat", name="Current app"),
        ),
    )
    monkeypatch.setattr(starters, "import_module", lambda _: catalogue)
    warnings = starters.known(places, environ={})
    assert {"Earlier app", "Claude Code"} <= set(warnings)
    assert "Current app" not in warnings and len(app_calls) == 2
    assert any("Desktop" in name for name in warnings)
    assert any("Start menu" in name for name in warnings)
    assert any("Sign-in" in name for name in warnings)


def test_later_is_the_default_and_never_starts_a_move(pair, monkeypatch, qtbot):
    from beatneat.ui import data_move as ui

    old, new = pair
    monkeypatch.setattr(ui, "starters", lambda: ("Earlier app",))
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.action.isEnabled(), timeout=15000)
    text = dialog.details.toPlainText()
    for word in (str(old), str(new), "Repair", "Earlier app", "Last complete backup", "virus"):
        assert word in text
    assert dialog.later.isDefault() and dialog.backup.isEnabled()
    for button in (dialog.action, dialog.later, dialog.backup):
        assert button.accessibleName() and button.height() >= 24
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert not start.pending(old, new)
    assert (old / DB).is_file() and not new.exists()


def test_move_now_shows_both_paths_and_returns_only_after_another_click(pair, monkeypatch, qtbot):
    from beatneat.ui import data_move as ui

    old, new = pair
    monkeypatch.setattr(ui, "starters", lambda: ())
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.action.isEnabled(), timeout=15000)
    dialog.action.click()
    qtbot.waitUntil(lambda: dialog.action.text().startswith("Move back"), timeout=15000)
    assert all(str(p) in dialog.details.toPlainText() for p in (old, new))
    assert old.is_file() and (new / DB).is_file()
    assert start.pending(old, new) is None
    dialog.action.click()
    assert start.pending(old, new).back
    assert old.is_file() and (new / DB).is_file()


@pytest.mark.parametrize("fresh", [True, False])
def test_only_an_existing_library_gets_the_settings_action(pair, fresh, qtbot):
    from beatneat.ui.install_offers import InstallOffers

    old, new = pair
    if fresh:
        old.rename(new)
    paths = platform_paths.platform_data_families()[int(fresh)]
    platform_paths.admit_platform_paths(paths, retained_root=False)
    window = SimpleNamespace(_safe_mode=False, status_label=Mock())
    offers = InstallOffers(window, paths.data_dir)
    button = offers.move_button()
    if fresh:
        assert button is None
    else:
        assert button is not None
        qtbot.addWidget(button)
        button.click()
        assert start.pending(old, new)
        assert (old / DB).is_file() and not new.exists()


def test_a_newer_app_record_names_only_the_old_connections_without_commands(tmp_path, monkeypatch):
    from beatneat.application import data_move_starters as starters

    apps = (
        SimpleNamespace(key="first", name="Old shortcut"),
        SimpleNamespace(key="second", name="Old server"),
        SimpleNamespace(key="third", name="New server"),
    )
    commands = {
        "first": ("python", ["programs/mp3-cleaner/bin/launcher.py", "mcp"]),
        "second": ("mp3-cleaner", ["automation", "mcp"]),
        "third": ("beatneat", ["automation", "mcp"]),
    }

    def entries(key):
        program, args = commands[key]
        return {"settings": {"service": {"command": program, "args": args}}}

    reader = SimpleNamespace(entries=entries)
    module = SimpleNamespace(AiApps=lambda **kwargs: reader, APPS=apps)
    monkeypatch.setattr(starters, "import_module", lambda _: module)
    assert starters.known(sandbox_locations(tmp_path), environ={}) == ("Old shortcut", "Old server")


def test_later_while_preparing_is_once_only(pair, monkeypatch, qtbot):
    from threading import Event

    from beatneat.ui import data_move as ui

    old, new = pair
    gate = Event()
    monkeypatch.setattr(ui, "starters", lambda: (gate.wait(5), ())[1])
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.later.click()
    gate.set()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=15000)
    assert start.pending(old, new) is None
    assert (old / DB).is_file()


def test_progress_reaches_qt_as_a_small_ratio_over_two_gib(pair, monkeypatch, qtbot):
    from beatneat.ui import data_move as ui

    old, new = pair
    seen = []

    def simulate(plan, *, backup_parent, cancelled, progress):
        progress("copying", 3 * 2**30, 12 * 2**30)

    monkeypatch.setattr(ui, "starters", lambda: ())
    monkeypatch.setattr(ui.move, "execute", simulate)
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.action.isEnabled(), timeout=15000)
    dialog._runner.progress.connect(lambda _phase, done, total, _text: seen.append((done, total)))
    dialog.action.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert seen and 0 < seen[0][0] * 4 == seen[0][1] < 2**31


def test_bootstrap_never_prompts_again_after_the_result(pair, monkeypatch, qtbot):
    from beatneat.application import folder_startup
    from beatneat.ui import data_move as ui

    old, new = pair
    monkeypatch.setattr(ui, "starters", lambda: ())
    start.request(old, new)
    dialog = ui.MoveDialog(start.pending(old, new))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.action.isEnabled(), timeout=15000)
    dialog.action.click()
    qtbot.waitUntil(lambda: dialog.action.text().startswith("Move back"), timeout=15000)
    dialog.later.click()
    ask = Mock()
    monkeypatch.setattr(folder_startup, "_inform_desktop", ask)
    assert folder_startup.prepare_folder([])[0]
    ask.assert_not_called()

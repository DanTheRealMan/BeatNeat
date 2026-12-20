"""AI apps in setup (0.8.67): what is ticked, what connected apps may do, and what setup says."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QPushButton
from tests.installer_fixtures import make_minimal_source, make_session

from beatneat.ai_app_choice import (
    OFF,
    UNDECIDED,
    AiAppAccess,
    choice_text,
    library_choice,
)
from beatneat.installer import ai_app_texts as texts
from beatneat.installer.ai_apps import APP, AiApps, Change, State
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.flows import EXIT_OK, run_install, run_repair, run_uninstall
from beatneat.installer.options import InstallOptions, ToolChoice, options_from_answers
from beatneat.installer.planner import (
    Detected,
    ai_app_access,
    ai_app_changes,
    chosen_ai_apps,
)
from beatneat.installer.setup_wizard import SETUP_STEPS, InstallDraft
from beatneat.installer.sources import prepare_local
from beatneat.ui.ai_apps_panel import AiAppsFound, AiAppsPanel

_BEFORE = AiAppAccess(True, "connected_before")
_CHOSEN = AiAppAccess(True, "chosen")
_CLEARED = AiAppAccess(False, "chosen")


def _detected(access: AiAppAccess = OFF, **states: State) -> Detected:
    found = Detected(platform="win32", machine="AMD64")
    found.ai_apps, found.ai_app_access = dict(states), access
    return found


def _options(apps: list[str] | None, may_apply: bool | None = None) -> InstallOptions:
    skip = {"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")}
    return InstallOptions(tools=skip, ai_apps=apps, ai_apps_may_apply=may_apply)


# What setup changes ---------------------------------------------------------------------------


def test_without_a_choice_every_app_stays_as_it_is() -> None:
    found = _detected(claude_code="connected", codex="found")
    assert ai_app_changes(_options(None), found) == ([], [])
    assert ai_app_changes(_options(["codex"]), found) == (["codex"], ["claude_code"])
    assert ai_app_changes(_options(["claude_code"]), found) == ([], [])
    assert ai_app_changes(_options([]), found) == ([], ["claude_code"])


@pytest.mark.parametrize(
    ("stored", "connected", "chosen", "after"),
    [
        (OFF, False, None, OFF),
        (OFF, False, True, _CHOSEN),
        (OFF, False, False, _CLEARED),
        # An app connected before the update keeps its permission, and the reason is kept too.
        (UNDECIDED, True, None, UNDECIDED),
        (UNDECIDED, True, True, _BEFORE),
        (UNDECIDED, True, False, _CLEARED),
        (_BEFORE, True, True, _BEFORE),
        # Without one, an app connected now gets the setting of a new installation.
        (UNDECIDED, False, None, UNDECIDED),
        (UNDECIDED, False, True, _CHOSEN),
        (_CHOSEN, True, None, _CHOSEN),
        (_CLEARED, True, None, _CLEARED),
    ],
)
def test_what_connected_apps_may_do_after_setup(
    stored: AiAppAccess, connected: bool, chosen: bool | None, after: AiAppAccess
) -> None:
    found = _detected(stored, claude_code="connected" if connected else "found")
    assert ai_app_access(_options(["claude_code"], chosen), found) == after


def test_the_older_answer_still_means_claude_code() -> None:
    found = Detected(platform="win32", machine="AMD64")
    found.ai_apps = {"claude_code": "found", "codex": "connected"}
    older = options_from_answers({"register_mcp": True})
    assert chosen_ai_apps(older, found) == ["claude_code", "codex"]
    assert chosen_ai_apps(options_from_answers({"register_mcp": False}), found) is None
    newer = options_from_answers({"register_mcp": True, "ai_apps": ["codex"]})
    assert chosen_ai_apps(newer, found) == ["codex"]


def test_the_choice_of_a_library_is_read_without_changing_it(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    assert library_choice(database) == OFF and not database.exists()
    with closing(sqlite3.connect(database)) as link, link:
        link.execute("CREATE TABLE alembic_version(version_num TEXT)")
        link.execute("CREATE TABLE app_settings(key TEXT, value TEXT)")
        link.execute("INSERT INTO alembic_version VALUES ('0176_review_release_projection')")
    assert library_choice(database) == UNDECIDED
    before = database.read_bytes()
    with closing(sqlite3.connect(database)) as link, link:
        link.execute(
            "INSERT INTO app_settings VALUES ('ai_app_access', ?)", (choice_text(_BEFORE),)
        )
    assert library_choice(database) == _BEFORE
    with closing(sqlite3.connect(database)) as link, link:
        link.execute("DELETE FROM app_settings")
        link.execute("UPDATE alembic_version SET version_num = '0182_ai_app_access'")
    assert library_choice(database) == OFF
    database.write_bytes(before[:50])
    assert library_choice(database) == OFF


# What setup says ------------------------------------------------------------------------------


def test_the_review_and_the_last_page_name_each_change() -> None:
    states: dict[str, State] = {
        "claude_code": "connected",
        "claude_app": "blocked",
        "codex": "found",
        "antigravity": "connected",
    }
    assert texts.review_rows(states, None, OFF) == []
    assert texts.review_rows(states, ["claude_code", "codex"], _CLEARED) == [
        "Connect Codex and the ChatGPT app",
        "Disconnect Antigravity",
        "Connected AI apps may look and prepare changes, not apply them",
    ]
    assert texts.review_rows({"codex": "found"}, [], OFF) == ["Connect no AI app"]
    rows = texts.result_rows(
        states, ["claude_code", "codex"], _CHOSEN, {"antigravity": "Antigravity still lists it."}
    )
    assert rows == [
        "Codex and the ChatGPT app are connected. Restart the one you use.",
        "Claude Code stays connected.",
        "Antigravity still lists it.",
        "The Claude app: BeatNeat couldn't verify the settings file or the server command. "
        "It left the file alone and can't say whether it is connected. "
        "Look again later in Settings > AI providers > AI apps.",
        "Connected apps may also apply changes, each after its preview and confirmation.",
        texts.TRY_IT,
    ]
    failed = texts.result_rows({"codex": "found"}, ["codex"], OFF, {"codex": "It said no."})
    none = "No AI app is connected. You can do this later in Settings > AI providers > AI apps."
    assert failed == ["It said no."]
    assert texts.result_rows({}, [], OFF, {}) == [none]
    for rows in (
        texts.review_rows(states, ["codex"], UNDECIDED),
        texts.result_rows(states, ["codex"], UNDECIDED, {}),
    ):
        assert any("permission" in row and texts.LATER in row for row in rows)
        assert not any("may also apply" in row for row in rows)


# The pages ------------------------------------------------------------------------------------


class _Apps:
    def __init__(self, access: AiAppAccess = OFF, **states: State) -> None:
        self.access, self.states = access, dict(states)

    def look(self) -> AiAppsFound:
        return AiAppsFound(dict(self.states), self.access)


def _panel(qtbot: Any, access: AiAppAccess, **states: State) -> AiAppsPanel:
    apps = _Apps(access, **states)
    panel = AiAppsPanel(apps.look, apps.look())
    qtbot.addWidget(panel)
    panel.show()
    return panel


def _box(panel: AiAppsPanel, key: str) -> QCheckBox:
    box = panel.findChild(QCheckBox, f"aiApp-{key}")
    assert box is not None
    return box


def test_nothing_is_ticked_for_the_person_and_the_switch_waits(qtbot: Any) -> None:
    panel = _panel(qtbot, OFF, claude_code="found", codex="found")
    assert panel.chosen() == [] and panel.may_apply() is None
    assert not panel.switch.isEnabled() and not panel.switch.isChecked()
    assert panel.switch.accessibleDescription() == texts.SWITCH_WAITS
    _box(panel, "codex").click()
    # Choosing an app doesn't answer the separate question about applying.
    assert panel.chosen() == ["codex"] and panel.may_apply() is None
    assert panel.switch.isEnabled() and not panel.switch.isChecked()
    assert _box(panel, "codex").accessibleDescription().startswith("Will be connected. ")
    panel.switch.click()
    assert panel.may_apply() is True
    # The switch remembers its answer while no app is ticked.
    _box(panel, "codex").click()
    assert panel.may_apply() is None and not panel.switch.isChecked()
    _box(panel, "codex").click()
    assert panel.may_apply() is True and panel.switch.isChecked()


def test_an_older_library_without_a_connected_app_starts_with_the_switch_off(qtbot: Any) -> None:
    panel = _panel(qtbot, UNDECIDED, codex="found")
    _box(panel, "codex").click()
    assert panel.may_apply() is None and not panel.switch.isChecked()
    panel.switch.click()
    panel.switch.click()
    assert panel.may_apply() is False


@pytest.mark.parametrize("access", [UNDECIDED, _BEFORE])
def test_an_app_connected_before_keeps_its_permission_and_the_page_says_why(
    qtbot: Any, access: AiAppAccess
) -> None:
    panel = _panel(qtbot, access, claude_app="connected", codex="found")
    assert panel.chosen() == ["claude_app"] and panel.may_apply() is None
    assert panel.switch.isChecked()
    assert panel.switch.accessibleDescription() == (
        "On, because the Claude app could already apply changes. Clear it if you don't want that."
    )
    panel.switch.click()
    assert panel.may_apply() is False
    assert panel.switch.accessibleDescription() == texts.SWITCH_NOTE
    _box(panel, "claude_app").click()
    assert panel.disconnects()
    described = _box(panel, "claude_app").accessibleDescription()
    assert described == "Will be disconnected. BeatNeat is removed from its list of tools."


def test_an_app_whose_file_cannot_be_read_can_not_be_ticked(qtbot: Any) -> None:
    panel = _panel(qtbot, OFF, claude_app="blocked", codex="found")
    assert not _box(panel, "claude_app").isEnabled()
    assert "can't verify the settings file" in _box(panel, "claude_app").accessibleDescription()
    assert panel.chosen() == []


def test_look_again_keeps_the_ticks_and_shows_a_new_app(qtbot: Any) -> None:
    apps = _Apps(codex="found")
    panel = AiAppsPanel(apps.look, apps.look())
    qtbot.addWidget(panel)
    panel.show()
    _box(panel, "codex").click()
    apps.states = {"claude_code": "found", "codex": "found"}
    panel.look_again.click()
    assert not panel.look_again.isEnabled()
    qtbot.waitUntil(lambda: not panel.looking)
    assert panel.look_again.isEnabled() and panel.look_again.text() == "Look again"
    assert panel.states() == apps.states and panel.chosen() == ["codex"]


def _draft(
    sandbox: Path, env: InstallerEnvironment, found: Detected, options: InstallOptions
) -> InstallDraft:
    session = make_session(env)
    prepared = prepare_local(make_minimal_source(sandbox / "source", "0.8.67"), sandbox / "temp")
    return InstallDraft(session.env, session.layout, session.system, prepared, found, options)


@pytest.mark.parametrize("window_height", [440, 640])
def test_setup_asks_about_ai_apps_before_its_review(
    qtbot: Any,
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    window_height: int,
) -> None:
    from beatneat.installer.setup_qt import InstallWizard

    env = make_env()
    (sandbox / "system").mkdir(exist_ok=True)
    (sandbox / "system" / "claude-present").write_text("", encoding="utf-8")
    found = _detected(claude_code="found", codex="found")
    draft = _draft(sandbox, env, found, _options(None))
    wizard = InstallWizard(draft)
    qtbot.addWidget(wizard)
    wizard.resize(640, window_height)
    wizard.show()
    wizard._go(SETUP_STEPS.index("AI apps"))
    review = wizard.findChild(QPushButton, "reviewEarlierCommands")
    assert review is not None and not review.isVisible()
    button = wizard.findChild(QPushButton, "setupNext")
    assert button is not None and button.text() == "Skip this step"
    _box(wizard.ai_apps, "claude_code").click()
    assert button.text() == "Next: Review"
    hint = wizard.ai_apps.switch.accessibleDescription()
    assert "preview and confirmation" in hint
    assert "Full file backup (the default) keeps the originals for Undo." in hint
    assert wizard.ai_apps.width() <= wizard.width()
    button.click()
    qtbot.waitUntil(lambda: button.isEnabled() and button.text() == "Install")
    button.click()
    assert wizard.selection is not None
    chosen = wizard.selection.options
    assert chosen.ai_apps == ["claude_code"] and chosen.ai_apps_may_apply is None
    kinds = [step.kind for step in wizard.selection.plan.steps]
    assert kinds.count("ai_app.connect") == 1 and "ai_apps.may_apply" not in kinds


def test_setup_without_an_app_has_nothing_to_skip(
    qtbot: Any, sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    from beatneat.installer.setup_qt import InstallWizard

    wizard = InstallWizard(_draft(sandbox, make_env(), _detected(), _options(None)))
    qtbot.addWidget(wizard)
    wizard.show()
    wizard._go(SETUP_STEPS.index("AI apps"))
    button = wizard.findChild(QPushButton, "setupNext")
    assert button is not None and button.text() == "Next: Review"
    assert wizard.ai_apps.chosen() == [] and not wizard.ai_apps.switch.isVisible()


# Installing, repairing and uninstalling ---------------------------------------------------------


@pytest.fixture
def computer(sandbox: Path, make_env: Callable[[], InstallerEnvironment]) -> InstallerEnvironment:
    env = make_env()
    (sandbox / "system").mkdir(exist_ok=True)
    (sandbox / "system" / "claude-present").write_text("", encoding="utf-8")
    return env


def _claude_servers(env: InstallerEnvironment) -> dict[str, Any]:
    path = env.locations.home / ".claude.json"
    document = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    servers = document.get("mcpServers", {})
    assert isinstance(servers, dict)
    return servers


def _install_with(env: InstallerEnvironment, sandbox: Path, options: InstallOptions) -> Any:
    session = make_session(env)
    source = make_minimal_source(sandbox / "source", "0.8.67")
    assert run_install(session, options, source=source) == EXIT_OK, session.console.out.getvalue()
    return session


def test_an_app_that_refuses_does_not_stop_setup(
    sandbox: Path, computer: InstallerEnvironment, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        AiApps,
        "connect",
        lambda *_args, **_kw: Change(False, "Claude Code could not be connected."),
    )
    session = _install_with(computer, sandbox, _options(["claude_code"]))
    assert session.layout.read_manifest() is not None
    assert session.results["ai_apps"][0] == "Claude Code could not be connected."


@pytest.mark.parametrize("program", ["mp3-cleaner.cmd", "mp3-cleaner.exe", "python.exe"])
def test_guided_repair_leaves_earlier_ai_commands_for_explicit_review(
    sandbox: Path, computer: InstallerEnvironment, program: str
) -> None:
    session = _install_with(computer, sandbox, _options(["claude_code"]))
    path = computer.locations.home / ".claude.json"
    args = ["-m", "mp3_cleaner"] if program == "python.exe" else []
    earlier = {
        "command": str(session.layout.bin / program),
        "args": [*args, "automation", "mcp"],
    }
    commands = {"mcpServers": {"library": earlier}}
    path.write_text(json.dumps(commands, indent=2), encoding="utf-8")
    before = path.read_bytes()

    (session.layout.bin / "launcher.py").unlink()
    assert run_repair(make_session(computer)) == EXIT_OK
    assert path.read_bytes() == before
    assert "claude_code" in session.system.ai_apps().look_for_review()[1]


def test_repair_and_uninstall_touch_only_this_installation(
    sandbox: Path, computer: InstallerEnvironment
) -> None:
    session = _install_with(computer, sandbox, _options(["claude_code"]))
    path = computer.locations.home / ".claude.json"
    servers = _claude_servers(computer)
    assert list(servers) == ["beatneat"]
    elsewhere = {"command": "uv", "args": ["run", "beatneat", "automation", "mcp"]}
    moved = {**servers["beatneat"], "command": str(session.layout.root / "old" / "python.exe")}
    document = {"mcpServers": {"beatneat": moved, "from-source": elsewhere}}
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")

    (session.layout.bin / "launcher.py").unlink()
    assert run_repair(make_session(computer)) == EXIT_OK
    assert _claude_servers(computer) == {"beatneat": servers["beatneat"], "from-source": elsewhere}

    uninstall = make_session(computer)
    assert run_uninstall(uninstall, remove_user_data=False, remove_tools=False) == EXIT_OK
    assert _claude_servers(computer) == {"from-source": elsewhere}
    said = uninstall.console.out.getvalue()
    assert "BeatNeat's entry in Claude Code. Nothing else in these apps changes." in said
    assert not session.layout.root.exists()


def test_uninstall_says_how_to_remove_an_entry_it_could_not(
    sandbox: Path, computer: InstallerEnvironment, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_with(computer, sandbox, _options(["claude_code"]))
    monkeypatch.setattr(AiApps, "disconnect", lambda *_args, **_kw: Change(False, "no"))
    uninstall = make_session(computer)
    run_uninstall(uninstall, remove_user_data=False, remove_tools=False)
    said = " ".join(uninstall.console.out.getvalue().split())
    assert "Claude Code still lists BeatNeat." in said
    assert "claude mcp remove beatneat" in said


def test_every_app_has_all_its_sentences() -> None:
    for key, app in APP.items():
        assert app.done.startswith(texts.subject(key)) and "{entry}" in app.by_hand

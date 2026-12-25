"""Guided setup renders draft labels but keeps setup identifiers and check records stable."""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.installer_fixtures import make_session

from beatneat.installer import cli, flows
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import Manifest
from beatneat.installer.options import InstallOptions
from beatneat.installer.planner import Detected
from beatneat.installer.progress import InstallControl
from beatneat.installer.setup_qt import InstallWizard
from beatneat.installer.setup_qt_runtime import ManageWindow, ProgressWindow
from beatneat.installer.setup_terminal import TerminalSetupConsole, render_progress
from beatneat.installer.setup_wizard import SETUP_STEPS, InstallDraft
from beatneat.installer.sources import PreparedSource
from beatneat.installer.terminal import Caps
from beatneat.installer.validation import CheckResult
from beatneat.messages import load_catalog, using_catalog

_CAPS = Caps(color=False, unicode=True, vt=True, interactive=True, width=120, height=30)


def test_steps_and_choices_match_between_windows_and_terminal(
    qtbot: Any, sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    session = make_session(make_env())
    draft = InstallDraft(
        session.env,
        session.layout,
        session.system,
        PreparedSource(sandbox, "1.0", {}),
        Detected(platform="win32", machine="AMD64"),
        InstallOptions(program_route="link-only"),
    )
    output = io.StringIO()
    with using_catalog(load_catalog("es")):
        wizard = InstallWizard(draft)
        qtbot.addWidget(wizard)
        terminal = TerminalSetupConsole(_CAPS, out=output)
        terminal.screen("Test", (1, len(SETUP_STEPS)))
        for stage, expected in zip(
            wizard._stages,
            ("Tu música", "Programas", "Extras", "Aplicaciones de IA", "Revisar e instalar"),
            strict=True,
        ):
            assert stage.text().endswith(expected) and expected in output.getvalue()
        assert "Programas" in wizard._next.text()
        assert wizard._route.currentText() == "Solo enlace"
        wizard._route.setCurrentIndex(wizard._route.findData("package-manager-only"))
        assert draft.options.program_route == "package-manager-only"
        assert wizard._extras["desktop"].text() == "Aplicación de escritorio"
        assert wizard._addons["speech"].text() == "Reconocimiento de voz"
        assert "Plex" in wizard._find_plex.accessibleName()
        assert wizard._find_plex.text() == "Buscar en esta red"
        assert not session.layout.root.exists()
    assert SETUP_STEPS == ("Your music", "Programs", "Extras", "AI apps", "Review and install")


def test_download_buttons_and_terminal_keys_follow_the_same_state(
    qtbot: Any, make_env: Callable[[], InstallerEnvironment]
) -> None:
    session = make_session(make_env())
    control = InstallControl()
    control.prepare([("Fixture", 1)])
    control.begin(0)
    with using_catalog(load_catalog("fr")), control.download():
        window = ProgressWindow(control, session.log, session)
        qtbot.addWidget(window)
        try:
            for state, title in (
                ("running", "Mettre le téléchargement en pause"),
                ("pause-requested", "Reprendre le téléchargement"),
            ):
                progress = control.snapshot()
                assert progress.state == state
                assert window._pause.text() == title
                assert (
                    f"p {title}   s {window._stop.text()}"
                    in render_progress(_CAPS, progress, [], tick=0)[-1]
                )
                window._pause.click()
            assert window._stop.text() != "Stop and put back"
        finally:
            control.finish("rolled-back")


def test_validation_translation_does_not_change_saved_check_titles(
    make_env: Callable[[], InstallerEnvironment],
) -> None:
    output = io.StringIO()
    session = make_session(make_env(), out=output)
    check = CheckResult("doctor", "Health check (doctor)", "pass", "Fixture")
    with using_catalog(load_catalog("de")):
        flows._checklist(session, [check])
        assert "Systemprüfung (doctor)" in output.getvalue()
        assert check.to_json()["title"] == "Health check (doctor)"


def test_management_actions_keep_their_keys_in_both_menus(
    qtbot: Any, make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    session = make_session(make_env())
    session.interactive = True
    manifest = Manifest(root=str(session.layout.root), python="synthetic")
    monkeypatch.setattr(cli, "run_status", lambda _session: None)

    def pick(_question: str, choices: list[tuple[str, str, str]], _default: str) -> str:
        return next(key for key, text, _ in choices if text == "Desinstalar")

    monkeypatch.setattr(session.console, "choose", pick)
    with using_catalog(load_catalog("es")):
        window = ManageWindow(session, manifest)
        qtbot.addWidget(window)
        assert window.windowTitle() == "Administrar BeatNeat"
        buttons = {button.text(): button for button in window.findChildren(QPushButton)}
        buttons["Desinstalar…"].click()
        assert window.action == cli._menu(session) == "uninstall"
        assert not session.layout.root.exists()


def test_shared_sign_in_switches_keep_the_same_choice(qtbot: Any) -> None:
    from beatneat.installer.native_status import Choice
    from beatneat.installer.sign_in_settings import Selection
    from beatneat.ui.sign_in_settings import SignInDialog

    initial = Choice(True, True, False, 18882)
    with using_catalog(load_catalog("de")):
        dialog = SignInDialog(None, Selection(initial))
        qtbot.addWidget(dialog)
        assert dialog.server.text() == "Server bei der Anmeldung starten"
        assert dialog.choice() == initial
        dialog.server.click()
        assert dialog.choice() == Choice(True, True, True, 18882)

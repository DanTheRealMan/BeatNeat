"""0.7.74: a refused settings save highlights what it refused; the GitHub token box's rule.

Settings > Appearance & diagnostics > GitHub token: the settings model and Store Token… share
one rule (``keyring:<service>/<name>``; a pasted token is pointed to Store Token…). A refused
save marks the box (``invalid`` property, "Invalid: ..." accessible description), opens its tab
and names it in the save status's detail. No credential store is touched: Store Token… is
refused before its dialog, and the keyring is a stub that fails if called.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QInputDialog, QLabel, QLineEdit, QPushButton

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.credentials import (
    github_reference_problem,
    keyring_target,
    looks_like_github_token,
)
from beatneat.ui import update_checks as update_checks_module
from beatneat.ui.main_window import MainWindow

TOKEN = "ghp_" + "Z9y8X7w6" * 4 + "abcd"
REVERSED_REFERENCE = "keyring:github/mp3-cleaner"


@pytest.fixture
def no_credential_store(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the credential store must not be touched")

    monkeypatch.setattr(update_checks_module, "store_keyring_secret", refuse)
    monkeypatch.setattr(update_checks_module, "delete_keyring_secret", refuse)
    monkeypatch.setattr(QInputDialog, "getText", refuse)


def _window(qtbot: object, tmp_path: Path, **settings: object) -> tuple[MainWindow, object]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(**settings))  # type: ignore[arg-type]
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window, factory


def _reference_box(window: MainWindow) -> QLineEdit:
    box = window.findChild(QLineEdit, "githubCredentialRefEdit")
    assert box is not None
    return box


def _status(window: MainWindow) -> QLabel:
    label = window.findChild(QLabel, "settingsSaveStatus")
    assert label is not None
    return label


def test_a_reference_without_a_name_is_refused_and_highlighted(
    qtbot: object, tmp_path: Path, no_credential_store: None
) -> None:
    window, factory = _window(qtbot, tmp_path)
    box = _reference_box(window)
    box.setText("keyring:beatneat")

    window.findChild(QPushButton, "saveSettingsButton").click()

    status = _status(window)
    assert status.text() == "Not saved · check highlighted values"
    assert box.property("invalid") is True
    assert box.accessibleDescription().startswith("Invalid: Use a keyring reference")
    assert "keyring:<service>/<name>" in status.toolTip()
    assert box.accessibleName() in status.toolTip()  # the save status names the setting
    groups = window.settings_workspace.group_stack
    assert groups.currentWidget().isAncestorOf(box)  # its group was opened
    with factory() as session:  # type: ignore[operator]
        assert UserSettingsRepository(session).load().github_credential_ref is None


def test_a_pasted_token_is_refused_with_a_pointer_and_never_shown(
    qtbot: object, tmp_path: Path, no_credential_store: None
) -> None:
    window, factory = _window(qtbot, tmp_path)
    box = _reference_box(window)
    for pasted in (TOKEN, f"keyring:{TOKEN}", f"keyring:github/{TOKEN}"):
        box.setText(pasted)
        window.save_settings()

        status = _status(window)
        assert status.text() == "Not saved · check highlighted values"
        assert box.property("invalid") is True
        assert "Change…" in box.accessibleDescription()
        for shown in (status.text(), status.toolTip(), status.accessibleDescription()):
            assert TOKEN not in shown
        assert TOKEN not in box.accessibleDescription()
    with factory() as session:  # type: ignore[operator]
        assert UserSettingsRepository(session).load().github_credential_ref is None


def test_editing_the_box_and_a_successful_save_clear_the_highlight(
    qtbot: object, tmp_path: Path, no_credential_store: None
) -> None:
    window, factory = _window(qtbot, tmp_path)
    box = _reference_box(window)
    box.setText("keyring:beatneat")
    window.save_settings()
    assert box.property("invalid") is True

    box.textEdited.emit("keyring:beatneat/")
    assert box.property("invalid") is False
    assert not box.accessibleDescription().startswith("Invalid:")

    box.setText("keyring:beatneat")
    window.save_settings()
    assert box.property("invalid") is True
    # A working reference in the reversed order stays valid and saves.
    box.setText(REVERSED_REFERENCE)
    window.save_settings()

    assert _status(window).text() == "Settings saved just now"
    assert box.property("invalid") is False
    with factory() as session:  # type: ignore[operator]
        assert UserSettingsRepository(session).load().github_credential_ref == REVERSED_REFERENCE


def test_store_token_refuses_what_saving_refuses_before_asking(
    qtbot: object, tmp_path: Path, no_credential_store: None
) -> None:
    window, _factory = _window(qtbot, tmp_path)
    box = _reference_box(window)
    status_label = window.findChild(QLabel, "githubTokenStatusLabel")
    store = window.findChild(QPushButton, "storeGithubTokenButton")

    for reference in ("keyring:beatneat", TOKEN):
        box.setText(reference)
        store.click()  # the dialog and the store would fail the test if reached

        problem = github_reference_problem(reference)
        assert problem is not None
        assert status_label.text() == "Not set"
        assert problem in status_label.toolTip()
        assert box.property("invalid") is True
        assert TOKEN not in status_label.toolTip()


def test_a_refused_naming_template_is_highlighted_too(qtbot: object, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    template = window.findChild(QLineEdit, "namingTemplateEdit")
    window.settings_controls.naming_preset_setting.setCurrentText("Custom template")
    template.setText("../{title.__class__}.mp3")

    window.save_settings()

    assert _status(window).text() == "Not saved · check highlighted values"
    assert template.property("invalid") is True
    assert window.settings_workspace.group_stack.currentWidget().isAncestorOf(template)


@pytest.mark.parametrize(
    "reference",
    [
        REVERSED_REFERENCE,
        "keyring:beatneat/github",
        "keyring:mp3-cleaner/github",  # saved by 0.9.0 and earlier
        "keyring:beatneat",
        "keyring:",
        "keyring:/github",
        "keyring:github/",
        "env:GITHUB_TOKEN",
        "mp3-cleaner/github",
        TOKEN,
        f"keyring:{TOKEN}",
        f"keyring:beatneat/{TOKEN}",
        "keyring:beatneat/" + "a" * 40,
        "github_pat_" + "B" * 70,
    ],
)
def test_the_settings_model_and_store_token_agree(reference: str) -> None:
    problem = github_reference_problem(reference)
    try:
        UserSettings(github_credential_ref=reference)
    except ValueError as exc:
        assert problem is not None and problem in str(exc)
        assert TOKEN not in str(exc)
    else:
        assert problem is None
        assert keyring_target(reference) is not None  # Store Token… can store behind it
        assert not looks_like_github_token(reference)

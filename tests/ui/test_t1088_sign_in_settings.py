"""Only an explicit, reviewed Settings action may change the sign-in receipt."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
from tests.unit.installer.test_guided_names import _legacy_setup
from tests.unit.installer.test_t1088_native_status import _legacy, _native

from beatneat.installer import sign_in_settings
from beatneat.installer.native_status import Choice
from beatneat.ui.sign_in_settings import SignInDialog


@pytest.mark.parametrize(
    ("blocker", "message"),
    [
        ("busy", "Wait for setup to finish, then try again."),
        ("dialog", "Finish the open setup dialog before reviewing your sign-in choices."),
        ("safe", "Sign-in choices are unavailable in Safe Mode."),
    ],
)
def test_sign_in_button_explains_a_blocked_click_and_waits_for_retry(
    qtbot: Any, tmp_path: Path, blocker: str, message: str
) -> None:
    from PySide6.QtWidgets import QLabel

    from beatneat.ui.install_offers import InstallOffers

    status = QLabel()
    qtbot.addWidget(status)
    window = Mock(_safe_mode=False, status_label=status)
    offers = InstallOffers(window, tmp_path)
    with patch.object(sign_in_settings, "supported", return_value=True):
        button = offers.sign_in_button()
    assert button is not None
    qtbot.addWidget(button)
    runner = Mock(busy=blocker == "busy")
    offers._runner = runner
    offers._asking = blocker == "dialog"
    window._safe_mode = blocker == "safe"
    with patch.object(sign_in_settings, "read") as read:
        button.click()
        assert status.text() == message
        runner.start.assert_not_called()
        read.assert_not_called()
        runner.busy = offers._asking = window._safe_mode = False
        button.click()
        runner.start.assert_called_once()
        assert runner.start.call_args.args[0] == "sign-in-review"
        assert status.text() == "Checking your sign-in choices…"
        read.assert_not_called()


def test_native_review_can_cancel_and_rejects_stale_confirmation(
    qtbot: Any, tmp_path: Path
) -> None:
    app = _native(tmp_path)
    with patch.object(sign_in_settings, "native_app", return_value=app):
        first = sign_in_settings.read()
        dialog = SignInDialog(None, first)
        qtbot.addWidget(dialog)
        dialog.show()
        assert (
            not dialog.use.isChecked()
            and not dialog.icon.isVisible()
            and not dialog.server.isVisible()
        )
        dialog.use.click()
        assert dialog.choice() == Choice(True, True, False)
        dialog.server.click()
        chosen = dialog.choice()
        assert chosen == Choice(True, True, True)
        dialog.reject()
        assert not app.receipt.exists()
        sign_in_settings.apply(first, chosen)
        assert app.review().choice == chosen
        with pytest.raises(RuntimeError):
            sign_in_settings.apply(first, Choice())
        assert app.review().choice == chosen


def test_machine_setup_fixes_only_the_shared_server(qtbot: Any, tmp_path: Path) -> None:
    app = _native(tmp_path)
    _legacy(app, True)
    with patch.object(sign_in_settings, "native_app", return_value=app):
        status = sign_in_settings.read()
        dialog = SignInDialog(None, status)
        qtbot.addWidget(dialog)
        assert not dialog.use.isEnabled() and not dialog.server.isEnabled()
        assert dialog.server.isChecked() and dialog.icon.isEnabled()
        assert not dialog.port.isEnabled()
        dialog.icon.click()
        assert dialog.choice() == Choice(True, True, True, 18882)
        sign_in_settings.apply(status, dialog.choice())
        assert app.review().choice == dialog.choice()


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_guided_settings_only_change_the_reviewed_sign_in_choice(
    tmp_path: Path, platform: str
) -> None:
    session, _, manifest = _legacy_setup(tmp_path, platform)
    assert manifest.startup
    layout = session.layout
    from beatneat.installer import launcher

    (layout.bin / "launcher.py").write_bytes(Path(launcher.__file__).read_bytes())
    before = {Path(spec["path"]): Path(spec["path"]).read_bytes() for spec in manifest.shortcuts}

    def active() -> tuple[object, object]:
        return layout, layout.read_manifest()

    with (
        patch.object(sign_in_settings, "native_app", return_value=None),
        patch.object(sign_in_settings.guided_names, "active_installation", side_effect=active),
        patch.object(sign_in_settings.guided_names, "_session", return_value=session),
    ):
        original = sign_in_settings.read()
        assert original.choice == Choice(True, False, True, 18883)
        sign_in_settings.apply(original, Choice(True, True, True, 18991))
        changed = layout.read_manifest()
        assert changed and changed.startup and changed.startup_digest
        assert changed.path_entry == manifest.path_entry and changed.shortcuts == manifest.shortcuts
        assert changed.startup["arguments"][1:] == ["tray", "--start-server", "--port", "18991"]
        assert all(file.read_bytes() == contents for file, contents in before.items())
        assert sign_in_settings.read().choice == Choice(True, True, True, 18991)

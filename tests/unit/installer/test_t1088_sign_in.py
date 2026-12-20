"""Sign-in choices use one reviewed setup entry in a synthetic account."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.installer.test_guided_commands import _context

from beatneat.installer import flows
from beatneat.installer.options import AnswersError, InstallOptions, options_from_answers
from beatneat.installer.planner import shortcut_specs
from beatneat.installer.steps import StartupCreate, StartupRemove


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
@pytest.mark.parametrize(
    ("icon", "server", "mode"),
    [
        (False, False, ()),
        (False, True, ("server",)),
        (True, False, ("tray",)),
        (True, True, ("tray", "--start-server")),
    ],
)
def test_four_choices(
    tmp_path: Path, platform: str, icon: bool, server: bool, mode: tuple[str, ...]
) -> None:
    ctx = _context(tmp_path, platform)
    options = options_from_answers(
        {"show_icon_at_sign_in": icon, "start_server_at_sign_in": server, "server_port": 18883}
    )
    _, startup = shortcut_specs(ctx.env, ctx.layout, ctx.system, options, branded=True)
    if not mode:
        assert startup is None
        return
    assert startup
    assert startup.arguments == (str(ctx.layout.bin / "launcher.py"), *mode, "--port", "18883")
    create = StartupCreate("add", {"shortcuts": [startup.to_json()]})
    saved: dict[str, Any] = {}
    create.apply(ctx, saved)
    path = Path(startup.path)
    before = path.read_bytes()
    assert ctx.system.read_shortcut(path).arguments == startup.arguments
    remove = StartupRemove("remove", {"shortcuts": [startup.to_json()]})
    removed: dict[str, Any] = {}
    remove.apply(ctx, removed)
    assert not path.exists()
    remove.undo(ctx, removed)
    assert path.read_bytes() == before
    create.undo(ctx, saved)
    assert not path.exists()


def test_legacy_and_unattended_choices() -> None:
    defaults = InstallOptions()
    assert not defaults.use_server and not defaults.has_sign_in
    assert not options_from_answers({"use_server": True}).has_sign_in
    direct = options_from_answers({"start_server_at_sign_in": True})
    assert direct.use_server and not direct.show_icon_at_sign_in
    assert options_from_answers(direct.to_json()).to_json() == direct.to_json()
    assert not options_from_answers({"use_server": False}, base=direct).has_sign_in
    with pytest.raises(AnswersError):
        options_from_answers({"use_server": False, "show_icon_at_sign_in": True})
    with pytest.raises(AnswersError):
        options_from_answers({"show_icon_at_sign_in": 1})


def test_ask_only_after_person_opts_in() -> None:
    console = Mock()
    options = InstallOptions()
    flows.choose_sign_in(console, options, first=True)
    console.toggles.assert_not_called()
    options.use_server = True
    console.toggles.return_value = {"show_icon_at_sign_in": False, "start_server_at_sign_in": True}
    flows.choose_sign_in(console, options, first=True)
    assert [item.value for item in console.toggles.call_args.args[0]] == [True, False]
    flows.choose_sign_in(console, options, first=False)
    assert [item.value for item in console.toggles.call_args.args[0]] == [False, True]
    assert not options.show_icon_at_sign_in and options.start_server_at_sign_in


def test_sign_in_choices_stay_together_in_their_card(
    qtbot: Any, sandbox: Path, make_env: Any
) -> None:
    from PySide6.QtWidgets import QLabel
    from tests.unit.installer.test_installer_wizard import _draft

    from beatneat.installer.setup_qt import SERVER_DETAIL, InstallWizard

    wizard = InstallWizard(_draft(sandbox, make_env))
    qtbot.addWidget(wizard)
    wizard.resize(1250, 810)
    wizard._go(2)
    wizard.show()
    use = wizard._extras["use_server"]
    icon = wizard._extras["show_icon_at_sign_in"]
    direct = wizard._extras["start_server_at_sign_in"]
    use.click()
    qtbot.waitUntil(icon.isVisible)
    detail = next(label for label in wizard.findChildren(QLabel) if label.text() == SERVER_DETAIL)
    assert detail.height() <= detail.sizeHint().height() + 8
    assert icon.x() > use.x() and direct.x() == icon.x()
    assert icon.y() - (detail.y() + detail.height()) <= 16
    assert use.parentWidget().height() - (direct.y() + direct.height()) <= 24
    use.click()
    assert icon.isHidden() and direct.isHidden()


def test_guided_icon_choice_follows_explicit_opt_in(
    qtbot: Any, sandbox: Path, make_env: Any
) -> None:
    from tests.unit.installer.test_installer_wizard import _draft

    from beatneat.installer.setup_qt import InstallWizard

    wizard = InstallWizard(_draft(sandbox, make_env))
    qtbot.addWidget(wizard)
    use = wizard._extras["use_server"]
    icon = wizard._extras["show_icon_at_sign_in"]
    direct = wizard._extras["start_server_at_sign_in"]
    assert not use.isChecked()
    assert icon.isHidden() and direct.isHidden()
    use.click()
    assert not icon.isHidden() and not direct.isHidden()
    assert icon.isChecked() and not direct.isChecked()
    direct.click()
    icon.click()
    use.click()
    assert direct.isHidden()
    use.click()
    assert direct.isChecked() and not icon.isChecked()

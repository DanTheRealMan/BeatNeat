"""The desktop gives a way back even if the start-up window is disabled."""

from unittest.mock import Mock

import pytest
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox
from tests.unit.db.test_newer_library import NOTICE, stamp

from beatneat import cli
from beatneat.application.startup_progress import StartupStep
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database
from beatneat.db.interrupted_upgrade import InterruptedUpgradeError
from beatneat.platform_paths import AppPaths
from beatneat.ui import app


@pytest.mark.parametrize("mode", ["always", "never"])
def test_newer_library_offers_going_back_and_damage_keeps_its_own_message(
    qtbot, tmp_path, monkeypatch, mode
):
    paths = AppPaths.from_base(tmp_path)
    stamp(paths.database_path)
    shown = []
    links = []
    presenter = Mock(failed_step=StartupStep.DATABASE, dialog=None)
    presenter.view.mode = mode
    presenter.failure.side_effect = lambda text, **kw: shown.append(text) or False
    store = Mock(report_path=tmp_path / "absent")
    monkeypatch.setattr(app, "_show_startup_error", lambda step, text: shown.append(text))
    monkeypatch.setattr(app, "diagnostic_event", lambda *_args, **_kw: None)
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: links.append(url.toString()) or True
    )

    def pick_guide(dialog):
        presenter.handoff.assert_called_once()
        shown.append(dialog.text())
        button = next(button for button in dialog.buttons() if button.text() == "Going back")
        button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", pick_guide)

    def try_start():
        with pytest.raises(Exception) as failure:
            create_database(paths.database_path)
        assert not app._handle_startup_failure(
            presenter, store, paths, failure.value, safe_mode=False
        )

    try_start()
    assert shown == [NOTICE]
    assert len(links) == 1 and links[0].endswith("/docs/beatneat-upgrade.md#going-back")
    store.record_exception.assert_not_called()
    paths.database_path.write_bytes(b"damaged database")
    try_start()
    assert len(links) == 1
    assert shown[-1] == "Check the log for details and retry when the problem has been resolved."
    store.record_exception.assert_called_once()


def test_an_unfinished_update_that_is_in_doubt_names_the_backup(tmp_path, monkeypatch, capsys):
    backup = tmp_path / "inventory-before-upgrade-1.sqlite3"
    refused = InterruptedUpgradeError(backup)
    presenter = Mock(failed_step=StartupStep.MIGRATIONS)
    presenter.failure.return_value = False
    store = Mock(report_path=tmp_path / "absent")
    monkeypatch.setattr(app, "diagnostic_event", lambda *_args, **_kw: None)
    paths = AppPaths.from_base(tmp_path)
    assert not app._handle_startup_failure(presenter, store, paths, refused, safe_mode=False)
    assert presenter.failure.call_args.args == (str(refused),)
    store.record_exception.assert_called_once()

    def refuse(*_args, **_kw):
        raise refused

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setattr(AutomationService, "open", refuse)
    assert cli.main(["automation", "status"]) == 2
    assert f"Go back with the backup from before the update: {backup}" in capsys.readouterr().err

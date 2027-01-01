"""First-start and Settings offers use fake launchers, workers and buttons only."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.ui.install_offers import InstallOffers


def _desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    backend = Mock()
    backend.guided_rename_pending.return_value = True
    monkeypatch.setitem(sys.modules, "beatneat.installer.guided_names", backend)
    runner = Mock(busy=False)
    monkeypatch.setitem(sys.modules, "beatneat.ui.service_task", Mock(TaskRunner=lambda _: runner))
    box = Mock()
    # The shared notice helper binds the box at import time, and its own box is one of them.
    monkeypatch.setattr("beatneat.ui.notices.QMessageBox", box)
    monkeypatch.setattr("beatneat.ui.notices.ClosingBox", box)
    dialog = box.return_value
    apply, later = Mock(), Mock()
    dialog.addButton.side_effect = lambda _text, role: (
        apply if role == box.ButtonRole.AcceptRole else later
    )
    dialog.clickedButton.return_value = later
    button = Mock()
    monkeypatch.setitem(
        sys.modules,
        "PySide6.QtWidgets",
        Mock(
            QMessageBox=box,
            QPushButton=lambda _: button,
            QApplication=Mock(activeModalWidget=Mock(return_value=None)),
        ),
    )
    window = Mock(_safe_mode=False)
    return SimpleNamespace(
        window=window,
        offers=InstallOffers(window, tmp_path),
        backend=backend,
        runner=runner,
        button=button,
        dialog=dialog,
        apply=apply,
        later=later,
    )


def test_later_is_default_and_escape_then_settings_still_offers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    app.offers.on_startup()
    app.dialog.exec.assert_called_once()
    app.dialog.setDefaultButton.assert_called_once_with(app.later)
    app.dialog.setEscapeButton.assert_called_once_with(app.later)
    assert "Give the shortcuts and the command the new name" in app.dialog.setText.call_args.args[0]
    details = app.dialog.setInformativeText.call_args.args[0]
    for word in ("beatneat", "mp3-cleaner", "sign-in", "Settings"):
        assert word in details
    next_start = InstallOffers(app.window, tmp_path)
    next_start.on_startup()
    app.dialog.exec.assert_called_once()
    assert next_start.settings_button() is app.button
    app.button.clicked.connect.call_args.args[0]()
    assert app.dialog.exec.call_count == 2
    app.runner.start.assert_not_called()
    app.backend.rename_guided_entries.assert_not_called()


def test_only_explicit_consent_queues_work_and_prevents_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    assert app.offers.settings_button() is app.button
    app.dialog.clickedButton.return_value = app.apply
    app.offers.on_startup()
    app.runner.start.assert_called_once()
    app.backend.rename_guided_entries.assert_not_called()
    app.button.setEnabled.assert_called_with(False)
    app.runner.busy = True
    assert app.offers.busy
    app.button.clicked.connect.call_args.args[0]()
    app.dialog.exec.assert_called_once()
    app.runner.start.call_args.args[1](Mock())
    app.backend.rename_guided_entries.assert_called_once_with()
    app.runner.busy = False
    app.runner.succeeded.connect.call_args.args[0]("rename", None)
    app.button.hide.assert_called_once()


def test_worker_failure_leaves_settings_available_for_an_explicit_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", Mock())
    monkeypatch.setitem(
        sys.modules, "beatneat.ui.window_text", Mock(safe_status_error=lambda message: message)
    )
    assert app.offers.settings_button() is app.button
    app.dialog.clickedButton.return_value = app.apply
    app.button.clicked.connect.call_args.args[0]()
    app.runner.failed.connect.call_args.args[0]("rename", "Changed shortcut")
    app.button.setEnabled.assert_called_with(True)
    assert "Changed shortcut" in app.dialog.setInformativeText.call_args.args[0]
    app.offers.on_startup()
    app.runner.start.assert_called_once()
    app.button.clicked.connect.call_args.args[0]()
    assert app.runner.start.call_count == 2


def test_changed_installation_during_prompt_prevents_worker_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    app.dialog.clickedButton.return_value = app.apply
    app.backend.guided_rename_pending.side_effect = [True, False]
    app.offers.on_startup()
    app.dialog.exec.assert_called_once()
    app.runner.start.assert_not_called()
    app.window.status_label.setText.assert_called_once_with(
        "BeatNeat found no shortcuts or command to rename."
    )


def test_no_offer_or_state_outside_updated_guided_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    app.backend.guided_rename_pending.return_value = False
    app.offers.on_startup()
    assert app.offers.settings_button() is None
    app.backend.guided_rename_pending.side_effect = OSError("unavailable")
    app.offers.on_startup()
    assert app.offers.settings_button() is None
    app.backend.guided_rename_pending.reset_mock(side_effect=True)
    app.window._safe_mode = True
    app.offers.on_startup()
    assert app.offers.settings_button() is None
    app.window._safe_mode = False
    assert InstallOffers(app.window, None).settings_button() is None
    app.backend.guided_rename_pending.assert_not_called()
    app.dialog.exec.assert_not_called()
    app.runner.start.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_preexisting_marker_is_never_replaced_and_settings_rechecks_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    marker = tmp_path / "beatneat-guided-names-offered"
    marker.write_bytes(b"unrelated file")
    app.offers.on_startup()
    assert app.offers.settings_button() is app.button
    app.backend.guided_rename_pending.return_value = False
    app.button.clicked.connect.call_args.args[0]()
    app.dialog.exec.assert_not_called()
    app.runner.start.assert_not_called()
    assert marker.read_bytes() == b"unrelated file"
    app.button.hide.assert_called_once_with()
    app.window.status_label.setText.assert_called_once_with(
        "BeatNeat found no shortcuts or command to rename."
    )


def test_a_click_while_the_names_are_being_changed_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    assert app.offers.settings_button() is app.button
    app.dialog.clickedButton.return_value = app.apply
    app.offers.on_startup()
    app.runner.busy = True
    app.window.status_label.setText.reset_mock()
    app.button.clicked.connect.call_args.args[0]()
    app.dialog.exec.assert_called_once()
    app.runner.start.assert_called_once()
    app.window.status_label.setText.assert_called_once_with(
        "The shortcuts and the command are being renamed."
    )


def test_hidden_or_busy_desktop_does_not_consume_the_offer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    qt = Mock()
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", qt)
    app.window.isVisible.return_value = False
    app.offers.on_startup()
    app.window.isVisible.return_value = True
    modal = sys.modules["PySide6.QtWidgets"].QApplication.activeModalWidget
    modal.return_value = object()
    app.offers.on_startup()
    app.dialog.exec.assert_not_called()
    assert not list(tmp_path.iterdir())
    qt.QTimer.singleShot.assert_called_once()
    modal.return_value = None
    qt.QTimer.singleShot.call_args.args[-1]()
    app.dialog.exec.assert_called_once()


def test_native_sign_in_recovery_only_on_frozen_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _desktop(tmp_path, monkeypatch)
    native = Mock()
    monkeypatch.setitem(sys.modules, "beatneat.ui.native_setup", native)
    monkeypatch.setattr(sys, "frozen", True)
    monkeypatch.setattr(sys, "platform", "linux")
    app.offers.on_startup()
    native.offer_sign_in_recovery.assert_not_called()
    monkeypatch.setattr(sys, "platform", "win32")
    app.offers.on_startup()
    native.offer_sign_in_recovery.assert_called_once_with(app.window)
    assert app.offers.settings_button() is None
    app.backend.guided_rename_pending.assert_not_called()
    assert not list(tmp_path.iterdir())


def _command_desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    from beatneat import platform_paths
    from beatneat.installer import system

    app = _desktop(tmp_path, monkeypatch)
    app.window.isVisible.return_value = True
    monkeypatch.setattr(platform_paths, "has_admitted_paths", lambda: True)
    monkeypatch.setattr(platform_paths, "platform_data_dir", lambda: tmp_path)
    app.apps = Mock()
    app.make_apps = Mock(return_value=app.apps)
    monkeypatch.setattr(system, "apps_on_this_computer", app.make_apps)
    app.review = Mock()
    monkeypatch.setitem(
        sys.modules, "beatneat.ui.earlier_commands", Mock(EarlierCommands=app.review)
    )
    return app


@pytest.mark.parametrize(
    ("names", "headline"),
    [
        (["claude_app"], "One AI app still starts the old command."),
        (["claude_app", "codex"], "Two AI apps still start the old command."),
        (["claude_app", "codex", "claude_code"], "3 AI apps still start the old command."),
    ],
)
def test_command_offer_counts_apps_only_once_and_opens_the_existing_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str], headline: str
) -> None:
    app = _command_desktop(tmp_path, monkeypatch)
    earlier = dict.fromkeys(names)
    app.apps.look_for_review.return_value = ({}, earlier)
    app.dialog.clickedButton.return_value = app.apply
    app.offers.check_earlier_commands()
    app.make_apps.assert_not_called()
    phase, work = app.runner.start.call_args.args
    result = work(None)
    app.apps.look_for_review.assert_called_once_with()
    app.dialog.exec.assert_not_called()
    app.offers._done(phase, result)
    app.dialog.setText.assert_called_once_with(headline)
    app.dialog.setDefaultButton.assert_called_once_with(app.later)
    app.dialog.setEscapeButton.assert_called_once_with(app.later)
    app.review.assert_called_once_with(app.make_apps, earlier, app.window)
    app.review.return_value.open.assert_called_once_with()
    app.apps.renew_command.assert_not_called()
    (marker,) = tmp_path.iterdir()
    assert marker.read_bytes() == b""
    InstallOffers(app.window, tmp_path).check_earlier_commands()
    app.runner.start.assert_called_once()


@pytest.mark.parametrize("scenario", ["none", "later", "closed", "failed", "safe", "hidden"])
def test_command_offer_never_writes_an_ai_app_or_exposes_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    app = _command_desktop(tmp_path, monkeypatch)
    app.window._safe_mode = scenario == "safe"
    app.window.isVisible.return_value = scenario != "hidden"
    app.offers.check_earlier_commands()
    if scenario in {"hidden", "safe"}:
        app.runner.start.assert_not_called()
    else:
        phase, work = app.runner.start.call_args.args
        if scenario == "failed":
            app.offers._failed(phase, "private input")
        else:
            app.apps.look_for_review.return_value = (
                {},
                {} if scenario == "none" else {"codex": None},
            )
            app.window.isVisible.return_value = scenario != "closed"
            app.offers._done(phase, work(None))
    assert app.dialog.exec.call_count == (1 if scenario == "later" else 0)
    assert bool(list(tmp_path.iterdir())) == (scenario in {"none", "later"})
    app.review.assert_not_called()
    app.apps.renew_command.assert_not_called()

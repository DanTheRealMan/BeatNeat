"""Private desktop navigation uses synthetic programs and isolated local channels."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from beatneat import __main__, tray_runtime
from beatneat.application import update_bootstrap


def test_backups_request_uses_desktop_startup_checks_before_navigation(monkeypatch):
    allowed = Mock(return_value=False)
    monkeypatch.setattr(__main__, "startup_allowed", allowed)
    monkeypatch.setattr(
        __main__.InstallationGuard, "capture", lambda *a, **kw: pytest.fail("opened")
    )
    assert __main__.main(["--open-page", "backups"]) == 1
    allowed.assert_called_once_with(desktop=True)


@pytest.mark.parametrize("frozen", [True, False])
def test_backups_only_starts_the_windowed_desktop_with_fixed_arguments(tmp_path, frozen):
    desktop = tmp_path / ("BeatNeat Desktop.exe" if frozen else "pythonw.exe")
    desktop.touch()
    executable = tmp_path / ("beatneat.exe" if frozen else "python.exe")
    command = tray_runtime.program_command(
        "backups", 19452, executable=executable, frozen=frozen, windows=True
    )
    prefix = (str(desktop),) if frozen else (str(desktop), "-P", "-m", "beatneat")
    assert command == (*prefix, "--open-page", "backups")
    with pytest.raises(ValueError):
        tray_runtime.program_command(
            "backups --output x", 19452, executable=executable, frozen=frozen, windows=True
        )


@pytest.mark.parametrize(
    "arguments",
    [
        ["--open-page"],
        ["--open-page=backups"],
        ["--open-page", "database-backup"],
        ["--open-page", "../backups"],
        ["--open-page", "backups", "extra"],
        ["--open-page", "backups", "--safe-mode"],
        ["--safe-mode", "--open-page", "backups"],
        ["--open-page", "backups", "--open-page", "backups"],
        ["--open-page", "backups", "database-backup", "--output", "unused"],
    ],
)
def test_invalid_page_never_reaches_desktop_bootstrap(monkeypatch, arguments):
    monkeypatch.setattr(update_bootstrap, "reader_for_launch", lambda *_: pytest.fail("bootstrap"))
    assert __main__.main(arguments) == 2


@pytest.fixture
def private_session(monkeypatch):
    name = uuid4().hex
    monkeypatch.setattr(tray_runtime, "_session", lambda: name)
    monkeypatch.setattr(update_bootstrap, "reader_for_launch", lambda *_: pytest.fail("bootstrap"))


def test_closed_desktop_uses_normal_startup_and_only_queues_navigation(
    monkeypatch, private_session
):
    from beatneat import cli, desktop_pages

    started = []
    called = Mock()
    monkeypatch.setattr(
        update_bootstrap, "reader_for_launch", lambda args: nullcontext(started.append(tuple(args)))
    )
    monkeypatch.setattr(update_bootstrap, "prepare_launch", lambda _: (True, None))
    monkeypatch.setattr(update_bootstrap, "start_desktop_sqlite_prewarm", lambda _: None)

    def run(arguments):
        assert tuple(arguments) == ()
        with desktop_pages.receive(called):
            called.assert_called_once_with()
        return 0

    monkeypatch.setattr(cli, "main", run)
    assert __main__.main(["--open-page", "backups"]) == 0
    assert started == [()]


@pytest.mark.allow_unix_ipc
def test_existing_desktop_receives_requests_even_before_its_window_is_ready(private_session):
    from beatneat import __version__, desktop_pages
    from beatneat.installation_guard import InstallationGuard

    guard = InstallationGuard.capture(Path(__main__.__file__).parent, version=__version__)
    called = Mock()
    with desktop_pages.listen(guard, backups=False) as start:
        assert start
        assert __main__.main(["--open-page", "backups"]) == 0
        called.assert_not_called()
        with desktop_pages.receive(called):
            called.assert_called_once_with()
            assert __main__.main(["--open-page", "backups"]) == 0
            assert called.call_count == 2


def test_unverified_or_busy_existing_desktop_never_opens_another(monkeypatch, private_session):
    from beatneat import desktop_pages

    monkeypatch.setattr(desktop_pages, "Channel", Mock(side_effect=OSError))
    monkeypatch.setattr(desktop_pages, "exchange", Mock(side_effect=PermissionError))
    assert __main__.main(["--open-page", "backups"]) == 1


def test_missing_installation_identity_disables_forwarding_only(monkeypatch, private_session):
    from beatneat import desktop_pages
    from beatneat.installation_guard import InstallationGuard

    disabled = InstallationGuard.capture(None, version="1.0")
    channel = Mock(side_effect=AssertionError("anonymous listener"))
    monkeypatch.setattr(desktop_pages, "Channel", channel)
    with desktop_pages.listen(disabled, backups=False) as start:
        assert start and not desktop_pages.listening()
    with pytest.raises(OSError), desktop_pages.listen(disabled, backups=True):
        pytest.fail("unverified desktop")


def test_listener_rejects_bad_messages_and_a_changed_installation(monkeypatch, private_session):
    from beatneat import desktop_pages
    from beatneat.installation_guard import InstallationChangedError

    monkeypatch.setattr(tray_runtime, "installation_id", lambda _: "a" * 64)
    guard, called = Mock(), Mock()
    channel = Mock(return_value=nullcontext())
    monkeypatch.setattr(desktop_pages, "Channel", channel)
    with desktop_pages.listen(guard, backups=False), desktop_pages.receive(called):
        handler = channel.call_args.args[1]
        for message in (b"../backups", b"backups\0", b"backup", b"backups --output x"):
            with pytest.raises(ValueError):
                handler(Mock(), message)
        guard.check_entrypoint.side_effect = InstallationChangedError()
        with pytest.raises(ValueError):
            handler(Mock(), b"backups")
    called.assert_not_called()

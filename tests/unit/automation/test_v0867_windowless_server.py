"""Exercise both Uvicorn configurations without a database, credentials, sockets or a server."""

from __future__ import annotations

import sys
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import uvicorn
from uvicorn.config import LOGGING_CONFIG
from uvicorn.logging import DefaultFormatter

from beatneat import cli
from beatneat.application import update_bootstrap
from beatneat.automation import access, api, server_restart
from beatneat.automation.browser_review.listener import BoundListener, review_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


class _Configured(Exception):
    """Stop before constructing a server or altering the test runner's logging."""


def _api_config(tmp_path, patch):
    service = Mock()
    service._settings.return_value = SimpleNamespace(browser_review_mode="off")
    patch.setattr(AppPaths, "from_platform", lambda: AppPaths.from_base(tmp_path))
    patch.setattr(update_bootstrap, "check_replacement_startup", Mock())
    patch.setattr(AutomationService, "open", Mock(return_value=service))
    for name in (
        "_apply_startup_restore",
        "_start_writer_lease",
        "_start_recovery_count",
        "_start_playlist_checks",
        "_print_publication",
        "shutdown_worker_pool",
    ):
        patch.setattr(cli, name, Mock())
    patch.setattr(access, "resolve_api_tokens", lambda *a, **kw: SimpleNamespace(warnings=()))
    patch.setattr(access, "publish_api_access", Mock())
    patch.setattr(api, "create_api_app", Mock())
    patch.setattr(server_restart, "describe_process", Mock())
    cli._run_automation(
        SimpleNamespace(automation_command="api", host="127.0.0.1", port=0, token=None)
    )


@pytest.mark.parametrize("review", [False, True], ids=["api", "browser-review"])
@pytest.mark.parametrize("missing", ["both", "stdout", "stderr", "neither"])
def test_automation_configs_without_a_console(tmp_path, monkeypatch, review, missing):
    def configure(config):
        if config.log_config is LOGGING_CONFIG:
            # Use the real formatter, including its probe of sys.stdout.isatty().
            DefaultFormatter()
        raise _Configured(config)

    out = None if missing in {"both", "stdout"} else StringIO()
    err = None if missing in {"both", "stderr"} else StringIO()
    with monkeypatch.context() as patch:
        patch.setattr(uvicorn.Config, "configure_logging", configure)
        patch.setattr(sys, "stdout", out)
        patch.setattr(sys, "stderr", err)
        with pytest.raises(_Configured) as checked:
            if review:
                review_server(Mock(), BoundListener((), ()))
            else:
                _api_config(tmp_path, patch)
        assert sys.stdout is out and sys.stderr is err
    config = checked.value.args[0]
    assert config.log_config is (LOGGING_CONFIG if missing == "neither" else None)
    if review:
        assert not config.access_log and not config.proxy_headers
    else:
        assert config.timeout_graceful_shutdown == cli.API_SHUTDOWN_GRACE_SECONDS

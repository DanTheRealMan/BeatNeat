"""The AcoustID link approval uses the same process across calls and exposes no key."""

import asyncio
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback  # ASGI and MCP only, no provider network.

_TOKEN = "synthetic-automation-token"
_LINK_ID = "f" * 32
_ACCIDENTAL_INPUT = "synthetic-key-entered-by-mistake"
_PENDING = {
    "status": "pending",
    "link_id": _LINK_ID,
    "url": "https://acoustid.org/link?code=UNIT-TEST",
    "code": "UNIT-TEST",
    "expires_at": "2030-01-01T12:00:00+00:00",
    "seconds_left": 90,
    "poll_after": 0.0,
    "message": "Waiting for approval.",
}
_APPROVED = {"status": "approved", "message": "AcoustID is connected."}
_CANCELLED = {"status": "cancelled", "message": "AcoustID linking was cancelled."}


class FakeLinks:
    def __init__(self):
        self.called = []
        self.closed = False
        self.store_allowed = None
        self.before_store = lambda: None

    def start(self, settings, *, is_cancelled=None):
        assert settings.online_lookup_enabled
        self.called.append("start")
        return _PENDING

    def poll(self, link_id, settings, *, allow_store=None):
        assert settings.online_lookup_enabled
        assert link_id == _LINK_ID
        self.called.append("poll")
        self.before_store()
        self.store_allowed = allow_store is not None and allow_store()
        return _APPROVED if self.store_allowed else {"status": "failed"}

    def cancel(self, link_id):
        assert link_id == _LINK_ID
        self.called.append("cancel")
        return _CANCELLED

    def close(self):
        self.closed = True


@pytest.fixture
def link_service(tmp_path, monkeypatch):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    with closing(AutomationService.open(paths)) as service:
        service.update_settings({"online_lookup_enabled": True})
        links = FakeLinks()
        monkeypatch.setattr(service, "_acoustid_link", links, raising=False)
        yield service, links


def test_acoustid_link_http_mcp_and_generic_dispatch_match(link_service):
    service, links = link_service
    prefix = "/v1/settings/acoustid/link"
    headers = {"Authorization": f"Bearer {_TOKEN}"}
    with TestClient(create_api_app(service, api_token=_TOKEN)) as client:
        assert client.post(f"{prefix}/start").status_code == 401
        assert not links.called
        bad = client.post(f"{prefix}/poll", headers=headers, json={"link_id": _ACCIDENTAL_INPUT})
        assert bad.status_code == 422 and _ACCIDENTAL_INPUT not in bad.text
        bad = client.post(
            "/v1/operations/settings.acoustid.link.start",
            headers=headers,
            json={"arguments": {"key": _ACCIDENTAL_INPUT}},
        )
        assert bad.status_code == 400 and _ACCIDENTAL_INPUT not in bad.text
        assert not links.called

        assert client.post(f"{prefix}/start", headers=headers).json() == _PENDING
        assert (
            client.post(f"{prefix}/poll", headers=headers, json={"link_id": _LINK_ID}).json()
            == _APPROVED
        )
        assert (
            client.post(f"{prefix}/cancel", headers=headers, json={"link_id": _LINK_ID}).json()
            == _CANCELLED
        )
        assert links.store_allowed is True

    async def mcp_result():
        async with Client(create_mcp_server(service)) as client:
            invalid = await client.call_tool(
                "settings_acoustid_link_poll", {"link_id": _ACCIDENTAL_INPUT}
            )
            assert invalid.is_error and _ACCIDENTAL_INPUT not in invalid.model_dump_json()
            started = await client.call_tool("settings_acoustid_link_start", {})
            assert started.structured_content == _PENDING
            checked = await client.call_tool("settings_acoustid_link_poll", {"link_id": _LINK_ID})
            assert checked.structured_content == _APPROVED
            cancelled = await client.call_tool(
                "settings_acoustid_link_cancel", {"link_id": _LINK_ID}
            )
            assert cancelled.structured_content == _CANCELLED

    service.update_ai_app_access(True)
    asyncio.run(mcp_result())
    assert service.invoke("settings.acoustid.link.start") == _PENDING
    assert service.invoke("settings.acoustid.link.poll", {"link_id": _LINK_ID}) == _APPROVED
    assert service.invoke("settings.acoustid.link.cancel", {"link_id": _LINK_ID}) == _CANCELLED
    assert links.called == ["start", "poll", "cancel"] * 3


def test_read_only_connected_apps_cannot_start_poll_or_cancel_approval(link_service):
    service, links = link_service
    service.update_ai_app_access(False)

    async def refused():
        async with Client(create_mcp_server(service)) as client:
            for step in ("start", "poll", "cancel"):
                arguments = {} if step == "start" else {"link_id": _LINK_ID}
                for tool, request in (
                    (f"settings_acoustid_link_{step}", arguments),
                    (
                        "operation_call",
                        {"operation": f"settings.acoustid.link.{step}", "arguments": arguments},
                    ),
                ):
                    result = await client.call_tool(tool, request)
                    assert result.is_error and "403" in result.content[0].text
                    assert not links.called

    asyncio.run(refused())


def test_acoustid_link_cli_stays_open_until_approval(link_service, monkeypatch, capsys):
    service, links = link_service
    monkeypatch.setattr(AutomationService, "open", classmethod(lambda *_args, **_kwargs: service))

    def unexpected_browser(_url):
        pytest.fail("--no-browser must leave opening the page to the user")

    monkeypatch.setattr("beatneat.cli_acoustid_link.webbrowser.open", unexpected_browser)
    assert main(["automation", "acoustid-link", "--no-browser"]) == 0

    captured = capsys.readouterr()
    assert _PENDING["url"] in captured.out
    assert _PENDING["code"] in captured.out
    assert _APPROVED["message"] in captured.out
    assert links.called == ["start", "poll"]
    assert links.closed


def test_terminal_shows_an_interrupted_poll_while_approval_stays_open(
    link_service, monkeypatch, capsys
):
    service, links = link_service
    retry = "AcoustID can't be reached right now. BeatNeat keeps trying until the link expires."
    responses = iter([{**_PENDING, "message": retry}, _APPROVED])
    monkeypatch.setattr(links, "poll", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr(AutomationService, "open", classmethod(lambda *_args, **_kwargs: service))
    assert main(["automation", "acoustid-link", "--no-browser"]) == 0
    assert retry in capsys.readouterr().out


def test_wrong_approval_address_never_reaches_a_terminal_or_browser(
    link_service, monkeypatch, capsys
):
    service, links = link_service
    monkeypatch.setattr(AutomationService, "open", classmethod(lambda *_args, **_kwargs: service))
    opened = []
    monkeypatch.setattr("beatneat.cli_acoustid_link.webbrowser.open", opened.append)
    monkeypatch.setitem(_PENDING, "url", "https://acoustid.org/link?code=OTHER")
    result = main(["automation", "acoustid-link"])
    captured = capsys.readouterr()
    assert opened == [] and "OTHER" not in captured.out + captured.err
    assert result == 2 and links.closed and links.called == ["start", "cancel"]


def test_acoustid_link_respects_privacy_and_the_current_writer(link_service):
    service, links = link_service
    service.derived_writes_gate = lambda: False
    refused = service.start_acoustid_link()
    assert refused["status"] == "failed" and "writing" in refused["message"]
    assert not links.called

    service.derived_writes_gate = lambda: True
    service.update_settings({"online_lookup_enabled": False})
    refused = service.start_acoustid_link()
    assert refused["status"] == "failed" and "Online identification" in refused["message"]
    assert not links.called


def test_acoustid_link_cancels_on_ctrl_c(link_service, monkeypatch, capsys):
    service, links = link_service
    monkeypatch.setattr(AutomationService, "open", classmethod(lambda *_args, **_kwargs: service))

    def interrupt(_delay):
        raise KeyboardInterrupt

    monkeypatch.setattr("beatneat.cli_acoustid_link.time.sleep", interrupt)
    assert main(["automation", "acoustid-link", "--no-browser"]) == 130
    assert "cancelled" in capsys.readouterr().err
    assert links.called == ["start", "cancel"] and links.closed


def test_acoustid_approval_revalidates_the_application_reference_before_storing(link_service):
    service, links = link_service
    service.start_acoustid_link()
    links.before_store = lambda: service.update_settings(
        {"acoustid_credential_ref": "keyring:tests/changed"}
    )
    assert service.poll_acoustid_link(_LINK_ID)["status"] == "failed"
    assert links.store_allowed is False


def test_acoustid_link_is_never_saved_as_an_operation_run(link_service):
    service, links = link_service
    with pytest.raises(ValueError, match="Call it directly") as error:
        service.submit_operation_run("settings.acoustid.link.poll", {"link_id": _ACCIDENTAL_INPUT})
    assert _ACCIDENTAL_INPUT not in str(error.value)
    assert not links.called

"""Review probe (0.8.65 genre explorer): what the retired ``analytics.genres.played_by_year``
answers on the terminal, the generic HTTP call, the old dedicated route and MCP.

The coordinator chose an explicit HTTP 410 and migration guidance for the dedicated route.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_genre_history_interfaces import (  # noqa: F401
    HEADERS,
    TOKEN,
    _mcp,
    seeded,
    service,
)

from beatneat import cli
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

RETIRED = "analytics.genres.played_by_year"


@pytest.mark.allow_loopback
def test_retired_operation_answers_plainly_on_every_interface(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers: dict[str, str] = {}
    with pytest.raises(Exception) as raised:
        service.invoke(RETIRED, {})
    answers["invoke"] = f"{type(raised.value).__name__}: {raised.value}"
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        generic = client.post(f"/v1/operations/{RETIRED}", json={}, headers=HEADERS)
        answers["generic"] = f"{generic.status_code} {generic.text[:300]}"
        old = client.post("/v1/analytics/genres/played-by-year", json={}, headers=HEADERS)
        answers["old_route"] = f"{old.status_code} {old.text}"
    try:
        result = _mcp(create_mcp_server(service), RETIRED.replace(".", "_"), {})
        answers["mcp"] = " ".join(getattr(item, "text", "") for item in result.content)
    except Exception as error:  # the MCP client raises for an unknown tool
        answers["mcp"] = f"{type(error).__name__}: {error}"[:300]
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    code = cli.main(["automation", "call", RETIRED])
    captured = capsys.readouterr()
    answers["cli"] = f"exit {code}: {captured.err.strip()}"
    print(json.dumps(answers, indent=1))
    # A plain answer everywhere: never a traceback, a 500 or a KeyError.
    assert "Traceback" not in answers["cli"] and code != 0
    assert not answers["generic"].startswith("500")
    assert "KeyError" not in answers["invoke"]
    assert old.status_code == 410
    assert not ({"years", "cells"} & old.json().keys())
    for answer in answers.values():
        assert "analytics.genres.owned_played" in answer
        assert "basis to played" in answer

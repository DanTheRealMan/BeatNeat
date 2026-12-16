"""0.7.70: the reviewer decision operations on every interface, against one real service.

The same synthetic UAT track is decided through the HTTP API, MCP and the generic call
(``beatneat automation call`` runs ``AutomationService.invoke``); each surface reaches the
shared service and refuses what the service refuses.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService

pytestmark = pytest.mark.allow_loopback

TOKEN = "reviewer-decisions-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
RELEASE = "87654321-4321-4321-8321-cba987654321"


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0770-interfaces")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _tool(server: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async def call() -> dict[str, Any]:
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
        assert not result.is_error, result
        structured = result.structured_content
        if isinstance(structured, dict) and "result" in structured and len(structured) == 1:
            return dict(structured["result"])
        if isinstance(structured, dict):
            return dict(structured)
        return dict(json.loads(result.content[0].text))

    return asyncio.run(call())


def test_every_interface_records_lists_reconciles_and_revokes(
    service: AutomationService, seeded: Any
) -> None:
    path = str(seeded.source_path)
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        kept = client.post(
            "/v1/review/keep", json={"path": path, "note": "Right."}, headers=HEADERS
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["decision"]["kind"] == "keep"
        assert kept.json()["review_effect"] == "review_closed"

        listed = _tool(server, "review_decisions_list", {"paths": [path]})
        assert [item["kind"] for item in listed["items"]] == ["keep"]
        keep_id = listed["items"][0]["id"]

        held = _tool(
            server, "review_decisions_record", {"path": path, "kind": "hold", "note": "Wait."}
        )
        assert held["decision"]["supersedes_id"] == keep_id

        candidate = client.post(
            "/v1/review/decisions/record",
            json={"path": path, "kind": "candidate", "release_id": RELEASE, "note": "Reviewed."},
            headers=HEADERS,
        )
        assert candidate.status_code == 200, candidate.text
        assert candidate.json()["materialized"]["action"] == "approved"

        reconciled = client.post(
            "/v1/review/decisions/reconcile", json={"paths": [path]}, headers=HEADERS
        )
        assert reconciled.json()["items"][0]["action"] == "already_approved"
        via_mcp = _tool(server, "review_decisions_reconcile", {})
        assert via_mcp["actions"] == {"already_approved": 1}

        resolved = client.post(
            "/v1/library/paths/resolve", json={"paths": [path]}, headers=HEADERS
        ).json()
        assert resolved["items"][0]["found"] is True and resolved["followed_count"] == 0
        assert _tool(server, "library_paths_resolve", {"paths": [path]})["count"] == 1

        queue = client.get("/v1/review", params={"undecided_only": True}, headers=HEADERS)
        assert queue.json()["items"] == []
        everything = _tool(server, "review_list", {})
        assert everything["items"][0]["reviewer_decision"]["kind"] == "candidate"

        candidate_id = candidate.json()["decision"]["id"]
        revoked = service.invoke(
            "review.decisions.revoke", {"decision_id": candidate_id, "reason": "Changed my mind."}
        )
        assert revoked["decision"]["status"] == "revoked"
        again = client.post(
            "/v1/review/decisions/revoke",
            json={"decision_id": candidate_id, "reason": "again"},
            headers=HEADERS,
        )
        assert again.status_code == 400 and "already revoked" in again.text

        statuses = service.invoke("review.decisions.list", {"statuses": ["superseded"]})
        assert sorted(item["kind"] for item in statuses["items"]) == ["hold", "keep"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"kind": "approve", "note": "x"}, 422),
        ({"kind": "keep", "note": ""}, 422),
        ({"kind": "keep", "note": "x", "candidate_id": "c"}, 422),
        ({"kind": "candidate", "note": "x"}, 400),
        (
            {"kind": "reject", "note": "x", "release_id": "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz"},
            400,
        ),
        ({"kind": "hold", "note": "x", "locks": ["title"]}, 400),
        ({"kind": "cover", "note": "x", "cover": {"provider_key": "deezer", "image_id": 3}}, 400),
        ({"kind": "values", "note": "x", "values": {"mood": "happy"}}, 400),
        ({"kind": "values", "note": "x", "values": {"date": "1999-13-45"}}, 400),
    ],
)
def test_refusals_on_the_http_route(
    service: AutomationService, seeded: Any, body: dict[str, Any], status: int
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/review/decisions/record",
            json={"path": str(seeded.source_path), **body},
            headers=HEADERS,
        )
    assert response.status_code == status, response.text
    assert service.list_reviewer_decisions()["total"] == 0


def test_an_unknown_path_is_refused_everywhere(service: AutomationService, tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.mp3")
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/review/keep", json={"path": missing, "note": "x"}, headers=HEADERS
        )
    assert response.status_code == 400 and "Unknown inventory path" in response.text
    with pytest.raises(ValueError, match="Unknown inventory path"):
        service.invoke("review.decisions.record", {"path": missing, "kind": "hold", "note": "x"})
    assert service.invoke("library.paths.resolve", {"paths": [missing]})["unknown_count"] == 1


def test_a_values_decision_is_recorded_and_approved_through_the_generic_call(
    service: AutomationService, seeded: Any
) -> None:
    result = service.invoke(
        "review.decisions.record",
        {
            "path": str(seeded.source_path),
            "kind": "values",
            "note": "The 1999 album.",
            "values": {"album": "Reviewed Album", "date": "1999"},
            "locks": ["title"],
            "release_id": RELEASE,
        },
    )
    approval = result["materialized"]["approval"]
    assert approval["provider"] == "manual-values"
    assert approval["values"]["album"] == "Reviewed Album"
    assert approval["values"]["title"] == "Synthetic Source"  # locked: the file's own title
    assert approval["release_context"]["provider_release_id"] == RELEASE
    assert result["decision"]["values"] == {"album": "Reviewed Album", "date": "1999"}
    assert result["decision"]["locks"] == ["title"]

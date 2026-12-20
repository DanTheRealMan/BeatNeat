"""v0.7.69: the interface fixes behind the parity tests (OPS-2, OPS-3, OPS-1 tools and routes).

* HTTP request fields a route ignored are refused with 422 instead (OPS-3).
* ``duplicates.groups.list`` takes ``member_limit``, ``sort_column`` and ``descending`` through
  the generic call and the MCP tool, as the HTTP route did (OPS-2).
* ``review.undo``, the bulk Apply preview and execute and ``review.bulk_undo`` have typed MCP tools
  and dedicated routes (OPS-1); every request is named after its operation in
  ``system.activity``.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService, _capability_effects

pytestmark = pytest.mark.allow_loopback

TOKEN = "surfaces-test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
SELECTIONS = [
    {"path": "C:/Music/a.mp3", "candidate_id": "c1"},
    {"path": "C:/Music/b.mp3", "candidate_id": "c2"},
]


def _service() -> Mock:
    service = Mock(spec=AutomationService)
    service.activity = ActivityRegistry(effects=_capability_effects())
    service.writer_readiness = None
    for name in (
        "invoke",
        "undo_review_apply",
        "undo_bulk_review_apply",
        "list_duplicates",
        "reject",
        "discover_artwork",
        "preview_full_auto",
        "execute_full_auto",
        "list_inventory",
        "capabilities",
        "add_root",
    ):
        getattr(service, name).return_value = {"ok": name}
    return service


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("/v1/review/reject", {"path": "C:/a.mp3", "candidate_id": "c", "lock_title": True}),
        ("/v1/review/approve", {"path": "C:/a.mp3", "candidate_id": "c", "reason": "why"}),
        ("/v1/artwork/discover", {"path": "C:/a.mp3", "candidate_id": "c", "image_id": 1}),
        (
            "/v1/artwork/embed/preview",
            {"path": "C:/a.mp3", "candidate_id": "c", "include_linked_discogs": True},
        ),
        ("/v1/library/full-auto/preview", {"paths": ["C:/a.mp3"], "confirmation_id": "x"}),
        ("/v1/library/delete/preview", {"paths": ["C:/a.mp3"], "successor_paths": {}}),
        ("/v1/plex/compare", {"paths": ["C:/a.mp3"], "confirmation_id": "x"}),
        ("/v1/plex/sync/preview", {"paths": ["C:/a.mp3"], "fields": ["title"]}),
        (
            "/v1/duplicates/recycle/preview",
            {"fingerprint_digest": "a" * 64, "path": "C:/a.mp3", "playlist_successor": "C:/b.mp3"},
        ),
        ("/v1/library/credits/repair/preview", {"paths": ["C:/a.mp3"], "confirmation_id": "x"}),
    ],
)
def test_a_field_a_route_would_ignore_is_refused(route: str, body: dict[str, Any]) -> None:
    service = _service()
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(route, json=body, headers=HEADERS)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_the_execute_routes_still_take_their_confirmation() -> None:
    service = _service()
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        rejected = client.post(
            "/v1/review/reject",
            json={"path": "C:/a.mp3", "candidate_id": "c", "reason": "wrong album"},
            headers=HEADERS,
        )
        executed = client.post(
            "/v1/library/full-auto/execute",
            json={"paths": ["C:/a.mp3"], "confirmation_id": "x"},
            headers=HEADERS,
        )
    assert rejected.status_code == 200 and executed.status_code == 200
    assert service.reject.call_args.kwargs.get("reason", None) == "wrong album" or (
        "wrong album" in service.reject.call_args.args
    )


def test_the_duplicates_list_takes_its_bounds_and_order_on_every_interface() -> None:
    service = AutomationService.__new__(AutomationService)
    service.writer_readiness = None
    calls: list[dict[str, Any]] = []
    service.list_duplicates = lambda **kwargs: calls.append(kwargs) or {}  # type: ignore[method-assign]
    AutomationService.invoke(
        service,
        "duplicates.groups.list",
        {"limit": 5, "member_limit": 4, "sort_column": 2, "descending": False},
    )
    assert calls == [
        {"limit": 5, "offset": 0, "member_limit": 4, "sort_column": 2, "descending": False}
    ]

    mock = _service()
    server = create_mcp_server(mock)

    async def exercise() -> None:
        async with Client(server) as client:
            await client.call_tool(
                "duplicates_list", {"limit": 3, "member_limit": 2, "sort_column": 1}
            )

    asyncio.run(exercise())
    assert mock.list_duplicates.call_args.kwargs == {
        "limit": 3,
        "offset": 0,
        "member_limit": 2,
        "sort_column": 1,
        "descending": True,
    }


def test_review_undo_bulk_apply_and_bulk_undo_have_tools_and_routes() -> None:
    service = _service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            await client.call_tool("review_undo", {"operation_id": "op-1"})
            await client.call_tool("review_bulk_undo", {"operation_id": "op-2"})
            await client.call_tool("review_apply_bulk_preview", {"selections": SELECTIONS})
            await client.call_tool(
                "review_apply_bulk_execute",
                {"selections": SELECTIONS, "confirmation_id": "plan-1"},
            )

    asyncio.run(exercise())
    # 0.8.61 (repair before Apply): Undo passes whether it also undoes the repairs.
    service.undo_review_apply.assert_called_with(
        "op-1", with_repairs=False, navidrome_write_now=False
    )
    service.undo_bulk_review_apply.assert_called_with(
        "op-2", with_repairs=False, navidrome_write_now=False
    )
    assert service.invoke.call_args_list[-2].args == (
        "review.apply.bulk_preview",
        {"selections": SELECTIONS},
    )
    assert service.invoke.call_args_list[-1].args == (
        "review.apply.bulk_execute",
        {"selections": SELECTIONS, "confirmation_id": "plan-1"},
    )

    http = _service()
    with TestClient(create_api_app(http, api_token=TOKEN)) as client:
        preview = client.post(
            "/v1/review/apply/bulk-preview", json={"selections": SELECTIONS}, headers=HEADERS
        )
        execute = client.post(
            "/v1/review/apply/bulk-execute",
            json={"selections": SELECTIONS, "confirmation_id": "plan-1"},
            headers=HEADERS,
        )
        undo = client.post("/v1/review/bulk-undo/op-3", headers=HEADERS)
        too_few = client.post(
            "/v1/review/apply/bulk-preview", json={"selections": SELECTIONS[:1]}, headers=HEADERS
        )
    assert (preview.status_code, execute.status_code, undo.status_code) == (200, 200, 200)
    assert too_few.status_code == 422
    assert http.invoke.call_args_list[0].args == (
        "review.apply.bulk_preview",
        {"selections": SELECTIONS},
    )
    assert http.invoke.call_args_list[1].args == (
        "review.apply.bulk_execute",
        {"selections": SELECTIONS, "confirmation_id": "plan-1"},
    )
    http.undo_bulk_review_apply.assert_called_with(
        "op-3", with_repairs=False, navidrome_write_now=False
    )


def test_every_request_is_named_after_its_operation_in_the_activity() -> None:
    service = _service()
    seen: list[str] = []
    registry = service.activity
    begin = registry.begin

    def recording(operation: str, **kwargs: Any) -> str:
        seen.append(operation)
        return begin(operation, **kwargs)

    registry.begin = recording  # type: ignore[method-assign]
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        client.get("/v1/library/inventory", headers=HEADERS)
        client.post("/v1/review/undo/op-1", headers=HEADERS)
        client.get("/v1/capabilities", headers=HEADERS)
    assert seen == ["library.inventory.list", "review.undo", "system.capabilities"]

    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            await client.call_tool("duplicates_list", {})
            await client.call_tool("library_add_root", {"path": "C:/Music"})

    seen.clear()
    asyncio.run(exercise())
    assert seen == ["duplicates.groups.list", "library.roots.add"]

"""0.7.82 part B: the Plex check and the planned batches on every interface.

The HTTP routes, the typed MCP tools and ``beatneat automation call`` reach the same service
operation with the same arguments; refusals are HTTP 400 / typed MCP errors; the operation runs
know how each new operation reports progress and stops; the capabilities document lists them.
Fakes and synthetic files only.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0782_plex_check import (  # noqa: F401
    _home_on_the_range,
    _World,
    world,
)

from beatneat.automation.api import create_api_app
from beatneat.automation.lanes import UNBOUNDED, scope_of
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs import _items_of, spec_of
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "plex-check-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
NEW_OPERATIONS = (
    "plex.check",
    "plex.check.resync.preview",
    "plex.check.resync.execute",
    "plex.check.folder",
    "plex.misfiled.audit",
    "library.duplicates.remove.batches.preview",
    "library.duplicates.remove.batches.execute",
    "library.full_auto.batches.preview",
    "library.full_auto.batches.execute",
    "library.recovery.restore.preview",
    "library.recovery.restore.execute",
)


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


def test_the_capabilities_list_the_new_operations_with_their_effects(
    world: _World,  # noqa: F811
) -> None:
    operations = {item["name"]: item for item in world.service.capabilities()["operations"]}
    for name in NEW_OPERATIONS:
        assert name in operations, name
    assert operations["plex.check"]["mutates_database"] is False
    assert operations["plex.check.resync.execute"]["mutates_media"] is False
    assert operations["plex.check.resync.execute"]["mutates_database"] is True
    for name in (
        "library.duplicates.remove.batches.execute",
        "library.full_auto.batches.execute",
        "library.recovery.restore.execute",
    ):
        assert operations[name]["mutates_media"] is True
        assert operations[name]["confirmation"] == "preview_id"


def test_the_plex_check_answers_alike_on_http_mcp_and_the_terminal(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = _home_on_the_range(world)
    files = [str(path) for path in sorted(folder.glob("*.mp3"))]
    arguments = {"paths": files, "verify_artwork": False}
    direct = world.service.invoke("plex.check", arguments)
    server = create_mcp_server(world.service)
    with TestClient(create_api_app(world.service, api_token=TOKEN)) as client:
        http = client.post("/v1/plex/check", json=arguments, headers=HEADERS)
        assert http.status_code == 200, http.text
        refused = client.post("/v1/plex/check/folder", json={"folders": []}, headers=HEADERS)
        assert refused.status_code == 422
        too_many = client.post(
            "/v1/plex/check/resync/execute",
            json={"paths": files, "confirmation_id": "not-the-preview"},
            headers=HEADERS,
        )
        assert too_many.status_code == 400 and "changed since the preview" in too_many.text
        diagnosis = client.post(
            "/v1/plex/check/folder", json={"folders": [str(folder)]}, headers=HEADERS
        )
        assert diagnosis.status_code == 200
        assert "scan_exact_folder" in diagnosis.json()["folders"][0]["suggestion_codes"]
    via_mcp = _tool(server, "plex_check", arguments)
    for result in (http.json(), via_mcp):
        assert result["counts"] == direct["counts"]
        assert [item["status"] for item in result["items"]] == [
            item["status"] for item in direct["items"]
        ]
    folder_tool = _tool(server, "plex_check_folder", {"folders": [str(folder)]})
    assert folder_tool["folders"][0]["evidence"]["plex_files_found"] == 0

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: world.service.paths))
    monkeypatch.setattr(
        AutomationService,
        "_configured_plex",
        lambda self, **_kwargs: world.service._configured_plex(),
    )
    assert (
        main(
            [
                "automation",
                "call",
                "plex.check",
                "--input",
                json.dumps(arguments),
            ]
        )
        == 0
    )
    cli = json.loads(capsys.readouterr().out)
    assert cli["counts"] == direct["counts"]


def test_the_misfile_audit_on_http_and_mcp(world: _World) -> None:  # noqa: F811
    _home_on_the_range(world)
    server = create_mcp_server(world.service)
    with TestClient(create_api_app(world.service, api_token=TOKEN)) as client:
        http = client.post(
            "/v1/plex/misfiled/audit", json={"artists": ["Michael Bolton"]}, headers=HEADERS
        )
        assert http.status_code == 200, http.text
        both = client.post(
            "/v1/plex/misfiled/audit",
            json={"artists": ["x"], "added_since": "2026-01-01"},
            headers=HEADERS,
        )
        assert both.status_code == 400 and "not both" in both.text
    assert http.json()["scope"] == "artists" and http.json()["misfiled_count"] == 0
    assert (
        _tool(server, "plex_misfiled_audit", {"artists": ["Michael Bolton"]})["counts"]
        == (http.json()["counts"])
    )


def test_the_planned_operations_reach_the_service_with_their_arguments(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def recorder(name: str) -> Any:
        def call(*args: Any, **kwargs: Any) -> dict[str, Any]:
            calls.append((name, args, kwargs))
            return {"recorded": name}

        return call

    for method in (
        "preview_duplicate_copies_batches",
        "execute_duplicate_copies_batches",
        "preview_full_auto_batches",
        "execute_full_auto_batches",
        "preview_recovery_restore",
        "execute_recovery_restore",
    ):
        monkeypatch.setattr(world.service, method, recorder(method))
    batches = [{"paths": ["C:/m/a.mp3", "C:/m/b.mp3"], "confirmation_id": "c0", "group_count": 1}]
    server = create_mcp_server(world.service)
    with TestClient(create_api_app(world.service, api_token=TOKEN)) as client:
        for route, body in (
            (
                "/v1/library/duplicates/remove/batches/preview",
                {"paths": ["C:/m/a.mp3", "C:/m/b.mp3"]},
            ),
            (
                "/v1/library/duplicates/remove/batches/execute",
                {"batches": batches, "confirmation_id": "plan"},
            ),
            (
                "/v1/library/full-auto/batches/preview",
                {"paths": ["C:/m/a.mp3"], "retry_refused": True},
            ),
            (
                "/v1/library/full-auto/batches/execute",
                {"batches": batches, "confirmation_id": "plan", "path_update_mode": "keep_current"},
            ),
            ("/v1/library/recovery/restore/preview", {"run_ids": ["a" * 32]}),
            (
                "/v1/library/recovery/restore/execute",
                {"operation_ids": ["b" * 32], "confirmation_id": "plan", "synchronize_plex": False},
            ),
        ):
            answer = client.post(route, json=body, headers=HEADERS)
            assert answer.status_code == 200, (route, answer.text)
    _tool(
        server,
        "library_full_auto_batches_execute",
        {"batches": batches, "confirmation_id": "plan"},
    )
    _tool(server, "library_recovery_restore_preview", {"operation_ids": ["c" * 32]})
    by_name = {name: (args, kwargs) for name, args, kwargs in calls}
    args, kwargs = by_name["execute_duplicate_copies_batches"]
    assert args[0][0]["paths"] == ["C:/m/a.mp3", "C:/m/b.mp3"]
    assert args[0][0]["group_count"] == 1  # the preview's other fields pass through
    assert kwargs["confirmation_id"] == "plan" and kwargs["synchronize_plex"] is True
    assert by_name["preview_full_auto_batches"][1]["retry_refused"] is True
    restore = [kwargs for name, _a, kwargs in calls if name == "execute_recovery_restore"]
    assert restore[0]["synchronize_plex"] is False
    assert restore[0]["operation_ids"] == ["b" * 32]
    previews = [kwargs for name, _a, kwargs in calls if name == "preview_recovery_restore"]
    assert previews[0]["run_ids"] == ["a" * 32] and previews[0]["synchronize_plex"] is None
    assert previews[1]["operation_ids"] == ["c" * 32]
    assert [name for name, _a, _k in calls].count("execute_full_auto_batches") == 2


def test_a_refused_planned_execute_is_a_typed_mcp_error(world: _World) -> None:  # noqa: F811
    server = create_mcp_server(world.service)

    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(
                "library_duplicates_remove_batches_execute",
                {
                    "batches": [{"paths": ["C:/m/a.mp3"], "confirmation_id": "x"}],
                    "confirmation_id": "y",
                },
            )

    refused = asyncio.run(call())
    assert refused.is_error
    text = "".join(getattr(item, "text", "") for item in refused.content)
    assert '"status": 400' in text and "changed since the plan" in text


def test_the_runs_know_how_the_new_operations_stop_and_what_their_items_are() -> None:
    batches = [
        {"paths": ["a", "b"], "confirmation_id": "x"},
        {"paths": ["c"], "confirmation_id": "y"},
    ]
    full_auto = spec_of("library.full_auto.batches.execute")
    assert full_auto.hooks == "full_auto" and full_auto.stop == "between_items"
    assert _items_of(full_auto, {"batches": batches}) == ["a", "b", "c"]
    duplicates = spec_of("library.duplicates.remove.batches.execute")
    assert duplicates.hooks == "duplicate_batches"
    assert duplicates.stop == "between_items"
    assert duplicates.resume == "all" and duplicates.resume_after_stop
    assert _items_of(duplicates, {"batches": batches}) == ["a", "b", "c"]
    restore = spec_of("library.recovery.restore.execute")
    assert restore.resume == "all_new_confirmation"
    assert restore.preview == "library.recovery.restore.preview"
    assert spec_of("plex.check").stop == "between_items"
    assert spec_of("plex.check.resync.execute").hooks == "plex_sync"


def test_a_bulk_restore_from_the_terminal(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    service, music = library
    tracks = [
        _track(music / "Unfiled" / f"Cli {index}.mp3", title=f"Cli {index}", number=None)
        for index in range(2)
    ]
    _scan(service, music)
    _network(monkeypatch)
    preview = service.preview_library_delete(tracks)
    deleted = service.execute_library_delete(tracks, confirmation_id=preview["confirmation_id"])
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    request = json.dumps({"run_ids": [deleted["run_id"]]})

    assert main(["automation", "call", "library.recovery.restore.preview", "--input", request]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["restorable_count"] == 2
    executed = json.dumps(
        {"run_ids": [deleted["run_id"]], "confirmation_id": plan["confirmation_id"]}
    )
    assert (
        main(["automation", "call", "library.recovery.restore.execute", "--input", executed]) == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["restored_count"] == 2 and all(path.is_file() for path in tracks)


def test_a_planned_executes_lane_scope_is_its_batches_files() -> None:
    batches = [{"paths": ["C:/m/a.mp3"], "confirmation_id": "x"}]
    scope = scope_of("library.full_auto.batches.execute", {"batches": batches})
    assert scope != UNBOUNDED and len(scope.paths) == 1
    # A restore by run or operation id names no file: it counts as every file.
    assert scope_of("library.recovery.restore.execute", {"run_ids": ["a" * 32]}) == UNBOUNDED

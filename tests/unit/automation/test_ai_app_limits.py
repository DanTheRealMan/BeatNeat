"""0.8.67: a connected AI app looks and prepares until the person lets it apply changes."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from mcp import Client
from sqlalchemy import select
from tests.unit.automation.test_v0769_interface_parity import DISPATCH

from beatneat.application.ai_app_access import (
    AI_APP_ACCESS_KEY,
    AiAppAccess,
    read_ai_app_access,
    save_ai_app_access,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import ai_app_limits
from beatneat.automation.ai_app_limits import (
    NOT_JUST_LOOKING,
    PREPARES,
    REFUSED_CODE,
    TAKES_BACK,
    THE_CHOICE,
    WRITES_WHERE_NAMED,
    allowed_while_off,
    refusal,
)
from beatneat.automation.interface_map import tool_operation
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService, capability_effects
from beatneat.db.models import AppSettingModel

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]
_CATALOG = {item.name: item for item in _CAPABILITIES}


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Any, AutomationService]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ai-apps")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        yield seeded, service


def _allow(service: AutomationService, may_apply: bool) -> None:
    with service.session_factory.begin() as session:
        save_ai_app_access(session, may_apply)


def _call(service: AutomationService, name: str, arguments: dict[str, Any]) -> Any:
    async def exercise() -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(exercise())


def _refused(service: AutomationService, name: str, arguments: dict[str, Any]) -> str:
    result = _call(service, name, arguments)
    assert result.is_error, name
    detail = json.loads(result.content[0].text.partition(": ")[2])
    assert (detail["status"], detail["error"]) == (403, REFUSED_CODE)
    return str(detail["message"])


# -- the closed list ------------------------------------------------------------------------------


def test_the_list_names_only_operations_that_prepare() -> None:
    effects = capability_effects()
    assert set(effects) >= PREPARES and {effects[name] for name in NOT_JUST_LOOKING} == {
        "read-only"
    }
    for name in PREPARES:
        item = _CATALOG[name]
        assert not item.mutates_media and not item.changes_system, name
        assert item.confirmation == "none", name
        assert not item.controls_server or name == "library.playlists.check.start", name
    allowed = allowed_while_off()
    for name, item in _CATALOG.items():
        if (
            item.mutates_media
            or item.changes_system
            or (item.confirmation != "none" and effects[name] != "read-only")
        ):
            assert name not in allowed, name
    for word in ("execute", "undo", "approve", "reject", "restore", "apply", "update", "set"):
        assert not [name for name in allowed if name.split(".")[-1] == word], word


def test_an_operation_that_writes_a_file_where_the_caller_says_is_not_just_looking() -> None:
    """A new export is found by its arguments, even though the catalog calls it read-only."""

    written = {
        name
        for name in allowed_while_off()
        if {"target", "destination", "output_path", "replace"} & set(DISPATCH[name].all)
    }
    # ``destination`` chooses between kinds here (the Recycle Bin, a server's picture).
    assert written - set(WRITES_WHERE_NAMED) == {
        "artwork.artist_images.preview",
        "maintenance.backups.preview",
        "maintenance.backups.preview_clear",
        "maintenance.interrupted_stage.preview",
    }
    assert set(WRITES_WHERE_NAMED) <= written


def test_drawing_a_cover_is_allowed_without_a_file() -> None:
    draw, named = "artwork.generated.render", {"title": "A", "output_path": "C:/a.png"}

    def refused(operation: str, arguments: object) -> bool:
        return refusal(operation, arguments, lambda _run: None) is not None

    assert not refused(draw, {"title": "A"}) and not refused(draw, None)
    assert refused(draw, named) and refused(draw, json.dumps(named))
    submit = "operations.runs.submit"
    assert not refused(submit, {"operation": draw, "arguments": {"title": "A"}})
    assert refused(submit, {"operation": draw, "arguments": named})
    assert refused(submit, {"operation": submit, "arguments": {"operation": draw}})
    assert refused(submit, None) and refused(submit, {"operation": ["library.scan"]})


def test_every_tool_belongs_to_an_operation_and_its_hint_agrees_with_the_limit() -> None:
    server: Any = create_mcp_server(Mock(spec=AutomationService))
    catalog = list(_CATALOG)
    tools = server._tool_manager.list_tools()
    assert len(tools) > 450
    for tool in tools:
        if tool.name == "operation_call":
            continue
        operation = tool_operation(tool.name, catalog)
        assert operation in _CATALOG, tool.name
        if tool.annotations.read_only_hint:
            assert operation in allowed_while_off(), tool.name
        elif operation in allowed_while_off():
            # Playing a song changes nothing in the library. Taking a permission back means less.
            assert operation in PREPARES | TAKES_BACK or operation.startswith("library.play"), (
                tool.name
            )


# -- what an app meets ----------------------------------------------------------------------------


# GitHub's hosted runner (2 physical cores, branch coverage) took 153 s, near the 180 s limit.
@pytest.mark.timeout(600)
def test_an_app_prepares_and_every_way_to_apply_is_refused(library: Any) -> None:
    seeded, service = library
    path, candidate = str(seeded.source_path), seeded.candidate_id
    before = seeded.source_path.read_bytes()
    service.approve(seeded.source_path, candidate)
    preview = _call(service, "review_apply_preview", {"path": path, "candidate_id": candidate})
    assert not preview.is_error
    apply = {
        "path": path,
        "candidate_id": candidate,
        "confirmation_id": preview.structured_content["confirmation_id"],
    }
    run = {"operation": "review.apply.execute", "arguments": apply}

    for name, arguments in (
        ("review_apply_execute", apply),
        ("operation_call", run),
        ("operations_runs_submit", run),
        ("operation_call", {"operation": "operations.runs.submit", "arguments": run}),
        # The SDK reads a text as JSON where it expects an object.
        (
            "operation_call",
            {"operation": "operations.runs.submit", "arguments": json.dumps(run)},
        ),
        ("operation_call", {"operation": "review.apply.execute ", "arguments": apply}),
        ("operation_call", {"operation": "library.full_auto.execute", "arguments": {}}),
        ("review_approve", {"path": path, "candidate_id": candidate}),
        ("review_unapprove", {"path": path}),
        ("review_approve_all", {}),
        ("settings_update", {"changes": {"preferred_genres": []}}),
        ("library_full_auto_execute", {"paths": [path], "confirmation_id": "x"}),
        ("library_add_root", {"path": str(seeded.media_directory)}),
        ("system_drain", {}),
        ("operation_call", {"operation": "library.export", "arguments": {"target": path}}),
        ("operation_call", {"operation": "no.such.operation", "arguments": {}}),
    ):
        message = _refused(service, name, arguments)
        assert "look at the library and prepare changes" in message
        assert "Let them apply changes too" in message
    assert seeded.source_path.read_bytes() == before
    assert service.list_operation_runs()["total"] == 0
    assert service.capabilities()["ai_apps"]["may_apply"] is False

    _allow(service, True)
    assert service.capabilities()["ai_apps"] == {"may_apply": True}
    applied = _call(service, "review_apply_execute", apply)
    assert not applied.is_error and seeded.source_path.read_bytes() != before
    _allow(service, False)
    _refused(service, "review_undo", {"operation_id": applied.structured_content["operation_id"]})


@pytest.mark.parametrize("may_apply", [True, False])
def test_no_connected_app_can_make_the_choice(library: Any, may_apply: bool) -> None:
    """Only BeatNeat's own window calls the operation; an app is refused in every state."""

    _seeded, service = library
    _allow(service, may_apply)
    ask = {"may_apply": True}
    run = {"operation": THE_CHOICE, "arguments": ask}
    for arguments in (
        run,
        {"operation": f"{THE_CHOICE} ", "arguments": ask},
        {"operation": "operations.runs.submit", "arguments": run},
    ):
        answer = _call(service, "operation_call", arguments)
        assert answer.is_error and REFUSED_CODE in answer.content[0].text
    typed = _call(service, "operations_runs_submit", run)
    assert typed.is_error and "Only the person can change" in typed.content[0].text
    assert service.ai_app_access() == AiAppAccess(may_apply, "chosen")

    assert service.invoke(THE_CHOICE, {"may_apply": not may_apply}) == {"may_apply": not may_apply}
    assert service.ai_app_access() == AiAppAccess(not may_apply, "chosen")
    for wrong in (None, "true", 1):
        with pytest.raises(ValueError, match="true or false"):
            service.invoke(THE_CHOICE, {"may_apply": wrong})


def test_no_setting_shows_or_changes_the_choice(library: Any) -> None:
    """Even an app that may apply can't see or set it through settings."""

    _seeded, service = library
    _allow(service, True)
    assert AI_APP_ACCESS_KEY not in json.dumps(service.get_settings())
    for changes in ({AI_APP_ACCESS_KEY: False}, {"ai_apps_may_apply": True}):
        with pytest.raises(ValueError, match="Unknown settings fields"):
            service.update_settings(changes)
    assert service.ai_app_access() == AiAppAccess(True, "chosen")


def test_an_app_controls_only_the_runs_it_started(library: Any) -> None:
    _seeded, service = library
    mine = _call(
        service,
        "operation_call",
        {
            "operation": "operations.runs.submit",
            "arguments": {"operation": "library.statistics.snapshots.take"},
        },
    ).structured_content
    assert service.get_operation_run(mine["run_id"])["transport"] == "mcp"
    theirs = service.submit_operation_run("library.statistics.snapshots.take", {}, transport="http")
    for tool in ("cancel", "pause", "stop", "resume"):
        message = _refused(service, f"operations_runs_{tool}", {"run_id": theirs["run_id"]})
        assert "only the runs they started" in message
        own = _call(service, f"operations_runs_{tool}", {"run_id": mine["run_id"]})
        assert not own.is_error or REFUSED_CODE not in own.content[0].text
    unknown = _call(service, "operations_runs_cancel", {"run_id": "0" * 32})
    assert unknown.is_error and REFUSED_CODE not in unknown.content[0].text


def test_a_waiting_run_of_an_app_does_not_start_after_the_permission_ends(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded, service = library
    _allow(service, True)
    started: list[str] = []
    runs = service.operation_runs
    monkeypatch.setattr(
        runs, "_invoke", lambda operation, *_args, **_options: started.append(operation) or {}
    )
    admit = runs._admit

    def after_the_choice(state: Any) -> bool:
        _allow(service, False)
        return bool(admit(state))

    monkeypatch.setattr(runs, "_admit", after_the_choice)
    arguments = {"operation_ids": ["1" * 32]}
    for transport, status in (("mcp", "refused"), ("http", "completed")):
        _allow(service, True)
        run = runs.submit("media_servers.refresh", arguments, transport=transport)
        runs.wait(run["run_id"], 10.0)
        deadline = time.monotonic() + 10
        while runs.document(run["run_id"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.02)
        document = runs.document(run["run_id"])
        assert document["status"] == status, document
        if status == "refused":
            assert "Let them apply changes too" in json.dumps(document["error"])
    assert started == ["media_servers.refresh"]


# -- the stored choice ----------------------------------------------------------------------------


def test_the_stored_choice_and_what_cannot_be_read(library: Any) -> None:
    _seeded, service = library
    assert service.ai_app_access() == AiAppAccess(False, "off")

    def store(value: str) -> AiAppAccess:
        with service.session_factory.begin() as session:
            save_ai_app_access(session, True)
            row = session.scalars(
                select(AppSettingModel).where(AppSettingModel.key == AI_APP_ACCESS_KEY)
            ).one()
            row.value = value
        return service.ai_app_access()

    broken_rows = ("", "[]", "true", "{", '{"may_apply": 1}', '{"may_apply": "yes"}')
    for broken in (*broken_rows, '{"state": "undecided"}'):
        assert store(broken).may_apply is False, broken
    with service.session_factory.begin() as session:
        save_ai_app_access(session, True, why="connected_before")
        assert read_ai_app_access(session) == AiAppAccess(True, "connected_before")
        assert save_ai_app_access(session, False) == AiAppAccess(False, "chosen")
    assert service.ai_app_access() == AiAppAccess(False, "chosen")


def test_a_call_marks_its_run_and_nothing_after_it(library: Any) -> None:
    _seeded, service = library
    _call(service, "operation_call", {"operation": "library.statistics.snapshots.list"})
    assert ai_app_limits.AI_APP_CALL.get() is False

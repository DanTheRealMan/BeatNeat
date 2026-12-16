"""0.8.37 (part LA): a confirmed "Clear interrupted-stage copies" action.

Startup recovery sets an interrupted operation's own incomplete copy aside in the backup folder's
``interrupted-stage`` folder and never deletes it; until 0.8.37 neither did anything else, so it
had to be removed by hand. Now ``maintenance.interrupted_stage.preview`` lists the folders (an
operation the journals still list as open or needing recovery keeps its copy) and
``maintenance.interrupted_stage.clear`` clears the unchanged preview, to the Recycle Bin by
default, on every interface. Synthetic fixtures and temporary folders only.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from mcp import Client
from tests.integration.test_v0751_interrupted_apply_recovery import (  # noqa: F401
    _interrupted,
    _portable_verified_delete,
)

from beatneat.application import backup_retention, interrupted_stage_cleanup
from beatneat.application.backup_retention import BackupRetentionError
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER
from beatneat.application.interrupted_stage_cleanup import (
    build_interrupted_stage_plan,
    clear_interrupted_stage,
)
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

pytestmark = pytest.mark.allow_loopback

_ORPHAN = "ab" * 16
_OPEN = "cd" * 16


@pytest.mark.parametrize("stop", [False, True])
def test_clear_run_continues_only_its_original_remaining_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: bool
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "backups"
    first = _folder(root, "11" * 16)
    second = _folder(root, "22" * 16)
    entered, release = threading.Event(), threading.Event()
    _no_recycle_bin(monkeypatch)
    recycle = backup_retention.send2trash

    def pause_after_first(path: str) -> None:
        recycle(path)
        if not entered.is_set():
            entered.set()
            assert release.wait(15)

    monkeypatch.setattr(backup_retention, "send2trash", pause_after_first)
    operation = "maintenance.interrupted_stage.clear"
    try:
        service.operation_runs.serve()
        service.update_settings({"backup_directory": str(root)})
        preview = service.preview_interrupted_stage_clear()
        run = service.submit_operation_run(
            operation,
            {
                "confirmation_id": preview["confirmation_id"],
                "operation_ids": [first.name, second.name],
            },
        )
        run_id = run["run_id"]
        assert run["controls"]["stops"] == "between_items"
        assert entered.wait(15)
        if stop:
            service.stop_operation_run(run_id)
        else:
            service.pause_operation_run(run_id)
        release.set()
        service.operation_runs.wait(run_id, 15)
        paused = service.get_operation_run(run_id)
        assert paused["status"] == "paused"
        assert paused["stop_reason"] == "paused"
        assert paused["progress"]["percent"] == 50.0
        assert paused["result"]["cleared"] == [first.name]
        assert second.exists()

        unrelated = _folder(root, "33" * 16)
        superset = service.preview_interrupted_stage_clear()
        with pytest.raises(ValueError, match="scope"):
            service.resume_operation_run(
                run_id,
                arguments={
                    "confirmation_id": superset["confirmation_id"],
                    "operation_ids": [second.name, unrelated.name],
                },
            )
        rest = service.preview_interrupted_stage_clear(operation_ids=[second.name])
        service.resume_operation_run(run_id, arguments={"confirmation_id": rest["confirmation_id"]})
        service.operation_runs.wait(run_id, 15)
        finished = service.get_operation_run(run_id)
        assert finished["status"] == "completed"
        assert finished["progress"]["percent"] == 100.0
        assert finished["result"]["cleared"] == [second.name]
        assert unrelated.exists()
    finally:
        release.set()
        service.close()


def _folder(root: Path, operation_id: str, size: int = 10) -> Path:
    folder = root / INTERRUPTED_STAGE_FOLDER / operation_id
    folder.mkdir(parents=True)
    (folder / "Artist - Title.stage.mp3").write_bytes(b"x" * size)
    return folder


def _no_recycle_bin(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The Recycle Bin of the test computer is never touched: a recorded move instead."""

    sent: list[str] = []

    def send(path: str) -> None:
        sent.append(Path(path).name)
        for item in sorted(Path(path).rglob("*"), reverse=True):
            item.unlink() if item.is_file() else item.rmdir()
        Path(path).rmdir()

    monkeypatch.setattr(backup_retention, "send2trash", send)
    return sent


def test_a_recovered_copy_and_an_orphan_are_cleared_an_open_one_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _interrupted(tmp_path, monkeypatch, stage="prefix")
    recover_file_transactions(case.store)  # sets the partial copy aside: RECOVERED_NOT_PROMOTED
    root = case.backup_root
    recovered = root / INTERRUPTED_STAGE_FOLDER / case.operation_id
    assert recovered.is_dir()
    _folder(root, _ORPHAN)  # its operation is in no journal
    _folder(root, _OPEN)
    session_factory = case.store._session_factory
    real_states = interrupted_stage_cleanup._journal_states

    def states(factory: Any, ids: list[str]) -> dict[str, str]:
        found = real_states(factory, ids)
        return {**found, _OPEN: "RECOVERY_REQUIRED"} if _OPEN in ids else found

    monkeypatch.setattr(interrupted_stage_cleanup, "_journal_states", states)
    sent = _no_recycle_bin(monkeypatch)

    plan = build_interrupted_stage_plan(root, session_factory)
    document = plan.document()

    by_id = {folder["operation_id"]: folder for folder in document["folders"]}
    assert by_id[case.operation_id]["protected"] is False
    assert by_id[case.operation_id]["copy_kind"] == "staged_copy"
    assert by_id[case.operation_id]["set_aside_at"]
    assert by_id[_ORPHAN]["protected"] is False
    assert by_id[_OPEN]["protected"] is True
    assert "recovery attention" in by_id[_OPEN]["protected_reason"]
    assert document["frees"]["folders"] == 2 and document["protected_count"] == 1
    assert document["destination"] == "recycle_bin"

    result = clear_interrupted_stage(plan)

    assert result["cleared_count"] == 2 and result["left_count"] == 0
    assert set(result["cleared"]) == {case.operation_id, _ORPHAN}
    assert len(sent) == 1  # one staged collection sent to the Recycle Bin together
    assert not recovered.exists() and not (root / INTERRUPTED_STAGE_FOLDER / _ORPHAN).exists()
    assert (root / INTERRUPTED_STAGE_FOLDER / _OPEN).is_dir()
    # The library file and its backup are untouched.
    assert case.source.read_bytes() == case.original


def test_a_folder_changed_after_the_preview_stops_the_clear(tmp_path: Path) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    root = tmp_path / "backups"
    folder = _folder(root, _ORPHAN)
    session_factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    plan = build_interrupted_stage_plan(root, session_factory)
    (folder / "Artist - Title.stage.mp3").write_bytes(b"y" * 12)

    with pytest.raises(BackupRetentionError) as refused:
        clear_interrupted_stage(plan)

    assert refused.value.reason == "plan_changed"
    assert folder.is_dir()
    assert build_interrupted_stage_plan(root, session_factory).document()["frees"]["files"] == 1


def test_interrupted_stage_refuses_permanent_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    root = tmp_path / "backups"
    folder = _folder(root, _ORPHAN)
    sent = _no_recycle_bin(monkeypatch)
    engine = create_database(tmp_path / "db.sqlite3")
    try:
        with pytest.raises(BackupRetentionError, match="Recycle Bin"):
            build_interrupted_stage_plan(
                root, create_session_factory(engine), destination="permanent"
            )
        assert folder.exists() and not sent
    finally:
        engine.dispose()


def test_the_service_previews_clears_and_records_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "backups"
    _folder(root, _ORPHAN, size=40)
    _no_recycle_bin(monkeypatch)
    try:
        with pytest.raises(BackupRetentionError) as unset:
            service.invoke("maintenance.interrupted_stage.preview", {})
        assert unset.value.reason == "no_backup_folder"
        service.update_settings({"backup_directory": str(root)})
        preview = service.invoke("maintenance.interrupted_stage.preview", {})
        with pytest.raises(BackupRetentionError) as stale:
            service.invoke(
                "maintenance.interrupted_stage.clear",
                {"confirmation_id": "0" * 64},
            )
        cleared = service.invoke(
            "maintenance.interrupted_stage.clear",
            {"confirmation_id": preview["confirmation_id"]},
        )
        activity = WorkflowActivityEventStore(service.session_factory).list_recent(limit=5)
        empty = service.invoke("maintenance.interrupted_stage.preview", {})
    finally:
        service.close()

    assert preview["frees"] == {"folders": 1, "files": 1, "bytes": 40}
    assert stale.value.reason == "plan_changed"
    assert cleared["cleared_count"] == 1 and cleared["total_bytes"] == 40
    assert cleared["operation_id"]
    assert any("interrupted-stage" in entry.message for entry in activity)
    assert empty["frees"]["folders"] == 0 and empty["exists"] is True


def test_mcp_offers_the_preview_and_the_clear() -> None:
    service = Mock(spec=AutomationService)
    service.invoke.return_value = {"preview_id": "p"}
    server = create_mcp_server(service)

    async def exercise() -> list[str]:
        async with Client(server) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            await client.call_tool("maintenance_interrupted_stage_preview", {})
            await client.call_tool(
                "maintenance_interrupted_stage_clear",
                {"confirmation_id": "p", "destination": "automatic"},
            )
            return sorted(name for name in tools if "interrupted_stage" in name)

    assert asyncio.run(exercise()) == [
        "maintenance_interrupted_stage_clear",
        "maintenance_interrupted_stage_preview",
    ]
    calls = [call.args for call in service.invoke.call_args_list]
    assert calls == [
        ("maintenance.interrupted_stage.preview", {"destination": "recycle_bin"}),
        (
            "maintenance.interrupted_stage.clear",
            {"destination": "automatic", "confirmation_id": "p"},
        ),
    ]
    assert json.dumps(calls)  # plain arguments only

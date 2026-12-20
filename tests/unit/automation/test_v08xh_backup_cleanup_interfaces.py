"""Recovery cleanup through the automation interfaces (0.8.x unreleased, part H).

``maintenance.backups.preview`` / ``.prune`` take ``scope``, ``older_than_days``, ``limit`` and
``destination``, report what a page frees and what is left, and refuse with a structured 400
(``backup_plan_refused``, a reason and next steps) on HTTP, MCP and the CLI instead of a 500.
Synthetic transaction states and temporary folders only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.backup_retention import (
    BackupRetentionError,
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.automation import service as service_module
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService, _capability_effects
from beatneat.cli import main as cli_main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "backup-cleanup-test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
CLOCK = datetime(2026, 8, 2, tzinfo=UTC)


def _id(index: int) -> str:
    return f"{index:032x}"


@pytest.fixture
def cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path]]:
    """A service with a backup folder of six old transactions: four aborted (Undo no longer
    needs them) and two committed (Undo still needs them)."""

    root = tmp_path / "backups"
    root.mkdir()
    states: list[BackupTransactionState] = []
    for index in range(6):
        directory = root / _id(index)
        directory.mkdir()
        (directory / "song.mp3").write_bytes(b"x" * (index + 1))
        states.append(
            BackupTransactionState(
                operation_id=_id(index),
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type="ABORTED" if index < 4 else "COMMITTED",
                occurred_at=CLOCK - timedelta(days=40 + index),
                backup_operation_directory=directory,
            )
        )
    monkeypatch.setattr(BackupRetentionService, "_load_states", lambda _self: tuple(states))
    monkeypatch.setattr(service_module, "_retention_clock", lambda: CLOCK)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    service.update_settings({"backup_directory": str(root)})
    try:
        yield service, root
    finally:
        service.close()


def test_preview_reports_what_a_page_frees_and_what_is_left(
    cleanup: tuple[AutomationService, Path],
) -> None:
    service, _root = cleanup

    preview = service.invoke(
        "maintenance.backups.preview",
        {"retention_days": 30, "limit": 3, "destination": "permanent"},
    )

    assert preview["scope"] == "no_longer_needed"
    assert preview["frees"] == {"transactions": 3, "files": 3, "bytes": 4 + 3 + 2}
    assert preview["remaining"] == 1
    assert preview["kept_for_undo"] == 2
    assert preview["undo_lost"] is False
    assert preview["destination"] == "permanent"
    assert preview["network_folder"] is False
    assert preview["network_recycle_bin"] is None
    assert preview["limit"] == 3
    assert preview["older_than_days"] == 30
    assert preview["preview_id"] == preview["confirmation_id"]
    assert [entry["operation_id"] for entry in preview["plan"]["entries"]] == [
        _id(3),
        _id(2),
        _id(1),
    ]


def test_prune_removes_the_previewed_page_and_a_new_preview_continues(
    cleanup: tuple[AutomationService, Path],
) -> None:
    service, root = cleanup
    arguments = {"retention_days": 30, "limit": 3, "destination": "permanent"}
    preview = service.invoke("maintenance.backups.preview", arguments)

    with pytest.raises(BackupRetentionError) as stale:
        service.invoke("maintenance.backups.prune", {**arguments, "confirmation_id": "stale"})
    assert stale.value.reason == "plan_changed"

    pruned = service.invoke(
        "maintenance.backups.prune", {**arguments, "confirmation_id": preview["confirmation_id"]}
    )
    assert pruned["operation_count"] == 3
    assert pruned["destination"] == "permanent"
    assert pruned["remaining"] == 1
    assert pruned["frees"]["transactions"] == 3
    assert not (root / _id(1)).exists() and (root / _id(0)).exists()

    following = service.invoke("maintenance.backups.preview", arguments)
    assert following["frees"]["transactions"] == 1
    assert following["remaining"] == 0


def test_the_undo_copies_scope_needs_an_explicit_age_and_says_undo_is_lost(
    cleanup: tuple[AutomationService, Path],
) -> None:
    service, _root = cleanup
    with pytest.raises(BackupRetentionError) as missing_age:
        service.invoke("maintenance.backups.preview", {"scope": "undo_copies"})
    assert missing_age.value.reason == "invalid_arguments"
    assert "older_than_days" in str(missing_age.value)

    preview = service.invoke(
        "maintenance.backups.preview",
        {"scope": "undo_copies", "older_than_days": 30, "destination": "permanent"},
    )
    assert preview["scope"] == "undo_copies"
    assert preview["frees"]["transactions"] == 6
    assert preview["undo_lost"] is True
    assert preview["plan"]["entries"][0]["operation_id"] == _id(5)

    with pytest.raises(BackupRetentionError) as conflicting:
        service.invoke("maintenance.backups.preview", {"retention_days": 30, "older_than_days": 60})
    assert conflicting.value.reason == "invalid_arguments"


def test_clear_preview_is_paged(cleanup: tuple[AutomationService, Path]) -> None:
    service, _root = cleanup
    preview = service.invoke(
        "maintenance.backups.preview_clear", {"destination": "permanent", "limit": 4}
    )
    assert preview["frees"]["transactions"] == 4
    assert preview["remaining"] == 2
    cleared = service.invoke(
        "maintenance.backups.clear",
        {"destination": "permanent", "limit": 4, "confirmation_id": preview["confirmation_id"]},
    )
    assert cleared["operation_count"] == 4
    assert cleared["remaining"] == 2


def test_http_answers_a_refused_plan_with_a_structured_400(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "application"))
    try:
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            response = client.post(
                "/v1/operations/maintenance.backups.preview",
                json={"arguments": {"retention_days": 30}},
                headers=HEADERS,
            )
            limit = client.post(
                "/v1/operations/maintenance.backups.preview_clear",
                json={"arguments": {"limit": 20_000}},
                headers=HEADERS,
            )
    finally:
        service.close()
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "backup_plan_refused"
    assert detail["reason"] == "no_backup_folder"
    assert detail["message"]
    assert detail["next_steps"]
    assert limit.status_code == 400, limit.text
    assert limit.json()["detail"]["reason"] == "invalid_arguments"


def test_a_refusal_raised_anywhere_is_never_a_500() -> None:
    service = Mock(spec=AutomationService)
    service.activity = ActivityRegistry(effects=_capability_effects())
    service.writer_readiness = None
    service.invoke.side_effect = BackupRetentionError(
        "A backup contains a link or reparse point; nothing was removed.",
        reason="link_or_reparse_point",
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/operations/maintenance.backups.prune",
            json={"arguments": {"confirmation_id": "c"}},
            headers=HEADERS,
        )
    assert response.status_code == 400
    assert response.json()["detail"]["reason"] == "link_or_reparse_point"


def test_mcp_reports_the_structured_refusal() -> None:
    service = Mock(spec=AutomationService)
    service.invoke.side_effect = BackupRetentionError(
        "Choose a backup directory in Settings > Backups and recovery > Backups and Undo first.",
        reason="no_backup_folder",
    )
    server = create_mcp_server(service)

    async def exercise() -> str:
        async with Client(server) as client:
            result = await client.call_tool(
                "operation_call",
                {"operation": "maintenance.backups.preview", "arguments": {}},
            )
            assert result.is_error is True
            return " ".join(getattr(item, "text", "") for item in result.content)

    text = asyncio.run(exercise())
    detail = json.loads(text.split(": ", 1)[1])
    assert detail["status"] == 400
    assert detail["error"] == "backup_plan_refused"
    assert detail["reason"] == "no_backup_folder"
    assert detail["next_steps"]


def test_the_cli_prints_the_next_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path / "application")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    code = cli_main(
        ["automation", "call", "maintenance.backups.preview", "--input", '{"limit": 0}']
    )
    error = capsys.readouterr().err
    assert code == 2
    assert "limit" in error
    assert "automation call: next step: Correct the arguments and preview again." in error

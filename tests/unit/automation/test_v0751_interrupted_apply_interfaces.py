"""0.7.51: an interrupted FLAC Apply is resolved the same way through every interface.

The case end to end on a synthetic FLAC sandbox: a Review Apply stopped while it wrote
its staged copy (the API server was killed), v0.7.50's startup recovery closed it
RECOVERY_REQUIRED, and every later Apply of the decision was refused. Now History, the HTTP API,
MCP and the CLI report it as "Interrupted before promotion" with the staged copy reconcile moves
aside, reconcile records it as not promoted, and the decision applies. Synthetic fixtures only.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

import beatneat.application.metadata_mutation as metadata_mutation_module
from beatneat import cli
from beatneat.application import file_recovery as recovery_module
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import FileTransactionEventModel

pytestmark = pytest.mark.allow_loopback


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


def test_every_interface_reports_and_reconciles_the_interrupted_flac_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0751-api", media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        operation_id, staged = _interrupt_apply(service, seeded, monkeypatch)
        expected_stage = {
            "stage": "Interrupted before promotion",
            "severity": "failure",
            "interrupted_stage_path": str(staged),
            "superseded_by_operation_id": None,
            "resolution_options": ["reconcile_inventory", "open_in_review"],
        }

        report = service.recovery_attention()
        app = create_api_app(service, api_token="test-token")
        headers = {"Authorization": "Bearer test-token"}
        with TestClient(app) as client:
            http_report = client.get("/v1/history/recovery-attention", headers=headers).json()
            mcp_report = _mcp_call(service, "history_recovery_attention", {})
            for document in (report, http_report, mcp_report):
                item = _only_item(document, operation_id)
                assert {key: item[key] for key in expected_stage} == expected_stage
            reconciled = client.post(
                "/v1/history/recovery-attention/reconcile",
                json={"operation_ids": [operation_id]},
                headers=headers,
            ).json()

        assert reconciled["reconciled"] == 1
        assert reconciled["resolutions"] == {"not_promoted": 1}
        assert reconciled["media_changed"] is False
        item = reconciled["items"][0]
        assert item["resolution"] == "not_promoted"
        assert item["superseded_by_operation_id"] is None
        recovery_copy = Path(item["interrupted_stage_recovery_path"])
        assert recovery_copy.is_file()
        assert recovery_copy.parent == seeded.backup_directory / "interrupted-stage" / operation_id
        assert not staged.exists()
        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
        assert service.recovery_attention()["count"] == 0

        # The decision applies again (it was refused while the record stayed required).
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        receipt = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
        )
        assert inspect_media(Path(str(receipt["target_path"]))).metadata.title == (
            "Synthetic Verified Title"
        )
    finally:
        service.close()


def test_cli_reports_and_reconciles_the_interrupted_apply_through_the_generic_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0751-cli", media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        operation_id, staged = _interrupt_apply(service, seeded, monkeypatch)
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))

    assert main(["automation", "call", "history.recovery_attention"]) == 0
    item = _only_item(json.loads(capsys.readouterr().out), operation_id)
    assert item["stage"] == "Interrupted before promotion"
    assert item["interrupted_stage_path"] == str(staged)
    arguments = json.dumps({"operation_ids": [operation_id]})
    assert (
        main(["automation", "call", "history.recovery_attention.reconcile", "--input", arguments])
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["resolutions"] == {"not_promoted": 1}
    assert result["items"][0]["resolution"] == "not_promoted"
    assert not staged.exists()


def test_a_server_taking_the_writer_lease_closes_the_record_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0751-lease", media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    try:
        operation_id, staged = _interrupt_apply(service, seeded, monkeypatch)
        cli._start_writer_lease(service, "automation API server", "automation api").stop()
        assert _events(service, operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    finally:
        service.close()

    err = capsys.readouterr().err
    assert (
        "recorded 1 recovery-required Apply(s) interrupted at their intent as not promoted" in err
    )
    assert "moved 1 incomplete staged copy(ies) of interrupted Applies" in err
    assert not staged.exists()


def test_the_capability_describes_the_new_resolutions() -> None:
    capabilities = {capability.name: capability for capability in _CAPABILITIES}
    reconcile = capabilities["history.recovery_attention.reconcile"]

    assert reconcile.mutates_database and not reconcile.mutates_media
    assert "interrupted at its intent as not promoted" in reconcile.summary
    assert "never-promoted Apply superseded" in reconcile.summary


# --- helpers ---------------------------------------------------------------------------------


def _interrupt_apply(
    service: AutomationService, seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, Path]:
    """Approve, preview and execute; stop while the staged copy is half written."""

    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    real_stage = metadata_mutation_module.stage_id3_copy

    def killed_while_staging(backup: Path, staged: Path, *_args: Any, **_kwargs: Any) -> Path:
        data = Path(backup).read_bytes()
        Path(staged).write_bytes(data[: len(data) // 3])
        raise SystemExit("the API server was stopped")

    monkeypatch.setattr(metadata_mutation_module, "stage_id3_copy", killed_while_staging)
    with pytest.raises(SystemExit):
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
    monkeypatch.setattr(metadata_mutation_module, "stage_id3_copy", real_stage)
    store = FileTransactionEventStore(service.session_factory)
    operation_id = store.list_recent(limit=1)[0].operation_id
    intent = store.load_transaction(operation_id)
    assert [event.event_type for event in intent] == ["INTENT_RECORDED"]
    staged = Path(str(intent[0].payload["staged"]))
    assert staged.is_file()
    # What v0.7.50's startup recovery recorded.
    for event_type in ("RECOVERY_INTENT", "RECOVERY_REQUIRED"):
        store.append(
            operation_id=operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=intent[0].payload,
        )
    return operation_id, staged


def _only_item(document: dict[str, Any], operation_id: str) -> dict[str, Any]:
    items = [item for item in document["items"] if item["operation_id"] == operation_id]
    assert len(items) == 1
    item: dict[str, Any] = items[0]
    return item


def _mcp_call(service: AutomationService, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    server = create_mcp_server(service)

    async def call() -> dict[str, Any]:
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
            assert result.is_error is False
            structured = result.structured_content
            assert isinstance(structured, dict)
            return structured

    return asyncio.run(call())


def _events(service: AutomationService, operation_id: str) -> list[str]:
    with service.session_factory() as session:
        return [
            event.event_type
            for event in session.scalars(
                select(FileTransactionEventModel)
                .where(FileTransactionEventModel.operation_id == operation_id)
                .order_by(FileTransactionEventModel.sequence)
            )
        ]

"""0.8.61: Check and resolve through the HTTP API, MCP and the CLI, on a synthetic sandbox.

An Apply interrupted while it wrote its staged copy, closed recovery-required, whose file then
changed outside BeatNeat: no rule can prove what happened, so each interface checks it
(preview), marks it resolved with the check's token (confirm), refuses a stale token, and undoes
the mark. Synthetic fixtures only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from tests.unit.automation.test_v0751_interrupted_apply_interfaces import (
    _interrupt_apply,
    _mcp_call,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback


def _unprovable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> Any:
    seeded = seed_synthetic_uat(tmp_path / name, media_format="flac")
    service = AutomationService.open(seeded.app_paths)
    operation_id, _staged = _interrupt_apply(service, seeded, monkeypatch)
    tags = FLAC(seeded.source_path)
    tags["title"] = ["Edited Outside BeatNeat"]
    tags.save()
    return seeded, service, operation_id


def test_http_and_mcp_check_resolve_refuse_a_stale_token_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, operation_id = _unprovable(tmp_path, monkeypatch, "mp3-cleaner-uat-v0861-http")
    try:
        app = create_api_app(service, api_token="test-token")
        headers = {"Authorization": "Bearer test-token"}
        with TestClient(app) as client:
            check = client.get(
                "/v1/history/recovery-attention/check",
                params={"operation_id": operation_id},
                headers=headers,
            ).json()
            assert check["can_mark_resolved"] is True and check["media_changed"] is False
            assert check["paths"][0]["exists"] is True
            assert check["paths"][0]["lines"][0].startswith("Exists")
            assert operation_id not in check["title"] + check["summary"]
            mcp_check = _mcp_call(
                service, "history_recovery_attention_check", {"operation_id": operation_id}
            )
            assert mcp_check["facts_token"] == check["facts_token"]

            stale = client.post(
                "/v1/history/recovery-attention/resolve",
                json={"operation_id": operation_id, "facts_token": "0" * 64},
                headers=headers,
            )
            assert stale.status_code == 400
            assert "changed since you checked" in stale.json()["detail"]

            resolved = client.post(
                "/v1/history/recovery-attention/resolve",
                json={"operation_id": operation_id, "facts_token": check["facts_token"]},
                headers=headers,
            ).json()
            assert resolved["outcome"] == "marked_resolved"
            report = client.get("/v1/history/recovery-attention", headers=headers).json()
            assert report["count"] == 0
            assert [item["operation_id"] for item in report["marked_resolved"]] == [operation_id]

            undone = _mcp_call(
                service, "history_recovery_attention_resolve_undo", {"operation_id": operation_id}
            )
            assert undone["outcome"] == "reopened"
            assert service.recovery_attention()["count"] == 1

            again = _mcp_call(
                service, "history_recovery_attention_check", {"operation_id": operation_id}
            )
            marked = _mcp_call(
                service,
                "history_recovery_attention_resolve",
                {"operation_id": operation_id, "facts_token": again["facts_token"]},
            )
            assert marked["outcome"] == "marked_resolved"
            reopened = client.post(
                "/v1/history/recovery-attention/resolve/undo",
                json={"operation_id": operation_id},
                headers=headers,
            ).json()
            assert reopened["outcome"] == "reopened"
        assert seeded.source_path.is_file()
    finally:
        service.close()


def test_the_cli_checks_resolves_and_undoes_through_the_generic_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded, service, operation_id = _unprovable(tmp_path, monkeypatch, "mp3-cleaner-uat-v0861-cli")
    service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    entry = json.dumps({"operation_id": operation_id})

    assert main(["automation", "call", "history.recovery_attention.check", "--input", entry]) == 0
    check = json.loads(capsys.readouterr().out)
    confirm = json.dumps({"operation_id": operation_id, "facts_token": check["facts_token"]})
    assert (
        main(["automation", "call", "history.recovery_attention.resolve", "--input", confirm]) == 0
    )
    assert json.loads(capsys.readouterr().out)["outcome"] == "marked_resolved"
    assert (
        main(["automation", "call", "history.recovery_attention.resolve.undo", "--input", entry])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["outcome"] == "reopened"


def test_the_catalog_describes_check_and_resolve() -> None:
    capabilities = {capability.name: capability for capability in _CAPABILITIES}
    check = capabilities["history.recovery_attention.check"]
    resolve = capabilities["history.recovery_attention.resolve"]
    undo = capabilities["history.recovery_attention.resolve.undo"]

    assert not (check.mutates_database or check.mutates_media)
    assert resolve.mutates_database and not resolve.mutates_media
    assert undo.mutates_database and not undo.mutates_media
    assert undo.confirmation == "operation_id"
    assert "never changes a file" in resolve.summary

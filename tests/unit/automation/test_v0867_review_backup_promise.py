"""A retained backup promised at Review preview survives a later Settings change."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_v08x_activity_interfaces import HEADERS, TOKEN, _mcp, _text
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _apply_with_a_failed_cover,
    _apply_without_embedding,
    _approve_with_cover,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore


def _invoke(
    service: AutomationService, route: str, step: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if route == "http":
        with TestClient(create_api_app(service, api_token=TOKEN)) as client:
            response = client.post(
                "/v1/review/apply/" + step.replace("_", "-"), json=arguments, headers=HEADERS
            )
            assert response.status_code == 200, response.text
            return response.json()
    if route == "mcp":
        result = _mcp(create_mcp_server(service), "review_apply_" + step, arguments)
        assert not result.is_error, _text(result)
        return json.loads(_text(result))
    return service.invoke("review.apply." + step, arguments)


@pytest.mark.allow_loopback
@pytest.mark.parametrize("route", ["service", "http", "mcp"])
@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
@pytest.mark.parametrize(
    ("asked", "later"), [(True, False), (False, True), (False, False)], ids=["q", "s", "neither"]
)
def test_the_original_stays_when_the_question_or_the_setting_keeps_it(
    tmp_path: Path, bulk: bool, route: str, asked: bool, later: bool
) -> None:
    """``asked``: what the question said. ``later``: what another window saved after it."""

    keep = asked or later
    service, choices = _library(tmp_path, "backup-promise", 2 if bulk else 1)
    with closing(service):
        before = {Path(item["path"]): Path(item["path"]).read_bytes() for item in choices}
        args: dict[str, Any] = {"selections": choices} if bulk else dict(choices[0])
        prefix = "bulk_" if bulk else ""
        if not asked:
            service.update_settings({"backup_strategy": "database_history"})
        preview = _invoke(service, route, prefix + "preview", args)
        assert preview["backup_retained"] is asked
        with closing(AutomationService.open(service.paths)) as other:
            other.update_settings({"backup_strategy": "full_file" if later else "database_history"})
        execute = {
            **args,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
        }
        result = _invoke(service, route, prefix + "execute", execute)
        assert result["backup_retained"] is keep
        members = result["member_receipts"] if bulk else [result]
        assert len(members) == len(before)
        for member in members:
            backup = Path(member["backup_path"])
            if keep:
                assert backup.read_bytes() == before[Path(member["source_path"])]
            else:
                assert not backup.exists()
        if not keep:
            return
        if bulk:
            service.undo_bulk_review_apply(result["operation_id"])
        else:
            service.undo_review_apply(result["operation_id"])
        assert all(path.read_bytes() == content for path, content in before.items())


@pytest.mark.parametrize("bulk", [False, True])
def test_retention_is_bound_to_each_preview_even_across_restart(tmp_path: Path, bulk: bool) -> None:
    service, choices = _library(tmp_path, "retention", 2 if bulk else 1)
    prefix = "bulk_" if bulk else ""
    args: dict[str, Any] = {"selections": choices} if bulk else dict(choices[0])
    with closing(service):
        paths = service.paths
        promise = _invoke(service, "service", prefix + "preview", args)
        service.update_settings({"backup_strategy": "database_history"})
        history = _invoke(service, "service", prefix + "preview", args)
        assert promise["backup_retained"] and not history["backup_retained"]
        assert promise["confirmation_id"] != history["confirmation_id"]
    with closing(AutomationService.open(paths)) as reopened:
        result = _invoke(
            reopened,
            "service",
            prefix + "execute",
            {
                **args,
                "confirmation_id": promise["confirmation_id"],
                "source_removal_confirmation_id": promise["source_removal_confirmation_id"],
            },
        )
        assert result["backup_retained"] is True


@pytest.mark.parametrize(("asked", "later"), [(True, False), (False, True), (False, False)])
def test_confirmed_picture_and_tags_share_the_promise(
    tmp_path: Path, asked: bool, later: bool
) -> None:
    keep = asked or later
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-picture-undo")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_directory": str(seed.backup_directory)})
        path, candidate = seed.source_path, seed.candidate_id
        original = path.read_bytes()
        decision = _approve_with_cover(service, seed)
        if not asked:
            service.update_settings({"backup_strategy": "database_history"})
        preview = service.preview_review_apply(path, candidate)
        assert preview["backup_retained"] is asked and preview["saved_covers"]
        service.update_settings({"backup_strategy": "full_file" if later else "database_history"})
        result = service.execute_review_apply(
            path,
            candidate,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            saved_cover_decisions=[decision],
        )
        assert result["backup_retained"] is keep
        assert result["saved_covers"]["embedded_count"] == 1
        receipt = ArtworkTransactionEventStore(service.session_factory).committed_apply(
            result["saved_covers"]["embedded"][0]["operation_id"]
        )
        assert receipt is not None and Path(str(receipt.payload["backup_path"])).exists() is keep
        if keep:
            service.undo_review_apply(result["operation_id"])
            assert path.read_bytes() == original


@pytest.mark.parametrize("keep", [True, False])
@pytest.mark.parametrize("manual", [True, False], ids=["write_now", "startup"])
def test_saved_picture_uses_its_own_confirmed_backup_choice(
    tmp_path: Path, keep: bool, manual: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cover-later")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "backup_strategy": "full_file" if keep else "database_history",
            }
        )
        if manual:
            _, target = _apply_without_embedding(service, seed)
        else:
            _, target = _apply_with_a_failed_cover(service, seed, monkeypatch)
        tagged = target.read_bytes()
        if manual:
            preview = service.preview_saved_covers()
            assert preview["backup_retained"] is keep
        service.update_settings({"backup_strategy": "database_history" if keep else "full_file"})
    with closing(AutomationService.open(seed.app_paths)) as restarted:
        if manual:
            result = restarted.execute_saved_covers(preview["confirmation_id"])
        else:
            result = restarted.embed_saved_covers()
        assert result["embedded_count"] == 1
        receipt = ArtworkTransactionEventStore(restarted.session_factory).committed_apply(
            result["embedded"][0]["operation_id"]
        )
        assert receipt is not None
        backup = Path(str(receipt.payload["backup_path"]))
        if keep:
            assert backup.read_bytes() == tagged
        else:
            assert not backup.exists()


@pytest.mark.parametrize("original", [True, False])
def test_fresh_cover_confirmation_only_raises_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, original: bool
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-fresh-promise")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "backup_strategy": "full_file" if original else "database_history",
            }
        )
        _, target = _apply_with_a_failed_cover(service, seed, monkeypatch)
        tagged = target.read_bytes()
        service.update_settings(
            {"backup_strategy": "database_history" if original else "full_file"}
        )
        preview = service.preview_saved_covers()
        assert preview["backup_retained"] is not original
        service.update_settings({"backup_strategy": "database_history"})
        result = service.execute_saved_covers(preview["confirmation_id"])
        assert result["embedded_count"] == 1
        receipt = ArtworkTransactionEventStore(service.session_factory).committed_apply(
            result["embedded"][0]["operation_id"]
        )
        assert receipt is not None
        assert Path(str(receipt.payload["backup_path"])).read_bytes() == tagged


@pytest.mark.parametrize(("asked", "later"), [(True, False), (False, True), (False, False)])
def test_stopped_cover_waits_for_a_click_and_keeps_its_apply_promise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: bool, later: bool
) -> None:
    keep = asked or later
    from tests.unit.automation.test_v0861_repair_on_apply import _second_track

    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
    from beatneat.application.saved_cover_writes import owed_saved_covers

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stop-before-cover")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {
                "backup_directory": str(seed.backup_directory),
                "backup_strategy": "full_file" if asked else "database_history",
                "path_update_mode": "keep_current",
            }
        )
        decision = _approve_with_cover(service, seed)
        path, candidate = _second_track(service, seed, "Second.mp3", "Second")
        service.approve(path, candidate)
        selections = [
            {"path": str(seed.source_path), "candidate_id": seed.candidate_id},
            {"path": str(path), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(selections)
        assert preview["backup_retained"] is asked
        service.update_settings({"backup_strategy": "full_file" if later else "database_history"})
        first_written = []
        record = BulkMetadataMutationExecutor._record

        def stop_after_first(executor, operation_id, event, payload, **kwargs):
            result = record(executor, operation_id, event, payload, **kwargs)
            if event == "MEMBER_COMMITTED":
                first_written.append(operation_id)
            return result

        monkeypatch.setattr(BulkMetadataMutationExecutor, "_record", stop_after_first)
        result = service.execute_bulk_review_apply(
            selections,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            saved_cover_decisions=[decision],
            is_cancelled=lambda: bool(first_written),
            synchronize_plex=False,
        )
        assert result["cancelled"] and len(first_written) == 1
        tagged = seed.source_path.read_bytes()
        service.update_settings({"backup_strategy": "database_history"})
    with closing(AutomationService.open(seed.app_paths)) as restarted:
        assert restarted.embed_saved_covers()["status"] == "nothing_owed"
        assert seed.source_path.read_bytes() == tagged
        with restarted.session_factory() as session:
            (waiting,) = owed_saved_covers(session)
            assert not waiting.sealed and waiting.backup_retained is keep
        now = restarted.preview_saved_covers()
        written = restarted.execute_saved_covers(now["confirmation_id"])
        receipt = ArtworkTransactionEventStore(restarted.session_factory).committed_apply(
            written["embedded"][0]["operation_id"]
        )
        assert receipt is not None
        backup = Path(str(receipt.payload["backup_path"]))
        assert backup.exists() is keep
        if keep:
            assert backup.read_bytes() == tagged

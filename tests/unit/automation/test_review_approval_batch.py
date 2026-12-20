"""Adversarial tests for exact Review approval batches."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import event

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import approval_batch
from beatneat.automation import service as service_module
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import CandidateProposal


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "condition",
    [
        "second_refused",
        "changed_same_stat",
        "changed_after_lock",
        "replaced_after_lock",
        "changed_after_approvals",
        "settings_changed_before_lock",
        "companion_renewed_before_lock",
        "success_and_replay",
        "with_approved_companion",
    ],
)
def test_exact_approval_batch_is_bound_and_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, condition: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approval-batch")
    first = seeded.source_path
    second = first.with_name("Synthetic Other Track.mp3")
    original = first.read_bytes()
    second.write_bytes(original)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            repository = IdentificationReviewRepository(session)
            (second_candidate,) = repository.replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="synthetic",
                        provider_recording_id="other-track",
                        provider_release_id="synthetic-release",
                        title="Reviewed Other Title",
                        artist="Synthetic Artist",
                        album="Synthetic Album",
                        release_group_id=None,
                        release_date="2026",
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.94,
                        rank=1,
                        query_summary="Synthetic proposal",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )
        paths = ((first, seeded.candidate_id), (second, second_candidate.id))
        selections = [
            {"path": str(path), "candidate_id": candidate, "needs_approval": True}
            for path, candidate in paths
        ]

        def active():
            with service.session_factory() as session:
                repository = IdentificationReviewRepository(session)
                return [
                    repository.get_approved_decision(path, candidate) for path, candidate in paths
                ]

        if condition in {"with_approved_companion", "companion_renewed_before_lock"}:
            service.approve(second, second_candidate.id)
            selections[1]["needs_approval"] = False

        preview = service.invoke("review.approvals.batch.preview", {"selections": selections})
        original_approvals = active()
        assert original_approvals[0] is None
        assert (original_approvals[1] is None) == selections[1]["needs_approval"]
        assert [row["path"] for row in preview["items"]] == [str(first), str(second)]
        assert preview["items"][1]["approved"]["title"] == "Reviewed Other Title"
        arguments = {"selections": selections, "confirmation_id": preview["confirmation_id"]}
        if condition == "second_refused":
            supersede = ReviewerDecisionRepository.supersede_for_review_decision

            def refuse_second(repository, *args, candidate, **kwargs):
                if candidate.id == second_candidate.id:
                    raise ValueError("Synthetic second approval refusal.")
                return supersede(repository, *args, candidate=candidate, **kwargs)

            monkeypatch.setattr(
                ReviewerDecisionRepository, "supersede_for_review_decision", refuse_second
            )
            with pytest.raises(ValueError, match="second approval refusal"):
                service.invoke("review.approvals.batch.record", arguments)
            assert not any(active())
            assert first.read_bytes() == second.read_bytes() == original
        elif condition == "companion_renewed_before_lock":
            with service.session_factory() as session:
                engine = session.get_bind()

            def renew_companion(_conn, _cursor, statement, *_args):
                if statement == "BEGIN IMMEDIATE":
                    with service.session_factory.begin() as session:
                        IdentificationReviewRepository(session).renew_approved_candidates(
                            (ReviewDecisionTarget(second, second_candidate.id),)
                        )

            event.listen(engine, "before_cursor_execute", renew_companion)
            with pytest.raises(ValueError, match="changed"):
                service.invoke("review.approvals.batch.record", arguments)
            pending, renewed = active()
            assert pending is None
            assert renewed is not None and renewed != original_approvals[1]
            assert first.read_bytes() == second.read_bytes() == original
        elif condition == "settings_changed_before_lock":
            with service.session_factory() as session:
                engine = session.get_bind()

            def changing_settings(_conn, _cursor, statement, *_args):
                if statement == "BEGIN IMMEDIATE":
                    with service.session_factory.begin() as session:
                        settings = UserSettingsRepository(session)
                        settings.save(
                            settings.load().model_copy(
                                update={"field_policy_title": "never_change"}
                            )
                        )

            event.listen(engine, "before_cursor_execute", changing_settings)
            with pytest.raises(ValueError, match="changed"):
                service.invoke("review.approvals.batch.record", arguments)
            assert not any(active())
            assert first.read_bytes() == second.read_bytes() == original
        elif condition in {
            "changed_same_stat",
            "changed_after_lock",
            "replaced_after_lock",
            "changed_after_approvals",
        }:
            identity = second.stat()
            replacement = original[:-1] + bytes([original[-1] ^ 1])

            def replace_source():
                target = (
                    second.with_name("Synthetic Replacement.mp3")
                    if condition == "replaced_after_lock"
                    else second
                )
                target.write_bytes(replacement)
                os.utime(target, ns=(identity.st_atime_ns, identity.st_mtime_ns))
                if target != second:
                    os.replace(target, second)
                    os.utime(second, ns=(identity.st_atime_ns, identity.st_mtime_ns))
                assert second.stat().st_size == identity.st_size
                assert second.stat().st_mtime_ns == identity.st_mtime_ns

            if condition == "changed_same_stat":
                replace_source()
            elif condition == "changed_after_approvals":
                approve = IdentificationReviewRepository.approve_candidates

                def change_after_staging(repository, *args, **kwargs):
                    count = approve(repository, *args, **kwargs)
                    assert count == 2
                    replace_source()
                    return count

                monkeypatch.setattr(
                    IdentificationReviewRepository, "approve_candidates", change_after_staging
                )
            else:
                with service.session_factory() as session:
                    engine = session.get_bind()

                def started(_conn, _cursor, statement, *_args):
                    if statement == "BEGIN IMMEDIATE":
                        replace_source()

                event.listen(engine, "after_cursor_execute", started)
            with pytest.raises(ValueError, match="changed"):
                service.invoke("review.approvals.batch.record", arguments)
            assert not any(active())
            assert first.read_bytes() == original
            assert second.read_bytes() == replacement
        else:
            local_access = "synthetic-approval-batch-access"
            with TestClient(create_api_app(service, api_token=local_access)) as client:
                response = client.post(
                    "/v1/review/approvals/batch/preview",
                    headers={"Authorization": f"Bearer {local_access}"},
                    json={"selections": selections},
                )
                assert response.status_code == 200, response.text
            assert response.json()["confirmation_id"] == preview["confirmation_id"]

            async def record() -> dict[str, Any]:
                async with Client(create_mcp_server(service)) as client:
                    result = await client.call_tool("review_approvals_batch_record", arguments)
                    assert not result.is_error, result
                    return json.loads(getattr(result.content[0], "text", ""))

            recorded = asyncio.run(record())
            persisted = active()
            assert all(approval is not None for approval in persisted)
            if condition == "with_approved_companion":
                assert persisted[1] == original_approvals[1]
            assert [item["approval_id"] for item in recorded["approvals"]] == [
                approval.id for approval in persisted if approval
            ]
            assert len({item["sha256"] for item in recorded["approvals"]}) == 1
            with pytest.raises(ValueError, match="changed"):
                service.invoke("review.approvals.batch.record", arguments)
            assert active() == persisted
            assert first.read_bytes() == second.read_bytes() == original
    finally:
        service.close()


@pytest.mark.parametrize("keep_title", [False, True])
def test_exact_approval_record_reuses_one_locked_settings_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep_title: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-approval-lock")
    service = AutomationService.open(seeded.app_paths)
    try:
        if keep_title:
            service.update_settings({"field_policy_title": "never_change"})
        selections = [
            {
                "path": str(seeded.source_path),
                "candidate_id": seeded.candidate_id,
                "needs_approval": True,
            }
        ]
        preview = service.invoke("review.approvals.batch.preview", {"selections": selections})
        if keep_title:
            (item,) = preview["items"]
            assert item["approved"]["title"] == item["current"]["title"]
        settings_loads = 0
        writer_connection = None
        with service.session_factory() as session:
            engine = session.get_bind()

        def started(conn, _cursor, statement, *_args):
            nonlocal writer_connection
            if statement == "BEGIN IMMEDIATE":
                writer_connection = conn

        def ended(conn):
            nonlocal writer_connection
            if conn is writer_connection:
                writer_connection = None

        event.listen(engine, "after_cursor_execute", started)
        event.listen(engine, "commit", ended)
        event.listen(engine, "rollback", ended)

        load = UserSettingsRepository.load

        def count_locked_settings_loads(repository):
            nonlocal settings_loads
            if writer_connection is not None:
                settings_loads += 1
            return load(repository)

        monkeypatch.setattr(UserSettingsRepository, "load", count_locked_settings_loads)

        def check_unlocked(function):
            def read(*args, **kwargs):
                assert writer_connection is None, "audio read held the SQLite writer lock"
                return function(*args, **kwargs)

            return read

        monkeypatch.setattr(
            approval_batch,
            "capture_source_identity",
            check_unlocked(approval_batch.capture_source_identity),
        )
        monkeypatch.setattr(
            approval_batch, "inspect_media", check_unlocked(approval_batch.inspect_media)
        )
        monkeypatch.setattr(
            service_module, "inspect_media", check_unlocked(service_module.inspect_media)
        )
        result = service.invoke(
            "review.approvals.batch.record",
            {"selections": selections, "confirmation_id": preview["confirmation_id"]},
        )
        assert len(result["approvals"]) == 1
        assert settings_loads == 1
    finally:
        service.close()

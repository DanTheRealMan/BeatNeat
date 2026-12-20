"""0.7.82 part A (roadmap item 25): Full Auto's dry-run plan equals what execute does.

``library.full_auto.plan`` decides every track with ``_full_auto_decide_track`` and the shared hold
helpers inside a database rehearsal that is rolled back (``db/rehearsal.py``). A separate
tier-listing script mirrored about ten private Full Auto checks and drifted for nine versions
(workflow finding W17). Each scenario below plans a synthetic track, proves that nothing was
written (file bytes, Review state, decisions, candidates), then runs the real Full Auto execute
on the same track and compares the outcome, the hold reason, the candidate, the locked fields
and the fields written. Everything runs on the synthetic UAT seed; no provider, Plex or network.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import func, select, text

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.release_policy import CATALOG_DATE_CONFLICT_MARKER
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.full_auto_plan import _planned_writes
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.rehearsal import RehearsalWriteError, rehearse

RELEASE = "0e2c5b6e-2f43-4a11-9a52-3c4d5e6f7a80"
OTHER_RELEASE = "11111111-2222-4333-8444-555555555555"
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


class _NoArtwork:
    """Offers no cover: execute's cover step finds nothing, exactly like a plan without one."""

    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def retag(service: AutomationService, path: Path, **frames: str) -> None:
    """Give the seed file these tags and record them as the scanned inventory."""

    tags = ID3(path)
    for frame, name in (
        (TIT2, "title"),
        (TPE1, "artist"),
        (TPE2, "album_artist"),
        (TALB, "album"),
        (TDRC, "date"),
    ):
        if name in frames:
            tags.setall(frame.__name__, [frame(encoding=3, text=[frames[name]])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.size_bytes = stat.st_size
        record.modified_time_ns = stat.st_mtime_ns
        for name, value in frames.items():
            setattr(record, name, value)


def seed(
    tmp_path: Path, name: str, *, tags: dict[str, str] | None = None, **changes: object
) -> tuple[Any, AutomationService]:
    """One synthetic track with a canonical Deep Research proposal (``changes`` adjust it)."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    retag(
        service,
        seeded.source_path,
        **{"title": "Synthetic Verified Titel", "date": "2003", **(tags or {})},
    )
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "6f1c2d3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f"
        candidate.provider_release_id = RELEASE
        candidate.release_group_id = "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
        candidate.title = "Synthetic Verified Title"
        candidate.artist = inventory.artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US · Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


def enable(service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
            # The synthetic sandbox's MP3s carry no real MPEG frames, so the integrity audit a
            # tranche's freeze runs since 0.7.97 (P3-4) would refuse them; the freeze's checks
            # are tested in test_v0797a_source_checks.py.
            "tranche_source_checks": "refuse",
        }
    )
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)


def database_state(service: AutomationService) -> dict[str, Any]:
    """Everything a Full Auto decision could write, read back."""

    with service.session_factory() as session:
        counts = {
            table: session.scalar(text(f"SELECT count(*) FROM {table}"))  # nosec B608
            for table in (
                "review_decisions",
                "reviewer_decisions",
                "reviewer_decision_events",
                "identification_runs",
                "identification_candidates",
            )
        }
        inventory = [
            (row.path, row.review_state, row.current_identification_run_id, row.unresolved_reason)
            for row in session.scalars(
                select(InventoryRecordModel).order_by(InventoryRecordModel.id)
            )
        ]
        statuses = sorted(
            session.execute(
                select(IdentificationCandidateModel.id, IdentificationCandidateModel.status)
            ).all()
        )
        changes = session.scalar(select(func.count()).select_from(InventoryRecordModel))
    return {"counts": counts, "inventory": inventory, "statuses": statuses, "records": changes}


def plan_then_execute(
    service: AutomationService,
    paths: list[Path],
    *,
    artwork_choices: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    before_bytes = {path: path.read_bytes() for path in paths}
    before_state = database_state(service)
    options: dict[str, Any] = (
        {} if artwork_choices is None else {"artwork_choices": artwork_choices}
    )
    plan = service.plan_full_auto(paths, **options)
    assert plan["media_changed"] is False and plan["database_changed"] is False
    assert {path: path.read_bytes() for path in paths} == before_bytes
    assert database_state(service) == before_state
    preview = service.preview_full_auto(paths, **options)
    result = service.execute_full_auto(
        paths, confirmation_id=str(preview["confirmation_id"]), **options
    )
    return plan, result


def assert_plan_matches(planned: dict[str, Any], executed: dict[str, Any]) -> None:
    """The plan's decision is the decision execute took."""

    assert "error" not in executed, executed.get("error")
    assert planned["expected_outcome"] == executed["outcome"], (planned, executed)
    executed_reason = (executed.get("recovery_classification") or {}).get("reason")
    planned_reason = ((planned.get("hold") or {}).get("classification") or {}).get("reason")
    assert planned_reason == executed_reason
    if executed.get("candidate_id") is not None and planned.get("candidate") is not None:
        if executed.get("provider") != "manual-values":
            assert planned["candidate"]["id"] == executed["candidate_id"]
        assert planned["candidate"].get("provider") == executed.get("provider")
    if planned.get("fields") is not None:
        assert planned["fields"]["lock"] == list(executed.get("locked_fields") or [])
        assert planned["fields"]["write"] == _planned_writes(
            executed["current"], executed["proposed"]
        )
        assert bool(planned["approval"]["release_preserved"]) == bool(
            executed.get("release_preserved")
        )
    if executed.get("reviewer_decision") is not None:
        assert planned.get("reviewer_decision") == executed["reviewer_decision"]


SCENARIOS: dict[str, dict[str, Any]] = {
    "proven_release_writes_everything": {"changes": {}, "route": "full", "tier": "strong"},
    "unsafe_artist_is_kept": {
        "tags": {"artist": "Dr. Hook & The Medicine Show"},
        "changes": {"candidate__artist": "Dr. Hook"},
        "route": "album",
        "lock": ["artist"],
    },
    "disputed_date_of_the_same_album_is_kept": {
        "tags": {"album": "Canonical Original Album"},
        "changes": {
            "candidate__query_summary": _CANONICAL.replace(
                "Human review", f"{CATALOG_DATE_CONFLICT_MARKER}. Human review"
            )
        },
        "route": "album",
        "lock": ["date"],
    },
    "unproven_album_takes_the_identity_route": {
        "changes": {
            "candidate__album": "Uncertain Provider Release",
            "candidate__release_confidence_score": 0.31,
        },
        "route": "identity",
    },
    "chart_compilation_album_is_held": {
        "tags": {"album": "Now That's What I Call Music! 34", "album_artist": "Various Artists"},
        "changes": {
            "candidate__album": "Uncertain Provider Release",
            "candidate__release_confidence_score": 0.31,
        },
        "route": "hold",
        "reason": "compilation_album_automatic",
    },
    "research_agreeing_with_the_tags_is_settled": {
        "tags": {"title": "Synthetic Verified Title", "album": "Synthetic Source Album"},
        "changes": {
            "candidate__album": "Synthetic Source Album",
            "candidate__recording_confidence_score": 0.5,
            "candidate__confidence_score": 0.5,
            "candidate__original_release_date": "2003",
            "candidate__release_date": "2003",
        },
        "route": "settle",
        "outcome": "verified_as_is",
    },
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_plan_is_the_decision_execute_takes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    scenario = SCENARIOS[name]
    seeded, service = seed(
        tmp_path, name.replace("_", "-")[:30], tags=scenario.get("tags"), **scenario["changes"]
    )
    try:
        enable(service, seeded, monkeypatch)
        plan, result = plan_then_execute(service, [seeded.source_path])
    finally:
        service.close()
    (planned,) = plan["items"]
    (executed,) = result["items"]
    assert_plan_matches(planned, executed)
    if "route" in scenario:
        assert planned["route"] == scenario["route"], planned
    if "lock" in scenario:
        assert planned["fields"]["lock"] == scenario["lock"]
    if "reason" in scenario:
        assert planned["hold"]["reason"] == scenario["reason"]
    if "outcome" in scenario:
        assert planned["expected_outcome"] == scenario["outcome"]
    if "tier" in scenario:
        assert planned["tier"] == scenario["tier"]
    assert plan["counts"]["tier"][planned["tier"]] == 1


@pytest.mark.parametrize(
    ("kind", "arguments", "outcome", "route"),
    [
        ("keep", {}, "reviewer_kept", "hold"),
        ("hold", {}, "reviewer_hold", "hold"),
        ("candidate", {"release_id": RELEASE}, "applied", "reviewer"),
        ("values", {"values": {"album": "Reviewer Album", "date": "1980"}}, "applied", "reviewer"),
        ("reject", {"release_id": RELEASE}, "manual_release_review", "hold"),
    ],
)
def test_a_reviewer_decision_is_planned_as_execute_carries_it_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    arguments: dict[str, Any],
    outcome: str,
    route: str,
) -> None:
    seeded, service = seed(tmp_path, f"reviewer-{kind}")
    try:
        enable(service, seeded, monkeypatch)
        service.record_reviewer_decision(
            seeded.source_path, kind=kind, note="Reviewed.", **arguments
        )
        plan, result = plan_then_execute(service, [seeded.source_path])
    finally:
        service.close()
    (planned,) = plan["items"]
    (executed,) = result["items"]
    assert_plan_matches(planned, executed)
    assert planned["expected_outcome"] == outcome
    assert planned["route"] == route
    if kind == "values":
        assert planned["fields"]["write"]["album"]["planned"] == "Reviewer Album"
        assert planned["approval"]["origin"] == "reviewer_decision"
    if kind == "reject":
        assert planned["hold"]["reason"] == "reviewer_rejected_release"


def test_a_reviewed_cover_choice_is_the_planned_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(tmp_path, "cover-keep")
    try:
        enable(service, seeded, monkeypatch)
        path = seeded.source_path
        plan, result = plan_then_execute(
            service, [path], artwork_choices={str(path): {"keep_current": True}}
        )
    finally:
        service.close()
    (planned,) = plan["items"]
    (executed,) = result["items"]
    assert_plan_matches(planned, executed)
    assert planned["cover"]["action"] == "keep_by_review"
    assert executed.get("artwork_kept_by_review") is True


def test_without_a_reviewed_cover_the_cover_is_discovered_at_write_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(tmp_path, "cover-discover")
    try:
        enable(service, seeded, monkeypatch)
        plan = service.plan_full_auto([seeded.source_path])
    finally:
        service.close()
    (planned,) = plan["items"]
    assert planned["cover"]["action"] == "discover"
    assert planned["cover"]["source"] == "discovery_at_write"
    assert plan["counts"]["covers_embedded"] == 1


def test_the_plan_reports_the_release_the_filename_and_research_still_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(tmp_path, "details")
    try:
        enable(service, seeded, monkeypatch)
        service.update_settings({"path_update_mode": "standardized"})
        plan = service.plan_full_auto([seeded.source_path])
    finally:
        service.close()
    (planned,) = plan["items"]
    assert planned["candidate"]["release"]["provider_release_id"] == RELEASE
    assert planned["candidate"]["researched"]["album"] == "Canonical Original Album"
    assert planned["filename"]["rename"] is True
    assert planned["filename"]["target_path"].endswith("Synthetic Verified Title.mp3")
    # The fixture's proposal is not from a settled Deep Research run of today's policy: Full
    # Auto's preparation would research it again first, so the plan says it may change.
    assert planned["research_due"] == "deep_research"
    assert planned["provisional"] is True
    assert plan["counts"]["provisional"] == 1


@pytest.mark.parametrize("part", ["edition", "release_type", "year"])
def test_full_auto_plan_explains_when_new_approvals_can_change_album_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    seeded, service = seed(tmp_path, "new_approval")
    try:
        enable(service, seeded, monkeypatch)
        template = "{album}< ({" + part + "})>/{title}.mp3"
        plan = service.plan_full_auto(
            [seeded.source_path], naming_template=template, path_update_mode="standardized"
        )
    finally:
        service.close()
    warning = "Names can still change when songs are approved during the run."
    assert (warning in plan["note"]) == (part != "year")


def test_a_plan_refuses_like_the_preview_when_full_auto_is_off(tmp_path: Path) -> None:
    seeded, service = seed(tmp_path, "disabled")
    try:
        with pytest.raises(ValueError, match="Full Auto Process is disabled"):
            service.plan_full_auto([seeded.source_path])
    finally:
        service.close()


def test_a_plan_runs_through_the_generic_call_and_as_an_operation_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = seed(tmp_path, "invoke")
    try:
        enable(service, seeded, monkeypatch)
        direct = service.invoke("library.full_auto.plan", {"paths": [str(seeded.source_path)]})
        run = service.invoke(
            "operations.runs.submit",
            {
                "operation": "library.full_auto.plan",
                "arguments": {"paths": [str(seeded.source_path)]},
            },
        )
    finally:
        service.close()
    assert direct["items"][0]["expected_outcome"] == "applied"
    assert run["status"] == "completed"
    assert run["result"]["items"][0]["route"] == direct["items"][0]["route"]


# ---- the rehearsal ------------------------------------------------------------------------------


def test_a_rehearsal_reads_its_own_writes_and_keeps_none_of_them(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-rehearsal")
    service = AutomationService.open(seeded.app_paths)
    try:
        before = database_state(service)
        with rehearse(service.engine):
            service.approve(seeded.source_path, seeded.candidate_id, lock_title=True)
            inside = service._review_queue_item(seeded.source_path)
            with service.session_factory.begin() as session:
                session.execute(
                    text("UPDATE inventory_records SET unresolved_reason = 'rehearsed'")
                )
            with service.session_factory() as session:
                reason = session.scalar(select(InventoryRecordModel.unresolved_reason))
        after = database_state(service)
    finally:
        service.close()
    assert inside is not None and inside.review_state == "approved"
    assert reason == "rehearsed"
    assert after == before


def test_a_write_that_bypasses_the_rehearsal_is_refused(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-escape")
    service = AutomationService.open(seeded.app_paths)
    try:
        before = database_state(service)
        with (
            rehearse(service.engine),
            pytest.raises(RehearsalWriteError),
            service.engine.begin() as connection,
        ):
            connection.execute(text("UPDATE inventory_records SET unresolved_reason = 'escaped'"))
        after = database_state(service)
    finally:
        service.close()
    assert after == before


def test_a_rehearsal_is_only_this_threads(tmp_path: Path) -> None:
    import threading

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-threads")
    service = AutomationService.open(seeded.app_paths)
    marker = uuid.uuid4().hex
    try:
        with rehearse(service.engine):

            def other() -> None:
                with service.session_factory.begin() as session:
                    session.execute(
                        text("UPDATE inventory_records SET unresolved_reason = :marker"),
                        {"marker": marker},
                    )

            # Another thread's session is an ordinary one: its commit is kept (it waits for the
            # rehearsal's write lock only if the rehearsal wrote, which it did not here).
            worker = threading.Thread(target=other)
            worker.start()
            worker.join(timeout=30)
        with service.session_factory() as session:
            kept = session.scalar(select(InventoryRecordModel.unresolved_reason))
    finally:
        service.close()
    assert kept == marker

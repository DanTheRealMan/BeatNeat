"""0.7.82 part A (roadmap item 26): resumable tranche jobs.

``library.tranche.execute`` runs a reviewed decisions document end to end: freeze, pilot
decisions and write, verification and gate, the rest in planned Full Auto batches, Plex, finish,
unwritten check, one receipt (replacing a separate tranche-write script and its helpers, workflow
findings W1-W3, W5, W9, W10, W16). Every test uses the synthetic UAT seed (three researched
copies of one track), fakes for artwork, Plex and providers, and a temporary database.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.unit.automation.test_v0737_reviewed_artwork_evidence import _second_track
from tests.unit.automation.test_v0782_full_auto_plan import (
    assert_plan_matches,
    database_state,
    enable,
)

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.automation.tranche_operations import STEPS, TrancheOperations, _Context, _Stop
from beatneat.db.tranche_repository import TrancheJobRepository

RELEASE = "87654321-4321-4321-8321-cba987654321"  # the synthetic research's release
UNOFFERED = "11111111-2222-4333-8444-555555555555"
TOKEN = "tranche-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Library:
    """A sandbox with three researched tracks and a Full Auto that never leaves the machine."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        self.monkeypatch = monkeypatch
        self.seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
        self.service = AutomationService.open(self.seeded.app_paths)
        enable(self.service, self.seeded, monkeypatch)
        self.paths = [
            self.seeded.source_path,
            _second_track(self.service, self.seeded, "B"),
            _second_track(self.service, self.seeded, "C"),
        ]
        self.executes: list[list[str]] = []
        original = self.service.execute_full_auto

        def counted(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
            self.executes.append([str(path) for path in paths])
            return original(paths, **kwargs)

        monkeypatch.setattr(self.service, "execute_full_auto", counted)

    def close(self) -> None:
        self.service.close()

    def items(self) -> list[dict[str, Any]]:
        return [
            {
                "path": str(self.paths[0]),
                "decision": "candidate",
                "release_id": RELEASE,
                "note": "The first release.",
            },
            {"path": str(self.paths[1]), "decision": "automatic"},
            {"path": str(self.paths[2]), "decision": "keep", "note": "The tags are right."},
        ]

    def run(self, items: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
        preview = self.service.preview_tranche(items, name=options.pop("name", "test"))
        assert preview["problems"] == [], preview["problems"]
        return self.service.execute_tranche(
            items, confirmation_id=preview["confirmation_id"], name=preview["name"], **options
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "tranche")
    try:
        yield opened
    finally:
        opened.close()


def _by_index(document: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["index"]): item for item in document["items"]}


def test_a_tranche_runs_end_to_end_and_keeps_one_receipt(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})
    before = {path: _sha(path) for path in library.paths}

    result = library.run(library.items())

    assert result["status"] == "completed", result
    assert [result["steps"][step]["status"] for step in STEPS] == ["completed"] * len(STEPS)
    items = _by_index(result)
    # The pilot: one item, taken in turn from the decision kinds (the candidate comes first).
    assert [index for index, item in items.items() if item["pilot"]] == [0]
    assert items[0]["state"] == "written" and items[0]["outcome"] == "applied"
    assert items[0]["verification"] == "passed"
    assert items[0]["detail"]["recorded"][0]["kind"] == "candidate"
    assert items[2]["state"] == "not_written" and items[2]["outcome"] == "reviewer_kept"
    # Files the decisions did not write are byte for byte what was frozen.
    for index in (1, 2):
        if items[index]["state"] != "written":
            assert items[index]["unwritten_check"] == "unchanged"
            assert _sha(library.paths[index]) == before[library.paths[index]]
    assert _sha(library.paths[0]) != before[library.paths[0]]
    receipt = result["receipt"]
    assert receipt["item_count"] == 3
    assert receipt["written_count"] == sum(item["state"] == "written" for item in items.values())
    assert receipt["pilot"]["gate"]["result"] == "passed"
    assert receipt["by_decision"]["keep"] == {"reviewer_kept": 1}
    assert receipt["unwritten_check"]["unchanged"] >= 1
    # The decisions are durable reviewer decisions bound to the tracks by release, not candidate.
    decisions = library.service.list_reviewer_decisions()["items"]
    candidate = next(item for item in decisions if item["kind"] == "candidate")
    assert candidate["release_id"] == RELEASE
    assert {item["kind"] for item in decisions} == {"candidate", "keep"}
    listed = library.service.list_tranches()
    assert listed["total"] == 1 and listed["items"][0]["status"] == "completed"


def test_the_gate_stops_a_failed_pilot_and_continue_after_gate_finishes_it(
    library: Library,
) -> None:
    items = library.items()
    # The reviewer named a release research does not offer: the decision cannot be recorded.
    items[1] = {
        "path": str(library.paths[1]),
        "decision": "candidate",
        "release_id": UNOFFERED,
        "note": "A release research never offered.",
        "pilot": True,
    }
    before = _sha(library.paths[0])

    stopped = library.run(items)

    assert stopped["status"] == "gate_failed" and stopped["stop_reason"] == "gate"
    gate = stopped["steps"]["gate"]
    assert gate["status"] == "gate_failed"
    assert gate["summary"]["failure_count"] == 1 and gate["summary"]["result"] == "failed"
    pilot = _by_index(stopped)[1]
    assert pilot["state"] == "failed" and pilot["verification"] == "failed"
    # Nothing after the gate ran: the rest is neither recorded nor written.
    assert _by_index(stopped)[0]["state"] == "pending"
    assert _sha(library.paths[0]) == before

    finished = library.service.execute_tranche(
        tranche_id=stopped["tranche_id"], continue_after_gate=True
    )

    assert finished["status"] == "completed"
    assert finished["steps"]["gate"]["summary"]["result"] == "overridden"
    assert _by_index(finished)[0]["state"] == "written"
    assert finished["receipt"]["attention_count"] >= 1


def test_stop_after_pilot_pauses_after_a_passing_gate(library: Library) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})
    paused = library.run(library.items(), stop_after_pilot=True)
    assert paused["status"] == "paused" and paused["stop_reason"] == "pilot_review"
    assert paused["steps"]["gate"]["status"] == "completed"
    assert paused["steps"]["record"]["status"] == "pending"
    resumed = library.service.execute_tranche(tranche_id=paused["tranche_id"])
    assert resumed["status"] == "completed"


def test_a_paused_job_resumes_without_writing_a_track_twice(library: Library) -> None:
    """The three tracks are one album: part B's planner puts them in one Full Auto batch. A pause
    stops Full Auto between tracks; the resume writes only the tracks not reached."""

    library.service.update_settings({"tranche_pilot_size": 0})
    items = library.items()
    items[2] = {"path": str(library.paths[2]), "decision": "automatic"}
    started: list[str] = []
    stop = [True]

    def progress(done: int, _total: int, message: str | None) -> None:
        # Full Auto's progress names the track it starts with the number already completed.
        if done >= 1 and message and message.startswith("rest: "):
            started.append(message)

    def cancelled() -> bool:
        return stop[0] and len(started) >= 1

    paused = library.run(items, is_cancelled=cancelled, progress=progress)

    assert paused["status"] == "paused" and paused["stop_reason"] == "stopped"
    assert paused["cancelled"] is True
    assert len(library.executes) == 1 and len(library.executes[0]) == 3
    assert paused["steps"]["write"]["status"] == "stopped"
    reached = [item for item in paused["items"] if item["outcome"] is not None]
    assert len(reached) == 1
    assert sum(item["state"] == "recorded" for item in paused["items"]) == 2

    stop[0] = False
    finished = library.service.execute_tranche(tranche_id=paused["tranche_id"])

    assert finished["status"] == "completed"
    # The resume plans and writes only the two tracks the pause left; the first is not redone.
    assert len(library.executes) == 2 and len(library.executes[1]) == 2
    assert reached[0]["current_path"] not in library.executes[1]
    assert all(item["outcome"] is not None for item in finished["items"])
    assert finished["steps"]["gate"]["summary"] == {"result": "no_pilot"}


def test_a_job_resumes_after_a_failure_in_another_server_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "tranche-restart")
    try:
        library.service.update_settings({"tranche_pilot_size": 0})
        items = library.items()
        items[2] = {"path": str(library.paths[2]), "decision": "automatic"}

        def stopped(_paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("the server stopped")

        monkeypatch.setattr(library.service, "execute_full_auto", stopped)
        with pytest.raises(RuntimeError, match="the server stopped"):
            library.run(items)
        tranche_id = library.service.list_tranches()["items"][0]["tranche_id"]
        failed = library.service.get_tranche(tranche_id)
        assert failed["status"] == "failed" and failed["error"]["step"] == "write"
        assert all(item["state"] in {"recorded", "not_written"} for item in failed["items"])
    finally:
        library.close()

    restarted = AutomationService.open(library.seeded.app_paths)
    try:
        enable(restarted, library.seeded, monkeypatch)
        calls: list[list[Path]] = []
        original_restarted = restarted.execute_full_auto

        def counted(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
            calls.append(list(paths))
            return original_restarted(paths, **kwargs)

        monkeypatch.setattr(restarted, "execute_full_auto", counted)
        finished = restarted.execute_tranche(tranche_id=tranche_id)
    finally:
        restarted.close()

    assert finished["status"] == "completed"
    # One planned batch (one album) written once after the restart; the finished steps kept.
    assert len(calls) == 1 and len(calls[0]) == 3
    assert finished["steps"]["freeze"]["started_at"] == failed["steps"]["freeze"]["started_at"]
    attempts = [item["detail"].get("write_attempts") for item in finished["items"]]
    assert sorted(value for value in attempts if value is not None) == [2, 2, 2]


def test_a_file_changed_since_the_review_is_skipped_and_reported(library: Library) -> None:
    # In a pilot the changed file fails the gate; here it is outside it.
    library.service.update_settings({"tranche_pilot_size": 0})
    items = library.items()
    items[1] = {**items[1], "sha256": "0" * 64}

    result = library.run(items)

    changed = _by_index(result)[1]
    assert changed["state"] == "skipped"
    assert changed["outcome"] == "source_changed_since_review"
    assert changed["detail"]["current_sha256"] == _sha(library.paths[1])
    assert changed["unwritten_check"] == "changed"
    assert all(str(library.paths[1]) not in batch for batch in library.executes)
    attention = {entry["index"]: entry for entry in result["receipt"]["attention"]}
    assert "source_changed_since_review" in attention[1]["reasons"]


def test_the_same_document_again_reports_its_completed_job(library: Library) -> None:
    first = library.run(library.items())
    again = library.service.execute_tranche(library.items(), name="test")
    assert again["already_completed"] is True
    assert again["tranche_id"] == first["tranche_id"]
    assert library.service.list_tranches()["total"] == 1


def test_a_candidate_id_is_bound_as_its_release(library: Library) -> None:
    candidate_id = library.service.list_review(limit=10)["items"][0]["top_candidate_id"]
    items = [
        {
            "path": str(library.seeded.source_path),
            "decision": "candidate",
            "candidate_id": candidate_id,
        }
    ]
    preview = library.service.preview_tranche(items)
    assert preview["problems"] == []
    assert preview["items"][0]["release_id"] == RELEASE


def test_problems_refuse_the_document(library: Library) -> None:
    items = [
        {"path": str(library.paths[0]), "decision": "candidate"},
        {"path": str(library.paths[1]), "decision": "unknown"},
        {"path": str(library.paths[0]), "decision": "keep"},
        {"path": str(library.paths[2].with_name("missing.mp3")), "decision": "keep"},
        {"path": str(library.paths[2]), "decision": "keep", "values": {"album": "A"}},
    ]
    preview = library.service.preview_tranche(items)
    problems = {problem["index"]: problem["problem"] for problem in preview["problems"]}
    assert set(problems) == {0, 1, 2, 3, 4}
    assert "release_id" in problems[0]
    assert "decision must be one of" in problems[1]
    assert "same track as item 0" in problems[2]
    assert "Unknown inventory path" in problems[3]
    assert preview["confirmation_id"] is None
    with pytest.raises(ValueError, match="has problems"):
        library.service.execute_tranche(items, confirmation_id="x")


def test_a_wrong_confirmation_is_refused(library: Library) -> None:
    with pytest.raises(ValueError, match="confirmation does not match"):
        library.service.execute_tranche(library.items(), confirmation_id="0" * 64)
    assert library.service.list_tranches()["total"] == 0


def test_a_renamed_file_is_followed_by_its_track(library: Library) -> None:
    library.service.update_settings({"path_update_mode": "standardized", "tranche_pilot_size": 0})
    result = library.run(library.items()[:1])
    item = _by_index(result)[0]
    assert item["state"] == "written"
    assert Path(item["current_path"]).name == "MP3 Cleaner UAT - Synthetic Verified Title.mp3" or (
        Path(item["current_path"]) != library.paths[0]
    )
    assert Path(item["current_path"]).exists()
    # The document's old path still names the track (the path history).
    preview = library.service.preview_tranche(
        [{"path": str(library.paths[0]), "decision": "keep", "note": "Right now."}], name="again"
    )
    assert preview["problems"] == []
    assert preview["items"][0]["current_path"] == item["current_path"]


def test_a_tranche_runs_as_an_operation_run(library: Library) -> None:
    preview = library.service.preview_tranche(library.items(), name="run")
    run = library.service.invoke(
        "operations.runs.submit",
        {
            "operation": "library.tranche.execute",
            "arguments": {
                "items": library.items(),
                "confirmation_id": preview["confirmation_id"],
                "name": "run",
            },
        },
    )
    assert run["status"] == "completed", run
    assert run["result"]["status"] == "completed"
    tranche_id = run["result"]["tranche_id"]
    assert (
        library.service.invoke("library.tranche.get", {"tranche_id": tranche_id})["receipt"][
            "item_count"
        ]
        == 3
    )


def test_the_plex_step_checks_and_resynchronizes_with_part_b(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"tranche_pilot_size": 0})

    def stop_at_plex(_self: Any, _context: Any) -> dict[str, Any]:
        raise _Stop("stopped")

    with monkeypatch.context() as patched:
        patched.setattr(TrancheOperations, "_step_plex", stop_at_plex)
        result = library.run(library.items()[:2])
    assert result["status"] == "paused" and result["step"] == "plex"
    tranche_id = result["tranche_id"]
    # Full Auto's own Plex pass (off here) left both written files unverified.
    with library.service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE tranche_job_items SET state = 'written', detail_document = "
                "json_set(detail_document, '$.full_auto.plex_review_required', json('true')) "
                "WHERE tranche_id = :id"
            ),
            {"id": tranche_id},
        )
    settings = library.service._settings().model_copy(
        update={"plex_enabled": True, "plex_sync_mode": "automatic"}
    )
    monkeypatch.setattr(library.service, "_settings", lambda: settings)
    checked: list[list[str]] = []
    resynced: list[list[str]] = []

    def plex_check(paths: list[Path], **_kwargs: Any) -> dict[str, Any]:
        checked.append([str(path) for path in paths])
        return {
            "items": [
                {"requested_path": str(path), "path": str(path), "status": "different"}
                for path in paths
            ],
            "not_in_plex_folders": [],
        }

    class _Engine:
        @staticmethod
        def resync_paths(paths: list[str], **_kwargs: Any) -> dict[str, Any]:
            resynced.append(list(paths))
            return {"status": "completed", "verification": {"remaining_paths": []}}

    monkeypatch.setattr(library.service, "plex_check", plex_check)
    monkeypatch.setattr(library.service, "_plex_check", lambda: _Engine())
    operations = TrancheOperations(library.service)
    summary = operations._step_plex(
        _Context(
            tranche_id=tranche_id,
            settings={},
            continue_after_gate=False,
            stop_after_pilot=False,
            progress=None,
            is_cancelled=None,
        )
    )
    # Part B's check found both written files different; the paced re-sync engine re-synced
    # them and its own check found nothing left.
    assert summary["status"] == "checked" and summary["synchronized"] == 2
    assert summary["resynchronized"] == 2 and summary["resync_status"] == "completed"
    assert len(checked) == 1 and len(checked[0]) == 2
    assert len(resynced) == 1 and len(resynced[0]) == 2
    with library.service.session_factory() as session:
        items = TrancheJobRepository(session).items(tranche_id)
    assert {item.detail["plex"]["status"] for item in items} == {"synchronized"}
    assert all(item.detail["plex"]["resynchronized"] for item in items)


def test_a_completed_job_and_its_items_never_change(library: Library) -> None:
    result = library.run(library.items()[:1])
    with (
        pytest.raises(IntegrityError, match="never changes"),
        library.service.session_factory.begin() as session,
    ):
        session.execute(
            text("UPDATE tranche_jobs SET name = 'x' WHERE tranche_id = :id"),
            {"id": result["tranche_id"]},
        )


# ---- interfaces ----------------------------------------------------------------------------------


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


@pytest.mark.allow_loopback
def test_every_interface_plans_previews_runs_and_reads_a_tranche(library: Library) -> None:
    items = library.items()
    server = create_mcp_server(library.service)
    with TestClient(create_api_app(library.service, api_token=TOKEN)) as client:
        plan = client.post(
            "/v1/library/full-auto/plan",
            json={"paths": [str(path) for path in library.paths]},
            headers=HEADERS,
        )
        assert plan.status_code == 200, plan.text
        assert plan.json()["count"] == 3
        planned = _tool(server, "library_full_auto_plan", {"paths": [str(library.paths[0])]})
        assert planned["items"][0]["path"] == str(library.paths[0])

        preview = client.post(
            "/v1/library/tranche/preview", json={"items": items, "name": "api"}, headers=HEADERS
        )
        assert preview.status_code == 200, preview.text
        refused = client.post(
            "/v1/library/tranche/execute",
            json={"items": items, "confirmation_id": "wrong", "name": "api"},
            headers=HEADERS,
        )
        assert refused.status_code == 400
        executed = client.post(
            "/v1/library/tranche/execute",
            json={
                "items": items,
                "confirmation_id": preview.json()["confirmation_id"],
                "name": "api",
            },
            headers=HEADERS,
        )
        assert executed.status_code == 200, executed.text
        tranche_id = executed.json()["tranche_id"]
        got = client.post(
            "/v1/library/tranche/get",
            json={"tranche_id": tranche_id, "items_limit": 1},
            headers=HEADERS,
        )
        assert got.status_code == 200 and got.json()["items_returned"] == 1
        listed = client.post("/v1/library/tranche/list", json={}, headers=HEADERS)
        assert listed.json()["total"] == 1
    mcp_preview = _tool(server, "library_tranche_preview", {"items": items, "name": "api"})
    assert mcp_preview["existing_tranche"]["tranche_id"] == tranche_id
    assert _tool(server, "library_tranche_get", {"tranche_id": tranche_id})["status"] == "completed"
    assert _tool(server, "library_tranche_list", {})["total"] == 1
    again = _tool(server, "library_tranche_execute", {"tranche_id": tranche_id})
    assert again["status"] == "completed"


def test_the_plan_of_a_batch_is_what_execute_does(library: Library) -> None:
    """Roadmap 25 on a batch: three researched tracks, one with a reviewer's keep, planned and then
    written by the real Full Auto; the plan wrote nothing and matches every track."""

    library.service.record_reviewer_decision(library.paths[2], kind="keep", note="Right.")
    before = {path: _sha(path) for path in library.paths}
    state = database_state(library.service)

    plan = library.service.plan_full_auto(list(library.paths))

    assert {path: _sha(path) for path in library.paths} == before
    assert database_state(library.service) == state
    preview = library.service.preview_full_auto(list(library.paths))
    result = library.service.execute_full_auto(
        list(library.paths), confirmation_id=str(preview["confirmation_id"])
    )
    planned = {item["path"]: item for item in plan["items"]}
    for executed in result["items"]:
        assert_plan_matches(planned[executed["path"]], executed)
    assert planned[str(library.paths[2])]["expected_outcome"] == "reviewer_kept"
    assert sum(plan["counts"]["tier"].values()) == 3

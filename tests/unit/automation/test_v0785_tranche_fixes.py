"""0.7.85: findings of the tranche job's first real use.

(a) a ``library.tranche.execute`` run submitted through ``operations.runs.submit`` starts with
the confirmation of a clean preview, and one submitted without a confirmation (the null of a
preview that listed problems) is refused at submit with the reason, never "does not match";
(b) candidate decisions whose candidate names no MusicBrainz release (a written twin, a Discogs
proof, ``discogs-release-N``) are recorded as the candidate's own values with the candidate as
evidence; (c) ``lock_title`` / ``lock_artist`` ... name the ``title`` / ``artist`` locks;
(d) the receipt says what Full Auto's attention on a written track was.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

from beatneat.automation.api import create_api_app
from beatneat.automation.reviewer_decision_operations import lock_name
from beatneat.automation.tranche_operations import MISSING_CONFIRMATION, full_auto_attention
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

TOKEN = "tranche-0785"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "tranche-0785")
    try:
        yield opened
    finally:
        opened.close()


def _record_id(library: Library, path: Path) -> int:
    with library.service.session_factory() as session:
        record = (
            session.query(InventoryRecordModel)
            .filter(InventoryRecordModel.normalized_path == normalize_path(path))
            .one()
        )
        return int(record.id)


def _add_candidate(library: Library, path: Path, **fields: Any) -> str:
    """A research candidate of the track at ``path`` copied from its current lead."""

    record_id = _record_id(library, path)
    with library.service.session_factory.begin() as session:
        lead = (
            session.query(IdentificationCandidateModel)
            .filter(IdentificationCandidateModel.inventory_record_id == record_id)
            .order_by(IdentificationCandidateModel.rank)
            .first()
        )
        assert lead is not None
        candidate_id = str(uuid.uuid4())
        values = {
            column.name: getattr(lead, column.name)
            for column in IdentificationCandidateModel.__table__.columns
        }
        values.update(
            {
                "id": candidate_id,
                "rank": int(lead.rank) + 10,
                "status": "proposed",
                "retrieved_at": datetime.now(UTC),
                "provider_recording_id": None,
                **fields,
            }
        )
        session.add(IdentificationCandidateModel(**values))
    return candidate_id


# ---- (a) a tranche submitted as an operation run ----------------------------------------------


@pytest.mark.allow_loopback
def test_a_tranche_submitted_as_a_run_with_a_previews_confirmation_starts(
    library: Library,
) -> None:
    """The server's path: HTTP's generic route, background runs (``serve``), the clean
    preview's confirmation."""

    library.service.update_settings({"tranche_pilot_size": 1})
    library.service.operation_runs.serve()
    items = library.items()
    with TestClient(create_api_app(library.service, api_token=TOKEN)) as client:
        preview = client.post(
            "/v1/operations/library.tranche.preview",
            json={"arguments": {"items": items, "name": "group-31"}},
            headers=HEADERS,
        )
        assert preview.status_code == 200, preview.text
        confirmation = preview.json()["confirmation_id"]
        assert isinstance(confirmation, str) and len(confirmation) == 64
        submitted = client.post(
            "/v1/operations/operations.runs.submit",
            json={
                "arguments": {
                    "operation": "library.tranche.execute",
                    "arguments": {
                        "items": items,
                        "name": "group-31",
                        "confirmation_id": confirmation,
                    },
                }
            },
            headers=HEADERS,
        )
        assert submitted.status_code == 200, submitted.text
        run_id = submitted.json()["run_id"]
        finished: dict[str, Any] = {}
        for _ in range(60):
            finished = client.post(
                "/v1/operations/operations.runs.get",
                json={"arguments": {"run_id": run_id, "wait_seconds": 5}},
                headers=HEADERS,
            ).json()
            if finished["status"] not in {"queued", "running"}:
                break
    assert finished["status"] == "completed", finished.get("error")
    assert finished["result"]["status"] == "completed"
    assert finished["result"]["receipt"]["item_count"] == 3


@pytest.mark.allow_loopback
def test_a_run_without_a_confirmation_is_refused_at_submit_with_the_reason(
    library: Library,
) -> None:
    """The first run: the confirmation of a preview that listed problems (null)."""

    with TestClient(create_api_app(library.service, api_token=TOKEN)) as client:
        for confirmation in (None, ""):
            refused = client.post(
                "/v1/operations/operations.runs.submit",
                json={
                    "arguments": {
                        "operation": "library.tranche.execute",
                        "arguments": {
                            "items": library.items(),
                            "name": "group-31",
                            "confirmation_id": confirmation,
                        },
                    }
                },
                headers=HEADERS,
            )
            assert refused.status_code == 400
            assert "needs a confirmation from a preview" in refused.json()["detail"]
    assert library.service.list_operation_runs()["total"] == 0
    # A direct call says the same, not "does not match".
    with pytest.raises(ValueError, match="needs a confirmation from a preview"):
        library.service.execute_tranche(library.items(), name="group-31")
    assert MISSING_CONFIRMATION.startswith("A new tranche job needs a confirmation")


def test_a_wrong_confirmation_names_the_document(library: Library) -> None:
    preview = library.service.preview_tranche(library.items(), name="named")
    with pytest.raises(ValueError, match=preview["document_sha256"]):
        library.service.execute_tranche(library.items(), name="named", confirmation_id="0" * 64)


def test_a_resume_by_tranche_id_needs_no_confirmation_at_submit(library: Library) -> None:
    result = library.run(library.items()[:1])
    run = library.service.invoke(
        "operations.runs.submit",
        {
            "operation": "library.tranche.execute",
            "arguments": {"tranche_id": result["tranche_id"]},
        },
    )
    assert run["status"] == "completed", run


# ---- (b) candidates that are no MusicBrainz release ------------------------------------------


def test_a_written_twin_candidate_is_recorded_as_its_values_with_the_candidate_as_evidence(
    library: Library,
) -> None:
    path = library.paths[0]
    twin = _add_candidate(
        library,
        path,
        provider="written-twin",
        provider_release_id=None,
        release_group_id=None,
        album="The Twin's Album",
        album_artist="The Twin Artist",
        release_date="1961-09-25",
        original_release_date="1961-09-25",
        release_track_number=None,
        release_track_total=None,
        release_disc_number=None,
        release_disc_total=None,
        source_url=None,
    )
    items = [
        {
            "path": str(path),
            "decision": "candidate",
            "candidate_id": twin,
            "locks": ["lock_title"],
            "note": "The byte-identical twin was written the same way.",
        }
    ]

    library.service.update_settings({"tranche_pilot_size": 0})
    preview = library.service.preview_tranche(items, name="twin")

    assert preview["problems"] == [], preview["problems"]
    item = preview["items"][0]
    assert item["decision"] == "values" and item["converted_from"] == "candidate"
    assert item["evidence"]["provider"] == "written-twin"
    assert item["evidence"]["candidate_id"] == twin
    result = library.service.execute_tranche(
        items, name="twin", confirmation_id=preview["confirmation_id"]
    )
    assert result["status"] == "completed", result
    decisions = library.service.list_reviewer_decisions()["items"]
    values = next(entry for entry in decisions if entry["kind"] == "values")
    assert values["values"]["album"] == "The Twin's Album"
    assert values["values"]["album_artist"] == "The Twin Artist"
    assert values["values"]["date"] == "1961-09-25"
    # The title lock (named lock_title) keeps the file's title: no title value.
    assert "title" not in values["values"] and values["locks"] == ["title"]
    assert values["evidence"]["provider"] == "written-twin"
    assert values["evidence"]["candidate_id"] == twin


def test_reviewed_candidate_values_keep_the_file_date_when_the_source_knows_less(
    library: Library,
) -> None:
    path = library.paths[0]
    inventory_id = _record_id(library, path)
    with library.service.session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, inventory_id)
        assert inventory is not None
        inventory.date = "1987-11-01"
    proof = _add_candidate(
        library,
        path,
        provider="discogs-release-proof",
        provider_release_id="discogs-release-12345",
        release_date="1987",
        original_release_date="1987",
    )
    preview = library.service.preview_tranche(
        [{"path": str(path), "decision": "candidate", "candidate_id": proof}],
        name="date precision",
    )
    assert preview["problems"] == [], preview["problems"]
    converted = preview["items"][0]
    assert converted["decision"] == "values"
    assert "date" not in converted["values"]


def test_a_discogs_proof_is_bound_by_its_candidate_or_its_discogs_release(
    library: Library,
) -> None:
    path = library.paths[1]
    proof = _add_candidate(
        library,
        path,
        provider="discogs-release-proof",
        provider_release_id="discogs-release-10318571",
        release_group_id=None,
        album="Pretty Paper / Beautiful Dreamer",
        album_artist="Roy Orbison",
        release_date="1963",
        original_release_date="1963",
        source_url="https://www.discogs.com/release/10318571",
    )
    by_candidate = {
        "path": str(path),
        "decision": "candidate",
        "candidate_id": proof,
        "note": "The Discogs proof finds the 1963 Monument single.",
    }
    by_release = {**by_candidate, "release_id": "discogs-release-10318571"}
    by_release.pop("candidate_id")
    for item in (by_candidate, by_release):
        preview = library.service.preview_tranche([item], name="proof")
        assert preview["problems"] == [], preview["problems"]
        entry = preview["items"][0]
        assert entry["decision"] == "values" and "release_id" not in entry
        assert entry["evidence"]["provider_release_id"] == "discogs-release-10318571"
        assert entry["evidence"]["source_url"] == "https://www.discogs.com/release/10318571"
    # A release id no candidate of the track names is still refused.
    unknown = {**by_release, "release_id": "discogs-release-1"}
    preview = library.service.preview_tranche([unknown], name="proof")
    assert "MusicBrainz id (a UUID) or the release" in preview["problems"][0]["problem"]
    # A MusicBrainz candidate is still bound as its release.
    assert library.service.preview_tranche(library.items()[:1])["items"][0]["release_id"] == (
        RELEASE
    )


# ---- (c) lock names -------------------------------------------------------------------------


def test_lock_flag_names_are_aliases_of_the_lock_fields(library: Library) -> None:
    assert lock_name("lock_title") == "title"
    assert lock_name("lock_artist") == "artist"
    assert lock_name("LOCK_Album") == "album"
    assert lock_name("lock_unknown") == "lock_unknown"
    items = [
        {
            "path": str(library.paths[0]),
            "decision": "candidate",
            "release_id": RELEASE,
            "locks": ["lock_artist", "lock_filename"],
            "note": "The duet's credit stays.",
        }
    ]
    preview = library.service.preview_tranche(items)
    assert preview["problems"] == [], preview["problems"]
    recorded = library.service.record_reviewer_decision(
        library.paths[0],
        kind="candidate",
        note="The duet's credit stays.",
        release_id=RELEASE,
        locks=["lock_artist"],
    )
    assert recorded["decision"]["locks"] == ["artist"]
    with pytest.raises(ValueError, match="Unknown lock"):
        library.service.record_reviewer_decision(
            library.paths[0],
            kind="candidate",
            note="x",
            release_id=RELEASE,
            locks=["lock_mood"],
        )


# ---- (d) what the attention was -------------------------------------------------------------


def test_full_auto_attention_names_its_cause() -> None:
    entry = {
        "requires_attention": True,
        "release_position_review_required": True,
        "release_position_review": {
            "message": "The approved values clear the track number 8 of 20; check it."
        },
        "warnings": [
            "The approved values clear the track number 8 of 20; check it.",
            "A note nothing else explains.",
        ],
    }
    causes = full_auto_attention(entry)
    assert causes[0] == {
        "code": "release_position_review",
        "message": "The approved values clear the track number 8 of 20; check it.",
    }
    assert causes[1] == {"code": "other", "message": "A note nothing else explains."}
    assert full_auto_attention({"requires_attention": True, "outcome_reason": "Held."}) == [
        {"code": "outcome", "message": "Held."}
    ]


def test_the_receipt_says_what_full_autos_attention_was(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = library.service.execute_full_auto_batches

    def flagged(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = original(*args, **kwargs)
        for item in result.get("items") or []:
            if item.get("applied"):
                item["requires_attention"] = True
                item["release_position_review_required"] = True
                item["release_position_review"] = {"message": "Check the track number."}
                item.setdefault("warnings", []).append("Check the track number.")
        return result

    monkeypatch.setattr(library.service, "execute_full_auto_batches", flagged)
    library.service.update_settings({"tranche_pilot_size": 0})
    result = library.run(library.items()[:1])
    attention = result["receipt"]["attention"]
    assert attention, result["receipt"]
    assert attention[0]["reasons"][0] == "full_auto_release_position_review"
    assert "full_auto_attention" not in attention[0]["reasons"]
    assert attention[0]["full_auto_attention"][0] == {
        "code": "release_position_review",
        "message": "Check the track number.",
    }
    assert all(cause["message"] for cause in attention[0]["full_auto_attention"])

"""The shared Review contracts Review in a browser added (0.8.62, T0913): review.queue.page,
the decision precondition and review.reject.batch, on every transport."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from beatneat.application.review_preconditions import ReviewChanged
from beatneat.automation.api import create_api_app
from beatneat.automation.interface_map import mcp_tools
from beatneat.db.models import ReviewDecisionModel

from .conftest import TOKEN, Review

pytestmark = pytest.mark.allow_loopback
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _decisions(review: Review) -> int:
    with review.service.session_factory() as session:
        return int(session.scalar(select(func.count(ReviewDecisionModel.sequence))) or 0)


def _page(review: Review, **arguments: Any) -> dict[str, Any]:
    return review.service.invoke("review.queue.page", arguments)


def test_the_queue_page_operation_names_paths_and_preconditions(review: Review) -> None:
    page = _page(review, state="decide", limit=10)
    assert page["count"] == len(page["rows"]) >= 1
    row = page["rows"][0]
    assert row["path"] == str(review.seeded.source_path)
    assert row["candidate_id"]
    assert row["precondition"].startswith("p1.")
    assert "ref" not in row
    with pytest.raises(ValueError):
        _page(review, state="skipped")
    with pytest.raises(ValueError):
        _page(review, limit=101)
    counted = _page(review, state="all", include_counts=True)
    assert "counts" in counted


def test_a_matching_precondition_records_and_a_stale_one_refuses(review: Review) -> None:
    row = _page(review)["rows"][0]
    before = _decisions(review)
    review.service.invoke(
        "review.approve",
        {
            "path": row["path"],
            "candidate_id": row["candidate_id"],
            "precondition": row["precondition"],
        },
    )
    assert _decisions(review) == before + 1
    with pytest.raises(ReviewChanged):
        review.service.invoke(
            "review.reject",
            {
                "path": row["path"],
                "candidate_id": row["candidate_id"],
                "reason": "keep",
                "precondition": row["precondition"],
            },
        )
    assert _decisions(review) == before + 1
    with pytest.raises(ValueError):
        review.service.invoke(
            "review.unapprove", {"path": row["path"], "precondition": "not-a-precondition"}
        )


def test_without_a_precondition_the_earlier_behaviour_stays(review: Review) -> None:
    row = _page(review)["rows"][0]
    result = review.service.invoke(
        "review.reject", {"path": row["path"], "candidate_id": row["candidate_id"], "reason": "x"}
    )
    assert result["kept_unresolved"] is True


def test_keep_selected_as_is_is_one_transaction(review: Review) -> None:
    row = _page(review)["rows"][0]
    before = _decisions(review)
    selection = {
        "path": row["path"],
        "candidate_id": row["candidate_id"],
        "precondition": row["precondition"],
    }
    with pytest.raises(ValueError):
        review.service.invoke(
            "review.reject.batch", {"selections": [selection, selection], "reason": "x"}
        )
    with pytest.raises(ValueError):
        review.service.invoke(
            "review.reject.batch", {"selections": [selection] * 51, "reason": "x"}
        )
    stale = {**selection, "precondition": "p1." + "0" * 40}
    with pytest.raises(ReviewChanged):
        review.service.invoke("review.reject.batch", {"selections": [stale], "reason": "x"})
    assert _decisions(review) == before
    result = review.service.invoke(
        "review.reject.batch", {"selections": [selection], "reason": "x"}
    )
    assert result["kept_unresolved"] == 1
    assert _decisions(review) == before + 1


def test_the_http_api_answers_review_changed_with_409(review: Review) -> None:
    row = _page(review)["rows"][0]
    app = create_api_app(review.service, api_token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        page = client.post("/v1/review/queue/page", json={"state": "decide"}, headers=HEADERS)
        assert page.status_code == 200
        assert page.json()["rows"][0]["precondition"] == row["precondition"]
        approved = client.post(
            "/v1/review/approve",
            json={
                "path": row["path"],
                "candidate_id": row["candidate_id"],
                "precondition": row["precondition"],
            },
            headers=HEADERS,
        )
        assert approved.status_code == 200, approved.text
        late = client.post(
            "/v1/review/reject",
            json={
                "path": row["path"],
                "candidate_id": row["candidate_id"],
                "precondition": row["precondition"],
            },
            headers=HEADERS,
        )
        assert late.status_code == 409
        assert late.json()["detail"]["error"] == "review_changed"
        generic = client.post(
            "/v1/operations/review.unapprove",
            json={"arguments": {"path": row["path"], "precondition": row["precondition"]}},
            headers=HEADERS,
        )
        assert generic.status_code == 409
        batch = client.post(
            "/v1/review/reject/batch",
            json={
                "selections": [{"path": row["path"], "candidate_id": row["candidate_id"]}],
                "reason": "x",
            },
            headers=HEADERS,
        )
        assert batch.status_code == 409


def test_the_mcp_tools_carry_the_new_contracts(review: Review) -> None:
    tools = mcp_tools(review.service)
    for name in ("review_queue_page", "review_reject_batch"):
        assert name in tools
    for name in ("review_approve", "review_reject", "review_unapprove"):
        assert "precondition" in (tools[name].parameters or {}).get("properties", {})

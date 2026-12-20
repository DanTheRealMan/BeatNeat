"""Review in a browser end to end over its app (0.8.62, T0913): sign-in, sessions, CSRF,
escaping, opaque references, audit and revocation, on a synthetic sandbox."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from sqlalchemy import func, select, update

from beatneat.application.review_facets import CHANGES
from beatneat.automation.browser_review.app import COOKIE_NAME
from beatneat.automation.browser_review.sessions import authentication_generation
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel

from .conftest import ORIGIN, TOKEN, Review

pytestmark = pytest.mark.allow_loopback


def _decisions(review: Review) -> int:
    with review.service.session_factory() as session:
        return int(session.scalar(select(func.count(ReviewDecisionModel.sequence))) or 0)


def _first_row(review: Review, cookie: str, proof: str) -> dict[str, Any]:
    page = review.get("/review/api/queue?state=decide", cookie, proof)
    assert page.status_code == 200, page.text
    rows = page.json()["rows"]
    assert rows, page.json()
    return rows[0]


def test_the_exchange_sets_a_strict_http_only_cookie_scoped_to_review(review: Review) -> None:
    launch = review.runtime.launch("ipv4")
    code = launch["url"].split("#launch=", 1)[1]
    assert launch["url"].startswith(ORIGIN + "/review#launch=")
    response = review.client.post(
        "/review/session/exchange",
        json={"code": code, "nonce": review.nonce()},
        headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
    )
    assert response.status_code == 200
    header = next(
        item
        for item in response.headers.get_list("set-cookie")
        if item.startswith(COOKIE_NAME + "=")
    )
    attributes = {part.strip().split("=", 1)[0].casefold() for part in header.split(";")[1:]}
    assert {"httponly", "secure", "samesite", "path", "max-age"} <= attributes
    assert "samesite=strict" in header.casefold()
    assert "path=/review" in header.casefold()
    assert "domain" not in attributes
    body = response.json()
    assert set(body) == {"proof", "permissions", "replaced"}
    assert response.headers["cache-control"] == "no-store"
    # The code is single use.
    again = review.client.post(
        "/review/session/exchange",
        json={"code": code, "nonce": review.nonce()},
        headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
    )
    assert again.status_code == 401
    assert again.json()["error"] == "launch_expired"


def test_the_browser_change_filter_uses_the_shared_facets(review: Review) -> None:
    cookie, proof = review.sign_in()
    response = review.get("/review/api/session", cookie, proof)
    assert response.status_code == 200
    groups = {key: (label, facets) for key, label, facets in response.json()["facet_groups"]}
    assert groups[CHANGES.key] == (
        CHANGES.label,
        [[facet.key, facet.label] for facet in CHANGES.facets],
    )


def test_private_reads_need_the_cookie_and_the_proof(review: Review) -> None:
    cookie, proof = review.sign_in()
    assert review.get("/review/api/session", cookie, proof).status_code == 200
    for sent_cookie, sent_proof in ((None, None), (cookie, None), (None, proof), ("x", proof)):
        response = review.get("/review/api/session", sent_cookie, sent_proof)
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"
    # A stolen cookie alone still grants nothing, and did not end the session.
    assert review.get("/review/api/queue", cookie, None).status_code == 401
    assert review.get("/review/api/session", cookie, proof).status_code == 200


def test_the_shell_holds_no_library_text_and_no_credential(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    page = review.client.get("/review")
    assert page.headers["content-type"].startswith("text/html")
    assert row["title"] not in page.text
    assert TOKEN not in page.text
    assert authentication_generation(TOKEN) not in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["cache-control"] == "no-store"


def test_the_api_token_never_reaches_the_browser(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    bodies = [
        review.get("/review/api/session", cookie, proof).text,
        review.get("/review/api/queue", cookie, proof).text,
        review.get("/review/api/counts", cookie, proof).text,
        review.get(f"/review/api/rows/{row['ref']}", cookie, proof).text,
        review.get("/review/api/jobs", cookie, proof).text,
        review.client.get("/review").text,
    ]
    for body in bodies:
        assert TOKEN not in body
        assert authentication_generation(TOKEN) not in body


def test_rows_are_named_by_opaque_references_without_paths(review: Review) -> None:
    cookie, proof = review.sign_in()
    page = review.get("/review/api/queue?state=all", cookie, proof)
    text = page.text
    rows = page.json()["rows"]
    assert rows
    source = str(review.seeded.source_path)
    assert source not in text
    assert json.dumps(source)[1:-1] not in text
    assert str(review.seeded.media_directory) not in text
    for row in rows:
        assert "path" not in row and "candidate_id" not in row
        assert row["ref"].startswith("r") and "/" not in row["ref"] and "\\" not in row["ref"]
    detail = review.get(f"/review/api/rows/{rows[0]['ref']}", cookie, proof)
    assert detail.status_code == 200
    assert source not in detail.text
    assert review.get("/review/api/rows/r-not-a-ref", cookie, proof).status_code == 410


def test_full_paths_show_only_when_the_setting_is_on(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    assert row["file"] == review.seeded.source_path.name or "\\" not in row["file"][:3]
    review.settings(browser_review_full_paths=True)
    row = _first_row(review, cookie, proof)
    assert row["file"] == str(review.seeded.source_path)


def test_hostile_library_text_is_returned_as_data_only(review: Review) -> None:
    hostile = '<img src=x onerror=alert(1)><script>alert("x")</script>'
    with review.service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(title=hostile, album=hostile))
    cookie, proof = review.sign_in()
    page = review.get("/review/api/queue?state=all", cookie, proof)
    assert page.headers["content-type"].startswith("application/json")
    assert page.headers["x-content-type-options"] == "nosniff"
    rows = page.json()["rows"]
    detail = review.get(f"/review/api/rows/{rows[0]['ref']}", cookie, proof).json()
    assert any(field["now"] == hostile for field in detail["fields"])
    shell = review.client.get("/review").text
    assert "onerror" not in shell
    # The client only ever renders library values with textContent.
    script_name = review.runtime.assets["review.js"].name
    script = review.client.get(f"/review/assets/{script_name}").text
    assert "innerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "document.write" not in script
    assert "eval(" not in script


def test_a_post_from_another_origin_or_without_the_proof_records_nothing(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    before = _decisions(review)
    body = {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]}
    assert (
        review.post(
            "/review/api/decide", body, cookie, proof, origin="http://evil.example"
        ).status_code
        == 403
    )
    assert review.post("/review/api/decide", body, cookie, proof, origin=None).status_code == 403
    assert review.post("/review/api/decide", body, cookie, None).status_code == 401
    assert review.post("/review/api/decide", body, None, proof).status_code == 401
    form = review.client.post(
        "/review/api/decide",
        content="ref=x",
        headers={
            "Origin": ORIGIN,
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": f"{COOKIE_NAME}={cookie}",
            "X-Review-Proof": proof,
        },
    )
    assert form.status_code == 415
    assert _decisions(review) == before


def test_approve_and_undo_decision_round_trip(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    before = _decisions(review)
    approved = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["result"] == "approved"
    assert _decisions(review) == before + 1
    detail = review.get(f"/review/api/rows/{row['ref']}", cookie, proof).json()
    assert detail["approved"] is True
    undone = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "undo", "precondition": detail["precondition"]},
        cookie,
        proof,
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["result"] == "withdrawn"


def test_a_stale_precondition_is_refused_and_records_nothing(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    # Another view decides first.
    item = review.runtime.model.item(review.runtime.refs.row_id(row["ref"]))
    assert item is not None
    review.service.approve(review.seeded.source_path, item.top_candidate_id)
    before = _decisions(review)
    late = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "keep", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    assert late.status_code == 409
    assert late.json()["error"] == "review_changed"
    assert late.json()["message"] == (
        "This proposal changed while you were reviewing it. Read the updated proposal before "
        "deciding."
    )
    assert _decisions(review) == before


def test_a_decision_needs_a_precondition(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    response = review.post(
        "/review/api/decide", {"ref": row["ref"], "action": "approve"}, cookie, proof
    )
    assert response.status_code == 400
    forged = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": "p1." + "0" * 40},
        cookie,
        proof,
    )
    assert forged.status_code == 409


def test_view_only_sessions_cannot_decide(review: Review) -> None:
    review.settings(browser_review_mode="view_only")
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    assert row["precondition"]
    before = _decisions(review)
    response = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    assert response.status_code == 403
    assert _decisions(review) == before
    # Skip is a tab's own list: allowed when viewing.
    skipped = review.post(
        "/review/api/decide", {"ref": row["ref"], "action": "skip"}, cookie, proof
    )
    assert skipped.status_code == 200


def test_a_settings_change_ends_or_narrows_sessions(review: Review) -> None:
    cookie, proof = review.sign_in()
    review.settings(browser_review_mode="off")
    response = review.get("/review/api/session", cookie, proof)
    assert response.status_code == 401
    assert response.json()["error"] == "off"
    review.settings(browser_review_mode="decisions", browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    assert "jobs" in review.get("/review/api/session", cookie, proof).json()["permissions"]
    # 0.8.62 hardening: taking job control away ends the session (it would return with the
    # setting otherwise); a new sign-in has no job control.
    review.settings(browser_review_job_controls=False)
    ended = review.get("/review/api/session", cookie, proof)
    assert ended.status_code == 401 and ended.json()["error"] == "mode"
    cookie, proof = review.sign_in()
    assert "jobs" not in review.get("/review/api/session", cookie, proof).json()["permissions"]


def test_sign_out_revokes_and_clears_the_cookie(review: Review) -> None:
    cookie, proof = review.sign_in()
    response = review.post("/review/session/sign-out", {}, cookie, proof)
    assert response.status_code == 200
    cleared = " ".join(response.headers.get_list("set-cookie"))
    assert f"{COOKIE_NAME}=" in cleared and "max-age=0" in cleared.casefold()
    after = review.get("/review/api/session", cookie, proof)
    assert after.status_code == 401
    assert after.json()["error"] == "signed_out"


def test_sign_out_all_and_a_new_launch_replace_sessions(review: Review) -> None:
    first_cookie, first_proof = review.sign_in()
    launch = review.runtime.launch("ipv4")
    code = launch["url"].split("#launch=", 1)[1]
    replaced = review.client.post(
        "/review/session/exchange",
        json={"code": code, "nonce": review.nonce()},
        headers={
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"{COOKIE_NAME}={first_cookie}",
        },
    )
    assert replaced.json()["replaced"] is True
    old = review.get("/review/api/session", first_cookie, first_proof)
    assert old.json()["error"] == "replaced"
    assert old.json()["message"] == "Review was opened in another tab."
    cookie, proof = review.sign_in()
    assert review.runtime.sign_out_all()["signed_out"] >= 1
    assert review.get("/review/api/session", cookie, proof).json()["error"] == "revoked"


def test_a_launch_of_another_origin_needs_its_own_session(review: Review) -> None:
    launch = review.runtime.launch("ipv6")
    assert launch["origin"] == "http://[::1]:8767"
    code = launch["url"].split("#launch=", 1)[1]
    response = review.client.post(
        "/review/session/exchange",
        json={"code": code, "nonce": review.nonce()},
        headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
    )
    assert response.status_code == 401


def test_the_audit_names_targets_and_results_without_credentials(
    review: Review, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="beatneat.browser_review")
    cookie, proof = review.sign_in()
    row = _first_row(review, cookie, proof)
    review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    decisions = [
        record for record in caplog.records if record.getMessage() == "browser review decision"
    ]
    assert decisions
    record = decisions[-1]
    assert record.origin == ORIGIN  # type: ignore[attr-defined]
    assert record.result == "recorded"  # type: ignore[attr-defined]
    assert record.inventory_record_ids  # type: ignore[attr-defined]
    everything = " ".join(repr(vars(item)) for item in caplog.records)
    assert cookie not in everything
    assert proof not in everything
    assert TOKEN not in everything


def test_assets_are_an_explicit_list_with_hashed_names(review: Review) -> None:
    names = {asset.name for asset in review.runtime.assets.values()}
    for name in names:
        response = review.client.get(f"/review/assets/{name}")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert response.headers["x-content-type-options"] == "nosniff"
    for wrong in ("review.css", "..%2F..%2Fconfig.py", "review.html", "Barlow-OFL.txt"):
        assert review.client.get(f"/review/assets/{wrong}").status_code == 404
    css_name = review.runtime.assets["review.css"].name
    css = review.client.get(f"/review/assets/{css_name}").text
    assert "{{asset:" not in css
    assert "http://" not in css and "https://" not in css
    script = review.client.get(f"/review/assets/{review.runtime.assets['review.js'].name}").text
    assert "https://" not in script and "http://" not in script


def test_unknown_routes_and_methods_answer_plainly(review: Review) -> None:
    missing = review.client.get("/review/api/nothing")
    assert missing.status_code == 404
    assert missing.headers["content-security-policy"]
    assert review.client.get("/").status_code == 404
    assert review.client.get("/docs").status_code == 404
    assert review.client.get("/openapi.json").status_code == 404

"""Browser Apply is reachable only from the exact authenticated desktop-launched tab."""

import pytest
from fastapi.testclient import TestClient

from beatneat import __version__
from beatneat.automation.api import create_api_app
from beatneat.automation.browser_review.app import COOKIE_NAME
from beatneat.automation.desktop_server import DESKTOP_WRITER_HEADER, writer_binding
from beatneat.automation.desktop_versions import DESKTOP_VERSION_HEADER
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.writer_lease import WriterLease

from .conftest import ORIGIN, TOKEN, Review, _cookie_of

pytestmark = pytest.mark.allow_loopback


def test_guarded_apply_requires_the_native_launch_and_both_session_factors(review: Review) -> None:
    service = review.service
    seed = review.seeded
    review.settings(path_update_mode="keep_current", backup_strategy="full_file")
    review.settings(browser_review_apply_enabled=True, browser_review_apply_verification="desktop")
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert row is not None
    refs = [review.runtime.refs.row(row.inventory_record_id)]
    lease = WriterLease(service.engine, kind="automation API server", heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=lambda: {}, writes_in_flight=lambda: 0, report=lambda _: None
    )
    readiness.attach(lease)
    service.writer_readiness = readiness
    service.writer_lease = lease
    review.runtime._credential = lambda: review.runtime.store.generation
    assert lease.start()
    try:
        ordinary_cookie, ordinary_proof = review.sign_in()
        assert (
            review.post(
                "/review/api/apply/preview", {"refs": refs}, ordinary_cookie, ordinary_proof
            ).status_code
            == 403
        )

        launch = review.runtime.launch(desktop_apply=True)
        witness = launch["desktop_review"]
        code = launch["url"].split("#launch=", 1)[1]
        response = review.post(
            "/review/session/exchange", {"nonce": review.nonce(), "code": code}, None, None
        )
        assert response.status_code == 200
        cookie = response.cookies.get(COOKIE_NAME) or _cookie_of(response)
        proof = response.json()["proof"]
        assert witness not in response.text
        for denied in (
            review.post("/review/api/apply/preview", {"refs": refs}, cookie, None),
            review.post("/review/api/apply/preview", {"refs": refs}, None, proof),
            review.post(
                "/review/api/apply/preview", {"refs": refs}, cookie, proof, origin=ORIGIN + "1"
            ),
        ):
            assert denied.status_code in {401, 403}
        preview = review.post("/review/api/apply/preview", {"refs": refs}, cookie, proof)
        assert preview.status_code == 200, preview.text
        ref = preview.json()["preview"]
        assert (
            review.post("/review/api/apply/verify", {"preview": ref}, cookie, proof).status_code
            == 200
        )
        endpoint = "/v1/review-browser/apply/verification"
        authorization = {"Authorization": f"Bearer {TOKEN}"}
        native = {
            **authorization,
            DESKTOP_WRITER_HEADER: writer_binding(lease.holder),
            DESKTOP_VERSION_HEADER: __version__,
        }
        credentials = {"desktop_review": witness}
        api = create_api_app(service, api_token=TOKEN, browser_review=review.runtime)
        with TestClient(api, base_url="http://127.0.0.1:34568") as desktop:
            denied = desktop.post(endpoint, json=credentials, headers=authorization)
            assert denied.status_code == 403
            denied = desktop.post(endpoint, json=credentials, headers={**native, "Origin": ORIGIN})
            assert denied.status_code == 403
            unbound = desktop.post(endpoint, json={"desktop_review": "x" * 43}, headers=native)
            assert unbound.json() == {"pending": None}
            challenge = desktop.post(endpoint, json=credentials, headers=native).json()["pending"]
            assert challenge is not None and challenge["count"] == 1
            completed = desktop.post(
                endpoint,
                json={**credentials, "challenge": challenge["challenge"], "approved": True},
                headers=native,
            )
            assert completed.json() == {"pending": None}
        state = review.post("/review/api/apply/state", {"preview": ref}, cookie, proof)
        grant = state.json()["grant"]
        old = seed.source_path.read_bytes()
        body = {"preview": ref, "grant": grant, "retire_originals": False}
        confirmed = review.post("/review/api/apply/confirm", body, cookie, proof)
        assert confirmed.status_code == 200, confirmed.text
        assert (
            review.post("/review/api/apply/confirm", body, cookie, proof).json() == confirmed.json()
        )
        assert seed.source_path.read_bytes() != old
    finally:
        lease.stop()

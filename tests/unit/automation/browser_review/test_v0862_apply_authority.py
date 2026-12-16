"""One-use confirmation for browser Apply, with synthetic session and writer identities."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import UUID

import pytest

from beatneat.automation.browser_review.apply_authority import (
    ApplyAuthority,
    ApplyRefused,
    BrowserApplyStore,
)
from beatneat.automation.browser_review.sessions import BrowserSession


def session(identifier: str = "first") -> BrowserSession:
    return BrowserSession(
        session_id=identifier,
        origin="http://127.0.0.1:34567",
        permissions=frozenset({"view", "decide", "apply"}),
        mode="decisions",
        generation="a" * 24,
        created_at=0.0,
        last_activity=0.0,
        lifetime_seconds=3600.0,
        idle_seconds=1200.0,
        proof_digest=b"synthetic-proof",
    )


AUTHORITY = ApplyAuthority((UUID(int=1), 0), 2, "desktop", 30 * 60, 15 * 60)


def test_preview_and_grant_use_the_earlier_deadline() -> None:
    now = [0.0]
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: now[0])
    tab = session()
    ref = store.preview(tab, AUTHORITY, "plan", removes_sources=False)
    now[0] = 20 * 60
    challenge = store.request_verification(tab, ref, AUTHORITY)
    assert challenge is not None
    store.finish_verification(challenge, AUTHORITY, approved=True)
    assert store.grant(tab, ref, AUTHORITY)
    now[0] = 30 * 60
    with pytest.raises(ApplyRefused, match="expired"):
        store.grant(tab, ref, AUTHORITY)

    ref = store.preview(tab, AUTHORITY, "plan", removes_sources=False)
    challenge = store.request_verification(tab, ref, AUTHORITY)
    assert challenge is not None
    store.finish_verification(challenge, AUTHORITY, approved=True)
    now[0] += 15 * 60
    with pytest.raises(ApplyRefused, match="expired"):
        store.grant(tab, ref, AUTHORITY)


def test_native_verification_cannot_arm_a_cancelled_or_replaced_preview() -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    tab = session()
    first = store.preview(tab, AUTHORITY, "old", removes_sources=False)
    first_challenge = store.request_verification(tab, first, AUTHORITY)
    assert first_challenge is not None
    second = store.preview(tab, AUTHORITY, "new", removes_sources=False)
    with pytest.raises(ApplyRefused):
        store.finish_verification(first_challenge, AUTHORITY, approved=True)
    second_challenge = store.request_verification(tab, second, AUTHORITY)
    assert second_challenge is not None
    store.cancel(tab, second)
    with pytest.raises(ApplyRefused):
        store.finish_verification(second_challenge, AUTHORITY, approved=True)


def test_prompt_cancellation_leaves_confirmation_unarmed() -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    tab = session()
    ref = store.preview(tab, AUTHORITY, "plan", removes_sources=False)
    challenge = store.request_verification(tab, ref, AUTHORITY)
    assert challenge is not None
    store.finish_verification(challenge, AUTHORITY, approved=False)
    assert store.grant(tab, ref, AUTHORITY) is None
    with pytest.raises(ApplyRefused):
        store.finish_verification(challenge, AUTHORITY, approved=True)
    assert store.request_verification(tab, ref, AUTHORITY) != challenge


@pytest.mark.parametrize(
    "changed",
    [
        replace(AUTHORITY, writer=(UUID(int=2), 0)),
        replace(AUTHORITY, writer=(UUID(int=1), 1)),
        replace(AUTHORITY, revision=3),
        replace(AUTHORITY, verification="hello"),
        replace(AUTHORITY, preview_seconds=20 * 60),
    ],
)
def test_changed_authority_spends_the_old_preview(changed: ApplyAuthority) -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    tab = session()
    ref = store.preview(tab, AUTHORITY, "plan", removes_sources=False)
    challenge = store.request_verification(tab, ref, AUTHORITY)
    assert challenge is not None
    with pytest.raises(ApplyRefused, match="changed"):
        store.finish_verification(challenge, changed, approved=True)
    with pytest.raises(ApplyRefused):
        store.grant(tab, ref, AUTHORITY)


def test_one_admission_and_same_receipt_after_a_lost_response() -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    tab = session()
    no_check = replace(AUTHORITY, verification="no_check")
    ref = store.preview(tab, no_check, "plan", removes_sources=True)
    assert store.request_verification(tab, ref, no_check) is None
    grant = store.grant(tab, ref, no_check)
    assert grant
    with pytest.raises(ApplyRefused, match="original"):
        store.consume(tab, ref, grant, no_check, removes_sources=False, run_id="first")
    with pytest.raises(ApplyRefused):
        store.consume(session(), ref, grant, no_check, removes_sources=True, run_id="other-session")
    with pytest.raises(ApplyRefused):
        store.consume(tab, ref, "wrong", no_check, removes_sources=True, run_id="wrong-grant")

    def consume(run_id: str) -> str | None:
        try:
            assert (
                store.consume(tab, ref, grant, no_check, removes_sources=True, run_id=run_id)
                == "plan"
            )
        except ApplyRefused:
            return None
        return run_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        admitted = [run_id for run_id in pool.map(consume, ["r1", "r2"]) if run_id is not None]
    assert len(admitted) == 1
    assert store.attempt(tab, ref, grant) == ("admitting", None)
    store.finish_attempt(tab, ref, admitted[0], recorded=True)
    assert store.attempt(tab, ref, grant) == ("recorded", admitted[0])
    assert store.attempt(session(), ref, grant) is None
    assert store.attempt(tab, ref, "wrong") is None


def test_failed_submission_leaves_confirmation_spent() -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    tab = session()
    no_check = replace(AUTHORITY, verification="no_check")
    ref = store.preview(tab, no_check, "plan", removes_sources=False)
    store.request_verification(tab, ref, no_check)
    grant = store.grant(tab, ref, no_check)
    assert grant
    store.consume(tab, ref, grant, no_check, removes_sources=False, run_id="first")
    store.finish_attempt(tab, ref, "first", recorded=False)
    assert store.attempt(tab, ref, grant) == ("failed", None)
    with pytest.raises(ApplyRefused):
        store.consume(tab, ref, grant, no_check, removes_sources=False, run_id="retry")


def test_ended_tab_cannot_finish_verification_or_see_an_attempt() -> None:
    store: BrowserApplyStore[str] = BrowserApplyStore(clock=lambda: 0.0)
    approved, pending = session("approved"), session("pending")
    no_check = replace(AUTHORITY, verification="no_check")
    ref = store.preview(approved, no_check, "plan", removes_sources=False)
    store.request_verification(approved, ref, no_check)
    grant = store.grant(approved, ref, no_check)
    assert grant
    store.consume(approved, ref, grant, no_check, removes_sources=False, run_id="first")
    store.finish_attempt(approved, ref, "first", recorded=True)
    pending_ref = store.preview(pending, AUTHORITY, "other plan", removes_sources=False)
    challenge = store.request_verification(pending, pending_ref, AUTHORITY)
    assert challenge is not None

    pending.ended = approved.ended = "revoked"
    store.discard_ended()
    with pytest.raises(ApplyRefused):
        store.finish_verification(challenge, AUTHORITY, approved=True)
    assert store.attempt(approved, ref, grant) is None

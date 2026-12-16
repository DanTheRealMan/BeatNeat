"""Review in a browser's launch codes, nonces and sessions (0.8.62, T0913), on a fake clock."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beatneat.automation.browser_review import sessions
from beatneat.automation.browser_review.sessions import (
    APPLY,
    DECIDE,
    JOBS,
    VIEW,
    BrowserSessionStore,
    SessionRefused,
    authentication_generation,
    permissions_for,
    session_limits,
)

ORIGIN = "http://127.0.0.1:8767"
OTHER = "http://[::1]:8767"
HOUR = 3600.0


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _store(clock: Clock | None = None) -> tuple[BrowserSessionStore, Clock]:
    clock = clock or Clock()
    return BrowserSessionStore(generation="g1", clock=clock), clock


def _signed_in(store: BrowserSessionStore, *, permissions: frozenset[str] = frozenset({VIEW})):
    code = store.mint_launch(ORIGIN, permissions, mode="view_only")
    nonce = store.issue_nonce(ORIGIN)
    return store.exchange(
        code,
        nonce,
        ORIGIN,
        lifetime_seconds=12 * HOUR,
        idle_seconds=2 * HOUR,
        allowed=permissions,
        mode="view_only",
    )


def _auth(store: BrowserSessionStore, made, *, activity: bool = True, **limits: float):  # type: ignore[no-untyped-def]
    return store.authenticate(
        made.cookie,
        made.proof,
        ORIGIN,
        activity=activity,
        lifetime_seconds=limits.get("lifetime", 12 * HOUR),
        idle_seconds=limits.get("idle", 2 * HOUR),
        mode=str(limits.get("mode", "view_only")),
    )


def test_a_launch_code_works_once_within_60_seconds() -> None:
    store, clock = _store()
    code = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    clock.now += 59
    made = store.exchange(
        code,
        store.issue_nonce(ORIGIN),
        ORIGIN,
        lifetime_seconds=HOUR,
        idle_seconds=HOUR,
        allowed=frozenset({VIEW}),
        mode="view_only",
    )
    assert made.session.permissions == frozenset({VIEW})
    with pytest.raises(SessionRefused) as again:
        store.exchange(
            code,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    assert again.value.reason == "launch_expired"
    assert "Open Review again from BeatNeat" in again.value.message


def test_an_expired_launch_code_is_refused() -> None:
    store, clock = _store()
    code = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    clock.now += 60.5
    with pytest.raises(SessionRefused) as refused:
        store.exchange(
            code,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    assert refused.value.reason == "launch_expired"


def test_a_code_is_bound_to_its_origin_and_consumed_by_a_wrong_one() -> None:
    store, _clock = _store()
    code = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    with pytest.raises(SessionRefused):
        store.exchange(
            code,
            store.issue_nonce(OTHER),
            OTHER,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    with pytest.raises(SessionRefused):  # consumed: it cannot be replayed on its own origin
        store.exchange(
            code,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )


def test_the_exchange_needs_a_nonce_of_the_same_origin() -> None:
    store, _clock = _store()
    code = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    with pytest.raises(SessionRefused) as refused:
        store.exchange(
            code,
            store.issue_nonce(OTHER),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    assert refused.value.reason == "nonce"
    with pytest.raises(SessionRefused):
        store.exchange(
            store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only"),
            "made-up-nonce",
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )


def test_the_store_keeps_digests_only() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    state = repr(vars(store)) + repr(made.session)
    assert made.cookie not in state
    assert made.proof not in state
    assert "proof_digest" not in repr(made.session)
    assert made.cookie not in repr(made)
    assert made.proof not in repr(made)


def test_a_private_request_needs_both_cookie_and_proof() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    assert _auth(store, made) is made.session
    for cookie, proof, reason in (
        (made.cookie, None, "proof"),
        (made.cookie, "stolen-elsewhere", "proof"),
        (None, made.proof, "missing"),
        ("forged", made.proof, "missing"),
    ):
        with pytest.raises(SessionRefused) as refused:
            store.authenticate(
                cookie,
                proof,
                ORIGIN,
                activity=True,
                lifetime_seconds=HOUR,
                idle_seconds=HOUR,
                mode="view_only",
            )
        assert refused.value.reason == reason
    # A cookie alone did not end the session.
    assert _auth(store, made) is made.session


def test_a_session_is_bound_to_its_origin() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    with pytest.raises(SessionRefused) as refused:
        store.authenticate(
            made.cookie,
            made.proof,
            OTHER,
            activity=True,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            mode="view_only",
        )
    assert refused.value.reason == "origin"


def test_the_idle_limit_counts_user_activity_only() -> None:
    store, clock = _store()
    made = _signed_in(store)
    clock.now += 1.5 * HOUR
    _auth(store, made, activity=False)  # a background read
    clock.now += 0.6 * HOUR
    with pytest.raises(SessionRefused) as refused:
        _auth(store, made, activity=False)
    assert refused.value.reason == "idle"
    with pytest.raises(SessionRefused) as again:
        _auth(store, made)
    assert again.value.reason == "idle"


def test_user_activity_renews_the_idle_limit_until_the_lifetime_ends() -> None:
    store, clock = _store()
    made = _signed_in(store)
    for _step in range(11):
        clock.now += 1.0 * HOUR
        _auth(store, made)
    clock.now += 1.0 * HOUR
    with pytest.raises(SessionRefused) as refused:
        _auth(store, made)
    assert refused.value.reason == "expired"


def test_shortening_the_settings_takes_effect_at_the_next_request() -> None:
    store, clock = _store()
    made = _signed_in(store)
    clock.now += 10 * 60
    with pytest.raises(SessionRefused) as refused:
        _auth(store, made, idle=5 * 60)
    assert refused.value.reason == "idle"
    made = _signed_in(store)
    clock.now += 2 * 60
    with pytest.raises(SessionRefused) as expired:
        _auth(store, made, lifetime=60)
    assert expired.value.reason == "expired"


def test_a_new_launch_in_the_same_browser_replaces_the_session() -> None:
    store, _clock = _store()
    first = _signed_in(store)
    second = store.exchange(
        store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only"),
        store.issue_nonce(ORIGIN),
        ORIGIN,
        lifetime_seconds=HOUR,
        idle_seconds=HOUR,
        allowed=frozenset({VIEW}),
        mode="view_only",
        previous_cookie=first.cookie,
    )
    assert second.replaced
    with pytest.raises(SessionRefused) as refused:
        _auth(store, first)
    assert refused.value.reason == "replaced"
    assert refused.value.message == "Review was opened in another tab."
    assert _auth(store, second) is second.session


def test_sign_out_and_sign_out_all_revoke() -> None:
    store, _clock = _store()
    woken: list[int] = []
    store.on_revocation(lambda: woken.append(1))
    one = _signed_in(store)
    two = _signed_in(store)
    assert store.sign_out(one.session)
    with pytest.raises(SessionRefused) as refused:
        _auth(store, one)
    assert refused.value.reason == "signed_out"
    pending = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    assert store.revoke_all() == 1
    with pytest.raises(SessionRefused) as revoked:
        _auth(store, two)
    assert revoked.value.reason == "revoked"
    with pytest.raises(SessionRefused):  # outstanding launch codes end too
        store.exchange(
            pending,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    assert len(woken) >= 2
    assert store.summary() == {"sessions": 0, "launches_pending": 0}


def test_a_changed_credential_revokes_every_session_and_launch() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    pending = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    assert not store.set_generation("g1")
    assert store.set_generation("g2")
    with pytest.raises(SessionRefused) as refused:
        _auth(store, made)
    assert refused.value.reason == "revoked"
    with pytest.raises(SessionRefused):
        store.exchange(
            pending,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )


def test_a_mode_change_or_off_ends_the_session() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    with pytest.raises(SessionRefused) as changed:
        _auth(store, made, mode="decisions")
    assert changed.value.reason == "mode"
    made = _signed_in(store)
    with pytest.raises(SessionRefused) as off:
        _auth(store, made, mode="off")
    assert off.value.reason == "off"


def test_a_launch_minted_before_a_mode_change_is_refused() -> None:
    store, _clock = _store()
    code = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    with pytest.raises(SessionRefused) as refused:
        store.exchange(
            code,
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW, DECIDE}),
            mode="decisions",
        )
    assert refused.value.reason == "mode"


def test_the_current_settings_narrow_a_grant_and_never_widen_it() -> None:
    store, _clock = _store()
    granted = frozenset({VIEW, DECIDE, JOBS})
    code = store.mint_launch(ORIGIN, granted, mode="decisions")
    made = store.exchange(
        code,
        store.issue_nonce(ORIGIN),
        ORIGIN,
        lifetime_seconds=HOUR,
        idle_seconds=HOUR,
        allowed=frozenset({VIEW, DECIDE}),
        mode="decisions",
    )
    assert made.session.permissions == frozenset({VIEW, DECIDE})
    assert not made.session.allows(JOBS, frozenset({VIEW, DECIDE, JOBS}))
    assert made.session.allows(DECIDE, frozenset({VIEW, DECIDE}))
    assert not made.session.allows(DECIDE, frozenset({VIEW}))


def test_permissions_follow_the_settings_and_never_grant_apply() -> None:
    def settings(**values: object) -> SimpleNamespace:
        base = {"browser_review_mode": "off", "browser_review_job_controls": False}
        return SimpleNamespace(**{**base, **values})

    assert permissions_for(settings()) == frozenset()
    assert permissions_for(settings(browser_review_mode="view_only")) == {VIEW}
    assert permissions_for(
        settings(browser_review_mode="view_only", browser_review_job_controls=True)
    ) == {VIEW}
    assert permissions_for(settings(browser_review_mode="decisions")) == {VIEW, DECIDE}
    everything = permissions_for(
        settings(browser_review_mode="decisions", browser_review_job_controls=True)
    )
    assert everything == {VIEW, DECIDE, JOBS}
    assert APPLY not in everything


def test_a_launch_needs_known_permissions_with_view() -> None:
    store, _clock = _store()
    with pytest.raises(ValueError):
        store.mint_launch(ORIGIN, frozenset(), mode="view_only")
    with pytest.raises(ValueError):
        store.mint_launch(ORIGIN, frozenset({DECIDE}), mode="decisions")
    with pytest.raises(ValueError):
        store.mint_launch(ORIGIN, frozenset({VIEW, "admin"}), mode="decisions")


def test_the_stores_are_bounded() -> None:
    store, _clock = _store()
    codes = [store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only") for _ in range(40)]
    assert store.summary()["launches_pending"] == sessions.MAX_LAUNCHES
    for _ in range(sessions.MAX_NONCES + 10):
        store.issue_nonce(ORIGIN)
    assert len(store._nonces) == sessions.MAX_NONCES
    with pytest.raises(SessionRefused):  # the oldest codes were dropped
        store.exchange(
            codes[0],
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )
    made = [_signed_in(store) for _ in range(sessions.MAX_SESSIONS + 3)]
    assert store.summary()["sessions"] == sessions.MAX_SESSIONS
    with pytest.raises(SessionRefused):
        _auth(store, made[0])


def test_the_limits_and_generation_helpers() -> None:
    assert session_limits(SimpleNamespace()) == (12 * HOUR, 120 * 60.0)
    assert session_limits(
        SimpleNamespace(browser_review_session_hours=1, browser_review_idle_minutes=5)
    ) == (HOUR, 300.0)
    generation = authentication_generation("a-full-access-token")
    assert "a-full-access-token" not in generation
    assert generation != authentication_generation("another-token")


def test_skips_are_bounded_and_ordered() -> None:
    store, _clock = _store()
    made = _signed_in(store)
    session = made.session
    session.skip([f"r{index}" for index in range(sessions.MAX_SKIPPED + 5)])
    assert len(session.skipped) == sessions.MAX_SKIPPED
    assert "r0" not in session.skipped
    session.unskip(["r10"])
    assert "r10" not in session.skipped

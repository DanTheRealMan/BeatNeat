"""Review in a browser after the security review (0.8.62 hardening, T0976).

* A changed configured API token ends every browser session while the server runs (the real
  listener, started the way ``automation api`` starts it, over a synthetic credential store).
* A saved mode change, or Control jobs from browser Review turned off, ends launches and
  sessions durably: a session that made no request meanwhile cannot return with the mode.
* A decision or job control queued behind the single writer is checked again when it gets the
  writer; one that has started finishes.
* A refused request never expires the cookie a newer tab of the same browser holds.
* Past its limit the listener answers Review's own busy reply, not Uvicorn's.
* A View only session can undo its own Skip.

Every credential here is generated for the test; no real token is read or printed.
"""

from __future__ import annotations

import asyncio
import http.client
import itertools
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from beatneat import cli
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import access
from beatneat.automation.access import (
    FULL_TOKEN_KEY,
    ApiTokens,
    configured_full_token_reader,
    generate_token,
    resolve_api_tokens,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.browser_review import app as app_module
from beatneat.automation.browser_review import listener as listener_module
from beatneat.automation.browser_review.app import (
    COOKIE_NAME,
    TOKEN_CHANGED_MESSAGE,
    BrowserReviewRuntime,
)
from beatneat.automation.browser_review.guard import (
    BUSY_MESSAGE,
    CONTENT_SECURITY_POLICY,
    ReviewCapacity,
)
from beatneat.automation.browser_review.listener import (
    IPV4_LOOPBACK,
    bind_review_listener,
    review_server,
)
from beatneat.automation.browser_review.sessions import (
    ABSENT_GENERATION,
    DECIDE,
    JOBS,
    VIEW,
    BrowserSessionStore,
    SessionRefused,
    authentication_generation,
    credential_generation,
    permissions_for,
)
from beatneat.automation.service import AutomationService
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.settings_repository import (
    browser_review_sessions_end,
    load_browser_review_authorization,
)

from .conftest import ORIGIN, TOKEN, Review
from .test_v0862_decisions_and_jobs import FakeRuns

pytestmark = pytest.mark.allow_loopback
HOUR = 3600.0
_NONCE = re.compile(r'<meta name="mp3c-bootstrap" content="([^"]*)">')


def _decisions(review: Review) -> int:
    with review.service.session_factory() as session:
        return int(session.scalar(select(func.count(ReviewDecisionModel.sequence))) or 0)


def _row(review: Review, cookie: str, proof: str, state: str = "decide") -> dict[str, Any]:
    rows = review.get(f"/review/api/queue?state={state}", cookie, proof).json()["rows"]
    assert rows
    return rows[0]


def _revision(review: Review) -> int:
    with review.service.session_factory() as session:
        return load_browser_review_authorization(session)


# -- a changed API token, over the real listener --------------------------------------------------


class MemoryStore:
    """A synthetic credential store (the OS credential store is never touched)."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.unreadable = False

    def get(self, key: str) -> str | None:
        if self.unreadable:
            raise RuntimeError("the credential store cannot be read now")
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value


@dataclass
class Http:
    """Real requests to the listener, as a same-origin page sends them."""

    port: int

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def request(
        self,
        method: str,
        path: str,
        *,
        session: tuple[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, http.client.HTTPMessage, bytes]:
        headers = {"Host": f"127.0.0.1:{self.port}"}
        if session is not None:
            headers["Cookie"] = f"{COOKIE_NAME}={session[0]}"
            headers["X-Review-Proof"] = session[1]
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers.update(
                {
                    "Origin": self.origin,
                    "Sec-Fetch-Site": "same-origin",
                    "Content-Type": "application/json",
                    "Content-Length": str(len(data)),
                }
            )
        connection = http.client.HTTPConnection(IPV4_LOOPBACK, self.port, timeout=20)
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            return response.status, response.msg, response.read()
        finally:
            connection.close()

    def sign_in(self, runtime: BrowserReviewRuntime) -> tuple[str, str]:
        _status, _headers, page = self.request("GET", "/review")
        found = _NONCE.search(page.decode())
        assert found is not None
        code = runtime.launch("ipv4")["url"].split("#launch=", 1)[1]
        status, headers, body = self.request(
            "POST", "/review/session/exchange", body={"code": code, "nonce": found.group(1)}
        )
        assert status == 200, body
        cookie = next(
            value.split(";", 1)[0].split("=", 1)[1]
            for value in headers.get_all("Set-Cookie") or []
            if value.startswith(COOKIE_NAME + "=")
        )
        return cookie, json.loads(body)["proof"]


@dataclass
class Feed:
    """An open update feed read on its own thread."""

    lines: list[dict[str, Any]] = field(default_factory=list)
    first: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None

    def open(self, client: Http, session: tuple[str, str]) -> None:
        def read() -> None:
            connection = http.client.HTTPConnection(IPV4_LOOPBACK, client.port, timeout=30)
            try:
                connection.request(
                    "GET",
                    "/review/api/events",
                    headers={
                        "Host": f"127.0.0.1:{client.port}",
                        "Cookie": f"{COOKIE_NAME}={session[0]}",
                        "X-Review-Proof": session[1],
                        "X-Review-Background": "1",
                    },
                )
                response = connection.getresponse()
                buffer = b""
                while True:
                    chunk = response.read1(4096)
                    if not chunk:
                        return
                    buffer += chunk
                    *complete, buffer = buffer.split(b"\n")
                    for line in complete:
                        if line:
                            self.lines.append(json.loads(line))
                            self.first.set()
            finally:
                connection.close()

        self.thread = threading.Thread(target=read, daemon=True)
        self.thread.start()


@dataclass
class ServedApi:
    """Review started as ``automation api`` starts it (``cli._start_browser_review``), on a free
    port, over a synthetic sandbox and a synthetic credential store; ``start`` again is a
    restart of the server."""

    service: AutomationService
    store: MemoryStore
    running: list[tuple[Any, threading.Thread]] = field(default_factory=list)

    def start(self) -> tuple[BrowserReviewRuntime, Http, ApiTokens]:
        self.stop()
        settings = self.service._settings()
        tokens = resolve_api_tokens(settings, environment={}, store=self.store)
        assert tokens.full_source in {"generated", "credential_store"}
        runtime, server, bound = cli._start_browser_review(self.service, settings, tokens)
        assert runtime is not None and runtime._credential is not None
        thread = threading.Thread(
            target=lambda: asyncio.run(server.serve(sockets=list(bound.sockets))), daemon=True
        )
        thread.start()
        self.running.append((server, thread))
        client = Http(bound.addresses[0].port)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if client.request("GET", "/review")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.05)
        return runtime, client, tokens

    def stop(self) -> None:
        while self.running:
            server, thread = self.running.pop()
            server.should_exit = True
            thread.join(timeout=20)


@pytest.fixture
def served_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ServedApi]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-browser-hardening")
    service = AutomationService.open(seeded.app_paths)
    store = MemoryStore()
    monkeypatch.setattr(access, "token_store_factory", lambda: store)
    real_bind = listener_module.bind_review_listener
    monkeypatch.setattr(
        listener_module, "bind_review_listener", lambda _port, **kw: real_bind(0, **kw)
    )
    monkeypatch.setattr(BrowserReviewRuntime, "start_warming", lambda self: None)
    monkeypatch.setattr(app_module, "CREDENTIAL_SECONDS", 0.0)
    monkeypatch.setattr(app_module, "EVENT_SECONDS", 0.05)
    served = ServedApi(service, store)
    try:
        service.update_settings({"browser_review_mode": "decisions"})
        yield served
    finally:
        served.stop()
        service.close()


def test_a_changed_api_token_ends_browser_sessions_while_the_server_runs(
    served_api: ServedApi, caplog: pytest.LogCaptureFixture
) -> None:
    runtime, client, tokens = served_api.start()
    store = served_api.store
    caplog.set_level(logging.DEBUG)
    session = client.sign_in(runtime)
    assert client.request("GET", "/review/api/session", session=session)[0] == 200
    # A credential store that cannot be read for a moment signs nobody out and keeps launches.
    store.unreadable = True
    runtime.refresh()
    assert client.request("GET", "/review/api/session", session=session)[0] == 200
    assert runtime.launch("ipv4")["url"]
    store.unreadable = False
    feed = Feed()
    feed.open(client, session)
    assert feed.first.wait(10) and feed.lines[0]["type"] == "revision"
    pending = runtime.launch("ipv4")["url"].split("#launch=", 1)[1]

    # Another program changes the configured token while the server runs.
    rotated = generate_token()
    store.set(FULL_TOKEN_KEY, rotated)

    # The open feed ends within its next ticks; the page then reads why.
    assert feed.thread is not None
    feed.thread.join(timeout=10)
    assert not feed.thread.is_alive()
    assert feed.lines[-1] == {"type": "ended"}
    status, headers, body = client.request("GET", "/review/api/session", session=session)
    assert status == 401 and json.loads(body)["error"] == "revoked"
    assert headers.get_all("Set-Cookie") is None  # a refusal never touches the cookie
    # The launch made before the change is gone too.
    nonce = _NONCE.search(client.request("GET", "/review")[2].decode())
    assert nonce is not None
    status, _headers, body = client.request(
        "POST", "/review/session/exchange", body={"code": pending, "nonce": nonce.group(1)}
    )
    assert status == 401
    # The native broker still holds the startup token: no launch until a restart, said plainly.
    assert runtime.store.generation == authentication_generation(rotated)
    with pytest.raises(ValueError) as refused:
        runtime.launch("ipv4")
    assert str(refused.value) == TOKEN_CHANGED_MESSAGE
    assert runtime.status()["restart_needed"] is True
    with TestClient(
        create_api_app(served_api.service, tokens=tokens, browser_review=runtime),
        base_url="http://127.0.0.1:8765",
    ) as api:
        answer = api.post(
            "/v1/review-browser/launch",
            json={},
            headers={"Authorization": f"Bearer {tokens.full}"},
        )
    assert answer.status_code == 400 and answer.json()["detail"] == TOKEN_CHANGED_MESSAGE
    # An unreadable store keeps the last generation known: still refused.
    store.unreadable = True
    with pytest.raises(ValueError):
        runtime.launch("ipv4")
    store.unreadable = False
    # After the restart the server holds the new token, and Review opens again.
    runtime, client, restarted = served_api.start()
    assert restarted.full == rotated and runtime.status()["restart_needed"] is False
    fresh = client.sign_in(runtime)
    assert client.request("GET", "/review/api/session", session=fresh)[0] == 200
    # Nothing logged or answered carries either token; the change is said where operators look.
    logged = "\n".join(record.getMessage() + repr(record.__dict__) for record in caplog.records)
    for secret in (tokens.full, rotated):
        assert secret not in logged
        assert secret not in answer.text
    warned = [
        record
        for record in caplog.records
        if getattr(record, "reason", None) == "credential_changed"
    ]
    assert warned and all(record.levelno == logging.WARNING for record in warned)
    assert "Restart the background server" in warned[0].getMessage()


def test_the_broker_mints_no_launch_for_a_changed_token_until_a_restart(review: Review) -> None:
    configured = {"token": TOKEN}
    review.runtime._credential = credential_generation(lambda: configured["token"])
    tokens = ApiTokens(full=TOKEN, full_source="credential_store")
    app = create_api_app(review.service, tokens=tokens, browser_review=review.runtime)
    bearer = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(app, base_url="http://127.0.0.1:8765") as api:
        assert api.post("/v1/review-browser/launch", json={}, headers=bearer).status_code == 200
        configured["token"] = generate_token()
        refused = api.post("/v1/review-browser/launch", json={}, headers=bearer)
        assert refused.status_code == 400
        assert refused.json()["detail"] == TOKEN_CHANGED_MESSAGE
        status = api.get("/v1/review-browser/status", headers=bearer).json()
        assert status["restart_needed"] is True and status["launches_pending"] == 0
        # The store holds the token the server started with again: launches work again.
        configured["token"] = TOKEN
        assert api.post("/v1/review-browser/launch", json={}, headers=bearer).status_code == 200
        status = api.get("/v1/review-browser/status", headers=bearer).json()
        assert status["restart_needed"] is False


def test_a_mint_checks_the_broker_credential_under_the_store_lock() -> None:
    store = BrowserSessionStore(generation="g1")
    assert store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only", generation="g1")
    store.set_generation("g2")
    with pytest.raises(SessionRefused) as refused:
        store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only", generation="g1")
    assert refused.value.reason == "revoked"
    assert store.summary()["launches_pending"] == 0


class _WatchedLock:
    """The settings cache's lock, saying when a chosen thread asks for it."""

    def __init__(self, lock: Any, watched: Callable[[], threading.Thread | None]) -> None:
        self.lock = lock
        self.watched = watched
        self.asked = threading.Event()

    def __enter__(self) -> Any:
        if threading.current_thread() is self.watched():
            self.asked.set()
        return self.lock.__enter__()

    def __exit__(self, *exc: object) -> Any:
        return self.lock.__exit__(*exc)


def test_a_poll_under_way_cannot_take_a_forced_read_s_place(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A launch's forced read waits for a poll already reading, then reads the credential
    itself: a change that lands just after the poll's read is seen, and no launch is minted."""

    runtime = review.runtime
    rotated = generate_token()
    configured = {"token": TOKEN}
    threads: dict[str, threading.Thread] = {}
    poll_reading, carry_on = threading.Event(), threading.Event()
    real = review.service._settings

    def settings() -> Any:
        if threading.current_thread() is threads.get("poll"):
            poll_reading.set()
            assert carry_on.wait(10)
        return real()

    def credential() -> str:
        value = configured["token"]
        if threading.current_thread() is threads.get("poll"):
            configured["token"] = rotated  # the change lands just after the poll's read
        return value

    monkeypatch.setattr(review.service, "_settings", settings)
    runtime._credential = credential_generation(credential)
    watched = _WatchedLock(runtime.settings._lock, lambda: threads.get("launch"))
    runtime.settings._lock = watched  # type: ignore[assignment]
    runtime.settings.forget()
    outcome: dict[str, Any] = {}

    def launch() -> None:
        try:
            outcome["launch"] = runtime.launch("ipv4")
        except ValueError as error:
            outcome["refused"] = str(error)

    threads["poll"] = threading.Thread(target=runtime.settings, daemon=True)
    threads["poll"].start()
    assert poll_reading.wait(10)
    threads["launch"] = threading.Thread(target=launch, daemon=True)
    threads["launch"].start()
    assert watched.asked.wait(10)  # the launch waits for the poll's read to finish
    carry_on.set()
    for thread in threads.values():
        thread.join(timeout=20)
    assert outcome == {"refused": TOKEN_CHANGED_MESSAGE}
    assert runtime.store.generation == authentication_generation(rotated)


def test_an_unreadable_store_at_a_write_keeps_the_last_generation_known(review: Review) -> None:
    state: dict[str, Any] = {"token": TOKEN, "unreadable": False}

    def credential() -> str:
        if state["unreadable"]:
            raise RuntimeError("the credential store cannot be read now")
        return str(state["token"])

    review.runtime._credential = credential_generation(credential)
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    before = _decisions(review)
    state["unreadable"] = True
    # The store cannot be read when the writer takes the decision: the last generation known
    # (the token this session signed in under) stands, and the decision is recorded.
    keep = review.post(
        "/review/api/decide",
        {"ref": row["ref"], "action": "keep", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    assert keep.status_code == 200, keep.text
    assert _decisions(review) == before + 1
    assert review.runtime.launch("ipv4")["url"]
    # Once it can be read again, a changed token is seen at the next write's admission.
    state.update(token=generate_token(), unreadable=False)
    refused = review.post(
        "/review/api/decide", {"ref": row["ref"], "action": "skip"}, cookie, proof
    )
    assert refused.status_code == 401 and refused.json()["error"] == "revoked"
    assert _decisions(review) == before + 1


def test_only_a_credential_store_token_is_read_again() -> None:
    for source in ("argument", "environment", "ephemeral"):
        fixed = ApiTokens(full="t" * 32, full_source=source)  # type: ignore[arg-type]
        assert configured_full_token_reader(fixed) is None


def test_the_configured_token_reader_answers_the_store_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = MemoryStore()
    monkeypatch.setattr(access, "token_store_factory", lambda: store)
    for source in ("credential_store", "generated"):
        read = configured_full_token_reader(ApiTokens(full="t" * 32, full_source=source))  # type: ignore[arg-type]
        assert read is not None
        assert read() is None  # nothing stored
        store.set(FULL_TOKEN_KEY, "short")
        assert read() is None  # never accepted as a token
        token = generate_token()
        store.set(FULL_TOKEN_KEY, f"  {token} ")
        assert read() == token
        store.values.clear()
    generation = credential_generation(lambda: None)
    assert generation() == ABSENT_GENERATION

    def unreadable() -> str | None:
        raise RuntimeError("locked")

    assert credential_generation(unreadable)() is None
    token = generate_token()
    assert credential_generation(lambda: token)() == authentication_generation(token)


# -- saved mode changes, durably ------------------------------------------------------------------


def test_the_revision_rises_only_when_a_save_ends_browser_authority(review: Review) -> None:
    start = _revision(review)
    steps: list[tuple[dict[str, object], int]] = [
        ({"browser_review_full_paths": True}, 0),
        ({"browser_review_session_hours": 4}, 0),
        ({"browser_review_job_controls": True}, 0),  # gaining needs a new launch anyway
        ({"browser_review_job_controls": False}, 1),
        ({"browser_review_mode": "view_only"}, 1),
        ({"browser_review_job_controls": True}, 0),  # View only controls no job
        ({"browser_review_job_controls": False}, 0),
        ({"browser_review_mode": "off"}, 1),
        ({"browser_review_mode": "off"}, 0),
        ({"browser_review_mode": "decisions", "browser_review_job_controls": True}, 1),
        ({"browser_review_mode": "decisions", "browser_review_job_controls": True}, 0),
    ]
    expected = start
    for changes, rise in steps:
        review.service.update_settings(changes)
        expected += rise
        assert _revision(review) == expected, changes


def test_the_saved_rule_matches_the_permissions_a_session_holds() -> None:
    modes = ("off", "view_only", "decisions")
    for (mode_a, jobs_a), (mode_b, jobs_b) in itertools.product(
        itertools.product(modes, (False, True)), repeat=2
    ):
        before = _Settings(mode_a, jobs_a)
        after = _Settings(mode_b, jobs_b)
        lost = permissions_for(before) - permissions_for(after)
        ends = browser_review_sessions_end(
            (mode_a, mode_a == "decisions" and jobs_a), (mode_b, mode_b == "decisions" and jobs_b)
        )
        assert ends == (mode_a != mode_b or bool(lost)), (before, after)


@dataclass(frozen=True)
class _Settings:
    browser_review_mode: str
    browser_review_job_controls: bool


@pytest.mark.parametrize(
    ("lower", "back", "reason"),
    [
        ({"browser_review_mode": "view_only"}, {"browser_review_mode": "decisions"}, "mode"),
        ({"browser_review_mode": "off"}, {"browser_review_mode": "decisions"}, "mode"),
        (
            {"browser_review_job_controls": False},
            {"browser_review_job_controls": True},
            "mode",
        ),
    ],
)
def test_a_session_idle_while_the_mode_was_lower_cannot_return_with_it(
    review: Review, lower: dict[str, object], back: dict[str, object], reason: str
) -> None:
    review.settings(browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    assert review.get("/review/api/session", cookie, proof).status_code == 200
    launch = review.runtime.launch("ipv4")["url"].split("#launch=", 1)[1]
    # Another window saves the lower setting and then the earlier one again; this server reads
    # nothing in between (no request, no feed).
    review.service.update_settings(lower)
    review.service.update_settings(back)
    review.runtime.settings.forget()
    ended = review.get("/review/api/session", cookie, proof)
    assert ended.status_code == 401 and ended.json()["error"] == reason
    refused = review.client.post(
        "/review/session/exchange",
        json={"code": launch, "nonce": review.nonce()},
        headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
    )
    assert refused.status_code == 401
    # A new launch works under the restored mode.
    cookie, proof = review.sign_in()
    assert review.get("/review/api/session", cookie, proof).status_code == 200


def test_turning_it_off_says_so_to_an_open_tab(review: Review) -> None:
    cookie, proof = review.sign_in()
    review.service.update_settings({"browser_review_mode": "off"})
    review.runtime.settings.forget()
    response = review.get("/review/api/session", cookie, proof)
    assert response.status_code == 401 and response.json()["error"] == "off"


def test_the_store_ends_everything_when_the_revision_or_credential_changes() -> None:
    store = BrowserSessionStore(generation="g1", authorization=4)
    ended: list[int] = []
    store.on_revocation(lambda: ended.append(1))

    def signed_in() -> Any:
        return store.exchange(
            store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only"),
            store.issue_nonce(ORIGIN),
            ORIGIN,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            allowed=frozenset({VIEW}),
            mode="view_only",
        )

    def auth(made: Any, mode: str = "view_only") -> Any:
        return store.authenticate(
            made.cookie,
            made.proof,
            ORIGIN,
            activity=False,
            lifetime_seconds=HOUR,
            idle_seconds=HOUR,
            mode=mode,
        )

    made = signed_in()
    assert store.observe(generation=None, authorization=None) is None
    assert store.observe(generation="g1", authorization=4) is None
    assert auth(made) is made.session and not ended
    assert store.observe(authorization=5, mode="view_only") == "mode"
    with pytest.raises(SessionRefused) as refused:
        auth(made)
    assert refused.value.reason == "mode"
    made = signed_in()
    assert store.observe(authorization=6, mode="off") == "off"
    with pytest.raises(SessionRefused) as off:
        auth(made, mode="off")
    assert off.value.reason == "off"
    made = signed_in()
    pending = store.mint_launch(ORIGIN, frozenset({VIEW}), mode="view_only")
    assert store.observe(generation="g2") == "revoked"
    with pytest.raises(SessionRefused) as revoked:
        auth(made)
    assert revoked.value.reason == "revoked"
    assert store.summary() == {"sessions": 0, "launches_pending": 0}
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
    assert len(ended) == 3


def test_a_recheck_refuses_ended_authority_without_counting_as_use() -> None:
    clock = [1000.0]
    store = BrowserSessionStore(generation="g1", authorization=1, clock=lambda: clock[0])
    made = store.exchange(
        store.mint_launch(ORIGIN, frozenset({VIEW, DECIDE}), mode="decisions"),
        store.issue_nonce(ORIGIN),
        ORIGIN,
        lifetime_seconds=HOUR,
        idle_seconds=HOUR,
        allowed=frozenset({VIEW, DECIDE}),
        mode="decisions",
    )
    session = made.session
    limits = {"lifetime_seconds": HOUR, "idle_seconds": HOUR}
    store.recheck(session, mode="decisions", **limits)
    clock[0] += 60
    store.recheck(session, mode="decisions", **limits)
    assert session.last_activity == 1000.0  # not use
    with pytest.raises(SessionRefused) as idle:
        store.recheck(session, mode="decisions", lifetime_seconds=HOUR, idle_seconds=30)
    assert idle.value.reason == "idle"
    with pytest.raises(SessionRefused) as again:
        store.recheck(session, mode="decisions", **limits)
    assert again.value.reason == "idle"
    assert not store.alive(session)


# -- writes queued behind the single writer -------------------------------------------------------


def _hold(review: Review) -> tuple[Callable[[], None], Callable[[], int]]:
    """Take the single writer's slot (as a long write would); answers release and waiting."""

    limiter = review.runtime.write_limiter
    portal = review.client.portal
    holder = object()
    portal.call(limiter.acquire_on_behalf_of, holder)

    def release() -> None:
        portal.call(limiter.release_on_behalf_of, holder)

    def waiting() -> int:
        return int(portal.call(lambda: limiter.statistics().tasks_waiting))

    return release, waiting


def _queued(review: Review, send: Callable[[], Any], revoke: Callable[[], None]) -> Any:
    """``send`` while the writer is busy; ``revoke`` once it waits; then the writer frees."""

    release, waiting = _hold(review)
    answer: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: answer.setdefault("response", send()), daemon=True)
    try:
        thread.start()
        deadline = time.monotonic() + 10
        while waiting() < 1:
            assert time.monotonic() < deadline, "the request never queued for the writer"
            time.sleep(0.01)
        revoke()
    finally:
        release()
    thread.join(timeout=20)
    assert "response" in answer
    return answer["response"]


@pytest.mark.parametrize(
    ("revocation", "reason"),
    [
        ("sign_out", "signed_out"),
        ("sign_out_all", "revoked"),
        ("credential", "revoked"),
        ("view_only", "mode"),
        ("off", "off"),
    ],
)
def test_a_decision_queued_before_a_revocation_never_starts(
    review: Review, monkeypatch: pytest.MonkeyPatch, revocation: str, reason: str
) -> None:
    configured = {"token": TOKEN}  # the token the server started with
    review.runtime._credential = credential_generation(lambda: configured["token"])
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    before = _decisions(review)
    called: list[object] = []
    real = review.service.approve
    monkeypatch.setattr(
        review.service, "approve", lambda *a, **k: (called.append(a), real(*a, **k))[1]
    )
    session = next(iter(review.runtime.store._sessions.values()))

    def revoke() -> None:
        if revocation == "sign_out":
            review.runtime.store.sign_out(session)
        elif revocation == "sign_out_all":
            review.runtime.sign_out_all()
        elif revocation == "credential":
            configured["token"] = generate_token()
        else:
            review.service.update_settings({"browser_review_mode": revocation})

    response = _queued(
        review,
        lambda: review.post(
            "/review/api/decide",
            {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]},
            cookie,
            proof,
        ),
        revoke,
    )
    assert response.status_code == 401, response.text
    assert response.json()["error"] == reason
    assert called == []
    assert _decisions(review) == before


def test_a_job_control_queued_before_job_control_is_taken_away_never_starts(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = FakeRuns()
    monkeypatch.setattr(review.service, "operation_runs", runs, raising=False)
    review.settings(browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    listed = review.get("/review/api/jobs", cookie, proof).json()["jobs"]
    refs = review.runtime.refs
    ref = next(job["ref"] for job in listed if refs.run_id(job["ref"]) == "run-audit")
    response = _queued(
        review,
        lambda: review.post(f"/review/api/jobs/{ref}/control", {"action": "pause"}, cookie, proof),
        lambda: review.service.update_settings({"browser_review_job_controls": False}),
    )
    assert response.status_code == 401 and response.json()["error"] == "mode"
    assert runs.calls == []


def test_a_bulk_commit_queued_before_a_sign_out_never_starts(review: Review) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    preview = review.post(
        "/review/api/bulk/preview", {"action": "keep", "refs": [row["ref"]]}, cookie, proof
    ).json()
    before = _decisions(review)
    session = next(iter(review.runtime.store._sessions.values()))
    response = _queued(
        review,
        lambda: review.post("/review/api/bulk/commit", {"token": preview["token"]}, cookie, proof),
        lambda: review.runtime.store.sign_out(session),
    )
    assert response.status_code == 401 and response.json()["error"] == "signed_out"
    assert _decisions(review) == before


def test_a_decision_that_has_started_finishes_after_a_sign_out(
    review: Review, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    before = _decisions(review)
    started, carry_on = threading.Event(), threading.Event()
    real = review.service.approve

    def slow(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert carry_on.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(review.service, "approve", slow)
    answer: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: answer.setdefault(
            "response",
            review.post(
                "/review/api/decide",
                {"ref": row["ref"], "action": "approve", "precondition": row["precondition"]},
                cookie,
                proof,
            ),
        ),
        daemon=True,
    )
    thread.start()
    assert started.wait(10)
    review.runtime.sign_out_all()
    carry_on.set()
    thread.join(timeout=20)
    assert answer["response"].status_code == 200
    assert _decisions(review) == before + 1


# -- one browser, two tabs ------------------------------------------------------------------------


@dataclass
class Jar:
    """The browser profile's one cookie for Review, shared by its tabs."""

    cookie: str | None = None

    def take(self, response: Any) -> None:
        for header in response.headers.get_list("set-cookie"):
            name, _sep, rest = header.partition("=")
            if name.strip() != COOKIE_NAME:
                continue
            value = rest.split(";", 1)[0].strip().strip('"')
            self.cookie = None if "max-age=0" in header.casefold() or not value else value


def _exchange(review: Review, jar: Jar) -> tuple[Any, str]:
    code = review.runtime.launch("ipv4")["url"].split("#launch=", 1)[1]
    headers = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
    if jar.cookie is not None:
        headers["Cookie"] = f"{COOKIE_NAME}={jar.cookie}"
    response = review.client.post(
        "/review/session/exchange", json={"code": code, "nonce": review.nonce()}, headers=headers
    )
    jar.take(response)
    return response, response.json().get("proof", "")


def test_an_older_tab_never_signs_out_the_tab_that_replaced_it(review: Review) -> None:
    jar = Jar()
    first, proof_a = _exchange(review, jar)
    assert first.status_code == 200 and jar.cookie
    cookie_a = jar.cookie
    second, proof_b = _exchange(review, jar)  # a new launch in another tab of the browser
    assert second.status_code == 200 and second.json()["replaced"] is True
    assert jar.cookie and jar.cookie != cookie_a and proof_b != proof_a

    # The older tab still sends the browser's (now the newer tab's) cookie, with its own proof.
    reads = [
        review.get("/review/api/session", jar.cookie, proof_a),
        review.get("/review/api/queue?state=decide", jar.cookie, proof_a),
        review.get("/review/api/events", jar.cookie, proof_a),
        review.post("/review/session/sign-out", {}, jar.cookie, proof_a),
    ]
    for response in reads:
        jar.take(response)
        assert response.status_code == 401
        assert response.json()["error"] == "replaced"
        assert response.json()["message"] == "Review was opened in another tab."
        assert not response.headers.get_list("set-cookie")
    # A proof no tab was given is refused the same way, and says only that.
    stranger = review.get("/review/api/session", jar.cookie, "not-a-proof")
    assert stranger.status_code == 401 and stranger.json()["error"] == "proof"
    # A sign-in link that expired, opened in a third tab, leaves the cookie too.
    stale = review.client.post(
        "/review/session/exchange",
        json={"code": "expired-code", "nonce": review.nonce()},
        headers={
            "Origin": ORIGIN,
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"{COOKIE_NAME}={jar.cookie}",
        },
    )
    jar.take(stale)
    assert stale.status_code == 401 and not stale.headers.get_list("set-cookie")

    # The newer tab carries on with the cookie it was given.
    assert review.get("/review/api/session", jar.cookie, proof_b).status_code == 200
    # Its own Sign out still clears the cookie.
    out = review.post("/review/session/sign-out", {}, jar.cookie, proof_b)
    jar.take(out)
    assert out.status_code == 200 and jar.cookie is None


# -- Skip and its undo ----------------------------------------------------------------------------


def test_a_view_only_session_can_undo_its_own_skip(review: Review) -> None:
    review.settings(browser_review_mode="view_only")
    cookie, proof = review.sign_in()
    row = _row(review, cookie, proof)
    ref = row["ref"]
    skipped = review.post("/review/api/decide", {"ref": ref, "action": "skip"}, cookie, proof)
    assert skipped.status_code == 200 and skipped.json()["result"] == "skipped"
    listed = review.get("/review/api/queue?state=skipped", cookie, proof).json()["rows"]
    assert [item["ref"] for item in listed] == [ref]
    undone = review.post("/review/api/decide", {"ref": ref, "action": "unskip"}, cookie, proof)
    assert undone.status_code == 200, undone.text
    assert undone.json()["result"] == "unskipped"
    assert review.get("/review/api/queue?state=skipped", cookie, proof).json()["rows"] == []
    assert review.get(f"/review/api/rows/{ref}", cookie, proof).json()["skipped"] is False
    # Deciding still needs Allow Review decisions.
    approve = review.post(
        "/review/api/decide",
        {"ref": ref, "action": "approve", "precondition": row["precondition"]},
        cookie,
        proof,
    )
    assert approve.status_code == 403


# -- the listener's own busy reply ----------------------------------------------------------------


def _scope() -> dict[str, Any]:
    return {"type": "http", "method": "GET", "path": "/review", "headers": []}


def _headers(start: dict[str, Any]) -> dict[bytes, bytes]:
    return {name.lower(): value for name, value in start["headers"]}


def test_past_its_limit_review_answers_its_own_busy_reply() -> None:
    async def main() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        entered, release = asyncio.Event(), asyncio.Event()

        async def slow(scope: Any, receive: Any, send: Any) -> None:
            entered.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b""}

        def collector(into: list[dict[str, Any]]) -> Callable[[Any], Any]:
            async def send(message: Any) -> None:
                into.append(message)

            return send

        capacity = ReviewCapacity(slow, limit=1)
        first: list[dict[str, Any]] = []
        busy: list[dict[str, Any]] = []
        after: list[dict[str, Any]] = []
        running = asyncio.create_task(capacity(_scope(), receive, collector(first)))
        await entered.wait()
        await capacity(_scope(), receive, collector(busy))
        release.set()
        await running
        await capacity(_scope(), receive, collector(after))
        return first, busy, after

    first, busy, after = asyncio.run(main())
    assert first[0]["status"] == 200 and after[0]["status"] == 200
    start, body = busy
    assert start["status"] == 503
    headers = _headers(start)
    assert headers[b"content-security-policy"] == CONTENT_SECURITY_POLICY.encode()
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-frame-options"] == b"DENY"
    assert headers[b"connection"] == b"close"
    assert headers[b"content-type"].startswith(b"application/json")
    assert json.loads(body["body"]) == {"error": "busy", "message": BUSY_MESSAGE, "action": "retry"}

    # The bound on open connections answers the same way.
    async def unused(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError("a full listener runs no route")

    opened = ReviewCapacity(unused, limit=2, connections=lambda: 2)
    assert opened.full()
    busy_again: list[dict[str, Any]] = []

    async def collect(message: Any) -> None:
        busy_again.append(message)

    async def nothing() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    asyncio.run(opened(_scope(), nothing, collect))
    assert busy_again[0]["status"] == 503


def test_the_listener_answers_busy_with_review_headers_over_a_real_socket() -> None:
    gate = threading.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        while not gate.is_set():
            await asyncio.sleep(0.01)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"done"})

    bound = bind_review_listener(0)
    port = bound.addresses[0].port
    server = review_server(app, bound, limit=2)
    assert server.config.limit_concurrency is None  # Uvicorn's plain 503 never answers
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=list(bound.sockets))), daemon=True
    )
    thread.start()
    held: dict[str, Any] = {}

    def first() -> None:
        connection = http.client.HTTPConnection(IPV4_LOOPBACK, port, timeout=20)
        try:
            connection.request("GET", "/review", headers={"Host": f"127.0.0.1:{port}"})
            held["status"] = connection.getresponse().status
        finally:
            connection.close()

    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not server.started:
            time.sleep(0.02)
        waiter = threading.Thread(target=first, daemon=True)
        waiter.start()
        while time.monotonic() < deadline and len(server.server_state.tasks) < 1:
            time.sleep(0.02)
        connection = http.client.HTTPConnection(IPV4_LOOPBACK, port, timeout=20)
        try:
            connection.request("GET", "/review", headers={"Host": f"127.0.0.1:{port}"})
            response = connection.getresponse()
            body = json.loads(response.read())
            assert response.status == 503
            assert response.getheader("Content-Security-Policy") == CONTENT_SECURITY_POLICY
            assert response.getheader("Cache-Control") == "no-store"
            assert body == {"error": "busy", "message": BUSY_MESSAGE, "action": "retry"}
        finally:
            connection.close()
        gate.set()
        waiter.join(timeout=20)
        assert held["status"] == 200
    finally:
        gate.set()
        server.should_exit = True
        thread.join(timeout=20)


def test_jobs_name_their_controls_without_stop(review: Review, monkeypatch: Any) -> None:
    runs = FakeRuns()
    monkeypatch.setattr(review.service, "operation_runs", runs, raising=False)
    review.settings(browser_review_job_controls=True)
    cookie, proof = review.sign_in()
    session = review.get("/review/api/session", cookie, proof).json()
    assert JOBS in session["permissions"]
    for job in review.get("/review/api/jobs", cookie, proof).json()["jobs"]:
        # 0.8.61's shared controls: Pause, Continue and Cancel, never Stop.
        assert set(job["controls"]) == {"pause", "continue", "cancel"}

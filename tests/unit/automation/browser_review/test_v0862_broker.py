"""Review in a browser's native launch broker on the automation API (0.8.62, T0913)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beatneat.automation.access import ApiTokens
from beatneat.automation.api import create_api_app
from beatneat.automation.browser_review import broker
from beatneat.automation.browser_review.broker import Launch, native_request_refusal
from beatneat.cli import main

from .conftest import TOKEN, Review

pytestmark = pytest.mark.allow_loopback
PLAYBACK = "playback-token-0862-tests"
API = "http://127.0.0.1:8765"


def _api(review: Review) -> TestClient:
    tokens = ApiTokens(full=TOKEN, full_source="argument", playback=PLAYBACK)
    app = create_api_app(review.service, tokens=tokens, browser_review=review.runtime)
    return TestClient(app, base_url=API)


def _bearer(token: str = TOKEN, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


def test_a_native_client_gets_a_one_time_launch(review: Review) -> None:
    with _api(review) as client:
        response = client.post("/v1/review-browser/launch", json={}, headers=_bearer())
        assert response.status_code == 200, response.text
        document = response.json()
        assert document["origin"] == "http://127.0.0.1:8767"
        assert document["url"].startswith("http://127.0.0.1:8767/review#launch=")
        assert document["expires_in_seconds"] == 60
        assert set(document["permissions"]) == {"view", "decide"}
        assert response.headers["cache-control"] == "no-store"
        six = client.post("/v1/review-browser/launch", json={"family": "ipv6"}, headers=_bearer())
        assert six.json()["origin"] == "http://[::1]:8767"


@pytest.mark.parametrize(
    "header",
    [
        {"Origin": "http://127.0.0.1:8767"},
        {"Origin": "null"},
        {"Cookie": "mp3c_review=anything"},
        {"Referer": "http://127.0.0.1:8767/review"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Mode": "cors"},
        {"Sec-Fetch-Dest": "empty"},
    ],
)
def test_the_broker_refuses_anything_a_browser_sends(
    review: Review, header: dict[str, str]
) -> None:
    with _api(review) as client:
        response = client.post("/v1/review-browser/launch", json={}, headers=_bearer(**header))
        assert response.status_code == 403
        assert response.json()["detail"]["error"] == "native_only"
    assert review.runtime.store.summary()["launches_pending"] == 0


@pytest.mark.parametrize("host", ["localhost:8765", "127.0.0.1:9999", "[::1]:8765", "evil:8765"])
def test_the_broker_needs_the_literal_loopback_host_of_its_socket(
    review: Review, host: str
) -> None:
    with _api(review) as client:
        response = client.post("/v1/review-browser/launch", json={}, headers=_bearer(Host=host))
        assert response.status_code == 403
    assert review.runtime.store.summary()["launches_pending"] == 0


def test_the_playback_token_and_no_token_cannot_mint(review: Review) -> None:
    with _api(review) as client:
        assert client.post("/v1/review-browser/launch", json={}).status_code == 401
        refused = client.post("/v1/review-browser/launch", json={}, headers=_bearer(PLAYBACK))
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"] == "token_scope_refused"
        assert client.get("/v1/review-browser/status", headers=_bearer(PLAYBACK)).status_code == 403


def test_status_and_sign_out_all(review: Review) -> None:
    cookie, proof = review.sign_in()
    with _api(review) as client:
        status = client.get("/v1/review-browser/status", headers=_bearer()).json()
        assert status["enabled"] is True and status["sessions"] == 1
        assert status["apply_in_browser"] is False
        assert "url" not in status
        busy = client.get("/v1/status/busy", headers=_bearer()).json()
        assert busy["browser_review"]["origins"] == ["http://127.0.0.1:8767", "http://[::1]:8767"]
        signed_out = client.post("/v1/review-browser/sign-out", json={}, headers=_bearer()).json()
        assert signed_out == {"signed_out": 1}
    assert review.get("/review/api/session", cookie, proof).status_code == 401


def test_a_launch_is_refused_while_review_is_off(review: Review) -> None:
    review.settings(browser_review_mode="off")
    with _api(review) as client:
        response = client.post("/v1/review-browser/launch", json={}, headers=_bearer())
        assert response.status_code == 400
        assert "off" in response.json()["detail"]


def test_a_server_without_review_says_so(review: Review) -> None:
    app = create_api_app(review.service, api_token=TOKEN)
    with TestClient(app, base_url=API) as client:
        response = client.post("/v1/review-browser/launch", json={}, headers=_bearer())
        assert response.status_code == 503
        assert response.json()["detail"]["error"] == "browser_review_unavailable"


def test_native_request_refusal_reads_only_headers_and_the_socket() -> None:
    class Headers:
        def __init__(self, values: dict[str, list[str]]) -> None:
            self.values = values

        def getlist(self, key: str) -> list[str]:
            return self.values.get(key, [])

    def request(headers: dict[str, list[str]], server: Any) -> Any:
        return SimpleNamespace(headers=Headers(headers), scope={"server": server})

    assert (
        native_request_refusal(request({"host": ["127.0.0.1:8765"]}, ("127.0.0.1", 8765))) is None
    )
    assert native_request_refusal(request({"host": ["[::1]:8765"]}, ("::1", 8765))) is None
    assert native_request_refusal(request({"host": ["[::1]:8765"]}, ("127.0.0.1", 8765)))
    assert native_request_refusal(request({"host": ["127.0.0.1:8765"] * 2}, ("127.0.0.1", 8765)))
    assert native_request_refusal(request({}, ("127.0.0.1", 8765)))


def test_the_terminal_opens_review_without_printing_the_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
) -> None:
    secret = "the-one-time-code-must-never-print"
    opened: list[str] = []

    def fake_launch(endpoint: tuple[str, int], access: str, *, family: str = "ipv4") -> Launch:
        assert endpoint == ("127.0.0.1", 8765)
        assert access == TOKEN
        return Launch(
            url=f"http://127.0.0.1:8767/review#launch={secret}",
            origin="http://127.0.0.1:8767",
            expires_in_seconds=60,
            permissions=("view",),
            mode="view_only",
        )

    def fake_open(launch: Launch) -> bool:
        opened.append(launch.url)
        return True

    monkeypatch.setattr(broker, "launch_from", fake_launch)
    monkeypatch.setattr(broker, "open_launch", fake_open)
    for arguments in (
        ["automation", "review-browser", "open", "--url", API, "--token", TOKEN],
        ["automation", "review-browser", "open", "--url", API, "--token", TOKEN, "--json"],
    ):
        assert main(arguments) == 0
        captured = capsys.readouterr()
        assert secret not in captured.out + captured.err
        assert TOKEN not in captured.out + captured.err
        assert "http://127.0.0.1:8767" in captured.out
    assert len(opened) == 2
    assert repr(fake_launch(("127.0.0.1", 8765), TOKEN)).count(secret) == 0

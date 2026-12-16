"""Shared fixtures of the Review in a browser tests (0.8.62, T0913)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.browser_review.app import (
    COOKIE_NAME,
    BrowserReviewRuntime,
    create_browser_review_app,
)
from beatneat.automation.browser_review.listener import BoundListener, ListenerAddress
from beatneat.automation.browser_review.sessions import authentication_generation
from beatneat.automation.service import AutomationService

PORT = 8767
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = "full-access-token-0862-tests"
BOUND = BoundListener(
    sockets=(),
    addresses=(
        ListenerAddress("ipv4", "127.0.0.1", PORT),
        ListenerAddress("ipv6", "::1", PORT),
    ),
)
_NONCE = re.compile(r'<meta name="mp3c-bootstrap" content="([^"]*)">')


@dataclass
class Review:
    seeded: UatSeedResult
    service: AutomationService
    runtime: BrowserReviewRuntime
    client: TestClient

    def settings(self, **changes: Any) -> None:
        self.service.update_settings(dict(changes))
        self.runtime.settings.forget()

    def nonce(self) -> str:
        page = self.client.get("/review")
        assert page.status_code == 200
        found = _NONCE.search(page.text)
        assert found is not None
        return found.group(1)

    def sign_in(self, *, family: str = "ipv4") -> tuple[str, str]:
        launch = self.runtime.launch(family)
        code = launch["url"].split("#launch=", 1)[1]
        response = self.client.post(
            "/review/session/exchange",
            json={"code": code, "nonce": self.nonce()},
            headers={"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"},
        )
        assert response.status_code == 200, response.text
        cookie = response.cookies.get(COOKIE_NAME) or _cookie_of(response)
        return cookie, response.json()["proof"]

    def get(self, path: str, cookie: str | None, proof: str | None, **headers: str) -> Any:
        sent = dict(headers)
        if cookie is not None:
            sent["Cookie"] = f"{COOKIE_NAME}={cookie}"
        if proof is not None:
            sent["X-Review-Proof"] = proof
        return self.client.get(path, headers=sent)

    def post(
        self,
        path: str,
        body: dict[str, Any],
        cookie: str | None,
        proof: str | None,
        *,
        origin: str | None = ORIGIN,
    ) -> Any:
        sent = {"Sec-Fetch-Site": "same-origin"}
        if origin is not None:
            sent["Origin"] = origin
        if cookie is not None:
            sent["Cookie"] = f"{COOKIE_NAME}={cookie}"
        if proof is not None:
            sent["X-Review-Proof"] = proof
        return self.client.post(path, json=body, headers=sent)


def _cookie_of(response: Any) -> str:
    for header in response.headers.get_list("set-cookie"):
        name, _sep, rest = header.partition("=")
        if name.strip() == COOKIE_NAME:
            return rest.split(";", 1)[0]
    raise AssertionError("no session cookie")


@pytest.fixture
def review(tmp_path: Path) -> Iterator[Review]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-browser-review")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"browser_review_mode": "decisions"})
        runtime = BrowserReviewRuntime(
            service, generation=authentication_generation(TOKEN), bound=BOUND
        )
        app = create_browser_review_app(runtime)
        with TestClient(app, base_url=ORIGIN) as client:
            yield Review(seeded, service, runtime, client)
    finally:
        service.close()

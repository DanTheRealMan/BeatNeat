"""Review in a browser's guard (0.8.62, T0913): Host, Origin, Fetch Metadata, CORS, headers."""

from __future__ import annotations

import asyncio
import json
import socket
from typing import Any

import pytest

from beatneat.automation.browser_review.guard import (
    CACHEABLE_MARKER,
    CONTENT_SECURITY_POLICY,
    MAX_BODY_BYTES,
    ReviewGuard,
    check_request,
)
from beatneat.automation.browser_review.listener import BoundListener, ListenerAddress

# asyncio.run needs its loop's own loopback socket pair.
pytestmark = pytest.mark.allow_loopback

PORT = 8767
BOUND = BoundListener(
    sockets=(),
    addresses=(
        ListenerAddress("ipv4", "127.0.0.1", PORT),
        ListenerAddress("ipv6", "::1", PORT),
    ),
)


def _scope(
    *,
    method: str = "GET",
    host: str | None = "127.0.0.1:8767",
    server: tuple[str, int] = ("127.0.0.1", PORT),
    headers: list[tuple[str, str]] | None = None,
    scheme: str = "http",
) -> dict[str, Any]:
    raw = [] if host is None else [(b"host", host.encode())]
    raw += [(name.encode(), value.encode()) for name, value in headers or []]
    return {
        "type": "http",
        "method": method,
        "path": "/review",
        "scheme": scheme,
        "headers": raw,
        "server": server,
    }


def _post(headers: list[tuple[str, str]] | None = None, **kwargs: Any) -> dict[str, Any]:
    base = [
        ("origin", "http://127.0.0.1:8767"),
        ("content-type", "application/json"),
        ("content-length", "2"),
        ("sec-fetch-site", "same-origin"),
    ]
    return _scope(method="POST", headers=[*base, *(headers or [])], **kwargs)


def _code(scope: dict[str, Any]) -> int | None:
    refusal = check_request(scope, BOUND)
    return None if refusal is None else refusal[0]


@pytest.mark.parametrize(
    ("host", "server"),
    [
        (None, ("127.0.0.1", PORT)),
        ("localhost:8767", ("127.0.0.1", PORT)),
        ("LOCALHOST:8767", ("127.0.0.1", PORT)),
        ("127.0.0.1", ("127.0.0.1", PORT)),
        ("127.0.0.1:8768", ("127.0.0.1", PORT)),
        ("rebind.example:8767", ("127.0.0.1", PORT)),
        ("[::1]:8767", ("127.0.0.1", PORT)),
        ("127.0.0.1:8767", ("::1", PORT)),
        ("0.0.0.0:8767", ("127.0.0.1", PORT)),
        ("127.0.0.1:8767", ("127.0.0.1", 9999)),
        ("127.0.0.1:8767", ("192.0.2.5", PORT)),
    ],
)
def test_only_the_exact_host_of_the_receiving_socket_is_accepted(
    host: str | None, server: tuple[str, int]
) -> None:
    assert _code(_scope(host=host, server=server)) == 421


def test_the_exact_hosts_of_both_sockets_are_accepted() -> None:
    assert _code(_scope()) is None
    assert _code(_scope(host="[::1]:8767", server=("::1", PORT))) is None


def test_a_repeated_host_header_is_refused() -> None:
    scope = _scope(headers=[("host", "127.0.0.1:8767")])
    assert _code(scope) == 421


def test_forwarding_headers_change_nothing() -> None:
    scope = _scope(
        host="rebind.example:8767",
        headers=[("x-forwarded-host", "127.0.0.1:8767"), ("forwarded", "host=127.0.0.1:8767")],
    )
    assert _code(scope) == 421


def test_https_scheme_is_not_this_listener() -> None:
    assert _code(_scope(scheme="https")) == 421


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:8767",
        "http://127.0.0.1:8765",
        "http://[::1]:8767",
        "https://127.0.0.1:8767",
        "http://evil.example",
        "null",
    ],
)
def test_a_foreign_origin_is_refused_on_reads_and_posts(origin: str) -> None:
    assert _code(_scope(headers=[("origin", origin)])) == 403
    post = _post()
    post["headers"] = [
        (name, origin.encode() if name == b"origin" else value) for name, value in post["headers"]
    ]
    assert _code(post) == 403


def test_a_same_origin_get_may_omit_origin_but_a_post_may_not() -> None:
    assert _code(_scope()) is None
    post = _post()
    post["headers"] = [item for item in post["headers"] if item[0] != b"origin"]
    assert _code(post) == 403
    assert _code(_post()) is None


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_and_same_site_fetch_metadata_is_refused(site: str) -> None:
    assert _code(_scope(headers=[("sec-fetch-site", site)])) == 403


def test_a_navigation_the_user_started_is_accepted() -> None:
    assert _code(_scope(headers=[("sec-fetch-site", "none")])) is None


def test_a_post_must_be_same_origin_fetch_metadata() -> None:
    post = _post()
    post["headers"] = [
        (name, b"none" if name == b"sec-fetch-site" else value) for name, value in post["headers"]
    ]
    assert _code(post) == 403


def test_no_preflight_and_only_get_head_and_post() -> None:
    assert _code(_scope(method="OPTIONS", headers=[("origin", "http://evil.example")])) == 403
    assert _code(_scope(method="OPTIONS")) == 403
    for method in ("PUT", "DELETE", "PATCH", "TRACE", "CONNECT"):
        assert _code(_scope(method=method)) == 405


def test_a_post_needs_a_bounded_json_body_with_a_length() -> None:
    def post_with(**replace: str | None) -> dict[str, Any]:
        scope = _post()
        headers = [
            (name, value) for name, value in scope["headers"] if name.decode() not in replace
        ]
        headers += [(name.encode(), value.encode()) for name, value in replace.items() if value]
        scope["headers"] = headers
        return scope

    assert _code(post_with(**{"content-type": "text/plain"})) == 415
    assert _code(post_with(**{"content-type": "application/x-www-form-urlencoded"})) == 415
    assert _code(post_with(**{"content-type": None})) == 415
    assert _code(post_with(**{"content-length": None})) == 411
    assert _code(post_with(**{"content-length": str(MAX_BODY_BYTES + 1)})) == 413
    chunked = post_with()
    chunked["headers"].append((b"transfer-encoding", b"chunked"))
    assert _code(chunked) == 411
    assert _code(post_with(**{"content-type": "application/json; charset=utf-8"})) is None


def _run(app: Any, scope: dict[str, Any], body: bytes = b"") -> tuple[int, dict[bytes, bytes]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(item for item in sent if item["type"] == "http.response.start")
    return start["status"], {name.lower(): value for name, value in start["headers"]}


async def _leaky_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """An app that tries to send CORS and caching headers of its own."""

    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"access-control-allow-origin", b"*"),
                (b"access-control-allow-credentials", b"true"),
                (b"cache-control", b"public, max-age=600"),
                (b"server", b"uvicorn"),
                (b"content-type", b"text/html"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": b"ok"})


def _assert_security_headers(headers: dict[bytes, bytes]) -> None:
    assert headers[b"content-security-policy"] == CONTENT_SECURITY_POLICY.encode()
    assert b"frame-ancestors 'none'" in headers[b"content-security-policy"]
    assert b"default-src 'none'" in headers[b"content-security-policy"]
    assert b"base-uri 'none'" in headers[b"content-security-policy"]
    assert b"form-action 'self'" in headers[b"content-security-policy"]
    assert headers[b"x-frame-options"] == b"DENY"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert headers[b"referrer-policy"] == b"no-referrer"
    assert headers[b"cross-origin-opener-policy"] == b"same-origin"
    assert headers[b"cross-origin-resource-policy"] == b"same-origin"
    assert not any(name.startswith(b"access-control-") for name in headers)
    assert b"server" not in headers


def test_every_answer_carries_the_security_headers_and_no_cors() -> None:
    guard = ReviewGuard(_leaky_app, BOUND)  # type: ignore[arg-type]
    status, headers = _run(guard, _scope())
    assert status == 200
    _assert_security_headers(headers)
    assert headers[b"cache-control"] == b"no-store"


def test_refusals_carry_the_security_headers_too() -> None:
    guard = ReviewGuard(_leaky_app, BOUND)  # type: ignore[arg-type]
    for scope in (
        _scope(host="localhost:8767"),
        _scope(headers=[("origin", "http://evil.example")]),
        _scope(method="OPTIONS"),
        _scope(method="PUT"),
    ):
        status, headers = _run(guard, scope)
        assert status in {403, 405, 421}
        _assert_security_headers(headers)
        assert headers[b"cache-control"] == b"no-store"
        assert headers[b"content-type"].startswith(b"application/json")


def test_only_a_marked_asset_may_be_cached() -> None:
    async def asset(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(CACHEABLE_MARKER, b"1"), (b"content-type", b"text/css")],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    status, headers = _run(ReviewGuard(asset, BOUND), _scope())  # type: ignore[arg-type]
    assert status == 200
    assert headers[b"cache-control"] == b"public, max-age=31536000, immutable"
    assert CACHEABLE_MARKER not in headers
    _assert_security_headers(headers)


def test_websockets_are_refused() -> None:
    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    scope = {"type": "websocket", "headers": [(b"host", b"127.0.0.1:8767")], "server": BOUND}
    asyncio.run(ReviewGuard(_leaky_app, BOUND)(scope, receive, send))  # type: ignore[arg-type]
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_the_refusal_body_names_no_header_value() -> None:
    guard = ReviewGuard(_leaky_app, BOUND)  # type: ignore[arg-type]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(guard(_scope(host="secret-host.example:8767"), receive, send))
    body = json.loads(next(item for item in sent if item["type"] == "http.response.body")["body"])
    assert body["error"] == "wrong_host"
    assert "secret-host" not in json.dumps(body)


def test_socket_constants_exist_for_this_platform() -> None:
    assert socket.AF_INET is not None

"""The checks before routing, and the headers on every response, of Review in a browser.

``ReviewGuard`` is plain ASGI middleware around the whole Review app, so it runs before
authentication, assets or any route (0.8.62, T0913):

* **Exact Host for the socket that took the request.** ``127.0.0.1:<port>`` on the IPv4 socket,
  ``[::1]:<port>`` on the IPv6 one. A missing, repeated or other Host (``localhost``, a name
  that resolves to loopback, the other socket's literal) is refused with 421 before anything
  else: a website that resolves its own name to this computer (DNS rebinding) arrives with its
  own Host. Forwarding headers are never read.
* **Exact Origin.** A request that names an Origin other than this socket's exact origin
  (scheme, literal address and port) is refused, on reads too. Every POST must name it.
* **Fetch Metadata.** A ``Sec-Fetch-Site`` other than ``same-origin`` (or ``none`` for a
  typed or launched address on a GET) is refused.
* **No CORS.** ``OPTIONS`` (a preflight) is refused and no ``Access-Control-*`` header is ever
  sent; only GET, HEAD and POST are served. A POST must be a bounded JSON body with a length.
* **Headers.** Every response, errors included, carries a strict Content Security Policy
  (``default-src 'none'`` and only this origin's own scripts, styles, images, fonts and
  connections, ``frame-ancestors 'none'``, ``base-uri 'none'``, ``form-action 'self'``),
  ``X-Frame-Options: DENY``, ``nosniff``, ``Referrer-Policy: no-referrer``, the
  cross-origin opener and resource policies, and ``Cache-Control: no-store`` unless the route
  marked a content-hashed asset as cacheable.

``ReviewCapacity`` (0.8.62 hardening, T0976) sits outside the guard, in place of Uvicorn's own
concurrency limit: past ``limit`` requests in flight or open connections it answers Review's own
503 ``busy`` JSON (``"action": "retry"``) with the same security headers, and closes the
connection. Uvicorn's limit answered a plain-text 503 before any of Review's code ran.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Final

from .listener import BoundListener, ListenerAddress

type Scope = MutableMapping[str, Any]
type Message = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[Message]]
type Send = Callable[[Message], Awaitable[None]]
type ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MAX_BODY_BYTES: Final = 64 * 1024
CONTENT_SECURITY_POLICY: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
    "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)
SECURITY_HEADERS: Final[tuple[tuple[bytes, bytes], ...]] = (
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode("ascii")),
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
    (b"x-robots-tag", b"noindex, nofollow"),
)
_REPLACED: Final = frozenset(name for name, _value in SECURITY_HEADERS) | {
    b"server",
    b"x-powered-by",
}
# The marker a route sets on a content-hashed asset that may be cached (the guard replaces it).
CACHEABLE_MARKER: Final = b"x-review-cacheable"
_CACHEABLE: Final = b"public, max-age=31536000, immutable"
_METHODS: Final = frozenset({"GET", "HEAD", "POST"})


def _headers(scope: Scope, name: bytes) -> list[bytes]:
    return [value for key, value in scope.get("headers", ()) if key.lower() == name]


def request_address(scope: Scope, bound: BoundListener) -> ListenerAddress | None:
    """The bound address that took the request (``scope["server"]``), or None."""

    server = scope.get("server")
    if not isinstance(server, (tuple, list)) or len(server) < 2:
        return None
    host, port = server[0], server[1]
    if not isinstance(host, str) or not isinstance(port, int):
        return None
    return bound.address_for(host, port)


def check_request(scope: Scope, bound: BoundListener) -> tuple[int, str, str] | None:
    """Why the guard refuses this request (status, error code, plain message), else None."""

    address = request_address(scope, bound)
    if address is None or scope.get("scheme") != "http":
        return 421, "wrong_address", "This address does not serve Review."
    hosts = _headers(scope, b"host")
    if len(hosts) != 1 or hosts[0] != address.authority.encode("ascii"):
        return 421, "wrong_host", "This address does not serve Review."
    method = str(scope.get("method", "")).upper()
    origins = _headers(scope, b"origin")
    if len(origins) > 1 or (origins and origins[0] != address.origin.encode("ascii")):
        return 403, "cross_origin", "Requests from other websites are refused."
    if method == "OPTIONS":
        return 403, "cross_origin", "Requests from other websites are refused."
    if method not in _METHODS:
        return 405, "method", "This request is not supported."
    sites = _headers(scope, b"sec-fetch-site")
    if len(sites) > 1:
        return 403, "cross_origin", "Requests from other websites are refused."
    site = sites[0].lower() if sites else None
    if site is not None and site not in {b"same-origin", b"none"}:
        return 403, "cross_origin", "Requests from other websites are refused."
    if method == "POST":
        if not origins or (site is not None and site != b"same-origin"):
            return 403, "cross_origin", "Requests from other websites are refused."
        types = _headers(scope, b"content-type")
        if len(types) != 1 or types[0].split(b";")[0].strip().lower() != b"application/json":
            return 415, "content_type", "This request is not supported."
        lengths = _headers(scope, b"content-length")
        if _headers(scope, b"transfer-encoding") or len(lengths) != 1:
            return 411, "length", "This request is not supported."
        try:
            length = int(lengths[0])
        except ValueError:
            return 400, "length", "This request is not supported."
        if not 0 <= length <= MAX_BODY_BYTES:
            return 413, "too_large", "This request is too large."
    return None


def with_security_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """``headers`` without CORS and replaced headers, plus the security headers and caching."""

    cacheable = any(name.lower() == CACHEABLE_MARKER for name, _value in headers)
    kept = [
        (name, value)
        for name, value in headers
        if name.lower() not in _REPLACED
        and name.lower() != CACHEABLE_MARKER
        and name.lower() != b"cache-control"
        and not name.lower().startswith(b"access-control-")
    ]
    kept.extend(SECURITY_HEADERS)
    kept.append((b"cache-control", _CACHEABLE if cacheable else b"no-store"))
    if not cacheable:
        kept.append((b"pragma", b"no-cache"))
    return kept


async def send_refusal(
    send: Send,
    status: int,
    code: str,
    message: str,
    *,
    action: str | None = None,
    close: bool = False,
) -> None:
    document: dict[str, str] = {"error": code, "message": message}
    if action is not None:
        document["action"] = action
    body = json.dumps(document).encode("utf-8")
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if close:
        headers.append((b"connection", b"close"))
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": with_security_headers(headers),
        }
    )
    await send({"type": "http.response.body", "body": body})


# Review's busy answer (the app's own, ``app.BUSY_MESSAGE``), also given by ReviewCapacity.
BUSY_MESSAGE: Final = "Review is busy right now. Try again in a moment."


class ReviewCapacity:
    """ASGI middleware outside the guard: at most ``limit`` requests in flight, and while
    ``connections`` (the server's open connections) reaches ``limit`` none at all.

    It replaces Uvicorn's ``limit_concurrency`` with the same bounds (Uvicorn counts the
    connection the request arrived on and the requests already running) but Review's answer:
    503 ``busy`` with ``"action": "retry"``, the security headers, and the connection closed.
    The answer carries no library data and no session material.
    """

    def __init__(
        self, app: ASGIApp, *, limit: int, connections: Callable[[], int] | None = None
    ) -> None:
        self.app = app
        self.limit = limit
        self.connections = connections
        self.active = 0

    def full(self) -> bool:
        open_connections = self.connections() if self.connections is not None else 0
        return self.active >= self.limit or open_connections >= self.limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        if self.full():
            await send_refusal(send, 503, "busy", BUSY_MESSAGE, action="retry", close=True)
            return
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1


class ReviewGuard:
    """ASGI middleware: :func:`check_request` first, the security headers on every answer."""

    def __init__(self, app: ASGIApp, bound: BoundListener) -> None:
        self.app = app
        self.bound = bound

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            await self.app(scope, receive, send)
            return
        refusal = check_request(scope, self.bound)
        if refusal is not None:
            await send_refusal(send, *refusal)
            return
        received = 0

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY_BYTES:
                    raise ValueError("The request body is larger than allowed.")
            return message

        async def secured_send(message: Message) -> None:
            if message.get("type") == "http.response.start":
                message = dict(message)
                message["headers"] = with_security_headers(list(message.get("headers", [])))
            await send(message)

        await self.app(scope, bounded_receive, secured_send)


__all__ = [
    "BUSY_MESSAGE",
    "CACHEABLE_MARKER",
    "CONTENT_SECURITY_POLICY",
    "MAX_BODY_BYTES",
    "SECURITY_HEADERS",
    "ReviewCapacity",
    "ReviewGuard",
    "check_request",
    "request_address",
    "send_refusal",
    "with_security_headers",
]

"""The native launch broker of Review in a browser, and its local client (0.8.62, T0913).

The automation API server mints a launch only for a **native** client: the desktop's or the
terminal's direct request with the full-access bearer token (the playback token cannot reach
these routes). :func:`native_request_refusal` refuses anything a browser would send: a Host
other than the literal loopback address and port of the socket, an ``Origin``, a ``Cookie``, a
``Referer`` or any Fetch Metadata header.

:func:`request_launch` is that client: it reads the server's published, user-only connection
and token files (``desktop_server.read_publication``), asks for a launch over a direct local
connection (no proxy, no redirect) and returns it. :func:`open_launch` hands the address to the
operating system's URL opener (no shell). The launch address carries a one-time code in its
fragment: neither function prints or logs it.
"""

from __future__ import annotations

import ipaddress
import re
import webbrowser
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Protocol

if TYPE_CHECKING:
    from beatneat.automation.desktop_server import DesktopServer

_BROWSER_HEADERS: Final = (
    "origin",
    "cookie",
    "referer",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "sec-fetch-user",
    "upgrade-insecure-requests",
)
_AUTHORITY: Final = re.compile(r"^(?:(?P<v4>127\.0\.0\.1)|\[(?P<v6>::1)\]):(?P<port>[0-9]{1,5})$")
LAUNCH_ROUTE: Final = "/v1/review-browser/launch"
STATUS_ROUTE: Final = "/v1/review-browser/status"
SIGN_OUT_ROUTE: Final = "/v1/review-browser/sign-out"
VERIFY_ROUTE: Final = "/v1/review-browser/apply/verification"


class _Headers(Protocol):
    def getlist(self, key: str) -> list[str]: ...


class _NativeRequest(Protocol):
    @property
    def headers(self) -> _Headers: ...

    @property
    def scope(self) -> Any: ...


def native_request_refusal(request: _NativeRequest) -> str | None:
    """Why this request is not a native client's (a plain sentence), else None."""

    headers = request.headers
    for name in _BROWSER_HEADERS:
        if headers.getlist(name):
            return "Open Review in a browser from BeatNeat or its terminal command."
    hosts = headers.getlist("host")
    server = request.scope.get("server") if hasattr(request, "scope") else None
    if len(hosts) != 1 or not isinstance(server, (tuple, list)) or len(server) < 2:
        return "Ask for a launch on this computer's literal loopback address."
    match = _AUTHORITY.match(hosts[0])
    if match is None:
        return "Ask for a launch on this computer's literal loopback address."
    literal = match.group("v4") or match.group("v6") or ""
    try:
        if ipaddress.ip_address(literal) != ipaddress.ip_address(str(server[0])):
            return "Ask for a launch on this computer's literal loopback address."
    except ValueError:
        return "Ask for a launch on this computer's literal loopback address."
    if int(match.group("port")) != int(server[1]):
        return "Ask for a launch on this computer's literal loopback address."
    return None


@dataclass(frozen=True, slots=True)
class Launch:
    """A minted launch: the address (with its one-time code: never shown) and its origin."""

    url: str = field(repr=False)
    origin: str
    expires_in_seconds: int
    permissions: tuple[str, ...]
    mode: str
    desktop_review: str | None = field(default=None, repr=False)

    def document(self) -> dict[str, object]:
        """What a terminal may print: no address, no code."""

        return {
            "opened": True,
            "origin": self.origin,
            "expires_in_seconds": self.expires_in_seconds,
            "permissions": list(self.permissions),
            "mode": self.mode,
        }


def request_launch(settings: Any, *, family: str = "ipv4", timeout: float = 15.0) -> Launch:
    """Ask the local automation server for a launch (``DesktopServerUnavailable`` if not)."""

    from beatneat.application.library_version import recent_refusal
    from beatneat.automation.desktop_server import (
        DesktopServerDisconnected,
        DesktopServerUnavailable,
        read_publication,
    )
    from beatneat.automation.drain_client import DEFAULT_URL

    try:
        published = read_publication(settings)
    except DesktopServerUnavailable:
        if refused := recent_refusal(endpoint_of(DEFAULT_URL)[1]):
            raise refused from None
        raise
    try:
        return launch_from(published.endpoint, published.access, family=family, timeout=timeout)
    except DesktopServerDisconnected:
        if refused := recent_refusal(published.endpoint[1]):
            raise refused from None
        raise


def request_apply_launch(writer: DesktopServer, *, hello_available: bool) -> Launch:
    """Ask the verified local writer for the desktop-bound launch."""
    return _launch_of(
        writer._request(
            "POST", LAUNCH_ROUTE, {"desktop_apply": True, "hello_available": hello_available}
        )
    )


def request_apply_challenge(
    writer: DesktopServer, proof: str, *, challenge: str | None = None, approved: bool = False
) -> dict[str, Any] | None:
    body: dict[str, object] = {"desktop_review": proof}
    if challenge is not None:
        body.update(challenge=challenge, approved=approved)
    pending = writer._request("POST", VERIFY_ROUTE, body).get("pending")
    return pending if isinstance(pending, dict) else None


def endpoint_of(url: str) -> tuple[str, int]:
    """The literal loopback address and port of a server URL (``localhost`` is 127.0.0.1)."""

    from beatneat.automation.desktop_server import _published_endpoint

    return _published_endpoint({"url": url})


def launch_from(
    endpoint: tuple[str, int], access: str, *, family: str = "ipv4", timeout: float = 15.0
) -> Launch:
    """A launch from the server at ``endpoint`` over a direct local connection."""

    from beatneat.automation.desktop_server import _local_exchange

    return _launch_of(
        _local_exchange(
            endpoint,
            access,
            "POST",
            LAUNCH_ROUTE,
            {"family": family},
            timeout=timeout,
            binding=None,
        )
    )


def _launch_of(document: dict[str, Any]) -> Launch:
    from beatneat.automation.desktop_server import DesktopServerUnavailable

    url = document.get("url")
    origin = document.get("origin")
    if (
        not isinstance(url, str)
        or not isinstance(origin, str)
        or not url.startswith(origin + "/review#launch=")
        or _AUTHORITY.match(origin.removeprefix("http://")) is None
    ):
        raise DesktopServerUnavailable("The automation server did not return a usable launch.")
    permissions = document.get("permissions")
    return Launch(
        url=url,
        origin=origin,
        expires_in_seconds=int(document.get("expires_in_seconds") or 60),
        permissions=tuple(str(item) for item in permissions)
        if isinstance(permissions, list)
        else (),
        mode=str(document.get("mode") or ""),
        desktop_review=(
            document["desktop_review"] if isinstance(document.get("desktop_review"), str) else None
        ),
    )


def call_from(
    endpoint: tuple[str, int], access: str, method: str, route: str, *, timeout: float = 15.0
) -> dict[str, Any]:
    """``GET`` the status or ``POST`` the sign-out of the server at ``endpoint``."""

    from beatneat.automation.desktop_server import _local_exchange

    body: dict[str, Any] | None = {} if method == "POST" else None
    return _local_exchange(endpoint, access, method, route, body, timeout=timeout, binding=None)


def open_launch(launch: Launch) -> bool:
    """Open the launch in the default browser with the OS URL opener (no shell)."""

    return bool(webbrowser.open(launch.url, new=2))


__all__ = [
    "LAUNCH_ROUTE",
    "SIGN_OUT_ROUTE",
    "STATUS_ROUTE",
    "Launch",
    "call_from",
    "endpoint_of",
    "launch_from",
    "native_request_refusal",
    "open_launch",
    "request_launch",
]

"""The loopback listener of Review in a browser (0.8.62, T0913).

Review gets its own port (``browser_review_port``, 8767 by default) beside the automation API
server, in the same process and event loop. Its sockets are created here, not by Uvicorn:

* **IPv4** ``127.0.0.1`` always, and **IPv6** ``::1`` where the computer has an IPv6 loopback,
  on an IPv6-only socket (``IPV6_V6ONLY``), so each socket answers for exactly one literal
  address. Each literal address is its own browser origin with its own launch and session.
* **Exclusive binds** where the operating system provides them (``SO_EXCLUSIVEADDRUSE`` on
  Windows; no ``SO_REUSEADDR`` elsewhere), so no other program can share the port.
* A **port collision** raises :class:`ReviewPortInUse` with a plain message; the caller leaves
  the automation API running without Review. An unavailable IPv6 stack leaves Review on IPv4.
* No wildcard, no name: ``localhost`` is never bound or accepted.

The second server never installs signal handlers (the API server's do) and stops with it:
:func:`serve_with_review` runs both and stops Review when the API server ends (a drain, a
restart, Ctrl+C). Proxy headers are never processed on this listener.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import socket
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    import uvicorn

DEFAULT_PORT: Final = 8767
# Requests in flight, and open connections, before Review answers busy (guard.ReviewCapacity).
CONCURRENCY_LIMIT: Final = 64
IPV4_LOOPBACK: Final = "127.0.0.1"
IPV6_LOOPBACK: Final = "::1"
_BACKLOG: Final = 64
# Windows socket errors for a port in use or reserved (WSAEADDRINUSE, WSAEACCES).
_PORT_TAKEN: Final = frozenset({errno.EADDRINUSE, errno.EACCES, 10048, 10013})
# No IPv6 loopback here (the address or the family is not available).
_NO_IPV6: Final = frozenset(
    {errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT, getattr(errno, "EPROTONOSUPPORT", 93), 10047, 10049}
)


class ReviewPortInUse(OSError):
    """Another program holds the Review port: Review does not start, the API server does."""


@dataclass(frozen=True, slots=True)
class ListenerAddress:
    """One bound literal loopback address: the Host it accepts and the origin it is."""

    family: Literal["ipv4", "ipv6"]
    host: str
    port: int

    @property
    def authority(self) -> str:
        """The exact ``Host`` header this socket accepts: ``127.0.0.1:8767``, ``[::1]:8767``."""

        return f"[{self.host}]:{self.port}" if self.family == "ipv6" else f"{self.host}:{self.port}"

    @property
    def origin(self) -> str:
        """The browser origin of this address (scheme, literal address and port)."""

        return f"http://{self.authority}"

    def document(self) -> dict[str, object]:
        return {"family": self.family, "origin": self.origin}


@dataclass(frozen=True, slots=True)
class BoundListener:
    """The sockets bound for Review, their addresses and why IPv6 is missing (if it is)."""

    sockets: tuple[socket.socket, ...]
    addresses: tuple[ListenerAddress, ...]
    notes: tuple[str, ...] = ()

    def address_for(self, host: str, port: int) -> ListenerAddress | None:
        """The bound address a request arrived on (Uvicorn's ``scope["server"]``)."""

        for address in self.addresses:
            if address.host == host and address.port == port:
                return address
        return None

    def address_of(self, family: str) -> ListenerAddress | None:
        return next((item for item in self.addresses if item.family == family), None)

    def close(self) -> None:
        for item in self.sockets:
            with contextlib.suppress(OSError):
                item.close()


def _exclusive(sock: socket.socket) -> None:
    if sys.platform == "win32":
        option = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if option is not None:
            sock.setsockopt(socket.SOL_SOCKET, option, 1)


def _bind_ipv4(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _exclusive(sock)
        sock.bind((IPV4_LOOPBACK, port))
        sock.listen(_BACKLOG)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


def _bind_ipv6(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        _exclusive(sock)
        sock.bind((IPV6_LOOPBACK, port, 0, 0))
        sock.listen(_BACKLOG)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


def _taken(error: OSError) -> bool:
    return error.errno in _PORT_TAKEN or getattr(error, "winerror", None) in _PORT_TAKEN


def bind_review_listener(port: int, *, ipv6: bool = True) -> BoundListener:
    """Bind Review's loopback sockets on ``port`` (0: a free port, for tests).

    Raises :class:`ReviewPortInUse` when another program holds the port on either address.
    """

    if not 0 <= int(port) <= 65535:
        raise ValueError("The Review port must be between 1024 and 65535.")
    try:
        first = _bind_ipv4(int(port))
    except OSError as error:
        if _taken(error):
            raise ReviewPortInUse(
                f"Review in a browser could not start: port {port} is in use by another "
                "program. Choose another Review in a browser port in Settings, then restart "
                "the automation server."
            ) from None
        raise
    actual = int(first.getsockname()[1])
    sockets = [first]
    addresses = [ListenerAddress("ipv4", IPV4_LOOPBACK, actual)]
    notes: list[str] = []
    if ipv6 and socket.has_ipv6:
        try:
            sockets.append(_bind_ipv6(actual))
            addresses.append(ListenerAddress("ipv6", IPV6_LOOPBACK, actual))
        except OSError as error:
            if _taken(error):
                first.close()
                raise ReviewPortInUse(
                    f"Review in a browser could not start: port {actual} is in use on the "
                    "IPv6 loopback by another program. Choose another Review in a browser port "
                    "in Settings, then restart the automation server."
                ) from None
            if error.errno in _NO_IPV6 or getattr(error, "winerror", None) in _NO_IPV6:
                notes.append("This computer has no IPv6 loopback; Review uses IPv4 only.")
            else:
                notes.append("The IPv6 loopback could not be used; Review uses IPv4 only.")
    elif ipv6:
        notes.append("This computer has no IPv6 loopback; Review uses IPv4 only.")
    return BoundListener(tuple(sockets), tuple(addresses), tuple(notes))


def _quiet_server_class() -> type[uvicorn.Server]:
    import uvicorn

    class _ReviewServer(uvicorn.Server):
        """Uvicorn without signal handlers: the API server's own handlers stop both."""

        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            yield

    return _ReviewServer


def review_server(
    app: Any, bound: BoundListener, *, limit: int = CONCURRENCY_LIMIT
) -> uvicorn.Server:
    """The Uvicorn server for Review's ``app`` on ``bound``'s sockets (no proxy headers, no
    server header, no access log of request lines).

    At most ``limit`` requests run and ``limit`` connections stay open; past either the
    answer is Review's own busy reply (``guard.ReviewCapacity``, outermost), not Uvicorn's
    plain-text one, so Uvicorn's own ``limit_concurrency`` stays unset.
    """

    import uvicorn

    from beatneat.logging import uvicorn_log_config

    from .guard import ReviewCapacity

    capacity = ReviewCapacity(app, limit=limit)
    config = uvicorn.Config(
        capacity,
        lifespan="off",
        proxy_headers=False,
        forwarded_allow_ips="",
        server_header=False,
        date_header=True,
        access_log=False,
        log_config=uvicorn_log_config(),
        log_level="warning",
        limit_concurrency=None,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=5,
        h11_max_incomplete_event_size=16 * 1024,
        ws="none",
    )
    server = _quiet_server_class()(config)
    state = server.server_state
    capacity.connections = lambda: len(state.connections)
    return server


async def serve_with_review(
    api_server: uvicorn.Server,
    review: uvicorn.Server | None,
    bound: BoundListener | None,
    *,
    on_review_stopped: Callable[[], None] | None = None,
) -> None:
    """Serve the automation API and, when given, Review beside it; Review stops with the API.

    A Review server that ends on its own (a failure) leaves the API server running.
    """

    task: asyncio.Task[None] | None = None
    if review is not None and bound is not None:
        task = asyncio.create_task(review.serve(sockets=list(bound.sockets)))
    try:
        await api_server.serve()
    finally:
        if task is not None and review is not None:
            review.should_exit = True
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=10)
            if on_review_stopped is not None:
                on_review_stopped()


def run_with_review(
    api_server: uvicorn.Server, review: uvicorn.Server | None, bound: BoundListener | None
) -> None:
    """``api_server.run()`` with Review beside it in the same event loop."""

    from uvicorn._compat import asyncio_run

    if not api_server.config.loaded:
        api_server.config.load()
    asyncio_run(
        serve_with_review(api_server, review, bound),
        loop_factory=api_server.config.get_loop_factory(),
    )


def literal_addresses(addresses: Sequence[ListenerAddress]) -> list[dict[str, object]]:
    return [address.document() for address in addresses]


__all__ = [
    "CONCURRENCY_LIMIT",
    "DEFAULT_PORT",
    "IPV4_LOOPBACK",
    "IPV6_LOOPBACK",
    "BoundListener",
    "ListenerAddress",
    "ReviewPortInUse",
    "bind_review_listener",
    "literal_addresses",
    "review_server",
    "run_with_review",
    "serve_with_review",
]

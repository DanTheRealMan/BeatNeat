"""Review in a browser's loopback listener (0.8.62, T0913): binds, collisions, shutdown."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import socket
import sys
import threading
import time

import pytest

from beatneat.automation.browser_review.listener import (
    IPV4_LOOPBACK,
    IPV6_LOOPBACK,
    ListenerAddress,
    ReviewPortInUse,
    bind_review_listener,
    review_server,
    serve_with_review,
)

pytestmark = pytest.mark.allow_loopback


def _ipv6_loopback() -> bool:
    if not socket.has_ipv6:
        return False
    try:
        probe = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        probe.bind((IPV6_LOOPBACK, 0))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def test_the_addresses_are_exact_literal_authorities_and_origins() -> None:
    four = ListenerAddress("ipv4", IPV4_LOOPBACK, 8767)
    six = ListenerAddress("ipv6", IPV6_LOOPBACK, 8767)
    assert four.authority == "127.0.0.1:8767"
    assert four.origin == "http://127.0.0.1:8767"
    assert six.authority == "[::1]:8767"
    assert six.origin == "http://[::1]:8767"


def test_it_binds_ipv4_and_an_ipv6_only_socket_on_one_port() -> None:
    bound = bind_review_listener(0)
    try:
        four = bound.address_of("ipv4")
        assert four is not None
        sockets = {item.family: item for item in bound.sockets}
        assert sockets[socket.AF_INET].getsockname() == (IPV4_LOOPBACK, four.port)
        if _ipv6_loopback():
            six = bound.address_of("ipv6")
            assert six is not None and six.port == four.port
            v6 = sockets[socket.AF_INET6]
            assert v6.getsockname()[:2] == (IPV6_LOOPBACK, four.port)
            assert v6.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY) == 1
        else:
            assert bound.notes
        for item in bound.sockets:
            assert item.getsockname()[0] in {IPV4_LOOPBACK, IPV6_LOOPBACK}
    finally:
        bound.close()


@pytest.mark.skipif(sys.platform != "win32", reason="SO_EXCLUSIVEADDRUSE is Windows-only")
def test_the_sockets_are_bound_exclusively_on_windows() -> None:
    bound = bind_review_listener(0)
    try:
        for item in bound.sockets:
            assert item.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) == 1
    finally:
        bound.close()


def test_a_port_in_use_refuses_with_a_plain_message() -> None:
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind((IPV4_LOOPBACK, 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    try:
        with pytest.raises(ReviewPortInUse) as refused:
            bind_review_listener(port)
        assert f"port {port} is in use" in str(refused.value)
        assert "restart the automation server" in str(refused.value)
    finally:
        holder.close()


def test_a_port_held_on_the_ipv6_loopback_refuses_too() -> None:
    if not _ipv6_loopback():
        pytest.skip("this computer has no IPv6 loopback")
    holder = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    holder.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    holder.bind((IPV6_LOOPBACK, 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    try:
        with pytest.raises(ReviewPortInUse):
            bind_review_listener(port)
        # Nothing is left bound on IPv4 after the refusal.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((IPV4_LOOPBACK, port))
        finally:
            probe.close()
    finally:
        holder.close()


def test_the_port_range_is_checked() -> None:
    with pytest.raises(ValueError):
        bind_review_listener(70_000)


async def _hello(scope: dict, receive: object, send: object) -> None:  # type: ignore[type-arg]
    assert scope["type"] == "http"
    await send({"type": "http.response.start", "status": 200, "headers": []})  # type: ignore[operator]
    await send({"type": "http.response.body", "body": b"review"})  # type: ignore[operator]


class _StubApiServer:
    """Stands in for the automation API's uvicorn server: serves until told to exit."""

    def __init__(self) -> None:
        self.should_exit = False

    async def serve(self) -> None:
        while not self.should_exit:
            await asyncio.sleep(0.02)


def test_review_serves_beside_the_api_and_stops_with_it() -> None:
    bound = bind_review_listener(0)
    port = bound.addresses[0].port
    api = _StubApiServer()
    review = review_server(_hello, bound)
    stopped = threading.Event()
    errors: list[BaseException] = []

    def run() -> None:
        try:
            asyncio.run(
                serve_with_review(api, review, bound, on_review_stopped=stopped.set)  # type: ignore[arg-type]
            )
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        body = b""
        while time.monotonic() < deadline:
            connection = http.client.HTTPConnection(IPV4_LOOPBACK, port, timeout=2)
            try:
                connection.request("GET", "/review", headers={"Host": f"127.0.0.1:{port}"})
                body = connection.getresponse().read()
                break
            except OSError:
                time.sleep(0.05)
            finally:
                connection.close()
        assert body == b"review"
    finally:
        # The API server's drain or exit ends Review too.
        api.should_exit = True
        thread.join(timeout=15)
    assert not errors
    assert stopped.is_set()
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        probe.settimeout(1)
        assert probe.connect_ex((IPV4_LOOPBACK, port)) != 0

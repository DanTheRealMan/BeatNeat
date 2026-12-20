"""Deterministic test-network isolation checks."""

import socket

import pytest


def test_live_network_connections_are_denied() -> None:
    with (
        socket.socket() as connection,
        pytest.raises(RuntimeError, match="Live network access is disabled"),
    ):
        connection.connect(("127.0.0.1", 9))


def test_alternate_socket_send_paths_are_denied() -> None:
    with (
        socket.socket() as connection,
        pytest.raises(RuntimeError, match="Live network access is disabled"),
    ):
        connection.connect_ex(("127.0.0.1", 9))

    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as datagram,
        pytest.raises(RuntimeError, match="Live network access is disabled"),
    ):
        datagram.sendto(b"offline-test", ("127.0.0.1", 9))


@pytest.mark.allow_unix_ipc
def test_private_ipc_does_not_enable_network_calls() -> None:
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, kind) as connection:
            with pytest.raises(RuntimeError, match="Live network access is disabled"):
                connection.connect(())  # Invalid even if the guard breaks.
            with pytest.raises(RuntimeError, match="Live network access is disabled"):
                connection.sendall(b"offline-test")


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix sockets unavailable")
def test_private_ipc_is_opt_in() -> None:
    with (
        socket.socket(socket.AF_UNIX) as connection,
        pytest.raises(RuntimeError, match="Live network access is disabled"),
    ):
        connection.sendall(b"offline-test")

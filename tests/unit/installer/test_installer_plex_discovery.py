"""Plex setup uses bounded discovery and only accepts local responses."""

from __future__ import annotations

from dataclasses import replace
from typing import Self

from beatneat.installer import plex_discovery


class _FakeSocket:
    def __init__(self) -> None:
        local = (
            b"HTTP/1.0 200 OK\r\nContent-Type: plex/media-server\r\n"
            b"Name: Test Media\r\nPort: 32400\r\n"
        )
        self.responses = iter([(local, ("8.8.8.8", 32414)), (local, ("192.168.1.10", 32414))])
        self.sent: list[tuple[bytes, tuple[str, int]]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def setsockopt(self, *args: object) -> None:
        return None

    def settimeout(self, seconds: float) -> None:
        assert 0 < seconds <= 1.0

    def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
        assert size <= 2_049
        try:
            return next(self.responses)
        except StopIteration as exc:
            raise TimeoutError from exc

    def sendto(self, data: bytes, address: tuple[str, int]) -> None:
        self.sent.append((data, address))


def test_discovery_returns_only_private_server_and_does_not_contact_it(make_env, monkeypatch):
    fake = _FakeSocket()
    monkeypatch.setattr(plex_discovery, "_socket", lambda: fake)
    env = replace(make_env(), sandbox=None, offline=False)
    assert plex_discovery.discover_plex(env) == (
        plex_discovery.DiscoveredPlex("Test Media", "http://192.168.1.10:32400"),
    )
    assert fake.sent == [(b"M-SEARCH * HTTP/1.0\r\n\r\n", ("239.0.0.250", 32414))]


def test_sandbox_never_opens_a_discovery_socket(make_env, monkeypatch):
    def refuse():
        raise AssertionError("discovery should not open a socket in a sandbox")

    monkeypatch.setattr(plex_discovery, "_socket", refuse)
    assert plex_discovery.discover_plex(make_env()) == ()

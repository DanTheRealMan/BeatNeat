"""One synthetic, private OS channel. No TCP listener or real service."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

import pytest


@pytest.mark.allow_unix_ipc
def test_exchange_names_the_process_both_ways_and_prevents_competing_listener():
    from beatneat.application.local_peer import Channel, exchange, this_process

    name = uuid4().hex
    seen = []

    def echo(peer, data):
        seen.append(peer)
        return b"answer-" + data

    with Channel(name, echo):
        with pytest.raises(OSError), Channel(name, echo):
            pytest.fail("Two owners")
        for payload in (b"one", b"two", b"x" * 1200):
            peer, answer = exchange(name, payload)
            assert peer == this_process() and peer.birth > 0
            assert seen[-1] == peer and answer == b"answer-" + payload
    with pytest.raises(FileNotFoundError):
        exchange(name, b"absent")
    with Channel(name, echo):
        assert exchange(name, b"again")[1] == b"answer-again"


@pytest.mark.allow_unix_ipc
def test_listener_drops_invalid_and_stalled_frames_and_is_reusable(monkeypatch):
    from beatneat.application import local_peer

    monkeypatch.setattr(local_peer, "TIMEOUT", 0.25)
    name = uuid4().hex

    def respond(_peer, value):
        if value == b"bad":
            raise ValueError("Forged")
        if value == b"large":
            return b"z" * 50000
        return b"ok"

    with local_peer.Channel(name, respond):
        with pytest.raises(OSError):
            local_peer.exchange(name, b"bad")
        with pytest.raises(OSError):
            local_peer.exchange(name, b"large")
        with pytest.raises(ValueError):
            local_peer.exchange(name, b"x" * 50000)
        assert local_peer.exchange(name, b"good")[1] == b"ok"


@pytest.mark.parametrize(
    "field,bad",
    [
        ("account", "other"),
        ("image", "foreign"),
        ("birth", 0),
        ("pid", 0),
    ],
)
def test_unknown_peer_cannot_receive_or_control_the_server(field, bad):
    from beatneat.application.local_peer import require_peer, this_process

    with pytest.raises(PermissionError):
        require_peer(replace(this_process(), **{field: bad}))


@pytest.mark.parametrize("name", ["../outside", "\\folder\\pipe", "x" * 100, ""])
def test_no_paths_or_foreign_pipe_names(name):
    from beatneat.application.local_peer import exchange

    with pytest.raises(ValueError):
        exchange(name, b"no")

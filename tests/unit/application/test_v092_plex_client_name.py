"""Plex shows BeatNeat under its own name, as the same device as before (0.9.2)."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import pytest

from beatneat import __version__
from beatneat.application.plex_integration import PlexClient


class _Plex:
    """Keeps the headers of every request and answers each with the same bytes."""

    def __init__(self, answer: bytes) -> None:
        self.answer = answer
        self.headers: list[Mapping[str, str]] = []

    def read(self, _method: str, _url: str, headers: Mapping[str, str], *_rest: object) -> bytes:
        self.headers.append(dict(headers))
        return self.answer

    def client(self) -> PlexClient:
        return PlexClient(
            "http://127.0.0.1:32400",
            token="fixture-token",
            transport=self.read,
            upload_transport=self.read,
        )


@pytest.mark.parametrize(
    "ask",
    [
        pytest.param(lambda plex: plex.scan_directory("1", "/music/Artist/Album"), id="a command"),
        pytest.param(
            lambda plex: plex.set_item_artwork("7", b"picture", "image/png"), id="a cover upload"
        ),
        pytest.param(
            lambda plex: plex.artwork_bytes("/library/metadata/7/thumb/1", maximum_bytes=1_000),
            id="a cover",
        ),
        pytest.param(lambda plex: plex.download_logs(), id="the server's logs"),
    ],
)
def test_every_request_names_beatneat_and_keeps_the_first_device_id(
    ask: Callable[[PlexClient], object],
) -> None:
    plex = _Plex(b"{}")
    ask(plex.client())
    assert plex.headers
    for headers in plex.headers:
        assert headers["X-Plex-Product"] == "BeatNeat"
        assert headers["X-Plex-Version"] == __version__
        # A new identifier would show a second device in Plex.
        assert headers["X-Plex-Client-Identifier"] == "mp3-cleaner-desktop-v1"
        assert headers["X-Plex-Token"] == "fixture-token"

"""An error mentioning a missing resource cannot stand in for Plex's actual HTTP status."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    _http_error,
)
from beatneat.application.plex_poster_state import fetch_poster


@pytest.mark.parametrize("read", [PlexClient.read_artist_details, PlexClient.read_albums])
def test_only_a_real_not_found_answer_splits_a_batch(read) -> None:
    transport = Mock(
        side_effect=[
            PlexNotFoundError("One item is missing."),
            PlexNotFoundError("Item removed."),
            b'{"MediaContainer":{"Metadata":[]}}',
        ]
    )
    client = PlexClient("http://127.0.0.1:32400", transport=transport)

    assert read(client, ["10", "11"]) == ()
    assert transport.call_count == 3


@pytest.mark.parametrize("read", [PlexClient.read_artist_details, PlexClient.read_albums])
def test_a_mention_of_404_does_not_hide_a_failed_batch(read) -> None:
    error = PlexIntegrationError("Expected HTTP 404 but the server did not respond.")
    transport = Mock(side_effect=error)
    client = PlexClient("http://127.0.0.1:32400", transport=transport)

    with pytest.raises(PlexIntegrationError) as caught:
        read(client, ["10", "11"])
    assert caught.value is error
    transport.assert_called_once()


@pytest.mark.parametrize("status", [404, 410])
def test_a_missing_poster_depends_on_status_even_when_the_message_changes(status: int) -> None:
    client = Mock()
    error = _http_error(status)
    error.args = ("Poster unavailable.",)
    client.artwork_bytes.side_effect = error
    assert fetch_poster(client, "/thumb/1").state == "missing"
    assert isinstance(error, PlexNotFoundError) == (status == 404)

    client.artwork_bytes.side_effect = PlexIntegrationError(f"Expected HTTP {status}.")
    assert fetch_poster(client, "/thumb/1").state == "unreadable"

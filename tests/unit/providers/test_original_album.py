"""Tests for the resilient multi-catalog original-album gateway."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from threading import Barrier

import pytest

from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.original_album import CombinedOriginalAlbumGateway
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch


def _match(
    album: str,
    *,
    title: str = "Steppin' Out",
    artist: str = "Joe Jackson",
) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id="Q1",
        title=title,
        artist=artist,
        album_entity_id=f"album-{album}",
        album=album,
        musicbrainz_release_group_id=None,
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
        from_cache=False,
    )


class _Provider:
    def __init__(
        self,
        result: tuple[WikidataOriginalAlbumMatch, ...] = (),
        *,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[str, str, int, object]] = []

    def search_original_albums(
        self,
        *,
        title: str,
        artist: str,
        limit: int = 5,
        is_cancelled=None,
    ) -> tuple[WikidataOriginalAlbumMatch, ...]:
        self.calls.append((title, artist, limit, is_cancelled))
        if self.error is not None:
            raise self.error
        return self.result


def test_combined_original_album_gateway_requires_a_provider() -> None:
    with pytest.raises(ValueError, match="At least one"):
        CombinedOriginalAlbumGateway()


def test_combined_catalog_keeps_independent_corroboration() -> None:
    wikidata = _match("Night and Day")
    apple = replace(wikidata, provider_key="itunes", song_entity_id="itunes-track-1")
    result = CombinedOriginalAlbumGateway(
        _Provider((wikidata,)), _Provider((apple,))
    ).search_original_albums(title=wikidata.title, artist=wikidata.artist)
    assert result == (wikidata, apple)


def test_empty_catalog_does_not_hide_other_catalog_outage() -> None:
    error = ProviderHttpError("offline", status=503, retryable=True)
    with pytest.raises(ProviderHttpError):
        CombinedOriginalAlbumGateway(_Provider(), _Provider(error=error)).search_original_albums(
            title="Example", artist="Artist"
        )


def test_combined_original_album_gateway_merges_in_order_and_deduplicates() -> None:
    def cancellation_probe() -> bool:
        return False

    first = _Provider((_match("Night and Day"),))
    second = _Provider(
        (
            _match("NIGHT AND DAY", title="STEPPIN' OUT", artist="JOE JACKSON"),
            _match("Look Sharp!"),
        )
    )

    result = CombinedOriginalAlbumGateway(first, second).search_original_albums(
        title="Steppin' Out",
        artist="Joe Jackson",
        limit=7,
        is_cancelled=cancellation_probe,
    )

    assert [match.album for match in result] == ["Night and Day", "Look Sharp!"]
    assert first.calls == [("Steppin' Out", "Joe Jackson", 7, cancellation_probe)]
    assert second.calls == first.calls


def test_combined_original_album_gateway_tolerates_one_failed_catalog() -> None:
    unavailable = _Provider(error=ValueError("catalog unavailable"))
    available = _Provider((_match("Night and Day"),))

    assert CombinedOriginalAlbumGateway(unavailable, available).search_original_albums(
        title="Steppin' Out", artist="Joe Jackson"
    ) == (_match("Night and Day"),)


def test_combined_original_album_gateway_raises_first_error_when_all_fail() -> None:
    first_error = ProviderHttpError("offline", status=503, retryable=True)
    first = _Provider(error=first_error)
    second = _Provider(error=ProviderResponseError("invalid response"))

    with pytest.raises(ProviderHttpError) as captured:
        CombinedOriginalAlbumGateway(first, second).search_original_albums(
            title="Steppin' Out",
            artist="Joe Jackson",
        )

    assert captured.value is first_error


def test_combined_original_album_gateway_starts_independent_catalogs_in_parallel() -> None:
    rendezvous = Barrier(2)

    class RendezvousProvider(_Provider):
        def search_original_albums(
            self, **kwargs: object
        ) -> tuple[WikidataOriginalAlbumMatch, ...]:
            rendezvous.wait(timeout=1.0)
            return super().search_original_albums(**kwargs)  # type: ignore[arg-type]

    first = RendezvousProvider((_match("Night and Day"),))
    second = RendezvousProvider((_match("Look Sharp!"),))

    result = CombinedOriginalAlbumGateway(first, second).search_original_albums(
        title="Steppin' Out",
        artist="Joe Jackson",
    )

    assert [match.album for match in result] == ["Night and Day", "Look Sharp!"]

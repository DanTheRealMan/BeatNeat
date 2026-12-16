"""v0.7.11 Discogs: master tracklist proof, authenticated linked artwork, MusicBrainz quota."""

from datetime import UTC, datetime
from typing import Any

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.catalog_search import DiscogsOriginalAlbumGateway, _duration_ms
from beatneat.providers.discogs import DiscogsLinkedArtworkGateway
from beatneat.providers.http import HttpRequest, ProviderHttpError

_NOW = datetime(2026, 9, 27, tzinfo=UTC)
_RELEASE = "11111111-1111-4111-8111-111111111111"


class FakeClient:
    def __init__(self, responses: list[object]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 1.0

    def request_json(self, request: HttpRequest) -> object:
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeCache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> Any:
        del now
        return self.records.get((provider, key))

    def upsert(self, *, provider: str, key: str, payload: dict[str, object], **kwargs: Any) -> Any:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=kwargs.get("retrieved_at") or _NOW,
            expires_at=kwargs.get("expires_at"),
        )
        self.records[(provider, key)] = record
        return record


def _search(*rows: dict[str, object]) -> dict[str, object]:
    return {"results": list(rows)}


def _gateway(client: FakeClient, cache: FakeCache | None = None) -> DiscogsOriginalAlbumGateway:
    return DiscogsOriginalAlbumGateway(
        token="t0ken", http_client=client, cache=cache or FakeCache(), now=lambda: _NOW
    )


def test_a_song_on_the_masters_own_tracklist_is_an_exact_catalog_track() -> None:
    client = FakeClient(
        [
            _search(
                {
                    "title": "Queen - News Of The World",
                    "year": 1977,
                    "master_id": 16,
                    "format": ["LP"],
                }
            ),
            {
                "tracklist": [
                    {
                        "position": "A1",
                        "type_": "track",
                        "title": "We Will Rock You",
                        "duration": "2:02",
                    },
                    {"position": "A2", "type_": "track", "title": "We Are The Champions"},
                ]
            },
        ]
    )

    (match,) = _gateway(client).search_original_albums(title="We Will Rock You", artist="Queen")

    assert client.requests[1].url.endswith("/masters/16")
    assert client.requests[1].headers["Authorization"] == "Discogs token=t0ken"
    assert match.collection_verified and match.duration_ms == 122_000
    assert match.song_entity_id.startswith("discogs-master-track-16-")
    assert (match.album, match.release_date) == ("News Of The World", "1977")


def test_a_song_found_only_on_a_later_edition_stays_unverified() -> None:
    client = FakeClient(
        [
            _search({"title": "Queen - Jazz", "year": 1978, "master_id": 17, "format": ["LP"]}),
            {"tracklist": [{"position": "A1", "type_": "track", "title": "Mustapha"}]},
        ]
    )

    (match,) = _gateway(client).search_original_albums(title="We Will Rock You", artist="Queen")

    assert not match.collection_verified
    assert match.song_entity_id.startswith("discogs-master-16") is False


def test_master_lookups_are_bounded_cached_and_tolerate_errors() -> None:
    cache = FakeCache()
    rows = [
        {"title": f"Act - Album {n}", "year": 1970 + n, "master_id": 100 + n, "format": ["LP"]}
        for n in range(4)
    ]
    client = FakeClient(
        [
            _search(*rows),
            ProviderHttpError("Discogs is unavailable.", status=503, retryable=True),
            {
                "tracklist": [
                    {"type_": "index", "sub_tracks": [{"position": "1a", "title": "Song"}]}
                ]
            },
        ]
    )

    matches = _gateway(client, cache).search_original_albums(title="Song", artist="Act", limit=5)

    assert len(client.requests) == 3  # one search + two masters, however many albums matched
    assert [m.collection_verified for m in matches] == [False, True, False, False]
    again = FakeClient([])
    assert _gateway(again, cache).search_original_albums(title="Song", artist="Act", limit=5)
    assert not again.requests  # search and tracklists come from the cache


def test_discogs_durations() -> None:
    assert _duration_ms("2:02") == 122_000
    assert _duration_ms("1:02:03") == 3_723_000
    assert _duration_ms("") is None
    assert _duration_ms("n/a") is None


def test_linked_artwork_uses_the_token_and_the_musicbrainz_quota() -> None:
    musicbrainz = FakeClient(
        [
            {
                "id": _RELEASE,
                "relations": [
                    {"type": "discogs", "url": {"resource": "https://www.discogs.com/release/42"}}
                ],
            }
        ]
    )
    discogs = FakeClient(
        [
            {
                "id": 42,
                "title": "Example",
                "uri": "https://www.discogs.com/release/42-Example",
                "artists": [{"name": "Act"}],
                "images": [],
            }
        ]
    )
    gateway = DiscogsLinkedArtworkGateway(
        http_client=discogs,
        cache=FakeCache(),
        now=lambda: _NOW,
        token=" t0ken ",
        musicbrainz_http_client=musicbrainz,
    )

    gateway.release_artwork(_RELEASE)

    assert "musicbrainz.org" in musicbrainz.requests[0].url
    assert discogs.requests[0].url.endswith("/releases/42")
    assert discogs.requests[0].headers["Authorization"] == "Discogs token=t0ken"


def test_a_discogs_tracklist_match_is_an_exact_catalog_track() -> None:
    from beatneat.application.deep_research_service import _catalog_evidence_tier_markers
    from beatneat.application.release_policy import EXACT_CATALOG_TRACK_MARKER
    from beatneat.providers.musicbrainz import MusicBrainzRecording
    from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

    recording = MusicBrainzRecording(
        _RELEASE, "We Will Rock You", "Queen", 122_000, (), _NOW, False
    )

    def match(verified: bool) -> WikidataOriginalAlbumMatch:
        return WikidataOriginalAlbumMatch(
            song_entity_id="discogs-master-track-16-a1" if verified else "discogs-master-16-x",
            title="We Will Rock You",
            artist="Queen",
            album_entity_id="discogs-master-16",
            album="News of the World",
            musicbrainz_release_group_id=None,
            retrieved_at=_NOW,
            from_cache=False,
            release_date="1977",
            provider_key="discogs",
            provider_name="Discogs",
            duration_ms=122_000,
            collection_verified=verified,
            album_kind="album",
            performer_album_verified=True,
        )

    def markers(verified: bool) -> str:
        return _catalog_evidence_tier_markers(
            recording=recording,
            album="News of the World",
            release_group_id=None,
            original_release_date="1977-10-28",
            local_seconds=122.0,
            matches=(match(verified),),
        )

    assert EXACT_CATALOG_TRACK_MARKER in markers(True)
    assert EXACT_CATALOG_TRACK_MARKER not in markers(False)

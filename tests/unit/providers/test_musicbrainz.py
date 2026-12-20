"""MusicBrainz provider gateway behavior without live network."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import func, select

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzGateway,
    MusicBrainzRecording,
    _lucene_phrase,
    _parse_cached_original_album_release_groups,
)


def test_cached_interview_classification_cannot_be_reused_as_studio_proof() -> None:
    with pytest.raises(ProviderResponseError, match="unsafe"):
        _parse_cached_original_album_release_groups(
            {
                "release_groups": [
                    {
                        "release_group_id": "11111111-2222-4333-8444-555555555555",
                        "primary_type": "Album",
                        "secondary_types": ["Interview"],
                        "title": "Opaque Sessions",
                        "artist_credit": "Fixture Artist",
                        "first_release_date": "2008",
                    }
                ]
            },
            retrieved_at=datetime(2026, 9, 13, tzinfo=UTC),
            limit=3,
        )


_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"


class FrozenClock:
    def __init__(self) -> None:
        self.current = 10.0

    def monotonic(self) -> float:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += seconds


class FakeTransport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if 200 <= self.response.status < 300 and self.response.final_url is None:
            return replace(self.response, final_url=request.url)
        return self.response


def test_musicbrainz_recording_lookup_parses_release_chronology_and_uses_cache(
    tmp_path: Path,
) -> None:
    synthetic_credential = "synthetic-client-credential"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=(
                b'{"id":"12345678-1234-4234-9234-123456789abc",'
                b'"title":"Canonical Song","length":181000,'
                b'"artist-credit":[{"name":"Original Credit","artist":{'
                b'"id":"11111111-1111-4111-8111-111111111111",'
                b'"name":"Canonical Artist","sort-name":"Artist, Canonical",'
                b'"aliases":[{"name":"Provider Alias"}]},'
                b'"joinphrase":" feat. "},{"artist":{"name":"Guest Artist"},'
                b'"joinphrase":""}],'
                b'"releases":[{"id":"87654321-4321-4321-8321-cba987654321",'
                b'"title":"Original LP","date":"1974-09-13","country":"US",'
                b'"status":"Official","artist-credit":[{"name":"Canonical Artist"}],'
                b'"release-group":{'
                b'"id":"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",'
                b'"title":"Original LP","first-release-date":"1974-09-13",'
                b'"primary-type":"Album",'
                b'"secondary-types":[]}}],"client":"synthetic-client-credential",'
                b'"genres":[{"name":"hard rock","count":8},'
                b'{"name":"rock","count":3}],"video":false}'
            ),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )

        def is_cancelled() -> bool:
            return False

        first = gateway.recording(_RECORDING_ID, is_cancelled=is_cancelled)
        second = gateway.recording(_RECORDING_ID)
        session.commit()
        cached_payload = session.scalar(select(ProviderCacheEntryModel.payload))
        cached_key = session.scalar(select(ProviderCacheEntryModel.cache_key))

    assert first.recording_id == _RECORDING_ID
    assert first.title == "Canonical Song"
    assert first.artist_credit == "Original Credit feat. Guest Artist"
    assert first.artist_identities[0].artist_id == "11111111-1111-4111-8111-111111111111"
    assert first.artist_identities[0].canonical_name == "Canonical Artist"
    assert first.artist_identities[0].aliases == ("Provider Alias",)
    assert first.duration_ms == 181000
    assert first.releases[0].title == "Original LP"
    assert first.releases[0].release_group_first_release_date == "1974-09-13"
    assert first.releases[0].primary_type == "Album"
    assert first.releases[0].secondary_types == ()
    assert first.releases[0].artist_credit == "Canonical Artist"
    assert first.genres == ("Hard Rock", "Rock")
    assert not first.from_cache
    assert second.from_cache
    # The lookup embedded its one release with that release's own credit (0.7.19): that is the
    # complete chronology, so no release browse followed.
    assert len(transport.requests) == 1
    assert cached_payload is not None
    assert synthetic_credential not in cached_payload
    normalized_payload = json.loads(cached_payload)
    assert set(normalized_payload) == {
        "id",
        "title",
        "length",
        "artist-credit",
        "artist-identities",
        "releases",
        "genres",
    }
    assert cached_key is not None
    assert cached_key.startswith("recording:normalized-v7:")
    request = transport.requests[0]
    assert request.method == "GET"
    assert request.is_cancelled is is_cancelled
    assert _RECORDING_ID in request.url
    assert "release-groups" in request.url
    assert "artist-credits" in request.url
    assert "BeatNeat/" in request.headers["User-Agent"]


# ---- 0.7.19: the lookup's own complete release list replaces the paged release browse --------


def _release_json(index: int, *, credit: object = None, group: bool = True) -> dict[str, object]:
    release: dict[str, object] = {
        "id": f"00000000-0000-4000-8000-{index:012d}",
        "title": "Various Hits" if index % 2 else "Original LP",
        "date": f"{1970 + index % 30}-01-0{1 + index % 9}",
        "country": "US",
        "status": "Official",
        "artist-credit": (
            [{"name": "Various Artists" if index % 2 else "Canonical Artist"}]
            if credit is None
            else credit
        ),
    }
    if group:
        release["release-group"] = {
            "id": f"aaaaaaaa-bbbb-4ccc-8ddd-{index:012d}",
            "title": release["title"],
            "first-release-date": f"{1970 + index % 30}-01-01",
            "primary-type": "Album",
            "secondary-types": ["Compilation"] if index % 2 else [],
        }
    return release


class RoutingTransport:
    """Answers the recording lookup and the paged release browse separately."""

    def __init__(
        self,
        embedded: list[dict[str, object]] | None,
        browsed: list[dict[str, object]],
        *,
        reject_release_credit_lookup: bool = False,
    ) -> None:
        self.embedded = embedded
        self.browsed = browsed
        self.reject_release_credit_lookup = reject_release_credit_lookup
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        parts = urlsplit(request.url)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        if parts.path.startswith("/ws/2/recording/"):
            if self.reject_release_credit_lookup and "artist-credits" in query["inc"]:
                return HttpResponse(status=400, headers={}, body=b"{}", final_url=request.url)
            body: dict[str, object] = {
                "id": parts.path.rsplit("/", 1)[1],
                "title": "Canonical Song",
                "length": 181000,
                "artist-credit": [{"name": "Canonical Artist"}],
            }
            if self.embedded is not None:
                # Like MusicBrainz: linked releases carry their own credit only when asked.
                body["releases"] = [
                    item
                    if "artist-credits" in query["inc"]
                    else {key: value for key, value in item.items() if key != "artist-credit"}
                    for item in self.embedded
                ]
            return HttpResponse(
                status=200, headers={}, body=json.dumps(body).encode(), final_url=request.url
            )
        assert parts.path == "/ws/2/release"
        assert "recording" in query
        offset, limit = int(query["offset"]), int(query["limit"])
        body = {
            "release-count": len(self.browsed),
            "releases": self.browsed[offset : offset + limit],
        }
        return HttpResponse(
            status=200, headers={}, body=json.dumps(body).encode(), final_url=request.url
        )


def _gateway(tmp_path: Path, transport: object, name: str) -> tuple[MusicBrainzGateway, object]:
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,  # type: ignore[arg-type]
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session = create_session_factory(create_database(tmp_path / f"{name}.sqlite3"))()
    gateway = MusicBrainzGateway(
        http_client=client,
        cache=ProviderCacheRepository(session),
        now=lambda: datetime(2026, 9, 29, tzinfo=UTC),
    )
    return gateway, session


def _cached_payloads(session: object) -> list[str]:
    return list(
        session.scalars(  # type: ignore[attr-defined]
            select(ProviderCacheEntryModel.payload).order_by(ProviderCacheEntryModel.cache_key)
        )
    )


def test_a_complete_embedded_release_list_gives_the_browsed_dossier_in_one_request(
    tmp_path: Path,
) -> None:
    releases = [_release_json(index) for index in range(24)]
    # As before 0.7.19 (a lookup embedding no release credits): lookup plus release browse.
    uncredited = RoutingTransport([{**item, "artist-credit": []} for item in releases], releases)
    before, before_session = _gateway(tmp_path, uncredited, "before")
    credited = RoutingTransport(list(reversed(releases)), [])
    after, after_session = _gateway(tmp_path, credited, "after")

    browsed = before.recording(_RECORDING_ID)
    embedded = after.recording(_RECORDING_ID)

    assert len(uncredited.requests) == 2
    assert len(credited.requests) == 1
    assert embedded == browsed
    assert len(embedded.releases) == 24
    assert _cached_payloads(after_session) == _cached_payloads(before_session)


@pytest.mark.parametrize(
    "embedded",
    [
        pytest.param(None, id="no-embedded-releases"),
        pytest.param([_release_json(index) for index in range(25)], id="capped-at-25"),
        pytest.param([_release_json(1), _release_json(2, credit=[])], id="uncredited-release"),
        pytest.param([_release_json(1), {**_release_json(2), "artist-credit": None}], id="null"),
        pytest.param([_release_json(1, group=False)], id="release-without-group"),
    ],
)
def test_an_incomplete_or_uncredited_embedded_list_is_still_browsed(
    tmp_path: Path, embedded: list[dict[str, object]] | None
) -> None:
    transport = RoutingTransport(embedded, [_release_json(index) for index in range(130)])
    gateway, _session = _gateway(tmp_path, transport, "browse")

    recording = gateway.recording(_RECORDING_ID)

    assert len(recording.releases) == 130
    assert [urlsplit(request.url).path for request in transport.requests] == [
        f"/ws/2/recording/{_RECORDING_ID}",
        "/ws/2/release",
        "/ws/2/release",
    ]


def test_a_rejected_release_credit_lookup_falls_back_to_the_browse(tmp_path: Path) -> None:
    releases = [_release_json(index) for index in range(3)]
    transport = RoutingTransport(releases, releases, reject_release_credit_lookup=True)
    gateway, _session = _gateway(tmp_path, transport, "rejected")

    first = gateway.recording(_RECORDING_ID)
    second = gateway.recording("12345678-1234-4234-9234-123456789abd")

    assert isinstance(first, MusicBrainzRecording)
    assert len(first.releases) == len(second.releases) == 3
    lookups = [request.url for request in transport.requests if "/recording/" in request.url]
    # One rejected lookup; then the pre-0.7.19 lookup plus browse, for it and later dossiers.
    assert ["artist-credits" in url for url in lookups] == [True, False, False]
    assert len(transport.requests) == 5


def test_other_lookup_failures_keep_embedded_release_credits(tmp_path: Path) -> None:
    class MissingThenFound(RoutingTransport):
        def send(self, request: HttpRequest) -> HttpResponse:
            if not self.requests:
                self.requests.append(request)
                return HttpResponse(status=404, headers={}, body=b"{}", final_url=request.url)
            return super().send(request)

    releases = [_release_json(index) for index in range(3)]
    transport = MissingThenFound(releases, releases)
    gateway, _session = _gateway(tmp_path, transport, "missing")

    with pytest.raises(ProviderHttpError):
        gateway.recording(_RECORDING_ID)
    assert len(gateway.recording(_RECORDING_ID).releases) == 3

    assert len(transport.requests) == 2
    assert all("artist-credits" in request.url for request in transport.requests)


def test_musicbrainz_release_group_editions_are_bounded_validated_and_cached(
    tmp_path: Path,
) -> None:
    group_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    release_ids = (
        "87654321-4321-4321-8321-cba987654321",
        "11111111-2222-4333-8444-555555555555",
    )
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {"release-count": 2, "releases": [{"id": value} for value in release_ids]}
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 8, 10, tzinfo=UTC),
        )
        first = gateway.release_ids(group_id, limit=8)
        session.commit()
        second = gateway.release_ids(group_id, limit=8)

    assert first == second == release_ids
    assert len(transport.requests) == 1
    assert f"release-group={group_id}" in transport.requests[0].url
    assert "limit=8" in transport.requests[0].url


def test_musicbrainz_artwork_album_search_requires_exact_non_collection_identity(
    tmp_path: Path,
) -> None:
    abrasive_group_id = "967b5e80-3700-3934-8182-028820926df2"
    compilation_group_id = "11111111-2222-4333-8444-555555555555"
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": abrasive_group_id,
                            "title": "Abrasive",
                            "primary-type": "Album",
                            "secondary-types": [],
                            "artist-credit": [{"name": "Puddle of Mudd"}],
                        },
                        {
                            "id": compilation_group_id,
                            "title": "Abrasive",
                            "primary-type": "Album",
                            "secondary-types": ["Compilation"],
                            "artist-credit": [{"name": "Puddle of Mudd"}],
                        },
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 8, 16, tzinfo=UTC),
        )
        first = gateway.search_release_group_ids(artist="Puddle of Mudd", album="Abrasive", limit=3)
        session.commit()
        second = gateway.search_release_group_ids(
            artist="Puddle of Mudd", album="Abrasive", limit=3
        )

    assert first == second == (abrasive_group_id,)
    assert len(transport.requests) == 1
    assert "/release-group?" in transport.requests[0].url
    assert "releasegroup%3A%22Abrasive%22" in transport.requests[0].url
    assert "artist%3A%22Puddle+of+Mudd%22" in transport.requests[0].url


def test_musicbrainz_artwork_album_search_normalizes_plus_and_and_artist_credits(
    tmp_path: Path,
) -> None:
    group_id = "73203cd4-cf8e-38b8-bfa5-047c24def2c3"
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": group_id,
                            "title": "Living Years",
                            "primary-type": "Album",
                            "secondary-types": [],
                            "artist-credit": [{"name": "Mike and The Mechanics"}],
                        }
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        groups = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 8, 26, tzinfo=UTC),
        ).search_release_group_ids(
            artist="Mike + The Mechanics",
            album="Living Years",
            limit=3,
        )

    assert groups == (group_id,)


@pytest.mark.parametrize("secondary_type", ["Compilation", "Interview"])
def test_musicbrainz_original_album_classification_rejects_secondary_releases(
    tmp_path: Path,
    secondary_type: str,
) -> None:
    album_group_id = "73203cd4-cf8e-38b8-bfa5-047c24def2c3"
    soundtrack_group_id = "11111111-2222-4333-8444-555555555555"
    compilation_group_id = "22222222-3333-4444-8555-666666666666"
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": soundtrack_group_id,
                            "title": "The Waterboy",
                            "primary-type": "Album",
                            "secondary-types": ["Soundtrack", "Compilation"],
                            "artist-credit": [{"name": "Various Artists"}],
                        },
                        {
                            "id": compilation_group_id,
                            "title": "Beautiful World",
                            "primary-type": "Album",
                            "secondary-types": [secondary_type],
                            "artist-credit": [{"name": "Big Head Todd and the Monsters"}],
                        },
                        {
                            "id": album_group_id,
                            "title": "Beautiful World",
                            "primary-type": "Album",
                            "secondary-types": [],
                            "artist-credit": [{"name": "Big Head Todd and the Monsters"}],
                        },
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 9, 5, tzinfo=UTC),
        )
        first = gateway.search_original_album_release_groups(
            artist="Big Head Todd and the Monsters",
            album="Beautiful World",
            limit=5,
        )
        session.commit()
        second = gateway.search_original_album_release_groups(
            artist="Big Head Todd and the Monsters",
            album="Beautiful World",
            limit=5,
        )

    assert tuple(item.release_group_id for item in first) == (album_group_id,)
    assert tuple(item.release_group_id for item in second) == (album_group_id,)
    assert not first[0].from_cache
    assert second[0].from_cache
    assert first[0].primary_type == "Album"
    assert len(transport.requests) == 1


def test_musicbrainz_original_album_classification_caches_negative_verdict(
    tmp_path: Path,
) -> None:
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": "11111111-2222-4333-8444-555555555555",
                            "title": "The Waterboy",
                            "primary-type": "Album",
                            "secondary-types": ["Soundtrack", "Compilation"],
                            "artist-credit": [{"name": "Various Artists"}],
                        }
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 9, 5, tzinfo=UTC),
        )
        first = gateway.search_original_album_release_groups(
            artist="Earth, Wind & Fire", album="The Waterboy", limit=5
        )
        session.commit()
        second = gateway.search_original_album_release_groups(
            artist="Earth, Wind & Fire", album="The Waterboy", limit=5
        )

    assert first == second == ()
    assert len(transport.requests) == 1


def test_musicbrainz_original_album_classification_rejects_ambiguous_gold_compilation(
    tmp_path: Path,
) -> None:
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": "33333333-4444-4555-8666-777777777777",
                            "title": "Gold",
                            "first-release-date": "2020",
                            "primary-type": "Album",
                            "secondary-types": ["Compilation"],
                            "artist-credit": [{"name": "Earth, Wind & Fire"}],
                        }
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 9, 5, tzinfo=UTC),
        )
        groups = gateway.search_original_album_release_groups(
            artist="Earth, Wind & Fire", album="Gold", limit=5
        )

    assert groups == ()


def test_musicbrainz_song_release_search_accepts_artist_single_with_b_side(
    tmp_path: Path,
) -> None:
    single_group_id = "4d4c6070-b9b9-33c2-8650-98048ab6dfcd"
    later_single_id = "75b906c0-d850-4850-8764-0a5eadfc8f6e"
    later_album_id = "11111111-2222-4333-8444-555555555555"
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "release-groups": [
                        {
                            "id": later_single_id,
                            "title": "Hit the Road Jack",
                            "first-release-date": "2011-02-17",
                            "primary-type": "Single",
                            "secondary-types": [],
                            "artist-credit": [{"name": "Ray Charles"}],
                        },
                        {
                            "id": single_group_id,
                            "title": "Hit the Road Jack / The Danger Zone",
                            "first-release-date": "1961",
                            "primary-type": "Single",
                            "secondary-types": [],
                            "artist-credit": [{"name": "Ray Charles"}],
                        },
                        {
                            "id": later_album_id,
                            "title": "Hit the Road Jack",
                            "primary-type": "Album",
                            "secondary-types": ["Compilation"],
                            "artist-credit": [{"name": "Ray Charles"}],
                        },
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 8, 21, tzinfo=UTC),
        )
        first = gateway.search_single_release_group_ids(
            artist="Ray Charles", title="Hit the Road Jack", limit=10
        )
        session.commit()
        second = gateway.search_single_release_group_ids(
            artist="Ray Charles", title="Hit the Road Jack", limit=10
        )

    assert first == second == (single_group_id, later_single_id)
    assert len(transport.requests) == 1


def test_musicbrainz_recording_search_is_bounded_escaped_and_cached(tmp_path: Path) -> None:
    now = datetime(2026, 8, 7, tzinfo=UTC)
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "count": 1,
                    "offset": 0,
                    "recordings": [
                        {
                            "id": _RECORDING_ID,
                            "score": "97",
                            "title": "Me So Horny",
                            "length": 240000,
                            "artist-credit": [{"name": "The 2 Live Crew"}],
                            "releases": [
                                {
                                    "title": "As Nasty as They Wanna Be",
                                    "release-group": {
                                        "primary-type": "Album",
                                        "secondary-types": [],
                                    },
                                }
                            ],
                        }
                    ],
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        first = gateway.search_recordings(title='Me So "Horny"', artist="2 Live Crew", limit=10)
        second = gateway.search_recordings(title='ME SO "HORNY"', artist="2 LIVE CREW", limit=10)
        session.commit()

    assert first[0].recording_id == _RECORDING_ID
    assert first[0].artist_credit == "The 2 Live Crew"
    assert first[0].duration_ms == 240000
    assert first[0].score == pytest.approx(0.97)
    assert first[0].original_album_hint
    assert not first[0].from_cache
    assert second[0].from_cache
    assert len(transport.requests) == 1
    request_url = transport.requests[0].url
    assert "/recording?" in request_url
    assert "limit=10" in request_url
    assert "recording%3A%22Me+So+%5C%22Horny%5C%22%22" in request_url
    assert "artist%3A%222+Live+Crew%22" in request_url


@pytest.mark.parametrize("secondary_types", [["Soundtrack", "Compilation"], ["Interview"]])
def test_musicbrainz_search_hint_rejects_compilation_and_soundtrack_release_groups(
    tmp_path: Path,
    secondary_types: list[str],
) -> None:
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "recordings": [
                        {
                            "id": _RECORDING_ID,
                            "score": "100",
                            "title": "Boom Boom",
                            "artist-credit": [{"name": "Earth, Wind & Fire"}],
                            "releases": [
                                {
                                    "title": "The Waterboy",
                                    "release-group": {
                                        "primary-type": "Album",
                                        "secondary-types": secondary_types,
                                    },
                                }
                            ],
                        }
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 9, 5, tzinfo=UTC),
        )
        hit = gateway.search_recordings(title="Boom Boom", artist="Earth, Wind & Fire", limit=10)[0]

    assert not hit.original_album_hint


def test_musicbrainz_recording_search_rejects_unbounded_or_malformed_results(
    tmp_path: Path,
) -> None:
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "recordings": [
                        {
                            "id": _RECORDING_ID,
                            "score": 101,
                            "title": "Song",
                            "artist-credit": [{"name": "Artist"}],
                        }
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 8, 7, tzinfo=UTC),
        )
        with pytest.raises(ValueError, match="1-25"):
            gateway.search_recordings(title="Song", limit=26)
        with pytest.raises(ProviderResponseError, match="score"):
            gateway.search_recordings(title="Song", limit=10)


def test_musicbrainz_rejects_invalid_recording_identity_as_provider_response(
    tmp_path: Path,
) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b"{}"))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="must be a UUID"):
            gateway.recording("not-a-valid-mbid")

    assert transport.requests == []


def test_musicbrainz_rejects_mismatched_response_identity_without_caching(
    tmp_path: Path,
) -> None:
    different_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=(f'{{"id":"{different_id}","title":"Wrong recording"}}').encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )

        with pytest.raises(ProviderResponseError, match="requested recording"):
            gateway.recording(_RECORDING_ID)

        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize(
    "body",
    (
        f'{{"id":"{_RECORDING_ID}","title":"   ","artist-credit":[{{"name":"Artist"}}]}}',
        f'{{"id":"{_RECORDING_ID}","title":"Song","artist-credit":[]}}',
    ),
)
def test_musicbrainz_rejects_blank_candidate_identity_without_caching(
    tmp_path: Path, body: str
) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body.encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match=r"title|artist"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize(
    "releases",
    ('{"unexpected":"mapping"}', '["not-a-release"]', '[{"id":"release-id"}]'),
)
def test_musicbrainz_rejects_malformed_release_payload_without_caching(
    tmp_path: Path, releases: str
) -> None:
    body = (
        f'{{"id":"{_RECORDING_ID}","title":"Song",'
        f'"artist-credit":[{{"name":"Artist"}}],"releases":{releases}}}'
    )
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body.encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="release"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize(
    "release_fields",
    (
        '"date":"2026-99-99"',
        '"release-group":{"first-release-date":"2026-02-30"}',
    ),
)
def test_musicbrainz_rejects_malformed_release_dates_without_caching(
    tmp_path: Path, release_fields: str
) -> None:
    body = (
        f'{{"id":"{_RECORDING_ID}","title":"Song",'
        '"artist-credit":[{"name":"Artist"}],'
        f'"releases":[{{"id":"87654321-4321-4321-8321-cba987654321",'
        f'"title":"Album",{release_fields}}}]}}'
    )
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body.encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="date"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


@pytest.mark.parametrize("oversized_field", ("recording_title", "artist_credit", "release_title"))
def test_musicbrainz_rejects_oversized_identity_text_without_caching(
    tmp_path: Path, oversized_field: str
) -> None:
    payload: dict[str, object] = {
        "id": _RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "releases": [
            {
                "id": "87654321-4321-4321-8321-cba987654321",
                "title": "Album",
            }
        ],
    }
    if oversized_field == "recording_title":
        payload["title"] = "T" * 501
    elif oversized_field == "artist_credit":
        payload["artist-credit"] = [{"name": "A" * 501}]
    else:
        releases = payload["releases"]
        assert isinstance(releases, list)
        releases[0]["title"] = "R" * 501
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode())
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="too long"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_musicbrainz_rejects_oversized_release_collection_without_caching(tmp_path: Path) -> None:
    payload: dict[str, object] = {
        "id": _RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "releases": [
            {
                "id": f"00000000-0000-4000-8000-{index:012d}",
                "title": f"Album {index}",
            }
            for index in range(257)
        ],
    }
    transport = FakeTransport(
        HttpResponse(status=200, headers={}, body=json.dumps(payload).encode())
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="too many releases"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_musicbrainz_rejects_non_uuid_release_identity_without_caching(tmp_path: Path) -> None:
    body = (
        f'{{"id":"{_RECORDING_ID}","title":"Song",'
        '"artist-credit":[{"name":"Artist"}],'
        '"releases":[{"id":"synthetic-client-credential","title":"Album"}]}'
    )
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=body.encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )
        with pytest.raises(ProviderResponseError, match="release ID must be a UUID"):
            gateway.recording(_RECORDING_ID)
        assert session.scalar(select(func.count()).select_from(ProviderCacheEntryModel)) == 0


def test_musicbrainz_rejects_rate_limit_above_one_request_per_second(tmp_path: Path) -> None:
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=b"{}"))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=2, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session, pytest.raises(ValueError, match="one request per second"):
        MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
        )


def test_lucene_phrase_compatibility_folds_lookalike_punctuation() -> None:
    assert (
        _lucene_phrase("The S\N{ONE DOT LEADER}O\N{ONE DOT LEADER}S\N{ONE DOT LEADER} Band")
        == "The S.O.S. Band"
    )
    assert _lucene_phrase('Say "Hi"') == 'Say \\"Hi\\"'


def test_song_single_search_any_side_accepts_featured_credit_and_b_side_title() -> None:
    from beatneat.providers.musicbrainz import _parse_song_release_group_search

    payload = {
        "release-groups": [
            {
                "id": "b547fc98-e39f-4230-812b-90879885eede",
                "title": 'The Gang That Sang "Heart of My Heart" / Stranger in Paradise',
                "primary-type": "Single",
                "first-release-date": "1953",
                "artist-credit": [
                    {"name": "The Four Aces", "joinphrase": " feat. "},
                    {"name": "Al Alberts"},
                ],
            },
            {
                "id": "c547fc98-e39f-4230-812b-90879885eede",
                "title": "Stranger in Paradise",
                "primary-type": "Single",
                "first-release-date": "1955",
                "artist-credit": [{"name": "The Four Aces Tribute Band"}],
            },
        ]
    }
    strict = _parse_song_release_group_search(
        payload, artist="The Four Aces", title="Stranger in Paradise", limit=10
    )
    relaxed = _parse_song_release_group_search(
        payload, artist="The Four Aces", title="Stranger in Paradise", limit=10, any_side=True
    )
    assert strict == ()
    assert relaxed == ("b547fc98-e39f-4230-812b-90879885eede",)


def test_earliest_edition_tracks_name_the_recordings_the_original_carried(tmp_path: Path) -> None:
    now = datetime(2026, 9, 26, tzinfo=UTC)
    body = {
        "release-count": 2,
        "releases": [
            {
                "id": "87654321-4321-4321-8321-cba987654331",
                "date": "1998-05-01",
                "media": [
                    {
                        "tracks": [
                            {
                                "title": "Stranger in Paradise (remaster)",
                                "length": 181000,
                                "recording": {"id": "11111111-2222-4333-8444-555555555552"},
                            }
                        ]
                    }
                ],
            },
            {
                "id": "87654321-4321-4321-8321-cba987654332",
                "date": "1953-11",
                "media": [
                    {
                        "tracks": [
                            {
                                "title": "Stranger in Paradise",
                                "recording": {
                                    "id": "11111111-2222-4333-8444-555555555551",
                                    "length": 182000,
                                },
                            },
                            {"title": "No recording link"},
                        ]
                    }
                ],
            },
        ],
    }
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=json.dumps(body).encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client, cache=ProviderCacheRepository(session), now=lambda: now
        )
        first = gateway.earliest_edition_tracks("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
        second = gateway.earliest_edition_tracks("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")

    assert first == (
        1953,
        (("Stranger in Paradise", "11111111-2222-4333-8444-555555555551", 182000),),
    )
    assert second == first
    assert len(transport.requests) == 1


def test_original_edition_track_titles_keep_only_original_era_editions(tmp_path: Path) -> None:
    now = datetime(2026, 9, 25, tzinfo=UTC)
    body = {
        "release-count": 2,
        "releases": [
            {
                "id": "87654321-4321-4321-8321-cba987654321",
                "date": "1990-01-24",
                "media": [{"tracks": [{"title": "Twice as Hard"}, {"title": "Hard to Handle"}]}],
            },
            {
                "id": "87654321-4321-4321-8321-cba987654322",
                "date": "2021-02-26",
                "media": [{"tracks": [{"title": "Hard to Handle"}, {"title": "Bonus Demo"}]}],
            },
        ],
    }
    transport = FakeTransport(HttpResponse(status=200, headers={}, body=json.dumps(body).encode()))
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client, cache=ProviderCacheRepository(session), now=lambda: now
        )
        first = gateway.original_edition_track_titles(
            "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", first_release_year=1990
        )
        second = gateway.original_edition_track_titles(
            "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", first_release_year=1990
        )

    assert first == ("Twice as Hard", "Hard to Handle")
    assert second == first
    assert len(transport.requests) == 1  # the second answer came from the cache
    assert "inc=recordings" in transport.requests[0].url


def test_search_hits_carry_the_earliest_soundtrack_album_through_the_cache(
    tmp_path: Path,
) -> None:
    """0.7.19: research opens only a few recordings of a song, so the search result itself names
    a soundtrack debut on another recording (Johnny Lee "Lookin' for Love", Urban Cowboy)."""

    def release(title: str, date: str | None, *types: str, status: str = "Official") -> dict:
        value: dict = {
            "title": title,
            "status": status,
            "release-group": {"primary-type": "Album", "secondary-types": list(types)},
        }
        if date is not None:
            value["date"] = date
        return value

    transport = FakeTransport(
        HttpResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "recordings": [
                        {
                            "id": _RECORDING_ID,
                            "score": "100",
                            "title": "Lookin' for Love",
                            "length": 213000,
                            "artist-credit": [{"name": "Johnny Lee"}],
                            "releases": [
                                release("Country Love Songs", "1989", "Compilation"),
                                release("Urban Cowboy", "1980", "Soundtrack"),
                                release("Urban Cowboy", "1980-06", "Soundtrack"),
                                release(
                                    "Urban Cowboy (promo)", "1979", "Soundtrack", status="Promotion"
                                ),
                                release("Undated Soundtrack", None, "Soundtrack"),
                            ],
                        },
                        {
                            "id": "99999999-9999-4999-8999-999999999999",
                            "score": "100",
                            "title": "Lookin' for Love",
                            "length": 217000,
                            "artist-credit": [{"name": "Johnny Lee"}],
                            "releases": [release("Lookin' for Love", "1980")],
                        },
                    ]
                }
            ).encode(),
        )
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = MusicBrainzGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: datetime(2026, 9, 29, tzinfo=UTC),
        )
        fresh = gateway.search_recordings(title="Lookin' for Love", artist="Johnny Lee")
        cached = gateway.search_recordings(title="Lookin' for Love", artist="Johnny Lee")
        session.commit()
        keys = session.scalars(select(ProviderCacheEntryModel.cache_key)).all()

    # A dated month beats the year-only edition of the same year; a promo is not official.
    assert fresh[0].soundtrack_debut == ("1980-06", "Urban Cowboy")
    assert fresh[1].soundtrack_debut is None
    assert [hit.soundtrack_debut for hit in cached] == [hit.soundtrack_debut for hit in fresh]
    assert cached[0].from_cache
    assert len(transport.requests) == 1
    # v4: a v3 search cached without the field is never read as "no soundtrack".
    assert any(key.startswith("recording-search:normalized-v4:") for key in keys)

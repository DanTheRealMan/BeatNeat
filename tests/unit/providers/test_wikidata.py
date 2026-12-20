"""Wikidata original-album gateway behavior without live network."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderResponseError,
    RateLimiter,
)
from beatneat.providers.wikidata import (
    WikidataGateway,
    _bounded_text,
    _claim_entity_ids,
    _claim_external_id,
    _claim_value,
    _claims,
    _entity_label,
    _normalize_artist,
    _parse_cached_matches,
    _qid,
    _referenced_entity_ids,
    _required_entity,
    _search_entity_ids,
    _uuid,
)

_GROUP_ID = "7672dcd0-86be-3c05-8381-561f80cc6038"


def test_wikidata_artist_normalization_equates_plus_and_and_credits() -> None:
    assert _normalize_artist("Mike + The Mechanics") == _normalize_artist("Mike and The Mechanics")


class FrozenClock:
    def __init__(self) -> None:
        self.current = 10.0

    def monotonic(self) -> float:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += seconds


class SequenceTransport:
    def __init__(self, payloads: list[dict[str, object]]) -> None:
        self.payloads = payloads
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        payload = self.payloads[len(self.requests) - 1]
        return replace(
            HttpResponse(status=200, headers={}, body=json.dumps(payload).encode()),
            final_url=request.url,
        )


def _entity_claim(entity_id: str) -> dict[str, object]:
    return {
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {
                "type": "wikibase-entityid",
                "value": {"entity-type": "item", "id": entity_id},
            },
        }
    }


def _external_id_claim(value: str) -> dict[str, object]:
    return {
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {"type": "external-id", "value": value},
        }
    }


def _time_claim(value: str, *, precision: int = 11) -> dict[str, object]:
    return {
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {
                "type": "time",
                "value": {
                    "time": value,
                    "precision": precision,
                    "timezone": 0,
                    "before": 0,
                    "after": 0,
                    "calendarmodel": "http://www.wikidata.org/entity/Q1985727",
                },
            },
        }
    }


def test_wikidata_original_album_search_requires_structured_artist_and_album_claims(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 8, tzinfo=UTC)
    transport = SequenceTransport(
        [
            {
                "search": [
                    {
                        "id": "Q3303751",
                        "label": "Me So Horny",
                        "description": "song by 2 Live Crew",
                    },
                    {
                        "id": "Q2083075",
                        "label": "Me So Horny",
                        "description": "single by DJ Porny",
                    },
                ]
            },
            {
                "entities": {
                    "Q3303751": {
                        "labels": {"en": {"value": "Me So Horny"}},
                        "claims": {
                            "P175": [_entity_claim("Q222856")],
                            "P13602": [_entity_claim("Q4802938")],
                            "P86": [_entity_claim("Q7001")],
                            "P162": [_entity_claim("Q7002")],
                            "P136": [_entity_claim("Q7003")],
                        },
                    },
                    "Q2083075": {
                        "labels": {"en": {"value": "Me So Horny"}},
                        "claims": {
                            "P175": [_entity_claim("Q123")],
                            "P13602": [_entity_claim("Q456")],
                        },
                    },
                }
            },
            {
                "entities": {
                    "Q222856": {"labels": {"en": {"value": "2 Live Crew"}}, "claims": {}},
                    "Q4802938": {
                        "labels": {"en": {"value": "As Nasty As They Wanna Be"}},
                        "claims": {
                            "P436": [_external_id_claim(_GROUP_ID)],
                            "P175": [_entity_claim("Q222856")],
                            "P7937": [_entity_claim("Q208569")],
                            "P577": [_time_claim("+1989-02-07T00:00:00Z")],
                            "P264": [_entity_claim("Q7004")],
                        },
                    },
                    "Q123": {"labels": {"en": {"value": "DJ Porny"}}, "claims": {}},
                    "Q456": {"labels": {"en": {"value": "Me So Horny"}}, "claims": {}},
                    "Q7001": {"labels": {"en": {"value": "Luther Campbell"}}, "claims": {}},
                    "Q7002": {"labels": {"en": {"value": "Mr. Mixx"}}, "claims": {}},
                    "Q7003": {"labels": {"en": {"value": "Miami bass"}}, "claims": {}},
                }
            },
            {"entities": {"Q7004": {"labels": {"en": {"value": "Luke Records"}}, "claims": {}}}},
        ]
    )
    clock = FrozenClock()
    client = JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
        clock=clock,
    )
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = WikidataGateway(
            http_client=client,
            cache=ProviderCacheRepository(session),
            now=lambda: now,
        )
        first = gateway.search_original_albums(title="Me So Horny", artist="The 2 Live Crew")
        second = gateway.search_original_albums(title="Me So Horny", artist="The 2 Live Crew")
        session.commit()

    assert len(first) == 1
    assert first[0].song_entity_id == "Q3303751"
    assert first[0].album == "As Nasty As They Wanna Be"
    assert first[0].musicbrainz_release_group_id == _GROUP_ID
    assert first[0].release_date == "1989-02-07"
    assert first[0].album_kind == second[0].album_kind == "studio"
    assert first[0].genre == "Miami bass"
    assert first[0].composer == "Luther Campbell"
    assert first[0].producer == "Mr. Mixx"
    assert first[0].publisher == "Luke Records"
    assert first[0].source_url == "https://www.wikidata.org/wiki/Q3303751"
    assert not first[0].from_cache
    assert second[0].from_cache
    assert second[0].release_date == "1989-02-07"
    assert len(transport.requests) == 4
    assert "wbsearchentities" in transport.requests[0].url
    assert "wbgetentities" in transport.requests[1].url
    assert "P13602" not in transport.requests[0].url
    assert all("BeatNeat/" in request.headers["User-Agent"] for request in transport.requests)


def test_wikidata_empty_search_is_cached_without_entity_requests(tmp_path: Path) -> None:
    now = datetime(2026, 8, 8)
    transport = SequenceTransport([{"search": []}])
    clock = FrozenClock()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        gateway = WikidataGateway(
            http_client=JsonHttpClient(
                transport=transport,
                rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
                clock=clock,
            ),
            cache=ProviderCacheRepository(session),
            now=lambda: now,
            cache_days=None,
        )
        assert gateway.search_original_albums(title="Unknown", artist="Nobody") == ()
        assert gateway.search_original_albums(title="Unknown", artist="Nobody") == ()
        session.commit()
    assert len(transport.requests) == 1


def test_wikidata_configuration_and_result_bounds_fail_closed(tmp_path: Path) -> None:
    now = datetime(2026, 8, 8, tzinfo=UTC)
    clock = FrozenClock()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        cache = ProviderCacheRepository(session)
        fast_client = JsonHttpClient(
            transport=SequenceTransport([]),
            rate_limiter=RateLimiter(requests_per_second=2, clock=clock),
            clock=clock,
        )
        with pytest.raises(ValueError, match="at most one"):
            WikidataGateway(http_client=fast_client, cache=cache, now=lambda: now)
        valid_client = JsonHttpClient(
            transport=SequenceTransport([]),
            rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
            clock=clock,
        )
        with pytest.raises(ValueError, match="at least one"):
            WikidataGateway(http_client=valid_client, cache=cache, now=lambda: now, cache_days=0)
        gateway = WikidataGateway(http_client=valid_client, cache=cache, now=lambda: now)
        with pytest.raises(ValueError, match="result limit"):
            gateway.search_original_albums(title="Song", artist="Artist", limit=0)


@pytest.mark.parametrize(
    "call",
    [
        lambda: _search_entity_ids({"search": "bad"}, title="Song", limit=5),
        lambda: _search_entity_ids({"search": ["bad"]}, title="Song", limit=5),
        lambda: _referenced_entity_ids({"Q1": "bad"}),
        lambda: _parse_cached_matches({}, datetime(2026, 8, 8, tzinfo=UTC)),
        lambda: _parse_cached_matches({"matches": ["bad"]}, datetime(2026, 8, 8, tzinfo=UTC)),
        lambda: _claims({"claims": "bad"}),
        lambda: _claim_entity_ids({"P175": "bad"}, "P175"),
        lambda: _claim_external_id({"P436": "bad"}, "P436"),
        lambda: _claim_value("bad"),
        lambda: _required_entity({}, "Q1"),
        lambda: _entity_label({}),
        lambda: _entity_label({"labels": {}}),
        lambda: _bounded_text("", "title"),
        lambda: _bounded_text("x" * 501, "title"),
        lambda: _qid("not-a-qid"),
        lambda: _uuid("not-a-uuid", "release-group ID"),
    ],
)
def test_wikidata_malformed_provider_data_is_rejected(call: Callable[[], object]) -> None:
    with pytest.raises(ProviderResponseError):
        call()


def test_wikidata_claim_helpers_ignore_nonvalue_and_absent_optional_claims() -> None:
    nonvalue = {"mainsnak": {"snaktype": "novalue"}}
    missing_data = {"mainsnak": {"snaktype": "value"}}
    assert _claims({}) == {}
    assert _claim_entity_ids({}, "P175") == ()
    assert _claim_entity_ids({"P175": [nonvalue]}, "P175") == ()
    assert _claim_external_id({}, "P436") is None
    assert _claim_external_id({"P436": [nonvalue]}, "P436") is None
    assert _claim_value(nonvalue) is None
    assert _claim_value(missing_data) is None


def _memory_gateway(payloads):
    from tests.unit.providers.test_itunes_artwork import FakeCache

    transport = SequenceTransport(payloads)
    clock = FrozenClock()
    return WikidataGateway(
        http_client=JsonHttpClient(
            transport=transport,
            rate_limiter=RateLimiter(requests_per_second=1, clock=clock),
            clock=clock,
        ),
        cache=FakeCache(),
        now=lambda: datetime(2026, 9, 13, tzinfo=UTC),
    ), transport


def test_entity_requests_are_bounded_deduplicated_and_complete():
    from urllib.parse import parse_qs, urlsplit

    ids = tuple(f"Q{i}" for i in range(1, 52))
    gateway, transport = _memory_gateway(
        [
            {"entities": {i: {} for i in ids[:50]}},
            {"entities": {ids[-1]: {}}},
        ]
    )
    result = gateway._entities(ids + ids[:2], is_cancelled=None)
    assert tuple(result) == ids
    assert [
        len(parse_qs(urlsplit(r.url).query)["ids"][0].split("|")) for r in transport.requests
    ] == [50, 1]
    assert all(len(r.url) <= 2048 for r in transport.requests)


@pytest.mark.parametrize("ids", [("bad",), tuple(f"Q{i}" for i in range(1, 258))])
def test_entity_request_rejects_invalid_or_excessive_ids_before_network(ids):
    gateway, transport = _memory_gateway([])
    with pytest.raises(ProviderResponseError):
        gateway._entities(ids, is_cancelled=None)
    assert not transport.requests


@pytest.mark.parametrize(
    "payload",
    [
        {"entities": {}},
        {"entities": {"Q2": {}}},
        {"entities": {"Q1": {}, "Q2": {}}},
        {"entities": {"Q1": {"id": "Q2"}}},
        {"error": {"code": "toomanyvalues"}},
    ],
)
def test_entity_response_must_match_exact_requested_id_set(payload):
    gateway, _ = _memory_gateway([payload])
    with pytest.raises(ProviderResponseError):
        gateway._entities(("Q1",), is_cancelled=None)


def _bounded_song_payloads(*, missing_song_label=False, missing_artist_label=False):
    song = {
        "labels": {"en": {"value": "Fixture Song"}},
        "claims": {
            "P175": [_entity_claim("Q2")],
            "P13602": [_entity_claim("Q3")],
        },
    }
    songs = {"Q1": song}
    search = [{"id": "Q1", "label": "Fixture Song"}]
    if missing_song_label:
        search.append({"id": "Q9", "label": "Fixture Song"})
        songs["Q9"] = {"labels": {}, "claims": {"P175": [_entity_claim("Q99")]}}
    return [
        {"search": search},
        {"entities": songs},
        {
            "entities": {
                "Q2": {
                    "labels": {} if missing_artist_label else {"en": {"value": "Fixture Artist"}},
                    "claims": {"P136": [_entity_claim(f"Q{i}") for i in range(10, 35)]},
                },
                "Q3": {
                    "labels": {"en": {"value": "Fixture Album"}},
                    "claims": {
                        "P7937": [_entity_claim("Q208569")],
                        "P175": [_entity_claim("Q2")],
                        "P264": [_entity_claim("Q4")],
                    },
                },
            }
        },
        {"entities": {"Q4": {"labels": {"en": {"value": "Fixture Publisher"}}, "claims": {}}}},
    ]


@pytest.mark.parametrize("missing_song_label", [False, True])
def test_only_needed_album_credits_expand_and_unlabeled_song_cannot_poison_match(
    missing_song_label,
):
    from urllib.parse import parse_qs, urlsplit

    gateway, transport = _memory_gateway(
        _bounded_song_payloads(missing_song_label=missing_song_label)
    )
    result = gateway.search_original_albums(title="Fixture Song", artist="Fixture Artist")
    assert len(result) == 1
    assert result[0].song_entity_id == "Q1"
    assert result[0].album == "Fixture Album" and result[0].album_kind == "studio"
    assert result[0].publisher == "Fixture Publisher"
    assert [parse_qs(urlsplit(r.url).query).get("ids", [None])[0] for r in transport.requests] == [
        None,
        "Q1|Q9" if missing_song_label else "Q1",
        "Q2|Q3",
        "Q4",
    ]


def test_missing_required_artist_label_never_proves_original_album():
    gateway, _ = _memory_gateway(_bounded_song_payloads(missing_artist_label=True))
    with pytest.raises(ProviderResponseError, match="label"):
        gateway.search_original_albums(title="Fixture Song", artist="Fixture Artist")


def test_entity_batches_honor_cancellation_before_second_request():
    from beatneat.providers.http import ProviderHttpError

    ids = tuple(f"Q{i}" for i in range(1, 52))
    gateway, transport = _memory_gateway([{"entities": {i: {} for i in ids[:50]}}])
    with pytest.raises(ProviderHttpError) as failure:
        gateway._entities(ids, is_cancelled=lambda: bool(transport.requests))
    assert failure.value.failure_kind == "cancelled"
    assert len(transport.requests) == 1


def test_only_unlabeled_song_returns_no_match_without_reference_expansion():
    gateway, transport = _memory_gateway(
        [
            {"search": [{"id": "Q1", "label": "Fixture Song"}]},
            {"entities": {"Q1": {"labels": {}, "claims": {"P13602": [_entity_claim("Q3")]}}}},
        ]
    )
    assert gateway.search_original_albums(title="Fixture Song", artist="Fixture Artist") == ()
    assert len(transport.requests) == 2


def test_unlabeled_required_album_is_not_replaced_by_another_entity():
    payloads = _bounded_song_payloads()
    payloads[2]["entities"]["Q3"]["labels"] = {}
    gateway, _ = _memory_gateway(payloads)
    with pytest.raises(ProviderResponseError, match="label"):
        gateway.search_original_albums(title="Fixture Song", artist="Fixture Artist")

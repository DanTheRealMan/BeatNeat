"""The separate release corroboration lookup uses sourced, exact structured statements."""

from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.unit.providers.test_wikidata import FrozenClock, SequenceTransport, _entity_claim

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.http import JsonHttpClient, ProviderResponseError, RateLimiter
from beatneat.providers.wikidata import WikidataGateway


class MemoryCache:
    def __init__(self) -> None:
        self.items = {}

    def get(self, *, provider, key, now):
        return self.items.get((provider, key))

    def upsert(self, *, provider, key, payload, retrieved_at, expires_at):
        record = ProviderCacheRecord(provider, key, dict(payload), retrieved_at, expires_at)
        self.items[provider, key] = record
        return record


STATEMENT = "Q100$00000000-0000-4000-8000-000000000001"


def _fixtures(
    *,
    kind: str = "Q482994",
    kind_property: str = "P31",
    reference: str = "wikidata_item",
    artist: str = "An Example Band",
) -> list[dict[str, object]]:
    statement = _entity_claim("Q200")
    statement.update(id=STATEMENT, rank="normal")
    if reference == "wikidata_item":
        snaks: Mapping[str, object] = {"P248": [_entity_claim("Q300")["mainsnak"]]}
    else:
        snaks = {
            "P854": [{"snaktype": "value", "datavalue": {"type": "string", "value": reference}}],
        }
    statement["references"] = [] if reference == "none" else [{"snaks": snaks}]
    return [
        {"search": [{"id": "Q100", "label": "Example Record"}]},
        {
            "entities": {
                "Q100": {
                    "id": "Q100",
                    "labels": {"en": {"value": "Example Record (album)"}},
                    "claims": {kind_property: [_entity_claim(kind)], "P175": [statement]},
                },
            },
        },
        {"entities": {"Q200": {"id": "Q200", "labels": {"en": {"value": artist}}}}},
    ]


def _gateway(transport: SequenceTransport) -> WikidataGateway:
    return WikidataGateway(
        http_client=JsonHttpClient(
            transport=transport,
            rate_limiter=RateLimiter(requests_per_second=1, clock=FrozenClock()),
        ),
        cache=MemoryCache(),
        now=lambda: datetime(2026, 8, 8, tzinfo=UTC),
    )


def test_exact_release_has_statement_and_source_links_and_cached_replay() -> None:
    transport = SequenceTransport(_fixtures())
    gateway = _gateway(transport)

    match = gateway.corroborate_release(title="Example Record", artist="An Example Band")
    assert match is not None
    assert match.title == "Example Record"
    assert match.artist == "An Example Band"
    assert match.statement_url == f"https://www.wikidata.org/wiki/Q100#{STATEMENT}"
    assert match.source_urls == ("https://www.wikidata.org/wiki/Q300",)
    assert all(parse_qs(urlsplit(req.url).query)["maxlag"] == ["5"] for req in transport.requests)
    assert len(transport.requests) == 3
    assert transport.requests[0].headers["User-Agent"].startswith("BeatNeat/")
    assert parse_qs(urlsplit(transport.requests[2].url).query)["props"] == ["labels"]
    again = gateway.corroborate_release(title="example record", artist="an example band")
    assert again is not None and again.from_cache
    assert len(transport.requests) == 3


@pytest.mark.parametrize(("kind", "kind_property"), [("Q208569", "P31"), ("Q209939", "P7937")])
def test_sourced_subtypes_count_as_music_releases(kind: str, kind_property: str) -> None:
    transport = SequenceTransport(_fixtures(kind=kind, kind_property=kind_property))
    match = _gateway(transport).corroborate_release(
        title="Example Record", artist="An Example Band"
    )
    assert match is not None and match.entity_id == "Q100"
    assert len(transport.requests) == 3


def test_new_release_types_recheck_previous_cached_misses() -> None:
    transport = SequenceTransport(_fixtures(kind="Q208569"))
    gateway = _gateway(transport)
    identity = sha256(b"example record\0an example band").hexdigest()
    gateway._cache.upsert(
        provider="wikidata",
        key=f"review-release:v1:{identity}",
        payload={},
        retrieved_at=datetime(2026, 8, 7, tzinfo=UTC),
        expires_at=None,
    )

    match = gateway.corroborate_release(title="Example Record", artist="An Example Band")
    assert match is not None and not match.from_cache
    assert len(transport.requests) == 3


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "Q7366"},
        {"artist": "An Example Band Tribute"},
        {"reference": "none"},
        {"reference": "https://127.0.0.1/secrets"},
        {"reference": "https://source.example.net@localhost/path"},
        {"reference": "javascript:alert(1)"},
        {"reference": "https://source.example.net/private?credential=example"},
    ],
)
def test_near_matches_and_unlinkable_claims_do_not_count(overrides: dict[str, str]) -> None:
    gateway = _gateway(SequenceTransport(_fixtures(**overrides)))
    assert gateway.corroborate_release(title="Example Record", artist="An Example Band") is None


def test_outage_is_not_cached_as_an_empty_search() -> None:
    transport = SequenceTransport([{"error": {"code": "maxlag"}}, *_fixtures()])
    gateway = _gateway(transport)
    with pytest.raises(ProviderResponseError):
        gateway.corroborate_release(title="Example Record", artist="An Example Band")
    assert gateway.corroborate_release(title="Example Record", artist="An Example Band")
    assert len(transport.requests) == 4


def test_two_exact_sourced_candidates_are_ambiguous() -> None:
    search, releases, performers = _fixtures()
    first = releases["entities"]["Q100"]
    second = deepcopy(first)
    second["id"] = "Q101"
    second["claims"]["P175"][0]["id"] = STATEMENT.replace("Q100$", "Q101$")
    search["search"].append({"id": "Q101", "label": "Example Record"})
    releases["entities"]["Q101"] = second
    gateway = _gateway(SequenceTransport([search, releases, performers]))
    assert gateway.corroborate_release(title="Example Record", artist="An Example Band") is None


@pytest.mark.parametrize("title", ["Example\0Record", "\udfff", "x" * 501])
def test_invalid_release_title_is_refused_before_network(title: str) -> None:
    transport = SequenceTransport([])
    assert _gateway(transport).corroborate_release(title=title, artist="An Example Band") is None
    assert not transport.requests

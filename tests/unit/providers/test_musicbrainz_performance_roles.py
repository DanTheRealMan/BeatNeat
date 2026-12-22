"""Only complete, fresh artist relationships of the exact recording can name a conductor."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.unit.providers.test_v0779_discogs_release_data import _Cache, _Http

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.providers import musicbrainz_works as works
from beatneat.providers.cache import ProviderCache
from beatneat.providers.http import HttpRequest, ProviderResponseError

_NOW = datetime(2026, 12, 20, tzinfo=UTC)
_RECORDING = "11111111-1111-4111-8111-111111111111"
_WORK = "22222222-2222-4222-8222-222222222222"
_ARTIST = "33333333-3333-4333-8333-333333333333"
_OTHER = "44444444-4444-4444-8444-444444444444"
_SECOND_ARTIST = "55555555-5555-4555-8555-555555555555"
_KEY = ("musicbrainz", f"recording-work-credits:v1:{_RECORDING}")
_CONDUCTOR = "234670ce-5f22-4fd0-921b-ef1662695c5d"
_CHORUS = "45115945-597e-4cb9-852f-4e6ba583fcc8"


def _conductor(**overrides: Any) -> dict[str, Any]:
    return {
        "type": "conductor",
        "type-id": _CONDUCTOR,
        "target-type": "artist",
        "direction": "backward",
        "attributes": [],
        "artist": {"id": _ARTIST, "name": "Mira Dahl", "type": "Person"},
        "target-credit": "",
        **overrides,
    }


def _work(*attributes: str) -> dict[str, Any]:
    return {
        "type": "performance",
        "type-id": "a3005666-a872-32c3-ad06-98af558e99b0",
        "target-type": "work",
        "direction": "forward",
        "attributes": list(attributes),
        "work": {
            "id": _WORK,
            "title": "River Song",
            "relations": [
                {"type": "composer", "target-type": "artist", "artist": {"name": "A. North"}}
            ],
        },
    }


class _Recording(_Http):
    def request_json(self, request: HttpRequest) -> dict[str, Any]:
        self.requests.append(request)
        return dict(self.answers["recording"])


def cache_performance(
    cache: ProviderCache,
    recording_id: str,
    *,
    now: datetime,
    name: str = "Mira Dahl",
    artist_id: str = _ARTIST,
    credited_name: str = "",
    relations: list[Any] | None = None,
) -> None:
    """Seed a fresh recording through the normal gateway for provider and Apply tests."""

    if relations is None:
        artist = {"id": artist_id, "name": name, "type": "Person"}
        relations = [_work(), _conductor(artist=artist, **{"target-credit": credited_name})]
    http = _Recording({"recording": {"id": recording_id, "relations": relations}})
    gateway = works.MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: now,
    )
    assert gateway.work_credits(recording_id, fetch=True) is not None
    assert len(http.requests) == 1


def test_one_lookup_saves_both_slices_and_preserves_other_performance_roles() -> None:
    cache = _Cache()
    player = _conductor(
        type="instrument",
        artist={"id": _OTHER, "name": "Julio Aire"},
        attributes=["solo", "violin"],
        **{"type-id": "59054b12-01ac-43ee-a618-285fd397e461"},
    )
    payload = {
        "id": _RECORDING,
        "relations": [_work(), _conductor(**{"target-credit": "M. Dahl"}), player],
    }
    http = _Recording({"recording": payload})
    gateway = works.MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    assert gateway.work_credits(_RECORDING) is None
    assert http.requests == []
    fetched = gateway.work_credits(_RECORDING, fetch=True)
    assert fetched is not None and fetched.classical_movement is None
    assert fetched.composers == ("A. North",)
    assert fetched.performers == ("Mira Dahl", "Julio Aire")
    assert gateway.work_credits(_RECORDING, fetch=True) == replace(fetched, from_cache=True)
    assert len(http.requests) == 1
    assert parse_qs(urlsplit(http.requests[0].url).query)["inc"] == [
        "work-rels+work-level-rels+artist-rels"
    ]
    assert list(cache.entries) == [_KEY]
    evidence = cache.entries[_KEY].payload["performance_roles_v1"]
    assert evidence["recording_id"] == _RECORDING
    assert evidence["relations"][2] == {
        **player,
        "artist": {**player["artist"], "type": None},
    }
    found = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert (found.status, found.name, found.artist_id) == ("ready", "Mira Dahl", _ARTIST)
    assert found.credited_name == "M. Dahl"
    assert found.has_work
    assert len(found.evidence_digest) == 64
    assert works.cached_conductor(cache, _RECORDING, now=_NOW + timedelta(days=2)) == found


def test_two_recordings_of_one_work_keep_distinct_names_and_ids_after_restart(
    tmp_path: Path,
) -> None:
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with sessions.begin() as session:
        cache = ProviderCacheRepository(session)
        cache_performance(cache, _RECORDING, now=_NOW)
        cache_performance(cache, _OTHER, now=_NOW, name="Éva / Sol; Díaz", artist_id=_SECOND_ARTIST)
    with sessions() as session:
        cache = ProviderCacheRepository(session)
        first = works.cached_conductor(cache, _RECORDING, now=_NOW)
        second = works.cached_conductor(cache, _OTHER, now=_NOW)
        assert first.status == second.status == "ready"
        assert (first.name, first.artist_id) == ("Mira Dahl", _ARTIST)
        assert (second.name, second.artist_id) == ("Éva / Sol; Díaz", _SECOND_ARTIST)
        assert first.credited_name is second.credited_name is None
        assert first.evidence_digest != second.evidence_digest


def test_a_dated_recording_credit_stands_without_a_linked_work() -> None:
    cache = _Cache()
    conductor = _conductor(begin="2018-09-25", end="2018-09-26")
    cache_performance(cache, _RECORDING, now=_NOW, relations=[conductor])
    result = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert result.status == "ready"
    assert not result.has_work
    assert result.name == "Mira Dahl"
    saved = cache.entries[_KEY].payload["performance_roles_v1"]["relations"][0]
    assert (saved["begin"], saved["end"]) == ("2018-09-25", "2018-09-26")


def test_the_old_performer_name_limit_does_not_hide_a_second_conductor() -> None:
    cache = _Cache()
    roles = [
        _conductor(type=role, **{"type-id": identifier})
        for role, identifier in (
            ("performing orchestra", "3b6616c5-88ba-4341-b4ee-81ce1e6d7ebb"),
            ("vocal", "0fdbe3c6-7700-4a31-ae54-b53f06ae1cfa"),
            ("performer", "628a9658-f54c-4142-b0c0-95f031b544da"),
            ("chorus master", _CHORUS),
        )
    ]
    relations = [_work(), _conductor(), *(roles * 31), _conductor()]
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    payload = cache.entries[_KEY].payload
    assert payload["performers"] == ["Mira Dahl"]
    assert payload["performance_roles_v1"]["relations"][1:] == relations[1:]
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "conflict"


@pytest.mark.parametrize(
    "relations",
    [
        [],
        [_work()],
        [_work(), _conductor(type="chorus master", **{"type-id": _CHORUS})],
        [
            _work(),
            _conductor(type="concertmaster", **{"type-id": "ffeaa74f-8295-45ee-a2f2-7c0cc1f73b1e"}),
        ],
    ],
)
def test_researched_without_a_conductor_never_guesses_from_names(relations) -> None:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    result = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert result.status == "unknown"
    assert result.name is result.credited_name is result.artist_id is None
    assert result.evidence_digest


@pytest.mark.parametrize(
    "relations",
    [
        [_work(), _conductor(), _conductor()],
        [_work(), _conductor(), _conductor(artist={"name": "Mira Dahl", "id": _OTHER})],
        [_work(), _conductor(attributes=["additional"])],
        [_work(), _conductor(attributes=["assistant"])],
        [_work(), _conductor(begin="00:10", end="00:45")],
        [{**_work(), "end": "2018-09"}, _conductor(begin="2018-10")],
        [{**_work(), "begin": "2018-09"}, _conductor(end="2017")],
        [
            {**_work(), "begin": "2018-09-25", "end": "2018-09-26"},
            _conductor(begin="2018-09-26", end="2018-09-26"),
        ],
        [_work("partial"), _conductor()],
        [_work("medley"), _conductor()],
        [_work(), _work(), _conductor()],
    ],
)
def test_ambiguous_relationships_never_select_a_first_or_primary_name(relations) -> None:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    result = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert result.status == "conflict"
    assert result.name is result.credited_name is result.artist_id is None
    assert result.evidence_digest


@pytest.mark.parametrize(
    "relations", [[_work(), _conductor(), _conductor()], [_work(), _work(), _conductor()]]
)
def test_duplicate_links_do_not_claim_a_second_artist_or_work(relations):
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    result = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert result.status == "conflict"
    assert result.conflict == (
        "duplicate_conductor" if relations[1]["type"] == "conductor" else None
    )


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        {},
        _conductor(direction="forward"),
        _conductor(type="Conductor"),
        _conductor(type="producer"),
        _conductor(**{"type-id": _CHORUS}),
        _conductor(**{"target-type": "work"}),
        _conductor(**{"target-credit": "A\nB"}),
        _conductor(artist={"id": _ARTIST}),
        _conductor(artist={"name": "A"}),
        _conductor(artist={"id": "00000000-0000-0000-0000-000000000000", "name": "A"}),
        _conductor(artist={"id": _OTHER, "name": "A" * 301}),
        _conductor(artist={"id": _OTHER, "name": "A\x00"}),
        _conductor(artist={"id": _OTHER, "name": " A"}),
        _conductor(artist={"id": _OTHER, "name": "A", "type": 1}),
        _conductor(attributes=None),
        _conductor(**{"attribute-ids": {"assistant": _OTHER}}),
        _conductor(**{"attribute-values": {"guest": "yes"}}),
        _conductor(begin=[]),
        _conductor(end=2),
        _conductor(attributes=[False]),
        _conductor(attributes=["partial"] * 33),
        {**_work(), "work": {"id": "bad"}},
        {**_work(), "attributes": "partial"},
    ],
)
def test_invalid_relationship_anywhere_discards_only_role_evidence(invalid) -> None:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=[_work(), _conductor(), invalid])
    assert cache.entries[_KEY].payload["composers"] == ["A. North"]
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"


def test_missing_expired_v1_only_or_misdirected_evidence_never_requests_a_refresh() -> None:
    cache = _Cache()
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"
    cache_performance(cache, _RECORDING, now=_NOW)
    record = cache.entries[_KEY]
    for now in (_NOW - timedelta(seconds=1), record.expires_at):
        assert works.cached_conductor(cache, _RECORDING, now=now).status == "needs_research"
    assert works.cached_conductor(cache, "bad-id", now=_NOW).status == "needs_research"
    cache.entries[_KEY] = replace(record, expires_at=None)
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"
    other_key = _KEY[1].replace(_RECORDING, _OTHER)
    cache.entries[(_KEY[0], other_key)] = replace(record, key=other_key)
    assert works.cached_conductor(cache, _OTHER, now=_NOW).status == "needs_research"

    cache.entries[_KEY] = replace(record, payload={"performers": ["Mira Dahl"]})
    http = _Recording({})
    gateway = works.MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    assert gateway.work_credits(_RECORDING, fetch=True).performers == ("Mira Dahl",)
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"
    assert not http.requests


@pytest.mark.parametrize(
    "updates",
    [
        {"relations": [_conductor()] * 129},
        {"relation-count": 3},
        {"relation-offset": 1},
        {"relations-count": 3},
        {"relations-offset": 1},
        {"relations": None},
    ],
)
def test_incomplete_or_overlong_answer_cannot_hide_another_conductor(updates) -> None:
    cache = _Cache()
    payload = {"id": _RECORDING, "relations": [_work(), _conductor()], **updates}
    gateway = works.MusicBrainzWorkCreditsGateway(
        http_client=_Recording({"recording": payload}),  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    assert gateway.work_credits(_RECORDING, fetch=True) is not None
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"


def test_wrong_recording_response_is_still_rejected_before_any_cache_write() -> None:
    cache = _Cache()
    gateway = works.MusicBrainzWorkCreditsGateway(
        http_client=_Recording({"recording": {"id": _OTHER, "relations": [_work(), _conductor()]}}),  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    with pytest.raises(ProviderResponseError, match="identity"):
        gateway.work_credits(_RECORDING, fetch=True)
    assert not cache.entries


def test_truncated_or_modified_cached_evidence_does_not_silently_become_ready() -> None:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=[_work(), _conductor(), _conductor()])
    record = cache.entries[_KEY]
    evidence = record.payload["performance_roles_v1"]
    evidence["relations"].pop()
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"
    evidence["relations"][1]["artist"]["name"] = "Another"
    assert works.cached_conductor(cache, _RECORDING, now=_NOW).status == "needs_research"


def test_even_a_valid_name_is_unusable_after_the_cache_deadline_is_changed() -> None:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW)
    record = cache.entries[_KEY]
    cache.entries[_KEY] = replace(record, expires_at=record.expires_at + timedelta(days=3))
    result = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert result.status == "needs_research"
    assert result.name is result.artist_id is result.evidence_digest is None


def test_digest_binds_relationships_and_retrieval_time() -> None:
    def digest(now=_NOW, **keywords):
        cache = _Cache()
        cache_performance(cache, _RECORDING, now=now, **keywords)
        result = works.cached_conductor(cache, _RECORDING, now=now)
        assert result.status == "ready"
        return result.evidence_digest

    baseline = digest()
    assert baseline == digest()
    assert baseline != digest(credited_name="M. Dahl")
    assert baseline != digest(artist_id=_OTHER)
    assert baseline != digest(now=_NOW + timedelta(days=1))

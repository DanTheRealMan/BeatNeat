"""0.7.79 (roadmap 23): Discogs master and release data for the Discogs release proof.

The master payload follows the shape of Discogs' ``/masters/{id}`` answer and the release payload
``/releases/{id}`` (formats with descriptions, labels with catalog numbers, "released", the
tracklist, images). No cached release answer exists in the production cache (the linked gateway
keeps only images), so the release payload is synthetic, shaped like the documented API; the
master tracklist is the one the 0.7.11 cache holds for Patti Page's 1950 master 410932. No
provider is contacted.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.discogs_release import (
    DiscogsReleaseGateway,
    discogs_proof_images,
    duration_ms,
    release_date_text,
)
from beatneat.providers.http import HttpRequest, ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz_works import (
    MusicBrainzWorkCreditsGateway,
    parse_work_credits,
)

_NOW = datetime(2026, 10, 19, 12, tzinfo=UTC)
_IMAGE = "https://i.discogs.com/abc/rs:fit/g:sm/q:90/h:600/w:600/R-410932.jpeg"
_THUMB = "https://i.discogs.com/abc/rs:fit/g:sm/q:40/h:150/w:150/R-410932.jpeg"


class _Cache:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> Any:
        record = self.entries.get((provider, key))
        if record is None or (record.expires_at is not None and now and record.expires_at <= now):
            return None
        return record

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=dict(payload),
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.entries[(provider, key)] = record
        return record


class _Http:
    requests_per_second = 1.0

    def __init__(self, answers: Mapping[str, Mapping[str, object]]) -> None:
        self.answers = answers
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> Mapping[str, object]:
        self.requests.append(request)
        path = request.url.removeprefix("https://api.discogs.com")
        if path not in self.answers:
            raise ProviderHttpError("not found", status=404, retryable=False)
        return self.answers[path]


_MASTER = {
    "id": 410932,
    "main_release": 2093921,
    "title": "The Tennessee Waltz / Long Long Ago",
    "year": 1950,
    "artists": [{"name": "Patti Page", "anv": "", "join": ""}],
    "tracklist": [
        {"position": "A", "type_": "track", "title": "The Tennessee Waltz", "duration": ""},
        {"position": "B", "type_": "track", "title": "Long Long Ago", "duration": ""},
    ],
    "images": [{"type": "primary", "uri": _IMAGE, "uri150": _THUMB, "width": 600, "height": 600}],
}
_RELEASE = {
    "id": 2093921,
    "status": "Accepted",
    "master_id": 410932,
    "title": "The Tennessee Waltz / Long Long Ago",
    "year": 1950,
    "released": "1950-11-00",
    "country": "US",
    "artists": [{"name": "Patti Page", "anv": ""}],
    "formats": [{"name": "Shellac", "qty": "1", "descriptions": ['10"', "78 RPM"]}],
    "labels": [{"name": "Mercury", "catno": "5534"}],
    "tracklist": [
        {"position": "A", "type_": "track", "title": "The Tennessee Waltz", "duration": "3:03"},
        {"position": "B", "type_": "track", "title": "Long Long Ago", "duration": "2:58"},
    ],
    "images": [{"type": "primary", "uri": _IMAGE, "uri150": _THUMB, "width": 600, "height": 600}],
}


def _gateway(
    answers: Mapping[str, Mapping[str, object]] | None = None, *, token: str | None = "t"
) -> tuple[DiscogsReleaseGateway, _Http, _Cache]:
    http = _Http(answers or {"/masters/410932": _MASTER, "/releases/2093921": _RELEASE})
    cache = _Cache()
    gateway = DiscogsReleaseGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
        token=token,
    )
    return gateway, http, cache


def test_a_release_gives_its_formats_label_catalog_number_date_and_sides() -> None:
    gateway, http, _cache = _gateway()

    release = gateway.release(2093921)

    assert release is not None
    assert (release.title, release.year, release.released, release.country) == (
        "The Tennessee Waltz / Long Long Ago",
        1950,
        "1950-11",
        "US",
    )
    assert [(f.name, f.descriptions) for f in release.formats] == [("Shellac", ('10"', "78 RPM"))]
    assert {"shellac", "78 rpm", '10"'} <= release.format_markers
    assert [(label.name, label.catalog_number) for label in release.labels] == [("Mercury", "5534")]
    assert [(t.position, t.title, t.duration_ms) for t in release.tracklist] == [
        ("A", "The Tennessee Waltz", 183000),
        ("B", "Long Long Ago", 178000),
    ]
    assert release.source_url == "https://www.discogs.com/release/2093921"
    # The token is only a request header; it is never cached.
    assert http.requests[0].headers["Authorization"] == "Discogs token=t"


def test_answers_are_cached_for_a_year_and_read_without_a_request() -> None:
    gateway, http, cache = _gateway()
    gateway.master(410932)
    gateway.release(2093921)
    assert len(http.requests) == 2

    master = gateway.master(410932, fetch=False)
    release = gateway.release(2093921, fetch=False)

    assert len(http.requests) == 2
    assert master is not None and master.from_cache and master.main_release_id == 2093921
    assert release is not None and release.from_cache and release.labels[0].catalog_number == "5534"
    record = cache.entries[("discogs", "release-facts:v1:2093921")]
    assert record.expires_at == _NOW + timedelta(days=365)
    assert "token" not in repr(record.payload).casefold()


def test_without_a_fetch_a_cached_0711_tracklist_answers_the_master() -> None:
    gateway, http, cache = _gateway()
    cache.upsert(
        provider="discogs",
        key="master-tracklist:v1:410932",
        payload={"tracks": [["A", "The Tennessee Waltz", None], ["B", "Long Long Ago", None]]},
    )

    master = gateway.master(410932, fetch=False)

    assert http.requests == []
    assert master is not None and not master.complete
    assert [t.title for t in master.tracklist] == ["The Tennessee Waltz", "Long Long Ago"]
    assert master.main_release_id is None
    assert gateway.release(2093921, fetch=False) is None


def test_the_gateway_keeps_discogs_rate_limit() -> None:
    http = _Http({})
    http.requests_per_second = 2.0
    with pytest.raises(ValueError, match="one request per second"):
        DiscogsReleaseGateway(http_client=http, cache=_Cache(), now=lambda: _NOW)  # type: ignore[arg-type]


def test_exact_release_requires_a_token_even_when_ordinary_release_data_is_cached() -> None:
    gateway, http, _cache = _gateway(token=None)
    assert gateway.release(2093921) is not None
    assert gateway.release(2093921, require_source_edition_tracklist=True) is None
    assert len(http.requests) == 1
    assert "Authorization" not in http.requests[0].headers


def test_exact_release_refreshes_a_legacy_cached_tracklist_once() -> None:
    gateway, http, cache = _gateway(token="test-key")
    cache.upsert(
        provider="discogs",
        key="release-facts:v1:2093921",
        payload={"title": "Sample Release", "tracklist": [["1", "Sample Track", 123_000]]},
    )
    release = gateway.release(2093921, require_source_edition_tracklist=True)
    assert release is not None and release.source_edition_tracklist_verified
    assert http.requests[0].url == "https://api.discogs.com/releases/2093921"
    assert http.requests[0].headers["Authorization"] == "Discogs token=test-key"
    repeat = gateway.release(2093921, require_source_edition_tracklist=True)
    assert repeat is not None and repeat.from_cache and len(http.requests) == 1


@pytest.mark.parametrize(
    "track",
    [
        {"type_": "track", "position": "A", "title": "Duplicate position", "duration": "3:00"},
        {"type_": "track", "position": "C", "title": "Invalid duration", "duration": "3:99"},
        {
            "type_": "track",
            "position": "C",
            "title": "Different artist",
            "duration": "3:00",
            "artists": [{"name": "Another Artist"}],
        },
        {"type_": "index", "position": "C", "title": "Unresolved subtracks", "sub_tracks": []},
    ],
)
def test_exact_release_withholds_incomplete_or_ambiguous_tracklists(
    track: dict[str, object],
) -> None:
    answer = {**_RELEASE, "tracklist": [*_RELEASE["tracklist"], track]}
    gateway, http, _cache = _gateway({"/releases/2093921": answer})
    assert gateway.release(2093921, require_source_edition_tracklist=True) is None
    assert gateway.release(2093921, require_source_edition_tracklist=True) is None
    assert len(http.requests) == 1


def test_release_dates_and_durations_read_as_tags() -> None:
    assert release_date_text("1954-10-00") == "1954-10"
    assert release_date_text("1954-00-00") == "1954"
    assert release_date_text("1954-10-23") == "1954-10-23"
    assert release_date_text("Unknown") is None
    assert duration_ms("2:58") == 178000
    assert duration_ms("") is None


def test_a_proposals_cover_is_its_release_or_masters_primary_image() -> None:
    gateway, _http, _cache = _gateway()

    release_images = discogs_proof_images(gateway, "discogs-release-2093921")
    master_images = discogs_proof_images(gateway, "discogs-master-410932")

    assert [(image.image_id, image.provider_key, image.front) for image in release_images] == [
        (209392100, "discogs", True)
    ]
    assert master_images[0].image_id == 41093299
    assert master_images[0].provider_url == "https://www.discogs.com/master/410932"
    assert discogs_proof_images(gateway, "discogs-release-1") == ()
    assert discogs_proof_images(gateway, "itunes-collection-1") == ()


@pytest.mark.parametrize("release_id", ["discogs-release-2093921", "discogs-master-410932"])
def test_discovery_asks_a_discogs_proposals_own_images_never_the_archive(release_id: str) -> None:
    """The desktop and the processing lane pass a candidate's release ID as it is: a Discogs
    proof proposal's is no MusicBrainz release, so it never reaches the Cover Art Archive."""

    from pathlib import Path

    from beatneat.application.artwork_service import ArtworkDiscoveryService

    class Archive:
        provider_name = "Cover Art Archive"

        def __getattr__(self, name: str) -> Any:
            def refuse(*args: object, **_kwargs: object) -> Any:
                assert not any(str(value).startswith("discogs-") for value in args), (name, args)
                raise ProviderHttpError("offline")

            return refuse

    gateway, _http, _cache = _gateway()
    asked: list[str] = []

    def images(release: str, is_cancelled: Any = None) -> Any:
        asked.append(release)
        return discogs_proof_images(gateway, release, is_cancelled)

    service = ArtworkDiscoveryService(Archive(), None, discogs_proof_images=images)
    discovery = service.discover(
        release_id,
        artist="Patti Page",
        album="Tennessee Waltz / Long, Long Ago",
        title="Tennessee Waltz",
        context_id="review-1",
        source_path=Path("Fixture.mp3"),
        alternate_release_ids=(release_id,),
        load_previews=False,
    )

    assert asked == [release_id]
    assert discovery.release is None
    assert [candidate.image.provider_key for candidate in discovery.candidates][:1] == ["discogs"]


# ---- MusicBrainz work relationships (roadmap 24) -------------------------------------------------

_WORK_PAYLOAD = {
    "id": "8f0a2e43-0c2b-4ee2-9df3-6a5d5f7a3c10",
    "relations": [
        {
            "type": "performance",
            "target-type": "work",
            "work": {
                "title": "Topsy",
                "relations": [
                    {
                        "type": "composer",
                        "target-type": "artist",
                        "artist": {"name": "Edgar Battle"},
                    },
                    {
                        "type": "composer",
                        "target-type": "artist",
                        "artist": {"name": "Eddie Durham"},
                    },
                ],
            },
        },
        {"type": "instrument", "target-type": "artist", "artist": {"name": "Ray Brown"}},
        {"type": "conductor", "target-type": "artist", "artist": {"name": "André Previn"}},
    ],
}


def test_work_relationships_name_composers_and_performers() -> None:
    credits = parse_work_credits("8f0a2e43-0c2b-4ee2-9df3-6a5d5f7a3c10", _WORK_PAYLOAD, _NOW)

    assert credits.works == ("Topsy",)
    assert credits.composers == ("Edgar Battle", "Eddie Durham")
    assert credits.performers == ("Ray Brown", "André Previn")


def test_work_relationships_are_read_from_the_cache_unless_fetching_is_allowed() -> None:
    class _MusicBrainz(_Http):
        def request_json(self, request: HttpRequest) -> Mapping[str, object]:
            self.requests.append(request)
            return _WORK_PAYLOAD

    http = _MusicBrainz({})
    cache = _Cache()
    gateway = MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
    )
    recording = "8f0a2e43-0c2b-4ee2-9df3-6a5d5f7a3c10"

    assert gateway.work_credits(recording) is None
    assert http.requests == []
    fetched = gateway.work_credits(recording, fetch=True)
    assert fetched is not None and fetched.composers == ("Edgar Battle", "Eddie Durham")
    assert "work-rels" in http.requests[0].url
    cached = gateway.work_credits(recording)
    assert cached is not None and cached.from_cache and len(http.requests) == 1


def test_work_relationships_go_to_the_musicbrainz_mirror() -> None:
    """0.7.78's mirror: the work-relationship lookups use the mirror's web service, may exceed one
    request per second only there, and share the cache with musicbrainz.org's answers."""

    class _Mirror(_Http):
        requests_per_second = 10.0

        def request_json(self, request: HttpRequest) -> Mapping[str, object]:
            self.requests.append(request)
            return _WORK_PAYLOAD

    http = _Mirror({})
    gateway = MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=_Cache(),
        now=lambda: _NOW,
        base_url="http://localhost:5000/ws/2/",
    )
    recording = "8f0a2e43-0c2b-4ee2-9df3-6a5d5f7a3c10"
    assert gateway.work_credits(recording, fetch=True) is not None
    assert http.requests[0].url.startswith(f"http://localhost:5000/ws/2/recording/{recording}?")
    with pytest.raises(ValueError, match="one request per second"):
        MusicBrainzWorkCreditsGateway(
            http_client=http,  # type: ignore[arg-type]
            cache=_Cache(),
            now=lambda: _NOW,
        )
    with pytest.raises(ValueError, match="/ws/2"):
        MusicBrainzWorkCreditsGateway(
            http_client=http,  # type: ignore[arg-type]
            cache=_Cache(),
            now=lambda: _NOW,
            base_url="http://localhost:5000/",
        )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"genres": ["Electronic"]}, ()),
        (
            {"styles": ["Synth-pop", "Experimental", "synth-pop"], "genres": ["Electronic"]},
            ("Synth-pop", "Experimental"),
        ),
        ({"styles": ["Fictional Unmapped Style"]}, ("Fictional Unmapped Style",)),
        ({"styles": "Synth-pop"}, ()),
        (
            {"styles": [None, 2, " Invention ", "a\x00b", "a\nb", "x" * 121]},
            ("Invention",),
        ),
        ({"styles": [f"Style {index}" for index in range(33)]}, ()),
    ],
    ids=("absent", "multiple", "unmapped", "not a list", "invalid entries", "too many"),
)
def test_fresh_release_parses_styles_without_caching_them(
    fields: dict[str, object], expected: tuple[str, ...]
) -> None:
    release_id = 501
    answer = {"id": release_id, "title": "Sample Release", **fields}
    gateway, http, cache = _gateway({f"/releases/{release_id}": answer}, token=None)

    release = gateway.release(release_id)

    assert release is not None and release.styles == expected
    assert f"https://www.discogs.com/release/{release_id}" == release.source_url
    assert "styles" not in cache.entries[("discogs", f"release-facts:v1:{release_id}")].payload

    cached = gateway.release(release_id, fetch=False)

    assert cached is not None and cached.from_cache and cached.styles == ()
    assert len(http.requests) == 1


def test_release_with_styles_bypasses_existing_release_facts_and_keeps_them_intact() -> None:
    fresh = {**_RELEASE, "title": "Fresh Edition", "styles": ["Synth-pop", "Experimental"]}
    gateway, http, cache = _gateway({"/releases/2093921": fresh})
    key = "release-facts:v1:2093921"
    cached = cache.upsert(
        provider="discogs",
        key=key,
        payload={"title": "Saved Edition", "source_edition_tracklist": True},
    )

    release = gateway.release_with_styles(2093921)

    assert release is not None and release.source_edition_tracklist_verified
    assert not release.from_cache
    assert release.title == "Fresh Edition"
    assert release.styles == ("Synth-pop", "Experimental")
    assert cache.entries == {("discogs", key): cached}
    assert cache.entries[("discogs", key)] is cached
    assert len(http.requests) == 1
    assert http.requests[0].url == "https://api.discogs.com/releases/2093921"

    ordinary = gateway.release(2093921, fetch=False)
    assert ordinary is not None and ordinary.title == "Saved Edition"
    assert ordinary.from_cache and ordinary.styles == ()
    assert len(http.requests) == 1


def test_release_with_styles_can_fetch_without_creating_cache_facts() -> None:
    gateway, http, cache = _gateway()

    assert gateway.release_with_styles(2093921) is not None
    assert cache.entries == {}
    assert len(http.requests) == 1


def test_release_with_styles_observes_exact_edition_access_and_precancellation() -> None:
    gateway, http, cache = _gateway()
    assert gateway.release_with_styles(2093921, is_cancelled=lambda: True) is None
    assert not http.requests and not cache.entries

    anonymous, http, cache = _gateway(token=None)
    assert anonymous.release_with_styles(2093921) is None
    assert not http.requests and not cache.entries


def test_release_with_styles_discards_an_answer_cancelled_during_transport() -> None:
    release_id = 2093921
    cancelled = False

    def is_cancelled() -> bool:
        return cancelled

    class _CancellingHttp(_Http):
        def request_json(self, request: HttpRequest) -> Mapping[str, object]:
            nonlocal cancelled
            assert request.is_cancelled is is_cancelled
            cancelled = True
            return super().request_json(request)

    http = _CancellingHttp({f"/releases/{release_id}": {**_RELEASE, "styles": ["Synth-pop"]}})
    cache = _Cache()
    gateway = DiscogsReleaseGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=cache,
        now=lambda: _NOW,
        token="t",
    )

    assert gateway.release_with_styles(release_id, is_cancelled=is_cancelled) is None
    assert len(http.requests) == 1
    assert not cache.entries


def test_release_with_styles_requires_matching_release_identity() -> None:
    gateway, http, cache = _gateway({"/releases/2093921": {**_RELEASE, "id": 392}})
    with pytest.raises(ProviderResponseError, match="release response identity"):
        gateway.release_with_styles(2093921)
    assert len(http.requests) == 1
    assert not cache.entries


def test_release_with_styles_requires_verified_source_edition_tracklist() -> None:
    gateway, http, cache = _gateway(
        {"/releases/2093921": {**_RELEASE, "tracklist": [], "styles": ["Synth-pop"]}}
    )
    assert gateway.release_with_styles(2093921) is None
    assert len(http.requests) == 1
    assert not cache.entries

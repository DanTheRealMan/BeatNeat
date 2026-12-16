"""0.8.x (unreleased), part F: F5 (a fingerprint-confirmed edit takes its parent album) and F7
(the local MusicBrainz mirror's busy answers and big browses).

F5. Research held video edits whose album length differed from the file by the
video's intro or outro, although AcoustID (0.91-0.998) and two catalogs agreed on the song: a
reviewer approved them by hand (Aztec Camera "Oblivious" on High Land, Hard Rain).

F7. The mirror's Solr search answered 503 after its time limit while its caches were cold; the
app counted each as an outage, opened the cooldown four times and sent the lookups to
musicbrainz.org. A release browse with recordings took 191 s.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.application.deep_research_service import identification_fixes_may_change
from beatneat.application.fingerprint_edit_album import (
    FINGERPRINT_EDIT_MARKER,
    edit_explains_length,
    with_fingerprint_edit_parent_album,
)
from beatneat.application.release_policy import (
    EDIT_IDENTITY_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    AlbumChoicePolicy,
)
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.http import (
    CircuitBreakerPolicy,
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderCircuitBreaker,
    ProviderHttpError,
    RateLimiter,
    UrllibTransport,
)
from beatneat.providers.musicbrainz import MusicBrainzGateway, MusicBrainzRecording
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
_EDIT_ID = "aaaaaaaa-0000-4000-8000-000000000001"
_HOLD = "original-album reference duration differs: exact version unverified"


# ---- F5 --------------------------------------------------------------------------------------


def _inventory(seconds: float = 213.0) -> Any:
    return SimpleNamespace(
        id=1,
        path=Path("M:/Music/Unfiled/Aztec Camera - Oblivious (Official Video) (REMASTERED).mp3"),
        title=None,
        artist=None,
        duration_seconds=seconds,
        fingerprint_duration_seconds=seconds,
        header_duration_seconds=None,
    )


def _edit(seconds: float = 213.0) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        recording_id=_EDIT_ID,
        title="Oblivious",
        artist_credit="Aztec Camera",
        duration_ms=int(seconds * 1000),
        releases=(),
        retrieved_at=_NOW,
        from_cache=False,
    )


def _catalog(provider: str, *, duration_ms: int | None = 193_000) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id=f"{provider}-song",
        title="Oblivious",
        artist="Aztec Camera",
        album_entity_id=f"{provider}-album",
        album="High Land, Hard Rain",
        musicbrainz_release_group_id=None,
        retrieved_at=_NOW,
        from_cache=False,
        release_date="1983-04-19",
        provider_key=provider.casefold(),
        provider_name=provider,
        duration_ms=duration_ms,
    )


def _proposal(
    summary: str = f"Deep Research ...; {_HOLD}. Human review remains required.",
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=_EDIT_ID,
        provider_release_id=None,
        title="Oblivious",
        artist="Aztec Camera",
        album="High Land, Hard Rain",
        release_group_id=None,
        release_date="1983-04-19",
        original_release_date="1983-04-19",
        edition=None,
        source_url=None,
        confidence_score=0.62,
        recording_confidence_score=0.62,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
    )


def _compilation_proposal() -> CandidateProposal:
    return replace(
        _proposal("Deep Research compilation copy. Human review remains required."),
        album="The Best of Aztec Camera",
        confidence_score=0.7,
        recording_confidence_score=0.7,
    )


def test_an_edit_explains_a_video_intro_or_a_single_edit() -> None:
    assert edit_explains_length(213.0, 193.0)  # a 20 s video intro
    assert edit_explains_length(218.0, 261.0)  # a single's shorter version
    assert not edit_explains_length(500.0, 193.0)  # another performance
    assert not edit_explains_length(80.0, 261.0)  # a fragment
    assert not edit_explains_length(0.0, 193.0)


def test_a_fingerprint_confirmed_edit_takes_its_parent_album() -> None:
    proposals = (_compilation_proposal(), _proposal())
    result, note = with_fingerprint_edit_parent_album(
        inventory=_inventory(),
        proposals=proposals,
        recordings=[_edit()],
        album_matches=[_catalog("Apple Music"), _catalog("Discogs")],
        leads=[(_EDIT_ID, 0.98)],
    )
    lead = result[0]
    assert lead.album == "High Land, Hard Rain"
    assert note is not None and "High Land, Hard Rain" in note
    assert _HOLD not in lead.query_summary
    assert FINGERPRINT_EDIT_MARKER in lead.query_summary
    assert EDIT_IDENTITY_MARKER in lead.query_summary
    # The marker names the fingerprint lead, so Full Auto counts it as fingerprint-confirmed.
    assert FINGERPRINT_LEAD_SOURCE in lead.query_summary
    assert lead.recording_confidence_score == pytest.approx(0.98)
    evidence = lead.evidence[-1]
    assert evidence.kind == "fingerprint_edit_parent_album" and evidence.supports
    assert "Apple Music and Discogs" in evidence.summary
    assert "193 s" in evidence.summary and "213 s" in evidence.summary


@pytest.mark.parametrize(
    ("matches", "leads", "seconds"),
    [
        # One catalog is not two.
        ([("Apple Music", 193_000)], [(_EDIT_ID, 0.98)], 213.0),
        # A weak fingerprint match names no recording.
        ([("Apple Music", 193_000), ("Discogs", 193_000)], [(_EDIT_ID, 0.6)], 213.0),
        # The album track is far shorter than any edit of it: another performance.
        ([("Apple Music", 120_000), ("Discogs", 120_000)], [(_EDIT_ID, 0.98)], 400.0),
    ],
)
def test_it_holds_without_the_evidence(
    matches: list[tuple[str, int]], leads: list[tuple[str, float]], seconds: float
) -> None:
    proposals = (_proposal(),)
    result, note = with_fingerprint_edit_parent_album(
        inventory=_inventory(seconds),
        proposals=proposals,
        recordings=[_edit(seconds)],
        album_matches=[_catalog(name, duration_ms=ms) for name, ms in matches],
        leads=leads,
    )
    assert note is None
    assert result == proposals


def test_the_setting_keeps_the_hold() -> None:
    proposals = (_proposal(),)
    result, note = with_fingerprint_edit_parent_album(
        inventory=_inventory(),
        proposals=proposals,
        recordings=[_edit()],
        album_matches=[_catalog("Apple Music"), _catalog("Discogs")],
        leads=[(_EDIT_ID, 0.98)],
        enabled=False,
    )
    assert (result, note) == (proposals, None)
    assert AlbumChoicePolicy().fingerprint_edit == "parent_album"
    assert UserSettings().album_choice_fingerprint_edit == "parent_album"
    # A changed value changes the research stamp, so unsettled research runs again.
    assert AlbumChoicePolicy(fingerprint_edit="review").research_stamp() != ""


def test_settled_research_of_labelled_names_and_held_edits_runs_again() -> None:
    labelled = SimpleNamespace(
        path=Path("M:/Music/Unfiled/Train - Drive By (Official Music Video).mp3")
    )
    plain = SimpleNamespace(path=Path("M:/Music/Train - Drive By.mp3"))
    assert identification_fixes_may_change((), labelled)
    assert not identification_fixes_may_change((), plain)
    held = SimpleNamespace(
        provider="musicbrainz-deep-research",
        query_summary=f"...; {_HOLD}.",
        status="proposed",
        confidence_score=0.6,
        recording_confidence_score=0.6,
        rank=1,
    )
    assert identification_fixes_may_change((held,), plain)


# ---- F7 --------------------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class _Sequence:
    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 200
        return HttpResponse(
            status=status,
            headers={},
            body=b'{"recordings": []}' if status == 200 else b"",
            final_url=request.url,
        )


def _request() -> HttpRequest:
    return HttpRequest(
        method="GET",
        url="http://127.0.0.1:5000/ws/2/recording?query=x&fmt=json",
        headers={},
        body=None,
        timeout=20,
    )


def _client(transport: Any, clock: _Clock, breaker: ProviderCircuitBreaker, retries: int) -> Any:
    from beatneat.providers.http import LocalMirrorOrigin, RetryPolicy

    mirror = LocalMirrorOrigin.from_url("http://127.0.0.1:5000")
    return JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        retry_policy=RetryPolicy(max_attempts=1),
        clock=clock,
        circuit_breaker=breaker,
        mirror=mirror,
        busy_retries=retries,
        busy_retry_seconds=2.0,
    )


def test_a_busy_mirror_is_asked_again_before_the_cooldown_opens() -> None:
    clock = _Clock()
    breaker = ProviderCircuitBreaker(
        "MusicBrainz mirror", policy=CircuitBreakerPolicy(failure_threshold=1), clock=clock
    )
    transport = _Sequence(503, 503, 200)
    client = _client(transport, clock, breaker, retries=3)
    assert client.request_json(_request()) == {"recordings": []}
    assert len(transport.requests) == 3
    assert clock.slept == [2.0, 4.0]
    assert breaker.snapshot()["state"] == "closed"
    assert breaker.snapshot()["retryable_failure_count"] == 0
    assert client.busy_statistics() == {"busy_retries": 2, "busy_recovered": 1}


def test_a_mirror_still_busy_after_its_retries_counts_toward_the_cooldown() -> None:
    clock = _Clock()
    breaker = ProviderCircuitBreaker(
        "MusicBrainz mirror", policy=CircuitBreakerPolicy(failure_threshold=1), clock=clock
    )
    transport = _Sequence(503, 503, 503, 503)
    client = _client(transport, clock, breaker, retries=2)
    with pytest.raises(ProviderHttpError) as raised:
        client.request_json(_request())
    assert raised.value.status == 503
    assert len(transport.requests) == 3
    assert breaker.snapshot()["state"] == "open"
    # Without busy retries the first 503 counts at once, as before.
    clock2 = _Clock()
    breaker2 = ProviderCircuitBreaker(
        "MusicBrainz mirror", policy=CircuitBreakerPolicy(failure_threshold=1), clock=clock2
    )
    plain = _client(_Sequence(503), clock2, breaker2, retries=0)
    with pytest.raises(ProviderHttpError):
        plain.request_json(_request())
    assert breaker2.snapshot()["state"] == "open"


class _SlowTransport(UrllibTransport):
    """A response that streams for ever: only the request's own time limit ends it."""

    def _send(self, request: HttpRequest) -> HttpResponse:
        import time

        while True:
            if request.is_cancelled is not None and request.is_cancelled():
                raise ProviderHttpError(
                    "Provider request was cancelled.",
                    status=None,
                    retryable=False,
                    failure_kind="cancelled",
                )
            time.sleep(0.01)


def test_a_browse_past_its_time_limit_is_a_slow_answer_not_an_outage() -> None:
    request = replace(_request(), deadline_seconds=0.2)
    with pytest.raises(ProviderHttpError) as raised:
        _SlowTransport().send(request)
    assert raised.value.failure_kind == "network"
    assert raised.value.retryable is False
    assert "time limit" in str(raised.value)
    # A user's own cancellation stays a cancellation.
    cancelled = replace(_request(), deadline_seconds=30.0, is_cancelled=lambda: True)
    with pytest.raises(ProviderHttpError) as stopped:
        _SlowTransport().send(cancelled)
    assert stopped.value.failure_kind == "cancelled"
    with pytest.raises(ValueError):
        replace(_request(), deadline_seconds=0)


class _Pages:
    def __init__(self) -> None:
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 1.0

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return {"release-count": 0, "releases": []}


class _Cache:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> None:
        return None

    def upsert(self, *, provider: str, key: str, payload: Any, **_kwargs: Any) -> Any:
        self.keys.append(key)
        return SimpleNamespace(payload=payload, retrieved_at=_NOW)


@pytest.mark.parametrize(
    ("base", "size", "key_part"),
    [(None, "25", ":v2:"), ("http://127.0.0.1:5000/ws/2", "10", ":v3-10:")],
)
def test_release_group_browses_are_bounded_by_page_size_and_time(
    base: str | None, size: str, key_part: str
) -> None:
    pages = _Pages()
    cache = _Cache()
    gateway = MusicBrainzGateway(
        http_client=pages,  # type: ignore[arg-type]
        cache=cache,  # type: ignore[arg-type]
        now=lambda: _NOW,
        base_url=base,
        browse_time_limit_seconds=60.0,
    )
    gateway._official_edition_page("3d70b863-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 0, is_cancelled=None)
    sent = pages.requests[0]
    assert parse_qs(urlsplit(sent.url).query)["limit"] == [size]
    assert sent.deadline_seconds == 60.0
    assert key_part in cache.keys[0]
    defaults = UserSettings()
    assert defaults.musicbrainz_mirror_busy_retries == 3
    assert defaults.musicbrainz_browse_time_limit_seconds == 60

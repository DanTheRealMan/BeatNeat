"""Explicit research sends only distinct approved IDs, never files or people."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select
from tests.naming_fixtures import named_library
from tests.unit.application.test_conductor_approval import automatic
from tests.unit.automation.test_classical_review_apply import _preview
from tests.unit.automation.test_conductor_apply import approved as approved
from tests.unit.automation.test_v0930_release_folders import researched
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor, cache_performance

from beatneat.application import provider_runtime
from beatneat.automation.service import AutomationService
from beatneat.db.models import AppSettingModel, ProviderCacheEntryModel
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository
from beatneat.providers.http import ProviderHttpError

OP = "library.conductor_research.run"
ONE = "11111111-1111-4111-8111-111111111111"
TWO = "22222222-2222-4222-8222-222222222222"
THREE = "33333333-3333-4333-8333-333333333333"


class _Http:
    requests_per_second = 1.0

    def __init__(self):
        self.calls = []
        self.bad = None

    def request_json(self, request):
        assert request.method == "GET" and request.body is None
        url = urlsplit(request.url)
        ident = url.path.rpartition("/")[2]
        assert url.path.endswith("/recording/" + ident)
        assert ident in {ONE, TWO}
        self.calls.append(ident)
        if self.bad == ident:
            return {"id": THREE, "relations": []}
        return {"id": ident, "relations": [_conductor()]}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    http = _Http()
    monkeypatch.setattr(provider_runtime, "musicbrainz_http_client", lambda *a, **kw: http)
    with named_library(tmp_path) as library:
        service = library.service
        service.update_settings(
            {
                "online_lookup_enabled": True,
                "musicbrainz_enabled": True,
                "credit_model_work_lookups": "cached_only",
                "fill_missing_conductor": True,
            }
        )
        tracks = []
        for n, recording in enumerate((ONE, ONE, TWO, THREE), 1):
            song = library.song(f"Incoming/{n}.mp3", track=n, title=f"Song {n}")
            researched(library, song, recording=recording, duration=0.7, approve=n != 4)
            with service.session_factory() as session:
                row = InventoryRepository(session).get_by_path(song)
                tracks.append({"inventory_id": row.id, "path": str(song)})
        yield service, tracks, http


def test_count_no_media_then_explicit_refresh_replaces_v1_and_preserves_settings(
    setup, monkeypatch
):
    service, tracks, http = setup
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        cache.upsert(
            provider="musicbrainz",
            key="recording-work-credits:v1:" + ONE,
            payload={"works": [], "composers": [], "performers": []},
            retrieved_at=now,
            expires_at=now + timedelta(days=1),
        )
        cache_performance(cache, TWO, now=now, relations=[])
    original = {Path(t["path"]): Path(t["path"]).read_bytes() for t in tracks}
    real = Path.open

    def forbid_media(path, *args, **kw):
        assert path not in original
        return real(path, *args, **kw)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "open", forbid_media)
        count = service.invoke(OP, {"whole_library": True})
        assert count["approved_recordings"] == 2
        assert count["missing"] == count["cached"] == 1
        assert count["policy"] == "cached_only" and count["confirmation_id"]
        assert "automatic" in count["message"].lower() and not http.calls
        result = service.invoke(
            OP, {"whole_library": True, "confirmation_id": count["confirmation_id"]}
        )
        assert http.calls == [ONE] and result["refreshed"] == 1
        assert service.invoke(OP, {"whole_library": True})["missing"] == 0
        assert service._settings().credit_model_work_lookups == "cached_only"
    assert original == {p: p.read_bytes() for p in original}


@pytest.mark.parametrize(
    "choice",
    [
        {"musicbrainz_enabled": False},
        {"online_lookup_enabled": False},
        {"credit_model_work_lookups": "off"},
    ],
)
def test_disabled_research_never_offers_an_override(setup, choice):
    service, tracks, http = setup
    settings = {"tracks": tracks}
    token = service.invoke(OP, settings)["confirmation_id"]
    service.update_settings(choice)
    count = service.invoke(OP, settings)
    assert not count["confirmation_id"] and count["missing"] == 2
    assert "Settings" in count["message"]
    with pytest.raises(ValueError):
        service.invoke(OP, dict(settings, confirmation_id=token))
    assert not http.calls


def test_scope_ids_and_settings_are_bound_even_for_equal_counts(setup):
    service, tracks, http = setup
    count = service.invoke(OP, {"tracks": tracks[:1]})
    assert count["missing"] == 1
    auth = count["confirmation_id"]
    for scope in (tracks[2:3], [dict(tracks[0], path=tracks[1]["path"])]):
        with pytest.raises(ValueError):
            service.invoke(OP, {"tracks": scope, "confirmation_id": auth})
    service.update_settings({"credit_model_work_lookups": "fetch"})
    with pytest.raises(ValueError):
        service.invoke(OP, {"tracks": tracks[:1], "confirmation_id": auth})
    assert not http.calls


def test_stop_between_recordings_then_count_again_only_asks_for_unanswered_ids(setup):
    service, tracks, http = setup

    class Controls:
        def hooks(self, kind):
            assert kind == "items"
            return {"is_cancelled": lambda: bool(http.calls), "progress": lambda *_: None}

    count = service.invoke(OP, {"tracks": tracks})
    args = {"tracks": tracks, "confirmation_id": count["confirmation_id"]}
    result = service.invoke(OP, args, controls=Controls())
    assert result["cancelled"] and result["refreshed"] == 1
    assert result["message"] == "Refreshed 1 recording. 1 still needs research."
    with pytest.raises(ValueError):
        service.invoke(OP, args)
    assert http.calls == [ONE]
    remaining = service.invoke(OP, {"tracks": tracks})
    assert remaining["missing"] == 1
    result = service.invoke(OP, dict(args, confirmation_id=remaining["confirmation_id"]))
    assert result["refreshed"] == 1 and http.calls == [ONE, TWO]
    assert result["message"] == "Refreshed 1 recording. 0 still need research."


def test_wrong_recording_cannot_satisfy_the_refresh(setup):
    service, tracks, http = setup
    http.bad = ONE
    count = service.invoke(OP, {"tracks": tracks[:1]})
    result = service.invoke(OP, {"tracks": tracks[:1], "confirmation_id": count["confirmation_id"]})
    assert result["failed"] == 1 and result["refreshed"] == 0
    assert service.invoke(OP, {"tracks": tracks[:1]})["missing"] == 1
    assert http.calls == [ONE]


def test_a_damaged_answer_is_missing_and_only_replaced_after_consent(setup):
    service, tracks, http = setup
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        session.add(
            ProviderCacheEntryModel(
                provider="musicbrainz",
                cache_key="recording-work-credits:v1:" + ONE,
                payload="[]",
                retrieved_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
    scope = {"tracks": tracks[:1]}
    count = service.invoke(OP, scope)
    assert count["missing"] == 1 and not http.calls
    result = service.invoke(OP, dict(scope, confirmation_id=count["confirmation_id"]))
    assert result["refreshed"] == 1 and http.calls == [ONE]
    assert service.invoke(OP, scope)["cached"] == 1


def test_only_latest_count_for_the_same_selection_can_authorize_a_lookup(setup):
    service, tracks, http = setup
    selected = {"tracks": tracks[:2]}
    other = {"tracks": tracks[2:3]}
    old = service.invoke(OP, selected)["confirmation_id"]
    reordered = service.invoke(OP, {"tracks": tracks[1::-1]})["confirmation_id"]
    separate = service.invoke(OP, other)["confirmation_id"]
    current = service.invoke(OP, selected)["confirmation_id"]
    assert old != current
    with pytest.raises(ValueError):
        service.invoke(OP, dict(selected, confirmation_id=old))
    with pytest.raises(ValueError):
        service.invoke(OP, {"tracks": tracks[1::-1], "confirmation_id": reordered})
    assert not http.calls
    service.invoke(OP, dict(selected, confirmation_id=current))
    service.invoke(OP, dict(other, confirmation_id=separate))
    assert http.calls == [ONE, TWO]


def test_recount_with_no_consent_retires_the_previous_count(setup):
    service, _, http = setup
    scope = {"whole_library": True}
    old = service.invoke(OP, scope)["confirmation_id"]
    service.update_settings({"musicbrainz_enabled": False})
    assert not service.invoke(OP, scope)["confirmation_id"]
    service.update_settings({"musicbrainz_enabled": True})
    with pytest.raises(ValueError):
        service.invoke(OP, dict(scope, confirmation_id=old))
    assert not http.calls


def test_failed_refresh_consumes_the_confirmation_across_restarts(setup):
    service, tracks, http = setup
    http.bad = ONE
    scope = {"tracks": tracks[:1]}
    token = service.invoke(OP, scope)["confirmation_id"]
    args = dict(scope, confirmation_id=token)
    with closing(AutomationService.open(service.paths)) as second:
        assert second.invoke(OP, args)["failed"] == 1
    with closing(AutomationService.open(service.paths)) as third:
        with pytest.raises(ValueError):
            third.invoke(OP, args)
        new = third.invoke(OP, scope)["confirmation_id"]
        assert new and new != token
        with pytest.raises(ValueError):
            third.invoke(OP, args)
        http.bad = None
        assert third.invoke(OP, dict(scope, confirmation_id=new))["refreshed"] == 1
    assert http.calls == [ONE, ONE]


def test_stopping_before_the_first_lookup_still_requires_a_fresh_count(setup):
    service, _, http = setup

    class StopNow:
        def hooks(self, kind):
            return {"is_cancelled": lambda: True}

    scope = {"whole_library": True}
    args = dict(scope, confirmation_id=service.invoke(OP, scope)["confirmation_id"])
    assert service.invoke(OP, args, controls=StopNow())["cancelled"]
    with pytest.raises(ValueError):
        service.invoke(OP, args)
    assert not http.calls


def test_confirmation_is_spent_before_the_first_provider_call_returns(setup, monkeypatch):
    service, tracks, http = setup
    arrived, finish = Event(), Event()

    def answer(_request):
        http.calls.append(ONE)
        if not arrived.is_set():
            arrived.set()
            assert finish.wait(30)
        raise ProviderHttpError("Unavailable", status=503, retryable=True)

    monkeypatch.setattr(http, "request_json", answer)
    scope = {"tracks": tracks[:1]}
    args = dict(scope, confirmation_id=service.invoke(OP, scope)["confirmation_id"])
    with closing(AutomationService.open(service.paths)) as other, ThreadPoolExecutor(1) as pool:
        first = pool.submit(service.invoke, OP, args)
        try:
            assert arrived.wait(30)
            with pytest.raises(ValueError):
                other.invoke(OP, args)
        finally:
            finish.set()
        assert first.result(timeout=30)["failed"] == 1
    assert http.calls == [ONE]


def test_an_unused_confirmation_expires_after_an_hour_and_keeps_no_paths(setup):
    service, tracks, http = setup
    scope = {"tracks": tracks[:1]}
    token = service.invoke(OP, scope)["confirmation_id"]
    with service.session_factory.begin() as session:
        row = session.scalar(
            select(AppSettingModel).where(AppSettingModel.key.startswith("conductor-count:"))
        )
        assert row and token not in row.value and ONE not in row.value
        assert "Incoming" not in row.value
        row.updated_at = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(ValueError):
        service.invoke(OP, dict(scope, confirmation_id=token))
    assert not http.calls


@pytest.mark.parametrize("status", [404, 410])
def test_missing_recording_does_not_hold_up_unrelated_approved_ids(setup, monkeypatch, status):
    service, tracks, http = setup
    respond = http.request_json

    def removed(request):
        if ONE in request.url:
            http.calls.append(ONE)
            raise ProviderHttpError("Gone", status=status, retryable=False)
        return respond(request)

    monkeypatch.setattr(http, "request_json", removed)
    count = service.invoke(OP, {"tracks": tracks})
    result = service.invoke(OP, {"tracks": tracks, "confirmation_id": count["confirmation_id"]})
    assert result["failed"] == result["remaining"] == 0
    assert result["refreshed"] == result["retired"] == 1
    assert "One recording is no longer at MusicBrainz." in result["message"]
    assert http.calls == [ONE, TWO]
    with closing(AutomationService.open(service.paths)) as second:
        again = second.invoke(OP, {"whole_library": True})
        assert again["missing"] == 0 and again["confirmation_id"] is None
        assert again["retired"] == again["cached"] == 1
        assert "One recording is no longer at MusicBrainz." in again["message"]
        assert second.invoke(OP, {"tracks": tracks[2:]})["retired"] == 0
    assert http.calls == [ONE, TWO]


def test_all_retired_no_replay_and_count_again_after_expiry(setup, monkeypatch):
    service, _, http = setup

    def removed(request):
        http.calls.append(urlsplit(request.url).path.rpartition("/")[2])
        raise ProviderHttpError("Gone", status=404, retryable=False)

    monkeypatch.setattr(http, "request_json", removed)
    scope = {"whole_library": True}
    args = dict(scope, confirmation_id=service.invoke(OP, scope)["confirmation_id"])
    result = service.invoke(OP, args)
    assert result["retired"] == 2 and result["remaining"] == result["failed"] == 0
    assert "2 recordings are no longer at MusicBrainz." in result["message"]
    with pytest.raises(ValueError):
        service.invoke(OP, args)
    assert http.calls == [ONE, TWO]
    assert service.invoke(OP, scope)["confirmation_id"] is None
    with service.session_factory.begin() as session:
        rows = session.scalars(
            select(ProviderCacheEntryModel).where(
                ProviderCacheEntryModel.cache_key.startswith("recording:conductor-retired-v1:")
            )
        ).all()
        assert len(rows) == 2
        assert rows[0].expires_at - rows[0].retrieved_at == timedelta(
            days=service._settings().musicbrainz_fixed_id_cache_days
        )
        rows[0].expires_at = datetime.now(UTC) - timedelta(seconds=1)
        rows[1].payload = '{"recording_id":"wrong","status":404}'
    fresh = service.invoke(OP, scope)
    assert fresh["missing"] == 2 and fresh["retired"] == 0
    assert fresh["confirmation_id"] and fresh["confirmation_id"] != args["confirmation_id"]


@pytest.mark.parametrize(
    "error",
    [
        ProviderHttpError("Busy", status=404, retryable=True),
        ProviderHttpError("Rate limit", status=410, retryable=False, rate_limited=True),
        ProviderHttpError("Refused", status=404, retryable=False, failure_kind="policy"),
        ProviderHttpError("HTTP 404", status=503, retryable=True),
        ProviderHttpError("HTTP 410", status=None, retryable=False),
    ],
)
def test_an_outage_or_retryable_error_does_not_retire_a_recording(setup, monkeypatch, error):
    service, _, http = setup

    def fail(_request):
        http.calls.append(ONE)
        raise error

    monkeypatch.setattr(http, "request_json", fail)
    scope = {"whole_library": True}
    args = dict(scope, confirmation_id=service.invoke(OP, scope)["confirmation_id"])
    result = service.invoke(OP, args)
    assert result["retired"] == 0 and result["failed"] == 1 and result["remaining"] == 2
    assert result["stop_reason"] == "provider_unavailable"
    with pytest.raises(ValueError):
        service.invoke(OP, args)
    assert service.invoke(OP, scope)["missing"] == 2 and http.calls == [ONE]


def test_full_auto_decision_can_be_excluded_even_with_a_saved_answer(tmp_path, monkeypatch):
    seed = automatic(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        all_songs = service.invoke(OP, {"whole_library": True})
        assert all_songs["approved_recordings"] == all_songs["cached"] == 1
        manual = service.invoke(OP, {"whole_library": True, "conductor_only_manual": True})
        assert manual["approved_recordings"] == 0 and not manual["confirmation_id"]


def test_turning_online_lookup_off_stops_before_the_next_id(setup, monkeypatch):
    service, tracks, http = setup
    respond = http.request_json

    def disable_after_first(request):
        service.update_settings({"online_lookup_enabled": False})
        return respond(request)

    monkeypatch.setattr(http, "request_json", disable_after_first)
    count = service.invoke(OP, {"tracks": tracks})
    result = service.invoke(OP, {"tracks": tracks, "confirmation_id": count["confirmation_id"]})
    assert result["stop_reason"] == "settings_changed" and result["remaining"] == 1
    assert http.calls == [ONE]


def test_an_outage_stops_requests_and_preserves_the_first_answer(setup, monkeypatch):
    service, tracks, http = setup
    respond = http.request_json

    def unavailable(request):
        if http.calls:
            raise ProviderHttpError("Unavailable", status=503, retryable=True)
        return respond(request)

    monkeypatch.setattr(http, "request_json", unavailable)
    count = service.invoke(OP, {"tracks": tracks})
    result = service.invoke(OP, {"tracks": tracks, "confirmation_id": count["confirmation_id"]})
    assert result["stop_reason"] == "provider_unavailable" and result["remaining"] == 1
    assert service.invoke(OP, {"tracks": tracks})["missing"] == 1


def test_a_saved_lookup_also_works_for_a_pending_manual_apply(approved, monkeypatch):
    service, seed = approved
    service.update_settings(
        {
            "online_lookup_enabled": True,
            "musicbrainz_enabled": True,
            "credit_model_work_lookups": "fetch",
            "fill_missing_conductor": True,
        }
    )
    before = seed.source_path.read_bytes()
    calls = []

    class Http:
        requests_per_second = 1.0

        def request_json(self, request):
            ident = urlsplit(request.url).path.rpartition("/")[2]
            calls.append(ident)
            return {"id": ident, "relations": [_conductor()]}

    monkeypatch.setattr(provider_runtime, "musicbrainz_http_client", lambda *a, **kw: Http())
    assert _preview(service, seed)["conductors"][0]["status"] == "needs_research"
    scope = {"whole_library": True, "conductor_only_manual": True}
    count = service.invoke(OP, scope)
    assert count["missing"] == 1 and not calls
    assert (
        service.invoke(OP, dict(scope, confirmation_id=count["confirmation_id"]))["refreshed"] == 1
    )
    (credit,) = _preview(service, seed)["conductors"]
    assert calls == [credit["recording_id"]] and credit["value"] == "Mira Dahl"
    assert seed.source_path.read_bytes() == before


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"whole_library": "true"},
        {"whole_library": True, "tracks": []},
        {"whole_library": True, "recording_ids": [THREE]},
        {"whole_library": True, "confirmation_id": False},
    ],
)
def test_request_cannot_inject_recordings_or_weaken_validation(setup, args):
    service, _, http = setup
    with pytest.raises(ValueError):
        service.invoke(OP, args)
    assert not http.calls

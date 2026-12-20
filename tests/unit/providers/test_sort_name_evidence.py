"""Keep the exact recording and release credits separate across saved evidence."""

from datetime import UTC, datetime

import pytest

from beatneat.application.identification_service import _recording_payload
from beatneat.providers.musicbrainz import _normalized_cache_payload, _parse_recording

_NOW = datetime(2026, 1, 2, tzinfo=UTC)
_RECORDING = "12345678-1234-4234-9234-123456789abc"
_RELEASE = "87654321-4321-4321-8321-cba987654321"
_ACT = "12345678-1234-4234-9234-123456789001"
_GUEST = "12345678-1234-4234-9234-123456789002"


def _credit(name: str, sort: str, artist_id: str) -> dict:
    return {
        "name": name,
        "artist": {"id": artist_id, "name": name, "sort-name": sort},
        "joinphrase": "",
    }


def _parse(credit: list[dict]):
    return _parse_recording(
        {
            "id": _RECORDING,
            "title": "Fresh Ink",
            "artist-credit": [_credit("The Feathers", "Feathers, The", _GUEST)],
            "releases": [{"id": _RELEASE, "title": "White Pages", "artist-credit": credit}],
        },
        _NOW,
        expected_recording_id=_RECORDING,
        from_cache=False,
    )


@pytest.mark.parametrize("cache", [False, True])
def test_release_sort_stays_bound_to_its_own_artist_and_not_the_guest(cache: bool) -> None:
    recording = _parse([_credit("The Alders", "Alders, The", _ACT)])
    if cache:
        recording = _parse_recording(
            _normalized_cache_payload(recording),
            _NOW,
            expected_recording_id=_RECORDING,
            from_cache=True,
        )
    saved = _recording_payload(recording)
    assert saved["artist_identities"][0]["artist_id"] == _GUEST
    assert saved["artist_identities"][0]["sort_name"] == "Feathers, The"
    release = saved["releases"][0]
    assert release["artist_identities"] == [
        {
            "artist_id": _ACT,
            "credited_name": "The Alders",
            "canonical_name": "The Alders",
            "sort_name": "Alders, The",
        }
    ]


def test_joint_release_credit_cannot_turn_into_one_sort_name_in_the_cache() -> None:
    first = _credit("The Alders", "Alders, The", _ACT)
    first["joinphrase"] = " & "
    recording = _parse([first, _credit("The Feathers", "Feathers, The", _GUEST)])
    cached = _parse_recording(
        _normalized_cache_payload(recording),
        _NOW,
        expected_recording_id=_RECORDING,
        from_cache=True,
    )
    saved = _recording_payload(cached)
    assert len(saved["releases"][0]["artist_identities"]) == 2


@pytest.mark.parametrize("has_artist", [True, False])
def test_ordinary_research_never_grows_an_old_page_and_opt_in_refreshes_only_that_song(
    tmp_path, has_artist
):
    from tests.unit.providers.test_musicbrainz import RoutingTransport, _gateway, _release_json

    from beatneat.providers.research_fields import ResearchFields

    credit = _credit("The Alders", "Marble Quartet", _ACT)
    credit["artist"]["name"] = "Marble Quartet"
    release = _release_json(1, credit=[credit] if has_artist else [{"name": "The Alders"}])
    transport = RoutingTransport([release], [])
    gateway, session = _gateway(tmp_path, transport, "sort-research")
    try:
        # A page originally saved with the setting off is the legacy v7 shape.
        initial = gateway.recording(_RECORDING)
        assert "artist_identities" not in _recording_payload(initial)["releases"][0]
        assert "artist-identities" not in _normalized_cache_payload(initial)["releases"][0]
        gateway.recording(_GUEST)
        gateway.recording(_RECORDING)
        assert len(transport.requests) == 2
        gateway._research_fields = ResearchFields(sort_names=True)
        assert gateway.cached_recording(_RECORDING).from_cache
        assert len(transport.requests) == 2
        assert gateway.recording(_RECORDING).from_cache
        assert len(transport.requests) == 2
        refreshed = gateway.refresh_sort_name_page(
            _RECORDING, release["id"], is_cancelled=None
        ).recording
        assert not refreshed.from_cache
        assert len(transport.requests) == 3
        gateway.refresh_sort_name_page(_RECORDING, release["id"], is_cancelled=None)
        cached = gateway.recording(_RECORDING)
        assert cached.from_cache
        if has_artist:
            for result in refreshed, cached:
                saved = _recording_payload(result)["releases"][0]["artist_identities"][0]
                assert saved["canonical_name"] == "Marble Quartet"
                assert saved["credited_name"] == "The Alders"
        assert gateway.cached_recording(_GUEST).releases[0].artist_identities == ()
        gateway._research_fields = ResearchFields()
        off = gateway.recording(_RECORDING)
        assert "artist_identities" not in _recording_payload(off)["releases"][0]
        assert (
            "artist_identities"
            not in _recording_payload(gateway.cached_recording(_RECORDING))["releases"][0]
        )
        assert len(transport.requests) == 3
    finally:
        session.close()


def test_refresh_requires_an_exact_old_release_and_retains_it_if_it_disappears(tmp_path):
    from dataclasses import replace

    from tests.unit.providers.test_musicbrainz import RoutingTransport, _gateway, _release_json

    from beatneat.providers.research_fields import ResearchFields

    release = _release_json(2, credit=[_credit("The Alders", "Alders, The", _ACT)])
    transport = RoutingTransport([release], [])
    gateway, session = _gateway(tmp_path, transport, "preserve")
    try:
        original = gateway.recording(_RECORDING)
        assert gateway.refresh_sort_name_page(_RECORDING, release["id"], is_cancelled=None) is None
        gateway._research_fields = ResearchFields(sort_names=True)
        assert gateway.refresh_sort_name_page(_RECORDING, _GUEST, is_cancelled=None) is None
        assert gateway.refresh_sort_name_page(_GUEST, release["id"], is_cancelled=None) is None
        assert (
            gateway.refresh_sort_name_page(_RECORDING, release["id"], is_cancelled=lambda: True)
            is None
        )
        assert len(transport.requests) == 1
        transport.embedded = [_release_json(3)]
        gateway.refresh_sort_name_page(_RECORDING, release["id"], is_cancelled=None)
        assert len(transport.requests) == 2
        assert gateway.cached_recording(_RECORDING) == replace(original, from_cache=True)
    finally:
        session.close()

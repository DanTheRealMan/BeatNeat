"""Synthetic MusicBrainz recording work hierarchies."""

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import pytest
from tests.unit.providers.test_v0779_discogs_release_data import _Cache, _Http

from beatneat.providers.http import HttpRequest
from beatneat.providers.musicbrainz_works import (
    MusicBrainzWorkCreditsGateway,
    parse_work_credits,
)

_RECORDING = "11111111-1111-4111-8111-111111111111"
_MOVEMENT = "22222222-2222-4222-8222-222222222222"
_WORK = "33333333-3333-4333-8333-333333333333"
_OTHER_WORK = "44444444-4444-4444-8444-444444444444"
_NOW = datetime(2026, 11, 23, tzinfo=UTC)


def _payload() -> dict[str, Any]:
    return {
        "id": _RECORDING,
        "relations": [
            {
                "type": "performance",
                "target-type": "work",
                "attributes": [],
                "work": {
                    "id": _MOVEMENT,
                    "title": "Invented Piano Suite: Andante",
                    "relations": [
                        {
                            "type": "parts",
                            "type-id": "ca8d3642-ce5f-49f8-91f2-125d72524e6a",
                            "target-type": "work",
                            "direction": "backward",
                            "attributes": ["movement"],
                            "ordering-key": 2,
                            "work": {"id": _WORK, "title": "Invented Piano Suite"},
                        },
                        {
                            "type": "composer",
                            "target-type": "artist",
                            "artist": {"name": "Fictional Composer"},
                        },
                    ],
                },
            }
        ],
    }


def test_unambiguous_classical_movement_comes_from_the_explicit_work_relationship() -> None:
    credits = parse_work_credits(_RECORDING, _payload(), _NOW)
    assert credits.works == ("Invented Piano Suite: Andante",)
    assert credits.composers == ("Fictional Composer",)
    movement = credits.classical_movement
    assert movement is not None
    assert movement.tags.work == "Invented Piano Suite"
    assert movement.tags.movement_name == "Andante"
    assert movement.tags.movement_number == 2
    assert movement.work_id == _WORK
    assert movement.movement_id == _MOVEMENT


@pytest.mark.parametrize("ordering_key", [None, True, -1, 0, "2", 65_536])
def test_an_unproven_movement_number_does_not_become_a_classical_movement(ordering_key) -> None:
    payload = _payload()
    payload["relations"][0]["work"]["relations"][0]["ordering-key"] = ordering_key
    credits = parse_work_credits(_RECORDING, payload, _NOW)
    assert credits.classical_movement is None
    assert credits.composers == ("Fictional Composer",)


def test_medleys_and_conflicting_work_parents_leave_the_classical_fields_unset() -> None:
    payload = _payload()
    performance = payload["relations"][0]
    performance["attributes"] = ["medley"]
    assert parse_work_credits(_RECORDING, payload, _NOW).classical_movement is None

    performance["attributes"] = []
    links = performance["work"]["relations"]
    alternative = deepcopy(links[0])
    alternative["work"] = {"id": _OTHER_WORK, "title": "A different suite"}
    links.append(alternative)
    assert parse_work_credits(_RECORDING, payload, _NOW).classical_movement is None


def test_classical_evidence_round_trips_in_the_existing_work_credits_cache() -> None:
    class FakeMusicBrainz(_Http):
        def request_json(self, request: HttpRequest) -> dict[str, Any]:
            self.requests.append(request)
            return _payload()

    http = FakeMusicBrainz({})
    gateway = MusicBrainzWorkCreditsGateway(
        http_client=http,  # type: ignore[arg-type]
        cache=_Cache(),
        now=lambda: _NOW,
    )
    fetched = gateway.work_credits(_RECORDING, fetch=True)
    cached = gateway.work_credits(_RECORDING)
    assert fetched is not None and fetched.classical_movement is not None
    assert cached is not None and cached.from_cache
    assert cached.classical_movement == fetched.classical_movement
    assert len(http.requests) == 1

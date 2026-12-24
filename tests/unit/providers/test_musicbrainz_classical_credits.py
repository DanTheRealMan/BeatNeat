"""The orchestra and soloists come from the same saved performance answer as the conductor."""

from typing import Any

import pytest
from tests.unit.providers.test_musicbrainz_performance_roles import (
    _ARTIST,
    _NOW,
    _OTHER,
    _RECORDING,
    _SECOND_ARTIST,
    _conductor,
    _work,
    cache_performance,
)
from tests.unit.providers.test_v0779_discogs_release_data import _Cache

from beatneat.providers import musicbrainz_works as works

_ORCHESTRA = "66666666-6666-4666-8666-666666666666"
_TYPES = {
    "performing orchestra": "3b6616c5-88ba-4341-b4ee-81ce1e6d7ebb",
    "instrument": "59054b12-01ac-43ee-a618-285fd397e461",
    "vocal": "0fdbe3c6-7700-4a31-ae54-b53f06ae1cfa",
    "performer": "628a9658-f54c-4142-b0c0-95f031b544da",
}


def orchestra(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "type": "performing orchestra",
        "type-id": _TYPES["performing orchestra"],
        "artist": {"id": _ORCHESTRA, "name": "Lumen Harbor Orchestra", "type": "Orchestra"},
        **overrides,
    }
    return _conductor(**values)


def player(
    kind: str = "instrument",
    *attributes: str,
    artist_id: str = _OTHER,
    name: str = "Ana Vale",
    artist_type: str | None = "Person",
    **overrides: Any,
) -> dict[str, Any]:
    artist: dict[str, Any] = {"id": artist_id, "name": name}
    if artist_type is not None:
        artist["type"] = artist_type
    return _conductor(
        type=kind,
        **{"type-id": _TYPES[kind]},
        artist=artist,
        attributes=list(attributes),
        **overrides,
    )


def _credits(relations: list[Any]) -> dict[str, works.CreditEvidence]:
    cache = _Cache()
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    return works.cached_credits(cache, _RECORDING, now=_NOW)


def test_one_saved_answer_names_the_conductor_orchestra_and_each_soloist() -> None:
    cache = _Cache()
    relations = [
        _work(),
        _conductor(),
        orchestra(**{"target-credit": "Lumen Harbor"}),
        player("instrument", "violin"),
        player("vocal", "soprano vocals", artist_id=_SECOND_ARTIST, name="Ben Ode"),
        player("instrument", "solo", "piano", "harpsichord", artist_id=_ARTIST, name="M D"),
    ]
    cache_performance(cache, _RECORDING, now=_NOW, relations=relations)
    found = works.cached_credits(cache, _RECORDING, now=_NOW)
    band, solo = found["orchestra"], found["soloists"]
    assert band.status == solo.status == "ready"
    assert band.has_work and band.evidence_digest == solo.evidence_digest
    assert [(p.artist_id, p.name, p.credited_name, p.role) for p in band.people] == [
        (_ORCHESTRA, "Lumen Harbor Orchestra", "Lumen Harbor", "")
    ]
    assert [(p.name, p.role) for p in solo.people] == [
        ("Ana Vale", "violin"),
        ("Ben Ode", "soprano vocals"),
        ("M D", "piano and harpsichord"),
    ]
    conductor = works.cached_conductor(cache, _RECORDING, now=_NOW)
    assert (conductor.status, conductor.name) == ("ready", "Mira Dahl")


def test_roles_follow_the_relationship_and_its_qualifiers() -> None:
    found = _credits(
        [
            player("vocal"),
            player("performer", artist_id=_SECOND_ARTIST, name="Ben Ode"),
            player("instrument", "guest", "cello", artist_id=_ARTIST, name="Cy Rho"),
            player("instrument", "violin", artist_type=None, artist_id=_ORCHESTRA, name="Di"),
        ]
    )["soloists"]
    assert found.status == "ready" and not found.has_work
    assert [(p.name, p.role) for p in found.people] == [
        ("Ana Vale", "vocals"),
        ("Ben Ode", "performer"),
        ("Cy Rho", "guest cello"),
        ("Di", "violin"),
    ]


def test_ensembles_count_as_orchestras_never_as_soloists() -> None:
    found = _credits(
        [
            _work(),
            player("instrument", "strings", artist_type="Orchestra", artist_id=_ORCHESTRA),
            player("vocal", "choir vocals", artist_type="Choir", artist_id=_ARTIST),
            player("performer", artist_type="Group", artist_id=_SECOND_ARTIST),
        ]
    )
    assert found["orchestra"].status == "ready"
    assert [p.artist_id for p in found["orchestra"].people] == [_ORCHESTRA]
    assert found["soloists"].status == "unknown" and not found["soloists"].people


def test_repeated_identical_soloist_credits_count_once() -> None:
    found = _credits([player("instrument", "violin"), player("instrument", "violin")])
    assert [(p.name, p.role) for p in found["soloists"].people] == [("Ana Vale", "violin")]


@pytest.mark.parametrize(
    ("relations", "conflict"),
    [
        (
            [orchestra(), orchestra(artist={"id": _OTHER, "name": "Other", "type": "Orchestra"})],
            "orchestras",
        ),
        ([orchestra(), orchestra()], "duplicate"),
        ([orchestra(attributes=["guest"])], "qualified"),
        ([_work("medley"), orchestra()], "medley"),
        ([_work(), {**_work(), "work": {"id": _OTHER}}, orchestra()], "works"),
        ([_work("partial"), orchestra()], "partial"),
        ([orchestra(begin="00:10", end="00:40")], "partial"),
    ],
)
def test_ambiguous_orchestras_are_never_chosen(relations, conflict) -> None:
    found = _credits(relations)["orchestra"]
    assert (found.status, found.conflict, found.people) == ("conflict", conflict, ())


@pytest.mark.parametrize(
    ("relations", "conflict"),
    [
        ([_work("medley"), player("instrument", "violin")], "medley"),
        ([_work("partial"), player("instrument", "violin")], "partial"),
        ([player("instrument", "violin", begin="00:10", end="00:40")], "partial"),
        ([player("instrument", "viola (alto)")], "roles"),
        (
            [
                player("instrument", "violin", artist_id=f"{index:08d}-1111-4111-8111-111111111111")
                for index in range(1, 34)
            ],
            "many",
        ),
    ],
)
def test_ambiguous_soloists_are_never_chosen(relations, conflict) -> None:
    found = _credits(relations)["soloists"]
    assert (found.status, found.conflict, found.people) == ("conflict", conflict, ())


def test_missing_or_damaged_evidence_needs_research_for_every_role() -> None:
    cache = _Cache()
    assert {k: v.status for k, v in works.cached_credits(cache, _RECORDING, now=_NOW).items()} == {
        "orchestra": "needs_research",
        "soloists": "needs_research",
    }
    cache_performance(cache, _RECORDING, now=_NOW, relations=[orchestra(), player()])
    key = ("musicbrainz", f"recording-work-credits:v1:{_RECORDING}")
    cache.entries[key].payload["performance_roles_v1"]["relations"].pop()
    found = works.cached_credits(cache, _RECORDING, now=_NOW)
    assert found["orchestra"].status == found["soloists"].status == "needs_research"
    assert works.cached_credits(cache, "bad", now=_NOW)["orchestra"].status == "needs_research"


def work_by(composer: str) -> dict[str, Any]:
    """A performance of a work credited to ``composer``."""
    work = _work()
    relation = {"type": "composer", "target-type": "artist", "artist": {"name": composer}}
    work["work"] = {**work["work"], "relations": [relation]}
    return work


@pytest.mark.parametrize(
    ("relations", "led", "composers"),
    [
        ([_work(), player("vocal", "lead vocals")], False, ("A. North",)),
        ([player("instrument", "guitar")], False, ()),
        ([_work(), orchestra(), player("instrument", "violin")], True, ("A. North",)),
        ([_conductor(), player("vocal", "soprano vocals")], True, ()),
        ([work_by("Ludwig van Beethoven"), player()], False, ("Ludwig van Beethoven",)),
    ],
)
def test_the_soloists_carry_the_classical_evidence_of_the_same_answer(
    relations, led, composers
) -> None:
    found = _credits(relations)["soloists"]
    assert (found.ensemble_led, found.composers) == (led, composers)

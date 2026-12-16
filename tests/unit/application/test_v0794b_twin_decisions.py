"""0.7.94 part B, A2: research leads inherit approved twins' decisions under the
contradictions audit's authority (no compilation decides, the first artist album wins), and a
twin's precise date fills a year-only lead (``album_choice_twin_decision_lead``,
``album_choice_twin_precise_date``). Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from tests.temporary_inventory import TemporaryInventory, temporary_inventory
from tests.unit.application.test_v0784_curation_rules import _Catalog, _recording, _release
from tests.unit.application.test_v0791_curation_rules import _evidence, _research_full
from tests.unit.application.test_v0792_curation_rules import _prints

from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    TWIN_CONFLICT_MARKER,
    TWIN_DECISION_LEAD_MARKER,
    TWIN_DECISION_OFFERED_MARKER,
    TWIN_PRECISE_DATE_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.twin_decisions import TWIN_PROVIDER

_RECORDING = "11111111-0000-4000-8784-000000000130"


def _catalog() -> _Catalog:
    return _Catalog(
        _recording(
            130, "Don't Shed a Tear", "Paul Carrack",
            _release(
                "One Good Reason", "1987", credit="Paul Carrack", group="group-one-good-reason",
            ),
        )
    )  # fmt: skip


def _twin(
    fingerprint: str,
    *,
    album: str = "One Good Reason",
    date: str = "1987-11-01",
    group: str | None = "group-one-good-reason",
    album_artist: str = "Paul Carrack",
    index: int = 0,
) -> dict[str, Any]:
    return {
        "artist": "Paul Carrack",
        "title": "Don't Shed a Tear",
        "album": album,
        "album_artist": album_artist,
        "date": date,
        "recording_id": f"twin-recording-{index}",
        "release_group_id": group,
        "fingerprint": fingerprint,
    }


def _research(
    *twins: dict[str, Any],
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    proven: bool = True,
    seed: int = 131,
    catalog: _Catalog | None = None,
    album: str = "Hits of 1988",
    inventory: TemporaryInventory | None = None,
) -> tuple[list[Any], str]:
    file_print, _near = _prints(seed, 0.03)
    return _research_full(
        catalog or _catalog(), title="Don't Shed a Tear", artist="Paul Carrack", album=album,
        album_artist="Various Artists", fingerprint=file_print, copies=twins,
        leads=((0.95, (_RECORDING,)),) if proven else (), policy=policy, inventory=inventory,
    )  # fmt: skip


def _matching(seed: int = 131, flip: float = 0.03) -> str:
    return _prints(seed, flip)[1]


def test_a_twin_on_the_artist_album_leads_and_gives_its_precise_date() -> None:
    with temporary_inventory() as inventory:
        candidates, summary = _research(_twin(_matching()), inventory=inventory)
        kinds = {item.kind for item in _evidence(inventory[1], candidates[0])}

    lead = candidates[0]
    assert lead.album == "One Good Reason"
    assert TWIN_DECISION_LEAD_MARKER in lead.query_summary
    assert TWIN_PRECISE_DATE_MARKER in lead.query_summary
    assert lead.original_release_date == "1987-11-01"
    assert "approved_twin_decision" in kinds
    assert "their date 1987-11-01" in summary


def test_the_precise_date_setting_off_keeps_the_year() -> None:
    candidates, _summary = _research(
        _twin(_matching()), policy=replace(DEFAULT_ALBUM_CHOICE_POLICY, twin_precise_date="off")
    )

    assert candidates[0].original_release_date == "1987"
    assert TWIN_DECISION_LEAD_MARKER in candidates[0].query_summary
    assert TWIN_PRECISE_DATE_MARKER not in candidates[0].query_summary


def test_a_twin_on_a_compilation_never_leads() -> None:
    candidates, summary = _research(
        _twin(
            _matching(), album="Now That's What I Call Music 12", date="1988-07-01",
            group="group-now-12", album_artist="Various Artists",
        )
    )  # fmt: skip

    assert candidates[0].album == "One Good Reason"
    assert all(TWIN_DECISION_LEAD_MARKER not in item.query_summary for item in candidates)
    assert all(item.provider != TWIN_PROVIDER for item in candidates)
    assert "twin_conflict" in summary


def test_twins_the_rules_cannot_order_are_a_conflict_for_review() -> None:
    candidates, summary = _research(
        _twin(_matching(), album="Suburban Voodoo", date="1982", group="group-voodoo"),
        _twin(
            _prints(131, 0.04)[1], album="Another Album", date="1982", group="group-another",
            index=1,
        ),
    )  # fmt: skip

    assert TWIN_CONFLICT_MARKER in candidates[0].query_summary
    assert "twin_conflict" in summary


def test_a_twin_of_another_album_is_offered_beside_a_proven_lead() -> None:
    candidates, summary = _research(
        _twin(_matching(), album="Suburban Voodoo", date="1982-02-01", group="group-voodoo")
    )

    assert candidates[0].album == "One Good Reason"
    offered = [item for item in candidates if item.provider == TWIN_PROVIDER]
    assert len(offered) == 1 and offered[0].album == "Suburban Voodoo"
    assert offered[0].rank == 2
    assert TWIN_DECISION_OFFERED_MARKER in offered[0].query_summary
    assert "offered for Review" in summary


def test_a_twin_of_another_album_leads_when_research_has_no_proven_recording() -> None:
    candidates, _summary = _research(
        _twin(_matching(), album="Suburban Voodoo", date="1982-02-01", group="group-voodoo"),
        proven=False,
    )

    lead = candidates[0]
    assert lead.provider == TWIN_PROVIDER
    assert lead.album == "Suburban Voodoo"
    assert lead.original_release_date == "1982-02-01"
    assert TWIN_DECISION_LEAD_MARKER in lead.query_summary


def test_offer_only_and_off() -> None:
    twin = _twin(_matching(), album="Suburban Voodoo", date="1982-02-01", group="group-voodoo")
    offered, _summary = _research(
        twin,
        proven=False,
        policy=replace(DEFAULT_ALBUM_CHOICE_POLICY, twin_decision_lead="offer_only"),
    )
    assert offered[0].provider != TWIN_PROVIDER
    assert any(
        item.provider == TWIN_PROVIDER and TWIN_DECISION_OFFERED_MARKER in item.query_summary
        for item in offered
    )
    off, _summary = _research(
        twin,
        proven=False,
        policy=replace(
            DEFAULT_ALBUM_CHOICE_POLICY, twin_decision_lead="off", twin_precise_date="off"
        ),
    )
    assert all(item.provider != TWIN_PROVIDER for item in off)
    assert all(TWIN_DECISION_LEAD_MARKER not in item.query_summary for item in off)


def test_a_copy_that_does_not_match_is_no_twin() -> None:
    candidates, _summary = _research(_twin(_prints(131, 0.40)[1]))

    assert all(TWIN_DECISION_LEAD_MARKER not in item.query_summary for item in candidates)
    assert candidates[0].original_release_date == "1987"


def test_a_placeholder_album_takes_the_twins_album() -> None:
    """Example: placeholder albums beside an applied candidate that had an album
    ("Humpin' Around" left on "[Standalone Recordings]" while its twin was written to Bobby)."""

    empty = _Catalog()
    candidates, _summary = _research(
        _twin(_matching(), album="Bobby", date="1992-08-25", group="group-bobby"),
        catalog=empty,
        proven=False,
        album="[Standalone Recordings]",
    )

    assert candidates[0].album == "Bobby"
    assert candidates[0].original_release_date == "1992-08-25"

"""0.8.37 part AC2: Discogs master years date an album's
first edition, a first-edition year becomes a Review proposal (never written automatically), and
Deezer is never asked for identification unless it was chosen.

Synthetic data and fake sources only; no network.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from beatneat.application import hard_track_evidence as hte
from beatneat.application import hard_track_runtime as runtime
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal

NOW = datetime(2026, 11, 22, tzinfo=UTC)


def _lead(**changes: Any) -> CandidateProposal:
    base = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="rec-1",
        provider_release_id="rel-1",
        title="Waitin' for the Wind",
        artist="Spooky Tooth",
        album="Spooky Two",
        release_group_id="rg-1",
        release_date="1990",
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.72,
        rank=1,
        query_summary="Deep Research used the file's tags; original-album verification v18",
        retrieved_at=NOW,
    )
    return replace(base, **changes)


def _facts() -> hte.TrackFacts:
    return hte.TrackFacts(
        path=r"M:\Music\Artist\Album\01 Title.mp3",
        title="Waitin' for the Wind",
        artist="Spooky Tooth",
        duration_seconds=210.0,
        names=r"Album\01 Title.mp3",
    )


@dataclass
class _Master:
    """A Discogs catalogue (``search_original_albums``) with one album master."""

    year: str = "1969"
    asked: list[tuple[str, str]] = field(default_factory=list)
    provider_name: str = "Discogs"

    def search_original_albums(self, *, title: str, artist: str, limit: int = 10) -> list[Any]:
        self.asked.append((title, artist))
        return [
            type(
                "Match",
                (),
                {
                    "title": title,
                    "artist": "Spooky Tooth",
                    "album": "Spooky Two",
                    "release_date": self.year,
                    "duration_ms": None,
                    "provider_url": "https://www.discogs.com/master/1",
                    "collection_verified": False,
                },
            )()
        ]


def test_a_discogs_master_year_dates_the_first_edition_and_becomes_a_review_proposal() -> None:
    master = _Master()
    service = hte.HardTrackEvidence(
        first_edition_dates=True,
        first_edition_catalogs=(runtime.GatewayCatalog(master),),
        now=lambda: NOW,
    )
    out = service.annotate(_facts(), [_lead(release_date=None)])
    assert master.asked == [("Waitin' for the Wind", "Spooky Tooth")]
    lead, alternative = out
    assert lead.release_date is None and lead.original_release_date is None
    dated = [item for item in lead.evidence if item.kind == "first_edition_date"]
    assert dated and dated[0].supports  # it fills the missing date, contradicting nothing
    assert 'The Discogs master of "Spooky Two" dates its first edition 1969' in dated[0].summary
    assert alternative.provider == hte.FIRST_EDITION_PROVIDER
    assert alternative.original_release_date == "1969"
    assert alternative.rank == 2 and alternative.confidence_score < lead.confidence_score
    assert alternative.album == lead.album and alternative.title == lead.title
    assert "never written automatically" in alternative.query_summary
    assert lead.query_summary in alternative.query_summary  # the lead's markers stay


def test_a_discogs_master_never_redates_a_dated_proposal() -> None:
    """Measured: a master's earlier year was the decided one for 4 of 134 dated proposals."""

    master = _Master()
    service = hte.HardTrackEvidence(
        first_edition_dates=True,
        first_edition_catalogs=(runtime.GatewayCatalog(master),),
        now=lambda: NOW,
    )
    assert service.annotate(_facts(), [_lead()]) == (_lead(),)
    assert master.asked == []


def test_no_review_proposal_without_an_album_master() -> None:
    service = hte.HardTrackEvidence(
        first_edition_dates=True,
        first_edition_catalogs=(runtime.GatewayCatalog(_Master(year="")),),
        now=lambda: NOW,
    )
    assert len(service.annotate(_facts(), [_lead(release_date=None)])) == 1


def test_the_runtime_asks_discogs_masters_only_with_first_edition_dates_on(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(runtime, "track_facts", lambda _factory, _inventory: _facts())
    monkeypatch.setattr(runtime, "earliest_path_reader", lambda _factory: lambda path: path)
    master = _Master()
    on = runtime.build_hard_track_evidence(
        UserSettings(research_catalog_first_edition_date="review"),
        None,
        discogs=master,
        now=lambda: NOW,
    )
    assert on is not None
    out = on(object(), (_lead(release_date=None),))
    assert master.asked and out[-1].provider == hte.FIRST_EDITION_PROVIDER
    off = runtime.build_hard_track_evidence(
        UserSettings(research_catalog_first_edition_date="off"),
        None,
        discogs=_Master(),
        now=lambda: NOW,
    )
    assert off is None  # every hard-track source is off


def test_first_edition_years_never_ask_deezer() -> None:
    asked: list[str] = []

    class Store:
        def __init__(self, name: str) -> None:
            self.name = name

        def songs(self, **_: Any) -> list[Any]:
            asked.append(self.name)
            return []

    # 0.8.59: no Deezer song search can be handed in at all.
    assert "deezer" not in inspect.signature(runtime.build_hard_track_evidence).parameters
    annotate = runtime.build_hard_track_evidence(
        UserSettings(research_catalog_first_edition_date="review"),
        None,
        apple=Store("apple"),
        now=lambda: NOW,
    )
    assert annotate is not None
    import beatneat.application.hard_track_runtime as module

    original = module.track_facts
    module.track_facts = lambda _factory, _inventory: _facts()  # type: ignore[assignment]
    module.earliest_path_reader = lambda _factory: lambda path: path  # type: ignore[assignment]
    try:
        annotate(object(), (_lead(),))
    finally:
        module.track_facts = original  # type: ignore[assignment]
    assert asked == ["apple"]

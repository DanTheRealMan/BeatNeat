"""v0.7.8 research: catalog year consensus and refresh of stale automatic approvals."""

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.deep_research_service import (
    _catalog_evidence_tier,
    _catalog_year_consensus,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_DATE_CONSENSUS_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
)
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import MusicBrainzRecording
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 26, tzinfo=UTC)


def _match(provider: str, date: str | None) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        "Q1",
        "Only One",
        "Goo Goo Dolls",
        "Q2",
        "A Boy Named Goo",
        "group-1",
        _NOW,
        False,
        release_date=date,
        provider_key=provider,
    )


@pytest.mark.parametrize(
    ("matches", "year"),
    [
        ([("wikidata", "1995-03-14"), ("itunes", "1995-03-14")], 1995),
        ([("wikidata", "1995"), ("itunes", "1995-01-01")], 1995),  # Apple Jan-1 placeholder
        ([("wikidata", "1995-03-14")], None),  # one catalog settles nothing
        ([("wikidata", "1995"), ("itunes", "1996")], None),  # catalogs disagree
        ([("wikidata", "1995"), ("wikidata", "1995")], None),  # one provider twice
    ],
)
def test_catalog_year_consensus(matches: list[tuple[str, str]], year: int | None) -> None:
    assert _catalog_year_consensus([_match(p, d) for p, d in matches]) == year


def _tier(candidate_date: str, matches: list[tuple[str, str]]):
    recording = MusicBrainzRecording("r1", "Only One", "Goo Goo Dolls", 180000, (), _NOW, False)
    return _catalog_evidence_tier(
        recording=recording,
        album="A Boy Named Goo",
        release_group_id="group-1",
        original_release_date=candidate_date,
        local_seconds=None,
        matches=tuple(_match(p, d) for p, d in matches),
    )


def test_agreeing_catalogs_replace_a_conflicting_musicbrainz_year() -> None:
    tier = _tier("1994-03-15", [("wikidata", "1995-03-14"), ("itunes", "1995-03-14")])
    assert tier.original_release_date == "1995"
    assert CATALOG_DATE_CONSENSUS_MARKER in tier.markers
    assert CATALOG_DATE_CONFLICT_MARKER not in tier.markers


def test_a_distant_catalog_year_stays_a_conflict() -> None:
    # Dr. Michael White: 2004 against a 2000 catalog year is a reissue question, not a typo.
    tier = _tier("2004-04-20", [("wikidata", "2000"), ("itunes", "2000-04-29")])
    assert tier.original_release_date == "2004-04-20"
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers


@pytest.mark.parametrize(
    ("origin", "stamped", "expected"),
    [("full_auto", False, True), ("manual", False, False), ("full_auto", True, False)],
)
def test_stale_automatic_approval_is_researched_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str, stamped: bool, expected: bool
) -> None:
    candidate = SimpleNamespace(
        status="selected",
        provider="musicbrainz-deep-research",
        title="Because the Night",
        artist="10,000 Maniacs",
        album="Because the Night",
        confidence_score=0.95,
        recording_confidence_score=0.95,
        release_confidence_score=0.49,
        query_summary="original-album verification v18; canonical primary Album release context"
        + (f"; {PRECISION_GUARDS_POLICY_MARKER}" if stamped else ""),
    )
    record = SimpleNamespace(
        path=tmp_path / "10,000 Maniacs - Because the Night.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.APPROVED,
        confidence_score=0.95,
        album="Because the Night",
        album_artist="10,000 Maniacs",
        artist="10,000 Maniacs",
        title="Because the Night",
    )

    class Repository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object:
            return SimpleNamespace(origin=origin, decision="approved")

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Repository)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    monkeypatch.setattr(
        processing, "proposal_requires_original_album_recheck", lambda *_a, **_k: False
    )
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    assert service._needs_deep_research(record) is expected  # type: ignore[arg-type]

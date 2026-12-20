"""v0.7.9 Full Auto: catalog-album route, filename/tag conflicts, live sources, library credits."""

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import (
    BONUS_EDITION_TRACK_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_LEAD_SOURCE,
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    POSTDATES_SOURCE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
)
from beatneat.automation.service import (
    AutomationService,
    _candidate_fingerprint_confirms,
    _catalog_album_evidence_is_sufficient,
    _catalog_album_route_may_override,
    _full_auto_candidate_has_canonical_original_release,
    _FullAutoExpectedOutcome,
    _is_featured_reduction,
    _song_order_key,
)
from beatneat.domain.identification import EvidenceItem

_NOW = datetime(2026, 9, 27, tzinfo=UTC)


def _candidate(**values: Any) -> Any:
    defaults = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "rec",
        "provider_release_id": None,
        "release_group_id": None,
        "title": "Fire",
        "artist": "Ohio Players",
        "album": "Fire",
        "edition": None,
        "release_date": "1974-11-01",
        "original_release_date": "1974-11-01",
        "recording_confidence_score": 0.9,
        "release_confidence_score": 0.48,
        "confidence_score": 0.9,
        "query_summary": (
            f"Research; {ORIGINAL_TRACKLIST_PROVEN_MARKER}; {PRECISION_GUARDS_POLICY_MARKER}."
        ),
    }
    return SimpleNamespace(**{**defaults, **values})


def _catalog(source: str = "Wikidata") -> EvidenceItem:
    return EvidenceItem(
        source, "original_album_web_search", True, 0.9, "Catalog names the album.", None, _NOW
    )


def _version(ms: int) -> EvidenceItem:
    return EvidenceItem(
        "Apple",
        "original_album_version_duration",
        False,
        0.5,
        f"The album version is {ms} ms long.",
        None,
        _NOW,
    )


def _sufficient(candidate: Any, evidence: tuple[Any, ...], **values: Any) -> bool:
    arguments = {
        "current_artist": "Ohio Players",
        "current_album": "Soul of the '70s",
        "local_seconds": 211.0,
    }
    return _catalog_album_evidence_is_sufficient(candidate, evidence, **{**arguments, **values})


# ---- Q1 catalog-album route ------------------------------------------------------------------


def test_catalog_album_route_accepts_tracklist_plus_independent_catalog() -> None:
    assert _sufficient(_candidate(), (_catalog(), _version(276000)))  # a shorter edit
    assert _sufficient(
        _candidate(query_summary=f"x; {EXACT_CATALOG_TRACK_MARKER}."),
        (_catalog("Apple Music catalog"),),
    )


@pytest.mark.parametrize(
    ("candidate_values", "evidence", "values"),
    [
        ({"query_summary": "Research only."}, (_catalog(),), {}),  # no tracklist/track proof
        ({}, (_catalog("MusicBrainz"),), {}),  # MusicBrainz is not an independent catalog
        ({}, (), {}),  # no catalog at all
        ({"album": "The Very Best of Ohio Players"}, (_catalog(),), {}),  # compilation
        ({"album": "Fire (Deluxe Edition)"}, (_catalog(),), {}),  # edition suffix
        ({"original_release_date": "1974-01-01"}, (_catalog(),), {}),  # store placeholder
        (
            {"query_summary": f"{ORIGINAL_TRACKLIST_PROVEN_MARKER}; {POSTDATES_SOURCE_MARKER}"},
            (_catalog(),),
            {},
        ),
        (
            {"query_summary": f"{ORIGINAL_TRACKLIST_PROVEN_MARKER}; {BONUS_EDITION_TRACK_MARKER}"},
            (_catalog(),),
            {},
        ),
        ({}, (_catalog(), _version(180000)), {}),  # file longer than the album version
        ({}, (_catalog(),), {"current_album": "Woodstock 94"}),  # live source
        ({"artist": "Someone Else"}, (_catalog(),), {}),  # another act
        (
            {
                "query_summary": (
                    f"{ORIGINAL_TRACKLIST_PROVEN_MARKER}; {FINGERPRINT_DISAGREES_MARKER}"
                )
            },
            (_catalog(),),
            {"current_album": "Dirty Dancing: Original Soundtrack"},
        ),
        ({"provider": "catalog-original-album"}, (_catalog(),), {}),
    ],
)
def test_catalog_album_route_refuses(
    candidate_values: dict[str, Any], evidence: tuple[Any, ...], values: dict[str, Any]
) -> None:
    assert not _sufficient(_candidate(**candidate_values), evidence, **values)


@pytest.mark.parametrize(
    ("reason", "overridable"),
    [
        ("original_recording_membership_unproven", True),
        ("original_album_version_unverified", True),
        ("missing_original_release_chronology", True),
        ("catalog_identifier_album_title", False),
        ("non_original_release_status", False),
        ("original_album_postdates_source_context", False),
        ("original_recording_membership_provider_deferred", False),
    ],
)
def test_catalog_route_overrides_only_membership_holds(reason: str, overridable: bool) -> None:
    hold = _FullAutoExpectedOutcome(
        outcome="manual_release_review",
        requires_attention=True,
        message="x",
        classification={"reason": reason},
    )
    assert _catalog_album_route_may_override(hold) is overridable


# ---- Q2 filename vs tags -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "confirms"),
    [
        ({"provider": "acoustid+musicbrainz", "query_summary": "x"}, True),
        ({"query_summary": f"Deep Research used {FINGERPRINT_LEAD_SOURCE}, search"}, True),
        (
            {"query_summary": f"used {FINGERPRINT_LEAD_SOURCE}; {FINGERPRINT_DISAGREES_MARKER}"},
            False,
        ),
        ({"query_summary": "Deep Research used filename, search"}, False),
    ],
)
def test_fingerprint_confirmation(values: dict[str, Any], confirms: bool) -> None:
    assert _candidate_fingerprint_confirms(_candidate(**values)) is confirms


# ---- Q4 live sources in the canonical gate ------------------------------------------------------


def test_live_source_blocks_the_canonical_gate() -> None:
    candidate = _candidate(
        provider="acoustid+musicbrainz",
        provider_release_id="r",
        release_group_id="g",
        recording_confidence_score=0.99,
        release_confidence_score=0.9,
    )
    assert not _full_auto_candidate_has_canonical_original_release(
        candidate, current_album="Woodstock 94", current_album_artist=None, current_date="1994"
    )


# ---- Q6 library credit spelling -----------------------------------------------------------------


def test_featured_reduction() -> None:
    assert _is_featured_reduction("Busta Rhymes feat. P. Diddy", "Busta Rhymes")
    assert not _is_featured_reduction("Hall & Oates", "Daryl Hall & John Oates")


@pytest.mark.parametrize(
    ("counts", "current", "proposed", "splits"),
    [
        (
            {"Hall & Oates": 30, "Daryl Hall & John Oates": 4},
            "Hall & Oates",
            "Daryl Hall & John Oates",
            True,
        ),
        ({"Tony Rich": 1, "The Tony Rich Project": 0}, "Tony Rich", "The Tony Rich Project", False),
        ({"Bow Wow": 3, "Lil Bow Wow": 9}, "Bow Wow", "Lil Bow Wow", False),
        (
            {"Busta Rhymes feat. P. Diddy": 5, "Busta Rhymes": 1},
            "Busta Rhymes feat. P. Diddy",
            "Busta Rhymes",
            False,
        ),
    ],
)
def test_credit_split_against_library_counts(
    monkeypatch: pytest.MonkeyPatch,
    counts: dict[str, int],
    current: str,
    proposed: str,
    splits: bool,
) -> None:
    monkeypatch.setattr(
        automation_module,
        "InventoryRepository",
        lambda _session: SimpleNamespace(
            count_artist_spellings=lambda *names: {n: counts.get(n, 0) for n in names}
        ),
    )
    service = SimpleNamespace(session_factory=lambda: nullcontext(object()))
    assert AutomationService._full_auto_credit_splits_library(service, current, proposed) is splits  # type: ignore[arg-type]


# ---- Q9 grouping --------------------------------------------------------------------------------


def test_song_order_key_groups_copies() -> None:
    first = SimpleNamespace(artist="Donna Summer", title="Hot Stuff", path=Path("b.mp3"))
    second = SimpleNamespace(
        artist="Donna Summer feat. Nobody", title="Hot Stuff (Radio Edit)", path=Path("a.mp3")
    )
    assert _song_order_key(first)[:2] == _song_order_key(second)[:2]

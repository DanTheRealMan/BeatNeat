"""v0.7.4 precision: guard stamp refresh, catalog-predates-recording, day-precise date conflicts,
leading-article artist credits (from review follow-ups)."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

import beatneat.application.library_processing as processing
from beatneat.application.deep_research_service import (
    _catalog_album_predates_recording_albums,
    _catalog_date_conflicts,
    _current_article_form,
    _without_article,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.domain.pipeline import IdentificationState, ReviewState

_CURRENT = (
    "original-album verification v18; canonical primary Album release context. "
    "Human review remains required. corroborating-catalog policy v1. "
    "performer-priority policy v1."
)


def _processing_service(
    monkeypatch: pytest.MonkeyPatch, candidate: object, decision: object | None
) -> LibraryProcessingService:
    class Repository:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object | None:
            return decision

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Repository)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


@pytest.mark.parametrize(
    ("stamped", "status", "decision", "expected"),
    [
        (False, "proposed", None, True),  # Otis Spann: v0.7.1 proposal reused as strong
        (False, "proposed", SimpleNamespace(origin="full_auto"), True),
        (False, "proposed", SimpleNamespace(origin="manual"), False),
        (False, "applied", None, False),
        (True, "proposed", None, False),
    ],
)
def test_proposal_without_the_precision_stamp_is_researched_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stamped: bool,
    status: str,
    decision: object | None,
    expected: bool,
) -> None:
    candidate = SimpleNamespace(
        status=status,
        provider="musicbrainz-deep-research",
        title="Keep Your Hands Out of My Pocket",
        artist="Otis Spann",
        album="Portraits in Blues",
        confidence_score=0.977,
        recording_confidence_score=0.977,
        release_confidence_score=0.49,
        query_summary=_CURRENT + (f" {PRECISION_GUARDS_POLICY_MARKER}." if stamped else ""),
    )
    record = SimpleNamespace(
        path=tmp_path / "Otis Spann - Keep Your Hands Out Of My Pocket.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.977,
        album="Essential Blues 3",
        album_artist="Various Artists",
        artist="Otis Spann",
        title="Keep Your Hands Out Of My Pocket",
        genre=None,
        date=None,
        track_number=None,
        disc_number=None,
    )
    service = _processing_service(monkeypatch, candidate, decision)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    assert service._needs_deep_research(record) is expected  # type: ignore[arg-type]


def _gate_candidate(summary: str) -> SimpleNamespace:
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id="release-1",
        release_group_id="group-1",
        title="Hallelujah",
        artist="Sweathog",
        album="Hallelujah",
        edition="US · Official",
        release_date="1972",
        original_release_date="1972",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        query_summary=summary,
    )


def _gate(candidate: SimpleNamespace) -> bool:
    return _full_auto_candidate_has_canonical_original_release(
        candidate,  # type: ignore[arg-type]
        current_album="Rockin' 70s",
        current_album_artist="Various Artists",
        current_date="2003",
    )


def test_full_auto_requires_the_precision_stamp_and_honours_catalog_predating() -> None:
    stamped = _CURRENT + f" {PRECISION_GUARDS_POLICY_MARKER}."
    assert _gate(_gate_candidate(stamped)) is True
    assert _gate(_gate_candidate(_CURRENT)) is False
    predating = stamped.replace(
        "Human review", f"{CATALOG_ALBUM_PREDATES_RECORDING_MARKER}. Human review"
    )
    assert _gate(_gate_candidate(predating)) is False


def _mb_release(group: str, year: str, *, primary: str = "Album", secondary=(), status="Official"):
    return SimpleNamespace(
        release_group_id=group,
        release_group_first_release_date=year,
        date=year,
        primary_type=primary,
        secondary_types=tuple(secondary),
        status=status,
    )


def _web(year: str | None, group: str | None = "walking") -> SimpleNamespace:
    return SimpleNamespace(release_date=year, musicbrainz_release_group_id=group)


def test_catalog_album_years_before_the_recordings_first_studio_album_is_flagged() -> None:
    # Marc Cohn "Turn On Your Radio": Apple's "Walking in Memphis" collection dated 1991.
    cohn = SimpleNamespace(
        releases=(_mb_release("daze", "1998"), _mb_release("daze", "1998-06-02"))
    )
    assert _catalog_album_predates_recording_albums(cohn, _web("1991-03-21")) is True
    # Within two years, or the recording is on the catalog's own group: not flagged.
    assert _catalog_album_predates_recording_albums(cohn, _web("1996")) is False
    on_group = SimpleNamespace(releases=(*cohn.releases, _mb_release("walking", "2003")))
    assert _catalog_album_predates_recording_albums(on_group, _web("1991")) is False
    # Only compilations (Otis Spann's 1960s sides) or bootlegs: nothing contradicts the catalog.
    compilations = SimpleNamespace(
        releases=(
            _mb_release("best", "1998", secondary=("Compilation",)),
            _mb_release("boot", "1998", status="Bootleg"),
            _mb_release("single", "1998", primary="Single"),
        )
    )
    assert _catalog_album_predates_recording_albums(compilations, _web("1963")) is False
    assert _catalog_album_predates_recording_albums(cohn, _web(None)) is False


@pytest.mark.parametrize(
    ("candidate", "catalog", "conflict"),
    [
        ((1994, 3, 15), (1995, 3, 14), True),  # A Boy Named Goo: 364 days later
        ((1994, 3, 15), (1995, 3, 20), False),  # a year and five days: a reissue
        ((1994, 3), (1995, 3), False),  # same month a year on, days unknown: a reissue
        ((1994, 3), (1995, 4), False),
        ((1994, 8, 12), (1995, 2, 27), True),  # Sex & Violins (unchanged)
        ((1994,), (1995,), True),
        ((1994,), (1996,), False),
        ((1995, 3, 14), (1994, 3, 15), True),  # an earlier catalog year always conflicts
    ],
)
def test_catalog_date_conflict_compares_full_dates_by_day(
    candidate: tuple[int, ...], catalog: tuple[int, ...], conflict: bool
) -> None:
    assert _catalog_date_conflicts(candidate, catalog) is conflict


@pytest.mark.parametrize(
    ("current", "proposed", "written"),
    [
        ("The Bangles", "Bangles", "The Bangles"),
        ("Reverend Horton Heat", "The Reverend Horton Heat", "Reverend Horton Heat"),
        ("The Four Aces", "Four Aces", "The Four Aces"),
        ("SweatHog", "Sweathog", "Sweathog"),  # same name: take the provider's spelling
        ("J․ Blackfoot", "J. Blackfoot", "J. Blackfoot"),  # noqa: RUF001 (one-dot leader tag)
        ("LL Cool J Feat. Timbaland", "LL Cool J", "LL Cool J"),
        (None, "Bangles", "Bangles"),
        ("Various Artists", "The Who", "The Who"),
    ],
)
def test_the_file_keeps_its_leading_article_form(
    current: str | None, proposed: str, written: str
) -> None:
    assert _current_article_form(current, proposed) == written


def test_article_folded_comparison() -> None:
    assert _without_article("The Bangles") == _without_article("Bangles") == "bangles"
    assert _without_article("Theatre of Tragedy") == "theatre of tragedy"

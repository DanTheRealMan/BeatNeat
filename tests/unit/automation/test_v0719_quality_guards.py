"""v0.7.19 Full Auto guards from a proposal review: album dates, titles, soundtrack originals.

The review covered a sample of 1,000 Full Auto proposals; the index of each reproduced track
is given. Everything runs on the synthetic UAT seed and never touches a provider.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import (
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_YEAR_CORROBORATED_MARKER,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _date_is_precision_of,
    _full_auto_disputed_album_year,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)

_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


def _with(*markers: str) -> str:
    return _CANONICAL.replace("Human review", "; ".join(markers) + ". Human review")


def _seed(tmp_path: Path, name: str, *, evidence: tuple[str, ...] = (), **changes: object):
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.title = "Synthetic Verified Titel"
        inventory.album = "Synthetic Source Album"
        inventory.date = "2003"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = "Synthetic Verified Title"
        candidate.artist = inventory.artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US · Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
        for summary in evidence:
            session.add(
                CandidateEvidenceModel(
                    candidate_id=candidate.id,
                    source="MusicBrainz",
                    kind=(
                        "release_chronology"
                        if "release-group" in summary
                        else "original_album_web_search"
                    ),
                    supports=True,
                    weight=0.9,
                    summary=summary,
                    source_url=None,
                    retrieved_at=datetime(2026, 9, 29, tzinfo=UTC),
                )
            )
    return seeded, service


def _select(seeded, service):
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()
    return item, release_preserved, locked


# ---- guard 1: an album change never keeps the replaced album's date --------------------------


def test_album_change_with_a_disputed_date_is_held_without_a_corroborated_year(
    tmp_path: Path,
) -> None:
    """#634 Drowning Pool "Shame": Saw IV (2007-10-23) -> Full Circle, dated 2007-07-24 by
    MusicBrainz and 2008-05-13 by a catalog. v0.7.18 wrote Full Circle with Saw IV's date."""

    seeded, service = _seed(
        tmp_path, "dateconf-hold", candidate__query_summary=_with(CATALOG_DATE_CONFLICT_MARKER)
    )
    item, release_preserved, _locked = _select(seeded, service)

    # The confident title correction is still written; the album change waits for Review.
    tags = inspect_media(seeded.source_path).metadata
    assert item is not None and release_preserved is True
    assert item.proposed_title == "Synthetic Verified Title"
    assert item.proposed_album == tags.album
    assert item.proposed_date == tags.date


def test_album_change_with_a_disputed_date_and_nothing_else_is_a_release_hold(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(
        tmp_path,
        "dateconf-nothing",
        inventory__title="Synthetic Verified Title",
        candidate__query_summary=_with(CATALOG_DATE_CONFLICT_MARKER),
    )
    try:
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == {"reason": "original_album_date_unverified"}


def test_album_change_with_a_corroborated_year_writes_that_year(tmp_path: Path) -> None:
    """#320 ZZ Top: Tejas 1976-11-29 (MusicBrainz and Apple) against 1977 elsewhere. The album
    is written with 1976, never with Chrome, Smoke & BBQ's 2003-10-14."""

    seeded, service = _seed(
        tmp_path,
        "dateconf-year",
        candidate__query_summary=_with(
            CATALOG_DATE_CONFLICT_MARKER, CATALOG_YEAR_CORROBORATED_MARKER
        ),
    )
    item, release_preserved, locked = _select(seeded, service)

    assert item is not None and release_preserved is False
    assert item.proposed_album == "Canonical Original Album"
    assert item.proposed_date == "1977"
    assert locked == []  # the year was written, not kept


def test_disputed_album_year_and_date_precision_helpers() -> None:
    class Candidate:
        original_release_date = "1976-11-29"
        release_date = "1976-11-29"
        query_summary = _with(CATALOG_DATE_CONFLICT_MARKER, CATALOG_YEAR_CORROBORATED_MARKER)

    assert _full_auto_disputed_album_year(Candidate()) == "1976"  # type: ignore[arg-type]
    Candidate.query_summary = _with(CATALOG_DATE_CONFLICT_MARKER)
    assert _full_auto_disputed_album_year(Candidate()) is None  # type: ignore[arg-type]
    assert _date_is_precision_of("1976", "1976-11-29")
    assert _date_is_precision_of("1976-11", "1976-11-29")
    assert not _date_is_precision_of("1977", "1976-11-29")
    assert not _date_is_precision_of("1976-11-29", "1976-11-29")


# ---- guard 2: a damaging research title is kept at the file's own title ------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("Then Came You", "Then Came You (Quad)"),  # 212
        ("Kick Out The Jams", "Kick Out the Jams (MC5 Cover clean)"),  # 518
        ("Just My Imagination (Running Away with Me)", "Just My Imagination"),  # 999
    ],
)
def test_strong_evidence_keeps_a_damaged_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, current: str, proposed: str
) -> None:
    # The synthetic seed is "Synthetic Source.mp3"; a file named for another song than its tags
    # is held unless the fingerprint confirms the proposal (0.7.23). This file is named for its
    # own song.
    monkeypatch.setattr(automation_module, "filename_title_hint", lambda _path: current)
    seeded, service = _seed(tmp_path, "title", inventory__title=current, candidate__title=proposed)
    item, release_preserved, locked = _select(seeded, service)

    # The release is proven and written; the title stays the file's own.
    assert item is not None and release_preserved is False
    assert item.proposed_album == "Canonical Original Album"
    assert item.proposed_title == inspect_media(seeded.source_path).metadata.title
    assert locked == ["title"]


# ---- guard 3: a song first released on a soundtrack keeps it -----------------------------------


def _soundtrack_seed(tmp_path: Path, name: str, *, evidence: tuple[str, ...], **changes: object):
    values: dict[str, object] = {
        "inventory__title": "Synthetic Verified Title",
        "inventory__album": "Any Given Sunday: Music From The Motion Picture",
        "inventory__album_artist": "Various Artists",
        "inventory__date": "2000-01-04",
        "candidate__album": "Let's Get Ready",
        "candidate__release_date": None,
        "candidate__original_release_date": "2000",
    }
    return _seed(tmp_path, name, evidence=evidence, **{**values, **changes})


def test_the_files_earlier_soundtrack_keeps_the_release(tmp_path: Path) -> None:
    """#779 Mystikal "Jump" was strong in 0.7.18: Any Given Sunday (2000-01-04) -> Let's Get
    Ready, whose written date a catalog had reduced to 2000; its release group dates 2000-09-26."""

    seeded, service = _soundtrack_seed(
        tmp_path,
        "soundtrack",
        evidence=("Release r date unknown; release-group first release 2000-09-26. Exact ...",),
    )
    try:
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert held.value.classification == {"reason": "soundtrack_source_predates_album"}


def test_an_earlier_soundtrack_still_lets_a_confident_title_through(tmp_path: Path) -> None:
    seeded, service = _soundtrack_seed(
        tmp_path,
        "soundtrack-title",
        evidence=("Release r date unknown; release-group first release 2000-09-26. Exact ...",),
        inventory__title="Synthetic Verified Titel",
    )
    item, release_preserved, _locked = _select(seeded, service)

    assert item is not None and release_preserved is True
    assert item.proposed_title == "Synthetic Verified Title"
    assert item.proposed_album == inspect_media(seeded.source_path).metadata.album


def test_an_album_that_came_before_the_soundtrack_is_still_written(tmp_path: Path) -> None:
    """#402 Mundy "To You I Bestow": Jelly Legs (1996-10-14 by Apple) before Romeo + Juliet
    (1996-10-29). The catalog's date orders the MusicBrainz year-only album first."""

    seeded, service = _soundtrack_seed(
        tmp_path,
        "album-first",
        evidence=(
            "Release r date 1996; release-group first release 1996. Exact ...",
            "Structured catalog data identifies the song. The album's sourced original "
            "release date is 1996-10-14. The relationship remains reviewable.",
        ),
        inventory__album="William Shakespeare's Romeo + Juliet (Music From The Motion Picture)",
        inventory__date="1996-10-29",
        candidate__album="Jelly Legs",
        candidate__original_release_date="1996",
    )
    item, release_preserved, _locked = _select(seeded, service)

    assert item is not None and release_preserved is False
    assert item.proposed_album == "Jelly Legs"

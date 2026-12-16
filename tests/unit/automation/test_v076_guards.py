"""v0.7.6 guards on confident-field writes: doubtful titles, credit styling, blank Plex fields."""

from pathlib import Path

import pytest
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.deep_research_service import _current_article_form
from beatneat.application.proposal_quality import (
    credit_differs_only_in_style,
    research_title_in_doubt,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService, _blank_plex_release_fields
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


@pytest.mark.parametrize(
    ("current", "proposed", "album", "doubt"),
    [
        ("Pink Cadillac", "Pink Cadillac (Turbo mix)", "Everlasting", True),
        ("From the Beginning", "From the Beginning (5.1 mix)", "Trilogy", True),
        ("Shout, Part I", "Shout, Part II", "Shout!", True),
        (
            "Stranger In Paradise",
            "Strangers in Paradise",
            'The Gang That Sang "Heart of My Heart" / Stranger in Paradise',
            True,
        ),
        ("Hold On! I'm Comin'", "Hold On, I’m Coming", "Hold On, I’m Comin’", True),  # noqa: RUF001
        ("Goin' Out Of My Head", "Medley: Goin' Out of My Head", "Collectors Series", True),
        ("Semi-Charred Life", "Semi-Charmed Life", "Third Eye Blind", False),
        ("Bad Fish", "Badfish", "40 oz. to Freedom", False),
        (
            "House of the Rising Sun",
            "The House of the Rising Sun",
            "The House of the Rising Sun",
            False,
        ),
        ("Take On Me", "Take on Me", "Hunting High and Low", False),
        (None, "Anything", None, False),
    ],
)
def test_research_title_in_doubt(
    current: str | None, proposed: str, album: str | None, doubt: bool
) -> None:
    assert research_title_in_doubt(current, proposed, album) is doubt


@pytest.mark.parametrize(
    ("current", "proposed", "style_only"),
    [
        ("Huey Lewis & The News", "Huey Lewis and the News", True),
        ("Bill Medley & Jennifer Warnes", "Bill Medley and Jennifer Warnes", True),
        ("The Bangles", "Bangles", True),
        ("SweatHog", "Sweathog", False),
        ("Bobby Day", "Thurston Harris", False),
        ("The Four Aces", "The Four Aces", False),
    ],
)
def test_credit_styling(current: str, proposed: str, style_only: bool) -> None:
    assert credit_differs_only_in_style(current, proposed) is style_only


def test_research_keeps_the_library_credit_styling() -> None:
    assert _current_article_form("Huey Lewis & The News", "Huey Lewis and the News") == (
        "Huey Lewis & The News"
    )
    assert _current_article_form("SweatHog", "Sweathog") == "Sweathog"


def test_blank_plex_release_fields_are_the_only_ones_filled() -> None:
    item = {
        "differences": {
            "album": ["Rock & Roll Greatest Hits, Volume 3", "[Unknown Album]"],
            "album_artist": ["Thurston Harris", "Various Artists"],
            "date": ["1999", None],
            "title": ["Little Bitty Pretty One", "Little Bitty Pretty 1"],
        }
    }
    # Album Artist is never filled: Plex's owner for "Various Artists" is the track artist.
    assert _blank_plex_release_fields(item) == {"album", "date"}
    assert _blank_plex_release_fields({"differences": None}) == set()


def _seed(tmp_path: Path, name: str, **changes: object):
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.album = "Synthetic Source Album"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist = inventory.artist
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US · Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


def test_proven_album_is_written_but_a_doubtful_title_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Four Aces pattern: a recording typo that the release's own title refutes.
    # The synthetic seed is "Synthetic Source.mp3"; a file named for another song than its tags
    # is held unless the fingerprint confirms the proposal (0.7.23). This file is named for its
    # own song.
    monkeypatch.setattr(automation_module, "filename_title_hint", lambda _p: "Stranger In Paradise")
    seeded, service = _seed(
        tmp_path,
        "v076-title",
        inventory__title="Stranger In Paradise",
        candidate__title="Strangers in Paradise",
        candidate__album="The Gang That Sang Heart of My Heart / Stranger in Paradise",
    )
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert item is not None and release_preserved is False
    assert item.proposed_album == "The Gang That Sang Heart of My Heart / Stranger in Paradise"
    assert item.proposed_title == inspect_media(seeded.source_path).metadata.title
    assert locked == ["title"]

"""v0.7.33 Full Auto: the identity route keeps the act's name the file's release carries.

Examples from a review (research on v0.7.32), identity route (the release is kept, only the
credit was written): #360 "You Keep Me Hangin' On" (the 1966 single, credited to The Supremes) ->
"Diana Ross and The Supremes", #917 "Indian Reservation" (1971, The Raiders) -> "Paul Revere &
The Raiders", #378 "P!Nk" -> "Pink". Each filename named the new credit, so the artist gate passed;
the credit then split the act in Plex from the rest of its release.

Since 0.7.33 a credit that renames the same act (``credit_renames_act``: more than case,
punctuation, diacritics, "&"/"and", a leading "The" or a featured credit) is written on the
identity route only when the file's own release carries it: its album artist tag, or a proposal
of the file's own album. Everything runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

from beatneat.application.proposal_quality import (
    credit_renames_act,
    credits_name_same_act_or_restyle,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import (
    AutomationService,
    _full_auto_identity_credit_rename_unproven,
)
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository

_APOSTROPHE = "\N{RIGHT SINGLE QUOTATION MARK}"
_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required. release-rules policy v1."
)


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("The Supremes", "Diana Ross and The Supremes"),
        ("The Raiders", "Paul Revere & The Raiders"),
        ("P!Nk", "Pink"),
        ("P!nk", "Pink"),
        # Spelt numbers name the act otherwise in Plex: the 1996 album is credited "Matchbox 20".
        ("Matchbox 20", "Matchbox Twenty"),
        ("Wings", "Paul McCartney & Wings"),
        ("Hall & Oates", "Daryl Hall & John Oates"),
        ("The Jimi Hendrix Experience", "Jimi Hendrix"),
    ],
)
def test_the_same_act_renamed(current: str, proposed: str) -> None:
    assert credit_renames_act(current, proposed)
    assert credits_name_same_act_or_restyle(current, proposed)


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("Beatles", "The Beatles"),
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("Booker T. & the MG's", "Booker T. & The M.G.'s"),
        ("blink-182", "Blink 182"),
        ("Toby Keith Feat. Willie Nelson", "Toby Keith"),
        ("Sean Paul", "Sean Paul feat. Sasha"),
        ("Beyonce", "Beyonc\N{LATIN SMALL LETTER E WITH ACUTE}"),
        ("SWEATHOG", "Sweathog"),
    ],
)
def test_style_case_and_featured_credits_are_no_rename(current: str, proposed: str) -> None:
    assert not credit_renames_act(current, proposed)


def test_another_act_or_no_act_is_not_a_rename_of_the_files_act() -> None:
    assert credit_renames_act("Elvis Presley", "Elvis Costello")
    assert not credits_name_same_act_or_restyle("Elvis Presley", "Elvis Costello")
    assert not credits_name_same_act_or_restyle("Various Artists", "The Supremes")
    assert not credits_name_same_act_or_restyle(None, "The Supremes")


def _candidate(artist: str, album: str) -> Any:
    return SimpleNamespace(artist=artist, album=album)


def test_the_files_own_release_proves_a_rename() -> None:
    # #360: the 1966 single is the file's release; research proposes a 1967 album's credit.
    assert _full_auto_identity_credit_rename_unproven(
        "The Supremes",
        _candidate("Diana Ross and The Supremes", "The Supremes Sing Holland-Dozier-Holland"),
        current_album=f"You Keep Me Hangin{_APOSTROPHE} On",
        current_album_artist="The Supremes",
    )
    # The album artist tag (the release's credit) carries the new name.
    assert not _full_auto_identity_credit_rename_unproven(
        "Wings",
        _candidate("Paul McCartney & Wings", "Band on the Run"),
        current_album="Wings Greatest",
        current_album_artist="Paul McCartney and Wings",
    )
    # Research proposes the file's own album: its credit is that release's.
    assert not _full_auto_identity_credit_rename_unproven(
        "Matchbox 20",
        _candidate("Matchbox Twenty", "Yourself or Someone Like You"),
        current_album="Yourself Or Someone Like You",
        current_album_artist="Matchbox 20",
    )
    # A "Various Artists" album artist proves nothing.
    assert _full_auto_identity_credit_rename_unproven(
        "The Raiders",
        _candidate("Paul Revere & The Raiders", "Indian Reservation"),
        current_album="Billboard Top 100 of 1971",
        current_album_artist="Various Artists",
    )
    # A MusicBrainz alias of the act counts as the same act ("John Cougar").
    assert _full_auto_identity_credit_rename_unproven(
        "John Cougar",
        _candidate("John Mellencamp", "Chestnut Street Incident"),
        current_album="American Fool",
        current_album_artist="John Cougar",
        credits_another_act=lambda _current, _proposed: False,
    )
    assert not _full_auto_identity_credit_rename_unproven(
        "John Cougar",
        _candidate("John Mellencamp", "Chestnut Street Incident"),
        current_album="American Fool",
        current_album_artist="John Cougar",
    )


# ---- Full Auto on the synthetic seed ----------------------------------------------------------


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    tags = ID3(path)
    for frame, name in (
        (TIT2, "title"),
        (TPE1, "artist"),
        (TPE2, "album_artist"),
        (TALB, "album"),
        (TDRC, "date"),
    ):
        if name in frames:
            tags.setall(frame.__name__, [frame(encoding=3, text=[frames[name]])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.size_bytes = stat.st_size
        record.modified_time_ns = stat.st_mtime_ns
        for name, value in frames.items():
            setattr(record, name, value)


def _seed(
    tmp_path: Path,
    name: str,
    filename: str,
    *,
    tags: dict[str, str],
    proposed_artist: str,
    proposed_album: str,
) -> tuple[Path, AutomationService]:
    """The identity route: the proposed release is unproven, so only the credit may be written."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={
            "full_auto_moderate_evidence": "apply_confident_fields",
            "featured_artist_policy": "primary_only",
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name(filename)
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        assert inventory is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
    _retag(service, renamed, **tags)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = tags["title"]
        candidate.artist = proposed_artist
        candidate.album = proposed_album
        candidate.album_artist = None
        candidate.release_date = "1967-01-23"
        candidate.original_release_date = "1967-01-23"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.10
        candidate.confidence_score = 0.98
        candidate.genre = None
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
    return renamed, service


def _identity(path: Path, service: AutomationService) -> tuple[Any, Any, list[str]]:
    try:
        item, release_preserved = service._full_auto_review_selection(path)
        assert item is not None and item.review_state == "approved"
        assert release_preserved is True  # the identity route: the release is kept
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                path, item.top_candidate_id
            )
        locked = service._full_auto_locked_fields(item)
    finally:
        service.close()
    return item, decision, locked


def test_the_supremes_single_keeps_its_credit(tmp_path: Path) -> None:
    """#360: the filename's "Diana Ross & the Supremes" is a later chart listing's name."""

    path, service = _seed(
        tmp_path,
        "supremes",
        "023 - Diana Ross & the Supremes - You Keep Me Hangin On.mp3",
        tags={
            "title": f"You Keep Me Hangin{_APOSTROPHE} On",
            "artist": "The Supremes",
            "album_artist": "The Supremes",
            "album": f"You Keep Me Hangin{_APOSTROPHE} On",
            "date": "1966-10-12",
        },
        proposed_artist="Diana Ross and The Supremes",
        proposed_album="The Supremes Sing Holland-Dozier-Holland",
    )

    item, decision, locked = _identity(path, service)

    assert item.proposed_artist == "The Supremes"
    assert decision is not None and decision.proposed_artist == "The Supremes"
    assert "artist" in locked


@pytest.mark.parametrize(
    ("filename", "current", "album_artist", "album", "proposed"),
    [
        # #917
        (
            "Paul Revere & The Raiders - Indian Reservation-Copy(1).mp3",
            "The Raiders",
            "The Raiders",
            "Indian Reservation",
            "Paul Revere & The Raiders",
        ),
        # #378
        ("Pink - Just Like a Pill-Copy(1).mp3", "P!Nk", "P!nk", "M!Ssundaztood", "Pink"),
    ],
)
def test_other_renames_keep_the_files_credit(
    tmp_path: Path, filename: str, current: str, album_artist: str, album: str, proposed: str
) -> None:
    title = filename.split(" - ", 1)[1].removesuffix("-Copy(1).mp3")
    path, service = _seed(
        tmp_path,
        "rename",
        filename,
        tags={
            "title": title,
            "artist": current,
            "album_artist": album_artist,
            "album": album,
            "date": "1971",
        },
        proposed_artist=proposed,
        proposed_album="Another Album",
    )

    item, _decision, locked = _identity(path, service)

    assert item.proposed_artist == current
    assert "artist" in locked


def test_the_album_artist_tag_proves_the_new_credit(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "wings",
        "Paul Mccartney & Wings - Band on the Run-Copy(1).mp3",
        tags={
            "title": "Band on the Run",
            "artist": "Wings",
            "album_artist": "Paul McCartney & Wings",
            "album": "Wings Greatest",
            "date": "1978",
        },
        proposed_artist="Paul McCartney & Wings",
        proposed_album="Band on the Run",
    )

    item, _decision, locked = _identity(path, service)

    assert item.proposed_artist == "Paul McCartney & Wings"
    assert "artist" not in locked


def test_a_proposal_of_the_files_own_album_proves_the_new_credit(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "matchbox",
        "Matchbox Twenty - 02 - Long Day.mp3",
        tags={
            "title": "Long Day",
            "artist": "Matchbox 20",
            "album_artist": "Matchbox 20",
            "album": "Yourself Or Someone Like You",
            "date": "1996",
        },
        proposed_artist="Matchbox Twenty",
        proposed_album="Yourself or Someone Like You",
    )

    item, _decision, locked = _identity(path, service)

    assert item.proposed_artist == "Matchbox Twenty"
    assert "artist" not in locked


def test_a_dropped_featured_credit_is_still_written(tmp_path: Path) -> None:
    """0.7.20's featured-artist policy is no rename of the act."""

    path, service = _seed(
        tmp_path,
        "featured",
        "Toby Keith - Beer for My Horses.mp3",
        tags={
            "title": "Beer for My Horses",
            "artist": "Toby Keith Feat. Willie Nelson",
            "album_artist": "Various Artists",
            # 0.7.69: not a chart series, which the identity route no longer keeps.
            "album": "Country Road Favorites",
            "date": "2003",
        },
        proposed_artist="Toby Keith",
        proposed_album="Unleashed",
    )

    item, _decision, locked = _identity(path, service)

    assert item.proposed_artist == "Toby Keith"
    assert "artist" not in locked

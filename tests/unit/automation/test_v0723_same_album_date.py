"""v0.7.23 Full Auto from a proposal review: same-album original dates and sequel titles.

31 of 3,000 reviewed Various Artists rows proposed exactly the file's album with its original
release date, years before the file's reissue or remaster date; the identity-only route kept the
reissue date and a reviewer supplied each date by hand. Research also proposed later recordings
titled as sequels ("88 Lines About 44 Women 2", "Stone Free Again") whose title the identity route
wrote. Everything runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.proposal_quality import (
    research_title_in_doubt,
    sequel_title_in_doubt,
)
from beatneat.application.release_policy import (
    BONUS_EDITION_TRACK_MARKER,
    CATALOG_DATE_CONFLICT_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    LATER_REMAKE_MARKER,
    LIVE_SOURCE_MARKER,
    ORIGINAL_TRACKLIST_PROVEN_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    REMIX_SOURCE_MARKER,
    RETAINED_ORIGINAL_DATE_MARKER,
    SAME_ALBUM_ORIGINAL_DATE_REASON,
    UNDATED_EDITION_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _full_auto_same_album_original_date,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

# A proposal reused from an earlier run of the exact source (production marker RETAINED).
_RETAINED = (
    "Deep Research retained canonical primary Album release context from the exact current "
    "source snapshot ahead of weaker collection or soundtrack context (original-album "
    "verification v18); precision-guards policy v1. Human review remains required."
)
# Fresh research on the act's primary album.
_FRESH = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18), canonical primary Album release context; "
    "precision-guards policy v1. Human review remains required."
)
# Fresh research without any canonical-album statement.
_PLAIN = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_ORIGINAL = "1976-03-26"
_ARTWORK = b"\x89PNG\r\n\x1a\nsynthetic-original-artwork"


def _with(summary: str, *markers: str) -> str:
    return summary.replace("Human review", "; ".join(markers) + ". Human review")


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    """Give the seed file these tags and record them as the scanned inventory."""

    tags = ID3(path)
    for frame, name in ((TIT2, "title"), (TALB, "album"), (TDRC, "date")):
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
    *,
    album: str = "Jailbreak",
    title: str = "Synthetic Verified Title",
    date: str = "1990",
    **changes: object,
) -> tuple[Any, AutomationService]:
    """Thin Lizzy "Jailbreak": the file's own album tagged with its 1990 CD reissue date."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    _retag(service, seeded.source_path, title=title, album=album, date=date)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = title
        candidate.artist = inventory.artist
        candidate.album = album
        candidate.release_date = _ORIGINAL
        candidate.original_release_date = _ORIGINAL
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        # Below the release route's 0.48: the release proof fails, as it did in production.
        candidate.release_confidence_score = 0.40
        candidate.confidence_score = 0.98
        candidate.genre = "Hard Rock"
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = _RETAINED
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
    return seeded, service


def _select(seeded: Any, service: AutomationService) -> tuple[Any, bool, list[str], str | None]:
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
        reason = (
            None if item is None or not release_preserved else service._full_auto_date_reason(item)
        )
    finally:
        service.close()
    return item, release_preserved, locked, reason


def _assert_date_written(
    item: Any, release_preserved: bool, locked: list[str], reason: Any
) -> None:
    assert item is not None and item.review_state == "approved"
    assert release_preserved is True  # album, album artist and cover stay
    assert item.proposed_album == "Jailbreak"
    assert item.proposed_date == _ORIGINAL
    assert item.proposed_genre == "Synthetic"  # the researched "Hard Rock" is not written
    assert "date" not in locked and "genre" in locked
    assert reason == SAME_ALBUM_ORIGINAL_DATE_REASON


def _assert_date_kept(item: Any, reason: Any) -> None:
    assert item is None or item.proposed_date in {None, "1990"}
    assert reason is None


# ---- Task A: positives -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "summary",
    [
        # Fool For The City 2007 -> 1975 (RETAINED).
        pytest.param(_RETAINED, id="retained"),
        pytest.param(_FRESH, id="fresh-canonical"),
        # Leftoverture 2001 -> 1976 (DATE-REDUCED RETAINED).
        pytest.param(_with(_RETAINED, DATE_PRECISION_REDUCED_MARKER), id="date-reduced"),
    ],
)
def test_canonical_album_context_writes_the_same_albums_original_date(
    tmp_path: Path, summary: str
) -> None:
    seeded, service = _seed(tmp_path, "canonical", candidate__query_summary=summary)
    _assert_date_written(*_select(seeded, service))


@pytest.mark.parametrize(
    "markers",
    [
        pytest.param((EXACT_CATALOG_VERSION_MARKER,), id="ver"),
        pytest.param((EXACT_CATALOG_TRACK_MARKER,), id="track"),
        pytest.param(
            (
                EXACT_CATALOG_VERSION_MARKER,
                EXACT_CATALOG_TRACK_MARKER,
                ORIGINAL_TRACKLIST_PROVEN_MARKER,
            ),
            id="ver-track-tl-proven",
        ),
    ],
)
def test_exact_catalog_version_or_track_proves_the_original_album(
    tmp_path: Path, markers: tuple[str, ...]
) -> None:
    """Jailbreak 1990 -> 1976 and Midnight Special 1989 -> 1961 carried VER TRACK; Gimme Some
    Lovin' 2001 -> 1967 carried VER TRACK TL-PROVEN."""

    seeded, service = _seed(tmp_path, "catalog", candidate__query_summary=_with(_PLAIN, *markers))
    _assert_date_written(*_select(seeded, service))


def test_reused_album_original_date_answers_the_later_edition_membership_hold(
    tmp_path: Path,
) -> None:
    """0.7.22's marker: the reused proposal's release is a 2007 reissue, and MusicBrainz dates
    the same album's first edition, which carries the song, 1976 (Carla Thomas "Gee Whiz")."""

    seeded, service = _seed(
        tmp_path,
        "retained-original-date",
        candidate__release_date="2007-05-01",
        candidate__query_summary=_with(_RETAINED, RETAINED_ORIGINAL_DATE_MARKER),
    )
    _assert_date_written(*_select(seeded, service))


def test_the_original_date_is_the_only_change_needed(tmp_path: Path) -> None:
    """The title and artist already agree: the date alone makes the identity-only approval."""

    seeded, service = _seed(tmp_path, "date-only")
    item, release_preserved, _locked, _reason = _select(seeded, service)
    assert item is not None and release_preserved is True
    assert item.proposed_title == item.current_title
    assert item.proposed_artist == item.current_artist


# ---- Task A: one negative per blocker ----------------------------------------------------------


@pytest.mark.parametrize(
    "marker",
    [
        # Saturday Night Special 2009 -> 1975, Moontan 2021 -> 1973, Funky Kingston 1975 -> 1973.
        pytest.param(BONUS_EDITION_TRACK_MARKER, id="bonus"),
        pytest.param(LATER_ALBUM_BONUS_TRACK_MARKER, id="later-disc"),
        pytest.param(UNDATED_EDITION_MARKER, id="undated"),
        pytest.param(CATALOG_DATE_CONFLICT_MARKER, id="dateconf"),
        # Welcome To The Pleasuredome 2000 -> 1984 (BONUS FP-DISAGREES).
        pytest.param(FINGERPRINT_DISAGREES_MARKER, id="fp-disagrees"),
        pytest.param(LATER_REMAKE_MARKER, id="remake"),
        pytest.param(LIVE_SOURCE_MARKER, id="live-source"),
        pytest.param(REMIX_SOURCE_MARKER, id="remix-source"),
        pytest.param(VA_ORIGINAL_MARKER, id="va-original"),
    ],
)
def test_a_blocking_marker_keeps_the_files_date(tmp_path: Path, marker: str) -> None:
    seeded, service = _seed(
        tmp_path,
        "blocked",
        # 0.7.77: researched under the release rules (a VA original saved before them is held as
        # research_predates_release_rules).
        candidate__query_summary=_with(
            _RETAINED, EXACT_CATALOG_TRACK_MARKER, marker, RELEASE_RULES_POLICY_MARKER
        ),
    )
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


@pytest.mark.parametrize(
    "album",
    [
        "Live at Leeds",
        "Greatest Mixes",
        "The Very Best of Kansas",
        "Jailbreak (Deluxe Edition)",
        "Leftoverture (Remastered)",
    ],
)
def test_a_live_remix_compilation_or_later_edition_album_keeps_its_date(
    tmp_path: Path, album: str
) -> None:
    seeded, service = _seed(tmp_path, "album", album=album)
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


def test_a_various_artists_album_keeps_its_date(tmp_path: Path) -> None:
    # Below 0.95 the canonical-primary release route does not take the contextual album, so
    # the identity route decides; a Various Artists release is a compilation edition.
    seeded, service = _seed(
        tmp_path,
        "album-va",
        inventory__album_artist="Various Artists",
        candidate__recording_confidence_score=0.90,
    )
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


def test_a_recording_linked_only_to_a_later_edition_keeps_the_date(tmp_path: Path) -> None:
    """Without proof that the first edition carried the song, it may be a reissue bonus track."""

    seeded, service = _seed(
        tmp_path,
        "later-edition",
        candidate__release_date="2007-05-01",
        candidate__query_summary=_RETAINED,
    )
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


def test_without_canonical_album_proof_the_date_is_kept(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "no-proof", candidate__query_summary=_PLAIN)
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


@pytest.mark.parametrize("date", ["1976", "1975"])
def test_a_date_that_is_not_earlier_is_not_written(tmp_path: Path, date: str) -> None:
    seeded, service = _seed(tmp_path, "not-earlier", date=date)
    item, _preserved, _locked, reason = _select(seeded, service)
    assert reason is None
    assert item is None or item.proposed_date == date


def test_another_album_keeps_the_identity_route_locks(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "other-album", candidate__album="Johnny the Fox")
    item, release_preserved, locked, reason = _select(seeded, service)
    assert item is not None and release_preserved is True
    assert item.proposed_album == "Jailbreak" and item.proposed_date == "1990"
    assert {"album", "date"} <= set(locked)
    assert reason is None


def test_hold_track_mode_writes_no_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeded, service = _seed(tmp_path, "hold-track")
    settings = service._settings().model_copy(update={"full_auto_moderate_evidence": "hold_track"})
    monkeypatch.setattr(service, "_settings", lambda: settings)
    item, _preserved, _locked, reason = _select(seeded, service)
    _assert_date_kept(item, reason)


def test_same_album_original_date_helper_needs_every_condition() -> None:
    class Candidate:
        provider = "musicbrainz-deep-research"
        provider_release_id = "release-id"
        release_group_id = "release-group-id"
        album = "Ocean Rain"
        release_date = "1984-05-04"
        original_release_date = "1984-05-04"
        edition = "GB \N{MIDDLE DOT} Official"
        query_summary = _with(_RETAINED, EXACT_CATALOG_VERSION_MARKER)

    def date(**overrides: str | None) -> str | None:
        values: dict[str, str | None] = {
            "current_album": "Ocean Rain",
            "current_album_artist": "Echo & the Bunnymen",
            "current_date": "2008",
        }
        values.update(overrides)
        return _full_auto_same_album_original_date(Candidate(), **values)  # type: ignore[arg-type]

    assert date() == "1984-05-04"
    assert date(current_album="ocean  rain") == "1984-05-04"  # the same album, normalized
    assert date(current_date=None) is None  # no tagged year to compare
    assert date(current_album="Porcupine") is None
    Candidate.edition = "GB \N{MIDDLE DOT} Bootleg"
    assert date() is None
    Candidate.edition = "GB \N{MIDDLE DOT} Official"
    Candidate.provider = "acoustid+musicbrainz"
    assert date() is None


# ---- preview == apply --------------------------------------------------------------------------


class _NoArtwork:
    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def _full_auto(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    plex_scopes: list[dict[str, set[str]] | None],
) -> dict[str, Any]:
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)

    def capture_plex(**kwargs: Any) -> None:
        plex_scopes.append(kwargs.get("restricted_fields_by_path"))

    monkeypatch.setattr(service, "_automatic_plex_after_full_auto", capture_plex)
    preview = service.preview_full_auto([seeded.source_path])
    return service.execute_full_auto(
        [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
    )


def test_the_route_full_auto_selects_is_the_route_it_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The later-edition RETAINED case (membership hold answered by the marker): the selection a
    preview reads, its replay, and the executed write agree on every field."""

    changes = {
        "candidate__release_date": "2007-05-01",
        "candidate__query_summary": _with(_RETAINED, RETAINED_ORIGINAL_DATE_MARKER),
    }
    # The route as a preview sees it, and again on a replay of the saved approval.
    seeded, service = _seed(tmp_path, "consistency-preview", **changes)
    try:
        selected, preserved = service._full_auto_review_selection(seeded.source_path)
        replayed, replay_preserved = service._full_auto_review_selection(seeded.source_path)
        assert selected is not None and replayed is not None
        assert replayed.review_state == "approved"
        assert (replayed.proposed_date, replay_preserved) == (selected.proposed_date, preserved)
        assert service._full_auto_date_reason(replayed) == SAME_ALBUM_ORIGINAL_DATE_REASON
    finally:
        service.close()

    # The same track executed end to end.
    seeded, service = _seed(tmp_path, "consistency-apply", **changes)
    plex_scopes: list[dict[str, set[str]] | None] = []
    try:
        result = _full_auto(service, seeded, monkeypatch, plex_scopes)
    finally:
        service.close()

    item = result["items"][0]
    assert item["outcome"] == "applied", item
    assert item["release_preserved"] is True
    assert item["date_reason"] == SAME_ALBUM_ORIGINAL_DATE_REASON
    assert item["proposed"]["date"] == selected.proposed_date == _ORIGINAL
    assert any(SAME_ALBUM_ORIGINAL_DATE_REASON in warning for warning in item["warnings"])
    assert result["same_album_original_date_count"] == 1
    target = Path(item.get("target_path") or seeded.source_path)
    written = inspect_media(target).metadata
    assert written.date == _ORIGINAL
    assert written.album == "Jailbreak"
    assert written.genre == "Synthetic"
    assert ID3(target).getall("APIC")[0].data == _ARTWORK  # the cover is kept
    # Plex receives the written date with title and artist, never the kept album or cover.
    scopes = [scope for scope in plex_scopes if scope]
    assert scopes and scopes[-1][normalize_path(target)] == {"title", "artist", "date"}


def test_an_identity_only_write_without_the_route_publishes_no_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "no-route-apply",
        title="Synthetic Verified Titel",
        candidate__title="Synthetic Verified Title",
        candidate__query_summary=_with(_RETAINED, BONUS_EDITION_TRACK_MARKER),
    )
    plex_scopes: list[dict[str, set[str]] | None] = []
    try:
        result = _full_auto(service, seeded, monkeypatch, plex_scopes)
    finally:
        service.close()

    item = result["items"][0]
    assert item["outcome"] == "applied", item
    assert "date_reason" not in item
    assert result["same_album_original_date_count"] == 0
    target = Path(item.get("target_path") or seeded.source_path)
    assert inspect_media(target).metadata.date == "1990"
    scopes = [scope for scope in plex_scopes if scope]
    assert scopes and scopes[-1][normalize_path(target)] == {"title", "artist"}


# ---- Task B: sequel titles ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("88 Lines About 44 Women", "88 Lines About 44 Women 2"),  # a 1993 remake
        ("Stone Free", "Stone Free Again"),  # 1975
        ("Stone Free", "Stone Free III"),
        ("Stone Free", "Stone Free II"),
        ("Stone Free", "Stone Free Revisited"),
        ("Stone Free", "Stone Free Redux"),
        ("Stone Free", "Stone Free Reloaded"),
        ("Stone Free", "Stone Free Returns"),
        ("Stone Free", "Stone Free (Re-recorded)"),
        ("Stone Free", "Stone Free 2.0"),
    ],
)
def test_a_sequel_suffix_is_a_title_in_doubt(current: str, proposed: str) -> None:
    assert sequel_title_in_doubt(current, proposed)
    assert research_title_in_doubt(current, proposed, None)
    # The filename's own title is a witness too.
    assert sequel_title_in_doubt("Track 01", proposed, filename_title=current)


@pytest.mark.parametrize(
    ("current", "proposed", "in_doubt"),
    [
        # Part designations keep their pre-0.7.23 verdicts: the part-number rule holds the first
        # two, and the third completes the title.
        ("Another Brick in the Wall", "Another Brick in the Wall, Part 2", True),
        ("I Eat Cannibals", "I Eat Cannibals (Part One)", True),
        ("C'mon And Swim", "C'mon and Swim, Part One", False),
        ("Love Sneakin' Up", "Love Sneakin' Up on You", False),
        ("Song 2", "Song 2", False),
    ],
)
def test_a_part_designation_is_not_a_sequel(current: str, proposed: str, in_doubt: bool) -> None:
    assert not sequel_title_in_doubt(current, proposed)
    assert research_title_in_doubt(current, proposed, None) is in_doubt


def test_a_filename_that_spells_the_sequel_makes_it_a_correction() -> None:
    assert not sequel_title_in_doubt(
        "Stone Free", "Stone Free Again", filename_title="Stone Free Again"
    )


def test_a_sequel_proposal_writes_neither_its_title_nor_its_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its album would otherwise be written with strong release proof (control below)."""

    # The synthetic seed is "Synthetic Source.mp3"; a file named for another song than its tags
    # is held unless the fingerprint confirms the proposal (0.7.23). This file is named for its
    # own song.
    monkeypatch.setattr(
        automation_module, "filename_title_hint", lambda _p: "88 Lines About 44 Women"
    )
    seeded, service = _seed(
        tmp_path,
        "sequel",
        title="88 Lines About 44 Women",
        album="Mood Swing",
        candidate__title="88 Lines About 44 Women 2",
        candidate__album="Corrosion",
        candidate__release_confidence_score=0.49,
        candidate__query_summary=_PLAIN,
    )
    try:
        with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
            service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert held.value.outcome == "manual_release_review"
    assert held.value.classification == {"reason": "sequel_title_recording"}


def test_the_same_proposal_without_the_suffix_writes_its_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The synthetic seed is "Synthetic Source.mp3"; a file named for another song than its tags
    # is held unless the fingerprint confirms the proposal (0.7.23). This file is named for its
    # own song.
    monkeypatch.setattr(
        automation_module, "filename_title_hint", lambda _p: "88 Lines About 44 Women"
    )
    seeded, service = _seed(
        tmp_path,
        "sequel-control",
        title="88 Lines About 44 Women",
        album="Mood Swing",
        candidate__title="88 Lines About 44 Women",
        candidate__album="Corrosion",
        candidate__release_confidence_score=0.49,
        candidate__query_summary=_PLAIN,
    )
    item, release_preserved, _locked, _reason = _select(seeded, service)
    assert item is not None and release_preserved is False
    assert item.proposed_album == "Corrosion"


def test_a_sequel_proposals_saved_approval_is_never_refreshed_with_its_album(
    tmp_path: Path,
) -> None:
    seeded, service = _seed(
        tmp_path,
        "sequel-replay",
        title="88 Lines About 44 Women",
        album="Mood Swing",
        candidate__title="88 Lines About 44 Women 2",
        candidate__album="Corrosion",
        candidate__release_confidence_score=0.49,
        candidate__query_summary=_PLAIN,
    )
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        # An automatic identity-only approval saved before 0.7.23 wrote nothing of the release.
        service.approve(
            seeded.source_path,
            item.top_candidate_id,
            lock_title=True,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_producer=True,
            lock_publisher=True,
            decision_origin="full_auto",
        )
        replayed, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()
    assert replayed is not None and release_preserved is True
    assert replayed.proposed_album == "Mood Swing"
    assert replayed.proposed_title == "88 Lines About 44 Women"
    assert replayed.proposed_date == "1990"

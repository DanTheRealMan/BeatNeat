"""v0.7.25: a researched value that only drops the file's diacritics keeps the file's spelling.

Example: "Yael Naïm - New Soul.mp3", tagged "Yael Naïm / New Soul / Yael Naïm", was
proposed the album "Yael Naim" (strong, full route, ``writes=['album']``). The act's own album
title is "Yael Naïm". A proposal that differs from the file only by removing diacritics (or by
ASCII-folding a letter) is never written on any route, nor suggested in Review; adding the
diacritics a file lacks ("Celine Dion" -> "Céline Dion") is still a correction. Everything runs
on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.metadata_comparison import (
    drops_only_diacritics,
    lookalike_punctuation_differs,
    metadata_change_proposed,
    metadata_values_differ,
    with_file_spelling,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _full_auto_same_album_original_date,
    _researched_album_artist,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.review_repository import FILE_SPELLING_KEPT_PHRASE

_DOT = "\N{ONE DOT LEADER}"
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_RETAINED = (
    "Deep Research retained canonical primary Album release context from the exact current "
    "source snapshot ahead of weaker collection or soundtrack context (original-album "
    "verification v18); precision-guards policy v1. Human review remains required."
)


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("Yael Naïm", "Yael Naim"),
        ("Motörhead", "Motorhead"),
        ("Hüsker Dü", "Husker Du"),
        ("Hüsker Dü", "Hüsker Du"),  # one of two marks
        ("Blue Öyster Cult", "Blue Oyster Cult"),
        ("Mötley Crüe", "MOTLEY CRUE"),  # case does not count
        ("Déjà Vu", "Deja Vu"),
        ("Sigur Rós", "Sigur Ros"),
        # ASCII folds of letters Unicode does not decompose.
        ("Røyksopp", "Royksopp"),
        ("Łódź", "Lodz"),
        ("Æon Flux", "Aeon Flux"),
        ("İstanbul", "Istanbul"),
    ],
)
def test_a_proposal_that_only_drops_diacritics_keeps_the_files_spelling(
    current: str, proposed: str
) -> None:
    assert metadata_values_differ(current, proposed)
    assert drops_only_diacritics(current, proposed)
    assert with_file_spelling(current, proposed) == current
    assert not metadata_change_proposed(current, proposed)


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # Adding the diacritics the tags lack is a correction (existing behavior).
        ("Celine Dion", "Céline Dion"),
        ("Beyonce", "Beyoncé"),
        ("Motorhead", "Motörhead"),
        # A proposal that adds one mark while it drops another is a respelling, not a strip.
        ("Hüsker Du", "Husker Dü"),
        # Anything else that changes: another word, a missing letter, a version.
        ("Yael Naïm", "Yael Nam"),
        ("Café", "Cafe (Live)"),
        ("Yael Naïm", "Yael Naim & David Donatien"),
    ],
)
def test_other_differences_are_still_written(current: str, proposed: str) -> None:
    assert not drops_only_diacritics(current, proposed)
    assert with_file_spelling(current, proposed) == proposed
    assert metadata_change_proposed(current, proposed)


def test_no_change_and_missing_values_are_not_a_kept_spelling() -> None:
    assert not drops_only_diacritics("Yael Naïm", "Yael Naïm")
    assert not drops_only_diacritics("Yael Naïm", "YAEL NAÏM")
    assert not drops_only_diacritics(None, "Yael Naim")
    assert not drops_only_diacritics("Yael Naïm", None)
    assert with_file_spelling(None, "Yael Naim") == "Yael Naim"
    assert with_file_spelling("Yael Naïm", None) is None
    # "ß" and "ss" already name the same text for the user.
    assert not metadata_values_differ("Straße", "Strasse")


def test_lookalike_punctuation_repair_stays_a_write() -> None:
    """The v0.7.20 "Jr<U+2024>" -> "Jr." repair is unchanged; with a dropped diacritic the
    file keeps its letters and still gets the real period."""

    assert not drops_only_diacritics(f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr.")
    assert with_file_spelling(f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr.") == "Sammy Davis Jr."
    assert lookalike_punctuation_differs(f"Sammy Davis Jr{_DOT}", "Sammy Davis Jr.")
    kept = with_file_spelling(f"Beyoncé Jr{_DOT}", "Beyonce Jr.")
    assert kept == "Beyoncé Jr."
    assert lookalike_punctuation_differs(f"Beyoncé Jr{_DOT}", kept)
    # A proposal that itself carries the look-alike keeps the file's text exactly.
    assert with_file_spelling(f"Beyoncé Jr{_DOT}", f"Beyonce Jr{_DOT}") == f"Beyoncé Jr{_DOT}"


def test_a_researched_album_artist_keeps_the_files_spelling() -> None:
    assert (
        _researched_album_artist(
            current_album_artist="Yael Naïm", artist="Yael Naïm", researched="Yael Naim"
        )
        == "Yael Naïm"
    )
    # No album artist on the file: the written artist's spelling decides.
    assert (
        _researched_album_artist(
            current_album_artist=None, artist="Motörhead", researched="Motorhead"
        )
        == "Motörhead"
    )
    # A soundtrack's own album artist is still written.
    assert (
        _researched_album_artist(
            current_album_artist="Yael Naïm", artist="Yael Naïm", researched="Various Artists"
        )
        == "Various Artists"
    )


def test_the_same_album_original_date_accepts_the_files_spelling_of_the_album() -> None:
    """0.7.23's identity-route date for the file's own album: research names the same album
    without its diacritics, so it is still the same album."""

    from types import SimpleNamespace

    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        album="Husker Du Live Heaven",
        artist="Hüsker Dü",
        original_release_date="1985-01-01",
        release_date="1985-01-01",
        query_summary=_RETAINED,
        provider_release_id="release-id",
        release_group_id="release-group-id",
        edition="US \N{MIDDLE DOT} Official",
    )
    date = _full_auto_same_album_original_date(
        candidate,  # type: ignore[arg-type]
        current_album="Hüsker Dü Live Heaven",
        current_album_artist="Hüsker Dü",
        current_date="2004",
    )
    assert date == "1985-01-01"


# ---- Full Auto and Review on the synthetic seed ----------------------------------------------


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    """Give the seed file these tags and record them as the scanned inventory."""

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
    *,
    tags: dict[str, str],
    summary: str = _CANONICAL,
    release_confidence: float = 0.49,
    **changes: object,
) -> tuple[Any, AutomationService]:
    """A canonical original-album proposal (Full Auto's full route unless ``changes`` say)."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={
            "full_auto_moderate_evidence": "apply_confident_fields",
            "featured_artist_policy": "primary_only",
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    _retag(service, seeded.source_path, **tags)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = tags["title"]
        candidate.artist = tags["artist"]
        candidate.album = tags["album"]
        candidate.album_artist = None
        candidate.release_date = "2007-10-22"
        candidate.original_release_date = "2007-10-22"
        candidate.edition = "FR \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = release_confidence
        candidate.confidence_score = 0.98
        candidate.genre = None
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = summary
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.9,
                summary="MusicBrainz release-group chronology names the original album.",
                source_url=None,
                retrieved_at=datetime(2026, 9, 30, tzinfo=UTC),
            )
        )
    return seeded, service


# The seed's file is "Synthetic Source.mp3": a title the filename names keeps the identity safe
# (0.7.23's title-only filename gate), so the tags' title is "Synthetic Source" throughout.
_YAEL = {
    "title": "Synthetic Source",
    "artist": "Yael Naïm",
    "album_artist": "Yael Naïm",
    "album": "Yael Naïm",
    "date": "2008",
}


def test_review_suggests_the_files_spelling_and_says_so(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "yael-review", tags=_YAEL, candidate__album="Yael Naim")
    try:
        item = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert item.proposed_album == "Yael Naïm"
    assert item.reason.endswith(
        f'{FILE_SPELLING_KEPT_PHRASE} of album "Yael Naïm" (research drops its diacritics).'
    )
    # The date still differs; the album alone would be no change.
    assert item.effective_change_state == "metadata_changes"


def test_a_spelling_only_row_has_no_changes(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path,
        "yael-no-change",
        tags={**_YAEL, "date": "2007-10-22"},
        candidate__album="Yael Naim",
    )
    try:
        item = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert item is not None
    assert item.proposed_album == "Yael Naïm"
    assert item.effective_change_state == "no_changes"


def test_the_full_route_keeps_the_album_spelling_and_writes_the_rest(tmp_path: Path) -> None:
    """Example: the album is kept on the full route; the date still writes."""

    seeded, service = _seed(tmp_path, "yael-full", tags=_YAEL, candidate__album="Yael Naim")
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        locked = service._full_auto_locked_fields(item)
        kept = service._full_auto_spelling_kept_fields(item)
    finally:
        service.close()

    assert item.review_state == "approved" and release_preserved is False
    assert item.proposed_album == "Yael Naïm"
    assert item.proposed_date == "2007-10-22"
    # A kept spelling is not a lock: the album (and its cover) is the proposed album.
    assert "album" not in locked
    assert kept == {"album": ["Yael Naïm", "Yael Naim"]}


@pytest.mark.parametrize(
    ("field", "current", "researched"),
    [
        ("artist", "Motörhead", "Motorhead"),
        ("album", "Hüsker Dü", "Husker Du"),
        ("title", "Synthetic Sourcé", "Synthetic Source"),
    ],
)
def test_every_field_keeps_its_spelling_on_the_full_route(
    tmp_path: Path, field: str, current: str, researched: str
) -> None:
    tags = {
        "title": "Synthetic Source",
        "artist": "Motörhead",
        "album_artist": "Motörhead",
        "album": "Ace of Spades",
        "date": "2010",
        field: current,
    }
    if field == "artist":
        tags["album_artist"] = current
    seeded, service = _seed(
        tmp_path, f"full-{field}", tags=tags, **{f"candidate__{field}": researched}
    )
    try:
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        locked = service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert item.review_state == "approved"
    assert getattr(item, f"proposed_{field}") == current
    assert field not in locked
    assert item.proposed_date == "2007-10-22"


def test_adding_diacritics_is_still_written(tmp_path: Path) -> None:
    tags = {
        "title": "Synthetic Source",
        "artist": "Celine Dion",
        "album_artist": "Celine Dion",
        "album": "Lets Talk About Love",
        "date": "2010",
    }
    seeded, service = _seed(
        tmp_path,
        "celine",
        tags=tags,
        candidate__artist="Céline Dion",
        candidate__album="Let\N{RIGHT SINGLE QUOTATION MARK}s Talk About Love",
    )
    try:
        item, _preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        kept = service._full_auto_spelling_kept_fields(item)
    finally:
        service.close()

    assert item.proposed_artist == "Céline Dion"
    # 0.8.37 (part LA): research's curly apostrophe is approved as the plain one
    # (research_punctuation = plain); the added apostrophe itself is still written.
    assert item.proposed_album == "Let's Talk About Love"
    assert kept == {}


def test_the_identity_route_writes_nothing_for_a_spelling_only_title(tmp_path: Path) -> None:
    """Without release proof the identity route writes only title, artist and composer. A
    title that only drops the file's diacritics is no change, so the file is not renamed."""

    tags = {
        "title": "Synthetic Sourcé",
        "artist": "Synthetic Act",
        "album_artist": "Synthetic Act",
        "album": "Synthetic Album",
        "date": "1990",
    }
    seeded, service = _seed(
        tmp_path,
        "identity-title",
        tags=tags,
        release_confidence=0.10,
        candidate__title="Synthetic Source",
        candidate__composer="Synthetic Composer",
    )
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        with service.session_factory() as session:
            from beatneat.db.review_repository import IdentificationReviewRepository

            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, item.top_candidate_id
            )
    finally:
        service.close()

    assert release_preserved is True
    assert item.proposed_title == "Synthetic Sourcé"
    assert item.proposed_composer == "Synthetic Composer"
    assert decision is not None and decision.keep_current_filename is True


def test_manual_approval_and_bulk_approval_keep_the_files_spelling(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "yael-manual", tags=_YAEL, candidate__album="Yael Naim")
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        service.approve(seeded.source_path, item.top_candidate_id)
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()
    assert approved is not None and approved.proposed_album == "Yael Naïm"

    seeded, service = _seed(tmp_path, "yael-bulk", tags=_YAEL, candidate__album="Yael Naim")
    try:
        result = service.approve_all()
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()
    assert result
    assert approved is not None and approved.review_state == "approved"
    assert approved.proposed_album == "Yael Naïm"


def test_explicit_reviewer_values_are_written_exactly(tmp_path: Path) -> None:
    """A reviewer who wants the plain spelling supplies it; review.approve_values honors it."""

    seeded, service = _seed(tmp_path, "yael-values", tags=_YAEL, candidate__album="Yael Naim")
    try:
        result = service.approve_values(
            seeded.source_path,
            album="Yael Naim",
            evidence_note="The label spells the album without the diaeresis.",
        )
    finally:
        service.close()
    assert result["values"]["album"] == "Yael Naim"


class _NoArtwork:
    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def test_full_auto_writes_the_date_and_keeps_the_album_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(
        tmp_path,
        "yael-write",
        tags=_YAEL,
        candidate__album="Yael Naim",
        candidate__album_artist="Yael Naim",
    )
    del service._settings  # the saved settings below decide
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    try:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "full_auto_moderate_evidence": "apply_confident_fields",
                "featured_artist_policy": "primary_only",
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    item = result["items"][0]
    assert item["outcome"] == "applied", item
    assert item["spelling_kept_fields"] == ["album"]
    assert any("Kept the file's spelling of album" in text for text in item["warnings"])
    written = inspect_media(Path(item.get("target_path") or seeded.source_path)).metadata
    assert written.album == "Yael Naïm"
    assert written.album_artist == "Yael Naïm"
    assert written.artists == ("Yael Naïm",)
    assert written.date == "2007-10-22"

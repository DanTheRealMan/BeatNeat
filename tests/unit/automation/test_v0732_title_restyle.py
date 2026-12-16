"""v0.7.32: a title proposal that only loses the file's capitals, spaces or punctuation is refused.

Examples from a review (research on v0.7.31):

* #314 "Exhale (Shoop Shoop)" was proposed as "exhale(shoop shoop)" from a Chinese compilation's
  lowercase listing (identity route, title write).
* #719, #720 Johnny Tillotson "It Keeps Right On A-Hurtin'" was proposed strong on the full route as
  "It Keeps Right on a Hurtin<U+2019>", while the proposed album itself is titled "It Keeps Right
  on a<U+2010>Hurtin<U+2019>".

Like 0.7.25's dropped diacritics and 0.7.26's dropped credit punctuation, the file keeps its title
(the rest of the proposal may still apply). Title case, typographic apostrophes, corrected
spellings and added punctuation are still written. Everything runs on the synthetic UAT seed and
never touches a provider.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2
from sqlalchemy import select

from beatneat.application.metadata_comparison import (
    drops_only_title_styling,
    keeps_file_spelling,
    metadata_change_proposed,
    spelling_dropped,
    with_file_spelling,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _spelling_kept_note
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.review_repository import (
    FILE_SPELLING_KEPT_PHRASE,
    IdentificationReviewRepository,
    file_spelling_kept_phrase,
)

_APOSTROPHE = "\N{RIGHT SINGLE QUOTATION MARK}"
_HYPHEN = "\N{HYPHEN}"
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # #314: lowercase and the space before the bracket gone.
        ("Exhale (Shoop Shoop)", "exhale(shoop shoop)"),
        # #719, #720: the hyphen written as a space (title case and the typographic apostrophe
        # alone would be written).
        ("It Keeps Right On A-Hurtin'", f"It Keeps Right on a Hurtin{_APOSTROPHE}"),
        (f"It Keeps Right On A{_HYPHEN}Hurtin{_APOSTROPHE}",
         f"It Keeps Right on a Hurtin{_APOSTROPHE}"),
        # Lowercase alone, a question mark, brackets, commas, a hyphen, a space.
        ("Exhale (Shoop Shoop)", "exhale (shoop shoop)"),
        ("Where Is My Mind?", "Where Is My Mind"),
        ("Whoomp! (There It Is)", "Whoomp! There It Is"),
        ("Louie, Louie", "Louie Louie"),
        ("Spider-Man", "Spiderman"),
        ("Rain Forest", "Rainforest"),
        ("Don't Stop", "Dont Stop"),
        ("I Believe In You And Me", "i believe in you and me"),
    ],
)  # fmt: skip
def test_a_title_that_only_loses_styling_keeps_the_files_title(current: str, proposed: str) -> None:
    assert drops_only_title_styling(current, proposed)
    assert keeps_file_spelling(current, proposed, title=True)
    assert with_file_spelling(current, proposed, title=True) == current
    assert not metadata_change_proposed(current, proposed, title=True)
    assert spelling_dropped(current, proposed, title=True) == "capitals, spaces or punctuation"


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # Title case, a typographic apostrophe, both at once.
        ("Hot For Teacher", "Hot for Teacher"),
        ("HOT FOR TEACHER", "Hot for Teacher"),
        ("Don't Stop", f"Don{_APOSTROPHE}t Stop"),
        ("It Keeps Right On A-Hurtin'", f"It Keeps Right on a-Hurtin{_APOSTROPHE}"),
        # A corrected spelling, added punctuation or spacing.
        ("Missisippi", "Mississippi"),
        ("Do I Have to Say the Words", "Do I Have to Say the Words?"),
        ("Exhale(Shoop Shoop)", "Exhale (Shoop Shoop)"),
        # A loss beside an improvement is no restyle: the proposal is written.
        ("Shout!", "Shout Shout"),
        # A tagger's filler the proposal drops is cleaned (0.7.26's test keeps cleaning it).
        ("If I'd Been the One [-]", "If I'd Been the One"),
        ("Hold On Loosely.", "Hold On Loosely"),
        ("- Synthetic Source -", "Synthetic Source"),
    ],
)
def test_other_title_changes_are_still_written(current: str, proposed: str) -> None:
    assert not drops_only_title_styling(current, proposed)
    assert with_file_spelling(current, proposed, title=True) == proposed


def test_only_titles_keep_their_styling() -> None:
    """The rule is the title's; an album or artist value follows the 0.7.25/0.7.26 rules."""

    assert not keeps_file_spelling("Exhale (Shoop Shoop)", "exhale(shoop shoop)")
    assert not keeps_file_spelling("Exhale (Shoop Shoop)", "exhale(shoop shoop)", credit=True)
    assert with_file_spelling("Breakaway!", "Breakaway") == "Breakaway"
    # The diacritics rule still covers titles.
    assert keeps_file_spelling("Déjà Vu", "Deja Vu", title=True)
    assert spelling_dropped("Déjà Vu", "Deja Vu", title=True) == "diacritics"
    assert spelling_dropped("Hot For Teacher", "Hot for Teacher", title=True) is None


def test_no_change_and_missing_values_are_not_a_restyle() -> None:
    assert not drops_only_title_styling("Exhale (Shoop Shoop)", "Exhale (Shoop Shoop)")
    assert not drops_only_title_styling("Exhale  (Shoop Shoop)", "Exhale (Shoop Shoop)")
    assert not drops_only_title_styling(None, "exhale")
    assert not drops_only_title_styling("Exhale", None)
    assert not drops_only_title_styling("1999", "1999")
    assert with_file_spelling(None, "exhale(shoop shoop)", title=True) == "exhale(shoop shoop)"


def test_the_notes_name_what_research_drops() -> None:
    assert _spelling_kept_note({"title": ["Exhale (Shoop Shoop)", "exhale(shoop shoop)"]}).endswith(
        "research only drops its capitals, spaces or punctuation, so the file keeps its own "
        "spelling."
    )
    assert file_spelling_kept_phrase(
        [("title", "Exhale (Shoop Shoop)", "capitals, spaces or punctuation")]
    ) == (
        f'{FILE_SPELLING_KEPT_PHRASE} of title "Exhale (Shoop Shoop)" (research drops its '
        "capitals, spaces or punctuation)."
    )


# ---- Full Auto and Review on the synthetic seed ----------------------------------------------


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


# The seed's file is "Synthetic Source.mp3"; a title the filename names keeps the identity safe.
_TAGS = {
    "title": "Synthetic Source",
    "artist": "Synthetic Artist",
    "album_artist": "Various Artists",
    "album": "Exhale: Original Soundtrack Hits",
    "date": "2004",
}


def _seed(
    tmp_path: Path,
    name: str,
    *,
    proposed_title: str,
    tags: dict[str, str] = _TAGS,
    release_confidence: float = 0.10,
) -> tuple[Any, AutomationService]:
    """#314's shape: no release proof (the identity route) unless ``release_confidence`` says."""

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
        candidate.title = proposed_title
        candidate.artist = tags["artist"]
        candidate.album = "Original Album"
        candidate.album_artist = None
        candidate.release_date = "1995-11"
        candidate.original_release_date = "1995-11"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = release_confidence
        candidate.confidence_score = 0.98
        candidate.genre = None
        candidate.composer = None
        candidate.producer = None
        candidate.publisher = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.9,
                summary="MusicBrainz release-group chronology names the original album.",
                source_url=None,
                retrieved_at=datetime(2026, 10, 1, tzinfo=UTC),
            )
        )
    return seeded, service


def test_the_identity_route_keeps_the_files_title(tmp_path: Path) -> None:
    """#314: a lowercase listing is not written by the identity route."""

    seeded, service = _seed(
        tmp_path,
        "identity-lower",
        tags={**_TAGS, "album": "Synthetic Album", "album_artist": "Synthetic Artist"},
        proposed_title="synthetic source",
    )
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        assert item is not None
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_approved_decision(
                seeded.source_path, item.top_candidate_id
            )
        locked = service._full_auto_locked_fields(item)
        kept = service._full_auto_spelling_kept_fields(item)
    finally:
        service.close()

    assert release_preserved is True
    assert item.review_state == "approved"
    assert item.proposed_title == "Synthetic Source"
    assert decision is not None and decision.proposed_title == "Synthetic Source"
    # Nothing changes: the file keeps its name, and the title is not a lock.
    assert decision.keep_current_filename is True
    assert "title" not in locked
    assert kept == {"title": ["Synthetic Source", "synthetic source"]}


def test_on_a_compilation_the_kept_title_leaves_nothing_to_write(tmp_path: Path) -> None:
    """#314's file is on a compilation: with the title kept nothing confident is left, so the
    track stays in Review untouched instead of getting a lowercase title."""

    seeded, service = _seed(tmp_path, "identity-compilation", proposed_title="syntheticsource")
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        declined = service._full_auto_decline_reasons()
        with service.session_factory() as session:
            decision = IdentificationReviewRepository(session).get_latest_decision(
                seeded.source_path
            )
    finally:
        service.close()

    assert item is None and release_preserved is False
    assert [value["reason"] for value in declined.values()] == ["nothing_confident_to_write"]
    assert decision is None


def test_the_full_route_writes_the_album_with_the_files_title(tmp_path: Path) -> None:
    """#719, #720: the album and its date are written; the hyphen stays in the title."""

    seeded, service = _seed(
        tmp_path,
        "full-hyphen",
        tags={**_TAGS, "title": "Synthetic-Source"},
        proposed_title="Synthetic Source",
        release_confidence=0.49,
    )
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
    finally:
        service.close()

    assert item is not None and item.review_state == "approved"
    assert release_preserved is False
    assert item.proposed_title == "Synthetic-Source"
    assert item.proposed_album == "Original Album"


def test_review_suggests_the_files_title_and_says_so(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path, "review-lower", proposed_title="synthetic source", release_confidence=0.49
    )
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        service.approve(seeded.source_path, item.top_candidate_id)
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert item.proposed_title == "Synthetic Source"
    assert item.reason.endswith(
        f'{FILE_SPELLING_KEPT_PHRASE} of title "Synthetic Source" (research drops its capitals, '
        "spaces or punctuation)."
    )
    assert approved is not None and approved.proposed_title == "Synthetic Source"


def test_title_case_is_still_written(tmp_path: Path) -> None:
    seeded, service = _seed(
        tmp_path,
        "title-case",
        tags={**_TAGS, "title": "Synthetic source"},
        proposed_title="Synthetic Source",
        release_confidence=0.49,
    )
    try:
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        reason = item.reason
        service.approve(seeded.source_path, item.top_candidate_id)
        approved = service._review_queue_item(seeded.source_path)
    finally:
        service.close()

    assert item.proposed_title == "Synthetic Source"
    assert FILE_SPELLING_KEPT_PHRASE not in reason
    assert approved is not None and approved.proposed_title == "Synthetic Source"

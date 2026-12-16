"""v0.7.33 Full Auto: a proposal titled as another song never drives an automatic write.

In a review (research on v0.7.32): #925, #928 Eric Clapton "Blue Eyes Blue" (1999,
"Runaway Bride" / "Clapton Chronicles") went strong on the album route for "There's One in Every
Crowd" (1975) on the strength of "Pretty Blue Eyes" (#925 with a disagreeing fingerprint and an
exact catalog version, #928 with a late catalog proof). The album route kept the file's title (it
was in doubt) and still wrote the other song's album and date. ``titles_name_different_songs``
needs a word on both sides; here only "Pretty" is new.

Since 0.7.33 a tags' title that differs from the proposal's by words (``title_words_differ``) is a
decline of ``_full_auto_filename_tags_decline`` unless the fingerprint confirms the proposal:
nothing is written. Case, punctuation, diacritics, respellings, featured credits and version
labels are no difference. Everything runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application.proposal_quality import title_words_differ, titles_name_different_songs
from beatneat.application.release_policy import FINGERPRINT_LEAD_SOURCE
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService, _full_auto_filename_tags_decline
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_APOSTROPHE = "\N{RIGHT SINGLE QUOTATION MARK}"
_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)
_FINGERPRINT_CONFIRMED = _CANONICAL.replace(
    "Deep Research used", f"Deep Research used {FINGERPRINT_LEAD_SOURCE},"
)
_CLAPTON = "Eric Clapton - Blue Eyes.mp3"


# ---- the rule --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # #925, #928: one word added, none replaced.
        ("Blue Eyes Blue", "Pretty Blue Eyes"),
        # Other songs that share words.
        ("Heal the World", "We Are the World"),
        ("Respect", "Respect Yourself"),
        ("Into You", "So Into You"),
        # A medley's or a two-song track's other titles (Rainbow "On Stage", 1977).
        ("Medley: Man on the Silver Mountain / Blues / Starstruck", "Man on the Silver Mountain"),
        ("Don't Bogart That Joint", "Willin' / Don't Bogart That Joint"),
        # Another language's title around the file's (Madonna, the filename spells the Spanish).
        ("What It Feels Like For A Girl", "Lo que siente la mujer (What It Feels Like for a Girl)"),
    ],
)
def test_a_title_that_differs_by_words_is_another_song(current: str, proposed: str) -> None:
    assert title_words_differ(current, proposed)
    assert title_words_differ(proposed, current)


def test_clapton_was_not_another_song_for_the_0728_rule() -> None:
    assert not titles_name_different_songs("Blue Eyes Blue", "Pretty Blue Eyes")


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        # Case, punctuation, apostrophes, spacing, diacritics.
        ("Hot For Teacher", "Hot for Teacher"),
        ("SOS", "S.O.S."),
        ("Everyday", "Every Day"),
        ("You Keep Me Hangin On", f"You Keep Me Hangin{_APOSTROPHE} On"),
        ("Deja Vu", "D\N{LATIN SMALL LETTER E WITH ACUTE}j\N{LATIN SMALL LETTER A WITH GRAVE} Vu"),
        # Respellings of one word, a misspelling, a word cut short at the end of a tag.
        ("Don't Stop Till Ya Get Enough", "Don't Stop 'Til You Get Enough"),
        ("When I See U", "When I See You"),
        ("Stranger In Paradise", "Strangers in Paradise"),
        ("Merry Little Chri", "Merry Little Christmas"),
        # Brackets around words both have; a bracketed part only one has.
        ("(I'll Give You) Money", "I'll Give You Money"),
        ("Satisfaction", "(I Can't Get No) Satisfaction"),
        ("Orinoco Flow (Sail Away)", "Orinoco Flow"),
        # Function words, numbers written or spelt, part designations.
        ("Boys of Summer", "The Boys of Summer"),
        ("Freedom", "Freedom 90"),
        ("7 Days", "Seven Days"),
        ("Two Become One", "2 Become 1"),
        ("C\N{RIGHT SINGLE QUOTATION MARK}mon And Swim", "C'mon and Swim, Part One"),
        # Featured credits and version, edit, remaster or year labels.
        ("Toxic (feat. X)", "Toxic"),
        ("Song ft X", "Song"),
        ("Hey Jude", "Hey Jude (Remastered 2009)"),
        ("Layla", "Layla - 2011 Remaster"),
        ("Hello", "Hello \N{EN DASH} Single Version"),
        ("Pink Cadillac", "Pink Cadillac (Turbo mix)"),
        ("It Makes No Difference", "It Makes No Difference"),
    ],
)
def test_spellings_and_labels_are_the_same_title(current: str, proposed: str) -> None:
    assert not title_words_differ(current, proposed)


def test_missing_titles_differ_in_nothing() -> None:
    assert not title_words_differ(None, "Pretty Blue Eyes")
    assert not title_words_differ("Blue Eyes Blue", None)
    assert not title_words_differ("", "")


# ---- the shared decline (Full Auto and the tier estimate) -------------------------------------


class _Candidate:
    def __init__(self, title: str, summary: str = _CANONICAL, artist: str = "Eric Clapton") -> None:
        self.title = title
        self.artist = artist
        self.provider = "musicbrainz-deep-research"
        self.query_summary = summary


def test_the_decline_names_both_titles() -> None:
    decline = _full_auto_filename_tags_decline(
        Path(f"M:/Eric Clapton/{_CLAPTON}"),
        tag_title="Blue Eyes Blue",
        tag_artist="Eric Clapton",
        candidate=_Candidate("Pretty Blue Eyes"),  # type: ignore[arg-type]
    )

    assert decline is not None
    reason, message = decline
    assert reason == "tags_title_names_another_song"
    assert '"Blue Eyes Blue"' in message and '"Pretty Blue Eyes"' in message


def test_the_fingerprint_decides_and_older_rules_come_first() -> None:
    assert (
        _full_auto_filename_tags_decline(
            Path(f"M:/Eric Clapton/{_CLAPTON}"),
            tag_title="Blue Eyes Blue",
            tag_artist="Eric Clapton",
            candidate=_Candidate("Pretty Blue Eyes", _FINGERPRINT_CONFIRMED),  # type: ignore[arg-type]
        )
        is None
    )
    # "Heal the World" against "We Are the World" keeps its 0.7.28 reason.
    decline = _full_auto_filename_tags_decline(
        Path("M:/Billboard Top 100 of 1985/Michael Jackson - Heal the World.mp3"),
        tag_title="We Are The World",
        tag_artist="USA For Africa",
        candidate=_Candidate("Heal the World", artist="Michael Jackson"),  # type: ignore[arg-type]
    )
    assert decline is not None and decline[0] == "filename_tags_name_different_songs"
    # The same title, restyled, is no decline (a title-only filename too).
    for filename in ("Van Halen - Hot For Teacher.mp3", "03 Hot For Teacher.mp3"):
        assert (
            _full_auto_filename_tags_decline(
                Path(f"M:/Van Halen/{filename}"),
                tag_title="Hot For Teacher",
                tag_artist="Van Halen",
                candidate=_Candidate("Hot for Teacher", artist="Van Halen"),  # type: ignore[arg-type]
            )
            is None
        )


# ---- Full Auto on the synthetic seed ----------------------------------------------------------


def _seed(
    tmp_path: Path,
    name: str,
    *,
    tag_title: str,
    proposed_title: str,
    summary: str = _CANONICAL,
    filename: str = _CLAPTON,
) -> tuple[Path, AutomationService]:
    """#928's shape: canonical album proof for "There's One in Every Crowd" (1975)."""

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={"full_auto_moderate_evidence": "apply_confident_fields"}
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name(filename)
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
        inventory.artist, inventory.title = "Eric Clapton", tag_title
        inventory.album = "Clapton Chronicles: The Best Of Eric Clapton"
        inventory.album_artist = "Eric Clapton"
        inventory.date = "2000-03-28"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist, candidate.title = "Eric Clapton", proposed_title
        candidate.album = f"There{_APOSTROPHE}s One in Every Crowd"
        candidate.album_artist = None
        candidate.release_date = "1975-03-25"
        candidate.original_release_date = "1975-03-25"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.99
        candidate.composer = None
        candidate.query_summary = summary
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
    return renamed, service


def _select(path: Path, service: AutomationService) -> tuple[Any, dict[str, Any] | None]:
    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, outcome


def test_full_auto_writes_nothing_for_pretty_blue_eyes(tmp_path: Path) -> None:
    """#928: before 0.7.33 the album route wrote "There's One in Every Crowd" (title kept)."""

    path, service = _seed(
        tmp_path, "clapton", tag_title="Blue Eyes Blue", proposed_title="Pretty Blue Eyes"
    )

    item, outcome = _select(path, service)

    assert item is None  # left for Review: no album, date, title or artist written
    assert outcome is not None
    assert outcome["outcome"] == "manual_release_review"
    assert outcome["classification"] == {"reason": "tags_title_names_another_song"}


def test_the_fingerprint_lets_the_album_route_write(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "clapton-fingerprint",
        tag_title="Blue Eyes Blue",
        proposed_title="Pretty Blue Eyes",
        summary=_FINGERPRINT_CONFIRMED,
    )

    item, _outcome = _select(path, service)

    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "There's One in Every Crowd"  # 0.8.37 (part LA): plain marks
    assert item.proposed_title != "Pretty Blue Eyes"  # still a doubtful title: kept


@pytest.mark.parametrize(
    ("tag_title", "proposed_title"),
    [
        ("Hot For Teacher", "Hot for Teacher"),
        ("Don't Stop Till Ya Get Enough", "Don't Stop 'Til You Get Enough"),
        ("(I'll Give You) Money", "I'll Give You Money"),
        ("Freedom", "Freedom 90"),
    ],
)
def test_legitimate_respellings_are_still_approved(
    tmp_path: Path, tag_title: str, proposed_title: str
) -> None:
    path, service = _seed(
        tmp_path,
        "respelling",
        tag_title=tag_title,
        proposed_title=proposed_title,
        filename=f"Eric Clapton - {tag_title}.mp3",
    )

    item, outcome = _select(path, service)

    assert outcome is None or outcome["classification"] != {
        "reason": "tags_title_names_another_song"
    }
    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "There's One in Every Crowd"

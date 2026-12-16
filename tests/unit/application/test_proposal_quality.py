from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application import proposal_quality
from beatneat.application.proposal_quality import (
    artist_identity_similarity,
    assess_filename_proposal,
    audit_ready_proposals,
    collapse_initials,
    explicit_filename_identity,
    filename_declares_variant,
    ready_filename_conflicts,
)
from beatneat.domain.identification import ReviewQueueItem


def _item(*, path: str, title: str, artist: str, confidence: float = 0.91) -> ReviewQueueItem:
    return ReviewQueueItem(
        inventory_record_id=1,
        path=path,
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id="candidate",
        proposed_title=title,
        proposed_artist=artist,
        proposed_album="Album",
        confidence_score=confidence,
        candidate_count=1,
        review_state="required",
        provider="acoustid+musicbrainz",
        reason="Synthetic proposal with original-album verification v18",
    )


def test_explicit_filename_identity_normalizes_track_prefix_year_and_variant() -> None:
    assert explicit_filename_identity(Path("01 - Bloodrock - D.O.A. (long cut).mp3")) == (
        "Bloodrock",
        "D.O.A.",
    )
    assert explicit_filename_identity(Path("01. Bloodrock - D.O.A. (long cut).mp3")) == (
        "Bloodrock",
        "D.O.A.",
    )
    assert explicit_filename_identity(Path("Semisonic - Closing Time (1988).mp3")) == (
        "Semisonic",
        "Closing Time",
    )
    assert filename_declares_variant(Path("Bloodrock - D.O.A. (long cut).mp3"))


def test_explicit_filename_identity_accepts_numbered_album_rip_without_guessing() -> None:
    assert explicit_filename_identity(
        Path("Black Sabbath - Heaven And Hell - 08 Lonely Is The World.mp3")
    ) == ("Black Sabbath", "Lonely Is The World")
    assert explicit_filename_identity(Path("Artist - Album - 08 - Title.mp3")) == (
        "Artist",
        "Title",
    )
    assert explicit_filename_identity(Path("Artist - A Title - With Dashes.mp3")) is None


def test_filename_assessment_handles_punctuation_articles_and_featured_credit() -> None:
    assessment = assess_filename_proposal(
        Path("The Mamas & The Papas - California Dreamin'.mp3"),
        title="California Dreamin\N{RIGHT SINGLE QUOTATION MARK}",
        artist="Mamas and the Papas feat. Session Singer",
    )

    assert assessment.state == "agrees"
    assert assessment.title_similarity == 1.0
    assert assessment.artist_similarity >= 0.92


@pytest.mark.parametrize(
    ("filename", "album", "state", "scans"),
    [
        ("Album - 02 - Song.mp3", "Album", "agrees", 1),
        ("Album_-_02_-_Song.mp3", "Album", "artist_conflict", 2),
        ("Artist - Song.mp3", None, "agrees", 1),
    ],
)
def test_filename_assessment_reuses_the_identity_components(
    monkeypatch: pytest.MonkeyPatch, filename: str, album: str | None, state: str, scans: int
) -> None:
    separators = proposal_quality._IDENTITY_SEPARATOR
    found = 0

    class CountedSeparators:
        def split(self, stem: str) -> list[str]:
            nonlocal found
            found += 1
            return separators.split(stem)

    with monkeypatch.context() as patch:
        patch.setattr(proposal_quality, "_IDENTITY_SEPARATOR", CountedSeparators())
        proposal_quality._filename_identity.cache_clear()
        try:
            assessment = assess_filename_proposal(
                Path(filename),
                title="Song",
                artist="Artist",
                album=album,
                current_artist="Artist",
                current_album=album,
            )
            assert assessment.state == state
            assert found == scans
        finally:
            proposal_quality._filename_identity.cache_clear()


def test_filename_assessment_equates_plus_and_and_artist_credits() -> None:
    assessment = assess_filename_proposal(
        Path("Mike + The Mechanics - The Living Years.mp3"),
        title="The Living Years",
        artist="Mike and the Mechanics",
    )

    assert assessment.state == "agrees"


def test_quality_audit_is_aggregate_only_and_splits_conflict_causes() -> None:
    report = audit_ready_proposals(
        (
            _item(path="Artist - Song.mp3", title="Song", artist="Artist"),
            _item(path="Artist - Song.mp3", title="Wrong", artist="Artist", confidence=0.70),
            _item(path="Artist - Song.mp3", title="Song", artist="Wrong", confidence=0.70),
            _item(path="Artist - Song.mp3", title="Wrong", artist="Wrong", confidence=0.95),
            _item(path="ambiguous-song.mp3", title="Anything", artist="Anyone"),
        )
    )

    assert report.ready_metadata_changes == 5
    assert report.explicit_filename_cues == 4
    assert report.filename_agreements == 1
    assert report.filename_conflicts == 3
    assert report.title_conflicts == 1
    assert report.artist_conflicts == 1
    assert report.title_and_artist_conflicts == 1
    assert report.high_confidence_conflicts == 1
    assert report.without_explicit_filename == 1
    assert report.filename_conflict_percent == 75.0
    assert report.providers_with_conflicts == (("acoustid+musicbrainz", 3),)
    assert report.album_recheck_required == 0
    assert report.ready_proposal_conflicts == 3


def test_ready_filename_conflicts_excludes_rows_without_explicit_filename_cues() -> None:
    matching = _item(path="Artist - Song.mp3", title="Song", artist="Artist")
    conflicting = _item(path="Artist - Song.mp3", title="Song", artist="Wrong Artist")
    ambiguous = _item(path="unstructured filename.mp3", title="Anything", artist="Anyone")

    assert ready_filename_conflicts((matching, conflicting, ambiguous)) == (conflicting,)


def test_quality_audit_counts_missing_collection_and_legacy_album_risks() -> None:
    verified = _item(path="Artist - Song.mp3", title="Song", artist="Artist")
    missing = replace(
        verified,
        inventory_record_id=2,
        path="Artist - Missing.mp3",
        proposed_title="Missing",
        proposed_album=None,
    )
    collection = replace(
        verified,
        inventory_record_id=3,
        path="Artist - Collection.mp3",
        proposed_title="Collection",
        proposed_album="The Platinum Collection",
    )
    legacy = replace(
        verified,
        inventory_record_id=4,
        path="Artist - Legacy.mp3",
        proposed_title="Legacy",
        proposed_album="Feelings 18",
        provider="musicbrainz-deep-research",
        reason="Legacy deep research",
    )

    report = audit_ready_proposals((verified, missing, collection, legacy))

    assert report.album_recheck_required == 3
    assert report.missing_album == 1
    assert report.compilation_album_risks == 1
    assert report.unverified_original_album == 1
    assert report.ready_proposal_conflicts == 3


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("The S\N{ONE DOT LEADER}O\N{ONE DOT LEADER}S\N{ONE DOT LEADER} Band", "The S.O.S. Band"),
        ("The SOS Band", "The S.O.S. Band"),
        ("J\N{ONE DOT LEADER}B\N{ONE DOT LEADER} Hutto", "J.B. Hutto"),
        ("R.E.M.", "REM"),
    ],
)
def test_artist_similarity_folds_lookalike_dots_and_initials(left: str, right: str) -> None:
    assert artist_identity_similarity(left, right) == 1.0


def test_collapse_initials_keeps_single_letter_words() -> None:
    assert collapse_initials("take a chance on me") == "take a chance on me"
    assert collapse_initials("s o s band") == "sos band"
    assert collapse_initials("a b") == "ab"


def test_initials_do_not_merge_distinct_artists() -> None:
    assert artist_identity_similarity("The SOS Band", "The Gap Band") < 0.72


@pytest.mark.parametrize(
    "name",
    [
        "15 Summertime Girls - Y&T.mp3",
        "12 Cryin' - Vixen.mp3",
        "14 Joey Dee & the Starlighters - Peppermint Twist.mp3",
    ],
)
def test_bare_track_number_filenames_have_no_trusted_component_order(name: str) -> None:
    # "NN Title - Artist" and "NN Artist - Title" both occur; guessing invented artists
    # such as "15 Summertime Girls" that contradicted correct tags.
    assert explicit_filename_identity(Path(name)) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "051 - Britney Spears - Baby One More Time (1999).mp3",
            ("Britney Spears", "Baby One More Time"),
        ),
        ("01. Artist - Title.mp3", ("Artist", "Title")),
        ("Kraftwerk - Popcorn.mp3", ("Kraftwerk", "Popcorn")),
    ],
)
def test_delimited_track_numbers_still_parse(name: str, expected: tuple[str, str]) -> None:
    assert explicit_filename_identity(Path(name)) == expected


@pytest.mark.parametrize(
    ("filename", "aliases"),
    [
        ("TG - Wind on Glass.mp3", ("TG",)),
        ("The Glass Harbor - Small Hours.mp3", ()),
        ("Small Hours - 07 - Wind on Glass.mp3", ()),
    ],
)
def test_review_recognizes_album_names_and_verified_artist_aliases(
    filename: str, aliases: tuple[str, ...]
) -> None:
    result = assess_filename_proposal(
        Path(filename),
        title="Wind on Glass",
        artist="The Glass Harbor",
        album="Small Hours",
        current_title="Wind on Glass",
        current_artist="The Glass Harbor",
        current_album="Small Hours",
        artist_aliases=aliases,
    )
    assert result.agrees


def test_an_album_prefixed_name_still_checks_the_song() -> None:
    assessment = assess_filename_proposal(
        Path("Small Hours - 03 - Another Town.mp3"),
        title="Wind on Glass",
        artist="The Glass Harbor",
        album="Small Hours",
        current_artist="The Glass Harbor",
        current_album="Small Hours",
    )
    assert assessment.state == "title_conflict"


def test_same_song_research_updates_the_filename_guidance() -> None:
    from beatneat.application.proposal_quality import RESEARCH_FOUND_SAME_SONG
    from beatneat.application.review_rows import filename_disagreement_guidance

    item = _item(
        path="Another Band - Another Track.mp3", title="Wind on Glass", artist="The Asters"
    )
    before = filename_disagreement_guidance(item)
    after = filename_disagreement_guidance(replace(item, reason=RESEARCH_FOUND_SAME_SONG))
    assert "File name disagrees" in before and "File name disagrees" in after
    assert "You can choose Research again" in before
    assert "You can choose Research again" not in after
    assert RESEARCH_FOUND_SAME_SONG.removesuffix(".") in after
    assert "Another Band - Another Track.mp3" in after and "The Asters - Wind on Glass" in after


def test_song_names_without_a_trailing_upload_label_do_not_run_the_label_parser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.domain import upload_labels

    words = upload_labels._label_words
    labels: list[str] = []

    def counted(text: str) -> list[str]:
        labels.append(text)
        return words(text)

    monkeypatch.setattr(upload_labels, "_label_words", counted)
    assert upload_labels.without_upload_labels("Cold Weather - No Magic") == (
        "Cold Weather - No Magic"
    )
    assert labels == []
    assert upload_labels.without_upload_labels("Cold Weather - No Magic - Official Video") == (
        "Cold Weather - No Magic"
    )
    assert labels == ["Official Video"]

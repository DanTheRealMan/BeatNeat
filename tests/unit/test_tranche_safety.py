from math import nextafter
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import deep_research_service as research
from beatneat.application.release_policy import non_original_release_status
from beatneat.automation import service as automation


@pytest.mark.parametrize(
    "score,expected",
    [
        (0.45, True),
        (nextafter(0.45, 0.0), True),
        (nextafter(nextafter(0.45, 0.0), 0.0), False),
        (0.449999, False),
        (0.44, False),
        (float("nan"), False),
    ],
)
def test_legacy_release_score_boundary_only_corrects_one_float_step(score, expected):
    candidate = SimpleNamespace(
        album="Original Album",
        edition="FR · Official",
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        release_group_id="group",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=score,
        release_date=None,
        original_release_date="1979",
        query_summary=(
            "original-album verification v18; precision-guards policy v1"
            "; canonical primary Album release context; "
            "independent structured catalog evidence"
        ),
    )
    kwargs = dict(
        current_album="Original Album", current_album_artist="Artist", current_date="1988"
    )
    assert (
        automation._full_auto_candidate_has_canonical_original_release(candidate, **kwargs)
        is expected
    )
    for field, invalid in (
        ("recording_confidence_score", 0.969999),
        ("query_summary", "original-album verification v18; precision-guards policy v1"),
        ("query_summary", "unverified independent structured catalog evidence"),
        ("provider", "unverified"),
        ("provider_recording_id", None),
        ("provider_release_id", None),
        ("release_group_id", None),
        ("edition", "Bootleg"),
        ("release_date", "2009"),
        ("album", "Greatest Hits"),
    ):
        original = getattr(candidate, field)
        setattr(candidate, field, invalid)
        assert not automation._full_auto_candidate_has_canonical_original_release(
            candidate, **kwargs
        )
        setattr(candidate, field, original)


@pytest.mark.parametrize(
    "current_album,current_owner,expected",
    [
        ("Original Album", "Original Artist", True),
        (" original album ", "ORIGINAL ARTIST", True),
        ("Original Album (Deluxe)", "Original Artist", False),
        ("Other Named Album", "Original Artist", False),
        ("Original Album", "Other Artist", False),
        ("Original Album", None, False),
        ("Greatest Hits", "Original Artist", True),
        ("Contextual Album", "Various Artists", True),
    ],
)
def test_independent_studio_proof_can_confirm_same_album_without_replacement(
    current_album, current_owner, expected
):
    candidate = SimpleNamespace(
        album="Original Album",
        artist="Original Artist",
        edition="Official",
        provider="independent-original-album",
        provider_recording_id="itunes-track-7",
        provider_release_id="itunes-collection-8",
        confidence_score=0.98,
        recording_confidence_score=0.98,
        release_confidence_score=0.50,
        release_date="2004-11-30",
        original_release_date="2004-11-30",
        query_summary="original-album verification v18; precision-guards policy v1"
        "; independent studio album proof v1",
    )
    assert (
        automation._full_auto_candidate_has_canonical_original_release(
            candidate,
            current_album=current_album,
            current_album_artist=current_owner,
            current_date="2005-07-15",
        )
        is expected
    )
    # Same names must not substitute for independent evidence, chronology or confidence.
    for field, invalid in (
        ("query_summary", "unverified catalog suggestion"),
        ("provider_recording_id", "unbound-recording"),
        ("provider_release_id", "unbound-collection"),
        ("recording_confidence_score", 0.97),
        ("release_confidence_score", 0.49),
        ("edition", "Bootleg"),
    ):
        original = getattr(candidate, field)
        setattr(candidate, field, invalid)
        assert not automation._full_auto_candidate_has_canonical_original_release(
            candidate,
            current_album="Original Album",
            current_album_artist="Original Artist",
            current_date="2005",
        )
        setattr(candidate, field, original)
    candidate.release_date = candidate.original_release_date = None
    assert not automation._full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Original Album",
        current_album_artist="Original Artist",
        current_date="2005",
    )


@pytest.mark.parametrize("provider", ["musicbrainz-deep-research", "acoustid+musicbrainz"])
@pytest.mark.parametrize("current_album", ["Greatest Hits", "Original Album"])
def test_later_edition_does_not_prove_original_recording_membership(provider, current_album):
    candidate = SimpleNamespace(
        album="Original Album",
        edition="GB · Official",
        provider=provider,
        provider_recording_id="recording",
        provider_release_id="reissue",
        release_group_id="group",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        release_date="2009-03-30",
        original_release_date="1979-05",
        query_summary="original-album verification v18; precision-guards policy v1"
        "; canonical primary Album release context",
    )
    assert not automation._full_auto_candidate_has_canonical_original_release(
        candidate, current_album=current_album, current_date="1989"
    )
    with pytest.raises(automation._FullAutoExpectedOutcome) as held:
        automation.AutomationService._require_full_auto_release_authority(
            SimpleNamespace(),
            Path("fixture.mp3"),
            SimpleNamespace(current_album=current_album, proposed_album=candidate.album),
            candidate=candidate,
        )
    assert held.value.classification == {"reason": "original_recording_membership_unproven"}
    assert "bonus" in held.value.message


@pytest.mark.parametrize(
    "edition_date,group_date",
    [
        ("1979", "1979-05"),
        ("1980-02", "1979"),
        (None, "1979"),
        ("2009", None),
        ("unknown", "1979"),
    ],
)
def test_recording_linked_membership_guard_is_bounded_to_later_edition_dates(
    edition_date, group_date
):
    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        album="Studio Album",
        provider_release_id="release-1",
        release_date=edition_date,
        original_release_date=group_date,
    )
    assert not automation._candidate_requires_original_tracklist_proof(candidate)


def test_independent_collection_is_not_a_musicbrainz_release_group_membership_claim():
    assert not automation._candidate_requires_original_tracklist_proof(
        SimpleNamespace(
            provider="independent-original-album", release_date="2009", original_release_date="1979"
        )
    )


@pytest.mark.parametrize("proposed", [None, "Existing Album"])
def test_chronology_hold_does_not_expand_unchanged_album_work(proposed):
    item = SimpleNamespace(current_album="Existing Album", proposed_album=proposed)
    # A loaded, acceptable edition needs no further lookup/date proof for unchanged Album.
    automation.AutomationService._require_full_auto_release_authority(
        SimpleNamespace(), Path("fixture.mp3"), item, candidate=SimpleNamespace(edition="Official")
    )


@pytest.mark.parametrize("value", [None, "Official", "US · Official", "Withdrawn", "Bootleg Rock"])
def test_status_guard_does_not_infer_status_from_a_title_or_unknown_value(value):
    assert non_original_release_status(value) is None


@pytest.mark.parametrize("provider", ["musicbrainz-deep-research", "acoustid+musicbrainz"])
@pytest.mark.parametrize("score", [0.37, 0.49])
@pytest.mark.parametrize("date", [None, "unknown", "0000", "9999"])
def test_undated_candidate_is_not_original_album_proof(provider, score, date):
    candidate = SimpleNamespace(
        album="Undated Artist Album",
        provider=provider,
        provider_recording_id="recording-1",
        provider_release_id="release-1",
        release_group_id="group-1",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=score,
        release_date=date,
        original_release_date=None,
        query_summary=(
            "original-album verification v18; precision-guards policy v1"
            ", canonical primary Album release context"
        ),
    )
    assert not automation._full_auto_candidate_has_canonical_original_release(
        candidate, current_album="Greatest Hits", current_date="1990"
    )
    candidate.original_release_date = "1977"
    if provider == "musicbrainz-deep-research" or score >= 0.48:
        assert automation._full_auto_candidate_has_canonical_original_release(
            candidate, current_album="Greatest Hits", current_date="1990"
        )


@pytest.mark.parametrize(
    "album",
    [
        "KCRW Radio FM Broadcast",
        "Live at Wembley",
        "Concert 1990",
        "Greatest Hits Redux",
        "Re-recorded Hits",
        "Rerecordings",
        "Re-Recorded Versions",
        "Re recorded in 2006",
    ],
)
def test_full_auto_holds_version_context_despite_studio_album_proposal(album):
    row = SimpleNamespace(
        current_title="Hold On",
        current_album=album,
        proposed_title="Hold On",
        proposed_album="Boys & Girls",
    )
    assert automation._full_auto_source_version_conflict(row)
    row.proposed_album = album
    assert not automation._full_auto_source_version_conflict(row)


def test_artwork_scope_is_intersection_and_never_implicitly_includes_source(tmp_path):
    source, sibling, unrelated = (tmp_path / name for name in ("a.mp3", "b.mp3", "c.mp3"))
    cohort = automation.AlbumArtworkCohort("Album", "Artist", (source, sibling))
    narrow = automation._scope_artwork_cohort(cohort, source, (source, unrelated))
    assert narrow.paths == (source,)
    with pytest.raises(ValueError, match="selected source"):
        automation._scope_artwork_cohort(cohort, source, (sibling,))
    with pytest.raises(ValueError, match="selected source"):
        automation._scope_artwork_cohort(cohort, source, ())
    assert isinstance(narrow.paths[0], Path)


@pytest.mark.parametrize(
    "edition", ["Bootleg", "US · Bootleg", "Pseudo-Release", "Promotion", "Cancelled"]
)
def test_saved_non_original_candidate_never_supplies_canonical_authority(edition):
    candidate = SimpleNamespace(
        album="Opaque Package",
        edition=edition,
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        release_group_id="group",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        release_date="1994",
        original_release_date="1994",
        query_summary="original-album verification v18; precision-guards policy v1"
        "; canonical primary Album release context",
    )
    for current in ("Greatest Hits", "Opaque Package"):
        assert not automation._full_auto_candidate_has_canonical_original_release(
            candidate, current_album=current, current_date="2006"
        )
        with pytest.raises(automation._FullAutoExpectedOutcome) as held:
            automation.AutomationService._require_full_auto_release_authority(
                SimpleNamespace(),
                Path("fixture.mp3"),
                SimpleNamespace(current_album=current, proposed_album="Opaque Package"),
                candidate=candidate,
            )
        assert held.value.classification == {"reason": "non_original_release_status"}
    candidate.title, candidate.artist = "Fixture Song", "Fixture Artist"
    inventory = SimpleNamespace(album="Greatest Hits", album_artist="Various Artists")
    assert (
        research._retained_fingerprint_proposals(inventory, [candidate], scope="audio_cohort") == ()
    )


@pytest.mark.parametrize(
    "title,held",
    [
        ("Hold On (Live)", True),
        ("Hold On - Acoustic Session", True),
        ("Speed King (Dutch single version: alternate take)", True),
        ("Fixture Song [Alternate Take]", True),
        ("Fixture Song - Radio Edit", True),
        ("Fixture Song (Club Mix)", True),
        ("Fixture Song (Instrumental)", True),
        ("Fixture Song (Take 2)", True),
        ("Fixture Song (Mono Version)", True),
        ("Fixture Song (Clean)", True),
        ("Fixture Song (Explicit)", True),
        ("Fixture Song (2020 Remaster)", False),
        ("Fixture Song (2011)", False),
        ("Take Five", False),
        ("Mix It Up", False),
        ("Live and Let Die", False),
        ("Lively", False),
        ("Deliver", False),
    ],
)
def test_full_auto_version_guard_distinguishes_title_words_from_version_markers(title, held):
    row = SimpleNamespace(
        current_title=title,
        current_album="Old Album",
        proposed_title="Hold On",
        proposed_album="New Album",
    )
    assert automation._full_auto_source_version_conflict(row) is held


@pytest.mark.parametrize(
    "version", ["Alternate Take", "Single Version", "Radio Edit", "Instrumental"]
)
def test_full_auto_source_filename_variant_cannot_be_hidden_by_plain_tags(tmp_path, version):
    row = SimpleNamespace(
        path=str(tmp_path / f"Fixture Artist - Fixture Song ({version}).mp3"),
        current_title="Fixture Song",
        current_album="Old Album",
        proposed_title="Fixture Song",
        proposed_album="New Album",
    )
    assert automation._full_auto_source_version_conflict(row)
    row.proposed_album = row.current_album
    assert not automation._full_auto_source_version_conflict(row)
    row.proposed_album = "New Album"
    row.path = str(tmp_path / "Fixture Artist - Live and Let Die.mp3")
    assert not automation._full_auto_source_version_conflict(row)


@pytest.mark.parametrize(
    "current_album,proposed_album,held",
    [
        ("Let It Be... Naked", "Let It Be", True),
        ("Let It Be\u2026Naked", "Let It Be", True),
        ("Let It Be ... NAKED (Remastered)", "Let It Be", True),
        ("Fixture Album (Naked)", "Fixture Album", True),
        ("Fixture Album [Naked]", "Other Album", True),
        ("Fixture Album - Naked", "Fixture Album", True),
        ("Let It Be... Naked", "Let It Be... Naked", False),
        ("Naked", "Original Album", False),
        ("Naked and True", "Original Album", False),
        ("The Naked Truth", "Original Album", False),
        ("Naked Lunch", "Original Album", False),
        ("Fixture Album (2020 Remaster)", "Fixture Album", False),
    ],
)
def test_explicit_naked_release_qualifier_is_not_a_plain_album_title(
    current_album, proposed_album, held
):
    row = SimpleNamespace(
        current_title="Fixture Song",
        current_album=current_album,
        proposed_title="Fixture Song",
        proposed_album=proposed_album,
    )
    assert automation._full_auto_source_version_conflict(row) is held


@pytest.mark.parametrize("via_filename", [False, True])
def test_explicit_naked_track_qualifier_requires_exact_version_review(tmp_path, via_filename):
    row = SimpleNamespace(
        path=str(tmp_path / "Fixture Artist - Fixture Song (Naked).mp3") if via_filename else None,
        current_title="Fixture Song" if via_filename else "Fixture Song (Naked)",
        current_album="Existing Album",
        proposed_title="Fixture Song",
        proposed_album="Original Album",
    )
    assert automation._full_auto_source_version_conflict(row)


def test_named_mix_qualifier_collapses_adversarial_whitespace_without_changing_values():
    source = "Fixture Album... Naked" + " \t\u2003" * 30_000
    row = SimpleNamespace(
        current_title="Fixture Song",
        current_album=source + "extra words",
        proposed_title="Fixture Song",
        proposed_album="Original Album",
    )
    assert not automation._full_auto_source_version_conflict(row)
    assert row.current_album == source + "extra words"
    row.current_album = source + "(Remastered)"
    assert automation._full_auto_source_version_conflict(row)
    assert row.current_album == source + "(Remastered)"

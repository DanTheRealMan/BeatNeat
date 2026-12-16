"""Full Auto tiers for the single / later-album user policy."""

from types import SimpleNamespace

import pytest

from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    LATE_EDITION_CATALOG_PROOF_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    AlbumChoicePolicy,
)
from beatneat.automation.service import (
    _candidate_album_is_not_materially_later,
    _candidate_requires_original_tracklist_proof,
    _full_auto_candidate_has_canonical_original_release,
)

_CANONICAL = ", canonical primary Album release context"


def _candidate(summary: str, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "recording-1",
        "provider_release_id": "release-1",
        "release_group_id": "group-1",
        "title": "The Christmas Blues",
        "artist": "Dean Martin",
        "album": "The Christmas Blues / If I Should Love Again",
        "edition": "US · Official",
        "release_date": "1953",
        "original_release_date": "1953",
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.45,
        "query_summary": f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {PRECISION_GUARDS_POLICY_MARKER}"
        + summary,
    } | changes
    return SimpleNamespace(**values)


def _gate(
    candidate: SimpleNamespace,
    current_date: str = "2003",
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> bool:
    return _full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Now That's What I Call Christmas! 2",
        current_album_artist="Various Artists",
        current_date=current_date,
        policy=policy,
    )


def test_pre_lp_era_single_only_original_is_automatic() -> None:
    assert _gate(_candidate(f"; {ORIGINAL_SINGLE_MARKER}"))


@pytest.mark.parametrize(
    "changes",
    [
        {"original_release_date": "1993", "release_date": "1993"},  # later singles: Review
        {"recording_confidence_score": 0.90},  # weaker identity
        {"provider_release_id": None},  # no canonical single release
    ],
)
def test_other_single_only_originals_stay_in_review(changes) -> None:
    assert not _gate(_candidate(f"; {ORIGINAL_SINGLE_MARKER}", **changes))


def test_single_only_never_uses_an_album_branch() -> None:
    # 0.45 release confidence plus independent catalog evidence satisfies an album branch; a
    # single-only proposal is decided by its own rule instead.
    summary = (
        f"{_CANONICAL}, plus independent structured catalog evidence; {ORIGINAL_SINGLE_MARKER}"
    )
    candidate = _candidate(summary, original_release_date="1993", release_date="1993")
    assert not _gate(candidate)


def _album(summary: str, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "album": "Later Album",
        "original_release_date": "1966",
        "release_date": "1966",
        "release_confidence_score": 0.49,
    } | changes
    return _candidate(_CANONICAL + summary, **values)


def test_later_album_that_collected_the_single_is_not_materially_later() -> None:
    plain = _album("")
    later = _album(f"; {SINGLE_LATER_ALBUM_MARKER}")
    assert not _candidate_album_is_not_materially_later(plain, "1962")
    assert _candidate_album_is_not_materially_later(later, "1962")
    assert _gate(later, current_date="1962")


def test_much_later_album_needs_catalog_proof() -> None:
    much_later = _album(f"; {SINGLE_LATER_ALBUM_MARKER}; {SINGLE_MUCH_LATER_ALBUM_MARKER}")
    assert not _gate(much_later, current_date="1962")
    proven = _album(
        f"; {SINGLE_LATER_ALBUM_MARKER}; {SINGLE_MUCH_LATER_ALBUM_MARKER}; "
        f"{LATE_EDITION_CATALOG_PROOF_MARKER}"
    )
    # The 0.7.73 rule (album_choice_single_much_later_album=later_album): a catalog's proof of
    # the tracklist lets the much later album through.
    assert _gate(
        proven,
        current_date="1962",
        policy=AlbumChoicePolicy(single_much_later_album="later_album"),
    )
    # 0.7.84 (ruling r, the default): the single stays the album, proof or not.
    assert not _gate(proven, current_date="1962")


def test_late_edition_catalog_proof_satisfies_original_tracklist_requirement() -> None:
    reissue = _album("", original_release_date="1990", release_date="2021-02-26")
    assert _candidate_requires_original_tracklist_proof(reissue)
    proven = _album(
        f"; {LATE_EDITION_CATALOG_PROOF_MARKER}",
        original_release_date="1990",
        release_date="2021-02-26",
    )
    assert not _candidate_requires_original_tracklist_proof(proven)


def test_possible_debut_on_the_files_own_compilation_stays_in_review() -> None:
    from beatneat.application.release_policy import SOURCE_COMPILATION_DEBUT_MARKER

    later = {"original_release_date": "1992", "release_date": "1992"}
    # Fresh research marks the possible debut; without the marker the one-year regional
    # tolerance for hit compilations still applies.
    assert _gate(_album("", **later), current_date="1991")
    assert not _gate(_album(f"; {SOURCE_COMPILATION_DEBUT_MARKER}", **later), current_date="1991")
    # A proposal reused from an earlier run has no such analysis: the dates decide.
    reused = _album("", **later)
    reused.query_summary = (
        "Deep Research retained canonical primary Album release context from the exact current "
        "source snapshot (original-album verification v18; precision-guards policy v1"
        "). Human review remains required."
    )
    reused.release_confidence_score = 0.49
    assert not _gate(reused, current_date="1991")
    assert _gate(reused, current_date="1992")


def test_fingerprint_naming_other_recordings_needs_an_exact_version_match() -> None:
    from beatneat.application.release_policy import (
        EXACT_CATALOG_VERSION_MARKER,
        FINGERPRINT_DISAGREES_MARKER,
    )

    assert not _gate(_album(f"; {FINGERPRINT_DISAGREES_MARKER}"), current_date="1970")
    assert _gate(
        _album(f"; {FINGERPRINT_DISAGREES_MARKER}; {EXACT_CATALOG_VERSION_MARKER}"),
        current_date="1970",
    )


def test_edit_not_released_in_the_album_era_stays_in_review() -> None:
    from beatneat.application.release_policy import (
        EDIT_ERA_UNPROVEN_MARKER,
        EXACT_CATALOG_TRACK_MARKER,
    )

    edit = _album(f"; {EXACT_CATALOG_TRACK_MARKER}", original_release_date="1963")
    assert _gate(edit, current_date="1988")
    assert not _gate(
        _album(f"; {EXACT_CATALOG_TRACK_MARKER}; {EDIT_ERA_UNPROVEN_MARKER}"),
        current_date="1988",
    )

"""0.7.94 part B, A8: the identity check before research
(``identity_fingerprint_conflict``): the AcoustID top match names another act's recording than the
tags (Tool "Schism" under another act's tags), an AcoustID match with no MusicBrainz recording far
from every library copy (a likely sound-alike), a stored fingerprint the
match's library copies refute (#1273), and a file fpcalc could not read. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from tests.temporary_inventory import TemporaryInventory, temporary_inventory
from tests.unit.application.test_v0784_curation_rules import _Catalog, _recording, _release
from tests.unit.application.test_v0791_curation_rules import _evidence, _research_full
from tests.unit.application.test_v0792_curation_rules import _prints

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.fingerprint_identity_check import IdentityCheck, IdentityConflict
from beatneat.application.release_policy import (
    DEFAULT_ALBUM_CHOICE_POLICY,
    FINGERPRINT_REFRESH_NOTE,
    IDENTITY_CONFLICT_FINGERPRINT_MARKER,
    IDENTITY_RISK_FINGERPRINT_MARKER,
    UNFINGERPRINTABLE_MARKER,
)
from beatneat.domain.identification import CandidateProposal

_SCHISM = "11111111-0000-4000-8784-000000000100"
_OTHER = "11111111-0000-4000-8784-000000000101"


def _policy(choice: str) -> Any:
    # 0.7.96 (ruling cv): the catalog's recordings run as long as the file, so the length and the
    # fingerprint would decide without a hold; A8 alone is tested under tags_and_folder (ruling cv
    # itself: test_v0796a_curation_rules.py).
    return replace(
        DEFAULT_ALBUM_CHOICE_POLICY,
        identity_fingerprint_conflict=choice,
        length_fingerprint_identity="tags_and_folder",
    )


def _schism_catalog() -> _Catalog:
    return _Catalog(
        _recording(
            100, "Schism", "Tool",
            _release("Lateralus", "2001-05-15", credit="Tool", group="group-lateralus"),
        ),
        _recording(
            101, "Other Song", "Other Act",
            _release("Other Album", "1999-03-01", credit="Other Act", group="group-other"),
        ),
    )  # fmt: skip


def _research_schism(
    choice: str = "hold_for_listen",
    score: float = 0.95,
    *,
    inventory: TemporaryInventory | None = None,
) -> tuple[list[Any], str]:
    return _research_full(
        _schism_catalog(), title="Other Song", artist="Other Act", album="Other Album",
        album_artist="Other Act", file_name="track01.mp3", leads=((score, (_SCHISM,)),),
        policy=_policy(choice), inventory=inventory,
    )  # fmt: skip


def test_a_fingerprint_naming_another_act_is_held_for_a_listen() -> None:
    with temporary_inventory() as inventory:
        candidates, summary = _research_schism(inventory=inventory)
        assert candidates
        kinds = {item.kind for item in _evidence(inventory[1], candidates[0])}
    assert all(IDENTITY_CONFLICT_FINGERPRINT_MARKER in item.query_summary for item in candidates)
    assert any(item.title == "Schism" for item in candidates)  # researched first
    assert "another act's recording" in summary and "Tool - Schism" in summary
    assert "identity_conflict_fingerprint" in kinds


def test_fingerprint_identity_leads_with_the_fingerprints_recording_without_a_hold() -> None:
    candidates, summary = _research_schism("fingerprint_identity")

    assert candidates[0].title == "Schism"
    assert all(
        IDENTITY_CONFLICT_FINGERPRINT_MARKER not in item.query_summary for item in candidates
    )
    assert "another act's recording" in summary


def test_tags_and_a_weak_match_check_nothing() -> None:
    for candidates, summary in (_research_schism("tags"), _research_schism(score=0.80)):
        assert all(
            IDENTITY_CONFLICT_FINGERPRINT_MARKER not in item.query_summary for item in candidates
        )
        assert "identity_conflict_fingerprint" not in summary


def test_a_matching_identity_is_left_alone() -> None:
    candidates, summary = _research_full(
        _schism_catalog(), title="Schism", artist="Tool", album="Lateralus", album_artist="Tool",
        leads=((0.97, (_SCHISM,)),),
    )  # fmt: skip

    assert candidates[0].album == "Lateralus"
    assert all(
        IDENTITY_CONFLICT_FINGERPRINT_MARKER not in item.query_summary
        and IDENTITY_RISK_FINGERPRINT_MARKER not in item.query_summary
        for item in candidates
    )
    assert FINGERPRINT_REFRESH_NOTE not in summary


def _copy(fingerprint: str, index: int, *, title: str, artist: str, album: str) -> dict[str, Any]:
    return {
        "artist": artist,
        "title": title,
        "album": album,
        "album_artist": artist,
        "date": "1995-08-01",
        "recording_id": f"copy-recording-{index}",
        "release_group_id": f"copy-group-{index}",
        "fingerprint": fingerprint,
    }


def test_an_unlinked_match_far_from_every_copy_is_a_likely_sound_alike() -> None:
    """Example: chart-folder files such as "Gangsta's Paradise" whose AcoustID
    match links to no MusicBrainz recording and whose fingerprint is 0.3-0.48 from every copy."""

    file_print, far_one = _prints(110, 0.40)
    _same, far_two = _prints(110, 0.45)
    catalog = _Catalog(
        _recording(
            110, "Gangsta's Paradise", "Coolio",
            _release("Gangsta's Paradise", "1995-11-07", credit="Coolio", group="group-gp"),
        )
    )  # fmt: skip
    copies = tuple(
        _copy(
            print_, index, title="Gangsta's Paradise", artist="Coolio", album="Gangsta's Paradise"
        )
        for index, print_ in enumerate((far_one, far_two))
    )
    candidates, summary = _research_full(
        catalog, title="Gangsta's Paradise", artist="Coolio", album="Billboard 1995",
        album_artist="Various Artists", fingerprint=file_print, leads=((0.85, ()),),
        copies=copies,
    )  # fmt: skip

    assert candidates
    assert all(IDENTITY_RISK_FINGERPRINT_MARKER in item.query_summary for item in candidates)
    assert "links to no MusicBrainz recording" in summary and "sound-alike" in summary


def test_a_copy_that_matches_is_no_sound_alike() -> None:
    file_print, matching = _prints(111, 0.03)
    catalog = _Catalog(
        _recording(
            111, "Angel", "Shaggy", _release("Hot Shot", "2000-08-08", credit="Shaggy"),
        )
    )  # fmt: skip
    candidates, summary = _research_full(
        catalog, title="Angel", artist="Shaggy", album="Hits 2001",
        album_artist="Various Artists", fingerprint=file_print, leads=((0.85, ()),),
        copies=(_copy(matching, 1, title="Angel", artist="Shaggy", album="Hot Shot"),),
    )  # fmt: skip

    assert all(IDENTITY_RISK_FINGERPRINT_MARKER not in item.query_summary for item in candidates)
    assert "identity_risk_fingerprint" not in summary


def test_a_stored_fingerprint_the_matchs_copies_refute_is_refreshed() -> None:
    """#1273: AcoustID names "Ramblin' Man" at 0.90 while the stored fingerprint matches none of
    the song's library copies: the run asks the completion pass for a fresh fingerprint."""

    ramblin = "11111111-0000-4000-8784-000000000120"
    file_print, far_one = _prints(120, 0.42)
    _same, far_two = _prints(120, 0.40)
    catalog = _Catalog(
        _recording(
            120, "Ramblin' Man", "The Allman Brothers Band",
            _release(
                "Brothers and Sisters", "1973-08-01", credit="The Allman Brothers Band",
                group="group-bas",
            ),
        )
    )  # fmt: skip
    copies = tuple(
        _copy(
            print_, index, title="Ramblin' Man", artist="The Allman Brothers Band",
            album="Brothers and Sisters",
        )
        for index, print_ in enumerate((far_one, far_two))
    )  # fmt: skip
    _candidates, summary = _research_full(
        catalog, title="Ramblin' Man", artist="The Allman Brothers Band", album="Hits",
        fingerprint=file_print, leads=((0.92, (ramblin,)),), copies=copies,
    )  # fmt: skip

    assert FINGERPRINT_REFRESH_NOTE in summary


def _service() -> DeepResearchService:
    from tests.unit.application.test_v0784_curation_rules import _NoCatalogs

    return DeepResearchService(
        session_factory=None,  # type: ignore[arg-type]
        musicbrainz=_schism_catalog(),  # type: ignore[arg-type]
        original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
        now=lambda: datetime(2026, 11, 1, tzinfo=UTC),
    )


def _proposal(title: str, artist: str) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=None,
        provider_release_id=None,
        title=title,
        artist=artist,
        album="Album",
        release_group_id=None,
        release_date="2001",
        original_release_date="2001",
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary="Deep Research. Human review remains required.",
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
    )


def test_an_unreadable_file_is_unfingerprintable() -> None:
    service = _service()
    service._track_state.identity_check = None
    proposals = (_proposal("Song", "Act"),)

    marked, note, flagged = service._with_identity_check(proposals, unavailable=True)
    assert flagged and note is not None and "unfingerprintable" in note
    assert UNFINGERPRINTABLE_MARKER in marked[0].query_summary

    service._album_choice = _policy("tags")
    plain, none, not_flagged = service._with_identity_check(proposals, unavailable=True)
    assert plain == proposals and none is None and not not_flagged


def test_the_check_result_marks_and_promotes() -> None:
    service = _service()
    service._track_state.identity_check = IdentityCheck(
        conflict=IdentityConflict("Tool", "Schism", 0.95, _SCHISM, "Other Act", "Other Song"),
        refresh="AcoustID disagrees",
    )
    proposals = (_proposal("Other Song", "Other Act"), _proposal("Schism", "Tool"))

    held, note, flagged = service._with_identity_check(proposals, unavailable=False)
    assert flagged and note is not None and FINGERPRINT_REFRESH_NOTE in note
    assert all(IDENTITY_CONFLICT_FINGERPRINT_MARKER in item.query_summary for item in held)

    service._album_choice = _policy("fingerprint_identity")
    led, _note, _flagged = service._with_identity_check(proposals, unavailable=False)
    assert led[0].title == "Schism"
    assert all(IDENTITY_CONFLICT_FINGERPRINT_MARKER not in item.query_summary for item in led)

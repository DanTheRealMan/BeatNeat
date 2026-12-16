"""0.7.92: rules (bu)-(by) (fourth set), each the
default of a setting.

Synthetic MusicBrainz data shaped like real library examples: Guns N' Roses' "Knockin' on Heaven's
Door" from Days of Thunder (bu), Frankie Laine's "Rawhide" and Hell Bent for Leather (bv), the 1957
Decca "Around the World" split single (bw), Crowded House's live "Don't Dream It's Over" on the
bonus disc of Recurring Dream (bx) and Black Lab's "Keep Myself Awake" (by). No provider is
contacted.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import TemporaryInventory, temporary_inventory
from tests.unit.application.test_v0784_curation_rules import _Catalog, _recording, _release
from tests.unit.application.test_v0791_curation_rules import _evidence, _research_full

from beatneat.application import deep_research_service as research
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.library_copies import ApprovedCopy
from beatneat.application.release_policy import (
    ALBUM_CHOICE_RESEARCH_FIELDS,
    BONUS_EDITION_TRACK_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    HITS_BONUS_DISC_EDITION_MARKER,
    HITS_BONUS_DISC_REVIEW_MARKER,
    HITS_COLLECTION_MARKER,
    NEAR_MATCH_MIX_MARKER,
    NEAR_MATCH_MIX_REVIEW_MARKER,
    RERECORDING_OWN_ALBUM_MARKER,
    SOUNDTRACK_ORIGINAL_KEPT_MARKER,
    SOUNDTRACK_RERECORDING_UNDECIDED_MARKER,
    SPLIT_SINGLE_MARKER,
    THEMES_COLLECTION_ALBUM_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
)
from beatneat.application.settings_profile import V0792_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.domain.chromaprint import (
    compress_fingerprint,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)
from beatneat.domain.curation_rules_0792 import (
    is_near_match,
    names_acoustic_or_live,
    similar_length,
    split_single_act_of,
    split_single_acts,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzEdition, MusicBrainzEditionTrack

_NOW = datetime(2026, 10, 31, tzinfo=UTC)


def test_the_settings_and_the_research_stamp() -> None:
    settings = UserSettings()
    defaults = {
        "album_choice_near_match_mix": "closest_album",
        "album_choice_themes_collection": "album",
        "album_artist_split_single": "track_act",
        "album_choice_hits_bonus_disc": "bonus_disc_edition",
        "album_choice_soundtrack_rerecording": "by_recording",
        "duration_mismatch_hold": "hold_for_listen",
    }
    assert {field: getattr(settings, field) for field in defaults} == defaults
    assert set(defaults) <= set(V0792_PROFILE_FIELDS)
    fields = {
        "near_match_mix",
        "themes_collection",
        "split_single_album_artist",
        "hits_bonus_disc",
        "soundtrack_rerecording",
        "duration_mismatch",
    }
    assert fields <= set(ALBUM_CHOICE_RESEARCH_FIELDS)
    for field, value in (
        ("near_match_mix", "own_release"),
        ("near_match_mix", "review"),
        ("themes_collection", "compilation"),
        ("split_single_album_artist", "a_side_act"),
        ("split_single_album_artist", "various_artists"),
        ("hits_bonus_disc", "research_order"),
        ("hits_bonus_disc", "review"),
        ("soundtrack_rerecording", "soundtrack"),
        ("soundtrack_rerecording", "review"),
        ("duration_mismatch", "decoded_length"),
    ):
        changed = AlbumChoicePolicy(**{field: value})  # type: ignore[arg-type]
        assert changed.research_stamp != DEFAULT_ALBUM_CHOICE_POLICY.research_stamp, field


# ---- pure helpers --------------------------------------------------------------------------------


def test_near_match_and_similar_length() -> None:
    assert not is_near_match(0.05)  # a match: the same recording
    assert is_near_match(0.16) and is_near_match(0.30)
    assert not is_near_match(0.31)  # another recording
    assert not is_near_match(0.2, overlap_items=100)  # too little overlap
    assert not is_near_match(None)
    assert similar_length(336.0, 340.0)
    assert not similar_length(336.0, 400.0)
    assert not similar_length(None, 300.0)


def test_split_single_acts() -> None:
    split = _release(
        "Around the World", "1957", primary="Single",
        credit="Victor Young and His Singing Strings / Bing Crosby",
    )  # fmt: skip
    acts = split_single_acts(split)
    assert acts == ("Victor Young and His Singing Strings", "Bing Crosby")
    assert split_single_act_of(acts, "Bing Crosby") == "Bing Crosby"
    assert split_single_act_of(acts, "Victor Young and His Singing Strings") == acts[0]
    assert split_single_act_of(acts, "Frank Sinatra") is None
    album = _release("Around the World", "1957", credit="A / B")
    assert split_single_acts(album) is None  # an album is no split single
    various = _release("Hits", "1957", primary="Single", credit="Various Artists")
    assert split_single_acts(various) is None
    assert split_single_acts(_release("Song", "1957", primary="Single", credit="Act")) is None


@pytest.mark.parametrize(
    ("title", "named"),
    [
        ("Unplugged", True),
        ("Acoustic Sessions", True),
        ("Live at the Roxy", True),
        ("Keep Myself Awake", False),
        ("Buffy the Vampire Slayer: The Album", False),
    ],
)
def test_names_acoustic_or_live(title: str, named: bool) -> None:
    assert names_acoustic_or_live(title) is named


def _prints(seed: int, flip_share: float) -> tuple[str, str]:
    """A fingerprint and a copy of it with ``flip_share`` of its bits flipped."""

    generator = random.Random(seed)
    items = [generator.getrandbits(32) for _index in range(400)]
    flipper = random.Random(seed + 1000)
    near = [
        item ^ sum(1 << bit for bit in range(32) if flipper.random() < flip_share) for item in items
    ]
    return compress_fingerprint(items, algorithm=1), compress_fingerprint(near, algorithm=1)


def test_the_comparison_aligns_a_longer_lead_in_and_keeps_the_raw_score() -> None:
    generator = random.Random(7)
    items = [generator.getrandbits(32) for _index in range(600)]
    shifted = [generator.getrandbits(32) for _index in range(60)] + items[:540]  # about 7.4 s
    comparison = fingerprint_bit_error_rate(items, shifted)
    assert comparison is not None
    assert comparison.bit_error_rate == 0.0
    assert comparison.offset_items == 60
    assert comparison.raw_bit_error_rate is not None and comparison.raw_bit_error_rate > 0.4
    file_print, near_print = _prints(3, 0.2)
    left, right = decompress_fingerprint(file_print), decompress_fingerprint(near_print)
    assert left is not None and right is not None
    near = fingerprint_bit_error_rate(left.items, right.items)
    assert near is not None and is_near_match(near.bit_error_rate)


# ---- ruling bu: a soundtrack mix takes the album it is closest to -----------------------------


def _knockin(*, album_on_mb: bool = True) -> _Catalog:
    soundtrack = _release(
        "Days of Thunder", "1990-06-26", "Soundtrack", credit="Various Artists",
        group="group-days-of-thunder",
    )  # fmt: skip
    recordings = [
        _recording(
            50, "Knockin' on Heaven's Door", "Guns N' Roses", soundtrack, duration_ms=336_000
        )
    ]
    if album_on_mb:
        album = _release(
            "Use Your Illusion II", "1991-09-17", credit="Guns N' Roses", group="group-uyi2"
        )
        recordings.append(
            _recording(51, "Knockin' on Heaven's Door", "Guns N' Roses", album, duration_ms=337_000)
        )
    return _Catalog(*recordings)


def _research_knockin(
    catalog: _Catalog,
    policy: AlbumChoicePolicy | None = None,
    *,
    flip: float = 0.2,
    inventory: TemporaryInventory | None = None,
) -> tuple[list[Any], str]:
    file_print, near_print = _prints(11, flip)
    copy = {
        "artist": "Guns N' Roses",
        "title": "Knockin' on Heaven's Door",
        "album": "Use Your Illusion II",
        "album_artist": "Guns N' Roses",
        "date": "1991-09-17",
        "fingerprint": near_print,
        "release_group_id": "group-uyi2",
    }
    return _research_full(
        catalog, title="Knockin' on Heaven's Door", artist="Guns N' Roses",
        album="Days of Thunder", seconds=336.0, fingerprint=file_print,
        leads=((0.95, ("11111111-0000-4000-8784-000000000050",)),), copies=(copy,),
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY, inventory=inventory,
    )  # fmt: skip


def test_ruling_bu_research_that_already_leads_with_the_album_is_kept() -> None:
    # MusicBrainz carries the album recording and research ranks it first: nothing to move.
    candidates, _summary = _research_knockin(_knockin())

    assert candidates[0].album == "Use Your Illusion II"


def test_ruling_bu_the_soundtrack_mix_takes_the_closest_album() -> None:
    # Research knows only the soundtrack mix; the approved copy of the album version is close.
    with temporary_inventory() as inventory:
        candidates, summary = _research_knockin(_knockin(album_on_mb=False), inventory=inventory)
        evidence = [item.summary for item in _evidence(inventory[1], candidates[0])]

    first = candidates[0]
    assert first.album == "Use Your Illusion II"
    assert first.album_artist == "Guns N' Roses"
    assert first.provider == "library-copy"
    # Only the copy names the album: Review confirms it.
    assert NEAR_MATCH_MIX_REVIEW_MARKER in first.query_summary
    assert "(Soundtrack mix close to the album version)" in summary
    assert candidates[1].album == "Days of Thunder"
    assert any("bit error 0.2" in text for text in evidence)


def test_ruling_bu_own_release_and_review() -> None:
    own, _summary = _research_knockin(
        _knockin(album_on_mb=False), AlbumChoicePolicy(near_match_mix="own_release")
    )
    assert own[0].album == "Days of Thunder"
    assert not any(NEAR_MATCH_MIX_REVIEW_MARKER in item.query_summary for item in own)
    review, _summary = _research_knockin(
        _knockin(album_on_mb=False), AlbumChoicePolicy(near_match_mix="review")
    )
    assert review[0].album == "Days of Thunder"
    assert NEAR_MATCH_MIX_REVIEW_MARKER in review[0].query_summary
    assert review[1].album == "Use Your Illusion II"
    assert NEAR_MATCH_MIX_REVIEW_MARKER in review[1].query_summary


def _proposal(album: str, album_artist: str | None, summary: str, rank: int) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=f"recording-{rank}",
        provider_release_id=f"release-{rank}",
        title="Knockin' on Heaven's Door",
        artist="Guns N' Roses",
        album=album,
        release_group_id="group-uyi2" if album == "Use Your Illusion II" else f"group-{rank}",
        release_date="1991",
        original_release_date="1991",
        edition=None,
        source_url=None,
        confidence_score=0.9 - rank / 100,
        rank=rank,
        query_summary=summary,
        retrieved_at=_NOW,
        album_artist=album_artist,
    )


def test_ruling_bu_research_own_album_proposal_is_promoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copy = ApprovedCopy(
        path="copy.mp3",
        artist="Guns N' Roses",
        title="Knockin' on Heaven's Door",
        album="Use Your Illusion II",
        recording_id=None,
        release_group_id="group-uyi2",
        fingerprint_matches=False,
        album_artist="Guns N' Roses",
        date="1991-09-17",
        bit_error_rate=0.21,
        duration_seconds=337.0,
        approved=True,
    )
    monkeypatch.setattr(research, "approved_copies", lambda *_args, **_kwargs: (copy,))
    service = DeepResearchService(
        session_factory=None,  # type: ignore[arg-type]
        musicbrainz=_Catalog(),
        original_album_web=None,
        now=lambda: _NOW,
    )
    inventory = SimpleNamespace(
        id=1,
        path=Path("Guns N' Roses - Knockin' on Heaven's Door.mp3"),
        title="Knockin' on Heaven's Door",
        artist="Guns N' Roses",
        fingerprint="AQAA",
        duration_seconds=336.0,
        fingerprint_duration_seconds=336.0,
        header_duration_seconds=None,
    )
    soundtrack = _proposal("Days of Thunder", "Various Artists", f"x; {VA_ORIGINAL_MARKER}.", 1)
    album = _proposal("Use Your Illusion II", None, "Deep Research used tags.", 2)

    proposals, note = service._with_near_match_mix(inventory, (soundtrack, album))  # type: ignore[arg-type]

    assert [item.album for item in proposals] == ["Use Your Illusion II", "Days of Thunder"]
    assert NEAR_MATCH_MIX_MARKER in proposals[0].query_summary  # research proves the album
    assert NEAR_MATCH_MIX_REVIEW_MARKER not in proposals[0].query_summary
    assert note is not None and "(Soundtrack mix close to the album version)" in note


@pytest.mark.parametrize("flip", [0.02, 0.45])
def test_ruling_bu_a_match_or_another_recording_is_no_near_match(flip: float) -> None:
    candidates, _summary = _research_knockin(_knockin(), flip=flip)

    assert not any(NEAR_MATCH_MIX_MARKER in item.query_summary for item in candidates)


# ---- ruling bv: a themed album of the act's earlier themes is the album -----------------------

_RAWHIDE_ID = "11111111-0000-4000-8784-000000000060"


def _rawhide() -> _Catalog:
    single = _release("Rawhide", "1958-11", primary="Single", credit="Frankie Laine")
    album = _release(
        "Hell Bent for Leather!", "1961", credit="Frankie Laine", group="group-hell-bent"
    )
    themes = ("Bowie Knife", "Gunfight at the O.K. Corral", "Wanted Man", "3:10 to Yuma")
    tracks = [MusicBrainzEditionTrack(1, 10, 1, "Rawhide", _RAWHIDE_ID, "1958-11")]
    tracks += [
        MusicBrainzEditionTrack(1, 10, index, title, f"theme-{index}", "1957")
        for index, title in enumerate(themes, start=2)
    ]
    tracks += [
        MusicBrainzEditionTrack(1, 10, index, f"Western {index}", f"western-{index}", "1955")
        for index in range(6, 11)
    ]
    edition = MusicBrainzEdition(album.release_id, "1961", "US", 1, tuple(tracks))
    return _Catalog(
        _recording(60, "Rawhide", "Frankie Laine", single, album, duration_ms=135_000),
        editions={"group-hell-bent": (edition,)},
    )


def _research_rawhide(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    candidates, _summary = _research_full(
        _rawhide(), title="Rawhide", artist="Frankie Laine", album="TV Themes", seconds=135.0,
        leads=((0.97, (_RAWHIDE_ID,)),), policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip
    return candidates


def test_ruling_bv_the_themed_album_is_the_album() -> None:
    first = _research_rawhide()[0]

    assert first.album == "Hell Bent for Leather!"
    assert THEMES_COLLECTION_ALBUM_MARKER in first.query_summary
    assert HITS_COLLECTION_MARKER not in first.query_summary


def test_ruling_bv_compilation_keeps_the_hits_collection_mark() -> None:
    candidates = _research_rawhide(AlbumChoicePolicy(themes_collection="compilation"))

    album = next(item for item in candidates if item.album == "Hell Bent for Leather!")
    # A hits collection of earlier recordings: marked, so Full Auto and Review hold it.
    assert HITS_COLLECTION_MARKER in album.query_summary
    assert THEMES_COLLECTION_ALBUM_MARKER not in album.query_summary


# ---- ruling bw: a split single keeps each track's own act ------------------------------------


def _around_the_world() -> _Catalog:
    single = _release(
        "Around the World", "1957", primary="Single",
        credit="Victor Young and His Singing Strings / Bing Crosby",
    )  # fmt: skip
    return _Catalog(
        _recording(70, "Around the World", "Victor Young and His Singing Strings", single),
        _recording(71, "Around the World", "Bing Crosby", single),
    )


def _research_split(artist: str, policy: AlbumChoicePolicy | None = None) -> Any:
    candidates, _summary = _research_full(
        _around_the_world(), title="Around the World", artist=artist,
        album="Movie Themes", policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip
    return next(item for item in candidates if item.album == "Around the World")


def test_ruling_bw_each_side_keeps_its_own_act() -> None:
    young = _research_split("Victor Young and His Singing Strings")
    crosby = _research_split("Bing Crosby")

    for proposal in (young, crosby):
        assert SPLIT_SINGLE_MARKER in proposal.query_summary
        assert proposal.album_artist is None  # the written artist, the track's own act
    assert young.artist == "Victor Young and His Singing Strings"
    assert crosby.artist == "Bing Crosby"


def test_ruling_bw_the_a_side_act_and_various_artists() -> None:
    a_side = _research_split(
        "Bing Crosby", AlbumChoicePolicy(split_single_album_artist="a_side_act")
    )
    assert a_side.album_artist == "Victor Young and His Singing Strings"
    various = _research_split(
        "Bing Crosby", AlbumChoicePolicy(split_single_album_artist="various_artists")
    )
    assert various.album_artist == "Various Artists"


# ---- ruling bx: a hits collection's bonus disc ------------------------------------------------

_LIVE_ID = "11111111-0000-4000-8784-000000000080"


def _recurring_dream() -> _Catalog:
    limited = _release(
        "Recurring Dream: The Very Best of Crowded House", "1996-06-24", "Compilation",
        credit="Crowded House", group="group-recurring-dream", group_date="1996-06-24",
    )  # fmt: skip
    standard_tracks = tuple(
        MusicBrainzEditionTrack(1, 19, index, f"Hit {index}", f"hit-{index}", "1986")
        for index in range(1, 20)
    )
    standard = MusicBrainzEdition("standard-edition", "1996-06-24", "GB", 1, standard_tracks)
    bonus = tuple(
        MusicBrainzEditionTrack(
            2, 10, index, f"Live {index}" if index != 7 else "Don't Dream It's Over (live)",
            _LIVE_ID if index == 7 else f"live-{index}", "1996-06-24",
        )
        for index in range(1, 11)
    )  # fmt: skip
    edition = MusicBrainzEdition(limited.release_id, "1996-06-24", "GB", 2, standard_tracks + bonus)
    return _Catalog(
        _recording(80, "Don't Dream It's Over (live)", "Crowded House", limited),
        editions={"group-recurring-dream": (standard, edition)},
    )


def _research_live(policy: AlbumChoicePolicy | None = None) -> list[Any]:
    candidates, _summary = _research_full(
        _recurring_dream(), title="Don't Dream It's Over (live)", artist="Crowded House",
        album="Live Hits", leads=((0.96, (_LIVE_ID,)),),
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip
    return candidates


def test_ruling_bx_the_bonus_disc_edition_and_its_disc() -> None:
    first = _research_live()[0]

    assert first.album == "Recurring Dream: The Very Best of Crowded House"
    assert (first.release_disc_number, first.release_disc_total) == (2, 2)
    assert (first.release_track_number, first.release_track_total) == (7, 10)
    assert first.release_date == "1996-06-24"
    assert HITS_BONUS_DISC_EDITION_MARKER in first.query_summary
    assert BONUS_EDITION_TRACK_MARKER not in first.query_summary


def test_ruling_bx_research_order_and_review() -> None:
    plain = _research_live(AlbumChoicePolicy(hits_bonus_disc="research_order"))
    assert not any(HITS_BONUS_DISC_EDITION_MARKER in item.query_summary for item in plain)
    review = _research_live(AlbumChoicePolicy(hits_bonus_disc="review"))
    assert HITS_BONUS_DISC_REVIEW_MARKER in review[0].query_summary
    assert review[0].release_disc_number == 2


# ---- ruling by: a soundtrack original and its acoustic re-recording ---------------------------

_ORIGINAL_ID = "11111111-0000-4000-8784-000000000090"
_ACOUSTIC_ID = "11111111-0000-4000-8784-000000000091"


def _keep_myself_awake() -> _Catalog:
    buffy = _release(
        "Buffy the Vampire Slayer: The Album", "1999-11-23", "Soundtrack",
        credit="Various Artists", group="group-buffy",
    )  # fmt: skip
    unplugged = _release("Unplugged", "2011-03-01", credit="Black Lab", group="group-unplugged")
    return _Catalog(
        _recording(90, "Keep Myself Awake", "Black Lab", buffy, duration_ms=240_000),
        _recording(91, "Keep Myself Awake", "Black Lab", unplugged, duration_ms=200_000),
    )


def _research_awake(
    seconds: float,
    lead: str | None,
    policy: AlbumChoicePolicy | None = None,
) -> list[Any]:
    candidates, _summary = _research_full(
        _keep_myself_awake(), title="Keep Myself Awake", artist="Black Lab",
        album="Black Lab Hits", seconds=seconds,
        leads=() if lead is None else ((0.95, (lead,)),),
        policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    )  # fmt: skip
    return candidates


def test_ruling_by_the_original_stays_on_the_soundtrack() -> None:
    first = _research_awake(240.0, _ORIGINAL_ID)[0]

    assert first.album == "Buffy the Vampire Slayer: The Album"
    assert SOUNDTRACK_ORIGINAL_KEPT_MARKER in first.query_summary


def test_ruling_by_the_re_recording_takes_its_own_album() -> None:
    # The fingerprint (or the length) names the acoustic take: research opens it and takes its
    # own album, never the soundtrack the song first appeared on.
    assert _research_awake(200.0, _ACOUSTIC_ID)[0].album == "Unplugged"
    assert _research_awake(201.0, None)[0].album == "Unplugged"


def test_ruling_by_the_rule_marks_a_re_recording_research_opened_beside_the_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Research opened both takes and the fingerprint names the acoustic one.
    catalog = _keep_myself_awake()
    recordings = [(recording, None, None, 1.0) for recording in catalog.recordings.values()]
    service = DeepResearchService(
        session_factory=None,  # type: ignore[arg-type]
        musicbrainz=catalog,
        original_album_web=None,
        now=lambda: _NOW,
    )
    service._track_state.fingerprint_leads = frozenset({_ACOUSTIC_ID})
    inventory = SimpleNamespace(
        id=1, path=Path("Black Lab - Keep Myself Awake.mp3"), title="Keep Myself Awake",
        artist="Black Lab", duration_seconds=200.0, fingerprint_duration_seconds=200.0,
        header_duration_seconds=None,
    )  # fmt: skip
    soundtrack = replace(
        _proposal("Buffy the Vampire Slayer: The Album", "Various Artists", "x.", 1),
        title="Keep Myself Awake", artist="Black Lab", provider_recording_id=_ORIGINAL_ID,
    )  # fmt: skip
    monkeypatch.setattr(research, "_research_identity_agrees", lambda *_a, **_k: True)

    proposals = service._with_fourth_set_rulings(inventory, (soundtrack,), recordings)  # type: ignore[arg-type]

    assert proposals[0].album == "Unplugged"
    assert RERECORDING_OWN_ALBUM_MARKER in proposals[0].query_summary
    assert proposals[1].album == "Buffy the Vampire Slayer: The Album"


def test_ruling_by_the_length_tells_them_apart_without_a_fingerprint() -> None:
    assert _research_awake(201.0, None)[0].album == "Unplugged"
    assert _research_awake(239.0, None)[0].album == "Buffy the Vampire Slayer: The Album"


def test_ruling_by_held_when_nothing_tells_them_apart() -> None:
    candidates = _research_awake(220.0, None)

    marked = [
        item for item in candidates if SOUNDTRACK_RERECORDING_UNDECIDED_MARKER in item.query_summary
    ]
    assert marked
    assert {item.album for item in marked} >= {"Unplugged"} or {item.album for item in marked} >= {
        "Buffy the Vampire Slayer: The Album"
    }


def test_ruling_by_the_soundtrack_for_both_and_review() -> None:
    soundtrack = _research_awake(
        220.0, None, AlbumChoicePolicy(soundtrack_rerecording="soundtrack")
    )
    assert soundtrack[0].album == "Buffy the Vampire Slayer: The Album"
    assert SOUNDTRACK_ORIGINAL_KEPT_MARKER in soundtrack[0].query_summary
    review = _research_awake(
        240.0, _ORIGINAL_ID, AlbumChoicePolicy(soundtrack_rerecording="review")
    )
    assert any(SOUNDTRACK_RERECORDING_UNDECIDED_MARKER in item.query_summary for item in review)

"""0.7.68: the spelling of a duplicate artist two or more of whose Plex items are agent-matched.

After 0.7.65 about 64 duplicate-artist groups stayed refused (``identity_needs_decision``)
because Plex matched two or more items of one artist under different spellings ("5th Dimension"
and "The 5th Dimension"); the 0.7.65 rule only covers exactly one agent match. The setting
``plex_artist_merge_multi_match_spelling`` decides (default MusicBrainz):
``musicbrainz`` (default) keeps the agent-matched item whose title matches the artist's stored
MusicBrainz name (``canonical_source`` ``musicbrainz_name``), ``most_tracks`` the agent-matched
item holding the most of the artist's tracks, ``review`` never picks. No agreeing title, several
MusicBrainz artists, a tie or another artist's tracks leave the group for review.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.domain.plex_artist_merge import (
    MULTI_MATCH_SPELLINGS,
    SPELLING_REVIEW_MESSAGES,
    MergeCounts,
    MergeMember,
    MergeSettings,
    multi_match_canonical,
    plan_merge,
)
from beatneat.domain.plex_artist_repair import IdentityRef, ItemFacts, TrackFact, classify

THE_5TH = "The 5th Dimension"
FIFTH = "5th Dimension"
GUID_A = "plex://artist/5d07bc1f403c64029060f8a0"
GUID_B = "plex://artist/5d07bc1f403c64029060ffff"
MBID = "8f0c1a3f-6a6e-4e43-a3c1-0c87f8e7d1a1"
UNDECIDED = IdentityRef(
    "5thdimension",
    None,
    None,
    status="needs_decision",
    musicbrainz_name=THE_5TH,
    musicbrainz_id=MBID,
    musicbrainz_ids=(MBID,),
)
YARROW = IdentityRef("peteryarrow", "Peter Yarrow", "majority")


def _identities(identity: IdentityRef = UNDECIDED) -> dict[str, IdentityRef]:
    return {identity.key: identity, "peteryarrow": YARROW}


def _tracks(prefix: str, count: int, value: str = THE_5TH, **extra: object) -> list[TrackFact]:
    return [
        TrackFact(
            rating_key=f"{prefix}{index}",
            path=f"M:/Music/{prefix}{index}.mp3",
            identity="5thdimension",
            value=value,
            album="Up, Up and Away",
            **extra,  # type: ignore[arg-type]
        )
        for index in range(count)
    ]


def _member(
    key: str,
    title: str,
    tracks: list[TrackFact],
    *,
    guid: str | None,
    identity: IdentityRef = UNDECIDED,
) -> MergeMember:
    facts = ItemFacts(rating_key=key, title=title, guid=guid, tracks=tuple(tracks))
    return MergeMember(
        facts=facts,
        classification=classify(facts, _identities(identity)),
        title_identity=identity.key,
    )


def _group(
    *,
    the_tracks: int = 2,
    fifth_tracks: int = 5,
    fifth_value: str = THE_5TH,
    identity: IdentityRef = UNDECIDED,
    local: bool = False,
) -> list[MergeMember]:
    members = [
        _member("249901", THE_5TH, _tracks("a", the_tracks), guid=GUID_A, identity=identity),
        _member(
            "310777",
            FIFTH,
            _tracks("b", fifth_tracks, fifth_value),
            guid=GUID_B,
            identity=identity,
        ),
    ]
    if local:
        members.append(
            _member(
                "400001",
                THE_5TH,
                _tracks("c", 1),
                guid="tv.plex.agents.none://400001",
                identity=identity,
            )
        )
    return members


def test_musicbrainz_keeps_the_agent_matched_title_that_is_the_musicbrainz_name() -> None:
    plan = plan_merge(UNDECIDED, _group(local=True), settings=MergeSettings())

    assert plan.mergeable is True and plan.blockers == ()
    assert plan.canonical == THE_5TH
    assert plan.canonical_source == "musicbrainz_name"
    assert plan.primary == "249901" and plan.primary_reason == "agent_canonical"
    # The other agent match is merged although Plex matched it to another online artist.
    assert plan.duplicates == ("310777", "400001")
    assert not any(entry["code"] == "distinct_agent_match" for entry in plan.refused)
    assert plan.retitle is None and plan.spelling_review is None
    (note,) = plan.notes
    assert "MusicBrainz names the artist 'The 5th Dimension'" in note
    assert "Merge spelling, several matches" in note
    document = plan.document()
    assert document["canonical_source"] == "musicbrainz_name"
    assert document["spelling_review"] is None
    assert MergeSettings().document()["plex_artist_merge_multi_match_spelling"] == "musicbrainz"


def test_most_tracks_keeps_the_spelling_of_the_item_with_more_tracks() -> None:
    plan = plan_merge(
        UNDECIDED,
        _group(fifth_value=FIFTH),
        settings=MergeSettings(multi_match_spelling="most_tracks", require_canonical_tags=False),
    )

    assert plan.mergeable is True
    assert plan.canonical == FIFTH and plan.canonical_source == "most_tracks"
    assert plan.primary == "310777" and plan.duplicates == ("249901",)
    assert "'5th Dimension' holds the most of the artist's tracks (5)" in plan.notes[0]


def test_review_never_picks_a_spelling() -> None:
    plan = plan_merge(UNDECIDED, _group(), settings=MergeSettings(multi_match_spelling="review"))

    assert plan.mergeable is False and plan.blockers == ("identity_needs_decision",)
    assert plan.canonical is None and plan.canonical_source is None and plan.primary is None
    assert plan.spelling_review == "spelling_review_setting"
    assert plan.document()["spelling_review"] == {
        "code": "spelling_review_setting",
        "message": SPELLING_REVIEW_MESSAGES["spelling_review_setting"],
    }


@pytest.mark.parametrize(
    ("identity", "reason"),
    [
        (
            replace(UNDECIDED, musicbrainz_name="The Fifth Dimension"),
            "musicbrainz_agrees_with_none",
        ),
        (replace(UNDECIDED, musicbrainz_name=None), "no_musicbrainz_name"),
        (
            replace(UNDECIDED, musicbrainz_ids=(MBID, "0e3a1b2c-0000-4000-8000-000000000001")),
            "several_musicbrainz_artists",
        ),
    ],
    ids=["no_title_agrees", "no_stored_name", "two_musicbrainz_artists"],
)
def test_musicbrainz_leaves_the_group_for_review(identity: IdentityRef, reason: str) -> None:
    plan = plan_merge(identity, _group(identity=identity), settings=MergeSettings())

    assert plan.blockers == ("identity_needs_decision",)
    assert plan.canonical_source is None and plan.canonical is None
    assert plan.spelling_review == reason
    assert reason in SPELLING_REVIEW_MESSAGES


def test_tracks_of_two_musicbrainz_artists_by_the_alias_graph_leave_it_for_review() -> None:
    members = _group()
    members[1] = _member(
        "310777",
        FIFTH,
        _tracks("b", 5, artist_ids=frozenset({"another-musicbrainz-artist"})),
        guid=GUID_B,
    )
    for choice in ("musicbrainz", "most_tracks"):
        plan = plan_merge(UNDECIDED, members, settings=MergeSettings(multi_match_spelling=choice))
        assert plan.spelling_review == "several_musicbrainz_artists", choice
        assert plan.blockers == ("identity_needs_decision",)


def test_a_tie_of_different_spellings_is_left_for_review_one_spelling_is_not() -> None:
    tied = plan_merge(
        UNDECIDED,
        _group(the_tracks=3, fifth_tracks=3),
        settings=MergeSettings(multi_match_spelling="most_tracks"),
    )
    assert tied.spelling_review == "most_tracks_tie"
    assert tied.blockers == ("identity_needs_decision",)

    # Two "Alice Cooper"-like items: the same title matched to two online artists.
    same = [
        _member("249901", THE_5TH, _tracks("a", 3), guid=GUID_A),
        _member("310777", THE_5TH, _tracks("b", 3), guid=GUID_B),
    ]
    for choice in ("musicbrainz", "most_tracks"):
        plan = plan_merge(UNDECIDED, same, settings=MergeSettings(multi_match_spelling=choice))
        assert plan.mergeable and plan.canonical == THE_5TH, choice
        assert plan.primary == "249901" and plan.duplicates == ("310777",)


def test_another_artists_tracks_in_another_item_leave_it_for_review() -> None:
    members = _group()
    members[1] = _member(
        "310777",
        FIFTH,
        [
            *_tracks("b", 2),
            TrackFact(
                rating_key="y1",
                path="M:/Music/y1.mp3",
                identity="peteryarrow",
                value="Peter Yarrow",
            ),
        ],
        guid=GUID_B,
    )
    plan = plan_merge(UNDECIDED, members, settings=MergeSettings())
    assert plan.spelling_review == "other_artists_tracks"
    assert plan.canonical_source is None


def test_a_lookalike_title_is_compared_folded_and_the_primary_is_retitled() -> None:
    dotted = "B\N{ONE DOT LEADER}J\N{ONE DOT LEADER} Thomas"
    identity = IdentityRef(
        "bjthomas",
        None,
        None,
        status="needs_decision",
        musicbrainz_name="B.J. Thomas",
        musicbrainz_ids=(MBID,),
    )

    def tracks(prefix: str, count: int) -> list[TrackFact]:
        return [
            TrackFact(
                rating_key=f"{prefix}{index}",
                path=f"M:/Music/{prefix}{index}.mp3",
                identity="bjthomas",
                value="B.J. Thomas",
            )
            for index in range(count)
        ]

    def member(key: str, title: str, guid: str, count: int) -> MergeMember:
        facts = ItemFacts(rating_key=key, title=title, guid=guid, tracks=tuple(tracks(key, count)))
        return MergeMember(
            facts=facts,
            classification=classify(facts, {"bjthomas": identity}),
            title_identity="bjthomas",
        )

    # The lower rating key would be primary by the 0.7.63 order; the chosen item is.
    members = [member("100", "BJ Thomas", GUID_A, 4), member("200", dotted, GUID_B, 1)]
    plan = plan_merge(identity, members, settings=MergeSettings())

    assert plan.canonical == "B.J. Thomas" and plan.canonical_source == "musicbrainz_name"
    assert plan.primary == "200" and plan.duplicates == ("100",)
    assert plan.retitle is not None
    assert plan.retitle.title == "B.J. Thomas" and plan.retitle.lock is True
    unlocked = plan_merge(identity, members, settings=MergeSettings(lock_titles=False))
    assert unlocked.retitle is not None and unlocked.retitle.lock is False


def test_several_agreeing_spellings_take_the_exact_musicbrainz_name() -> None:
    styled = "THE 5TH DIMENSION"
    members = [
        _member("249901", styled, _tracks("a", 2), guid=GUID_A),
        _member("310777", THE_5TH, _tracks("b", 1), guid=GUID_B),
    ]
    plan = plan_merge(UNDECIDED, members, settings=MergeSettings())
    assert plan.canonical == THE_5TH and plan.primary == "310777"

    ambiguous = replace(UNDECIDED, musicbrainz_name="the 5th dimension")
    members = [
        _member("249901", styled, _tracks("a", 2), guid=GUID_A, identity=ambiguous),
        _member("310777", THE_5TH, _tracks("b", 1), guid=GUID_B, identity=ambiguous),
    ]
    plan = plan_merge(ambiguous, members, settings=MergeSettings())
    assert plan.spelling_review == "musicbrainz_ambiguous"


def test_the_require_canonical_tags_semantics_are_unchanged() -> None:
    plan = plan_merge(UNDECIDED, _group(fifth_value=FIFTH), settings=MergeSettings())

    assert plan.canonical_source == "musicbrainz_name"
    assert plan.mergeable is False and plan.blockers == ("nothing_to_merge",)
    assert [entry["code"] for entry in plan.refused] == ["tags_still_differ"]
    relaxed = plan_merge(
        UNDECIDED, _group(fifth_value=FIFTH), settings=MergeSettings(require_canonical_tags=False)
    )
    assert relaxed.mergeable and relaxed.duplicates == ("310777",)


@pytest.mark.parametrize(
    "identity",
    [
        replace(UNDECIDED, status="keep_separate"),
        replace(UNDECIDED, generic=True),
        IdentityRef("5thdimension", THE_5TH, "plex", musicbrainz_name=THE_5TH),
    ],
    ids=["keep_separate", "various_artists", "decided"],
)
def test_the_rule_does_not_apply(identity: IdentityRef) -> None:
    members = _group(identity=identity)
    for choice in MULTI_MATCH_SPELLINGS:
        assert multi_match_canonical(identity, members, choice=choice) is None
    plan = plan_merge(identity, members, settings=MergeSettings())
    assert plan.canonical_source not in {"musicbrainz_name", "most_tracks"}
    assert plan.spelling_review is None
    if identity.canonical:
        # A decided spelling keeps the 0.7.63 rule: two online artists are refused.
        assert [entry["code"] for entry in plan.refused] == ["distinct_agent_match"]


def test_one_agent_match_stays_the_0765_rule_and_the_two_settings_are_independent() -> None:
    members = _group(local=True)[::2]  # the agent-matched "The 5th Dimension" and a local item
    plan = plan_merge(UNDECIDED, members, settings=MergeSettings())
    assert plan.canonical_source == "agent_matched_item"
    assert multi_match_canonical(UNDECIDED, members, choice="musicbrainz") is None
    off = plan_merge(UNDECIDED, _group(), settings=MergeSettings(agent_match_canonical=False))
    assert off.canonical_source == "musicbrainz_name" and off.mergeable


def test_merge_counts_report_the_sources_and_the_review_reasons() -> None:
    counts = MergeCounts()
    counts.add(plan_merge(UNDECIDED, _group(), settings=MergeSettings()))
    counts.add(
        plan_merge(UNDECIDED, _group(), settings=MergeSettings(multi_match_spelling="review"))
    )
    document = counts.document()
    assert document["canonical_sources"] == {"musicbrainz_name": 1}
    assert document["spelling_review_reasons"] == {"spelling_review_setting": 1}
    assert document["blocker_counts"] == {"identity_needs_decision": 1}

"""0.7.65: a duplicate-artist merge takes the only agent-matched item's title as the spelling.

Example: 64 of 80 duplicate-artist groups were refused as
``identity_needs_decision`` (the artist-name authority had no canonical spelling), such as the
local "5th Dimension" beside the agent-matched "The 5th Dimension". The rule is the Plex
name (``artist_name_canonical_source=plex``): when exactly one item of the group is agent-matched
(a ``plex://`` or ``mbid://`` guid), it holds the artist's tracks and the other items hold only
tracks of the same identity, the matched item's title is the canonical spelling
(``canonical_source`` ``agent_matched_item``; setting
``plex_artist_merge_agent_match_canonical``, default on).
"""

from __future__ import annotations

import pytest

from beatneat.domain.plex_artist_merge import (
    MergeCounts,
    MergeMember,
    MergeSettings,
    agent_matched_canonical,
    plan_merge,
)
from beatneat.domain.plex_artist_repair import IdentityRef, ItemFacts, TrackFact, classify

THE_5TH = "The 5th Dimension"
FIFTH_GUID = "plex://artist/5d07bc1f403c64029060f8a0"
UNDECIDED = IdentityRef("5thdimension", None, None, status="needs_decision")
IDENTITIES = {
    "5thdimension": UNDECIDED,
    "peteryarrow": IdentityRef("peteryarrow", "Peter Yarrow", "majority"),
}


def _track(key: str, identity: str | None, value: str | None) -> TrackFact:
    return TrackFact(
        rating_key=key,
        path=f"M:/Music/{key}.mp3",
        identity=identity,
        value=value,
        album="Up, Up and Away",
        unknown_reason=None if identity else "not_in_inventory",
    )


def _member(
    key: str,
    title: str,
    tracks: list[TrackFact],
    *,
    guid: str | None = None,
    identities: dict[str, IdentityRef] | None = None,
) -> MergeMember:
    facts = ItemFacts(rating_key=key, title=title, guid=guid, tracks=tuple(tracks))
    return MergeMember(
        facts=facts,
        classification=classify(facts, identities or IDENTITIES),
        title_identity="5thdimension",
    )


def _group(*, local_tracks: list[TrackFact] | None = None, local_guid: str | None = None) -> list:
    agent = _member(
        "249901",
        THE_5TH,
        [_track("1", "5thdimension", THE_5TH), _track("2", "5thdimension", THE_5TH)],
        guid=FIFTH_GUID,
    )
    local = _member(
        "310777",
        "5th Dimension",
        local_tracks if local_tracks is not None else [_track("3", "5thdimension", THE_5TH)],
        guid=local_guid or "tv.plex.agents.none://310777",
    )
    return [local, agent]


def test_the_only_agent_matched_item_names_the_artist_when_the_authority_has_none() -> None:
    plan = plan_merge(UNDECIDED, _group(), settings=MergeSettings())

    assert plan.mergeable is True and plan.blockers == ()
    assert plan.canonical == THE_5TH
    assert plan.canonical_source == "agent_matched_item"
    assert (plan.primary, plan.primary_reason, plan.duplicates) == (
        "249901",
        "agent_canonical",
        ("310777",),
    )
    assert plan.retitle is None  # the primary already carries the spelling
    assert any("only agent-matched item (249901)" in note for note in plan.notes)
    document = plan.document()
    assert document["canonical_source"] == "agent_matched_item"
    assert document["canonical"] == THE_5TH


def test_the_setting_off_keeps_the_0763_refusal() -> None:
    plan = plan_merge(UNDECIDED, _group(), settings=MergeSettings(agent_match_canonical=False))

    assert plan.blockers == ("identity_needs_decision",)
    assert plan.canonical is None and plan.canonical_source is None and plan.primary is None
    assert MergeSettings().document()["plex_artist_merge_agent_match_canonical"] is True
    assert (
        MergeSettings(agent_match_canonical=False).document()[
            "plex_artist_merge_agent_match_canonical"
        ]
        is False
    )


def test_without_exactly_one_agent_match_the_group_is_still_refused() -> None:
    # No agent match: two local items.
    none_matched = _group(local_guid=None)
    none_matched[1] = _member(
        "249901", THE_5TH, [_track("1", "5thdimension", THE_5TH)], guid="local://249901"
    )
    plan = plan_merge(UNDECIDED, none_matched, settings=MergeSettings())
    assert plan.blockers == ("identity_needs_decision",)
    assert plan.canonical_source is None

    # Two agent matches (two online artists for Plex): ambiguous.
    both = _group(local_guid="plex://artist/another-online-artist")
    plan = plan_merge(UNDECIDED, both, settings=MergeSettings())
    assert plan.blockers == ("identity_needs_decision",)
    assert agent_matched_canonical(UNDECIDED, both) is None


def test_another_items_foreign_tracks_keep_the_group_refused() -> None:
    mixed = _group(
        local_tracks=[
            _track("3", "5thdimension", THE_5TH),
            _track("4", "peteryarrow", "Peter Yarrow"),
        ]
    )
    plan = plan_merge(UNDECIDED, mixed, settings=MergeSettings())

    assert plan.blockers == ("identity_needs_decision",)
    assert agent_matched_canonical(UNDECIDED, mixed) is None


def test_an_agent_match_without_the_artists_tracks_names_nobody() -> None:
    members = _group()
    members[1] = _member(
        "249901", THE_5TH, [_track("1", "peteryarrow", "Peter Yarrow")], guid=FIFTH_GUID
    )
    assert agent_matched_canonical(UNDECIDED, members) is None


@pytest.mark.parametrize(
    "identity",
    [
        IdentityRef("5thdimension", None, None, status="keep_separate"),
        IdentityRef("5thdimension", None, None, status="needs_decision", generic=True),
    ],
    ids=["two_musicbrainz_artists", "various_artists"],
)
def test_research_that_keeps_the_names_apart_is_never_overridden(identity: IdentityRef) -> None:
    identities = {**IDENTITIES, "5thdimension": identity}
    members = [
        _member(
            "249901",
            THE_5TH,
            [_track("1", "5thdimension", THE_5TH)],
            guid=FIFTH_GUID,
            identities=identities,
        ),
        _member(
            "310777",
            "5th Dimension",
            [_track("3", "5thdimension", THE_5TH)],
            identities=identities,
        ),
    ]
    plan = plan_merge(identity, members, settings=MergeSettings())

    assert plan.mergeable is False
    assert plan.canonical_source is None
    assert agent_matched_canonical(identity, members) is None


def test_the_require_canonical_tags_semantics_are_unchanged() -> None:
    """The adopted spelling is the canonical one for the tag check too."""

    tagged_otherwise = _group(local_tracks=[_track("3", "5thdimension", "5th Dimension")])
    plan = plan_merge(UNDECIDED, tagged_otherwise, settings=MergeSettings())
    assert plan.canonical_source == "agent_matched_item"
    assert plan.mergeable is False and plan.blockers == ("nothing_to_merge",)
    assert [entry["code"] for entry in plan.refused] == ["tags_still_differ"]
    assert plan.refused[0]["tag_spellings"] == ["5th Dimension"]

    relaxed = plan_merge(
        UNDECIDED, tagged_otherwise, settings=MergeSettings(require_canonical_tags=False)
    )
    assert relaxed.mergeable and relaxed.duplicates == ("310777",)


def test_a_decided_spelling_keeps_its_own_source() -> None:
    decided = IdentityRef("5thdimension", THE_5TH, "plex", plex_guid=FIFTH_GUID)
    identities = {**IDENTITIES, "5thdimension": decided}
    members = [
        _member(
            "249901",
            THE_5TH,
            [_track("1", "5thdimension", THE_5TH)],
            guid=FIFTH_GUID,
            identities=identities,
        ),
        _member(
            "310777", "5th Dimension", [_track("3", "5thdimension", THE_5TH)], identities=identities
        ),
    ]
    plan = plan_merge(decided, members, settings=MergeSettings())
    assert plan.mergeable and plan.canonical_source == "plex"
    assert not any("agent-matched" in note for note in plan.notes)


def test_merge_counts_report_the_canonical_sources() -> None:
    counts = MergeCounts()
    counts.add(plan_merge(UNDECIDED, _group(), settings=MergeSettings()))
    counts.add(plan_merge(UNDECIDED, _group(), settings=MergeSettings(agent_match_canonical=False)))
    document = counts.document()
    assert document["canonical_sources"] == {"agent_matched_item": 1}
    assert document["blocker_counts"] == {"identity_needs_decision": 1}

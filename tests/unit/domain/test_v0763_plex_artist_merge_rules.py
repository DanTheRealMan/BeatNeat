"""v0.7.63: the pure rules that merge an artist's duplicate Plex items, and the sort title.

Example: an audit listed 248 ``duplicate_items``: two or more Plex items titled for one artist,
such as the local "Alan O<U+2019>Day" a 0.7.60 unmatch left beside the agent-matched
"Alan O<U+2019>Day". The 0.7.62 pilot also showed that Plex omits a sort
title equal to the title, and that a retitle leaving an absent sort title keeps the previous
title as the sort title. Non-ASCII characters are built with ``chr``.
"""

from __future__ import annotations

from beatneat.domain.plex_artist_merge import (
    MERGE_UNDO_NOTE,
    MergeCounts,
    MergeMember,
    MergeSettings,
    canonical_of,
    plan_merge,
)
from beatneat.domain.plex_artist_repair import (
    IdentityRef,
    ItemFacts,
    RepairSettings,
    TrackFact,
    classify,
    plan_repair,
    planned_sort_title,
    stale_sort_title,
)

APOSTROPHE = chr(0x2019)
ALAN = "Alan O" + APOSTROPHE + "Day"
ALAN_GUID = "plex://artist/5d07bc27403c6402904c6e24"
IDENTITIES = {
    "alanoday": IdentityRef("alanoday", ALAN, "plex", plex_guid=ALAN_GUID),
    "fifthdimension": IdentityRef("fifthdimension", "The 5th Dimension", "plex"),
    "peteryarrow": IdentityRef("peteryarrow", "Peter Yarrow", "majority"),
    "needsdecision": IdentityRef("needsdecision", None, None, status="needs_decision"),
    "variousartists": IdentityRef("variousartists", "Various Artists", "generic", generic=True),
}


def track(key: str, identity: str | None, value: str | None) -> TrackFact:
    return TrackFact(
        rating_key=key,
        path=f"M:/Music/{key}.mp3",
        identity=identity,
        value=value,
        album="Appetizers",
        unknown_reason=None if identity else "not_in_inventory",
    )


def member(
    key: str,
    title: str,
    tracks: list[TrackFact],
    *,
    guid: str | None = None,
    identity: str = "alanoday",
    title_identity: str | None = None,
    locked: bool = False,
    title_sort: str | None = None,
    sort_read: bool = False,
) -> MergeMember:
    facts = ItemFacts(rating_key=key, title=title, guid=guid, tracks=tuple(tracks))
    return MergeMember(
        facts=facts,
        classification=classify(facts, IDENTITIES),
        title_identity=title_identity or identity,
        title_locked=locked,
        title_sort=title_sort,
        title_sort_read=sort_read,
    )


def test_the_local_duplicate_merges_into_the_agent_match_titled_canonically() -> None:
    local = member("310614", ALAN, [track("291916", "alanoday", ALAN)], guid="local://310614")
    agent = member(
        "249728",
        ALAN,
        [track(str(key), "alanoday", ALAN) for key in range(1, 5)],
        guid=ALAN_GUID,
    )
    plan = plan_merge(IDENTITIES["alanoday"], [local, agent], settings=MergeSettings())
    assert plan.mergeable and plan.blockers == ()
    assert (plan.primary, plan.primary_reason, plan.duplicates) == (
        "249728",
        "agent_canonical",
        ("310614",),
    )
    assert plan.retitle is None and plan.members == ("249728", "310614")
    document = plan.document()
    assert document["primary_reason_text"].startswith("the online agent's match")
    assert document["identity_id"] == "k:alanoday" and document["mergeable"] is True
    assert "not undone by the tool" in MERGE_UNDO_NOTE


def test_the_primary_order_agent_then_canonical_title_then_identity_guid_then_key() -> None:
    tracks = [track("9", "alanoday", ALAN)]
    ascii_agent = member("100", "Alan O'Day", tracks, guid=ALAN_GUID)
    local_canonical = member("50", ALAN, tracks, guid="local://50")
    plan = plan_merge(
        IDENTITIES["alanoday"], [local_canonical, ascii_agent], settings=MergeSettings()
    )
    # The agent match wins over a local item with the canonical title, and is then retitled.
    assert (plan.primary, plan.primary_reason) == ("100", "agent_identity_guid")
    assert plan.retitle is not None and plan.retitle.title == ALAN and plan.retitle.lock
    assert plan.retitle.title_sort is None  # the sort title was not read: left
    local_a = member("70", "Alan O'Day", tracks, guid="local://70")
    local_b = member("60", "ALAN O'DAY", tracks, guid="local://60", sort_read=True)
    plan = plan_merge(
        IDENTITIES["alanoday"],
        [local_a, local_b],
        settings=MergeSettings(lock_titles=False),
    )
    assert (plan.primary, plan.primary_reason, plan.duplicates) == ("60", "local", ("70",))
    assert plan.retitle is not None and plan.retitle.lock is False
    # Plex showed no sort title: it is the current title, so the canonical sort title is set.
    assert plan.retitle.title_sort == ALAN
    locked = member("60", "ALAN O'DAY", tracks, guid="local://60", locked=True)
    plan = plan_merge(IDENTITIES["alanoday"], [local_a, locked], settings=MergeSettings())
    assert plan.mergeable and plan.retitle is None
    assert any("locked" in note for note in plan.notes)


def test_a_duplicate_is_refused_for_another_match_other_artists_unknown_or_other_tags() -> None:
    primary = member("1", ALAN, [track("10", "alanoday", ALAN)], guid=ALAN_GUID)
    other_match = member("2", ALAN, [track("20", "alanoday", ALAN)], guid="plex://artist/other")
    mixed = member(
        "3",
        ALAN,
        [track("30", "alanoday", ALAN), track("31", "peteryarrow", "Peter Yarrow")],
    )
    unknown = member("4", ALAN, [track("40", "alanoday", ALAN), track("41", None, None)])
    ascii_tags = member("5", "Alan O'Day", [track("50", "alanoday", "Alan O'Day")])
    plan = plan_merge(
        IDENTITIES["alanoday"],
        [primary, other_match, mixed, unknown, ascii_tags],
        settings=MergeSettings(),
    )
    assert plan.mergeable is False and plan.blockers == ("nothing_to_merge",)
    assert {entry["rating_key"]: entry["code"] for entry in plan.refused} == {
        "2": "distinct_agent_match",
        "3": "holds_other_artists",
        "4": "unknown_tracks_present",
        "5": "tags_still_differ",
    }
    refused = {entry["rating_key"]: entry for entry in plan.refused}
    assert refused["3"]["other_identity_ids"] == ["k:peteryarrow"]
    assert refused["5"]["tag_spellings"] == ["Alan O'Day"]
    # The setting lets the same artist's tracks under another spelling merge.
    relaxed = plan_merge(
        IDENTITIES["alanoday"],
        [primary, ascii_tags],
        settings=MergeSettings(require_canonical_tags=False),
    )
    assert relaxed.mergeable and relaxed.duplicates == ("5",)


def test_a_group_is_refused_without_a_canonical_spelling_or_one_artist() -> None:
    tracks = [track("1", "needsdecision", "5th Dimension")]
    undecided = plan_merge(
        IDENTITIES["needsdecision"],
        [
            member("1", "5th Dimension", tracks, identity="needsdecision"),
            member("2", "The 5th Dimension", tracks, identity="needsdecision"),
        ],
        settings=MergeSettings(),
    )
    assert undecided.blockers == ("identity_needs_decision",) and undecided.primary is None
    alan = [track("1", "alanoday", ALAN)]
    apart = plan_merge(
        IDENTITIES["alanoday"],
        [member("1", ALAN, alan), member("2", ALAN, alan, title_identity="someoneelse")],
        settings=MergeSettings(),
    )
    assert apart.blockers == ("titles_name_other_artists",)
    single = plan_merge(IDENTITIES["alanoday"], [member("1", ALAN, alan)], settings=MergeSettings())
    assert single.blockers == ("no_duplicate",)
    various = plan_merge(
        IDENTITIES["variousartists"],
        [
            member("1", "Various Artists", [], identity="variousartists"),
            member("2", "Various Artists", [], identity="variousartists"),
        ],
        settings=MergeSettings(),
    )
    assert "various_artists_container" in various.blockers
    assert canonical_of(IDENTITIES["needsdecision"]) is None
    assert canonical_of(IDENTITIES["alanoday"]) == ALAN


def test_merge_counts_sum_the_plans() -> None:
    alan = [track("1", "alanoday", ALAN)]
    counts = MergeCounts()
    counts.add(
        plan_merge(
            IDENTITIES["alanoday"],
            [member("1", ALAN, alan, guid=ALAN_GUID), member("2", ALAN, alan)],
            settings=MergeSettings(),
        )
    )
    counts.add(
        plan_merge(
            IDENTITIES["needsdecision"],
            [member("3", "X", [], identity="needsdecision")] * 2,
            settings=MergeSettings(),
        )
    )
    document = counts.document()
    assert document["groups"] == 2 and document["mergeable_groups"] == 1
    assert document["duplicates_to_merge"] == 1
    assert document["primary_reasons"] == {"agent_canonical": 1}
    assert document["blocker_counts"] == {"identity_needs_decision": 1}


def test_an_absent_sort_title_read_from_plex_is_the_current_title() -> None:
    """Plex omits a sort title equal to the title (seen in a read-only Plex read)."""

    # Not read: an absent sort title is left (the audit's plan).
    assert planned_sort_title(None, "Benny Goodman") is None
    # Read and absent: the current title is the sort title, so the retitle sets it.
    assert (
        planned_sort_title(None, "Benny Goodman", current_title="Arthur Clough/Brunswick Qt.")
        == "Benny Goodman"
    )
    assert planned_sort_title(None, "Jay-Z", current_title="Jay-Z") is None
    assert planned_sort_title(None, "The Young Rascals", current_title="Young Rascals") == (
        "Young Rascals, The"
    )
    # A sort title Plex shows decides as before.
    assert planned_sort_title("Jay-Z", "Jay-Z", current_title="JAY-Z") is None
    assert stale_sort_title("Benny Goodman", "Arthur Clough/Brunswick Qt.", None) is False
    assert stale_sort_title(
        "Benny Goodman", "Arthur Clough/Brunswick Qt.", "Arthur Clough/Brunswick Qt."
    )
    assert not stale_sort_title("Hudson-Ford", "Hudson-Ford", "Hudson-Ford")
    assert not stale_sort_title("Benny Goodman", None, "Arthur Clough/Brunswick Qt.")


def test_the_repair_plan_sets_the_sort_title_a_retitle_would_leave_stale() -> None:
    goodman = ItemFacts(
        rating_key="213158",
        title="Arthur Clough/Brunswick Qt.",
        guid="local://213158",
        tracks=(track("1", "peteryarrow", "Peter Yarrow"),),
    )
    classification = classify(goodman, IDENTITIES)
    plan = plan_repair(goodman, classification, settings=RepairSettings())
    (step,) = plan.steps
    assert step.title == "Peter Yarrow" and step.title_sort is None  # the audit: not read
    plan = plan_repair(goodman, classification, settings=RepairSettings(), title_sort_read=True)
    (step,) = plan.steps
    assert step.title_sort == "Peter Yarrow"
    # An item that agrees with its tags but still sorts as its previous title.
    yarrow = ItemFacts(
        rating_key="213158",
        title="Peter Yarrow",
        guid="local://213158",
        tracks=(track("1", "peteryarrow", "Peter Yarrow"),),
    )
    ok = classify(yarrow, IDENTITIES)
    assert plan_repair(yarrow, ok, settings=RepairSettings()).blockers == ("nothing_to_repair",)
    fixed = plan_repair(
        yarrow, ok, settings=RepairSettings(), stale_sort="Arthur Clough/Brunswick Qt."
    )
    assert fixed.repairable and fixed.remedy == "retitle"
    (step,) = fixed.steps
    assert (step.title, step.title_sort, step.lock) == ("Peter Yarrow", "Peter Yarrow", True)
    assert "previous title" in fixed.notes[0]
    locked = plan_repair(yarrow, ok, settings=RepairSettings(), stale_sort="X", title_locked=True)
    assert locked.blockers == ("nothing_to_repair",)

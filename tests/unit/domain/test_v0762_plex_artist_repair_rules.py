"""v0.7.62: the pure rules that classify a Plex artist item against its tracks' tags.

Example: Plex's only Jay-Z item is titled with the
agent's diaeresis styling while every file is tagged "Jay<U+2010>Z", and "Dan O'Day" held Alan
O'Day's "Undercover Angel". Non-ASCII characters are built with ``chr`` so the source stays
ASCII.
"""

from __future__ import annotations

import pytest

from beatneat.domain.plex_artist_repair import (
    IdentityRef,
    ItemFacts,
    RepairSettings,
    TrackFact,
    as_duplicate,
    classify,
    credited_acts,
    is_duplicate,
    is_generic_artist,
    plan_repair,
    planned_sort_title,
    sort_title,
    title_homes,
    title_relation,
    uninverted,
)

HYPHEN = chr(0x2010)
APOSTROPHE = chr(0x2019)
JAY_STYLED = "JA" + chr(0x178) + "-Z"
JAY = "Jay" + HYPHEN + "Z"
ALAN = "Alan O" + APOSTROPHE + "Day"

IDENTITIES = {
    "jayz": IdentityRef("jayz", JAY, "majority"),
    "alanoday": IdentityRef("alanoday", ALAN, "plex"),
    "peteryarrow": IdentityRef("peteryarrow", "Peter Yarrow", "majority"),
    "variousartists": IdentityRef("variousartists", "Various Artists", "generic", generic=True),
    "unknownartist": IdentityRef("unknownartist", "Unknown", "generic", generic=True),
    "lilpeepandxxxtentacion": IdentityRef(
        "lilpeepandxxxtentacion", "Lil Peep & XXXTENTACION", "majority"
    ),
    "ellamai": IdentityRef("ellamai", "Ella Mai", "plex"),
    "muzmoruellamai": IdentityRef("muzmoruellamai", "[muzmo.ru] Ella Mai", "majority"),
    "brotherdavegardner": IdentityRef("brotherdavegardner", "Brother Dave Gardner", "plex"),
    "gardnerbrotherdave": IdentityRef("gardnerbrotherdave", "Gardner, Brother Dave", "majority"),
    "jessicasimpson": IdentityRef("jessicasimpson", "Jessica Simpson", "plex"),
    "needsdecision": IdentityRef("needsdecision", None, None, status="needs_decision"),
    "keske": IdentityRef("keske", "Ke$ke", "majority", musicbrainz_id="mb-1"),
    "motleycrue": IdentityRef(
        "motleycrue",
        "Motley Crue",
        "majority",
        musicbrainz_name="M" + chr(0xF6) + "tley Cr" + chr(0xFC) + "e",
    ),
}


def track(key: str, identity: str | None, value: str | None, *, album: str = "Album") -> TrackFact:
    return TrackFact(
        rating_key=key,
        path=f"M:/Music/{key}.mp3",
        identity=identity,
        value=value,
        album=album,
        unknown_reason=None if identity else "not_in_inventory",
    )


def item(key: str, title: str, tracks: list[TrackFact], *, guid: str | None = None) -> ItemFacts:
    return ItemFacts(rating_key=key, title=title, guid=guid, tracks=tuple(tracks))


def test_title_relations_from_strongest_to_none() -> None:
    jay = IDENTITIES["jayz"]
    assert title_relation(JAY, jay, [JAY]) == "exact"
    assert title_relation("Jay-Z", jay, [JAY]) == "spelling"
    assert title_relation(JAY_STYLED, jay, [JAY]) == "diacritics"
    assert title_relation("Simpson, Jessica", IDENTITIES["jessicasimpson"], []) == "inverted"
    assert (
        title_relation("Brother Dave Gardner", IDENTITIES["gardnerbrotherdave"], [])
        == "tags_inverted"
    )
    assert title_relation("Jay-Z feat. Beyonce", jay, []) == "featured"
    lil = IDENTITIES["lilpeepandxxxtentacion"]
    assert title_relation("Lil Peep", lil, ["Lil Peep & XXXTENTACION"]) == "joint"
    assert title_relation("Ella Mai", IDENTITIES["muzmoruellamai"], []) == "partial"
    assert title_relation("Dan O'Day", IDENTITIES["alanoday"], [ALAN]) == "none"
    assert title_relation("Kesha", IDENTITIES["keske"], [], title_artist_ids=frozenset()) == "none"
    assert (
        title_relation(
            "Kesha",
            IDENTITIES["keske"],
            [],
            title_artist_ids=frozenset({"mb-1"}),
            identity_artist_ids=frozenset({"mb-1"}),
        )
        == "alias"
    )
    # A featured album-artist tag Plex mirrors is the tags' own spelling.
    assert title_relation("Jay-Z feat. Beyonce", jay, ["Jay-Z feat. Beyonce"]) == "tag_spelling"


def test_helpers_sort_titles_inversions_acts_and_generic_names() -> None:
    assert sort_title("The 8th Day") == "8th Day, The"
    assert sort_title(JAY) == JAY
    assert planned_sort_title(None, JAY) is None  # an absent sort title stays absent
    assert planned_sort_title(JAY, JAY) is None
    assert planned_sort_title("Beatles", "The Beatles") == "Beatles, The"
    assert uninverted("Gardner, Brother Dave") == "Brother Dave Gardner"
    assert uninverted("Harper, Ben & The Innocent Criminals") == (
        "Ben Harper & The Innocent Criminals"
    )
    assert uninverted("Earth Wind") is None and uninverted("A, B, C") is None
    assert uninverted("Beatles, The") is None
    assert credited_acts("Lil Peep & XXXTENTACION") == {"lilpeep", "xxxtentacion"}
    assert credited_acts("Lloyd Price And His Orchestra") >= {"lloydprice"}
    assert credited_acts("Sting") == set()
    assert is_generic_artist("Various Artists") and is_generic_artist(" (Multiple Artists) ")
    assert not is_generic_artist("Various Positions")


def test_the_agent_styled_jay_z_item_is_retitled_and_locked_keeping_its_match() -> None:
    jay = item(
        "185471",
        JAY_STYLED,
        [track(str(index), "jayz", JAY) for index in range(54)],
        guid="plex://artist/5d07bbfc403c6402904a5cd8",
    )
    classification = classify(jay, IDENTITIES)
    assert classification.item_class == "title_differs"
    assert classification.single is not None and classification.single.relation == "diacritics"
    plan = plan_repair(jay, classification, settings=RepairSettings(), current_title_sort=JAY)
    assert plan.repairable and plan.remedy == "retitle"
    (step,) = plan.steps
    assert (step.title, step.title_sort, step.lock) == (JAY, None, True)
    unlocked = plan_repair(
        jay, classification, settings=RepairSettings(lock_titles=False), current_title_sort=JAY
    )
    assert unlocked.steps[0].lock is False
    assert any("not locked" in note for note in unlocked.notes)
    locked = plan_repair(jay, classification, settings=RepairSettings(), title_locked=True)
    assert locked.blockers == ("title_locked",)


def test_a_joint_credit_track_under_jay_z_stays_and_the_home_is_retitled() -> None:
    jay = item(
        "185471",
        JAY_STYLED,
        [
            *(track(str(index), "jayz", JAY) for index in range(54)),
            track("204902", "jayzandlinkinpark", "JAY" + HYPHEN + "Z & Linkin Park"),
        ],
        guid="plex://artist/1",
    )
    identities = {
        **IDENTITIES,
        "jayzandlinkinpark": IdentityRef(
            "jayzandlinkinpark", "JAY" + HYPHEN + "Z & Linkin Park", "majority"
        ),
    }
    classification = classify(jay, identities)
    assert classification.item_class == "mixed"
    assert classification.home is not None and classification.home.identity.key == "jayz"
    plan = plan_repair(jay, classification, settings=RepairSettings())
    assert plan.remedy == "retitle"
    assert any("joint credit" in note for note in plan.notes)
    refiled = plan_repair(jay, classification, settings=RepairSettings(joint_credits="refile"))
    assert refiled.remedy == "refile+retitle"
    assert [track.rating_key for track in refiled.steps[0].tracks] == ["204902"]


def test_an_item_holding_another_act_is_unmatched_and_named_after_it() -> None:
    dan = item("310614", "Dan O'Day", [track("292614", "alanoday", ALAN)], guid="mbid://9193")
    classification = classify(dan, IDENTITIES)
    assert classification.item_class == "unrelated"
    plan = plan_repair(dan, classification, settings=RepairSettings())
    assert [step.kind for step in plan.steps] == ["unmatch", "retitle"]
    assert plan.steps[1].title == ALAN
    kept = plan_repair(dan, classification, settings=RepairSettings(unmatch_contradicting=False))
    assert [step.kind for step in kept.steps] == ["retitle"]
    assert any("Plex keeps the match" in note for note in kept.notes)
    local = item("1", "Dan O'Day", [track("2", "alanoday", ALAN)])
    assert [
        step.kind
        for step in plan_repair(local, classify(local, IDENTITIES), settings=RepairSettings()).steps
    ] == ["retitle"]
    # Another item already named for the act: the tracks are re-filed there instead.
    home = plan_repair(
        dan, classification, settings=RepairSettings(), homes={"alanoday": ["249728"]}
    )
    assert home.remedy == "refile"
    assert home.steps[0].target_rating_keys == ("249728",)
    (moved,) = home.steps[0].tracks
    assert (moved.album_artist, moved.album, moved.rating_key) == (ALAN, "Album", "292614")
    assert plan_repair(
        dan,
        classification,
        settings=RepairSettings(refile_tracks=False),
        homes={"alanoday": ["249728"]},
    ).blockers == ("refile_disabled",)


def test_mixed_items_refile_only_the_tracks_of_acts_the_title_does_not_name() -> None:
    peter = item(
        "192238",
        "Peter Yarrow",
        [
            track("1", "peteryarrow", "Peter Yarrow"),
            track("2", "peteryarrow", "Peter Yarrow"),
            track("3", "alanoday", ALAN),
            track("4", "alanoday", ALAN, album=""),
            track("5", None, None),
        ],
        guid="plex://artist/2",
    )
    classification = classify(peter, IDENTITIES)
    assert classification.item_class == "mixed"
    plan = plan_repair(peter, classification, settings=RepairSettings())
    assert plan.remedy == "refile"
    assert [track.rating_key for track in plan.steps[0].tracks] == ["3"]
    assert plan.skipped_tracks[0]["reason"] == "album_missing"
    nobody = item(
        "9",
        "Dinner At Eight",
        [track("1", "peteryarrow", "Peter Yarrow"), track("2", "alanoday", ALAN)],
    )
    assert plan_repair(
        nobody, classify(nobody, IDENTITIES), settings=RepairSettings()
    ).blockers == ("no_home_identity",)


def test_items_the_tags_must_fix_or_that_need_a_merge_are_not_repaired() -> None:
    settings = RepairSettings()
    lil = item("1", "Lil Peep", [track("2", "lilpeepandxxxtentacion", "Lil Peep & XXXTENTACION")])
    assert plan_repair(lil, classify(lil, IDENTITIES), settings=settings).blockers == (
        "joint_credit",
    )
    ella = item("3", "Ella Mai", [track("4", "muzmoruellamai", "[muzmo.ru] Ella Mai")])
    assert plan_repair(ella, classify(ella, IDENTITIES), settings=settings).blockers == (
        "partial_name",
    )
    gardner = item(
        "5", "Brother Dave Gardner", [track("6", "gardnerbrotherdave", "Gardner, Brother Dave")]
    )
    assert plan_repair(gardner, classify(gardner, IDENTITIES), settings=settings).blockers == (
        "tags_inverted_name",
    )
    crue = item(
        "7",
        "M" + chr(0xF6) + "tley Cr" + chr(0xFC) + "e",
        [track("8", "motleycrue", "Motley Crue")],
    )
    assert plan_repair(crue, classify(crue, IDENTITIES), settings=settings).blockers == (
        "title_is_musicbrainz_name",
    )
    undecided = item("9", "Need's Decision", [track("10", "needsdecision", "Needs Decision")])
    assert plan_repair(undecided, classify(undecided, IDENTITIES), settings=settings).blockers == (
        "identity_needs_decision",
    )
    various = item(
        "21",
        "Various Artists",
        [track("11", "alanoday", ALAN), track("12", "variousartists", "Various Artists")],
        guid="plex://artist/va",
    )
    classification = classify(various, IDENTITIES)
    assert classification.item_class == "mixed"
    assert plan_repair(various, classification, settings=settings).blockers == (
        "various_artists_container",
    )
    # A stray item titled Various Artists holding no Various Artists track is re-filed.
    stray = item("310621", "Various Artists", [track("13", "alanoday", ALAN)])
    stray_class = classify(stray, IDENTITIES)
    assert stray_class.item_class == "unrelated"
    stray_plan = plan_repair(stray, stray_class, settings=settings, homes={"alanoday": ["9"]})
    assert stray_plan.remedy == "refile" and stray_plan.steps[0].target_rating_keys == ("9",)
    assert plan_repair(
        item("7", "Various Artists", [track("8", "unknownartist", "Unknown")]),
        classify(
            item("7", "Various Artists", [track("8", "unknownartist", "Unknown")]), IDENTITIES
        ),
        settings=settings,
    ).blockers == ("generic_tags",)
    unknown = item("12", "Rimes, LeAnn", [track("13", "unknownartist", "Unknown")])
    assert plan_repair(unknown, classify(unknown, IDENTITIES), settings=settings).blockers == (
        "generic_tags",
    )
    ok = item("14", ALAN, [track("15", "alanoday", ALAN)])
    assert classify(ok, IDENTITIES).item_class == "ok"
    assert plan_repair(ok, classify(ok, IDENTITIES), settings=settings).blockers == (
        "nothing_to_repair",
    )
    stray = item("16", "Peter Yarrow", [track("17", None, None)])
    assert classify(stray, IDENTITIES).item_class == "unknown_tracks"
    assert classify(item("18", "Nobody", []), IDENTITIES).item_class == "empty"
    partly_unknown = item(
        "19", "Dan O'Day", [track("20", "alanoday", ALAN), track("21", None, None)]
    )
    assert plan_repair(
        partly_unknown, classify(partly_unknown, IDENTITIES), settings=settings
    ).blockers == ("unknown_tracks_present",)


def test_two_items_titled_for_one_act_are_duplicates() -> None:
    first = item("249728", ALAN, [track("291916", "alanoday", ALAN)], guid="plex://artist/3")
    second = item("310614", ALAN, [track("292614", "alanoday", ALAN)])
    other = item("1", "Peter Yarrow", [track("2", "peteryarrow", "Peter Yarrow")])
    homes = title_homes([first, second, other, item("21", "Various Artists", [])])
    assert homes == {"alanoday": ["249728", "310614"], "peteryarrow": ["1"]}
    classification = classify(first, IDENTITIES)
    assert is_duplicate(classification, homes)
    duplicate = as_duplicate(classification)
    assert duplicate.item_class == "duplicate_items"
    assert plan_repair(first, duplicate, settings=RepairSettings()).blockers == ("duplicate_items",)
    assert not is_duplicate(classify(other, IDENTITIES), homes)


@pytest.mark.parametrize("policy", ["leave", "refile"])
def test_settings_document_names_every_setting(policy: str) -> None:
    settings = RepairSettings(joint_credits=policy)  # type: ignore[arg-type]
    assert settings.document() == {
        "plex_artist_repair_lock_titles": True,
        "plex_artist_repair_unmatch_contradicting": True,
        "plex_artist_repair_refile_tracks": True,
        "plex_artist_repair_joint_credits": policy,
        # 0.7.95 (ruling cg): the release's own billing of an act is ok as it is.
        "artist_name_release_billing": "release_credit",
    }

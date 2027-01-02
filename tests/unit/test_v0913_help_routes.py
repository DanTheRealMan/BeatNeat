"""The old names, visible routes and tools agree with the guide."""

import re
from pathlib import Path

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.guide_tasks import TASK_TOPICS
from beatneat.ui.help_topics import help_topic, search_help_groups
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tool_words import tool_name
from beatneat.ui.tour_steps import TOUR_STEPS


def test_old_names_find_the_place_even_in_a_draft():
    for language in ("en", "de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            for key, entry in TOOLS_BY_KEY.items():
                query = tool_name(key, entry.name)
                hits = search_help_groups(query).topics
                assert hits and hits[0].topic_id == TASK_TOPICS.get(key, entry.help_topic), (
                    query,
                    hits[:1],
                )


def test_groups_and_findings_match_the_page_and_tour():
    guide = help_topic("tools").search_text
    assert [len({TOOL_PLACES[t.key].block for t in g.tools}) for g in TOOL_GROUPS] == [3, 4, 3, 4]
    for group in TOOL_GROUPS:
        assert group.name.casefold() in guide
    assert "show findings" in guide
    assert "Show findings" in next(step.body for step in TOUR_STEPS if step.key == "tools-list")
    sections = {s.section_id: s for s in DOCUMENTATION_SECTIONS}
    for key, place in TOOL_PLACES.items():
        if place.page in ("review", "activity"):
            section = sections[TOOLS_BY_KEY[key].help_topic]
            assert section.workspace_row == Workspace[place.page.upper()]


def test_guide_retires_the_old_directions():
    root = Path(__file__).parents[2] / "docs" / "user-guide"
    old = re.compile(
        r"Tools > (?:Audio files|Duplicates and audio|Plex >|Tags and names|Research and Review"
        r"|File health and recovery|Covers and art|Format conversion|Trim song starts"
        r"|Read cover facts|Give back lost approvals|Plex music sidecars|Audio leveling)"
    )
    for path in root.glob("*.md"):
        prose = " ".join(path.read_text(encoding="utf8").replace("**", "").split())
        assert not old.findall(prose), (path.name, old.findall(prose))
        assert not re.search(
            r"Library > More > (?!Plex > |Find and identify > |Tags and names|"
            r"Check and repair files > )\w",
            prose,
        ), path.name

    from html import unescape

    for section in DOCUMENTATION_SECTIONS:
        prose = unescape(help_topic(section.section_id).search_text)
        assert "tools > media servers >" not in prose, section.section_id
        assert "tools > duplicate albums" not in prose, section.section_id


def test_old_links_survive_menu_order_and_group_changes():
    from beatneat.ui.documentation_contents import DOCUMENTATION_CHAPTERS
    from beatneat.ui.documentation_workspace import SECTION_ANCHORS, SECTION_IDS
    from beatneat.ui.navigation_map import NAV_ENTRIES

    chapters = dict(DOCUMENTATION_CHAPTERS)
    titles = [entry.label for entry in NAV_ENTRIES if not entry.hidden]
    assert [label for label in chapters if label in titles] == titles
    assert chapters["Duplicates"] == ("duplicates", "tool-look-alikes")
    assert chapters["Analytics"] == ("analytics",)
    assert "library/full-auto" in SECTION_ANCHORS
    assert {"library", "full-auto", "inbox", "tools", "deep-research"} <= SECTION_IDS
    for entry in TOOLS_BY_KEY.values():
        assert entry.help_topic in SECTION_IDS
    for group in TOOL_GROUPS:
        assert group.name in chapters
        assert not {"duplicates", "analytics"}.intersection(chapters[group.name])


def test_every_topic_has_directions_and_honest_undo_or_a_reason():
    from beatneat.ui.help_topics import help_topics

    for topic in help_topics():
        facts = topic.directions()
        assert facts.where and facts.changes and facts.undo, topic.topic_id
    assert help_topic("full-auto").directions().where == (
        "Library → More → Find and identify → Full Auto Process"
    )
    assert "Activity" in help_topic("tool-credits").directions().where
    assert "Review" in help_topic("tool-rolled-back-approvals").directions().where
    assert "Undo" not in help_topic("tool-missing-albums").directions().undo
    for topic_id in ("plex", "tool-album-duplicates"):
        assert "can't take" in help_topic(topic_id).directions().undo
    assert "only" in help_topic("tool-backup-compare").directions().undo


def test_general_instructions_do_not_promise_undo_for_all_writes():
    from beatneat.ui.help_cards import TOPIC_CARDS

    assert (
        "Every change has an exact preview, a backup and Undo."
        not in TOPIC_CARDS["media-servers"].points
    )
    assert "its result appears in activity with undo" not in help_topic("tools").search_text

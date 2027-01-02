"""0.9.9: the Tools search ranks its results and helps when there is none."""

from __future__ import annotations

from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tools_search import MAX_CLOSEST, closest_tools, find_tools

TOOLS = tuple(TOOLS_BY_KEY.values())


def _keys(query: str) -> list[str]:
    return [match.key for match in find_tools(query, TOOLS)]


def test_a_name_comes_before_a_description() -> None:
    assert _keys("credits")[0] == "credits"
    assert _keys("MOOD")[0] == "mood"
    assert _keys("plex art")[0] == "plex_artists"


def test_a_phrase_with_a_choice_made_is_a_result_of_its_own() -> None:
    first, second = find_tools("loudness tags", TOOLS)[:2]
    assert (first.name, first.action) == (
        "Sound workshop · Loudness tags (was Audio leveling)",
        "audio_leveling_tags",
    )
    assert "Tags only" in first.what
    assert (second.key, second.opens, second.action) == ("sound_workshop", "audio_leveling", "")


def test_another_word_for_a_tool_says_why_it_matched() -> None:
    match = next(item for item in find_tools("Smartlist", TOOLS) if item.key == "media_servers")
    assert match.what == "Matches “Smartlist”"


def test_every_tool_is_found_by_its_name_and_by_each_of_its_other_words() -> None:
    for entry in TOOLS:
        for words in (entry.name, *entry.search_aliases):
            assert any(
                (m.opens or m.key) == entry.alias_keys.get(words, entry.key)
                for m in find_tools(words, TOOLS)
            ), (entry.key, words)


def test_the_closest_tools_help_with_a_typing_slip() -> None:
    assert not find_tools("credts", TOOLS)
    closest = closest_tools("credts", TOOLS)
    assert closest[0].key == "credits" and len(closest) <= MAX_CLOSEST
    assert closest_tools("zzzzzzzz", TOOLS) == ()


def test_an_empty_search_finds_nothing() -> None:
    assert find_tools("   ", TOOLS) == () and closest_tools("", TOOLS) == ()

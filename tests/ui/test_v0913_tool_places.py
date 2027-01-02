"""The 0.9.12 directory is the baseline, including its separate Duplicates workspace."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.ui.test_v099c_library_checkup import NOW, _Page, _state
from tests.ui.test_v099c_tools_page import hub as hub

from beatneat.application.library_checkup import (
    CHECKUP_TOOLS,
    WHOLE_CHECKUP_TOOLS,
    CheckupRunOverview,
)
from beatneat.audio.mood_signal import ADDON_REQUIRED
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.tool_catalog import ADAPTERS, TOOL_ALIASES, TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tool_words import tool_description
from beatneat.ui.tools_list import DUPLICATES_ENTRY
from beatneat.ui.tools_search import find_tools
from beatneat.ui.tools_wiring import OPENERS
from beatneat.ui.track_menu_controller import TrackMenuController

BEFORE = json.loads(Path(__file__).with_name("tool_places_before.json").read_text(encoding="utf-8"))
ENTRIES = {**TOOLS_BY_KEY, "duplicates": DUPLICATES_ENTRY}
ROWS = {
    "covers": ["folder_art", "cover_only", "artist_names", "genres"],
    "audio": [
        "integrity",
        "decode_verify",
        "changed_files",
        "repair_files",
        "content_mismatch",
        "backup_compare",
        "sound_workshop",
        "tempo_key",
        "mood",
    ],
    "review": ["research", "missing_albums", "duplicates", "split_album"],
    "plex": ["plex_sync", "plex_artists", "album_duplicates", "playlists", "media_servers"],
}
JOINED = {
    "lossless": "sound_workshop",
    "audio_leveling": "sound_workshop",
    "audio_trim": "sound_workshop",
    "cover_facts": "folder_art",
    "look_alikes": "duplicates",
    "musicbrainz_recheck": "research",
}
ELSEWHERE = {
    "release_ids": "activity",
    "credits": "activity",
    "comment_frames": "activity",
    "rolled_back_approvals": "review",
    "plex_sidecars": "album_menu",
}


def test_every_place_and_opener_survives():
    assert len(BEFORE) == 32 and {*BEFORE, "split_album"} == ENTRIES.keys()
    assert set(TOOL_PLACES) == {*BEFORE, "split_album"}
    assert TOOL_PLACES["split_album"].enabled
    assert TOOL_PLACES["split_album"].group == "review"
    assert not TOOL_ALIASES.keys() & BEFORE.keys()
    assert {g.key: [e.key for e in g.tools] for g in TOOL_GROUPS} == {
        group: [key for key in keys if key != "duplicates"] for group, keys in ROWS.items()
    }
    for key, old in BEFORE.items():
        place = TOOL_PLACES[key]
        assert place.enabled and place.page == ELSEWHERE.get(key, "tools")
        assert place.row == JOINED.get(key, key)
        if key not in ELSEWHERE:
            assert place.row in ROWS[place.group]
            assert place.block == TOOL_PLACES[place.row].block
        assert ENTRIES[key].opens == old["opens"]
        assert (type(ADAPTERS[key]).__name__ if key in ADAPTERS else "") == old["adapter"]
        assert getattr(OPENERS.get(key), "__name__", "") == old["opener"]


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_old_search_words_keep_their_destination(language):
    with using_catalog(load_catalog(language)):
        for key, old in BEFORE.items():
            name, description, shortcut = old[language]
            if ENTRIES[key].what == ADDON_REQUIRED:  # It says this until the add-on is installed.
                description = tool_description(key, ADDON_REQUIRED)
            words = {name: key, description: key, **old["words"]}
            if shortcut:
                words[shortcut] = "audio_leveling_tags"
            for query, target in words.items():
                matches = find_tools(query, ENTRIES.values())
                assert any(
                    m.key == JOINED.get(key, key) and (m.action or m.opens or m.key) == target
                    for m in matches
                ), (key, query, target)


@pytest.mark.parametrize(("count", "album"), [(1, False), (300, False), (7, True)])
def test_open_in_tool_keeps_every_part_and_the_exact_songs(count, album):
    songs = tuple(Path(f"song-{n}.mp3") for n in range(count))
    albums = (SimpleNamespace(tracks=count),) if album else ()
    opened = []

    def read_paths(entries, purpose, *, opened):
        assert entries == albums and purpose == "tool"
        opened(songs)

    controller = SimpleNamespace(
        _window=SimpleNamespace(
            _user_settings=SimpleNamespace(plex_music_nfo_enabled=True, plex_enabled=True),
            albums_controller=SimpleNamespace(read_paths=read_paths),
            tools_wiring=SimpleNamespace(
                open_for_files=lambda k, paths: opened.append((k, paths)),
                open_plex_sidecars_for_track=lambda path, *, origin: opened.append(
                    ("plex_sidecars", (path,))
                ),
            ),
        )
    )
    controller.album_sidecars = lambda entries: TrackMenuController.album_sidecars(
        controller, entries
    )
    menu = TrackMenuController._song_tools(controller, () if album else songs, albums=albums)
    assert sorted(item.tool_key for item in menu.children) == sorted(
        ["split_album", *(key for key, old in BEFORE.items() if old["songs"])]
    )
    assert [item.section for item in menu.children if item.section] == [
        "Covers, names and genres",
        "Files and sound",
        "Songs and albums",
        "Plex and players",
    ]
    for item in menu.children:
        assert item.enabled == (item.tool_key != "plex_sidecars" or count == 1 or album)
        if item.enabled:
            item.trigger()
            expected = songs[:1] if item.tool_key == "plex_sidecars" else songs
            assert opened.pop() == (item.tool_key, expected)


@pytest.mark.parametrize("plex", [False, True])
def test_a_missing_or_unread_check_never_says_nothing_needs_you(qtbot, plex):
    view = _Page(qtbot)
    complete = {key: _state(0) for key in WHOLE_CHECKUP_TOOLS}
    done = CheckupRunOverview(1200, len(complete), NOW, 60, 0)

    def show(states):
        view.page.show_results(states, plex_enabled=plex, overview=done)

    show(complete)
    assert view.page.all_good and view.seen("toolsCheckupAllGood")
    for key in (JOINED.keys() | ELSEWHERE.keys()) & set(CHECKUP_TOOLS):
        if key in complete and key != "backup_compare":
            show({k: state for k, state in complete.items() if k != key})
            assert not view.page.all_good, key
        for audit in (
            ToolAuditRecord(NOW, 2, "Two files"),
            ToolAuditRecord(NOW, 0, "Busy", unread=1),
        ):
            show(complete | {key: replace(_state(0), audit=audit)})
            assert view.rows() == [key] and view.page.found_tools == 1
            assert not view.page.all_good and not view.seen("toolsCheckupAllGood")


def test_search_names_the_part_and_keeps_the_opened_key(hub):
    hub.tools.refresh_states()
    page = hub.page
    for words, row, key in (
        ("Format conversion", "sound_workshop", "lossless"),
        ("lossless", "sound_workshop", "lossless"),
        ("Trim song starts and ends", "sound_workshop", "audio_trim"),
        ("Fingerprint look-alikes", "duplicates", "look_alikes"),
        ("Read cover facts", "folder_art", "cover_facts"),
        ("MusicBrainz corrections", "research", "musicbrainz_recheck"),
    ):
        page.finder.setText(words)
        matches = [m for m in page.results.matches if m.key == row]
        assert len(matches) == 1 and matches[0].opens == key
        button = page._rows[row]
        assert f"was {TOOLS_BY_KEY[key].name}" in button.accessibleName()
        button.click()
        assert hub.tools._recent[0] == key
        hub.tools.show_list()
    page.finder.clear()
    page.finder.setText("Loudness tags")
    page.results.rows[0].click()
    assert hub.asked[-1] == ("open", "audio_leveling_tags")
    assert hub.tools._recent[0] == "audio_leveling"
    page.finder.clear()
    page.set_recent(("audio_trim", "lossless", "musicbrainz_recheck"))
    page.chips.buttons["recent"].click()
    assert set(hub.shown()) == {"sound_workshop", "research"}
    assert "was " not in page._rows["sound_workshop"].accessibleName()


def test_plex_counts_and_old_names_follow_setup(hub):
    hub.show()
    page = hub.page
    for enabled, total in ((True, 14), (False, 12), (True, 14)):
        hub.plex = enabled
        page.refresh()
        assert page.destination_count() == page.chips.count("all") == total
        page.finder.setText("Navidrome")
        assert {m.key: m.opens for m in page.results.matches} == {
            "media_servers": "",
            "playlists": "plex_playlists",
        }
        page.finder.setText("split albums")
        assert [m.key for m in page.results.matches] == (
            ["album_duplicates", "split_album"] if enabled else ["split_album"]
        )
        page.finder.clear()


def test_filter_counts_tools_but_keeps_every_matching_choice(hub):
    hub.show()
    page = hub.page
    page.set_recent(("integrity", "decode_verify", "mood", "tempo_key"))
    page.chips.buttons["recent"].click()
    assert page.chips.count("recent") == 2
    assert set(hub.shown()) == {"integrity", "decode_verify", "mood", "tempo_key"}
    assert page.groups["audio"].note.text() == "2 tools"
    page.chips.buttons["all"].click()
    page.finder.setText("Duplicates")
    assert "duplicates" in hub.shown()
    assert page.chips.count("all") == len(
        {TOOL_PLACES[key].block for key in hub.shown() if key != "duplicates"}
    )


def test_saved_place_and_task_survive_back(hub):
    from beatneat.ui.media_servers_page import KODI_CLEAN

    hub.tools.refresh_states()
    hub.tools.restore_place("tool:credits")
    assert hub.tools.place()[0] == "tool:credits"
    hub.tools.restore_place(f"tool:media_servers/{KODI_CLEAN}")
    assert hub.tools.place()[0] == f"tool:media_servers/{KODI_CLEAN}"
    hub.tools.restore_place("list")
    assert hub.tools.pages.currentWidget() is hub.page
    assert not hub.tools._recent

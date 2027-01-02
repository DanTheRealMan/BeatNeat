"""Keep the 32 original destinations, including their tasks, settings and exact file menus."""

import json
from pathlib import Path

from tests.ui.test_v0913_tool_places import BEFORE, ENTRIES, JOINED
from tests.ui.test_v099_every_tool_after_every_other import _open
from tests.ui.test_v099_every_tool_after_every_other import checks as checks
from tests.ui.test_v099_every_tool_after_every_other import window as window

from beatneat.application.library_checkup import CHECKUP_TOOLS
from beatneat.audio.mood_signal import mood_addon_available
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.navigation_places import capture_place
from beatneat.ui.tool_catalog import TOOL_ALIASES
from beatneat.ui.tool_preferences import FIELDS
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tools_search import find_tools

DOORS = Path(__file__).with_name("tool_doors_before.json")
REPAIRS = ("release_ids", "credits", "comment_frames")
APPROVALS = "rolled_back_approvals"


def _destination(window, key):
    target = Workspace.ACTIVITY if key in REPAIRS else Workspace.REVIEW
    assert window.navigation.currentRow() == target
    root = window.workspace_stack.currentWidget()
    (page,) = [p for p in root.findChildren(ToolRunPage) if p.isVisibleTo(root)]
    assert page.adapter.key == key
    place = capture_place(window)
    assert place.workspace == target and place.key == f"tool:{key}"
    return page


def test_walk_all_old_doors(window, checks):
    tools = window.tools_workspace
    assert len(BEFORE) == 32
    doors = {}
    for key, old in BEFORE.items():
        entry = ENTRIES[key]
        if key == "duplicates":
            window.navigation.setCurrentRow(Workspace.DUPLICATES)
            window.lazy_pages.ensure(Workspace.DUPLICATES)
            page = window.duplicates_workspace
            window.navigation.setCurrentRow(Workspace.TOOLS)
        else:
            page = _open(window, key)
        adapter = page.adapter if isinstance(page, ToolRunPage) else None
        doors[key] = dict(
            page=type(page).__name__,
            adapter=adapter.key if adapter else "",
            filters=[s.key for s in getattr(adapter, "filters", ())],
            options=[s.key for s in getattr(adapter, "options", ())],
            aliases={k: dict(v.filters) for k, v in TOOL_ALIASES.items() if v.key == key},
            writes=entry.writes,
            requires_plex=entry.requires_plex,
            settings=list(FIELDS.get(key, ())),
            help=entry.help_topic,
            finding=key in CHECKUP_TOOLS,
            file_menu=old["songs"],
        )
        if key != "duplicates":
            place, _ = tools.place()
            if key in (*REPAIRS, APPROVALS):
                assert page is _destination(window, key)
                assert place == f"tool:{key}"
            tools.show_list()
            tools.restore_place(place)
            if key in (*REPAIRS, APPROVALS):
                assert _destination(window, key) is page
                page.back_requested.emit()
                assert window.navigation.currentRow() == Workspace.TOOLS
            else:
                assert tools.pages.currentWidget() is page, key
    assert doors == json.loads(DOORS.read_text(encoding="utf-8"))
    assert not checks
    for language in ("en", "de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            for key, old in BEFORE.items():
                name, description, shortcut = old[language]
                words = {name: key, description: key, **old["words"]}
                if key == "mood" and not mood_addon_available():
                    del words[description]  # its row says what to install instead
                if shortcut:
                    words[shortcut] = "audio_leveling_tags"
                for query, target in words.items():
                    assert any(
                        m.key == JOINED.get(key, key) and (m.action or m.opens or m.key) == target
                        for m in find_tools(query, ENTRIES.values())
                    ), (key, query, target)


def test_moved_doors_keep_their_own_scope_and_back(window, checks):
    activity = window.activity_workspace
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    assert not activity.findChildren(ToolRunPage)
    activity.search.setText("Second take")
    activity.repair_button.click()
    page = _destination(window, REPAIRS[0])
    assert activity.findChildren(ToolRunPage) == [page]
    page.set_filter_values({"folder": "First"})
    tabs = activity.earlier_changes.tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Release IDs",
        "Credits",
        "Copied comments",
    ]
    tabs.setCurrentIndex(1)
    credits = _destination(window, "credits")
    assert len(activity.findChildren(ToolRunPage)) == 2
    assert not credits.filter_value("folder")
    credits.set_filter_values({"folder": "Second"})
    tabs.setCurrentIndex(2)
    assert not _destination(window, "comment_frames").filter_value("folder")
    tabs.setCurrentIndex(0)
    assert _destination(window, REPAIRS[0]).filter_value("folder") == "First"
    tabs.setCurrentIndex(1)
    assert credits.filter_value("folder") == "Second"
    credits.back_requested.emit()
    assert activity.pages.currentIndex() == 0 and activity.search.text() == "Second take"
    for key in REPAIRS:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        getattr(window.library_workspace, key + "_button").click()
        _destination(window, key).back_requested.emit()
        assert window.navigation.currentRow() == Workspace.LIBRARY
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_workspace.filters_rail.restore_button.click()
    recovery = _destination(window, APPROVALS)
    recovery.back_requested.emit()
    assert window.navigation.currentRow() == Workspace.REVIEW
    assert not recovery.isVisibleTo(window.review_workspace)
    assert not checks
    for key in (*REPAIRS, APPROVALS):
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_workspace._review_checkup(key)
        opened = _destination(window, key)
        if key == APPROVALS:
            assert opened is recovery
        opened.back_requested.emit()
        assert window.navigation.currentRow() == Workspace.TOOLS


def test_selected_repairs_never_borrow_another_tabs_files(window):
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    history = window.navigation_controller
    history.commit_place()
    tracks = (Path("Album/First.flac"), Path("Album/Second.mp3"))
    window.tools_wiring.open_for_files("credits", tracks)
    page = _destination(window, "credits")
    history.commit_place()
    history.navigate_workspace_back()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    history.navigate_workspace_forward()
    assert _destination(window, "credits") is page
    tabs = window.activity_workspace.earlier_changes.tabs
    tabs.setCurrentIndex(2)
    assert not _destination(window, "comment_frames").adapter.selected_files
    tabs.setCurrentIndex(1)
    assert _destination(window, "credits") is page
    assert page.adapter.selected_files == tracks and page.filter_value("target") == "selected"
    page.back_requested.emit()
    assert window.navigation.currentRow() == Workspace.LIBRARY


def test_library_more_resolves_large_scopes_away_from_the_click(window, monkeypatch):
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    selection = window.library_actions_controller
    snapshot = object()
    prepared = []
    tracks = (Path("Album/First.mp3"), Path("Album/Last.mp3"))
    monkeypatch.setattr(selection, "large_selection", lambda: snapshot)
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: ())
    monkeypatch.setattr(
        window.track_menu_controller,
        "_with_paths",
        lambda paths, done: prepared.append((paths, done)),
    )
    window.library_workspace.credits_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    ((pending, show),) = prepared
    assert pending is snapshot
    show(tracks)
    assert _destination(window, "credits").adapter.selected_files == tracks


def test_queued_repair_does_not_open_over_an_unrelated_workspace(window, monkeypatch):
    tools = window.tools_workspace
    tools.open_tool("release_ids")
    ids = _destination(window, "release_ids")
    tabs = window.activity_workspace.earlier_changes.tabs
    with monkeypatch.context() as patch:
        patch.setattr(ToolRunPage, "busy", property(lambda page: page is ids))
        tabs.setCurrentIndex(1)
        assert tabs.currentIndex() == 0
        assert tools.pending_tool == "credits" and "credits" not in tools.moved_pages
        window.navigation.setCurrentRow(Workspace.LIBRARY)
    tools._open_pending()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert tools.pending_tool is None and "credits" not in tools.moved_pages


def test_real_finding_buttons_and_saved_places_keep_the_open_card(window, checks):
    from tests.ui.test_v099c_tools_page import NEVER, _audit

    from beatneat.application.library_checkup import CheckupRunOverview
    from beatneat.ui.navigation_history import Place
    from beatneat.ui.navigation_places import restore_place
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    tools = window.tools_workspace
    listing = tools.list_page
    card = listing.checkup_panel
    card.toggle.click()
    listing.groups["audio"].header.click()
    for key in (*REPAIRS, APPROVALS):
        tools._apply_states(
            {name: NEVER for name in TOOLS_BY_KEY} | {key: _audit(4)}, CheckupRunOverview(300_000)
        )
        listing.show_approvals(2)
        row = card.rows[key]
        assert ("In Review" if key == APPROVALS else "In Activity") in row.source.text()
        window.navigation_controller.commit_place()
        row.action.click()
        page = _destination(window, key)
        window.navigation_controller.commit_place()
        before = list(checks)
        window.navigation_controller.navigate_workspace_back()
        assert window.navigation.currentRow() == Workspace.TOOLS
        assert card.toggle.isChecked() and card.view.folded == ("audio",)
        window.navigation_controller.navigate_workspace_forward()
        assert _destination(window, key) is page
        page.back_button.click()
        assert window.navigation.currentRow() == Workspace.TOOLS
        restore_place(
            window, Place(Workspace.TOOLS, f"tool:{key}"), window.navigation.setCurrentRow
        )
        assert _destination(window, key) is page and checks == before
        page.back_button.click()


def test_disabled_sidecars_explain_the_reason_on_the_menu_line(window, monkeypatch):
    from types import SimpleNamespace

    from beatneat.ui.track_context_menu import build_track_menu, menu_action

    album = SimpleNamespace(owner="Artist", tracks=2, record_ids=(1, 2))
    monkeypatch.setattr(window.albums_controller, "selected_entries", lambda: [album])
    window._user_settings = window._user_settings.model_copy(update={"plex_enabled": False})
    controller = window.track_menu_controller
    menu = build_track_menu(controller.albums_menu(), window)
    line = menu_action(menu, "plex_music_sidecars")
    assert not line.isEnabled() and line.toolTip() in line.text()
    details = window.albums_view.details
    details.more_menu.aboutToShow.emit()
    line = details.more_actions["plex_music_sidecars"]
    assert not line.isEnabled() and line.toolTip() in line.text()
    assert not controller._plex_nfo_item([Path("Album/A.mp3")]).enabled


def test_album_sidecar_uses_only_one_album_and_explains_when_unavailable(window, monkeypatch):
    from types import SimpleNamespace

    album = SimpleNamespace(owner="Artist", tracks=2, record_ids=(1, 2))
    albums = [album]
    tracks = (Path("Album/A.mp3"), Path("Album/B.mp3"))
    monkeypatch.setattr(window.albums_controller, "selected_entries", lambda: albums)
    calls = []
    monkeypatch.setattr(
        window.albums_controller, "read_paths", lambda entries, action, **kw: kw["opened"](tracks)
    )
    monkeypatch.setattr(
        window.tools_wiring,
        "open_plex_sidecars_for_track",
        lambda path, *, origin: calls.append((path, origin)),
    )

    def items():
        spec = window.track_menu_controller.albums_menu()
        top = {i.key: i for i in spec.shown_items()}
        child = next(i for i in top["open_in_tool"].children if i.tool_key == "plex_sidecars")
        return top["plex_music_sidecars"], child

    for item in items():
        assert not item.enabled and "Settings" in item.tooltip
    window._user_settings = window._user_settings.model_copy(
        update={"plex_music_nfo_enabled": True}
    )
    for item in items():
        assert item.enabled
        item.trigger()
    assert calls == [(tracks[0], Workspace.LIBRARY)] * 2
    details = window.albums_view.details
    details.more_menu.aboutToShow.emit()
    details.more_actions["plex_music_sidecars"].trigger()
    assert calls == [(tracks[0], Workspace.LIBRARY)] * 3
    tracks = (tracks[0], Path("Another/B.mp3"))
    items()[0].trigger()
    assert len(calls) == 3
    albums.append(album)
    assert all(not item.enabled and item.tooltip for item in items())


def test_direct_sound_choices_are_lazy_and_independent(window):
    from beatneat.domain.sound_chain import SoundPage

    tools = window.tools_workspace
    wiring = window.tools_wiring
    assert tools._sound_workshop is None
    first = (Path("one.flac"),)
    second = (Path("two.flac"),)
    wiring.open_for_files("audio_trim", first)
    shop = tools._sound_workshop
    assert set(shop.pages) == {SoundPage.TRIM}
    trim = shop.page
    trim_place, _ = tools.place()
    wiring.open_for_files("audio_leveling", second)
    assert set(shop.pages) == {SoundPage.TRIM, SoundPage.LEVELING}
    assert trim.tracks.selected == first
    assert shop.page.tracks.selected == second
    level = shop.page
    level.choose_method("tags")
    wiring.open_for_files("lossless", first)
    assert level.tracks.selected == second
    assert trim.tracks.selected == first
    assert shop.page.tracks.selected == first
    assert level.choices.method == "tags"
    tools.restore_place(trim_place)
    assert shop.page is trim and trim.scope.isAncestorOf(shop.head)
    assert trim.tracks.selected == first


def test_research_switch_keeps_the_page_and_the_way_back(window):
    tools = window.tools_workspace
    assert window._research_workspace is None
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.open_for_files("musicbrainz_recheck", (Path("one.flac"),))
    recheck = tools.pages.currentWidget()
    assert window._research_workspace is None
    assert recheck.parts.tabText(1) == "Check your matches again"
    before = recheck.age.currentIndex()
    recheck.parts.setCurrentIndex(0)
    research = tools.pages.currentWidget()
    assert research is window.research_workspace
    assert research.parts.tabText(0) == "Look up songs"
    research.parts.setCurrentIndex(1)
    assert tools.pages.currentWidget() is recheck
    assert recheck.age.currentIndex() == before
    assert recheck.parts.currentIndex() == 1
    recheck.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY


def test_duplicates_offers_the_same_page_as_more(window):
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    duplicates = window.duplicates_workspace
    assert window.look_alikes_controller.page is None
    assert duplicates.parts.tabText(1) == "Songs that sound alike"
    duplicates.parts.setCurrentIndex(1)
    page = window.look_alikes_controller.page
    assert page is window.tools_workspace.pages.currentWidget()
    assert page.parts.currentIndex() == 1
    page.parts.setCurrentIndex(0)
    assert window.navigation.currentRow() == Workspace.DUPLICATES
    assert duplicates.parts.currentIndex() == 0
    duplicates.look_alikes_requested.emit()
    assert window.tools_workspace.pages.currentWidget() is page


def test_folder_art_read_is_explicit_and_never_uses_selected_songs(window, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    starts = []
    job = window.cover_facts_read().run_job
    monkeypatch.setattr(job, "start_or_continue", lambda parent, args: starts.append(args) or True)
    monkeypatch.setattr(
        window.library_actions_controller, "selected_inventory_paths", lambda: (Path("one.mp3"),)
    )
    page = _open(window, "folder_art")
    button = page.findChild(QPushButton, "readRemainingCovers")
    assert button is not None and button.text() == "Read the rest now"
    assert not starts
    button.click()
    assert starts == [{}]
    assert not window._cover_facts_page.songs.paths


def test_only_an_idle_scan_starts_a_cover_read_and_stop_sticks(window, monkeypatch):
    from beatneat.ui import cover_facts_idle

    busy = [True]
    allowed = [True]
    starts, pauses = [], []
    monkeypatch.setattr(cover_facts_idle, "on_power_and_available", lambda: allowed[0])
    read = window.cover_facts_read()
    idle = cover_facts_idle.IdleCoverFacts(read, lambda: not busy[0])
    job = read.run_job
    monkeypatch.setattr(job, "start", lambda args, **kwargs: starts.append(args) or True)
    monkeypatch.setattr(job, "pause", lambda: pauses.append(True))
    idle.tick()
    assert not starts
    idle.after_scan()
    idle.tick()
    busy[0] = False
    allowed[0] = False
    idle.tick()
    assert not starts
    allowed[0] = True
    idle.tick()
    assert starts == [{}]
    job.run = {"status": "running"}
    allowed[0] = False
    idle.tick()
    assert pauses == [True]
    job.run = {"status": "paused", "controls": {"resume": True}}
    allowed[0] = True
    idle.tick()
    idle.after_scan()
    idle.tick()
    assert starts == [{}]
    job.run = {}
    idle.shutdown()


def test_home_finds_background_cover_job_without_opening_any_other_part(window):
    job = window.cover_facts_read().run_job.job
    assert window._cover_facts_page is None
    window.shell._open_home_job(job)
    assert window.tools_workspace.pages.currentWidget() is window._cover_facts_page
    assert window.tools_workspace._sound_workshop is None
    assert window._research_workspace is None


def test_auto_read_uses_existing_operation_only_for_unread_covers(monkeypatch):
    from types import SimpleNamespace

    from beatneat.ui import cover_facts_idle

    status = {"active_runs": [], "coverage": {"tracks_without_facts": 0}}
    starts = []
    service = SimpleNamespace(
        cover_facts_status=lambda: status,
        operation_runs=SimpleNamespace(background=False),
        start_cover_facts_read=lambda args: starts.append(args) or {"run": {"run_id": "read"}},
    )
    monkeypatch.setattr(cover_facts_idle, "on_power_and_available", lambda: True)
    assert not cover_facts_idle._start_remaining(service)
    status["coverage"]["tracks_without_facts"] = 10
    status["active_runs"] = [{"status": "paused"}]
    assert not cover_facts_idle._start_remaining(service)
    status["active_runs"] = []
    assert cover_facts_idle._start_remaining(service) == {"run_id": "read"}
    assert starts == [{}]


def test_recovery_has_room_on_both_sides(window):
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_workspace.filters_rail.restore_button.click()
    page = _destination(window, APPROVALS)
    margins = page.contentsMargins()
    assert margins.left() == margins.right() == 16


def test_sidecars_keep_library_marked_only_from_library(window, tmp_path):
    rail = window.navigation
    rail.setCurrentRow(Workspace.LIBRARY)
    window.tools_wiring.open_plex_sidecars_for_track(
        tmp_path / "song.flac", origin=Workspace.LIBRARY
    )
    assert rail.selectedItems() == [rail.item(Workspace.LIBRARY)]
    window.tools_workspace.pages.currentWidget().back_requested.emit()
    assert rail.currentRow() == Workspace.LIBRARY
    _open(window, "plex_sidecars")
    assert rail.selectedItems() == [rail.item(Workspace.TOOLS)]


def test_sidecar_default_follows_the_language(window):
    from beatneat.ui.tool_preferences import preference_label

    with using_catalog(load_catalog("de")):
        label = preference_label(window._user_settings, "plex_music_nfo_enabled")
        assert "Plex-Begleitdateien" in label


def test_empty_activity_is_in_the_middle_of_its_card(window, qtbot):
    from PySide6.QtWidgets import QLabel

    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    window.resize(1080, 800)
    window.show()
    feed = window.activity_workspace
    qtbot.waitUntil(lambda: feed._loaded)
    empty = feed.list_panel.findChild(QLabel, "activityEmpty")
    assert empty is not None
    assert abs(empty.geometry().center().y() - feed.list_panel.rect().center().y()) < 3

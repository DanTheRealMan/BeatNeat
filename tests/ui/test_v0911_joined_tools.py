"""The same saved controls, inventory choices and Review state in the joined window."""

from __future__ import annotations

from types import SimpleNamespace

from beatneat.config import UserSettings


def test_playlist_settings_do_not_import_other_workshops(qtbot, monkeypatch):
    import builtins

    from beatneat.ui.playlists_page import PlaylistsPage
    from beatneat.ui.tool_preferences import FIELDS
    from beatneat.ui.tools_wiring import ToolsWiring

    page = PlaylistsPage(lambda: None)
    qtbot.addWidget(page)
    opened = []
    workspace = SimpleNamespace(
        pages=SimpleNamespace(currentWidget=lambda: page), run_page_built=False
    )
    wiring = SimpleNamespace(
        _playlists_page=page,
        _window=SimpleNamespace(
            tools_workspace=workspace,
            navigation_controller=SimpleNamespace(setup_open_settings=opened.append),
            _user_settings=UserSettings(),
        ),
    )
    requested = set()
    original = builtins.__import__

    def track(name, *args, **kwargs):
        requested.add(name)
        return original(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "__import__", track)
        ToolsWiring._connect_tool_controls(wiring)
        choices = page.header.control_list
        assert tuple(choices.itemData(i) for i in range(choices.count())) == FIELDS["playlists"]
        for index in range(choices.count()):
            choices.setCurrentIndex(index)
            page.header.control_link.click()
    assert tuple(opened) == FIELDS["playlists"]
    unrelated = {
        "beatneat.ui.sound_trim",
        "beatneat.ui.decode_verify_dialog",
        "beatneat.ui.leveling_workbench",
        "beatneat.ui.research_page",
        "beatneat.ui.plex_sync_form",
    }
    assert not requested.intersection(unrelated)


def test_server_header_tracks_each_selected_connection(qtbot, tmp_path, monkeypatch):
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.media_servers_page import ServerTabs
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.service_task import TaskRunner

    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    engine = create_database(tmp_path / "index.sqlite3")
    window = MainWindow(create_session_factory(engine), defer_startup_work=True)
    qtbot.addWidget(window)
    try:
        opened = []
        monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)
        window.show()
        window.navigation.setCurrentRow(Workspace.TOOLS)
        tools = window.tools_workspace
        tools.open_tool("media_servers")
        header = tools.run_page._view.shell.header
        choices = header.control_list
        assert {choices.itemData(i) for i in range(choices.count())} == {
            f"media_server_{name}"
            for name in ("jellyfin", "emby", "navidrome", "lidarr", "jriver", "kodi")
        }
        choices.setCurrentIndex(choices.findData("media_server_navidrome"))
        assert choices.currentText().endswith(" · Off")
        header.control_link.click()
        assert opened.pop() == "media_server_navidrome"
        for server in ("kodi", "jriver", "kodi"):
            tools.run_page.findChild(ServerTabs).servers.chosen.emit(server)
            header = tools.run_page._view.shell.header
            assert header.control_list.currentData() == f"media_server_{server}"
            assert header.control_link.isVisible()
            header.control_link.click()
        assert opened == ["media_server_kodi", "media_server_jriver", "media_server_kodi"]
    finally:
        window.hide()
        engine.dispose()


def test_local_return_refreshes_only_the_original_scope(qtbot):
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.tools_wiring import ToolsWiring

    calls = []
    page = QWidget()
    qtbot.addWidget(page)
    page.adapter = SimpleNamespace(key="credits")
    page._audit_summary = ("", "")
    page._leave_plan = lambda: None
    page._update = lambda: None
    page.busy = page.waiting = False
    page.audit_run = SimpleNamespace(paused=False)
    page._apply_paused = lambda: False
    page.another_scope = lambda: False
    page.audit = lambda **kw: calls.append(kw)
    workspace = SimpleNamespace(
        pages=SimpleNamespace(currentWidget=lambda: page),
        run_page=page,
        run_page_built=True,
        open_run_pages=lambda: (page,),
        _sound_workshop=None,
    )
    wiring = SimpleNamespace(
        _window=SimpleNamespace(tools_workspace=workspace),
        _plex_sync_form=None,
        _connect_tool_controls=lambda: None,
    )
    settings = UserSettings()
    ToolsWiring.tool_defaults_changed(wiring, settings, ["credits_restore_genres"])
    ToolsWiring._tool_return(wiring, Workspace.TOOLS)
    assert calls == [{"refresh": False}]
    for key in ("artist_names", "missing_albums", "credits"):
        page.adapter.key = key
        from beatneat.ui.tool_preferences import FIELDS

        ToolsWiring.tool_defaults_changed(wiring, settings, [FIELDS[key][0]])
        page.another_scope = lambda: True
        ToolsWiring._tool_return(wiring, Workspace.TOOLS)
        assert len(calls) == 1 and page._list_outdated


def test_controls_show_the_current_choice_and_the_saved_value(qtbot):
    from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
    from beatneat.ui.tool_header import ToolHeader
    from beatneat.ui.tool_preferences import FIELDS

    header = ToolHeader()
    qtbot.addWidget(header)
    header.set_settings(
        ("tool_check_final_frames",), UserSettings(), lambda _: None, current=lambda _: False
    )
    header.resize(780, 180)
    header.show()
    combo = header.control_list
    assert combo.width() >= combo.fontMetrics().horizontalAdvance(combo.currentText()) + 28
    assert "This run" in header.effective.text() and "Off" in header.effective.text()
    assert "Change default" in header.control_list.currentText()
    assert "On" in header.control_list.currentText()
    for key in (
        "integrity",
        "decode_verify",
        "cover_only",
        "cover_facts",
        "changed_files",
        "content_mismatch",
        "plex_artists",
        "album_duplicates",
        "musicbrainz_recheck",
    ):
        assert FIELDS[key] and set(FIELDS[key]) <= SETTINGS_BY_FIELD.keys()


def test_rule_change_during_check_cannot_publish_a_fresh_preview(qtbot, monkeypatch):
    from tests.ui.test_v099a_tool_page import _LabelTool, _Service
    from tests.ui.tool_pages import idle, open_page

    from beatneat.ui.tool_preferences import FIELDS
    from beatneat.ui.tools_wiring import ToolsWiring

    service = _Service()
    adapter = _LabelTool()
    page, asked = open_page(qtbot, service, adapter)
    monkeypatch.setitem(FIELDS, adapter.key, ("credits_restore_genres",))
    workspace = SimpleNamespace(
        pages=SimpleNamespace(currentWidget=lambda: page),
        run_page=page,
        run_page_built=True,
        open_run_pages=lambda: (page,),
        _sound_workshop=None,
    )
    wiring = SimpleNamespace(
        _window=SimpleNamespace(tools_workspace=workspace),
        _plex_sync_form=None,
        _connect_tool_controls=lambda: None,
    )
    page.audit()
    assert page.busy
    ToolsWiring.tool_defaults_changed(wiring, UserSettings(), ["credits_restore_genres"])
    idle(qtbot, page)
    assert page.out_of_date() and not page.apply_button.isEnabled()
    page.apply_checked()
    assert not page.busy and not asked
    page.audit()
    idle(qtbot, page)
    assert not page.out_of_date()
    page.shutdown()

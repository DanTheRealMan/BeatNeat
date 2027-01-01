"""0.9.9: Media servers, one tool with a tab for each server.

It takes in Other media servers, Kodi library, Kodi album covers, Kodi playlists and JRiver
playlists: their keys open their task, the tabs switch between them by mouse and keyboard, and each
task keeps its own check, confirmation and Undo. Every service here is a stand-in with made-up
names; no server is asked and no file is touched.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton, QWidget
from tests.ui.test_v0827u_activity_chips import register_bundled_fonts
from tests.ui.test_v099a_tool_seams import _texts
from tests.ui.test_v099a_tool_width import SCALED, SMALLEST, _cut
from tests.ui.tool_pages import apply, audit, cell, headers, idle, open_page, row_of, without_all

from beatneat.application.media_server_health import MediaServerHealth
from beatneat.application.media_server_settings import KodiConnection, NetworkPathMapping
from beatneat.application.playlist_catch_up import undo_id
from beatneat.application.run_names import UNKNOWN_RUN, run_kind
from beatneat.automation.desktop_server import DesktopServerDisconnected, DesktopServerRefused
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.messages import Catalog, load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool
from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, KodiLibraryTool
from beatneat.ui.kodi_playlist_tool import KodiPlaylistTool
from beatneat.ui.main_window import MainWindow
from beatneat.ui.media_servers_page import (
    JRIVER_PLACES,
    KODI_CLEAN,
    KODI_COVERS,
    KODI_PICTURES,
    KODI_PLAYLISTS,
    OVERVIEW,
    REFRESH,
    SERVERS,
    MediaServersHome,
    ServerPlaces,
    ServerTabs,
    ServerTask,
    _saved_health,
)
from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import TOOL_ALIASES, TOOLS_BY_KEY
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_run_labels import adapter_text
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.write_confirmation import WriteConfirmationPanel

ADAPTER_OF: dict[str, type[ServerTask]] = {
    OVERVIEW: MediaServersHome,
    REFRESH: MediaServersTool,
    KODI_COVERS: KodiAlbumCoverTool,
    KODI_PLAYLISTS: KodiPlaylistTool,
    KODI_PICTURES: KodiCachedPicturesTool,
    KODI_CLEAN: KodiLibraryTool,
    JRIVER_PLACES: JRiverPlaylistsTool,
}
CONFIRMATION = "c" * 64
RECEIPTS = ("1" * 32, "2" * 32)
FOLDER = "M:/Music/Lantern Row/Paper Moons"


class _Service:
    """Every operation the tasks use, answered with made-up results. ``jobs`` are the operations
    that were started in Activity, ``calls`` every other one."""

    writes_via_server = True

    def __init__(self, **answers: Any) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.jobs: list[tuple[str, dict[str, Any]]] = []
        self.controls: dict[str, Any] = {}

    def called(self, operation: str) -> list[dict[str, Any]]:
        return [arguments for name, arguments in self.calls if name == operation]

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert transport == "desktop"
        self.jobs.append((operation, arguments))
        return dict(self.answers.get("run", {"run_id": "d" * 32}))

    def test_stored_credential(self, name: str) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(status="ok")

    def test_kodi(self, *, device: str | None) -> dict[str, str]:
        return {"status": "ok"}

    def test_jriver(self) -> dict[str, str]:
        return {"status": "not_answering"}

    def check_lidarr_tag_settings(self) -> dict[str, str]:
        return {"status": "clear"}

    def media_servers_waiting(self) -> dict[str, Any]:
        waits = {"kodi": {"change_count": 3}, "navidrome": {"change_count": 0}}
        return {"servers": self.answers.get("waiting", waits)}

    def check_kodi_album_covers(self, device: str, **_controls: Any) -> dict[str, Any]:
        self.calls.append(("covers.check", {"device": device}))
        items = self.answers.get("covers.check", COVERS)
        return {"items": items, "total": len(items)}

    def invoke(self, operation: str, arguments: dict[str, Any], **controls: Any) -> Any:
        self.calls.append((operation, arguments))
        self.controls[operation] = controls.get("controls")
        answer = self.answers.get(operation, _ANSWERS.get(operation))
        return answer(arguments) if callable(answer) else answer


def _cover(name: str, state: str, reason: str = "") -> dict[str, Any]:
    return {
        "path": f"M:/Music/{name}/01 Song.mp3",
        "album": name,
        "target": f"M:/Music/{name}/folder.jpg",
        "state": state,
        "reason": reason,
        "size_bytes": 0 if state == "held" else 2_000,
        "existing_size_bytes": None if state in {"new", "held"} else 1_000,
        "ignored_names": ["back.jpg"] if state == "new" else [],
    }


COVERS = [
    _cover("Paper Moons", "new"),
    _cover("Lantern Row", "new"),
    _cover("Harbor Lights", "replace"),
    _cover("Ember", "replace"),
    _cover("Night Ferry", "unchanged"),
    _cover("Cinder", "held", "Two songs of this folder have different covers."),
]


def _activity(_arguments: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    return {
        "entries": [
            {
                "at": now,
                "operation_ids": [receipt],
                "title": title,
                "writes_files": True,
            }
            for receipt, title in zip(RECEIPTS, ("Edited tags", "Renamed songs"), strict=True)
        ]
    }


def _refresh_preview(arguments: dict[str, Any]) -> dict[str, Any]:
    receipts = arguments["operation_ids"]
    items = [
        {
            "operation_id": receipt,
            "change_count": 4,
            "folder_count": 1,
            "mapped_change_count": 0 if receipt == RECEIPTS[1] else 3,
            "mapped_servers": [] if receipt == RECEIPTS[1] else ["Jellyfin", "JRiver"],
        }
        for receipt in receipts
    ]
    target = {"mapped_change_count": 3, "request_count": 1, "last_reply": None, "status": "ready"}
    return {
        "status": "ready",
        "operation_ids": receipts,
        "servers": ["Jellyfin", "JRiver"],
        "targets": {
            "Jellyfin": {
                **target,
                "last_reply": {"status": "accepted", "at": "2026-02-01T11:00:00+00:00"},
            },
            "JRiver": target,
        },
        "items": items,
        "change_count": 4 * len(receipts),
        "mapped_change_count": 3,
        "folder_count": 1,
        "left_out": 0,
    }


def _clean(arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ready",
        "device": arguments["device"],
        "confirmation_id": CONFIRMATION,
        "count": 41,
        "more": 0,
        "lines": [
            {
                "songid": 7,
                "file": "smb://nas/Music/Paper Moons/02 Shoreline.mp3",
                "history": {"plays": 12, "rating": 8.0, "last_played": "2026-01-04"},
            },
            {"songid": 8, "file": "/storage/music/Cinder/01 Ember.flac", "history": {}},
            *(
                {"songid": n, "file": f"/storage/music/Cinder/{n} Ember.flac", "history": {}}
                for n in range(9, 48)
            ),
        ],
    }


def _cached(arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ready",
        "confirmation_id": CONFIRMATION,
        "lines": [
            {"n": 0, "device": name, "file": f"{FOLDER}/folder.jpg", "textures": [1, 2]}
            for name in ([arguments["device"]] if "device" in arguments else ["Den", "Attic"])
        ],
    }


def _playlists(arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "device": arguments["device"],
        "confirmation_id": CONFIRMATION,
        "playlists": [
            {
                "path": "K:/playlists/music/Evening.m3u",
                "entries": [
                    {"line": 4, "before": "smb://nas/Old/01.mp3", "after": "smb://nas/New/01.mp3"},
                    {"line": 9, "before": "smb://nas/Old/02.mp3", "after": "smb://nas/New/02.mp3"},
                ],
            }
        ],
        "playlist_problems": [
            {"path": "K:/playlists/music/Party.m3u", "reason": "Two songs have this name."}
        ],
    }


def _repair(_arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "operation_id": "e" * 32,
        "message": "Repaired one playlist.",
        "changed": ["K:/playlists/music/Evening.m3u"],
        "stopped": False,
        "undo_operation_id": "e" * 32,
    }


def _place(position: int, action: str) -> dict[str, Any]:
    return {
        "playlist_id": 5,
        "playlist_name": "Road trip",
        "position": position,
        "removed_path": f"M:/Music/Old/{position:02} Song.mp3",
        "target_path": None if action == "no_retained_copy" else f"M:/Music/{position:02}.flac",
        "action": action,
    }


def _places(_arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ready",
        "confirmation_id": CONFIRMATION[:32],
        "counts": {
            "stale_entries": 5,
            "playlists": 1,
            "replace": 2,
            "remove_stale": 1,
            "target_not_in_jriver": 1,
            "no_retained_copy": 1,
        },
        "items": [_place(2, "replace"), _place(3, "replace"), _place(6, "remove_stale")],
        "not_changed": [_place(8, "target_not_in_jriver"), _place(9, "no_retained_copy")],
        "smartlists": [{"name": "Top rated"}],
        "too_many_changes": ["Everything"],
    }


def _new_cover(arguments: dict[str, Any]) -> dict[str, Any]:
    chosen = [item for item in COVERS if item["path"] in arguments["paths"]]
    return {
        "status": "ready",
        "confirmation_id": "f" * 32,
        "group_id": "f" * 32,
        "device": arguments["device"],
        "count": len(chosen),
        "items": [
            {**item, "operation_id": f"{at}" * 32} for at, item in enumerate(chosen, start=1)
        ],
    }


_ANSWERS: dict[str, Any] = {
    "history.activity": _activity,
    "media_servers.refresh.preview": _refresh_preview,
    "media_servers.refresh": lambda arguments: {
        "servers": {"jellyfin": {"status": "accepted"}, "jriver": {"status": "waiting"}},
        "receipt_count": len(arguments["operation_ids"]),
    },
    "media_servers.kodi.clean.preview": _clean,
    "media_servers.kodi.covers.preview": _cached,
    "media_servers.kodi.playlists.repair.preview": _playlists,
    "media_servers.kodi.playlists.repair.execute": _repair,
    "library.playlists.catch_up.undo": lambda arguments: {
        "operation_id": undo_id(arguments["operation_id"]),
        "restored": ["K:/playlists/music/Evening.m3u"],
        "message": "Put one playlist back.",
    },
    "media_servers.jriver.playlists.repair.preview": _places,
    "media_servers.jriver.playlists.journal": lambda _arguments: {"repairs": []},
    "media_servers.kodi.album_covers.group.preview": _new_cover,
}


def _health(*labels: str) -> tuple[MediaServerHealth, ...]:
    return tuple(MediaServerHealth(label, "ok", datetime.now(UTC), 0, "") for label in labels)


def _open(qtbot: Any, service: Any, task: str, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    """The tool's page with ``task`` open, as a click on its tabs opens it."""

    page, specs = open_page(qtbot, service, MediaServersHome(lambda _service: ()), **more)
    page.set_filter_values({"task": task})
    assert type(page.adapter) is ADAPTER_OF[task]
    return page, specs


def _tabs(page: ToolRunPage) -> ServerTabs:
    (tabs,) = page.findChildren(ServerTabs)
    return tabs


def _chips(page: ToolRunPage) -> dict[str, int | None]:
    chips = page._view.chips["show"]  # type: ignore[union-attr]
    return without_all({chip.value: chips.count(chip.value) for chip in chips.chips})


def _sent_already(page: ToolRunPage) -> None:
    """The button is off with its reason, and whatever else starts Apply gets the same words."""

    assert not page.apply_button.isEnabled()
    assert page._view.shell.bar.why_label.text() == words.SERVERS_SENT()  # type: ignore[union-attr]
    page.apply_checked()
    assert not page.busy and _message(page) == words.SERVERS_SENT()


def _message(page: ToolRunPage) -> str:
    return page._view.shell.outcome.message_label.text()  # type: ignore[union-attr]


# -- the places ---------------------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    return window


def test_setup_follows_the_current_server_tab(window: MainWindow, monkeypatch: Any) -> None:
    opened: list[str] = []
    monkeypatch.setattr(window.navigation_controller, "setup_open_settings", opened.append)
    tools = window.tools_workspace
    tools.open_tool("media_servers")
    for tab in ("kodi", "jriver", "all"):
        _tabs(tools.run_page).servers.chosen.emit(tab)
        tools.run_page.full_tool_button.click()
    assert opened == ["media_server_kodi", "media_server_jriver", "media_server_jellyfin"]


@pytest.mark.parametrize(
    ("old", "task"),
    [
        ("kodi_library", KODI_CLEAN),
        ("kodi_album_covers", KODI_COVERS),
        ("kodi_playlists", KODI_PLAYLISTS),
        ("jriver_playlists", JRIVER_PLACES),
    ],
)
def test_an_old_tool_opens_as_a_task_of_media_servers(
    window: MainWindow, old: str, task: str
) -> None:
    tools = window.tools_workspace
    assert old not in TOOLS_BY_KEY and old in TOOL_ALIASES
    # From a card or a saved check, from Library and Settings, and from inside another task.
    for opened in (
        lambda: tools.open_tool(old),
        lambda: window.tools_wiring.open_tool(old),
        lambda: getattr(window.tools_wiring, f"open_{old}")(),
    ):
        tools.open_tool("media_servers", filters={"task": REFRESH})
        opened()
        assert tools.pages.currentWidget() is tools.run_page
        assert type(tools.run_page.adapter) is ADAPTER_OF[task]
        assert tools.run_page.title_label.text() == "Media servers"
        assert _tabs(tools.run_page).value() == task
    tools.open_tool("media_servers")
    assert type(tools.run_page.adapter) is MediaServersHome


@pytest.mark.parametrize(
    "typed", ["Other media servers", "Kodi clean", "folder.jpg", "JRiver playlists", "Kodi library"]
)
def test_tools_finds_a_task_by_its_old_name(window: MainWindow, typed: str) -> None:
    tools = window.tools_workspace
    tools._finder.setText(typed)
    assert "media_servers" in [match.key for match in tools.list_page.results.matches]


def test_activity_checks_its_exact_receipt(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = window.tools_workspace.run_page
    checked: list[dict[str, Any]] = []
    monkeypatch.setattr(page, "audit", lambda: checked.append(dict(page.query())))
    window.tools_wiring.open_media_servers(receipt_id=RECEIPTS[0])
    assert type(page.adapter) is MediaServersTool and page.origin == "Activity"
    (query,) = checked
    assert query["scope"] == "one" and query["scope_value"] == RECEIPTS[0]


def test_the_tabs_open_every_task_by_mouse_and_by_keyboard(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), MediaServersHome(lambda _service: ()))
    assert _tabs(page).value() == OVERVIEW
    for server in SERVERS:
        _tabs(page).servers.buttons[server.key].click()
        for task in server.tasks:
            _tabs(page).tasks.buttons[task.key].click()
            tabs = _tabs(page)  # one row of tabs, however often a task was opened
            assert tabs.value() == task.key and type(page.adapter) is ADAPTER_OF[task.key]
            assert tabs.servers.value() == server.key and tabs.tasks.value() == task.key
            assert bool(tabs.warning) == (task.key == KODI_CLEAN)
            assert tabs.isVisibleTo(page) and page.audit_button.isVisibleTo(page)

    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    _tabs(page).servers.buttons["jriver"].setFocus()
    QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Left)
    assert _tabs(page).value() == KODI_COVERS
    # The focus stays on the row, so the next key goes on from there.
    assert QApplication.focusWidget() is _tabs(page).servers.buttons["kodi"]
    _tabs(page).tasks.buttons[KODI_COVERS].setFocus()
    QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Right)
    assert _tabs(page).value() == KODI_PLAYLISTS
    assert QApplication.focusWidget() is _tabs(page).tasks.buttons[KODI_PLAYLISTS]


def test_a_working_page_keeps_its_task(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    page, _specs = _open(qtbot, _Service(), JRIVER_PLACES)
    with monkeypatch.context() as during:
        during.setattr(ToolRunPage, "busy", property(lambda _page: True))
        _tabs(page).servers.set_value("kodi")
        assert type(page.adapter) is JRiverPlaylistsTool
        assert _tabs(page).servers.value() == "jriver"
    asked: list[str] = []

    def confirm(_spec: Any) -> bool:
        ServerPlaces.of(page).show(KODI_CLEAN)
        asked.append(str(page.adapter.key))  # type: ignore[union-attr]
        return False

    page, _specs = _open(qtbot, _Service(), JRIVER_PLACES, confirm=confirm)
    audit(qtbot, page, 5)
    apply(qtbot, page)
    assert asked == ["jriver_playlists"]


def test_the_kodi_device_goes_along_from_task_to_task(qtbot: Any) -> None:
    service = _Service()
    host = QWidget()
    music = (NetworkPathMapping(local_root="M:/Music", server_root="smb://nas/Music"),)
    host._user_settings = UserSettings(  # type: ignore[attr-defined]
        media_server_kodi=[
            KodiConnection(enabled=on, name=name, url=url, username="kodi", mappings=music)
            for on, name, url in (
                (True, "Den", "http://den.test:8080"),
                (True, "Attic", "http://attic.test:8080"),
                (False, "Garage", "http://garage.test:8080"),
            )
        ]
    )
    page, _specs = open_page(qtbot, service, MediaServersHome(lambda _service: ()))
    page.setParent(host)
    page.set_filter_values({"task": KODI_COVERS})
    device = page._filter_widgets["device"]
    assert [device.itemText(at) for at in range(device.count())] == ["Den", "Attic"]
    device.setCurrentIndex(1)
    page.set_filter_values({"task": KODI_CLEAN})
    assert page.filter_value("device") == "Attic"
    page.set_filter_values({"task": JRIVER_PLACES})
    page.set_filter_values({"task": KODI_PICTURES})
    device = page._filter_widgets["device"]
    assert device.itemText(0) == "Every Kodi device" and device.itemData(0) == ""
    assert page.filter_value("device") == "Attic"
    page.setParent(None)  # the window goes first and must not take the page along


# -- the Overview -------------------------------------------------------------------------------


def test_overview_separates_a_failed_check_from_an_accepted_refresh() -> None:
    class Offline(_Service):
        def test_stored_credential(self, name: str) -> Any:
            raise OSError

    when = datetime(2026, 2, 1, 11, 23, tzinfo=UTC)
    tool = MediaServersHome(lambda _: (MediaServerHealth("Jellyfin", "accepted", when),))
    check = tool.audit(Offline(), lambda *_: None, lambda: False)
    row = check.rows[0]
    assert "Check failed" in row.cells[1] and "Accepted" in row.cells[2]
    assert "11:23" in row.tooltip and row.tooltip.count("UTC") == 2
    assert "unreachable" not in tool.unread and tool.unsolved
    assert tool.found_text(0) != words.SERVERS_NOTHING()


def test_the_overview_lists_every_server_and_what_waits(qtbot: Any) -> None:
    service = _Service()
    servers = _health("Jellyfin", "Navidrome", "Kodi", "Lidarr")
    servers = (
        *servers,
        MediaServerHealth("JRiver", "not_answering", None, 0, ""),
    )
    page, _specs = open_page(qtbot, service, MediaServersHome(lambda _service: servers))
    audit(qtbot, page, 5)
    assert headers(page)[1:] == [
        "Server",
        "Last answer",
        "Refresh or waiting changes",
        "What you can do",
    ]
    rows = {cell(page, at, 1): [cell(page, at, n) for n in (2, 3, 4)] for at in range(5)}
    assert rows["Kodi"][0].startswith("Answered") and rows["Kodi"][1] == "3 changes"
    assert rows["Kodi"][2] == "Send waiting changes in Settings"
    assert rows["Jellyfin"][1:] == ["Told after each write", "Refresh after writes"]
    assert rows["Navidrome"][1] == "Nothing"
    # Lidarr's line is about its tag settings, never about another server.
    assert rows["Lidarr"][0].startswith(words.TOOL_RECEIPT_CLEAR())
    assert rows["JRiver"][0].startswith(words.TOOL_RECEIPT_UNAVAILABLE())
    assert "3 changes wait" in page.headline_label.text()
    assert "JRiver" in page.note_label.text()
    # Only read-only checks.
    assert service.calls == [] and not page.apply_button.isVisibleTo(page)


def test_the_overview_says_how_to_set_up_the_first_server(qtbot: Any) -> None:
    page, _specs = open_page(qtbot, _Service(), MediaServersHome(lambda _service: ()))
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.headline_label.text() == "No other media server is set up"
    assert "Set up servers" in page.note_label.text()
    assert page.full_tool_button.text() == "Set up servers"


def test_the_overview_reads_the_saved_settings_and_answers(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = UserSettingsRepository(session)
        repository.save(
            repository.load().model_copy(
                update={
                    "media_server_kodi": (
                        KodiConnection(enabled=True, name="Den", url="http://den.test:8080"),
                    )
                }
            )
        )
        session.commit()

    class Local:
        session_factory = staticmethod(factory)
        paths = type("Paths", (), {"data_dir": tmp_path})

    (server,) = _saved_health(Local())
    assert server.label == "Kodi" and server.checked_at is None


def _tick_all(page: ToolRunPage) -> None:
    button = page.findChild(QPushButton, "toolPageAllButton")
    assert button is not None and button.isVisibleTo(page)
    button.click()


# -- Refresh after writes -----------------------------------------------------------------------


def _choose(page: ToolRunPage, **values: str) -> None:
    page.set_filter_values(values)


def test_refresh_names_the_same_recipients_in_every_step() -> None:
    def named(arguments: dict[str, Any]) -> dict[str, Any]:
        plan = _refresh_preview(arguments)
        target = {
            **plan["targets"]["JRiver"],
            "request_count": 0,
            "exact_preview": "media_servers.waiting.preview",
        }
        plan["targets"].update({"Den": target, "JRiver": target})
        plan["items"][0]["mapped_servers"].append("Den")
        return plan

    service = _Service(
        **{
            "media_servers.refresh.preview": named,
            "media_servers.refresh": {
                "receipt_count": 1,
                "servers": {
                    "jellyfin": {"status": "accepted"},
                    "jriver": {"status": "waiting"},
                    "kodi": {"status": "waiting"},
                },
            },
        }
    )
    tool = MediaServersTool()
    events: list[str] = []
    check = tool.audit(service, lambda *_: None, lambda: False)
    plan = tool.preview(service, check.rows[:1])
    assert plan.spec and "files" not in plan.spec.eyebrow.lower()
    assert "Jellyfin, Den" not in plan.spec.summary
    assert any("Den" in line and "Waits" in line for line in plan.spec.steps)
    done = tool.apply(service, plan, lambda _n, _total, text: events.append(text))
    assert all(name in events[0] and name in done.message for name in ("Jellyfin", "JRiver", "Den"))
    assert "Den" in dict(done.context.updated(check.rows[0]).payload["answers"])
    assert "No answer" not in dict(done.context.updated(check.rows[0]).payload["answers"])["Den"]


def test_refresh_without_verified_changes_is_not_an_unreadable_write() -> None:
    result = _refresh_preview({"operation_ids": RECEIPTS[:1]})
    tool = MediaServersTool()
    check = tool.audit(
        _Service(**{"media_servers.refresh.preview": result}), lambda *_: None, lambda: False
    )
    assert "without verified changes" in check.read_note
    assert tool.unread == {"unverified": 1}


def test_refresh_steps_count_receipts_read_and_explain_exclusions(qtbot: Any) -> None:
    result = _refresh_preview({"operation_ids": RECEIPTS[:1]})
    service = _Service(**{"media_servers.refresh.preview": result})
    page, _ = _open(qtbot, service, REFRESH)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.steps.fact(PAGE_CHECK) == "2 read"
    assert page.steps.fact(PAGE_REVIEW) == "1 found · Left out 1 receipt without verified changes."


def test_only_a_complete_recent_write_check_covers_the_whole_refresh() -> None:
    tool = MediaServersTool()
    tool.audit(_Service(), lambda *_: None, lambda: False)
    assert tool.whole_scope({"scope": "recent"})
    assert not tool.whole_scope({"scope": "folder"})
    assert not tool.whole_scope({"scope": "one"})
    limited = _Service(**{"history.activity": {**_activity({}), "truncated": True}})
    tool.audit(limited, lambda *_: None, lambda: False)
    assert not tool.whole_scope({"scope": "recent"})


def test_a_refresh_names_the_servers_and_asks_once(qtbot: Any) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, REFRESH)
    assert page.filter_value("scope") == "recent"
    _choose(page, scope="recent")
    audit(qtbot, page, 2)
    assert _chips(page) == {"can": 1, "cannot": 1}
    heading = "1 write can be sent \u00b7 1 outside the shared folders"
    assert page.headline_label.text() == heading
    row = row_of(page, RECEIPTS[0])
    assert cell(page, row, 1).startswith("Edited tags · ")
    assert [cell(page, row, at) for at in (2, 3)] == ["4", "Jellyfin, JRiver"]
    why = page.adapter.why(page.rows[0])  # type: ignore[union-attr]
    assert why.text == "3 of the 4 changed files are in folders your servers share."
    assert dict(why.facts)["Jellyfin"].startswith("Accepted")
    assert dict(why.facts)["JRiver"] == "No answer saved yet"
    assert why.technical == (("Receipt ID", RECEIPTS[0]),)

    assert not page.checked_rows()  # a request can't be taken back: the person ticks it
    page.set_checked([RECEIPTS[0]])
    assert page.apply_button.text() == "Refresh servers after 1 write"
    apply(qtbot, page)
    assert len(specs) == 1 and "Jellyfin" in specs[0].scope
    assert service.called("media_servers.refresh") == [{"operation_ids": [RECEIPTS[0]]}]
    assert "Asked your servers to refresh after 1 write." in _message(page)
    # JRiver's changes were not sent: they wait for their exact preview.
    assert "Changes for JRiver wait for their own preview" in _message(page)
    assert not page.undo_button.isVisibleTo(page)


def test_a_server_that_did_not_take_the_request_is_a_problem(qtbot: Any) -> None:
    service = _Service(
        **{
            "media_servers.refresh": {
                "servers": {"jellyfin": {"status": "unavailable"}},
                "receipt_count": 1,
            }
        }
    )
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 2)
    apply(qtbot, page, [RECEIPTS[0]])
    assert f"Jellyfin: {words.TOOL_RECEIPT_UNAVAILABLE()}." in _message(page)
    assert page._view.shell.outcome.property("outcome") == "danger"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("scope", "value", "words_shown"),
    [
        ("one", "not a receipt", "Enter the exact receipt ID from Activity."),
        ("folder", "", "Choose the folder first."),
    ],
)
def test_a_refresh_says_what_its_scope_still_needs(
    qtbot: Any, scope: str, value: str, words_shown: str
) -> None:
    service = _Service()
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope=scope, scope_value=value)
    page.audit_button.click()
    idle(qtbot, page, lambda: words_shown in _message(page))
    assert not service.called("media_servers.refresh.preview")


@pytest.mark.parametrize(
    ("answers", "heading", "note"),
    [
        (
            {"history.activity": {"entries": []}},
            words.SERVERS_NO_WRITES,
            words.SERVERS_NO_WRITES_NOTE,
        ),
        (
            {"media_servers.refresh.preview": {"status": "disabled"}},
            words.SERVERS_NONE,
            words.SERVERS_NONE_NOTE,
        ),
    ],
)
def test_a_refresh_with_nothing_to_look_at_says_why(
    qtbot: Any, answers: dict[str, Any], heading: Any, note: Any
) -> None:
    service = _Service(**answers)
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 0)
    assert page.headline_label.text() == heading()
    assert note() in page.note_label.text()
    assert not page.apply_button.isEnabled()

    # A later check that does find a write has its own heading again.
    service.answers.clear()
    audit(qtbot, page, 2)
    assert page.headline_label.text().startswith("1 write can be sent \u00b7 ")


def test_a_write_that_changed_since_the_check_is_left_out(qtbot: Any) -> None:
    """Only what the list showed is sent: a write that now goes to one more server is not."""

    more = "3" * 32
    names = ("Edited tags", "Renamed songs", "Moved an album")
    now = datetime.now(UTC).isoformat()
    service = _Service(
        **{
            "history.activity": {
                "entries": [
                    {"at": now, "operation_ids": [key], "title": title, "writes_files": True}
                    for key, title in zip((*RECEIPTS, more), names, strict=True)
                ]
            }
        }
    )
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 3)
    _tick_all(page)
    assert {row.key for row in page.checked_rows()} == {RECEIPTS[0], more}

    def changed(arguments: dict[str, Any]) -> dict[str, Any]:
        document = _refresh_preview(arguments)
        for item in document["items"]:
            if item["operation_id"] == more:
                item["mapped_servers"] = ["Jellyfin", "JRiver", "Emby"]
        return document

    service.answers["media_servers.refresh.preview"] = changed
    apply(qtbot, page)
    assert service.called("media_servers.refresh") == [{"operation_ids": [RECEIPTS[0]]}]
    assert words.SERVERS_LEFT(n=1) in _message(page)

    # With nothing left as it was shown, nothing is sent and the page says why.
    apply(qtbot, page, [more])
    assert len(service.called("media_servers.refresh")) == 1
    assert words.SERVERS_LEFT(n=1) in _message(page)


# -- Kodi: Clean library ------------------------------------------------------------------------


def _clean_page(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = _open(qtbot, service, KODI_CLEAN, **more)
    _choose(page, device="Den")
    return page, specs


def test_clean_is_red_and_says_in_view_that_it_has_no_undo(qtbot: Any) -> None:
    service = _Service()
    page, specs = _clean_page(qtbot, service)
    # Before anything is checked: the warning, the chip and the red button.
    warning = _tabs(page).warning
    assert warning is not None and warning.isVisibleTo(page)
    assert "has no Undo" in warning.text() and "every song whose file it can't" in warning.text()
    assert warning.property("tone") == "danger"

    def chips() -> set[str]:
        labels = page.findChildren(QLabel, "toolPageTouch")
        return {label.text() for label in labels if label.isVisibleTo(page)}

    qtbot.waitUntil(lambda: chips() == {"Changes Kodi", words.TOOL_PAGE_NO_UNDO()})
    assert page.apply_button.property("kind") == "remove"

    audit(qtbot, page, 41)
    assert page.headline_label.text() == "41 songs whose files are gone"
    # The check asked for every song: the confirmation has to name each one.
    assert service.called("media_servers.kodi.clean.preview") == [
        {"device": "Den", "every_song": True}
    ]
    hooks = service.controls["media_servers.kodi.clean.preview"].hooks("items")
    assert {"progress", "is_cancelled"} == hooks.keys()
    # Nothing is ticked for the person, and the page says so.
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    assert words.KODI_CLEAN_HOW() in page.note_label.text()
    assert [cell(page, 0, at) for at in (1, 2, 3)] == [
        "02 Shoreline.mp3",
        "Music/Paper Moons",
        "12 plays · 4 stars",
    ]
    # The start of the path is the same in every row: it is on hover.
    whole = page.table.item(0, 2).toolTip()
    assert "smb://nas/Music/Paper Moons/02 Shoreline.mp3" in whole
    assert cell(page, 1, 3) == "No rating or plays"
    _tick_all(page)
    assert page.apply_button.text() == "Remove 41 songs from Kodi…"
    apply(qtbot, page)
    (spec,) = specs
    assert spec.kind == "remove" and spec.no_undo and spec.scope == "Den"
    assert spec.title == "Remove 41 songs from Kodi"
    assert "songs beyond these if their files are gone by then" in spec.summary
    assert "can't put removed songs back" in spec.reversibility
    # The question names every song, and nothing says that there are more elsewhere.
    assert [row.track for row in spec.rows] == [row.cells[0] for row in page.rows]
    assert len(spec.rows) == 41 and spec.problems == ()
    assert (spec.rows[0].field, spec.rows[0].before) == ("Plays and rating", "12 plays · 4 stars")
    assert service.jobs == [("media_servers.kodi.clean", {"confirmation_id": CONFIRMATION})]
    assert "Clean started" in _message(page)
    assert not page.undo_button.isVisibleTo(page)

    # The same list is never sent twice: Clean is running. Nobody knows yet what became of the
    # songs, so none keeps its tick.
    assert page.checked_rows() == []
    _sent_already(page)
    assert len(specs) == len(service.jobs) == 1
    audit(qtbot, page, 41)
    apply(qtbot, page, [row.key for row in page.rows])
    assert len(specs) == len(service.jobs) == 2
    # Dispatch is only the start of the job. The server has not answered yet.
    assert page.current_step() == PAGE_APPLY

    # The red button of the confirmation needs its tick.
    panel = WriteConfirmationPanel(spec)
    qtbot.addWidget(panel)
    panel.show()
    shown = " ".join(
        label.text() for label in panel.findChildren(QLabel) if label.isVisibleTo(panel)
    )
    assert "There is no Undo" in shown
    assert not panel.confirm_button.isEnabled()
    (tick,) = [
        box
        for box in panel.findChildren(QCheckBox)
        if box.text() == "I understand that Kodi's Clean has no Undo"
    ]
    tick.click()
    assert panel.confirm_button.isEnabled()


def test_clean_takes_every_song_or_none(qtbot: Any) -> None:
    service = _Service()
    page, specs = _clean_page(qtbot, service)
    audit(qtbot, page, 41)
    page.set_checked(["7"])
    assert not page.apply_button.isEnabled()
    page.apply_checked()
    idle(qtbot, page, lambda: "can't leave a song out" in _message(page))
    assert specs == [] and service.jobs == []


def test_clean_that_was_declined_sends_nothing(qtbot: Any) -> None:
    service = _Service()
    page, specs = _clean_page(qtbot, service, confirm=lambda _spec: False)
    audit(qtbot, page, 41)
    apply(qtbot, page, [row.key for row in page.rows])
    assert len(specs) == 1 and service.jobs == [] and len(page.checked_rows()) == 41


def test_clean_never_shows_a_part_of_its_songs(qtbot: Any) -> None:
    """A service that holds some back gives no list at all: nobody could confirm the rest."""

    part = {**_clean({"device": "Den"}), "count": 60, "more": 19}
    page, _specs = _clean_page(qtbot, _Service(**{"media_servers.kodi.clean.preview": part}))
    page.audit_button.click()
    idle(qtbot, page, lambda: words.SERVERS_CHECK_AGAIN() in _message(page))
    assert page.rows == () and not page.apply_button.isEnabled()


@pytest.mark.parametrize(
    ("task", "answer"),
    [
        (KODI_CLEAN, {"media_servers.kodi.clean.preview": {"status": "stopped"}}),
        (JRIVER_PLACES, {"media_servers.jriver.playlists.repair.preview": {"cancelled": True}}),
    ],
)
def test_a_check_that_was_stopped_never_says_that_all_is_well(
    qtbot: Any, task: str, answer: dict[str, Any]
) -> None:
    page, _specs = _open(qtbot, _Service(**answer), task)
    _choose(page, **_SCOPE[task])
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    shown = {label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page)}
    assert {words.TOOL_RUN_NONE_YET(), words.TOOL_PAGE_FACT_UNFINISHED()} <= shown
    assert not {words.KODI_GONE_NONE(), words.JRIVER_NONE()} & shown


def test_clean_holds_the_whole_library_and_shows_new_names(qtbot: Any) -> None:
    for warning in (words.KODI_FOLDERS_GONE(n=1), words.KODI_FOLDERS_SMALL(n=2, songs="3")):
        assert "deleted" not in warning and "on disk" not in warning
    result = {
        "status": "refused",
        "listed": 20,
        "gone_count": 5,
        "renamed": [{"file": "Album/One Song.mp3", "candidates": ["Album/One - Song.mp3"]}],
    }
    page, _ = _clean_page(qtbot, _Service(**{"media_servers.kodi.clean.preview": result}))
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert "scan" in page.note_label.text() and "5" in page.note_label.text()
    assert len(page.rows) == 1 and not page.rows[0].selectable
    assert "One Song.mp3" in page.rows[0].tooltip and "One - Song.mp3" in page.rows[0].tooltip
    assert not page.apply_button.isEnabled()


def test_clean_says_why_it_is_refused(qtbot: Any) -> None:
    reason = "This computer can't reach M:/Music now."
    service = _Service(
        **{"media_servers.kodi.clean.preview": {"status": "refused", "reasons": [reason]}}
    )
    page, _specs = _clean_page(qtbot, service)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.headline_label.text() == "Clean can't run now"
    assert reason in page.note_label.text() and not page.apply_button.isEnabled()


@pytest.mark.parametrize(
    ("task", "operation"),
    [
        (KODI_CLEAN, "media_servers.kodi.clean.preview"),
        (KODI_PICTURES, "media_servers.kodi.covers.preview"),
    ],
)
def test_a_kodi_that_does_not_answer_fails_the_check(qtbot: Any, task: str, operation: str) -> None:
    silent = {"status": "not_answering", "message": "The connection timed out."}
    page, _specs = _open(qtbot, _Service(**{operation: silent}), task)
    _choose(page, device="Den", **({"folder": FOLDER} if task == KODI_PICTURES else {}))
    page.audit_button.click()
    idle(qtbot, page, lambda: "The connection timed out." in _message(page))
    assert "Check that Kodi is running" in _message(page) and page.rows == ()
    assert page._view.shell.outcome.property("outcome") == "danger"  # type: ignore[union-attr]


@pytest.mark.parametrize("task", [KODI_CLEAN, KODI_COVERS, KODI_PLAYLISTS])
def test_a_kodi_task_needs_its_device(qtbot: Any, task: str) -> None:
    service = _Service()
    page, _specs = _open(qtbot, service, task)
    page.audit_button.click()
    idle(qtbot, page, lambda: "Name the Kodi device first" in _message(page))
    assert service.calls == []


# -- Kodi: Cached pictures ----------------------------------------------------------------------


def test_cached_pictures_refresh_for_every_device(qtbot: Any) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, KODI_PICTURES)
    _choose(page, folder=FOLDER)
    audit(qtbot, page, 2)
    assert service.called("media_servers.kodi.covers.preview") == [{"folder": FOLDER}]
    assert [cell(page, 0, at) for at in (1, 2, 3)] == [
        "folder.jpg",
        "Den",
        "Kodi forgets 2 pictures",
    ]
    assert page.apply_button.property("kind") == "write"
    assert not page.checked_rows()  # it has no Undo, so the person ticks it
    # A part of the files can't be sent, so the page says so instead of dropping them all.
    page.set_checked([page.rows[0].key])
    assert not page.apply_button.isEnabled()
    page.apply_checked()
    idle(qtbot, page, lambda: "takes every file of the check" in _message(page))
    assert service.jobs == []
    apply(qtbot, page, [row.key for row in page.rows])
    assert len(specs) == 1  # what it asks: test_v099h_walk
    assert service.jobs == [
        ("media_servers.kodi.covers.refresh", {"confirmation_id": CONFIRMATION})
    ]
    assert "Activity shows its progress" in _message(page)
    _sent_already(page)
    assert len(service.jobs) == 1
    audit(qtbot, page, 2)
    apply(qtbot, page, [row.key for row in page.rows])
    assert len(service.jobs) == 2


# -- Kodi: Album covers -------------------------------------------------------------------------


def test_new_covers_are_ticked_and_a_replacement_waits_for_its_own_choice(qtbot: Any) -> None:
    service = _Service()
    page, _specs = _open(qtbot, service, KODI_COVERS)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    assert _chips(page) == {"new": 2, "replace": 2, "unchanged": 1, "held": 1}
    assert [row.cells[0] for row in page.checked_rows()] == ["Paper Moons", "Lantern Row"]
    assert page.apply_button.text() == "Save 2 covers…"
    whys = {row.cells[0]: page.adapter.why(row) for row in page.rows}  # type: ignore[union-attr]
    assert whys["Paper Moons"].path == "M:/Music/Paper Moons/folder.jpg"
    assert dict(whys["Paper Moons"].facts)["Stays as it is"] == "back.jpg"
    assert "both" in whys["Harbor Lights"].text
    # The service's own reason says why a cover can't be saved.
    assert whys["Cinder"].text == "Two songs of this folder have different covers."
    page._view.chips["show"].set_value("replace")  # type: ignore[union-attr]
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    page.set_checked([row.key for row in page.rows if row.cells[0] in {"Harbor Lights", "Ember"}])
    page.apply_button.click()
    idle(qtbot, page)
    assert words.TOOL_KODI_SINGLE() in _message(page)


def test_the_new_covers_of_one_save_are_confirmed_together(qtbot: Any) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, KODI_COVERS, confirm=lambda _spec: False)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    apply(qtbot, page)
    (spec,) = specs
    assert [row.track for row in spec.rows] == ["Paper Moons", "Lantern Row"]
    assert service.called("media_servers.kodi.album_covers.group.preview") == [
        {"device": "Den", "paths": [COVERS[0]["path"], COVERS[1]["path"]]}
    ]
    assert not service.called("media_servers.kodi.album_covers.group.execute")


@pytest.mark.parametrize(
    "refused",
    [None, ValueError("Not this one."), DesktopServerRefused("Not this one.", status=400)],
)
def test_a_cover_that_changed_since_the_check_is_left_out(
    qtbot: Any, refused: Exception | None
) -> None:
    """The plan finds another picture for an album (or refuses the whole selection, because one
    folder can't be saved any more): that album is left out by name and the others are saved."""

    newer = [{**COVERS[0], "size_bytes": 9_000}, *COVERS[1:]]
    if refused:
        newer[0] = _cover("Paper Moons", "held", "The folder has a cover now.")
    asked: list[list[str]] = []

    def plan(arguments: dict[str, Any]) -> dict[str, Any]:
        asked.append(arguments["paths"])
        if refused and COVERS[0]["path"] in arguments["paths"]:
            raise refused
        document = _new_cover(arguments)
        by_path = {item["path"]: item for item in newer}
        for item in document["items"]:
            item.update(by_path[item["path"]])
        return document

    service = _Service(**{"media_servers.kodi.album_covers.group.preview": plan})
    page, specs = _open(qtbot, service, KODI_COVERS, confirm=lambda _spec: False)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    service.answers["covers.check"] = newer
    apply(qtbot, page)
    (spec,) = specs
    assert [row.track for row in spec.rows] == ["Lantern Row"]
    assert spec.problems == (words.KODI_COVERS_LEFT_OUT(n=1, names="Paper Moons"),)
    assert asked == [[COVERS[0]["path"], COVERS[1]["path"]], [COVERS[1]["path"]]]


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (DesktopServerDisconnected("The server did not answer."), "The server did not answer."),
        (ValueError("The recovery folder is full."), "The recovery folder is full."),
        ({"cancelled": True}, words.SERVERS_CANCELLED.text),
    ],
)
def test_covers_that_did_not_change_are_never_called_changed(
    qtbot: Any, answer: Any, says: str
) -> None:
    def plan(_arguments: dict[str, Any]) -> Any:
        if isinstance(answer, Exception):
            raise answer
        return answer

    service = _Service(**{"media_servers.kodi.album_covers.group.preview": plan})
    page, specs = _open(qtbot, service, KODI_COVERS)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    page.apply_button.click()
    idle(qtbot, page, lambda: says in _message(page))
    assert specs == [] and "changed since" not in _message(page)
    if isinstance(answer, DesktopServerDisconnected):
        assert len(service.called("covers.check")) == 1  # it isn't looked up again


def test_only_the_saved_covers_leave_the_list_and_undo_brings_them_back(qtbot: Any) -> None:
    """After a save the folders are not all checked again: the page knows which rows are done."""

    def save(arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "group_id": arguments["confirmation_id"],
            "status": "stopped",
            "done_count": 1,
            "total": 2,
            "operation_ids": ["1" * 32],
            "problems": ["Stopped at your request."],
        }

    def review(arguments: dict[str, Any]) -> dict[str, Any]:
        item = {"operation_id": "1" * 32, "target": COVERS[0]["target"], "album": "Paper Moons"}
        return {
            "group_id": arguments["group_id"],
            "status": "ready",
            "confirmation_id": "2" * 32,
            "items": [item],
            "skipped": [],
            "count": 1,
            "total": 1,
        }

    def undo(_arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "group_id": "f" * 32,
            "status": "undone",
            "done_count": 1,
            "total": 1,
            "operation_ids": ["1" * 32],
            "problems": [],
        }

    group = "media_servers.kodi.album_covers.group."
    service = _Service(
        **{
            group + "execute": save,
            group + "undo.preview": review,
            group + "undo.execute": undo,
        }
    )
    page, specs = _open(qtbot, service, KODI_COVERS)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    page._view.chips["show"].set_value("")  # type: ignore[union-attr]
    everything = [row.cells[0] for row in page.rows]
    apply(qtbot, page)
    assert specs[0].item_heading == "Album"
    # The other picture in the folder stays, so it's never under "Now", which is struck through.
    assert specs[0].rows[0].before == "No folder.jpg"
    assert (specs[0].rows[0].after or "").endswith(" · Keep back.jpg")
    # One is saved and gone. The other isn't known, so it waits for the next check.
    assert [row.cells[0] for row in page.rows] == [n for n in everything if n != "Paper Moons"]
    (waits,) = [row for row in page.rows if row.cells[0] == "Lantern Row"]
    assert not waits.selectable and waits.left_out == words.TOOL_PAGE_UNSURE()
    assert len(service.called("covers.check")) == 1

    page.undo_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 6)
    assert [row.cells[0] for row in page.rows] == everything
    assert len(service.called("covers.check")) == 1


def test_covers_that_all_changed_ask_nothing(qtbot: Any) -> None:
    def plan(arguments: dict[str, Any]) -> dict[str, Any]:
        document = _new_cover(arguments)
        for item in document["items"]:
            item["size_bytes"] = 9_000
        return document

    service = _Service(**{"media_servers.kodi.album_covers.group.preview": plan})
    page, specs = _open(qtbot, service, KODI_COVERS)
    _choose(page, device="Den")
    audit(qtbot, page, 6)
    apply(qtbot, page)
    assert specs == [] and words.KODI_COVERS_ALL_CHANGED() in _message(page)


# -- Kodi: Playlists ----------------------------------------------------------------------------


def test_a_playlist_repair_takes_every_entry_and_can_be_undone(qtbot: Any) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, KODI_PLAYLISTS)
    _choose(page, device="Den")
    audit(qtbot, page, 3)
    assert _chips(page) == {"repair": 2, "left": 1}
    assert [cell(page, 0, at) for at in (1, 2)] == ["Evening.m3u", "4"]
    assert cell(page, 0, 3) == "Old/01.mp3 → New/01.mp3"
    whole = page.table.item(0, 3).toolTip()
    assert "smb://nas/Old/01.mp3 → smb://nas/New/01.mp3" in whole
    line = page.adapter.why(page.rows[0]).changes[0][1]  # type: ignore[union-attr]
    assert line.after == "smb://nas/New/01.mp3"  # the detail pane has room for all of it
    why = page.adapter.why(page.rows[2])  # type: ignore[union-attr]
    assert why.text == "Two songs have this name."
    page.set_checked([page.rows[0].key])
    assert not page.apply_button.isEnabled()
    page.apply_checked()
    idle(qtbot, page, lambda: words.KODI_ENTRIES_ALL() in _message(page))
    assert specs == []
    page.set_checked([page.rows[0].key, page.rows[1].key])
    assert page.apply_button.text() == "Repair 2 entries…"
    apply(qtbot, page)
    assert service.called("media_servers.kodi.playlists.repair.execute") == [
        {"device": "Den", "confirmation_id": CONFIRMATION}
    ]
    assert len(specs) == 1 and page.undo_button.isVisibleTo(page)
    assert specs[0].item_heading == "Playlist"
    assert page.undo_button.text() == "Undo the repair…"
    # Both entries are done. The write named one playlist, and the page knows its entries.
    assert [row.selectable for row in page.rows] == [False]
    assert len(service.called("media_servers.kodi.playlists.repair.preview")) == 1

    # Undo brings them back. They need a new check first: their confirmation was used.
    page.undo_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    page.set_checked([page.rows[0].key, page.rows[1].key])
    _sent_already(page)
    assert len(service.called("media_servers.kodi.playlists.repair.execute")) == 1
    audit(qtbot, page, 3)
    apply(qtbot, page, [page.rows[0].key, page.rows[1].key])
    assert len(service.called("media_servers.kodi.playlists.repair.execute")) == 2


def test_a_playlist_folder_that_is_away_is_no_empty_result(qtbot: Any) -> None:
    reason = "Den's playlist files weren't checked: the folder isn't reachable."
    away = {
        "device": "Den",
        "playlists": [],
        "playlist_problems": [{"path": "K:/playlists/music", "reason": reason, "kind": "folder"}],
    }
    page, _specs = _open(
        qtbot, _Service(**{"media_servers.kodi.playlists.repair.preview": away}), KODI_PLAYLISTS
    )
    _choose(page, device="Den")
    page.audit_button.click()
    idle(qtbot, page, lambda: reason in _message(page))
    assert page._view.shell.outcome.property("outcome") == "danger"  # type: ignore[union-attr]
    assert page.rows == () and page.headline_label.text() != words.KODI_ENTRIES_NONE()


# -- JRiver -------------------------------------------------------------------------------------


def test_jriver_lists_what_moves_what_goes_and_what_stays(qtbot: Any) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, JRIVER_PLACES)
    audit(qtbot, page, 5)
    assert _chips(page) == {"": 5, "replace": 2, "remove_stale": 1, "stuck": 2}
    heading = "3 places can be repaired \u00b7 2 can't be put right here"
    assert page.headline_label.text() == heading
    note = page.note_label.text()
    assert "Smartlists are never changed: Top rated." in note and "Everything" in note
    whys = [page.adapter.why(row).text for row in page.rows]  # type: ignore[union-attr]
    assert "takes the same place" in whys[0] and "The place goes" in whys[2]
    assert "doesn't list the copy you kept" in whys[3] and "knows no kept copy" in whys[4]
    assert page.apply_button.text() == "Repair 3 places…"
    # Activity has a row for this repair, with its Undo, and the page says so.
    shown = {label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page)}
    assert words.TOOL_PAGE_FACT_UNDO() in shown
    assert words.TOOL_PAGE_FACT_UNDO_HERE() not in shown
    assert page.apply_button.property("kind") == "write"

    page._view.chips["show"].set_value("replace")  # type: ignore[union-attr]
    page.set_checked([page.rows[0].key, page.rows[1].key])
    assert not page.apply_button.isEnabled()
    page.apply_checked()
    idle(qtbot, page, lambda: "takes every place of the check" in _message(page))
    assert specs == [] and service.jobs == []
    page._view.chips["show"].set_value("")  # type: ignore[union-attr]
    apply(qtbot, page, [row.key for row in page.rows[:3]])
    assert specs[0].title == "Repair 3 playlist places"
    # The place of a copy the playlist holds already goes: no copy is named after it.
    # Both copies often have the same file name: the folder tells them apart (0.9.10).
    after = [change.after for change in specs[0].rows]
    assert after == ["Music/02.flac", "Music/03.flac", "removed"]
    places = [row.payload for row in page.rows[:2]]
    for at, place in enumerate(places):
        assert page.table.item(at, 3).toolTip() == f"{place.removed} → {place.kept}"
    ((operation, arguments),) = service.jobs
    assert operation == "media_servers.jriver.playlists.repair.execute"
    assert arguments == {"confirmation_id": CONFIRMATION[:32], "all_removals": False}
    assert "The repair started" in _message(page)
    assert specs[0].problems == ()
    _sent_already(page)
    assert len(service.jobs) == 1
    # Cancelled in Activity, it can be sent again after a new check: the same list has the
    # same confirmation.
    audit(qtbot, page, 5)
    apply(qtbot, page, [row.key for row in page.rows[:3]])
    assert len(service.jobs) == 2 and service.jobs[0] == service.jobs[1]


def test_a_long_jriver_repair_says_how_many_places_its_list_leaves_out(qtbot: Any) -> None:
    long = _places({})
    long["counts"]["replace"] = 9_000
    page, specs = _open(
        qtbot,
        _Service(**{"media_servers.jriver.playlists.repair.preview": long}),
        JRIVER_PLACES,
        confirm=lambda _spec: False,
    )
    audit(qtbot, page, 5)
    apply(qtbot, page)
    assert specs[0].problems == (words.JRIVER_FIRST(limit=3, n=9_001),)
    assert len(specs[0].rows) == 3


def test_the_server_follows_a_long_request_as_a_run() -> None:
    """Refreshes, repairs, their Undo and the longer checks can outlast one request's time limit."""

    class Server:
        def __init__(self) -> None:
            self.runs: list[str] = []

        def run_operation(self, operation: str, _arguments: Any, **_options: Any) -> Any:
            progress = _options["progress"]
            progress(0, 0, "")
            self.runs.append(operation)
            return {"receipt_count": 1}

    server = Server()
    service = ToolServerService(None, server)  # type: ignore[arg-type]
    long = [
        "media_servers.refresh",
        "media_servers.kodi.playlists.repair.execute",
        "library.playlists.catch_up.undo",
        "media_servers.jriver.playlists.repair.undo",
        "media_servers.kodi.clean.preview",
        "media_servers.kodi.covers.preview",
        "media_servers.kodi.playlists.repair.preview",
        "media_servers.jriver.playlists.repair.preview",
    ]
    for operation in long:
        assert service.invoke(operation, {}) == {"receipt_count": 1}
        assert run_kind(operation) is not UNKNOWN_RUN
    assert server.runs == long


def test_a_refresh_without_a_server_any_more_says_so(qtbot: Any) -> None:
    service = _Service()
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 2)
    page.set_checked([RECEIPTS[0]])
    service.answers["media_servers.refresh.preview"] = {"status": "disabled", "items": []}
    page.apply_button.click()
    idle(qtbot, page, lambda: words.SERVERS_NONE() in _message(page))
    assert "changed since" not in _message(page)
    assert not service.called("media_servers.refresh")


def test_a_refresh_cancelled_in_activity_sent_nothing(qtbot: Any) -> None:
    service = _Service(**{"media_servers.refresh": {"cancelled": True}})
    page, _specs = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 2)
    apply(qtbot, page, [RECEIPTS[0]])
    assert words.SERVERS_CANCELLED() in _message(page)


# -- every task ---------------------------------------------------------------------------------

_SCOPE = {
    REFRESH: {"scope": "recent"},
    KODI_COVERS: {"device": "Den"},
    KODI_PLAYLISTS: {"device": "Den"},
    KODI_PICTURES: {"device": "Den", "folder": FOLDER},
    KODI_CLEAN: {"device": "Den"},
    JRIVER_PLACES: {},
}


@pytest.mark.parametrize("task", list(_SCOPE))
def test_a_window_that_only_reads_checks_and_changes_nothing(qtbot: Any, task: str) -> None:
    """Clean and Cached pictures keep their list for the change, so they ask at the check
    (test_v099h_server_fixes)."""

    service = _Service()
    asked: list[str] = []

    def blocked(action: str, _retry: Any) -> str:
        asked.append(action)
        return "Another window writes to the library."

    page, specs = _open(qtbot, service, task)
    page._page_write_blocker = blocked
    ServerPlaces.of(page).show(OVERVIEW)
    ServerPlaces.of(page).show(task)
    _choose(page, **_SCOPE[task])
    if task in {KODI_CLEAN, KODI_PICTURES}:
        page._page_write_blocker = None
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    page._page_write_blocker = blocked
    asked.clear()
    page.set_checked([row.key for row in page.rows if row.selectable and not row.needs_choice])
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(asked))
    changing = {"media_servers.refresh", "media_servers.kodi.playlists.repair.execute"}
    assert specs == [] and service.jobs == [] and not changing & {name for name, _ in service.calls}


@pytest.mark.parametrize("task", list(ADAPTER_OF))
def test_every_text_of_a_task_can_be_translated(qtbot: Any, task: str) -> None:
    with using_catalog(load_catalog("pseudo")):
        page, _specs = _open(qtbot, _Service(), task)
        adapter = page.adapter
        assert not [text for text in _texts(adapter) if adapter_text(adapter, text) == text]
        shown = {
            text
            for widget in page.findChildren(QWidget)
            for text in (str(widget.property("text") or ""), widget.toolTip())
            if text and widget.isVisibleTo(page)
        }
    english = {
        text.text
        for name, text in vars(words).items()
        if name.startswith(("SERVERS_", "KODI_", "JRIVER_")) and hasattr(text, "text")
    }
    assert shown and not shown & english


@pytest.fixture
def large_text(qtbot: Any) -> Iterator[None]:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    register_bundled_fonts()
    app.setStyleSheet(stylesheet_for_theme("midnight", "large"))
    yield
    app.setStyleSheet("")


@pytest.mark.parametrize("language", ["en", "pseudo"])
@pytest.mark.parametrize("room", [SMALLEST, SCALED])
def test_every_task_fits_the_smallest_window_with_large_text(
    qtbot: Any, large_text: None, room: tuple[int, int], language: str
) -> None:
    with using_catalog(Catalog(language)):
        page, _specs = open_page(qtbot, _Service(), MediaServersHome(lambda _service: ()))
        page.resize(*room)
        wide = []
        for task in ADAPTER_OF:
            page.set_filter_values({"task": task})
            if task in _SCOPE:
                _choose(page, **_SCOPE[task])
                page.audit_button.click()
                idle(qtbot, page, lambda: bool(page.rows))
            qtbot.wait(40)
            shell = page._view.shell  # type: ignore[union-attr]
            needed = shell.page_scroll.widget().minimumSizeHint().width()
            if needed > shell.page_scroll.viewport().width():
                wide.append(f"{task}: {needed}")
            wide.extend(f"{task}: {name}" for name in _cut(shell, shell))
        assert wide == []


def test_failed_repeat_replaces_earlier_acceptance(qtbot: Any) -> None:
    service = _Service(
        **{
            "media_servers.refresh": {
                "receipt_count": 1,
                "servers": {"jellyfin": {"status": "unreachable"}},
            }
        }
    )
    page, _ = _open(qtbot, service, REFRESH)
    _choose(page, scope="recent")
    audit(qtbot, page, 2)
    page.set_checked([RECEIPTS[0]])
    apply(qtbot, page)
    assert "0 accepted" in _message(page) and "1 failed" in _message(page)
    assert "Accepted" not in str(page.adapter.why(page.rows[0]).facts)


@pytest.mark.parametrize(
    ("task", "rows", "check"),
    [
        (KODI_CLEAN, 41, "media_servers.kodi.clean.preview"),
        (KODI_PICTURES, 1, "media_servers.kodi.covers.preview"),
    ],
)
def test_kodi_is_checked_once_more_after_its_job(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, task: str, rows: int, check: str
) -> None:
    """The page that followed the job checks again, and the tool's own words for the end start no
    second check beside it."""

    end = {"status": "completed", "result": {"status": "completed", "removed": 2}}
    monkeypatch.setattr("beatneat.ui.server_job_watch._POLL_MS", 10)
    monkeypatch.setattr(_Service, "get_operation_run", lambda *_a, **_k: end, raising=False)
    service = _Service()
    page, _specs = _open(qtbot, service, task)
    _choose(page, **_SCOPE[task])
    audit(qtbot, page, rows)
    assert len(service.called(check)) == 1
    apply(qtbot, page, [row.key for row in page.rows])
    qtbot.waitUntil(lambda: len(service.called(check)) > 1)
    idle(qtbot, page)
    qtbot.wait(60)
    assert len(service.jobs) == 1 and len(service.called(check)) == 2


def test_jriver_names_each_stage_of_its_check() -> None:
    steps: list[Any] = []
    JRiverPlaylistsTool().audit(_Service(), lambda *args: steps.append(args), lambda: False)
    assert len(steps) >= 2 and all("JRiver" in s[-1] for s in steps)


def test_overview_checks_each_enabled_server() -> None:
    service = _Service()
    from unittest.mock import Mock

    service.test_stored_credential = Mock(return_value=Mock(status="ok"))
    tool = MediaServersHome(lambda _: _health("Jellyfin", "Navidrome"))
    tool.audit(service, lambda *_: None, lambda: False)
    assert service.test_stored_credential.call_count == 2


def test_refresh_counts_only_actual_requests_as_accepted_or_failed(qtbot: Any) -> None:
    service = _Service(
        **{
            "media_servers.refresh": {
                "receipt_count": 1,
                "servers": {
                    "jellyfin": {"status": "accepted"},
                    "jriver": {"status": "unmapped"},
                    "lidarr": {"status": "ok"},
                    "navidrome": {"status": "deferred"},
                },
            }
        }
    )
    page, _ = _open(qtbot, service, REFRESH)
    audit(qtbot, page, 2)
    apply(qtbot, page, [RECEIPTS[0]])
    assert "1 accepted · 1 waiting · 0 failed" in _message(page)

"""0.9.9: what a walk through Media servers with pictures found.

A job that did its work ends in green. Cached pictures asks before Kodi forgets anything. A server
nobody has asked is not one that could not be reached. An old name opens its task, from the search
of Tools and with Back and Forward. Every name and answer is made up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.ui.test_v099h_media_servers import (
    ADAPTER_OF,
    CONFIRMATION,
    FOLDER,
    _choose,
    _message,
    _open,
    _Service,
    _tabs,
)
from tests.ui.tool_pages import apply, audit, idle, open_page

from beatneat.application.media_server_health import MediaServerHealth
from beatneat.application.server_checks import _WAITING
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import review_messages as words
from beatneat.ui.main_window import MainWindow
from beatneat.ui.media_servers_page import (
    JRIVER_PLACES,
    KODI_CLEAN,
    KODI_COVERS,
    KODI_PICTURES,
    KODI_PLAYLISTS,
    OVERVIEW,
    REFRESH,
    MediaServersHome,
    ServerPlaces,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.server_job_watch import job_end
from beatneat.ui.tool_catalog import TOOL_ALIASES, TOOLS_BY_KEY
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tools_search import find_tools

NOW = datetime.now(UTC)
TOOLS = tuple(TOOLS_BY_KEY.values())


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    return window


# -- how a job ended ----------------------------------------------------------------------------


def _tone(page: ToolRunPage) -> str:
    return str(page._view.shell.outcome.property("outcome"))  # type: ignore[union-attr]


def _done(status: str = "completed", **result: Any) -> dict[str, Any]:
    return {"status": "completed", "result": {"status": status, **result}}


@pytest.mark.parametrize(
    ("task", "end", "tone", "says"),
    [
        (KODI_PICTURES, _done(removed=4, message="Dropped 4."), "ok", "Kodi forgot 4 pictures."),
        (KODI_PICTURES, _done(removed=1, message="Dropped 1."), "ok", "Kodi forgot 1 picture."),
        (KODI_PICTURES, _done("stopped", removed=1, message="Den went off."), "danger", "Den went"),
        (KODI_PICTURES, {"status": "failed"}, "danger", words.SERVERS_JOB_UNFINISHED.text),
        (KODI_CLEAN, _done(removed=2), "ok", "Kodi removed 2 songs."),
        (KODI_CLEAN, _done("partial", message="Den kept 3 of the songs."), "danger", "Den kept 3"),
        (JRIVER_PLACES, _done(counts={"repaired": 3}), "ok", words.JRIVER_REPAIRED(n=3)),
        (
            JRIVER_PLACES,
            _done(counts={"repaired": 2, "refused": 1}),
            "danger",
            words.JRIVER_REPAIRED(n=2),
        ),
    ],
)
def test_only_an_end_with_a_problem_is_red(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    task: str,
    end: dict[str, Any],
    tone: str,
    says: str,
) -> None:
    monkeypatch.setattr("beatneat.ui.server_job_watch._POLL_MS", 10)
    monkeypatch.setattr(_Service, "get_operation_run", lambda *_a, **_k: end, raising=False)
    page, _specs = _open(qtbot, _Service(), task)
    ServerPlaces.of(page)._watch.follow("d" * 32)
    qtbot.waitUntil(lambda: says in _message(page))
    assert _tone(page) == tone
    # A problem has its way on; what is done needs none.
    assert bool(page._view.shell.outcome.buttons) is (tone == "danger")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("run", "tone"),
    [
        (_done(message="All done."), "ok"),
        (_done(message="Two are left.", counts={"failed": 2}), "danger"),
        (_done(message="One was refused.", refused=1), "danger"),
        (_done("partial", message="Not all."), "danger"),
        (_done("refused", message="Nothing was sent."), "danger"),
        ({"status": "failed", "result": {"status": "completed"}}, "danger"),
        ({"status": "cancelled"}, "neutral"),  # the person ended it
        ({"status": "paused"}, "neutral"),
    ],
)
def test_the_shared_end_of_a_job_is_green_only_when_nothing_is_left(
    qtbot: Any, run: dict[str, Any], tone: str
) -> None:
    page, _specs = _open(qtbot, _Service(), KODI_PICTURES)
    end = job_end(page, run)
    assert end.tone == tone and end.text
    if said := (run.get("result") or {}).get("message"):
        assert end.text == said


# -- Cached pictures asks -----------------------------------------------------------------------


def test_the_folder_hint_goes_once_a_folder_is_chosen_again(qtbot: Any) -> None:
    page, _specs = _open(qtbot, _Service(), KODI_PICTURES)
    hint = words.SERVERS_FOLDER_NEEDED()
    assert page.note_label.text() == hint
    _choose(page, folder=FOLDER)
    audit(qtbot, page, 2)
    checked = page.note_label.text()
    assert hint not in checked
    _choose(page, folder="")
    assert page.note_label.text() == f"{hint} {checked}" and not page.audit_button.isEnabled()
    _choose(page, folder=FOLDER)
    assert page.note_label.text() == checked and page.audit_button.isEnabled()


def test_cached_pictures_ask_before_kodi_forgets_them(qtbot: Any) -> None:
    service, answers = _Service(), [False, True]
    page, specs = _open(qtbot, service, KODI_PICTURES, confirm=lambda _spec: answers.pop(0))
    _choose(page, folder=FOLDER)
    audit(qtbot, page, 2)
    page.set_checked([row.key for row in page.rows])
    assert page.apply_button.text() == "Refresh pictures of 2 files…"
    apply(qtbot, page)
    assert service.jobs == [], "No leaves everything as it is"
    spec = specs[0]
    assert spec.title == spec.button_label == "Refresh pictures of 2 files"
    assert spec.eyebrow == "Changes Kodi's library" and spec.scope == "Den, Attic"
    # What is dropped, by name; that Kodi reads it again; that nothing brings it back.
    assert [(row.track, row.field, row.before, row.after) for row in spec.rows] == [
        (f"folder.jpg · {device}", "Cached pictures", "2", "Kodi forgets 2 pictures")
        for device in ("Den", "Attic")
    ]
    assert all(row.tooltip == f"{FOLDER}/folder.jpg" for row in spec.rows)
    assert "forgets" in spec.summary and "reads the files again" in spec.summary
    assert spec.no_undo and "no Undo" in spec.reversibility
    assert "no Undo" in spec.required_acknowledgement
    assert spec.steps and spec.unchanged == ("music files",)

    apply(qtbot, page, [row.key for row in page.rows])
    assert len(specs) == 2 and service.jobs == [
        ("media_servers.kodi.covers.refresh", {"confirmation_id": CONFIRMATION})
    ]


def test_every_picture_of_a_long_list_is_named(qtbot: Any) -> None:
    lines = [
        {"n": n, "device": "Den", "file": f"{FOLDER}/{n}.jpg", "textures": [n]} for n in range(240)
    ]
    answer = {"status": "ready", "confirmation_id": CONFIRMATION, "lines": lines}
    service = _Service(**{"media_servers.kodi.covers.preview": answer})
    page, specs = _open(qtbot, service, KODI_PICTURES)
    _choose(page, device="Den", folder=FOLDER)
    audit(qtbot, page, 240)
    apply(qtbot, page, [row.key for row in page.rows])
    assert [row.track for row in specs[0].rows] == [f"{n}.jpg · Den" for n in range(240)]


# -- the Overview -------------------------------------------------------------------------------

NEVER = MediaServerHealth("Jellyfin", "unknown")
AWAY = MediaServerHealth("JRiver", "not_answering", NOW)
WELL = MediaServerHealth("Emby", "ok", NOW)


@pytest.mark.parametrize(
    ("servers", "heading", "unclear"),
    [
        (
            (NEVER,),
            "Nothing waits for the servers that answered · 1 could not be reached",
            "Jellyfin",
        ),
        (
            (WELL, NEVER, MediaServerHealth("Lidarr", "unknown")),
            "Nothing waits for the servers that answered · 2 could not be reached",
            "Jellyfin, Lidarr",
        ),
        (
            (WELL, AWAY, NEVER),
            "Nothing waits for the servers that answered · 2 could not be reached",
            "JRiver, Jellyfin",
        ),
    ],
)
def test_a_server_that_does_not_answer_is_never_all_clear(
    qtbot: Any, servers: tuple[MediaServerHealth, ...], heading: str, unclear: str
) -> None:
    """0.9.10: the Overview asks every server itself, also one that nobody asked before."""

    service = _Service(waiting={})
    service.test_stored_credential = Mock(  # type: ignore[method-assign]
        side_effect=lambda name: Mock(status="ok" if name == "emby" else "unreachable")
    )
    page, _specs = open_page(qtbot, service, MediaServersHome(lambda _service: servers))
    saved: list[str] = []
    page.audited.connect(lambda _key, _found, summary: saved.append(summary))
    audit(qtbot, page, len(servers))
    assert page.headline_label.text() == heading
    assert f"No clear answer from {unclear}." in page.note_label.text()
    # It takes the all-clear away, and the saved line says the same.
    open_here = [server for server in servers if server is not WELL]
    assert page.left_open.unread == len(open_here)
    assert saved == [heading]
    assert _WAITING.match(heading)  # Tools takes it for the Overview's, not an older refresh's
    record = MediaServersHome(lambda _service: servers).audit(
        service, lambda *_step: None, lambda: False
    )
    assert f"no clear answer from {unclear}" in record.headline


# -- old names ----------------------------------------------------------------------------------

OLD_NAMES = {
    "Kodi library": KODI_CLEAN,
    "Kodi album covers": KODI_COVERS,
    "Kodi playlists": KODI_PLAYLISTS,
    "JRiver playlists": JRIVER_PLACES,
}


@pytest.mark.parametrize(
    ("typed", "task"),
    [
        *OLD_NAMES.items(),
        ("kodi  PLAYLISTS", KODI_PLAYLISTS),
        ("kodi pl", KODI_PLAYLISTS),
        ("Clean library", KODI_CLEAN),
        ("folder.jpg", KODI_COVERS),
        ("Smartlist", JRIVER_PLACES),
        ("Refresh media servers", REFRESH),
        # Several tasks, or the tool itself: its Overview.
        ("kodi", OVERVIEW),
        ("playlist repair", OVERVIEW),
        ("Other media servers", OVERVIEW),
        ("Media servers", OVERVIEW),
    ],
)
def test_a_name_in_the_search_opens_its_own_task(
    window: MainWindow,
    typed: str,
    task: str,
) -> None:
    tools = window.tools_workspace
    tools._finder.setText(typed)
    results = tools.list_page.results
    match = next(item for item in results.matches if item.key == "media_servers")
    if task != OVERVIEW:  # the line under the name says what opens
        assert match.what.startswith("Matches “")
    tools.list_page._open_match(match)
    assert tools.pages.currentWidget() is tools.run_page
    assert _tabs(tools.run_page).value() == task
    assert type(tools.run_page.adapter) is ADAPTER_OF[task]


@pytest.mark.parametrize("typed", OLD_NAMES)
def test_an_old_name_is_the_first_result(typed: str) -> None:
    first = find_tools(typed, TOOLS)[0]
    assert (first.key, first.what) == ("media_servers", f"Matches “{typed}”")


def test_every_word_for_a_task_opens_a_task() -> None:
    entry = TOOLS_BY_KEY["media_servers"]
    assert set(entry.alias_keys) <= set(entry.search_aliases)
    assert {*entry.alias_keys.values()} == {
        key for key, alias in TOOL_ALIASES.items() if alias.key == entry.key
    }


def _shown(window: MainWindow) -> tuple[bool, str, int]:
    tools = window.tools_workspace
    page = tools.run_page
    return tools.pages.currentWidget() is page, _tabs(page).value(), len(page.rows)


def test_back_returns_to_the_task_and_its_result(
    qtbot: Any,
    window: MainWindow,
) -> None:
    """Each task is a place of its own; one that still shows keeps what its check found."""

    tools, controller = window.tools_workspace, window.navigation_controller
    service = _Service()
    tools.open_tool("media_servers")
    page = tools.run_page
    page._service_factory = page._write_service_factory = lambda: service
    controller.commit_place()
    _tabs(page).set_value(KODI_COVERS)
    qtbot.wait(20)
    _choose(page, device="Den")
    page.audit()
    idle(qtbot, page, lambda: bool(page.rows))
    rows = len(page.rows)
    window.navigation.setCurrentRow(Workspace.HOME)
    qtbot.wait(20)
    assert controller.back_label() == "Tools > Media servers > Kodi > Album covers"
    controller.navigate_workspace_back()
    assert _shown(window) == (True, KODI_COVERS, rows)
    controller.navigate_workspace_back()
    assert _shown(window)[:2] == (True, OVERVIEW)
    controller.navigate_workspace_forward()
    assert _shown(window)[:2] == (True, KODI_COVERS)
    assert page.filter_value("device") == "Den"


@pytest.mark.parametrize("task", [KODI_PICTURES, KODI_CLEAN, REFRESH, JRIVER_PLACES, OVERVIEW])
def test_a_place_names_the_task_whatever_showed_since(
    window: MainWindow,
    task: str,
) -> None:
    tools = window.tools_workspace
    tools.open_tool("media_servers", filters={"task": task})
    place, _title = tools.place()
    for between in ("artist_names", "kodi_playlists", "media_servers"):
        tools.open_tool(between)
        tools.restore_place(place)
        assert _shown(window)[:2] == (True, task), between
    tools.show_list()
    tools.restore_place(place)
    assert _shown(window)[:2] == (True, task)


@pytest.mark.parametrize(
    "old",
    [
        key
        for key, alias in TOOL_ALIASES.items()
        if alias.key == "media_servers" and key != "media_servers_refresh"
    ],
)
def test_a_place_saved_under_an_old_name_opens_its_task(
    window: MainWindow,
    old: str,
) -> None:
    tools = window.tools_workspace
    task = TOOL_ALIASES[old].filters["task"]
    for shown in ("artist_names", "media_servers"):
        tools.open_tool(shown)
        tools.restore_place(f"tool:{old}")
        assert _shown(window)[:2] == (True, task), shown

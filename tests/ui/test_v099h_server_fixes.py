"""0.9.9: Media servers after its review: every task works while the background server writes, a
change that takes all or nothing waits for every tick, each task keeps its own last check, and
what Clean may take beyond its list is said. Every name and answer is made up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v098f1_tool_page_writes import _Blocker
from tests.ui.test_v099h_media_servers import (
    _SCOPE,
    CONFIRMATION,
    FOLDER,
    _choose,
    _message,
    _open,
    _Service,
    _tabs,
    window,  # noqa: F401 (a fixture)
)
from tests.ui.tool_pages import apply, audit, idle

from beatneat.application.media_server_settings import KodiConnection, NetworkPathMapping
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.ui import jriver_settings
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
)
from beatneat.ui.tool_run import ToolRunPage, audit_key
from beatneat.ui.tool_server_service import ToolServerService

CLEAN_CHECK = "media_servers.kodi.clean.preview"
COVERS_CHECK = "media_servers.kodi.covers.preview"
JOURNAL = "media_servers.jriver.playlists.journal"
REPAIR = "a" * 32


class _Server:
    """The connected background server: it runs what it is sent on a service of its own."""

    def __init__(self, service: _Service) -> None:
        self.service = service
        self.log: list[tuple[str, str]] = []
        self.stop: list[str | None] = []

    def call(self, operation: str, arguments: Any, timeout: float = 0) -> Any:
        self.log.append(("call", operation))
        return self.service.invoke(operation, dict(arguments))

    def run_operation(
        self, operation: str, arguments: Any, *, progress: Any, control: Any = lambda: None
    ) -> Any:
        self.log.append(("run", operation))
        progress(1, 2, "Server · /private/path.flac")
        self.stop.append(control())
        if self.stop[-1] == "cancel":
            return {"cancelled": True, "desktop_cancelled": True}
        return self.service.invoke(operation, dict(arguments))

    def submit(self, operation: str, arguments: Any) -> dict[str, Any]:
        self.log.append(("submit", operation))
        return self.service.submit_operation_run(operation, arguments, transport="desktop")


def _served(qtbot: Any, task: str, **answers: Any) -> tuple[ToolRunPage, _Service, _Server, list]:
    """The task in a window that only reads, while the background server writes."""

    local, server, specs = _Service(**answers), _Server(_Service(**answers)), []
    routed = ToolServerService(local, server)  # type: ignore[arg-type]

    def confirm(_parent: Any, spec: Any) -> bool:
        specs.append(spec)
        return True

    page = ToolRunPage(
        lambda: local,
        write_service_factory=lambda: routed,
        confirm=confirm,
        ask=lambda *_args: True,
        ask_text=lambda *_args: None,
        write_blocker=lambda _action, _retry: None,
    )
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(MediaServersHome(lambda _service: ()), last_audit=None)
    page.set_filter_values({"task": task})
    _choose(page, **_SCOPE[task])
    return page, local, server, specs


def _why(page: ToolRunPage) -> str:
    assert page._view is not None
    return page._view.shell.bar.why_label.text()


def _shown(page: ToolRunPage) -> str:
    return " ".join(label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page))


# -- the background server writes ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("task", "checked", "applied"),
    [
        (KODI_CLEAN, [("run", CLEAN_CHECK)], ("submit", "media_servers.kodi.clean")),
        (KODI_PICTURES, [("run", COVERS_CHECK)], ("submit", "media_servers.kodi.covers.refresh")),
        # These two checks keep nothing, so this window reads them itself.
        (JRIVER_PLACES, [], ("submit", "media_servers.jriver.playlists.repair.execute")),
        (KODI_PLAYLISTS, [], ("run", "media_servers.kodi.playlists.repair.execute")),
    ],
)
def test_every_task_works_while_the_background_server_writes(
    qtbot: Any, task: str, checked: list[tuple[str, str]], applied: tuple[str, str]
) -> None:
    page, local, server, _specs = _served(qtbot, task)
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    assert server.log == checked
    if checked:
        # The list is kept where it will be sent from, never in the window that only reads.
        assert local.calls == []
    apply(qtbot, page, [row.key for row in page.rows if row.selectable])
    assert server.log[-1] == applied and local.jobs == []
    assert "/private" not in _shown(page)
    if task == KODI_CLEAN:
        assert server.service.called(CLEAN_CHECK) == [{"device": "Den", "every_song": True}]
        assert server.service.jobs == [
            ("media_servers.kodi.clean", {"confirmation_id": CONFIRMATION})
        ]


@pytest.mark.parametrize("task", [KODI_CLEAN, KODI_PICTURES])
def test_stop_cancels_the_check_on_the_server(qtbot: Any, task: str) -> None:
    """Never Pause: a stopped check starts over, so no paused run may wait on the server."""

    page, _local, server, _specs = _served(qtbot, task)
    # The person stops while the server works.
    real = server.run_operation

    def stopped(operation: str, arguments: Any, **options: Any) -> Any:
        page._cancel.set()
        return real(operation, arguments, **options)

    server.run_operation = stopped  # type: ignore[method-assign]
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert server.stop == ["cancel"] and page.rows == ()
    assert words.TOOL_RUN_NONE_YET() in _shown(page)


@pytest.mark.parametrize("task", [KODI_CLEAN, KODI_PICTURES])
def test_a_check_asks_for_writing_while_another_program_writes(qtbot: Any, task: str) -> None:
    """It used to fail with a process number, the computer's name and a holder's id."""

    service, blocker = _Service(), _Blocker()
    page, _specs = _open(qtbot, service, task)
    page._page_write_blocker = blocker
    _choose(page, **_SCOPE[task])
    page.audit_button.click()
    assert not page.busy and service.calls == []
    assert blocker.asked == ["check Kodi"]
    assert _message(page) == "This window is read-only."
    # Once the window writes, the same click goes on.
    blocker.read_only = False
    blocker.retries[0]()
    idle(qtbot, page, lambda: bool(page.rows))


def test_an_undo_on_the_server_is_a_run_as_well(qtbot: Any) -> None:
    page, _local, server, specs = _served(qtbot, KODI_PLAYLISTS)
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    apply(qtbot, page, [row.key for row in page.rows if row.selectable])
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert ("run", "library.playlists.catch_up.undo") in server.log


# -- all or none --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("task", "reason", "note"),
    [
        (KODI_CLEAN, words.KODI_CLEAN_ALL, words.KODI_CLEAN_HOW),
        (KODI_PICTURES, words.KODI_PICTURES_ALL, words.KODI_PICTURES_HOW),
        (KODI_PLAYLISTS, words.KODI_ENTRIES_ALL, words.KODI_ENTRIES_HOW),
        (JRIVER_PLACES, words.JRIVER_TICK_ALL, words.JRIVER_HOW),
    ],
)
def test_a_task_that_takes_all_or_none_waits_until_all_are_ticked(
    qtbot: Any, task: str, reason: Any, note: Any
) -> None:
    service = _Service()
    page, specs = _open(qtbot, service, task)
    # The pictures of every device: one alone keeps a single file here.
    _choose(page, **({"folder": FOLDER} if task == KODI_PICTURES else _SCOPE[task]))
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    assert note() in page.note_label.text()
    keys = [row.key for row in page.rows if row.selectable]
    assert len(keys) > 1
    for ticked in ([], keys[:1], keys[:-1]):
        page.set_checked(ticked)
        assert not page.apply_button.isEnabled()
        assert _why(page) == page.apply_button.accessibleDescription() == reason()
        page.apply_checked()
        assert _message(page) == reason() and not page.busy
    page.set_checked(keys)
    assert page.apply_button.isEnabled() and specs == [] and service.jobs == []


def test_a_jriver_chip_never_repairs_a_part(qtbot: Any) -> None:
    """Every shown place is ticked, but the repair would take the hidden ones too."""

    page, _specs = _open(qtbot, _Service(), JRIVER_PLACES)
    audit(qtbot, page, 5)
    assert page.apply_button.isEnabled()
    page.set_filter_values({"show": "replace"})
    assert len(page.checked_rows()) == 2
    assert not page.apply_button.isEnabled() and words.JRIVER_TICK_ALL() in _why(page)


# -- what Clean may take ------------------------------------------------------------------------


def test_clean_says_that_it_can_go_beyond_its_list(qtbot: Any) -> None:
    page, specs = _open(qtbot, _Service(), KODI_CLEAN)
    _choose(page, device="Den")
    warning = _tabs(page).warning
    assert warning is not None
    band = warning.text()
    assert "beyond the ones listed here" in band
    assert "every song on a share that Kodi can't reach then" in band
    assert "ratings and plays of the listed songs only" in band
    audit(qtbot, page, 41)
    apply(qtbot, page, [row.key for row in page.rows])
    (spec,) = specs
    assert "removes 41 songs" in spec.summary and "songs beyond these if" in spec.summary
    assert "every song on a share that Kodi can't reach then" in spec.summary
    assert "ratings and plays of the listed songs only" in spec.summary
    # The page lists every song now: no word of "the first rows".
    assert "first rows" not in " ".join(spec.steps)
    assert "whole library" in spec.steps[-1]


# -- a Kodi that is off, and a wrong password ---------------------------------------------------


@pytest.mark.parametrize("rows", [1, 0])
def test_a_device_that_is_off_is_named_and_the_others_are_listed(qtbot: Any, rows: int) -> None:
    picture = {"n": 0, "device": "Den", "file": f"{FOLDER}/folder.jpg", "textures": [1]}
    answer = {
        "status": "ready" if rows else "nothing_cached",
        "confirmation_id": CONFIRMATION if rows else None,
        "lines": [picture][:rows],
        "not_checked": [
            {"device": "Attic", "reason": "not_answering", "message": "Kodi did not answer."}
        ],
    }
    page, _specs = _open(qtbot, _Service(**{COVERS_CHECK: answer}), KODI_PICTURES)
    _choose(page, folder=FOLDER)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert len(page.rows) == rows
    assert "The pictures of Attic aren't listed: Kodi did not answer." in page.note_label.text()
    if not rows:
        # Nobody asked Attic, so nothing is said about its pictures.
        assert page.headline_label.text().startswith(words.KODI_PICTURES_REST())
        assert page.left_open.unread == 1


@pytest.mark.parametrize(
    ("task", "operation"), [(KODI_CLEAN, CLEAN_CHECK), (KODI_PICTURES, COVERS_CHECK)]
)
@pytest.mark.parametrize("password", [True, False])
def test_the_real_reason_comes_first(qtbot: Any, task: str, operation: str, password: bool) -> None:
    said = "Kodi refused the user or password." if password else "Kodi did not answer."
    refused = {"reason": "credential_rejected"} if password else {}
    answer = {
        "status": "not_answering",
        "message": said,
        **refused,
        "not_checked": [{"device": "Den", "message": said, "reason": "not_answering", **refused}],
    }
    page, _specs = _open(qtbot, _Service(**{operation: answer}), task)
    _choose(page, **_SCOPE[task])
    page.audit_button.click()
    idle(qtbot, page, lambda: said in _message(page))
    text = _message(page)
    assert ("remote control" in text) is not password
    assert ("user name and the password" in text) is password
    advice = text.index("Check the user name" if password else "Check that Kodi is running")
    assert text.index(said) < advice


# -- the Kodi that goes along -------------------------------------------------------------------


def test_every_kodi_device_stays_chosen(qtbot: Any) -> None:
    host = QWidget()
    music = (NetworkPathMapping(local_root="M:/Music", server_root="smb://nas/Music"),)
    host._user_settings = UserSettings(  # type: ignore[attr-defined]
        media_server_kodi=[
            KodiConnection(enabled=True, name=name, url=url, username="kodi", mappings=music)
            for name, url in (("Den", "http://den.test:8080"), ("Attic", "http://attic.test:8080"))
        ]
    )
    page, _specs = _open(qtbot, _Service(), OVERVIEW)
    page.setParent(host)

    def show(task: str) -> str:
        page.set_filter_values({"task": task})
        return str(page.filter_value("device") or "")

    show(KODI_COVERS)
    page.set_filter_values({"device": "Attic"})
    assert show(KODI_PICTURES) == "Attic"
    page._filter_widgets["device"].setCurrentIndex(0)
    assert page.filter_value("device") == ""
    # A task for one Kodi opens on the last one. Looking at it doesn't undo the choice.
    assert show(KODI_CLEAN) == "Attic"
    assert show(KODI_PICTURES) == ""
    # Choosing another Kodi by hand does.
    show(KODI_CLEAN)
    page.set_filter_values({"device": "Den"})
    assert show(KODI_PICTURES) == "Den"
    page.setParent(None)


# -- the question before JRiver's Undo ----------------------------------------------------------


def test_the_undo_of_a_jriver_repair_names_its_date_and_playlists(qtbot: Any) -> None:
    started = datetime(2026, 3, 14, 12, 0, tzinfo=UTC)
    done = {"state": "ENTRY_APPLIED", "undo": True}

    def journal(_arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "repairs": [
                {
                    "operation_id": REPAIR,
                    "started_at": started.isoformat(),
                    "follow_ups": [{"follow_up_id": "b" * 32, "state": "COMPLETED"}],
                    "playlists": [
                        {**done, "n": 0, "name": "Road trip", "changes": 3},
                        {**done, "n": 1, "name": "Rainy day", "changes": 1},
                        {
                            "n": 2,
                            "name": "Untouched",
                            "changes": 2,
                            "state": "ENTRY_REFUSED",
                            "undo": False,
                        },
                    ],
                }
            ]
        }

    undone = {"undone_count": 2, "left_alone": []}
    answers = {JOURNAL: journal, "media_servers.jriver.playlists.repair.undo": undone}
    page, _local, server, specs = _served(qtbot, JRIVER_PLACES, **answers)
    page.audit_button.click()
    idle(qtbot, page, lambda: page.undo_button.isVisibleTo(page))
    page.undo_button.click()
    idle(qtbot, page, lambda: "Rebuilt 2 playlists" in _message(page) or len(specs) == 1)
    (spec,) = specs
    assert [row.track for row in spec.rows] == ["Road trip", "Rainy day"]
    assert [row.before for row in spec.rows] == ["3 places repaired", "1 place repaired"]
    assert "2026" in spec.scope or "26" in spec.scope
    assert ("run", "media_servers.jriver.playlists.repair.undo") in server.log


def test_jriver_s_settings_name_the_tool_as_it_is_called_now() -> None:
    for reason in ("too_many_changes", "too_many_playlists"):
        text = jriver_settings._REASONS[reason]
        assert "Media servers > JRiver" in text and "Repair JRiver playlists" not in text


# -- each task's last check ---------------------------------------------------------------------


def _save(main: MainWindow, **checks: tuple[int, str]) -> None:
    with main._session_factory.begin() as session:
        for key, (found, summary) in checks.items():
            at = datetime.now(UTC) - timedelta(hours=1)
            ToolAuditRepository(session).save(key, ToolAuditRecord(at, found, summary))


def _last(main: MainWindow, task: str) -> str:
    tools = main.tools_workspace
    if task == OVERVIEW:
        tools.open_tool("media_servers")
    else:
        tools.open_tool("media_servers", filters={"task": task})
    return str(tools.run_page.note_label.text())


def test_each_task_opens_with_its_own_last_check(window: MainWindow) -> None:  # noqa: F811
    page = window.tools_workspace.run_page
    for task, found, summary in (
        (OVERVIEW, 3, "3 changes waiting"),
        (REFRESH, 12, "12 writes can be sent"),
        (KODI_PICTURES, 2, "Kodi keeps pictures of 2 files"),
        (KODI_CLEAN, 41, "41 songs to remove"),
        (KODI_PLAYLISTS, 5, "5 proposed replacements"),
    ):
        _last(window, task)
        page.checked_whole = True  # as after a check of everything; Tools keeps no other
        page.audited.emit(audit_key(page.adapter), found, summary)
    texts = {task: _last(window, task) for task in (OVERVIEW, REFRESH, KODI_PICTURES, KODI_CLEAN)}
    assert "3 changes waiting" in texts[OVERVIEW]
    assert "12 writes can be sent" in texts[REFRESH]
    assert "pictures of 2 files" in texts[KODI_PICTURES]
    assert "41 songs to remove" in texts[KODI_CLEAN]

    # Tools has one row for them: the sum, and each by name.
    window.tools_workspace.refresh_states()
    state = window.tools_workspace.state("media_servers")
    assert state is not None and state.audit is not None
    assert state.audit.found == 63
    for said in ("Refresh: 12 writes", "Kodi clean: 41 songs", "Kodi playlists: 5 proposed"):
        assert said in state.audit.summary


def test_a_check_of_an_older_version_opens_once_at_its_own_task(
    window: MainWindow,  # noqa: F811
) -> None:
    _save(
        window,
        media_servers=(12, "12 receipts ready to preview"),
        kodi_library=(41, "41 songs to remove"),
    )
    assert "12 receipts" in _last(window, REFRESH)
    assert "41 songs" in _last(window, KODI_CLEAN)
    # It was never a check of the Overview or of the pictures.
    assert "12 receipts" not in _last(window, OVERVIEW)
    assert "41 songs" not in _last(window, KODI_PICTURES)
    page = window.tools_workspace.run_page
    _last(window, KODI_CLEAN)
    page.checked_whole = True
    page.audited.emit("kodi_clean", 0, "Nothing to clean")
    assert "Nothing to clean" in _last(window, KODI_CLEAN)


def _on(main: MainWindow, *kodi: str, **others: bool) -> None:
    """These servers are on: each Kodi by its name, and ``jriver`` or another program."""

    with main._session_factory.begin() as session:
        repository = UserSettingsRepository(session)
        document = repository.load().model_dump()
        document["media_server_kodi"] = [
            {"enabled": True, "name": name, "url": f"http://{name.casefold()}.test:8080"}
            for name in kodi
        ]
        for name, on in others.items():
            document[f"media_server_{name}"].update(enabled=on, url=f"http://{name}.test:9000")
        repository.save(UserSettings.model_validate(document))


def _open_in_tools(main: MainWindow) -> str:
    """What the row in Tools says is not checked."""

    main.tools_workspace.refresh_states()
    state = main.tools_workspace.state("media_servers")
    assert state is not None and state.audit is not None
    return str(state.audit.summary.partition("Not checked: ")[2])


def test_a_check_in_the_window_is_kept_for_the_servers_it_was_for(
    window: MainWindow,  # noqa: F811
) -> None:
    """The row in Tools compares the servers, never their number: a new one, one in the place of
    another and one at a new address were not checked yet."""

    _on(window, "Den", "Loft")
    page = window.tools_workspace.run_page
    for task, device in ((OVERVIEW, ""), (REFRESH, ""), (KODI_COVERS, "Den"), (KODI_CLEAN, "Loft")):
        _last(window, task)
        page.busy_changed.emit(True)
        page.checked_whole = True
        page._checking = ({}, {"device": device})
        page.audited.emit(audit_key(page.adapter), 0, "Nothing waiting")
    assert _open_in_tools(window) == "Kodi album covers on Loft, Kodi clean on Den"
    # A check of one folder is no answer for the task: neither saved nor noted.
    _last(window, KODI_CLEAN)
    page.busy_changed.emit(True)
    page.checked_whole = False
    page._checking = ({}, {"device": "Den"})
    page.audited.emit(audit_key(page.adapter), 0, "Nothing to clean")
    assert _open_in_tools(window) == "Kodi album covers on Loft, Kodi clean on Den"

    _on(window, "Den", "Loft", navidrome=True)
    assert _open_in_tools(window).startswith("Waiting on Navidrome, Refresh on Navidrome")
    # A server that was switched on while the check ran wasn't in it.
    _on(window, "Den", "Loft", navidrome=False)
    _last(window, OVERVIEW)
    page.busy_changed.emit(True)
    page.checked_whole = True
    _on(window, "Den", "Loft", navidrome=True)
    page.audited.emit(audit_key(page.adapter), 0, "Nothing waiting")
    assert _open_in_tools(window).startswith("Waiting on Navidrome, Refresh on Navidrome")
    _on(window, "Den", "Barn", navidrome=False)
    assert _open_in_tools(window) == (
        "Waiting on Barn, Refresh on Barn, Kodi album covers on Barn, Kodi clean"
    )

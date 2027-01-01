"""0.9.10: Repair files claims only the repairs of its own request.

Two windows can hold the same confirmation, or one for almost the same songs. When a window's
request or answer is lost, it must not take the other window's repairs for its own, nor offer their
Undo. The runs are real ones of the server's own registry, on real small songs.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.test_v0910p_repair_files import _music, _page, _said, _ticked, opened
from tests.ui.tool_pages import audit as _audit
from tests.ui.tool_pages import idle
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import _both, _checksum

from beatneat.automation import desktop_server
from beatneat.automation import repair_files as engine
from beatneat.automation.desktop_server import (
    DesktopServer,
    DesktopServerDisconnected,
    FollowedRuns,
)
from beatneat.automation.service import AutomationService
from beatneat.ui.repair_files_tool import PLACE, RepairFilesTool
from beatneat.ui.tool_server_service import ToolServerService

__all__ = ["opened"]
pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")

EXECUTE = "audio.repair_files.execute"


class _Window(DesktopServer):
    """One window's own way to the server's runs. ``loses(method, operation)`` says what is lost
    now: a ``"request"`` never arrives, of an ``"answer"`` only the reply."""

    def __init__(self, service: AutomationService) -> None:
        service.operation_runs.serve()
        self._service = service
        self._review_acquisition = 1
        self._clock, self._sleep = time.monotonic, lambda _seconds: time.sleep(0.02)
        self.followed = FollowedRuns()
        self.loses: Callable[[str, str], str | None] = lambda _method, _operation: None
        self.runs: dict[str, str] = {}

    def _lost(self, method: str, operation: str, kind: str) -> None:
        if self.loses(method, operation) == kind:
            raise DesktopServerDisconnected("no answer")

    def _request(self, method: str, path: str, body: Any = None, **_more: Any) -> dict[str, Any]:
        name = path.removeprefix("/v1/desktop/review/requests/")
        runs = self._service.operation_runs
        if method == "POST":
            self.runs[name] = body["operation"]
        operation = self.runs[name]
        self._lost(method, operation, "request")
        if method == "GET":
            return runs.desktop_request(name)
        document = runs.submit_identified(
            operation, body["arguments"], transport="desktop_review", request_id=name
        )
        self._lost(method, operation, "answer")
        return document

    def _review_request_status(self, request_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/desktop/review/requests/{request_id}")

    def get(self, run_id: str, **_more: Any) -> dict[str, Any]:
        self._lost("GET", self.runs[run_id], "request")
        return self._service.get_operation_run(run_id, items_limit=0, wait_seconds=0.05)

    def control(self, run_id: str, action: str, **_more: Any) -> dict[str, Any]:
        return getattr(self._service, f"{action}_operation_run")(run_id)

    def repaired(self) -> dict[Path, set[str]]:
        """The songs that this window's runs repaired and their repairs, as the server answers."""

        return {
            Path(song["path"]): names
            for name, operation in self.runs.items()
            if operation == EXECUTE
            and self._service.operation_runs.desktop_request(name)["request_state"] == "started"
            for song in (self._service.get_operation_run(name)["result"] or {}).get("results", ())
            if (
                names := {
                    step["operation_id"] for step in song["repairs"] if "operation_id" in step
                }
            )
        }

    def own(self) -> set[str]:
        return set[str]().union(*self.repaired().values())


def _window(qtbot: Any, service: AutomationService) -> tuple[_Window, Any]:
    server = _Window(service)
    routed = ToolServerService(service, server)
    tool = RepairFilesTool((), 0, service_factory=lambda: routed, blocker=lambda _fresh: None)
    page, _specs = _page(qtbot, service, tool, PLACE)
    return server, page


@pytest.fixture
def songs(tmp_path: Path) -> list[Path]:
    music = _music(tmp_path)
    # The first ones need both repairs, so both journals take part.
    return [
        (_both if number < 2 else _checksum)(music / f"song {number}.mp3") for number in range(5)
    ]


def audit(qtbot: Any, page: Any, rows: int) -> None:
    """Check, then tick every song: one with a broken ending waits for the person's own tick."""

    _audit(qtbot, page, rows)
    page.set_checked([row.key for row in page.rows])


def _slowly(monkeypatch: pytest.MonkeyPatch) -> None:
    real = engine.RepairFiles._repair_song

    def later(this: Any, *args: Any) -> Any:
        time.sleep(0.1)
        return real(this, *args)

    monkeypatch.setattr(engine.RepairFiles, "_repair_song", later)


def _undo_elsewhere(service: AutomationService, window: _Window, songs: list[Path]) -> None:
    """Undo what ``window`` repaired in these songs, as another window or Activity does."""

    repaired = window.repaired()
    for song in songs:
        service.undo_repair_files(sorted(repaired[song]))


def _claims(page: Any) -> set[str]:
    return {receipt.operation_id for receipt in page.adapter._receipts}


@pytest.mark.parametrize("same", [True, False], ids=["the same songs", "one song less"])
def test_two_windows_repair_at_once_and_each_undoes_its_own(
    qtbot: Any,
    songs: list[Path],
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
    same: bool,
) -> None:
    service = opened()
    _slowly(monkeypatch)
    (ours, mine), (theirs, other) = _window(qtbot, service), _window(qtbot, service)
    for page in (mine, other):
        audit(qtbot, page, len(songs))
    if not same:
        other.set_checked([row.key for row in other.rows][:-1])
    other.apply_button.click()
    qtbot.waitUntil(lambda: EXECUTE in theirs.runs.values(), timeout=20_000)
    mine.apply_button.click()
    idle(qtbot, mine)
    idle(qtbot, other)
    repaired = {path: path.read_bytes() for path in theirs.repaired()}
    assert not _claims(mine) & theirs.own()
    assert _claims(other) == theirs.own() and "Repaired" in _said(other)
    if mine.undo_button.isEnabled() and mine.undo_button.isVisible():
        assert _claims(mine) and _claims(mine) <= ours.own()
        mine.undo_button.click()
        idle(qtbot, mine)
        assert ours.repaired()
    # What the other window repaired stays repaired.
    assert repaired and all(path.read_bytes() == data for path, data in repaired.items())


def test_a_request_that_never_arrived_changed_nothing_and_claims_nothing(
    qtbot: Any, songs: list[Path], opened: Callable[..., AutomationService]
) -> None:
    """The other window repaired the same songs, and this one said "Repaired 5 files"."""

    service = opened()
    (ours, mine), (theirs, other) = _window(qtbot, service), _window(qtbot, service)
    for page in (mine, other):
        audit(qtbot, page, len(songs))
    started, finished = threading.Event(), threading.Event()

    def loses(method: str, operation: str) -> str | None:
        if operation != EXECUTE or method != "POST":
            return None
        started.set()
        finished.wait(30)
        return "request"

    ours.loses = loses
    mine.apply_button.click()
    qtbot.waitUntil(started.is_set, timeout=20_000)
    other.apply_button.click()
    idle(qtbot, other)
    finished.set()
    idle(qtbot, mine)
    assert _said(other) == f"Repaired {len(songs)} files." and _claims(other) == theirs.own()
    assert "The background server never got this request. Nothing was changed." in _said(mine)
    assert not _claims(mine) and not mine.undo_button.isVisible()


@pytest.mark.parametrize("elsewhere", [0, 3], ids=["alone", "3 undone in another window"])
def test_an_undo_that_never_arrived_stays_available(
    qtbot: Any, songs: list[Path], opened: Callable[..., AutomationService], elsewhere: int
) -> None:
    before = [path.read_bytes() for path in songs]
    service = opened()
    ours, mine = _window(qtbot, service)
    audit(qtbot, mine, len(songs))
    mine.apply_button.click()
    idle(qtbot, mine)
    _undo_elsewhere(service, ours, songs[:elsewhere])
    repaired = [path.read_bytes() for path in songs]
    ours.loses = lambda method, operation: (
        "request" if method == "POST" and operation.endswith("undo") else None
    )
    mine.undo_button.click()
    idle(qtbot, mine)
    said = _said(mine)
    assert "The background server never got this request. Nothing was changed." in said
    assert "ut back" not in said and "already" not in said
    assert [path.read_bytes() for path in songs] == repaired and mine.undo_button.isEnabled()
    ours.loses = lambda _method, _operation: None
    mine.undo_button.click()
    idle(qtbot, mine)
    assert [path.read_bytes() for path in songs] == before
    assert _said(mine) == (
        "Put back 2 original files. 3 original files were already back."
        if elsewhere
        else "Put back 5 original files."
    )


@pytest.mark.parametrize("again", [0, 2, 5])
def test_an_undo_after_another_window_undid_all_says_how_the_files_are_now(
    qtbot: Any, songs: list[Path], opened: Callable[..., AutomationService], again: int
) -> None:
    """It said "Put back 5 original files" while the other window had repaired all once more."""

    service = opened()
    ours, mine = _window(qtbot, service)
    audit(qtbot, mine, len(songs))
    mine.apply_button.click()
    idle(qtbot, mine)
    _undo_elsewhere(service, ours, songs)
    if again:
        plan = service.preview_repair_files(songs[:again])
        service.execute_repair_files(songs[:again], confirmation_id=plan["confirmation_id"])
    now = [path.read_bytes() for path in songs]
    mine.undo_button.click()
    idle(qtbot, mine)
    assert [path.read_bytes() for path in songs] == now
    back = f"{len(songs) - again} original files were already back."
    repaired = f"{again} files were put back before and then repaired again. They are repaired now."
    assert _said(mine) == " ".join(
        [*([back] if again < len(songs) else []), *([repaired] if again else [])]
    )
    assert not _claims(mine) and not mine.undo_button.isVisible()


@pytest.mark.parametrize("ending", ["no answer", "failed", "ended elsewhere"])
def test_an_undo_without_a_list_claims_no_undo_of_another_window(
    qtbot: Any,
    songs: list[Path],
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
) -> None:
    service = opened()
    ours, mine = _window(qtbot, service)
    audit(qtbot, mine, len(songs))
    mine.apply_button.click()
    idle(qtbot, mine)
    _undo_elsewhere(service, ours, songs[:3])
    plan = service.preview_repair_files(songs[:1])
    service.execute_repair_files(songs[:1], confirmation_id=plan["confirmation_id"])

    def undo(*_args: Any, **_more: Any) -> dict[str, Any]:
        if ending == "no answer":
            raise desktop_server.DesktopRunUnconfirmed("no answer")
        if ending == "failed":
            raise desktop_server.DesktopServerUnavailable("The run ended.")
        return {"cancelled": True}

    monkeypatch.setattr(_Window, "run_operation", undo)
    mine.undo_button.click()
    idle(qtbot, mine)
    rest = (
        "The background server does not answer. It may have gone on. Look in Activity."
        if ending == "no answer"
        else "2 files could not be put back. Undo tries them again."
    )
    parts = [
        "The repairs of 2 files are undone.",
        "1 file was put back before and then repaired again. It is repaired now.",
        rest,
    ]
    assert _said(mine) == " ".join(parts)
    assert {receipt.path for receipt in mine.adapter._receipts} == set(map(str, songs[3:]))


def test_only_a_later_repair_counts_as_repaired_again() -> None:
    def one(name: str, state: str, hour: int, path: str = "C:/a.mp3") -> engine.JournaledRepair:
        return engine.JournaledRepair(
            name, "duration_header", path, state, datetime(2026, 1, 1, hour, tzinfo=UTC)
        )

    mine = one("mine", "undone", 5)
    for others, expected in (
        ((), False),
        ((one("old", "repaired", 1),), False),
        ((one("new", "undone", 6), one("other song", "repaired", 6, "C:/b.mp3")), False),
        ((one("new", "repaired", 6),), True),
        ((one("new", "unfinished", 6),), None),
    ):
        journaled = {repair.operation_id: repair for repair in (mine, *others)}
        assert engine.repaired_since(journaled, {"mine"}) == {"mine": expected}
    assert engine.repaired_since({}, {"mine"}) == {"mine": None}


def test_a_request_whose_fate_nobody_knows_claims_nothing_of_another_window(
    qtbot: Any,
    songs: list[Path],
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(desktop_server, "_RUN_RECONNECT_SECONDS", 1.0)
    service = opened()
    (ours, mine), (theirs, other) = _window(qtbot, service), _window(qtbot, service)
    for page in (mine, other):
        audit(qtbot, page, len(songs))
    started, finished = threading.Event(), threading.Event()

    def loses(_method: str, operation: str) -> str | None:
        if operation != EXECUTE:
            return None
        started.set()
        finished.wait(30)
        return "request"

    ours.loses = loses
    mine.apply_button.click()
    qtbot.waitUntil(started.is_set, timeout=20_000)
    other.apply_button.click()
    idle(qtbot, other)
    finished.set()
    idle(qtbot, mine)
    assert _claims(other) == theirs.own() and len(theirs.own()) == len(songs) + 2
    assert f"It is not known whether {len(songs)} files were repaired." in _said(mine)
    assert "Look in Activity" in _said(mine)
    assert not _claims(mine) and not mine.undo_button.isVisible() and _ticked(mine) == []


@pytest.mark.parametrize("answer", ["lost once", "interrupted"])
def test_its_own_repairs_are_found_again_by_the_name_of_its_request(
    qtbot: Any,
    songs: list[Path],
    opened: Callable[..., AutomationService],
    answer: str,
) -> None:
    service = opened()
    before = [path.read_bytes() for path in songs]
    ours, mine = _window(qtbot, service)
    audit(qtbot, mine, len(songs))
    real = ours.get
    if answer == "lost once":
        ours.loses = lambda method, operation: (
            "answer" if (method, operation) == ("POST", EXECUTE) else None
        )
    else:
        # The server ended in the middle and left its run without a list; the journals know.
        def cut(run_id: str, **more: Any) -> dict[str, Any]:
            document = real(run_id, **more)
            if document["operation"] != EXECUTE or document["status"] != "completed":
                return document
            return {**document, "status": "interrupted", "result": None}

        ours.get = cut  # type: ignore[method-assign]
    mine.apply_button.click()
    idle(qtbot, mine)
    assert f"Repaired {len(songs)} files." in _said(mine), _said(mine)
    assert _claims(mine) == ours.own() and len(ours.own()) == len(songs) + 2
    mine.undo_button.click()
    idle(qtbot, mine)
    assert [path.read_bytes() for path in songs] == before


def test_a_refused_request_does_not_ask_the_journals(
    qtbot: Any,
    songs: list[Path],
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = opened()
    _ours, mine = _window(qtbot, service)
    audit(qtbot, mine, len(songs))
    asked: list[Any] = []

    def refuse(*_args: Any, **_more: Any) -> Any:
        raise ValueError("Not now.")

    monkeypatch.setattr(engine.RepairFiles, "execute", refuse)
    monkeypatch.setattr(engine, "journaled_repairs", lambda *args, **_more: asked.append(args))
    mine.apply_button.click()
    idle(qtbot, mine)
    assert "Not now." in _said(mine) and asked == [] and not mine.undo_button.isVisible()


def test_the_journals_keep_the_name_of_the_run(
    songs: list[Path], opened: Callable[..., AutomationService]
) -> None:
    service, name = opened(), "ab" * 16
    plan = service.preview_repair_files(songs)
    with pytest.raises(ValueError, match="32 lowercase hex"):
        service.execute_repair_files(
            songs, confirmation_id=plan["confirmation_id"], operation_run_id="mine"
        )
    done = service.execute_repair_files(
        songs, confirmation_id=plan["confirmation_id"], operation_run_id=name
    )
    receipts = set(done["undo"]["arguments"]["operation_ids"])
    journaled = engine.journaled_repairs(service, songs, run_id=name)
    assert set(journaled) == receipts, (journaled, done)
    assert engine.journaled_repairs(service, songs, run_id="cd" * 16) == {}
    assert set(engine.journaled_repairs(service, songs)) == receipts


def test_the_route_of_named_requests_takes_the_tool_and_nothing_else(
    songs: list[Path],
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.automation import writer_permit

    service, name = opened(), "ef" * 16

    class Permit:
        holder, acquired_count = "synthetic:1:writer", 3

        def __call__(self) -> bool:
            return True

        def holds_lease_in(self, _connection: Any) -> bool:
            return True

    monkeypatch.setattr(writer_permit.WriterPermit, "admit", lambda _service: Permit())
    arguments = {"paths": [str(path) for path in songs]}
    with pytest.raises(ValueError, match="outside the desktop"):
        service.submit_desktop_review_run(
            "audio.rebuild_flac.execute", arguments, request_id=name, writer_acquisition=3
        )
    with pytest.raises(ValueError, match="program that writes changed"):
        service.submit_desktop_review_run(
            "audio.repair_files.preview", arguments, request_id=name, writer_acquisition=2
        )
    run = service.submit_desktop_review_run(
        "audio.repair_files.preview", arguments, request_id=name, writer_acquisition=3
    )
    ended = service.get_operation_run(name, wait_seconds=60)
    assert run["run_id"] == name and ended["status"] == "completed"
    # Only Review can say that its write never began; this run makes no claim about it.
    assert "review_before_write" not in ended["progress"]


def test_a_named_run_never_goes_out_without_its_name() -> None:
    """A call without ``progress``, or of an operation that the route doesn't take, dropped the
    name in silence and went out as a plain request."""

    def sent(*_args: Any, **_more: Any) -> None:
        pytest.fail("It must not be sent.")

    class Local:
        def undo_repair_files(
            self, operation_ids: list[str], *, progress: Any = None, operation_run_id: Any = None
        ) -> None: ...

        def undo_lossless_repairs(
            self, repair_ids: list[str], *, progress: Any = None, operation_run_id: Any = None
        ) -> None: ...

    server: Any = SimpleNamespace(call=sent, run_operation=sent)
    tools: Any = ToolServerService(Local(), server)  # type: ignore[arg-type]
    name, progress = "ab" * 16, lambda *_: None
    for call in (
        lambda: tools.undo_repair_files(["a"]),
        lambda: tools.undo_repair_files(["a"], operation_run_id=name),
        lambda: tools.undo_lossless_repairs(["a"], operation_run_id=name),
        lambda: tools.undo_lossless_repairs(["a"], operation_run_id=name, progress=progress),
    ):
        with pytest.raises(RuntimeError, match="named run"):
            call()
    with pytest.raises(RuntimeError, match="identified request"):
        object.__new__(DesktopServer).run_operation(EXECUTE, {}, progress=progress, request_id=name)


def test_every_operation_with_a_named_request_is_a_run() -> None:
    from beatneat.automation.desktop_versions import DESKTOP_TOOL_REQUESTS
    from beatneat.automation.runs import RUN_SPECS

    assert set(RUN_SPECS) >= DESKTOP_TOOL_REQUESTS

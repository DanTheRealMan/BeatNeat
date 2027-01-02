"""0.9.13: ``library.moved_folder.*`` on every interface, with a made-up music folder."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.moved_folder_world import SONGS, World, moved_folder_world

from beatneat import cli
from beatneat.application import moved_folder_takeover
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.moved_folder_operations import MOVED_FOLDER_CATALOG
from beatneat.automation.runs import RUN_SPECS
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.moved_folder_rows import carry_songs
from beatneat.db.repositories import RootRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.scope import ScanRoot

pytestmark = pytest.mark.allow_loopback

HEADERS = {"Authorization": "Bearer folder-token"}
MOVED, BASE = "library.moved_folder.", "/v1/library/moved-folder/"
READING = ("find", "status")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with moved_folder_world(tmp_path) as made:
        for number, name in enumerate(SONGS):
            made.write(name, hertz=440 + 100 * number)
        made.scan()
        made.remember(*SONGS)
        with made.service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(made.old), available=True)
        yield made


@pytest.fixture
def web(world: World) -> TestClient:
    return TestClient(create_api_app(world.service, api_token="folder-token"), headers=HEADERS)


def _tool(world: World, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(create_mcp_server(world.service)) as client:
            return await client.call_tool("library_moved_folder_" + name, arguments)

    result = asyncio.run(call())
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def _http(web: TestClient, name: str, arguments: dict[str, Any]) -> Any:
    path = BASE + name.replace(".", "/")
    answer = web.get(path, params=arguments) if name in READING else web.post(path, json=arguments)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_only_the_person_can_say_the_old_folder_is_gone(world: World, web: TestClient) -> None:
    from tests.unit.automation.test_ai_app_limits import _refused

    service = world.service
    service.update_ai_app_access(True)
    world.move()
    asked = {"move_id": world.compare().move_id, "old_folder_is_gone": True}
    preview = _http(web, "takeover.preview", asked)
    confirmed = {**asked, "confirmation_id": preview["confirmation_id"]}
    for name, arguments in (("takeover.preview", asked), ("takeover.execute", confirmed)):
        operation = MOVED + name
        refusal = service.ai_app_refusal(operation, arguments)
        assert refusal and "BeatNeat" in refusal
        assert (
            _refused(service, "library_moved_folder_" + name.replace(".", "_"), arguments)
            == refusal
        )
        generic = {"operation": operation, "arguments": arguments}
        assert _refused(service, "operation_call", generic) == refusal
        assert service.ai_app_refusal("operations.runs.submit", generic) == refusal
        assert service._ai_app_run_problem(operation, "mcp", arguments) == refusal
        assert service._ai_app_run_problem(operation, "http", arguments) is None
    assert _http(web, "takeover.execute", confirmed)["state"] == "taken"


def test_http_mcp_and_the_generic_call_agree(world: World, web: TestClient) -> None:
    world.move()
    (world.new / SONGS[2]).write_bytes(b"another song")

    def all_say(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        answers = [
            dict(world.service.invoke(MOVED + name, arguments)),
            _http(web, name, arguments),
            _tool(world, name.replace(".", "_"), arguments),
        ]
        if name == "compare":
            assert all(answer.pop("compared_at") for answer in answers)
        assert answers[0] == answers[1] == answers[2]
        return dict(answers[0])

    (missing,) = all_say("find", {})["folders"]
    assert (missing["folder"], missing["state"]) == (str(world.old), "gone")
    asked = {"old_folder": str(world.old), "new_folder": str(world.new)}
    moved = all_say("compare", asked)
    assert moved["state"] == "compared" and moved["old_place"] == "gone"
    assert {name: moved["counts"][name] for name in ("same", "changed")} == {
        "same": 2,
        "changed": 1,
    }
    this = {"move_id": moved["move_id"]}
    assert [move["move_id"] for move in all_say("status", {})["moves"]] == [moved["move_id"]]
    assert all_say("status", this)["moves"][0]["counts"] == moved["counts"]
    (left,) = all_say("songs", this)["songs"]
    assert (left["old_path"], left["outcome"], left["taken"]) == (
        str(world.old / SONGS[2]),
        "changed",
        False,
    )
    first = all_say("songs", {**this, "outcomes": ["same"], "limit": 1})
    assert first["next_after"] == first["songs"][0]["record_id"]
    rest = all_say(
        "songs", {**this, "outcomes": ["same"], "limit": 1, "after": first["next_after"]}
    )
    assert rest["songs"][0]["record_id"] > first["next_after"]

    preview = all_say("takeover.preview", this)
    assert preview["can_take_over"] and (preview["songs"], preview["blockers"]) == (2, [])
    assert preview["saved_folders"] == [{"before": str(world.old), "after": str(world.new)}]
    confirmed = {**this, "confirmation_id": preview["confirmation_id"]}
    done = _http(web, "takeover.execute", confirmed)
    assert (done["state"], done["taken"], done["left_out"]) == ("taken", 2, 1)
    assert done["left_out_songs"][0]["path"] == str(world.old / SONGS[2])
    assert Path(done["backup"]["path"]).is_file()
    # The same call again: an answer that got lost is given once more.
    assert _tool(world, "takeover_execute", confirmed) == done

    undo = all_say("undo.preview", this)
    assert undo["can_undo"] and undo["changed_songs"] == []
    back = _tool(world, "undo_execute", {**this, "confirmation_id": undo["confirmation_id"]})
    assert back["state"] == "undone"
    assert world.row(world.old / SONGS[0])["status"] == "ok"


def test_the_command_line(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.move()
    paths = world.service.paths
    world.service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    def call(name: str, **arguments: Any) -> dict[str, Any]:
        asked = ["automation", "call", MOVED + name, "--input", json.dumps(arguments)]
        assert main(asked) == 0
        answer: dict[str, Any] = json.loads(capsys.readouterr().out)
        return answer

    moved = call("compare", old_folder=str(world.old), new_folder=str(world.new))
    preview = call("takeover.preview", move_id=moved["move_id"])
    done = call(
        "takeover.execute", move_id=moved["move_id"], confirmation_id=preview["confirmation_id"]
    )
    assert done["taken"] == len(SONGS)


def test_a_comparison_can_be_dropped(world: World, web: TestClient) -> None:
    world.move()
    asked = {"old_folder": str(world.old), "new_folder": str(world.new)}
    moved = _http(web, "compare", asked)
    assert _tool(world, "forget", {"move_id": moved["move_id"]}) == {"forgotten": True}
    assert world.service.invoke(MOVED + "status", {})["moves"] == []


def test_what_is_refused(world: World, web: TestClient) -> None:
    same = {"old_folder": str(world.old), "new_folder": str(world.old)}
    answer = web.post(BASE + "compare", json=same)
    assert answer.status_code == 400, answer.text
    assert web.post(BASE + "compare", json={**same, "depth": "deep"}).status_code == 422
    assert web.post(BASE + "takeover/preview", json={"move_id": "0" * 32}).status_code == 400
    with pytest.raises(ValueError, match="`depth`"):
        world.service.invoke(MOVED + "compare", {**same, "depth": "deep"})
    with pytest.raises(ValueError, match="`outcomes`"):
        world.service.invoke(MOVED + "songs", {"move_id": "0" * 32, "outcomes": ["nope"]})


def test_only_the_program_with_write_access_saves(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.move()
    asked = {"old_folder": str(world.old), "new_folder": str(world.new)}
    monkeypatch.setattr(world.service, "derived_writes_allowed", lambda: False)
    with pytest.raises((ValueError, WriterLeaseUnavailableError)):
        world.service.invoke(MOVED + "compare", asked)
    assert world.service.invoke(MOVED + "status", {})["moves"] == []


def test_a_run_shows_its_progress(world: World) -> None:
    world.move()
    asked = {"old_folder": str(world.old), "new_folder": str(world.new)}
    run = world.service.submit_operation_run(MOVED + "compare", asked)
    done = world.service.get_operation_run(run["run_id"], wait_seconds=60)
    assert done["status"] == "completed", done
    assert done["result"]["counts"]["same"] == 3
    assert (done["progress"]["done"], done["progress"]["total"]) == (3, 3)


def test_every_operation_is_known_everywhere_it_must_be() -> None:
    names = {name for name, _summary, _flags in MOVED_FOLDER_CATALOG}
    assert {name for name in names if name in RUN_SPECS} == {
        MOVED + "compare",
        MOVED + "takeover.execute",
        MOVED + "undo.execute",
    }


def test_every_interface_hears_about_the_long_change(
    world: World, web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While a takeover is in its one long transaction, another write is told at once what goes on
    and how long to wait. Reads, the run's own progress and its Cancel go on working."""

    world.move()
    service = world.service
    lease = cli._start_writer_lease(service, "automation API server", "automation api")
    before = service.invoke("library.roots.list", {})
    middle, go_on = threading.Event(), threading.Event()

    def carry(*values: Any, **more: Any) -> None:
        middle.set()
        assert go_on.wait(60)
        carry_songs(*values, **more)

    monkeypatch.setattr(moved_folder_takeover, "carry_songs", carry)
    try:
        folders = {"old_folder": str(world.old), "new_folder": str(world.new)}
        move = _http(web, "compare", folders)["move_id"]
        preview = _http(web, "takeover.preview", {"move_id": move})
        asked = {"move_id": move, "confirmation_id": preview["confirmation_id"]}
        service.operation_runs.background = True
        run = service.submit_operation_run(MOVED + "takeover.execute", asked)["run_id"]
        assert middle.wait(60)
        began = time.monotonic()
        for name, values in (
            ("settings.update", {"changes": {"default_recursive": False}}),
            ("library.roots.add", {"path": str(world.new)}),
        ):
            refused = web.post(f"/v1/operations/{name}", json={"arguments": values})
            assert refused.status_code == 503, refused.text
            told = refused.json()["detail"]
            assert told["error"] == "writer_busy" and "moved music folder" in told["message"]
            assert int(refused.headers["Retry-After"]) >= 1
        with pytest.raises(Exception, match="moved music folder"):
            service.update_settings({"default_recursive": False})
        assert service.invoke("library.roots.list", {}) == before
        assert service.get_operation_run(run)["status"] == "running"
        assert time.monotonic() - began < 5
        cancelled = threading.Thread(target=service.cancel_operation_run, args=(run,))
        cancelled.start()
        time.sleep(0.5)
        go_on.set()
        cancelled.join(60)
        assert service.get_operation_run(run, wait_seconds=60)["status"] == "cancelled"
        assert service.invoke("library.roots.list", {}) == before
        added = web.post("/v1/operations/library.roots.add", json={"arguments": values})
        assert added.status_code == 200
    finally:
        go_on.set()
        lease.stop()

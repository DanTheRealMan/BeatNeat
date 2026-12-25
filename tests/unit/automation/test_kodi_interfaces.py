"""Kodi's operations across the service, HTTP, MCP and the CLI; one preview with JRiver; health
and Home (0.8.63)."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.fake_kodi import FakeKodi, history_of
from tests.fake_mcws import FakeMCWS

from beatneat.application.home_status import HomeProviderHealth, ProviderHealth
from beatneat.application.jriver_follow_up import JRiverFollowUp
from beatneat.application.kodi_follow_up import KodiFollowUp, ScanTiming
from beatneat.application.media_server_health import (
    MediaServerHealth,
    read_media_server_health,
)
from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.jriver_operations import (
    JRiverOperations,
    history_copy_schedule,
    retry_schedule,
)
from beatneat.automation.kodi_operations import KodiOperations
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.media_server_programs import MediaServerPrograms
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.providers import media_server_jriver, media_server_kodi
from beatneat.providers.media_server_jriver import encode_jriver_credential
from beatneat.ui.home_configuration import _media_rows
from beatneat.ui.media_servers_page import CheckControls

pytestmark = pytest.mark.allow_loopback
SERVER_ROOT = "smb://nas/Music"
FAST = ScanTiming(idle=3.0, start=0.2, finish=3.0, appear=0.5, poll=0.02)
OPERATIONS = {
    "media_servers.kodi.test": ("GET", "/v1/media-servers/kodi/test"),
    "media_servers.kodi.check": ("GET", "/v1/media-servers/kodi/check"),
    "media_servers.kodi.clean.preview": ("POST", "/v1/media-servers/kodi/clean/preview"),
    "media_servers.kodi.clean": ("POST", "/v1/media-servers/kodi/clean"),
    "media_servers.kodi.covers.preview": ("POST", "/v1/media-servers/kodi/covers/preview"),
    "media_servers.kodi.covers.refresh": ("POST", "/v1/media-servers/kodi/covers/refresh"),
}


class Password:
    def resolve(self, reference: str) -> str:
        if "jriver" in reference:
            return encode_jriver_credential("mp3cleaner", "test-password")
        return "test-password"


def test_every_kodi_operation_has_a_route_a_tool_and_its_flags() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    for name, route in OPERATIONS.items():
        assert name in catalog and name in tools, name
        assert " ".join(route) in routes[name], name
        assert catalog[name].group == "media servers"
        assert catalog[name].uses_network, name
        assert not catalog[name].mutates_media, name
    for name in ("media_servers.kodi.test", "media_servers.kodi.check"):
        assert not catalog[name].mutates_database, name
    for name in ("media_servers.kodi.clean", "media_servers.kodi.covers.refresh"):
        assert catalog[name].confirmation == "preview_id", name
        assert RUN_SPECS[name].stop == "between_items" and RUN_SPECS[name].resume_after_stop
    assert RUN_SPECS["media_servers.kodi.check"].stop == "between_items"
    # The shared operations name Kodi too.
    for name in ("media_servers.waiting.preview", "media_servers.waiting.send"):
        assert "Kodi" in catalog[name].summary, name


def test_no_setting_key_or_operation_id_reaches_the_kodi_user_text() -> None:
    from beatneat.ui.setting_details import SETTING_DETAILS

    for key in (
        "media_server_kodi",
        "kodi_update_mode",
        "kodi_scan_old_folders",
        "kodi_carry_history",
        "kodi_rating_field",
        "kodi_clean",
        "kodi_refresh_covers",
    ):
        for sentence in SETTING_DETAILS[key].texts():
            assert "_" not in sentence.replace("\\\\", ""), (key, sentence)
            assert "media_servers." not in sentence and "userrating" not in sentence, sentence


@pytest.fixture
def programs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path]]:
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_FIELD_WRITE_BUILDS", frozenset({(34, 0, 31)})
    )
    # 0.8.64 (bus 0120): and the put-back of JRiver's own tag values after a file is read again.
    monkeypatch.setattr(media_server_jriver, "VERIFIED_TAG_FIELD_BUILDS", frozenset({(34, 0, 31)}))
    kodi, jriver = FakeKodi().start(), FakeMCWS().start()
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    values: dict[str, Any] = {
        "media_server_kodi": [
            {
                "enabled": True,
                "url": kodi.url,
                "username": "kodi",
                "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
            }
        ],
        "media_server_jriver": {
            "enabled": True,
            "url": jriver.url,
            "mappings": [{"local_root": str(local), "server_root": r"M:\Music"}],
        },
    }

    def settings() -> UserSettings:
        return UserSettings.model_validate(values)

    kodi_operations = KodiOperations(
        factory,
        settings,
        health_data_directory=tmp_path,
        follow_up=KodiFollowUp(
            factory,
            settings,
            credentials=Password(),
            pace=lambda _per_second: None,
            folder_exists=lambda _path: False,
            timing=FAST,
        ),
    )
    jriver_operations = JRiverOperations(
        factory,
        settings,
        health_data_directory=tmp_path,
        follow_up=JRiverFollowUp(
            factory,
            settings,
            credentials=Password(),
            pace=lambda _per_second: None,
            # 0.8.64 (bus 0120): the synthetic receipt's write moved the file and set its title
            # (a receipt without a record would be unknown: a reported line, no import).
            fields_set=lambda _receipt: {str(local / "B" / "01.mp3"): frozenset({"title"})},
            file_identity=lambda _path: None,
        ),
    )
    moves = {"a" * 32: ((str(local / "A" / "01.mp3"), str(local / "B" / "01.mp3")),)}

    class Refresh:
        def any_integration_enabled(self) -> bool:
            return True

        def refresh_changes(self, _changes: Any) -> dict[str, Any]:
            return {}

        def check_lidarr(self, _roots: Any) -> dict[str, Any]:
            return {"status": "disabled"}

        def preview_changes(self, _changes: Any) -> Any:
            raise AssertionError

    def changes(operation: str) -> list[tuple[str, str]]:
        old, new = moves[operation][0]
        return [(old, "deleted"), (new, "created")]

    flow = MediaServerOperations(
        Refresh(),  # type: ignore[arg-type]
        changes,
        read_moves=lambda operation: (changes(operation), moves[operation]),
        jriver=jriver_operations,
        kodi=kodi_operations,
    )
    try:
        yield kodi, jriver, flow, values, tmp_path
    finally:
        engine.dispose()
        kodi.close()
        jriver.close()


def test_one_preview_covers_jriver_and_kodi_and_one_send_does_both(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, jriver, flow, values, tmp_path = programs
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", userrating=8, playcount=37)
    kodi.library.move_on_disk(SERVER_ROOT + "/A/01.mp3", SERVER_ROOT + "/B/01.mp3")
    key = jriver.add(r"M:\Music\A\01.mp3", rating=4, plays=37)
    report = flow.refresh_receipts(["a" * 32], automatic=True)
    assert report["servers"]["kodi"]["status"] == "waiting"
    assert report["servers"]["jriver"]["status"] == "waiting"
    shared = flow.programs
    waiting = shared.waiting()["servers"]
    assert waiting["kodi"]["change_count"] == 1 and waiting["jriver"]["change_count"] == 1
    preview = shared.preview()
    assert preview["servers"] == ["jriver", "kodi"]
    assert {line["server"] for line in preview["lines"]} == {"jriver", "kodi"}
    seen: list[tuple[int, int]] = []
    sent = shared.send(
        preview["confirmation_id"], progress=lambda done, total, _label: seen.append((done, total))
    )
    assert sent["status"] == "completed", sent
    assert history_of(kodi.library.by_file(SERVER_ROOT + "/B/01.mp3")) == (8, 37, "")
    assert jriver.entries[key].filename == r"M:\Music\B\01.mp3"
    assert seen[-1][0] == seen[-1][1] == preview_count(preview)
    # Undo goes to each follow-up's own program.
    for item in sent["follow_ups"]:
        assert shared.undo(item["follow_up_id"])["status"] in {"undone", "partial"}
    assert kodi.violations == [] and jriver.violations == []
    (_jriver_health, kodi_health) = read_media_server_health(
        UserSettings.model_validate(values), tmp_path
    )
    assert kodi_health.label == "Kodi" and kodi_health.state == "clear"


def preview_count(preview: dict[str, Any]) -> int:
    return sum(1 for line in preview["lines"] if line["action"] != "report")


def test_a_preview_can_name_one_program(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, jriver, flow, _values, _tmp = programs
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", playcount=2)
    jriver.add(r"M:\Music\A\01.mp3", plays=2)
    flow.refresh_receipts(["a" * 32], automatic=True)
    preview = flow.programs.preview(server="kodi")
    assert preview["servers"] == ["kodi"] and preview["server"] == "kodi"
    assert all("server" not in line or line["server"] == "kodi" for line in preview["lines"])
    with pytest.raises(ValueError):
        flow.programs.preview(server="plex")


def test_the_history_copy_covers_both_programs(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, _jriver, flow, _values, _tmp = programs
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", playcount=2)
    result = flow.programs.copy_history()
    assert result["status"] == "completed"
    assert set(result["servers"]) == {"jriver", "kodi"}


def test_with_each_apply_kodi_is_sent_with_the_write(
    monkeypatch: pytest.MonkeyPatch,
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, _jriver, flow, values, _tmp = programs
    monkeypatch.setattr(
        media_server_kodi, "VERIFIED_AUTOMATIC_BUILDS", frozenset({("21.3", "13.5.0")})
    )
    values["kodi_update_mode"] = "with_apply"
    values["media_server_jriver"]["enabled"] = False
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", userrating=5, playcount=4)
    kodi.library.move_on_disk(SERVER_ROOT + "/A/01.mp3", SERVER_ROOT + "/B/01.mp3")
    report = flow.refresh_receipts(["a" * 32], automatic=True)
    assert report["servers"]["kodi"]["sent"]["status"] == "completed"
    assert history_of(kodi.library.by_file(SERVER_ROOT + "/B/01.mp3")) == (5, 4, "")
    assert "jriver" not in report["servers"]


def test_a_closed_kodi_never_interferes_with_the_write(
    monkeypatch: pytest.MonkeyPatch,
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, _jriver, flow, values, tmp_path = programs
    monkeypatch.setattr(
        media_server_kodi, "VERIFIED_AUTOMATIC_BUILDS", frozenset({("21.3", "13.5.0")})
    )
    values["kodi_update_mode"] = "with_apply"
    values["media_server_jriver"]["enabled"] = False
    kodi.close()
    report = flow.refresh_receipts(["a" * 32], automatic=True)
    assert report["servers"]["kodi"]["sent"]["status"] == "waiting"
    (health,) = read_media_server_health(UserSettings.model_validate(values), tmp_path)
    assert health.state == "not_answering"
    row = _home_rows(health)[0]
    assert row.need == "Kodi is not answering" and row.failing


@pytest.mark.parametrize(
    ("state", "need", "tone"),
    [
        ("waiting", "Kodi: 3 changes waiting", "attention"),
        ("startup_scan", "Turn off Kodi's Update library on startup", "attention"),
        ("version_not_tested", "Kodi 23.0 has not been tested with BeatNeat yet", "attention"),
        ("shared_library", "", "ok"),
        ("clear", "", "ok"),
    ],
)
def test_home_names_every_kodi_state_plainly(state: str, need: str, tone: str) -> None:
    row = _home_rows(MediaServerHealth("Kodi", state, datetime.now(UTC), 3, "23.0"))[0]
    assert (row.need, row.tone) == (need, tone)


def _home_rows(health: MediaServerHealth) -> list[Any]:
    providers = HomeProviderHealth(
        musicbrainz=ProviderHealth("off"), plex=ProviderHealth("off"), other_servers=(health,)
    )
    rows: list[Any] = []
    _media_rows(rows, providers, 0, datetime.now(UTC))
    return [row for row in rows if row.label == "Kodi"]


@pytest.mark.parametrize("server", ["jriver", "kodi"])
@pytest.mark.parametrize(
    "when", ["last_entry", "paused", "second_client", "rollback", "cut_off", "cancel_then_exit"]
)
def test_send_run_cancel_keeps_only_the_sent_changes(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
    monkeypatch: pytest.MonkeyPatch,
    server: str,
    when: str,
) -> None:
    kodi, jriver, flow, values, root = programs
    values["media_server_jriver"]["enabled"] = server == "jriver"
    values["media_server_kodi"][0]["enabled"] = server == "kodi"
    operations = flow.programs._program(server)
    follow_up = operations.follow_up
    moves = []
    jriver_keys = []
    for name in ("01.mp3", "02.mp3"):
        old, new = str(root / "Music" / "A" / name), str(root / "Music" / "B" / name)
        moves.append((old, new))
        kodi.library.add(f"{SERVER_ROOT}/A/{name}", userrating=8, playcount=37)
        kodi.library.move_on_disk(f"{SERVER_ROOT}/A/{name}", f"{SERVER_ROOT}/B/{name}")
        jriver_keys.append(jriver.add(rf"M:\Music\A\{name}", rating=4, plays=37))
    changes = [
        (path, status)
        for old, new in moves
        for path, status in ((old, "deleted"), (new, "created"))
    ]
    if isinstance(follow_up, KodiFollowUp):
        follow_up.queue({"a" * 32: (changes, moves, False)})
    else:
        follow_up.queue({"a" * 32: (changes, moves)})
    preview = flow.programs.preview(server=server)
    follow_up_id = preview["follow_up_ids"][0]
    lines = preview_count(preview)
    started = threading.Event()
    release = threading.Event()
    append = follow_up.journal.append
    applied_count = 0

    def stop_at_safe_point(*args: Any, **kwargs: Any) -> Any:
        nonlocal applied_count
        event = append(*args, **kwargs)
        if event.event_type == "ENTRY_APPLIED":
            applied_count += 1
            if when in {"cut_off", "cancel_then_exit"} and "after" in event.details:
                raise RuntimeError("simulated process exit")
            if (when == "last_entry" and applied_count == lines) or (
                when != "last_entry" and not started.is_set() and "after" in event.details
            ):
                started.set()
                assert release.wait(10), "The test did not release the fake send."
        return event

    monkeypatch.setattr(follow_up.journal, "append", stop_at_safe_point)
    database = root / "inventory.sqlite3"
    engine = create_database(database)
    paths = AppPaths(root, root / "cache", root / "logs", database)
    actor = AutomationService(
        paths=paths, engine=engine, session_factory=create_session_factory(engine)
    )
    observer = AutomationService(
        paths=paths, engine=engine, session_factory=create_session_factory(engine)
    )
    actor.media_server_operations = flow
    observer.media_server_operations = flow
    actor.operation_runs.serve()
    cancelling = threading.Event()
    commit = threading.Event()
    update = OperationRunRepository.update

    def hold_cancel(repository: OperationRunRepository, key: str, **fields: Any) -> None:
        update(repository, key, **fields)
        if fields.get("status") == "cancelled":
            cancelling.set()
            assert commit.wait(10), "The test did not release the cancellation."
            if when == "rollback":
                raise RuntimeError("simulated cancellation commit failure")

    def wait_for(status: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = actor.get_operation_run(run_id, wait_seconds=0.05)
            if result["status"] == status:
                return result
            if result["status"] in {"failed", "completed", "cancelled"}:
                break
        pytest.fail(f"Run did not reach {status}: {actor.get_operation_run(run_id)}")

    try:
        operation = "media_servers.waiting.send"
        arguments = {"confirmation_id": preview["confirmation_id"]}
        if when in {"cut_off", "cancel_then_exit"}:
            run_id = "c" * 32
            with engine.begin() as connection:
                repository = OperationRunRepository(connection)
                now = datetime.now(UTC).isoformat()
                repository.insert(
                    run_id=run_id,
                    operation=operation,
                    lane=None,
                    status="queued",
                    transport="http",
                    arguments=arguments,
                    items=[],
                    owner=f"{socket.gethostname()}:expired",
                    owner_process_id=9999,
                    progress={},
                    now=now,
                )
                repository.update(run_id, status="running", started_at=now)
            monkeypatch.setattr(observer.operation_runs, "_process_exists", lambda _pid: False)
            monkeypatch.setattr(actor.operation_runs, "_process_exists", lambda _pid: False)
            with pytest.raises(RuntimeError, match="simulated process exit"):
                flow.programs.send(arguments["confirmation_id"])
            assert follow_up.journal.entry(follow_up_id).state == "ENTRY_APPLIED"
            if when == "cancel_then_exit":
                with engine.begin() as connection:
                    repository = OperationRunRepository(connection)
                    assert repository.request_control(run_id, "cancel", segment=1)
                observer.operation_runs.recover_interrupted()
                cancelled = observer.get_operation_run(run_id)
            else:
                cancelled = observer.cancel_operation_run(run_id)
                assert cancelled["result"]["cancelled_run_id"] == run_id
            assert cancelled["status"] == "cancelled"
        else:
            run_id = actor.submit_operation_run(operation, arguments)["run_id"]
            assert started.wait(10)
            if when == "paused":
                actor.pause_operation_run(run_id)
                release.set()
                paused = wait_for("paused")
                observer.cancel_operation_run(run_id, paused_segment=paused["segment"])
            elif when in {"second_client", "rollback"}:
                monkeypatch.setattr(OperationRunRepository, "update", hold_cancel)
                actor.pause_operation_run(run_id)
                observer.cancel_operation_run(run_id)
                release.set()
                assert cancelling.wait(10)
                # The send and its waiting list share a transaction. Until it commits,
                # neither client can publish a cancellation or its Undo receipt.
                assert flow.programs.waiting()["servers"][server]["items"]
                for client in (observer, actor):
                    pending = client.get_operation_run(run_id)
                    assert pending["status"] == "running"
                    assert pending["control"] == "cancel"
                    assert pending["result"] is None and pending["finished_at"] is None
                    assert not pending["segments"]
                    (listed,) = client.list_operation_runs(operation=operation)["runs"]
                    assert listed["status"] == "running"
                assert not actor.operation_runs.wait_live(run_id, 0)
                commit.set()
                if when == "rollback":
                    failed = wait_for("failed")
                    assert failed["result"] is None
                    assert [s["status"] for s in failed["segments"]] == ["failed"]
                    assert flow.programs.waiting()["servers"][server]["items"]
                    return
            else:
                actor.cancel_operation_run(run_id)
                release.set()
            cancelled = wait_for("cancelled")

        assert cancelled["result"]["sent_count"] == applied_count
        assert cancelled["result"]["not_sent_count"] == lines - applied_count
        assert not flow.programs.waiting()["servers"][server]["items"]
        with pytest.raises(ValueError, match="cancelled"):
            actor.resume_operation_run(run_id)
        if server == "jriver":
            for old, _new in moves:
                file = Path(old)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
        undone = actor.undo_media_server_follow_up(follow_up_id)
        assert undone["undone_count"] == (2 if when == "last_entry" else 1)
        if server == "jriver":
            assert jriver.entries[jriver_keys[0]].filename == r"M:\Music\A\01.mp3"
        else:
            assert history_of(kodi.library.by_file(f"{SERVER_ROOT}/B/01.mp3")) == (0, 0, "")
    finally:
        release.set()
        commit.set()
        actor.operation_runs.stop()
        observer.close()
        actor.close()


def test_continue_keeps_the_shared_confirmation_after_it_would_expire(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kodi, jriver, flow, _values, _root = programs
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", playcount=3)
    kodi.library.move_on_disk(SERVER_ROOT + "/A/01.mp3", SERVER_ROOT + "/B/01.mp3")
    jriver.add(r"M:\Music\A\01.mp3", plays=3)
    flow.refresh_receipts(["a" * 32], automatic=False)
    shared = flow.programs
    preview = shared.preview()
    confirmation = preview["confirmation_id"]
    done = 0

    def progress(count: int, _total: int, _label: str) -> None:
        nonlocal done
        done = count

    paused = shared.send(confirmation, progress=progress, is_cancelled=lambda: done >= 1)
    assert paused["status"] == "paused"
    assert jriver.changes == 1 and not kodi.calls("AudioLibrary.SetSongDetails")
    for server in ("jriver", "kodi"):
        follow_up = shared._program(server).follow_up
        monkeypatch.setattr(follow_up, "_clock", lambda: datetime.now(UTC) + timedelta(hours=2))

    finished = shared.send(confirmation, continuing=True)
    assert finished["status"] == "completed"
    assert finished["done_count"] == preview_count(preview)
    assert jriver.changes == 1
    assert len(kodi.calls("AudioLibrary.SetSongDetails")) == 1


def test_the_schedules_follow_kodi_too() -> None:
    on = UserSettings.model_validate({"media_server_kodi": [{"enabled": True}]})
    assert history_copy_schedule(on).schedule == "daily"
    assert retry_schedule(on).schedule == "hourly"
    assert MediaServerPrograms(None, None).waiting() == {"servers": {}}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-kodi")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def test_the_kodi_routes_reach_the_service(service: AutomationService) -> None:
    client = TestClient(create_api_app(service, api_token="kodi-token"))
    headers = {"Authorization": "Bearer kodi-token"}
    waiting = client.get("/v1/media-servers/waiting", headers=headers)
    assert waiting.status_code == 200
    assert waiting.json()["servers"]["kodi"]["status"] == "not_configured"
    test = client.get("/v1/media-servers/kodi/test", headers=headers)
    assert test.status_code == 200 and test.json()["status"] == "not_configured"
    clean = client.post("/v1/media-servers/kodi/clean/preview", headers=headers, json={})
    assert clean.status_code == 200 and clean.json()["status"] == "refused"
    refused = client.post(
        "/v1/media-servers/kodi/clean", headers=headers, json={"confirmation_id": "f" * 32}
    )
    assert refused.status_code == 400
    preview = client.post(
        "/v1/media-servers/waiting/preview", headers=headers, json={"server": "kodi"}
    )
    assert preview.status_code in {200, 400}
    assert (
        client.post(
            "/v1/media-servers/waiting/preview", headers=headers, json={"server": "plex"}
        ).status_code
        == 422
    )
    assert service.invoke("media_servers.kodi.test", {})["status"] == "not_configured"


def test_continue_of_a_cut_off_kodi_batch_reaches_it_through_the_shared_send(
    programs: tuple[FakeKodi, FakeMCWS, MediaServerOperations, dict[str, Any], Path],
) -> None:
    kodi, _jriver, flow, _values, _tmp = programs
    kodi.library.add(SERVER_ROOT + "/A/01.mp3", userrating=7, playcount=3)
    kodi.library.move_on_disk(SERVER_ROOT + "/A/01.mp3", SERVER_ROOT + "/B/01.mp3")
    flow.refresh_receipts(["a" * 32], automatic=True)
    preview = flow.programs.preview(server="kodi")
    follow_up = preview["follow_up_ids"][0]
    assert flow.kodi is not None
    engine = flow.kodi.follow_up
    # The process ended right after the first scan (no STOPPED): the run's Continue sends the
    # same confirmation again.
    kodi.library.scan_folder(SERVER_ROOT + "/B")
    engine.journal.append(
        follow_up, engine.devices()[0].scope, "ENTRY_APPLIED", "Scanned.", {"n": 0}
    )
    sent = flow.programs.send(preview["confirmation_id"])
    assert sent["status"] == "completed", sent
    assert history_of(kodi.library.by_file(SERVER_ROOT + "/B/01.mp3")) == (7, 3, "")
    assert kodi.violations == []


def test_kodi_album_cover_files_are_local_and_share_the_cli_contract() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    for verb in ("check", "preview", "execute", "undo"):
        name = f"media_servers.kodi.album_covers.{verb}"
        assert name in catalog and name in tools, name
        assert f"POST /v1/media-servers/kodi/album-covers/{verb}" in routes[name]
        assert not catalog[name].uses_network
        assert catalog[name].mutates_database == (verb != "check")
        assert catalog[name].mutates_media == (verb in {"execute", "undo"})
    assert catalog["media_servers.kodi.album_covers.execute"].confirmation == "preview_id"
    assert catalog["media_servers.kodi.album_covers.undo"].confirmation == "operation_id"


def test_kodi_saved_playlist_repair_has_typed_interfaces_and_local_effects() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    tools = interface_map.mcp_tools_by_operation()
    routes = interface_map.http_routes_by_operation()
    for step in ("preview", "execute"):
        name = f"media_servers.kodi.playlists.repair.{step}"
        assert name in catalog and name in tools
        assert f"POST /v1/media-servers/kodi/playlists/repair/{step}" in routes[name]
        capability = catalog[name]
        assert capability.group == "media servers" and not capability.uses_network
        assert capability.mutates_media is (step == "execute")
        assert capability.mutates_database is (step == "execute")
        assert capability.confirmation == ("preview_id" if step == "execute" else "none")


def test_the_clean_preview_names_every_song_when_it_is_asked_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: the window asks for every song, through the server too, so it is an argument and no
    local control. A caller that doesn't ask gets the first songs and a count, as before."""

    asked: list[dict[str, Any]] = []

    def preview(_self: Any, **options: Any) -> dict[str, Any]:
        asked.append(options)
        return {"status": "nothing_to_clean"}

    monkeypatch.setattr(AutomationService, "preview_kodi_clean", preview)
    engine = create_database(tmp_path / "test.sqlite3")
    try:
        paths = AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "test.sqlite3")
        service = AutomationService(
            paths=paths, engine=engine, session_factory=create_session_factory(engine)
        )
        operation = "media_servers.kodi.clean.preview"
        service.invoke(operation, {"device": "Den"})
        assert asked[0].get("every_song") is False
        with pytest.raises(ValueError, match="every_song"):
            service.invoke(operation, {"device": "Den", "every_song": "yes"})
        controls = CheckControls(lambda *_: None, lambda: False)
        service.invoke(operation, {"device": "Den", "every_song": True}, controls=controls)
        assert asked[1].keys() == {"device", "every_song", "is_cancelled", "progress"}
        assert asked[1]["every_song"] is True
    finally:
        engine.dispose()


def test_every_interface_carries_the_folders_that_were_really_deleted(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: a Clean whose preview names folders without a song on disk needs their names."""

    asked: list[Any] = []

    def clean(_self: Any, confirmation: str, **options: Any) -> dict[str, Any]:
        asked.append((confirmation, options.get("deleted_folders")))
        return {"status": "completed"}

    monkeypatch.setattr(KodiOperations, "clean", clean)
    operation, one, folders = "media_servers.kodi.clean", "f" * 32, ["M:\\Music\\DiskB"]
    service.invoke(operation, {"confirmation_id": one})
    service.invoke(operation, {"confirmation_id": one, "deleted_folders": folders})
    for wrong in ("M:\\Music\\DiskB", [""], [1]):
        with pytest.raises(ValueError, match="deleted_folders"):
            service.invoke(operation, {"confirmation_id": one, "deleted_folders": wrong})

    client = TestClient(create_api_app(service, api_token="kodi-token"))
    headers, route = {"Authorization": "Bearer kodi-token"}, "/v1/media-servers/kodi/clean"
    for body in ({}, {"deleted_folders": folders}):
        answer = client.post(route, headers=headers, json={"confirmation_id": one, **body})
        assert answer.status_code == 200

    async def through_mcp() -> None:
        async with Client(create_mcp_server(service)) as mcp:
            for body in ({}, {"deleted_folders": folders}):
                await mcp.call_tool("media_servers_kodi_clean", {"confirmation_id": one, **body})

    service.update_ai_app_access(True)
    asyncio.run(through_mcp())
    assert [(who, list(names)) for who, names in asked] == [(one, []), (one, folders)] * 3

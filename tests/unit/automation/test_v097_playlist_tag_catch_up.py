"""0.9.7: songs whose BPM, key and mood tags no scan has read yet are read in the background."""

from __future__ import annotations

import shutil
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TBPM, TKEY
from sqlalchemy import select, update

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import playlist_tag_catch_up
from beatneat.automation.playlist_tag_catch_up import SCHEDULE_NAME, decide, tick
from beatneat.automation.plex_playlist_tag_reads import (
    read_playlist_tags,
    unread_playlist_tag_count,
)
from beatneat.automation.runs import SCHEDULED_BY
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel

# The tried songs are stamped with the real clock: the looks use it too.
NOW = datetime.now(UTC)


def _run(status: str, **fields: Any) -> dict[str, Any]:
    return {"run_id": "1" * 32, "status": status, **fields}


@pytest.mark.parametrize(
    ("unread", "untried", "latest", "storage_back", "expected"),
    [
        (0, 0, None, None, ("nothing_to_read", None)),
        (5, 5, None, None, ("start", "start")),
        (5, 5, _run("running"), None, ("reading", None)),
        (5, 5, _run("queued"), None, ("reading", None)),
        # The user's Pause waits for the user's Continue.
        (5, 5, _run("paused", stop_reason="paused"), None, ("paused_by_you", None)),
        (5, 5, _run("interrupted", pause_origin="user"), None, ("paused_by_you", None)),
        # A closing window's or a handover's pause is continued, and a run a program left.
        (5, 5, _run("paused", stop_reason="closing"), None, ("continue", "continue")),
        (5, 0, _run("paused", stop_reason="drain"), None, ("continue", "continue")),
        (
            5,
            5,
            _run("interrupted", interrupted_reason="process_ended"),
            None,
            ("continue", "continue"),
        ),
        (0, 0, _run("paused", stop_reason="closing"), None, ("nothing_to_read", None)),
        # A read an outage paused waits until its folders answer again.
        (
            5,
            5,
            _run("paused", stop_reason="source_unreachable"),
            False,
            ("waiting_for_storage", None),
        ),
        (
            5,
            5,
            _run("paused", stop_reason="source_unreachable"),
            True,
            ("continue", "continue"),
        ),
        # Each song once: the songs a read tried lately are not read again and again.
        (
            3,
            0,
            _run("completed", result={"read": 9, "unavailable": 3}),
            None,
            ("already_read", None),
        ),
        (4, 1, _run("completed", result={"read": 9, "unavailable": 3}), None, ("start", "start")),
        (3, 0, None, None, ("already_read", None)),
        # A read the user cancelled (or one that failed) waits a day.
        (
            5,
            5,
            _run("cancelled", finished_at=(NOW - timedelta(hours=2)).isoformat()),
            None,
            ("declined_recently", None),
        ),
        (
            5,
            5,
            _run("failed", finished_at=(NOW - timedelta(hours=3)).isoformat()),
            None,
            ("declined_recently", None),
        ),
        (
            5,
            5,
            _run("cancelled", finished_at=(NOW - timedelta(days=2)).isoformat()),
            None,
            ("start", "start"),
        ),
    ],
)
def test_the_look_decides_from_the_waiting_songs_and_the_latest_read(
    unread: int,
    untried: int,
    latest: dict[str, Any] | None,
    storage_back: bool | None,
    expected: tuple[str, str | None],
) -> None:
    assert decide(unread, untried, latest, now=NOW, storage_back=storage_back) == expected


@pytest.fixture
def library(tmp_path: Path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-catch-up")
    tagged = seed.media_directory / "Tagged song.mp3"
    shutil.copy2(seed.source_path, tagged)
    tags = ID3(tagged)
    tags.add(TBPM(encoding=3, text=["126"]))
    tags.add(TKEY(encoding=3, text=["F#m"]))
    tags.save(tagged)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.scan(roots=[seed.media_directory])
        # As in a library scanned before the scan read these tags.
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(playlist_audio_ready=False))
        yield service


def _reads(service: AutomationService) -> list[dict[str, Any]]:
    return service.list_operation_runs(operation="plex.playlists.tags.read", limit=50)["runs"]


def _finish(service: AutomationService, outcome: dict[str, Any]) -> dict[str, Any]:
    run_id = outcome["steps"][0]["run_id"]
    document = service.get_operation_run(run_id, wait_seconds=30)
    while document["status"] in {"queued", "running"}:
        document = service.get_operation_run(run_id, wait_seconds=30)
    return document


def test_the_writer_reads_the_unread_songs_once_in_the_background(library) -> None:
    service = library
    assert unread_playlist_tag_count(service) == 2
    assert tick(service, now=NOW) == {"status": "not_writer", "steps": []}
    assert _reads(service) == []

    service.derived_writes_gate = lambda: True
    started = tick(service, now=NOW, transport="desktop")
    assert started["status"] == "start" and started["unread"] == 2
    assert started["steps"][0]["outcome"] == "done"
    document = _finish(service, started)
    assert document["status"] == "completed"
    assert document["transport"] == "desktop"
    # The run names the look, so a server's restart pass leaves it to the look.
    assert document["arguments"][SCHEDULED_BY] == SCHEDULE_NAME
    assert document["result"]["read"] == 2
    model = InventoryRecordModel
    with service.session_factory() as session:
        assert all(session.scalars(select(model.playlist_audio_ready)))
        assert 126 in set(session.scalars(select(model.playlist_bpm)))
    assert tick(service, now=NOW) == {"status": "nothing_to_read", "unread": 0, "steps": []}
    assert len(_reads(service)) == 1


def test_songs_whose_tags_cannot_be_read_are_not_read_again_and_again(library) -> None:
    service = library
    service.derived_writes_gate = lambda: True
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        first = session.scalars(select(model.id).order_by(model.id)).first()
        # The stored size no longer matches the file: the read refuses it.
        session.execute(update(model).where(model.id == first).values(size_bytes=1))
    document = _finish(service, tick(service, now=NOW))
    assert document["result"]["unavailable"] == 1
    assert unread_playlist_tag_count(service) == 1
    assert tick(service, now=NOW)["status"] == "already_read"
    assert len(_reads(service)) == 1
    # A song that waits as well starts the read again.
    with service.session_factory.begin() as session:
        session.execute(update(model).where(model.id != first).values(playlist_audio_ready=False))
    again = tick(service, now=NOW)
    assert again["status"] == "start"
    _finish(service, again)
    assert len(_reads(service)) == 2


def test_the_monitor_names_the_playlist_tag_read_in_its_reports() -> None:
    reports: list[str] = []
    looks: list[str] = []

    def service() -> Any:
        looks.append("look")
        return SimpleNamespace()

    def failing_tick(_service: Any, **_options: Any) -> dict[str, Any]:
        raise RuntimeError("synthetic failure")

    original = playlist_tag_catch_up.tick
    playlist_tag_catch_up.tick = failing_tick  # type: ignore[assignment]
    try:
        monitor = playlist_tag_catch_up.start_monitor(
            service,
            transport="schedule",
            paused=lambda: False,
            report=reports.append,
            first_delay_seconds=3600,
        )
        try:
            assert monitor.step() is None
        finally:
            monitor.stop(timeout=5)
    finally:
        playlist_tag_catch_up.tick = original  # type: ignore[assignment]
    assert looks == ["look"]
    assert reports == ["playlist tag read look failed [RuntimeError]"]


def test_the_desktop_starts_no_look_in_safe_mode_or_without_a_service() -> None:
    from beatneat.ui.app import start_playlist_tag_catch_up

    window = SimpleNamespace(_create_ui_automation_service=lambda: None)
    writer = SimpleNamespace(state="ready")
    assert start_playlist_tag_catch_up(window, writer, safe_mode=True) is None
    assert start_playlist_tag_catch_up(SimpleNamespace(), writer, safe_mode=False) is None


def test_read_tags_follows_the_read_already_running_instead_of_starting_another(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Event

    from beatneat.automation import service as service_module

    service = library
    service.operation_runs.background = True
    reached, release = Event(), Event()
    real = service_module.read_playlist_tags

    def held_read(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        if not release.wait(30):
            raise TimeoutError("The test did not release the read.")
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "read_playlist_tags", held_read)
    service.derived_writes_gate = lambda: True
    started = tick(service, now=NOW)
    run_id = started["steps"][0]["run_id"]
    try:
        assert reached.wait(30)
        followed = service.invoke("plex.playlists.tags.read", {})
        assert followed["run_id"] == run_id
        assert len(_reads(service)) == 1
        assert tick(service, now=NOW)["status"] == "reading"
    finally:
        release.set()
    assert _finish(service, started)["status"] == "completed"
    assert unread_playlist_tag_count(service) == 0


def _media(service: AutomationService) -> Path:
    from beatneat.db.repositories import RootRepository

    with service.session_factory() as session:
        return Path(RootRepository(session).list_roots()[0].path)


def _spy_resume(service: AutomationService, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    original = service.operation_runs.resume

    def resume(run_id: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return original(run_id, *args, **kwargs)

    monkeypatch.setattr(service.operation_runs, "resume", resume)
    return calls


def test_an_outage_pauses_the_read_and_the_look_continues_once_the_folder_answers(
    library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: a share asleep (a computer awake before its network) is not a try. The read
    pauses itself, counts nothing, remembers nothing; the look waits for the folder and then
    continues the same read, as a schedule (never as a person's Continue)."""

    from beatneat.automation.plex_playlist_tag_reads import TRIES_FILE_NAME

    service = library
    service.derived_writes_gate = lambda: True
    media = _media(service)
    aside = tmp_path / "aside"
    shutil.move(str(media), str(aside))
    paused = _finish(service, tick(service, now=NOW))
    assert (paused["status"], paused["stop_reason"]) == ("paused", "source_unreachable")
    assert paused["result"]["unavailable"] == 0 and paused["result"]["read"] == 0
    assert paused["result"]["unreachable"]["roots"] == [str(media)]
    assert not (service.paths.data_dir / TRIES_FILE_NAME).exists()
    assert unread_playlist_tag_count(service) == 2
    assert tick(service, now=NOW)["status"] == "waiting_for_storage"
    assert tick(service, now=NOW + timedelta(days=2))["status"] == "waiting_for_storage"
    assert len(_reads(service)) == 1

    shutil.move(str(aside), str(media))
    resumes = _spy_resume(service, monkeypatch)
    continued = tick(service, now=NOW)
    assert continued["status"] == "continue"
    assert resumes == [{"segment": paused["segment"], "stop_reasons": ("source_unreachable",)}]
    document = _finish(service, continued)
    assert document["status"] == "completed" and document["result"]["read"] == 2
    assert unread_playlist_tag_count(service) == 0
    assert tick(service, now=NOW)["status"] == "nothing_to_read"


def test_a_missing_song_of_a_folder_that_answers_is_tried_once_until_it_changes(
    library,
) -> None:
    from beatneat.automation.plex_playlist_tag_reads import TRY_AGAIN_AFTER, TriedSongs

    service = library
    service.derived_writes_gate = lambda: True
    media = _media(service)
    (media / "Tagged song.mp3").unlink()
    document = _finish(service, tick(service, now=NOW))
    assert document["status"] == "completed"
    assert (document["result"]["read"], document["result"]["unavailable"]) == (1, 1)
    assert tick(service, now=NOW)["status"] == "already_read"
    tried = TriedSongs.load(service.paths.data_dir)
    assert len(tried.fresh(NOW.timestamp())) == 1
    # A week later the song is tried again.
    later = datetime.now(UTC) + timedelta(seconds=TRY_AGAIN_AFTER + 60)
    assert tried.fresh(later.timestamp()) == {}
    assert tick(service, now=later)["status"] == "start"


def test_the_read_names_the_files_the_last_scan_left_out(library) -> None:
    """0.9.9: it never opens them, so "every tag was read" is not true with one of them. One that
    is gone is only named."""

    from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
    from beatneat.ui.plex_playlists_dialog import _every_tag_read

    service = library
    service.derived_writes_gate = lambda: True
    model = InventoryRecordModel
    for (status, message), key in {
        ("error", None): "scan_errors",
        ("unavailable", UNREACHABLE_AT_SCAN_REASON): "not_found",
        ("unavailable", MISSING_FROM_SCAN_REASON): "gone",
    }.items():
        with service.session_factory.begin() as session:
            first = session.scalars(select(model.id).order_by(model.id)).first()
            session.execute(
                update(model).where(model.id == first).values(status=status, error_message=message)
            )
        result = read_playlist_tags(service)
        assert (result["unavailable"], result[key]) == (0, 1)
        assert {"scan_errors", "not_found", "gone"} & set(result) == {key}
        assert _every_tag_read(result) is (key == "gone")


def test_the_users_read_tries_every_waiting_song_again(library) -> None:
    service = library
    service.derived_writes_gate = lambda: True
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        first = session.scalars(select(model.id).order_by(model.id)).first()
        session.execute(update(model).where(model.id == first).values(size_bytes=1))
    _finish(service, tick(service, now=NOW))
    assert tick(service, now=NOW)["status"] == "already_read"
    service.operation_runs.background = True
    asked = service.invoke("plex.playlists.tags.read", {})
    document = service.get_operation_run(str(asked["run_id"]), wait_seconds=30)
    while document["status"] in {"queued", "running"}:
        document = service.get_operation_run(str(asked["run_id"]), wait_seconds=30)
    assert document["result"]["unavailable"] == 1 and "tried_before" not in document["result"]


def _dead_read(service: AutomationService, run_id: str) -> None:
    import socket

    from beatneat.db.operation_run_repository import OperationRunRepository

    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation="plex.playlists.tags.read",
            lane=None,
            status="running",
            transport="schedule",
            arguments={SCHEDULED_BY: SCHEDULE_NAME},
            items=[],
            owner=f"{socket.gethostname()}:4242:fixture",
            owner_process_id=4242,
        )


def test_a_read_left_running_by_a_program_that_ended_is_continued_by_the_look(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: the look never reports "reading" for a run nobody executes."""

    service = library
    service.derived_writes_gate = lambda: True
    monkeypatch.setattr(service.operation_runs, "_process_exists", lambda _pid: False)
    dead = "d" * 32
    _dead_read(service, dead)
    resumes = _spy_resume(service, monkeypatch)
    outcome = tick(service, now=NOW)
    assert outcome["status"] == "continue", outcome
    assert resumes == [{"segment": 1, "stop_reasons": ("process_ended",)}]
    successor = outcome["steps"][0]["run_id"]
    assert successor != dead
    assert _finish(service, outcome)["status"] == "completed"
    assert service.get_operation_run(dead)["status"] == "interrupted"
    assert unread_playlist_tag_count(service) == 0


def test_the_read_button_never_follows_a_read_nobody_executes(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library
    service.derived_writes_gate = lambda: True
    service.operation_runs.background = True
    monkeypatch.setattr(service.operation_runs, "_process_exists", lambda _pid: False)
    dead = "e" * 32
    _dead_read(service, dead)
    asked = service.invoke("plex.playlists.tags.read", {})
    assert asked["run_id"] != dead
    document = service.get_operation_run(str(asked["run_id"]), wait_seconds=30)
    while document["status"] in {"queued", "running"}:
        document = service.get_operation_run(str(asked["run_id"]), wait_seconds=30)
    assert document["status"] == "completed"
    assert unread_playlist_tag_count(service) == 0


def test_a_look_of_a_process_that_lost_the_lease_changes_nothing(library) -> None:
    service = library
    service.derived_writes_gate = lambda: True
    lease = SimpleNamespace(held=True, holder="another-writer", acquired_count=1)
    service.writer_lease = lease  # its cached flag says "held"; the lease row does not
    try:
        assert tick(service, now=NOW) == {"status": "not_writer", "steps": []}
    finally:
        service.writer_lease = None
    assert _reads(service) == []


def test_a_drain_pauses_the_background_read_and_nobody_waits_for_it(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: Take over writing and the server's playlist check never wait for the
    background read; a drain pauses it at its next chunk and the next look continues it."""

    from threading import Event

    from beatneat.automation import service as service_module
    from beatneat.automation.service import _capability_effects
    from beatneat.ui.writer_takeover import ServerActivity

    service = library
    service.derived_writes_gate = lambda: True
    service.operation_runs.background = True
    reached, release = Event(), Event()
    real = service_module.read_playlist_tags

    def held_read(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        if not release.wait(30):
            raise TimeoutError("The test did not release the read.")
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "read_playlist_tags", held_read)
    started = tick(service, now=NOW)
    try:
        assert reached.wait(30)
        activity = service.activity
        snapshot = activity.snapshot()
        assert snapshot["in_flight"] == 1 and snapshot["operations"][0]["background"] is True
        seen = ServerActivity.from_document(snapshot, effects=_capability_effects())
        assert seen.running == () and not seen.busy
        assert activity.idle_for(0.0)
        assert activity.writes_in_flight(include_background=False) == 0
        assert activity.activities_in_flight(include_background=False) == 0
        assert activity.activities_in_flight() == 1
        assert service.operation_runs.live_run_count(include_background=False) == 0
        assert service.operation_runs.live_run_count() == 1
        # Every drain (system.drain without stop_runs too) pauses the background runs.
        assert service.operation_runs.stop_all_for_drain(background_only=True) == [
            started["steps"][0]["run_id"]
        ]
    finally:
        release.set()
    paused = _finish(service, started)
    assert (paused["status"], paused["stop_reason"]) == ("paused", "drain")
    # Its end is not the server's last finished operation: the quiet time goes on.
    assert service.activity.snapshot()["last_finished"] is None
    monkeypatch.setattr(service_module, "read_playlist_tags", real)
    resumes = _spy_resume(service, monkeypatch)
    continued = tick(service, now=NOW)
    assert continued["status"] == "continue"
    assert resumes == [{"segment": paused["segment"], "stop_reasons": ("drain",)}]
    assert _finish(service, continued)["status"] == "completed"
    assert unread_playlist_tag_count(service) == 0


def test_the_background_read_reads_slowly_and_waits_for_other_work(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import time

    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.plex_playlist_tag_reads import read_playlist_tags

    service = library
    lanes: list[int] = []
    real_map = plex_playlist_tag_reads.ordered_map

    def counted(*args: Any, **kwargs: Any) -> Any:
        lanes.append(kwargs["processes"])
        return real_map(*args, **kwargs)

    monkeypatch.setattr(plex_playlist_tag_reads, "ordered_map", counted)
    monkeypatch.setattr(plex_playlist_tag_reads, "_YIELD_SECONDS", 0.05)
    monkeypatch.setattr(plex_playlist_tag_reads, "file_read_processes", lambda _settings: 8)
    busy = threading.Event()
    busy.set()
    service.desktop_writes_running = busy.is_set
    results: list[dict[str, Any]] = []
    reader = threading.Thread(
        target=lambda: results.append(read_playlist_tags(service, background=True))
    )
    reader.start()
    time.sleep(0.5)
    assert lanes == [] and unread_playlist_tag_count(service) == 2  # it waits
    busy.clear()
    reader.join(30)
    assert results and results[0]["read"] == 2
    assert lanes == [2]
    # The user's read uses the full lanes and does not wait.
    with service.session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(playlist_audio_ready=False))
    busy.set()
    assert read_playlist_tags(service)["read"] == 2
    assert lanes == [2, 8]


def test_tried_songs_stay_bounded_and_survive_a_damaged_file(tmp_path: Path) -> None:
    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.plex_playlist_tag_reads import TRIES_FILE_NAME, TriedSongs

    (tmp_path / TRIES_FILE_NAME).write_text("{not json", encoding="utf-8")
    tried = TriedSongs.load(tmp_path)
    assert tried.songs == {}
    for key in range(5):
        tried.add(key, 10, 20, 1000.0 + key)
    original = plex_playlist_tag_reads._MAX_TRIED
    plex_playlist_tag_reads._MAX_TRIED = 3  # type: ignore[misc]
    try:
        tried.save()
    finally:
        plex_playlist_tag_reads._MAX_TRIED = original  # type: ignore[misc]
    again = TriedSongs.load(tmp_path)
    assert sorted(again.songs) == [2, 3, 4]  # the newest tries are kept
    assert again.fresh(1004.0) == {2: (10, 20), 3: (10, 20), 4: (10, 20)}
    again.discard(3)
    again.save()
    assert sorted(TriedSongs.load(tmp_path).songs) == [2, 4]
    assert [path.name for path in tmp_path.iterdir()] == [TRIES_FILE_NAME]


def test_a_servers_drain_pauses_the_background_read_without_stopping_other_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``system.drain`` without ``stop_runs`` (Take over writing) waits for the writes in flight,
    but never for the background read: it pauses at its next chunk."""

    from threading import Event

    from beatneat import cli
    from beatneat.automation import plex_playlist_tag_reads

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-drain")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.scan(roots=[seed.media_directory])
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(playlist_audio_ready=False))
        lease = cli._start_writer_lease(service, "automation API server", "test api")
        reached, release = Event(), Event()
        real = plex_playlist_tag_reads._fence_of

        def held_fence(*args: Any, **kwargs: Any) -> Any:
            # Held once the run took its writer permit (as it does when it starts).
            fence = real(*args, **kwargs)
            reached.set()
            if not release.wait(30):
                raise TimeoutError("The test did not release the read.")
            return fence

        monkeypatch.setattr(plex_playlist_tag_reads, "_fence_of", held_fence)
        try:
            service.operation_runs.background = True
            started = tick(service, now=NOW)
            assert started["status"] == "start", started
            assert reached.wait(30)
            drained = service.drain_writes(exit_when_drained=False)
            assert "stopped_runs" not in drained
            release.set()
            paused = _finish(service, started)
            assert (paused["status"], paused["stop_reason"]) == ("paused", "drain")
        finally:
            release.set()
            lease.stop()


def test_the_background_read_and_other_readers_never_wait_for_each_other(library) -> None:
    """0.9.7 review: "Files that changed by themselves" never yields to the background read
    (which yields to it), so the two never wait for each other forever."""

    registry = library.activity
    tag = registry.begin(
        "plex.playlists.tags.read",
        transport="schedule",
        arguments={SCHEDULED_BY: SCHEDULE_NAME},
        run_id="1" * 32,
    )
    check = registry.begin(
        "library.changed_files.run", transport="http", arguments={}, run_id="2" * 32
    )
    try:
        assert registry.file_read_should_yield("plex.playlists.tags.read")
        assert not registry.file_read_should_yield("library.changed_files.run")
    finally:
        registry.end(check)
        registry.end(tag)


def test_the_background_reads_wait_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    from beatneat.automation import plex_playlist_tag_reads

    monkeypatch.setattr(plex_playlist_tag_reads, "_MAX_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(plex_playlist_tag_reads, "_YIELD_SECONDS", 0.01)
    started = time.monotonic()
    assert plex_playlist_tag_reads._wait_while_busy(lambda: True, lambda: False)
    assert time.monotonic() - started < 5
    assert not plex_playlist_tag_reads._wait_while_busy(lambda: True, lambda: True)
    asked = [False, True]
    assert plex_playlist_tag_reads._wait_while_busy(lambda: True, None, lambda: asked.pop(0))


def test_a_request_never_marks_itself_background(library) -> None:
    """0.9.7 review: only a run the schedule submitted is background work; a caller's own
    ``_scheduled_by`` is dropped (HTTP, MCP, CLI and runs all submit through here)."""

    registry = library.activity
    direct = registry.begin(
        "library.scan", transport="http", arguments={SCHEDULED_BY: SCHEDULE_NAME}
    )
    try:
        assert "background" not in registry.snapshot()["operations"][0]
        assert registry.writes_in_flight(include_background=False) == 1
    finally:
        registry.end(direct)
    library.derived_writes_gate = lambda: True
    submitted = library.submit_operation_run(
        "plex.playlists.tags.read", {SCHEDULED_BY: SCHEDULE_NAME}
    )
    assert SCHEDULED_BY not in submitted["arguments"]
    _finish(library, {"steps": [{"run_id": submitted["run_id"]}]})


def test_the_tag_read_is_bound_to_the_writer_lease(library, monkeypatch) -> None:
    """0.9.7 review: like the measurements, a chunk whose writer lease moved on is not saved."""

    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.runs import RUN_SPECS
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    assert RUN_SPECS["plex.playlists.tags.read"].lease_bound
    monkeypatch.setattr(
        plex_playlist_tag_reads, "_fence_of", lambda _service, _controls: lambda _session: False
    )
    with pytest.raises(WriterLeaseUnavailableError, match="writer lease"):
        plex_playlist_tag_reads.read_playlist_tags(library, controls=SimpleNamespace())
    assert unread_playlist_tag_count(library) == 2


def test_a_full_list_of_tried_songs_keeps_the_current_read_and_counts_as_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.plex_playlist_tag_reads import TriedSongs

    monkeypatch.setattr(plex_playlist_tag_reads, "_MAX_TRIED", 3)
    tried = TriedSongs.load(tmp_path)
    for key in range(3):
        tried.add(key, 1, 1, 1000.0)  # an earlier read
    for key in range(10, 15):
        tried.add(key, 1, 1, 2000.0)  # this read: more than the list holds
    tried.save(keep_since=2000.0)
    assert sorted(TriedSongs.load(tmp_path).songs) == [10, 11, 12, 13, 14]
    service = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    untried = plex_playlist_tag_reads.untried_playlist_tag_count
    assert untried(service, 40, now=2000.0) == 0  # type: ignore[arg-type]


def test_the_persons_click_makes_the_background_read_go_on_at_full_speed(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: **Read BPM, key and mood tags** while the background read runs reads every
    waiting song at full speed, the songs tried lately included, as the docs say."""

    from threading import Event

    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation import service as service_module

    service = library
    service.derived_writes_gate = lambda: True
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        first = session.scalars(select(model.id).order_by(model.id)).first()
        session.execute(update(model).where(model.id == first).values(size_bytes=1))
    _finish(service, tick(service, now=NOW))  # tries the first song, reads the other
    with service.session_factory.begin() as session:
        session.execute(update(model).where(model.id != first).values(playlist_audio_ready=False))
    lanes: list[int] = []
    real_map = plex_playlist_tag_reads.ordered_map

    def counted(*args: Any, **kwargs: Any) -> Any:
        lanes.append(kwargs["processes"])
        return real_map(*args, **kwargs)

    monkeypatch.setattr(plex_playlist_tag_reads, "ordered_map", counted)
    monkeypatch.setattr(plex_playlist_tag_reads, "file_read_processes", lambda _settings: 8)
    service.operation_runs.background = True
    reached, release = Event(), Event()
    real = service_module.read_playlist_tags

    def held_read(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        if not release.wait(30):
            raise TimeoutError("The test did not release the read.")
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "read_playlist_tags", held_read)
    started = tick(service, now=NOW)
    assert started["status"] == "start", started
    try:
        assert reached.wait(30)
        followed = service.invoke("plex.playlists.tags.read", {})
        assert followed["run_id"] == started["steps"][0]["run_id"]
    finally:
        release.set()
    document = _finish(service, started)
    assert document["status"] == "completed"
    assert "tried_before" not in document["result"]
    assert (document["result"]["read"], document["result"]["unavailable"]) == (1, 1)
    assert lanes == [8]


def _running_read(service: AutomationService, run_id: str) -> None:
    import os
    import socket

    from beatneat.db.operation_run_repository import OperationRunRepository

    with service.session_factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=run_id,
            operation="plex.playlists.tags.read",
            lane=None,
            status="running",
            transport="schedule",
            arguments={SCHEDULED_BY: SCHEDULE_NAME},
            items=[],
            owner=f"{socket.gethostname()}:{os.getpid()}:fixture",
            owner_process_id=os.getpid(),
        )


def test_a_switch_to_full_speed_counts_each_song_once(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: the pass starts over at the switch, so a song that failed before it is
    counted once, and the progress counts again from the songs still waiting."""

    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.plex_playlist_tag_reads import read_playlist_tags, request_full_speed

    service = library
    run_id = "f" * 32
    _running_read(service, run_id)
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        first = session.scalars(select(model.id).order_by(model.id)).first()
        session.execute(update(model).where(model.id == first).values(size_bytes=1))
    monkeypatch.setattr(plex_playlist_tag_reads, "_CHUNK", 1)
    reports: list[tuple[int, int]] = []

    def progress(done: int, total: int, _message: str) -> None:
        reports.append((done, total))
        if len(reports) == 2:  # after the first chunk (its song failed)
            assert request_full_speed(service, run_id)

    result = read_playlist_tags(
        service, background=True, controls=SimpleNamespace(run_id=run_id), progress=progress
    )
    assert (result["read"], result["unavailable"]) == (1, 1)
    assert "tried_before" not in result
    # Before the switch: 0 then 1 of 2; after it, counted again from the 2 still waiting.
    assert reports == [(0, 2), (1, 2), (0, 2), (1, 2), (2, 2)]


def test_a_click_in_another_process_makes_the_background_read_go_on_at_full_speed(
    library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: the request is stored with the run, so a click through another process
    (the MCP server, a one-shot ``automation call``) switches the read the writer runs."""

    from threading import Event

    from beatneat.automation import plex_playlist_tag_reads

    service = library
    service.derived_writes_gate = lambda: True
    service.operation_runs.background = True
    model = InventoryRecordModel
    with service.session_factory.begin() as session:
        first = session.scalars(select(model.id).order_by(model.id)).first()
        session.execute(update(model).where(model.id == first).values(size_bytes=1))
    _finish(service, tick(service, now=NOW))  # tries the first song, reads the other
    with service.session_factory.begin() as session:
        session.execute(update(model).where(model.id != first).values(playlist_audio_ready=False))
    reached, release = Event(), Event()
    real = plex_playlist_tag_reads._fence_of

    def held_fence(*args: Any, **kwargs: Any) -> Any:
        fence = real(*args, **kwargs)
        reached.set()
        if not release.wait(30):
            raise TimeoutError("The test did not release the read.")
        return fence

    monkeypatch.setattr(plex_playlist_tag_reads, "_fence_of", held_fence)
    started = tick(service, now=NOW)
    assert started["status"] == "start", started
    run_id = started["steps"][0]["run_id"]
    try:
        assert reached.wait(30)
        other = AutomationService.open(service.paths)  # another process on this database
        try:
            followed = other.invoke("plex.playlists.tags.read", {})
            assert followed["run_id"] == run_id
            assert other.operation_runs._live(run_id) is None  # not run in that process
        finally:
            other.close()
    finally:
        release.set()
    document = _finish(service, started)
    assert document["status"] == "completed"
    from beatneat.db.operation_run_repository import OperationRunRepository

    with service.session_factory() as session:
        assert OperationRunRepository(session.connection()).full_speed_requested(run_id)
    assert "tried_before" not in document["result"]
    assert (document["result"]["read"], document["result"]["unavailable"]) == (1, 1)


def test_a_program_that_does_not_write_never_writes_the_full_speed_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.7 review: with the real writer leases on both sides. The API server writes and runs
    the background read; an MCP server on the same database is read-only. Its click is refused
    at once with a clear message: it neither takes the writer lease nor waits for it, and the
    read goes on unchanged. The writer's own click speeds the read up."""

    import time
    from threading import Event

    from beatneat import cli
    from beatneat.automation import plex_playlist_tag_reads
    from beatneat.automation.desktop_server import API_SERVER_KIND
    from beatneat.automation.plex_playlist_tag_reads import request_full_speed
    from beatneat.cli import MCP_SERVER_KIND
    from beatneat.db.operation_run_repository import OperationRunRepository
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-two-leases")
    with closing(AutomationService.open(seed.app_paths)) as writer:
        writer.scan(roots=[seed.media_directory])
        with writer.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(playlist_audio_ready=False))
        writer_lease = cli._start_writer_lease(writer, API_SERVER_KIND, "test api")
        reader = AutomationService.open(seed.app_paths)
        reader_lease = cli._start_writer_lease(reader, MCP_SERVER_KIND, "test mcp")
        reached, release = Event(), Event()
        real = plex_playlist_tag_reads._fence_of

        def held_fence(*args: Any, **kwargs: Any) -> Any:
            fence = real(*args, **kwargs)
            reached.set()
            if not release.wait(30):
                raise TimeoutError("The test did not release the read.")
            return fence

        monkeypatch.setattr(plex_playlist_tag_reads, "_fence_of", held_fence)
        try:
            assert writer_lease.held and not reader_lease.held
            writer.operation_runs.background = True
            started = tick(writer, now=NOW)
            assert started["status"] == "start", started
            run_id = started["steps"][0]["run_id"]
            assert reached.wait(30)
            # The read-only program's click: refused before any write, at once.
            began = time.monotonic()
            with pytest.raises(WriterLeaseUnavailableError, match="another BeatNeat program"):
                reader.invoke("plex.playlists.tags.read", {})
            # Its MCP tool call is refused even earlier, by the server's write admission.
            with pytest.raises(WriterLeaseUnavailableError, match="read-only"):
                reader.activity.begin("plex.playlists.tags.read", transport="mcp")
            # Even a direct write of the request meets the lease guard: refused, not taken.
            with pytest.raises(WriterLeaseUnavailableError):
                request_full_speed(reader, run_id)
            assert time.monotonic() - began < 10
            assert writer_lease.held and not reader_lease.held
            with writer.session_factory() as session:
                assert not OperationRunRepository(session.connection()).full_speed_requested(run_id)
            # The writer's own click speeds its read up.
            followed = writer.invoke("plex.playlists.tags.read", {})
            assert followed["run_id"] == run_id
        finally:
            release.set()
            try:
                document = _finish(writer, started)
            finally:
                reader_lease.stop()
                reader.close()
                writer_lease.stop()
        assert document["status"] == "completed"
        with writer.session_factory() as session:
            assert OperationRunRepository(session.connection()).full_speed_requested(run_id)

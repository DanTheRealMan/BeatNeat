"""The check-up summarizes the audits actually recorded for this library."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from sqlalchemy import event, text

from beatneat.application import library_checkup
from beatneat.application.library_checkup import (
    WHOLE_CHECKUP_TOOLS,
    CheckupSummary,
    read_checkup_summary,
)
from beatneat.application.page_check_counts import PageCounts
from beatneat.application.tool_states import read_tool_states
from beatneat.automation import checkup_operations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.library_checkup_repository import CheckupRecord, CheckupRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.domain.audit_currency import AUDIT_VERSION


@pytest.mark.parametrize("intervening", ["insert", "refresh", "another_tool"])
def test_late_deep_checkup_cannot_replace_another_save_in_the_same_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, intervening: str
) -> None:
    # A refresh saves the same time, count and summary as the initial record.
    # A save for a different tool updates the shared document without invalidating ours.
    tick = datetime(2026, 11, 25, tzinfo=UTC)
    database = tmp_path / "deep.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=factory,
    )
    fresh = ToolAuditRecord(tick, 4, "Newer result")

    class Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return tick

    def count(*_args: object, **_kwargs: object) -> PageCounts:
        with factory.begin() as session:
            key = "credits" if intervening == "another_tool" else "artist_names"
            ToolAuditRepository(session).save(key, fresh)
        return PageCounts(1, "Late result")

    try:
        if intervening != "insert":
            with factory.begin() as session:
                ToolAuditRepository(session).save("artist_names", fresh)
        monkeypatch.setattr(checkup_operations, "datetime", Frozen)
        monkeypatch.setattr(checkup_operations, "_run_explicit_audit", count)
        result = checkup_operations.run_deep_checkup(
            service, UserSettings(), checks=["artist_names"]
        )
        assert result["items"][0]["found"] == 1
        with factory() as session:
            saved = ToolAuditRepository(session).load_all()["artist_names"]
        assert saved.at == tick
        if intervening == "another_tool":
            assert (saved.found, saved.summary) == (1, "Late result")
        else:
            assert (saved.found, saved.summary) == (4, "Newer result")
    finally:
        service.close()


@pytest.mark.parametrize("intervening", ["insert", "refresh", "another_tool"])
def test_late_projection_cannot_replace_another_save_in_the_same_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, intervening: str
) -> None:
    tick = datetime(2026, 11, 25, tzinfo=UTC)
    factory = create_session_factory(create_database(tmp_path / "checkup.sqlite3"))
    with factory.begin() as session:
        repository = CheckupRepository(session)
        fresh = CheckupRecord(repository.file_clock().generation, ToolAuditRecord(tick, 4, "Newer"))
        if intervening != "insert":
            repository.save("research", fresh)

    def count(*_args: object) -> ToolAuditRecord:
        with factory.begin() as session:
            key = "lossless" if intervening == "another_tool" else "research"
            CheckupRepository(session).save(key, fresh)
        return ToolAuditRecord(tick, 1, "Late")

    monkeypatch.setattr(library_checkup, "read_projected_audit", count)
    result = library_checkup.run_checkup(factory, checks=["research"])
    assert result["items"][0]["found"] == 1
    with factory() as session:
        saved = CheckupRepository(session).load(("research",))["research"]
    assert saved.audit.at == tick
    if intervening == "another_tool":
        assert (saved.audit.found, saved.audit.summary) == (1, "Late")
    else:
        assert (saved.audit.found, saved.audit.summary) == (4, "Newer")


def test_a_new_exact_audit_takes_priority_over_a_projection_in_the_same_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tick = datetime(2026, 11, 25, tzinfo=UTC)
    factory = create_session_factory(create_database(tmp_path / "checkup.sqlite3"))
    key = "content_mismatch"
    with factory.begin() as session:
        repository = CheckupRepository(session)
        before = CheckupRecord(
            repository.file_clock().generation, ToolAuditRecord(tick, 2, "Prior")
        )
        repository.save(key, before)

    def count(*_args: object) -> ToolAuditRecord:
        with factory.begin() as session:
            ToolAuditRepository(session).save(key, ToolAuditRecord(tick, 4, "Exact"))
        return ToolAuditRecord(tick, 1, "Late")

    monkeypatch.setattr(library_checkup, "read_projected_audit", count)
    library_checkup.run_checkup(factory, checks=[key])
    with factory() as session:
        assert CheckupRepository(session).load((key,))[key].audit.summary == "Prior"
        assert library_checkup.read_checkup_audits(session)[key].summary == "Exact"


def _add_track(factory: Any, folder: Path) -> None:
    path = folder / "Song.mp3"
    with factory.begin() as session:
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=str(path).casefold(),
                filename=path.name,
                size_bytes=100,
                modified_time_ns=100,
                status="ok",
                metadata_state="read",
                discovered_at=datetime(2026, 11, 25, tzinfo=UTC),
            )
        )


def test_checkup_summary_distinguishes_unchecked_clear_and_found(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "checkup.sqlite3"))
    checked = datetime(2026, 11, 25, tzinfo=UTC)
    assert read_checkup_summary(factory) == CheckupSummary()

    with factory.begin() as session:
        ToolAuditRepository(session).save("credits", ToolAuditRecord(checked, 0, "No findings."))
    # An empty Library was not checked. Then a file changed since, then nothing is open.
    assert read_checkup_summary(factory) == CheckupSummary()
    _add_track(factory, tmp_path)
    assert read_checkup_summary(factory) == CheckupSummary(checked_at=checked, checks=1)
    # Every other check was clear since, and one repair of BeatNeat's own keeps its result.
    later = datetime.now(UTC) + timedelta(hours=1)
    others = [key for key in WHOLE_CHECKUP_TOOLS if key not in {"credits", "backup_compare"}]
    with factory.begin() as session:
        audits = ToolAuditRepository(session)
        audits.save("credits", ToolAuditRecord(checked, 0, "No findings.", holds=later))
        for key in others:
            audits.save(key, ToolAuditRecord(later, 0, "No findings."))
    assert read_checkup_summary(factory).clear
    with factory.begin() as session:
        audits = ToolAuditRepository(session)
        audits.save("credits", ToolAuditRecord(later, 0, "Nothing here.", whole=False))
    assert not read_checkup_summary(factory).clear
    with factory.begin() as session:
        session.execute(text("DELETE FROM app_settings WHERE key = 'ui-tool-audits-v1'"))
        ToolAuditRepository(session).save("credits", ToolAuditRecord(checked, 0, "No findings."))

    with factory.begin() as session:
        audits = ToolAuditRepository(session)
        audits.save("artist_names", ToolAuditRecord(checked, 7, "Artist names to review."))
        audits.save("mood", ToolAuditRecord(checked, 20_000, "Tracks measured for mood."))
        audits.save(
            "release_ids", ToolAuditRecord(checked - timedelta(hours=2), 21, "IDs to review.")
        )
    assert read_checkup_summary(factory) == CheckupSummary(
        checked_at=checked, checks=3, findings=28, largest_tool="release_ids", largest_count=21
    )


def test_checkup_resumes_saved_checks_and_detects_library_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "checkup.sqlite3"))
    sampled: list[str] = []

    def count(_session: Any, tool: str, _ranges: tuple[int, ...]) -> dict[int, int]:
        sampled.append(tool)
        return {0: 13 if tool == "look_alikes" else 4}

    monkeypatch.setattr(library_checkup, "_count_ranges", count)
    reported: list[tuple[int, int]] = []
    library_checkup.run_checkup(
        factory,
        checks=["look_alikes", "integrity"],
        is_cancelled=lambda: bool(sampled),
        progress=lambda done, total, _message: reported.append((done, total)),
    )
    assert sampled == ["look_alikes"]
    assert reported == [(0, 2), (1, 2)]
    assert read_checkup_summary(factory).largest_count == 13

    library_checkup.run_checkup(factory, checks=["look_alikes", "integrity"])
    assert sampled == ["look_alikes", "integrity"]
    assert read_checkup_summary(factory).findings == 17

    with factory.begin() as session:
        session.execute(
            text(
                "UPDATE library_checkup_generations SET generation = generation + 1 "
                "WHERE tool = 'integrity'"
            )
        )
    library_checkup.run_checkup(factory, checks=["integrity"])
    assert sampled == ["look_alikes", "integrity", "integrity"]


def test_checkup_rejects_measurement_and_accepts_read_only_mode(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "checkup.sqlite3"))
    with pytest.raises(ValueError, match="Choose a Library check-up check"):
        library_checkup.run_checkup(factory, checks=["audio_leveling"])
    empty = library_checkup.run_checkup(factory, checks=["look_alikes"], may_save=lambda: False)
    assert (empty["items"][0]["found"], empty["items"][0]["status"]) == (None, "never_run")
    _add_track(factory, tmp_path)
    result = library_checkup.run_checkup(factory, checks=["look_alikes"], may_save=lambda: False)
    item = result["items"][0]
    assert (item["found"], item["unread"], item["unsolved"], item["never"]) == (0, 0, 0, 1)
    assert read_checkup_summary(factory) == CheckupSummary()


def test_checkup_rereads_only_checks_whose_indexed_facts_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "checkup.sqlite3")
    factory = create_session_factory(engine)
    calls: list[str] = []

    original = library_checkup._count_ranges

    def count(session: Any, tool: str, ranges: tuple[int, ...]) -> dict[int, int]:
        if tool == "cover_facts":
            calls.append("Read cover facts")
            return {0: 2}
        return original(session, tool, ranges)

    monkeypatch.setattr(library_checkup, "_count_ranges", count)
    with factory.begin() as session:
        for index, (status, metadata, genre) in enumerate(
            (("ok", "read", None), ("unavailable", "read", None), ("ok", "read", "Jazz"))
        ):
            path = tmp_path / f"Track {index}.mp3"
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=str(path).casefold(),
                    filename=path.name,
                    status=status,
                    metadata_state=metadata,
                    genre=genre,
                    size_bytes=100,
                    modified_time_ns=100,
                    discovered_at=datetime(2026, 11, 25, tzinfo=UTC),
                )
            )
    initial = library_checkup.run_checkup(factory, checks=["genres", "cover_facts"])
    assert [item["found"] for item in initial["items"]] == [1, 2]
    assert calls == ["Read cover facts"]
    with factory.begin() as session:
        session.execute(
            text(
                "UPDATE library_checkup_generations SET generation = generation + 1 "
                "WHERE tool = 'cover_facts'"
            )
        )
    updated = library_checkup.run_checkup(factory, checks=["genres", "cover_facts"])
    assert [item["reused"] for item in updated["items"]] == [True, False]
    assert calls == ["Read cover facts", "Read cover facts"]


def test_tools_reads_saved_integrity_counts_in_one_query(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "checkup.sqlite3")
    factory = create_session_factory(engine)
    now = datetime(2026, 11, 25, tzinfo=UTC)
    with factory.begin() as session:
        track = tmp_path / "Synthetic.mp3"
        session.add(
            InventoryRecordModel(
                path=str(track),
                normalized_path=str(track).casefold(),
                filename=track.name,
                size_bytes=100,
                modified_time_ns=100,
                discovered_at=now,
                audio_integrity_state="fail",
                audio_integrity_version=AUDIT_VERSION,
                audio_integrity_checked_at=now,
            )
        )

    statements: list[str] = []

    def record(_connection: Any, _cursor: Any, statement: str, *_rest: object) -> None:
        if "FROM inventory_records" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        state = read_tool_states(factory, now=now)["integrity"]
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert state.text == "1 damaged"
    assert state.tooltip == "1 of 1 checked tracks need attention · just now."
    assert len(statements) == 1


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_operation_run_continues_from_completed_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=factory,
    )
    started, release = Event(), Event()
    checked: list[str] = []

    def count(_session: Any, tool: str, _ranges: tuple[int, ...]) -> dict[int, int]:
        if tool == "look_alikes":
            checked.append("look-alikes")
            started.set()
            assert release.wait(timeout=10)
            return {0: 3}
        checked.append("integrity")
        return {0: 2}

    monkeypatch.setattr(library_checkup, "_count_ranges", count)
    service.operation_runs.background = True
    try:
        run = service.submit_operation_run(
            "library.checkup.run", {"checks": ["look_alikes", "integrity"]}
        )
        run_id = run["run_id"]
        assert started.wait(timeout=10)
        if action == "pause":
            service.pause_operation_run(run_id)
        else:
            service.stop_operation_run(run_id)
        release.set()
        held = service.get_operation_run(run_id, wait_seconds=10)
        assert held["controls"]["resume"]
        assert held["progress"]["done"] == 1 and held["progress"]["total"] == 2
        assert checked == ["look-alikes"]

        resumed = service.resume_operation_run(run_id)
        finished = service.get_operation_run(resumed["run_id"], wait_seconds=10)
        assert finished["status"] == "completed"
        assert finished["progress"]["percent"] == 100
        assert checked == ["look-alikes", "integrity"]
        assert read_checkup_summary(factory).findings == 5
    finally:
        release.set()
        service.close()


def test_checkup_reuses_explicit_results_and_reports_stale_and_never_run(tmp_path: Path) -> None:
    database = tmp_path / "checkup.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    old = datetime(2025, 5, 14, tzinfo=UTC)
    path = tmp_path / "Synthetic.wav"
    try:
        with factory.begin() as session:
            audits = ToolAuditRepository(session)
            audits.save("artist_names", ToolAuditRecord(old, 3, "Three stored artists."))
            audits.save("backup_compare", ToolAuditRecord(old, 0, "Nothing was missing."))
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=str(path).casefold(),
                    filename=path.name,
                    size_bytes=100,
                    modified_time_ns=100,
                    status="ok",
                    discovered_at=old,
                    metadata_state="read",
                    identification_state="unresolved",
                )
            )
        result = library_checkup.run_checkup(
            factory, checks=["artist_names", "backup_compare", "credits", "research", "lossless"]
        )
        assert [(item["tool"], item["found"], item["status"]) for item in result["items"]] == [
            ("artist_names", 3, "stale"),
            ("backup_compare", 0, "stale"),
            ("credits", None, "never_run"),
            ("research", 1, "current"),
            ("lossless", 1, "current"),
        ]
        assert result["items"][0]["checked_at"] == old.isoformat()
        states = read_tool_states(factory)
        assert states["artist_names"].audit_stale
        assert states["backup_compare"].audit_stale
        assert states["research"].audit is not None and states["research"].audit.found == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_deep_checkup_continues_from_saved_file_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    engine = create_database(tmp_path / "deep.sqlite3")
    factory = create_session_factory(engine)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "deep.sqlite3"),
        engine=engine,
        session_factory=factory,
    )
    decoded: list[int] = []
    counted = 0
    started, release = Event(), Event()

    def decode(
        *,
        count_only: bool = False,
        limit: int | None = None,
        is_cancelled: Any = None,
        progress: Any = None,
        mode: str = "missing",
        on_file: Any = None,
        **_kwargs: object,
    ) -> dict[str, Any]:
        nonlocal counted
        if mode == "stream_only":
            # 0.8.64: the stage's glitch check alone, after the decode; nothing to do here.
            return {"selected": 0} if count_only else {"processed": 0, "stored": 0}
        pending = [number for number in (1, 2, 3) if number not in decoded][:limit]
        if count_only:
            counted += 1
            return {"selected": len(pending)}
        done = 0
        for number in pending:
            if is_cancelled and is_cancelled():
                return {"processed": done, "stored": done, "cancelled": True}
            decoded.append(number)
            done += 1
            # 0.8.64 (review T1008i): the stage counts the files the decode reports done.
            on_file(f"file {number}", True)
            progress(done, len(pending), "Checking saved test input")
            if number == 1:
                started.set()
                assert release.wait(timeout=10)
        return {"processed": done, "stored": done, "cancelled": False}

    monkeypatch.setattr(service, "audit_decodes", decode)
    service.operation_runs.background = True
    try:
        run = service.submit_operation_run(
            "library.checkup.run", {"checks": ["decode_verify"], "deep": True}
        )
        assert started.wait(timeout=10)
        if action == "pause":
            service.pause_operation_run(run["run_id"])
        else:
            service.stop_operation_run(run["run_id"])
        release.set()
        held = service.get_operation_run(run["run_id"], wait_seconds=10)
        assert held["progress"]["total"] == 3
        assert held["progress"]["done"] == 1
        assert held["controls"]["resume"]
        resumed = service.resume_operation_run(run["run_id"])
        finished = service.get_operation_run(resumed["run_id"], wait_seconds=10)
        assert finished["status"] == "completed"
        assert finished["progress"]["total"] == 3
        assert finished["progress"]["done"] == 3
        # 0.8.64 (review T1008q, the coordinator's ruling): the stage counts again, read-only,
        # when Continue takes it up (a file it counted may be due again) and at its end
        # (nothing it counted is due again), besides the first count.
        assert decoded == [1, 2, 3] and counted == 3
    finally:
        release.set()
        service.close()
        engine.dispose()


def test_deep_checkup_keeps_checked_pages_when_a_tag_audit_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.checkup_operations import run_deep_checkup

    database = tmp_path / "checkup.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    offsets: list[int] = []
    stop = False

    def credits(*, offset: int, progress: Any, **_arguments: object) -> dict[str, Any]:
        """The first of two files needs a repair and the person stops there; the second is right."""

        offsets.append(offset)
        progress(offset + 1, 2, "")
        return {
            "offset": offset,
            "scanned": 1,
            "written_files_total": 2,
            "cancelled": offset == 0,
            "scope_id": "scope",
            "summary": {"by_status": {"lost": 1} if offset == 0 else {"ok": 1}},
        }

    def progress(_done: int, _total: int, line: str) -> None:
        nonlocal stop
        if "1 of 2" in line:
            stop = True

    monkeypatch.setattr(service, "audit_credits", credits)
    try:
        paused = run_deep_checkup(
            service,
            UserSettings(),
            checks=["credits"],
            is_cancelled=lambda: stop,
            progress=progress,
        )
        assert paused["cancelled"]
        assert offsets == [0]
        resumed = run_deep_checkup(
            service,
            UserSettings(),
            checks=["credits"],
            previous_result=paused,
        )
        assert not resumed["cancelled"]
        assert resumed["items"][0]["found"] == 1
        assert resumed["items"][0]["summary"] == "1 file to repair"
        assert offsets == [0, 1]
    finally:
        service.close()
        engine.dispose()


def test_server_submits_a_single_opt_in_deep_checkup_at_the_scheduled_hour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "scheduled.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    service.update_check_start_delay_seconds = 60.0
    settings = UserSettings(update_check_schedule="on_request")
    invoked: list[bool] = []

    def run(*, deep: bool, **_arguments: object) -> dict[str, Any]:
        invoked.append(deep)
        return {"items": [], "count": 0, "total": 0}

    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)
    monkeypatch.setattr(service, "run_library_checkup", run)
    submit = service.operation_runs.submit
    refused = iter(
        [
            {"run_id": "b" * 32, "status": "failed", "persisted": True},
            {"run_id": "c" * 32, "status": "queued", "persisted": False},
        ]
    )

    def submit_after_refusals(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = next(refused, None)
        return submit(*args, **kwargs) if result is None else result

    monkeypatch.setattr(service.operation_runs, "submit", submit_after_refusals)
    now = datetime(2026, 11, 29, 7, tzinfo=UTC)
    try:
        service.start_update_scheduler()
        monitor = service.deep_checkup_monitor
        assert monitor is not None
        monkeypatch.setattr(monitor, "_now", lambda: now)
        assert monitor.step().reason == "off"
        assert not invoked

        settings = settings.model_copy(update={"library_checkup_deep_schedule": "07:00"})
        assert monitor.step().reason == "busy"
        assert monitor.step().reason == "busy"
        assert monitor._store.last_handled() is None
        assert monitor.step().reason == "scheduled"
        assert monitor.step().reason == "waiting"
        run_id = monitor._store.load()["last_run_id"]
        saved = service.get_operation_run(run_id, wait_seconds=10)
        assert saved["status"] == "completed"
        assert invoked == [True]
    finally:
        service.close()
        engine.dispose()


@pytest.mark.parametrize("mirror_changes", [False, True])
def test_deep_backup_pause_preserves_an_isolated_cursor_for_the_same_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mirror_changes: bool
) -> None:
    from beatneat.application import backup_comparison

    library, mirror = tmp_path / "library", tmp_path / "mirror"
    library.mkdir()
    mirror.mkdir()
    for number in range(3):
        (mirror / f"Track {number}.mp3").write_bytes(f"synthetic audio {number}".encode())
    engine = create_database(tmp_path / "backup.sqlite3")
    service = AutomationService(
        paths=AppPaths(
            tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "backup.sqlite3"
        ),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    settings = UserSettings(
        backup_compare_depth="hashes",
        backup_compare_mirror_roots=[f"{library}={mirror}"],
    )
    monkeypatch.setattr(service, "_settings", lambda: settings)
    starts: list[int] = []
    compare = backup_comparison.compare
    reached, release = Event(), Event()

    def tracked(*args: Any, **kwargs: Any) -> Any:
        starts.append(kwargs["start"])
        progress = kwargs["progress"]
        if len(starts) == 1:

            def hold(done: int, total: int, line: str) -> None:
                progress(done, total, line)
                if (done, total) == (1, 3):
                    reached.set()
                    assert release.wait(timeout=8)

            kwargs["progress"] = hold
        return compare(*args, **kwargs)

    monkeypatch.setattr(backup_comparison, "compare", tracked)
    service.operation_runs.background = True
    try:
        run = service.submit_operation_run(
            "library.checkup.run", {"checks": ["backup_compare"], "deep": True}
        )
        assert reached.wait(timeout=8)
        live = service.get_operation_run(run["run_id"])
        assert (live["progress"]["done"], live["progress"]["total"]) == (1, 3)
        service.pause_operation_run(run["run_id"])
        release.set()
        paused = service.get_operation_run(run["run_id"], wait_seconds=8)
        assert (paused["progress"]["done"], paused["progress"]["total"]) == (2, 3)
        assert paused["result"]["checkpoint"]["done"]["backup_compare"] == 2

        standalone = service.backup_compare_audit(limit=1)
        assert standalone["rows_total"] == 3
        if mirror_changes:
            (mirror / "New first track.mp3").write_bytes(b"synthetic addition")
        resumed = service.resume_operation_run(run["run_id"])
        finished = service.get_operation_run(resumed["run_id"], wait_seconds=8)
        total = 4 if mirror_changes else 3
        assert finished["status"] == "completed"
        assert starts == [0, 0, 2]
        # BeatNeat never saw them: that is named beside what it knows to be missing.
        (item,) = finished["result"]["items"]
        assert (item["found"], item["unsolved"], item["removed_in_app"]) == (0, total, 0)
        assert (finished["progress"]["done"], finished["progress"]["total"]) == (total, total)
    finally:
        release.set()
        service.close()
        engine.dispose()


def test_desktop_deep_due_click_claims_only_a_durably_accepted_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "desktop.sqlite3"
    engine = create_database(database)
    service = AutomationService(
        paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
        engine=engine,
        session_factory=create_session_factory(engine),
    )
    settings = UserSettings(library_checkup_deep_schedule="07:00")
    now = datetime(2026, 11, 29, 7, tzinfo=UTC)
    monkeypatch.setattr(service, "_settings", lambda: settings)
    monkeypatch.setattr(checkup_operations, "_local_now", lambda: now)
    invocations: list[dict[str, object]] = []

    def run(_operation: str, arguments: dict[str, object], **_options: object) -> dict[str, Any]:
        invocations.append(arguments)
        return {
            "run_id": "a" * 32,
            "status": "failed" if len(invocations) == 1 else "queued",
            "persisted": len(invocations) != 2,
        }

    monkeypatch.setattr(service.operation_runs, "submit", run)
    try:
        assert checkup_operations.desktop_deep_checkup_due(tmp_path, settings) == now
        monkeypatch.setattr(service, "derived_writes_gate", lambda: False)
        with pytest.raises(ValueError, match="desktop can write"):
            checkup_operations.start_desktop_deep_checkup(service, now)
        assert not invocations

        monkeypatch.setattr(service, "derived_writes_gate", lambda: True)
        assert checkup_operations.start_desktop_deep_checkup(service, now)["status"] == "failed"
        assert checkup_operations.desktop_deep_checkup_due(tmp_path, settings) == now
        assert checkup_operations.start_desktop_deep_checkup(service, now)["status"] == "queued"
        assert checkup_operations.desktop_deep_checkup_due(tmp_path, settings) == now
        assert checkup_operations.start_desktop_deep_checkup(service, now)["status"] == "queued"
        assert checkup_operations.desktop_deep_checkup_due(tmp_path, settings) is None
        assert not checkup_operations.start_desktop_deep_checkup(service, now)
        assert invocations == [{"deep": True, "scheduled_for": now.isoformat()}] * 3
    finally:
        service.close()
        engine.dispose()

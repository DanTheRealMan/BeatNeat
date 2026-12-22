"""0.8.59 Home's Running and next: plain run names, the runs Home lists and the schedule."""

from __future__ import annotations

import json
import os
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from beatneat.application import home_status
from beatneat.application.home_status import read_home_runtime
from beatneat.application.run_names import RUN_KINDS, UNKNOWN_RUN, run_kind
from beatneat.automation.runs import RUN_SPECS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository


def test_every_run_operation_has_a_plain_name_and_unit() -> None:
    missing = sorted(set(RUN_SPECS) - set(RUN_KINDS))
    assert not missing, missing
    for operation, kind in RUN_KINDS.items():
        assert kind.name and "." not in kind.name and "_" not in kind.name, operation
        assert kind.unit and kind.unit != "position", operation
    assert run_kind("library.duplicates.reaudit.execute").name == "Re-auditing past removals"
    assert run_kind("artwork.cover_only_batch.execute").unit == "albums"
    assert run_kind("no.such.operation") is UNKNOWN_RUN
    assert "no.such" not in UNKNOWN_RUN.name


def test_kodi_cover_group_counts_folders_then_individual_covers() -> None:
    prefix = "media_servers.kodi.album_covers.group."
    for action, unit in (
        ("preview", "folders"),
        ("execute", "covers"),
        ("undo.preview", "covers"),
        ("undo.execute", "covers"),
    ):
        kind = run_kind(prefix + action)
        assert "Kodi album covers" in kind.name
        assert kind.unit == unit


def test_changes_files_matches_the_capability_catalog() -> None:
    from beatneat.automation.service import _CAPABILITIES

    media = {capability.name: capability.mutates_media for capability in _CAPABILITIES}
    wrong = sorted(
        operation
        for operation, kind in RUN_KINDS.items()
        if operation in media and media[operation] != kind.writes
    )
    assert not wrong, wrong


def _database(tmp_path: Path) -> tuple[Path, object]:
    database = tmp_path / "data" / "inventory.sqlite3"
    database.parent.mkdir(parents=True)
    return database, create_session_factory(create_database(database))


def _insert(
    session_factory: object,
    operation: str,
    *,
    transport: str,
    status: str = "running",
    progress: dict[str, object] | None = None,
    owner: str | None = None,
    arguments: dict[str, object] | None = None,
    pid: int | None = None,
    **after: object,
) -> str:
    run_id = uuid4().hex
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        repository = OperationRunRepository(session.connection())
        repository.insert(
            run_id=run_id,
            operation=operation,
            lane=None,
            status="running" if status not in {"queued", "running"} else status,
            transport=transport,
            arguments=arguments or {"paths": ["C:/private-fixture/a.mp3"]},
            items=(),
            owner=owner,
            owner_process_id=pid,
            progress=progress or {},
        )
        if status not in {"queued", "running"} or after:
            fields = dict(after)
            if status not in {"queued", "running"}:
                fields["status"] = status
            if status in {"completed", "interrupted", "cancelled", "failed"}:
                fields.setdefault("finished_at", datetime.now(UTC).isoformat())
            repository.update(run_id, **fields)
    return run_id


def test_home_names_a_confirmed_fill_and_keeps_ordinary_tag_edits_separate(tmp_path: Path) -> None:
    database, factory = _database(tmp_path)
    expected = {}
    for index, hint in enumerate((True, "true", 1, False)):
        run = _insert(
            factory,
            "library.tags.batch.apply",
            transport="http",
            status="running" if index % 2 else "paused",
            arguments={"_release_fill": hint, "confirmation_id": "private"},
        )
        expected[run] = (
            "Filling disc titles, sort names, artist lists and conductors"
            if hint is True
            else "Writing a tag edit"
        )
    completed = _insert(
        factory,
        "library.tags.batch.apply",
        transport="http",
        status="completed",
        arguments={"_release_fill": True, "confirmation_id": "private"},
    )
    runtime = read_home_runtime(factory, UserSettings(), database)  # type: ignore[arg-type]
    assert {card.run_id: card.name for card in runtime.runs} == expected
    (card,) = runtime.done_today
    assert card.run_id == completed
    assert card.name == "Disc titles, sort names, artist lists and conductors filled"
    assert card.unit == "songs" and card.writes


def test_home_lists_paused_runs_of_any_kind_and_recent_interrupted_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, session_factory = _database(tmp_path)
    host = socket.gethostname()
    ended_pid = os.getpid() + 1
    monkeypatch.setattr(home_status, "_process_exists", lambda pid: pid == os.getpid())
    server = _insert(
        session_factory,
        "library.duplicates.reaudit.execute",
        transport="http",
        progress={"done": 524, "total": 845, "eta_seconds": 480},
    )
    closed_window = _insert(
        session_factory,
        "library.tempo_key.batch.execute",
        transport="desktop",
        status="paused",
        progress={"done": 3, "total": 8},
    )
    live_desktop = _insert(
        session_factory,
        "library.leveling.measure",
        transport="desktop",
        owner=f"{host}:{os.getpid()}:x",
        pid=os.getpid(),
    )
    ended = _insert(
        session_factory,
        "library.checkup.run",
        transport="desktop",
        owner=f"{host}:{ended_pid}:x",
        pid=ended_pid,
        progress={"done": 2, "total": 9},
    )
    stale = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    old = _insert(
        session_factory,
        "library.checkup.run",
        transport="desktop",
        status="interrupted",
        now=stale,
        finished_at=stale,
    )

    runtime = read_home_runtime(session_factory, UserSettings(), database)  # type: ignore[arg-type]
    cards = {card.run_id: card for card in runtime.runs}

    assert set(cards) >= {server, closed_window, ended}
    assert live_desktop not in cards and old not in cards
    assert cards[server].name == "Re-auditing past removals" and cards[server].writes
    assert cards[server].unit == "files" and cards[server].can_pause and cards[server].can_stop
    assert cards[closed_window].status == "paused" and cards[closed_window].can_continue
    assert cards[ended].status == "interrupted" and cards[ended].can_continue
    assert not cards[ended].can_stop
    payload = json.dumps([card.name for card in runtime.runs])
    assert "private-fixture" not in payload


def test_an_interrupted_run_already_continued_is_not_listed(tmp_path: Path) -> None:
    database, session_factory = _database(tmp_path)
    first = _insert(
        session_factory, "library.checkup.run", transport="desktop", status="interrupted"
    )
    _insert(
        session_factory,
        "library.checkup.run",
        transport="desktop",
        status="completed",
        progress={"resumed_from": first},
    )

    runtime = read_home_runtime(session_factory, UserSettings(), database)  # type: ignore[arg-type]

    assert first not in {card.run_id for card in runtime.runs}


def test_a_paged_run_counts_its_pages_and_done_today_lists_finished_runs(tmp_path: Path) -> None:
    database, session_factory = _database(tmp_path)
    paged = _insert(
        session_factory,
        "library.duplicates.remove.batches.execute",
        transport="http",
        progress={
            "done": 524,
            "total": 845,
            "unit": "position",
            "items_total": 13,
            "items_completed": 8,
            "message": "C:/Music/Artist/Album/04 Song.flac",
        },
    )
    finished = _insert(
        session_factory,
        "library.intake.run",
        transport="schedule",
        status="completed",
        progress={"done": 12, "total": 12},
        finished_at=datetime.now(UTC).isoformat(),
    )

    runtime = read_home_runtime(session_factory, UserSettings(), database)  # type: ignore[arg-type]
    card = next(card for card in runtime.runs if card.run_id == paged)

    assert (card.steps_done, card.steps_total) == (8, 13)
    assert [done.run_id for done in runtime.done_today] == [finished]
    assert runtime.done_today[0].name == "Intake check"
    with session_factory() as session:  # type: ignore[attr-defined]
        current = OperationRunRepository(session.connection()).home_current_items([paged])
    assert current == {paged: "C:/Music/Artist/Album/04 Song.flac"}


def test_the_schedule_includes_the_deep_checkup_and_the_accuracy_report(tmp_path: Path) -> None:
    database, session_factory = _database(tmp_path)
    settings = UserSettings(library_checkup_deep_schedule="02:00")
    # 0.8.64: a fixed Wednesday noon. Run on a Sunday after 02:00 (matrix 0864k, 02:33), the
    # check had never run in this new folder, so it was due and Home showed it at the present
    # time, as it shows every due check (below).
    wednesday = datetime(2026, 12, 9, 12, 0).astimezone()

    runtime = read_home_runtime(
        session_factory,  # type: ignore[arg-type]
        settings,
        database,
        now=wednesday.astimezone(UTC),
    )
    by_label = {check.label: check for check in runtime.scheduled}

    deep = by_label["Deep check-up"]
    assert (deep.cadence, deep.note, deep.runs_on) == ("Weekly", "reads only", "writer")
    assert deep.at.astimezone().strftime("%A %d %H:%M") == "Sunday 13 02:00"
    sunday = datetime(2026, 12, 13, 2, 33).astimezone()
    due = read_home_runtime(
        session_factory,  # type: ignore[arg-type]
        settings,
        database,
        now=sunday.astimezone(UTC),
    )
    assert next(check for check in due.scheduled if check.label == "Deep check-up").at == sunday
    report = by_label["Monthly accuracy report"]
    assert report.cadence == "On the 1st" and report.runs_on == "server"
    assert report.at.astimezone().day == 1
    assert by_label["Library manifest check"].note == "file hashes"
    assert [check.at for check in runtime.scheduled] == sorted(
        check.at for check in runtime.scheduled
    )
    off = read_home_runtime(session_factory, UserSettings(), database)  # type: ignore[arg-type]
    assert "Deep check-up" not in {check.label for check in off.scheduled}


def test_system_status_names_runs_in_plain_words(tmp_path: Path) -> None:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    service = AutomationService.open(AppPaths.from_base(tmp_path))
    try:
        run_id = _insert(
            service.session_factory,
            "artwork.cover_only_batch.execute",
            transport="mcp",
            status="queued",
            progress={"done": 0, "total": 18},
        )
        runtime = service.system_status()["home"]["runtime"]
        run = next(run for run in runtime["runs"] if run["run_id"] == run_id)
        assert (run["name"], run["unit"], run["writes"]) == ("Embedding covers", "albums", True)
        assert run["can_stop"] and not run["can_continue"]
        assert "done_today" in runtime
        assert "private-fixture" not in json.dumps(runtime)
    finally:
        service.close()

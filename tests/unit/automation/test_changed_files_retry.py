"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import pytest
from sqlalchemy import text
from tests.unit.automation.test_changed_files import engine, song
from tests.unit.automation.test_changed_files import library as _fixture

from beatneat.application import comparison_reader as reader

library = _fixture


@pytest.mark.parametrize("repeated", [False, True])
def test_an_unnumbered_song_yields_to_a_save_and_gets_one_turn_at_the_end(
    library, monkeypatch, repeated
):
    from beatneat.application import comparison_access

    first, other = [song(library, f"{n}.mp3") for n in range(2)]
    identity = reader._identity
    monkeypatch.setattr(reader, "_identity", lambda stat: (stat.st_dev, 0, *identity(stat)[2:]))
    original = reader.read_file
    reads = []

    def read(path, audio, pace):
        reads.append(path)
        if path == first and (repeated or len(reads) == 1):
            with comparison_access.replacing(first):
                return original(path, audio, pace)
        return original(path, audio, pace)

    monkeypatch.setattr(reader, "read_file", read)
    result = engine(library).run(remember=True)
    assert reads == [first, other, first]
    assert result["counts"] == ({"unstable": 1, "remembered": 1} if repeated else {"remembered": 2})
    if repeated:
        assert engine(library).preview()["whole"] == 1
        (row,) = engine(library).results(outcome="could_not_read")["items"]
        assert row["result"] == "Changed while this check ran"


def _stopped(library, run):
    # The first transition may just be from queued to running.
    for _ in range(2):
        library.operation_runs.wait(run, 10)
        result = library.get_operation_run(run)
        if result["status"] not in ("queued", "running"):
            # Worker status can precede the transaction that saves the end and
            # clears the retries. Check the saved status before inspecting rows.
            from time import monotonic, sleep

            until = monotonic() + 10
            while monotonic() < until:
                with library.session_factory() as session:
                    stored = session.scalar(
                        text("SELECT status FROM operation_runs WHERE run_id=:run"), {"run": run}
                    )
                if stored == result["status"]:
                    return result
                sleep(0.01)
            pytest.fail("The worker finished without a saved status")
    pytest.fail("The comparison did not stop")


def _queued(library, run):
    with library.session_factory() as session:
        return session.scalar(
            text("select count(*) from file_comparison_retries where run_id=:run"), {"run": run}
        )


@pytest.mark.parametrize("paused", [False, True])
def test_retry_pages_go_only_when_the_run_finishes_or_is_cancelled(library, monkeypatch, paused):
    from beatneat.db import file_comparisons as db

    monkeypatch.setattr(db, "PAGE", 1)
    paths = [song(library, f"{i}.mp3") for i in range(2)]

    def missing(path, *_):
        if paused and path == paths[-1]:
            raise reader.Interrupted("share_unavailable")
        return reader.Read(problem="missing")

    monkeypatch.setattr(reader, "read_file", missing)
    library.operation_runs.serve()
    run = library.submit_operation_run("library.changed_files.run", {})["run_id"]
    result = _stopped(library, run)
    if paused:
        assert result["status"] == "paused" and _queued(library, run) == 1
        library.cancel_operation_run(run)
        assert library.get_operation_run(run)["status"] == "cancelled"
    else:
        assert result["status"] == "completed" and result["result"]["counts"] == {"missing": 2}
    assert _queued(library, run) == 0


def test_cancelling_an_interrupted_run_cleans_only_its_retry_pages(library):
    from tests.unit.application.test_t1090_badges import _run

    from beatneat.db import file_comparisons as db

    for n in (1, 2):
        _run(library.session_factory, n, "interrupted", "library.changed_files.run")
        with library.session_factory.begin() as session:
            db.save_retries(session, f"{n:032x}", 0, {1: "missing"})
    library.cancel_operation_run(f"{1:032x}")
    assert _queued(library, f"{1:032x}") == 0
    assert _queued(library, f"{2:032x}") == 1


def test_restart_discards_only_the_cancelled_comparisons_retry_pages(library):
    from beatneat.db import file_comparisons as db
    from beatneat.db.operation_run_repository import OperationRunRepository

    cancelled, interrupted = "a" * 32, "b" * 32
    with library.session_factory.begin() as session:
        repository = OperationRunRepository(session.connection())
        for run in (cancelled, interrupted):
            repository.insert(
                run_id=run,
                operation="library.changed_files.run",
                lane=None,
                status="running",
                transport="http",
                arguments={},
                items=[],
                owner="earlier",
                owner_process_id=123,
            )
            db.save_retries(session, run, 0, {1: "missing"})
        assert repository.request_control(cancelled, "cancel", segment=1)
    library.operation_runs.recover_interrupted()
    assert _queued(library, cancelled) == 0
    assert _queued(library, interrupted) == 1


def test_an_interrupted_runs_successor_keeps_the_pending_pages(library, monkeypatch):
    from types import SimpleNamespace

    from tests.unit.application.test_t1090_badges import _run

    from beatneat.db import file_comparisons as db

    monkeypatch.setattr(db, "PAGE", 2)
    paths = [song(library, f"{i}.mp3") for i in range(4)]
    reads = []

    def missing(path, *args):
        reads.append(path)
        if len(reads) == 6:
            raise reader.Interrupted("share_unavailable")
        return reader.Read(problem="missing")

    monkeypatch.setattr(reader, "read_file", missing)
    for n in (1, 2):
        _run(library.session_factory, n, "interrupted", "library.changed_files.run")
    old, new = (SimpleNamespace(run_id=f"{n:032x}") for n in (1, 2))
    saved = []
    check = engine(library)
    assert check.run(controls=old, save_checkpoint=saved.append)["paused"]
    done = check.run(controls=new, checkpoint=saved[-1])
    assert done["counts"] == {"missing": 4}
    assert reads == paths + paths[:2] + paths[1:]
    with library.session_factory.begin() as session:
        session.execute(text("DELETE FROM operation_runs WHERE run_id=:run"), {"run": old.run_id})
    assert db.retries(library.session_factory, new.run_id, 1) == {3: "missing", 4: "missing"}


def test_many_missing_songs_resume_mid_page_without_rewriting_the_retry_list(library, monkeypatch):
    import json

    from beatneat.automation import runs
    from beatneat.db import file_comparisons as db

    paths = [song(library, f"{i}.mp3") for i in range(15)]
    monkeypatch.setattr(db, "PAGE", 4)
    original = runs._RunState.save_checkpoint
    checkpoints = []
    reads = []

    def track(state, document):
        checkpoints.append(json.dumps(document))
        return original(state, document)

    def missing(path, *args):
        reads.append(path)
        if len(reads) == len(paths) + 6:
            raise reader.Interrupted("share_unavailable")
        return reader.Read(problem="missing")

    monkeypatch.setattr(runs._RunState, "save_checkpoint", track)
    monkeypatch.setattr(reader, "read_file", missing)
    library.operation_runs.serve()
    run = library.submit_operation_run("library.changed_files.run", {})["run_id"]
    result = _stopped(library, run)
    assert result["status"] == "paused"
    assert result["result"]["counts"] == {"missing": 15}
    assert all("retry" not in json.loads(data) for data in checkpoints)
    with library.session_factory() as session:
        assert session.execute(
            text(
                "SELECT count(*),count(DISTINCT page) FROM file_comparison_retries "
                "WHERE run_id=:id AND cause='missing'"
            ),
            {"id": run},
        ).one() == (15, 4)
    resumed = library.resume_operation_run(run)["run_id"]
    final = _stopped(library, resumed)
    assert final["status"] == "completed"
    assert final["result"]["counts"] == {"missing": 15}
    assert _queued(library, run) == 0
    assert reads == paths + paths[:6] + paths[5:]
    assert len(checkpoints) < len(reads) - 5


@pytest.mark.parametrize("repeated", [False, True])
def test_database_busy_retries_or_pauses_with_the_last_committed_page(
    library, monkeypatch, repeated
):
    from sqlalchemy.exc import OperationalError

    from beatneat.db import file_comparisons as db

    paths = [song(library, f"{i}.mp3") for i in range(3)]
    monkeypatch.setattr(db, "PAGE", 1)
    saved = db.save
    reads = []
    attempts = []
    original = reader.read_file

    def reading(path, *args):
        reads.append(path)
        return original(path, *args)

    def locked(session, rows):
        if rows[0]["path"] == str(paths[1]) and (repeated or not attempts):
            attempts.append(1)
            saved(session, rows)
            raise OperationalError("saving a comparison", {}, Exception("database is locked"))
        return saved(session, rows)

    library.operation_runs.serve()
    monkeypatch.setattr(reader, "read_file", reading)
    monkeypatch.setattr(db, "save", locked)
    run = library.submit_operation_run("library.changed_files.run", {"remember": True})["run_id"]
    result = _stopped(library, run)
    if repeated:
        assert result["status"] == "paused" and result["stop_reason"] == "database_busy"
        assert "Continue" in result["result"]["message"]
        assert result["result"]["processed"] == 1
        assert 1 < len(attempts) < 10
        assert len(engine(library).results()["items"]) == 1
        monkeypatch.setattr(db, "save", saved)
        run = library.resume_operation_run(run)["run_id"]
        result = _stopped(library, run)
    assert result["status"] == "completed"
    assert result["result"]["counts"] == {"remembered": 3}
    assert reads == (paths[:2] + paths[1:] if repeated else paths)


def test_only_busy_database_errors_pause_a_comparison(library, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from beatneat.db import file_comparisons as db

    song(library)

    def fail(*args, **kwargs):
        raise OperationalError("loading", {}, Exception("database is busy"))

    with monkeypatch.context() as patch:
        patch.setattr(db, "files", fail)
        result = engine(library).run()
        assert result["paused"] and result["stop_reason"] == "database_busy"
        assert result["processed"] == 0

    def broken(*args, **kwargs):
        raise OperationalError("saving", {}, Exception("missing column"))

    monkeypatch.setattr(db, "save", broken)
    with pytest.raises(OperationalError, match="missing column"):
        engine(library).run()


@pytest.mark.parametrize("mutation", ["changed", "gone", "moved"])
def test_changed_library_item_is_retried_at_end_without_losing_neighbors(
    library, mutation, monkeypatch
):
    from beatneat.db.inventory_scope import normalize_path

    paths = [song(library, f"{i}.mp3") for i in range(3)]
    target = paths[1]
    moved = target.with_name("new.mp3")
    check = engine(library)
    calls = []
    original = reader.read_file

    def concurrent(path, *args):
        result = original(path, *args)
        calls.append(path)
        if path == target and len(calls) == 2:
            with library.session_factory.begin() as session:
                if mutation == "gone":
                    session.execute(
                        text("DELETE FROM inventory_records WHERE path=:p"), dict(p=str(path))
                    )
                elif mutation == "moved":
                    path.rename(moved)
                    session.execute(
                        text(
                            "UPDATE inventory_records SET path=:m,normalized_path=:k WHERE path=:p"
                        ),
                        dict(m=str(moved), k=normalize_path(moved), p=str(path)),
                    )
                else:
                    path.write_bytes(b"longer")
                    session.execute(
                        text(
                            "UPDATE inventory_records SET size_bytes=6,modified_time_ns=:m "
                            "WHERE path=:p"
                        ),
                        dict(m=path.stat().st_mtime_ns, p=str(path)),
                    )
        return result

    monkeypatch.setattr(reader, "read_file", concurrent)
    saved = []
    run = check.run(remember=True, save_checkpoint=saved.append)
    assert run["processed"] == 3
    assert run["changed_during"] == 1
    if mutation == "gone":
        assert calls == paths
        assert run["counts"] == {"remembered": 2, "gone": 1}
    else:
        assert calls == [*paths, moved if mutation == "moved" else target]
        assert run["counts"] == {"remembered": 3}
    assert len(check.results()["items"]) == (2 if mutation == "gone" else 3)


def test_pause_during_last_attempt_resumes_that_file_only(library, monkeypatch):
    paths = [song(library, f"{i}.mp3") for i in range(3)]
    calls = []
    original = reader.read_file

    def interrupted(path, *args):
        calls.append(path)
        if len(calls) == 1:
            return reader.Read(problem="unstable")
        if len(calls) == 4:
            raise reader.Interrupted("share_unavailable")
        return original(path, *args)

    monkeypatch.setattr(reader, "read_file", interrupted)
    check = engine(library)
    saved = []
    run = check.run(remember=True, save_checkpoint=saved.append)
    assert run["paused"] and run["counts"] == {"unstable": 1, "remembered": 2}
    assert run["changed_items"][0]["result"] == "Changed while this check ran"
    done = check.run(remember=True, checkpoint=saved[-1])
    assert done["counts"] == {"remembered": 3}
    assert calls == [*paths, paths[0], paths[0]]

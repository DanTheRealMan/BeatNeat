"""Only a sealed whole-library question can start an album. Use synthetic songs."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library

from beatneat.application.activity_feed import read_activity

PREVIEW = "library.rename.batch.preview"
ITEMS = "library.rename.batch.items"
EXECUTE = "library.rename.batch.execute"


def _preview(service):
    run = service.invoke(PREVIEW)
    assert run["status"] == "completed", run
    return run["result"]


def test_pages_choices_one_claim_and_undo_each_album(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        songs = library.album("Intake/A", 2) + library.album("Intake/B", 1, album="Wood")
        before = {song: song.read_bytes() for song in songs}
        plan = _preview(service)
        assert plan["albums"]["move"] == 2
        assert plan["songs"]["move"] == 3
        assert plan["copy_recovery"]["files"] == 3
        assert plan["copy_recovery"]["bytes"] == sum(map(len, before.values()))
        assert plan["copy_confirmation_id"] != plan["confirmation_id"]
        scope = {"preview_id": plan["preview_id"]}
        for offset in range(3):
            page = service.invoke(ITEMS, {**scope, "offset": offset, "limit": 1})
            assert page["total"] == 3
            assert len(page["items"]) == 1
        assert before == {song: song.read_bytes() for song in songs}
        confirm = {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True}
        with pytest.raises(ValueError):
            service.invoke(EXECUTE, {**confirm, "keep_copies": False})
        run = service.invoke(EXECUTE, confirm)
        assert run["status"] == "completed", run
        assert run["result"]["renamed_count"] == 3
        with pytest.raises(ValueError):
            service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        page = service.invoke(ITEMS, scope)
        children = {item["operation_id"] for item in page["items"]}
        assert None not in children and len(children) == 2
        assert children <= {
            row.undo_operation_id
            for row in read_activity(service.session_factory).entries
            if row.undo_operation == "library.rename.undo" and row.source == "whole_rename"
        }
        for child in children:
            service.preview_filename_undo(child)
            service.undo_filename_rename(child)
        assert before == {song: song.read_bytes() for song in songs}


def test_a_stale_album_cannot_shrink_or_stop_its_independent_neighbour(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        first, second = library.album("A", 2)
        last = library.song("B/one.mp3", title="One", album="Wood")
        service = library.service
        plan = _preview(service)
        first.write_bytes(b"changed")
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 1
        assert run["result"]["renamed_count"] == 1
        assert first.read_bytes() == b"changed" and second.exists() and not last.exists()


def test_new_settings_or_client_paths_cannot_retarget_a_confirmation(tmp_path: Path) -> None:
    with named_library(tmp_path) as library:
        (song,) = library.album("Incoming", 1)
        service = library.service
        with pytest.raises(ValueError):
            service.invoke(PREVIEW, {"paths": [str(song)]})
        plan = _preview(service)
        service.update_settings({"naming_template": "{title}.mp3"})
        with pytest.raises(ValueError):
            service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert song.is_file()


@pytest.mark.parametrize("cancel", [True, False])
def test_stop_at_album_boundary_never_replays_completed_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    from threading import Event

    from beatneat.application.filename_rename import FilenameRenameService

    with named_library(tmp_path) as library:
        service = library.service
        library.album("A", 2)
        library.album("B", 1, album="Wood")
        plan = _preview(service)
        started, release = Event(), Event()
        calls = []
        original = FilenameRenameService.execute

        def execute(self, *args, **kwargs):
            receipt = original(self, *args, **kwargs)
            calls.append(receipt.operation_id)
            started.set()
            assert release.wait(30)
            return receipt

        monkeypatch.setattr(FilenameRenameService, "execute", execute)
        service.operation_runs.background = True
        confirm = {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True}
        run = service.invoke(EXECUTE, confirm)
        run_id = run["run_id"]
        try:
            assert started.wait(25)
            if cancel:
                service.cancel_operation_run(run_id)
            else:
                service.pause_operation_run(run_id)
        finally:
            release.set()
        stopped = service.get_operation_run(run_id, wait_seconds=25)
        assert stopped["status"] == ("cancelled" if cancel else "paused"), stopped
        assert stopped["result"]["completed_albums"] == 1
        with pytest.raises(ValueError):
            service.invoke(EXECUTE, confirm)
        if not cancel:
            with pytest.raises(ValueError):
                service.resume_operation_run(run_id, arguments={"keep_copies": False})
            service.resume_operation_run(run_id)
            result = service.get_operation_run(run_id, wait_seconds=25)
            assert result["status"] == "completed", result
            assert result["result"]["renamed_count"] == 3
        assert len(set(calls)) == len(calls) == (1 if cancel else 2)


def test_no_copy_route_never_uses_copy_on_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import move_without_copy as core
    from beatneat.application.filename_rename import FilenameRenameService

    with named_library(tmp_path, move_folder_rest=False) as library:
        (song,) = library.album("A", 1)
        service = library.service
        preview = service._build_filename_rename_preview([song], whole_albums=True)
        source = preview.plan.members[0].source
        identity = core.FileIdentity(
            "1",
            "volume",
            "NTFS",
            "2",
            source.size_bytes,
            source.modified_time_ns,
            43,
            "",
        )
        monkeypatch.setattr(
            core,
            "capture_member_quick",
            lambda kind, source, target, ordinal: core.MoveMember(
                ordinal, kind, source, target, identity
            ),
        )
        monkeypatch.setattr(
            core,
            "album_plan",
            lambda key, root, members, run_id: core.AlbumMovePlan(
                key, root, tuple(members), run_id
            ),
        )
        monkeypatch.setattr(
            core.MoveWithoutCopy, "recover_pending", lambda self: core.MoveRecoverySummary()
        )
        calls = []

        def refuse(self, plan, *, operation_id, on_intent):
            calls.append(plan)
            return core.AlbumMoveResult(operation_id, "refused", message="A different file.")

        monkeypatch.setattr(core.MoveWithoutCopy, "execute", refuse)
        monkeypatch.setattr(
            FilenameRenameService, "execute", lambda *a, **kw: pytest.fail("copied")
        )
        report = _preview(service)
        assert report["copy_albums"] == report["recovery"]["files"] == 0
        assert report["copy_recovery"]["files"] == 1
        run = service.invoke(EXECUTE, {"confirmation_id": report["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 1
        assert len(calls) == 1 and song.exists()


def test_a_missing_page_or_expired_question_can_never_be_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import rename_batches

    with named_library(tmp_path) as library:
        (song,) = library.album("A", 1)
        service = library.service
        plan = _preview(service)
        with service.session_factory.begin() as session:
            session.connection().exec_driver_sql("DELETE FROM rename_batch_albums")
        with pytest.raises(ValueError):
            service.invoke(ITEMS, {"preview_id": plan["preview_id"]})
        with monkeypatch.context() as patch:
            patch.setattr(
                rename_batches, "time", type("Clock", (), {"time": staticmethod(lambda: 10**11)})
            )
            with pytest.raises(ValueError):
                service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        result = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert result["status"] == "refused"
        assert song.is_file()


@pytest.mark.parametrize("copies", [False, True])
def test_an_archive_bit_change_alone_keeps_the_approved_route(tmp_path: Path, copies: bool) -> None:
    from tests.unit.application.test_move_without_copy import _change_attributes

    with named_library(tmp_path, move_folder_rest=False) as library:
        (song,) = library.album("Incoming", 1)
        before = song.read_bytes()
        service = library.service
        plan = _preview(service)
        if not copies and plan["copy_albums"]:
            pytest.skip("The temporary volume cannot move these files by handle.")
        _change_attributes(song)
        choice = plan["copy_confirmation_id" if copies else "confirmation_id"]
        run = service.invoke(EXECUTE, {"confirmation_id": choice, "keep_copies": copies})
        assert run["result"]["renamed_count"] == 1
        (row,) = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
        assert row["route"] == ("copy" if copies else "move")
        assert not song.exists() and Path(row["target"]).read_bytes() == before
        service.undo_filename_rename(row["operation_id"])
        assert song.read_bytes() == before


@pytest.mark.parametrize("copies", [False, True])
def test_a_changed_song_staying_in_place_is_named_before_the_album_moves(
    tmp_path: Path, copies: bool
) -> None:
    from tests.unit.application.test_move_without_copy import _change_attributes

    with named_library(
        tmp_path, naming_template="{album_artist}/{album}/{title}.mp3", move_folder_rest=False
    ) as library:
        moving = library.song("Incoming/Track.mp3", title="First")
        voter = library.song("The Alders/Coastlines/A3.mp3", title="A3")
        service = library.service
        plan = _preview(service)
        assert plan["songs"]["unchanged"] == plan["songs"]["move"] == 1
        _change_attributes(voter)
        choice = plan["copy_confirmation_id" if copies else "confirmation_id"]
        run = service.invoke(EXECUTE, {"confirmation_id": choice, "keep_copies": copies})
        assert run["result"]["failed_albums"] == 1
        assert run["result"]["message"] == (
            '"A3.mp3" changed since the preview, and the album\'s folder depends on it. '
            "Preview again."
        )
        assert moving.is_file() and voter.is_file()


def test_move_contract_keeps_a_separate_album_receipt_and_checks_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import json

    from beatneat.application import move_without_copy as core
    from beatneat.application.activity_feed import read_activity_detail
    from beatneat.application.filename_rename import FilenameRenameError

    with named_library(tmp_path, move_folder_rest=False) as library:
        originals = library.album("Incoming", 2)
        before = {song: song.read_bytes() for song in originals}
        service = library.service
        reads = []
        read = core.files.descriptor_digest

        def counted(*args, **kwargs):
            result = read(*args, **kwargs)
            reads.append(result[1])
            return result

        monkeypatch.setattr(core.files, "descriptor_digest", counted)
        plan = _preview(service)
        assert reads == []
        query = {"preview_id": plan["preview_id"]}
        if plan["copy_albums"]:
            reason = service.invoke(ITEMS, query)["items"][0]["copy_reason"]
            pytest.skip(f"These temporary files cannot move by handle. {reason}")
        assert plan["recovery"]["files"] == 0
        assert plan["estimate_seconds"] is None
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["status"] == "completed", run.get("error")
        assert run["result"]["renamed_count"] == 2, run["result"]
        expected = sorted(hashlib.sha256(data).hexdigest() for data in before.values())
        assert sorted(reads) == expected
        rows = service.invoke(ITEMS, query)["items"]
        assert all(row["route"] == "move" for row in rows)
        assert all(not song.exists() for song in originals)
        assert all(Path(row["target"]).read_bytes() == before[Path(row["source"])] for row in rows)
        (entry,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.source == "whole_rename"
        ]
        operation = entry.undo_operation_id
        assert operation and entry.undo_operation == "library.rename.undo" and entry.count == 2
        with service.engine.connect() as db:
            doc = json.loads(
                db.exec_driver_sql(
                    "SELECT plan_document FROM album_move_plans WHERE operation_id=?", (operation,)
                ).scalar_one()
            )
        assert sorted(doc["hashes"].values()) == expected
        assert all(not m["identity"]["sha256_hex"] for m in doc["plan"]["members"])
        detail = read_activity_detail(service.session_factory, entry)
        assert len(detail.tracks) == 2 and detail.verified_steps == 4
        originals[0].parent.mkdir(exist_ok=True)
        originals[0].write_bytes(b"occupied")
        with pytest.raises(FilenameRenameError):
            service.undo_filename_rename(operation)
        assert originals[0].read_bytes() == b"occupied" and not originals[1].exists()
        originals[0].unlink()
        question = service.preview_filename_undo(operation)
        assert question["move_without_copy"] is True
        assert question["restored_paths"] == [str(p) for p in originals]
        undo = service.undo_filename_rename(operation)
        assert undo["restored_count"] == 2 and undo["parent_operation_id"] == operation
        assert undo["operation_id"] != operation
        assert {song: song.read_bytes() for song in originals} == before
        assert _preview(service)["estimate_seconds"] >= 1


def test_album_moves_and_undos_wake_navidrome_with_both_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, move_folder_rest=False) as library:
        library.album("Incoming/A", 1)
        library.album("Incoming/B", 1, album="Wood")
        service = library.service
        plan = _preview(service)
        if plan["copy_albums"]:
            pytest.skip("The temporary volume cannot move files by handle.")
        servers = service.media_server_operations
        scanner = servers.navidrome
        assert scanner is not None
        folders = []
        wakes = []

        def record(changes):
            folders.append(frozenset(Path(path).parent for path, _ in changes))
            return {}

        def wake():
            wakes.append(len(folders))
            return {"status": "waiting"}

        monkeypatch.setattr(servers, "enabled", lambda: True)
        monkeypatch.setattr(servers._refresh, "refresh_changes", record)
        monkeypatch.setattr(scanner, "enabled", lambda: True)
        monkeypatch.setattr(scanner, "read_tags_first", lambda *_a, **_kw: None)
        monkeypatch.setattr(scanner, "follow_write", wake)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["completed_albums"] == 2
        rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
        pairs = [frozenset(Path(row[k]).parent for k in ("source", "target")) for row in rows]
        assert all(len(pair) == 2 for pair in pairs)
        assert folders == pairs
        assert wakes == [1, 2]
        for row in rows:
            service.preview_filename_undo(row["operation_id"])
            service.undo_filename_rename(row["operation_id"])
        assert folders == pairs + pairs
        assert wakes == [1, 2, 3, 4]


def test_copy_receipt_links_quick_and_full_plans_without_changing_intent(tmp_path: Path) -> None:
    import json

    with named_library(tmp_path) as library:
        first, second = library.album("Incoming", 2)
        expected = first.stat().st_size + second.stat().st_size
        service = library.service
        plan = _preview(service)
        assert plan["read_bytes"] == expected
        run = service.invoke(
            EXECUTE, {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True}
        )
        assert run["status"] == "completed", run.get("error")
        assert run["progress"]["position"]["bytes_total"] == expected
        assert run["progress"]["position"]["bytes_read"] == expected
        with service.engine.connect() as db:
            quick, full, reviewed, executed = db.exec_driver_sql(
                "SELECT a.document,e.payload_document,r.reviewed_plan_id,r.execution_plan_id "
                "FROM rename_batch_albums a "
                "JOIN rename_batch_receipts r USING(preview_id,ordinal) "
                "JOIN filename_rename_events e "
                "USING(operation_id) WHERE event_index=1"
            ).one()
        intent = json.loads(full)
        assert "batch_plan_id" not in intent
        assert reviewed == json.loads(quick)["plan_id"]
        assert executed == intent["plan_id"] == json.loads(intent["plan_document"])["plan_id"]
        assert reviewed != executed


def test_copy_link_failure_rolls_back_the_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import rename_batches

    with named_library(tmp_path) as library:
        (song,) = library.album("A", 1)
        before = song.read_bytes()
        service = library.service
        plan = _preview(service)
        original = rename_batches.link

        def refuse(session, key, index, operation_id, route, reason="", **plans):
            original(session, key, index, operation_id, route, reason, **plans)
            if route == "copy":
                raise ValueError("Could not commit the receipt.")

        monkeypatch.setattr(rename_batches, "link", refuse)
        run = service.invoke(
            EXECUTE, {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True}
        )
        assert run["result"]["failed_albums"] == 1
        assert song.read_bytes() == before
        with service.engine.connect() as db:
            assert db.exec_driver_sql("SELECT count(*) FROM filename_rename_events").scalar() == 0
            assert db.exec_driver_sql("SELECT route FROM rename_batch_receipts").scalar() == "held"


@pytest.mark.parametrize("copies", (True, False))
def test_interrupted_commit_before_progress_resumes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copies: bool
) -> None:
    from uuid import uuid4

    from beatneat.application import move_without_copy as core
    from beatneat.automation.whole_rename import WholeRename
    from beatneat.db.operation_run_repository import OperationRunRepository
    from beatneat.domain.rename_batch_requests import RenameBatchExecuteRequest

    with named_library(tmp_path) as library:
        library.album("A", 1)
        library.album("B", 1, album="Land")
        service = library.service
        plan = _preview(service)
        if not copies and plan["copy_albums"]:
            rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
            pytest.skip(next(row["copy_reason"] for row in rows if row["copy_reason"]))
        choice = "copy_confirmation_id" if copies else "confirmation_id"
        arguments = {"confirmation_id": plan[choice], "keep_copies": copies}
        previous_id = uuid4().hex
        with service.engine.begin() as db:
            OperationRunRepository(db).insert(
                run_id=previous_id,
                operation=EXECUTE,
                lane="write",
                status="running",
                transport="http",
                arguments=arguments,
                items=(),
                owner="other-host:4242:test",
                owner_process_id=4242,
                progress={"done": 0, "total": 2},
            )

        class Interrupted:
            run_id = previous_id
            segment = 1
            resumed_from = None

            def should_stop(self):
                with service.engine.connect() as db:
                    return (
                        db.exec_driver_sql("SELECT count(*) FROM rename_batch_receipts").scalar()
                        > 0
                    )

            def position_progress(self, *args, **kwargs):
                pass

        request = RenameBatchExecuteRequest(**arguments)
        observed = []
        recover = core.MoveWithoutCopy.recover_pending

        def track_recovery(mover):
            result = recover(mover)
            observed.append(result)
            return result

        monkeypatch.setattr(core.MoveWithoutCopy, "recover_pending", track_recovery)
        if copies:
            first = WholeRename(service).execute(request, Interrupted())
            assert first["completed_albums"] == 1
        else:
            # All names have moved, but no inventory projection or run progress survived.
            class PowerLoss(BaseException):
                pass

            def interrupt(*args, **kwargs):
                raise PowerLoss

            with monkeypatch.context() as patch:
                patch.setattr(core.MoveWithoutCopy, "_commit", interrupt)
                with pytest.raises(PowerLoss):
                    WholeRename(service).execute(request, Interrupted())
            (unfinished,) = core.MoveWithoutCopy(service.session_factory).pending()
        assert not observed
        assert service.operation_runs.recover_interrupted() == [previous_id]
        wakes = []

        def offline():
            wakes.append(observed[-1].committed)
            raise OSError("Scanner unavailable after recovery")

        monkeypatch.setattr(service.media_server_operations.navidrome, "follow_write", offline)
        continued = service.resume_operation_run(previous_id)
        assert continued["run_id"] != previous_id
        final = service.get_operation_run(continued["run_id"], wait_seconds=20)
        assert final["status"] == "completed", final.get("error")
        assert final["result"]["renamed_count"] == 2
        assert len(observed) == 1
        if not copies:
            assert observed[0].committed == (unfinished,)
            assert wakes == [(unfinished,)]
            assert core.MoveWithoutCopy(service.session_factory).pending() == ()
            rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
            assert {row["route"] for row in rows} == {"move"}
            assert len({row["operation_id"] for row in rows}) == 2
            assert all(Path(row["target"]).exists() for row in rows)
            assert rows[0]["operation_id"] == unfinished
            return
        assert not wakes
        with service.engine.connect() as db:
            assert (
                db.exec_driver_sql(
                    "SELECT count(*) FROM filename_rename_events WHERE event_type='INTENT_RECORDED'"
                ).scalar()
                == 2
            )


def test_equal_album_labels_in_different_roots_keep_separate_groups(tmp_path: Path) -> None:
    from tests.naming_fixtures import NamedLibrary

    with named_library(tmp_path) as library:
        service = library.service
        second = tmp_path / "Second"
        second.mkdir()
        service.add_root(second)
        library.album("A", 2)
        NamedLibrary(service, second).album("B", 2)
        preview = _preview(service)
        assert preview["albums"]["move"] == 2
        scope = {"preview_id": preview["preview_id"]}
        rows = service.invoke(ITEMS, scope)["items"]
        assert len({row["album"] for row in rows}) == 1
        assert rows[0]["album_key"] == rows[1]["album_key"]
        assert rows[2]["album_key"] == rows[3]["album_key"]
        assert rows[0]["album_key"] != rows[2]["album_key"]
        page = service.invoke(ITEMS, {**scope, "offset": 1, "limit": 2})
        assert rows[1:3] == page["items"]


def test_rolled_back_album_is_named_on_its_own_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import move_without_copy as core

    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        (first,) = library.album("A", 1)
        (last,) = library.album("B", 1, album="Wood")
        before = first.read_bytes()
        plan = _preview(service)
        query = {"preview_id": plan["preview_id"]}
        if plan["copy_albums"]:
            rows = service.invoke(ITEMS, query)["items"]
            pytest.skip(next(row["copy_reason"] for row in rows if row["copy_reason"]))
        commit = core.MoveWithoutCopy._commit

        def fail_first(mover, operation_id, album, *, by):
            if album.members[0].source == first:
                raise ValueError("Synthetic projection refusal")
            commit(mover, operation_id, album, by=by)

        monkeypatch.setattr(core.MoveWithoutCopy, "_commit", fail_first)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["failed_albums"] == run["result"]["completed_albums"] == 1
        assert first.read_bytes() == before and not last.exists()
        rows = service.invoke(ITEMS, query)["items"]
        failed, ok = rows
        assert failed["source"] == str(first)
        assert failed["route"] == "move" and failed["operation_id"]
        assert "put back" in failed["reason"]
        assert not ok["reason"]

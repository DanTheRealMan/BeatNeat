"""0.9.10: Undo for "Use this file from now on" (Files that changed by themselves)."""

from __future__ import annotations

import json
import os
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from tests.unit.automation.test_changed_files import engine, replace, song
from tests.unit.automation.test_changed_files import library as _fixture
from tests.unit.automation.test_v0751_interrupted_apply_interfaces import _mcp_call

from beatneat.automation import comparison_undo
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.db import comparison_decisions as decisions
from beatneat.db.models import InventoryRecordModel
from beatneat.platform_paths import AppPaths

library = _fixture
PREVIEW, EXECUTE = comparison_undo.PREVIEW, comparison_undo.EXECUTE
_SAVED = b"musicTAG" + bytes(125)


def rows(service: AutomationService) -> list[dict[str, Any]]:
    with service.session_factory() as session:
        found = session.execute(
            text("SELECT * FROM file_comparisons ORDER BY inventory_record_id")
        ).mappings()
        return [{k: v for k, v in row.items() if k != "generation"} for row in found]


def undone(service: AutomationService) -> int:
    with service.session_factory() as session:
        return int(session.scalar(text("SELECT count(*) FROM file_comparison_undos")) or 0)


def scan(service: AutomationService, path: Any) -> None:
    found = path.stat()
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE inventory_records SET size_bytes=:size, modified_time_ns=:time "
                "WHERE path=:path"
            ),
            {"size": found.st_size, "time": found.st_mtime_ns, "path": str(path)},
        )


def saved(service: AutomationService, count: int = 1) -> list[Any]:
    """Files with a record, each saved again since."""

    paths = [song(service, f"song{number}.mp3") for number in range(count)]
    engine(service).run(remember=True)
    for path in paths:
        path.write_bytes(_SAVED)
        scan(service, path)
    engine(service).run()
    return paths


def accept(service: AutomationService) -> dict[str, Any]:
    check = engine(service)
    return check.run(accept=check.preview(use_filter="everything")["use_present"])


def undo(service: AutomationService, **choice: Any) -> dict[str, Any]:
    plan = service.invoke(PREVIEW, choice)
    choice = {key: plan[key] for key in ("run_id", "decisions") if plan[key]}
    return service.invoke(EXECUTE, {**choice, "confirmation_id": plan["confirmation_id"]})


def test_undo_brings_the_exact_earlier_record_and_result_back(library):
    (path,) = saved(library)
    before = rows(library)
    result = accept(library)
    assert result["undo"]["available"] and result["undo"]["operation"] == PREVIEW
    (item,) = engine(library).results()["items"]
    assert item["outcome"] == "accepted" and item["undo"]["message"] is None
    assert rows(library) != before
    plan = library.invoke(PREVIEW, {"run_id": result["undo"]["run_id"]})
    assert plan["count"] == 1 and plan["refused"] == [] and plan["read_only"]
    assert plan["items"][0]["path"] == str(path)
    assert plan["items"][0]["earlier_outcome"] == "tags"
    assert plan["items"][0]["earlier_result"].startswith("Only the tags")
    done = undo(library, run_id=result["undo"]["run_id"])
    assert done["status"] == "completed" and done["undone_count"] == 1
    assert done["media_changed"] is False and path.read_bytes() == _SAVED
    assert rows(library) == before
    # The comparison works against the earlier record again.
    path.write_bytes(b"music")
    scan(library, path)
    assert engine(library).run()["counts"] == {"same": 1}


def test_an_undone_decision_can_be_made_and_undone_again(library):
    saved(library)
    before = rows(library)
    for _round in range(3):
        result = accept(library)
        assert result["counts"] == {"accepted": 1}
        assert undo(library, run_id=result["undo"]["run_id"])["undone_count"] == 1
        assert rows(library) == before
    assert undone(library) == 3


def test_a_confirmation_is_used_once_and_binds_the_exact_decision(library):
    saved(library, 2)
    first = accept(library)["undo"]["run_id"]
    plan = library.invoke(PREVIEW, {"run_id": first})
    confirmed = {"run_id": first, "confirmation_id": plan["confirmation_id"]}
    for bad in ("0" * 64, "short", None):
        with pytest.raises(ValueError):
            library.invoke(EXECUTE, {**confirmed, "confirmation_id": bad})
    # One of its files was undone on its own since: this confirmation names another set.
    (one, other) = [item["undo"]["decision"] for item in engine(library).results()["items"]]
    single = library.invoke(PREVIEW, {"decisions": [one]})
    with pytest.raises(ValueError, match="Preview the Undo again"):
        library.invoke(EXECUTE, {**confirmed, "confirmation_id": single["confirmation_id"]})
    assert undo(library, decisions=[one])["undone_count"] == 1
    with pytest.raises(ValueError, match="Preview the Undo again"):
        library.invoke(EXECUTE, confirmed)
    assert undone(library) == 1
    plan = library.invoke(PREVIEW, {"run_id": first})
    assert plan["count"] == 1 and plan["items"][0]["decision"] == other
    assert plan["refused"][0]["code"] == "already_undone"
    confirmed["confirmation_id"] = plan["confirmation_id"]
    assert library.invoke(EXECUTE, confirmed)["undone_count"] == 1
    with pytest.raises(ValueError, match="Nothing of this decision"):
        library.invoke(EXECUTE, confirmed)
    assert library.invoke(PREVIEW, {"run_id": first})["confirmation_id"] is None


@pytest.mark.parametrize("scanned", [False, True])
def test_a_file_saved_again_keeps_its_record(library, scanned):
    changed, other = saved(library, 2)
    run = accept(library)["undo"]["run_id"]
    plan = library.invoke(PREVIEW, {"run_id": run})
    changed.write_bytes(b"saved again")
    if scanned:
        scan(library, changed)
        with pytest.raises(ValueError, match="Preview the Undo again"):
            library.invoke(EXECUTE, {"run_id": run, "confirmation_id": plan["confirmation_id"]})
        assert undone(library) == 0
        plan = library.invoke(PREVIEW, {"run_id": run})
        assert plan["refused"][0]["code"] == "file_changed" and plan["count"] == 1
    kept = rows(library)[0]
    done = library.invoke(EXECUTE, {"run_id": run, "confirmation_id": plan["confirmation_id"]})
    assert done["undone_count"] == 1 and rows(library)[0] == kept
    if not scanned:
        assert done["status"] == "partial" and done["refused"][0]["code"] == "file_changed"
        assert done["refused"][0]["path"] == str(changed)
    assert changed.read_bytes() == b"saved again" and other.read_bytes() == _SAVED


def test_a_missing_file_keeps_its_record(library):
    (path,) = saved(library)
    run = accept(library)["undo"]["run_id"]
    kept = rows(library)
    path.unlink()
    done = undo(library, run_id=run)
    assert done["status"] == "failed" and done["undone_count"] == 0
    assert done["refused"][0]["code"] == "unreadable"
    assert rows(library) == kept and undone(library) == 0


def test_a_folder_in_the_place_of_the_file_is_not_the_file(library):
    (path,) = saved(library)
    run = accept(library)["undo"]["run_id"]
    path.unlink()
    path.mkdir()
    done = undo(library, run_id=run)
    assert done["undone_count"] == 0 and done["refused"][0]["code"] == "unreadable"


def test_a_newer_result_or_decision_stays(library):
    (path,) = saved(library)
    first = accept(library)["undo"]["run_id"]
    # A check that finds the same file says nothing new: the Undo stays.
    assert engine(library).run()["counts"] == {"same": 1}
    assert library.invoke(PREVIEW, {"run_id": first})["count"] == 1
    replace(path, b"xusicTAG" + bytes(125))
    assert engine(library).run()["counts"] == {"different": 1}
    plan = library.invoke(PREVIEW, {"run_id": first})
    assert plan["count"] == 0 and plan["refused"][0]["code"] == "newer_result"
    # The finding is accepted too: only the later decision can be undone, then the first again.
    (finding,) = engine(library).results()["items"]
    second = engine(library).run(selected=[finding["accept"]], give_up=True)["undo"]["run_id"]
    assert library.invoke(PREVIEW, {"run_id": first})["refused"][0]["code"] == "newer_result"
    done = undo(library, run_id=second)
    assert done["undone_count"] == 1
    (item,) = engine(library).results()["items"]
    assert item["outcome"] == "different" and item["accept"] and item["undo"] is None


def test_a_save_the_library_has_not_scanned_waits_for_a_scan(library):
    path = song(library, "song.mp3")
    engine(library).run(remember=True)
    path.write_bytes(_SAVED)  # by another program: the Library has the earlier size and date
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10**9))
    engine(library).run()
    run = accept(library)["undo"]["run_id"]
    plan = library.invoke(PREVIEW, {"run_id": run})
    assert plan["count"] == 0 and plan["refused_reasons"] == {"not_scanned": 1}
    assert "Scan it" in plan["refused"][0]["message"]
    scan(library, path)
    assert library.invoke(PREVIEW, {"run_id": run})["count"] == 1
    assert undo(library, run_id=run)["undone_count"] == 1


def test_a_record_that_changes_during_the_undo_stays(library, monkeypatch):
    saved(library)
    run = accept(library)["undo"]["run_id"]
    original = comparison_undo._on_disk

    def check_meanwhile(row):
        answer = original(row)
        assert engine(library).run()["counts"] == {"same": 1}
        return answer

    monkeypatch.setattr(comparison_undo, "_on_disk", check_meanwhile)
    done = undo(library, run_id=run)
    assert done["undone_count"] == 0 and done["refused"][0]["code"] == "newer_result"
    assert rows(library)[0]["outcome"] == "same" and undone(library) == 0


def test_a_track_that_left_the_library_is_refused(library):
    saved(library)
    run = accept(library)["undo"]["run_id"]
    with library.session_factory.begin() as session:
        session.query(InventoryRecordModel).delete()
    plan = library.invoke(PREVIEW, {"run_id": run})
    assert plan["count"] == 0 and plan["refused"][0]["code"] == "gone"
    assert "no longer in the Library" in plan["refused"][0]["message"]


def test_a_decision_made_before_the_record_was_kept_says_it_has_no_undo(library):
    saved(library)
    accept(library)
    with library.session_factory.begin() as session:
        # What an earlier version left behind: the new record alone.
        session.execute(text("DROP TRIGGER file_comparison_decisions_delete_guard"))
        session.execute(text("DELETE FROM file_comparison_decisions"))
    (item,) = engine(library).results()["items"]
    assert item["undo"] == {"decision": None, "message": comparison_undo.NO_UNDO}
    assert engine(library).preview()["latest_decision"] is None
    for choice in ({}, {"run_id": "1" * 32}, {"decisions": [1]}):
        with pytest.raises(ValueError, match="No such decision"):
            library.invoke(PREVIEW, choice)


def test_the_newest_decision_is_offered_until_it_is_undone(library):
    saved(library, 3)
    check = engine(library)
    first, second, third = check.results()["items"]
    one = check.run(accept=first["accept"])["undo"]["run_id"]
    assert check.preview()["latest_decision"]["run_id"] == one
    two = accept(library)["undo"]["run_id"]
    latest = check.preview()["latest_decision"]
    assert latest["run_id"] == two and latest["count"] == 2
    plan = library.invoke(PREVIEW, {})
    assert plan["run_id"] == two and {i["path"] for i in plan["items"]} == {
        second["path"],
        third["path"],
    }
    undo(library)
    assert check.preview()["latest_decision"] is None


def test_the_earlier_record_and_the_new_one_are_kept_together_or_not_at_all(library, monkeypatch):
    saved(library, 2)
    before = rows(library)

    def broken(*_args):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(decisions, "record", broken)
    with pytest.raises(RuntimeError, match="synthetic"):
        accept(library)
    assert rows(library) == before
    monkeypatch.undo()
    run = accept(library)["undo"]["run_id"]
    accepted = rows(library)
    plan = library.invoke(PREVIEW, {"run_id": run})
    original = decisions.undo

    def broken_after(session, *args):
        original(session, *args)
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(decisions, "undo", broken_after)
    confirmed = {"run_id": run, "confirmation_id": plan["confirmation_id"]}
    with pytest.raises(RuntimeError, match="synthetic"):
        library.invoke(EXECUTE, confirmed)
    assert rows(library) == accepted and undone(library) == 0
    monkeypatch.undo()
    assert library.invoke(EXECUTE, confirmed)["undone_count"] == 2
    assert rows(library) == before


def test_one_undo_covers_a_decision_split_by_a_restart(library, monkeypatch):
    from beatneat.db import file_comparisons

    monkeypatch.setattr(file_comparisons, "PAGE", 2)
    saved(library, 5)
    before = rows(library)
    check = engine(library)
    token = check.preview(use_filter="everything")["use_present"]

    def crash(document):
        if document["done"] >= 2:
            raise RuntimeError("lost the flusher")

    with pytest.raises(RuntimeError):
        check.run(accept=token, controls=SimpleNamespace(run_id="1" * 32), save_checkpoint=crash)
    result = check.run(
        accept=token, controls=SimpleNamespace(run_id="2" * 32, resumed_from="1" * 32)
    )
    assert result["counts"] == {"accepted": 5} and result["undo"]["run_id"] == "1" * 32
    assert undo(library, run_id="1" * 32)["undone_count"] == 5
    assert rows(library) == before


def test_a_stopped_undo_continues_with_the_same_confirmation(library, monkeypatch):
    monkeypatch.setattr(decisions, "PAGE", 2)
    saved(library, 5)
    before = rows(library)
    run = accept(library)["undo"]["run_id"]
    library.operation_runs.serve()
    reached, release = Event(), Event()
    original = comparison_undo._on_disk
    seen: list[str] = []

    def hold(row):
        seen.append(row["path"])
        if len(seen) == 3:
            reached.set()
            release.wait(10)
        return original(row)

    monkeypatch.setattr(comparison_undo, "_on_disk", hold)
    plan = library.invoke(PREVIEW, {"run_id": run})
    confirmed = {"run_id": run, "confirmation_id": plan["confirmation_id"]}
    with pytest.raises(ValueError):
        library.submit_operation_run(EXECUTE, {**confirmed, "paths": ["song.mp3"]})
    name = library.submit_operation_run(EXECUTE, confirmed)["run_id"]
    assert reached.wait(10)
    library.pause_operation_run(name)
    release.set()
    library.operation_runs.wait(name, 10)
    paused = library.get_operation_run(name)
    assert paused["status"] == "paused" and paused["result"]["undone_count"] == 3
    assert paused["result"]["remaining_count"] == 2
    with pytest.raises(ValueError, match="original decision"):
        library.resume_operation_run(name, arguments={"run_id": "2" * 32})
    again = library.resume_operation_run(name)["run_id"]
    library.operation_runs.wait(again, 10)
    final = library.get_operation_run(again)
    assert final["status"] == "completed" and final["result"]["undone_count"] == 5
    assert rows(library) == before and len(seen) == 5


def test_the_undo_needs_the_writer(library, monkeypatch):
    saved(library)
    run = accept(library)["undo"]["run_id"]
    kept = rows(library)
    plan = library.invoke(PREVIEW, {"run_id": run})
    monkeypatch.setattr(library, "derived_writes_allowed", lambda: False)
    with pytest.raises(ValueError, match="writer"):
        library.invoke(EXECUTE, {"run_id": run, "confirmation_id": plan["confirmation_id"]})
    assert rows(library) == kept


def test_a_renamed_track_keeps_its_undo(library):
    from tests.unit.application.test_filename_rename import _seed_track

    from beatneat.application.filename_rename import FilenameRenameService

    source = _seed_track(library.session_factory, library.paths.data_dir / "Music")
    check = engine(library)
    check.run(remember=True)
    with source.open("ab") as stream:
        stream.write(bytes(128))
    scan(library, source)
    check.run()
    (item,) = check.results()["items"]
    run = check.run(accept=item["accept"])["undo"]["run_id"]
    rename = FilenameRenameService(library.session_factory)
    plan = rename.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=library.paths.data_dir / "backups",
    ).plan
    rename.execute(plan, confirmation_id=plan.plan_id)
    done = undo(library, run_id=run)
    assert done["undone_count"] == 1
    (after,) = check.results()["items"]
    assert after["outcome"] == item["outcome"] and after["path"] != str(source)


def test_a_song_named_twice_or_a_bad_choice_is_refused(library):
    saved(library)
    accept(library)
    for bad in (
        {"decisions": []},
        {"decisions": [1, 1]},
        {"decisions": [True]},
        {"decisions": ["1"]},
        {"decisions": [2**63]},
        {"decisions": list(range(1, 502))},
        {"decisions": [1], "run_id": "1" * 32},
        {"run_id": "Z" * 32},
        {"run_id": "1"},
        {"paths": ["song.mp3"]},
        {"decisions": [1, 999]},
    ):
        with pytest.raises(ValueError):
            library.invoke(PREVIEW, bad)


@pytest.mark.allow_loopback
def test_every_way_in_undoes_the_same_decision(tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    service.paths.data_dir.joinpath("Music").mkdir()
    caps = {item.name: item for item in _CAPABILITIES}
    assert caps[EXECUTE].mutates_database and not caps[EXECUTE].mutates_media
    assert not caps[PREVIEW].mutates_database
    try:
        saved(service)
        before = rows(service)
        run = accept(service)["undo"]["run_id"]
        api = "/v1/library/changed-files/undo/"
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            assert client.post(api + "preview", json={}).status_code in (401, 403)
            plan = client.post(api + "preview", headers=headers, json={"run_id": run}).json()
            assert plan == service.invoke(PREVIEW, {"run_id": run})
            assert _mcp_call(service, "library_changed_files_undo_preview", {}) == plan
            confirmed = {"run_id": run, "confirmation_id": plan["confirmation_id"]}
            for bad in ({"run_id": run}, {**confirmed, "decisions": ["1"]}, {**confirmed, "x": 1}):
                answer = client.post(api + "execute", headers=headers, json=bad)
                assert answer.status_code == 422
            wrong = {**confirmed, "confirmation_id": "0" * 64}
            assert client.post(api + "execute", headers=headers, json=wrong).status_code == 400
            done = client.post(api + "execute", headers=headers, json=confirmed).json()
        assert done["undone_count"] == 1 and rows(service) == before
        run = accept(service)["undo"]["run_id"]
        plan = service.invoke(PREVIEW, {"run_id": run})
        confirmed = {"run_id": run, "confirmation_id": plan["confirmation_id"]}
        done = _mcp_call(service, "library_changed_files_undo_execute", confirmed)
        assert done["undone_count"] == 1 and rows(service) == before
        accept(service)
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    def cli(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 0
        return json.loads(capsys.readouterr().out)

    plan = cli(PREVIEW, {})
    confirmed = {"run_id": plan["run_id"], "confirmation_id": plan["confirmation_id"]}
    assert cli(EXECUTE, confirmed)["undone_count"] == 1

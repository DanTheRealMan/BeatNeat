"""One confirmed Review choice can span many independently journalled writes."""

from __future__ import annotations

import multiprocessing
import os
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.automation.api import BulkApplyRequest
from beatneat.automation.service import AutomationService
from beatneat.db.bulk_write_runs import BulkWriteRuns


def choices(n):
    return [{"path": f"song-{i}.mp3", "candidate_id": str(i)} for i in range(n)]


def test_257_on_the_wire_and_albums_stay_together():
    rows = choices(257)
    assert BulkApplyRequest(selections=rows).selections == rows
    from beatneat.automation.review_runs import parts

    groups = list(parts(rows, {"0": "one", "256": "one"}))
    assert max(map(len, groups)) <= 256
    assert rows[0] in groups[0] and rows[-1] in groups[0]
    assert sum(map(len, groups)) == 257


def test_2000_cancel_and_undo(tmp_path, monkeypatch):
    from beatneat.automation import review_runs

    _, service = _seeded(tmp_path, "cancel", backup_strategy="full_file")
    rows = choices(2000)
    written = {}
    undone = []

    def preview(group, **kwargs):
        return {
            "confirmation_id": group[0]["candidate_id"].zfill(64),
            "confirmation_manifests": [
                {
                    "source": {
                        "path": row["path"],
                        "size_bytes": 10,
                        "modified_time_ns": 1,
                        "sha256_hex": "0" * 64,
                    },
                    "target_path": row["path"],
                    "manifest_id": row["candidate_id"],
                    "decision_id": row["candidate_id"],
                    "backup_path": str(tmp_path / "copies" / "part" / row["path"]),
                }
                for row in group
            ],
            "backup_retained": True,
        }

    def write(group, *, _run_operation, **kwargs):
        written[_run_operation] = len(group)
        return {"operation_id": _run_operation}

    def undo(operation_id, **kwargs):
        undone.append(operation_id)
        return {"status": "undone"}

    monkeypatch.setattr(service, "preview_bulk_review_apply", preview)
    monkeypatch.setattr(service, "execute_bulk_review_apply", write)
    monkeypatch.setattr(service, "undo_bulk_review_apply", undo)
    run = review_runs.ReviewRuns(service)
    plan = run.preview(rows)
    result = run.execute(
        rows, confirmation_id=plan["confirmation_id"], is_cancelled=lambda: len(written) == 4
    )
    assert result["cancelled"] and result["written"] == sum(written.values()) == 1024
    assert result["total"] == 2000
    run.undo(result["operation_id"])
    assert undone == list(reversed(written))


def library(tmp_path, monkeypatch, *, collision=False, strategy="full_file"):
    from beatneat.automation import review_runs

    monkeypatch.setattr(review_runs, "PART_SIZE", 2)
    seeded, service = _seeded(
        tmp_path,
        "parts",
        backup_strategy=strategy,
        path_update_mode="standardized" if collision else "keep_current",
        naming_template="Albums/{title}.mp3",
    )
    paths = [(seeded.source_path, seeded.candidate_id)]
    for i in range(4):
        title = "Same" if collision and i in (0, 2) else f"Tune {i}"
        paths.append(_second_track(service, seeded, f"song{i}.mp3", title))
    return seeded.app_paths, service, [{"path": str(p), "candidate_id": c} for p, c in paths]


def test_changed_song_named_and_other_parts_go_on(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch)
    changed = Path(rows[-1]["path"])
    changed.write_bytes(b"changed after approval")
    preview = service.preview_bulk_review_apply(rows)
    assert preview["refused"][0]["path"] == str(changed)
    assert preview["planned"] == 4
    args = {key: preview[key] for key in ("confirmation_id", "source_removal_confirmation_id")}
    with pytest.raises(ValueError):
        service.execute_bulk_review_apply(rows[::-1], **args)
    result = service.execute_bulk_review_apply(rows, **args)
    assert result["written"] == 4
    assert changed.read_bytes() == b"changed after approval"
    service.undo_bulk_review_apply(result["operation_id"])


def test_cross_part_collision_before_confirmation(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch, collision=True)
    with pytest.raises(ValueError, match=r"destination|same name|same file"):
        service.preview_bulk_review_apply(rows)


@pytest.mark.parametrize("stop_at", [1, 3])
@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_cancel_inside_part_one_activity_undo(tmp_path, monkeypatch, stop_at, strategy):
    from beatneat.application.activity_feed import read_activity

    _, service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    before = {Path(row["path"]): Path(row["path"]).read_bytes() for row in rows}
    preview = service.preview_bulk_review_apply(rows)
    writing = False
    stop = False

    def begin():
        nonlocal writing
        writing = True

    def report(done, total, path):
        nonlocal stop
        if writing and done == stop_at:
            stop = True

    result = service.execute_bulk_review_apply(
        rows,
        confirmation_id=preview["confirmation_id"],
        before_write=begin,
        is_cancelled=lambda: stop,
        progress=report,
    )
    assert result["written"] == stop_at and result["cancelled"]
    feed = read_activity(service.session_factory)
    entries = [entry for entry in feed.entries if entry.undo_operation_id == result["operation_id"]]
    assert len(entries) == 1 and entries[0].count == stop_at
    assert f"{stop_at} of 5 written" in entries[0].detail
    assert not [entry for entry in feed.entries if entry.batch_undo_operation_id]
    service.undo_bulk_review_apply(entries[0].undo_operation_id)
    assert {p: p.read_bytes() for p in before} == before
    after = read_activity(service.session_factory)
    assert not [e for e in after.entries if e.journal == "file" and e.change and e.change.is_undo]


def test_activity_names_the_playlists_that_the_undo_left_in_every_part(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch)
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "Albums/{title}.mp3"}
    )
    lists = [Path(row["path"]).with_suffix(".m3u8") for row in rows]
    for playlist, row in zip(lists, rows, strict=True):
        playlist.write_text(Path(row["path"]).name + "\n", encoding="utf-8")
    preview = service.preview_bulk_review_apply(rows)
    args = {key: preview[key] for key in ("confirmation_id", "source_removal_confirmation_id")}
    result = service.execute_bulk_review_apply(rows, **args)
    assert len(BulkWriteRuns(service.session_factory).chunks(result["operation_id"])) == 3
    for playlist in lists:
        playlist.write_text("Another track.mp3\n", encoding="utf-8")
    service.undo_bulk_review_apply(result["operation_id"])
    assert all(Path(row["path"]).is_file() for row in rows)

    named = [
        track["path"]
        for row in service.invoke("history.activity", {"limit": 50})["entries"]
        for track in service.invoke("history.activity.detail", {"key": row["key"]})["tracks"]
        if track["path"] in set(map(str, lists))
    ]
    assert sorted(named) == sorted(map(str, lists))


def test_startup_adopts_a_commit_before_the_parent_was_updated(tmp_path, monkeypatch):
    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.db.review_runs import ReviewRunStore

    _, service, rows = library(tmp_path, monkeypatch)
    plan = service.preview_bulk_review_apply(rows)

    def power_cut(*args):
        raise SystemExit(42)

    with monkeypatch.context() as cut:
        cut.setattr(ReviewRunStore, "finish_part", power_cut)
        with pytest.raises(SystemExit):
            service.execute_bulk_review_apply(rows, confirmation_id=plan["confirmation_id"])
    recover_media_transactions(service.session_factory)
    run = ReviewRunStore(service.session_factory).pending()
    assert run and len(BulkWriteRuns(service.session_factory).chunks(run)) == 1
    service.undo_bulk_review_apply(run)


def _kill_in_second_part(paths, rows, args):
    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
    from beatneat.automation import review_runs

    review_runs.PART_SIZE = 2
    original = BulkMetadataMutationExecutor._record
    parts = 0

    def record(self, op, event, *rest, **kw):
        nonlocal parts
        original(self, op, event, *rest, **kw)
        if event == "INTENT_RECORDED":
            parts += 1
        if parts == 2 and event == "MEMBER_COMMITTED":
            os._exit(47)

    BulkMetadataMutationExecutor._record = record
    AutomationService.open(paths).execute_bulk_review_apply(rows, **args)


@pytest.mark.parametrize("resume", [True, False])
@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_killed_worker_then_continue_or_undo(tmp_path, monkeypatch, resume, strategy):
    from beatneat.automation import review_runs

    paths, service, rows = library(tmp_path, monkeypatch, strategy=strategy)
    before = {Path(row["path"]): Path(row["path"]).read_bytes() for row in rows}
    preview = service.preview_bulk_review_apply(rows)
    args = {key: preview[key] for key in ("confirmation_id", "source_removal_confirmation_id")}
    child = multiprocessing.get_context("spawn").Process(
        target=_kill_in_second_part, args=(paths, rows, args)
    )
    child.start()
    child.join(55)
    if child.is_alive():
        child.kill()
        child.join()
    assert child.exitcode == 47
    from beatneat.application.transaction_recovery import recover_media_transactions

    restarted = AutomationService.open(paths)
    recover_media_transactions(restarted.session_factory)
    runs = review_runs.ReviewRuns(restarted)
    run = runs.pending()
    assert run
    if resume:
        assert runs.resume(run)["written"] == len(rows)
    assert BulkWriteRuns(restarted.session_factory).chunks(run)
    restarted.undo_bulk_review_apply(run)
    assert {p: p.read_bytes() for p in before} == before
    assert runs.pending() is None


def test_history_releases_each_part_and_restores_exact_tags(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch, strategy="database_history")
    service.update_settings({"recovery_max_file_count": 2})
    before = {Path(row["path"]): Path(row["path"]).read_bytes() for row in rows}
    preview = service.preview_bulk_review_apply(rows)
    assert preview["temporary_files"] == 2
    assert preview["temporary_bytes"] == 2 * len(next(iter(before.values())))
    assert preview["kept_files"] == 0
    result = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    assert result["written"] == 5
    root = Path(service._settings().backup_directory)
    assert not [p for p in root.rglob("*") if p.is_file()]
    assert all(p.read_bytes() != b for p, b in before.items())
    assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 5
    assert {p: p.read_bytes() for p in before} == before


def test_preview_reads_in_groups(tmp_path, monkeypatch):
    from collections import Counter

    from sqlalchemy import event

    _, service, rows = library(tmp_path, monkeypatch)
    monkeypatch.setattr("beatneat.automation.review_runs.PART_SIZE", 4)
    statements = Counter()

    def record(conn, cursor, statement, *args):
        if statement.startswith("SELECT"):
            statements["select"] += 1

    engine = service.session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", record)
    try:
        service.preview_bulk_review_apply(rows[:4], _part=True)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert sum(statements.values()) < 30


def _small_files(tmp_path, n):
    from shutil import copy2
    from uuid import uuid4

    from sqlalchemy import select

    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.models import (
        IdentificationCandidateModel,
        InventoryRecordModel,
        ReviewDecisionModel,
    )

    seed, service = _seeded(
        tmp_path, "scale", path_update_mode="keep_current", recovery_max_file_count=300
    )
    rows = []
    with service.session_factory.begin() as session:

        def values(model):
            item = session.scalar(select(model).limit(1))
            return {
                c.name: getattr(item, c.name)
                for c in model.__table__.columns
                if c.name not in {"sequence", "id"}
            }

        track = values(InventoryRecordModel)
        proposal = values(IdentificationCandidateModel)
        decision = values(ReviewDecisionModel)
        records = []
        proposals = []
        decisions = []
        for index in range(1, n + 1):
            file = seed.source_path.with_name(f"track{index}.mp3")
            copy2(seed.source_path, file)
            cid = str(uuid4())
            rid = 10000 + index
            records.append(
                {
                    **track,
                    "id": rid,
                    "path": str(file),
                    "normalized_path": normalize_path(file),
                    "filename": file.name,
                    "current_fingerprint_id": None,
                    "current_identification_run_id": None,
                    "modified_time_ns": file.stat().st_mtime_ns,
                }
            )
            proposals.append(
                {**proposal, "id": cid, "inventory_record_id": rid, "identification_run_id": None}
            )
            decisions.append(
                {
                    **decision,
                    "id": str(uuid4()),
                    "inventory_record_id": rid,
                    "candidate_id": cid,
                    "path": str(file),
                    "batch_id": str(uuid4()),
                }
            )
            rows.append({"path": str(file), "candidate_id": cid})
        for model, items in [
            (InventoryRecordModel, records),
            (IdentificationCandidateModel, proposals),
            (ReviewDecisionModel, decisions),
        ]:
            session.execute(model.__table__.insert(), items)
    return service, rows


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
@pytest.mark.parametrize("count", [257, 600, 2000])
def test_scale_preview(tmp_path, count, strategy):
    from time import perf_counter

    from sqlalchemy import event

    service, rows = _small_files(tmp_path, count)
    service.update_settings({"backup_strategy": strategy})
    steps = []
    queries = 0

    def record(*args):
        nonlocal queries
        queries += 1

    engine = service.session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", record)
    start = perf_counter()
    try:
        plan = service.preview_bulk_review_apply(
            rows, progress=lambda done, total, _: steps.append((done, total))
        )
    finally:
        event.remove(engine, "before_cursor_execute", record)
    print(f"{count}: {queries} statements, {perf_counter() - start:.2f} s")
    assert plan["planned"] == count
    assert steps[-1] == (count, count)
    assert plan["kept_files"] == (count if strategy == "full_file" else 0)
    assert plan["temporary_files"] == (0 if strategy == "full_file" else 256)
    assert queries < 150 * plan["parts"]
    assert bool(plan["raise_limits"]) == (count > 300 and strategy == "full_file")


def test_cover_counts_across_real_part_boundaries(tmp_path):
    from tests.unit.automation.test_v0865_saved_cover_server_writes import _IMAGE, _PICTURE

    from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
    from beatneat.application.saved_covers import keep_picture, save_approved_cover

    service, rows = _small_files(tmp_path, 600)
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _PICTURE)
    with service.session_factory.begin() as session:
        for row in (rows[0], rows[-1]):
            save_approved_cover(
                session,
                path=Path(row["path"]),
                candidate_id=row["candidate_id"],
                image=_IMAGE,
                payload=_PICTURE,
            )
    size = Path(rows[0]["path"]).stat().st_size
    for strategy in ("database_history", "full_file"):
        service.update_settings({"backup_strategy": strategy})
        for count, covers in ((200, 1), (300, 1), (600, 2)):
            plan = service.preview_bulk_review_apply(rows[:count])
            assert len(plan["saved_covers"]) == covers
            if count <= 256:
                assert plan["recovery_capacity"]["planned_file_count"] == count + covers
                assert plan["kept_sources"] == [rows[0]["path"]]
            else:
                kept = 2 * covers if strategy == "database_history" else count + covers
                assert plan["kept_files"] == kept and plan["kept_bytes"] == kept * size


def test_limit_rise_is_bound_to_this_run(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch)
    service.update_settings({"recovery_max_file_count": 3})
    root = Path(service._settings().backup_directory)
    root.mkdir(exist_ok=True, parents=True)
    old = root / "old.copy"
    old.write_bytes(b"old")
    plan = service.preview_bulk_review_apply(rows)
    assert plan["raise_limits"]["files"] == 6
    from beatneat.ui.review_run import prepared

    prompt = prepared(rows, plan).prompt
    assert "5 backups" in prompt.summary and "3 files" in prompt.summary
    assert "Raise" in prompt.button_label
    assert prompt.preview_choices and not prompt.preview_choices[0].on
    assert (
        service.execute_bulk_review_apply(rows, confirmation_id=plan["confirmation_id"])["written"]
        == 5
    )
    assert service._settings().recovery_max_file_count == 3 and old.read_bytes() == b"old"
    assert not service._recovery_capacity(
        root, planned_file_count=1, planned_bytes=1, reserve=False
    ).allowed


def test_switch_for_one_run(tmp_path, monkeypatch):
    _, service, rows = library(tmp_path, monkeypatch)
    service.update_settings({"recovery_max_file_count": 3})
    full = service.preview_bulk_review_apply(rows)
    plan = service.preview_bulk_review_apply(rows, use_history=True)
    assert not plan["raise_limits"]
    assert plan["confirmation_id"] != full["confirmation_id"]
    from beatneat.ui.review_run import prepared

    assert "for a short while" in prepared(rows, plan).prompt.summary
    before = {Path(r["path"]): Path(r["path"]).read_bytes() for r in rows}
    result = service.execute_bulk_review_apply(
        rows, confirmation_id=plan["confirmation_id"], use_history=True
    )
    assert service._settings().backup_strategy == "full_file"
    assert not [p for p in Path(service._settings().backup_directory).rglob("*") if p.is_file()]
    service.undo_bulk_review_apply(result["operation_id"])
    assert all(p.read_bytes() == b for p, b in before.items())


def test_disk_short_before_write(tmp_path, monkeypatch):
    from dataclasses import replace

    _, service, rows = library(tmp_path, monkeypatch)
    original = service._recovery_capacity
    size = Path(rows[0]["path"]).stat().st_size

    def capacity(*args, **kwargs):
        return replace(original(*args, **kwargs), disk_free_bytes=size * 2)

    monkeypatch.setattr(service, "_recovery_capacity", capacity)
    plan = service.preview_bulk_review_apply(rows)
    assert plan["songs_fit"] == 2
    with pytest.raises(ValueError, match="2 of 5"):
        service.execute_bulk_review_apply(rows, confirmation_id=plan["confirmation_id"])


def _covered_selection(tmp_path, monkeypatch, *, part_size=2):
    from tests.unit.automation.test_v0865_saved_cover_server_writes import (
        _approve_with_cover,
        seed_synthetic_uat,
    )

    monkeypatch.setattr("beatneat.automation.review_runs.PART_SIZE", part_size)
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-covers")
    service = AutomationService.open(seed.app_paths)
    service.update_settings(
        {
            "backup_directory": str(seed.backup_directory),
            "backup_strategy": "database_history",
            "path_update_mode": "keep_current",
        }
    )
    decision = _approve_with_cover(service, seed)
    rows = [{"path": str(seed.source_path), "candidate_id": seed.candidate_id}]
    for i in range(2):
        p, c = _second_track(service, seed, f"track{i}.mp3", f"Tune {i}")
        rows.append({"path": str(p), "candidate_id": c})
    return service, rows, decision, {Path(r["path"]): Path(r["path"]).read_bytes() for r in rows}


@pytest.mark.parametrize("part_size", [2, 256])
def test_history_restores_a_mixed_selection(tmp_path, monkeypatch, part_size):
    from tests.unit.automation.test_v0865_saved_cover_server_writes import _PICTURE, _cover

    from beatneat.application.activity_feed import read_activity
    from beatneat.ui.activity_wiring import tool_undo_spec
    from beatneat.ui.review_run import prepared

    service, rows, decision, before = _covered_selection(tmp_path, monkeypatch, part_size=part_size)
    song = next(iter(before))
    preview = service.preview_bulk_review_apply(rows)
    if part_size == 2:
        plan = prepared(rows, preview)
        assert plan.arguments["saved_cover_decisions"] == [decision]
        assert "2 backups" in plan.prompt.summary and song.name in plan.prompt.plain_text()
        assert preview["kept_bytes"] == 2 * len(before[song])
        assert "covers_left" not in preview["choice"]
        arguments = plan.arguments
    else:
        assert preview["kept_sources"] == [str(song)]
        arguments = dict(selections=rows, confirmation_id=preview["confirmation_id"])
    run = service.execute_bulk_review_apply(**arguments)["operation_id"]
    assert _cover(song) == _PICTURE.data
    copies = [p for p in Path(service._settings().backup_directory).rglob("*") if p.is_file()]
    assert len(copies) == 2 and before[song] in [p.read_bytes() for p in copies]
    entry = next(
        e for e in read_activity(service.session_factory).entries if e.undo_operation_id == run
    )
    if part_size == 2:
        assert "covers" in tool_undo_spec(entry).summary
    service.undo_bulk_review_apply(run)
    assert {p: p.read_bytes() for p in before} == before
    if part_size == 2:
        assert service.undo_bulk_review_apply(run)["undone_count"] == 0
        assert {p: p.read_bytes() for p in before} == before


def test_cover_copies_count_towards_the_limit_and_free_space(tmp_path, monkeypatch):
    from dataclasses import replace

    from beatneat.ui.review_run import prepared

    service, rows, _, before = _covered_selection(tmp_path, monkeypatch)
    service.update_settings({"recovery_max_file_count": 2})
    preview = service.preview_bulk_review_apply(rows)
    # The first song is an album of its own. Its two copies stay while the next two write.
    assert preview["raise_limits"]["files"] == 4
    assert "Raise" in prepared(rows, preview).prompt.button_label
    capacity = service._recovery_capacity
    with monkeypatch.context() as short:
        short.setattr(
            service,
            "_recovery_capacity",
            lambda *a, **kw: replace(
                capacity(*a, **kw), disk_free_bytes=2 * len(next(iter(before.values())))
            ),
        )
        limited = service.preview_bulk_review_apply(rows)
        assert limited["songs_fit"] == 1 and not limited["raise_limits"]
        with pytest.raises(ValueError, match="1 of 3"):
            service.execute_bulk_review_apply(rows, confirmation_id=limited["confirmation_id"])
    assert {p: p.read_bytes() for p in before} == before
    run = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    assert service._settings().recovery_max_file_count == 2
    from tests.unit.automation.test_v0865_saved_cover_server_writes import _PICTURE, _cover

    assert _cover(next(iter(before))) == _PICTURE.data
    service.undo_bulk_review_apply(run["operation_id"])
    assert {p: p.read_bytes() for p in before} == before


def test_previous_run_keeps_its_original_cover_choice(tmp_path, monkeypatch):
    from beatneat.application.activity_feed import read_activity
    from beatneat.automation.review_runs import ReviewRuns
    from beatneat.ui.activity_wiring import tool_undo_spec

    service, rows, _, before = _covered_selection(tmp_path, monkeypatch)
    runs = ReviewRuns(service)
    pages = []
    preview = runs.preview(rows, _pages=pages)
    # A pre-change header signed the extra field and explicitly wrote no covers.
    choice = dict(preview["choice"], covers_left=[next(iter(before)).name])
    options = dict(write=[], withdraw=[], unread="leave", plex=False)
    run = runs.store.start(choice, pages, options)
    assert runs.resume(run)["written"] == 3
    entry = next(
        e for e in read_activity(service.session_factory).entries if e.undo_operation_id == run
    )
    assert "stay out" not in tool_undo_spec(entry).plain_text()
    service.undo_bulk_review_apply(run)
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("single", [True, False])
def test_small_apply_checks_both_copies_before_writing(tmp_path, monkeypatch, single):
    service, rows, _, before = _covered_selection(tmp_path, monkeypatch, part_size=256)
    song = next(iter(before))
    service.update_settings({"recovery_max_file_count": 1 if single else len(rows)})
    if single:
        plan = service.preview_review_apply(song, rows[0]["candidate_id"])
    else:
        plan = service.preview_bulk_review_apply(rows)
    assert not plan["recovery_capacity"]["allowed"]
    with pytest.raises(ValueError):
        if single:
            service.execute_review_apply(
                song, rows[0]["candidate_id"], confirmation_id=plan["confirmation_id"]
            )
        else:
            service.execute_bulk_review_apply(rows, confirmation_id=plan["confirmation_id"])
    assert {p: p.read_bytes() for p in before} == before


def test_history_power_cut_after_tags_before_cover(tmp_path, monkeypatch):
    from tests.unit.automation.test_v0865_saved_cover_server_writes import _PICTURE, _cover

    from beatneat.application.transaction_recovery import recover_media_transactions
    from beatneat.automation.review_runs import ReviewRuns

    service, rows, _, before = _covered_selection(tmp_path, monkeypatch)
    preview = service.preview_bulk_review_apply(rows)

    def power_cut(*args, **kwargs):
        raise SystemExit(42)

    with monkeypatch.context() as cut:
        cut.setattr(service, "_write_saved_covers_after_apply", power_cut)
        with pytest.raises(SystemExit):
            service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    recover_media_transactions(service.session_factory)
    run = ReviewRuns(service).pending()
    assert run and service.embed_saved_covers()["embedded_count"] == 1
    assert _cover(next(iter(before))) == _PICTURE.data
    service.undo_bulk_review_apply(run)
    assert {p: p.read_bytes() for p in before} == before


@pytest.mark.parametrize("first_part", [1, 2])
def test_cancel_after_covered_part_refuses_a_later_picture(tmp_path, monkeypatch, first_part):
    from mutagen.id3 import APIC, ID3
    from tests.unit.automation.test_v0865_saved_cover_server_writes import _PICTURE, _cover

    service, rows, _, before = _covered_selection(tmp_path, monkeypatch)
    if first_part == 2:
        monkeypatch.setattr("beatneat.automation.review_runs.ReviewRuns._albums", lambda *a: {})
    song = next(iter(before))
    preview = service.preview_bulk_review_apply(rows)
    result = service.execute_bulk_review_apply(
        rows,
        confirmation_id=preview["confirmation_id"],
        is_cancelled=lambda: _cover(song) == _PICTURE.data,
    )
    assert result["cancelled"] and result["written"] == first_part
    tags = ID3(song)
    tags.setall("APIC", [APIC(mime="image/png", type=3, data=b"later picture")])
    tags.save(song)
    later = {p: p.read_bytes() for p in before}
    with pytest.raises(ValueError) as error:
        service.undo_bulk_review_apply(result["operation_id"])
    assert song.name in str(error.value)
    assert {p: p.read_bytes() for p in before} == later


def test_changed_history_never_overwrites_a_song(tmp_path, monkeypatch):
    import base64
    import zlib

    from sqlalchemy import update

    from beatneat.db.models import AppSettingModel

    _, service, rows = library(tmp_path, monkeypatch, strategy="database_history")
    preview = service.preview_bulk_review_apply(rows)
    result = service.execute_bulk_review_apply(rows, confirmation_id=preview["confirmation_id"])
    after = {Path(r["path"]): Path(r["path"]).read_bytes() for r in rows}
    with service.session_factory.begin() as session:
        session.execute(
            update(AppSettingModel)
            .where(AppSettingModel.key.like("review.tags.%"))
            .values(value=base64.b64encode(zlib.compress(b"bad")).decode())
        )
    root = Path(service._settings().backup_directory)
    before_attempt = set(root.rglob("*.tmp"))
    with pytest.raises((ValueError, OSError)):
        service.undo_bulk_review_apply(result["operation_id"])
    assert all(p.read_bytes() == b for p, b in after.items())
    assert set(root.rglob("*.tmp")) == before_attempt


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_cancel_while_reading_real_files(tmp_path, strategy):
    from time import perf_counter

    service, rows = _small_files(tmp_path, 257)
    from contextlib import closing

    with closing(service):
        service.update_settings({"backup_strategy": strategy})
        started = None

        def stop_after_ten(done, total, name):
            nonlocal started
            if done >= 10 and started is None:
                started = perf_counter()

        result = service.preview_bulk_review_apply(
            rows, progress=stop_after_ten, is_cancelled=lambda: started is not None
        )
        assert result["cancelled"]
        assert started is not None
        assert perf_counter() - started < 2
        assert not [p for p in Path(service._settings().backup_directory).rglob("*") if p.is_file()]


def test_identical_mp3s_share_only_their_identifier_read(tmp_path, monkeypatch):
    from contextlib import closing

    from beatneat.audio import release_identity

    service, rows = _small_files(tmp_path, 4)
    called = []
    original = release_identity._readable_tags

    def count(path):
        called.append(path)
        return original(path)

    with closing(service):
        monkeypatch.setattr(release_identity, "_readable_tags", count)
        plan = service.preview_bulk_review_apply(rows, _part=True)
        assert len(plan["confirmation_manifests"]) == 4
        assert len(called) == 1

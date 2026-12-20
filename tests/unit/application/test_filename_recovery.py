"""Stop the real Rename writer at a durable boundary and reopen the same synthetic library."""

from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track

from beatneat.application import filename_rename as rename
from beatneat.application.activity_feed import find_entry, read_activity, read_home_activity
from beatneat.application.filename_playlist_recovery import (
    guard_rename_paths,
    recover_interrupted_filename_playlists,
)
from beatneat.application.recovery_check import RecoveryCheckError, RecoveryCheckService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["both", "moved", "member", "projection"])
def test_stopped_rename_reopens_at_a_proven_spelling(tmp_path: Path, monkeypatch, undo, cut):
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    source = _seed_track(factory, tmp_path / "music")
    original = source.read_bytes()
    service = rename.FilenameRenameService(factory)
    plan = service.preview(
        (source,),
        naming_template="{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    target = plan.members[0].target_path
    if undo:
        parent = service.execute(plan, confirmation_id=plan.plan_id)
        source, target = target, source
    remove = rename._remove_verified_source
    append = FilenameRenameEventStore.append

    def interrupt_remove(*args, **kwargs):
        if cut == "both":
            raise SystemExit("power loss")
        remove(*args, **kwargs)
        if cut == "moved":
            raise SystemExit("power loss")

    def interrupt_event(store, **kwargs):
        if cut == "projection" and kwargs["event_type"] == "COMMITTED":
            raise SystemExit("power loss")
        event = append(store, **kwargs)
        if cut == "member" and event.event_type.startswith("MEMBER_"):
            raise SystemExit("power loss")
        return event

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_remove_verified_source", interrupt_remove)
        patch.setattr(FilenameRenameEventStore, "append", interrupt_event)
        with pytest.raises(SystemExit, match="power loss"):
            if undo:
                service.undo(parent.operation_id)
            else:
                service.execute(plan, confirmation_id=plan.plan_id)
    engine.dispose()
    engine = create_database(database)
    factory = create_session_factory(engine)
    store = FilenameRenameEventStore(factory)
    try:
        assert recover_interrupted_filename_playlists(factory) == 1
        head = store.list_recent(limit=1)[0]
        if cut == "both":
            assert head.event_type == "ROLLED_BACK"
            assert source.read_bytes() == original and not target.exists()
            held = Path(store.recovery_evidence(head.operation_id)[-2][0]["held"])
            assert held.is_relative_to(plan.backup_root) and held.read_bytes() == original
            (entry,) = (
                row
                for row in read_activity(factory).entries
                if head.operation_id in row.operation_ids
            )
            assert all(str(p) in entry.detail for p in (source, target, held))
            assert entry.undo_operation is None and find_entry(factory, entry.key) == entry
        else:
            assert head.event_type == "COMMITTED"
            assert target.read_bytes() == original and not source.exists()
            if not undo:
                rename.FilenameRenameService(factory).undo(head.operation_id)
                assert source.read_bytes() == original
        assert recover_interrupted_filename_playlists(factory) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("mode", ["partial", "drift", "restart", "offline", "scanned", "occupied"])
def test_group_is_checked_in_full_before_rollback(tmp_path, monkeypatch, mode, undo):
    from beatneat.application import filename_recovery, volume_reachability
    from beatneat.db.repositories import InventoryRepository

    root = tmp_path / "music"
    engine = create_database(tmp_path / "library.sqlite3")
    factory = create_session_factory(engine)
    service = rename.FilenameRenameService(factory)
    store = FilenameRenameEventStore(factory)
    first, second = paths = tuple(
        _seed_track(factory, root, name=f"incoming/{name}.mp3", title=name)
        for name in ("First", "Second")
    )
    first.with_suffix(".lrc").write_bytes(b"lyrics")
    second.with_suffix(".lrc").write_bytes(b"more lyrics")
    plan = service.preview(
        paths,
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    assert len(plan.companion_moves) == 2
    with factory() as session:
        original_ids = [InventoryRepository(session).get_by_path(p).id for p in paths]
    if undo:
        receipt = service.execute(plan, confirmation_id=plan.plan_id)
    pairs = [(m.source.path, m.target_path) for m in plan.moves]
    if undo:
        pairs = [(b, a) for a, b in pairs]
    original = {a: a.read_bytes() for a, _ in pairs}
    append = FilenameRenameEventStore.append

    def stop_after_member(store, **kwargs):
        event = append(store, **kwargs)
        if event.event_type.startswith("MEMBER_") and (mode != "scanned" or event.event_index == 3):
            raise SystemExit("interrupted")
        return event

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", stop_after_member)
        with pytest.raises(SystemExit):
            if undo:
                service.undo(receipt.operation_id)
            else:
                service.execute(plan, confirmation_id=plan.plan_id)
    (event,) = store.list_incomplete()
    if mode == "scanned":
        with factory.begin() as session:
            inventory = InventoryRepository(session)
            for source, target in pairs[:2]:
                info = target.stat()
                inventory.upsert_discovered_file(
                    path=target,
                    size_bytes=info.st_size,
                    modified_time_ns=info.st_mtime_ns,
                    status="ok",
                )
                inventory.mark_source_unavailable(path=source, reason="Previous scan")
    if mode in {"occupied", "drift"}:
        if mode == "occupied":
            next(a for a, b in pairs if b.exists()).write_bytes(b"other")
        else:
            next(a for a, b in pairs if a.exists()).write_bytes(b"other")
        before = {p: p.read_bytes() for pair in pairs for p in pair if p.exists()}
    if mode == "restart":
        step = filename_recovery._return_file

        def power_cut(*args):
            step(*args)
            raise SystemExit("second interruption")

        with monkeypatch.context() as patch:
            patch.setattr(filename_recovery, "_return_file", power_cut)
            with pytest.raises(SystemExit):
                recover_interrupted_filename_playlists(factory)
        evidence = store.recovery_evidence(event.operation_id)
        assert evidence[1] == evidence[0][:1]
    if mode == "offline":
        with monkeypatch.context() as patch:
            patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            recover_interrupted_filename_playlists(factory)
            assert store.list_incomplete() == (event,)
            (waiting,) = (
                e
                for e in read_home_activity(factory).entries
                if event.operation_id in e.operation_ids
            )
            assert "reconnect" in waiting.detail.lower() and "next start" in waiting.detail.lower()
        other = _seed_track(factory, root, name="incoming/Another.mp3", title="Another")
        fresh = service.preview(
            (other,),
            naming_template="{album}/{title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backups",
        ).plan
        service.execute(fresh, confirmation_id=fresh.plan_id)
        # Another song's write leaves it alone. A write to one of its own songs settles it.
        assert store.list_incomplete() == (event,)
        guard_rename_paths(factory, (pairs[0][0],))
        assert not store.list_incomplete()
        assert find_entry(factory, waiting.key) is None
    else:
        assert recover_interrupted_filename_playlists(factory) == 1
    head = store.load_transaction(event.operation_id)[-1]
    if mode in {"occupied", "drift"}:
        assert head.event_type == "RECOVERY_REQUIRED"
        assert {p: p.read_bytes() for pair in pairs for p in pair if p.exists()} == before
        checks = RecoveryCheckService(factory)
        (notice,) = checks._attention.inspect().items
        assert notice.operation_id == event.operation_id
        assert notice.category == "filename" and not notice.resolution_options
        assert all(str(p) in notice.affected_paths for pair in pairs for p in pair)
        assert "backup" in notice.detail.lower() and "differ" in notice.detail.lower()
        check = checks.check(event.operation_id)
        assert check.can_mark_resolved and not check.can_undo
        assert notice.detail in check.summary
        with pytest.raises(RecoveryCheckError):
            checks.mark_resolved(event.operation_id, "0" * 64)
        checks.mark_resolved(event.operation_id, check.facts_token)
        assert recover_interrupted_filename_playlists(factory) == 0
        report = checks._attention.inspect()
        assert not report.items and [m.operation_id for m in report.marked_resolved] == [
            event.operation_id
        ]
        assert checks.check(event.operation_id).can_undo
        checks.undo(event.operation_id)
        assert [i.operation_id for i in checks._attention.inspect().items] == [event.operation_id]
        assert {p: p.read_bytes() for pair in pairs for p in pair if p.exists()} == before
    elif mode == "scanned":
        assert head.event_type == "COMMITTED"
        with factory() as session:
            inventory = InventoryRepository(session)
            for index, (_, target) in enumerate(pairs[:2]):
                record = inventory.get_by_path(target)
                assert record.id == original_ids[index] and record.status == "ok"
    else:
        assert head.event_type == "ROLLED_BACK"
        for source, target in pairs:
            assert source.read_bytes() == original[source] and not target.exists()
    assert not store.list_incomplete()
    engine.dispose()


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["intent", "backup", "stage", "published", "pictures"])
def test_individual_file_and_picture_interruption(tmp_path, monkeypatch, undo, cut):
    root = tmp_path / "music"
    engine = create_database(tmp_path / "library.sqlite3")
    factory = create_session_factory(engine)
    service = rename.FilenameRenameService(factory)
    store = FilenameRenameEventStore(factory)
    first = _seed_track(factory, root, name="incoming/song.mp3")
    cover = first.with_name("Folder.jpg")
    cover.write_bytes(b"album picture")
    plan = service.preview(
        (first,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    ).plan
    assert len(plan.companion_moves) == 1
    if undo:
        receipt = service.execute(plan, confirmation_id=plan.plan_id)
    rows = [(m.source.path, m.target_path) for m in plan.moves]
    if undo:
        rows = [(b, a) for a, b in rows]
    expected = {a: a.read_bytes() for a, _ in rows}
    original_copy = rename._verified_copy
    original_append = FilenameRenameEventStore.append
    original_remove = rename._remove_verified_source

    def append(store, **kwargs):
        event = original_append(store, **kwargs)
        if cut == "intent" and event.event_type == "INTENT_RECORDED":
            raise SystemExit("intent")
        return event

    def copy(source, destination, identity, **proof):
        stage = "rename-stage" in destination.name
        if (cut == "backup" and (not stage or undo)) or (cut == "stage" and stage):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes()[:3])
            raise SystemExit("partial")
        original_copy(source, destination, identity, **proof)

    def remove(*args, **kwargs):
        original_remove(*args, **kwargs)
        if cut == "published" or (cut == "pictures" and args[0] == rows[-1][0]):
            raise SystemExit("removed")

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameEventStore, "append", append)
        patch.setattr(rename, "_verified_copy", copy)
        patch.setattr(rename, "_remove_verified_source", remove)
        with pytest.raises(SystemExit):
            if undo:
                service.undo(receipt.operation_id)
            else:
                service.execute(plan, confirmation_id=plan.plan_id)
    (event,) = store.list_incomplete()
    done = all(b.exists() and not a.exists() for a, b in rows)
    recover_interrupted_filename_playlists(factory)
    head = store.load_transaction(event.operation_id)[-1]
    assert head.event_type == ("COMMITTED" if done else "ROLLED_BACK")
    for a, b in rows:
        assert (b if done else a).read_bytes() == expected[a]
        assert not (a if done else b).exists()
    assert not list(root.rglob("*rename-stage*"))
    engine.dispose()


@pytest.mark.parametrize("undo", [False, True])
def test_case_change_recovers_the_real_staging_name(tmp_path, monkeypatch, undo):
    from beatneat.application import filename_recovery

    # Exercise the same case-insensitive branch on the Linux test runner.
    def key(path):
        return str(path.absolute()).casefold()

    monkeypatch.setattr(rename, "_path_key", key)
    monkeypatch.setattr(filename_recovery, "_path_key", key)
    root = tmp_path / "music"
    engine = create_database(tmp_path / "library.sqlite3")
    factory = create_session_factory(engine)
    service = rename.FilenameRenameService(factory)
    source = _seed_track(factory, root, name="song.mp3", title="SONG")
    data = source.read_bytes()
    target = root / "SONG.mp3"
    member = rename.FilenameRenameMember(rename.capture_source_identity(source), target, root)
    args = dict(
        naming_template="{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
        members=(member,),
    )
    plan = rename.FilenameRenamePlan(plan_id=rename._calculate_plan_id(**args), **args)
    if undo:
        parent = service.execute(plan, confirmation_id=plan.plan_id)
        source, target = target, source
    publish = rename._publish_without_replace

    def interrupt(old, new, **proof):
        publish(old, new, **proof)
        if "rename-stage" in new.name:
            raise SystemExit("stage only")

    with monkeypatch.context() as patch:
        patch.setattr(rename, "_publish_without_replace", interrupt)
        with pytest.raises(SystemExit, match="stage only"):
            if undo:
                service.undo(parent.operation_id)
            else:
                service.execute(plan, confirmation_id=plan.plan_id)
    assert not source.exists() and not target.exists()
    assert recover_interrupted_filename_playlists(factory) == 1
    assert FilenameRenameEventStore(factory).list_recent(limit=1)[0].event_type == "ROLLED_BACK"
    assert [p.name for p in root.iterdir()] == [source.name]
    assert source.read_bytes() == data
    engine.dispose()

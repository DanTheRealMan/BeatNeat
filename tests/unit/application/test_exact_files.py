"""A file saved during a transaction belongs to the person who saved it."""

import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0865_apply_safety import _apply, _move_manifest

from beatneat.application import metadata_mutation as mutation


def test_moved_apply_rechecks_the_object_after_releasing_the_read_handle(tmp_path, monkeypatch):
    store, plan, source = _move_manifest(tmp_path, "save-after-intent")
    original = source.read_bytes()
    incoming = source.with_suffix(".new")
    incoming.write_bytes(b"X" * len(original))
    stat = source.stat()
    os.utime(incoming, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    close, append = os.close, store.append
    armed = False

    def record(**kwargs):
        nonlocal armed
        event = append(**kwargs)
        if event.event_type == "SOURCE_REMOVAL_INTENT":
            armed = True
        return event

    def release(fd):
        nonlocal armed
        swap = armed and os.path.samestat(stat, os.fstat(fd))
        close(fd)
        if swap:
            armed = False
            incoming.replace(source)

    monkeypatch.setattr(store, "append", record)
    monkeypatch.setattr(os, "close", release)
    with pytest.raises(mutation.MetadataMutationError):
        _apply(store, plan)
    assert source.read_bytes() == b"X" * len(original)
    assert plan.backup_path.read_bytes() == original
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_moved_apply_preserves_source_if_published_copy_changes(tmp_path, monkeypatch):
    store, plan, source = _move_manifest(tmp_path, "save-at-target")
    original = source.read_bytes()
    append = store.append
    blocked = False

    def record(**kwargs):
        nonlocal blocked
        event = append(**kwargs)
        if event.event_type == "SOURCE_REMOVAL_INTENT":
            try:
                plan.target_path.write_bytes(b"other music")
            except PermissionError:
                blocked = True
        return event

    monkeypatch.setattr(store, "append", record)
    try:
        _apply(store, plan)
    except mutation.MetadataMutationError:
        assert source.read_bytes() == original
        assert plan.target_path.read_bytes() == b"other music"
    else:
        assert blocked and plan.target_path.read_bytes() != b"other music"


@pytest.mark.parametrize("undo", [False, True])
def test_rollback_never_retires_a_late_save(tmp_path, monkeypatch, undo):
    kept = tmp_path / "kept.mp3"
    remove = tmp_path / "remove.mp3"
    kept.write_bytes(b"the copy that should survive")
    remove.write_bytes(b"the transaction copy")
    before, after = mutation._identity(kept), mutation._identity(remove)
    identity = mutation._identity

    def swap(path):
        result = identity(path)
        if path == remove:
            path.write_bytes(b"other music")
        return result

    monkeypatch.setattr(mutation, "_identity", swap)
    if undo:
        settled = mutation._rollback_undo(
            source=remove,
            target=kept,
            safety=tmp_path / "backup",
            before=before,
            after=after,
            moved=True,
        )
    else:
        settled = mutation._rollback_apply(
            source=kept,
            target=remove,
            backup=tmp_path / "backup",
            before=before,
            after=after,
            moved=True,
            promoted=True,
            source_removed=False,
        )
    assert not settled
    assert remove.read_bytes() == b"other music"
    assert kept.read_bytes() == b"the copy that should survive"


def test_returning_a_moved_song_cannot_replace_a_late_arrival(tmp_path, monkeypatch):
    source, target, backup = (tmp_path / name for name in ("old.mp3", "new.mp3", "backup.mp3"))
    source.write_bytes(b"original")
    before = mutation._identity(source)
    source.rename(backup)
    target.write_bytes(b"written")
    copy = mutation._copy_or_leftover

    def arrive(*args):
        result = copy(*args)
        source.write_bytes(b"other song")
        return result

    monkeypatch.setattr(mutation, "_copy_or_leftover", arrive)
    assert not mutation._rollback_apply(
        source=source,
        target=target,
        backup=backup,
        before=before,
        after=mutation._identity(target),
        moved=True,
        promoted=True,
        source_removed=True,
    )
    assert source.read_bytes() == b"other song"
    assert target.read_bytes() == b"written"
    assert backup.read_bytes() == b"original"


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("change_stage", [False, True])
def test_in_place_rejects_same_size_and_time_save(tmp_path, undo, change_stage):
    source = tmp_path / "song.mp3"
    stage = tmp_path / "pending.mp3"
    source.write_bytes(b"before")
    stage.write_bytes(b"staged")
    before, after = mutation._identity(source), mutation._identity(stage)
    checked = mutation._optional_stat_key(source)
    path = stage if change_stage else source
    stamp = path.stat()
    path.write_bytes(b"newest")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(mutation.MetadataMutationError):
        if undo:
            mutation._replace_restored_path_with_retry(
                staged=stage,
                target=source,
                expected_current=before,
                expected_staged=after,
                checked=checked,
            )
        else:
            mutation._replace_current_path_with_retry(
                staged=stage, target=source, expected_source=before, expected_staged=after
            )
    assert source.read_bytes() == (b"before" if change_stage else b"newest")
    assert stage.read_bytes() == (b"newest" if change_stage else b"staged")


@pytest.mark.parametrize("undo", [False, True])
def test_in_place_rollback_rechecks_after_copy(tmp_path, monkeypatch, undo):
    source, backup = tmp_path / "song.mp3", tmp_path / "backup.mp3"
    source.write_bytes(b"original")
    before = mutation._identity(source)
    backup.write_bytes(b"original")
    source.write_bytes(b"written")
    after = mutation._identity(source)
    copy = mutation._copy_or_leftover

    def arrive(*args):
        result = copy(*args)
        source.write_bytes(b"someone else")
        return result

    monkeypatch.setattr(mutation, "_copy_or_leftover", arrive)
    args = dict(source=source, target=source, before=before, after=after, moved=False)
    if undo:
        assert not mutation._rollback_undo(**args, safety=backup)
    else:
        assert not mutation._rollback_apply(
            **args, backup=backup, promoted=True, source_removed=False
        )
    assert source.read_bytes() == b"someone else"


@pytest.mark.parametrize("change_stage", [False, True])
def test_artwork_swap_after_approval(tmp_path, change_stage):
    from beatneat.application import artwork_mutation as artwork

    source, stage = tmp_path / "song.mp3", tmp_path / "cover.mp3"
    source.write_bytes(b"before")
    stage.write_bytes(b"staged")
    before, after = artwork._identity(source), artwork._identity(stage)
    changed = stage if change_stage else source
    stat = changed.stat()
    changed.write_bytes(b"edited")
    os.utime(changed, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(artwork.ArtworkMutationError):
        artwork._replace_current_path_with_retry(
            staged=stage, source=source, expected_source=before, expected_staged=after
        )
    assert source.read_bytes() == (b"before" if change_stage else b"edited")
    assert stage.read_bytes() == (b"edited" if change_stage else b"staged")


def test_artwork_undo_rollback_does_not_overwrite_a_new_save(tmp_path, monkeypatch):
    from tests.unit.application import test_artwork_mutation as covers

    source = covers._source_mp3(tmp_path / "music" / "song.mp3")
    store = covers.ArtworkTransactionEventStore(
        covers.create_session_factory(covers.create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = covers._authorized_executor(
        tmp_path, source, store=store
    )
    receipt = executor.apply(
        source=source,
        artwork=covers.EmbeddedArtwork(covers._PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    covers._finalize_projection(store, receipt.operation_id)
    append = store.append

    def fail(**kwargs):
        if kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            source.write_bytes(b"a different song")
            raise ValueError("synthetic commit error")
        return append(**kwargs)

    monkeypatch.setattr(store, "append", fail)
    with pytest.raises(covers.ArtworkMutationError):
        executor.undo(receipt.operation_id)
    assert source.read_bytes() == b"a different song"
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_quarantine_keeps_verified_copy_and_late_save(tmp_path, monkeypatch):
    from beatneat.application import folder_art as art

    source = tmp_path / "cover.jpg"
    source.write_bytes(b"picture")
    info = source.stat()
    copy = art._copy_verified

    def save(*args):
        digest = copy(*args)
        source.write_bytes(b"changed")
        os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns))
        return digest

    monkeypatch.setattr(art, "_copy_verified", save)
    member = art.QuarantineMember(
        tmp_path,
        source,
        source.name,
        art.folder_art_kind(source.name),
        info.st_size,
        info.st_mtime_ns,
        0,
    )
    with pytest.raises(art.FolderArtError):
        art.FolderArtQuarantine().quarantine(
            member,
            recovery_directory=tmp_path / "copies",
            batch_id="batch",
            operation_id="one",
            index=1,
            managed_recovery=True,
        )
    assert source.read_bytes() == b"changed"
    assert next((tmp_path / "copies").rglob(source.name)).read_bytes() == b"picture"


@pytest.mark.parametrize("exists,replace", [(False, False), (False, True), (True, True)])
def test_export_does_not_overwrite_a_late_png(tmp_path, exists, replace):
    from beatneat.automation import generated_cover_operations as covers

    target = tmp_path / "picture.png"
    if exists:
        target.write_bytes(b"chosen picture")
    planned = covers._output_target(target, replace_existing=replace)
    target.write_bytes(b"another picture")
    with pytest.raises((OSError, ValueError)):
        covers._save(planned, b"generated")
    assert target.read_bytes() == b"another picture"


def test_recycle_refuses_a_substitution_during_journal_start(tmp_path, monkeypatch):
    from tests.unit.application.test_duplicate_recycle import _record_current_path

    from beatneat.application import duplicate_recycle as removal
    from beatneat.db.engine import create_database, create_session_factory

    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    path.write_bytes(b"before")
    _record_current_path(sessions, path)
    called = []

    class Journal:
        def start(self):
            path.rename(path.with_suffix(".saved"))
            path.write_bytes(b"edited")

    def recycle(name):
        called.append(name)
        Path(name).rename(tmp_path / "bin")

    monkeypatch.setattr(removal, "send2trash", recycle)
    service = removal.RecoverableFileRemovalService(
        sessions, local_destination="windows_recycle_bin"
    )
    with pytest.raises(removal.DuplicateRecycleError):
        service.remove(path=path, journal=Journal())
    assert not called and path.read_bytes() == b"edited"


def test_rename_recovery_leaves_the_file_that_arrived_after_verification(tmp_path, monkeypatch):
    from beatneat.application import filename_recovery as recovery

    source = tmp_path / "new.mp3"
    target = tmp_path / "old.mp3"
    source.write_bytes(b"approved")
    move = recovery._Move(
        0,
        target,
        source,
        tmp_path / "stage",
        tmp_path / "backup",
        mutation.capture_file_identity(source),
        False,
        tmp_path / "held",
    )
    verify = recovery._verified

    def save(path, expected):
        current = verify(path, expected)
        if path == source:
            source.write_bytes(b"new save")
        return current

    monkeypatch.setattr(recovery, "_verified", save)
    with pytest.raises((OSError, mutation.MetadataMutationError, recovery.FilenameRenameError)):
        recovery._return_file(move, "moved", "1" * 32, recovery.MoveFolders([tmp_path]))
    assert source.read_bytes() == b"new save"
    assert not target.exists()


def test_lossless_restore_refuses_a_changed_input_before_publication(tmp_path, monkeypatch):
    from beatneat.application import lossless_conversion as conversion

    target = tmp_path / "song.flac"
    recovery = tmp_path / "recovery.flac"
    recovery.write_bytes(b"archived")
    proof = mutation.capture_file_identity(recovery)
    copy = conversion._copy_verified

    def swap(source, stage):
        digest = copy(source, stage)
        stage.write_bytes(b"outsider")
        return digest

    monkeypatch.setattr(conversion, "_copy_verified", swap)
    with pytest.raises(
        (OSError, conversion.LosslessConversionError, mutation.MetadataMutationError)
    ):
        conversion._restore_from_recovery(
            recovery,
            target,
            expected_size=proof.size_bytes,
            expected_sha256=proof.sha256_hex,
            operation_id="a" * 32,
            aside=tmp_path / "aside",
        )
    assert not target.exists()
    assert recovery.read_bytes() == b"archived"
    assert any(file.read_bytes() == b"outsider" for file in tmp_path.iterdir() if file.is_file())


def test_companion_recycle_keeps_an_unrelated_file_out_of_the_bin(tmp_path, monkeypatch):
    from beatneat.application import companion_removal as companions

    source = tmp_path / "song.lrc"
    stage = tmp_path / "private" / source.name
    source.write_bytes(b"lyrics")
    removal = companions.CompanionRemoval(
        mutation.capture_file_identity(source), (tmp_path / "song.mp3",), False
    )

    def change(_removal):
        stage.write_bytes(b"edited")

    sent = []

    def recycle(path):
        sent.append(path)
        Path(path).rename(tmp_path / "bin")

    monkeypatch.setattr(companions, "_check_owners", change)
    monkeypatch.setattr(companions, "send2trash", recycle)
    with pytest.raises((OSError, companions.CompanionFileError, mutation.MetadataMutationError)):
        companions._recycle_verified_source(removal, source.stat(), stage)
    assert not sent
    assert stage.read_bytes() == b"edited"


@pytest.mark.parametrize("from_open_handle", [False, True])
def test_refused_artwork_copy_does_not_clean_up_another_file(tmp_path, from_open_handle):
    from beatneat.application import artwork_mutation as artwork
    from beatneat.application import exact_files

    source = tmp_path / "song.mp3"
    other = tmp_path / "prior.stage"
    source.write_bytes(b"original")
    other.write_bytes(b"not our stage")
    with source.open("rb") as stream, pytest.raises(artwork.ArtworkMutationError):
        if from_open_handle:
            artwork._copy_from_open_handle(source, exact_files.Opened(stream.fileno()), other)
        else:
            artwork._copy_from_stable_handle(source, other)
    assert other.read_bytes() == b"not our stage"


def test_recycle_reports_the_name_if_the_shell_took_a_different_file(tmp_path, monkeypatch):
    from tests.unit.application.test_duplicate_recycle import _record_current_path

    from beatneat.application import duplicate_recycle as removal
    from beatneat.db.engine import create_database, create_session_factory

    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    path.write_bytes(b"before")
    _record_current_path(sessions, path)

    def recycle(name):
        Path(name).rename(path.with_suffix(".saved"))
        path.write_bytes(b"edited")
        path.rename(tmp_path / "foreign in bin")

    monkeypatch.setattr(removal, "send2trash", recycle)
    service = removal.RecoverableFileRemovalService(
        sessions, local_destination="windows_recycle_bin"
    )
    with pytest.raises(removal.DuplicateRecycleError, match=r"song\.mp3.*Recycle Bin"):
        service.remove(path=path)
    assert path.with_suffix(".saved").read_bytes() == b"before"
    assert (tmp_path / "foreign in bin").read_bytes() == b"edited"


def test_case_change_refuses_a_late_save(tmp_path, monkeypatch):
    from beatneat.audio import wavpack_media

    source = tmp_path / "Song.mp3"
    source.write_bytes(b"approved")
    target = tmp_path / "song.mp3"
    expected = mutation.capture_file_identity(source)

    def save(*_args):
        source.write_bytes(b"new save")
        return None

    monkeypatch.setattr(wavpack_media, "wavpack_path_change_refusal", save)
    with pytest.raises(OSError):
        mutation._apply_case_only_rename(target, expected)
    assert os.listdir(tmp_path) == [source.name]
    assert source.read_bytes() == b"new save"


def test_encoder_move_cannot_publish_a_changed_file(tmp_path):
    from beatneat.application import lossless_conversion as conversion

    stage = tmp_path / "staged.flac"
    stage.write_bytes(b"approved")
    expected = mutation.capture_file_identity(stage)
    target = tmp_path / "song.flac"
    stage.write_bytes(b"new save")
    with pytest.raises(OSError):
        conversion._promote_without_replace(
            stage, target, (expected.size_bytes, expected.sha256_hex)
        )
    assert not target.exists()
    assert stage.read_bytes() == b"new save"


@pytest.mark.skipif(
    os.name != "nt", reason="Windows prevents a stage rename through the held handle."
)
def test_the_staged_link_cannot_be_swapped_before_publication(tmp_path, monkeypatch):
    store, plan, source = _move_manifest(tmp_path, "late-stage")
    link = os.link
    blocked = False

    def swap(stage, target):
        nonlocal blocked
        try:
            stage.rename(stage.with_suffix(".held"))
        except PermissionError:
            blocked = True
        else:
            stage.write_bytes(b"new arrival")
        link(stage, target)

    monkeypatch.setattr(os, "link", swap)
    _apply(store, plan)
    assert blocked
    assert not source.exists() and plan.target_path.read_bytes() != b"new arrival"


def test_a_late_change_to_the_managed_recovery_copy_keeps_the_song(tmp_path):
    from beatneat.application import duplicate_recycle as removal

    path = tmp_path / "song.mp3"
    path.write_bytes(b"approved")
    approved = path.stat()

    def substitute(backup, _digest):
        backup.write_bytes(b"new save")

    with pytest.raises((OSError, removal.DuplicateRecycleError)):
        removal._move_to_managed_recovery(
            source=path,
            recovery_directory=tmp_path / "recovery",
            expected_size=approved.st_size,
            expected_mtime_ns=approved.st_mtime_ns,
            approved_stat=approved,
            bind_intent=substitute,
            recovery_namespace="private",
        )
    assert path.read_bytes() == b"approved"


@pytest.mark.parametrize("case", ["denied", "saved again"])
def test_atomic_replacement_never_moves_the_old_file_aside(tmp_path, monkeypatch, case):
    from beatneat.application import exact_files

    source, staged = tmp_path / "song.mp3", tmp_path / "stage.mp3"
    source.write_bytes(b"before")
    staged.write_bytes(b"after")
    real = os.replace
    attempts = []

    def replace(incoming, target):
        attempts.append(target)
        assert target.read_bytes() == b"before"
        if case == "denied":
            raise PermissionError("cannot change file")
        real(incoming, target)
        other = tmp_path / "other"
        other.write_bytes(b"saved again")
        real(other, target)

    monkeypatch.setattr(os, "replace", replace)
    expected = PermissionError if case == "denied" else exact_files.Changed
    with pytest.raises(expected):
        exact_files.replace(
            staged, source, current=mutation._identity(source), incoming=mutation._identity(staged)
        )
    assert attempts == [source]
    assert source.read_bytes() == (b"before" if case == "denied" else b"saved again")
    assert staged.exists() == (case == "denied")
    assert not list(tmp_path.glob(".*.replacing"))


@pytest.mark.parametrize("undo", [False, True])
def test_moving_a_track_waits_for_a_brief_reader_of_the_stage(tmp_path, monkeypatch, undo):
    from tests.unit.application.test_v0865_apply_safety import _complete_projection

    from beatneat.application import filesystem_safety

    store, plan, source = _move_manifest(tmp_path, "brief-reader")
    if undo:
        receipt = _apply(store, plan)
        _complete_projection(store, receipt.operation_id)
    open_file = filesystem_safety.open_for_change
    attempts = []

    def scanner(path, **options):
        if options["delete"] and path not in (source, plan.target_path):
            attempts.append(path)
            if len(attempts) < 3:
                raise PermissionError("reader holds the stage")
        return open_file(path, **options)

    monkeypatch.setattr(filesystem_safety, "open_for_change", scanner)
    if undo:
        mutation.MetadataMutationExecutor(event_store=store).undo(receipt)
    else:
        _apply(store, plan)
    assert len(attempts) >= 3
    assert attempts[0] == attempts[1] == attempts[2]
    assert not attempts[0].exists()
    assert source.exists() == undo
    assert plan.target_path.exists() != undo


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_repeated_locked_folder_picture_leaves_no_extra_recovery_copies(tmp_path):
    from beatneat.application import folder_art as art

    source = tmp_path / "cover.jpg"
    source.write_bytes(b"picture")
    info = source.stat()
    member = art.QuarantineMember(
        tmp_path,
        source,
        source.name,
        art.folder_art_kind(source.name),
        info.st_size,
        info.st_mtime_ns,
        0,
    )
    copies = tmp_path / "copies"
    with source.open("rb"):
        for n in range(3):
            with pytest.raises(art.FolderArtError):
                art.FolderArtQuarantine().quarantine(
                    member,
                    recovery_directory=copies,
                    batch_id=f"batch{n}",
                    operation_id="one",
                    index=1,
                    managed_recovery=True,
                )
    assert source.read_bytes() == b"picture"
    assert not list(copies.rglob(source.name))


@pytest.mark.skipif(os.name != "nt", reason="Windows file creation time and download mark")
def test_a_download_mark_cannot_change_the_original_date_on_undo(tmp_path):
    from beatneat.application import exact_files

    source, staged = tmp_path / "song.mp3", tmp_path / "stage.mp3"
    source.write_bytes(b"current")
    Path(f"{source}:Zone.Identifier").write_bytes(b"[ZoneTransfer]\r\nZoneId=3")
    created = source.stat().st_birthtime_ns
    staged.write_bytes(b"original")
    os.utime(staged, (1_300_000_000, 1_300_000_000))
    restored = staged.stat().st_mtime_ns
    exact_files.replace(
        staged, source, current=mutation._identity(source), incoming=mutation._identity(staged)
    )
    assert source.stat().st_mtime_ns == restored
    assert source.stat().st_birthtime_ns == created


@pytest.mark.skipif(os.name != "nt", reason="Windows must close the files before replacing")
@pytest.mark.parametrize("change_stage", [False, True])
def test_the_last_name_check_stops_a_save_when_windows_handles_close(
    tmp_path, monkeypatch, change_stage
):
    from beatneat.application import exact_files

    source, staged = tmp_path / "song.mp3", tmp_path / "stage.mp3"
    source.write_bytes(b"current")
    staged.write_bytes(b"pending")
    path = staged if change_stage else source
    save = tmp_path / "save"
    save.write_bytes(b"another")
    close = exact_files.Held.close

    def swap(held):
        active = held.fd >= 0 and held.path == path
        close(held)
        if active:
            save.replace(path)

    monkeypatch.setattr(exact_files.Held, "close", swap)
    with pytest.raises(exact_files.Changed):
        exact_files.replace(
            staged, source, current=mutation._identity(source), incoming=mutation._identity(staged)
        )
    assert path.read_bytes() == b"another"
    assert (source if change_stage else staged).read_bytes() == (
        b"current" if change_stage else b"pending"
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows handle disposition")
def test_failed_write_can_clear_its_verified_stage_after_a_longer_read(tmp_path, monkeypatch):
    from beatneat.application import filesystem_safety

    stage = tmp_path / "song.stage.mp3"
    stage.write_bytes(b"verified copy")
    expected = mutation._identity(stage)
    remove = filesystem_safety.remove_verified_file_by_handle
    calls = 0

    def busy(path, verify):
        nonlocal calls
        calls += 1
        if calls <= 5:
            raise PermissionError("still reading")
        return remove(path, verify)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", busy)
    monkeypatch.setattr(mutation.time, "sleep", lambda _delay: None)
    assert mutation._discard_own_copy(stage, stage.stat(), expected)
    assert not stage.exists()

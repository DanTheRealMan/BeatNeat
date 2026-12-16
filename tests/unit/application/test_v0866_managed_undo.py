"""A relocated managed tree changes the bytes checked, never the stored receipt paths."""

import hashlib
from pathlib import Path

import pytest
from tests.unit.application import test_filename_rename as rename
from tests.unit.application import test_format_conversion_transactions as formats
from tests.unit.application import test_plex_nfo_planning as sidecars
from tests.unit.application import test_v0742_lossless_conversion_service as lossless
from tests.unit.application import test_v0864_playlist_catch_up as catch_up
from tests.unit.application.test_plex_nfo_planning import library as library
from tests.unit.application.test_v0866_managed_receipts import _read_from_active_root

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.companion_removal import restore_companion_backup
from beatneat.db.engine import create_database, create_session_factory


def _admit(former: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stand in for the reader's proof on a synthetic recovery directory only."""
    current = former.with_name("active")
    former.rename(current)
    former.write_bytes(b"protected")
    _read_from_active_root(former, current, monkeypatch)
    return current


def test_rename_undo_verifies_the_moved_backup_and_keeps_the_old_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "library"
    folder.mkdir()
    root = tmp_path / "former"
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        source = rename._seed_track(factory, folder, name="incoming/original.mp3")
        original = source.read_bytes()
        service = rename.FilenameRenameService(factory)
        plan = service.preview(
            (source,),
            naming_template="{title} - {artist}.mp3",
            include_disc_when_single=False,
            backup_root=root,
        ).plan
        receipt = service.execute(plan, confirmation_id=plan.plan_id)
        active = _admit(root, monkeypatch)
        copy = active / receipt.backup_paths[0].relative_to(root)
        copy.write_bytes(b"bad")
        with pytest.raises(rename.FilenameRenameError, match="backup changed"):
            service.require_undo_layout(receipt)
        copy.write_bytes(original)
        assert service.committed_receipt(receipt.operation_id) == receipt
        assert service.undo(receipt.operation_id).backup_paths == receipt.backup_paths
        assert source.read_bytes() == original and root.read_bytes() == b"protected"
    finally:
        engine.dispose()


def test_format_undo_checks_capacity_and_writes_safety_copy_at_the_active_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codec = formats.FakeCodec()
    _, root, item, service = formats._setup(tmp_path, "Track.wav", codec)
    event = service.execute(
        item,
        options=formats._OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda *_: None,
    )
    active = _admit(root, monkeypatch)
    seen = []
    undone = service.undo(event.entry_id, check_capacity=lambda path, *_: seen.append(path))
    assert seen == [active]
    assert undone.state == "UNDONE" and event.started["recovery_root"] == str(root)
    assert item.source.read_bytes() == codec.original and root.read_bytes() == b"protected"


def test_lossless_undo_uses_the_proven_location_for_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = lossless.Harness(tmp_path)
    try:
        source = harness.media / "Song.wav"
        lossless.write_wav(source)
        original = source.read_bytes()
        operation = lossless._convert(harness.service(), source)["items"][0]["operation_id"]
        old = harness.recovery
        harness.recovery = _admit(old, monkeypatch)
        restored = harness.service().undo(operation)
        assert restored["original_restored"] and source.read_bytes() == original
        assert Path(restored["flac_recovery_path"]).is_relative_to(harness.recovery)
        assert old.read_bytes() == b"protected"
    finally:
        harness.engine.dispose()


def test_companion_restore_checks_the_original_name_then_the_active_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "former"
    operation = "a" * 32
    backup = root / "companion-recovery" / operation / "original"
    backup.parent.mkdir(parents=True)
    data = b"timed words"
    backup.write_bytes(data)
    active = _admit(root, monkeypatch)
    target = tmp_path / "song.lrc"

    def restore(copy: Path) -> None:
        restore_companion_backup(
            target=target,
            backup=copy,
            backup_root=root,
            operation_id=operation,
            restore_id="b" * 32,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        )

    with pytest.raises(CompanionFileError, match="path"):
        restore(active / backup.relative_to(root))
    assert not target.exists()
    restore(backup)
    assert target.read_bytes() == data and root.read_bytes() == b"protected"


def test_catch_up_uses_the_saved_receipt_location_after_the_setting_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = catch_up._World(tmp_path)
    late, operation, before = catch_up._caught_up(world)
    old = world.recovery
    active = _admit(old, monkeypatch)
    settings = world.settings.model_copy(update={"backup_directory": str(tmp_path / "other")})
    undone = catch_up.undo_catch_up(world.factory, settings, operation)
    assert undone.restored == (late,) and late.read_bytes() == before
    assert old.read_bytes() == b"protected"
    assert (active / "playlist-catch-up" / operation / catch_up.RECEIPT_NAME).is_file()


@pytest.mark.parametrize("picture", [False, True])
def test_sidecar_undo_preserves_the_plan_and_uses_the_admitted_backup(
    library: sidecars.Library, monkeypatch: pytest.MonkeyPatch, picture: bool
) -> None:
    if picture:
        original, before = sidecars._folder_image(library)
        original.target.write_bytes(before)
        plan, data = sidecars._folder_image(library, "red")
        service = sidecars.ArtistFolderImageTransactions(library.factory)
        preview = service.preview(plan, replace_existing=True)
        service.execute(plan, preview.operation_id, data=data)
    else:
        before = b"old bytes"
        (library.album / "album.nfo").write_bytes(before)
        plan = sidecars.plan_plex_nfo(
            library.factory, library.track, library.root, library.recovery, "album"
        )
        service = sidecars.PlexNfoTransactions(library.factory)
        preview = service.preview(plan, replace_existing=True)
        service.execute(plan, preview.operation_id)
    _admit(library.recovery, monkeypatch)
    assert service.committed_plan(preview.operation_id).backup_root == library.recovery
    assert service.undo(preview.operation_id).phase == "UNDONE"
    assert plan.target.read_bytes() == before and library.recovery.read_bytes() == b"protected"

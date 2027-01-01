from __future__ import annotations

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK, TXXX

from beatneat.application import filename_rename
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePreview,
    FilenameRenameService,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import ScanRoot


def _seed_track(
    session_factory: object,
    root: Path,
    name: str = "original.mp3",
    *,
    title: str = "Song Title",
    artist: str = "Track Artist",
    payload: bytes = b"",
) -> Path:
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=["Album Artist"]))
    tags.add(TALB(encoding=3, text=["Album Name"]))
    tags.add(TRCK(encoding=3, text=["3/10"]))
    tags.save(source, v2_version=3)
    if payload:
        with source.open("ab") as stream:
            stream.write(payload)
    stat = source.stat()
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        RootRepository(session).upsert_root(ScanRoot(path=root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="ok",
        )
        inventory.mark_inspected(
            path=source,
            status="ok",
            error_message=None,
            title=title,
            artist=artist,
            album="Album Name",
            album_artist="Album Artist",
            track_number=3,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=1978,
            date="1978",
            genre="Rock",
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=192000,
            sample_rate=44100,
            channels=2,
        )
        inventory.mark_fingerprint_ready(
            source, fingerprint="synthetic-fingerprint", duration_seconds=180.0
        )
    return source


def test_filename_rename_preserves_mp3_bytes_inventory_evidence_and_supports_undo(
    tmp_path: Path,
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    backup_root = tmp_path / "backups"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root, name="incoming/original.mp3")
    original = source.read_bytes()
    service = FilenameRenameService(session_factory)

    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=backup_root,
    )

    assert preview.plan.plan_id
    assert preview.plan.members[0].target_path == (
        root / "incoming" / "Song Title - Track Artist.mp3"
    )
    assert preview.unchanged_count == 0

    receipt = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    target = preview.plan.members[0].target_path
    assert not source.exists()
    assert target.read_bytes() == original
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(target)
    assert record is not None
    assert record.fingerprint == "synthetic-fingerprint"
    assert record.fingerprint_state.value == "ready"
    assert FilenameRenameEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "COMMITTED"
    )

    service.undo(receipt.operation_id)

    assert source.read_bytes() == original
    assert not target.exists()
    with session_factory() as session:
        restored = InventoryRepository(session).get_by_path(source)
    assert restored is not None and restored.fingerprint == "synthetic-fingerprint"


def test_filename_rename_preview_skips_an_occupied_destination(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    (root / "Song Title - Track Artist.mp3").write_bytes(b"occupied")

    preview = FilenameRenameService(session_factory).preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )

    assert preview.plan.members == ()
    assert preview.unchanged_count == 0
    assert len(preview.skipped) == 1
    assert preview.skipped[0].source_path == source
    assert "already exists" in preview.skipped[0].reason


def test_filename_rename_journals_matched_companions_and_undo_restores_them(
    tmp_path: Path,
) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    lyrics = source.with_suffix(".lrc")
    image = source.with_suffix(".jpg")
    unrelated = root / "unrelated.jpg"
    lyrics.write_bytes(b"[00:01.12]Synthetic lyrics")
    image.write_bytes(b"synthetic image")
    unrelated.write_bytes(b"leave this image")

    service = FilenameRenameService(session_factory)
    preview = service.preview(
        (source,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    member = preview.plan.members[0]
    assert {item.source.path: item.target_path for item in member.companions} == {
        lyrics: member.target_path.with_suffix(".lrc"),
        image: member.target_path.with_suffix(".jpg"),
    }

    receipt = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert unrelated.read_bytes() == b"leave this image"
    assert not lyrics.exists() and not image.exists()
    for item, backup in zip(member.companions, receipt.companion_backup_paths, strict=True):
        assert item.target_path.read_bytes() == backup.read_bytes()
    intent = FilenameRenameEventStore(session_factory).load_transaction(receipt.operation_id)[0]
    assert intent.event_type == "INTENT_RECORDED"
    assert intent.payload["companion_backup_paths"] == [
        str(path) for path in receipt.companion_backup_paths
    ]

    FilenameRenameService(session_factory).undo(receipt.operation_id)
    assert source.exists() and not member.target_path.exists()
    assert lyrics.read_bytes() == b"[00:01.12]Synthetic lyrics"
    assert image.read_bytes() == b"synthetic image"
    assert all(not item.target_path.exists() for item in member.companions)


def test_filename_rename_refuses_a_companion_destination_occupied_since_preview(
    tmp_path: Path,
) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"[00:03.08]Synthetic lyrics")
    service = FilenameRenameService(session_factory)

    def preview_current() -> FilenameRenamePreview:
        return service.preview(
            (source,),
            naming_template="{artist} - {title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backups",
        )

    preview = preview_current()
    target = preview.plan.members[0].target_path
    target.with_suffix(".lrc").write_bytes(b"already here")

    with pytest.raises(FilenameRenameError, match="destination appeared"):
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert source.exists() and sidecar.read_bytes() == b"[00:03.08]Synthetic lyrics"
    assert not target.exists() and target.with_suffix(".lrc").read_bytes() == b"already here"

    refreshed = preview_current()
    assert refreshed.plan.members == ()
    assert "companion destination" in refreshed.skipped[0].reason


def test_companion_was_replaced_during_publication_preserves_the_new_name_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    old_bytes = source.read_bytes()
    sidecar = source.with_suffix(".lrc")
    sidecar.write_bytes(b"[00:02.12]Synthetic lyrics")
    service = FilenameRenameService(session_factory)
    preview = service.preview(
        (source,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    target = preview.plan.members[0].target_path
    sidecar_target = target.with_suffix(".lrc")
    original_publish = filename_rename._publish_without_replace

    def late_companion(stage: Path, destination: Path, **proof) -> None:
        if destination == sidecar_target:
            destination.write_bytes(b"arrived during publication")
        original_publish(stage, destination, **proof)

    monkeypatch.setattr(filename_rename, "_publish_without_replace", late_companion)
    with pytest.raises(FilenameRenameError) as exc:
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)

    assert exc.value.code == "filename_rename_rolled_back"
    assert source.read_bytes() == old_bytes and not target.exists()
    assert sidecar.read_bytes() == b"[00:02.12]Synthetic lyrics"
    assert sidecar_target.read_bytes() == b"arrived during publication"
    assert FilenameRenameEventStore(session_factory).list_recent(limit=1)[0].event_type == (
        "ROLLED_BACK"
    )


def test_replacing_a_companion_when_its_handle_closes_keeps_the_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    sidecar = source.with_suffix(".lrc")
    original = b"[00:02.12]Synthetic lyrics"
    sidecar.write_bytes(original)
    later_file = root / "later-file"
    later_file.write_bytes(b"Foreign replacement")
    service = FilenameRenameService(session_factory)
    preview = service.preview(
        (source,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    open_handle = filename_rename._open_stable_source_handle
    close_handle = os.close
    watched: set[int] = set()
    replaced = False

    def open_watched(path: Path) -> int:
        descriptor = open_handle(path)
        if path == sidecar:
            watched.add(descriptor)
        return descriptor

    def close_and_replace(descriptor: int) -> None:
        nonlocal replaced
        close_handle(descriptor)
        if descriptor in watched:
            watched.remove(descriptor)
            later_file.replace(sidecar)
            replaced = True

    monkeypatch.setattr(filename_rename, "_open_stable_source_handle", open_watched)
    monkeypatch.setattr(filename_rename.os, "close", close_and_replace)
    with pytest.raises(FilenameRenameError) as exc:
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)

    assert replaced
    assert sidecar.read_bytes() == b"Foreign replacement"
    assert source.is_file()
    assert exc.value.code == "filename_rename_recovery_required"
    terminal = FilenameRenameEventStore(session_factory).list_recent(limit=1)[0]
    assert terminal.event_type == "RECOVERY_REQUIRED"
    assert Path(terminal.payload["companion_backup_paths"][0]).read_bytes() == original


@pytest.mark.parametrize("appearance", ["after_preview", "after_audio_move"])
def test_folder_move_refuses_an_album_image_added_after_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appearance: str
) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root, name="incoming/original.mp3")
    original = source.read_bytes()
    service = FilenameRenameService(session_factory)
    preview = service.preview(
        (source,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    assert preview.plan.companion_moves == ()
    image = source.with_name("Folder.jpg")
    if appearance == "after_preview":
        image.write_bytes(b"late album image")
    else:
        move = FilenameRenameService._move_member

        def add_image_while_moving(
            member: filename_rename.RenameMove, *, operation_id: str
        ) -> None:
            move(member, operation_id=operation_id)
            if member.source.path == source:
                image.write_bytes(b"late album image")

        monkeypatch.setattr(
            FilenameRenameService, "_move_member", staticmethod(add_image_while_moving)
        )
    with pytest.raises(FilenameRenameError, match="images changed"):
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert source.read_bytes() == original
    assert image.read_bytes() == b"late album image"
    assert not preview.plan.members[0].target_path.exists()


def test_folder_art_moves_only_when_the_whole_folder_has_one_destination(tmp_path: Path) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    first = _seed_track(session_factory, root, name="incoming/one.mp3", title="First Song")
    second = _seed_track(session_factory, root, name="incoming/two.mp3", title="Second Song")
    cover = first.parent / "Folder.jpg"
    cover.write_bytes(b"synthetic original cover")
    back = first.parent / "back.png"
    back.write_bytes(b"synthetic back cover")
    service = FilenameRenameService(session_factory)

    def preview_paths(paths: tuple[Path, ...]) -> FilenameRenamePreview:
        return service.preview(
            paths,
            naming_template="{album}/{title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backups",
        )

    incomplete = preview_paths((first,))
    assert len(incomplete.plan.companion_moves) == 2
    assert all(move.copy for move in incomplete.plan.companion_moves)
    target_folder = root / "Album Name"
    partial = service.execute(incomplete.plan, confirmation_id=incomplete.plan.plan_id)
    assert second.is_file()
    assert cover.read_bytes() == (target_folder / cover.name).read_bytes()
    assert back.read_bytes() == (target_folder / back.name).read_bytes()
    undo = service.undo(partial.operation_id)
    assert first.is_file() and cover.is_file() and back.is_file()
    assert not (target_folder / cover.name).exists()
    assert not (target_folder / back.name).exists()
    recovered = tmp_path / "backups" / "shared-album-image-copies" / undo.operation_id
    assert {path.read_bytes() for path in recovered.iterdir()} == {
        b"synthetic original cover",
        b"synthetic back cover",
    }

    preview = preview_paths((first, second))
    assert {item.source.path: item.target_path for item in preview.plan.companion_moves} == {
        cover: target_folder / "Folder.jpg",
        back: target_folder / "back.png",
    }

    receipt = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert first.parent.is_dir() and tuple(first.parent.iterdir()) == ()
    assert (target_folder / cover.name).read_bytes() == b"synthetic original cover"
    assert (target_folder / back.name).read_bytes() == b"synthetic back cover"
    FilenameRenameService(session_factory).undo(receipt.operation_id)
    assert cover.read_bytes() == b"synthetic original cover"
    assert back.read_bytes() == b"synthetic back cover"


def test_new_audio_in_folder_invalidates_the_shared_image_move(tmp_path: Path) -> None:
    root = tmp_path / "library"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root, name="incoming/one.mp3")
    cover = source.parent / "Folder.jpg"
    cover.write_bytes(b"synthetic cover")
    service = FilenameRenameService(session_factory)
    preview = service.preview(
        (source,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    (source.parent / "unsurveyed.opus").write_bytes(b"untouched audio")
    with pytest.raises(FilenameRenameError, match=r"folder.*changed"):
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert source.is_file() and cover.read_bytes() == b"synthetic cover"


@pytest.mark.parametrize("other_intake", [False, True])
def test_new_intake_location_refuses_a_reviewed_shared_image_move(
    tmp_path: Path, other_intake: bool
) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    intake = root / "incoming"
    source = _seed_track(factory, root, name=f"{intake.name}/new/one.mp3")
    # No Intake folder (none is held back) or another one at the preview.
    if other_intake:
        with factory.begin() as session:
            UserSettingsRepository(session).save(UserSettings(intake_folders=[str(root / "other")]))
    original = source.read_bytes()
    cover = source.with_name("Folder.jpg")
    cover.write_bytes(b"synthetic cover")
    rename = FilenameRenameService(factory)

    def preview() -> FilenameRenamePreview:
        return rename.preview(
            (source,),
            naming_template="{album}/{title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backups",
        )

    reviewed = preview().plan
    (image,) = reviewed.companion_moves
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(intake_folders=[str(intake)]))
    with pytest.raises(FilenameRenameError, match="intake folder"):
        rename.execute(reviewed, confirmation_id=reviewed.plan_id)
    assert source.read_bytes() == original
    assert cover.read_bytes() == b"synthetic cover"
    assert not image.target_path.exists()
    assert not preview().plan.companion_moves


@pytest.mark.parametrize(
    ("policy", "same_audio", "number"),
    [
        ("number", True, True),
        ("ask", True, True),
        ("compare", True, False),
        ("compare", False, True),
        ("skip", False, False),
        ("attention_only", False, False),
        ("report_duplicates", False, False),
    ],
)
def test_taken_name_is_decided_in_preview_and_never_again_at_publication(
    tmp_path: Path, policy: str, same_audio: bool, number: bool
) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(factory, root, payload=b"\xff\xfb\x90\x64" * 100)
    original = source.read_bytes()
    taken = root / "Song Title - Track Artist.mp3"
    taken.write_bytes(original if same_audio else original + b"different")
    second = taken.with_stem(taken.stem + " (2)")
    second.write_bytes(b"reserved")
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(tranche_filename_collisions=policy))
    service = FilenameRenameService(factory)
    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    assert source.read_bytes() == original
    if not number:
        assert not preview.plan.members and preview.skipped[0].target_path == taken
        return
    [member] = preview.plan.members
    third = taken.with_stem(taken.stem + " (3)")
    assert member.target_path == third
    assert preview.numbered_names == ((source, taken, third),)
    if policy == "ask":
        third.write_bytes(b"late arrival")
        with pytest.raises(FilenameRenameError):
            service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert third.read_bytes() == b"late arrival"
        assert not taken.with_stem(taken.stem + " (4)").exists()
    else:
        receipt = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert third.read_bytes() == original
        service.undo(receipt.operation_id)
        assert not third.exists()
    assert source.read_bytes() == original and second.read_bytes() == b"reserved"
    assert taken.read_bytes() == (original if same_audio else original + b"different")


@pytest.mark.parametrize(
    "case", ["already_numbered", "changed_since_scan", "changed_after_preview"]
)
def test_numbering_never_advances_a_number_or_reuses_stale_tags(tmp_path: Path, case: str) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(
        factory, root, "Song Title (2).mp3" if case == "already_numbered" else "Track.mp3"
    )
    taken = root / "Song Title.mp3"
    taken.write_bytes(b"reserved")
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(tranche_filename_collisions="number"))
    if case == "changed_since_scan":
        source.write_bytes(b"edited elsewhere")
    service = FilenameRenameService(factory)
    preview = service.preview(
        (source,),
        naming_template="{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    if case == "changed_after_preview":
        before = source.stat()
        source.write_bytes(b"x" * before.st_size)
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        with pytest.raises(FilenameRenameError):
            service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert source.read_bytes() == b"x" * before.st_size
    else:
        assert not preview.plan.members
    assert taken.read_bytes() == b"reserved" and source.is_file()
    assert not (root / "Song Title (3).mp3").exists()


def test_two_selected_songs_reserve_separate_names_before_preview(tmp_path: Path) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    sources = tuple(_seed_track(factory, root, key) for key in ("one.mp3", "two.mp3"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(tranche_filename_collisions="number"))
    preview = FilenameRenameService(factory).preview(
        sources,
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    assert {member.target_path.name for member in preview.plan.members} == {
        "Song Title - Track Artist.mp3",
        "Song Title - Track Artist (2).mp3",
    }


def test_number_also_fits_the_saved_filename_limit(tmp_path: Path) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(factory, root, title="A" * 28)
    (root / ("A" * 28 + ".mp3")).write_bytes(b"original")
    with factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(tranche_filename_collisions="number", filename_max_characters=32)
        )
    preview = FilenameRenameService(factory).preview(
        (source,),
        naming_template="{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    [member] = preview.plan.members
    assert member.target_path.name == "A" * 24 + " (2).mp3"


def test_filename_rename_accepts_the_available_configured_plex_root(tmp_path: Path) -> None:
    root = tmp_path / "plex-library"
    root.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = _seed_track(session_factory, root)
    with session_factory.begin() as session:
        RootRepository(session).delete_root(root)
        UserSettingsRepository(session).save(
            UserSettings(plex_enabled=True, plex_windows_root=str(root))
        )

    preview = FilenameRenameService(session_factory).preview(
        (source,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )

    assert preview.plan.members[0].source.path == source
    assert preview.plan.members[0].target_path == root / "Track Artist - Song Title.mp3"


def test_filename_rename_preview_keeps_safe_changes_when_other_rows_need_no_change_or_collide(
    tmp_path: Path,
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    already_matched = _seed_track(
        session_factory,
        root,
        name="incoming/Song Title - Track Artist.mp3",
    )
    collision_one = _seed_track(session_factory, root, name="incoming/collision-one.mp3")
    collision_two = _seed_track(session_factory, root, name="incoming/collision-two.mp3")
    safe = _seed_track(
        session_factory,
        root,
        name="incoming/needs-rename.mp3",
        title="Independent Song",
        artist="Independent Artist",
    )

    preview = FilenameRenameService(session_factory).preview(
        (already_matched, collision_one, collision_two, safe),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )

    assert preview.requested_count == 4
    assert preview.unchanged_count == 1
    assert len(preview.skipped) == 2
    assert {item.source_path for item in preview.skipped} == {collision_one, collision_two}
    assert all("same destination" in item.reason for item in preview.skipped)
    assert len(preview.plan.members) == 1
    assert preview.plan.members[0].source.path == safe
    assert preview.plan.members[0].target_path == (
        root / "incoming" / "Independent Song - Independent Artist.mp3"
    )


@pytest.mark.parametrize(
    "case",
    [
        "disabled",
        "different",
        "same_release",
        "different_release",
        "collision",
        "late_collision",
        "changed_copy",
    ],
)
def test_partial_album_rename_checks_identity_and_occupied_image_paths(
    tmp_path: Path, case: str
) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    moving = _seed_track(factory, root, name="incoming/one.mp3")
    remaining = _seed_track(factory, root, name="incoming/two.mp3")
    source_image = moving.with_name("disc1.png")
    source_image.write_bytes(b"synthetic disc art")
    destination = root / "Album Name"
    destination.mkdir()
    target_image = destination / source_image.name
    alias = destination / "Disc1.jpg"
    rename = FilenameRenameService(factory)

    def preview_move() -> FilenameRenamePreview:
        return rename.preview(
            (moving,),
            naming_template="{album}/{title}.mp3",
            include_disc_when_single=False,
            backup_root=tmp_path / "backups",
        )

    (eligible_copy,) = preview_move().plan.companion_moves
    assert eligible_copy.copy
    if case == "disabled":
        with factory.begin() as session:
            UserSettingsRepository(session).save(UserSettings(copy_shared_album_images=False))
    if case in {"different", "same_release", "different_release"}:
        existing = _seed_track(factory, root, name="Album Name/existing.mp3")
        paths = (moving, remaining, existing)
        for index, source in enumerate(paths):
            tags = ID3(source)
            if source == existing and case != "different_release":
                tags.setall("TALB", [TALB(encoding=3, text=["Distinct Album Credit"])])
            if case != "different":
                release_id = (
                    "00000000-0000-0000-0000-000000000002"
                    if index == 2 and case == "different_release"
                    else "00000000-0000-0000-0000-000000000001"
                )
                tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release_id]))
            tags.save(source)
        if case != "same_release":
            alias.write_bytes(b"art belonging to another album")
    if case == "collision":
        alias.write_bytes(b"unidentified existing art")

    preview = preview_move()
    if case == "collision":
        assert not preview.plan.members
        assert "already exists" in preview.skipped[0].reason
        assert alias.read_bytes() == b"unidentified existing art"
        return
    should_copy = case in {"same_release", "late_collision", "changed_copy"}
    assert bool(preview.plan.companion_moves) == should_copy
    if case == "late_collision":
        alias.write_bytes(b"late image")
        with pytest.raises(FilenameRenameError, match="already exists"):
            rename.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert moving.is_file() and not target_image.exists()
        assert alias.read_bytes() == b"late image"
    else:
        receipt = rename.execute(preview.plan, confirmation_id=preview.plan.plan_id)
        assert target_image.exists() == should_copy
        if case == "changed_copy":
            target_image.write_bytes(b"foreign image")
            with pytest.raises(FilenameRenameError, match="changed"):
                rename.undo(receipt.operation_id)
            assert target_image.read_bytes() == b"foreign image"
        if case in {"different", "different_release"}:
            assert alias.read_bytes() == b"art belonging to another album"
    assert remaining.is_file()
    assert source_image.read_bytes() == b"synthetic disc art"


def test_rollback_refuses_a_same_bytes_replacement_of_a_published_album_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    moving = _seed_track(factory, root, name="incoming/one.mp3")
    _seed_track(factory, root, name="incoming/two.mp3")
    source_image = moving.with_name("Folder.jpg")
    source_image.write_bytes(b"synthetic art")
    rename = FilenameRenameService(factory)
    preview = rename.preview(
        (moving,),
        naming_template="{album}/{title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    (copy,) = preview.plan.companion_moves
    publish = filename_rename._publish_album_copy

    def replace_copy(move, backup_root, operation_id):
        published = publish(move, backup_root, operation_id)
        foreign = move.target_path.with_name("replacement.jpg")
        foreign.write_bytes(source_image.read_bytes())
        foreign.replace(move.target_path)
        move.target_path.with_name("cover.png").write_bytes(b"late competing cover")
        return published

    monkeypatch.setattr(filename_rename, "_publish_album_copy", replace_copy)
    with pytest.raises(FilenameRenameError) as exc:
        rename.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert exc.value.code == "filename_rename_recovery_required"
    assert copy.target_path.read_bytes() == source_image.read_bytes() == b"synthetic art"
    assert moving.is_file()
    assert FilenameRenameEventStore(factory).list_recent(limit=1)[0].event_type == (
        "RECOVERY_REQUIRED"
    )

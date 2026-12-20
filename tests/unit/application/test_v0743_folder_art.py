"""v0.7.43: folder-level album art is audited read-only, quarantined recoverably, restored exactly.

Synthetic folders mirror ``M:\\Music\\Main Library\\Club Style``: one folder, many albums, a
``Folder.jpg`` of one album and Windows Media Player ``AlbumArt_{GUID}_*.jpg`` files (hidden and
system). No production file is read or written.
"""

from __future__ import annotations

import ctypes
import os
import random
from io import BytesIO
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2
from PIL import Image

from beatneat.application.folder_art import (
    FolderArtAuditService,
    FolderArtError,
    FolderArtJournal,
    FolderArtQuarantine,
    QuarantineMember,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository

GUID = "{1FF4D809-D3D1-4814-84EE-1E90AFEFAE94}"


def cover_image(seed: int, *, size: int = 64) -> bytes:
    rng = random.Random(seed)
    small = Image.new("RGB", (9, 8))
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(72)])
    buffer = BytesIO()
    small.resize((size, size), Image.Resampling.NEAREST).save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def write_track(
    path: Path,
    *,
    album: str | None,
    artist: str = "Dirty Vegas",
    album_artist: str | None = None,
    cover: bytes | None = None,
    title: str = "Days Go By",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    if album_artist:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if album:
        tags.add(TALB(encoding=3, text=[album]))
    if cover is not None:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Front", data=cover))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + path.name.encode() * 64)
    return path


def set_attributes(path: Path, attributes: int) -> None:
    if os.name != "nt":
        return
    kernel32 = vars(ctypes)["WinDLL"]("kernel32", use_last_error=True)
    assert kernel32.SetFileAttributesW(str(path), attributes)


def attributes_of(path: Path) -> int:
    return int(getattr(path.stat(), "st_file_attributes", 0) or 0)


def club_style(root: Path) -> Path:
    folder = root / "Main Library" / "Club Style"
    write_track(folder / "Dirty Vegas - Days Go By.mp3", album="Rock 2003")
    write_track(
        folder / "William Orbit - Barber's Adagio.mp3",
        album="Barber's Adagio For Strings",
        artist="William Orbit",
        cover=cover_image(2),
    )
    write_track(folder / "Darude - Sandstorm.mp3", album="Classic Trance Nation", artist="Darude")
    (folder / "Folder.jpg").write_bytes(cover_image(1))
    (folder / "AlbumArtSmall.jpg").write_bytes(cover_image(1, size=32))
    (folder / f"AlbumArt_{GUID}_Large.jpg").write_bytes(cover_image(1, size=96))
    set_attributes(folder / f"AlbumArt_{GUID}_Large.jpg", 0x2 | 0x4 | 0x20)
    (folder / "notes.txt").write_text("not art", encoding="utf-8")
    return folder


def single_album(root: Path) -> Path:
    folder = root / "Main Library" / "Darude - Before the Storm"
    for number in range(3):
        write_track(
            folder / f"0{number + 1} Track.mp3",
            album="Before the Storm" + (" (Disc 2)" if number == 2 else ""),
            artist="Darude",
            title=f"Track {number}",
        )
    (folder / "Folder.jpg").write_bytes(cover_image(3))
    return folder


def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def inventory(factory: SessionFactory, path: Path, *, album: str | None, cover: bool) -> None:
    identity = path.stat()
    with factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="T",
            artist="A",
            album=album,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=int(cover),
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()


def test_audit_classifies_mixed_and_single_album_folders(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    mixed = club_style(library)
    single = single_album(library)
    (library / "Empty").mkdir()
    factory = session_factory(tmp_path)

    audit = FolderArtAuditService(factory, intake_folders=()).audit_roots([library])

    by_folder = {folder.folder: folder for folder in audit.folders}
    assert set(by_folder) == {mixed, single}
    club = by_folder[mixed]
    assert club.classification == "mixed_album"
    assert club.eligible_for_quarantine
    assert [art.name for art in club.art_files] == [
        f"AlbumArt_{GUID}_Large.jpg",
        "AlbumArtSmall.jpg",
        "Folder.jpg",
    ]
    assert {art.kind for art in club.art_files} == {"wmp_album_art", "plex_poster"}
    assert club.album_count == 3 and club.audio_track_count == 3
    assert club.albums_without_embedded_cover == 2
    assert club.tag_fallback_track_count == 3  # nothing in inventory: the files' own tags
    if os.name == "nt":
        hidden = next(art for art in club.art_files if art.name.startswith("AlbumArt_"))
        assert hidden.hidden and hidden.system
    assert by_folder[single].classification == "single_album"
    assert not by_folder[single].eligible_for_quarantine
    assert by_folder[single].skip_reason == "single_album_folder"
    assert audit.folders_scanned >= 5 and not audit.truncated


def test_audit_prefers_current_inventory_and_falls_back_for_stale_rows(tmp_path: Path) -> None:
    folder = club_style(tmp_path / "Music")
    factory = session_factory(tmp_path)
    tracks = sorted(folder.glob("*.mp3"))
    # The inventory says every track is one album: inventory wins for current rows ...
    for track in tracks:
        inventory(factory, track, album="One Album", cover=True)
    first = FolderArtAuditService(factory, intake_folders=()).analyze_folder(folder)
    assert first is not None
    assert first.inventoried_track_count == 3
    assert first.classification == "single_album"
    # ... and a row whose file changed since inventory is read from the file instead.
    with tracks[0].open("ab") as stream:
        stream.write(b"changed")
    second = FolderArtAuditService(factory, intake_folders=()).analyze_folder(folder)
    assert second is not None
    assert second.inventoried_track_count == 2 and second.tag_fallback_track_count == 1
    assert second.classification == "mixed_album"


def test_the_manual_lane_and_excluded_roots_are_never_eligible(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    manual = club_style(library / "Unfiled")
    other = club_style(library / "Shared Archive")
    factory = session_factory(tmp_path)

    audit = FolderArtAuditService(factory, intake_folders=[library / "Unfiled"]).audit_roots(
        [library], excluded_roots=[library / "Shared Archive"]
    )

    by_folder = {folder.folder: folder for folder in audit.folders}
    assert by_folder[manual].classification == "mixed_album"
    assert by_folder[manual].manual_lane and by_folder[manual].skip_reason == "manual_lane"
    assert by_folder[other].manual_lane and not by_folder[other].eligible_for_quarantine


def test_unreadable_audit_roots_are_reported_not_raised(tmp_path: Path) -> None:
    audit = FolderArtAuditService(session_factory(tmp_path), intake_folders=()).audit_folders(
        [tmp_path / "missing"]
    )
    assert audit.folders == ()
    assert [folder for folder, _message in audit.errors] == [tmp_path / "missing"]


def _members(folder: Path, factory: SessionFactory) -> list[QuarantineMember]:
    analysis = FolderArtAuditService(factory, intake_folders=()).analyze_folder(folder)
    assert analysis is not None
    return [QuarantineMember.from_art(folder, art) for art in analysis.art_files]


def test_quarantine_refuses_a_link_in_the_source_folder_path(tmp_path: Path) -> None:
    intake = tmp_path / "Incoming"
    folder = club_style(intake)
    alias = tmp_path / "Alias"
    try:
        alias.symlink_to(folder, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Directory links are unavailable: {exc}")
    member = next(
        item for item in _members(alias, session_factory(tmp_path)) if item.name == "Folder.jpg"
    )
    before = (folder / member.name).read_bytes()
    recycled: list[Path] = []

    def recycle(path: str) -> None:
        recycled.append(Path(path))
        Path(path).unlink()

    quarantine = FolderArtQuarantine(network_path=lambda _path: False, recycle=recycle)
    with pytest.raises(FolderArtError, match="without links"):
        quarantine.quarantine(
            member,
            recovery_directory=None,
            batch_id="b" * 32,
            operation_id="c" * 32,
            index=0,
            expected_destination="windows_recycle_bin",
        )
    assert (folder / member.name).read_bytes() == before
    assert not recycled


def test_network_quarantine_keeps_verified_copies_and_restore_brings_back_attributes(
    tmp_path: Path,
) -> None:
    folder = club_style(tmp_path / "Music")
    factory = session_factory(tmp_path)
    members = _members(folder, factory)
    originals = {member.name: member.path.read_bytes() for member in members}
    hidden_before = attributes_of(folder / f"AlbumArt_{GUID}_Large.jpg")
    quarantine = FolderArtQuarantine(network_path=lambda _path: True, fingerprint=lambda _d: "0")
    recovery = tmp_path / "Recovery"

    receipts = [
        quarantine.quarantine(
            member,
            recovery_directory=recovery,
            batch_id="b" * 32,
            operation_id="c" * 32,
            index=index,
        )
        for index, member in enumerate(members)
    ]

    assert not any(member.path.exists() for member in members)
    assert sorted(path.name for path in folder.iterdir()) == [
        "Darude - Sandstorm.mp3",
        "Dirty Vegas - Days Go By.mp3",
        "William Orbit - Barber's Adagio.mp3",
        "notes.txt",
    ]
    for receipt in receipts:
        copy = Path(str(receipt["recovery_path"]))
        assert receipt["destination"] == "managed_recovery"
        assert copy.read_bytes() == originals[str(receipt["name"])]
        assert len(str(receipt["sha256"])) == 64

    for receipt in receipts:
        FolderArtQuarantine.restore(receipt)
    assert {member.name: member.path.read_bytes() for member in members} == originals
    if os.name == "nt":
        assert attributes_of(folder / f"AlbumArt_{GUID}_Large.jpg") & 0x6 == hidden_before & 0x6
    assert not (recovery / "folder-art-recovery" / ("b" * 32)).exists()


def test_two_folders_with_the_same_image_name_never_collide_in_recovery(tmp_path: Path) -> None:
    first = club_style(tmp_path / "Music" / "A")
    second = club_style(tmp_path / "Music" / "B")
    factory = session_factory(tmp_path)
    quarantine = FolderArtQuarantine(network_path=lambda _path: True)
    recovery = tmp_path / "Recovery"
    receipts = [
        quarantine.quarantine(
            next(m for m in _members(folder, factory) if m.name == "Folder.jpg"),
            recovery_directory=recovery,
            batch_id="b" * 32,
            operation_id=operation,
            index=0,
        )
        for folder, operation in ((first, "1" * 32), (second, "2" * 32))
    ]
    paths = {str(receipt["recovery_path"]) for receipt in receipts}
    assert len(paths) == 2
    assert all(Path(path).name == "Folder.jpg" for path in paths)


def test_restore_refuses_an_occupied_name_and_keeps_the_recovery_copy(tmp_path: Path) -> None:
    folder = club_style(tmp_path / "Music")
    factory = session_factory(tmp_path)
    member = next(m for m in _members(folder, factory) if m.name == "Folder.jpg")
    receipt = FolderArtQuarantine(network_path=lambda _path: True).quarantine(
        member,
        recovery_directory=tmp_path / "Recovery",
        batch_id="b" * 32,
        operation_id="c" * 32,
        index=0,
    )
    (folder / "Folder.jpg").write_bytes(b"Windows Media Player wrote a new one")

    with pytest.raises(FolderArtError, match="already holds the original name"):
        FolderArtQuarantine.restore(receipt)
    assert Path(str(receipt["recovery_path"])).is_file()
    assert (folder / "Folder.jpg").read_bytes() == b"Windows Media Player wrote a new one"


def test_restore_refuses_a_recovery_copy_that_changed(tmp_path: Path) -> None:
    folder = club_style(tmp_path / "Music")
    member = next(m for m in _members(folder, session_factory(tmp_path)) if m.name == "Folder.jpg")
    receipt = FolderArtQuarantine(network_path=lambda _path: True).quarantine(
        member,
        recovery_directory=tmp_path / "Recovery",
        batch_id="b" * 32,
        operation_id="c" * 32,
        index=0,
    )
    Path(str(receipt["recovery_path"])).write_bytes(b"tampered")
    with pytest.raises(FolderArtError, match="no longer matches"):
        FolderArtQuarantine.restore(receipt)
    assert not (folder / "Folder.jpg").exists()


def test_quarantine_refuses_changed_images_audio_and_missing_backup_folder(
    tmp_path: Path,
) -> None:
    folder = club_style(tmp_path / "Music")
    factory = session_factory(tmp_path)
    member = next(m for m in _members(folder, factory) if m.name == "Folder.jpg")
    quarantine = FolderArtQuarantine(network_path=lambda _path: True)

    with pytest.raises(FolderArtError, match="backup folder"):
        quarantine.quarantine(
            member, recovery_directory=None, batch_id="b" * 32, operation_id="c" * 32, index=0
        )
    audio = QuarantineMember(
        folder=folder,
        path=folder / "Darude - Sandstorm.mp3",
        name="Darude - Sandstorm.mp3",
        kind="plex_poster",
        size_bytes=1,
        modified_time_ns=1,
        file_attributes=0,
    )
    with pytest.raises(FolderArtError, match="Only a folder-art image"):
        quarantine.quarantine(
            audio, recovery_directory=tmp_path, batch_id="b" * 32, operation_id="c" * 32, index=0
        )
    (folder / "Folder.jpg").write_bytes(cover_image(9))
    with pytest.raises(FolderArtError, match="changed after the preview"):
        quarantine.quarantine(
            member,
            recovery_directory=tmp_path / "Recovery",
            batch_id="b" * 32,
            operation_id="c" * 32,
            index=0,
        )
    assert (folder / "Folder.jpg").exists()
    assert (folder / "Darude - Sandstorm.mp3").exists()


def test_read_only_network_images_are_removed_and_restored_read_only(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows file attributes")
    folder = club_style(tmp_path / "Music")
    set_attributes(folder / "Folder.jpg", 0x1 | 0x2)
    member = next(m for m in _members(folder, session_factory(tmp_path)) if m.name == "Folder.jpg")
    receipt = FolderArtQuarantine(network_path=lambda _path: True).quarantine(
        member,
        recovery_directory=tmp_path / "Recovery",
        batch_id="b" * 32,
        operation_id="c" * 32,
        index=0,
    )
    assert not (folder / "Folder.jpg").exists()
    FolderArtQuarantine.restore(receipt)
    restored = attributes_of(folder / "Folder.jpg")
    assert restored & 0x1 and restored & 0x2
    set_attributes(folder / "Folder.jpg", 0x80)


def test_local_images_go_to_the_recycle_bin_and_cannot_be_restored_in_app(
    tmp_path: Path,
) -> None:
    folder = club_style(tmp_path / "Music")
    member = next(m for m in _members(folder, session_factory(tmp_path)) if m.name == "Folder.jpg")
    recycled: list[str] = []

    def recycle(path: str) -> None:
        recycled.append(path)
        Path(path).unlink()

    receipt = FolderArtQuarantine(network_path=lambda _path: False, recycle=recycle).quarantine(
        member, recovery_directory=None, batch_id="b" * 32, operation_id="c" * 32, index=0
    )
    assert receipt["destination"] == "windows_recycle_bin"
    assert recycled == [str(folder / "Folder.jpg")]
    with pytest.raises(FolderArtError, match="Recycle Bin"):
        FolderArtQuarantine.restore(receipt)


def test_journal_finds_operations_by_batch_and_marks_restored_images(tmp_path: Path) -> None:
    folder = club_style(tmp_path / "Music")
    factory = session_factory(tmp_path)
    journal = FolderArtJournal(factory)
    members = _members(folder, factory)
    journal.quarantine_started(
        operation_id="1" * 32,
        batch_id="a" * 32,
        folder=folder,
        planned=members,
        recovery_root=str(tmp_path),
    )
    receipts = [{**member.document(), "destination": "managed_recovery"} for member in members]
    journal.quarantine_finished(
        operation_id="1" * 32, batch_id="a" * 32, folder=folder, receipts=receipts, failed=[]
    )

    (operation,) = journal.operations("a" * 32)
    assert journal.operations("1" * 32) == (operation,)
    assert journal.operations("f" * 32) == ()
    assert len(operation.remaining()) == 3
    journal.restore_started(restore_id="2" * 32, parent=operation)
    journal.restore_finished(
        restore_id="2" * 32, parent=operation, restored=[str(members[0].path)], blocked=[]
    )
    (after,) = journal.quarantined_in_folder(folder)
    assert len(after.remaining()) == 2

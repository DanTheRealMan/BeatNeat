from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from shutil import copyfile

import pytest
from mutagen.id3 import ID3, TALB, TPE2, TSO2, TXXX
from PIL import Image

from beatneat.application import plex_nfo_transactions, volume_reachability
from beatneat.application.artist_image_transactions import (
    ArtistFolderImageTransactions,
    ArtistFolderPlan,
    plan_artist_folder_image,
)
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, PlexNfoPlan, plan_plex_nfo
from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.plex_music_nfo import AlbumNfo, ArtistNfo
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.artist_images import ArtistImage

_ARTIST_ID = "a4f98d26-4e07-4bc5-a42b-08092930f33a"
_RELEASE_ID = "217834ac-14eb-4561-85f7-fe5787888721"
_OTHER_ID = "f34db806-6a89-4957-9ffa-dcc2a271ccc2"


@dataclass(frozen=True)
class Library:
    factory: SessionFactory
    root: Path
    recovery: Path
    track: Path
    other_disc: Path
    other_album: Path

    @property
    def artist(self) -> Path:
        return self.track.parents[2]

    @property
    def album(self) -> Path:
        return self.track.parents[1]

    def scan(self) -> None:
        ScanService(self.factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(self.root, recursive=True),))
        )


@pytest.fixture
def library(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Library]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nfo")
    root = tmp_path / "Test Library"
    artist = root / "The Waves"
    if getattr(request, "param", False):
        artist = root / "Incoming" / "The Waves"
    track = artist / "Sea and Sky" / "Disc 1" / "01 Tide.mp3"
    other_disc = artist / "Sea and Sky" / "CD2" / "01 Current.mp3"
    other_album = artist / "Evening Light" / "01 Dusk.mp3"
    for path in (track, other_disc, other_album):
        path.parent.mkdir(parents=True, exist_ok=True)
        copyfile(seed.source_path, path)
        _set_album(path, path.parent.name if path == other_album else "Sea and Sky")
    recovery = tmp_path / "Recovery"
    with closing(AutomationService.open(seed.app_paths)) as service:
        library = Library(service.session_factory, root, recovery, track, other_disc, other_album)
        library.scan()
        yield library


def _set_album(
    path: Path, title: str, *, artist: str = "The Waves", release: str = _RELEASE_ID
) -> None:
    tags = ID3(path)
    tags.setall("TALB", [TALB(encoding=3, text=[title])])
    tags.setall("TPE2", [TPE2(encoding=3, text=[artist])])
    tags.setall("TSO2", [TSO2(encoding=3, text=["Waves, The"])])
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album ID", text=[release]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist ID", text=[_ARTIST_ID]))
    tags.save(path)


def test_multidisc_sidecar_goes_at_album_parent_and_covers_both_discs(library: Library) -> None:
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")

    assert plan.target == library.album / "album.nfo"
    assert plan.owner_count == 2
    assert plan.payload == AlbumNfo(
        "Sea and Sky", ArtistNfo("The Waves", musicbrainz_id=_ARTIST_ID), _RELEASE_ID
    )
    assert plan.existing is None
    assert not plan.target.exists()


def test_artist_requires_all_scanned_albums_to_agree(library: Library) -> None:
    read: list[tuple[int, int, str]] = []
    plan = plan_plex_nfo(
        library.factory,
        library.track,
        library.root,
        library.recovery,
        "artist",
        progress=lambda done, total, message: read.append((done, total, message)),
    )

    assert plan.target == library.artist / "artist.nfo"
    assert plan.owner_count == 3
    assert read == [(0, 3, ""), (1, 3, ""), (2, 3, "")]
    assert plan.payload == ArtistNfo("The Waves", "Waves, The", _ARTIST_ID)

    _set_album(library.other_album, "Evening Light", artist="Another Artist")
    library.scan()
    with pytest.raises(CompanionFileError, match="one album artist"):
        plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "artist")


@pytest.mark.parametrize("library", [False, True], indirect=True, ids=["disc", "artist"])
def test_nfo_never_claims_a_track_in_an_intake_subfolder(library: Library) -> None:
    # The Intake folder becomes the disc folder, or the folder above the artist.
    above_artist = library.artist.parent != library.root
    if above_artist:
        with library.factory.begin() as session:
            UserSettingsRepository(session).save(
                UserSettings(intake_folders=[str(library.root / "Other")])
            )
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transaction = PlexNfoTransactions(library.factory)
    confirmation = transaction.preview(plan, replace_existing=False)
    with library.factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(
            UserSettings(
                intake_folders=[
                    str(library.artist.parent if above_artist else library.other_disc.parent)
                ]
            )
        )

    expected = "unambiguous folder" if above_artist else "one album layout"
    with pytest.raises(CompanionFileError, match=expected):
        transaction.execute(plan, confirmation.operation_id)
    assert not plan.target.exists()
    assert [event.phase for event in transaction.store.transaction(confirmation.operation_id)] == [
        "PREVIEWED"
    ]


def _folder_image(library: Library, color: str = "blue") -> tuple[ArtistFolderPlan, bytes]:
    stream = BytesIO()
    Image.new("RGB", (220, 220), color).save(stream, format="JPEG")
    image = ArtistImage(
        artist_id=_ARTIST_ID,
        provider="wikimedia",
        image_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.jpg",
        thumbnail_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/Example.jpg",
        source_url="https://commons.wikimedia.org/wiki/File:Example.jpg",
        license_name="CC BY 4.0",
        author="Fixture Author",
    )
    data = stream.getvalue()
    return plan_artist_folder_image(
        library.factory, library.track, library.root, library.recovery, image, data
    ), data


@pytest.mark.parametrize("library", [True], indirect=True, ids=["artist"])
def test_artist_picture_is_held_back_in_an_intake_folder(library: Library) -> None:
    with library.factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(intake_folders=[str(library.root / "Other")])
        )
    plan, data = _folder_image(library)
    art = ArtistFolderImageTransactions(library.factory)
    reviewed = art.preview(plan, replace_existing=False)
    # The folder above the artist becomes an Intake folder before the write.
    with library.factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(intake_folders=[str(library.artist.parent)])
        )

    with pytest.raises(CompanionFileError):
        art.execute(plan, reviewed.operation_id, data=data)
    assert not plan.target.exists()


def test_artist_picture_replacement_and_verified_undo(library: Library) -> None:
    original, original_data = _folder_image(library)
    assert original.target == library.artist / "artist-poster.jpg"
    original.target.write_bytes(original_data)
    plan, new_data = _folder_image(library, "red")
    assert ArtistFolderPlan.deserialize(plan.serialize()) == plan
    art = ArtistFolderImageTransactions(library.factory)
    with pytest.raises(CompanionFileError, match="replacement"):
        art.preview(plan, replace_existing=False)
    preview = art.preview(plan, replace_existing=True)
    with pytest.raises(CompanionFileError, match="Preview"):
        art.execute(plan, preview.operation_id, data=original_data)
    committed = art.execute(plan, preview.operation_id, data=new_data)
    assert committed.phase == "COMMITTED"
    assert plan.target.read_bytes() == new_data
    assert art.undo(committed.operation_id).phase == "UNDONE"
    assert plan.target.read_bytes() == original_data


def test_an_interrupted_artist_picture_waits_for_its_drive(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.67: a start without the drive judges nothing. The next one finishes the write."""

    plan, data = _folder_image(library)
    art = ArtistFolderImageTransactions(library.factory)
    preview = art.preview(plan, replace_existing=False)
    publish = plex_nfo_transactions._publish_without_replace

    def interrupted(stage: Path, target: Path) -> None:
        publish(stage, target)
        raise PowerLoss

    with monkeypatch.context() as patch:
        patch.setattr(plex_nfo_transactions, "_publish_without_replace", interrupted)
        with pytest.raises(PowerLoss):
            art.execute(plan, preview.operation_id, data=data)
    unplugged = library.artist.with_name("unplugged")
    library.artist.rename(unplugged)
    with monkeypatch.context() as away:
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        recover_media_transactions(library.factory)
    unplugged.rename(library.artist)
    assert art.store.transaction(preview.operation_id)[-1].phase == "PREPARED"

    recover_media_transactions(library.factory)
    assert art.store.transaction(preview.operation_id)[-1].phase == "COMMITTED"
    assert plan.target.read_bytes() == data
    assert art.undo(preview.operation_id).phase == "UNDONE"


def test_artist_picture_rejects_new_alias_and_changed_owner(library: Library) -> None:
    plan, data = _folder_image(library)
    art = ArtistFolderImageTransactions(library.factory)
    preview = art.preview(plan, replace_existing=False)
    competing = library.artist / "Folder.png"
    competing.write_bytes(b"keep me")
    with pytest.raises(CompanionFileError, match="poster"):
        art.execute(plan, preview.operation_id, data=data)
    assert competing.read_bytes() == b"keep me"
    assert not plan.target.exists()
    competing.unlink()
    _set_album(library.other_album, "Evening Light", artist="Another Artist")
    library.scan()
    with pytest.raises(CompanionFileError, match="one album artist"):
        art.execute(plan, preview.operation_id, data=data)
    assert not plan.target.exists()


def test_shared_album_folder_with_conflicting_release_ids_is_refused(library: Library) -> None:
    _set_album(library.other_disc, "Sea and Sky", release=_OTHER_ID)
    library.scan()
    with pytest.raises(CompanionFileError, match="MusicBrainz release IDs"):
        plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")


def test_unscanned_audio_and_unknown_nested_audio_layout_are_refused(library: Library) -> None:
    extra = library.album / "Extras" / "02 Song.mp3"
    extra.parent.mkdir()
    copyfile(library.track, extra)
    with pytest.raises(CompanionFileError, match="one album"):
        plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    extra.unlink()
    copyfile(library.track, library.track.parent / "02 Song.mp3")
    with pytest.raises(CompanionFileError, match="Rescan"):
        plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")


def test_existing_file_identity_is_bound_without_opening_or_parsing_xml(library: Library) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"legacy file that is not XML")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")

    assert plan.existing is not None
    assert plan.existing.identity.path == target
    assert plan.existing.identity.size_bytes == len(target.read_bytes())
    target.write_bytes(b"different bytes")
    current = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    assert current.existing != plan.existing
    assert current.owners_sha256 == plan.owners_sha256


def test_case_variant_target_and_recovery_inside_library_are_refused(library: Library) -> None:
    with pytest.raises(CompanionFileError, match="recovery"):
        plan_plex_nfo(library.factory, library.track, library.root, library.album, "album")
    (library.album / "Album.NFO").write_bytes(b"keep")
    with pytest.raises(CompanionFileError, match="different spelling"):
        plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")


def test_durable_plan_refuses_changes_to_reviewed_payload_or_destination(library: Library) -> None:
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    document = plan.serialize()
    assert PlexNfoPlan.deserialize(document) == plan

    for field, value in (("sha256", "0" * 64), ("target", str(library.artist / "album.nfo"))):
        changed = json.loads(document)
        changed[field] = value
        with pytest.raises(CompanionFileError, match="Stored NFO"):
            PlexNfoPlan.deserialize(
                json.dumps(changed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )


def test_creation_has_single_use_confirmation_and_recoverable_undo(library: Library) -> None:
    transactions = PlexNfoTransactions(library.factory)
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    original_audio = {path: path.read_bytes() for path in (library.track, library.other_disc)}
    preview = transactions.preview(plan, replace_existing=False)
    assert not plan.target.exists()
    receipt = transactions.execute(plan, preview.operation_id)
    assert receipt.phase == "COMMITTED"
    assert plan.target.read_bytes() == plan.payload.to_bytes()
    with pytest.raises(CompanionFileError, match="Preview"):
        transactions.execute(plan, preview.operation_id)

    after_restart = PlexNfoTransactions(library.factory)
    assert after_restart.undo(receipt.operation_id).phase == "UNDONE"
    assert not plan.target.exists()
    saved = plan.backup_root / "plex-nfo" / receipt.operation_id / "undo-5.nfo"
    assert saved.read_bytes() == plan.payload.to_bytes()
    assert {path: path.read_bytes() for path in original_audio} == original_audio
    with pytest.raises(CompanionFileError, match="committed"):
        after_restart.undo(receipt.operation_id)


def test_replacement_demands_preview_and_restarts_exact_undo(library: Library) -> None:
    target = library.album / "album.nfo"
    original = b"existing opaque bytes\x00\xff"
    target.write_bytes(original)
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    with pytest.raises(CompanionFileError, match="replacement"):
        transactions.preview(plan, replace_existing=False)
    preview = transactions.preview(plan, replace_existing=True)
    assert target.read_bytes() == original
    receipt = transactions.execute(plan, preview.operation_id)
    assert receipt.phase == "COMMITTED"
    assert target.read_bytes() == plan.payload.to_bytes()

    backup = plan.backup_root / "plex-nfo" / receipt.operation_id / "original.nfo"
    assert backup.read_bytes() == original
    assert PlexNfoTransactions(library.factory).undo(receipt.operation_id).phase == "UNDONE"
    assert target.read_bytes() == original


def test_undo_recognizes_the_same_nfo_restored_under_a_new_file_id(library: Library) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"earlier")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    files = PlexNfoTransactions(library.factory)
    preview = files.preview(plan, replace_existing=True)
    receipt = files.execute(plan, preview.operation_id)
    replacement = target.with_suffix(".other")
    replacement.write_bytes(target.read_bytes())
    replacement.replace(target)
    assert files.undo(receipt.operation_id).phase == "UNDONE"
    assert target.read_bytes() == b"earlier"


def test_sidecar_appearing_after_confirmation_is_left_in_place(library: Library) -> None:
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "artist")
    transactions = PlexNfoTransactions(library.factory)
    preview = transactions.preview(plan, replace_existing=False)
    plan.target.write_bytes(b"arrived after preview")
    with pytest.raises(CompanionFileError, match="Preview"):
        transactions.execute(plan, preview.operation_id)
    assert plan.target.read_bytes() == b"arrived after preview"


def test_undo_refuses_an_edited_sidecar_and_a_tampered_backup(library: Library) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"old")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    preview = transactions.preview(plan, replace_existing=True)
    receipt = transactions.execute(plan, preview.operation_id)
    backup = plan.backup_root / "plex-nfo" / receipt.operation_id / "original.nfo"
    backup.write_bytes(b"tampered")
    with pytest.raises(CompanionFileError, match="recovery copy"):
        transactions.undo(receipt.operation_id)
    assert target.read_bytes() == plan.payload.to_bytes()
    backup.write_bytes(b"old")
    target.write_bytes(b"external edit after write")
    with pytest.raises(CompanionFileError, match="changed"):
        transactions.undo(receipt.operation_id)
    assert target.read_bytes() == b"external edit after write"


class PowerLoss(BaseException):
    pass


def test_restart_settles_exact_sidecar_published_before_process_interruption(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    preview = transactions.preview(plan, replace_existing=False)
    publish = plex_nfo_transactions._publish_without_replace

    def interrupted(stage: Path, target: Path) -> None:
        publish(stage, target)
        raise PowerLoss

    with monkeypatch.context() as patch:
        patch.setattr(plex_nfo_transactions, "_publish_without_replace", interrupted)
        with pytest.raises(PowerLoss):
            transactions.execute(plan, preview.operation_id)
    assert plan.target.read_bytes() == plan.payload.to_bytes()
    assert transactions.store.transaction(preview.operation_id)[-1].phase == "PREPARED"

    with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        recover_media_transactions(library.factory)
    assert transactions.store.transaction(preview.operation_id)[-1].phase == "PREPARED"
    after_restart = PlexNfoTransactions(library.factory)
    assert recover_media_transactions(library.factory).plex_nfos_examined == 1
    assert recover_media_transactions(library.factory).plex_nfos_examined == 0
    assert after_restart.store.transaction(preview.operation_id)[-1].phase == "COMMITTED"
    assert after_restart.undo(preview.operation_id).phase == "UNDONE"


@pytest.mark.parametrize("phase", ["apply", "undo", "recovery", "partial_recovery"])
def test_restart_recovers_after_replacing_sidecar_was_retired(
    library: Library, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"original exact bytes")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    preview = transactions.preview(plan, replace_existing=True)
    if phase == "undo":
        transactions.execute(plan, preview.operation_id)
    retire = plex_nfo_transactions._retire

    def interrupted(snapshot: NfoFileSnapshot, operation_id: str) -> None:
        retire(snapshot, operation_id)
        raise PowerLoss

    with monkeypatch.context() as patch:
        patch.setattr(plex_nfo_transactions, "_retire", interrupted)
        with pytest.raises(PowerLoss):
            if phase != "undo":
                transactions.execute(plan, preview.operation_id)
            else:
                transactions.undo(preview.operation_id)
    assert not target.exists()

    if phase in {"recovery", "partial_recovery"}:
        write = plex_nfo_transactions._write_new
        interrupted_paths: list[Path] = []

        def lose_recovery_stage(path: Path, data: bytes) -> NfoFileSnapshot:
            interrupted_paths.append(path)
            write(path, data if phase == "recovery" else data[:1])
            raise PowerLoss

        with monkeypatch.context() as patch:
            patch.setattr(plex_nfo_transactions, "_write_new", lose_recovery_stage)
            with pytest.raises(PowerLoss):
                PlexNfoTransactions(library.factory).recover_pending()
        assert not target.exists()
        abandoned = interrupted_paths[0].read_bytes()

    after_restart = PlexNfoTransactions(library.factory)
    assert after_restart.recover_pending() == 1
    assert after_restart.recover_pending() == 0
    if phase in {"recovery", "partial_recovery"}:
        assert interrupted_paths[0].read_bytes() == abandoned
    expected = "UNDONE" if phase == "undo" else "ABORTED"
    assert after_restart.store.transaction(preview.operation_id)[-1].phase == expected
    assert target.read_bytes() == b"original exact bytes"


def test_second_undo_after_losing_the_unjournaled_restore_stage(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"old picture or notes")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    receipt = transactions.preview(plan, replace_existing=True).operation_id
    transactions.execute(plan, receipt)
    copy = plex_nfo_transactions._copy_exact
    abandoned: list[Path] = []

    def stop_after_restore(source: NfoFileSnapshot, path: Path) -> NfoFileSnapshot:
        written = copy(source, path)
        if path.parent == target.parent:
            abandoned.append(path)
            raise PowerLoss
        return written

    with monkeypatch.context() as patch:
        patch.setattr(plex_nfo_transactions, "_copy_exact", stop_after_restore)
        with pytest.raises(PowerLoss):
            transactions.undo(receipt)
    abandoned[0].write_bytes(b"unrelated bytes")
    after_restart = PlexNfoTransactions(library.factory)
    assert after_restart.recover_pending() == 1
    assert target.read_bytes() == plan.payload.to_bytes()
    assert after_restart.store.transaction(receipt)[-1].phase == "UNDO_ABORTED"
    assert after_restart.undo(receipt).phase == "UNDONE"
    assert target.read_bytes() == b"old picture or notes"
    assert abandoned[0].read_bytes() == b"unrelated bytes"


def test_late_sidecar_collision_keeps_concurrent_bytes_and_original_backup(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = library.album / "album.nfo"
    target.write_bytes(b"original")
    plan = plan_plex_nfo(library.factory, library.track, library.root, library.recovery, "album")
    transactions = PlexNfoTransactions(library.factory)
    preview = transactions.preview(plan, replace_existing=True)
    publish = plex_nfo_transactions._publish_without_replace

    def take_destination(stage: Path, path: Path) -> None:
        path.write_bytes(b"concurrent owner's new file")
        publish(stage, path)

    monkeypatch.setattr(plex_nfo_transactions, "_publish_without_replace", take_destination)
    with pytest.raises(CompanionFileError, match="needs recovery"):
        transactions.execute(plan, preview.operation_id)
    assert target.read_bytes() == b"concurrent owner's new file"
    assert transactions.store.transaction(preview.operation_id)[-1].phase == "RECOVERY_REQUIRED"
    backup = plan.backup_root / "plex-nfo" / preview.operation_id / "original.nfo"
    assert backup.read_bytes() == b"original"

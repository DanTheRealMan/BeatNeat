"""0.7.41: the metadata and artwork transactions write every registry format with the same
guarantees as MP3: verified backup, staged copy, verified tags and audio payload, promotion,
Undo to the exact original bytes, crash recovery, and a standardized rename that keeps the
source extension. Synthetic fixtures only.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path, PureWindowsPath

import mutagen
import pytest
from mutagen.apev2 import APEv2
from mutagen.asf import ASF
from mutagen.id3 import ID3
from tests.integration.test_file_transaction_recovery import (
    _complete_projection,
    _decision_id,
    _identity,
    _store,
)
from tests.unit.application.test_artwork_mutation import (
    _PNG,
    _authorized_executor,
    _finalize_projection,
)
from tests.unit.application.test_metadata_mutation import _approve_manifest

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    build_mutation_manifest,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.audio.synthetic_media import (
    matroska_tag,
    write_ape,
    write_dff,
    write_flac,
    write_matroska,
    write_mp2,
    write_ogg_vorbis,
    write_wav,
    write_wma,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory

_KEEP_ID = "11111111-2222-4333-8444-555555555555"
_JPEG = b"\xff\xd8\xff\xe0" + b"old-cover" * 8


def _vorbis_comments() -> dict[str, str]:
    return {
        "TITLE": "Old Title",
        "ARTIST": "Old Artist",
        "ALBUM": "Old Album",
        "TRACKNUMBER": "1",
        "MUSICBRAINZ_TRACKID": _KEEP_ID,
    }


def _flac(path: Path) -> Path:
    return write_flac(path, comments=_vorbis_comments(), seconds=1.0, picture=(_JPEG, "image/jpeg"))


def _ogg(path: Path) -> Path:
    return write_ogg_vorbis(path, comments=_vorbis_comments(), seconds=2.0)


def _vorbis_keep_id(path: Path) -> str | None:
    tags = mutagen.File(path).tags  # type: ignore[attr-defined]
    values = tags.get("MUSICBRAINZ_TRACKID") if tags is not None else None
    return values[0] if values else None


def _ape(path: Path) -> Path:
    return write_ape(
        path,
        tags={
            "Title": "Old Title",
            "Artist": "Old Artist",
            "Album": "Old Album",
            "Track": "1",
            "MUSICBRAINZ_TRACKID": _KEEP_ID,
        },
        cover=(_JPEG, "front.jpg"),
        id3v1=True,
    )


def _ape_keep_id(path: Path) -> str | None:
    value = APEv2(path).get("MUSICBRAINZ_TRACKID")
    return None if value is None else str(value)


def _mp2(path: Path) -> Path:
    return write_mp2(
        path,
        tags={
            "title": "Old Title",
            "artist": "Old Artist",
            "album": "Old Album",
            "track": "1",
            "MUSICBRAINZ_TRACKID": _KEEP_ID,
        },
    )


def _id3_keep_id(path: Path) -> str | None:
    frame = ID3(path).get("TXXX:MUSICBRAINZ_TRACKID")
    return None if frame is None else str(frame)


def _wma(path: Path) -> Path:
    return write_wma(
        path,
        tags={
            "Title": "Old Title",
            "Author": "Old Artist",
            "WM/AlbumTitle": "Old Album",
            "WM/TrackNumber": "1",
            "MusicBrainz/Track Id": _KEEP_ID,
        },
    )


def _asf_keep_id(path: Path) -> str | None:
    values = ASF(path).tags.get("MusicBrainz/Track Id")
    return str(values[0]) if values else None


def _dff(path: Path) -> Path:
    return write_dff(
        path,
        tags={
            "title": "Old Title",
            "artist": "Old Artist",
            "album": "Old Album",
            "track": "1",
            "MUSICBRAINZ_TRACKID": _KEEP_ID,
        },
        native={"artist": "Old Artist", "title": "Old Title"},
    )


def _wav(path: Path) -> Path:
    return write_wav(
        path,
        info={"INAM": "Old Title", "IART": "Old Artist", "ISFT": "Synthetic Recorder"},
        tags={
            "title": "Old Title",
            "artist": "Old Artist",
            "album": "Old Album",
            "track": "1",
            "MUSICBRAINZ_TRACKID": _KEEP_ID,
        },
    )


def _embedded_id3_keep_id(path: Path) -> str | None:
    tags = mutagen.File(path).tags  # type: ignore[attr-defined]
    frame = None if tags is None else tags.get("TXXX:MUSICBRAINZ_TRACKID")
    return None if frame is None else str(frame)


def _matroska(path: Path) -> Path:
    # 0.8.62: the Matroska layout (album tag at 50, track tag at 30) with a cover attachment.
    return write_matroska(
        path,
        doc_type="webm" if path.suffix == ".webm" else "matroska",
        tags=[
            matroska_tag([("TITLE", "Old Album")], level=50),
            matroska_tag(
                [
                    ("TITLE", "Old Title"),
                    ("ARTIST", "Old Artist"),
                    ("PART_NUMBER", "1"),
                    ("MUSICBRAINZ_TRACKID", _KEEP_ID),
                ],
                level=30,
            ),
        ],
        attachments=() if path.suffix == ".webm" else (("cover.png", "image/png", _PNG),),
        chapters=True,
    )


def _matroska_keep_id(path: Path) -> str | None:
    from beatneat.audio.matroska_media import matroska_tag_names

    values = matroska_tag_names(path).get("MUSICBRAINZ_TRACKID")
    return values[0] if values else None


# suffix -> (fixture builder, reader of one unmanaged field)
FORMATS: dict[str, tuple[Callable[[Path], Path], Callable[[Path], str | None]]] = {
    ".flac": (_flac, _vorbis_keep_id),
    ".ogg": (_ogg, _vorbis_keep_id),
    ".ape": (_ape, _ape_keep_id),
    ".mp2": (_mp2, _id3_keep_id),
    ".wma": (_wma, _asf_keep_id),
    ".dff": (_dff, _embedded_id3_keep_id),
    ".wav": (_wav, _embedded_id3_keep_id),
    ".mka": (_matroska, _matroska_keep_id),
    ".webm": (_matroska, _matroska_keep_id),
}


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="New Title",
        artist="New Artist",
        album_artist="New Artist",
        album="New Album",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Rock",
    )


def _authorization(store, manifest, *, moved: bool) -> MutationAuthorization:  # type: ignore[no-untyped-def]
    """Record the approved Review decision and bind its immutable execution snapshot."""

    _approve_manifest(store, manifest)
    return MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1")


def _manifest(tmp_path: Path, source: Path, target: str, label: str):  # type: ignore[no-untyped-def]
    return build_mutation_manifest(
        decision_id=_decision_id(f"v0741-{label}-{source.suffix}"),
        source=_identity(source),
        managed_values=_values(),
        library_root=(tmp_path / "library").resolve(),
        target_relative_path=PureWindowsPath(target),
        backup_root=(tmp_path / "backups").resolve(),
    )


@pytest.mark.parametrize("suffix", sorted(FORMATS))
def test_keep_current_apply_verifies_tags_and_audio_and_undo_restores_bytes(
    tmp_path: Path, suffix: str
) -> None:
    build, keep_id = FORMATS[suffix]
    source = build(tmp_path / "library" / f"song{suffix}")
    original = source.read_bytes()
    audio_before = media_audio_payload_digest(source)
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, f"song{suffix}", "keep")
    assert manifest.staging_path.name.endswith(f".stage{suffix}")

    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest, authorization=_authorization(store, manifest, moved=False)
    )
    _complete_projection(store, receipt.operation_id)

    assert receipt.target_path == source.resolve()
    metadata = inspect_media(source).metadata
    assert (metadata.title, metadata.artists, metadata.album) == (
        "New Title",
        ("New Artist",),
        "New Album",
    )
    assert (metadata.track_number, metadata.track_total) == (2, 10)
    assert keep_id(source) == _KEEP_ID
    assert media_audio_payload_digest(source) == audio_before
    assert manifest.backup_path.read_bytes() == original
    assert not manifest.staging_path.exists()

    restarted = MetadataMutationExecutor(event_store=store)
    undo = restarted.undo(restarted.latest_undoable_receipt())  # type: ignore[arg-type]
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == original


@pytest.mark.parametrize("suffix", sorted(FORMATS))
def test_standardized_rename_keeps_the_extension_and_undo_moves_it_back(
    tmp_path: Path, suffix: str
) -> None:
    build, _keep_id = FORMATS[suffix]
    source = build(tmp_path / "library" / "Old Folder" / f"old{suffix}")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, f"New Artist/New Title{suffix}", "move")

    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest, authorization=_authorization(store, manifest, moved=True)
    )
    _complete_projection(store, receipt.operation_id)

    target = tmp_path / "library" / "New Artist" / f"New Title{suffix}"
    assert receipt.target_path == target.resolve()
    assert target.is_file() and not source.exists()
    assert inspect_media(target).metadata.title == "New Title"

    undo = executor.undo(executor.latest_undoable_receipt())  # type: ignore[arg-type]
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == original
    assert not target.exists()


@pytest.mark.parametrize("suffix", sorted(FORMATS))
def test_crash_after_promotion_is_recovered_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    build, _keep_id = FORMATS[suffix]
    source = build(tmp_path / "library" / f"song{suffix}")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, f"song{suffix}", "crash")
    real_fsync = mutation_module._fsync_file

    def crash_after_promotion(path: Path) -> None:
        if path.resolve() == source.resolve() and source.read_bytes() != original:
            raise SystemExit("simulated crash after promotion")
        real_fsync(path)

    monkeypatch.setattr(mutation_module, "_fsync_file", crash_after_promotion)
    with pytest.raises(SystemExit, match="after promotion"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=_authorization(store, manifest, moved=False)
        )
    monkeypatch.setattr(mutation_module, "_fsync_file", real_fsync)

    result = recover_file_transactions(store)

    assert (result.recovered_committed, result.recovery_required) == (1, 0)
    assert inspect_media(source).metadata.title == "New Title"
    pending = store.list_incomplete()[0]
    _complete_projection(store, pending.operation_id)
    receipt = MetadataMutationExecutor(event_store=store).latest_undoable_receipt()
    assert receipt is not None
    undo = MetadataMutationExecutor(event_store=store).undo(receipt)
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == original


# WebM has no attachments: it never holds a cover (0.8.62).
_COVER_FORMATS = sorted(set(FORMATS) - {".webm"})


@pytest.mark.parametrize("suffix", _COVER_FORMATS)
def test_artwork_transaction_embeds_one_front_cover_and_undo_restores_bytes(
    tmp_path: Path, suffix: str
) -> None:
    build, keep_id = FORMATS[suffix]
    source = build(tmp_path / "music" / f"song{suffix}")
    original = source.read_bytes()
    audio_before = media_audio_payload_digest(source)
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    cover = read_media_embedded_front_cover(source)
    assert cover is not None and cover.data == _PNG
    assert inspect_media(source).metadata.artwork_count == 1
    assert inspect_media(source).metadata.title == "Old Title"
    assert keep_id(source) == _KEEP_ID
    assert media_audio_payload_digest(source) == audio_before
    assert receipt.backup_path.read_bytes() == original

    _finalize_projection(store, receipt.operation_id)
    executor.undo(receipt.operation_id)
    assert source.read_bytes() == original


def test_a_webm_cover_is_refused_and_the_source_is_unchanged(tmp_path: Path) -> None:
    source = _matroska(tmp_path / "music" / "song.webm")
    original = source.read_bytes()
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    with pytest.raises(Exception, match="WebM audio files cannot hold a cover"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )
    assert source.read_bytes() == original

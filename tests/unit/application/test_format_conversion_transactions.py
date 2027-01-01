"""Conversion publication, failure recovery and exact Undo on synthetic files."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import volume_reachability
from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    preview_format_conversion,
)
from beatneat.application.recovery_capacity import assess_recovery_capacity
from beatneat.application.scan_service import ScanService
from beatneat.audio.format_conversion_verification import (
    ConversionAudioVerification,
    ConversionVerificationError,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)
from beatneat.domain.scope import OperationScope

_OPTIONS = ConversionOptions(ConversionTarget.FLAC)
_NAS_FIXTURE_BYTES = b"synthetic original bytes"
_STAGE_BYTES = b"synthetic decoded output"


class FakeCodec:
    original = _NAS_FIXTURE_BYTES

    def probe(self, source: Path) -> ConversionSourceAudio:
        assert source.read_bytes() == self.original
        return ConversionSourceAudio(48_000, 2, 16, True)

    def encode(self, recipe, *, input_path: Path) -> None:
        assert input_path.read_bytes() == self.original
        with Path(recipe.arguments[-1]).open("xb") as stream:
            stream.write(_STAGE_BYTES)

    def verify(self, source: Path, stage: Path, recipe) -> ConversionAudioVerification:
        assert source.read_bytes() == self.original
        assert stage.read_bytes() == _STAGE_BYTES
        return ConversionAudioVerification(
            recipe.plan.verification, 48_000, 48_000, hashlib.sha256(_STAGE_BYTES).hexdigest(), 0
        )


def _setup(tmp_path, source_name, codec, *, location=ConversionLocation.REPLACE):
    from beatneat.application.format_conversion_transactions import FormatConversionTransactions

    source = tmp_path / source_name
    source.write_bytes(codec.original)
    root = tmp_path / "Recovery"
    engine = create_database(tmp_path / "test.sqlite")
    factory = create_session_factory(engine)
    placement = ConversionPlacement(
        location=location, recovery_root=root if location is ConversionLocation.REPLACE else None
    )
    preview = preview_format_conversion(
        [ConversionCandidate(source)],
        _OPTIONS,
        placement,
        intake_folders=(),
        probe=codec.probe,
        assess_recovery=lambda root, count, size: assess_recovery_capacity(
            root,
            mode="disabled",
            maximum_file_count=100,
            maximum_bytes=10_000_000,
            planned_file_count=count,
            planned_bytes=size,
        ),
    )
    assert preview.items[0].status == "ready"
    return factory, root, preview.items[0], FormatConversionTransactions(factory)


@pytest.mark.parametrize("name", ["Track.wav", "Track.flac"])
def test_replace_and_undo_restore_exact_source_bytes(tmp_path: Path, name: str) -> None:
    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, name, codec)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )

    assert outcome.state == "COMMITTED"
    assert item.target is not None and item.target.read_bytes() == _STAGE_BYTES
    if item.target != item.source:
        assert not item.source.exists()
    assert Path(outcome.started["backup"]).read_bytes() == _NAS_FIXTURE_BYTES

    from beatneat.application.format_conversion_transactions import FormatConversionTransactions

    undone = FormatConversionTransactions(factory).undo(outcome.entry_id)
    assert undone.state == "UNDONE"
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES
    if item.target != item.source:
        assert not item.target.exists()


@pytest.mark.parametrize("damage", ["changed", "missing"])
def test_the_old_song_stays_if_its_backup_is_gone_at_the_last_moment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    from beatneat.application import format_conversion_transactions as conversions

    codec = FakeCodec()
    _, root, item, transaction = _setup(tmp_path, "Track.wav", codec)
    current, hit = conversions._require_current, []

    def last_check(expected):
        found = current(expected)
        # The source is also checked before its backup is made. Here the next step removes it.
        if expected.path == item.source and (backups := list(root.rglob("original.wav"))):
            (backup,) = backups
            hit.append(backup)
            backup.write_bytes(b"x" * len(_NAS_FIXTURE_BYTES))
            if damage == "missing":
                backup.unlink()
        return found

    monkeypatch.setattr(conversions, "_require_current", last_check)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="f" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )
    assert hit, outcome
    assert outcome.state != "COMMITTED"
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES


@pytest.mark.parametrize("interruption", ["none", "published", "externally_touched"])
def test_verified_conversion_and_undo_are_not_outside_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interruption: str
) -> None:
    from beatneat.application import format_conversion_transactions
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Track.flac", codec)
    scan = ScanService(factory, inspector=lambda _path: {"status": "ok"})
    scope = OperationScope(roots=(), selected_files=(item.source,))
    scan.scan(scope)
    promote = format_conversion_transactions._publish_without_replace

    def interrupt_after_promotion(stage: Path, destination: Path) -> None:
        promote(stage, destination)
        if destination == item.source:
            raise Interrupted

    def execute() -> None:
        transaction.execute(
            item,
            options=_OPTIONS,
            recovery_root=root,
            run_id="a" * 32,
            codec=codec,
            apply_tags=lambda _source, _stage, _plan: None,
            operation_id="b" * 32,
        )

    if interruption != "none":
        with monkeypatch.context() as scoped:
            scoped.setattr(
                format_conversion_transactions,
                "_publish_without_replace",
                interrupt_after_promotion,
            )
            with pytest.raises(Interrupted):
                execute()
        if interruption == "externally_touched":
            changed = 1_750_000_000_000_000_000
            os.utime(item.source, ns=(changed, changed))
        assert recover_media_transactions(factory).format_conversions_examined == 1
    else:
        execute()
    assert transaction.journal.entry("b" * 32).state == "COMMITTED"

    def observed() -> int | None:
        scan.scan(scope)
        with factory() as session:
            record = InventoryRepository(session).get_by_path(item.source)
            assert record is not None
            return record.outside_change_observed_at_ns

    assert (observed() is not None) == (interruption == "externally_touched")
    assert transaction.undo("b" * 32).state == "UNDONE"
    assert observed() is None
    item.source.write_bytes(b"outside after verified Undo")
    assert observed() is not None


@pytest.mark.parametrize("later_edit", ["none", "timestamp", "bytes"])
def test_scan_matches_the_exact_output_of_a_verified_export(
    tmp_path: Path, later_edit: str
) -> None:
    from beatneat.application.format_conversion_transactions import FormatConversionTransactions

    codec = FakeCodec()
    source = tmp_path / "Track.wav"
    source.write_bytes(codec.original)
    export = tmp_path / "export"
    export.mkdir()
    target = export / "Track.flac"
    target.write_bytes(b"older synthetic file")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite"))
    scan = ScanService(factory, inspector=lambda _path: {"status": "ok"})
    scope = OperationScope(roots=(), selected_files=(target,))
    assert scan.scan(scope).errors == 0

    def inventory():
        with factory() as session:
            return InventoryRepository(session).get_by_path(target)

    indexed = inventory()
    assert indexed is not None
    target.unlink()
    preview = preview_format_conversion(
        [ConversionCandidate(source)],
        _OPTIONS,
        ConversionPlacement(ConversionLocation.EXPORT_ONLY, output_root=export),
        intake_folders=(),
        probe=codec.probe,
    )
    assert preview.items[0].status == "ready"
    outcome = FormatConversionTransactions(factory).execute(
        preview.items[0],
        options=_OPTIONS,
        recovery_root=tmp_path / "Recovery",
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )

    assert outcome.state == "COMMITTED" and outcome.started["enter_library"] is False
    assert inventory() == indexed
    assert target.read_bytes() == _STAGE_BYTES
    assert source.read_bytes() == codec.original
    if later_edit != "none":
        stat = target.stat()
        if later_edit == "bytes":
            target.write_bytes(b"x" * stat.st_size)
        mtime = stat.st_mtime_ns + 1_000_000_000 if later_edit == "timestamp" else stat.st_mtime_ns
        os.utime(target, ns=(stat.st_atime_ns, mtime))

    assert scan.scan(scope).errors == 0
    observed = inventory()
    assert observed is not None and observed.id == indexed.id
    assert observed.size_bytes == target.stat().st_size
    assert (observed.outside_change_observed_at_ns is not None) == (later_edit != "none")


def test_a_wavpack_correction_file_appearing_during_verification_blocks_publication(
    tmp_path: Path,
) -> None:
    correction = tmp_path / "Track.wvc"

    class CorrectionAppears(FakeCodec):
        original = struct.pack("<4sIHBBIIIII", b"wvpk", 24, 0x410, 0, 0, 1, 0, 1, 0x1800, 0)

        def verify(self, source, stage, recipe):
            proof = super().verify(source, stage, recipe)
            correction.write_bytes(b"correction created while verifying the stage")
            return proof

    codec = CorrectionAppears()
    _, root, item, transaction = _setup(tmp_path, "Track.wv", codec)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )

    assert outcome.state == "FAILED"
    assert item.source.read_bytes() == codec.original
    assert item.target is not None and not item.target.exists()
    assert correction.read_bytes() == b"correction created while verifying the stage"


def test_leveling_uses_a_verified_recovery_copy_and_exact_undo(tmp_path: Path) -> None:
    from beatneat.application.format_conversion_transactions import StageAudioProof
    from beatneat.application.metadata_mutation import capture_file_identity

    codec = FakeCodec()
    _, root, item, transaction = _setup(tmp_path, "Track.wav", codec)
    work = transaction.begin_leveling(
        capture_file_identity(item.source),
        item.source,
        recovery_root=root,
        run_id="b" * 32,
        operation_id="c" * 32,
    )

    def prepare(backup: Path, stage: Path):
        assert backup.read_bytes() == codec.original
        stage.write_bytes(_STAGE_BYTES)

        def verify():
            assert stage.read_bytes() == _STAGE_BYTES
            return StageAudioProof("identical_pcm", hashlib.sha256(_STAGE_BYTES).hexdigest())

        return verify

    result = transaction.publish(transaction.stage_prepared(work, prepare))
    assert result.state == "COMMITTED"
    assert result.started["write_kind"] == "audio_leveling"
    assert transaction._now(result).finished()[0] == "Recovered the verified leveling."
    assert item.source.read_bytes() == _STAGE_BYTES
    assert transaction.undo(result.entry_id).state == "UNDONE"
    assert item.source.read_bytes() == codec.original


def test_failed_verification_keeps_the_source_and_never_promotes(tmp_path: Path) -> None:
    class DamagedOutput(FakeCodec):
        def verify(self, source, stage, recipe):
            raise ConversionVerificationError("Synthetic decode failure.")

    codec = DamagedOutput()
    _, root, item, transaction = _setup(tmp_path, "Track.wav", codec)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="b" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )

    assert outcome.state == "FAILED"
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES
    assert item.target is not None and not item.target.exists()


def test_a_concurrent_destination_is_left_untouched(tmp_path: Path) -> None:
    class DestinationAppears(FakeCodec):
        def verify(self, source, stage, recipe):
            proof = super().verify(source, stage, recipe)
            (tmp_path / "Track.flac").write_bytes(b"concurrent file")
            return proof

    codec = DestinationAppears()
    _, root, item, transaction = _setup(tmp_path, "Track.wav", codec)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="c" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )

    assert outcome.state == "FAILED"
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES
    assert item.target is not None and item.target.read_bytes() == b"concurrent file"


def test_recovery_restores_the_vacated_original_after_interrupted_promotion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import format_conversion_transactions
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Track.flac", codec)
    target = item.target
    assert target == item.source
    promote = format_conversion_transactions._publish_without_replace

    def interrupt(stage: Path, destination: Path) -> None:
        assert destination == target
        assert not target.exists()
        raise Interrupted

    with monkeypatch.context() as scoped:
        scoped.setattr(format_conversion_transactions, "_publish_without_replace", interrupt)
        with pytest.raises(Interrupted):
            transaction.execute(
                item,
                options=_OPTIONS,
                recovery_root=root,
                run_id="d" * 32,
                codec=codec,
                apply_tags=lambda _source, _stage, _plan: None,
                operation_id="e" * 32,
            )

    assert format_conversion_transactions._publish_without_replace is promote
    assert not item.source.exists()
    with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        assert recover_media_transactions(factory).format_conversions_examined == 0
    assert not item.source.exists()
    assert recover_media_transactions(factory).format_conversions_examined == 1
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES
    assert transaction.journal.entry("e" * 32).state == "FAILED"


@pytest.mark.parametrize("moment", ["before", "after"])
def test_a_stop_around_the_end_leaves_no_working_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    from beatneat.application.transaction_recovery import recover_media_transactions

    class Interrupted(BaseException):
        pass

    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Track.flac", codec)
    add = transaction._add

    def stop(operation_id: str, state: str, *arguments: Any, **options: Any) -> None:
        if state == "COMMITTED" and moment == "before":
            raise Interrupted
        add(operation_id, state, *arguments, **options)
        if state == "COMMITTED":
            raise Interrupted

    monkeypatch.setattr(transaction, "_add", stop)
    with pytest.raises(Interrupted):
        transaction.execute(
            item,
            options=_OPTIONS,
            recovery_root=root,
            run_id="d" * 32,
            codec=codec,
            apply_tags=lambda _source, _stage, _plan: None,
            operation_id="e" * 32,
        )
    recover_media_transactions(factory)
    assert transaction.journal.entry("e" * 32).state == "COMMITTED"
    assert item.source.read_bytes() == _STAGE_BYTES
    assert not list(tmp_path.glob(".convert-*"))


def test_undo_refuses_an_existing_file_at_the_original_location(tmp_path: Path) -> None:
    codec = FakeCodec()
    _, root, item, transaction = _setup(tmp_path, "Track.wav", codec)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="f" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )
    item.source.write_bytes(b"other bytes at the original path")
    undone = transaction.undo(outcome.entry_id)
    assert undone.state == "UNDO_FAILED"
    assert item.source.read_bytes() == b"other bytes at the original path"
    assert item.target is not None and item.target.read_bytes() == _STAGE_BYTES


@pytest.mark.parametrize("direction", ["forward", "undo"])
def test_restart_finishes_an_interrupted_conversion_playlist_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    from beatneat.application import format_conversion_transactions as conversions
    from beatneat.application.playlist_file_transactions import PlaylistUpdateBatch
    from beatneat.application.playlist_file_updates import review_library_playlist_updates
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.scope import ScanRoot

    class Interrupted(BaseException):
        pass

    media = tmp_path / "Library"
    media.mkdir()
    fake = FakeCodec()
    factory, _, item, transaction = _setup(media, "Track.wav", fake)
    recovery = tmp_path / "Recovery"
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(media), available=True)
    assert item.target is not None
    playlist = media / "Order.m3u"
    original = b"#EXTM3U\r\nTrack.wav\r\n"
    changed = b"#EXTM3U\r\nTrack.flac\r\n"
    playlist.write_bytes(original)
    changes = {item.source: item.target}
    edits = review_library_playlist_updates(factory, changes)
    batch = PlaylistUpdateBatch(edits, changes)
    work = transaction.begin(item, recovery_root=recovery, run_id="4" * 32, playlist_bound=True)
    assert isinstance(work, conversions.ConversionWork)
    stage = transaction.stage(
        work, options=_OPTIONS, codec=fake, apply_tags=lambda _source, _stage, _plan: None
    )
    if direction == "undo":
        assert transaction.publish(stage, playlist_batch=batch).state == "COMMITTED"
    with monkeypatch.context() as scoped:
        complete_playlists = conversions.settle_or_keep

        def interrupt(_factory, swaps, operation_id, *, backups, commit):
            assert swaps and commit
            if direction == "undo":
                # Interruption after the playlist is published, before the Undo is committed.
                complete_playlists(factory, swaps, operation_id, backups=backups, commit=commit)
            raise Interrupted()

        scoped.setattr(conversions, "settle_or_keep", interrupt)
        with pytest.raises(Interrupted):
            if direction == "forward":
                transaction.publish(stage, playlist_batch=batch)
            else:
                transaction.undo(work.operation_id)
    assert playlist.read_bytes() == original
    reopened = conversions.FormatConversionTransactions(factory)
    assert reopened.recover_pending() == 1
    settled = reopened.journal.entry(work.operation_id)
    assert settled is not None
    if direction == "forward":
        assert settled.state == "COMMITTED"
        assert item.target.read_bytes() == _STAGE_BYTES
        assert playlist.read_bytes() == changed
        assert reopened.undo(work.operation_id).state == "UNDONE"
    else:
        assert settled.state == "UNDONE"
    assert not item.target.exists()
    assert item.source.read_bytes() == _NAS_FIXTURE_BYTES
    assert playlist.read_bytes() == original


@pytest.mark.parametrize("change", ["existing", "replaced", "occupied", "none"])
def test_undo_only_cleans_its_own_empty_folders(tmp_path: Path, change: str) -> None:
    from dataclasses import replace

    from beatneat.application.format_conversion_transactions import FormatConversionTransactions

    codec = FakeCodec()
    factory, root, item, transaction = _setup(
        tmp_path, "River.wav", codec, location=ConversionLocation.BESIDE
    )
    parent = tmp_path / "Player"
    parent.mkdir()
    folder = parent / "Light" / "Dawn"
    if change == "existing":
        folder.mkdir(parents=True)
    target = folder / "River.flac"
    result = transaction.execute(
        replace(item, target=target, enter_library=False),
        options=_OPTIONS,
        recovery_root=root,
        run_id="b" * 32,
        codec=codec,
        apply_tags=lambda *_: None,
    )
    assert result.state == "COMMITTED"
    if change == "occupied":
        (folder / "note").write_bytes(b"keep")
    elif change == "replaced":
        folder.rename(parent / "Moved")
        folder.mkdir()
        (parent / "Moved" / target.name).rename(target)
    restored = FormatConversionTransactions(factory).undo(result.entry_id)
    assert restored.state == "UNDONE"
    assert parent.exists() and not target.exists()
    assert folder.exists() == (change != "none")
    if change == "none":
        assert not folder.parent.exists()

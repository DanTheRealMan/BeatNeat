"""Durable compensation for interrupted leveling albums on disposable files."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from beatneat.application import format_conversion_transactions as conversion
from beatneat.application import volume_reachability
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.db.engine import SessionFactory, create_database, create_session_factory

_ALBUM = "d" * 32
_RUN = "a" * 32
_ITEMS = ("b" * 32, "c" * 32)
_ORIGINAL = b"Synthetic original audio"
_OUTPUT = b"Synthetic generated audio"


@pytest.fixture
def album(tmp_path: Path) -> Iterator[tuple[SessionFactory, Path, tuple[Path, Path]]]:
    engine = create_database(tmp_path / "synthetic.sqlite")
    sources = (tmp_path / "First.flac", tmp_path / "Second.flac")
    for source in sources:
        source.write_bytes(_ORIGINAL)
    try:
        yield create_session_factory(engine), tmp_path / "Recovery", sources
    finally:
        engine.dispose()


def _prepare(backup: Path, stage: Path) -> conversion.StageVerifier:
    assert backup.read_bytes() == _ORIGINAL
    with stage.open("xb") as destination:
        destination.write(_OUTPUT)

    def verify() -> conversion.StageAudioProof:
        assert stage.read_bytes() == _OUTPUT
        return conversion.StageAudioProof("identical_pcm", hashlib.sha256(_OUTPUT).hexdigest())

    return verify


def _register(album):
    sessions, root, sources = album
    tx = conversion.FormatConversionTransactions(sessions)
    staged = []
    for source, operation_id in zip(sources, _ITEMS, strict=True):
        work = tx.begin_leveling(
            capture_file_identity(source),
            source,
            recovery_root=root,
            run_id=_RUN,
            operation_id=operation_id,
        )
        assert isinstance(work, conversion.ConversionWork)
        staged.append(tx.stage_prepared(work, _prepare))
    assert all(stage.proof and not stage.error for stage in staged), staged
    tx.register_leveling_album(_ALBUM, _ITEMS, stages=staged)
    assert [tx.journal.entry(identifier).state for identifier in _ITEMS] == ["STAGED", "STAGED"]
    return tx, staged


@pytest.mark.parametrize("settle_sibling", [False, True])
def test_startup_rolls_back_a_partial_album_even_without_an_open_file_receipt(
    album, settle_sibling: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions, _, (first, second) = album
    tx, staged = _register(album)
    committed = tx.publish(staged[0])
    assert committed.state == "COMMITTED"
    if settle_sibling:
        assert tx.discard_prepared(staged[1], "Second track held.").state == "FAILED"
        assert tx.journal.head_entries(("STARTED", "STAGED", "UNDO_STARTED")) == ()
    assert first.read_bytes() == _OUTPUT
    assert second.read_bytes() == _ORIGINAL

    recovered = conversion.FormatConversionTransactions(sessions)
    with monkeypatch.context() as away:  # 0.8.67: a start without the drive judges nothing
        away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
        recovered.recover_pending()
    assert first.read_bytes() == _OUTPUT
    assert recovered.recover_pending() == 2
    assert first.read_bytes() == second.read_bytes() == _ORIGINAL
    (restored, held) = recovered.settle_leveling_album(_ALBUM)
    assert (restored.state, held.state) == ("UNDONE", "FAILED")
    backup = Path(restored.started["backup"])
    assert backup.read_bytes() == _ORIGINAL
    assert sorted(path.name for path in backup.parent.iterdir()) == [backup.name]
    assert not any(first.parent.glob(".convert-*"))
    assert recovered.recover_pending() == 0


def test_startup_keeps_a_fully_committed_album_and_ordinary_undo_saves_output(album) -> None:
    sessions, _, (first, second) = album
    tx, staged = _register(album)
    assert all(tx.publish(stage).state == "COMMITTED" for stage in staged)

    recovered = conversion.FormatConversionTransactions(sessions)
    assert recovered.recover_pending() == 2
    assert [first.read_bytes(), second.read_bytes()] == [_OUTPUT, _OUTPUT]
    assert recovered.recover_pending() == 0
    assert [entry.state for entry in recovered.settle_leveling_album(_ALBUM, abort=True)] == [
        "COMMITTED",
        "COMMITTED",
    ]
    undone = recovered.undo(_ITEMS[0])
    assert undone.state == "UNDONE"
    assert first.read_bytes() == _ORIGINAL
    assert second.read_bytes() == _OUTPUT
    assert Path(undone.started["backup"]).with_name("converted.flac").read_bytes() == _OUTPUT


@pytest.mark.parametrize("altered", ["output-identity", "recovery-bytes"])
def test_compensation_refuses_an_unowned_generated_output_or_changed_backup(
    album, altered: str
) -> None:
    _, _, (first, second) = album
    tx, staged = _register(album)
    committed = tx.publish(staged[0])
    assert committed.state == "COMMITTED"
    if altered == "output-identity":
        # Allocate the identical replacement while the first file still owns its inode.
        unknown = first.with_name("Unrelated.flac")
        unknown.write_bytes(_OUTPUT)
        unknown.replace(first)
    else:
        Path(committed.started["backup"]).write_bytes(b"Changed original recovery bytes")
    before = first.stat()

    refused, held = tx.settle_leveling_album(_ALBUM, abort=True)

    assert (refused.state, held.state) == ("UNDO_FAILED", "FAILED")
    assert first.stat().st_ino == before.st_ino
    assert first.read_bytes() == _OUTPUT
    assert second.read_bytes() == _ORIGINAL


def test_startup_continues_compensation_after_generated_output_was_removed(
    album, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions, _, (first, second) = album
    tx, staged = _register(album)
    assert tx.publish(staged[0]).state == "COMMITTED"
    restore = conversion._restore

    class Interrupted(BaseException):
        pass

    def interrupted_restore(paths, _operation_id, _expected):
        assert paths.source == first and not first.exists()
        raise Interrupted

    monkeypatch.setattr(conversion, "_restore", interrupted_restore)
    with pytest.raises(Interrupted):
        tx.settle_leveling_album(_ALBUM, abort=True)
    assert tx.journal.entry(_ITEMS[0]).state == "UNDO_STARTED"
    assert not first.exists()
    monkeypatch.setattr(conversion, "_restore", restore)

    recovered = conversion.FormatConversionTransactions(sessions)
    assert recovered.recover_pending() == 2
    assert first.read_bytes() == second.read_bytes() == _ORIGINAL
    assert recovered.journal.entry(_ITEMS[0]).state == "UNDONE"


def test_registered_album_receipts_cannot_be_rebound_or_deleted(album) -> None:
    sessions, _, _ = album
    tx, staged = _register(album)
    tx.register_leveling_album(_ALBUM, _ITEMS, stages=staged)
    with pytest.raises(ValueError, match="different"):
        tx.register_leveling_album(_ALBUM, _ITEMS[::-1], stages=staged[::-1])
    with sessions.begin() as session, pytest.raises(DBAPIError, match="immutable"):
        session.execute(text("UPDATE audio_leveling_album_batches SET operation_ids = '[]'"))
    with sessions.begin() as session, pytest.raises(DBAPIError, match="cannot be deleted"):
        session.execute(text("DELETE FROM audio_leveling_album_batches"))
    with sessions.begin() as session, pytest.raises(DBAPIError, match="immutable"):
        session.execute(text("UPDATE audio_leveling_album_batches SET state = 'complete'"))
    with sessions.begin() as session, pytest.raises(DBAPIError, match="distinct pending receipts"):
        session.execute(
            text(
                "INSERT INTO audio_leveling_album_batches "
                "(album_id, run_id, operation_ids, state) VALUES (:id, :run, :items, 'pending')"
            ),
            {"id": "e" * 32, "run": _RUN, "items": json.dumps(_ITEMS)},
        )


def test_a_journaled_stage_cannot_be_published_or_discarded_with_different_proof(album) -> None:
    _, _, (first, second) = album
    tx, staged = _register(album)
    proof = staged[0].proof
    assert proof is not None
    changed = replace(staged[0], proof={**proof, "sha256": "0" * 64})

    with pytest.raises(ValueError, match="proof changed"):
        tx.publish(changed)
    with pytest.raises(ValueError, match="proof changed"):
        tx.discard_prepared(changed, "Changed proof.")

    assert first.read_bytes() == second.read_bytes() == _ORIGINAL
    assert [entry.state for entry in tx.settle_leveling_album(_ALBUM, abort=True)] == [
        "FAILED",
        "FAILED",
    ]

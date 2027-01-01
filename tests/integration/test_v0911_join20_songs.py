"""A long scan can reach a song after the initial recovery pass."""

import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2
from tests.integration.test_file_projection import _setup

from beatneat.application.file_projection import FileProjectionError, FileProjectionService
from beatneat.application.mutation_plan import MutationAuthorization
from beatneat.application.scan_service import ScanService
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import OperationScope


@pytest.mark.parametrize("outside", [False, True])
def test_review_write_finishes_before_rescan_unless_bytes_changed(
    tmp_path: Path, monkeypatch, outside
):
    setup = _setup(tmp_path, moved=False)
    path = setup.source
    before = path.read_bytes()
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, False, setup.candidate_id
        ),
    )
    if outside:
        written = path.stat()
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["Different title"]))
        tags.save(path)
        assert path.stat().st_size == written.st_size
        os.utime(path, ns=(written.st_atime_ns, written.st_mtime_ns))
    scan = ScanService(setup.session_factory, inspector=inspect_mp3)
    monkeypatch.setattr(scan, "_recover_before_scan", lambda *args, **kwargs: None)
    result = scan.scan(OperationScope(roots=(), selected_files=(path,)))
    assert result.errors == 0
    projection = FileProjectionService(session_factory=setup.session_factory)
    if outside:
        with setup.session_factory() as session:
            assert InventoryRepository(session).get_by_path(path).title == "Different title"
        with pytest.raises(FileProjectionError):
            projection.project(receipt.operation_id)
        return
    projection.project(receipt.operation_id)
    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        assert InventoryRepository(session).get_by_path(path).title == "Projected title"
    projection.project(setup.executor.undo(receipt).operation_id)
    assert path.read_bytes() == before

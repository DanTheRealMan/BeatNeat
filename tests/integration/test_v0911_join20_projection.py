"""A scan never takes over a projection in progress, even from another service."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from tests.integration.test_artwork_projection import _PNG, _prepared
from tests.integration.test_file_projection import _setup

from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.mutation_plan import MutationAuthorization
from beatneat.audio.id3_writer import EmbeddedArtwork


@pytest.mark.parametrize("cover", [False, True])
def test_scan_skips_busy_song_and_a_late_call_is_harmless(tmp_path: Path, cover, monkeypatch):
    if cover:
        path, factory, store, executor, provenance, authorization = _prepared(tmp_path)
        receipt = executor.apply(
            source=path,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )
        service = ArtworkProjectionService
        events = store.list_events
    else:
        setup = _setup(tmp_path, moved=False)
        receipt = setup.executor.apply(
            manifest=setup.manifest,
            authorization=MutationAuthorization(
                setup.manifest.manifest_id, True, False, setup.candidate_id
            ),
        )
        factory = setup.session_factory
        service = FileProjectionService
        events = setup.store.load_transaction

    owner = service(session_factory=factory)
    scan = service(session_factory=factory)
    original = owner._project_atomically
    entered, resume = Event(), Event()

    def pause(event):
        entered.set()
        assert resume.wait(10)
        original(event)

    monkeypatch.setattr(owner, "_project_atomically", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(owner.project, receipt.operation_id)
        try:
            assert entered.wait(5)
            summary = pool.submit(scan.recover_pending, includes=lambda _: True).result(timeout=5)
            assert summary.completed == summary.failed == 0
            assert events(receipt.operation_id)[-1].event_type == "PROJECTION_INTENT"
        finally:
            resume.set()
        writing.result(timeout=5)
    scan.project(receipt.operation_id)
    assert [e.event_type for e in events(receipt.operation_id)].count("COMMITTED") == 1

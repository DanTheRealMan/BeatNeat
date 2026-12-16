"""Deterministic terminal-signal tests for artwork workers."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.ui.artwork_search_panel import ArtworkSearchProgressPanel
from beatneat.ui.background_workers import (
    ArtworkFullImageWorker,
    ArtworkMutationWorker,
    ArtworkRequestToken,
    CoverArtMetadataWorker,
    FileMutationWorker,
    ScanCancellationToken,
)

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_artwork_progress_restyle_is_deferred_and_coalesced(qtbot: object) -> None:
    panel = ArtworkSearchProgressPanel()
    qtbot.addWidget(panel)  # type: ignore[attr-defined]
    row = panel._rows["providers"]

    row.update_state("Searching", "active")
    row.update_state("Completed", "complete")

    assert row.property("stageState") == "complete"
    assert row.marker.property("stageState") == "complete"
    assert row.status.text() == "Completed"
    assert row._style_refresh.isActive()
    qtbot.waitUntil(lambda: not row._style_refresh.isActive(), timeout=1_000)  # type: ignore[attr-defined]


def _context(tmp_path: Path) -> tuple[ArtworkDiscovery, ArtworkCandidate, ArtworkRequestToken]:
    image = CoverArtImage(
        image_id=1,
        image_url="https://archive.org/front.png",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )
    candidate = ArtworkCandidate(image=image, thumbnail=None)
    discovery = ArtworkDiscovery(
        release=CoverArtRelease(
            release_id="11111111-1111-4111-8111-111111111111",
            images=(image,),
            retrieved_at=datetime(2026, 7, 29, tzinfo=UTC),
            from_cache=False,
        ),
        candidates=(candidate,),
        context_id="candidate-1",
    )
    request = ArtworkRequestToken(
        generation=1,
        operation="discovery",
        review_path=tmp_path / "song.mp3",
        review_candidate_id="candidate-1",
        release_id=discovery.release.release_id,
    )
    return discovery, candidate, request


class _SuccessService:
    def __init__(
        self,
        discovery: ArtworkDiscovery,
        result: ArtworkImageBytes,
        cancellation: ScanCancellationToken | None = None,
    ) -> None:
        self.discovery = discovery
        self.result = result
        self.cancellation = cancellation

    def discover(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        if self.cancellation is not None:
            self.cancellation.request_cancel()
        return self.discovery

    def fetch_full_resolution(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        if self.cancellation is not None:
            self.cancellation.request_cancel()
        return self.result


class _FailureService(_SuccessService):
    def discover(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        if self.cancellation is not None:
            self.cancellation.request_cancel()
        raise RuntimeError("provider failed")

    def fetch_full_resolution(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        if self.cancellation is not None:
            self.cancellation.request_cancel()
        raise RuntimeError("image failed")


def _image_result(candidate: ArtworkCandidate) -> ArtworkImageBytes:
    return ArtworkImageBytes(
        url=candidate.image.image_url,
        content_type="image/png",
        data=_PNG,
        width=1,
        height=1,
        final_url=candidate.image.image_url,
    )


def _metadata_worker(
    service: object,
    discovery: ArtworkDiscovery,
    request: ArtworkRequestToken,
    cancellation: ScanCancellationToken,
) -> CoverArtMetadataWorker:
    return CoverArtMetadataWorker(
        lambda: service,  # type: ignore[return-value]
        discovery.release.release_id,
        artist="Artist",
        album="Album",
        title="Title",
        context_id="candidate-1",
        release_group_id=None,
        alternate_release_ids=(),
        request_token=request,
        cancellation_token=cancellation,
    )


def test_metadata_worker_terminal_paths(qtbot: object, tmp_path: Path) -> None:
    del qtbot
    discovery, candidate, request = _context(tmp_path)
    image_result = _image_result(candidate)

    terminals: list[str] = []
    worker = _metadata_worker(
        _SuccessService(discovery, image_result), discovery, request, ScanCancellationToken()
    )
    worker.finished.connect(lambda *_args: terminals.append("finished"))
    worker.failed.connect(lambda *_args: terminals.append("failed"))
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["finished"]

    terminals.clear()
    worker = _metadata_worker(
        _FailureService(discovery, image_result), discovery, request, ScanCancellationToken()
    )
    worker.failed.connect(lambda *_args: terminals.append("failed"))
    worker.run()
    assert terminals == ["failed"]

    pre_cancelled = ScanCancellationToken()
    pre_cancelled.request_cancel()
    terminals.clear()
    worker = _metadata_worker(
        _SuccessService(discovery, image_result), discovery, request, pre_cancelled
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]

    cancel_after = ScanCancellationToken()
    terminals.clear()
    worker = _metadata_worker(
        _SuccessService(discovery, image_result, cancel_after),
        discovery,
        request,
        cancel_after,
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]

    cancel_during_failure = ScanCancellationToken()
    terminals.clear()
    worker = _metadata_worker(
        _FailureService(discovery, image_result, cancel_during_failure),
        discovery,
        request,
        cancel_during_failure,
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]


def test_full_image_worker_terminal_paths(qtbot: object, tmp_path: Path) -> None:
    del qtbot
    discovery, candidate, request = _context(tmp_path)
    image_result = _image_result(candidate)

    terminals: list[str] = []
    worker = ArtworkFullImageWorker(
        lambda: _SuccessService(discovery, image_result),
        discovery,
        candidate,
        request,
        ScanCancellationToken(),
    )
    worker.finished.connect(lambda *_args: terminals.append("finished"))
    worker.failed.connect(lambda *_args: terminals.append("failed"))
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["finished"]

    terminals.clear()
    worker = ArtworkFullImageWorker(
        lambda: _FailureService(discovery, image_result),
        discovery,
        candidate,
        request,
        ScanCancellationToken(),
    )
    worker.failed.connect(lambda *_args: terminals.append("failed"))
    worker.run()
    assert terminals == ["failed"]

    pre_cancelled = ScanCancellationToken()
    pre_cancelled.request_cancel()
    terminals.clear()
    worker = ArtworkFullImageWorker(
        lambda: _SuccessService(discovery, image_result),
        discovery,
        candidate,
        request,
        pre_cancelled,
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]

    cancel_after = ScanCancellationToken()
    terminals.clear()
    worker = ArtworkFullImageWorker(
        lambda: _SuccessService(discovery, image_result, cancel_after),
        discovery,
        candidate,
        request,
        cancel_after,
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]

    cancel_during_failure = ScanCancellationToken()
    terminals.clear()
    worker = ArtworkFullImageWorker(
        lambda: _FailureService(discovery, image_result, cancel_during_failure),
        discovery,
        candidate,
        request,
        cancel_during_failure,
    )
    worker.cancelled.connect(lambda *_args: terminals.append("cancelled"))
    worker.run()
    assert terminals == ["cancelled"]


def test_artwork_workers_forward_cancellation_to_concrete_discovery_service(
    qtbot: object, tmp_path: Path
) -> None:
    del qtbot
    discovery, candidate, request = _context(tmp_path)
    image_result = _image_result(candidate)
    callbacks: list[object] = []

    class ConcreteService(ArtworkDiscoveryService):
        def __init__(self) -> None:
            pass

        def discover(self, *_args, is_cancelled=None, **_kwargs):  # type: ignore[no-untyped-def]
            callbacks.append(is_cancelled)
            return discovery

        def fetch_full_resolution(self, *_args, is_cancelled=None, **_kwargs):  # type: ignore[no-untyped-def]
            callbacks.append(is_cancelled)
            return image_result

    service = ConcreteService()
    metadata = _metadata_worker(service, discovery, request, ScanCancellationToken())
    metadata.run()
    full = ArtworkFullImageWorker(
        lambda: service,
        discovery,
        candidate,
        request,
        ScanCancellationToken(),
    )
    full.run()

    assert len(callbacks) == 2
    assert all(callable(callback) for callback in callbacks)


def test_mutation_workers_emit_success_and_sanitized_failure(qtbot: object) -> None:
    del qtbot
    terminals: list[tuple[str, object]] = []
    artwork = ArtworkMutationWorker(lambda: None)
    artwork.finished.connect(lambda result: terminals.append(("finished", result)))
    artwork.run()

    def fail_artwork() -> None:
        raise RuntimeError("artwork failed")

    artwork = ArtworkMutationWorker(fail_artwork)
    artwork.failed.connect(lambda message: terminals.append(("failed", message)))
    artwork.run()

    file_worker = FileMutationWorker(lambda: None)
    file_worker.finished.connect(lambda result: terminals.append(("finished", result)))
    file_worker.run()

    def fail_file() -> None:
        raise RuntimeError("file failed")

    file_worker = FileMutationWorker(fail_file)
    file_worker.failed.connect(lambda message: terminals.append(("failed", message)))
    file_worker.run()

    assert terminals == [
        ("finished", None),
        ("failed", "artwork failed"),
        ("finished", None),
        ("failed", "file failed"),
    ]

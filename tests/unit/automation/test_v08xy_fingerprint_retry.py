"""Fingerprint failures made by an older engine are retried once (0.8.x, unreleased; part Y2).

Example: 272 never-identified files had failed fingerprints; 210 of the 241
retried fingerprinted with today's chain. Their failures predated the error-tolerant decode and
nothing retried them; the identification driver then failed them "Identification requires a
current fingerprint". Every attempt now records ``FINGERPRINT_ENGINE_VERSION`` (migration 0090);
a failure from an older engine (or none recorded) is retried once by
``library.fingerprint.missing``, ``library.identify`` and ``library.process``; a failure on the
current engine is not. A fake fpcalc and a temporary library only.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from sqlalchemy import update
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track as _rush_track

from beatneat.application.fingerprint_service import (
    FINGERPRINT_ENGINE_VERSION,
    FingerprintService,
    is_outdated_failure,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.audio.fingerprint import (
    FingerprintAvailability,
    FingerprintDecodeError,
    FingerprintResult,
)
from beatneat.audio.unreadable_audio import FailureClass
from beatneat.automation import fingerprint_runs
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.pipeline import FingerprintState


def _track(path: Path, **options: Any) -> Path:
    """A synthetic MP3 tagged with generic names only."""

    options.setdefault("artist", "Your Artist")
    options.setdefault("album", "Your Album")
    options.setdefault("album_artist", "Your Artist")
    return _rush_track(path, **options)


class _Fpcalc:
    """A fake fpcalc: fails the files named in ``failing``, fingerprints the rest."""

    calls: ClassVar[list[str]] = []
    failing: ClassVar[set[str]] = set()

    def __init__(self, **_kwargs: Any) -> None:
        self.decode_fallback = False
        self.ffmpeg_executable = ""

    def availability(self) -> FingerprintAvailability:
        return FingerprintAvailability(available=True, executable="fpcalc", reason="")

    def fingerprint(self, path: Path) -> FingerprintResult:
        _Fpcalc.calls.append(str(path))
        if str(path) in _Fpcalc.failing:
            raise FingerprintDecodeError("ERROR: Not enough audio data")
        digest = hashlib.sha256(str(path).encode()).hexdigest()[:24]
        return FingerprintResult(fingerprint=f"AQAD{digest}", duration_seconds=12.0)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = [
        _track(music / "Your Artist" / f"0{n} Song {n}.mp3", title=f"Song {n}", number=n)
        for n in (1, 2, 3)
    ]
    service.add_root(music)
    service.scan(roots=[music])
    _Fpcalc.calls = []
    _Fpcalc.failing = set()
    monkeypatch.setattr(fingerprint_runs, "ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr(service_module, "ChromaprintAdapter", _Fpcalc)
    try:
        yield service, files
    finally:
        service.close()


def _fail(service: AutomationService, path: Path, *, engine: int | None) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.normalized_path == normalize_path(path))
            .values(
                fingerprint_state="failed",
                fingerprint_engine_version=engine,
                unresolved_reason="ERROR: Error reading from the audio source",
            )
        )


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        return InventoryRepository(session).get_by_path(path)


def test_a_failure_records_the_engine_and_why(library: Any) -> None:
    service, files = library
    _Fpcalc.failing = {str(files[0])}
    classified: list[tuple[str, float | None, str]] = []

    def classifier(path: Path, duration: float | None, reason: str) -> FailureClass:
        classified.append((str(path), duration, reason))
        return FailureClass("mostly_undecodable", 0.25, "short_decode")

    processor = FingerprintService(service.session_factory, _Fpcalc(), classifier=classifier)
    failed = processor.fingerprint_file(files[0])
    ready = processor.fingerprint_file(files[1])

    assert failed.fingerprint_state is FingerprintState.FAILED
    assert failed.fingerprint_engine_version == FINGERPRINT_ENGINE_VERSION
    assert (failed.fingerprint_failure_kind, failed.fingerprint_decoded_share) == (
        "mostly_undecodable",
        0.25,
    )
    assert classified and "Not enough audio data" in classified[0][2]
    assert ready.fingerprint_state is FingerprintState.READY
    assert ready.fingerprint_engine_version == FINGERPRINT_ENGINE_VERSION
    assert ready.fingerprint_failure_kind is None
    assert not is_outdated_failure(failed)


def test_the_missing_run_retries_an_older_failure_once_and_never_a_current_one(
    library: Any,
) -> None:
    service, files = library
    service.fingerprint_missing()  # every file fingerprinted
    _fail(service, files[0], engine=None)  # before migration 0090: older
    _fail(service, files[1], engine=FINGERPRINT_ENGINE_VERSION)  # this engine already failed it
    _Fpcalc.calls = []

    counted = service.invoke("library.fingerprint.missing", {"count_only": True})
    assert counted["selected"] == 1 and counted["outdated_failures"] == 1
    assert counted["retry_outdated"] is True

    result = service.fingerprint_missing()

    assert _Fpcalc.calls == [str(files[0])]
    assert result["fingerprinted"] == 1
    retried = _record(service, files[0])
    assert retried.fingerprint_state is FingerprintState.READY
    assert retried.fingerprint_engine_version == FINGERPRINT_ENGINE_VERSION
    # The current-engine failure stays failed; a second run finds nothing to retry.
    assert _record(service, files[1]).fingerprint_state is FingerprintState.FAILED
    assert service.fingerprint_missing()["selected"] == 0


def test_a_retry_that_fails_again_records_the_current_engine_and_stops(library: Any) -> None:
    service, files = library
    service.fingerprint_missing()
    _fail(service, files[0], engine=1)
    _Fpcalc.failing = {str(files[0])}

    first = service.fingerprint_missing()
    second = service.fingerprint_missing()

    assert first["selected"] == 1 and first["by_state"] == {"failed": 1}
    assert first["failures"][0]["path"] == str(files[0])
    assert _record(service, files[0]).fingerprint_engine_version == FINGERPRINT_ENGINE_VERSION
    assert second["selected"] == 0  # not retried in a loop


def test_ask_and_off_leave_older_failures_until_asked(library: Any) -> None:
    service, files = library
    service.fingerprint_missing()
    _fail(service, files[0], engine=None)
    service.update_settings({"fingerprint_retry_outdated_failures": "ask"})

    assert service.fingerprint_missing(count_only=True)["selected"] == 0
    asked = service.invoke(
        "library.fingerprint.missing", {"count_only": True, "retry_outdated": True}
    )
    assert asked["selected"] == 1
    service.update_settings({"fingerprint_retry_outdated_failures": "off"})
    assert service.fingerprint_missing(count_only=True)["selected"] == 0


def test_identify_fingerprints_an_older_failure_first(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, files = library
    service.fingerprint_missing()
    _fail(service, files[0], engine=None)
    researched: list[tuple[str, str | None]] = []

    class _Identification:
        def identify(self, path: Path, **_kwargs: Any) -> dict[str, Any]:
            record = _record(service, path)
            researched.append((str(path), record.fingerprint))
            return {"source_path": str(path), "disposition": "no_match"}

    monkeypatch.setattr(
        service_module, "create_identification_service", lambda *_args: _Identification()
    )
    _Fpcalc.calls = []

    result = service.identify([files[0]])

    assert _Fpcalc.calls == [str(files[0])]
    assert researched and researched[0][1] is not None  # it had a fingerprint by then
    assert result["refingerprinted_outdated"]["count"] == 1
    assert result["refingerprinted_outdated"]["fingerprinted"] == 1
    # A current-engine failure is not fingerprinted again by identify.
    _fail(service, files[1], engine=FINGERPRINT_ENGINE_VERSION)
    _Fpcalc.calls = []
    again = service.identify([files[1]])
    assert _Fpcalc.calls == [] and "refingerprinted_outdated" not in again


def test_process_fingerprints_an_anchored_older_failure_again() -> None:
    anchored = SimpleNamespace(
        fingerprint_state=FingerprintState.FAILED,
        current_fingerprint_id=7,
        fingerprint_engine_version=None,
    )
    current = SimpleNamespace(
        fingerprint_state=FingerprintState.FAILED,
        current_fingerprint_id=7,
        fingerprint_engine_version=FINGERPRINT_ENGINE_VERSION,
    )

    def due(record: Any, retry: bool) -> bool:
        service = object.__new__(LibraryProcessingService)
        service._retry_outdated_fingerprints = retry  # type: ignore[attr-defined]
        service._decision_closes_research = lambda _record: False  # type: ignore[method-assign]
        return service._fingerprint_due(record)

    assert due(anchored, True) is True
    assert due(anchored, False) is False  # ask / off: the anchor keeps it researchable
    assert due(current, True) is False

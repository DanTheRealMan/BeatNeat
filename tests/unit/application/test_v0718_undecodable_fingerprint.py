"""v0.7.18: fingerprint an fpcalc-undecodable MP3 through a temporary repaired copy, or research it
from tags, filename and duration; the source file is never modified by research."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

import beatneat.application.library_processing as processing_module
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.fingerprint_service import (
    FingerprintService,
    has_unavailable_fingerprint_anchor,
)
from beatneat.application.identification_service import IdentificationService
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.truncated_frame_repair import (
    locate_complete_frames,
    locate_truncated_final_frame,
)
from beatneat.audio.fingerprint import (
    FingerprintAvailability,
    FingerprintDecodeError,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    ReviewState,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

# MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417-byte frames.
_FRAME = bytes.fromhex("fffb9000") + bytes(413)
_ID3V2 = b"ID3\x04\x00\x00" + bytes((0, 0, 0, 20)) + bytes(20)
_ID3V1 = b"TAG" + bytes(125)
# A stray Lyrics3 block inside the stream, holding one lone frame-like header (not a real run).
_STRAY = b"LYRICSBEGIN" + b"Hold on my heart " * 40 + bytes.fromhex("fffb9000") + b"LYRICS200"
_DECODE_ERROR = (
    "ERROR: Error reading from the audio source (Invalid data found when processing input)"
)


def _damaged_mp3() -> bytes:
    """Tags, 300 frames, a stray block, 400 frames, a truncated final frame, an ID3v1 tag."""

    return _ID3V2 + _FRAME * 300 + _STRAY + _FRAME * 400 + _FRAME[:150] + _ID3V1


def test_complete_frames_skip_the_stray_block_and_the_truncated_final_frame() -> None:
    data = _damaged_mp3()

    plan = locate_complete_frames(data)

    assert plan is not None
    first = len(_ID3V2)
    second = first + 300 * 417 + len(_STRAY)
    assert plan.segments == ((first, first + 300 * 417), (second, second + 400 * 417))
    assert plan.dropped_bytes == len(_STRAY) + 150
    assert plan.truncated_final_frame
    copy = b"".join(data[start:end] for start, end in plan.segments)
    assert copy == _FRAME * 700
    assert locate_truncated_final_frame(copy) is None


def test_a_clean_stream_needs_no_repaired_copy() -> None:
    plan = locate_complete_frames(_ID3V2 + _FRAME * 50 + _ID3V1)

    assert plan is not None
    assert plan.dropped_bytes == 0 and not plan.truncated_final_frame
    assert plan.segments == ((len(_ID3V2), len(_ID3V2) + 50 * 417),)
    assert locate_complete_frames(b"not audio at all " * 100) is None
    assert locate_complete_frames(b"") is None


def _library(
    tmp_path: Path,
    data: bytes,
    *,
    name: str = "Genesis - Hold On My Heart.mp3",
    duration: float | None = 208.0,
    inspected: bool = True,
) -> tuple[SessionFactory, Path]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / name
    song.write_bytes(data)
    source = song.stat()
    with session_factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=song,
            size_bytes=source.st_size,
            modified_time_ns=source.st_mtime_ns,
            status="ok",
        )
        if inspected:
            repository.mark_inspected(
                path=song,
                status="ok",
                error_message=None,
                title="Hold On My Heart",
                artist="Genesis",
                album="Billboard Top 100 of 1992",
                album_artist=None,
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=1992,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=duration,
                bitrate=128000,
                sample_rate=44100,
                channels=2,
            )
        session.commit()
    return session_factory, song


class _Adapter:
    """fpcalc double: the source fails to decode; a temporary copy returns ``copy_result``."""

    def __init__(
        self,
        source: Path,
        copy_result: FingerprintResult | Exception | None = None,
        *,
        source_error: Exception | None = None,
    ) -> None:
        self.source = source
        self.copy_result = copy_result or FingerprintDecodeError("copy failed too")
        self.source_error = source_error or FingerprintDecodeError(_DECODE_ERROR)
        self.calls: list[Path] = []
        self.copies: list[bytes] = []

    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "fpcalc", "available")

    def fingerprint(self, path: Path) -> FingerprintResult:
        self.calls.append(path)
        if path == self.source:
            raise self.source_error
        assert path.parent == Path(tempfile.gettempdir())
        assert path.name.startswith("mp3-cleaner-fingerprint-") and path.suffix == ".mp3"
        self.copies.append(path.read_bytes())
        if isinstance(self.copy_result, Exception):
            raise self.copy_result
        return self.copy_result


@pytest.fixture
def temporary_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Route the system temporary directory to an isolated folder the test can inspect."""

    folder = tmp_path / "system-temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _source_identity(path: Path) -> tuple[bytes, int, int]:
    stat_result = path.stat()
    return path.read_bytes(), stat_result.st_size, stat_result.st_mtime_ns


def test_decode_failure_fingerprints_a_temporary_repaired_copy_and_leaves_the_source(
    tmp_path: Path, temporary_directory: Path
) -> None:
    session_factory, song = _library(tmp_path, _damaged_mp3())
    before = _source_identity(song)
    adapter = _Adapter(song, FingerprintResult("AQAD-repaired-copy", 18.3))

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.READY
    assert result.fingerprint == "AQAD-repaired-copy"
    assert result.identification_state is IdentificationState.NOT_STARTED
    assert adapter.calls[0] == song and len(adapter.calls) == 2
    assert adapter.copies == [_FRAME * 700]  # only complete frames; no tags, stray or partial
    assert not adapter.calls[1].exists()
    assert list(temporary_directory.iterdir()) == []
    assert _source_identity(song) == before  # bytes, size and mtime unchanged


def test_a_failing_repaired_copy_keeps_the_fingerprint_failed_but_researchable(
    tmp_path: Path, temporary_directory: Path
) -> None:
    session_factory, song = _library(tmp_path, _damaged_mp3())
    before = _source_identity(song)
    adapter = _Adapter(song, FingerprintDecodeError("ERROR: Error decoding audio frame"))

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.FAILED
    assert result.fingerprint is None and result.current_fingerprint_id is not None
    assert has_unavailable_fingerprint_anchor(result)
    assert result.identification_state is IdentificationState.NOT_STARTED
    assert result.review_state is ReviewState.NOT_READY
    reason = result.unresolved_reason or ""
    assert reason.startswith(_DECODE_ERROR)
    assert "temporary copy" in reason and "Error decoding audio frame" in reason
    with session_factory() as session:
        algorithm = session.execute(text("select algorithm from fingerprints")).scalar_one()
        stored = IdentificationWorkRepository(session).unavailable_fingerprint_reason(
            result.current_fingerprint_id
        )
    assert algorithm == "unavailable"
    assert stored == reason
    assert list(temporary_directory.iterdir()) == []
    assert _source_identity(song) == before


def test_an_unrepairable_decode_failure_is_anchored_without_a_copy(
    tmp_path: Path, temporary_directory: Path
) -> None:
    session_factory, song = _library(tmp_path, _ID3V2 + _FRAME * 50 + _ID3V1)
    adapter = _Adapter(song)

    service = FingerprintService(session_factory, adapter)
    first = service.fingerprint_file(song)
    again = service.fingerprint_file(song)

    assert adapter.calls == [song, song]  # nothing to drop: no temporary copy was made
    assert has_unavailable_fingerprint_anchor(first)
    assert first.unresolved_reason == _DECODE_ERROR
    assert again.current_fingerprint_id == first.current_fingerprint_id  # one anchor per source
    assert list(temporary_directory.iterdir()) == []


def test_no_copy_is_made_when_it_would_drop_a_tenth_of_the_audio(
    tmp_path: Path, temporary_directory: Path
) -> None:
    stray = b"APPENDED BLOCK " * 1000  # 15 kB against 40 kB of frames
    session_factory, song = _library(tmp_path, _FRAME * 50 + stray + _FRAME * 50)
    adapter = _Adapter(song)

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert adapter.calls == [song]  # the copy would not represent the whole track
    assert has_unavailable_fingerprint_anchor(result)
    assert list(temporary_directory.iterdir()) == []


def test_an_undecodable_m4a_is_researchable_without_a_copy(
    tmp_path: Path, temporary_directory: Path
) -> None:
    session_factory, song = _library(
        tmp_path, b"\x00\x00\x00\x20ftypM4A " + bytes(64), name="x.m4a"
    )
    adapter = _Adapter(song)

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert adapter.calls == [song]
    assert has_unavailable_fingerprint_anchor(result)
    assert list(temporary_directory.iterdir()) == []


@pytest.mark.parametrize("case", ["not_inspected", "no_duration", "empty", "missing"])
def test_unreadable_or_uninspected_sources_stay_blocked(
    tmp_path: Path, temporary_directory: Path, case: str
) -> None:
    session_factory, song = _library(
        tmp_path,
        b"" if case == "empty" else _damaged_mp3(),
        inspected=case != "not_inspected",
        duration=None if case == "no_duration" else 208.0,
    )
    adapter = _Adapter(song)
    if case == "missing":
        original = adapter.fingerprint

        def vanish(path: Path) -> FingerprintResult:
            path.unlink()
            return original(path)

        adapter.fingerprint = vanish  # type: ignore[method-assign]

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert result.fingerprint_state is FingerprintState.FAILED
    assert result.identification_state is IdentificationState.BLOCKED
    assert result.current_fingerprint_id is None
    assert not has_unavailable_fingerprint_anchor(result)
    assert (result.unresolved_reason or "").startswith(_DECODE_ERROR)
    if case in {"not_inspected", "no_duration"}:
        assert len(adapter.calls) == 2  # the copy was tried and failed; no text evidence
    assert list(temporary_directory.iterdir()) == []


def test_a_timeout_is_not_treated_as_a_decode_failure(
    tmp_path: Path, temporary_directory: Path
) -> None:
    session_factory, song = _library(tmp_path, _damaged_mp3())
    adapter = _Adapter(
        song, source_error=FingerprintGenerationError("Chromaprint timed out after 120 seconds.")
    )

    result = FingerprintService(session_factory, adapter).fingerprint_file(song)

    assert adapter.calls == [song]
    assert result.fingerprint_state is FingerprintState.FAILED
    assert result.identification_state is IdentificationState.BLOCKED
    assert not has_unavailable_fingerprint_anchor(result)


class _MusicBrainz:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.searches: list[tuple[str, str | None]] = []

    def search_recordings(
        self, *, title: str, artist: str | None = None, **_kwargs: object
    ) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches.append((title, artist))
        return (
            MusicBrainzSearchHit(
                recording_id="12345678-1234-4234-9234-123456789abc",
                title="Hold On My Heart",
                artist_credit="Genesis",
                duration_ms=208000,
                score=0.98,
                retrieved_at=self.now,
                from_cache=False,
            ),
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Hold On My Heart",
            artist_credit="Genesis",
            duration_ms=208000,
            releases=(
                MusicBrainzRelease(
                    release_id="87654321-4321-4321-8321-cba987654321",
                    title="We Can't Dance",
                    date="1991-10-28",
                    country="GB",
                    status="Official",
                    release_group_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                    release_group_title="We Can't Dance",
                    release_group_first_release_date="1991-10-28",
                    secondary_types=(),
                    primary_type="Album",
                ),
            ),
            retrieved_at=self.now,
            from_cache=False,
        )


def test_deep_research_identifies_an_anchored_track_from_tags_filename_and_duration(
    tmp_path: Path, temporary_directory: Path
) -> None:
    now = datetime(2026, 9, 28, tzinfo=UTC)
    session_factory, song = _library(tmp_path, _damaged_mp3())
    before = _source_identity(song)
    anchored = FingerprintService(session_factory, _Adapter(song)).fingerprint_file(song)
    assert has_unavailable_fingerprint_anchor(anchored)
    with pytest.raises(ValueError, match="requires a current fingerprint"):
        # No acoustic fingerprint exists, so no AcoustID lookup can be made.
        IdentificationService(
            session_factory=session_factory,
            acoustid=None,  # type: ignore[arg-type]
            musicbrainz=None,  # type: ignore[arg-type]
            now=lambda: now,
        ).identify(song)
    provider = _MusicBrainz(now)

    outcome = DeepResearchService(
        session_factory=session_factory, musicbrainz=provider, now=lambda: now
    ).identify(song)

    assert outcome.disposition == "review_required" and outcome.candidate_count >= 1
    assert provider.searches[0] == ("Hold On My Heart", "Genesis")
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
    assert record is not None
    assert record.fingerprint_state is FingerprintState.FAILED  # the fingerprint stays failed
    assert record.review_state is ReviewState.REQUIRED
    note = record.unresolved_reason or ""
    assert f"No audio fingerprint was available (fpcalc: {_DECODE_ERROR}" in note
    assert "researched from tags, filename and duration only" in outcome.summary
    assert _source_identity(song) == before


def _record(path: Path, state: FingerprintState, fingerprint_id: int | None) -> SimpleNamespace:
    return SimpleNamespace(
        path=path,
        current_fingerprint_id=fingerprint_id,
        fingerprint_state=state,
        identification_state=IdentificationState.NOT_STARTED,
        review_state=ReviewState.NOT_READY,
        confidence_score=None,
        candidate_count=0,
        artwork_count=0,
        album=None,
    )


def test_library_processing_researches_anchored_tracks_without_refingerprinting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    anchored = (tmp_path / "anchored.mp3").absolute()
    blocked = (tmp_path / "blocked.mp3").absolute()
    records = {
        anchored: _record(anchored, FingerprintState.FAILED, 41),
        blocked: _record(blocked, FingerprintState.FAILED, None),
    }
    fingerprinted: list[Path] = []
    identified: list[Path] = []
    researched: list[Path] = []

    def fingerprint_file(path: Path) -> SimpleNamespace:
        fingerprinted.append(path)
        return records[path]

    def processor(calls: list[Path]) -> SimpleNamespace:
        def identify(path: Path, **_kwargs: object) -> SimpleNamespace:
            calls.append(path)
            return SimpleNamespace()

        return SimpleNamespace(identify=identify)

    class Audit:
        def __init__(self, _session_factory: object) -> None:
            pass

        @staticmethod
        def audit(selected: object, _cancellation: object, **_kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(results=tuple(selected), cancelled=False)  # type: ignore[call-overload]

    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=SimpleNamespace(fingerprint_file=fingerprint_file),  # type: ignore[arg-type]
        identification_factory=lambda: processor(identified),  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: processor(researched),  # type: ignore[arg-type,return-value]
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", Audit)
    monkeypatch.setattr(service, "_record", lambda path: records[path])
    monkeypatch.setattr(service, "_records", lambda paths: tuple(records[path] for path in paths))
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    cancellation = SimpleNamespace(is_cancelled=lambda: False)

    result = service.process((anchored, blocked), cancellation, research_artwork=False)  # type: ignore[arg-type]

    assert fingerprinted == [blocked]  # a known-undecodable anchored source is not retried
    assert identified == []  # no AcoustID lookup without an acoustic fingerprint
    assert researched == [anchored]
    assert result.deep_researched == 1
    assert result.blocked_or_failed == 2  # the anchored fingerprint itself stays failed


def test_anchor_helper_needs_both_a_failed_fingerprint_and_a_current_row() -> None:
    def record(state: FingerprintState, fingerprint_id: int | None) -> InventoryRecord:
        return SimpleNamespace(  # type: ignore[return-value]
            fingerprint_state=state, current_fingerprint_id=fingerprint_id
        )

    assert has_unavailable_fingerprint_anchor(record(FingerprintState.FAILED, 3))
    assert not has_unavailable_fingerprint_anchor(record(FingerprintState.FAILED, None))
    assert not has_unavailable_fingerprint_anchor(record(FingerprintState.READY, 3))
    assert not has_unavailable_fingerprint_anchor(record(FingerprintState.BLOCKED, None))

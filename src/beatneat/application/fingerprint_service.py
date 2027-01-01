"""Durable orchestration for local Chromaprint generation.

0.7.18: when fpcalc cannot decode a file (it exits with an error such as "Error reading from
the audio source (Invalid data found when processing input)"), the service never touches the
source. For an MP3 it fingerprints a *temporary* copy that holds only the complete MPEG frames
(stray blocks between frames and a truncated final frame dropped) and deletes the copy again.
If that is impossible too, the fingerprint stays failed with its reason, and a source-bound
"unavailable" anchor lets Deep Research still identify the track from its tags, filename and
duration. Missing, empty, unreadable or uninspected files stay blocked as before.

0.8.x (unreleased; part Y, migration 0090): every attempt records the chain's generation
(:data:`FINGERPRINT_ENGINE_VERSION`), and a failure records why the audio is unreadable
(``domain/unreadable_audio``: ``drm_protected``, ``audio_all_zero``, ``not_audio``,
``mostly_undecodable`` or ``damaged_frames``, from ``audio/unreadable_audio.classify_failure``)
with the share of its length an error-tolerant decode covered. A failure from an older engine is
retried once on the current one (:func:`is_outdated_failure`,
``fingerprint_retry_outdated_failures``); a failure on the current engine is not.
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol

from beatneat.application.truncated_frame_repair import (
    CompleteFrameAudio,
    locate_complete_frames,
)
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintDecodeError,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.audio.unreadable_audio import (
    DecodeFacts,
    FailureClass,
    classify_failure,
    decode_facts,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import (
    IdentificationWorkRepository,
    StaleFingerprintSourceError,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.chromaprint import SECONDS_PER_ITEM, decompress_fingerprint
from beatneat.domain.content_class import TOO_SHORT_TO_FINGERPRINT_SECONDS
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.pipeline import FingerprintState, MetadataState
from beatneat.media_reads import read_slot

# 0.8.x (unreleased; part Y): the fingerprint chain's generation, recorded with every attempt
# (``inventory_records.fingerprint_engine_version``, migration 0090). Bump it whenever the fallback
# chain improves, so the failures of the older chain are retried once on the new one
# (``fingerprint_retry_outdated_failures``). A row without a version (every attempt before 0090)
# reads as older than any version.
#   1: 0.7.18's repaired temporary copy and 0.7.97's error-tolerant decode (never recorded).
#   2: 0.8.x (unreleased; part Y): failures classified (domain/unreadable_audio).
FINGERPRINT_ENGINE_VERSION: Final = 2
# The words of a failure that says nothing about the audio (fpcalc missing, timed out or not
# started): such a failure is not classified.
_NOT_ABOUT_AUDIO: Final = ("timed out", "could not start", "not available")

TOO_SHORT_REASON = (
    "Too short to fingerprint: Chromaprint needs about 3 seconds of audio; research uses the "
    "tags, the file name and the length."
)

# The temporary copy holds the whole source in memory once; larger files skip it.
_MAXIMUM_REPAIR_COPY_SOURCE_BYTES = 256 * 1024 * 1024
# The copy must still be (almost) the whole track: when more than a tenth of the audio region
# would be dropped, its fingerprint could describe only part of the recording.
_MINIMUM_COPY_AUDIO_SHARE = 0.9
_TEMPORARY_COPY_PREFIX = "beatneat-fingerprint-"
_TEMPORARY_COPY_REMOVE_ATTEMPTS = 5
# 0.7.97 part A: fpcalc fingerprints the first 120 s; a fingerprint covering
# less than this share of min(duration, 120 s) stopped early (example: 57 sub-fingerprints
# for a whole song, fpcalc stopping at the first corrupt frame).
_FPCALC_SECONDS = 120.0
_SHORT_FINGERPRINT_SHARE = 0.8
_MINIMUM_SECONDS_FOR_SHORT_CHECK = 10.0


def fingerprint_is_short(result: FingerprintResult, duration_seconds: float | None) -> bool:
    """0.7.97 part A: ``result`` covers clearly less audio than the file
    holds (``duration_seconds``, the inventory's), so fpcalc stopped early."""

    duration = duration_seconds if duration_seconds is not None else result.duration_seconds
    if duration is None or duration < _MINIMUM_SECONDS_FOR_SHORT_CHECK:
        return False
    decoded = decompress_fingerprint(result.fingerprint)
    if decoded is None:
        return False
    expected = min(float(duration), _FPCALC_SECONDS) / SECONDS_PER_ITEM
    return len(decoded.items) < _SHORT_FINGERPRINT_SHARE * expected


def chromaprint_adapter(settings: UserSettings) -> ChromaprintAdapter:
    """0.7.97 part A: the fpcalc adapter of these settings, with ffmpeg's
    error-tolerant decode as its fallback under ``fingerprint_decode_fallback`` =
    ``decode_on_failure``."""

    return ChromaprintAdapter(
        executable=settings.fingerprint_executable,
        decode_fallback=settings.fingerprint_decode_fallback == "decode_on_failure",
        ffmpeg_executable=settings.ffmpeg_executable,
    )


def configure_decode_fallback(adapter: object, settings: UserSettings) -> None:
    """0.7.97 part A: give an injected fpcalc adapter (the desktop's factory)
    the decode fallback of these settings; any other adapter is left alone."""

    if isinstance(adapter, ChromaprintAdapter):
        adapter.decode_fallback = settings.fingerprint_decode_fallback == "decode_on_failure"
        adapter.ffmpeg_executable = settings.ffmpeg_executable


def _items(result: FingerprintResult) -> int:
    decoded = decompress_fingerprint(result.fingerprint)
    return 0 if decoded is None else len(decoded.items)


def has_unavailable_fingerprint_anchor(record: InventoryRecord) -> bool:
    """Chromaprint cannot decode this exact source, but tag/filename research may run (0.7.18).

    A failed fingerprint otherwise never has a current fingerprint row; only the "unavailable"
    anchor (``IdentificationWorkRepository.attach_unavailable_fingerprint``) combines the two.
    """

    return (
        record.fingerprint_state in {FingerprintState.FAILED, FingerprintState.TOO_SHORT}
        and getattr(record, "current_fingerprint_id", None) is not None
    )


def is_outdated_failure(record: object) -> bool:
    """0.8.x (unreleased; part Y): a failed fingerprint made by an older engine than
    :data:`FINGERPRINT_ENGINE_VERSION` (or before versions were recorded): retried once on the
    current engine. A failure on the current engine, a too-short clip and a blocked file are not
    outdated failures."""

    state = getattr(record, "fingerprint_state", None)
    if str(getattr(state, "value", state)) != FingerprintState.FAILED.value:
        return False
    version = getattr(record, "fingerprint_engine_version", None)
    return version is None or int(version) < FINGERPRINT_ENGINE_VERSION


def default_failure_classifier(
    adapter: object,
) -> Callable[[Path, float | None, str], FailureClass]:
    """0.8.x (unreleased; part Y): classify a failure from the file's bytes, fpcalc's words and,
    when the adapter names an ffmpeg this computer has, its error-tolerant decode."""

    configured = getattr(adapter, "ffmpeg_executable", None)

    def classify(path: Path, duration: float | None, reason: str) -> FailureClass:
        decoder: Callable[[Path], DecodeFacts] | None = None
        if isinstance(configured, str) and configured.strip():
            from beatneat.filesystem.executables import find_executable

            resolved = find_executable(configured.strip())
            if resolved is not None:
                ffmpeg = resolved

                def decode(target: Path) -> DecodeFacts:
                    return decode_facts(target, ffmpeg)

                decoder = decode
        return classify_failure(path, duration_seconds=duration, reason=reason, decoder=decoder)

    return classify


def is_too_short_to_fingerprint(duration_seconds: float | None) -> bool:
    """0.7.96 part B: Chromaprint cannot fingerprint a clip under 3 s."""

    return (
        duration_seconds is not None
        and not isinstance(duration_seconds, bool)
        and 0 < duration_seconds < TOO_SHORT_TO_FINGERPRINT_SECONDS
    )


class FingerprintAdapter(Protocol):
    """Boundary implemented by the local Chromaprint subprocess adapter. 0.7.97: an
    adapter may also offer ``fingerprint_decoded(path)``, the fingerprint of an error-tolerant
    decode (``ChromaprintAdapter`` with ``decode_fallback``)."""

    def availability(self) -> FingerprintAvailability: ...

    def fingerprint(self, path: Path) -> FingerprintResult: ...


class _LiveSourceChangedError(RuntimeError):
    def __init__(self, size_bytes: int, modified_time_ns: int) -> None:
        self.size_bytes = size_bytes
        self.modified_time_ns = modified_time_ns
        super().__init__("Source changed before fingerprint persistence committed.")


class _LiveSourceUnavailableError(RuntimeError):
    pass


class FingerprintService:
    """Run one local fingerprint while preserving every terminal state."""

    def __init__(
        self,
        session_factory: SessionFactory,
        adapter: FingerprintAdapter,
        *,
        classifier: Callable[[Path, float | None, str], FailureClass] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._adapter = adapter
        # 0.8.x (unreleased; part Y): why a failed file's audio is unreadable.
        self._classifier = classifier or default_failure_classifier(adapter)

    def fingerprint_file(self, path: Path) -> InventoryRecord:
        """Generate and persist one fingerprint, or persist why it could not run."""
        with self._session_factory() as session:
            current = InventoryRepository(session).get_by_path(path)
        if current is None:
            raise ValueError(not_in_library(path))
        if current.metadata_state == MetadataState.FAILED:
            reason = current.error_message or "Metadata inspection failed."
            return self._persist_blocked(
                current,
                f"Fingerprinting was blocked because media inspection failed: {reason}",
            )
        availability = self._adapter.availability()
        if not availability.available:
            return self._persist_blocked(current, availability.reason)
        with self._session_factory() as session:
            claimed = InventoryRepository(session).mark_fingerprint_running(path)
            session.commit()
        # 0.7.96 part B: a clip under 3 s whose fingerprint Chromaprint cannot make
        # ("Empty fingerprint") is too short to fingerprint, not failed; one it can make is kept.
        too_short = claimed.metadata_state is MetadataState.READ and is_too_short_to_fingerprint(
            claimed.duration_seconds
        )
        try:
            with read_slot():
                result = self._adapter.fingerprint(path)
        except FingerprintDecodeError as exc:
            return self._fingerprint_undecodable(path, claimed, _safe_reason(str(exc)))
        except FingerprintGenerationError as exc:
            if too_short:
                return self._persist_unavailable(path, claimed, TOO_SHORT_REASON)
            reason = _safe_reason(str(exc))
            return self._persist_failed_if_current(
                path, claimed, reason, classify=_about_audio(reason)
            )
        except Exception:
            if too_short:
                return self._persist_unavailable(path, claimed, TOO_SHORT_REASON)
            return self._persist_failed_if_current(
                path, claimed, "Unexpected fingerprint generation failure."
            )
        if fingerprint_is_short(result, claimed.duration_seconds):
            # 0.7.97 part A: fpcalc stopped early (a corrupt frame); the
            # error-tolerant decode's fingerprint is kept when it covers more of the audio.
            decoded = self._decoded(path)
            if isinstance(decoded, FingerprintResult) and _items(decoded) > _items(result):
                result = decoded
        return self._persist_result(path, claimed, result)

    def _decoded(self, path: Path) -> FingerprintResult | str:
        """0.7.97 part A: the adapter's fingerprint of the error-tolerant
        decode, or why there is none."""

        decode = getattr(self._adapter, "fingerprint_decoded", None)
        if decode is None or not getattr(self._adapter, "decode_fallback", False):
            return "no decode fallback"
        try:
            result = decode(path)
        except FingerprintGenerationError as exc:
            return str(exc)
        except Exception:
            return "Unexpected decode failure."
        return result if isinstance(result, FingerprintResult) else "no decode result"

    def _fingerprint_undecodable(
        self, path: Path, claimed: InventoryRecord, reason: str
    ) -> InventoryRecord:
        """fpcalc could not decode the source: try a repaired temporary copy, else an anchor."""

        try:
            source = path.stat()
        except OSError:
            return self._persist_failed_if_current(path, claimed, reason)
        if source.st_size != claimed.size_bytes or source.st_mtime_ns != claimed.modified_time_ns:
            return self._persist_changed_source(path, source.st_size, source.st_mtime_ns)
        if source.st_size <= 0:
            return self._persist_failed_if_current(path, claimed, reason)
        is_mp3 = path.suffix.casefold() == ".mp3"
        try:
            data = _read_source(path, source.st_size, whole=is_mp3)
        except OSError:
            # Unreadable for this process too: a missing or locked file stays blocked.
            return self._persist_failed_if_current(path, claimed, reason)
        plan = locate_complete_frames(data) if is_mp3 else None
        copy: Path | None = None
        if (
            plan is not None
            and plan.dropped_bytes > 0
            and plan.audio_bytes
            >= _MINIMUM_COPY_AUDIO_SHARE * (plan.audio_bytes + plan.dropped_bytes)
        ):
            try:
                copy = _write_complete_frame_copy(data, plan)
            except OSError as exc:
                reason = _safe_reason(
                    f"{reason} A repaired temporary copy could not be written: "
                    f"{exc.strerror or exc}"
                )
        del data  # the source bytes are not held while fpcalc runs
        if copy is not None:
            outcome = self._fingerprint_temporary_copy(copy)
            if isinstance(outcome, FingerprintResult):
                return self._persist_result(path, claimed, outcome)
            reason = _safe_reason(
                f"{reason} A temporary copy without the stray or partial MPEG frame bytes "
                f"also failed: {outcome}"
            )
        # 0.7.97 part A (fingerprint_decode_fallback = decode_on_failure):
        # the fingerprint of ffmpeg's error-tolerant decode.
        decoded = self._decoded(path)
        if isinstance(decoded, FingerprintResult):
            return self._persist_result(path, claimed, decoded)
        if decoded != "no decode fallback":
            reason = _safe_reason(f"{reason} The error-tolerant decode also failed: {decoded}")
        return self._persist_unavailable(path, claimed, reason, classify=True)

    def _fingerprint_temporary_copy(self, copy: Path) -> FingerprintResult | str:
        """Fingerprint the temporary copy and always delete it; a failure returns its reason."""

        try:
            return self._adapter.fingerprint(copy)
        except FingerprintGenerationError as exc:
            return str(exc)
        except Exception:
            return "Unexpected fingerprint generation failure."
        finally:
            _remove_temporary_copy(copy)

    def _classified(
        self, path: Path, claimed: InventoryRecord, reason: str
    ) -> tuple[str | None, float | None]:
        """0.8.x (unreleased; part Y): the failure's kind and decoded share (None, None when
        the classifier fails)."""

        try:
            found = self._classifier(path, claimed.duration_seconds, reason)
        except Exception:  # classifying never decides whether the failure is recorded
            return None, None
        return found.kind, found.decoded_share

    def _persist_unavailable(
        self, path: Path, claimed: InventoryRecord, reason: str, *, classify: bool = False
    ) -> InventoryRecord:
        """Keep the fingerprint failed, and let text research run when evidence exists."""

        duration = claimed.duration_seconds
        if claimed.metadata_state is not MetadataState.READ or duration is None or duration <= 0:
            return self._persist_failed_if_current(path, claimed, reason, classify=classify)
        too_short = is_too_short_to_fingerprint(duration)
        kind, share = (
            self._classified(path, claimed, reason) if classify and not too_short else (None, None)
        )
        with self._session_factory() as session:
            if IdentificationWorkRepository(session).attach_unavailable_fingerprint(
                inventory_record_id=claimed.id,
                duration_seconds=duration,
                reason=TOO_SHORT_REASON if too_short else reason,
                generated_at=datetime.now(UTC),
                expected_size_bytes=claimed.size_bytes,
                expected_modified_time_ns=claimed.modified_time_ns,
                state="too_short" if too_short else "failed",
                engine_version=FINGERPRINT_ENGINE_VERSION,
                failure_kind=kind,
                decoded_share=share,
            ):
                session.commit()
        return self._current_record(path)

    def _persist_result(
        self, path: Path, claimed: InventoryRecord, result: FingerprintResult
    ) -> InventoryRecord:
        try:
            source = path.stat()
        except OSError:
            return self._persist_failed_if_current(
                path, claimed, "Source file became unavailable during fingerprint generation."
            )
        if source.st_size != claimed.size_bytes or source.st_mtime_ns != claimed.modified_time_ns:
            return self._persist_changed_source(path, source.st_size, source.st_mtime_ns)
        try:
            with self._session_factory() as session:
                inventory = InventoryRepository(session)
                current = inventory.get_by_path(path)
                if current is None:
                    raise ValueError(not_in_library(path))
                IdentificationWorkRepository(session).attach_fingerprint(
                    inventory_record_id=current.id,
                    fingerprint_payload=result.fingerprint,
                    duration_seconds=result.duration_seconds,
                    generated_at=datetime.now(UTC),
                    expected_size_bytes=claimed.size_bytes,
                    expected_modified_time_ns=claimed.modified_time_ns,
                    engine_version=FINGERPRINT_ENGINE_VERSION,
                )
                try:
                    final_source = path.stat()
                except OSError as exc:
                    raise _LiveSourceUnavailableError from exc
                if (
                    final_source.st_size != claimed.size_bytes
                    or final_source.st_mtime_ns != claimed.modified_time_ns
                ):
                    raise _LiveSourceChangedError(final_source.st_size, final_source.st_mtime_ns)
                persisted = inventory.get_by_path(path)
                if persisted is None:
                    raise RuntimeError("Fingerprint projection disappeared during persistence.")
                session.commit()
                return persisted
        except _LiveSourceChangedError as exc:
            return self._persist_changed_source(path, exc.size_bytes, exc.modified_time_ns)
        except _LiveSourceUnavailableError:
            return self._persist_failed_if_current(
                path, claimed, "Source file became unavailable before fingerprint persistence."
            )
        except StaleFingerprintSourceError:
            return self._current_record(path)
        except Exception:
            return self._persist_failed_if_current(
                path, claimed, "Unexpected fingerprint result or persistence failure."
            )

    def _persist_changed_source(
        self, path: Path, size_bytes: int, modified_time_ns: int
    ) -> InventoryRecord:
        with self._session_factory() as session:
            record = InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=size_bytes,
                modified_time_ns=modified_time_ns,
                status="ok",
            )
            session.commit()
            return record

    def _persist_blocked(self, expected: InventoryRecord, reason: str) -> InventoryRecord:
        with self._session_factory() as session:
            record = InventoryRepository(session).mark_fingerprint_blocked(
                expected.path, reason=_safe_reason(reason), expected=expected
            )
            session.commit()
            return record

    def _persist_failed_if_current(
        self, path: Path, claimed: InventoryRecord, reason: str, *, classify: bool = False
    ) -> InventoryRecord:
        kind, share = self._classified(path, claimed, reason) if classify else (None, None)
        with self._session_factory() as session:
            inventory = InventoryRepository(session)
            record = inventory.mark_fingerprint_failed_if_current(
                path,
                expected_size_bytes=claimed.size_bytes,
                expected_modified_time_ns=claimed.modified_time_ns,
                reason=_safe_reason(reason),
                engine_version=FINGERPRINT_ENGINE_VERSION,
                failure_kind=kind,
                decoded_share=share,
            )
            session.commit()
            return record

    def _current_record(self, path: Path) -> InventoryRecord:
        with self._session_factory() as session:
            current = InventoryRepository(session).get_by_path(path)
            if current is None:
                raise ValueError(not_in_library(path))
            return current


def _about_audio(reason: str) -> bool:
    """Whether a failure's words are about the file's audio (not fpcalc missing or slow)."""

    folded = reason.casefold()
    return not any(words in folded for words in _NOT_ABOUT_AUDIO)


def _safe_reason(reason: str) -> str:
    clean = " ".join(reason.split())
    return (clean or "Fingerprint generation failed without a reason.")[:500]


@read_slot()
def _read_source(path: Path, size: int, *, whole: bool) -> bytes:
    """Read the source once, read-only; otherwise (or when oversized) only probe it (b"")."""

    with open(path, "rb") as handle:
        if not whole or size > _MAXIMUM_REPAIR_COPY_SOURCE_BYTES:
            if not handle.read(4096):
                raise OSError("The source returned no bytes.")
            return b""
        data = handle.read(size + 1)
    if len(data) != size:
        raise OSError("The source changed while it was read.")
    return data


def _write_complete_frame_copy(data: bytes, plan: CompleteFrameAudio) -> Path:
    """Write the planned frame segments to a new file in the system temporary directory."""

    handle, name = tempfile.mkstemp(prefix=_TEMPORARY_COPY_PREFIX, suffix=".mp3")
    copy = Path(name)
    try:
        with os.fdopen(handle, "wb") as output:
            view = memoryview(data)
            for start, end in plan.segments:
                output.write(view[start:end])
    except BaseException:
        _remove_temporary_copy(copy)
        raise
    return copy


def _remove_temporary_copy(copy: Path) -> None:
    """Delete the temporary copy, retrying briefly past a scanner's transient lock."""

    for attempt in range(_TEMPORARY_COPY_REMOVE_ATTEMPTS):
        try:
            copy.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt < _TEMPORARY_COPY_REMOVE_ATTEMPTS - 1:
                time.sleep(0.1 * (attempt + 1))

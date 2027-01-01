"""Check that Review's approval still describes the recording at its path."""

from __future__ import annotations

import hashlib
import math
import os
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import exact_files
from beatneat.application.apply_failure_text import changed_song_names
from beatneat.application.audio_integrity import _is_exact_apev2_trailer
from beatneat.application.external_edits import external_edit
from beatneat.application.filesystem_safety import IN_USE_WINERRORS
from beatneat.application.fingerprint_service import (
    _MAXIMUM_REPAIR_COPY_SOURCE_BYTES,
    FINGERPRINT_ENGINE_VERSION,
    chromaprint_adapter,
)
from beatneat.application.library_copies import fingerprint_comparison
from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.application.mutation_plan import MutationManifest, SourceIdentity
from beatneat.application.write_readiness import WriteRefusal, WriteRefusedError
from beatneat.audio.fingerprint import (
    FPCALC_PREFIX_ITEMS,
    FPCALC_PREFIX_SECONDS,
    FingerprintGenerationError,
    FingerprintResult,
    FingerprintToolMissing,
)
from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import inspect_media
from beatneat.audio.mpeg_duration import _audio_end
from beatneat.config import UserSettings
from beatneat.db.decode_verify_repository import DecodeVerifyStore, verification_key
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_repair_journal import last_audio_repair
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionRecord
from beatneat.db.writer_lease import WriterLeaseUnavailableError, try_preview_write
from beatneat.domain.chromaprint import SECONDS_PER_ITEM, decompress_packed
from beatneat.domain.pipeline import (
    LOOKING_UP,
    PROPOSAL_CHECK_REASONS,
    RECORDING_HOLDS,
    RECORDING_RETAINED,
    FingerprintState,
    ReviewState,
    recording_hold,
    recording_messages,
)
from beatneat.media_reads import read_slot


def same_recording(
    stored: str,
    seconds: float | None,
    fresh: FingerprintResult,
    *,
    other_lengths: tuple[float | None, ...] = (),
) -> bool:
    """Accept exact prints even for short songs, otherwise require a strict copy match.

    Use the best global alignment, then bound its offset. Restricting the search instead
    could accept an edit whose true alignment falls outside the one-second window.
    """

    lengths = tuple(
        value
        for value in (seconds, *other_lengths)
        if value is not None and math.isfinite(value) and value > 0
    )
    duration = fresh.duration_seconds
    if not lengths or not math.isfinite(duration) or duration <= 0:
        return False
    # A complete, identical print already accounts for the whole song. Once fpcalc
    # stops at its prefix limit, even an identical print can hide a different ending.
    length_matches = any(abs(value - duration) <= 2 for value in lengths)
    if stored == fresh.fingerprint:
        packed = decompress_packed(stored)
        return packed is not None and (
            length_matches
            or (duration < FPCALC_PREFIX_SECONDS and packed.count < FPCALC_PREFIX_ITEMS)
        )
    if not length_matches:
        return False
    match = fingerprint_comparison(stored, fresh.fingerprint)
    return match is not None and match.matches() and abs(match.offset_items) * SECONDS_PER_ITEM <= 1


def _approved_decode(session_factory: sessionmaker[Session], row: InventoryRecord) -> float | None:
    """A completed decode of the approved bytes, never of a later edit."""
    if row.outside_change_observed_at_ns is not None:
        return None
    key = verification_key(row.path)
    saved = DecodeVerifyStore(session_factory).get_many([key]).get(key)
    if (
        saved is None
        or not saved.current_for(row.size_bytes, row.modified_time_ns)
        or not saved.measurement.completed
    ):
        return None
    value = saved.measurement.decoded_seconds
    return value if value is not None and math.isfinite(value) and value > 0 else None


@read_slot()
def _measure(settings: UserSettings, held: exact_files.Held) -> FingerprintResult:
    """Fingerprint the held source. APE cover bytes can look like damaged MPEG frames."""
    adapter = chromaprint_adapter(settings)
    adapter.measure_duration = True
    if held.path.suffix.casefold() != ".mp3":
        return adapter.fingerprint(held.path)

    size = held.info.st_size
    with os.fdopen(held.fd, "rb", closefd=False) as stream:
        end = _audio_end(stream, size)
        if end == size:
            return adapter.fingerprint(held.path)
        # Validate every APE item before excluding any bytes. An ID3v1 trailer
        # alone needs no copy. Keep the integrity audit's smaller read limit.
        if size > _MAXIMUM_REPAIR_COPY_SOURCE_BYTES:
            return adapter.fingerprint(held.path)
        stream.seek(end)
        trailer = stream.read(size - end)
        if len(trailer) != size - end:
            raise FingerprintGenerationError("The end of the file could not be read.")
        tail = len(trailer) - (128 if trailer[-128:-125] == b"TAG" else 0)
        if tail == 0:
            return adapter.fingerprint(held.path)
        if not _is_exact_apev2_trailer(
            trailer, 0, tail, maximum_bytes=_MAXIMUM_REPAIR_COPY_SOURCE_BYTES
        ):
            raise FingerprintGenerationError("The trailing tag could not be verified.")
        # Read from the approved handle and bind the private copy to that prefix.
        # Nothing is removed from the source. No path to this copy survives the check.
        with TemporaryDirectory(prefix="beatneat-fingerprint-") as folder:
            copy = Path(folder) / "audio.mp3"
            digest = hashlib.sha256()
            stream.seek(0)
            remaining = end
            with copy.open("xb") as output:
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise FingerprintGenerationError("The recording could not be read.")
                    digest.update(chunk)
                    output.write(chunk)
                    remaining -= len(chunk)
            with exact_files.hold(copy, (end, digest.hexdigest())) as audio:
                result = adapter.fingerprint(copy)
                audio.check()
                return result


_ADVICE = "Scan it, then check it again."
_UNKNOWN = "The file changed and BeatNeat could not verify the recording you approved."
_DIFFERENT = "This file holds a different recording than the one you approved."


def after_repair(
    factory: sessionmaker[Session], record: InventoryRecord, candidate_id: str
) -> str | None:
    """Explain a lost approval only for the repaired file and the proposal it replaced."""
    entry = last_audio_repair(factory, record.path)
    if entry is None or entry.state != "REPAIRED":
        return None
    before = entry.started.get("library_before")
    values = before.get("values") if isinstance(before, Mapping) else None
    registration = entry.outcome.get("registration")
    if (
        not isinstance(values, Mapping)
        or values.get("review_state") != "approved"
        or not isinstance(registration, Mapping)
        or registration.get("inventory") != "scanned"
        or entry.outcome.get("modified_time_ns") != record.modified_time_ns
        or entry.outcome.get("size_bytes") != record.size_bytes
    ):
        return None
    with factory() as session:
        decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
    if decision is None or decision.candidate_id != candidate_id or decision.decision != "approved":
        return None
    action = "trimmed" if entry.started.get("kind") == "edge_trim" else "repaired"
    return f"This song changed outside BeatNeat and was then {action}. Approve it again."


def _comparable_print(row: InventoryRecord) -> tuple[str, float] | None:
    # A retry measured the replacement, not the recording that owned the old proposal.
    if row.unresolved_reason == LOOKING_UP:
        return None
    stored = row.fingerprint
    seconds = row.fingerprint_duration_seconds
    if (
        row.fingerprint_state != FingerprintState.READY
        or not stored
        or seconds is None
        or not math.isfinite(seconds)
        or seconds <= 0
        or decompress_packed(stored) is None
    ):
        return None
    return stored, seconds


def scan_matches_recording(
    settings: UserSettings, row: InventoryRecord, size: int, modified: int
) -> bool:
    """Compare just a changed Review file, using the same held-source proof as Apply."""
    previous = _comparable_print(row)
    if previous is None:
        return False
    try:
        with exact_files.hold(row.path) as held:
            if (held.info.st_size, held.info.st_mtime_ns) != (size, modified):
                return False
            fresh = _measure(settings, held)
            held.check()
            return decompress_packed(fresh.fingerprint) is not None and same_recording(
                *previous, fresh
            )
    except (FingerprintGenerationError, OSError, ValueError):
        return False


def _acceptance_message(row: InventoryRecord, fresh: FingerprintResult | None) -> str:
    """Do not claim a mismatch for an inconclusive check or a changed tag."""
    previous = _comparable_print(row)
    length = row.duration_seconds if row.unresolved_reason in RECORDING_RETAINED else None
    proposal = row.unresolved_reason in PROPOSAL_CHECK_REASONS
    if fresh is None or previous is None:
        change = (
            "BeatNeat couldn't compare the sound with the recording in the proposal"
            if proposal
            else "BeatNeat couldn't compare the sound with the earlier recording"
        )
    elif same_recording(*previous, fresh, other_lengths=(length,)):
        change = (
            "This file changed after the proposal was made"
            if proposal
            else "This file changed after the earlier approval"
        )
    elif proposal:
        change = "This file changed and its sound differs from the recording in the proposal"
    else:
        change = "This file's sound changed after the earlier approval"
    return f"{change}, and this approval accepts the file as it is now."


def accept_pending_recording(session: Session, settings: UserSettings, path: Path) -> str | None:
    """Observe one listener's choice and explain the check it settled, if any."""
    library = InventoryRepository(session)
    row = library.pending_recording(path)
    if row is None:
        return None
    with exact_files.hold(row.path) as held:
        if (held.info.st_size, held.info.st_mtime_ns) != (row.size_bytes, row.modified_time_ns):
            raise ValueError("The file changed again. Scan it and review the new tags.")
        fresh = None
        try:
            result = _measure(settings, held)
            if (
                math.isfinite(result.duration_seconds)
                and result.duration_seconds > 0
                and decompress_packed(result.fingerprint) is not None
            ):
                fresh = result
        except FingerprintGenerationError:
            # A person's approval stands without a print. Never retain the
            # old one as evidence for a later edit of this file.
            pass
        message = _acceptance_message(row, fresh)
        held.check()
        library.accept_review_recording(
            row,
            fingerprint=None if fresh is None else fresh.fingerprint,
            seconds=None if fresh is None else fresh.duration_seconds,
            engine_version=FINGERPRINT_ENGINE_VERSION,
        )
    return message


def _refusal(source: SourceIdentity, message: str = _UNKNOWN) -> WriteRefusedError:
    return WriteRefusedError(source.path, WriteRefusal("source_changed", f"{message} {_ADVICE}"))


@dataclass(frozen=True, slots=True)
class DeferredRecordingMatch:
    """One exact source and conditional refresh for this album plan only."""

    source: SourceIdentity
    save: Callable[[Session], InventoryRecord]


def checked_review_recording(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    source: SourceIdentity,
    inventory: InventoryRecord,
    decision: ReviewDecisionRecord | None,
    *,
    preview_gate: Callable[[], bool] | None = None,
    album_matches: list[DeferredRecordingMatch] | None = None,
) -> InventoryRecord:
    """Check the manifest's own source before planning kept fields and paths.

    Do not run the ordinary fingerprint job here. It would replace the evidence we need
    to compare against and withdraw the approval. In particular, a succession of small
    edits must each match the original recording, not just the previous edit.

    A supplied preview gate allows an in-memory observation. Apply and Full Auto
    omit it and require the normal conditional update. When an outside edit
    affects the album snapshot, plan with fresh tags and keep the observation
    local until Album Apply has verified the confirmation.
    """

    pending = inventory.recording_check_pending
    # Full Auto can check a proposal before it has an approval. A match
    # refreshes that proposal's evidence only. Apply still needs its decision.
    if decision is None and (not pending or inventory.review_state != ReviewState.REQUIRED):
        raise _refusal(source)
    if not pending and (inventory.size_bytes, inventory.modified_time_ns) == (
        source.size_bytes,
        source.modified_time_ns,
    ):
        return inventory

    def refused(*, different: bool = False) -> WriteRefusedError:
        if not pending:
            return _refusal(source, _DIFFERENT if different else _UNKNOWN)
        unknown, changed = recording_messages(inventory.unresolved_reason)
        message = changed if different else unknown
        return WriteRefusedError(source.path, WriteRefusal("source_changed", message))

    previous = _comparable_print(inventory)
    if previous is None:
        raise refused()
    stored, seconds = previous

    # Hash the open file against the manifest and hold it through the observation.
    # Separate hashes before and after fpcalc alone would miss a temporary swap.
    # No SQLite write lock during hashing, external decoding or tag inspection.
    held = None
    try:
        with exact_files.hold(source.path, source) as held:
            if held.info.st_mtime_ns != source.modified_time_ns:
                raise refused()
            fresh = _measure(settings, held)
            if decompress_packed(fresh.fingerprint) is None:
                raise refused()
            # The header and any decode after an intervening write describe today's
            # file. Use the Library duration only if it survived every write intact.
            decoded = None if pending else _approved_decode(session_factory, inventory)
            lengths = (inventory.duration_seconds, inventory.header_duration_seconds, decoded)
            if pending:
                retained = inventory.unresolved_reason in RECORDING_RETAINED
                lengths = (inventory.duration_seconds if retained else None, None, None)
            if not same_recording(
                stored,
                seconds,
                fresh,
                other_lengths=lengths,
            ):
                raise refused(different=True)
            inspected = inspect_media(source.path)
            if inspected.status not in {"ok", "no_id3", "no_tags"}:
                raise refused()
            held.check()
            return _refresh(
                session_factory,
                settings,
                source,
                inventory,
                decision,
                inspected,
                decoded,
                preview_gate,
                album_matches,
            )
    except FingerprintToolMissing as error:
        raise WriteRefusedError(
            source.path,
            WriteRefusal(
                "source_changed",
                "The file changed. The fingerprint tool (fpcalc) is missing. Set it up in "
                "Settings > Identification and research > Fingerprints, then preview again.",
            ),
        ) from error
    except (FingerprintGenerationError, OSError, ValueError) as error:
        # A conflict opening the source carries no evidence about the recording.
        # Failures after the hold began can also mean a swap during inspection.
        if held is None and getattr(error, "winerror", None) in IN_USE_WINERRORS:
            raise WriteRefusedError(
                source.path,
                WriteRefusal(
                    "source_changed",
                    "Another program has this file open. Close that program, then preview again.",
                ),
            ) from error
        raise refused() from error


def failed_fingerprint_only(record: InventoryRecord, outcome: Mapping[str, object]) -> bool:
    """Can an existing refusal explain a pending approval instead of damaged audio?"""
    health = outcome.get("classification")
    if (
        outcome.get("outcome") != "source_recovery_required"
        or not isinstance(health, Mapping)
        or health.get("signals") != ["fingerprint failed"]
        or health.get("damaged_source") is not False
        or record.fingerprint_state != FingerprintState.FAILED
        or record.fingerprint
        or record.fingerprint_failure_kind
        or record.integrity_class in {"damaged", "fail", "repairable", "outdated"}
    ):
        return False
    try:
        info = record.path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISREG(info.st_mode)
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and (info.st_size, info.st_mtime_ns) == (record.size_bytes, record.modified_time_ns)
    )


FPCALC_MISSING = "fpcalc_missing"
RECORDING_INCONCLUSIVE = "recording_inconclusive"


def remember_full_auto_hold(
    session_factory: sessionmaker[Session], record: InventoryRecord, message: str
) -> None:
    """Publish a delivered warning only if the same comparison is still pending."""
    previous = record.unresolved_reason
    if message in RECORDING_HOLDS and previous != recording_hold(message, previous):
        with session_factory.begin() as session:
            InventoryRepository(session).report_recording_hold(record, message)


def full_auto_recording_hold(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    record: InventoryRecord,
    *,
    defer_report: bool = False,
) -> tuple[WriteRefusal, bool] | None:
    """Check a proposal or approval before automatic research or any separate writer.

    The second result says whether this needs new attention. Only a measured
    difference settles the comparison. A timeout records the warning alone.
    """
    previous = record.unresolved_reason
    if previous == LOOKING_UP:
        return WriteRefusal("source_changed", LOOKING_UP), True
    unknown, different = recording_messages(previous)
    if previous == recording_hold(different, previous):
        return WriteRefusal("source_changed", different), False
    warned = previous == recording_hold(unknown, previous)
    latest = None
    if record.review_state != ReviewState.REQUIRED:
        with session_factory() as session:
            review = IdentificationReviewRepository(session, settings=settings)
            latest = review.get_latest_decision(record.path)
            approved = latest and review.get_approved_decision(record.path, latest.candidate_id)
            if latest is None or approved is None or approved.id != latest.id:
                message = "The approval changed. Review it again."
                return WriteRefusal("source_changed", message), True
    try:
        source = capture_source_identity(record.path)
        checked_review_recording(session_factory, settings, source, record, latest)
    except WriteRefusedError as error:
        if isinstance(error.__cause__, FingerprintToolMissing):
            return replace(error.refusal, cause=FPCALC_MISSING), True
        message = error.refusal.message
        if message in RECORDING_HOLDS:
            if not defer_report:
                remember_full_auto_hold(session_factory, record, message)
            if message == unknown:
                return replace(error.refusal, cause=RECORDING_INCONCLUSIVE), not warned
            return error.refusal, not warned
        return error.refusal, True
    except (OSError, MetadataMutationError):
        return WriteRefusal("source_changed", "Check that the file is available and retry."), True
    return None


def _refresh(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    source: SourceIdentity,
    inventory: InventoryRecord,
    decision: ReviewDecisionRecord | None,
    inspected: InspectionResult,
    decoded: float | None,
    preview_gate: Callable[[], bool] | None,
    album_matches: list[DeferredRecordingMatch] | None,
) -> InventoryRecord:
    # Refresh tags, but keep the approval's lengths. A decode keyed by size and
    # time will cease to be current as soon as this observation is committed.
    fields = inspected.to_record()
    from beatneat.db.proposal_continuity import NOW_CHANGED, now_differs

    changed = decision is not None and now_differs(inventory, fields)
    fields["duration_seconds"] = decoded or inventory.duration_seconds
    fields["header_duration_seconds"] = inventory.header_duration_seconds
    if decoded is not None and decoded != inventory.duration_seconds:
        fields["header_duration_seconds"] = (
            inventory.header_duration_seconds or inventory.duration_seconds
        )

    def observe(session: Session, *, persist: bool) -> InventoryRecord:
        repository = InventoryRepository(session)
        updated = repository.refresh_review_observation(
            inventory,
            size_bytes=source.size_bytes,
            modified_time_ns=source.modified_time_ns,
            fields=fields,
            persist=persist,
        )
        if updated is None:
            raise _refusal(source)
        if decision is None:
            if updated.review_state != ReviewState.REQUIRED:
                raise _refusal(source)
            return updated
        # Also verify the decision for a detached plan. For a stored observation
        # the same write lock covers both checks and a withdrawal rolls it back.
        current = IdentificationReviewRepository(session, settings=settings).get_approved_decision(
            source.path, decision.candidate_id
        )
        if current is None or current.id != decision.id:
            raise _refusal(source)
        return updated

    if changed:
        # Commit the new observation and withdraw the old approval before refusing Apply.
        # A read-only preview must refuse too, without changing the Library.
        try:
            with session_factory.begin() as session:
                store = preview_gate is None or (
                    preview_gate() and try_preview_write(session.connection())
                )
                observe(session, persist=store)
                if store:
                    InventoryRepository(session).reopen_changed_approval(source.path)
        except WriterLeaseUnavailableError:
            pass
        raise WriteRefusedError(source.path, WriteRefusal("source_changed", NOW_CHANGED))

    if album_matches is not None and (inventory.size_bytes, inventory.modified_time_ns) != (
        source.size_bytes,
        source.modified_time_ns,
    ):
        # The album ID includes the Library stamps and current tags. Neither
        # planning pass may invalidate its own ID or accept a stale confirmation.
        with session_factory() as session:
            detached = observe(session, persist=False)
        album_matches.append(
            DeferredRecordingMatch(source, lambda session: observe(session, persist=True))
        )
        return detached

    if preview_gate is None:
        with session_factory.begin() as session:
            return observe(session, persist=True)
    try:
        with session_factory.begin() as session:
            store = preview_gate() and try_preview_write(session.connection())
            return observe(session, persist=store)
    except WriterLeaseUnavailableError:
        # The writer started draining during the update. The transaction rolled
        # back. Revalidate the original row and approval in a fresh reader.
        with session_factory() as session:
            return observe(session, persist=False)


def recheck_confirmed_recordings(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    manifests: tuple[MutationManifest, ...],
) -> None:
    """The desktop retains its confirmed manifests instead of rebuilding them.

    Compare their size and time with both the Library and disk. The executor still
    verifies the full SHA-256. Even an outside edit to the same recording invalidates
    an earlier confirmation of different bytes.
    """

    with session_factory() as session:
        facts = InventoryRepository(session).review_source_facts(
            [manifest.source.path for manifest in manifests]
        )
    failures: list[tuple[str, MetadataMutationError]] = []
    missing: list[str] = []
    for manifest in manifests:
        source = manifest.source
        path = source.path
        try:
            observed = path.stat()
        except FileNotFoundError:
            external_edit(
                settings,
                session_factory,
                path,
                source.size_bytes,
                source.modified_time_ns,
                source.sha256_hex,
            )
            missing.append(path.name)
            failures.append(
                (
                    path.name,
                    MetadataMutationError(
                        f"{path.name} is missing. Preview again.", kind="source_changed"
                    ),
                )
            )
            continue
        if (
            (source.size_bytes, source.modified_time_ns)
            == facts.get(normalize_path(path))
            == (observed.st_size, observed.st_mtime_ns)
        ):
            continue
        try:
            with session_factory() as session:
                inventory = InventoryRepository(session).get_by_path(path)
                if inventory is None:
                    raise _refusal(source)
                decision = IdentificationReviewRepository(session).get_latest_decision(path)
            if decision is None or decision.id != manifest.decision_id:
                raise _refusal(source)
            current = capture_source_identity(path)
            checked_review_recording(session_factory, settings, current, inventory, decision)
            # A preview made without the writer may have left the check pending.
            # Only that exact confirmed file can continue after the new measurement.
            if current != source:
                raise MetadataMutationError(
                    f"{path.name} changed since the preview. Preview again.", kind="source_changed"
                )
        except MetadataMutationError as error:
            if not isinstance(error, WriteRefusedError) and error.kind != "source_changed":
                raise
            external_edit(
                settings,
                session_factory,
                path,
                source.size_bytes,
                source.modified_time_ns,
                source.sha256_hex,
            )
            failures.append((path.name, error))
    if len(failures) == 1:
        raise failures[0][1]
    if failures:
        names = changed_song_names([name for name, _error in failures])
        advice = next(
            (
                error.refusal.message_for(error.path)
                for _, error in failures
                if isinstance(error, WriteRefusedError)
            ),
            "Preview again.",
        )
        if missing:
            verb = "is" if len(missing) == 1 else "are"
            advice = f"{changed_song_names(missing)} {verb} missing. {advice}"
        raise MetadataMutationError(
            f"{names} changed since the preview. {advice}", kind="source_changed"
        ) from failures[0][1]

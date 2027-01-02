"""Prepare inbox files with the ordinary Library pipeline and record comparison evidence."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.audio_origins import AudioOrigins, ScannedFile
from beatneat.application.duplicate_copies import AuditSettings
from beatneat.application.inbox_rules import inner_folders, may_work_on
from beatneat.application.intake_inbox import IntakeFile, discover_intake_files, settled_file
from beatneat.application.sound_marks import counted_file, note_in
from beatneat.application.standing_permission import running_grant
from beatneat.config import UserSettings
from beatneat.db.intake_repository import IntakeRepository, IntakeVerdict, intake_membership
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audio_quality import LossyOrigin
from beatneat.domain.audit_currency import effective_verdict
from beatneat.domain.duplicate_copies import (
    TIE_BREAK_CRITERIA,
    CopyFacts,
    lossless_suffix,
    rank_copies,
)
from beatneat.domain.source_damage import classify_source_integrity
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

RUN: Final = "library.intake.run"
NOT_ALLOWED: Final = (
    "The permission of this Inbox folder doesn't cover these songs, or it doesn't count any more. "
    "BeatNeat left them as they are."
)
VERDICT_LABELS: Final = {
    "new": "New to the library",
    "better_copy": "Better than the matching library copy",
    "duplicate": "Matching copy already in the library",
    "uncertain": "Comparison could not be made",
}
_BATCH: Final = 128
_AVAILABLE: Final = ("ok", "no_tags", "no_id3")


@dataclass(frozen=True, slots=True)
class _Cancellation:
    callback: Callable[[], bool] | None

    def is_cancelled(self) -> bool:
        return bool(self.callback and self.callback())


def _under_roots(path: str, roots: tuple[Path, ...]) -> bool:
    identity = Path(library_key(path))
    return any(identity.is_relative_to(root) for root in roots)


def _roots(settings: UserSettings) -> tuple[Path, ...]:
    return tuple(Path(library_key(path)) for path in settings.intake_folders)


def require_full_auto_scope(
    service: AutomationService, paths: Sequence[Path], settings: UserSettings
) -> None:
    """Protect both unscanned arrivals and inbox entries from a folder later removed."""
    paths = [path.expanduser().absolute() for path in paths]
    # Nobody confirmed the run of an Inbox folder with a permission. So it works on exactly the
    # songs of that folder, while the permission counts, whatever is allowed for other runs.
    if running_grant() is not None:
        with service.session_factory() as session:
            if may_work_on(paths, session):
                return
        raise ValueError(NOT_ALLOWED)
    if settings.intake_full_auto:
        return
    roots = _roots(settings)
    message = "Full Auto is off for intake files. Use Review or enable Full Auto for the inbox."
    if any(_under_roots(str(path), roots) for path in paths):
        raise ValueError(message)
    keys = {key for path in paths for key in (normalize_path(path), library_key(path))}
    with service.session_factory() as session:
        repository = IntakeRepository(session)
        if any(repository.entries(batch) for batch in batched(keys, _BATCH)):
            raise ValueError(message)


def require_own_songs(service: AutomationService, paths: Sequence[Path], folder: Path) -> None:
    """The check of an Inbox folder that only prepares looks at its own songs and at no others."""

    with service.session_factory() as session:
        inner = [Path(library_key(path)) for path in inner_folders(folder, session)]
    mine = Path(library_key(folder))
    for path in (Path(library_key(path)) for path in paths):
        if not path.is_relative_to(mine) or any(path.is_relative_to(other) for other in inner):
            raise ValueError(NOT_ALLOWED)


def submit_scheduled_intake(service: AutomationService, scheduled_for: datetime) -> str | None:
    if not service._writes_accepted_for_runs():
        return None
    runs = service.operation_runs
    if int(runs.list_runs(status="active", operation=RUN, limit=1).get("total") or 0):
        return None
    document = runs.submit(RUN, {"scheduled_for": scheduled_for.isoformat()}, transport="schedule")
    return str(document.get("run_id") or "") or None


def list_intake(service: AutomationService, *, limit: int, offset: int) -> dict[str, Any]:
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError("Inbox pagination is outside the supported bounds.")
    with service.session_factory() as session:
        items, total = IntakeRepository(session).page(limit=limit, offset=offset)
    for item in items:
        item["comparison"] = VERDICT_LABELS.get(item["verdict"], "Waiting for comparison")
    return {"items": items, "count": len(items), "total": total, "limit": limit, "offset": offset}


def run_intake(
    service: AutomationService,
    settings: UserSettings,
    *,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
) -> dict[str, Any]:
    stop = _Cancellation(is_cancelled)
    counts: Counter[str] = Counter()
    remaining: list[IntakeFile] = []
    if settings.intake_folders and not stop.is_cancelled():
        if not service.derived_writes_allowed():
            raise ValueError("The inbox needs the inventory writer to be available.")
        if progress is not None:
            progress(0, 0, "Counting settled intake files")
        remaining = list(_unprocessed(service, discover_intake_files(settings, cancellation=stop)))
    total = len(remaining)
    if progress is not None:
        progress(0, total, "Preparing intake files for Review")
    roots = _roots(settings)
    ranking = AuditSettings.from_user_settings(settings)
    origins = AudioOrigins(service.session_factory)
    interrupted = False
    for offset, block in enumerate(batched(remaining, _BATCH), start=1):
        if stop.is_cancelled():
            break
        ready = [item for item in block if settled_file(item.path, time.time_ns()) == item]
        if ready:
            if not service.derived_writes_allowed():
                interrupted = True
                break
            with service.session_factory.begin() as session:
                IntakeRepository(session).remember(
                    (item.path, item.size_bytes, item.modified_time_ns) for item in ready
                )
            service.scan(selected_files=[item.path for item in ready])
            with service.session_factory() as session:
                scanned = _current_sources(session, ready)
            paths = [item.path for item in ready if normalize_path(item.path) in scanned]
            if paths:
                result = service.process_library(paths, is_cancelled=stop.is_cancelled)
                if result.get("cancelled"):
                    interrupted = True
                    break
            if not service.derived_writes_allowed():
                interrupted = True
                break
            current = [item for item in ready if settled_file(item.path, time.time_ns()) == item]
            counts.update(_comparisons(service, current, roots, ranking, origins))
        if progress is not None:
            progress(min(offset * _BATCH, total), total, "Preparing intake files for Review")
    return {
        "count": sum(counts.values()),
        "verdicts": dict(counts),
        "scope_count": total,
        "cancelled": stop.is_cancelled() or interrupted,
        "media_changed": False,
    }


def _unprocessed(service: AutomationService, files: Iterable[IntakeFile]) -> Iterable[IntakeFile]:
    for batch in batched(files, _BATCH):
        keys = [normalize_path(item.path) for item in batch]
        with service.session_factory() as session:
            saved = IntakeRepository(session).entries(keys)
        for key, item in zip(keys, batch, strict=True):
            if key not in saved or not saved[key].assessed(item.size_bytes, item.modified_time_ns):
                yield item


def _current_sources(
    session: Session, sources: Sequence[IntakeFile]
) -> dict[str, InventoryRecordModel]:
    table = InventoryRecordModel
    by_key = {normalize_path(item.path): item for item in sources}
    rows = session.scalars(select(table).where(table.normalized_path.in_(by_key)))
    return {
        row.normalized_path: row
        for row in rows
        if row.size_bytes == by_key[row.normalized_path].size_bytes
        and row.modified_time_ns == by_key[row.normalized_path].modified_time_ns
    }


def _comparisons(
    service: AutomationService,
    sources: Sequence[IntakeFile],
    roots: tuple[Path, ...],
    ranking: AuditSettings,
    origins: AudioOrigins,
) -> Counter[str]:
    table = InventoryRecordModel
    counts: Counter[str] = Counter()
    # What a file may have been made from when that isn't certain (0.9.9).
    doubtful: dict[str, LossyOrigin] = {}
    with service.session_factory.begin() as session:
        inventory = _current_sources(session, sources)
        fingerprints = {
            row.current_fingerprint_id
            for row in inventory.values()
            if row.fingerprint_state == "ready" and row.current_fingerprint_id is not None
        }
        copies: dict[int, list[CopyFacts]] = defaultdict(list)
        if fingerprints:
            rows = session.scalars(
                select(table)
                .where(
                    table.current_fingerprint_id.in_(fingerprints),
                    table.fingerprint_state == "ready",
                    table.status.in_(_AVAILABLE),
                    # 0.9.10: a copy that is not in your library keeps no new song out of it.
                    *library_files(session),
                    ~intake_membership(),
                )
                .order_by(table.normalized_path)
            )
            for candidate in rows:
                fingerprint_id = candidate.current_fingerprint_id
                if fingerprint_id is not None and not _under_roots(candidate.path, roots):
                    copies[fingerprint_id].append(_copy_facts(candidate, origins, doubtful))
        repository = IntakeRepository(session)
        for item in sources:
            row = inventory.get(normalize_path(item.path))
            if row is None:
                continue
            verdict: IntakeVerdict = "uncertain"
            match: str | None = None
            if row.fingerprint_state == "ready" and row.current_fingerprint_id is not None:
                existing = copies.get(row.current_fingerprint_id, [])
                source = _copy_facts(row, origins, doubtful, arrival=True)
                verdict, match = _assess(source, existing, ranking)
                counted = [
                    replace(copy, origin=doubtful.get(copy.path, copy.origin))
                    for copy in (source, *existing)
                ]
                if _assess(counted[0], counted[1:], ranking)[0] != verdict:
                    verdict = "uncertain"
            repository.assess(item.path, item.size_bytes, item.modified_time_ns, verdict, match)
            counts[verdict] += 1
    return counts


def _copy_facts(
    row: InventoryRecordModel,
    origins: AudioOrigins,
    doubtful: dict[str, LossyOrigin],
    *,
    arrival: bool = False,
) -> CopyFacts:
    lossless = lossless_suffix(Path(row.path).suffix)
    # 0.9.9: a file made from a lossy one counts as that file. 0.9.11: ``arrival``, a file from
    # elsewhere, may come from the Sound workshop of another library: its tags say so.
    file = ScannedFile(row.id, row.path, row.size_bytes, row.modified_time_ns, row.duration_seconds)
    made = counted_file(origins, file, note_in(file) if arrival else None, lossless=lossless)
    if made.possible is not None:
        doubtful[row.path] = made.possible
    return CopyFacts(
        path=row.path,
        lossless=lossless,
        origin=made.origin,
        sound=made.sound,
        bitrate=row.bitrate,
        # 0.8.63: an outdated saved verdict ranks as unknown.
        integrity=classify_source_integrity(*effective_verdict(row)).classification,
        tag_status="none",
        sample_rate=row.sample_rate,
        channels=row.channels,
        size_bytes=row.size_bytes,
        duration=row.duration_seconds,
    )


def _assess(
    source: CopyFacts, existing: Sequence[CopyFacts], ranking: AuditSettings
) -> tuple[IntakeVerdict, str | None]:
    if not existing:
        return "new", None
    ranked = rank_copies(
        [source, *existing],
        order=ranking.quality_order,
        priority=ranking.location_priority,
        prefer_fitting_folders=False,
        quality=ranking.quality,
    )
    library = next(item for item in ranked if item.facts.path != source.path)
    if (
        ranked[0].facts.path == source.path
        and library.decided_by is not None
        and library.decided_by not in TIE_BREAK_CRITERIA
    ):
        if source.sound is not None and source.sound.changed:
            return "uncertain", library.facts.path
        return "better_copy", library.facts.path
    return "duplicate", library.facts.path

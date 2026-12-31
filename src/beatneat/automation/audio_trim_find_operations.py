"""Looking for songs to trim: the run, its findings and dismissing them (0.9.1).

``audio.trim.find`` reads the files (:mod:`beatneat.application.audio_trim_find`) and keeps what it
found, ``audio.trim.findings`` lists that, and ``audio.trim.dismiss`` puts findings aside or brings
them back. None of them changes an audio file. Each finding carries the ``request`` that
``audio.trim.preview`` takes, so trimming it is a separate, confirmed step. With another copy in
the Library the two are compared first (``offer`` is ``compare``), and the request is for somebody
who wants the cut all the same.

A record that cannot be read is an item of its own with a ``problem``: it never stops the page.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application.audio_trim_find import FindOptions, TrimFinder
from beatneat.application.library_statistics import library_filter
from beatneat.application.parallel_work import file_read_processes
from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.automation.decode_verify_runs import _NetworkPacer
from beatneat.db.audio_trim_repository import FINDING_STATES, AudioTrimRepository
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.left_out_files import LeftOutFiles, left_out_files
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audio_trim import TRIM_REASONS, TrimRequest
from beatneat.domain.trim_evidence import (
    CONFIDENCE_LABELS,
    TRIM_CONFIDENCES,
    TrimConfidence,
)
from beatneat.domain.trim_plan import SilenceChoices

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

MAX_FINDINGS_PAGE: Final = 500
MAX_DISMISSED: Final = 1_000
FINDING_REASONS: Final = (*TRIM_REASONS, "compare")
_BATCH: Final = 350
_NOT_READ: Final = (
    "What was kept about this song can't be read. Look for songs to trim again, or dismiss it."
)
_LOGGER = logging.getLogger(__name__)


def silence_choices(settings: UserSettings) -> SilenceChoices:
    """The three settings as the finder uses them."""

    return SilenceChoices(
        least_seconds=settings.audio_trim_silence_seconds,
        keep_seconds=settings.audio_trim_keep_seconds,
        level_db=float(settings.audio_trim_silence_level_db),
    )


def find_trims(
    service: AutomationService,
    *,
    paths: Sequence[Path] | None,
    again: bool,
    only_unreadable: bool,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
) -> dict[str, Any]:
    """Look at the files of the scope (``application/audio_trim_find.TrimFinder``). ``again``:
    read them although they were read before; ``only_unreadable``: the files the last look could
    not read, again."""

    if not service.derived_writes_allowed():
        raise ValueError(
            "Another BeatNeat program has write access. Looking for songs to trim needs it "
            "to keep what it finds."
        )
    settings = service._settings()
    ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable)
    if ffmpeg is None:
        raise ValueError("Set the ffmpeg executable in Settings to look for songs to trim.")
    pacer = _NetworkPacer(settings.decode_verify_share_pause_ms)
    finder = TrimFinder(
        service.session_factory,
        FindOptions(
            ffmpeg,
            min(settings.decode_verify_workers, file_read_processes(settings)),
            silence_choices(settings),
            settings.worker_processes,
        ),
        after_read=pacer.after,
        may_write=service.derived_writes_allowed,
    )
    scope = _scope(service, paths, only_unreadable=only_unreadable)
    # Counted with the scope: a scan that runs beside the look may find other files.
    left_out = _left_out(service, paths, only_unreadable=only_unreadable)
    found = finder.run(
        scope, again=again or only_unreadable, is_cancelled=is_cancelled, progress=progress
    )
    return {**found, **left_out.document()}


def _left_out(
    service: AutomationService, paths: Sequence[Path] | None, *, only_unreadable: bool
) -> LeftOutFiles:
    """The files of the scope that no look opens (0.9.10, ``db/left_out_files``). A file that the
    last scan could not read is no such file: the look reads its sound itself. And the files that
    the last look could not read are those the Library still has."""

    if only_unreadable:
        return LeftOutFiles()
    with service.session_factory() as session:
        return left_out_files(session, tracks=paths)


def _scope(
    service: AutomationService, paths: Sequence[Path] | None, *, only_unreadable: bool
) -> list[int]:
    table = InventoryRecordModel
    with service.session_factory() as session:
        statement = select(table.id).where(*scope_expressions(library_filter(session)))
        unreadable = frozenset(AudioTrimRepository(session).not_read()) if only_unreadable else None
        if paths is not None:
            keys = sorted({normalize_path(path) for path in paths})
            wanted = [
                statement.where(table.normalized_path.in_(batch)) for batch in batched(keys, _BATCH)
            ]
        elif unreadable is not None:
            wanted = [
                statement.where(table.id.in_(batch))
                for batch in batched(sorted(unreadable), _BATCH)
            ]
        else:
            wanted = [statement]
        return [
            track
            for one in wanted
            for track in session.scalars(one)
            if unreadable is None or track in unreadable
        ]


def list_findings(
    service: AutomationService,
    *,
    limit: int,
    offset: int,
    state: str,
    reasons: Sequence[str],
    confidences: Sequence[str],
    ids: Sequence[int],
) -> dict[str, Any]:
    """One page of findings with the request that trims each one."""

    if not 1 <= limit <= MAX_FINDINGS_PAGE or offset < 0:
        raise ValueError(f"Ask for 1-{MAX_FINDINGS_PAGE} findings from a place of 0 or later.")
    if state not in FINDING_STATES:
        raise ValueError(f"`state` is one of {', '.join(FINDING_STATES)}.")
    if not set(reasons) <= set(FINDING_REASONS):
        raise ValueError(f"`reasons` are of {', '.join(FINDING_REASONS)}.")
    if not set(confidences) <= set(TRIM_CONFIDENCES):
        raise ValueError(f"`confidences` are of {', '.join(TRIM_CONFIDENCES)}.")
    with service.session_factory() as session:
        repository = AudioTrimRepository(session)
        rows, total, counts = repository.page(
            limit=limit,
            offset=offset,
            state=state,  # type: ignore[arg-type]
            reasons=tuple(reasons),
            confidences=tuple(confidences),
            ids=tuple(ids),
        )
        measured, unreadable = repository.measured()
        left_out = left_out_files(session)
    return {
        "items": [_finding(row) for row in rows],
        "count": len(rows),
        "total": total,
        "offset": offset,
        "state": state,
        "counts": counts,
        "measured_files": measured,
        "unreadable_files": unreadable,
        **left_out.document(),
    }


def _finding(row: Mapping[str, Any]) -> dict[str, Any]:
    """One item of the page. A record that cannot be read says so and proposes nothing."""

    try:
        cut = _cut(row)
        problem = None
    except (ArithmeticError, LookupError, TypeError, ValueError) as error:
        _LOGGER.warning("Finding %s cannot be read: %s.", row["id"], type(error).__name__)
        cut, problem = dict(_NO_CUT), _NOT_READ
    evidence = row["evidence"]
    found = evidence.get("reasons")
    reasons = [_text(reason) for reason in found] if isinstance(found, list) else []
    confidence: TrimConfidence = row["confidence"] if problem is None else "check"
    return {
        "id": row["id"],
        "state": row["state"],
        "path": _text(row["path"]) or "",
        "track_id": row["track_id"],
        "title": _text(row["title"]),
        "artist": _text(row["artist"]),
        "album": _text(row["album"]),
        "offer": row["offer"],
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS[confidence],
        **cut,
        "reasons": [reason for reason in reasons if reason] if problem is None else [problem],
        **{name: _seconds(evidence.get(name)) or 0.0 for name in _MEASURED},
        "recording_seconds": _seconds(evidence.get("recording_seconds")),
        "other_copy": _text(row["copy_path"]),
        "found_at": row["found_at"],
        "problem": problem,
    }


_MEASURED: Final = ("overlap_start_seconds", "overlap_end_seconds")
_NO_CUT: Final[Mapping[str, Any]] = {
    "start_reason": None,
    "end_reason": None,
    "removed_start_seconds": 0.0,
    "removed_end_seconds": 0.0,
    "length_seconds": 0.0,
    "kept_seconds": 0.0,
    "request": None,
}


def _text(value: object) -> str | None:
    """A text as every reader of the answer can take it; anything else is left out."""

    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else None


def _seconds(value: object) -> float | None:
    if isinstance(value, int | float) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def _cut(row: Mapping[str, Any]) -> dict[str, Any]:
    """What would go at each end, and the request that trims the file while it is current."""

    rate, total = int(row["sample_rate"]), int(row["total_samples"])
    keep_from, keep_to = int(row["keep_from"]), int(row["keep_to"])
    request = None
    if row["current"] and (row["start_reason"] or row["end_reason"]):
        request = TrimRequest(
            path=row["path"],
            size_bytes=int(row["size_bytes"]),
            modified_time_ns=int(row["modified_time_ns"]),
            sample_rate=rate,
            total_samples=total,
            keep_from=keep_from,
            keep_to=keep_to,
            start_reason=row["start_reason"],
            end_reason=row["end_reason"],
        ).document()
    return {
        "start_reason": row["start_reason"],
        "end_reason": row["end_reason"],
        "removed_start_seconds": round(keep_from / rate, 3),
        "removed_end_seconds": round((total - keep_to) / rate, 3),
        "length_seconds": round(total / rate, 3),
        "kept_seconds": round((keep_to - keep_from) / rate, 3),
        "request": request,
    }


def dismiss_findings(
    service: AutomationService, *, ids: Sequence[int], restore: bool
) -> dict[str, Any]:
    """Put findings aside, or with ``restore`` back on the list."""

    if not 1 <= len(ids) <= MAX_DISMISSED:
        raise ValueError(f"Name 1-{MAX_DISMISSED} findings by their ids.")
    if not service.derived_writes_allowed():
        raise ValueError("Another BeatNeat program has write access. Nothing was changed.")
    with service.session_factory.begin() as session:
        changed = AudioTrimRepository(session).set_state(ids, "new" if restore else "dismissed")
    return {"changed": changed, "state": "new" if restore else "dismissed"}


__all__ = [
    "FINDING_REASONS",
    "MAX_DISMISSED",
    "MAX_FINDINGS_PAGE",
    "dismiss_findings",
    "find_trims",
    "list_findings",
    "silence_choices",
]

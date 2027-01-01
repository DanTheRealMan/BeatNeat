"""Library operation runs and reports for the lossy-origin audit."""

from __future__ import annotations

import base64
import csv
import io
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from functools import partial
from itertools import batched
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.library_statistics import library_filter
from beatneat.application.parallel_work import file_read_processes, ordered_map
from beatneat.audio.lossy_origin import SPECTROGRAM_SECONDS, render_spectrogram
from beatneat.audio.quality_analysis import analyse_detached, resolve_ffmpeg
from beatneat.automation.decode_verify_runs import AUDIO_SUFFIXES, _NetworkPacer
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.lossy_origin_repository import OriginRepository, OriginSource
from beatneat.domain.audio_quality import QualityProfile
from beatneat.domain.lossy_origin import OriginAssessment, assess_origin

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_SAVE_EVERY: Final = 32
_CSV_FIELDS: Final = ("path", "label", "confidence", "cutoff_hz", "evidence", "sensitivity")


def _library_origin(session: Session) -> OriginRepository:
    return OriginRepository(session, scope_expressions(library_filter(session)))


def audit_origin(
    service: AutomationService,
    *,
    paths: Sequence[Path] | None,
    is_cancelled: Callable[[], bool] | None,
    progress: Callable[[int, int, str], None] | None,
) -> dict[str, Any]:
    if not service.derived_writes_allowed():
        raise ValueError("The audit needs the inventory writer to be available.")
    settings = service._settings()
    sensitivity = settings.duplicate_copies_transcode_sensitivity
    cancelled = is_cancelled or (lambda: False)
    report = progress or (lambda _done, _total, _message: None)
    with service.session_factory() as session:
        selected = [
            source
            for source in _library_origin(session).sources(paths)
            if PureWindowsPath(source.path).suffix.casefold() in AUDIO_SUFFIXES
        ]
    needs_decode: list[OriginSource] = []
    needs_judgement: list[OriginSource] = []
    counts: Counter[str] = Counter()
    for source in selected:
        if source.verdict is None:
            needs_decode.append(source)
        elif source.sensitivity != sensitivity:
            needs_judgement.append(source)
        else:
            counts[source.verdict] += 1
    reused = sum(counts.values())
    skipped = 0
    total = len(selected)
    done = reused
    report(done, total, "Checking audio for signs of its source")
    for batch in batched(needs_judgement, _SAVE_EVERY):
        if cancelled():
            break
        with service.session_factory() as session:
            profiles = OriginRepository(session).profiles(
                [(source.path, *source.identity) for source in batch]
            )
        rejudged = []
        for source in batch:
            profile = profiles.get(source.key)
            if profile is None:
                needs_decode.append(source)
            else:
                rejudged.append((source, profile, assess_origin(profile, sensitivity)))
        saved = _save(service, rejudged, counts, sensitivity)
        reused += saved
        skipped += len(rejudged) - saved
        done += len(rejudged)
        report(done, total, "Applying the current sensitivity")

    ffmpeg = (
        resolve_ffmpeg(settings.ffmpeg_executable) if needs_decode and not cancelled() else None
    )
    if needs_decode and not cancelled() and ffmpeg is None:
        raise ValueError("Set the ffmpeg executable in Settings to measure the audio.")
    measured = 0
    if needs_decode and not cancelled():
        workers = min(settings.decode_verify_workers, file_read_processes(settings))
        pacer = _NetworkPacer(settings.decode_verify_share_pause_ms)
        measure = partial(analyse_detached, ffmpeg=ffmpeg, seconds=0, decode=True)
        pending = []
        with closing(
            ordered_map(
                measure,
                [source.path for source in needs_decode],
                processes=workers,
                shared_reads=True,
                window=workers,
                minimum_items=2,
                chunk_size=1,
                pause=pause_for_gui,
            )
        ) as outcomes:
            for source in needs_decode:
                if cancelled():
                    break
                path, document, identity, _reason = next(outcomes)
                pacer.after(path)
                if identity != source.identity or document is None:
                    skipped += 1
                else:
                    profile = QualityProfile.from_document(document)
                    pending.append((source, profile, assess_origin(profile, sensitivity)))
                if len(pending) >= _SAVE_EVERY:
                    saved = _save(service, pending, counts, sensitivity)
                    measured += saved
                    skipped += len(pending) - saved
                    pending.clear()
                done += 1
                report(done, total, "Checking audio for signs of its source")
        saved = _save(service, pending, counts, sensitivity)
        measured += saved
        skipped += len(pending) - saved
    return {
        "scope_count": total,
        "counts": dict(counts),
        "measured": measured,
        "reused": reused,
        "changed_or_unavailable": skipped,
        "cancelled": cancelled(),
        "media_changed": False,
    }


def _save(
    service: AutomationService,
    items: Sequence[tuple[OriginSource, QualityProfile, OriginAssessment]],
    counts: Counter[str],
    sensitivity: str,
) -> int:
    if not items:
        return 0
    if not service.derived_writes_allowed():
        raise ValueError(
            "The inventory writer became unavailable. Start the audit again to continue."
        )
    with service.session_factory.begin() as session:
        keys = _library_origin(session).save(items, sensitivity=sensitivity)
    counts.update(
        assessment.verdict for source, _profile, assessment in items if source.key in keys
    )
    return len(keys)


def list_origin(
    service: AutomationService, *, limit: int, offset: int, flagged_only: bool, csv_output: bool
) -> dict[str, Any]:
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError("Audio origin pagination is outside the supported bounds.")
    with service.session_factory() as session:
        items, total = _library_origin(session).page(
            limit=limit, offset=offset, flagged_only=flagged_only
        )
    result = {"items": items, "count": len(items), "total": total, "offset": offset}
    if csv_output:
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, _CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(items)
        result["csv"] = output.getvalue()
    return result


def spectrogram(service: AutomationService, path: Path) -> dict[str, Any]:
    with service.session_factory() as session:
        sources = _library_origin(session).sources([path])
    if not sources or PureWindowsPath(sources[0].path).suffix.casefold() not in AUDIO_SUFFIXES:
        raise ValueError("Select an available audio file in the Library.")
    source = sources[0]
    ffmpeg = resolve_ffmpeg(service._settings().ffmpeg_executable)
    if ffmpeg is None:
        raise ValueError("Set the ffmpeg executable in Settings to render a spectrogram.")
    image = render_spectrogram(Path(source.path), ffmpeg, source.identity)
    return {
        "path": source.path,
        "maximum_seconds": SPECTROGRAM_SECONDS,
        "media_type": "image/png",
        "image_base64": base64.b64encode(image).decode("ascii"),
    }

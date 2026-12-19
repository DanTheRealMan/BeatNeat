"""Repair a kept copy's repairable finding with the duplicates removal or swap (0.8.36 part DQ).

A copy whose only integrity findings are repairable (a truncated final frame, a wrong duration
header) is no longer removed for a clearly worse copy (``domain/audio_quality.repair_reasons``):
it is kept, and with ``duplicate_copies_repair_kept_copies`` = ``repair`` (the default) its repair
is part of the removal (``library.duplicates.remove.execute``) or the re-audit's swap
(``library.duplicates.reaudit.execute``). There is no new write path: each file goes through the
existing repairs, each previewed and then executed with its own confirmation:

* ``audio.repair_truncated_frames`` (trims the incomplete last MPEG frame, verified backup copy,
  receipt; Undo with full-file backups), and
* ``audio.repair_duration_header`` (rewrites the header that gives a wrong playing time, staged
  and verified, journaled).

A file the previews find nothing to repair in is left as it is (``not_needed``). Nothing here
raises: a refused or failed repair is reported with the file, which stays kept as it was.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# The previews take at most 256 files each.
_CHUNK: Final = 256


def repair_kept_copies(service: AutomationService, paths: Sequence[str]) -> list[dict[str, Any]]:
    """Repair what the existing repairs find in these kept copies (MP3s that exist); one entry
    per file: ``outcome`` ``repaired``, ``not_needed``, ``refused`` or ``failed``, and what
    each repair did."""

    files = [
        Path(path)
        for path in dict.fromkeys(paths)
        if Path(path).suffix.casefold() == ".mp3" and os.path.exists(path)
    ]
    results: dict[str, dict[str, Any]] = {str(path): {"path": str(path)} for path in files}
    for start in range(0, len(files), _CHUNK):
        chunk = files[start : start + _CHUNK]
        _truncated_frames(service, chunk, results)
        _duration_headers(service, chunk, results)
    for entry in results.values():
        done = [entry.get("truncated_frame"), entry.get("duration_header")]
        if any(item == "repaired" for item in done):
            entry["outcome"] = "repaired"
        elif any(item in {"failed", "refused"} for item in done):
            entry["outcome"] = "failed"
        elif any(item not in {None, "not_needed"} for item in done):
            entry["outcome"] = "refused"
        else:
            entry["outcome"] = "not_needed"
    return list(results.values())


def _truncated_frames(
    service: AutomationService, chunk: Sequence[Path], results: dict[str, dict[str, Any]]
) -> None:
    try:
        preview = service.preview_truncated_frame_repair(list(chunk))
    except (OSError, ValueError) as error:
        for path in chunk:
            results[str(path)].update(truncated_frame="failed", truncated_frame_error=str(error))
        return
    wanted = [Path(str(item["path"])) for item in preview["items"] if item.get("repairable")]
    for item in preview["items"]:
        if not item.get("repairable"):
            results.setdefault(str(item["path"]), {"path": str(item["path"])})[
                "truncated_frame"
            ] = "not_needed"
    if not wanted:
        return
    try:
        done = service.execute_truncated_frame_repair(wanted, str(preview["preview_id"]))
    except (OSError, ValueError) as error:
        for path in wanted:
            results[str(path)].update(truncated_frame="failed", truncated_frame_error=str(error))
        return
    for item in done.get("items") or []:
        entry = results.setdefault(str(item.get("path")), {"path": str(item.get("path"))})
        outcome = str(item.get("outcome") or "failed")
        entry["truncated_frame"] = outcome
        if item.get("operation_id"):
            entry["truncated_frame_operation_id"] = item["operation_id"]
        if outcome not in {"repaired", "not_needed"} and item.get("message"):
            entry["truncated_frame_error"] = str(item["message"])[:300]


def _duration_headers(
    service: AutomationService, chunk: Sequence[Path], results: dict[str, dict[str, Any]]
) -> None:
    present = [path for path in chunk if os.path.exists(path)]
    if not present:
        return
    try:
        preview = service.preview_duration_header_repair(present)
    except (OSError, ValueError) as error:
        for path in present:
            results[str(path)].update(duration_header="failed", duration_header_error=str(error))
        return
    items = list(preview.get("items") or [])
    ready = [Path(str(item["path"])) for item in items if item.get("status") == "ready"]
    for item in items:
        if item.get("status") != "ready":
            detail = results.setdefault(str(item["path"]), {"path": str(item["path"])})
            detail["duration_header"] = (
                "not_needed" if item.get("status") in {"not_needed", "skipped"} else "refused"
            )
            if item.get("manual_hint"):
                detail["duration_header_error"] = item["manual_hint"]
    confirmation = preview.get("confirmation_id")
    if not ready or not confirmation or not preview.get("executable", True):
        return
    try:
        done = service.execute_duration_header_repair(ready, confirmation_id=str(confirmation))
    except (OSError, ValueError) as error:
        for path in ready:
            results[str(path)].update(duration_header="failed", duration_header_error=str(error))
        return
    for item in done.get("results") or []:
        entry = results.setdefault(str(item.get("path")), {"path": str(item.get("path"))})
        state = str(item.get("state") or "FAILED")
        entry["duration_header"] = "repaired" if state == "REPAIRED" else state.casefold()
    if done.get("run_id"):
        for path in ready:
            results[str(path)]["duration_header_run_id"] = done["run_id"]


__all__ = ["repair_kept_copies"]

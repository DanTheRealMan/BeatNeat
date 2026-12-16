"""Combine interrupted/resumed production event streams into one exact batch audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--events", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _path_key(value: str) -> str:
    return str(PureWindowsPath(value)).casefold()


def _selection_paths(path: Path) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    selected = payload.get("selected") if isinstance(payload, dict) else None
    if not isinstance(selected, list):
        raise RuntimeError("The exact selection artifact has no selected list.")
    result: dict[str, str] = {}
    for item in selected:
        if not isinstance(item, dict):
            raise RuntimeError("The exact selection artifact contains an invalid item.")
        inventory = item.get("inventory_before")
        value = inventory.get("path") if isinstance(inventory, dict) else item.get("path")
        if not isinstance(value, str) or not value:
            raise RuntimeError("The exact selection artifact contains an item without a path.")
        key = _path_key(value)
        if key in result:
            raise RuntimeError(f"The exact selection contains a duplicate path: {value}")
        result[key] = value
    return result


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = round((len(ordered) - 1) * percentile)
    return ordered[index]


def _event_stream(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    counts: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    completed: dict[str, dict[str, Any]] = {}
    first: datetime | None = None
    last: datetime | None = None
    batch_completed_chunks: set[int] = set()
    declared_chunk_count = 0
    terminal_event_count = 0
    terminal_revision_count = 0
    with path.open("r", encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Malformed event JSON at {path}:{line_number}.") from exc
            if not isinstance(event, dict) or not isinstance(event.get("event"), str):
                raise RuntimeError(f"Invalid event document at {path}:{line_number}.")
            name = event["event"]
            counts[name] += 1
            chunk_count = event.get("chunk_count")
            if isinstance(chunk_count, int) and not isinstance(chunk_count, bool):
                declared_chunk_count = max(declared_chunk_count, chunk_count)
            if name == "batch_completed" and isinstance(event.get("chunk_index"), int):
                batch_completed_chunks.add(event["chunk_index"])
            observed = event.get("observed_at")
            if isinstance(observed, str):
                try:
                    timestamp = datetime.fromisoformat(observed)
                except ValueError as exc:
                    raise RuntimeError(
                        f"Invalid observed_at timestamp at {path}:{line_number}."
                    ) from exc
                first = timestamp if first is None or timestamp < first else first
                last = timestamp if last is None or timestamp > last else last
            if name != "track_completed":
                continue
            value = event.get("path")
            outcome = event.get("outcome")
            if not isinstance(value, str) or not value or not isinstance(outcome, str):
                raise RuntimeError(f"Invalid terminal track event at {path}:{line_number}.")
            key = _path_key(value)
            if key in completed:
                terminal_revision_count += 1
                previous_outcome = completed[key].get("outcome")
                if isinstance(previous_outcome, str):
                    outcomes[previous_outcome] -= 1
                    if outcomes[previous_outcome] <= 0:
                        del outcomes[previous_outcome]
            completed[key] = event
            outcomes[outcome] += 1
            terminal_event_count += 1

    complete = bool(declared_chunk_count and len(batch_completed_chunks) == declared_chunk_count)
    eta_errors: list[float] = []
    eta_absolute_errors: list[float] = []
    if complete and completed:
        terminal_times = [
            datetime.fromisoformat(str(event["observed_at"]))
            for event in completed.values()
            if isinstance(event.get("observed_at"), str)
        ]
        end = max(terminal_times)
        for event in completed.values():
            eta = event.get("eta_seconds")
            observed = event.get("observed_at")
            if (
                not isinstance(eta, (int, float))
                or isinstance(eta, bool)
                or not isinstance(observed, str)
            ):
                continue
            actual = max(0.0, (end - datetime.fromisoformat(observed)).total_seconds())
            error = float(eta) - actual
            eta_errors.append(error)
            eta_absolute_errors.append(abs(error))
    document = {
        "path": str(path),
        "sha256": _sha256(path),
        "event_count": sum(counts.values()),
        "event_counts": dict(sorted(counts.items())),
        "outcome_counts": dict(sorted(outcomes.items())),
        "terminal_track_count": len(completed),
        "terminal_event_count": terminal_event_count,
        "terminal_revision_count": terminal_revision_count,
        "declared_chunk_count": declared_chunk_count,
        "completed_chunk_count": len(batch_completed_chunks),
        "complete": complete,
        "first_observed_at": first.isoformat() if first is not None else None,
        "last_observed_at": last.isoformat() if last is not None else None,
        "active_seconds": (
            round((last - first).total_seconds(), 3)
            if first is not None and last is not None
            else None
        ),
        "eta_accuracy": {
            "sample_count": len(eta_errors),
            "median_signed_error_seconds": (
                round(statistics.median(eta_errors), 3) if eta_errors else None
            ),
            "median_absolute_error_seconds": (
                round(statistics.median(eta_absolute_errors), 3) if eta_absolute_errors else None
            ),
            "p90_absolute_error_seconds": (
                round(_percentile(eta_absolute_errors, 0.90) or 0.0, 3)
                if eta_absolute_errors
                else None
            ),
        },
    }
    return document, completed


def analyze(selection_path: Path, event_paths: list[Path]) -> dict[str, Any]:
    selected = _selection_paths(selection_path)
    streams: list[dict[str, Any]] = []
    terminal: dict[str, dict[str, Any]] = {}
    terminal_revision_count = 0
    for path in event_paths:
        stream, completed = _event_stream(path)
        overlap = set(terminal).intersection(completed)
        terminal_revision_count += int(stream.get("terminal_revision_count", 0)) + len(overlap)
        terminal.update(completed)
        streams.append(stream)
    outcomes = Counter(
        str(event["outcome"])
        for event in terminal.values()
        if isinstance(event.get("outcome"), str)
    )
    missing = [selected[key] for key in selected.keys() - terminal.keys()]
    extras = [terminal[key]["path"] for key in terminal.keys() - selected.keys()]
    active_seconds = sum(
        float(stream["active_seconds"])
        for stream in streams
        if isinstance(stream.get("active_seconds"), (int, float))
    )
    first_values = [
        datetime.fromisoformat(stream["first_observed_at"])
        for stream in streams
        if isinstance(stream.get("first_observed_at"), str)
    ]
    last_values = [
        datetime.fromisoformat(stream["last_observed_at"])
        for stream in streams
        if isinstance(stream.get("last_observed_at"), str)
    ]
    return {
        "schema_version": 1,
        "selection": {
            "path": str(selection_path),
            "sha256": _sha256(selection_path),
            "selected_count": len(selected),
        },
        "event_streams": streams,
        "terminal_track_count": len(terminal),
        "terminal_event_count": sum(
            int(stream.get("terminal_event_count", 0)) for stream in streams
        ),
        "terminal_revision_count": terminal_revision_count,
        "outcome_counts": dict(sorted(outcomes.items())),
        "missing_terminal_count": len(missing),
        "missing_terminal_paths": missing,
        "extra_terminal_count": len(extras),
        "extra_terminal_paths": extras,
        "active_seconds": round(active_seconds, 3),
        "active_seconds_per_track": (
            round(active_seconds / len(terminal), 6) if terminal else None
        ),
        "end_to_end_wall_seconds": (
            round((max(last_values) - min(first_values)).total_seconds(), 3)
            if first_values and last_values
            else None
        ),
        "complete": not missing and not extras and len(terminal) == len(selected),
    }


def main() -> int:
    args = _arguments()
    selection = args.selection.expanduser().absolute()
    events = [path.expanduser().absolute() for path in args.events]
    output = args.output.expanduser().absolute()
    document = analyze(selection, events)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(temporary, output)
    print(
        json.dumps(
            {key: value for key, value in document.items() if key != "event_streams"}, indent=2
        )
    )
    return 0 if document["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

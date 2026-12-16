"""Build an auditable exact selection for an interrupted production batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from beatneat.config import AppPaths


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _path_key(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def _load_completed_outcomes(events_path: Path) -> dict[str, tuple[int, str]]:
    outcomes: dict[str, tuple[int, str]] = {}
    with events_path.open("r", encoding="utf-8") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Malformed JSON event at {events_path}:{line_number}.") from exc
            if not isinstance(event, dict) or event.get("event") not in {
                "track_completed",
                "track_failed",
            }:
                continue
            path = event.get("path")
            outcome = "failed" if event.get("event") == "track_failed" else event.get("outcome")
            if isinstance(path, str) and isinstance(outcome, str):
                outcomes[_path_key(path)] = (line_number, outcome)
                if isinstance(event.get("target_path"), str):
                    outcomes[_path_key(event["target_path"])] = (line_number, outcome)
    return outcomes


def build_resume_selection(
    *,
    source_selection_path: Path,
    events_path: Path,
    output_path: Path,
    retry_outcomes: frozenset[str],
    current_paths_by_inventory_id: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    payload = json.loads(source_selection_path.read_text(encoding="utf-8"))
    raw_selected = payload.get("selected") if isinstance(payload, dict) else None
    if not isinstance(raw_selected, list):
        raise RuntimeError("The source selection does not contain a selected list.")

    completed_outcomes = _load_completed_outcomes(events_path)
    selected: list[dict[str, Any]] = []
    completed_success_count = 0
    retry_completed_count = 0
    never_completed_count = 0
    current_path_match_count = 0
    seen: set[str] = set()
    for entry in raw_selected:
        before = entry.get("inventory_before") if isinstance(entry, dict) else None
        path = before.get("path") if isinstance(before, dict) else None
        inventory_id = before.get("inventory_id") if isinstance(before, dict) else None
        if not isinstance(path, str) or not isinstance(inventory_id, int):
            raise RuntimeError("The source selection contains an invalid member path.")
        key = _path_key(path)
        if key in seen:
            raise RuntimeError(f"The source selection repeats a path: {path}")
        seen.add(key)
        latest = completed_outcomes.get(key)
        if current_paths_by_inventory_id is not None:
            current_path = current_paths_by_inventory_id.get(inventory_id)
            if current_path is not None:
                current = completed_outcomes.get(_path_key(current_path))
                if current is not None and (latest is None or current[0] > latest[0]):
                    latest = current
                    current_path_match_count += 1
        outcome = None if latest is None else latest[1]
        if outcome is None:
            never_completed_count += 1
            selected.append(entry)
        elif outcome in retry_outcomes:
            retry_completed_count += 1
            selected.append(entry)
        else:
            completed_success_count += 1

    result = {
        "created_at": datetime.now(UTC).isoformat(),
        "application_version": payload.get("application_version"),
        "execute_authorized": False,
        "selection_strategy": (
            "Exact members of the immutable source selection that either never emitted a "
            "terminal track_completed/track_failed event or completed with one of the "
            "declared retry outcomes."
        ),
        "source_selection": str(source_selection_path),
        "source_selection_sha256": _sha256(source_selection_path),
        "source_events": str(events_path),
        "source_events_sha256": _sha256(events_path),
        "retry_outcomes": sorted(retry_outcomes),
        "source_selected_count": len(raw_selected),
        "completed_success_count": completed_success_count,
        "retry_completed_count": retry_completed_count,
        "never_completed_count": never_completed_count,
        "current_inventory_path_match_count": current_path_match_count,
        "selected_count": len(selected),
        "selected": selected,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def _current_inventory_paths(source_selection_path: Path) -> dict[int, str]:
    """Load current indexed paths for immutable source-selection inventory IDs."""

    payload = json.loads(source_selection_path.read_text(encoding="utf-8"))
    raw_selected = payload.get("selected") if isinstance(payload, dict) else None
    if not isinstance(raw_selected, list):
        raise RuntimeError("The source selection does not contain a selected list.")
    inventory_ids = tuple(
        before["inventory_id"]
        for entry in raw_selected
        if isinstance(entry, dict)
        and isinstance((before := entry.get("inventory_before")), dict)
        and isinstance(before.get("inventory_id"), int)
    )
    paths: dict[int, str] = {}
    database = AppPaths.from_platform().database_path
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        connection.execute("PRAGMA query_only=ON")
        for start in range(0, len(inventory_ids), 900):
            chunk = inventory_ids[start : start + 900]
            placeholders = ",".join("?" for _ in chunk)
            rows = connection.execute(
                f"SELECT id, path FROM inventory_records WHERE id IN ({placeholders})", chunk
            )
            paths.update(rows)
    finally:
        connection.close()
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--retry-outcome",
        action="append",
        default=["recovery_capacity_required"],
        help="A terminal outcome that must remain in the resumed exact set.",
    )
    args = parser.parse_args()
    source_selection_path = args.selection.expanduser().absolute()
    result = build_resume_selection(
        source_selection_path=source_selection_path,
        events_path=args.events.expanduser().absolute(),
        output_path=args.output.expanduser().absolute(),
        retry_outcomes=frozenset(args.retry_outcome),
        current_paths_by_inventory_id=_current_inventory_paths(source_selection_path),
    )
    print(json.dumps({key: value for key, value in result.items() if key != "selected"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

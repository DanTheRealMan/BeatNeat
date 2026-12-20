"""Audit and optionally consolidate exact duplicate Plex album containers."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, cast

from beatneat import __version__
from beatneat.automation.service import AutomationService, _PlexProgressTracker
from beatneat.config import AppPaths


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _path_key(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def _is_under(path: str, prefix: str) -> bool:
    candidate = PureWindowsPath(path)
    root = PureWindowsPath(prefix)
    candidate_parts = tuple(part.casefold() for part in candidate.parts)
    root_parts = tuple(part.casefold() for part in root.parts)
    return (
        len(candidate_parts) >= len(root_parts) and candidate_parts[: len(root_parts)] == root_parts
    )


def _selection_paths(path: Path) -> tuple[str, ...]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    selected = payload.get("selected") if isinstance(payload, dict) else None
    if not isinstance(selected, list):
        raise RuntimeError(f"Selection artifact has no selected list: {path}")
    paths: list[str] = []
    for entry in selected:
        if not isinstance(entry, dict):
            continue
        direct = entry.get("path")
        before = entry.get("inventory_before")
        candidate = (
            direct
            if isinstance(direct, str)
            else (before.get("path") if isinstance(before, dict) else None)
        )
        if isinstance(candidate, str) and candidate:
            paths.append(candidate)
    return tuple(paths)


def _event_paths(
    path: Path,
    *,
    allow_malformed: bool = False,
    malformed_lines: list[int] | None = None,
) -> tuple[str, ...]:
    paths: list[str] = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                if allow_malformed:
                    if malformed_lines is not None:
                        malformed_lines.append(line_number)
                    continue
                raise RuntimeError(f"Malformed JSON event at {path}:{line_number}.") from exc
            if not isinstance(event, dict) or event.get("event") != "track_completed":
                continue
            target = event.get("target_path")
            source = event.get("path")
            candidate = target if isinstance(target, str) and target else source
            if isinstance(candidate, str) and candidate:
                paths.append(candidate)
    return tuple(paths)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, action="append", default=[])
    parser.add_argument("--events", type=Path, action="append", default=[])
    parser.add_argument("--exclude-prefix", action="append", default=[])
    parser.add_argument("--output-prefix", type=Path, required=True)
    parser.add_argument(
        "--allow-malformed-events",
        action="store_true",
        help=(
            "Record and skip malformed lines in legacy append-only event logs while retaining "
            "every independently valid completed-track record. The default is fail-closed."
        ),
    )
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    artifacts = tuple(
        dict.fromkeys(path.expanduser().absolute() for path in (*args.selection, *args.events))
    )
    if not artifacts:
        raise RuntimeError("At least one exact selection or event artifact is required.")
    candidates = [
        candidate
        for path in args.selection
        for candidate in _selection_paths(path.expanduser().absolute())
    ]
    event_parse_diagnostics: list[dict[str, Any]] = []
    for raw_path in args.events:
        path = raw_path.expanduser().absolute()
        malformed_lines: list[int] = []
        candidates.extend(
            _event_paths(
                path,
                allow_malformed=bool(args.allow_malformed_events),
                malformed_lines=malformed_lines,
            )
        )
        if malformed_lines:
            event_parse_diagnostics.append(
                {
                    "path": str(path),
                    "malformed_line_count": len(malformed_lines),
                    "malformed_lines": malformed_lines,
                }
            )
    exclusions = tuple(str(PureWindowsPath(value)) for value in args.exclude_prefix)
    selected: list[Path] = []
    missing: list[str] = []
    excluded: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = _path_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        if any(_is_under(candidate, prefix) for prefix in exclusions):
            excluded.append(candidate)
        elif not Path(candidate).is_file():
            missing.append(candidate)
        else:
            selected.append(Path(candidate))
    if not selected:
        raise RuntimeError("No current exact media paths remained for Plex album auditing.")

    prefix = args.output_prefix.expanduser().absolute()
    selection_path = prefix.with_name(prefix.name + "-selection.json")
    result_path = prefix.with_name(prefix.name + "-result.json")
    service = AutomationService.open(AppPaths.from_platform())
    try:
        _settings, client, _mapper = service._configured_plex(validate_connection=True)
        comparison = service.compare_plex(
            selected,
            verify_artwork_content=False,
            # Provider-backed aliases (for example Lady A / Lady Antebellum) are already
            # conservative verified identities used by normal synchronization. Retain that
            # authority here so a display-name evolution cannot strand otherwise exact album
            # containers, while the parent-membership guard still prevents title-only merges.
            allow_artist_aliases=True,
        )
        groups = service._plex_album_consolidation_groups(comparison)
        selection_document = {
            "schema_version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "application_version": __version__,
            "execute_authorized": bool(args.execute),
            "selection_strategy": (
                "Exact current files from preserved production artifacts, excluding configured "
                "prefixes; metadata must already verify and complete Plex album membership must "
                "exactly equal each cohort before any parent merge."
            ),
            "plex_match_invoked": False,
            "source_artifacts": [
                {"path": str(path), "sha256": _sha256(path)} for path in artifacts
            ],
            "event_parse_diagnostics": event_parse_diagnostics,
            "excluded_prefixes": list(exclusions),
            "source_path_count": len(candidates),
            "selected_count": len(selected),
            "missing_count": len(missing),
            "missing_paths": missing,
            "excluded_count": len(excluded),
            "comparison_counts": comparison.get("counts", {}),
            "candidate_group_count": len(groups),
            "candidate_parent_count": sum(
                len(cast(tuple[str, ...], group["parent_rating_keys"])) for group in groups
            ),
            "candidate_groups": [
                {
                    "release": group["identity"],
                    "parent_rating_keys": list(cast(tuple[str, ...], group["parent_rating_keys"])),
                    "source_paths": [
                        str(item.get("source_path", ""))
                        for item in cast(list[dict[str, Any]], group["items"])
                    ],
                }
                for group in groups
            ],
        }
        selection_path.parent.mkdir(parents=True, exist_ok=True)
        selection_path.write_text(
            json.dumps(selection_document, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "selection_path": str(selection_path),
                    "selected_count": len(selected),
                    "comparison_counts": comparison.get("counts", {}),
                    "candidate_group_count": len(groups),
                    "execute_authorized": bool(args.execute),
                },
                indent=2,
            ),
            flush=True,
        )
        if not args.execute:
            return 0
        failures: list[dict[str, str]] = []
        tracker = _PlexProgressTracker(total=max(1, len(groups)), callback=None)
        merged_groups, merged_parents, skipped_count, skipped_items = (
            service._consolidate_plex_album_parents(
                client,
                comparison,
                is_cancelled=None,
                tracker=tracker,
                failed_items=failures,
            )
        )
        result = {
            "schema_version": 1,
            "completed_at": datetime.now(UTC).isoformat(),
            "application_version": __version__,
            "selection_path": str(selection_path),
            "selection_sha256": _sha256(selection_path),
            "plex_match_invoked": False,
            "selected_count": len(selected),
            "candidate_group_count": len(groups),
            "merged_group_count": merged_groups,
            "merged_parent_count": merged_parents,
            "skipped_count": skipped_count,
            "skipped_items": skipped_items,
            "failed_count": len(failures),
            "failed_items": failures,
            "progress_events": tracker.events,
            "plex_mutation_concurrency": service._plex_mutation_coordinator.snapshot(),
        }
        result_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    key: value
                    for key, value in result.items()
                    if not key.endswith("items") and key != "progress_events"
                },
                indent=2,
            ),
            flush=True,
        )
        return 1 if failures else 0
    finally:
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())

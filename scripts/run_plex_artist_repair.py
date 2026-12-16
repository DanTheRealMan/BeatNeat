"""Audit and repair the Plex track Artist missed by historical synchronization.

Preview builds an immutable exact selection from prior production summaries and fresh Plex reads.
Execution changes only Plex's track Artist field, never media files, Album/Album Artist, or
Plex Match. Each affected Artist entity is refreshed once after the exact track values converge.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import stat
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, cast

from sqlalchemy import select

from beatneat import __version__
from beatneat.automation.serialization import jsonable
from beatneat.automation.service import AutomationService, _PlexProgressTracker
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--summary-glob",
        action="append",
        default=[r"C:\Temp\mp3-cleaner-*-summary.json"],
    )
    parser.add_argument(
        "--event-glob",
        action="append",
        default=[r"C:\Temp\mp3-cleaner-*-events.jsonl"],
        help=(
            "Include completed tracks from append-only production event logs. This covers "
            "interrupted runs and no-change tracks that have no completed summary."
        ),
    )
    parser.add_argument(
        "--exclude-prefix",
        type=Path,
        action="append",
        required=True,
        help=(
            "Windows library folder whose exact path and descendants are never selected, such "
            r"as a hand-managed D:\Music\Incoming; required, repeat for multiple folders."
        ),
    )
    parser.add_argument(
        "--selection",
        type=Path,
        help="Reuse and revalidate an exact preview selection instead of rebuilding it.",
    )
    parser.add_argument(
        "--output-prefix",
        type=Path,
        default=Path(rf"C:\Temp\mp3-cleaner-plex-artist-repair-v{__version__}"),
    )
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(jsonable(value), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _path_key(path: Path | str) -> str:
    """Return a deterministic key without resolving mapped network drives.

    ``Path.resolve()`` can alternate between a mapped-drive path and extended UNC syntax
    while a Windows network share is busy.  Exact repair artifacts already contain
    absolute inventory paths, so lexical Windows normalization is both sufficient and
    stable for the preview-to-execution guard.
    """

    return str(PureWindowsPath(os.fspath(path))).casefold()


def _is_under(path: Path | str, prefixes: tuple[Path, ...]) -> bool:
    key = str(PureWindowsPath(os.fspath(path))).casefold().rstrip("\\/")
    return any(
        key == (parent := str(PureWindowsPath(prefix)).casefold().rstrip("\\/"))
        or key.startswith(parent + "\\")
        for prefix in prefixes
    )


def historical_inventory_ids(
    patterns: list[str], *, exclude_prefixes: tuple[Path, ...]
) -> tuple[tuple[int, ...], list[dict[str, Any]]]:
    """Collect only IDs with prior Plex result evidence and preserve artifact hashes."""

    ids: list[int] = []
    artifacts: list[dict[str, Any]] = []
    summary_paths = sorted(
        {
            Path(raw_path)
            for pattern in patterns
            for raw_path in glob.glob(pattern)
            if not raw_path.endswith("final-summary.json")
        }
    )
    for summary_path in summary_paths:
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        details = payload.get("details") if isinstance(payload, dict) else None
        if not isinstance(details, list):
            continue
        found = 0
        for detail in details:
            if not isinstance(detail, dict):
                continue
            inventory_id = detail.get("inventory_id")
            historical_path = detail.get("path_after") or detail.get("path_before")
            plex_verification = detail.get("plex_verification")
            plex_after = detail.get("plex_after")
            has_plex_evidence = isinstance(plex_after, dict) or (
                isinstance(plex_verification, dict)
                and plex_verification.get("status") in {"synchronized", "different"}
            )
            if (
                not isinstance(inventory_id, int)
                or not isinstance(historical_path, str)
                or _is_under(historical_path, exclude_prefixes)
                or not has_plex_evidence
            ):
                continue
            ids.append(inventory_id)
            found += 1
        if found:
            artifacts.append(
                {
                    "path": str(summary_path),
                    "sha256": _sha256(summary_path),
                    "eligible_detail_count": found,
                }
            )
    return tuple(dict.fromkeys(ids)), artifacts


def historical_inventory_paths(
    patterns: list[str], *, exclude_prefixes: tuple[Path, ...]
) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    """Collect completed track paths from event logs and hash every contributing artifact."""

    paths: dict[str, str] = {}
    artifacts: list[dict[str, Any]] = []
    event_paths = sorted(
        {Path(raw_path) for pattern in patterns for raw_path in glob.glob(pattern)}
    )
    for event_path in event_paths:
        found = 0
        try:
            with event_path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except (UnicodeError, json.JSONDecodeError):
                        continue
                    historical_path = event.get("path") if isinstance(event, dict) else None
                    if (
                        not isinstance(event, dict)
                        or event.get("event") != "track_completed"
                        or not isinstance(historical_path, str)
                        or _is_under(historical_path, exclude_prefixes)
                    ):
                        continue
                    paths.setdefault(_path_key(historical_path), historical_path)
                    found += 1
        except OSError:
            continue
        if found:
            artifacts.append(
                {
                    "path": str(event_path),
                    "sha256": _sha256(event_path),
                    "eligible_event_count": found,
                }
            )
    return tuple(paths.values()), artifacts


def resolve_historical_inventory_ids(
    service: AutomationService,
    *,
    inventory_ids: tuple[int, ...],
    historical_paths: tuple[str, ...],
) -> tuple[tuple[int, ...], int]:
    """Resolve event-only paths through the exact indexed inventory path."""

    normalized_paths = tuple(dict.fromkeys(normalize_path(Path(path)) for path in historical_paths))
    resolved_by_path: dict[str, int] = {}
    with service.session_factory() as session:
        for start in range(0, len(normalized_paths), 900):
            chunk = normalized_paths[start : start + 900]
            rows = session.execute(
                select(InventoryRecordModel.id, InventoryRecordModel.normalized_path).where(
                    InventoryRecordModel.normalized_path.in_(chunk)
                )
            )
            for inventory_id, normalized_path in rows:
                resolved_by_path[normalized_path] = inventory_id
    resolved_ids = tuple(
        resolved_by_path[path] for path in normalized_paths if path in resolved_by_path
    )
    combined = tuple(dict.fromkeys((*inventory_ids, *resolved_ids)))
    return combined, len(normalized_paths) - len(resolved_by_path)


def _selection_digest(entries: list[dict[str, Any]]) -> str:
    payload = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _revalidated_source_stat(
    path: Path, *, retry_delays: tuple[float, ...] = (0.25, 1.0)
) -> os.stat_result:
    """Read a network source identity with bounded retries for transient NAS misses."""

    last_error: OSError | None = None
    for attempt in range(len(retry_delays) + 1):
        if attempt:
            time.sleep(retry_delays[attempt - 1])
        try:
            result = path.stat()
        except OSError as exc:
            last_error = exc
            continue
        if stat.S_ISREG(result.st_mode):
            return result
        last_error = OSError(f"Source is not a regular file: {path}")
    detail = f": {last_error}" if last_error is not None else ""
    raise RuntimeError(f"Exact repair source is unavailable after bounded retries: {path}{detail}")


def build_selection(
    service: AutomationService,
    *,
    inventory_ids: tuple[int, ...],
    artifacts: list[dict[str, Any]],
    exclude_prefixes: tuple[Path, ...],
) -> dict[str, Any]:
    """Freshly compare the historical scope and retain only real track-Artist differences."""

    models: dict[int, InventoryRecordModel] = {}
    with service.session_factory() as session:
        for start in range(0, len(inventory_ids), 900):
            chunk = inventory_ids[start : start + 900]
            for db_model in session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.id.in_(chunk))
            ):
                models[db_model.id] = db_model
    eligible: list[InventoryRecordModel] = []
    counts: Counter[str] = Counter()
    for inventory_id in inventory_ids:
        model = models.get(inventory_id)
        if model is None:
            counts["missing_inventory"] += 1
            continue
        path = Path(model.path)
        if _is_under(path, exclude_prefixes):
            counts["excluded_prefix"] += 1
            continue
        if (
            model.status != "ok"
            or model.metadata_state != "read"
            or not model.artist
            or not path.is_file()
        ):
            counts["unavailable_or_missing_artist"] += 1
            continue
        eligible.append(model)
    paths = [Path(model.path) for model in eligible]
    comparison = (
        service.compare_plex(
            paths,
            progress=lambda completed, total, message: print(
                f"Plex Artist audit {completed:,}/{total:,} · {message}", flush=True
            ),
            verify_artwork_content=False,
            allow_artist_aliases=False,
        )
        if paths
        else {"items": [], "lookup_performance": {}}
    )
    by_path = {
        _path_key(str(item.get("source_path", ""))): item
        for item in cast(list[dict[str, Any]], comparison.get("items", []))
    }
    entries: list[dict[str, Any]] = []
    for model in eligible:
        path = Path(model.path)
        item = by_path.get(_path_key(path))
        if item is None or item.get("status") == "not_in_plex":
            counts["not_in_plex"] += 1
            continue
        differences = item.get("differences")
        expected = item.get("effective_expected", item.get("expected"))
        artist_difference = differences.get("artist") if isinstance(differences, dict) else None
        expected_artist = expected.get("artist") if isinstance(expected, dict) else None
        if artist_difference is None or not isinstance(expected_artist, str):
            counts["artist_already_synchronized"] += 1
            continue
        stat = path.stat()
        entries.append(
            {
                "inventory_id": model.id,
                "path": str(path),
                "size_bytes": stat.st_size,
                "modified_time_ns": stat.st_mtime_ns,
                "rating_key": item.get("rating_key"),
                "artist_rating_key": item.get("artist_rating_key"),
                "expected_artist": expected_artist,
                "plex_artist_before": artist_difference[1],
                "match_strategy": item.get("match_strategy"),
            }
        )
        counts["selected_artist_difference"] += 1
    return {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "application_version": __version__,
        "selection_strategy": (
            "Every unique Inventory ID with Plex result evidence in hashed production summaries "
            "plus every completed track resolved from hashed append-only event logs; current "
            "readable media outside excluded prefixes; fresh exact Plex path match; track Artist "
            "independently different under the corrected field mapping."
        ),
        "plex_match_invoked": False,
        "historical_inventory_count": len(inventory_ids),
        "fresh_audit_count": len(eligible),
        "counts": dict(counts),
        "source_artifacts": artifacts,
        "excluded_prefixes": [str(prefix) for prefix in exclude_prefixes],
        "selected_count": len(entries),
        "selection_sha256": _selection_digest(entries),
        "selected": entries,
        "lookup_performance": comparison.get("lookup_performance", {}),
    }


def _validated_entries(selection: dict[str, Any]) -> list[dict[str, Any]]:
    entries = selection.get("selected")
    if selection.get("schema_version") != 1 or not isinstance(entries, list):
        raise RuntimeError("The Plex Artist repair selection is invalid.")
    typed = [entry for entry in entries if isinstance(entry, dict)]
    if len(typed) != len(entries) or _selection_digest(typed) != selection.get("selection_sha256"):
        raise RuntimeError("The Plex Artist repair selection digest does not match its members.")
    return typed


def _artist_items(comparison: dict[str, Any], wanted_paths: set[str]) -> list[dict[str, Any]]:
    return [
        item
        for item in cast(list[dict[str, Any]], comparison.get("items", []))
        if _path_key(str(item.get("source_path", ""))) in wanted_paths
        and item.get("status") == "different"
        and isinstance(item.get("differences"), dict)
        and "artist" in cast(dict[str, Any], item["differences"])
        and isinstance(item.get("rating_key"), str)
    ]


def _orphaned_artist_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return residuals whose Plex album points to no live Artist entity."""

    return [
        item
        for item in items
        if not item.get("artist_rating_key") and item.get("artwork_rating_key")
    ]


def _converged_artist_refresh_paths(
    comparison: dict[str, Any], actionable_paths: set[str]
) -> set[str]:
    """Return only newly repaired paths that converged before artist enrichment."""

    return {
        str(item.get("source_path", ""))
        for item in cast(list[dict[str, Any]], comparison.get("items", []))
        if _path_key(str(item.get("source_path", ""))) in actionable_paths
        and not (
            isinstance(item.get("differences"), dict)
            and "artist" in cast(dict[str, Any], item["differences"])
        )
    }


def _apply_artist_items(
    service: AutomationService,
    client: Any,
    library_key: str,
    items: list[dict[str, Any]],
) -> tuple[int, list[dict[str, str]]]:
    failures: list[dict[str, str]] = []
    updated = 0
    with ThreadPoolExecutor(
        max_workers=min(8, max(1, len(items))), thread_name_prefix="plex-artist-repair"
    ) as executor:
        futures: dict[Future[tuple[int, int]], dict[str, Any]] = {
            executor.submit(
                service._update_plex_comparison,
                client,
                library_key,
                item,
                allowed_fields={"artist"},
            ): item
            for item in items
        }
        for future in as_completed(futures):
            item = futures[future]
            try:
                changed, _refreshed = future.result()
            except (RuntimeError, TypeError, ValueError) as exc:
                failures.append(
                    {
                        "path": str(item.get("source_path", "")),
                        "message": f"{type(exc).__name__}: {exc}",
                    }
                )
            else:
                updated += changed
    return updated, failures


def execute_selection(service: AutomationService, selection: dict[str, Any]) -> dict[str, Any]:
    """Revalidate and write only the selected Plex track Artist values."""

    started = time.monotonic()
    entries = _validated_entries(selection)
    if not entries:
        return {
            "application_version": __version__,
            "finished_at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "selection_sha256": selection["selection_sha256"],
            "selected_count": 0,
            "actionable_at_execution_count": 0,
            "metadata_update_count": 0,
            "metadata_retry_count": 0,
            "late_stabilization_retry_count": 0,
            "late_stabilization_round_count": 0,
            "orphaned_album_artist_count": 0,
            "artist_metadata_refresh_count": 0,
            "artist_metadata_refresh_skipped_count": 0,
            "artist_metadata_refresh_settled": True,
            "remaining_artist_difference_count": 0,
            "failed_count": 0,
            "failed_items": [],
            "plex_match_invoked": False,
            "verification": {"items": [], "count": 0},
        }
    ids = [cast(int, entry["inventory_id"]) for entry in entries]
    models: dict[int, InventoryRecordModel] = {}
    with service.session_factory() as session:
        for start in range(0, len(ids), 900):
            statement = select(InventoryRecordModel).where(
                InventoryRecordModel.id.in_(ids[start : start + 900])
            )
            for db_model in session.scalars(statement):
                models[db_model.id] = db_model
    exact_paths: list[Path] = []
    for entry in entries:
        model = models.get(cast(int, entry["inventory_id"]))
        path = Path(cast(str, entry["path"]))
        if model is None:
            raise RuntimeError(f"Exact repair inventory member no longer exists: {path}")
        if _path_key(model.path) != _path_key(path):
            raise RuntimeError(f"Exact repair member path changed after preview: {path}")
        source_stat = _revalidated_source_stat(path)
        if (
            source_stat.st_size != entry.get("size_bytes")
            or source_stat.st_mtime_ns != entry.get("modified_time_ns")
            or " ".join((model.artist or "").split()) != entry.get("expected_artist")
        ):
            raise RuntimeError(f"Exact repair member identity changed after preview: {path}")
        exact_paths.append(path)

    before = service.compare_plex(
        exact_paths,
        verify_artwork_content=False,
        allow_artist_aliases=False,
    )
    wanted = {_path_key(path) for path in exact_paths}
    actionable = _artist_items(before, wanted)
    selected_by_path = {_path_key(cast(str, entry["path"])): entry for entry in entries}
    for item in actionable:
        selected = selected_by_path[_path_key(cast(str, item["source_path"]))]
        expected = item.get("effective_expected", item.get("expected"))
        if (
            item.get("rating_key") != selected.get("rating_key")
            or not isinstance(expected, dict)
            or expected.get("artist") != selected.get("expected_artist")
        ):
            raise RuntimeError(
                f"Plex identity or expected Artist changed after preview: {item['source_path']}"
            )

    settings, client, _mapper = service._configured_plex()
    library_key = settings.plex_library_key or ""
    updated, failures = _apply_artist_items(service, client, library_key, actionable)
    actionable_paths = {_path_key(str(item.get("source_path", ""))) for item in actionable}
    tracker = _PlexProgressTracker(total=max(1, len(actionable)), callback=None)
    verification = service._poll_plex_comparison(
        exact_paths,
        pending_statuses={"different", "not_in_plex"},
        delays=(0.5, 1.0, 2.0, 4.0),
        is_cancelled=None,
        tracker=tracker,
        stage="verifying_artist_repair",
        retry_difference_fields={"artist"},
        verify_artwork_content=False,
        allow_artist_aliases=False,
    )
    residual = _artist_items(verification, wanted)
    orphaned = _orphaned_artist_items(residual)
    orphaned_paths = {_path_key(str(item.get("source_path", ""))) for item in orphaned}
    failures.extend(
        {
            "path": str(item.get("source_path", "")),
            "message": (
                "Plex accepted but discarded the locked Artist update because this track's "
                "album points to a missing Artist entity. Plex's own album editor also cannot "
                "repair that orphan; re-add or rematch only this Plex album, then retry Artist "
                "synchronization. BeatNeat did not invoke Match automatically."
            ),
        }
        for item in orphaned
    )
    residual = [
        item
        for item in residual
        if _path_key(str(item.get("source_path", ""))) not in orphaned_paths
    ]
    retry_updated, retry_failures = _apply_artist_items(service, client, library_key, residual)
    failures.extend(retry_failures)
    updated += retry_updated
    if residual:
        verification = service._poll_plex_comparison(
            exact_paths,
            pending_statuses={"different"},
            delays=(0.5, 1.0, 2.0, 4.0),
            is_cancelled=None,
            tracker=tracker,
            stage="verifying_artist_retry",
            retry_difference_fields={"artist"},
            verify_artwork_content=False,
            allow_artist_aliases=False,
        )

    refresh_paths = _converged_artist_refresh_paths(verification, actionable_paths)
    artist_refresh_count, artist_refresh_skipped = service._refresh_plex_artist_metadata(
        client,
        verification,
        requested_paths=refresh_paths,
        is_cancelled=None,
        tracker=tracker,
        failed_items=failures,
    )
    artist_refresh_settled = True
    if artist_refresh_count:
        artist_refresh_settled = service._wait_for_plex_scan(
            client,
            library_key,
            is_cancelled=None,
            tracker=tracker,
            stage="enriching_artists",
            operation_label="Artist metadata refresh",
        )
        verification = service._poll_plex_comparison(
            exact_paths,
            pending_statuses={"different", "not_in_plex"},
            delays=(0.5, 1.0, 2.0, 4.0),
            is_cancelled=None,
            tracker=tracker,
            stage="verifying_artist_enrichment",
            retry_difference_fields={"artist"},
            verify_artwork_content=False,
            allow_artist_aliases=False,
        )
        drift = _artist_items(verification, wanted)
        restored, restore_failures = _apply_artist_items(service, client, library_key, drift)
        updated += restored
        failures.extend(restore_failures)
        if drift:
            verification = service._poll_plex_comparison(
                exact_paths,
                pending_statuses={"different"},
                delays=(0.5, 1.0, 2.0, 4.0),
                is_cancelled=None,
                tracker=tracker,
                stage="verifying_artist_enrichment_restore",
                retry_difference_fields={"artist"},
                verify_artwork_content=False,
                allow_artist_aliases=False,
            )

    # Plex artist-entity enrichment can finish a little after its library activity settles.
    # Reapply only the exact residual track Artists, without refreshing the artist entity again,
    # and verify those paths independently. This prevents a late agent write from undoing an
    # otherwise successful locked Artist edit while keeping retries tightly bounded.
    late_stabilization_retry_count = 0
    late_stabilization_round_count = 0
    for delays in ((1.0, 2.0, 4.0), (2.0, 4.0, 8.0)):
        late_residual = [
            item
            for item in _artist_items(verification, wanted)
            if _path_key(str(item.get("source_path", ""))) not in orphaned_paths
        ]
        if not late_residual:
            break
        late_stabilization_round_count += 1
        late_stabilization_retry_count += len(late_residual)
        restored, restore_failures = _apply_artist_items(
            service, client, library_key, late_residual
        )
        updated += restored
        failures.extend(restore_failures)
        late_paths = [Path(cast(str, item["source_path"])) for item in late_residual]
        targeted = service._poll_plex_comparison(
            late_paths,
            pending_statuses={"different"},
            delays=delays,
            is_cancelled=None,
            tracker=tracker,
            stage="stabilizing_artist_after_enrichment",
            retry_difference_fields={"artist"},
            verify_artwork_content=False,
            allow_artist_aliases=False,
        )
        verification = service._merge_plex_comparisons(verification, targeted)

    final_items = cast(list[dict[str, Any]], verification.get("items", []))
    remaining_artist_differences = sum(
        isinstance(item.get("differences"), dict)
        and "artist" in cast(dict[str, Any], item["differences"])
        for item in final_items
    )
    return {
        "application_version": __version__,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "selection_sha256": selection["selection_sha256"],
        "selected_count": len(entries),
        "actionable_at_execution_count": len(actionable),
        "metadata_update_count": updated,
        "metadata_retry_count": len(residual),
        "late_stabilization_retry_count": late_stabilization_retry_count,
        "late_stabilization_round_count": late_stabilization_round_count,
        "orphaned_album_artist_count": len(orphaned),
        "artist_metadata_refresh_count": artist_refresh_count,
        "artist_metadata_refresh_skipped_count": artist_refresh_skipped,
        "artist_metadata_refresh_settled": artist_refresh_settled,
        "remaining_artist_difference_count": remaining_artist_differences,
        "failed_count": len(failures),
        "failed_items": failures,
        "plex_match_invoked": False,
        "verification": verification,
    }


def main() -> int:
    args = _arguments()
    output_prefix = args.output_prefix.expanduser().absolute()
    service = AutomationService.open(AppPaths.from_platform())
    try:
        if args.selection is None:
            summary_inventory_ids, summary_artifacts = historical_inventory_ids(
                args.summary_glob,
                exclude_prefixes=tuple(args.exclude_prefix),
            )
            historical_paths, event_artifacts = historical_inventory_paths(
                args.event_glob,
                exclude_prefixes=tuple(args.exclude_prefix),
            )
            inventory_ids, unresolved_event_paths = resolve_historical_inventory_ids(
                service,
                inventory_ids=summary_inventory_ids,
                historical_paths=historical_paths,
            )
            selection = build_selection(
                service,
                inventory_ids=inventory_ids,
                artifacts=[*summary_artifacts, *event_artifacts],
                exclude_prefixes=tuple(args.exclude_prefix),
            )
            selection["historical_event_path_count"] = len(historical_paths)
            selection["unresolved_historical_event_path_count"] = unresolved_event_paths
            selection_path = output_prefix.with_name(output_prefix.name + "-selection.json")
            _write_json(selection_path, selection)
        else:
            selection_path = args.selection.expanduser().absolute()
            selection = json.loads(selection_path.read_text(encoding="utf-8"))
            if not isinstance(selection, dict):
                raise RuntimeError("The Plex Artist repair selection must be a JSON object.")
            _validated_entries(selection)
        print(
            f"Plex Artist audit selected {selection['selected_count']:,} exact difference(s) "
            f"from {selection.get('historical_inventory_count', 0):,} historical track(s).",
            flush=True,
        )
        if not args.execute:
            print(f"Preview saved to {selection_path}. Add --execute to apply it.", flush=True)
            return 0
        result = execute_selection(service, selection)
        summary_path = output_prefix.with_name(output_prefix.name + "-summary.json")
        _write_json(summary_path, result)
        print(f"Summary saved to {summary_path}", flush=True)
        return (
            0
            if not result["failed_count"] and not result["remaining_artist_difference_count"]
            else 2
        )
    finally:
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())

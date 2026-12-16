"""Repair original-release artwork for audited prior Full Auto + Plex batches.

The utility is preview-only unless ``--execute`` is supplied. It reconstructs the exact historical
scope from production summary artifacts, resolves every member by immutable Inventory ID, rejects
collection-like or unstructured release evidence, and permits the transaction service to narrow
each write only to the verified historical album cohort. Existing equivalent images are skipped.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from sqlalchemy import select

from beatneat import __version__
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.release_policy import looks_like_compilation_title
from beatneat.automation.serialization import jsonable
from beatneat.automation.service import (
    AutomationService,
    _artwork_perceptual_hash,
    _media_artwork_fingerprint,
    _perceptual_hash_distance,
)
from beatneat.config import AppPaths
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

_STRUCTURED_ARTWORK_PROVIDERS = {
    "coverartarchive",
    "itunes",
    "deezer",
    "discogs",
    "fanarttv",
    "theaudiodb",
    "lastfm",
}


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--summary-glob",
        default=r"C:\Temp\mp3-cleaner-various-artists-*-summary.json",
    )
    parser.add_argument(
        "--exclude-prefix",
        type=Path,
        action="append",
        required=True,
        help=(
            "Windows library folder whose exact path and descendants are never repaired, such "
            r"as a hand-managed D:\Music\Incoming; required, repeat for multiple folders."
        ),
    )
    parser.add_argument(
        "--output-prefix",
        type=Path,
        default=Path(rf"C:\Temp\mp3-cleaner-original-release-artwork-repair-v{__version__}"),
    )
    parser.add_argument(
        "--retry-summary",
        type=Path,
        help="Limit a new pass to paths that failed in an earlier repair summary.",
    )
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(jsonable(value), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(temporary, path)


def _append_event(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(jsonable(value), ensure_ascii=False) + "\n")
        stream.flush()


def _path_key(value: Path | str) -> str:
    return normalize_path(Path(value).expanduser().resolve(strict=False)).casefold()


def _is_under(path: Path | str, prefixes: tuple[Path, ...]) -> bool:
    key = str(PureWindowsPath(os.fspath(path))).casefold().rstrip("\\/")
    for prefix in prefixes:
        parent = str(PureWindowsPath(prefix)).casefold().rstrip("\\/")
        if key == parent or key.startswith(parent + "\\"):
            return True
    return False


def _historical_inventory_ids(pattern: str, prefixes: tuple[Path, ...]) -> tuple[int, ...]:
    ids: list[int] = []
    for raw_path in sorted(glob.glob(pattern)):
        if raw_path.endswith("final-summary.json"):
            continue
        try:
            payload = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        details = payload.get("details") if isinstance(payload, dict) else None
        if not isinstance(details, list):
            continue
        for detail in details:
            if not isinstance(detail, dict):
                continue
            inventory_id = detail.get("inventory_id")
            historical_path = detail.get("path_after") or detail.get("path_before")
            if (
                isinstance(inventory_id, int)
                and isinstance(historical_path, str)
                and not _is_under(historical_path, prefixes)
            ):
                ids.append(inventory_id)
    return tuple(dict.fromkeys(ids))


def _candidate_score(model: IdentificationCandidateModel) -> tuple[float, int, str]:
    release_bonus = (
        0.14
        if (model.release_confidence_score or 0.0) >= 0.48
        else 0.10
        if (model.release_confidence_score or 0.0) >= 0.44
        else 0.0
    )
    return (-(model.confidence_score + release_bonus), model.rank, model.id)


def _current_candidate(
    inventory: InventoryRecordModel,
    candidates: list[IdentificationCandidateModel],
) -> IdentificationCandidateModel | None:
    current_run = inventory.current_identification_run_id
    run_candidates = [
        candidate for candidate in candidates if candidate.identification_run_id == current_run
    ]
    if inventory.review_state == "approved":
        selected = [candidate for candidate in run_candidates if candidate.status == "selected"]
        return min(selected, key=lambda item: (item.rank, item.id), default=None)
    if inventory.review_state == "required":
        proposed = [candidate for candidate in run_candidates if candidate.status == "proposed"]
        return min(proposed, key=_candidate_score, default=None)
    available = [
        candidate for candidate in run_candidates if candidate.status in {"proposed", "selected"}
    ]
    if available:
        return min(available, key=_candidate_score)
    applied = [candidate for candidate in candidates if candidate.status == "applied"]
    return max(applied, key=lambda item: item.id, default=None)


def _selection(
    service: AutomationService,
    ids: tuple[int, ...],
    prefixes: tuple[Path, ...],
) -> dict[str, Any]:
    if not ids:
        raise RuntimeError("No historical Inventory IDs were found in the requested summaries.")
    inventories: dict[int, InventoryRecordModel] = {}
    candidates_by_inventory: dict[int, list[IdentificationCandidateModel]] = defaultdict(list)
    with service.session_factory() as session:
        for start in range(0, len(ids), 900):
            chunk = ids[start : start + 900]
            for inventory_model in session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.id.in_(chunk))
            ):
                inventories[inventory_model.id] = inventory_model
            for candidate_model in session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.inventory_record_id.in_(chunk)
                )
            ):
                candidates_by_inventory[candidate_model.inventory_record_id].append(candidate_model)

    counts: Counter[str] = Counter()
    selected: list[dict[str, Any]] = []
    for inventory_id in ids:
        inventory = inventories.get(inventory_id)
        if inventory is None:
            counts["missing_inventory"] += 1
            continue
        path = Path(inventory.path)
        if _is_under(path, prefixes):
            counts["excluded_prefix"] += 1
            continue
        if inventory.status != "ok" or inventory.metadata_state != "read" or not path.is_file():
            counts["unavailable_or_unreadable"] += 1
            continue
        candidate = _current_candidate(inventory, candidates_by_inventory[inventory_id])
        if candidate is None:
            counts["no_current_candidate"] += 1
            continue
        if not candidate.album or looks_like_compilation_title(candidate.album):
            counts["collection_or_missing_album"] += 1
            continue
        release_identity = candidate.release_group_id or candidate.provider_release_id
        if not release_identity:
            counts["no_structured_release_identity"] += 1
            continue
        group_key = (
            f"release-group:{candidate.release_group_id}"
            if candidate.release_group_id
            else f"release:{candidate.provider_release_id}"
        )
        selected.append(
            {
                "inventory_id": inventory.id,
                "path": str(path),
                "candidate_id": candidate.id,
                "group_key": group_key,
                "candidate_provider": candidate.provider,
                "artist": candidate.artist,
                "album": candidate.album,
                "release_group_id": candidate.release_group_id,
                "provider_release_id": candidate.provider_release_id,
            }
        )
        counts["selected"] += 1
    return {
        "application_version": __version__,
        "created_at": datetime.now(UTC).isoformat(),
        "historical_inventory_count": len(ids),
        "counts": dict(counts),
        "selected": selected,
    }


def _execute(
    service: AutomationService,
    selection: dict[str, Any],
    *,
    event_path: Path,
) -> dict[str, Any]:
    entries = selection["selected"]
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        groups[str(entry["group_key"])].append(entry)
    counters: Counter[str] = Counter()
    changed_paths: list[Path] = []
    details: list[dict[str, Any]] = []
    started = time.monotonic()
    total = len(entries)
    completed = 0
    group_items = list(groups.items())
    discovery_executor = ThreadPoolExecutor(
        max_workers=min(3, len(group_items)),
        thread_name_prefix="original-artwork-discovery",
    )
    prefetched: dict[int, Future[ArtworkDiscovery]] = {}

    def submit_discovery(index: int) -> None:
        if index >= len(group_items):
            return
        first_member = group_items[index][1][0]
        prefetched[index] = discovery_executor.submit(
            service._discover_artwork,
            Path(first_member["path"]),
            first_member["candidate_id"],
        )

    for initial_index in range(min(3, len(group_items))):
        submit_discovery(initial_index)

    for group_offset, (group_key, members) in enumerate(group_items):
        group_index = group_offset + 1
        remaining = list(members)
        while remaining:
            source_entry = remaining[0]
            source = Path(source_entry["path"])
            event: dict[str, Any] = {
                "time": datetime.now(UTC).isoformat(),
                "group": group_key,
                "source": str(source),
                "group_index": group_index,
                "group_total": len(groups),
                "completed": completed,
                "total": total,
            }
            try:
                if source_entry is members[0] and group_offset in prefetched:
                    discovery_future = prefetched.pop(group_offset)
                    submit_discovery(group_offset + 3)
                    discovery = discovery_future.result()
                else:
                    discovery = service._discover_artwork(source, source_entry["candidate_id"])
                recommended = discovery.candidates[0] if discovery.candidates else None
                image = None if recommended is None else recommended.image
                provider_key = None if image is None else image.provider_key
                image_id = None if image is None else image.image_id
                if provider_key not in _STRUCTURED_ARTWORK_PROVIDERS or not isinstance(
                    image_id, int
                ):
                    counters["no_authoritative_artwork"] += 1
                    event["outcome"] = "no_authoritative_artwork"
                    remaining.pop(0)
                    completed += 1
                    details.append(event)
                    _append_event(event_path, event)
                    continue
                plan = service._build_artwork_plan(
                    source,
                    source_entry["candidate_id"],
                    image_id=image_id,
                    provider_key=str(provider_key),
                    discovery=discovery,
                )
                proposed_hash = _artwork_perceptual_hash(plan.artwork.data)
                if proposed_hash is None:
                    raise ValueError("The selected original-release artwork could not be hashed.")
                allowed = {_path_key(path) for path in plan.cohort.paths}
                cohort_members = [
                    member for member in remaining if _path_key(member["path"]) in allowed
                ]
                if not cohort_members:
                    raise ValueError("The verified artwork cohort omitted its selected source.")
                changed: list[dict[str, Any]] = []
                equivalent: list[dict[str, Any]] = []
                for member in cohort_members:
                    current_hash = _media_artwork_fingerprint(Path(member["path"]))
                    if (
                        current_hash is not None
                        and _perceptual_hash_distance(current_hash, proposed_hash) <= 8
                    ):
                        equivalent.append(member)
                    else:
                        changed.append(member)
                for member in equivalent:
                    remaining.remove(member)
                    completed += 1
                    counters["already_authoritative"] += 1
                if not changed:
                    event.update(
                        {
                            "outcome": "already_authoritative",
                            "provider": provider_key,
                            "equivalent_count": len(equivalent),
                        }
                    )
                    details.append(event)
                    _append_event(event_path, event)
                    continue
                if source_entry not in changed:
                    # The initial source already has the right image. Rebuild the immutable plan
                    # from a changed member so exact-scope execution never rewrites that source.
                    continue
                target_paths = tuple(Path(member["path"]) for member in changed)
                result = service._execute_artwork_plan_exact_paths(
                    plan, target_paths, synchronize_plex=False
                )
                receipts = result.get("receipts", [])
                receipt_paths = {
                    _path_key(receipt["source_path"])
                    for receipt in receipts
                    if isinstance(receipt, dict) and isinstance(receipt.get("source_path"), str)
                }
                committed = [
                    member for member in changed if _path_key(member["path"]) in receipt_paths
                ]
                for member in committed:
                    remaining.remove(member)
                    completed += 1
                    changed_paths.append(Path(member["path"]))
                    counters["artwork_updated"] += 1
                if len(committed) < len(changed):
                    counters["partial_transaction"] += len(changed) - len(committed)
                    for member in changed:
                        if member not in committed:
                            remaining.remove(member)
                            completed += 1
                event.update(
                    {
                        "outcome": "artwork_updated",
                        "provider": provider_key,
                        "selected_width": plan.selected_width,
                        "selected_height": plan.selected_height,
                        "updated_count": len(committed),
                        "equivalent_count": len(equivalent),
                        "operation_ids": [
                            receipt.get("operation_id")
                            for receipt in receipts
                            if isinstance(receipt, dict)
                        ],
                        "partial_failure": result.get("partial_failure"),
                    }
                )
            except Exception as exc:
                counters["failed"] += 1
                event.update(
                    {
                        "outcome": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                remaining.pop(0)
                completed += 1
            details.append(event)
            _append_event(event_path, event)
            elapsed = max(0.001, time.monotonic() - started)
            eta = elapsed / max(1, completed) * max(0, total - completed)
            print(
                f"Artwork repair {completed:,}/{total:,} · {event['outcome']} · "
                f"ETA {eta / 60:.1f} min",
                flush=True,
            )

    discovery_executor.shutdown(wait=True, cancel_futures=False)

    plex_results: list[dict[str, Any]] = []
    unique_changed = list(dict.fromkeys(changed_paths))
    for start in range(0, len(unique_changed), 256):
        chunk = unique_changed[start : start + 256]
        try:
            automatic_result = service._automatic_plex_after_apply(chunk, scan_required=False)
            result = automatic_result or {"status": "disabled"}
        except Exception as exc:
            result = {"status": "failed", "message": f"{type(exc).__name__}: {exc}"}
        if isinstance(result, dict):
            plex_results.append(result)
    plex_verification: Counter[str] = Counter()
    for result in plex_results:
        verification = result.get("verification")
        items = verification.get("items", []) if isinstance(verification, dict) else []
        for item in items:
            if isinstance(item, dict):
                plex_verification[str(item.get("status", "unknown"))] += 1
    return {
        "application_version": __version__,
        "started_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "historical_scope_count": selection["historical_inventory_count"],
        "eligible_count": total,
        "album_cohort_count": len(groups),
        "counts": dict(counters),
        "changed_path_count": len(unique_changed),
        "plex_verification_counts": dict(plex_verification),
        "plex_results": plex_results,
        "details": details,
    }


def main() -> int:
    args = _arguments()
    prefixes = tuple(args.exclude_prefix)
    service = AutomationService.open(AppPaths.from_platform())
    try:
        ids = _historical_inventory_ids(args.summary_glob, prefixes)
        selection = _selection(service, ids, prefixes)
        if args.retry_summary is not None:
            retry_payload = json.loads(args.retry_summary.read_text(encoding="utf-8"))
            retry_paths = {
                _path_key(detail["source"])
                for detail in retry_payload.get("details", [])
                if isinstance(detail, dict)
                and detail.get("outcome") == "failed"
                and isinstance(detail.get("source"), str)
            }
            selection["selected"] = [
                entry for entry in selection["selected"] if _path_key(entry["path"]) in retry_paths
            ]
            selection["retry_source"] = str(args.retry_summary)
            selection["retry_path_count"] = len(retry_paths)
            selection["counts"]["selected"] = len(selection["selected"])
        selection_path = args.output_prefix.with_name(args.output_prefix.name + "-selection.json")
        _write_json(selection_path, selection)
        print(
            f"Prepared {selection['counts'].get('selected', 0):,} artwork-eligible tracks "
            f"from {selection['historical_inventory_count']:,} historical tracks.",
            flush=True,
        )
        if not args.execute:
            print(f"Preview saved to {selection_path}. Add --execute to commit it.", flush=True)
            return 0
        event_path = args.output_prefix.with_name(args.output_prefix.name + "-events.jsonl")
        if event_path.exists():
            event_path.unlink()
        result = _execute(service, selection, event_path=event_path)
        summary_path = args.output_prefix.with_name(args.output_prefix.name + "-summary.json")
        _write_json(summary_path, result)
        print(f"Summary saved to {summary_path}", flush=True)
        return 0 if result["counts"].get("failed", 0) == 0 else 2
    finally:
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())

"""Run an explicitly authorized Full Auto + Plex repair proof batch.

The command is intentionally preview-only unless ``--execute`` is supplied. It never exports the
stored Plex token. Selection is based on exact Plex physical paths, exact ``Various Artists`` Plex
Album Artist credits, current Inventory membership, and exclusions from earlier audit artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, TextIO

from sqlalchemy import select

from beatneat import __version__
from beatneat.application.batch_progress_metrics import BatchProgressMetrics
from beatneat.application.library_processing import ProviderRecoveryBudget
from beatneat.application.plex_integration import PlexTrack
from beatneat.automation.serialization import jsonable
from beatneat.automation.service import AutomationService, _verified_plex_merge_count
from beatneat.db.models import (
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import plex_configuration_signature


class _BatchEtaEstimator:
    """Lift one independently confirmed chunk ETA to the complete fixed batch scope."""

    def __init__(self, *, total_tracks: int, chunk_size: int) -> None:
        self._total_tracks = max(0, total_tracks)
        if chunk_size < 1:
            raise ValueError("Chunk size must be positive.")
        self._completed_rates: list[float] = []

    def record_chunk(self, *, track_count: int, elapsed_seconds: float) -> None:
        if track_count > 0 and elapsed_seconds >= 0:
            self._completed_rates.append(elapsed_seconds / track_count)

    def globalize(
        self,
        *,
        completed_offset: int,
        chunk_completed: int,
        chunk_total: int,
        chunk_eta_seconds: float,
        elapsed_seconds: float,
    ) -> dict[str, Any]:
        bounded_chunk_total = max(1, chunk_total)
        current_projection_rate = max(
            0.0,
            (max(0.0, elapsed_seconds) + max(0.0, chunk_eta_seconds)) / bounded_chunk_total,
        )
        measured_rate = (
            max(statistics.median(self._completed_rates), current_projection_rate)
            if self._completed_rates
            else current_projection_rate
        )
        if measured_rate <= 0 and chunk_completed > 0:
            measured_rate = max(0.0, elapsed_seconds) / chunk_completed
        future_tracks = max(
            0,
            self._total_tracks - completed_offset - bounded_chunk_total,
        )
        current_seconds = max(0.0, chunk_eta_seconds)
        future_seconds = future_tracks * measured_rate
        return {
            "eta_seconds": max(0, round(current_seconds + future_seconds)),
            "eta_scope": "complete_batch",
            "eta_phase": ("future_chunks" if future_seconds > current_seconds else "current_chunk"),
            "chunk_eta_seconds": max(0, round(current_seconds)),
            "future_chunk_eta_seconds": max(0, round(future_seconds)),
            "eta_rate_seconds_per_track": round(measured_rate, 3),
            "eta_confidence": "provisional",
            "eta_excludes": ["future_provider_retries", "final_plex_verification"],
        }


_MEDIA_SUFFIXES = {".mp3", ".m4a", ".mp4"}
_INVENTORY_FIELDS = (
    "title",
    "artist",
    "album_artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "artwork_count",
)
_CONFIDENT_PROPOSAL_FIELDS = (
    "title",
    "artist",
    "album_artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "artwork",
)


def _path_key(path: Path | str) -> str:
    """Return one stable case-insensitive key for Windows or host-native paths."""

    raw = os.fspath(path)
    windows_path = PureWindowsPath(raw)
    if windows_path.drive or "\\" in raw:
        return str(windows_path).casefold()
    return normalize_path(Path(raw)).casefold()


class _ProviderRetrySweep:
    """Give every deferred path one replay opportunity before any path repeats."""

    def __init__(self) -> None:
        self._replayed_path_keys: set[str] = set()

    def scope(self, deferred_paths: dict[str, Path]) -> list[Path]:
        unreplayed = [
            path for key, path in deferred_paths.items() if key not in self._replayed_path_keys
        ]
        return unreplayed or list(deferred_paths.values())

    def record(self, paths: Sequence[Path]) -> None:
        self._replayed_path_keys.update(_path_key(path) for path in paths)

    def unreplayed_count(self, deferred_paths: dict[str, Path]) -> int:
        return sum(key not in self._replayed_path_keys for key in deferred_paths)

    def final_wave_limit(self, deferred_paths: dict[str, Path], *, wave_size: int) -> int:
        if wave_size < 1:
            raise ValueError("Provider retry wave size must be positive.")
        scoped_count = len(self.scope(deferred_paths))
        return max(1, (scoped_count + wave_size - 1) // wave_size) if scoped_count else 0


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument(
        "--max-chunks",
        type=int,
        help=(
            "Stop after this many complete, Plex-synchronized primary chunks "
            "for an evidence-review tranche."
        ),
    )
    parser.add_argument(
        "--stop-after-chunk-file",
        type=Path,
        help=(
            "An exact sentinel path; its presence stops at a completed chunk boundary "
            "without interrupting a transaction."
        ),
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=256,
        help=(
            "Maximum exact Full Auto transaction size; each chunk remains independently confirmed."
        ),
    )
    parser.add_argument(
        "--output-prefix",
        type=Path,
        default=Path(rf"C:\Temp\mp3-cleaner-various-artists-100-v{__version__}"),
    )
    parser.add_argument(
        "--exclude",
        type=Path,
        action="append",
        default=[],
        help="JSON audit artifact whose media paths must not be selected again.",
    )
    parser.add_argument(
        "--exclude-prefix",
        type=Path,
        action="append",
        default=[],
        help=(
            "Windows library folder whose exact path and descendants must not be selected; "
            "repeat for multiple folders."
        ),
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Confirm production Full Auto writes and automatic Plex synchronization.",
    )
    parser.add_argument(
        "--selection",
        type=Path,
        help=(
            "Reuse a preview selection artifact, revalidating its exact current Inventory paths "
            "instead of enumerating the entire Plex catalog again."
        ),
    )
    values = parser.parse_args()
    if not 1 <= values.count <= 100_000:
        parser.error("--count must be between 1 and 100,000")
    if values.count > 10_000 and values.selection is None:
        parser.error("--count above 10,000 requires an exact reusable --selection artifact")
    if not 1 <= values.chunk_size <= 256:
        parser.error("--chunk-size must be between 1 and 256")
    if values.max_chunks is not None and values.max_chunks < 1:
        parser.error("--max-chunks must be positive")
    return values


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(jsonable(value), indent=2, ensure_ascii=False))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _assert_fresh_execution_artifacts(*paths: Path) -> None:
    existing = [path for path in paths if path.exists()]
    if existing:
        rendered = ", ".join(str(path) for path in existing)
        raise RuntimeError(
            "Execution output prefix already has audit artifacts; choose a fresh prefix "
            f"instead of overwriting interrupted or completed evidence: {rendered}"
        )


def _checkpoint_full_auto_run(prefix: Path, index: int, result: dict[str, Any]) -> Path:
    """Preserve each safely returned primary/retry result before any later operation."""
    path = Path(f"{prefix}-run-{index:04d}-result.json")
    _assert_fresh_execution_artifacts(path)
    _write_json(
        path, {"application_version": __version__, "run_index": index, "full_auto_run": result}
    )
    return path


def _checkpoint_then_verify(
    path: Path, processing: dict[str, Any], verify: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """Verification failure must not discard completed mutation and retry evidence."""
    _assert_fresh_execution_artifacts(path)
    _write_json(path, processing)
    print(
        f"Processing results preserved: {path}. Verification does not replay media writes.",
        flush=True,
    )
    return verify()


def _walk_media_paths(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, str) and Path(value).suffix.casefold() in _MEDIA_SUFFIXES:
        found.add(_path_key(value))
    elif isinstance(value, dict):
        for nested in value.values():
            found.update(_walk_media_paths(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_walk_media_paths(nested))
    return found


def _walk_inventory_ids(value: Any) -> set[int]:
    """Collect durable Inventory identities from nested selection/result audits."""

    found: set[int] = set()
    if isinstance(value, dict):
        inventory_id = value.get("inventory_id")
        if (
            isinstance(inventory_id, int)
            and not isinstance(inventory_id, bool)
            and inventory_id > 0
        ):
            found.add(inventory_id)
        for nested in value.values():
            found.update(_walk_inventory_ids(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_walk_inventory_ids(nested))
    return found


def _read_exclusion_artifact(path: Path) -> Any:
    if not path.is_file():
        raise RuntimeError(f"The exclusion audit artifact does not exist: {path}")
    try:
        # Some legacy PowerShell-produced audits carry a UTF-8 BOM. Decode that marker
        # without altering the raw bytes bound into the selection's SHA-256 manifest.
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"The exclusion audit artifact is unreadable: {path}") from exc


def _excluded_paths(paths: list[Path]) -> set[str]:
    result: set[str] = set()
    for path in paths:
        result.update(_walk_media_paths(_read_exclusion_artifact(path)))
    return result


def _excluded_inventory_ids(paths: list[Path]) -> set[int]:
    result: set[int] = set()
    for path in paths:
        result.update(_walk_inventory_ids(_read_exclusion_artifact(path)))
    return result


def _exclusion_artifact_audit(paths: list[Path]) -> list[dict[str, str]]:
    """Bind a fresh selection to every explicit exclusion artifact by path and bytes."""

    audit: list[dict[str, str]] = []
    for path in dict.fromkeys(value.expanduser().absolute() for value in paths):
        digest = hashlib.sha256()
        try:
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        except OSError as exc:
            raise RuntimeError(f"The exclusion audit artifact is unreadable: {path}") from exc
        audit.append({"path": str(path), "sha256": digest.hexdigest()})
    return audit


def _is_under_excluded_prefix(path: Path | str, prefixes: tuple[Path, ...]) -> bool:
    """Return whether a Windows path is the exact excluded folder or one of its descendants."""

    path_key = _path_key(path)
    for prefix in prefixes:
        prefix_key = _path_key(prefix).rstrip("\\/")
        if path_key == prefix_key or path_key.startswith(prefix_key + "\\"):
            return True
        if path_key.startswith(prefix_key + "/"):
            return True
    return False


def _windows_path(plex_path: str, *, windows_root: str, plex_root: str) -> Path | None:
    source = PurePosixPath(plex_path)
    root = PurePosixPath(plex_root)
    try:
        relative = source.relative_to(root)
    except ValueError:
        return None
    if any(part in {"", ".", ".."} for part in relative.parts):
        return None
    return Path(str(PureWindowsPath(windows_root).joinpath(*relative.parts)))


def _inventory_snapshot(model: InventoryRecordModel) -> dict[str, Any]:
    return {
        "inventory_id": model.id,
        "path": model.path,
        "filename": model.filename,
        "status": model.status,
        "metadata_state": model.metadata_state,
        "fingerprint_state": model.fingerprint_state,
        "provider_lookup_state": model.provider_lookup_state,
        "identification_state": model.identification_state,
        "review_state": model.review_state,
        "confidence_score": model.confidence_score,
        "candidate_count": model.candidate_count,
        **{field: getattr(model, field) for field in _INVENTORY_FIELDS},
    }


def _track_snapshot(track: Any) -> dict[str, Any]:
    return dict(track) if isinstance(track, dict) else asdict(track)


def _seeded_plex_tracks(
    selected: Sequence[tuple[dict[str, Any] | PlexTrack, InventoryRecordModel]],
    *,
    mapper: Any,
) -> list[PlexTrack]:
    """Bind an already-proved selection to fresh exact-path Plex identity cache entries."""

    seeded: list[PlexTrack] = []
    for track, model in selected:
        plex_track = PlexTrack(**track) if isinstance(track, dict) else track
        seeded.append(
            replace(
                plex_track,
                matched_path=mapper.to_plex(model.path),
                match_strategy="batch_selection_exact_path",
            )
        )
    return seeded


def _batch_execution_order(pair: tuple[Any, InventoryRecordModel]) -> tuple[str, str, str]:
    """Cluster the already-selected set by artist/album for reusable release evidence."""

    track, model = pair
    artist = model.artist or getattr(track, "artist", None) or ""
    album = model.album or getattr(track, "album", None) or ""
    return (
        " ".join(str(artist).split()).casefold(),
        " ".join(str(album).split()).casefold(),
        model.normalized_path,
    )


def _reusable_selection(
    path: Path,
    *,
    inventory_by_id: dict[int, InventoryRecordModel],
    requested_count: int,
    excluded_prefixes: tuple[Path, ...] = (),
    committed_filename_targets: dict[str, str] | None = None,
) -> list[tuple[dict[str, Any], InventoryRecordModel]]:
    """Revalidate a saved exact preview without trusting mutable paths or row state."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"The reusable selection could not be read: {path}") from exc
    raw_selected = payload.get("selected") if isinstance(payload, dict) else None
    if not isinstance(raw_selected, list) or len(raw_selected) != requested_count:
        raise RuntimeError("The reusable selection count does not match --count.")
    selected: list[tuple[dict[str, Any], InventoryRecordModel]] = []
    seen: set[int] = set()
    for entry in raw_selected:
        before = entry.get("inventory_before") if isinstance(entry, dict) else None
        plex_before = entry.get("plex_before") if isinstance(entry, dict) else None
        inventory_id = before.get("inventory_id") if isinstance(before, dict) else None
        original_path = before.get("path") if isinstance(before, dict) else None
        if (
            not isinstance(inventory_id, int)
            or inventory_id in seen
            or not isinstance(original_path, str)
            or not isinstance(plex_before, dict)
        ):
            raise RuntimeError("The reusable selection contains an invalid or duplicate member.")
        model = inventory_by_id.get(inventory_id)
        expected_path = _path_key(original_path)
        seen_paths: set[str] = {expected_path}
        for _index in range(256):
            target = (committed_filename_targets or {}).get(expected_path)
            if target is None:
                break
            if target in seen_paths:
                # Legitimate repeated processing can toggle a standardized title/filename
                # (for example punctuation added and later removed by stronger evidence),
                # creating a committed A -> B -> A audit cycle. The durable inventory row is
                # the authority for which audited member currently exists; an unrelated path
                # still fails the exact identity checks below.
                current_path = None if model is None else _path_key(model.path)
                if current_path in seen_paths | {target}:
                    expected_path = current_path
                break
            expected_path = target
            seen_paths.add(expected_path)
        if (
            model is None
            or _path_key(model.path) != expected_path
            or _is_under_excluded_prefix(model.path, excluded_prefixes)
            or model.status != "ok"
            or model.metadata_state != "read"
            or not Path(model.path).is_file()
            or (_path_key(original_path) != expected_path and Path(original_path).exists())
        ):
            raise RuntimeError(
                f"Reusable selection member {inventory_id} is no longer an exact readable "
                "Inventory file. Create a new preview."
            )
        seen.add(inventory_id)
        selected.append((plex_before, model))
    return selected


def _committed_path_targets(
    events: Sequence[FilenameRenameEventModel | FileTransactionEventModel],
) -> dict[str, str]:
    """Map committed, not-undone filename and managed-Apply sources to exact targets."""

    undone = {
        event.parent_operation_id
        for event in events
        if event.transaction_kind in {"filename_undo", "file_undo"}
        and event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
        and event.parent_operation_id
    }
    targets: dict[str, str] = {}
    for event in events:
        if (
            event.transaction_kind == "file_apply"
            and event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
            and event.operation_id not in undone
        ):
            try:
                payload = json.loads(event.payload_document)
            except (TypeError, json.JSONDecodeError):
                continue
            before = payload.get("before") if isinstance(payload, dict) else None
            after = payload.get("after") if isinstance(payload, dict) else None
            source_path = before.get("path") if isinstance(before, dict) else None
            target_path = after.get("path") if isinstance(after, dict) else None
            if not isinstance(source_path, str) and isinstance(payload, dict):
                source_path = payload.get("source")
            if not isinstance(target_path, str) and isinstance(payload, dict):
                target_path = payload.get("target")
            if isinstance(source_path, str) and isinstance(target_path, str):
                targets[_path_key(source_path)] = _path_key(target_path)
            continue
        if (
            event.transaction_kind != "filename_apply"
            or event.event_type != "COMMITTED"
            or event.operation_id in undone
        ):
            continue
        try:
            payload = json.loads(event.payload_document)
            plan = json.loads(str(payload["plan_document"]))
            members = plan["members"]
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(members, list):
            continue
        for member in members:
            source = member.get("source") if isinstance(member, dict) else None
            source_path = source.get("path") if isinstance(source, dict) else None
            target_path = member.get("target_path") if isinstance(member, dict) else None
            if isinstance(source_path, str) and isinstance(target_path, str):
                targets[_path_key(source_path)] = _path_key(target_path)
    return targets


def _change_set(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    return {
        field: [before.get(field), after.get(field)]
        for field in _INVENTORY_FIELDS
        if before.get(field) != after.get(field)
    }


def _has_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, int):
        return value > 0
    return True


def _proposed_value(item: dict[str, Any], field: str) -> object:
    proposed = item.get("proposed")
    return proposed.get(field) if isinstance(proposed, dict) else None


def _plex_identity_field_counts(details: list[dict[str, Any]], field: str) -> dict[str, int]:
    """Separate actual changes from population, missing values, and unverifiable tracks."""
    counts = dict.fromkeys(("repaired", "named", "various_artists", "blank", "unverified"), 0)
    for entry in details:
        after = entry.get("plex_after")
        if not isinstance(after, dict):
            counts["unverified"] += 1
            continue
        value = str(after.get(field) or "").strip()
        if not value:
            counts["blank"] += 1
        elif value.casefold() in {"various artist", "various artists"}:
            counts["various_artists"] += 1
        else:
            counts["named"] += 1
            before = entry.get("plex_before")
            if isinstance(before, dict) and str(before.get(field) or "").strip() != value:
                counts["repaired"] += 1
    return counts


def _field_audit(
    details: list[dict[str, Any]], result_items: list[dict[str, Any]]
) -> dict[str, Any]:
    """Prove which supported fields changed and which final files contain values."""

    change_counts = Counter(field for entry in details for field in entry.get("media_changes", {}))
    final_population = Counter(
        field
        for entry in details
        for field in _INVENTORY_FIELDS
        if _has_value(entry.get("media_after", {}).get(field))
    )
    proposal_population = Counter(
        field
        for item in result_items
        for field in _CONFIDENT_PROPOSAL_FIELDS
        if _has_value(_proposed_value(item, field))
    )
    return {
        "managed_media_fields": list(_INVENTORY_FIELDS),
        "confident_proposal_fields": list(_CONFIDENT_PROPOSAL_FIELDS),
        "confident_proposal_population_counts": {
            field: proposal_population[field] for field in _CONFIDENT_PROPOSAL_FIELDS
        },
        "actual_media_change_counts": {field: change_counts[field] for field in _INVENTORY_FIELDS},
        "final_media_population_counts": {
            field: final_population[field] for field in _INVENTORY_FIELDS
        },
        "plex_direct_fields": [
            "title",
            "artist",
            "album_artist",
            "album",
            "date",
            "artwork",
        ],
        "policy": (
            "Every non-empty evidence-backed candidate value is approved and written through the "
            "shared verified mutation path. Existing values are preserved when release evidence is "
            "not strong enough. Track/disc positions remain unchanged because the identification "
            "candidate model does not currently assert positions. Plex receives only the metadata "
            "fields its direct music-item API supports; richer fields remain in the media tags."
        ),
    }


def _combine_full_auto_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate confirmed chunks with the latest terminal outcome for each exact path.

    Provider recovery replays are intentionally present in the raw run list, but must not inflate
    track totals or preserve a stale ``provider_retry_queued`` outcome after the replay succeeds.
    """

    timing_fields = (
        "total_seconds",
        "preparation_seconds",
        "preparation_wait_seconds",
        "preparation_overlap_seconds",
        "decision_and_apply_seconds",
        "plex_seconds",
        "plex_repair_first_elapsed_seconds",
        "plex_repair_first_wait_seconds",
        "plex_post_apply_seconds",
        "plex_path_stable_wave_elapsed_seconds",
        "plex_path_stable_wave_wait_seconds",
        "source_recovery_preflight_seconds",
    )
    flattened_lanes: dict[str, dict[str, Any]] = {}
    plex_repaired_paths: dict[str, str] = {}
    plex_album_identity_repaired_paths: dict[str, str] = {}
    plex_field_repaired_paths: dict[str, dict[str, str]] = {}
    legacy_plex_tracks_repaired_count = 0
    legacy_plex_album_identity_repaired_count = 0
    legacy_plex_field_repaired_counts: Counter[str] = Counter()
    for index, result in enumerate(results, start=1):
        plex_sync = result.get("plex_sync")
        if isinstance(plex_sync, dict):
            repaired_paths = plex_sync.get("repaired_paths")
            if isinstance(repaired_paths, list):
                for path in repaired_paths:
                    if isinstance(path, str) and path:
                        plex_repaired_paths[path.casefold()] = path
            else:
                legacy_plex_tracks_repaired_count += int(plex_sync.get("tracks_repaired_count", 0))
            album_identity_paths = plex_sync.get("album_identity_repaired_paths")
            if isinstance(album_identity_paths, list):
                for path in album_identity_paths:
                    if isinstance(path, str) and path:
                        plex_album_identity_repaired_paths[path.casefold()] = path
            else:
                legacy_plex_album_identity_repaired_count += int(
                    plex_sync.get("album_identity_repaired_count", 0)
                )
            field_paths = plex_sync.get("field_repaired_paths")
            field_counts = plex_sync.get("field_repaired_counts")
            if isinstance(field_paths, dict):
                for field, paths in field_paths.items():
                    if not isinstance(field, str) or not isinstance(paths, list):
                        continue
                    combined_paths = plex_field_repaired_paths.setdefault(field, {})
                    for path in paths:
                        if isinstance(path, str) and path:
                            combined_paths[path.casefold()] = path
            elif isinstance(field_counts, dict):
                legacy_plex_field_repaired_counts.update(
                    {
                        str(field): int(count)
                        for field, count in field_counts.items()
                        if isinstance(count, int)
                    }
                )
        lanes = plex_sync.get("lanes") if isinstance(plex_sync, dict) else None
        if isinstance(lanes, dict):
            for name, lane in lanes.items():
                if isinstance(lane, dict):
                    flattened_lanes[f"chunk_{index}_{name}"] = lane
        if isinstance(plex_sync, dict) and not lanes:
            flattened_lanes[f"chunk_{index}_legacy"] = plex_sync
    items_by_path: dict[str, dict[str, Any]] = {}
    unkeyed_items: list[dict[str, Any]] = []
    for result in results:
        for item in result.get("items", []):
            if not isinstance(item, dict):
                continue
            raw_path = item.get("path")
            if isinstance(raw_path, str) and raw_path:
                items_by_path[_path_key(raw_path)] = item
            else:
                unkeyed_items.append(item)
    final_items = [*items_by_path.values(), *unkeyed_items]
    primary_retry_path_keys: set[str] = set()
    replay_path_counts: Counter[str] = Counter()
    for result in results:
        is_replay = result.get("batch_run_kind") == "provider_retry_replay"
        for item in result.get("items", []):
            if not isinstance(item, dict):
                continue
            raw_path = item.get("path")
            if not isinstance(raw_path, str) or not raw_path:
                continue
            path_key = _path_key(raw_path)
            if is_replay:
                replay_path_counts[path_key] += 1
            elif item.get("outcome") == "provider_retry_queued":
                primary_retry_path_keys.add(path_key)
    combined: dict[str, Any] = {
        "items": final_items,
        "count": len(final_items),
        "cancelled": any(bool(result.get("cancelled")) for result in results),
        "stop_reason": next(
            (
                str(result["stop_reason"])
                for result in reversed(results)
                if result.get("stop_reason")
            ),
            None,
        ),
        "operation_ids": [
            str(result["operation_id"])
            for result in results
            if isinstance(result.get("operation_id"), str)
        ],
        "chunk_count": len(results),
        "primary_chunk_count": sum(
            result.get("batch_run_kind", "primary") == "primary" for result in results
        ),
        "provider_retry_replay_count": sum(
            result.get("batch_run_kind") == "provider_retry_replay" for result in results
        ),
        "provider_retry_replay_attempt_count": sum(replay_path_counts.values()),
        "provider_retry_replayed_path_count": len(replay_path_counts),
        "provider_retry_repeated_path_count": sum(
            replay_count > 1 for replay_count in replay_path_counts.values()
        ),
        "provider_retry_max_path_replays": max(replay_path_counts.values(), default=0),
        "provider_retry_never_replayed_path_count": len(
            primary_retry_path_keys - set(replay_path_counts)
        ),
        "provider_retry_drains": [
            result["provider_retry_drain"]
            for result in results
            if isinstance(result.get("provider_retry_drain"), dict)
        ],
        "plex_sync": {
            "lanes": flattened_lanes,
            "album_container_merge_count": _verified_plex_merge_count(flattened_lanes),
            "tracks_repaired_count": (len(plex_repaired_paths) + legacy_plex_tracks_repaired_count),
            "repaired_paths": sorted(plex_repaired_paths.values()),
            "artist_repaired_count": (
                len(plex_field_repaired_paths.get("artist", {}))
                + legacy_plex_field_repaired_counts.get("artist", 0)
            ),
            "album_identity_repaired_count": (
                len(plex_album_identity_repaired_paths) + legacy_plex_album_identity_repaired_count
            ),
            "album_identity_repaired_paths": sorted(plex_album_identity_repaired_paths.values()),
            "field_repaired_counts": {
                field: len(paths) + legacy_plex_field_repaired_counts.get(field, 0)
                for field, paths in plex_field_repaired_paths.items()
            }
            | {
                field: count
                for field, count in legacy_plex_field_repaired_counts.items()
                if field not in plex_field_repaired_paths
            },
            "field_repaired_paths": {
                field: sorted(paths.values()) for field, paths in plex_field_repaired_paths.items()
            },
        },
        "timing": {
            field: round(
                sum(float(result.get("timing", {}).get(field, 0.0)) for result in results),
                3,
            )
            for field in timing_fields
        },
        "provider_retry_followup": (
            results[-1].get("provider_retry_followup", {}) if results else {}
        ),
        "provider_recovery_budget": (
            results[-1].get("provider_recovery_budget", {}) if results else {}
        ),
        "provider_circuit_breakers": (
            results[-1].get("provider_circuit_breakers", []) if results else []
        ),
        "provider_query_coalescing": (
            results[-1].get("provider_query_coalescing", []) if results else []
        ),
        "recovery_capacity_block": next(
            (
                result.get("recovery_capacity_block")
                for result in reversed(results)
                if result.get("recovery_capacity_block") is not None
            ),
            None,
        ),
    }
    combined["timing"]["preparation_batches"] = [
        batch
        for result in results
        for batch in result.get("timing", {}).get("preparation_batches", [])
        if isinstance(batch, dict)
    ]
    combined.update(
        {
            "processed_count": sum(bool(item.get("processed")) for item in final_items),
            "trusted_local_plex_fast_path_count": sum(
                item.get("preparation_mode") == "trusted_local_plex_fast_path"
                for item in final_items
            ),
            "approved_count": sum(bool(item.get("approved")) for item in final_items),
            "artwork_embedded_count": sum(
                bool(item.get("artwork_embedded")) for item in final_items
            ),
            "artwork_retry_required_count": sum(
                bool(item.get("artwork_retry_required")) for item in final_items
            ),
            "release_position_review_required_count": sum(
                bool(item.get("release_position_review_required")) for item in final_items
            ),
            "plex_review_required_count": sum(
                bool(item.get("plex_review_required")) for item in final_items
            ),
            "plex_review_paths": list(
                dict.fromkeys(
                    str(item.get("target_path") or item["path"])
                    for item in final_items
                    if item.get("plex_review_required")
                )
            ),
            "release_position_review_paths": list(
                dict.fromkeys(
                    str(item.get("target_path") or item["path"])
                    for item in final_items
                    if item.get("release_position_review_required")
                )
            ),
            "applied_count": sum(bool(item.get("applied")) for item in final_items),
            "failed_count": sum("error" in item for item in final_items),
            "no_change_count": sum(
                str(item.get("outcome", "")).startswith("no_changes") for item in final_items
            ),
            "provider_retry_queued_count": sum(
                item.get("outcome") == "provider_retry_queued" for item in final_items
            ),
            "manual_release_review_count": sum(
                item.get("outcome") == "manual_release_review" for item in final_items
            ),
            "unresolved_count": sum(
                item.get("outcome") == "unresolved_after_complete_research" for item in final_items
            ),
            "source_recovery_required_count": sum(
                item.get("outcome") == "source_recovery_required" for item in final_items
            ),
            "recovery_capacity_required_count": sum(
                item.get("outcome") == "recovery_capacity_required" for item in final_items
            ),
            "source_recovery_preflight_count": sum(
                item.get("outcome") == "source_recovery_required" for item in final_items
            ),
            "attention_count": sum(bool(item.get("requires_attention")) for item in final_items),
        }
    )
    combined["artwork_retry_paths"] = list(
        dict.fromkeys(
            str(path)
            for item in final_items
            for path in item.get("artwork_retry_paths", [])
            if isinstance(path, str)
        )
    )
    return combined


def main() -> int:
    args = _arguments()
    prefix = args.output_prefix.expanduser().absolute()
    selection_path = Path(f"{prefix}-selection.json")
    events_path = Path(f"{prefix}-events.jsonl")
    result_path = Path(f"{prefix}-result.json")
    processing_result_path = Path(f"{prefix}-processing-result.json")
    summary_path = Path(f"{prefix}-summary.json")
    if args.execute:
        _assert_fresh_execution_artifacts(
            events_path,
            result_path,
            summary_path,
            processing_result_path,
            *prefix.parent.glob(f"{prefix.name}-run-*-result.json"),
        )
    excluded = _excluded_paths(args.exclude)
    excluded_inventory_ids = _excluded_inventory_ids(args.exclude)
    exclusion_artifacts = _exclusion_artifact_audit(args.exclude)
    source_selection_artifact = (
        None
        if args.selection is None
        else _exclusion_artifact_audit([args.selection.expanduser().absolute()])[0]
    )
    excluded_prefixes = tuple(Path(path) for path in args.exclude_prefix)

    service = AutomationService.open()
    events_stream: TextIO | None = None
    try:
        settings, client, mapper = service._configured_plex(validate_connection=True)
        if settings.plex_sync_mode != "automatic":
            raise RuntimeError("Plex synchronization must be set to Automatic for this proof.")
        if not settings.full_auto_processing_enabled:
            raise RuntimeError("Full Auto Process must be enabled in Settings for this proof.")

        with service.session_factory() as session:
            inventory_models = list(session.scalars(select(InventoryRecordModel)).all())
            filename_events = list(session.scalars(select(FilenameRenameEventModel)).all())
            file_events = list(session.scalars(select(FileTransactionEventModel)).all())
        inventory_by_path = {model.normalized_path: model for model in inventory_models}
        candidates: list[tuple[Any, InventoryRecordModel]]
        if args.selection is not None:
            print("Revalidating the saved exact selection without reloading Plex…", flush=True)
            selected = _reusable_selection(
                args.selection.expanduser().absolute(),
                inventory_by_id={model.id: model for model in inventory_models},
                requested_count=args.count,
                excluded_prefixes=excluded_prefixes,
                committed_filename_targets=_committed_path_targets(
                    [*filename_events, *file_events]
                ),
            )
            plex_tracks: list[Any] = []
            candidates = selected
        else:
            print("Loading the Plex music catalog and exact Inventory paths…", flush=True)
            plex_tracks = list(client.list_tracks(settings.plex_library_key or ""))
            candidates = []
            seen_inventory_ids: set[int] = set()
            for track in plex_tracks:
                if " ".join((track.album_artist or "").split()).casefold() != "various artists":
                    continue
                for plex_path in track.file_paths or (track.file_path,):
                    windows_path = _windows_path(
                        plex_path,
                        windows_root=settings.plex_windows_root or "",
                        plex_root=settings.plex_server_root or "",
                    )
                    if windows_path is None:
                        continue
                    key = normalize_path(windows_path)
                    model = inventory_by_path.get(key)
                    if (
                        model is None
                        or model.id in seen_inventory_ids
                        or model.id in excluded_inventory_ids
                        or key in excluded
                        or _is_under_excluded_prefix(model.path, excluded_prefixes)
                        or model.status != "ok"
                        or model.metadata_state != "read"
                    ):
                        continue
                    seen_inventory_ids.add(model.id)
                    candidates.append((track, model))

            candidates.sort(
                key=lambda pair: (
                    pair[1].identification_state != "identified",
                    not bool(pair[1].artist and pair[1].artist.casefold() != "various artists"),
                    pair[1].normalized_path,
                )
            )
            selected = candidates[: args.count]
            if len(selected) != args.count:
                raise RuntimeError(
                    f"Only {len(selected)} fresh exact Inventory/Plex candidates were available; "
                    f"{args.count} were requested."
                )

        # Fresh membership is fixed by the priority ordering above; reusable membership is fixed
        # by its immutable selection artifact. Reorder only that chosen set so artist/album
        # evidence, artwork bytes, and provider aliases can be reused within and across nearby
        # preparation waves.
        selected.sort(key=_batch_execution_order)

        # Selection already proved every Plex physical path. Seed those exact rating-key identities
        # before Full Auto so each independently confirmed chunk can fetch fresh metadata by bounded
        # rating-key batches instead of paging the same large Plex catalog again.
        seeded_tracks = _seeded_plex_tracks(selected, mapper=mapper)
        service._remember_plex_path_identities(
            configuration=plex_configuration_signature(settings),
            tracks=seeded_tracks,
        )

        selection = {
            "created_at": datetime.now(UTC).isoformat(),
            "application_version": __version__,
            "execute_authorized": bool(args.execute),
            "selection_strategy": (
                "Exact Plex physical path; Plex Album Artist exactly Various Artists; current "
                "readable Inventory record; previous durable Inventory IDs and audit paths plus "
                "requested folder prefixes excluded; identified records prioritized without "
                "excluding unresolved records; the fixed chosen membership is execution-ordered "
                "by current artist/album cohort."
            ),
            "plex_catalog_track_count": (
                len(plex_tracks) if args.selection is None else "reused_selection"
            ),
            "fresh_candidate_count": (
                len(candidates) if args.selection is None else "reused_selection"
            ),
            "source_selection_artifact": source_selection_artifact,
            "exclusion_artifact_count": len(exclusion_artifacts),
            "exclusion_artifacts": exclusion_artifacts,
            "excluded_inventory_id_count": len(excluded_inventory_ids),
            "excluded_path_count": len(excluded),
            "excluded_prefixes": [str(path) for path in excluded_prefixes],
            "selected_count": len(selected),
            "selected": [
                {
                    "inventory_before": _inventory_snapshot(model),
                    "plex_before": _track_snapshot(track),
                }
                for track, model in selected
            ],
        }
        _write_json(selection_path, selection)
        selection_kind = "fresh" if args.selection is None else "saved-selection"
        print(
            f"Selected {len(selected)} {selection_kind} tracks; audit: {selection_path}", flush=True
        )
        if not args.execute:
            print("Preview complete. Re-run with --execute to authorize writes.", flush=True)
            return 0

        events_stream = events_path.open("a", encoding="utf-8", buffering=256 * 1024)
        events_since_flush = 0
        metrics = BatchProgressMetrics({str(model.path): model.id for _track, model in selected})
        metrics_started = time.monotonic()
        metrics_last_report = metrics_started

        def event_callback(event: dict[str, Any]) -> None:
            nonlocal events_since_flush, metrics_last_report
            recorded = dict(event)
            metrics.record(recorded)
            now_monotonic = time.monotonic()
            if (
                recorded.get("event") == "batch_completed"
                or now_monotonic - metrics_last_report >= 1800
            ):
                recorded["batch_progress_metrics"] = metrics.snapshot(
                    elapsed_seconds=now_monotonic - metrics_started
                )
                metrics_last_report = now_monotonic
            recorded.setdefault("observed_at", datetime.now(UTC).isoformat())
            if events_stream is None:
                raise RuntimeError("The batch telemetry stream is not available.")
            events_stream.write(json.dumps(jsonable(recorded), ensure_ascii=False) + "\n")
            events_since_flush += 1
            if events_since_flush >= 128 or recorded.get("event") in {
                "batch_completed",
                "batch_cancelled",
                "batch_failed",
                "track_completed",
                "track_failed",
                "recovery_capacity_blocked",
            }:
                events_stream.flush()
                events_since_flush = 0
            name = Path(str(recorded.get("path", ""))).name
            completed = int(recorded.get("completed", 0))
            total = int(recorded.get("total", len(selected)))
            if recorded.get("event") in {"track_completed", "track_failed"}:
                print(
                    f"[{completed:>3}/{total}] {recorded.get('event')}: "
                    f"{name or recorded.get('message')}",
                    flush=True,
                )
            elif recorded.get("event") == "preparation_progress" and (
                "active" in str(recorded.get("message", "")).casefold()
            ):
                print(
                    f"[{completed:>3}/{total}] {recorded.get('pipeline_stage')}: "
                    f"{recorded.get('message')}",
                    flush=True,
                )
            elif recorded.get("event") == "plex_progress":
                lane = str(recorded.get("plex_lane", "plex")).replace("_", " ").title()
                operation_completed = int(recorded.get("operation_completed", completed))
                operation_total = int(recorded.get("operation_total", total))
                print(
                    f"[Plex {lane} {operation_completed:>3}/{operation_total}] "
                    f"{recorded.get('message')}",
                    flush=True,
                )
            elif recorded.get("event") == "provider_cooldown_wait":
                print(
                    f"[{completed:>3}/{total}] Provider cooldown: {recorded.get('message')}",
                    flush=True,
                )
            elif recorded.get("event") == "recovery_capacity_blocked":
                print(
                    f"[{completed:>3}/{total}] Recovery capacity blocked: "
                    f"{recorded.get('message')}",
                    flush=True,
                )

        selected_paths = [Path(model.path) for _track, model in selected]
        started = datetime.now(UTC)
        full_auto_runs: list[dict[str, Any]] = []
        chunks = [
            selected_paths[start : start + args.chunk_size]
            for start in range(0, len(selected_paths), args.chunk_size)
        ]
        completed_offset = 0
        provider_recovery_budget = ProviderRecoveryBudget()
        batch_eta = _BatchEtaEstimator(
            total_tracks=len(selected_paths),
            chunk_size=args.chunk_size,
        )
        deferred_provider_paths: dict[str, Path] = {}
        provider_retry_sweep = _ProviderRetrySweep()

        def update_deferred_provider_paths(run_result: dict[str, Any]) -> None:
            for item in run_result.get("items", []):
                if not isinstance(item, dict):
                    continue
                raw_path = item.get("path")
                if not isinstance(raw_path, str) or not raw_path:
                    continue
                key = _path_key(raw_path)
                if item.get("outcome") == "provider_retry_queued":
                    deferred_provider_paths[key] = Path(raw_path)
                else:
                    deferred_provider_paths.pop(key, None)

        def drain_due_provider_retries(*, boundary: str) -> tuple[bool, int]:
            """Revisit one bounded exact retry wave after a provider proves recovery."""

            if not deferred_provider_paths:
                return False, 0
            replay_started = time.monotonic()
            scoped_paths = provider_retry_sweep.scope(deferred_provider_paths)
            event_callback(
                {
                    "event": "provider_retry_drain_started",
                    "progress_scope": "provider_retry_replay",
                    "completed": completed_offset,
                    "total": len(selected_paths),
                    "boundary": boundary,
                    "eligible_scope_path_count": len(scoped_paths),
                    "deferred_path_count": len(deferred_provider_paths),
                    "message": "Checking due deferred tracks inside the exact batch selection.",
                }
            )
            # Selection does not research: the single confirmed Full Auto below prepares once.
            drain = service._plan_due_provider_retries(
                limit=min(32, len(scoped_paths)),
                paths=scoped_paths,
            )
            replay_paths = [
                Path(path)
                for path in drain.get("selected_paths", [])
                if isinstance(path, str) and path
            ]
            if not replay_paths:
                event_callback(
                    {
                        "event": "provider_retry_drain_completed",
                        "progress_scope": "provider_retry_replay",
                        "completed": completed_offset,
                        "total": len(selected_paths),
                        "boundary": boundary,
                        "replayed_count": 0,
                        "remaining_due_path_count": int(drain.get("remaining_due_path_count", 0)),
                        "message": str(drain.get("message", "No scoped retry was due.")),
                    }
                )
                return False, 0

            def replay_event_callback(event: dict[str, Any]) -> None:
                adjusted = dict(event)
                adjusted["progress_scope"] = (
                    "provider_retry_replay_plex"
                    if event.get("event") == "plex_progress"
                    else "provider_retry_replay"
                )
                adjusted["recovery_boundary"] = boundary
                adjusted["replay_completed"] = int(event.get("completed", 0))
                adjusted["replay_total"] = int(event.get("total", len(replay_paths)))
                adjusted["completed"] = completed_offset
                adjusted["total"] = len(selected_paths)
                event_callback(adjusted)

            replay_preview = service.preview_full_auto(
                replay_paths,
                event_callback=replay_event_callback,
            )
            replay_result = service.execute_full_auto(
                replay_paths,
                confirmation_id=str(replay_preview["confirmation_id"]),
                event_callback=replay_event_callback,
                provider_recovery_budget=provider_recovery_budget,
            )
            replay_result["batch_run_kind"] = "provider_retry_replay"
            replay_result["provider_retry_drain"] = {
                key: value for key, value in drain.items() if key != "processed"
            }
            full_auto_runs.append(replay_result)
            _checkpoint_full_auto_run(prefix, len(full_auto_runs), replay_result)
            provider_retry_sweep.record(replay_paths)
            update_deferred_provider_paths(replay_result)
            event_callback(
                {
                    "event": "provider_retry_drain_completed",
                    "progress_scope": "provider_retry_replay",
                    "completed": completed_offset,
                    "total": len(selected_paths),
                    "boundary": boundary,
                    "replayed_count": len(replay_paths),
                    "unreplayed_deferred_path_count": provider_retry_sweep.unreplayed_count(
                        deferred_provider_paths
                    ),
                    "applied_count": int(replay_result.get("applied_count", 0)),
                    "provider_retry_queued_count": int(
                        replay_result.get("provider_retry_queued_count", 0)
                    ),
                    "elapsed_seconds": round(time.monotonic() - replay_started, 3),
                    "message": (
                        f"Revisited {len(replay_paths):,} due deferred track(s) inside the exact "
                        "selection."
                    ),
                }
            )
            return bool(replay_result.get("cancelled")), len(replay_paths)

        for chunk_index, chunk_paths in enumerate(chunks, start=1):
            if chunk_index > 1:
                retry_cancelled, _replayed_count = drain_due_provider_retries(
                    boundary=f"before_primary_chunk_{chunk_index}"
                )
                if retry_cancelled:
                    break
            print(
                f"Starting independently confirmed Full Auto chunk {chunk_index}/{len(chunks)} "
                f"for {len(chunk_paths)} track(s)…",
                flush=True,
            )

            def chunk_preview_event_callback(
                event: dict[str, Any],
                *,
                offset: int = completed_offset,
                current_chunk: int = chunk_index,
                current_chunk_size: int = len(chunk_paths),
            ) -> None:
                adjusted = dict(event)
                adjusted["chunk_index"] = current_chunk
                adjusted["chunk_count"] = len(chunks)
                adjusted["chunk_completed"] = 0
                adjusted["chunk_total"] = current_chunk_size
                adjusted["progress_scope"] = "tracks"
                adjusted["completed"] = offset
                adjusted["total"] = len(selected_paths)
                event_callback(adjusted)

            preview = service.preview_full_auto(
                chunk_paths,
                event_callback=chunk_preview_event_callback,
            )
            chunk_started_monotonic = time.monotonic()

            def chunk_event_callback(
                event: dict[str, Any],
                *,
                offset: int = completed_offset,
                current_chunk: int = chunk_index,
                current_chunk_size: int = len(chunk_paths),
                chunk_started: float = chunk_started_monotonic,
            ) -> None:
                adjusted = dict(event)
                adjusted["chunk_index"] = current_chunk
                adjusted["chunk_count"] = len(chunks)
                adjusted["chunk_completed"] = event.get("completed", 0)
                adjusted["chunk_total"] = event.get("total", current_chunk_size)
                if event.get("event") == "plex_progress":
                    # Plex reports request/suboperation units, not tracks. Preserve those in
                    # explicit operation counters so a 500-track batch never appears to have
                    # processed more than 500 tracks.
                    adjusted["progress_scope"] = "plex_suboperations"
                    adjusted["operation_completed"] = int(event.get("completed", 0))
                    adjusted["operation_total"] = int(event.get("total", 0))
                    adjusted["completed"] = offset
                    adjusted["total"] = len(selected_paths)
                else:
                    adjusted["progress_scope"] = "tracks"
                    adjusted["completed"] = min(
                        len(selected_paths), offset + int(event.get("completed", 0))
                    )
                    adjusted["total"] = len(selected_paths)
                    raw_eta = event.get("eta_seconds")
                    if isinstance(raw_eta, (int, float)) and not isinstance(raw_eta, bool):
                        adjusted.update(
                            batch_eta.globalize(
                                completed_offset=offset,
                                chunk_completed=int(event.get("completed", 0)),
                                chunk_total=current_chunk_size,
                                chunk_eta_seconds=float(raw_eta),
                                elapsed_seconds=time.monotonic() - chunk_started,
                            )
                        )
                event_callback(adjusted)

            chunk_result = service.execute_full_auto(
                chunk_paths,
                confirmation_id=str(preview["confirmation_id"]),
                event_callback=chunk_event_callback,
                provider_recovery_budget=provider_recovery_budget,
            )
            chunk_result["batch_run_kind"] = "primary"
            full_auto_runs.append(chunk_result)
            _checkpoint_full_auto_run(prefix, len(full_auto_runs), chunk_result)
            update_deferred_provider_paths(chunk_result)
            batch_eta.record_chunk(
                track_count=len(chunk_paths),
                elapsed_seconds=time.monotonic() - chunk_started_monotonic,
            )
            completed_offset += len(chunk_paths)
            if (args.max_chunks is not None and chunk_index >= args.max_chunks) or (
                args.stop_after_chunk_file is not None and args.stop_after_chunk_file.exists()
            ):
                chunk_result["cancelled"] = True
                chunk_result["stop_reason"] = "operator_tranche_boundary"
                event_callback(
                    {
                        "event": "batch_cancelled",
                        "completed": completed_offset,
                        "total": len(selected_paths),
                        "stop_reason": "operator_tranche_boundary",
                        "batch_progress_metrics": metrics.snapshot(
                            elapsed_seconds=time.monotonic() - metrics_started
                        ),
                        "message": (
                            "Stopped after a complete Plex-synchronized chunk for "
                            "tool/evidence review; exact remaining selection is preserved."
                        ),
                    }
                )
                break
            if chunk_result.get("cancelled"):
                break
        else:
            final_retry_wave_limit = provider_retry_sweep.final_wave_limit(
                deferred_provider_paths,
                wave_size=32,
            )
            for final_wave_index in range(1, final_retry_wave_limit + 1):
                retry_cancelled, replayed_count = drain_due_provider_retries(
                    boundary=(
                        "after_final_primary_chunk"
                        if final_wave_index == 1
                        else f"after_final_primary_chunk_wave_{final_wave_index}"
                    )
                )
                if retry_cancelled or replayed_count == 0:
                    break
        result = _combine_full_auto_results(full_auto_runs)
        processing_finished = datetime.now(UTC)

        selected_by_id = {model.id: (track, model) for track, model in selected}
        with service.session_factory() as session:
            after_models = {
                model.id: model
                for model in session.scalars(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.id.in_(tuple(selected_by_id))
                    )
                ).all()
            }
        after_paths = [Path(after_models[item_id].path) for item_id in selected_by_id]
        print("Verifying exact final media and Plex metadata…", flush=True)
        verification_started = datetime.now(UTC)
        plex_verification = _checkpoint_then_verify(
            processing_result_path,
            {
                "application_version": __version__,
                "started_at": started.isoformat(),
                "processing_finished_at": processing_finished.isoformat(),
                "processing_elapsed_seconds": (processing_finished - started).total_seconds(),
                "verification_status": "pending",
                "selection_artifact": str(selection_path),
                "selection_sha256": hashlib.sha256(selection_path.read_bytes()).hexdigest(),
                "selected_inventory_ids": sorted(selected_by_id),
                "after_inventory": [_inventory_snapshot(model) for model in after_models.values()],
                "full_auto": result,
                "full_auto_runs": full_auto_runs,
            },
            lambda: service.compare_plex(
                after_paths,
                progress=lambda completed, total, message: print(
                    f"[Plex {completed:>3}/{total}] {message}", flush=True
                ),
            ),
        )
        _settings, client, _mapper = service._configured_plex(validate_connection=True)
        verification_by_path = {
            _path_key(str(item["source_path"])): item
            for item in plex_verification.get("items", [])
            if isinstance(item, dict) and item.get("source_path")
        }
        rating_keys = [
            str(item["rating_key"])
            for item in verification_by_path.values()
            if isinstance(item.get("rating_key"), str)
        ]
        final_plex_by_rating_key = {
            track.rating_key: track for track in client.list_tracks_by_rating_keys(rating_keys)
        }
        final_plex_by_path = {
            path: final_plex_by_rating_key.get(str(item["rating_key"]))
            for path, item in verification_by_path.items()
            if isinstance(item.get("rating_key"), str)
        }
        finished = datetime.now(UTC)
        _write_json(
            result_path,
            {
                "started_at": started.isoformat(),
                "processing_finished_at": processing_finished.isoformat(),
                "verification_started_at": verification_started.isoformat(),
                "finished_at": finished.isoformat(),
                "processing_elapsed_seconds": (processing_finished - started).total_seconds(),
                "verification_elapsed_seconds": (finished - verification_started).total_seconds(),
                "elapsed_seconds": (finished - started).total_seconds(),
                "full_auto": result,
                "full_auto_runs": full_auto_runs,
                "plex_verification": plex_verification,
            },
        )

        details: list[dict[str, Any]] = []
        for item_id, (plex_before, model_before) in selected_by_id.items():
            model_after = after_models[item_id]
            before = _inventory_snapshot(model_before)
            after = _inventory_snapshot(model_after)
            key = _path_key(model_after.path)
            plex_after = final_plex_by_path.get(key)
            details.append(
                {
                    "inventory_id": item_id,
                    "path_before": model_before.path,
                    "path_after": model_after.path,
                    "media_before": before,
                    "media_after": after,
                    "media_changes": _change_set(before, after),
                    "plex_before": _track_snapshot(plex_before),
                    "plex_after": _track_snapshot(plex_after) if plex_after is not None else None,
                    "plex_verification": verification_by_path.get(key),
                }
            )

        outcomes = Counter(str(item.get("outcome", "unknown")) for item in result["items"])
        verification_statuses = Counter(
            str(item.get("status", "unknown")) for item in plex_verification.get("items", [])
        )
        plex_artist_counts = _plex_identity_field_counts(details, "artist")
        plex_album_artist_counts = _plex_identity_field_counts(details, "album_artist")
        summary = {
            "application_version": __version__,
            "started_at": started.isoformat(),
            "processing_finished_at": processing_finished.isoformat(),
            "verification_started_at": verification_started.isoformat(),
            "finished_at": finished.isoformat(),
            "processing_elapsed_seconds": (processing_finished - started).total_seconds(),
            "verification_elapsed_seconds": (finished - verification_started).total_seconds(),
            "elapsed_seconds": (finished - started).total_seconds(),
            "selected_count": len(selected),
            "full_auto_counts": {
                key: result.get(key)
                for key in (
                    "processed_count",
                    "trusted_local_plex_fast_path_count",
                    "approved_count",
                    "artwork_embedded_count",
                    "artwork_retry_required_count",
                    "release_position_review_required_count",
                    "plex_review_required_count",
                    "applied_count",
                    "failed_count",
                    "no_change_count",
                    "provider_retry_queued_count",
                    "manual_release_review_count",
                    "unresolved_count",
                    "source_recovery_required_count",
                    "recovery_capacity_required_count",
                    "source_recovery_preflight_count",
                    "attention_count",
                )
            },
            "full_auto_timing": result.get("timing", {}),
            "provider_retry_replay_audit": {
                key: result.get(key, 0)
                for key in (
                    "provider_retry_replay_count",
                    "provider_retry_replay_attempt_count",
                    "provider_retry_replayed_path_count",
                    "provider_retry_repeated_path_count",
                    "provider_retry_max_path_replays",
                    "provider_retry_never_replayed_path_count",
                )
            },
            "provider_retry_followup": result.get("provider_retry_followup", {}),
            "provider_circuit_breakers": result.get("provider_circuit_breakers", []),
            "provider_query_coalescing": result.get("provider_query_coalescing", []),
            "recovery_capacity_block": result.get("recovery_capacity_block"),
            "artwork_retry_paths": result.get("artwork_retry_paths", []),
            "outcomes": dict(outcomes),
            "plex_verification_counts": dict(verification_statuses),
            "plex_lookup_performance": plex_verification.get("lookup_performance", {}),
            "plex_artwork_performance": plex_verification.get("artwork_performance", {}),
            "plex_artist_alias_performance": plex_verification.get("artist_alias_performance", {}),
            "plex_automatic_lanes": (
                result.get("plex_sync", {}).get("lanes", {})
                if isinstance(result.get("plex_sync"), dict)
                else {}
            ),
            "plex_automatic_repair_counts": {
                "album_container_merges": result.get("plex_sync", {}).get(
                    "album_container_merge_count"
                ),
                "tracks": result.get("plex_sync", {}).get("tracks_repaired_count", 0),
                "artist": result.get("plex_sync", {}).get("artist_repaired_count", 0),
                "album_identity": result.get("plex_sync", {}).get(
                    "album_identity_repaired_count", 0
                ),
                "fields": result.get("plex_sync", {}).get("field_repaired_counts", {}),
            },
            "plex_artist_repaired_count": plex_artist_counts["repaired"],
            "plex_artist_still_various_artists_count": plex_artist_counts["various_artists"],
            "plex_album_artist_repaired_count": plex_album_artist_counts["repaired"],
            "plex_album_artist_still_various_artists_count": plex_album_artist_counts[
                "various_artists"
            ],
            "plex_identity_field_counts": {
                "artist": plex_artist_counts,
                "album_artist": plex_album_artist_counts,
            },
            "tracks_with_media_changes": sum(bool(entry["media_changes"]) for entry in details),
            "metadata_field_audit": _field_audit(
                details,
                [item for item in result.get("items", []) if isinstance(item, dict)],
            ),
            "details": details,
        }
        _write_json(summary_path, summary)
        overview = {key: value for key, value in summary.items() if key != "details"}
        print(json.dumps(overview, indent=2))
        print(f"Detailed before/after audit: {summary_path}", flush=True)
        return 0 if not result.get("cancelled") else 2
    finally:
        if events_stream is not None:
            events_stream.close()
        service.close()


if __name__ == "__main__":
    raise SystemExit(main())

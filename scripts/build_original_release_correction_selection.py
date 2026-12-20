"""Build an exact Full Auto selection for previously changed non-original album risks."""

from __future__ import annotations

import argparse
import glob
import hashlib
import importlib
import json
import os
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, cast

from sqlalchemy import select

from beatneat import __version__
from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.application.release_policy import (
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    looks_like_compilation_title,
    title_requires_structured_original_album_verification,
)
from beatneat.automation.serialization import jsonable
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    FilenameRenameEventModel,
    FileTransactionEventModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderResultModel,
    ReviewDecisionModel,
    WorkflowActivityEventModel,
)

if not __package__:
    sys.path.insert(0, os.fspath(Path(__file__).resolve().parents[1]))
_batch_module = importlib.import_module("scripts.run_various_artists_batch")
_inventory_snapshot = cast(
    Callable[[Any], dict[str, Any]],
    _batch_module._inventory_snapshot,
)
_committed_path_targets = cast(
    Callable[[list[Any]], dict[str, str]],
    _batch_module._committed_path_targets,
)
_path_key = cast(Callable[[Path | str], str], _batch_module._path_key)


@dataclass(frozen=True, slots=True)
class HistoricalChange:
    inventory_id: int
    summary_path: Path
    result_path: Path | None
    finished_at: datetime
    plex_snapshot: dict[str, Any]
    proposed_album: str | None = None
    proposal_outcome: str | None = None
    risky_proposed_albums: tuple[str, ...] = ()
    capacity_safe_stop: bool = False


def _is_capacity_safe_stop(item: dict[str, Any] | None) -> bool:
    """Recognize the exact pre-v0.6.23 recovery-capacity fail-closed outcome."""

    if item is None or item.get("outcome") != "pending":
        return False
    error = item.get("error")
    return isinstance(error, str) and "recovery location limit reached" in error.casefold()


def _remember_historical_change(
    changes: dict[int, HistoricalChange], candidate: HistoricalChange
) -> None:
    """Keep the newest state snapshot without forgetting any risky prior proposal."""

    previous = changes.get(candidate.inventory_id)
    risky_albums = list(previous.risky_proposed_albums if previous is not None else ())
    risky_albums.extend(candidate.risky_proposed_albums)
    if candidate.proposed_album and looks_like_compilation_title(candidate.proposed_album):
        risky_albums.append(candidate.proposed_album)
    retained = (
        candidate if previous is None or candidate.finished_at >= previous.finished_at else previous
    )
    changes[candidate.inventory_id] = replace(
        retained,
        risky_proposed_albums=tuple(dict.fromkeys(risky_albums)),
        capacity_safe_stop=(
            candidate.capacity_safe_stop
            or (previous.capacity_safe_stop if previous is not None else False)
        ),
    )


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--summary-glob",
        action="append",
        default=[r"C:\Temp\mp3-cleaner-*-summary.json"],
    )
    parser.add_argument(
        "--events-glob",
        action="append",
        default=[r"C:\Temp\mp3-cleaner-*-events.jsonl"],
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
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _timestamp(value: object, *, fallback: datetime) -> datetime:
    if not isinstance(value, str):
        return fallback
    try:
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return fallback


def _is_under(path: Path | str, prefixes: tuple[Path, ...]) -> bool:
    key = str(PureWindowsPath(os.fspath(path))).casefold().rstrip("\\/")
    return any(
        key == (parent := str(PureWindowsPath(prefix)).casefold().rstrip("\\/"))
        or key.startswith(parent + "\\")
        for prefix in prefixes
    )


def _historical_changes(
    patterns: list[str], event_patterns: list[str] | None = None
) -> tuple[dict[int, HistoricalChange], list[Path]]:
    summaries = sorted(
        {
            Path(raw_path)
            for pattern in patterns
            for raw_path in glob.glob(pattern)
            if not raw_path.endswith("final-summary.json")
        }
    )
    changes: dict[int, HistoricalChange] = {}
    for summary_path in summaries:
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        result_path = Path(str(summary_path).removesuffix("-summary.json") + "-result.json")
        result_items_by_path: dict[str, dict[str, Any]] = {}
        if result_path.is_file():
            try:
                result_payload = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                result_payload = None
            full_auto = (
                result_payload.get("full_auto") if isinstance(result_payload, dict) else None
            )
            result_items = full_auto.get("items") if isinstance(full_auto, dict) else None
            if isinstance(result_items, list):
                for item in result_items:
                    if not isinstance(item, dict):
                        continue
                    for field in ("path", "target_path"):
                        value = item.get(field)
                        if isinstance(value, str):
                            item_key = os.path.normcase(os.path.normpath(value))
                            result_items_by_path[item_key] = item
        fallback = _as_utc(datetime.fromtimestamp(summary_path.stat().st_mtime, tz=UTC))
        finished_at = _timestamp(payload.get("finished_at"), fallback=fallback)
        details = payload.get("details")
        if not isinstance(details, list):
            continue
        for detail in details:
            if not isinstance(detail, dict):
                continue
            inventory_id = detail.get("inventory_id")
            media_changes = detail.get("media_changes")
            plex_snapshot = detail.get("plex_after") or detail.get("plex_before")
            detail_paths = {
                os.path.normcase(os.path.normpath(value))
                for field in ("path_before", "path_after")
                if isinstance((value := detail.get(field)), str)
            }
            result_item = next(
                (
                    result_items_by_path[path]
                    for path in detail_paths
                    if path in result_items_by_path
                ),
                None,
            )
            proposed = result_item.get("proposed") if isinstance(result_item, dict) else None
            proposed_album = proposed.get("album") if isinstance(proposed, dict) else None
            if (
                not isinstance(inventory_id, int)
                or not isinstance(media_changes, dict)
                or not isinstance(plex_snapshot, dict)
            ):
                continue
            _remember_historical_change(
                changes,
                HistoricalChange(
                    inventory_id=inventory_id,
                    summary_path=summary_path,
                    result_path=result_path if result_path.is_file() else None,
                    finished_at=finished_at,
                    plex_snapshot=plex_snapshot,
                    proposed_album=(proposed_album if isinstance(proposed_album, str) else None),
                    proposal_outcome=(
                        str(result_item.get("outcome"))
                        if isinstance(result_item, dict) and result_item.get("outcome") is not None
                        else None
                    ),
                    capacity_safe_stop=_is_capacity_safe_stop(result_item),
                ),
            )
    for pattern in event_patterns or []:
        for raw_events_path in sorted(glob.glob(pattern)):
            events_path = Path(raw_events_path)
            selection_path = Path(
                str(events_path).removesuffix("-events.jsonl") + "-selection.json"
            )
            if not selection_path.is_file():
                continue
            try:
                selection_payload = json.loads(selection_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            selected_entries = (
                selection_payload.get("selected") if isinstance(selection_payload, dict) else None
            )
            if not isinstance(selected_entries, list):
                continue
            by_path: dict[str, tuple[int, dict[str, Any]]] = {}
            for entry in selected_entries:
                before = entry.get("inventory_before") if isinstance(entry, dict) else None
                plex_before = entry.get("plex_before") if isinstance(entry, dict) else None
                inventory_id = before.get("inventory_id") if isinstance(before, dict) else None
                path = before.get("path") if isinstance(before, dict) else None
                if (
                    isinstance(inventory_id, int)
                    and isinstance(path, str)
                    and isinstance(plex_before, dict)
                ):
                    by_path[os.path.normcase(os.path.normpath(path))] = (
                        inventory_id,
                        plex_before,
                    )
            try:
                stream = events_path.open("r", encoding="utf-8")
            except OSError:
                continue
            with stream:
                proposed_albums: dict[str, str] = {}
                for raw_line in stream:
                    try:
                        event = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    path = event.get("path")
                    path_key = (
                        os.path.normcase(os.path.normpath(path)) if isinstance(path, str) else None
                    )
                    if event.get("event") == "decision_proposed" and path_key is not None:
                        proposed = event.get("proposed")
                        album = proposed.get("album") if isinstance(proposed, dict) else None
                        if isinstance(album, str):
                            proposed_albums[path_key] = album
                        continue
                    if event.get("event") != "track_completed":
                        continue
                    member = by_path.get(path_key) if path_key is not None else None
                    if member is None:
                        continue
                    inventory_id, plex_snapshot = member
                    finished_at = _timestamp(
                        event.get("observed_at"),
                        fallback=_as_utc(
                            datetime.fromtimestamp(events_path.stat().st_mtime, tz=UTC)
                        ),
                    )
                    _remember_historical_change(
                        changes,
                        HistoricalChange(
                            inventory_id=inventory_id,
                            summary_path=selection_path,
                            result_path=events_path,
                            finished_at=finished_at,
                            plex_snapshot=plex_snapshot,
                            proposed_album=proposed_albums.get(path_key or ""),
                            proposal_outcome=(
                                str(event.get("outcome"))
                                if event.get("outcome") is not None
                                else None
                            ),
                            capacity_safe_stop=_is_capacity_safe_stop(event),
                        ),
                    )
    return changes, summaries


def _full_auto_windows(
    events: list[WorkflowActivityEventModel],
) -> tuple[tuple[datetime, datetime], ...]:
    by_operation: dict[str, list[WorkflowActivityEventModel]] = {}
    for event in events:
        by_operation.setdefault(event.operation_id, []).append(event)
    starts = sorted(
        (
            _as_utc(event.occurred_at),
            operation_id,
        )
        for operation_id, operation_events in by_operation.items()
        for event in operation_events
        if event.event_type == "STARTED"
    )
    windows: list[tuple[datetime, datetime]] = []
    for index, (started_at, operation_id) in enumerate(starts):
        terminal = max(
            (
                _as_utc(event.occurred_at)
                for event in by_operation[operation_id]
                if event.event_type in {"COMPLETED", "FAILED", "CANCELLED", "BLOCKED"}
            ),
            default=None,
        )
        next_started = starts[index + 1][0] if index + 1 < len(starts) else None
        # A hard process interruption may omit its terminal event. Bound that operation by the
        # next Full Auto start; 48 hours covers the measured 5,000-track production run while
        # preventing an ancient incomplete operation from classifying future manual choices.
        inferred_end = min(
            value for value in (next_started, started_at + timedelta(hours=48)) if value is not None
        )
        windows.append((started_at, terminal or inferred_end))
    return tuple(windows)


def _was_automatic(
    decision: ReviewDecisionModel, windows: tuple[tuple[datetime, datetime], ...]
) -> bool:
    decided_at = _as_utc(decision.decided_at)
    return any(started_at <= decided_at <= finished_at for started_at, finished_at in windows)


def _has_current_original_release_authority(
    inventory: InventoryRecordModel,
    candidate: IdentificationCandidateModel | None,
) -> bool:
    if candidate is None or metadata_values_differ(inventory.album, candidate.album):
        return False
    recording_confidence = candidate.recording_confidence_score or candidate.confidence_score
    if (
        recording_confidence < 0.95
        or (candidate.release_confidence_score or 0.0) < 0.48
        or not candidate.album
        or looks_like_compilation_title(candidate.album)
        or not candidate.provider_recording_id
        or not candidate.release_group_id
    ):
        return False
    summary = candidate.query_summary.casefold()
    if ORIGINAL_ALBUM_VERIFICATION_MARKER not in candidate.query_summary:
        return False
    if candidate.provider == "acoustid+musicbrainz":
        return bool(
            candidate.provider_release_id and "canonical primary album release context" in summary
        )
    if candidate.provider != "musicbrainz-deep-research":
        return False
    return bool(
        candidate.provider_release_id or "independent structured catalog evidence" in summary
    )


def _collection_or_soundtrack_risks(inventory: InventoryRecordModel) -> list[str]:
    """Return the explicit current-state risks that authorize this correction pass."""

    risks: list[str] = []
    if inventory.album and looks_like_compilation_title(inventory.album):
        risks.append("collection_or_soundtrack_title")
    if inventory.album and title_requires_structured_original_album_verification(inventory.album):
        risks.append("ambiguous_catalog_title_requires_structured_verification")
    if (inventory.album_artist or "").strip().casefold() in {
        "various artist",
        "various artists",
    }:
        risks.append("various_artists_album_credit")
    return risks


def _provider_release_type_risks(
    candidate: IdentificationCandidateModel | None,
    release_type_risks: dict[tuple[str, str], tuple[str, ...]],
) -> list[str]:
    """Return immutable structured release-type risks for the selected candidate."""

    if candidate is None or not candidate.identification_run_id or not candidate.release_group_id:
        return []
    return list(
        release_type_risks.get(
            (candidate.identification_run_id, candidate.release_group_id.casefold()),
            (),
        )
    )


def _current_original_release_risks(
    inventory: InventoryRecordModel,
    candidate: IdentificationCandidateModel | None,
    release_type_risks: dict[tuple[str, str], tuple[str, ...]],
) -> list[str]:
    """Return every reason a historically changed album fails the current authority rules."""

    risks = _collection_or_soundtrack_risks(inventory)
    risks.extend(_provider_release_type_risks(candidate, release_type_risks))
    if _has_current_original_release_authority(inventory, candidate):
        # A short title such as "Gold" is a reason to demand structured proof, not a reason
        # to override current proof already saved for a genuine primary artist album.
        return [
            reason
            for reason in risks
            if reason != "ambiguous_catalog_title_requires_structured_verification"
        ]
    risks.append("unverified_original_release")
    return list(dict.fromkeys(risks))


def _release_type_risks(
    results: list[ProviderResultModel],
) -> dict[tuple[str, str], tuple[str, ...]]:
    """Index disfavored MusicBrainz release types from the saved recording dossiers."""

    disfavored = {"compilation", "dj-mix", "live", "mixtape/street", "remix", "soundtrack"}
    indexed: dict[tuple[str, str], set[str]] = {}
    for result in results:
        try:
            payload = json.loads(result.payload)
        except (TypeError, json.JSONDecodeError):
            continue
        releases = payload.get("releases") if isinstance(payload, dict) else None
        if not isinstance(releases, list):
            continue
        for release in releases:
            if not isinstance(release, dict):
                continue
            group_id = release.get("release_group_id")
            secondary_types = release.get("secondary_types")
            if not isinstance(group_id, str) or not isinstance(secondary_types, list):
                continue
            matched = {
                str(value).strip().casefold()
                for value in secondary_types
                if isinstance(value, str) and str(value).strip().casefold() in disfavored
            }
            if matched:
                key = (result.identification_run_id, group_id.casefold())
                indexed.setdefault(key, set()).update(
                    f"structured_release_type_{value.replace('/', '_').replace('-', '_')}"
                    for value in matched
                )
    return {key: tuple(sorted(values)) for key, values in indexed.items()}


def _has_committed_path_successor(path: Path | str, targets: dict[str, str]) -> bool:
    """Reject stale Inventory paths already superseded by a committed file operation."""

    original = current = _path_key(path)
    seen: set[str] = set()
    for _index in range(256):
        target = targets.get(current)
        if target is None or target in seen:
            break
        seen.add(current)
        current = target
    return current != original


def _manual_review_protection(
    decision: ReviewDecisionModel,
    candidate: IdentificationCandidateModel | None,
    windows: tuple[tuple[datetime, datetime], ...],
) -> str | None:
    """Protect operator decisions while allowing old automatic preservation to be revisited."""

    origin = getattr(decision, "origin", None)
    if origin == "full_auto" or (origin is None and _was_automatic(decision, windows)):
        return None
    if candidate is not None and metadata_values_differ(decision.proposed_album, candidate.album):
        return "protected_keep_current_album"
    return "protected_manual_review"


def build_selection(
    service: AutomationService,
    *,
    changes: dict[int, HistoricalChange],
    summaries: list[Path],
    excluded_prefixes: tuple[Path, ...],
) -> dict[str, Any]:
    ids = tuple(changes)
    inventories: dict[int, InventoryRecordModel] = {}
    decisions: list[ReviewDecisionModel] = []
    candidate_ids: set[str] = set()
    candidates_by_inventory: dict[int, list[IdentificationCandidateModel]] = {}
    workflow_events: list[WorkflowActivityEventModel] = []
    committed_targets: dict[str, str] = {}
    provider_results: list[ProviderResultModel] = []
    with service.session_factory() as session:
        for start in range(0, len(ids), 900):
            chunk = ids[start : start + 900]
            inventories.update(
                (model.id, model)
                for model in session.scalars(
                    select(InventoryRecordModel).where(InventoryRecordModel.id.in_(chunk))
                )
            )
            chunk_decisions = list(
                session.scalars(
                    select(ReviewDecisionModel).where(
                        ReviewDecisionModel.inventory_record_id.in_(chunk)
                    )
                )
            )
            decisions.extend(chunk_decisions)
            candidate_ids.update(decision.candidate_id for decision in chunk_decisions)
            for candidate in session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.inventory_record_id.in_(chunk)
                )
            ):
                candidates_by_inventory.setdefault(candidate.inventory_record_id, []).append(
                    candidate
                )
        candidates = {
            model.id: model
            for model in session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.id.in_(tuple(candidate_ids))
                )
            )
        }
        run_ids = tuple(
            {
                candidate.identification_run_id
                for inventory_candidates in candidates_by_inventory.values()
                for candidate in inventory_candidates
            }
        )
        for start in range(0, len(run_ids), 900):
            provider_results.extend(
                session.scalars(
                    select(ProviderResultModel).where(
                        ProviderResultModel.identification_run_id.in_(run_ids[start : start + 900]),
                        ProviderResultModel.provider == "musicbrainz",
                        ProviderResultModel.result_kind == "recording",
                    )
                )
            )
        workflow_events = list(
            session.scalars(
                select(WorkflowActivityEventModel).where(
                    WorkflowActivityEventModel.operation_kind == "full_auto"
                )
            )
        )
        committed_targets = _committed_path_targets(
            [
                *session.scalars(select(FilenameRenameEventModel)).all(),
                *session.scalars(select(FileTransactionEventModel)).all(),
            ]
        )

    latest_decision: dict[int, ReviewDecisionModel] = {}
    for decision in decisions:
        current = latest_decision.get(decision.inventory_record_id)
        if current is None or decision.sequence > current.sequence:
            latest_decision[decision.inventory_record_id] = decision
    windows = _full_auto_windows(workflow_events)
    release_type_risks = _release_type_risks(provider_results)
    counts: Counter[str] = Counter()
    selected: list[dict[str, Any]] = []
    historical_collection_proposals = 0

    def count_exclusion(reason: str, change: HistoricalChange) -> None:
        counts[reason] += 1
        if change.capacity_safe_stop:
            counts[f"capacity_safe_stop_{reason}"] += 1

    for inventory_id, change in changes.items():
        inventory = inventories.get(inventory_id)
        if inventory is None:
            count_exclusion("missing_inventory", change)
            continue
        source = Path(inventory.path)
        if _is_under(source, excluded_prefixes):
            count_exclusion("excluded_prefix", change)
            continue
        if _has_committed_path_successor(source, committed_targets):
            count_exclusion("superseded_inventory_path", change)
            continue
        if inventory.status != "ok" or inventory.metadata_state != "read" or not source.is_file():
            count_exclusion("unavailable_or_unreadable", change)
            continue
        current_candidates = [
            candidate
            for candidate in candidates_by_inventory.get(inventory_id, [])
            if candidate.identification_run_id == inventory.current_identification_run_id
            and candidate.status in {"proposed", "selected", "applied"}
        ]
        current_candidate = min(
            current_candidates,
            key=lambda candidate: (candidate.rank, candidate.id),
            default=None,
        )
        current_specific_risks = _collection_or_soundtrack_risks(inventory)
        current_specific_risks.extend(
            _provider_release_type_risks(current_candidate, release_type_risks)
        )
        historical_risky_proposals = change.risky_proposed_albums
        historical_proposal_risk = bool(historical_risky_proposals)
        capacity_safe_stop = change.capacity_safe_stop
        current_matches_risky_proposal = any(
            not metadata_values_differ(inventory.album, proposed_album)
            for proposed_album in historical_risky_proposals
        )
        if historical_proposal_risk:
            historical_collection_proposals += 1
        if (
            not capacity_safe_stop
            and not current_specific_risks
            and not current_matches_risky_proposal
        ):
            if historical_proposal_risk:
                counts["historical_collection_proposal_current_safe"] += 1
            counts["no_current_collection_or_release_type_risk"] += 1
            continue
        risk_reasons = _current_original_release_risks(
            inventory,
            current_candidate,
            release_type_risks,
        )
        if capacity_safe_stop:
            risk_reasons = list(dict.fromkeys([*risk_reasons, "capacity_safe_stop_reaudit"]))
        if not risk_reasons:
            if historical_proposal_risk:
                counts["historical_collection_proposal_current_safe"] += 1
            counts["current_original_release_already_authoritative"] += 1
            continue
        latest = latest_decision.get(inventory_id)
        manual_protection = None
        if latest is not None:
            decision_candidate = candidates.get(latest.candidate_id)
            manual_protection = _manual_review_protection(latest, decision_candidate, windows)
            if manual_protection is not None:
                # Keep the track in the auditable correction set, but record the durable manual
                # authority. Full Auto reloads and reuses the exact approved decision (including
                # every field-level Keep Current lock) instead of auto-approving over it.
                counts[manual_protection] += 1
        selected.append(
            {
                "inventory_before": _inventory_snapshot(inventory),
                "plex_before": change.plex_snapshot,
                "correction_reason": (
                    "Previously changed track does not satisfy the current structured original-"
                    "release authority rules, or still carries collection, soundtrack, or "
                    "Various Artists risk; require a non-compilation original-release result."
                ),
                "correction_risks": risk_reasons,
                "historical_risky_proposed_albums": list(historical_risky_proposals),
                "historical_proposal_outcome": change.proposal_outcome,
                "capacity_safe_stop_reaudit": capacity_safe_stop,
                "manual_review_protection": manual_protection,
                "source_summary": str(change.summary_path),
                "source_result": (None if change.result_path is None else str(change.result_path)),
            }
        )
        counts["selected"] += 1

    return {
        "created_at": datetime.now(UTC).isoformat(),
        "application_version": __version__,
        "execute_authorized": False,
        "selection_strategy": (
            "Previously changed audited tracks whose current Inventory state does not satisfy "
            "the current structured original-release authority rules, or still carries a "
            "collection/soundtrack or ambiguous catalogue title, structured disfavored release "
            "type, Various Artists album credit, or an exact historical recovery-capacity safe "
            "stop. Unavailable files and excluded roots are excluded. Manual Review decisions "
            "and field-level Keep Current choices remain in the audit set but retain their durable "
            "authority. Full Auto may "
            "change an album only when fresh structured evidence proves a non-compilation original "
            "release."
        ),
        "source_summaries": [
            {
                "path": str(path),
                "sha256": _sha256(path),
                "result_path": (
                    str(result)
                    if (
                        result := Path(str(path).removesuffix("-summary.json") + "-result.json")
                    ).is_file()
                    else None
                ),
                "result_sha256": _sha256(result) if result.is_file() else None,
            }
            for path in summaries
        ],
        "excluded_prefixes": [str(path) for path in excluded_prefixes],
        "historical_changed_inventory_count": len(changes),
        "historical_collection_proposal_count": historical_collection_proposals,
        "counts": dict(counts),
        "selected_count": len(selected),
        "selected": selected,
    }


def main() -> int:
    args = _arguments()
    changes, summaries = _historical_changes(args.summary_glob, args.events_glob)
    service = AutomationService.open()
    try:
        selection = build_selection(
            service,
            changes=changes,
            summaries=summaries,
            excluded_prefixes=tuple(args.exclude_prefix),
        )
    finally:
        service.close()
    output = args.output.expanduser().absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(
        json.dumps(jsonable(selection), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, output)
    print(
        json.dumps({key: value for key, value in selection.items() if key != "selected"}, indent=2)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

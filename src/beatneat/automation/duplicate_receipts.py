"""What a duplicates removal says about itself (0.8.0).

Three gaps this module closes:

* **The receipts did not show the user-data carry.** ``library.duplicates.remove.batches.execute``'s
  groups said nothing about what was carried to the kept copy, and the carries were journaled
  under the batch's own run id with no link to the planned run either way.
  :func:`group_carry_receipt` says, per group, what was carried (ratings, plays, playlists,
  collections, labels and other Plex tags, file frames) or "nothing to carry", and names the
  user-data journal's run id (``duplicates_receipt_user_data`` = ``per_group``);
  :func:`batch_group_receipt` keeps it in the planned run's per-batch groups.
* **A stale report's preview said nothing.** A batches preview over a day-old report could
  return no groups and every path in ``not_current_inventory`` without a headline.
  :func:`report_stale_document` puts ``report_stale`` first when most named paths are gone
  (``duplicates_report_stale_percent``), with the newest report's age (:func:`latest_report`).
* **Standing refusals were previewed again.** :func:`standing_summary` is the one line a batches
  preview gives the groups it skipped as standing refusals.

Pure documents; nothing here reads Plex or writes.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

NOTHING_TO_CARRY: Final = "nothing to carry"
_REPORT_NAME: Final = re.compile(r"^duplicates-(\d{8}T\d{6}Z)-[0-9a-f]{8}\.jsonl$")
# Plex tag kinds the receipt names apart (the others are listed under ``other_tags``).
_NAMED_TAGS: Final = {"collection": "collections", "label": "labels"}


def _rating_words(value: object) -> str:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "none"
    return f"{number / 2:g} stars"


def group_carry_receipt(
    carries: Sequence[Any],
    results: Sequence[Mapping[str, Any]],
    *,
    playlists: Mapping[str, Sequence[str]],
    playlist_targets: Mapping[str, str] | None = None,
    journal_run_id: str | None,
) -> dict[str, Any]:
    """What one removed group carried to its retained copies.

    ``carries`` are the group's user-data carries (``TargetCarry``: target, removed copies, the
    frame plan, the carry id once journaled), ``results`` the outcomes the carry journal recorded
    for them (``state``, ``applied``, ``frames_written``), ``playlists`` the static playlists that
    held each removed copy (their entries follow it to the playlist target)."""

    by_id = {str(result["carry_id"]): result for result in results if result.get("carry_id")}
    ratings: list[dict[str, Any]] = []
    plays = 0
    tags: dict[str, list[str]] = {}
    frames: list[dict[str, Any]] = []
    states: Counter[str] = Counter()
    failures: list[str] = []
    carry_ids: list[str] = []
    for carry in carries:
        carry_id = getattr(carry, "carry_id", None)
        result = by_id.get(str(carry_id)) if carry_id else None
        if carry_id:
            carry_ids.append(str(carry_id))
        if result is not None:
            states[str(result.get("state"))] += 1
            failures.extend(str(item) for item in result.get("failures") or ())
        applied = (result or {}).get("applied") or {}
        rating = applied.get("rating")
        if isinstance(rating, Mapping):
            ratings.append(
                {
                    "target_path": carry.target_path,
                    "before": rating.get("before"),
                    "after": rating.get("after"),
                }
            )
        plays += int(applied.get("plays_added") or 0)
        for kind, info in (applied.get("tags") or {}).items():
            added = [str(value) for value in (info or {}).get("added") or ()]
            if added:
                tags.setdefault(str(kind), []).extend(
                    value for value in added if value not in tags.get(str(kind), [])
                )
        plan = getattr(carry, "frame_plan", None)
        if plan is not None:
            frames.append(
                {
                    "target_path": carry.target_path,
                    "fields": sorted(plan.fields()),
                    "written": None if result is None else result.get("frames_written"),
                }
            )
    playlist_entries: list[dict[str, Any]] = [
        {
            "removed_path": path,
            "playlists": list(titles),
            "target_path": (playlist_targets or {}).get(path),
        }
        for path, titles in playlists.items()
        if titles
    ]
    named = {plural: tags.get(kind, []) for kind, plural in _NAMED_TAGS.items()}
    other = {kind: values for kind, values in tags.items() if kind not in _NAMED_TAGS}
    nothing = not (ratings or plays or tags or frames or playlist_entries)
    words: list[str] = []
    for entry in ratings:
        words.append(f"rating {_rating_words(entry['after'])}")
    if plays:
        words.append(f"{plays} play(s)")
    titles = sorted({title for entry in playlist_entries for title in entry["playlists"]})
    if titles:
        words.append(f"playlist entries in {', '.join(titles)}")
    for plural, values in named.items():
        if values:
            words.append(f"{plural} {', '.join(values)}")
    for kind, values in other.items():
        words.append(f"{kind} {', '.join(values)}")
    if frames:
        written = [entry for entry in frames if entry["written"] is not False]
        words.append(
            "file frames "
            + ", ".join(sorted({field for entry in written for field in entry["fields"]}) or ["-"])
        )
    return {
        "nothing_to_carry": nothing,
        "summary": NOTHING_TO_CARRY if nothing else "; ".join(words),
        "ratings": ratings,
        "plays_added": plays,
        "playlists": playlist_entries,
        **named,
        "other_tags": other,
        "file_frames": frames,
        "states": dict(sorted(states.items())),
        "failures": failures[:20],
        "carry_ids": carry_ids,
        "journal_run_id": journal_run_id,
    }


def batch_group_receipt(group: Mapping[str, Any]) -> dict[str, Any]:
    """One group of a planned run's batch (``library.duplicates.remove.batches.execute``)."""

    document: dict[str, Any] = {
        "group_id": group.get("group_id"),
        "status": group.get("status"),
        "kept_paths": group.get("kept_paths") or [group.get("kept_path")],
        "removed": [
            {
                "path": entry.get("path"),
                "operation_id": entry.get("operation_id"),
                "destination": entry.get("destination"),
                **(
                    {"companion_paths": entry["companion_paths"]}
                    if entry.get("companion_paths")
                    else {}
                ),
            }
            for entry in group.get("removed") or []
        ],
        "failed": group.get("failed") or [],
    }
    if group.get("user_data_carry_ids") is not None:
        document["user_data_carry_ids"] = list(group["user_data_carry_ids"])
    if group.get("user_data_carry") is not None:
        document["user_data_carry"] = group["user_data_carry"]
    return document


def latest_report(directory: Path) -> dict[str, Any] | None:
    """The newest duplicates report in ``directory`` (its path, when it was made, its age)."""

    try:
        names = [path for path in directory.iterdir() if _REPORT_NAME.match(path.name)]
    except OSError:
        return None
    if not names:
        return None
    newest = max(names, key=lambda path: path.name)
    match = _REPORT_NAME.match(newest.name)
    if match is None:  # pragma: no cover - filtered above
        return None
    made = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    age = datetime.now(UTC) - made
    return {
        "path": str(newest),
        "generated_at": made.isoformat(timespec="seconds"),
        "age_hours": round(age.total_seconds() / 3600, 1),
    }


def report_stale_document(
    *, named: int, not_current: int, percent: int, report: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """``report_stale`` when at least ``percent`` % of the named paths are no Library files."""

    if percent <= 0 or named <= 0 or not_current <= 0:
        return None
    share = not_current / named
    if share * 100 < percent:
        return None
    age = (
        ""
        if report is None
        else f" The newest duplicates report was made {report['age_hours']} hour(s) ago."
    )
    return {
        "headline": (
            f"The duplicates report is stale. {not_current:,} of {named:,} paths ({share:.0%}) "
            f"have been removed, moved or renamed since it was made.{age} Compare "
            f"duplicates again, make a new report and plan from it."
        ),
        "named_paths": named,
        "not_current": not_current,
        "share_gone": round(share, 4),
        "threshold_percent": percent,
        "latest_report": None if report is None else dict(report),
        "next_step": {"operation": "library.duplicates.audit", "arguments": {"report": True}},
    }


def standing_summary(standing: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The groups a batches preview skipped as standing refusals, in one line."""

    if not standing:
        return None
    by_code = Counter(str(item.get("code")) for item in standing)
    files = sum(len(item.get("members") or ()) for item in standing)
    codes = ", ".join(f"{code} {count:,}" for code, count in sorted(by_code.items()))
    return {
        "groups": len(standing),
        "files": files,
        "by_code": dict(sorted(by_code.items())),
        "line": (
            f"{len(standing):,} group(s) ({files:,} files) skipped as standing refusals: refused "
            f"before and unchanged since ({codes}); not previewed again. retry_refused: true "
            "previews them again."
        ),
    }


__all__ = [
    "NOTHING_TO_CARRY",
    "batch_group_receipt",
    "group_carry_receipt",
    "latest_report",
    "report_stale_document",
    "standing_summary",
]

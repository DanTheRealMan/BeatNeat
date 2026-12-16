"""Distinct-selection progress from committed events, never from proposals alone."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PureWindowsPath
from typing import Any


def _key(path: str) -> str:
    return str(PureWindowsPath(path)).casefold()


class BatchProgressMetrics:
    def __init__(self, inventory_ids_by_path: dict[str, int]) -> None:
        self.ids = {_key(path): identity for path, identity in inventory_ids_by_path.items()}
        self.outcomes: dict[int, str] = {}
        self.changed: set[int] = set()
        self.metadata: set[int] = set()
        self.artwork: set[int] = set()
        self.filename: set[int] = set()
        self.fields: dict[str, set[int]] = defaultdict(set)

    def record(self, event: dict[str, Any]) -> None:
        identity = self.ids.get(_key(str(event.get("path", ""))))
        if identity is None:
            return
        if event.get("target_path"):
            self.ids[_key(str(event["target_path"]))] = identity
        name = event.get("event")
        if name in {"track_completed", "track_failed"}:
            self.outcomes[identity] = (
                "failed" if name == "track_failed" else str(event.get("outcome", "unknown"))
            )
        if event.get("metadata_operation_id"):
            self.metadata.add(identity)
            if name in {"metadata_applied", "track_completed"}:
                current, proposed = event.get("current", {}), event.get("proposed", {})
                for field, value in proposed.items():
                    if field != "artwork" and value is not None and current.get(field) != value:
                        self.fields[field].add(identity)
        if event.get("artwork_operation_ids") or event.get("artwork_committed_with_metadata"):
            self.artwork.add(identity)
        if event.get("filename_operation_id") or (
            event.get("metadata_operation_id")
            and event.get("target_path")
            # Identity lookup is case-insensitive; a committed spelling change is not.
            and str(PureWindowsPath(str(event["target_path"])))
            != str(PureWindowsPath(str(event["path"])))
        ):
            self.filename.add(identity)
        self.changed.update(self.metadata | self.artwork | self.filename)

    def snapshot(self, *, elapsed_seconds: float) -> dict[str, Any]:
        return {
            "metric_contract": "distinct_inventory_committed_events_v1",
            "selected_tracks": len(set(self.ids.values())),
            "terminal_tracks": len(self.outcomes),
            "changed_tracks": len(self.changed),
            "metadata_tracks": len(self.metadata),
            "artwork_tracks": len(self.artwork),
            "filename_tracks": len(self.filename),
            "metadata_fields_changed": {
                key: len(value) for key, value in sorted(self.fields.items())
            },
            "failed_tracks": sum(outcome == "failed" for outcome in self.outcomes.values()),
            "outcomes": dict(Counter(self.outcomes.values())),
            "elapsed_seconds": round(elapsed_seconds, 3),
            "seconds_per_terminal_track": round(elapsed_seconds / len(self.outcomes), 3)
            if self.outcomes
            else None,
            "verified_original_studio_album_tracks": None,
            "plex_various_artists_departures": None,
            "verification_note": (
                "Studio-album and Plex departure counts require separate evidence and fresh "
                "Plex verification; metadata or repair counts are not substitutes."
            ),
        }

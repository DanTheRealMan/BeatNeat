from __future__ import annotations

import json
from pathlib import Path

from scripts.analyze_batch_events import analyze


def _write_events(path: Path, events: list[dict[str, object]]) -> None:
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


def test_analyze_batch_events_proves_exact_interrupted_resume_coverage(tmp_path: Path) -> None:
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            {
                "selected": [
                    {"inventory_before": {"path": r"M:\Music\One.mp3"}},
                    {"inventory_before": {"path": r"M:\Music\Two.mp3"}},
                ]
            }
        ),
        encoding="utf-8",
    )
    first = tmp_path / "first.jsonl"
    resume = tmp_path / "resume.jsonl"
    _write_events(
        first,
        [
            {
                "event": "track_completed",
                "path": r"M:\Music\One.mp3",
                "outcome": "applied",
                "chunk_count": 2,
                "chunk_index": 1,
                "eta_seconds": 10,
                "observed_at": "2026-01-01T00:00:00+00:00",
            },
            {
                "event": "batch_completed",
                "chunk_count": 2,
                "chunk_index": 1,
                "observed_at": "2026-01-01T00:00:01+00:00",
            },
        ],
    )
    _write_events(
        resume,
        [
            {
                "event": "track_completed",
                "path": r"M:\Music\Two.mp3",
                "outcome": "no_changes",
                "chunk_count": 1,
                "chunk_index": 1,
                "eta_seconds": 0,
                "observed_at": "2026-01-01T00:02:00+00:00",
            },
            {
                "event": "batch_completed",
                "chunk_count": 1,
                "chunk_index": 1,
                "observed_at": "2026-01-01T00:02:01+00:00",
            },
        ],
    )

    result = analyze(selection, [first, resume])

    assert result["complete"] is True
    assert result["terminal_track_count"] == 2
    assert result["outcome_counts"] == {"applied": 1, "no_changes": 1}
    assert result["event_streams"][0]["complete"] is False
    assert result["event_streams"][1]["complete"] is True


def test_analyze_batch_events_retains_latest_terminal_replay(tmp_path: Path) -> None:
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps({"selected": [{"inventory_before": {"path": r"M:\Music\One.mp3"}}]}),
        encoding="utf-8",
    )
    first_event = {
        "event": "track_completed",
        "path": r"M:\Music\One.mp3",
        "outcome": "provider_retry_queued",
        "observed_at": "2026-01-01T00:00:00+00:00",
    }
    second_event = {
        **first_event,
        "outcome": "applied",
        "observed_at": "2026-01-01T00:01:00+00:00",
    }
    first = tmp_path / "first.jsonl"
    _write_events(first, [first_event, second_event])

    result = analyze(selection, [first])

    assert result["complete"] is True
    assert result["terminal_track_count"] == 1
    assert result["terminal_event_count"] == 2
    assert result["terminal_revision_count"] == 1
    assert result["outcome_counts"] == {"applied": 1}

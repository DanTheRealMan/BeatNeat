from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.build_batch_resume_selection import build_resume_selection


def _selection_entry(path: str, inventory_id: int) -> dict[str, object]:
    return {
        "inventory_before": {"inventory_id": inventory_id, "path": path},
        "plex_before": {"rating_key": str(inventory_id)},
    }


def test_resume_uses_latest_renamed_failure_and_refuses_artifact_overwrite(tmp_path):
    source, events, output = (
        tmp_path / name for name in ("source.json", "events.jsonl", "resume.json")
    )
    source.write_text(json.dumps({"selected": [_selection_entry("M:/Music/old.mp3", 1)]}))
    events.write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {
                    "event": "track_completed",
                    "path": "M:/Music/old.mp3",
                    "target_path": "M:/Music/new.mp3",
                    "outcome": "applied",
                },
                {
                    "event": "track_failed",
                    "path": "M:/Music/new.mp3",
                    "artwork_operation_ids": ["partial"],
                },
            )
        )
    )
    args = dict(
        source_selection_path=source,
        events_path=events,
        output_path=output,
        retry_outcomes=frozenset({"failed"}),
        current_paths_by_inventory_id={1: "M:/Music/new.mp3"},
    )
    result = build_resume_selection(**args)
    assert result["selected_count"] == result["retry_completed_count"] == 1
    with pytest.raises(FileExistsError):
        build_resume_selection(**args)


def test_resume_selection_keeps_only_capacity_stops_and_never_completed_members(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source-selection.json"
    events = tmp_path / "source-events.jsonl"
    output = tmp_path / "resume-selection.json"
    entries = [
        _selection_entry(r"M:\Music\applied.mp3", 1),
        _selection_entry(r"M:\Music\capacity.mp3", 2),
        _selection_entry(r"M:\Music\never-started.mp3", 3),
        _selection_entry(r"M:\Music\provider-retry.mp3", 4),
    ]
    source.write_text(
        json.dumps({"application_version": "0.6.23", "selected": entries}),
        encoding="utf-8",
    )
    events.write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {
                    "event": "track_completed",
                    "path": r"M:\Music\applied.mp3",
                    "outcome": "applied",
                },
                {
                    "event": "track_completed",
                    "path": r"M:\Music\capacity.mp3",
                    "outcome": "recovery_capacity_required",
                },
                {
                    "event": "track_completed",
                    "path": r"M:\Music\provider-retry.mp3",
                    "outcome": "provider_retry_queued",
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )

    result = build_resume_selection(
        source_selection_path=source,
        events_path=events,
        output_path=output,
        retry_outcomes=frozenset({"recovery_capacity_required"}),
    )

    assert result["source_selected_count"] == 4
    assert result["completed_success_count"] == 2
    assert result["retry_completed_count"] == 1
    assert result["never_completed_count"] == 1
    assert result["selected_count"] == 2
    assert result["selected"] == entries[1:3]
    assert json.loads(output.read_text(encoding="utf-8"))["selected"] == entries[1:3]


def test_resume_selection_uses_last_terminal_outcome_for_an_exact_path(tmp_path: Path) -> None:
    source = tmp_path / "source-selection.json"
    events = tmp_path / "source-events.jsonl"
    entry = _selection_entry(r"M:\Music\track.mp3", 1)
    source.write_text(json.dumps({"selected": [entry]}), encoding="utf-8")
    events.write_text(
        "\n".join(
            (
                json.dumps(
                    {
                        "event": "track_completed",
                        "path": r"M:\Music\track.mp3",
                        "outcome": "recovery_capacity_required",
                    }
                ),
                json.dumps(
                    {
                        "event": "track_completed",
                        "path": r"M:\Music\track.mp3",
                        "outcome": "applied",
                    }
                ),
            )
        )
        + "\n",
        encoding="utf-8",
    )

    result = build_resume_selection(
        source_selection_path=source,
        events_path=events,
        output_path=tmp_path / "resume.json",
        retry_outcomes=frozenset({"recovery_capacity_required"}),
    )

    assert result["selected_count"] == 0
    assert result["completed_success_count"] == 1


def test_resume_selection_reconciles_completed_renames_by_inventory_id(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source-selection.json"
    events = tmp_path / "source-events.jsonl"
    output = tmp_path / "resume-selection.json"
    entry = _selection_entry(r"M:\Music\Artist - Cant Stop.mp3", 42)
    source.write_text(json.dumps({"selected": [entry]}), encoding="utf-8")
    events.write_text(
        json.dumps(
            {
                "event": "track_completed",
                "path": "M:\\Music\\Artist - Can\N{RIGHT SINGLE QUOTATION MARK}t Stop.mp3",
                "outcome": "no_changes",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = build_resume_selection(
        source_selection_path=source,
        events_path=events,
        output_path=output,
        retry_outcomes=frozenset({"recovery_capacity_required"}),
        current_paths_by_inventory_id={
            42: "M:\\Music\\Artist - Can\N{RIGHT SINGLE QUOTATION MARK}t Stop.mp3"
        },
    )

    assert result["selected_count"] == 0
    assert result["completed_success_count"] == 1
    assert result["current_inventory_path_match_count"] == 1


def test_resume_selection_rejects_malformed_event_stream(tmp_path: Path) -> None:
    source = tmp_path / "source-selection.json"
    events = tmp_path / "source-events.jsonl"
    source.write_text(
        json.dumps({"selected": [_selection_entry(r"M:\Music\track.mp3", 1)]}),
        encoding="utf-8",
    )
    events.write_text("{not-json}\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="Malformed JSON event"):
        build_resume_selection(
            source_selection_path=source,
            events_path=events,
            output_path=tmp_path / "resume.json",
            retry_outcomes=frozenset({"recovery_capacity_required"}),
        )

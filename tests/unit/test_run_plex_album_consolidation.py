from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.run_plex_album_consolidation import (
    _event_paths,
    _is_under,
    _selection_paths,
)


def test_album_consolidation_inputs_extract_exact_selection_and_final_event_paths(
    tmp_path: Path,
) -> None:
    selection = tmp_path / "selection.json"
    selection.write_text(
        json.dumps(
            {
                "selected": [
                    {"path": r"M:\Music\Direct.mp3"},
                    {"inventory_before": {"path": r"M:\Music\Nested.mp3"}},
                ]
            }
        ),
        encoding="utf-8",
    )
    events = tmp_path / "events.jsonl"
    events.write_text(
        "\n".join(
            (
                json.dumps(
                    {
                        "event": "track_completed",
                        "path": r"M:\Music\Original.mp3",
                        "target_path": r"M:\Music\Renamed.mp3",
                    }
                ),
                json.dumps({"event": "track_completed", "path": r"M:\Music\Unchanged.mp3"}),
                json.dumps({"event": "track_started", "path": r"M:\Music\Ignored.mp3"}),
            )
        ),
        encoding="utf-8",
    )

    assert _selection_paths(selection) == (
        r"M:\Music\Direct.mp3",
        r"M:\Music\Nested.mp3",
    )
    assert _event_paths(events) == (
        r"M:\Music\Renamed.mp3",
        r"M:\Music\Unchanged.mp3",
    )
    assert _is_under(r"M:\Music\Unfiled\Track.mp3", r"M:\Music\Unfiled")
    assert not _is_under(r"M:\Music\Main Library\Track.mp3", r"M:\Music\Unfiled")


def test_album_consolidation_rejects_a_malformed_event_stream(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    events.write_text(
        "\n".join(
            (
                json.dumps({"event": "track_completed", "path": r"M:\Music\Before.mp3"}),
                "{not json}",
                json.dumps({"event": "track_completed", "path": r"M:\Music\After.mp3"}),
            )
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="Malformed JSON event"):
        _event_paths(events)

    malformed_lines: list[int] = []
    assert _event_paths(
        events,
        allow_malformed=True,
        malformed_lines=malformed_lines,
    ) == (r"M:\Music\Before.mp3", r"M:\Music\After.mp3")
    assert malformed_lines == [2]

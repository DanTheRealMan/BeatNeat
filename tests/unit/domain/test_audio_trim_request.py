"""One planned cut (domain/audio_trim): its limits, its reasons and its document."""

from __future__ import annotations

from typing import Any

import pytest

from beatneat.domain.audio_trim import TrimRequest


def _document(**changes: Any) -> dict[str, Any]:
    return {
        "path": r"C:\Music\song.mp3",
        "size_bytes": 1_000,
        "modified_time_ns": 1_700_000_000_000_000_000,
        "sample_rate": 44_100,
        "total_samples": 441_000,
        "keep_from": 44_100,
        "keep_to": 400_000,
        "start_reason": "previous_song",
        "end_reason": "silence",
        **changes,
    }


def test_a_request_round_trips() -> None:
    request = TrimRequest.from_document(_document())
    assert request.document() == _document()
    assert request.cuts_start and request.cuts_end and request.kept_samples == 355_900
    whole = TrimRequest.from_document(
        {
            key: value
            for key, value in _document(keep_from=0, keep_to=441_000).items()
            if not key.endswith("_reason")
        }
    )
    assert not whole.cuts_start and not whole.cuts_end and whole.start_reason is None


@pytest.mark.parametrize(
    "changes",
    [
        {"keep_from": -1},
        {"keep_from": 400_000},
        {"keep_to": 441_001},
        {"keep_from": 0},  # a reason without a cut
        {"start_reason": None},  # a cut without a reason
        {"keep_to": 441_000},
        {"end_reason": None},
        {"end_reason": "boring"},
        {"size_bytes": 0},
        {"sample_rate": 0},
        {"total_samples": 0},
        {"keep_from": 44_100.0},
        {"keep_from": True},
        {"path": " "},
        {"path": "a\0b"},
        {"extra": 1},
    ],
)
def test_a_wrong_request_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"trim|Unknown"):
        TrimRequest.from_document(_document(**changes))


def test_a_missing_field_is_named() -> None:
    document = _document()
    del document["modified_time_ns"]
    with pytest.raises(ValueError, match="modified_time_ns"):
        TrimRequest.from_document(document)
    with pytest.raises(ValueError, match="object"):
        TrimRequest.from_document(["song.mp3"])

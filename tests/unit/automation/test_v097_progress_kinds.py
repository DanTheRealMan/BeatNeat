"""Full Auto throttles provider waits by the update's kind, never by its wording (0.9.7)."""

from __future__ import annotations

from pathlib import Path

import pytest

import beatneat.automation.service as automation_module
from beatneat.application.library_processing import (
    LANE_QUEUE,
    RECOVERY_EXHAUSTED,
    RECOVERY_WAIT,
    LibraryProcessingProgress,
    WaitKind,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updates: list[tuple[str, WaitKind | None]]
) -> list[str]:
    """The preparation messages Full Auto sends for these updates, 20 s apart."""
    service = AutomationService.open(AppPaths.from_base(tmp_path / "kinds"))
    path = tmp_path / "track.mp3"
    events: list[dict[str, object]] = []
    clock = [100.0]

    def process(_selected: list[Path], **kwargs: object) -> dict[str, int]:
        progress = kwargs.get("progress")
        assert callable(progress)
        for message, kind in updates:
            progress(
                LibraryProcessingProgress(
                    stage="Identify & research",
                    completed=0,
                    total=1,
                    path=path,
                    message=message,
                    active=True,
                    kind=kind,
                )
            )
            clock[0] += 20.0
        return {"requested": 1}

    try:
        monkeypatch.setattr(automation_module.time, "monotonic", lambda: clock[0])
        monkeypatch.setattr(
            service,
            "preview_full_auto",
            lambda _paths: {
                "preview_id": "confirmed",
                "confirmation_id": "confirmed",
                "preview": {"paths": [str(path)]},
            },
        )
        monkeypatch.setattr(service, "process_library", process)
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: [])
        monkeypatch.setattr(service, "_full_auto_review_selection", lambda _path: (None, False))
        monkeypatch.setattr(
            service,
            "_full_auto_expected_outcome",
            lambda _path: {
                "outcome": "no_changes",
                "requires_attention": False,
                "message": "Current values are already supported.",
            },
        )
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        service.execute_full_auto([path], confirmation_id="confirmed", event_callback=events.append)
    finally:
        service.close()
    return [
        str(event["message"]) for event in events if event.get("event") == "preparation_progress"
    ]


def test_an_exhausted_recovery_budget_is_reported_once_whatever_its_wording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    updates: list[tuple[str, WaitKind | None]] = [
        ("MusicBrainz is out of retry time · first", RECOVERY_EXHAUSTED),
        ("MusicBrainz is out of retry time · again", RECOVERY_EXHAUSTED),
    ]
    assert _events(tmp_path, monkeypatch, updates) == [updates[0][0]]


def test_only_kinds_select_the_provider_wait_throttles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same words without a kind are ordinary updates: each one is shown.
    plain = "MusicBrainz recovery budget exhausted · continuing"
    updates: list[tuple[str, WaitKind | None]] = [
        (plain, None),
        (plain + " ", None),
        ("Waiting for MusicBrainz · 30s", RECOVERY_WAIT),
        ("Waiting for MusicBrainz · 10s", RECOVERY_WAIT),
        ("Two tracks wait for a lane", LANE_QUEUE),
    ]
    assert _events(tmp_path, monkeypatch, updates) == [message for message, _ in updates]

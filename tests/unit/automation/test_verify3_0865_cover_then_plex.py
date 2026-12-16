"""Third verification of "Plex after Apply" (0.8.65), on the trial merge ``8722475a1``.

A cover that waited is written later by the automation server: when it takes the writing role
(its start-up recovery) or on Activity's **Write them now**. That is who writes a confirmed
cover when the server writes and the desktop reads.

``test_probe_`` fails on the trial merge: the cover is written, but nothing tells Plex. Every
other cover write of the server is followed by its automatic Plex step, and so is the cover the
desktop writes itself.

The synthetic UAT seed and a temporary database; Plex is not configured and never contacted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _PNG,
    _apply_with_a_failed_cover,
    _apply_without_embedding,
    _cover,
)

from beatneat import cli
from beatneat.automation.service import AutomationService

# The other file's fixtures: the seeded sandbox and a service on it.
from tests.unit.automation import test_v0865_saved_cover_server_writes as server_writes  # isort: skip

seeded = server_writes.seeded
service = server_writes.service


@pytest.mark.parametrize("route", ["server-takes-writing", "write-them-now"])
def test_probe_a_cover_the_server_writes_later_is_followed_by_the_plex_step(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    # Adapted at the merge into the review approvals part (bus 0174): there the server writes
    # unattended only a cover an Apply's confirmation listed whose write was held back or
    # failed (the ruling of bus 0166); any other waits for Write them now. So the route of the
    # server taking writing starts from such a cover.
    if route == "server-takes-writing":
        _decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    else:
        _decision_id, target = _apply_without_embedding(service, seeded)
    told: list[list[Path]] = []

    def plex_step(paths: list[Path], **_scope: Any) -> dict[str, Any]:
        told.append([Path(path) for path in paths])
        return {"status": "completed"}

    monkeypatch.setattr(service, "_automatic_plex_after_apply", plex_step)

    if route == "server-takes-writing":
        # Adapted at the merge into the review approvals part (bus 0174): there the server
        # writes waiting covers once its recovery check has finished, in a run of its own
        # (``review.saved_covers.catch_up``, started by ``cli._start_saved_cover_catch_up``),
        # no longer inside the check. The route is that run's operation; the assertions are
        # unchanged.
        report = cli._run_startup_recovery(service, "test server")
        assert "saved_covers" not in report
        caught = service.invoke("review.saved_covers.catch_up", {})
        assert caught["embedded_count"] == 1
    else:
        preview = service.invoke("review.saved_covers.preview", {})
        result = service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        assert result["embedded_count"] == 1

    assert _cover(target) == _PNG  # the cover is in the file now
    assert told == [[target]], "the cover was written, but Plex was not told about the file"

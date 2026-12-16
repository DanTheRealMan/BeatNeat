"""0.8.62: a Pause or Cancel of a swap batch finishes every swap it started.

Pause holds at the next safe point. A swap is one step: its better copy comes
back from the recovery folder, it is fingerprinted, and the copy it replaces leaves the Library
(and a repairable finding is repaired). Until 0.8.62 a Pause or Cancel between two swaps also
skipped the removals of the swaps already restored, which left both copies of each in the
Library although their proposals read "carried out". Now the swaps not started stay approved for
a Continue, and the ones started are complete. Synthetic files and a temporary library only.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.automation.test_v0761_duplicate_copies import _integrity, _mp3, _scan
from tests.unit.automation.test_v0836dq_reaudit import (  # noqa: F401 (the fixture)
    _greenfields,
    _remove,
    _today,
    _truncated,
    library,
)

from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_swap_repository import SwapProposalStore


def _moonlight(service: AutomationService, music: Path) -> tuple[Path, Path]:
    """A second swap like Greenfields: a better copy with a repairable last frame, removed."""

    better = _truncated(
        _mp3(
            music / "Assorted" / "Billboard 1961" / "The Harbour Lights - Moonlight.mp3",
            title="Moonlight",
            artist="The Harbour Lights",
            album="Billboard Top 100 of 1961",
            kbps=192,
            marker=b"M192",
        )
    )
    worse = _mp3(
        music / "Main Library" / "The Harbour Lights" / "Singles 1961" / "07 Moonlight.mp3",
        title="Moonlight",
        artist="The Harbour Lights",
        album="Billboard Top 100 of 1961",
        kbps=128,
        marker=b"M128",
    )
    _scan(service, music)
    service.fingerprint([better, worse])
    _integrity(service, better, "fail", "truncated_final_frame")
    _integrity(service, worse, "pass", "none")
    return better, worse


def test_a_pause_between_two_swaps_finishes_the_first_and_keeps_the_second_approved(
    library: tuple[AutomationService, Path],  # noqa: F811 (the fixture)
) -> None:
    service, music = library
    green_better, green_worse = _greenfields(service, music)
    _remove(service, [green_better, green_worse])
    moon_better, moon_worse = _moonlight(service, music)
    _remove(service, [moon_better, moon_worse])
    _today(service)
    service.propose_duplicates_reaudit(require_analysis=False)
    store = SwapProposalStore(service.session_factory)
    keys = sorted(store.active_keys())
    assert len(keys) == 2
    service.decide_duplicates_reaudit(keys=keys, decision="approve")
    preview = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    order = list(preview["group_keys"])
    checks = iter([False, True])

    done = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]),
        group_keys=order,
        require_analysis=False,
        synchronize_plex=False,
        # The Pause arrives after the first swap's restore, before the second swap.
        is_cancelled=lambda: next(checks, True),
    )

    assert done["status"] == "stopped" and done["stop_reason"] == "cancelled"
    assert [item["key"] for item in done["items"]] == order[:1]
    # The first swap is complete: its better copy is back and the copy it replaces is gone.
    assert done["files_restored"] == 1 and done["files_removed"] == 1, done
    restored = {green_better, moon_better} - {
        path for path in (green_better, moon_better) if not path.exists()
    }
    assert len(restored) == 1
    (back,) = restored
    replaced = green_worse if back == green_better else moon_worse
    untouched = moon_better if back == green_better else green_better
    assert not replaced.exists() and not untouched.exists()
    states = store.get_many(order)
    assert states[order[0]].state == "applied"
    # The second swap was not started: still approved, for a Continue.
    assert states[order[1]].state == "approved"
    again = service.preview_duplicates_reaudit(
        group_keys=order[1:], approved=True, require_analysis=False
    )
    assert again["group_keys"] == order[1:] and again["confirmation_id"]

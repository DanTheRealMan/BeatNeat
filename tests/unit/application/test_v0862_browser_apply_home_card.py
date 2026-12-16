"""0.8.62 integration: Home's card of a browser Apply follows the shared job controls.

A browser Apply continues only in the browser Review session that confirmed it, under that
same consent, so Home never offers its Continue; Pause and Cancel are the shared ones, and an
interrupted browser Apply (a single-track one too) can be cancelled so it never continues.
"""

from __future__ import annotations

from beatneat.application.home_status import _named
from beatneat.db.operation_run_repository import RunCard


def _card(operation: str, status: str, transport: str = "browser_review") -> RunCard:
    return RunCard(
        run_id="c" * 32,
        operation=operation,
        status=status,
        done=1,
        total=4,
        estimated_seconds=None,
        updated_at="2026-11-28T12:00:00+00:00",
        transport=transport,
    )


def test_a_paused_browser_apply_offers_cancel_but_not_continue() -> None:
    card = _named(_card("review.apply.bulk_execute", "paused"))
    assert card.can_continue is False and card.can_cancel is True and card.can_pause is False


def test_a_running_browser_apply_offers_the_shared_pause_and_cancel() -> None:
    card = _named(_card("review.apply.bulk_execute", "running"))
    assert card.can_pause is True and card.can_cancel is True and card.can_continue is False


def test_an_interrupted_single_track_browser_apply_can_be_cancelled() -> None:
    card = _named(_card("review.apply.execute", "interrupted"))
    assert card.can_cancel is True and card.can_continue is False
    desktop = _named(_card("review.apply.execute", "interrupted", transport="desktop"))
    assert desktop.can_cancel is False


def test_a_desktop_bulk_apply_keeps_its_continue_with_a_new_confirmation() -> None:
    card = _named(_card("review.apply.bulk_execute", "paused", transport="desktop"))
    assert card.can_continue is True and card.continue_needs_preview is True

"""0.7.94 part B (A1): one track's Deep Research outage wait is a setting.

``deep_research_outage_wait_seconds`` (0-1,800, default 180) replaces the constant of 0.7.93: how
long one track waits out provider outages in all (at most three waits) before its provider jobs
are deferred. 0 defers at the first outage; a longer value waits longer (one wait lasts at most
150 s, or a third of a longer total). A bare service keeps 180 s. Fake sleeps only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.provider_runtime import (
    configure_shared_providers,
    create_deep_research_service,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.http import ProviderHttpError

_NOW = datetime(2026, 11, 1, tzinfo=UTC)
_OUTAGE = ProviderHttpError("cooldown", status=None, retryable=True, failure_kind="circuit_breaker")


def _service(sleeps: list[float], cooldown: float, **values: float) -> DeepResearchService:
    return DeepResearchService(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        sleep=sleeps.append,
        provider_cooldown_remaining=lambda: cooldown,
        **values,  # type: ignore[arg-type]
    )


def _down() -> None:
    raise _OUTAGE


def test_zero_defers_at_the_first_outage() -> None:
    sleeps: list[float] = []
    service = _service(sleeps, 30.0, outage_wait_seconds=0)
    with pytest.raises(ProviderHttpError):
        service._musicbrainz_call(_down)
    assert sleeps == []


def test_a_bare_service_keeps_the_180_second_total() -> None:
    sleeps: list[float] = []
    service = _service(sleeps, 200.0)
    with pytest.raises(ProviderHttpError):
        service._musicbrainz_call(_down)
    assert sum(sleeps) == pytest.approx(180.0)  # 150 s, then the 30 s left


def test_a_longer_setting_waits_longer() -> None:
    sleeps: list[float] = []
    service = _service(sleeps, 200.0, outage_wait_seconds=900)
    with pytest.raises(ProviderHttpError):
        service._musicbrainz_call(_down)
    # Three waits of the cooldown plus a second (one wait may last 300 s of a 900 s total).
    assert sum(sleeps) == pytest.approx(603.0)

    sleeps.clear()
    short = _service(sleeps, 200.0, outage_wait_seconds=60)
    with pytest.raises(ProviderHttpError):
        short._musicbrainz_call(_down)
    assert sum(sleeps) == pytest.approx(60.0)


def test_the_outage_wait_is_validated() -> None:
    with pytest.raises(ValueError, match="outage wait"):
        _service([], 0.0, outage_wait_seconds=1801)
    with pytest.raises(ValueError, match="outage wait"):
        _service([], 0.0, outage_wait_seconds=-1)


def test_the_setting_reaches_deep_research(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    try:
        online = {"online_lookup_enabled": True, "musicbrainz_enabled": True}
        default = create_deep_research_service(factory, UserSettings(**online))  # type: ignore[arg-type]
        assert default._outage_wait_budget() == 180.0
        assert default._outage_seconds_left == 180.0
        changed = create_deep_research_service(
            factory,
            UserSettings(deep_research_outage_wait_seconds=0, **online),  # type: ignore[arg-type]
        )
        assert changed._outage_wait_budget() == 0.0
        assert changed._outage_seconds_left == 0.0
    finally:
        configure_shared_providers(UserSettings())

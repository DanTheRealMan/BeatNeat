"""0.9.10: ``system.status`` and ``settings.update`` for Ask Deezer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application import provider_runtime as runtime
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.presence import AWAY_TRIES


def test_status_reports_the_switch_and_a_long_silence(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-deezer")
    service = AutomationService.open(seeded.app_paths)
    try:
        assert service.system_status()["deezer"] == {
            "enabled": True,
            "silent_since": None,
            "refused_tries": 0,
            "last_try_at": None,
        }
        since = datetime.now(UTC) - timedelta(days=2, hours=1)
        presence = runtime._deezer_presence(service.session_factory)

        def refused() -> dict[str, object]:
            raise ProviderHttpError("Provider returned HTTP 410.", status=410, retryable=False)

        for index in range(AWAY_TRIES):
            moment = since + timedelta(days=min(index, 2))
            with pytest.raises(ProviderHttpError):
                presence.ask(refused, now=lambda moment=moment: moment)
        service.update_settings({"deezer_enabled": False})
        assert service.system_status()["deezer"] == {
            "enabled": False,
            "silent_since": since.isoformat(),
            "refused_tries": AWAY_TRIES,
            "last_try_at": (since + timedelta(days=2)).isoformat(),
        }
        assert runtime._DEEZER_ASKED is False
        service.update_settings({"deezer_enabled": True})
        assert service.system_status()["deezer"]["enabled"] is True
        assert runtime._DEEZER_ASKED is True
    finally:
        service.close()

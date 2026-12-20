"""0.8.58: a key stored in a read-only window ends its rejection there, without a write.

A read-only window cannot clear the rejected key's stored record (the writer lease refuses the
write), so it forgets the rejection in memory and hides the record the replaced key left. A key
the writer refuses afterwards is shown again. Synthetic keys and a temporary database only.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.provider_runtime import TransactionalProviderCache
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.credential_health import (
    ACOUSTID_USER_KEY_SETTINGS,
    SETTINGS_PATHS,
    CredentialHealth,
)


def _a_moment_later() -> None:
    """Wait until the wall clock has moved on. The window and the writer stamp the replacement
    and the record with it, and in use a request lies between them; here they came within one tick
    of a coarse clock (Python 3.12 on Windows reads a 1-15.6 ms system clock), and a record from
    the replacement's own tick counts as the replaced key's."""

    moment = datetime.now(UTC)
    while datetime.now(UTC) <= moment:
        time.sleep(0.001)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_read_only_window_hides_the_replaced_keys_record_until_another_key_is_refused(
    tmp_path: Path,
) -> None:
    cache = TransactionalProviderCache(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    server = CredentialHealth()
    server.rejected("discogs", secret="synthetic-old", reason="key refused (HTTP 401)", cache=cache)
    clock = _Clock()
    window = CredentialHealth(clock=clock)
    assert [item["provider"] for item in window.snapshot(cache=cache)["rejected"]] == ["discogs"]

    # Read-only: the new key is stored, and only memory forgets the rejection (no cache).
    window.forget("discogs", cache=None)
    clock.now += 3600  # well past the stored record's re-read interval
    assert window.snapshot(cache=cache)["rejected"] == []
    stored = cache.get(provider="provider-credential", key="rejected-v1:discogs")
    assert stored is not None and stored.payload["state"] == "rejected"

    # The writer refuses the new key too: written again, so the window shows it.
    _a_moment_later()
    server.rejected("discogs", secret="synthetic-new", reason="key refused (HTTP 401)", cache=cache)
    clock.now += 3600
    assert [item["provider"] for item in window.snapshot(cache=cache)["rejected"]] == ["discogs"]


def test_the_repair_steps_name_the_settings_group_as_the_app_does() -> None:
    texts = (*SETTINGS_PATHS.values(), ACOUSTID_USER_KEY_SETTINGS)
    assert all("Identification and sources" not in text for text in texts)
    assert SETTINGS_PATHS["acoustid"].startswith(
        "Settings > Identification and research > Online sources > AcoustID application API key"
    )
    assert ACOUSTID_USER_KEY_SETTINGS == (
        "Settings > Identification and research > Online sources > AcoustID user API key > Change…"
    )

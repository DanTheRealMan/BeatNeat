"""Provider-cache boundary shared by production gateways and deterministic tests."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from beatneat.db.repositories import ProviderCacheRecord


class ProviderCache(Protocol):
    """Read and atomically persist bounded, non-secret provider payloads."""

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None: ...

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: Mapping[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> ProviderCacheRecord: ...

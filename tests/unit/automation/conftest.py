"""Shared fixtures for the automation unit lane."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


@pytest.fixture
def preview_fpcalc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow the startup probe on hosts without fpcalc, never a fingerprint or write."""
    import subprocess
    from functools import partial

    from beatneat.audio.fingerprint import ChromaprintAdapter
    from beatneat.automation import format_conversion_operations

    if ChromaprintAdapter().availability().available:
        return

    def version(command: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        assert command == ["fpcalc", "-version"], command
        return subprocess.CompletedProcess(command, 0, stdout="fpcalc version 1.6.2", stderr="")

    monkeypatch.setattr(
        format_conversion_operations,
        "ChromaprintAdapter",
        partial(
            ChromaprintAdapter,
            which=lambda name: name if name == "fpcalc" else None,
            runner=version,
        ),
    )


@pytest.fixture(autouse=True)
def retire_temporary_libraries() -> Iterator[None]:
    """Keep sharing within a case, including service restarts on the same database."""
    yield
    from beatneat.application.playlist_index import forget_playlist_indexes
    from beatneat.db.models import Base

    # Unlike the desktop, this worker opens thousands of distinct libraries. The
    # process index owns a cache connection for each, even after service.close().
    forget_playlist_indexes()
    # Engine.dispose() retires a pool, but SQLAlchemy's ORM write statements
    # live on each mapper, keyed by dialect. Each new engine has a new dialect.
    # Only clear already materialized caches in this test process. No mappers,
    # connections or metadata are replaced.
    for mapper in Base.registry.mappers:
        cache = vars(mapper).get("_compiled_cache")
        if cache is not None:
            cache.clear()

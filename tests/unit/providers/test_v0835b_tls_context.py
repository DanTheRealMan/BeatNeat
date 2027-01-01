"""0.8.35 (part QB): building a provider client never loads the certificate store.

Every ``UrllibTransport`` built its own ``ssl.create_default_context()`` when it was constructed,
which loads the system's certificate store (about 0.3 s on Windows). A Review selection that
started the automatic cover search built five on the GUI thread. The default context is now
created once per process, by the first HTTPS request, and shared.
"""

from __future__ import annotations

import ssl
import threading
from typing import Any

import pytest

from beatneat.providers import http as http_module
from beatneat.providers.http import UrllibTransport, default_tls_context


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[ssl.SSLContext]:
    made: list[ssl.SSLContext] = []
    real = ssl.create_default_context

    def counted(*args: Any, **kwargs: Any) -> ssl.SSLContext:
        context = real(*args, **kwargs)
        made.append(context)
        return context

    monkeypatch.setattr(http_module, "_DEFAULT_TLS_CONTEXT", None)
    monkeypatch.setattr(ssl, "create_default_context", counted)
    monkeypatch.setattr("http.client._create_https_context", lambda *_args, **_kwargs: counted())
    return made


def test_building_transports_loads_no_certificate_store(created: list[ssl.SSLContext]) -> None:
    transports = [UrllibTransport() for _ in range(5)]
    assert created == []
    handler = next(
        item
        for item in transports[0]._opener.handlers
        if isinstance(item, http_module._PinnedHTTPSHandler)
    )
    # The first HTTPS request takes the shared context; every later one the same.
    assert handler._tls_context is default_tls_context()
    assert len(created) == 1
    connection = http_module._PinnedHTTPSConnection(
        "provider.invalid", timeout=5, pinned_addresses=("93.184.216.34",)
    )
    assert connection._tls_context is created[0]
    assert len(created) == 1


def test_the_shared_context_asks_for_a_current_encryption(created: list[ssl.SSLContext]) -> None:
    assert default_tls_context().minimum_version == ssl.TLSVersion.TLSv1_2
    assert len(created) == 1


def test_the_shared_context_is_made_once_across_threads(created: list[ssl.SSLContext]) -> None:
    seen: list[ssl.SSLContext] = []
    start = threading.Barrier(8)

    def take() -> None:
        start.wait()
        seen.append(default_tls_context())

    threads = [threading.Thread(target=take) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(created) == 1
    assert all(context is created[0] for context in seen)


def test_a_given_context_is_used_instead(created: list[ssl.SSLContext]) -> None:
    own = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    handler = http_module._PinnedHTTPSHandler(context=own)
    assert handler._tls_context is own
    assert created == []

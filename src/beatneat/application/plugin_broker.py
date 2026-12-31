"""The broker: what a running plugin may ask the host for (plugins that propose, phase 2).

A plugin holds no socket, no file and no database handle. It asks through ``host(frame)``, and
the broker answers each frame (:meth:`PluginBroker.answer`):

* ``fetch``: an HTTPS GET the host makes for the plugin, only to a host its manifest declares
  **and** the user granted, through the bounded transport (``providers/http``: public and pinned
  addresses, TLS and redirect checks, redirects only to the same hosts), at most 5 MB of text, a
  User-Agent naming the plugin, paced, at most 100 a batch, stopped after repeated failures.
  Each request ends by the batch's deadline (:meth:`PluginBroker.bind_deadline`): its timeouts
  are what is left of the batch, and a request that would start too close to the end is refused.
  Anything else is refused, and the refusal is journaled with the host's name only (never the
  path or query, which could carry library data);
* ``log``: a bounded line the host keeps with the batch (never journaled, never shown in
  Review);
* ``store_get`` and ``store_set``: the plugin's own key-value store in the database, at most
  1 MiB. A batch's writes are held apart while it runs (the plugin reads its own writes) and
  reach the database only when the batch succeeds (:meth:`PluginBroker.commit_store`); a failed
  batch keeps none of them (:meth:`PluginBroker.discard_store`);
* ``progress``: how far the batch has come, for the run's progress.

The hosts and the plugin record the broker answers for are those of the batch's admission
(:meth:`PluginBroker.rebind`), never an earlier batch's. A malformed frame is answered with a
refusal; the broker never raises into the plugin.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.plugin_frames import (
    MAX_FETCH_FRAME_BYTES,
    FetchRequest,
    LogRequest,
    PluginProtocolError,
    ProgressRequest,
    StoreGetRequest,
    StoreSetRequest,
    encode,
    host_request,
    refused,
)
from beatneat.application.plugin_runtime import Deadline
from beatneat.db.engine import SessionFactory
from beatneat.db.plugin_repository import (
    STORE_MAX_KEYS,
    STORE_TOTAL_BYTES,
    STORE_VALUE_BYTES,
    InstalledPlugin,
    PluginRepository,
    PluginStoreFull,
    store_document,
)
from beatneat.domain.plugin_manifest import (
    PluginManifestError,
    grants_from_document,
    manifest_from_document,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpTransport,
    ProviderHttpError,
    RedirectPolicy,
)
from beatneat.providers.outgoing import open_transport

MAX_FETCH_BYTES: Final = 5_000_000
MAX_FETCHES_PER_BATCH: Final = 100
MAX_LOG_LINES: Final = 200
FAILURES_BEFORE_STOP: Final = 5
FETCH_TIMEOUT_SECONDS: Final = 15.0
FETCH_DEADLINE_SECONDS: Final = 30.0
# A request is not started with less than this left of the batch.
MIN_FETCH_SECONDS: Final = 1.0
_DELETED: Final = object()
_TEXT_TYPES: Final = ("text/", "application/json", "application/xml")
_TEXT_SUFFIXES: Final = ("+json", "+xml")


@dataclass(slots=True)
class Refusal:
    """One refused request: what kind, the host it named (if any) and why."""

    kind: str
    reason: str
    host: str | None = None

    def document(self) -> dict[str, Any]:
        return {"kind": self.kind, "reason": self.reason, "host": self.host}


@dataclass(slots=True)
class _Counters:
    fetches: int = 0
    failures: int = 0
    last_fetch: float | None = None
    dropped_logs: int = 0
    progress: tuple[int, int] | None = None
    logs: list[str] = field(default_factory=list)
    refusals: list[Refusal] = field(default_factory=list)


AUTHORITY_CHANGED: Final = (
    "The plugin's permissions, Settings or the reviewed list changed during the batch, so the "
    "request was not made."
)


class PluginBroker:
    """Answers one plugin's ``host(frame)`` calls for one run."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        plugin: InstalledPlugin,
        transport: HttpTransport | None = None,
        progress: Callable[[int, int], None] | None = None,
        min_interval_seconds: float = 0.25,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self.hosts: frozenset[str] = frozenset()
        self._plugin = plugin
        self.rebind(plugin)
        self._deadline: Deadline | None = None
        # The batch's full authority (plugin_host.BatchAuthority.holds), checked just before a
        # request is dispatched; the record's revision alone when none is bound.
        self._authority: Callable[[], bool] | None = None
        # The batch's store writes, held until it succeeds (key: value, or _DELETED).
        self._pending: dict[str, Any] = {}
        self._committed_sizes: dict[str, int] | None = None
        self._transport = transport
        self._progress = progress
        self._min_interval = max(0.0, min_interval_seconds)
        self._monotonic = monotonic
        self._sleep = sleep
        self._clock = clock or (lambda: datetime.now(UTC))
        self._counters = _Counters()

    # -- what the host reads after a batch ---------------------------------------------------

    @property
    def logs(self) -> tuple[str, ...]:
        return tuple(self._counters.logs)

    @property
    def refusals(self) -> tuple[Refusal, ...]:
        return tuple(self._counters.refusals)

    @property
    def fetches(self) -> int:
        return self._counters.fetches

    @property
    def last_progress(self) -> tuple[int, int] | None:
        return self._counters.progress

    def take_refusals(self) -> tuple[Refusal, ...]:
        """The refusals since the last call (the host journals them after each batch)."""

        taken = tuple(self._counters.refusals)
        self._counters.refusals.clear()
        return taken

    def new_batch(self) -> None:
        """The per-batch counts start again; store writes not committed are dropped."""

        self._counters.fetches = 0
        self.discard_store()

    def new_page(self) -> None:
        """A further page of a held finish (T0994): the per-batch counts start again, and the
        finish's store writes stay held for its one commit."""

        self._counters.fetches = 0

    def rebind(self, plugin: InstalledPlugin) -> None:
        """Answer for ``plugin`` as this batch admitted it: its record, and the hosts it both
        declares and has been granted now."""

        try:
            manifest = manifest_from_document(plugin.manifest)
            grants = grants_from_document(plugin.grants).effective()
        except PluginManifestError as exc:
            raise PluginManifestError("The installed plugin's record is unreadable.") from exc
        if plugin.id != self._plugin.id:
            raise PluginManifestError("A broker answers for one plugin only.")
        self._plugin = plugin
        # Declared in the manifest and granted by the user, both.
        self.hosts = frozenset(grants.network) & frozenset(manifest.permissions.network)
        # The record's revision this batch was admitted on (0: a record never saved).
        self._revision = plugin.revision

    def bind_authority(self, holds: Callable[[], bool] | None) -> None:
        """The batch's full authority: Plugins allowed, Developer mode for a plugin in
        development, the reviewed list and the record's revision, as admission checks them."""

        self._authority = holds

    def _authority_holds(self) -> bool:
        """Whether the batch's authority still holds (a grant or a revoke, a switch in Settings
        or a changed reviewed list since refuses the network work it would do)."""

        if self._authority is not None:
            return bool(self._authority())
        if not self._revision:
            return True
        with self._session_factory() as session:
            return PluginRepository(session).revision(self._plugin.id) == self._revision

    def bind_deadline(self, deadline: Deadline) -> None:
        """Every request from now on ends by ``deadline`` (the batch's)."""

        self._deadline = deadline

    def _remaining(self) -> float | None:
        return None if self._deadline is None else self._deadline.remaining()

    # -- the store's overlay -----------------------------------------------------------------

    def commit_store(self) -> None:
        """The batch succeeded: its store writes reach the database, in one transaction whose
        final state must fit the store's limits (:class:`PluginStoreFull` otherwise)."""

        pending, self._pending = self._pending, {}
        self._committed_sizes = None
        if not pending:
            return
        with self._session_factory.begin() as session:
            PluginRepository(session).store_apply(
                self._plugin.id,
                {key: None if value is _DELETED else value for key, value in pending.items()},
                at=self._clock(),
            )

    def discard_store(self) -> None:
        """The batch failed (or a new one starts): its store writes are dropped."""

        self._pending = {}
        self._committed_sizes = None

    @property
    def pending_store(self) -> dict[str, Any]:
        """The batch's store writes not yet committed (``None`` marks a deleted key)."""

        return {key: None if value is _DELETED else value for key, value in self._pending.items()}

    # -- answering ---------------------------------------------------------------------------

    def answer(self, frame: str) -> str:
        try:
            request = host_request(frame)
        except PluginProtocolError as exc:
            return self._refuse("malformed", str(exc))
        try:
            if isinstance(request, FetchRequest):
                return self._fetch(request)
            if isinstance(request, LogRequest):
                return self._log(request)
            if isinstance(request, StoreGetRequest):
                return self._store_get(request)
            if isinstance(request, StoreSetRequest):
                return self._store_set(request)
            if isinstance(request, ProgressRequest):
                return self._report_progress(request)
        except (SQLAlchemyError, OSError, ValueError, RuntimeError):
            return self._refuse("host", "The host could not answer this request.")
        return self._refuse("malformed", "The host does not answer this kind of frame.")

    def refuse_oversized(self) -> str:
        """A request too large to carry (the plugin-host child refused it without sending)."""

        return self._refuse("malformed", "A frame is larger than 1 MiB.")

    def _refuse(self, kind: str, reason: str, host: str | None = None) -> str:
        self._counters.refusals.append(Refusal(kind, reason, host))
        return refused(reason)

    def _fetch(self, request: FetchRequest) -> str:
        parts = urlsplit(request.url)
        host = (parts.hostname or "").casefold().rstrip(".")
        try:
            port = parts.port
        except ValueError:
            port = -1
        if (
            parts.scheme != "https"
            or not host
            or parts.username
            or parts.password
            or port not in (None, 443)
            or any(character.isspace() for character in request.url)
        ):
            return self._refuse(
                "fetch", "A fetch is an https:// address without a port or a user name.", host
            )
        if host not in self.hosts:
            return self._refuse(
                "fetch",
                "The plugin may reach only the hosts its manifest declares and you granted.",
                host,
            )
        if not self._authority_holds():
            return self._refuse("fetch", AUTHORITY_CHANGED, host)
        counters = self._counters
        if counters.fetches >= MAX_FETCHES_PER_BATCH:
            return self._refuse("fetch", "The plugin made too many requests in one batch.", host)
        if counters.failures >= FAILURES_BEFORE_STOP:
            return self._refuse(
                "fetch", "The host stopped asking after repeated failed requests.", host
            )
        now = self._monotonic()
        wait = 0.0
        if counters.last_fetch is not None and self._min_interval:
            wait = max(0.0, counters.last_fetch + self._min_interval - now)
        remaining = self._remaining()
        if remaining is not None and remaining - wait < MIN_FETCH_SECONDS:
            return self._refuse(
                "fetch", "The batch's time was nearly spent, so the request was not made.", host
            )
        if wait > 0:
            self._sleep(wait)
            # The safe point: after the pacing, just before the request goes out.
            if not self._authority_holds():
                return self._refuse("fetch", AUTHORITY_CHANGED, host)
        counters.last_fetch = self._monotonic()
        counters.fetches += 1
        transport = self._transport or open_transport(
            "plugin",
            None,
            maximum_body_bytes=MAX_FETCH_BYTES,
            redirect_policy=RedirectPolicy(allowed_hosts=self.hosts, maximum_redirects=3),
        )
        left = self._remaining()
        timeout = FETCH_TIMEOUT_SECONDS if left is None else min(FETCH_TIMEOUT_SECONDS, left)
        overall = FETCH_DEADLINE_SECONDS if left is None else min(FETCH_DEADLINE_SECONDS, left)
        try:
            response = transport.send(
                HttpRequest(
                    method="GET",
                    url=request.url,
                    headers={
                        "User-Agent": (f"BeatNeat-plugin/{self._plugin.id}/{self._plugin.version}"),
                        "Accept": "application/json, application/xml, text/*;q=0.9",
                    },
                    body=None,
                    timeout=max(0.1, timeout),
                    maximum_response_bytes=MAX_FETCH_BYTES,
                    deadline_seconds=max(0.1, overall),
                )
            )
        except (ProviderHttpError, ValueError, OSError):
            counters.failures += 1
            return encode({"type": "failed", "reason": "The request failed."})
        final_host = (urlsplit(response.final_url or request.url).hostname or "").casefold()
        if final_host not in self.hosts:
            return self._refuse(
                "fetch", "The answer came from a host the plugin may not reach.", final_host
            )
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
        if not (content_type.startswith(_TEXT_TYPES) or content_type.endswith(_TEXT_SUFFIXES)):
            return self._refuse("fetch", "The host passes only text answers to a plugin.", host)
        if len(response.body) > MAX_FETCH_BYTES:
            return self._refuse("fetch", "The answer is larger than 5 MB.", host)
        counters.failures = 0
        return encode(
            {
                "type": "fetched",
                "status": response.status,
                "content_type": content_type,
                "body": response.body.decode("utf-8", errors="replace"),
            },
            limit=MAX_FETCH_FRAME_BYTES,
        )

    def _log(self, request: LogRequest) -> str:
        counters = self._counters
        if len(counters.logs) >= MAX_LOG_LINES:
            counters.dropped_logs += 1
        else:
            message = "".join(
                character if character.isprintable() else " " for character in request.message
            )
            counters.logs.append(f"{request.level}: {message}")
        return encode({"type": "ok"})

    def _store_get(self, request: StoreGetRequest) -> str:
        if request.key in self._pending:
            held = self._pending[request.key]
            return encode({"type": "value", "value": None if held is _DELETED else held})
        with self._session_factory() as session:
            value = PluginRepository(session).store_get(self._plugin.id, request.key)
        return encode({"type": "value", "value": value})

    def _store_set(self, request: StoreSetRequest) -> str:
        """Hold the write for the batch, within the store's limits as they would be after it."""

        key = request.key
        if request.value is None:
            self._pending[key] = _DELETED
            return encode({"type": "ok"})
        try:
            document = store_document(request.value)
        except (TypeError, ValueError):
            return self._refuse("store", "A stored value is JSON.")
        size = len(document.encode("utf-8"))
        if size > STORE_VALUE_BYTES:
            return self._refuse("store", str(PluginStoreFull("A stored value is at most 256 KiB.")))
        if self._committed_sizes is None:
            with self._session_factory() as session:
                self._committed_sizes = PluginRepository(session).store_sizes(self._plugin.id)
        sizes = dict(self._committed_sizes)
        for held_key, held in self._pending.items():
            if held is _DELETED:
                sizes.pop(held_key, None)
            else:
                sizes[held_key] = len(held_key.encode("utf-8")) + len(
                    store_document(held).encode("utf-8")
                )
        sizes[key] = len(key.encode("utf-8")) + size
        if len(sizes) > STORE_MAX_KEYS:
            return self._refuse("store", "The plugin's store holds at most 1,000 keys.")
        if sum(sizes.values()) > STORE_TOTAL_BYTES:
            return self._refuse("store", "The plugin's store holds at most 1 MiB.")
        self._pending[key] = request.value
        return encode({"type": "ok"})

    def _report_progress(self, request: ProgressRequest) -> str:
        done = min(request.done, request.total) if request.total else request.done
        self._counters.progress = (done, request.total)
        if self._progress is not None:
            self._progress(done, request.total)
        return encode({"type": "ok"})


__all__ = ["MAX_FETCHES_PER_BATCH", "MIN_FETCH_SECONDS", "PluginBroker", "Refusal"]

"""``beatneat automation drain``: drain the running API server for a deploy (0.7.69).

Until 0.7.69 a deploy paused the long-running writer with STOP files that each ledger driver
checked between its batches, waited for the batch in flight to end (15-50 minutes), stopped the
server by hand and started the new version; a restart before the old process had exited left the
new server read-only. The drain is one command:

1. ``POST /v1/system/drain`` (``system.drain``): the server refuses every new write at once
   (HTTP 503 ``writer_draining`` with ``Retry-After``: a driver's next batch is refused instead
   of started), and each write already running finishes at its own boundary and returns its
   result to its client;
2. this client polls ``GET /v1/status/busy`` until the server reports ``writer.drain.drained``;
3. with ``exit_when_drained`` (the default) the server shuts down gracefully, releasing the
   writer lease, and the client waits until the server's process has exited, so the next server
   can be started at once (it takes the lease immediately and recovers before it writes).

The client never opens the database. It finds the server and the full-access token like other
local clients: ``--url`` / ``--token``, else ``BEATNEAT_API_TOKEN``, the published connection
file (``automation-api.json``) and token file, else the OS credential store; the token is never
printed. Exit status: 0 drained (and exited), 1 not drained within ``--wait``, 2 the server could
not be reached or refused the request.
"""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from beatneat.automation.access import (
    CONNECTION_FILE_NAME,
    FULL_TOKEN_KEY,
    TOKEN_ENVIRONMENT,
    TOKEN_FILE_NAME,
    default_token_directory,
    read_token_file,
    token_store_factory,
)
from beatneat.data_folders import verify_file_location
from beatneat.environment_names import environment_value
from beatneat.loopback_http import open_server

DEFAULT_URL: Final = "http://127.0.0.1:8765"
REQUEST_TIMEOUT_SECONDS: Final = 30.0
POLL_SECONDS: Final = 2.0
_CANCEL_PATH: Final = "/v1/system/drain/cancel"


class DrainClientError(RuntimeError):
    """The server could not be reached or refused the drain request."""


class DrainExitStarted(DrainClientError):
    """The server explicitly reported that its exit had started."""


@dataclass(frozen=True, slots=True)
class DrainTarget:
    url: str
    token: str
    token_source: str


def resolve_target(
    *,
    url: str | None = None,
    token: str | None = None,
    connection_file: Path | None = None,
    environment: Mapping[str, str] | None = None,
    checked_publication: Mapping[str, Any] | None = None,
) -> DrainTarget:
    """The server URL and full-access token (see the module); never generates a token."""

    env = os.environ if environment is None else environment
    connection_path = connection_file or default_token_directory() / CONNECTION_FILE_NAME
    if checked_publication is not None:
        # A writer-bound call already validated this exact private file. Do not reopen
        # a possibly replaced publication or supply a default address for that call.
        document = checked_publication
        resolved_url = str(document["url"]).rstrip("/")
    else:
        verify_file_location(connection_path)
        try:
            found_document = json.loads(connection_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            found_document = {}
        document = found_document if isinstance(found_document, dict) else {}
        resolved_url = (url or str(document.get("url") or "") or DEFAULT_URL).rstrip("/")
    if token is not None and token.strip():
        return DrainTarget(resolved_url, token.strip(), "argument")
    from_environment = (environment_value(TOKEN_ENVIRONMENT, environment=env) or "").strip()
    if from_environment:
        return DrainTarget(resolved_url, from_environment, "environment")
    published = document.get("token_file")
    candidates = [
        Path(published) if isinstance(published, str) and published else None,
        connection_path.parent / TOKEN_FILE_NAME,
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        found = read_token_file(candidate)
        if found:
            return DrainTarget(resolved_url, found, "token_file")
    try:
        stored = token_store_factory().get(FULL_TOKEN_KEY)
    except Exception:
        stored = None
    if stored:
        return DrainTarget(resolved_url, stored, "credential_store")
    raise DrainClientError(
        "No API token: pass --token, set BEATNEAT_API_TOKEN, or start the server once so it "
        "publishes its token file."
    )


class DrainClient:
    """A small HTTP client of the running server's drain and readiness endpoints."""

    def __init__(
        self,
        target: DrainTarget,
        *,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        process_exists: Callable[[int], bool] | None = None,
        poll_seconds: float = POLL_SECONDS,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._target = target
        self._open = opener or open_server
        self._sleep = sleep
        self._clock = clock
        if process_exists is None:
            from beatneat.db.writer_lease import _process_exists

            process_exists = _process_exists
        self._process_exists = process_exists
        self._poll_seconds = max(0.0, float(poll_seconds))
        self._timeout = timeout

    def _request(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(dict(body)).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._target.token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self._target.url}{path}", data=data, method=method, headers=headers
        )
        try:
            with self._open(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            message = f"HTTP {exc.code} from {method} {path}: {detail}"
            if path == _CANCEL_PATH and exc.code == 400:
                kind = exc.headers.get("X-BeatNeat-Error") if exc.headers is not None else None
                # Remove the text fallback once older servers without the header retire.
                # Match their first clause, never a path or a question about another error.
                legacy_exit = (
                    kind is None
                    and isinstance(detail, str)
                    and detail.partition(";")[0].removesuffix(".")
                    == "The server is already exiting"
                )
                if kind == "writer_exiting" or legacy_exit:
                    raise DrainExitStarted(message) from exc
            raise DrainClientError(message) from exc
        except http.client.RemoteDisconnected:
            # An EOF without a status line during shutdown is still a disconnect. The wait
            # loop checks the last known server process before it reports an exit.
            raise
        except http.client.HTTPException:
            # A reflected request or a broken status line cannot establish that the server
            # drained or exited. Do not include endpoint-supplied bytes in the error.
            raise DrainClientError("No usable HTTP reply from the automation server.") from None

    def drain(
        self, *, exit_when_drained: bool, reason: str | None = None, stop_runs: bool = False
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"exit_when_drained": exit_when_drained}
        if reason:
            body["reason"] = reason
        if stop_runs:
            # 0.7.78: operation runs stop at their next safe boundary (paused).
            body["stop_runs"] = True
        result = self._request("POST", "/v1/system/drain", body)
        return result if isinstance(result, dict) else {}

    def cancel(self) -> dict[str, Any]:
        result = self._request("POST", _CANCEL_PATH, {})
        return result if isinstance(result, dict) else {}

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        """``POST /v1/system/take-writing`` (0.8.59, ``system.take_writing``)."""

        result = self._request(
            "POST", "/v1/system/take-writing", {"wait_seconds": float(wait_seconds)}
        )
        return result if isinstance(result, dict) else {}

    def busy(self) -> dict[str, Any] | None:
        """``GET /v1/status/busy``; ``None`` once the server no longer answers."""

        try:
            result = self._request("GET", "/v1/status/busy")
        except DrainClientError:
            raise
        except (OSError, ValueError):
            return None
        return result if isinstance(result, dict) else None

    def wait(
        self,
        *,
        exit_when_drained: bool,
        wait_seconds: float,
        progress: Callable[[str], None] = lambda _message: None,
    ) -> str:
        """``exited``, ``drained`` or ``timeout`` (see the module)."""

        deadline = self._clock() + max(0.0, float(wait_seconds))
        pid: int | None = None
        last_message = ""
        while True:
            document = self.busy()
            if document is None:
                # The server no longer answers: wait for its process to end (lease released).
                while pid is not None and self._process_exists(pid):
                    if self._clock() >= deadline:
                        return "timeout"
                    self._sleep(min(self._poll_seconds, 0.5) or 0.1)
                return "exited" if exit_when_drained else "drained"
            process = document.get("process")
            if isinstance(process, dict) and isinstance(process.get("pid"), int):
                pid = int(process["pid"])
            writer = document.get("writer") if isinstance(document.get("writer"), dict) else {}
            drain = writer.get("drain") if isinstance(writer, dict) else None
            in_flight = document.get("writes_in_flight", 0)
            if isinstance(drain, dict) and drain.get("drained") and not exit_when_drained:
                return "drained"
            operations = [
                str(item.get("operation"))
                for item in document.get("operations", [])
                if isinstance(item, dict) and item.get("writes")
            ]
            message = (
                f"draining: {in_flight} write(s) in flight"
                + (f" ({', '.join(operations)})" if operations else "")
                if not (isinstance(drain, dict) and drain.get("drained"))
                else "drained; waiting for the server to exit"
            )
            if message != last_message:
                progress(message)
                last_message = message
            if self._clock() >= deadline:
                return "timeout"
            self._sleep(self._poll_seconds)

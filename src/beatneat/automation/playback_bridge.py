"""A playback MCP server that is a client of the running BeatNeat API (0.7.54).

Standard library only, on purpose: the installer exports a single script
(``beatneat automation playback-bridge --install``) and run by any Python 3.10+, so a Claude
client registered with it never holds the BeatNeat virtual environment's executable open and
never blocks a deploy. It never opens the database: every tool forwards to the running API
server over loopback HTTP with the published playback-only token.

* It uses the selected library's unversioned folder for the connection file and playback
  token. As a standalone client it does not inspect SQLite, choose between two libraries,
  or repair a missing old-folder marker. An unresolved choice needs a normal desktop start.
  The shared folder lock and the file checks also apply to the exported script.
* While the server restarts or a deploy replaces it, a call is retried (connection refused,
  timeout, 502/503/504) for the retry window (the setting ``automation_client_retry_seconds``,
  default 45 s, published in the connection file; ``--retry-seconds`` overrides), re-reading the
  connection file each time. A 401 re-reads the token file once (the server may have issued a
  new token) before it is reported.
* It speaks MCP over stdio (JSON-RPC 2.0, one message per line, the ``initialize`` handshake of
  protocol revisions 2024-11-05 to 2025-11-25) and offers ``library_play``,
  ``library_play_stop``, ``library_play_pause``, ``library_play_resume``,
  ``library_play_status``, ``plex_track_links`` and ``beatneat_readiness``.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import IO, Any

# BEGIN shared file checks
from .. import __version__ as BRIDGE_VERSION
from ..file_locations import (
    DAMAGED_LIBRARY_HELP,
    DataFolderStartupError,
    _directory,
    location_lock,
    read_library_choice,
    verify_file_location,
)
from ..loopback_http import open_server

# END shared file checks

DEFAULT_RETRY_SECONDS = 45.0
REQUEST_TIMEOUT_SECONDS = 20.0
CONNECTION_FILE_NAME = "automation-api.json"
PLAYBACK_TOKEN_FILE_NAME = "automation-api-playback-token.txt"  # nosec B105 # a file name, not a secret
HANDSHAKE_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
_RETRY_STATUSES = frozenset({502, 503, 504})


def _families() -> tuple[Path, Path]:
    """Mirror the installed program's platform layout without importing it."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        parent = Path(local) / "DanTheRealMan"
    elif sys.platform == "darwin":
        parent = Path.home() / "Library" / "Application Support"
    else:
        parent = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return parent / "MP3 Cleaner" / "v0", parent / "BeatNeat" / "v0"


def _choice_file() -> Path:
    legacy, _ = _families()
    return legacy.parent.parent / ".beatneat-v0-data-folder"


def default_directory() -> Path:
    """Only a single library or a saved decision can identify a default publication."""
    legacy, current = _families()
    refusal = "Open BeatNeat once to choose the library before connecting playback."
    try:
        if legacy.is_file():
            verify_file_location(legacy)
            if _directory(current):
                return current.parent
            raise DataFolderStartupError(refusal)
        has_legacy, has_current = _directory(legacy), _directory(current)
        if not has_legacy:
            return current.parent
        if not has_current:
            return legacy.parent
        answer = read_library_choice(_choice_file(), legacy, current)
        if answer is not None:
            return answer[0].parent
    except OSError as exc:
        raise DataFolderStartupError(refusal) from exc
    # A file-only client cannot tell which library, if either, is damaged.
    raise DataFolderStartupError(
        f"{refusal} Check both folders, {legacy} and {current}. {DAMAGED_LIBRARY_HELP}"
    )


class BridgeError(RuntimeError):
    """A call the bridge could not complete; ``status`` is the HTTP status when there was one."""

    def __init__(self, message: str, *, status: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


class PlaybackApiClient:
    """Forward playback calls to the running API with the published playback token."""

    def __init__(
        self,
        *,
        connection_file: Path | None = None,
        token_file: Path | None = None,
        url: str | None = None,
        retry_seconds: float | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connection_file = connection_file or default_directory() / CONNECTION_FILE_NAME
        self._token_file = token_file
        self._url = url
        self._retry_seconds = retry_seconds
        self._timeout = timeout
        self._open = opener or open_server
        self._sleep = sleep
        self._clock = clock
        self.attempts = 0

    # -- discovery ------------------------------------------------------------------------------

    def _connection(self) -> dict[str, Any]:
        try:
            verify_file_location(self._connection_file)
            document = json.loads(self._connection_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return document if isinstance(document, dict) else {}

    def _target(self) -> tuple[str | None, Path, float]:
        connection = self._connection()
        url = self._url or connection.get("url")
        token_file = self._token_file
        if token_file is None:
            published = connection.get("playback_token_file")
            token_file = (
                Path(published)
                if isinstance(published, str) and published
                else self._connection_file.parent / PLAYBACK_TOKEN_FILE_NAME
            )
        retry = self._retry_seconds
        if retry is None:
            published_retry = connection.get("client_retry_seconds")
            retry = (
                float(published_retry)
                if isinstance(published_retry, int | float)
                and not isinstance(published_retry, bool)
                else DEFAULT_RETRY_SECONDS
            )
        return (str(url).rstrip("/") if url else None), token_file, max(0.0, retry)

    @staticmethod
    def _token(path: Path) -> str | None:
        try:
            verify_file_location(path)
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return text or None

    # -- calls ----------------------------------------------------------------------------------

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        """One API call, retried across restarts for the retry window (see the module doc)."""

        started = self._clock()
        delay = 0.5
        reread_token = False
        last_error = "the BeatNeat API server is not running"
        while True:
            url, token_file, retry_window = self._target()
            token = self._token(token_file)
            if url is not None and token is not None:
                self.attempts += 1
                try:
                    return self._request(method, url + path, token, body)
                except http.client.HTTPException:
                    # Never echo the response line or repeat a possibly delivered command.
                    last_error = "No usable HTTP reply from the automation server."
                    if method != "GET":
                        raise BridgeError(last_error) from None
                except BridgeError as exc:
                    if exc.status == 401 and not reread_token:
                        # The server may have a new token: read the file again once.
                        reread_token = True
                        continue
                    if exc.status is not None and exc.status not in _RETRY_STATUSES:
                        raise
                    last_error = str(exc)
            elif url is None:
                last_error = "no connection file names the BeatNeat API server"
            else:
                last_error = "the playback token file is missing or empty"
            if self._clock() - started >= retry_window:
                raise BridgeError(f"{last_error} (retried for {retry_window:.0f} s)", status=None)
            self._sleep(delay)
            delay = min(delay * 2, 5.0)

    def _request(self, method: str, url: str, token: str, body: dict[str, Any] | None) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self._open(request, timeout=self._timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            detail: Any
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            raise BridgeError(
                f"the API answered {exc.code}" + (f": {detail}" if detail else ""),
                status=exc.code,
                detail=detail,
            ) from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise BridgeError(f"the API server is unreachable ({reason})") from None
        try:
            return json.loads(payload.decode("utf-8")) if payload else {}
        except ValueError as exc:
            raise BridgeError("the API answered with something other than JSON") from exc


# -- tools ----------------------------------------------------------------------------------------


def _object_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "additionalProperties": False}


TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "library_play",
        "description": (
            "Play one library track on this PC (changes no file, database row or Plex item). "
            "Give exactly one of path (in the library roots), BeatNeat track_id or Plex "
            "rating_key. Only with a path, set follow_renames to true to play a unique verified "
            "rename. Otherwise a missing path can return the present path without playback. "
            "Choose player builtin or "
            "default_app. Optional start_seconds and preview_seconds (1-600)."
        ),
        "inputSchema": _object_schema(
            {
                "path": {"type": "string"},
                "rating_key": {"type": "string"},
                "track_id": {"type": "integer", "minimum": 1, "maximum": 2**63 - 1},
                "follow_renames": {"type": "boolean", "default": False},
                "start_seconds": {"type": "number", "minimum": 0},
                "preview_seconds": {"type": "number", "minimum": 1, "maximum": 600},
                "player": {"type": "string", "enum": ["builtin", "default_app"]},
            }
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "library_play_stop",
        "description": "Stop the built-in player of the running BeatNeat server.",
        "inputSchema": _object_schema({}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "library_play_pause",
        "description": "Pause the built-in player.",
        "inputSchema": _object_schema({}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "library_play_resume",
        "description": "Resume the paused built-in player.",
        "inputSchema": _object_schema({}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "library_play_status",
        "description": "What the built-in player is doing: state, path, position, duration.",
        "inputSchema": _object_schema({}),
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "plex_track_links",
        "description": (
            "Links that open 1-500 tracks (library paths and/or Plex rating keys) in Plex Web on "
            "the LAN (plex_web_url, primary) and app.plex.tv; links never carry the Plex token."
        ),
        "inputSchema": _object_schema(
            {
                "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 500},
                "rating_keys": {"type": "array", "items": {"type": "string"}, "maxItems": 500},
            }
        ),
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
    {
        "name": "beatneat_readiness",
        "description": (
            "Whether the running BeatNeat server is busy: every operation in flight, whether "
            "a write runs, its writer lease. Answered at once, also during a write batch."
        ),
        "inputSchema": _object_schema({}),
        "annotations": {"readOnlyHint": True, "idempotentHint": True},
    },
)
_PLAY_FIELDS = (
    "path",
    "rating_key",
    "track_id",
    "follow_renames",
    "start_seconds",
    "preview_seconds",
    "player",
)


def run_tool(client: PlaybackApiClient, name: str, arguments: dict[str, Any]) -> Any:
    """Forward one tool call; raises ``BridgeError`` or ``ValueError``."""

    known = next(
        (tool["inputSchema"]["properties"] for tool in TOOLS if tool["name"] == name), None
    )
    unknown = sorted(set(arguments) - set(known)) if known is not None else []
    if unknown:
        raise ValueError(f'{name}: There is no argument "{unknown[0]}". Nothing was started.')
    if name == "library_play":
        body = {key: arguments[key] for key in _PLAY_FIELDS if key in arguments}
        return client.call("POST", "/v1/library/play", body)
    if name in {"library_play_stop", "library_play_pause", "library_play_resume"}:
        return client.call("POST", "/v1/library/play/" + name.rsplit("_", 1)[1], {})
    if name == "library_play_status":
        return client.call("GET", "/v1/library/play/status")
    if name == "plex_track_links":
        body = {
            key: arguments[key]
            for key in ("paths", "rating_keys")
            if arguments.get(key) is not None
        }
        return client.call("POST", "/v1/plex/track-links", body)
    if name == "beatneat_readiness":
        return client.call("GET", "/v1/status/busy")
    raise ValueError(f"Unknown tool: {name}")


# -- MCP over stdio -------------------------------------------------------------------------------


def handle_message(client: PlaybackApiClient, message: dict[str, Any]) -> dict[str, Any] | None:
    """One JSON-RPC message in, its response out (``None`` for a notification)."""

    method = message.get("method")
    identifier = message.get("id")
    if "id" not in message:
        return None  # notifications/initialized, cancellations: nothing to answer
    raw_params = message.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[-1]
        return _result(
            identifier,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "beatneat-playback-bridge",
                    "title": "BeatNeat",
                    "version": BRIDGE_VERSION,
                },
                "instructions": (
                    "Plays tracks through the running BeatNeat server; never writes media."
                ),
            },
        )
    if method == "ping":
        return _result(identifier, {})
    if method == "tools/list":
        return _result(identifier, {"tools": list(TOOLS)})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _error(identifier, -32602, "tools/call needs a tool name and an object")
        try:
            payload = run_tool(client, name, arguments)
        except ValueError as exc:
            return _error(identifier, -32602, str(exc))
        except BridgeError as exc:
            document = {"error": str(exc), "status": exc.status, "detail": exc.detail}
            return _result(
                identifier,
                {
                    "content": [{"type": "text", "text": json.dumps(document, ensure_ascii=False)}],
                    "isError": True,
                },
            )
        structured = payload if isinstance(payload, dict) else {"result": payload}
        return _result(
            identifier,
            {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "structuredContent": structured,
                "isError": False,
            },
        )
    return _error(identifier, -32601, f"Method not found: {method}")


def _result(identifier: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": identifier, "result": result}


def _error(identifier: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


def serve(
    client: PlaybackApiClient,
    lines: Iterable[str],
    output: IO[str],
    *,
    request_context: Callable[[], AbstractContextManager[Any]] = nullcontext,
) -> None:
    """Answer newline-delimited JSON-RPC messages until the input ends."""

    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except ValueError:
            _write(output, _error(None, -32700, "Parse error"))
            continue
        with request_context():
            messages = message if isinstance(message, list) else [message]
            responses = [
                response
                for item in messages
                if isinstance(item, dict) and (response := handle_message(client, item)) is not None
            ]
            if isinstance(message, list):
                if responses:
                    _write(output, responses)
            elif responses:
                _write(output, responses[0])


def _write(output: IO[str], document: Any) -> None:
    output.write(json.dumps(document, ensure_ascii=False) + "\n")
    output.flush()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="beatneat_playback_bridge",
        description="MCP playback tools forwarded to the running BeatNeat API (stdio).",
    )
    parser.add_argument("--connection-file", type=Path, default=None)
    parser.add_argument("--token-file", type=Path, default=None)
    parser.add_argument("--url", default=None, help="the API base URL (default: connection file)")
    parser.add_argument(
        "--retry-seconds",
        type=float,
        default=None,
        help="how long a call waits for the server (default: the published setting, 45 s)",
    )
    return parser


def client_from_arguments(arguments: argparse.Namespace) -> PlaybackApiClient:
    return PlaybackApiClient(
        connection_file=arguments.connection_file,
        token_file=arguments.token_file,
        url=arguments.url,
        retry_seconds=arguments.retry_seconds,
    )


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    try:
        with location_lock(_choice_file().with_suffix(".lock"), exclusive=False, create=False):
            serve(client_from_arguments(arguments), sys.stdin, sys.stdout)
    except DataFolderStartupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

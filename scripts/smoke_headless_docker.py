"""Check the installed CLI, HTTP API and stdio MCP in a disposable headless container."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

from mcp import Client, StdioServerParameters

_COMMAND: Final = "beatneat"
_PORT: Final = 18765
_STATE: Final = Path("/var/lib/mp3-cleaner")
_LIBRARY: Final = Path("/library")
_FIXTURE: Final = b"MP3 Cleaner synthetic fixture\n"
_APP_PATHS: Final = {
    "HOME": str(_STATE),
    "XDG_DATA_HOME": str(_STATE / "data"),
    "XDG_CACHE_HOME": str(_STATE / "cache"),
    "XDG_STATE_HOME": str(_STATE / "state"),
    "XDG_CONFIG_HOME": str(_STATE / "config"),
    "BEATNEAT_CONTAINER_PROFILE": "headless",
}


def _check_environment() -> None:
    if sys.platform == "linux":
        if (
            os.getuid() == 10001
            and all(os.environ.get(key) == value for key, value in _APP_PATHS.items())
            and os.statvfs(_LIBRARY).f_flag & os.ST_RDONLY
        ):
            with (_LIBRARY / "smoke-fixture.txt").open("rb") as fixture:
                if fixture.read(len(_FIXTURE) + 1) == _FIXTURE:
                    return
    raise RuntimeError("Run this check only inside its disposable headless container.")


def _check_cli() -> None:
    run = subprocess.run(
        [_COMMAND, "automation", "capabilities", "--json"],
        check=True,
        capture_output=True,
        timeout=50,
    )
    platform = json.loads(run.stdout)["platform"]
    if platform["family"] != "docker" or platform["features"]["desktop"]["status"] != "unavailable":
        raise RuntimeError("The CLI did not report the headless Docker platform.")


def _http_status(path: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", _PORT, timeout=2)
    try:
        connection.request("GET", path)
        return connection.getresponse().status
    finally:
        connection.close()


def _check_http() -> None:
    with subprocess.Popen(
        [_COMMAND, "automation", "api", "--host", "127.0.0.1", "--port", str(_PORT)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"The container API exited with code {process.returncode}.")
                try:
                    alive = _http_status("/health") == 200
                except OSError:
                    alive = False
                if alive:
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("The container API did not become ready.")
            if _http_status("/v1/system/status") != 401:
                raise RuntimeError("The container API accepted an unauthenticated status request.")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise


async def _check_mcp() -> None:
    server = StdioServerParameters(
        command=_COMMAND,
        args=["automation", "mcp", "--transport", "stdio"],
        env=_APP_PATHS | {"PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"},
    )
    async with asyncio.timeout(45), Client(server, read_timeout_seconds=30) as client:
        result = await client.call_tool("system_capabilities")
        if result.is_error or not result.content:
            raise RuntimeError("The stdio MCP server did not return its capabilities.")


def main() -> None:
    _check_environment()
    _check_cli()
    _check_http()
    asyncio.run(_check_mcp())
    print("Headless Docker CLI, loopback API and stdio MCP passed.")


if __name__ == "__main__":
    main()

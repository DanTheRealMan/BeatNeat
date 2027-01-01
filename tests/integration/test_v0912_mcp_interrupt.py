"""Run the stdio server with its input pipe held open and interrupt only that child."""

import os
import subprocess
import sys
from pathlib import Path

_CHILD = """
import asyncio
import signal
import sys
from pathlib import Path

base = Path.cwd()
if sys.platform == "win32":
    import platformdirs.windows as windows
    windows.get_win_folder = lambda *args: str(base)

from beatneat import cli
from beatneat.automation import mcp_server
from beatneat.platform_paths import AppPaths

AppPaths.from_platform = classmethod(lambda cls: cls.from_base(base))
original = mcp_server.create_mcp_server

def interrupt():
    print("sending interrupt", file=sys.stderr, flush=True)
    signal.raise_signal(signal.SIGINT)

def create(service, on_ready):
    def ready():
        on_ready()
        asyncio.get_running_loop().call_later(0.2, interrupt)
    return original(service, on_ready=ready)

mcp_server.create_mcp_server = create
sys.exit(cli.main(["automation", "mcp", "--transport", "stdio", "--port", "0"]))
"""


def test_interrupt_ends_a_server_waiting_for_input(tmp_path: Path) -> None:
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "PATH") if key in os.environ}
    env.update(
        dict.fromkeys(
            (
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "XDG_DATA_HOME",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
                "XDG_STATE_HOME",
                "TEMP",
                "TMP",
            ),
            str(tmp_path),
        )
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-c", _CHILD],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        try:
            status = child.wait(timeout=40)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
        assert child.stderr is not None
        errors = child.stderr.read()
        assert b"sending interrupt" in errors, errors[-400:]
        assert status == 0, errors[-400:]

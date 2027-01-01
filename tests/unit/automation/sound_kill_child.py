"""A BeatNeat that ends in the middle of a write of the Sound workshop: a process of its own, which
kills itself at one step (``test_v0911_sound_goes_on``). Nothing of it runs after that.

``drive`` asks for an operation as a program, over the API or on the command line, for the test too.
"""

from __future__ import annotations

import io
import json
import socket
import sys
from contextlib import closing, redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from tests.unit.automation.conversion_kill_child import STEPS as CONVERSION_STEPS
from tests.unit.automation.conversion_kill_child import Steps, _always, end_at

from beatneat.application.recovery_ledger import forget_recovery_ledger
from beatneat.audio import whole_tags
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.automation.api import create_api_app
from beatneat.automation.service import AutomationService
from beatneat.cli import main as command_line
from beatneat.domain.sound_chain import SoundMark
from beatneat.domain.sound_plan import SongPlan
from beatneat.platform_paths import AppPaths

WAV_IS_JOINED = "the tags are in the WAV"


def _joined(path: Path, *_arguments: Any, **_options: Any) -> bool:
    return ".joined." in Path(path).name


STEPS: Steps = {
    **{
        name: step
        for name, step in CONVERSION_STEPS.items()
        if name != "the new file is made" and not name.startswith("Undo")
    },
    "the new sound is made": (FfmpegSoundEngine, "render", False, _always),
    # WAV and AIFF: the parts of both files stand in a file of its own until it takes the place of
    # the new sound, for each song and then for each one with the loudness of its album.
    WAV_IS_JOINED: (whole_tags.os, "replace", True, _joined),
}
_ROUTES = {
    "library.sound.check": "/v1/library/sound/check",
    "library.sound.preview": "/v1/library/sound/preview",
    "library.sound.execute": "/v1/library/sound/execute",
    "library.sound.undo": "/v1/library/sound/undo",
}


def adds_sound() -> None:
    """No step of this version adds sound to a song, so every changed song is said to have some."""

    SongPlan.mark = property(lambda _self: SoundMark.ADDS)  # type: ignore[assignment, method-assign]


def drive(root: Path, way: str, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """The operation's answer; of a run, the run as it ended. Each call is a program of its own:
    what the one before kept of the recovery folder ended with it."""

    forget_recovery_ledger()
    paths = AppPaths.from_base(root)
    if way == "command line":
        said = io.StringIO()
        asked = ["automation", "call", operation, "--input", json.dumps(arguments)]
        with patch.object(AppPaths, "from_platform", lambda: paths), redirect_stdout(said):
            assert command_line(asked) == 0, said.getvalue()
        forget_recovery_ledger()
        answer = json.loads(said.getvalue())
        with closing(AutomationService.open(paths)) as service:
            return _ended(service, answer)
    with closing(AutomationService.open(paths)) as service:
        if way == "program":
            return _ended(service, service.invoke(operation, arguments))
        app = create_api_app(service, api_token="synthetic")
        with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as http:
            if operation == "operations.runs.resume":
                run_id = arguments["run_id"]
                found = http.post(f"/v1/operations/runs/{run_id}/resume", json={})
            else:
                found = http.post(_ROUTES[operation], json=arguments)
            assert found.status_code == 200, found.text
            return _ended(service, found.json())


def _ended(service: AutomationService, answer: dict[str, Any]) -> dict[str, Any]:
    if not {"run_id", "operation"} <= set(answer):  # it did its work at once
        return answer
    run = service.get_operation_run(answer["run_id"], wait_seconds=60)
    assert run["status"] == "completed", run
    return run


def _only_here() -> None:
    """This program talks to nobody: not to a BeatNeat that runs, and to no other computer."""

    connect = socket.socket.connect

    def refuse(self: socket.socket, address: Any) -> None:
        if not isinstance(address, tuple) or address[0] != "127.0.0.1" or address[1] == 8765:
            raise ConnectionRefusedError("a test talks to nobody")
        connect(self, address)

    socket.socket.connect = refuse  # type: ignore[assignment, method-assign]


def main(root: str, way: str, step: str, nth: str, operation: str, asked: str, adds: str) -> None:
    _only_here()
    if adds:
        adds_sound()
    end_at(step, int(nth), STEPS)
    answer = drive(Path(root), way, operation, json.loads(asked))
    raise SystemExit(f"{step}: the operation ended without it: {str(answer)[:1500]}")


if __name__ == "__main__":
    main(*sys.argv[1:])

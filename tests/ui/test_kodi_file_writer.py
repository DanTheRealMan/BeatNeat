"""The two local Kodi file tools use the verified writer for the complete flow."""

from typing import Any

import pytest

from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.ui.tool_server_service import ToolServerService


def test_kodi_scan_uses_the_same_writer_for_its_preview_and_confirmed_job() -> None:
    from beatneat.automation.desktop_server import LONG_PREVIEW_TIMEOUT_SECONDS

    calls = []

    class Writer:
        def call(
            self, operation: str, arguments: dict[str, Any], *, timeout: float
        ) -> dict[str, Any]:
            assert timeout == LONG_PREVIEW_TIMEOUT_SECONDS
            calls.append((operation, arguments))
            return {"confirmation_id": "preview"}

        def submit(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            return {"run_id": "scan"}

    tools = ToolServerService(object(), Writer())  # type: ignore[arg-type]
    scan = "media_servers.kodi.album_covers.scan"
    request = {"device": "Listening room", "operation_ids": ["receipt"]}
    confirmation = tools.invoke(scan + ".preview", request)
    assert tools.submit_operation_run(scan, confirmation) == {"run_id": "scan"}
    with pytest.raises(DesktopServerUnavailable):
        tools.invoke(scan, confirmation)
    assert calls == [(scan + ".preview", request), (scan, confirmation)]


def test_kodi_files_and_undo_use_the_same_writer() -> None:
    calls = []
    runs = []

    class Writer:
        def call(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            return {"via": "writer"}

        def run_operation(
            self, operation: str, arguments: dict[str, Any], *, progress: Any
        ) -> dict[str, Any]:
            # 0.9.9: a repair, its check and its Undo can take longer than one request may, so
            # they are followed as runs.
            runs.append(operation)
            return self.call(operation, arguments)

    tools = ToolServerService(object(), Writer())  # type: ignore[arg-type]
    covers = "media_servers.kodi.album_covers."
    playlists = "media_servers.kodi.playlists.repair."
    request = {"device": "Listening room"}
    confirm = {"confirmation_id": "exact"}
    undo = {"operation_id": "receipt"}
    steps = [
        (covers + "check", request),
        (covers + "preview", {**request, "path": "Track.mp3", "replace_existing": True}),
        (covers + "execute", confirm),
        (covers + "undo", undo),
        (playlists + "preview", request),
        (playlists + "execute", {**request, **confirm}),
        ("library.playlists.catch_up.undo", undo),
    ]
    for operation, arguments in steps:
        assert tools.invoke(operation, arguments) == {"via": "writer"}
    with pytest.raises(DesktopServerUnavailable):
        tools.invoke(covers + "unknown", {})
    assert calls == steps
    assert runs == [playlists + "preview", playlists + "execute", "library.playlists.catch_up.undo"]

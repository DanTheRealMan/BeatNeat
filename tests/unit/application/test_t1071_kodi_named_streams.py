"""Windows files can include user data besides their default byte stream."""

from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.application.test_sidecar_settlements import CURRENT, conflict, settlements
from tests.unit.automation.test_kodi_album_cover_files import _execute, _preview, _undo
from tests.unit.automation.test_review_album_cover_recovery import OLD

NOTE = b"Handwritten cover attribution"


def _note(path: Path) -> Path:
    return path.with_name(path.name + ":credit")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named file streams")
@pytest.mark.parametrize("action", ["replace", "settle"])
def test_a_cover_with_a_named_data_stream_is_refused_or_fully_restorable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    service, path, device, _ = saved_album(tmp_path)
    with closing(service):
        target = path.parent / "folder.jpg"
        if action == "replace":
            target.write_bytes(OLD)
            previous = OLD
        else:
            op, _ = conflict(service, path, device, monkeypatch)
            runner = settlements(service)
            previous = CURRENT
        try:
            _note(target).write_bytes(NOTE)
        except OSError:
            pytest.skip("The temporary volume does not support named file streams")
        assert target.read_bytes() == previous and _note(target).read_bytes() == NOTE
        try:
            if action == "replace":
                token = _preview(service, path, device, True)["confirmation_id"]
                _execute(service, token)
            else:
                token = runner.preview(op).event.operation_id
                runner.execute(token, "restore")
        except ValueError:
            # Refusing before displacement is safe on a volume where the
            # transaction cannot back up and verify the entire file.
            pass
        else:
            if action == "replace":
                _undo(service, token)
            else:
                runner.undo(token)
        assert target.read_bytes() == previous
        assert _note(target).read_bytes() == NOTE

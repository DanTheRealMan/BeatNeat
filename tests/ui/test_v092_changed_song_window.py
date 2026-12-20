"""A changed batch names the right recording in the real Review window."""

from contextlib import closing
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved, _idle, _window
from tests.unit.automation.test_v092_review_recording import _OTHER, _PRINT, _touch

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintResult,
)
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.ui import review_apply_controller


@pytest.mark.parametrize("different", [0, 1, 2, None])
def test_confirmation_shows_which_recording_differs(qtbot, tmp_path, monkeypatch, different):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-recording-window")
    with closing(AutomationService.open(seed.app_paths)) as service:
        paths = tuple(
            _approved(service, seed, f"Track {n}.mp3", f"Title {n}", "Album") for n in range(3)
        )
        with service.session_factory.begin() as session:
            for row in session.query(InventoryRecordModel).all():
                row.fingerprint = _PRINT
                row.fingerprint_state = "ready"
                row.fingerprint_duration_seconds = 52.0

    def sound(_adapter, path, **kwargs):
        changed = different is not None and Path(path).name == paths[different].name
        return FingerprintResult(_OTHER if changed else _PRINT, 52.0)

    ready = FingerprintAvailability(available=True, executable="fpcalc", reason="")
    monkeypatch.setattr(ChromaprintAdapter, "availability", lambda _adapter: ready)
    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", sound)
    window = _window(qtbot, seed, path_update_mode="keep_current")
    confirmations = []

    def confirm(*args, **kwargs):
        confirmations.append(args)
        for path in paths:
            _touch(path)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    original = [path.read_bytes() for path in paths]
    window.review_apply_controller.start_bulk_apply(paths, scope="selected")
    _idle(qtbot, window)
    assert len(confirmations) == 1
    message = window.findChild(QLabel, "reviewActionStatus").text()
    assert f"{paths[0].name} and 2 more" in message
    if different is None:
        assert "different recording" not in message
    else:
        assert f"{paths[different].name}: This file holds a different recording" in message
        assert message.count("different recording") == 1
    assert [path.read_bytes() for path in paths] == original

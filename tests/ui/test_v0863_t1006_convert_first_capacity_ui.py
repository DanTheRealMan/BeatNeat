"""T1006 finding 2, the desktop's side: its Review Apply that converts MPEG Layer II first checks
the recovery folder for the Apply's projected peak (the tag backup at the converted size, the
original, the copy a put-back conversion parks), so one that would pass the byte ceiling is
blocked before anything is converted; and its re-check and reservation use the same room.
Synthetic audio made by ffmpeg."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
from tests.ui.test_v0863_layer2_convert_first_ui import (
    CONVERT_FIRST,
    _as_layer_two,
    _idle,
    _layer,
    _layer_ii_audio,
    needs_lame,
)

import beatneat.application.recovery_capacity as capacity
from beatneat.application.recovery_capacity import recovery_root_key
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    capacity.clear_recovery_usage_cache()
    yield
    capacity.clear_recovery_usage_cache()


def _kept(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


@needs_lame
@pytest.mark.parametrize("ceiling_times", [2, 50])
def test_the_desktop_apply_reserves_the_converted_peak(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ceiling_times: int
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ui-layer-ii-capacity")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory), **CONVERT_FIRST})
        original = _as_layer_two(service, seeded.source_path, _layer_ii_audio(tmp_path / "audio"))
    ceiling = ceiling_times * len(original)
    confirmations: list[str] = []
    _accept_confirmations(monkeypatch, confirmations)
    window = MainWindow(
        create_session_factory(create_database(seeded.app_paths.database_path)),
        user_settings=UserSettings(
            backup_directory=str(seeded.backup_directory),
            backup_strategy="full_file",
            recovery_limit_mode="disk_space",
            recovery_max_bytes=ceiling,
            recovery_min_free_percent=0,
            **CONVERT_FIRST,
        ),
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    apply_button.click()
    _idle(qtbot, window)
    (target,) = list(seeded.media_directory.rglob("*.mp3"))
    status = window.review_page.review_action_status
    if ceiling_times == 2:
        # Before 0.8.63 this converted and kept the original and the larger converted backup,
        # past the ceiling. Now the peak is checked first: blocked, nothing converted.
        assert status.text() == "Apply blocked by recovery capacity limit"
        assert target.read_bytes() == original and _layer(target) == 2
        assert _kept(seeded.backup_directory) == 0
        return
    # Room enough: converted and written, and what the folder keeps stays counted (the
    # original and the converted file's backup); the room for a put-back copy went back.
    assert _layer(target) == 3
    with capacity._USAGE_CACHE_LOCK:
        cached = capacity._USAGE_CACHE[recovery_root_key(seeded.backup_directory)]
        reserved = sum(size for _order, _files, size in cached.reservations)
    assert reserved == len(original) + target.stat().st_size
    assert _kept(seeded.backup_directory) <= ceiling

"""0.9.10: a selection whose songs have more lines in playlists than one change can hold is
applied in parts, from the same button, with one confirmation and one Undo."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.ui.test_uat_workflow import _accept_confirmations
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat.application import apply_parts
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow


@pytest.mark.parametrize("ending", ["written", "playlist changed", "declined"])
def test_the_window_goes_on_in_parts(
    qtbot: object, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ending: str
) -> None:
    seeded, service = _seeded(
        tmp_path,
        "parts-ui",
        path_update_mode="standardized",
        naming_template="Albums/{title}.mp3",
    )
    with closing(service):
        paths = [seeded.source_path]
        # A part holds fewer songs the longer their paths are. With these names, 60 songs need
        # several parts in a short temporary folder (Linux), too.
        long = "of a long walk along the quiet river to the old mill and home"
        for number in range(59):
            paths.append(
                _second_track(service, seeded, f"s{number} {long}.mp3", f"Tune {number} {long}")[0]
            )
    playlist = seeded.source_path.parent / "All.m3u8"
    playlist.write_text("\n".join(path.name for path in paths), encoding="utf-8")
    before = playlist.read_bytes()
    questions: list[str] = []
    _accept_confirmations(monkeypatch, questions)
    if ending == "declined":
        monkeypatch.setattr(
            "beatneat.ui.review_apply_controller.confirm_write", lambda *_a, **_k: False
        )
    if ending == "playlist changed":
        passed = apply_parts.WrittenParts.passed

        def another_program(self: apply_parts.WrittenParts, page: dict[str, object]) -> None:
            passed(self, page)
            playlist.write_text("#EXTM3U\n" + playlist.read_text(encoding="utf-8"))

        monkeypatch.setattr(apply_parts.WrittenParts, "passed", another_program)
    sessions = create_session_factory(create_database(seeded.app_paths.database_path))
    with sessions() as session:
        settings = UserSettingsRepository(session).load()
    window = MainWindow(sessions, user_settings=settings)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    window.review_apply_controller.start_bulk_apply(tuple(paths), scope="selected")
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=120_000,
    )
    status = window.review_page.review_action_status.text()
    if ending == "declined":
        assert playlist.read_bytes() == before and all(path.is_file() for path in paths)
        return
    assert len(questions) == 1 and "Write tags for 60 of 60 songs. 60 name" in questions[0]
    assert status.startswith("60 of 60 written") and not any(path.exists() for path in paths)
    if ending == "playlist changed":
        assert "1 playlist stays as it is now" in status and "All.m3u8" in status
        assert "Playlists to catch up" in status
    else:
        assert status == "60 of 60 written"
        places = playlist.read_text(encoding="utf-8").splitlines()
        assert all((playlist.parent / place).is_file() for place in places)
    window.close()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        entries = service.invoke("history.activity", {"limit": 20})["entries"]
        (entry,) = [each for each in entries if each["undo_operation"] == "review.bulk_undo"]
        service.undo_bulk_review_apply(entry["undo_operation_id"])
    assert all(path.is_file() for path in paths)
    if ending == "written":
        assert playlist.read_bytes() == before

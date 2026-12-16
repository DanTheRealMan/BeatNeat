"""0.7.90 (part A): the duplicate re-audit leaves churn swaps alone and flags restored copies.

Example: of 1,013 swaps a ``library.duplicates.reaudit.preview`` proposed, 180 were
decided by the tie-breaks alone (every quality factor tied) and 189 differed only by a truncated
final frame, which the tool repairs on its next write of the file. Both kinds are left as they
are by default (``duplicate_reaudit_skip_tie_break_swaps``,
``duplicate_reaudit_skip_truncated_frame_only``); the execute reports every restored copy that
came back with its old raw tags as needing research. Real MPEG frames, temporary folders only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _network, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    _Fpcalc,
    _profile,
    _remove,
    _store,
)

from beatneat.application.audio_quality import clear_memo
from beatneat.application.duplicate_copies import DuplicateCopiesAuditor
from beatneat.automation.duplicate_reaudit import (
    NEEDS_RESEARCH_NOTE,
    SKIPPED,
    VERDICT_MESSAGES,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
            "duplicate_copies_quality_model": "basic",
            "duplicate_copies_analysis_on_preview": "off",
            # 0.8.36 part DQ: the 0.8.35 execute (a confirmed page) and proof (the recording
            # id alone); tests/unit/automation/test_v0836dq_reaudit.py covers the reviewed list.
            "duplicate_reaudit_execute": "confirmed_page",
            "duplicate_copies_recording_proof": "recording_id",
        }
    )
    service.add_root(music)
    _network(monkeypatch)
    monkeypatch.setattr("beatneat.automation.service.ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr("beatneat.automation.duplicate_reaudit.ChromaprintAdapter", _Fpcalc)
    try:
        yield service, music
    finally:
        service.close()
        clear_memo()


def _removed(service: AutomationService, music: Path) -> tuple[Path, Path, Path]:
    """Roam in Main Library (kept) and in an iPod backup (removed to managed recovery)."""

    filed = _mp3(music / "Main Library" / "B-52s" / "Roam.mp3", title="Roam", kbps=192)
    backup = _mp3(
        music / "Device Copies" / "F01" / "Roam.mp3", title="Roam", kbps=192, marker=b"BBBB"
    )
    _scan(service, music)
    service.fingerprint([filed, backup])
    result = _remove(service, [filed, backup])
    (outcome,) = result["groups"]
    (removed,) = outcome["removed"]
    assert removed["path"] == str(backup) and not backup.exists()
    recovery = Path(str(removed["recovery_path"]))
    _store(service, filed, _profile())
    _store(service, recovery, _profile())
    return filed, backup, recovery


def test_the_defaults_skip_both_kinds_of_churn() -> None:
    settings = UserSettings()
    assert settings.duplicate_reaudit_skip_tie_break_swaps is True
    assert settings.duplicate_reaudit_skip_truncated_frame_only is True
    assert {"tie_break_only", "truncated_frame_only"} == SKIPPED
    assert all(verdict in VERDICT_MESSAGES for verdict in SKIPPED)


def test_a_swap_only_a_tie_break_decides_is_left_as_it_is(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed, backup, _recovery = _removed(service, music)
    # Every quality factor ties; only the location priority, now reversed, would swap them.
    service.update_settings(
        {
            "duplicate_copies_quality_model": "detailed",
            "duplicate_copies_location_priority": [
                str(music / "Device Copies"),
                "*",
                str(music / "Main Library"),
            ],
        }
    )

    preview = service.preview_duplicates_reaudit()
    assert preview["by_verdict"] == {"tie_break_only": 1}
    assert preview["confirmation_id"] is None and preview["items"] == []
    assert preview["skipped"] == {"tie_break_only": 1, "truncated_frame_only": 0}
    assert preview["not_listed"] == {"tie_break_only": 1}
    assert preview["skip_settings"]["duplicate_reaudit_skip_tie_break_swaps"] is True

    # Off: the 0.7.88 swap, and the execute flags the restored copy for research.
    service.update_settings({"duplicate_reaudit_skip_tie_break_swaps": False})
    swapped = service.preview_duplicates_reaudit()
    assert swapped["by_verdict"] == {"swap": 1} and swapped["confirmation_id"]
    result = service.execute_duplicates_reaudit(
        confirmation_id=str(swapped["confirmation_id"]), synchronize_plex=False
    )
    assert result["files_restored"] == 1 and backup.is_file() and not filed.exists()
    research = result["needs_research"]
    assert research["count"] == 1 and research["paths"] == [str(backup)]
    assert research["note"] == NEEDS_RESEARCH_NOTE
    assert research["next_step"] == {"operation": "library.deep_research", "paths": [str(backup)]}
    (outcome,) = result["items"]
    assert outcome["restored"][0]["needs_research"] is True


def test_the_skip_settings_are_bound_into_the_confirmation_only_when_changed(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed, _backup, recovery = _removed(service, music)
    _store(service, filed, _profile(errors=40))  # a real quality difference: a swap
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    default = service.preview_duplicates_reaudit()
    assert default["by_verdict"] == {"swap": 1}
    service.update_settings({"duplicate_reaudit_skip_truncated_frame_only": False})
    changed = service.preview_duplicates_reaudit()
    assert changed["by_verdict"] == {"swap": 1}
    assert changed["confirmation_id"] != default["confirmation_id"]
    service.update_settings({"duplicate_reaudit_skip_truncated_frame_only": True})
    assert service.preview_duplicates_reaudit()["confirmation_id"] == default["confirmation_id"]
    assert recovery.is_file()


def test_a_swap_only_a_truncated_final_frame_decides_is_left_as_it_is(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    filed, _backup, _recovery = _removed(service, music)
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    original = DuplicateCopiesAuditor.integrity_of

    def integrity_of(self: DuplicateCopiesAuditor, row: Any) -> str:
        # The copy kept then has a truncated final frame (verdict repairable).
        if Path(row.path) == filed:
            return "repairable"
        return original(self, row)

    monkeypatch.setattr(DuplicateCopiesAuditor, "integrity_of", integrity_of)

    preview = service.preview_duplicates_reaudit()
    assert preview["by_verdict"] == {"truncated_frame_only": 1}
    assert preview["confirmation_id"] is None
    assert preview["skipped"]["truncated_frame_only"] == 1

    service.update_settings({"duplicate_reaudit_skip_truncated_frame_only": False})
    swapped = service.preview_duplicates_reaudit()
    assert swapped["by_verdict"] == {"swap": 1}
    (item,) = swapped["items"]
    assert item["remove"] == [str(filed)]

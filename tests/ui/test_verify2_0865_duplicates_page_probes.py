"""Second verification probe for the 0.8.65 Duplicates page
(codex/v08x-0865-duplicates-redesign at da729c67a). Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_review_0865_duplicates_probes import _open_duplicates, _ranked_pair, _steps
from tests.ui.test_v0864_duplicates_panes import SavedComparison

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


class _PlanLikeTheService(SavedComparison):
    """The released fake copies the compared group into its plan, ranking included. The real
    ``library.duplicates.remove.preview`` writes its groups without a ranking (see
    ``tests/unit/automation/test_verify2_0865_duplicates_probes.py``); this fake does the same."""

    def _preview(self, paths: Any, keep: Any) -> dict[str, Any]:
        planned = super()._preview(paths, keep)
        planned.pop("ranking", None)
        return planned


def test_the_steps_stay_on_the_page_after_the_plan_arrives(qtbot: Any, tmp_path: Path) -> None:
    """With a plan shaped as the real service writes it, the right column loses "Ranking steps,
    in your order" and its highlighted step a quarter of a second after the group is selected,
    and the kept copy loses what decoding found. A fix must guarantee: the ladder the owner
    asked for stays on the page once the plan is read, and so does the Sound line of the kept copy
    (0.9.13: the lines stand in one table, and its tooltip has the whole measurement)."""

    group = _ranked_pair("bitrate", "Bit rate", ("320 kbps", "192 kbps"))
    group["members"][1]["bitrate_kbps"] = 192
    for member, cutoff in zip(group["members"], (19_500, 16_000), strict=True):
        measured = {"cutoff_hz": cutoff, "decode_errors": 0, "loudness_lufs": -9.3}
        member["quality"] = {"profile": {"decoded": measured}}
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    service = _open_duplicates(window, qtbot, [group])  # waits for the plan
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    comparison.why.set_steps_open(True)
    assert "Decides" in _steps(comparison), "the released fake's plan keeps the steps"

    real_shape = _PlanLikeTheService([group])
    controller._hooks = dataclasses.replace(controller._hooks, service_factory=lambda: real_shape)
    controller._plans.clear()
    controller._read_selected_details()  # the plan is read again, now shaped as the service's
    qtbot.waitUntil(
        lambda: (
            any(name == "preview" for name, _options in real_shape.calls) and not controller.busy()
        ),
        timeout=15_000,
    )
    for _ in range(5):
        qtbot.wait(20)
    assert service is not real_shape
    assert comparison.why.steps_box.isVisible() and "Decides" in _steps(comparison)
    grid = comparison.grid
    sound = grid.columns[0][grid.labels.index("Sound")]  # the kept copy is on the left
    assert comparison.cards[0].copy.keep and sound.isVisible()
    assert sound.text() == "up to 19.5 kHz"
    assert "No decoder errors" in grid.common.text() and grid.common.isVisible()
    assert all(part in sound.toolTip() for part in ("19.5 kHz", "No decoder errors", "9.3 LUFS"))
    window.close()


@pytest.mark.parametrize("change", ["compare", "size", "mtime"])
def test_a_byte_check_is_forgotten_when_its_evidence_changes(
    qtbot: Any, tmp_path: Path, change: str
) -> None:
    group = _ranked_pair("bitrate", "Bit rate", ("320 kbps", "192 kbps"))
    paths = [tmp_path / name for name in ("copy a.mp3", "copy b.mp3")]
    for member, path in zip(group["members"], paths, strict=True):
        path.write_bytes(b"synthetic identical bytes")
        member["path"] = path.as_posix()
        member["size_bytes"] = path.stat().st_size
        member["modified_time_ns"] = path.stat().st_mtime_ns
    group["kept_path"] = paths[0].as_posix()
    group["remove_paths"] = [paths[1].as_posix()]
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    _open_duplicates(window, qtbot, [group])
    workspace = window.duplicates_workspace
    comparison = workspace.comparison
    comparison.byte_check_button.click()
    qtbot.waitUntil(lambda: "byte-identical" in comparison.byte_result_label.text(), timeout=5_000)
    qtbot.waitUntil(lambda: window.duplicates_controller._slots["bytes"].thread is None)

    if change == "compare":
        workspace.compare_again_button.click()
    elif change == "size":
        before = paths[1].stat()
        paths[1].write_bytes(b"synthetic different and longer bytes")
        os.utime(paths[1], ns=(before.st_atime_ns, before.st_mtime_ns))
    else:
        before = paths[1].stat()
        os.utime(paths[1], ns=(before.st_atime_ns, before.st_mtime_ns - 10_000_000_000))

    qtbot.waitUntil(
        lambda: "byte-identical" not in comparison.byte_result_label.text(), timeout=6_000
    )
    assert workspace.selected_group_id() == group["group_id"]
    window.close()

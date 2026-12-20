"""Second verification probe for the 0.8.65 Duplicates page
(codex/v08x-0865-duplicates-redesign at da729c67a). Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.test_review_0865_duplicates_probes import _open_duplicates, _ranked_pair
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


def test_the_ladder_stays_on_the_page_after_the_plan_arrives(qtbot: Any, tmp_path: Path) -> None:
    """With a plan shaped as the real service writes it, the right column loses "Ranking steps,
    in your order" and its highlighted step a quarter of a second after the group is selected,
    and the kept card loses its "Decoded audio" line. A fix must guarantee: the ladder the owner
    asked for stays on the page once the plan is read."""

    group = _ranked_pair("bitrate", "Bit rate", ("320 kbps", "192 kbps"))
    group["members"][1]["bitrate_kbps"] = 192
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    service = _open_duplicates(window, qtbot, [group])  # waits for the plan
    controller = window.duplicates_controller
    comparison = window.duplicates_workspace.comparison
    shown = [label.text() for label in comparison.ranking.findChildren(QLabel) if label.isVisible()]
    assert "Decides" in shown, "the released fake's plan keeps the ladder"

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
    shown = [label.text() for label in comparison.ranking.findChildren(QLabel) if label.isVisible()]
    assert comparison.ranking.isVisible() and "Decides" in shown, (
        f"ladder visible: {comparison.ranking.isVisible()}, its words: {shown}"
    )
    assert "Decoded audio" in comparison.cards[0].values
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

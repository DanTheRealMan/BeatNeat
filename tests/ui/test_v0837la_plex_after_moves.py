"""0.8.37 (part LA): a desktop write's automatic Plex sync uses the new-item
watermark and scans the folders moved files left.

A desktop Apply or rename looked each renamed file up in Plex by its path and could wait
the scan's whole five-minute bound; Full Auto reads Plex's highest track rating key before its
writes and passes it as ``new_items_after``. The desktop now reads it as the write starts.

The automatic sync scanned only a moved file's new folder, so Plex kept the old item (and
its playlist entry) until another scan of the former folder; that folder is now scanned after the
sync. The UAT seed, a temporary database and recorded service calls; no request leaves the
process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v08xo_plex_after_writes import _accept, _apply_review, _seed, _window

from beatneat.automation.service import AutomationService
from beatneat.ui import plex_sync_controller as plex_sync
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 60_000


class _Recorded:
    def __init__(self) -> None:
        self.previews: list[dict[str, Any]] = []
        self.executes: list[dict[str, Any]] = []
        self.former: list[tuple[list[Path], list[Path]]] = []


def _record(monkeypatch: pytest.MonkeyPatch) -> _Recorded:
    recorded = _Recorded()

    def preview(self: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        recorded.previews.append({"paths": list(paths), **kwargs})
        return {"preview": {"sources": [str(p) for p in paths]}, "confirmation_id": "confirmed"}

    def execute(self: AutomationService, paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        recorded.executes.append({"paths": list(paths), **kwargs})
        return {"targeted_scan_count": 1, "metadata_update_count": len(paths)}

    def former(
        self: AutomationService, paths: list[Path], *, covered: Any = (), origin: str = ""
    ) -> dict[str, Any]:
        recorded.former.append((list(paths), list(covered)))
        return {"kind": "moved", "status": "requested", "path_count": 1, "scan_count": 1}

    monkeypatch.setattr(AutomationService, "preview_plex_sync", preview)
    monkeypatch.setattr(AutomationService, "execute_plex_sync", execute)
    monkeypatch.setattr(AutomationService, "rescan_former_plex_folders", former)
    return recorded


def _watermark(monkeypatch: pytest.MonkeyPatch, key: str | None) -> list[object]:
    reads: list[object] = []

    def reader(settings: object) -> Any:
        reads.append(settings)
        return lambda: key

    monkeypatch.setattr(plex_sync, "track_watermark_reader", reader)
    return reads


def test_a_review_apply_that_moves_the_file_passes_the_watermark_and_scans_its_old_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-moves", path_update_mode="standardized")
    recorded = _record(monkeypatch)
    reads = _watermark(monkeypatch, "4242")
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)

    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(
            lambda: bool(recorded.executes) and window._plex_sync_thread is None,
            timeout=_WAIT_MS,
        )

    target = (
        seeded.media_directory
        / "MP3 Cleaner UAT"
        / "Synthetic Verified Album"
        / "01-01 - Synthetic Verified Title.mp3"
    )
    assert target.is_file()
    assert len(reads) == 1  # read once, as the write started
    (preview,) = recorded.previews
    (execute,) = recorded.executes
    assert preview["new_items_after"] == "4242" and execute["new_items_after"] == "4242"
    for call in (preview, execute):
        assert call["scan_roots"] == [target.parent]
        assert call["pending_discovery"] == (target,)
        assert call["automatic_followup"] is True
    assert recorded.former == [([seeded.source_path], [target.parent])]
    assert "1 former folder scan(s)" in window.status_label.text()
    window.close()


def test_without_a_watermark_the_sync_looks_files_up_by_path_as_before(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-no-mark", path_update_mode="standardized")
    recorded = _record(monkeypatch)
    _watermark(monkeypatch, None)  # Plex did not answer
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)

    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(
            lambda: bool(recorded.executes) and window._plex_sync_thread is None,
            timeout=_WAIT_MS,
        )

    assert recorded.previews[0]["new_items_after"] is None
    assert recorded.executes[0]["new_items_after"] is None
    window.close()


def test_a_rename_in_its_own_folder_scans_no_former_folder(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(
        tmp_path,
        "plex-in-place",
        path_update_mode="standardized",
        naming_template="{title} - {artist}.mp3",
    )
    recorded = _record(monkeypatch)
    _watermark(monkeypatch, "77")
    _accept(monkeypatch)
    window = _window(qtbot, seeded, session_factory)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)

    window.filename_rename_controller.rename_selected_files()
    qtbot.waitUntil(
        lambda: bool(recorded.executes) and window._plex_sync_thread is None, timeout=_WAIT_MS
    )

    assert recorded.executes[0]["new_items_after"] == "77"
    assert recorded.former == []
    window.close()


def test_the_watermark_waits_for_its_read_and_keeps_its_first_answer() -> None:
    import threading

    gate = threading.Event()
    answers = iter(["10", "99"])

    def reader() -> str | None:
        gate.wait(5)
        return next(answers)

    mark = plex_sync.TrackWatermark(reader)
    assert mark.value(timeout=0.01) is None  # not answered yet
    gate.set()
    assert mark.value() == "10"
    assert mark.value() == "10"
    assert plex_sync.TrackWatermark(lambda: "not-a-key").value() is None
    assert plex_sync.TrackWatermark(None, value="5").value() == "5"


def test_a_watermark_is_read_only_for_a_complete_automatic_setup(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, session_factory = _seed(tmp_path, "plex-manual", plex_sync_mode="manual")
    reads = _watermark(monkeypatch, "1")
    window = _window(qtbot, seeded, session_factory)
    window.plex_sync_controller.note_write_starting()
    assert reads == []
    window.close()

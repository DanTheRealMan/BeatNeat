"""The desktop's Apply with Navidrome on: tags first, one scan, then the move, and its Undo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QWidget
from tests.ui.test_v08xo_plex_after_writes import _accept, _apply_review, _seed, _window
from tests.unit.automation.test_move_after_tags import _Navidrome

from beatneat.application.media_server_settings import (
    NavidromeConnection,
    NavidromePathMapping,
)
from beatneat.application.navidrome_scans import NavidromeScanWorker
from beatneat.automation import navidrome_operations
from beatneat.automation.move_after_tags import MOVE_ANYWAY
from beatneat.ui.write_confirmation import (
    StructuredWriteDialog,
    WriteConfirmationSpec,
    confirm_write,
)

_WAIT_MS = 60_000


def _with_navidrome(monkeypatch: pytest.MonkeyPatch, music: Path) -> _Navidrome:
    server, owner = _Navidrome(music), object()

    def worker(factory: Any, connection: Any, _connect: Any, **_options: Any) -> Any:
        return NavidromeScanWorker(
            factory,
            connection,
            lambda _connection: server,  # type: ignore[arg-type,return-value]
            owner=lambda: owner,  # type: ignore[arg-type,return-value]
            clock=lambda: int(server.now),
            monotonic=lambda: server.now,
            pause=server.pause,
        )

    monkeypatch.setattr(navidrome_operations, "NavidromeScanWorker", worker)
    return server


def _open(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> tuple[Any, Any, _Navidrome]:
    seeded, session_factory = _seed(
        tmp_path,
        name,
        path_update_mode="standardized",
        plex_enabled=False,
        media_server_navidrome=NavidromeConnection(
            enabled=True,
            username="listener",
            url="https://one.example.test",
            mappings=(
                NavidromePathMapping(
                    local_root=str(tmp_path / f"mp3-cleaner-uat-{name}" / "media"), library_id=3
                ),
            ),
        ),
    )
    server = _with_navidrome(monkeypatch, seeded.media_directory)
    server.play(5)
    _accept(monkeypatch)
    return seeded, _window(qtbot, seeded, session_factory), server


def test_the_window_moves_a_file_after_navidrome_read_its_tags(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, server = _open(qtbot, monkeypatch, tmp_path, "navidrome-window")
    before = seeded.source_path.read_bytes()
    moves = window.review_apply_controller.navidrome_moves
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(lambda: not seeded.source_path.exists(), timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: moves.job.thread is None, timeout=_WAIT_MS)
    place = (
        seeded.media_directory
        / "MP3 Cleaner UAT"
        / "Synthetic Verified Album"
        / "01-01 - Synthetic Verified Title.mp3"
    )
    assert place.is_file() and server.scans == 1
    assert "1 file moved after Navidrome read the new tags." in (
        window.review_page.review_action_status.text()
    )
    server.request_scan()
    assert server.plays(place) == 5

    with qtbot.capture_exceptions():
        window.review_apply_controller.undo_last_file_changes()
        qtbot.waitUntil(seeded.source_path.exists, timeout=_WAIT_MS)
        qtbot.waitUntil(
            lambda: window.review_apply_controller.mutation_job.thread is None, timeout=_WAIT_MS
        )
    assert seeded.source_path.read_bytes() == before and not place.exists()
    server.request_scan()
    assert server.plays(seeded.source_path) == 5
    window.close()


def test_the_window_leaves_a_file_when_navidrome_is_away(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seeded, window, server = _open(qtbot, monkeypatch, tmp_path, "navidrome-window-away")
    server.away = True
    moves = window.review_apply_controller.navidrome_moves
    status = window.review_page.review_action_status
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(
            lambda: "Use Review > More > Rename only… to try again." in status.text(),
            timeout=_WAIT_MS,
        )
        qtbot.waitUntil(lambda: moves.job.thread is None, timeout=_WAIT_MS)
    assert seeded.source_path.is_file()
    window.close()


@pytest.mark.parametrize("ticked", [False, True])
def test_the_confirmation_offers_to_move_anyway_and_starts_without_it(
    qtbot: Any, ticked: bool
) -> None:
    def answer() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, StructuredWriteDialog)
        box = dialog.findChild(QCheckBox, "writeOptionalChoice")
        assert box is not None and box.text() == MOVE_ANYWAY and not box.isChecked()
        assert dialog.panel.confirm_button.isEnabled()
        box.setChecked(ticked)
        dialog.accept()

    parent = QWidget()
    qtbot.addWidget(parent)
    spec = WriteConfirmationSpec(
        title="Write 1 change",
        summary="One file.",
        rows=(),
        steps=(),
        optional_choice=MOVE_ANYWAY,
    )
    chosen: list[bool] = []
    QTimer.singleShot(0, answer)
    assert confirm_write(parent, spec, on_choice=chosen.append)
    assert chosen == [ticked]


@pytest.mark.parametrize("choice", ["wait", "write", "cancel"])
def test_review_protects_the_move_before_changing_the_tags(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, choice: str
) -> None:
    from beatneat.ui import navidrome_tag_choice, review_apply_controller

    seeded, window, server = _open(qtbot, monkeypatch, tmp_path, f"read-move-{choice}")
    server.away = True
    path = seeded.source_path
    before = path.read_bytes()
    asks: list[tuple[list[str], int]] = []
    confirms: list[WriteConfirmationSpec] = []

    def choose(_parent: Any, paths: Any, total: int, **_kw: Any) -> str:
        asks.append((list(paths), total))
        return choice

    def confirm(_parent: Any, spec: WriteConfirmationSpec, **_kw: Any) -> bool:
        confirms.append(spec)
        return True

    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", choose)
    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    monkeypatch.setattr(
        navidrome_operations.NavidromeOperations,
        "unread_moves",
        lambda _self, paths: frozenset(paths),
    )
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args, **kw: None, raising=False)
    with qtbot.capture_exceptions():
        _apply_review(qtbot, window)
        qtbot.waitUntil(
            lambda: window.review_apply_controller.navidrome_moves.job.thread is None,
            timeout=_WAIT_MS,
        )
    assert asks == [([str(path)], 1)]
    assert (path.read_bytes() != before) == (choice == "write")
    assert len(confirms) == int(choice != "cancel")
    if confirms:
        problems = " ".join(confirms[0].problems)
        assert "1 of 1 song" in problems
        assert ("loses the plays" in problems) == (choice == "write")
    window.close()


@pytest.mark.parametrize("size", [2, 3])
def test_leaving_one_out_presents_only_the_other_approvals(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, size: int
) -> None:
    from contextlib import closing

    from tests.ui.test_v0863_bulk_apply_hardening_ui import _idle
    from tests.ui.test_v0863_bulk_apply_hardening_ui import _window as bulk_window
    from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

    from beatneat.ui import navidrome_tag_choice, review_apply_controller

    seeded, service = _seeded(tmp_path, "fewer-approvals")
    with closing(service):
        items = [seeded.source_path]
        for index in range(1, size):
            items.append(_second_track(service, seeded, f"{index}.mp3", f"Choice {index}")[0])
    before = {path: path.read_bytes() for path in items}
    window = bulk_window(
        qtbot,
        seeded,
        media_server_navidrome=NavidromeConnection(
            enabled=True,
            username="listener",
            url="https://one.example.test",
            mappings=(NavidromePathMapping(local_root=str(seeded.media_directory), library_id=3),),
        ),
        path_update_mode="keep_current",
        apply_changes_immediately=True,
    )
    monkeypatch.setattr(
        navidrome_operations.NavidromeOperations,
        "unread_moves",
        lambda _self, paths: frozenset(paths) & {items[0]},
    )
    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", lambda *_a, **_kw: "exclude")
    confirms: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec, **_kw: Any) -> bool:
        confirms.append(spec)
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", confirm)
    window.review_apply_controller.start_bulk_apply(tuple(items), scope="selected")
    qtbot.waitUntil(lambda: bool(confirms), timeout=15_000)
    _idle(qtbot, window)
    assert len(confirms) == 1
    assert items[0].read_bytes() == before[items[0]]
    assert all(path.read_bytes() != before[path] for path in items[1:])
    window.close()

"""One confirmation, only after checking the album. Individual tool writes stay separate."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from tests.unit.application.batch_runs import batch_library
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

from beatneat.application.activity_feed import read_activity_detail
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_activity_help_explains_the_available_choices_in_each_language() -> None:
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.help_cards import topic_card

    for language, word in (("en", "album"), ("de", "Album"), ("fr", "album"), ("es", "álbum")):
        with using_catalog(load_catalog(language)):
            assert word in " ".join(topic_card("activity", "", display=True).points)


def test_album_checks_every_file_before_asking(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, items = _library(tmp_path, "album-ui", 2)
    paths = [Path(item["path"]) for item in items]
    try:
        ids = [apply_one(service, item) for item in items]
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        questions: list[Any] = []
        warnings: list[str] = []
        monkeypatch.setattr(
            activity_wiring, "confirm_write", lambda _, spec: questions.append(spec) or False
        )
        monkeypatch.setattr(
            window, "_show_operation_warning", lambda _, text: warnings.append(text)
        )
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        workspace = window.activity_workspace
        key = "file:" + ids[-1]
        qtbot.waitUntil(lambda: workspace.row(key) is not None, timeout=15000)
        row = workspace.row(key)
        row.set_expanded(True)
        qtbot.waitUntil(lambda: row._detail is not None, timeout=15000)
        assert row.action_button is not None
        assert len(row.findChildren(QPushButton, "activityUndoItemButton")) == 2
        button = row.findChild(QPushButton, "activityUndoAlbumButton")
        assert button is not None and "Synthetic Verified Album" in button.accessibleName()
        album = row._detail.undo_albums[0].operation_id
        checked = service.preview_stopped_batch_undo(album)
        for wrong in (
            {"operation_id": row.entry.batch_undo_operation_id},
            {"files": checked["files"][:1]},
            {"ready_count": 0},
        ):
            controller = window.activity_controller
            controller._batch_request = (album, "Album", False, None)
            controller._confirm_batch_undo({**checked, **wrong})
            assert not questions
        paths[0].write_bytes(b"changed")
        written = paths[1].read_bytes()
        button.click()
        qtbot.waitUntil(lambda: bool(questions), timeout=15000)
        assert questions[0].button_label == "Put back 1 file"
        assert paths[0].name in " ".join(questions[0].problems)
        assert paths[1].read_bytes() == written
        paths[1].write_bytes(b"also changed")
        button.click()
        qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=15000)
        assert len(questions) == 1
        assert warnings and all(path.name in warnings[0] for path in paths)
        assert [p.read_bytes() for p in paths] == [b"changed", b"also changed"]
    finally:
        window.close()
        service.close()


@pytest.mark.parametrize("tool", ["mood", "tempo_key"])
def test_individual_tag_tool_undo_uses_only_the_named_song(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    with batch_library(tool, tmp_path) as library:
        before = [path.read_bytes() for path in library.paths]
        library.write()
        written = [path.read_bytes() for path in library.paths]
        (row,) = library.rows()
        detail = read_activity_detail(library.sessions, row)
        window = MainWindow(library.sessions)
        qtbot.addWidget(window)
        window.show()
        try:
            questions: list[Any] = []
            monkeypatch.setattr(
                activity_wiring,
                "confirm_write",
                lambda _, spec, **kw: questions.append(spec) or True,
            )
            item = detail.undo_items[0]
            window.activity_controller.undo_chunk(row, item)
            qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=15000)
            assert len(questions) == 1
            for index, path in enumerate(library.paths):
                expected = before[index] if str(path) == item.review_path else written[index]
                assert path.read_bytes() == expected
        finally:
            window.close()

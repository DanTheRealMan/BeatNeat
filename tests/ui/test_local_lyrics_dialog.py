"""One selected song, one explicit direction, one reviewed copy."""

from types import SimpleNamespace

import pytest
from tests.ui.test_t1090_library import library as library


@pytest.fixture
def local_panel(qtbot, tmp_path, monkeypatch):
    from beatneat.ui import local_lyrics_dialog as ui

    song = tmp_path / "River.mp3"
    path = song.with_suffix(".txt")
    state = SimpleNamespace(
        calls=[],
        confirmations=[],
        song=song,
        path=path,
        consent=False,
        blocker=None,
        exports=[],
        former_files=[],
        versions=[],
        existing=[],
        error="",
        lyrics="<b>Winter</b>\nÉté",
    )

    class Service:
        def invoke(self, operation, arguments):
            state.calls.append((operation, arguments))
            if operation.endswith(".exports"):
                return {"exports": state.exports, "former_files": state.former_files}
            if operation.endswith(".preview"):
                if state.error:
                    raise ValueError(state.error)
                if state.versions and not arguments.get("number"):
                    return dict(status="choose", versions=state.versions, write_count=0)
                details = dict(
                    direction=arguments["direction"],
                    lyrics=state.lyrics,
                    existing_lyrics=state.existing,
                    lyric_file=str(path),
                    path=str(song),
                )
                if state.existing:
                    return dict(
                        **details, status="refused", reason="Already filled.", write_count=0
                    )
                return dict(
                    **details,
                    status="ready",
                    confirmation_id="a" * 64,
                    write_count=1,
                    backup_bytes=328,
                )
            if operation.endswith(".execute"):
                undo = (
                    "review.undo"
                    if arguments["direction"] == "import"
                    else "library.lyrics.local.undo"
                )
                return dict(operation_id="b" * 32, undo_operation=undo, status="completed")
            assert operation in {"review.undo", "library.lyrics.local.undo"}
            return {"status": "completed"}

    def approve(parent, spec):
        state.confirmations.append(spec)
        return state.consent

    def show(enabled=True):
        view = ui.LocalLyricsDialog(
            (73, song), Service, enabled=enabled, write_blocker=lambda paths: state.blocker
        )
        qtbot.addWidget(view)
        view.show()
        qtbot.waitUntil(lambda: not view._runner.busy)
        return view

    state.show = show
    monkeypatch.setattr(ui, "confirm_write", approve)
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *_, **kw: (str(path), ""))
    return state


def test_an_export_left_behind_is_named_without_offering_undo(local_panel):
    from PySide6.QtWidgets import QLabel

    path = str(local_panel.song.parent / "Former place" / "First.txt")
    local_panel.former_files = [path]
    panel = local_panel.show(enabled=False)
    assert any(label.isVisible() and path in label.text() for label in panel.findChildren(QLabel))
    assert not panel.undo.isEnabled() and not panel.receipts.isVisible()


@pytest.mark.parametrize("direction", ["import", "export"])
def test_preview_is_plain_text_and_only_confirmation_writes(local_panel, qtbot, direction):
    state = local_panel
    panel = state.show()
    assert not panel.write.isEnabled()
    (panel.from_file if direction == "import" else panel.from_song).click()
    qtbot.waitUntil(panel.write.isEnabled)
    assert panel.file_words.isReadOnly() and panel.tag_words.isReadOnly()
    assert (
        panel.file_words if direction == "import" else panel.tag_words
    ).toPlainText() == state.lyrics
    assert panel.file_path.text() == state.path.name
    assert panel.file_path.toolTip() == str(state.path)
    assert state.calls[-1] == (
        "library.lyrics.local.preview",
        {
            "direction": direction,
            "inventory_id": 73,
            "path": str(state.song),
            **({"lyric_file": str(state.path)} if direction == "import" else {}),
        },
    )
    panel.write.click()
    assert state.calls[-1][0].endswith(".preview")
    spec = state.confirmations[-1]
    assert state.lyrics in spec.extra_details and str(state.path) in spec.scope
    assert "backup" in spec.summary.lower()
    assert spec.rows[0].track == state.song.name
    state.consent = True
    with qtbot.waitSignal(panel.changed, timeout=4000) as event:
        panel.write.click()
    assert event.args == [(state.song,)]
    assert state.calls[-1] == (
        "library.lyrics.local.execute",
        dict(direction=direction, confirmation_id="a" * 64),
    )
    assert not panel.write.isEnabled()
    assert panel.undo.isEnabled()
    with qtbot.waitSignal(panel.changed, timeout=4000):
        panel.undo.click()
    assert state.calls[-1] == (
        "review.undo" if direction == "import" else "library.lyrics.local.undo",
        {"operation_id": "b" * 32},
    )
    assert not panel.undo.isEnabled()
    undo_spec = state.confirmations[-1]
    assert undo_spec.rows[0].before == (
        state.path.name if direction == "export" else state.lyrics.splitlines()[0]
    )


def test_a_refusal_or_a_failed_refresh_forgets_the_old_confirmation(local_panel, qtbot):
    state = local_panel
    panel = state.show()
    panel.from_song.click()
    qtbot.waitUntil(panel.write.isEnabled)
    state.existing = ["first", "second"]
    panel.from_file.click()
    qtbot.waitUntil(lambda: not panel._runner.busy)
    assert not panel.write.isEnabled()
    assert "first" in panel.tag_words.toPlainText() and "second" in panel.tag_words.toPlainText()
    assert panel.file_words.toPlainText() == state.lyrics
    state.error = "Not UTF-8."
    panel.from_file.click()
    qtbot.waitUntil(lambda: panel.status.text() == state.error)
    assert not panel.write.isEnabled() and not panel.file_words.toPlainText()
    assert not panel.tag_words.toPlainText()


def test_language_choice_is_explicit_and_a_new_write_blocker_prevents_execution(local_panel, qtbot):
    state = local_panel
    state.versions = [
        dict(number=n, language=lang, description="", sample="Rain")
        for n, lang in enumerate(["eng", "fra"], 1)
    ]
    panel = state.show()
    panel.from_song.click()
    qtbot.waitUntil(panel.versions.isVisible)
    assert not panel.write.isEnabled() and panel.versions.currentIndex() == 0
    panel.versions.setCurrentIndex(2)
    qtbot.waitUntil(panel.write.isEnabled)
    assert state.calls[-1][1]["number"] == 2
    state.blocker = "A background task has started."
    state.consent = True
    panel.write.click()
    assert panel.status.text() == state.blocker
    assert all(not op.endswith(".execute") for op, _ in state.calls)
    assert not panel.write.isEnabled()


def test_undo_available_after_restart_without_reenabling_copy(local_panel, qtbot):
    state = local_panel
    state.exports = [dict(operation_id="c" * 32, lyric_file=str(state.path))]
    panel = state.show(enabled=False)
    assert (
        panel.undo.isEnabled()
        and not panel.from_song.isEnabled()
        and not panel.from_file.isEnabled()
    )
    panel.undo.click()
    assert state.calls[-1][0].endswith(".exports")
    assert str(state.path) in state.confirmations[-1].scope
    state.consent = True
    with qtbot.waitSignal(panel.changed, timeout=4000):
        panel.undo.click()
    assert state.calls[-1] == ("library.lyrics.local.undo", {"operation_id": "c" * 32})


def test_library_opens_local_lyrics_for_exact_selection_even_with_lookup_off(library, monkeypatch):
    from unittest.mock import Mock

    from PySide6.QtWidgets import QPushButton

    from beatneat.ui import local_lyrics_dialog as ui

    window = library
    page = window.library_page
    source = window.library_actions_controller.tag_editor_track_source()()
    assert len(source) == 1
    dialog = Mock()
    monkeypatch.setattr(ui, "LocalLyricsDialog", dialog)
    button = window.findChild(QPushButton, "libraryLocalLyricsButton")
    assert button is not None and button.accessibleName()
    button.click()
    dialog.assert_called_once()
    assert dialog.call_args.args[0] == source[0]
    assert dialog.call_args.args[1] == window.tools_wiring._tool_workflow_service
    assert dialog.call_args.kwargs["enabled"] is False
    dialog.return_value.exec.assert_called_once()
    page.inventory_table.clearSelection()
    button.click()
    dialog.assert_called_once()


def test_tag_refusal_keeps_the_specific_format_reason(local_panel, qtbot, monkeypatch):
    state = local_panel
    panel = state.show()
    monkeypatch.setattr(
        panel,
        "_factory",
        lambda: SimpleNamespace(
            invoke=lambda *_: dict(
                direction="import",
                status="refused",
                write_count=0,
                lyric_file=str(state.path),
                lyrics=state.lyrics,
                refusals=[{"reason": "Not supported in this format."}],
            )
        ),
    )
    panel.from_file.click()
    qtbot.waitUntil(lambda: not panel._runner.busy)
    assert panel.status.text() == "Not supported in this format."
    assert not panel.write.isEnabled()


def test_local_lyrics_names_the_direction_title_and_folder_once(local_panel, qtbot):
    from PySide6.QtWidgets import QLabel

    panel = local_panel.show()
    assert panel.from_song.text() == "From the song to a file"
    assert panel.from_file.text() == "From a file into the song…"
    for choice, other in ((panel.from_song, panel.from_file), (panel.from_file, panel.from_song)):
        choice.click()
        qtbot.waitUntil(panel.write.isEnabled)
        assert choice.isChecked() and not other.isChecked()
        text = "\n".join(label.text() for label in panel.findChildren(QLabel) if label.isVisible())
        assert "Lyrics of River" in text
        assert text.count(str(local_panel.song.parent)) == 1
        assert "River.mp3" in text and "River.txt" in text

"""One track, file, folder or chunk, including one of several tracks."""

from pathlib import Path
from types import SimpleNamespace

from tests.ui.test_t1090_library import library as library
from tests.ui.test_tag_editor_dialog import _Service

from beatneat.db.repositories import InventoryRepository
from beatneat.ui.format_conversion_page import FormatConversionPage
from beatneat.ui.library_page import SummaryRead
from beatneat.ui.tag_editor_dialog import TagEditorDialog


def test_library_count_and_scope(library, monkeypatch) -> None:
    page = library.library_page
    workspace = library.library_workspace
    monkeypatch.setattr(workspace, "set_track_view_counts", lambda _count: None)
    monkeypatch.setattr(page, "_inventory_filtered", lambda: False)
    with library._session_factory() as session:
        counts = InventoryRepository(session).pipeline_counts()
    for count, suffix in ((0, "s"), (1, ""), (2, "s")):
        total = SimpleNamespace(all=count)
        monkeypatch.setattr(page, "_complete_total", lambda _scope, total=total: total)
        page.refresh_inventory_filter_count()
        assert page.inventory_filter_count.text() == f"{count} track{suffix}"
        files = tuple(Path(f"clip-{i}.mp3") for i in range(count))
        library.scan_controller._selected_scope_files = list(files)
        page._show_summary(SummaryRead((), files, counts, count))
        assert page.scope_card.text() == f"{count} folder{suffix} · {count} file{suffix} selected"
    monkeypatch.setattr(page, "_inventory_filtered", lambda: True)
    library.inventory_model.total_rows = 1
    page.refresh_inventory_filter_count()
    assert page.inventory_filter_count.text() == "1 of 2 tracks"
    total.all = 1
    page.refresh_inventory_filter_count()
    assert page.inventory_filter_count.text() == "1 of 1 track"


def test_tag_editor_counts(qtbot) -> None:
    service = _Service()
    dialog = TagEditorDialog(((3, Path("clip.mp3")),), lambda: service)
    qtbot.addWidget(dialog)
    for count, noun in ((0, "tracks"), (1, "track"), (2, "tracks")):
        dialog._apply_done({"written": count, "chunks_written": 1})
        assert dialog.run_text.text() == f"Updated {count} {noun} in 1 chunk."
        assert dialog.status.text().startswith(f"Updated {count} {noun}.")
    dialog._finished("apply", (service, {"written": 1}))
    assert dialog.status.text() == "Updated 1 track. Undo is in Activity."


def test_conversion_counts(qtbot) -> None:
    page = FormatConversionPage(lambda: None)
    qtbot.addWidget(page)
    for count, noun in ((0, "files"), (1, "file"), (2, "files")):
        page._counted("count", (None, page.recipe.scope(), {"total": count, "extensions": {}}))
        assert page.recipe.what.count_label.text() == f"{count} music {noun} by the last scan."
    page._rest, page._converted = {"scope": {"paths": ["clip.wav"]}}, True
    page._plan_key = page._key()
    page._update()
    assert page.summary.headline_label.text() == "1 file is left to convert"
    assert page.plan_button.text() == "Plan the other 1 file"

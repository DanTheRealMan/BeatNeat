"""Opening a comparison never starts a file read. The page follows its operation run."""

from contextlib import closing
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea
from tests.unit.automation.test_changed_files import replace, song

from beatneat.application import comparison_reader
from beatneat.automation.service import AutomationService
from beatneat.messages import load_catalog, using_catalog
from beatneat.platform_paths import AppPaths
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS


@pytest.mark.parametrize(
    ("state", "answer"),
    [
        ("export", "The list is being saved."),
        ("active", "A check is running. Pause or cancel it first."),
        ("paused", "Continue or cancel the earlier check first."),
        ("loading", "The page is still reading the saved results."),
    ],
)
def test_each_busy_command_explains_why_it_cannot_start(qtbot, monkeypatch, state, answer):
    from beatneat.ui.changed_files_page import ChangedFilesPage

    def unexpected(*args, **kwargs):
        pytest.fail("A blocked command must not open a picker or start work.")

    form = ChangedFilesPage(unexpected)
    qtbot.addWidget(form)
    form.status.hide()
    with monkeypatch.context() as patch:
        patch.setattr(form, "_save_path", unexpected)
        patch.setattr(form.job, "start", unexpected)
        patch.setattr(type(form.job), "active", property(lambda _: state == "active"))
        patch.setattr(type(form.job), "can_continue", property(lambda _: state == "paused"))
        if state == "export":
            patch.setattr(type(form._exporter), "busy", property(lambda _: True))
            form._export()
        else:
            form._loading = state == "loading"
            form._start(remember=False)
        assert form.status.text() == answer
        assert not form.status.isHidden()
    form.shutdown()


def test_library_scope_and_changed_results_from_tools(qtbot, tmp_path, monkeypatch):
    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    entry = TOOLS_BY_KEY["changed_files"]
    assert not entry.writes and entry.group == "audio"
    assert tool_steps("changed_files") == ("Choose what to check", "Run", "Results")
    help_section = next(
        section for section in DOCUMENTATION_SECTIONS if section.section_id == entry.help_topic
    )
    assert "Remember these files" in str(help_section)
    assert (
        "If BeatNeat changes a song during the check, the next check shows its new state."
        in str(help_section)
    )
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    with closing(AutomationService.open(paths)) as service:
        for folder in ("Music", "Other"):
            (paths.data_dir / folder).mkdir()
            service.add_root(paths.data_dir / folder)
        a = song(service)
        song(service, folder="Other")
        reads = []
        original = comparison_reader.read_file

        def read(path, *args):
            reads.append(path)
            return original(path, *args)

        monkeypatch.setattr(comparison_reader, "read_file", read)
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        window.tools_wiring.open_tool("changed_files")
        assert window.navigation.currentRow() == Workspace.TOOLS
        form = window._changed_files_page.form
        qtbot.waitUntil(lambda: form.remember.isEnabled(), timeout=15000)
        assert not reads
        assert form.steps.current == STEP_CHOOSE
        assert form.speed.currentData() == "gentle"
        assert form.hours.value() == 0
        assert form.remember.property("kind") == "primary"
        assert "read your files once" in form.intro.text()
        assert not form.table.isVisible()
        assert not form.compare.isEnabled()
        assert "earlier record" in form.compare.toolTip()
        assert form.coverage.text() == "Not remembered yet: 2 files."
        assert form.folder.count() == 3
        form.folder.setCurrentIndex(form.folder.findData(str(a.parent)))
        qtbot.waitUntil(lambda: form.remember.isEnabled())
        qtbot.mouseClick(form.remember, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: form.model.rowCount() == 1, timeout=15000)
        assert reads == [a]
        assert form.model.item(0, 0).text() == "Remembered for next time"
        assert form.compare.isEnabled()
        assert form.compare.property("kind") == "primary"
        assert form.headline.text() != "No file changed by itself."
        assert form.coverage.text() == "Can compare: 1 whole file."
        form.compare.click()
        qtbot.waitUntil(
            lambda: form.headline.text() == "No file changed by itself. 1 file was compared.",
            timeout=15000,
        )
        assert not form.filter.isVisible() and not form.table.isVisible()
        assert form.everything.isVisible()
        form.everything.click()
        qtbot.waitUntil(lambda: form.model.rowCount() == 1)
        assert form.model.item(0, 0).text() == "The file matches"
        replace(a, b"other")
        qtbot.mouseClick(form.compare, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                form.model.rowCount() == 1 and form.model.item(0, 0).text() == "Changed by itself"
            ),
            timeout=15000,
        )
        assert str(a) in form.detail.text()
        assert form.backup.isVisible()
        assert not form.model.item(0, 0).icon().isNull()
        assert form.headline.text().startswith("1 file changed by itself")
        assert form.model.item(0, 4).text() == str(a.parent.relative_to(a.parent.parent.parent))
        assert form.filter.currentData() == "needs_look"
        assert [form.filter.itemText(i) for i in range(form.filter.count())] == [
            "Needs a look (1)",
            "Saved since then (0)",
            "Unchanged (0)",
            "Could not be read (0)",
            "Everything (1)",
        ]
        shown = []
        monkeypatch.setattr(form, "_open_folder", shown.append)
        form.reveal.click()
        assert shown == [a.parent]
        copied = []
        monkeypatch.setattr(form, "_copy_text", copied.append)
        form.copy.click()
        assert copied == [str(a)]
        target = tmp_path / "changed.csv"
        monkeypatch.setattr(form, "_save_path", lambda: target)
        form.export.click()
        # The CSV can exist before the worker has handed control back to Compare.
        qtbot.waitUntil(lambda: target.exists() and form.compare.isEnabled(), timeout=15000)
        assert str(a) in target.read_text(encoding="utf-8-sig")
        assert form.accept.isVisible() and "selected files" in form.accept.text()
        # A normal tag save can be accepted only after the original finding
        # was resolved. Restore and compare the exact earlier bytes first.
        a.write_bytes(b"music")
        qtbot.mouseClick(form.compare, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: form.headline.text() == "No file changed by itself. 1 file was compared.",
            timeout=15000,
        )
        a.write_bytes(b"musicTAG" + bytes(125))
        qtbot.mouseClick(form.compare, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: form.filter.itemText(1) == "Saved since then (1)", timeout=15000)
        assert form.headline.text() == "No file changed by itself."
        form.filter.setCurrentIndex(1)
        qtbot.waitUntil(lambda: form.accept.isVisible(), timeout=15000)
        assert (
            "Only the tags or the cover changed. That is normal after a save. "
            "BeatNeat can't tell a damaged tag from a changed one."
        ) in form.detail.text()
        monkeypatch.setattr(form, "_confirm", lambda: False)
        form.accept.click()
        assert not form.job.active
        monkeypatch.setattr(form, "_confirm", lambda: True)
        form.accept.click()
        qtbot.waitUntil(lambda: form.compare.isEnabled(), timeout=15000)
        form.filter.setCurrentIndex(1)
        qtbot.waitUntil(
            lambda: (
                form.model.rowCount() == 1 and form.model.item(0, 0).text() == "New record accepted"
            ),
            timeout=15000,
        )
        assert a.read_bytes() == b"musicTAG" + bytes(125)
        window.close()

        # A fresh form can load saved results without a locally started job.
        from beatneat.ui.changed_files_page import ChangedFilesPage

        opened = ChangedFilesPage(lambda: service)
        qtbot.addWidget(opened)
        opened.show()
        try:
            qtbot.waitUntil(lambda: opened.steps.current == STEP_RESULTS)
            assert opened.filter.currentData() == "needs_look"
            assert not opened.model.rowCount()
            assert opened.steps.current == STEP_RESULTS
        finally:
            opened.shutdown()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_controls_are_named_and_opening_a_paused_run_only_follows_it(
    qtbot, tmp_path, monkeypatch, language
):
    from types import SimpleNamespace

    from beatneat.automation import changed_files
    from beatneat.ui.changed_files_page import ChangedFilesPage
    from beatneat.ui.tool_form_page import ToolFormPage

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        song(service)
        # Expire only the initial session. Continue gets its full hour even on a busy PC.
        ticks = iter([0.0])
        clock = SimpleNamespace(
            monotonic=lambda: next(ticks, 3601.0), time_ns=changed_files.time.time_ns
        )
        with monkeypatch.context() as patch:
            patch.setattr(changed_files, "time", clock)
            run = service.submit_operation_run(
                "library.changed_files.run", {"hours": 1, "remember": True}
            )
            service.operation_runs.wait(run["run_id"], 10)
            paused = service.get_operation_run(run["run_id"])
            assert paused["status"] == "paused" and paused["stop_reason"] == "session_limit"
        seen = Event()
        original = comparison_reader.read_file

        def observe(*args):
            seen.set()
            return original(*args)

        monkeypatch.setattr(comparison_reader, "read_file", observe)
        with using_catalog(load_catalog(language)):
            form = ChangedFilesPage(lambda: service)
            shell = ToolFormPage(
                "Files that changed by themselves", "audio-integrity", form, indicator=form.steps
            )
            qtbot.addWidget(shell)
            shell.resize(575, 600)
            shell.show()
            try:
                qtbot.waitUntil(lambda: form.job.can_continue, timeout=10000)
                assert not seen.is_set()
                assert form.pause.isEnabled()
                assert form.folder.accessibleName() and form.speed.accessibleName()
                assert form.hours.accessibleName() and form.table.accessibleName()
                if language != "en":
                    assert form.remember.text() != "Remember these files"
                form.pause.click()
                qtbot.waitUntil(lambda: form.model.rowCount() == 1, timeout=10000)
                assert seen.is_set()
                scroll = shell.findChild(QScrollArea, "toolRunScroll")
                assert not scroll.horizontalScrollBar().maximum()
                assert form.table.columnWidth(1) >= 165
                assert form.model.item(0, 3).text() in form.detail.text()
            finally:
                form.shutdown()


def test_no_all_clear_for_partial_or_unreadable_results():
    from beatneat.ui import review_messages as words
    from beatneat.ui.changed_files_page import _headline
    from beatneat.ui.home_decisions import duration_text

    assert words.CHANGED_ETA(time=duration_text(60)) == "about 1 min left"

    totals = {
        "groups": {"everything": 11, "could_not_read": 0, "saved_since": 1, "unchanged": 8},
        "total": 11,
        "counts": {"different": 1, "sound": 1, "saved": 1, "same": 8},
    }
    assert _headline(totals, True) == (
        "2 files changed by themselves  ·  1 was saved since then  ·  8 unchanged"
    )
    totals["counts"] = {"same": 11}
    totals["groups"].update(saved_since=0, unchanged=11)
    assert _headline(totals, True) == "No file changed by itself. All 11 were compared."
    assert _headline(totals, False) == "Some files could not be compared."
    for issue in ("conflict", "uncovered", "unreadable", "missing", "unstable"):
        totals["counts"] = {"same": 10, issue: 1}
        totals["groups"]["could_not_read"] = int(issue not in ("uncovered", "conflict"))
        assert _headline(totals, True) == "Some files could not be compared."


@pytest.mark.parametrize("outcome", ["sound_lost", "sound_uncertain"])
def test_unreadable_sound_gets_a_warning_in_the_row_headline_and_help(outcome):
    from beatneat.automation.changed_files import RESULTS
    from beatneat.ui import review_messages as words
    from beatneat.ui.changed_files_page import _RESULTS, _headline
    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    help_section = next(
        section
        for section in DOCUMENTATION_SECTIONS
        if section.section_id == TOOLS_BY_KEY["changed_files"].help_topic
    )
    assert RESULTS["tags"] == words.CHANGED_TAGS() and RESULTS["tags"] in str(help_section)
    totals = {
        "groups": {"everything": 1, "could_not_read": 0, "saved_since": 0, "unchanged": 0},
        "total": 1,
        "counts": {outcome: 1},
    }
    assert _headline(totals, True) == "1 file needs a look"
    assert _RESULTS[outcome]() in ("Sound unreadable", "Smaller file")


def test_describe_sound_only_and_browse_saved_rows_during_a_check(qtbot, tmp_path, monkeypatch):
    from beatneat.ui.changed_files_page import ChangedFilesPage
    from beatneat.ui.tool_run import STEP_RUN

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        song(service)
        service.invoke("library.changed_files.run", {"remember": True})
        form = ChangedFilesPage(lambda: service)
        qtbot.addWidget(form)
        form.show()
        try:
            qtbot.waitUntil(lambda: form.model.rowCount() == 1)
            form._rows[0].update(outcome="sound", comparison="Sound only")
            form._show_row()
            assert "tags" in form.detail.text() and "cover" in form.detail.text()
            from beatneat.automation.changed_files import RESULTS

            for outcome in ("sound_lost", "sound_uncertain"):
                form._rows[0].update(outcome=outcome)
                form._show_row()
                assert RESULTS[outcome] in form.detail.text()
            form._rows[0].update(outcome="remembered", comparison="Whole file")
            form._show_row()
            assert "tags" not in form.detail.text()

            # Simulate the progress delivered by the shared job.
            monkeypatch.setattr(type(form.job), "active", property(lambda _job: True))
            form._update()
            assert form.steps.current == STEP_RUN
            assert form.filter.isVisible() and form.table.isVisible()
            assert form.filter.isEnabled() and not form.export.isEnabled()
            assert form.headline.text() == "Saved results"
        finally:
            monkeypatch.undo()
            form.shutdown()


def test_csv_picker_never_offers_replace_and_help_limits_playback(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    from beatneat.ui.changed_files_page import ChangedFilesPage
    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    form = ChangedFilesPage(lambda: None)
    qtbot.addWidget(form)
    target = tmp_path / "old.csv"
    target.write_bytes(b"keep")
    options = []

    def choose(*args, **kwargs):
        options.append(kwargs.get("options"))
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    assert form._save_path() == target
    assert options[0] and options[0] & QFileDialog.Option.DontConfirmOverwrite
    assert target.read_bytes() == b"keep"
    section = next(
        s
        for s in DOCUMENTATION_SECTIONS
        if s.section_id == TOOLS_BY_KEY["changed_files"].help_topic
    )
    assert "another BeatNeat process" in str(section)
    form.shutdown()


def test_use_present_counts_all_pages_and_requires_explicit_warning_for_selected_damage(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QMessageBox

    from beatneat.ui.changed_files_page import ChangedFilesPage

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        (service.paths.data_dir / "Music").mkdir()
        paths = [song(service, f"song{i}.mp3") for i in range(5)]
        service.invoke("library.changed_files.run", {"remember": True})
        for p in paths[:3]:
            p.write_bytes(b"musicTAG" + bytes(125))
        replace(paths[3], b"other")
        paths[4].write_bytes(b"other audio")
        service.invoke("library.changed_files.run", {})
        form = ChangedFilesPage(lambda: service)
        qtbot.addWidget(form)
        form.resize(1040, 860)
        form.show()
        prompts = []

        def answer(box):
            prompts.append(box.text() + " " + box.informativeText())
            assert box.defaultButton().text() == "Cancel"
            return 0

        monkeypatch.setattr(QMessageBox, "exec", answer)
        try:
            qtbot.waitUntil(lambda: form.model.rowCount() == 2)
            assert "The sound changed in 1 saved file" in form.headline.text()
            assert not form.use_present.isVisible()
            form.table.selectAll()
            form.accept.click()
            assert "2 selected files" in prompts[-1]
            assert "The earlier record is given up." in prompts[-1]
            assert not form.job.active
            form.filter.setCurrentIndex(form.filter.findData("everything"))
            qtbot.waitUntil(lambda: form.model.rowCount() == 5)
            assert form.use_present.isVisible()
            qtbot.waitUntil(lambda: form.use_present.y() == form.accept.y(), timeout=1000)
            assert (
                form.table.columnWidth(2)
                > form.fontMetrics().horizontalAdvance("Manifest check") + 12
            )
            form.use_present.click()
            assert "3 saved files" in prompts[-1] and "5 saved" not in prompts[-1]
            assert not form.job.active
            monkeypatch.setattr(form, "_confirm_saves", lambda count: count == 3)
            form.use_present.click()
            qtbot.waitUntil(lambda: form._preview["counts"].get("accepted") == 3, timeout=15000)
            qtbot.waitUntil(lambda: form.model.rowCount() == 2)
            assert form.filter.currentData() == "needs_look"
            form.table.selectAll()
            monkeypatch.setattr(form, "_confirm_findings", lambda rows: len(rows) == 2)
            form.accept.click()
            qtbot.waitUntil(lambda: form._preview["counts"].get("accepted") == 5, timeout=15000)
            assert paths[3].read_bytes() == b"other"
        finally:
            form.shutdown()

"""Opening a comparison never starts a file read. The page follows its operation run."""

from contextlib import closing
from threading import Event

import pytest
from PySide6.QtCore import Qt
from tests.unit.automation.test_changed_files import replace, song

from beatneat.application import comparison_reader
from beatneat.automation.service import AutomationService
from beatneat.messages import load_catalog, using_catalog
from beatneat.platform_paths import AppPaths
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE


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
            form._start(remember=True)
        assert form.outcome.message_label.text() == answer
        assert not form.outcome.isHidden()
    form.shutdown()


def test_library_scope_and_changed_results_from_tools(qtbot, tmp_path, monkeypatch):
    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    entry = TOOLS_BY_KEY["changed_files"]
    assert not entry.writes and entry.group == "audio"
    assert tool_steps("changed_files") == ("Choose what to check", "Run", "Results")
    help_section = next(
        section for section in DOCUMENTATION_SECTIONS if section.section_id == entry.help_topic
    )
    assert "First record" in str(help_section)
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
        form = window._changed_files_page
        check, found = form.check_button, form.summary.headline_label
        qtbot.waitUntil(check.isEnabled, timeout=15000)
        assert not reads
        assert form.header.title_label.text() == "Files that changed by themselves"
        assert [chip.text() for chip in form.header.touches.chips] == [
            "Changes BeatNeat's records only"
        ]
        assert form.steps.current == PAGE_SCOPE
        assert form.speed.currentData() == "gentle"
        assert form.hours.value() == 0 and form.hours.text() == "No limit"
        # One button checks: what has a record is compared, the rest gets its first record.
        assert check.text() == "Check 2 files" and check.property("kind") == "primary"
        assert form.coverage.text() == "Records for 0 of 2 files"
        assert "read your files once" in form.coverage_note.text()
        assert form.with_record.title.text() == "0 files have a record"
        assert form.without_record.title.text() == "2 files have none yet"
        assert "your music is only read" in form.summary.note_label.text()
        assert not form.table.isVisible() and not form.filters.isVisible()
        assert not form.bar.isVisible()
        assert form.folder.count() == 3
        form.folder.setCurrentIndex(form.folder.findData(str(a.parent)))
        qtbot.waitUntil(lambda: check.isEnabled() and check.text() == "Check 1 file")
        qtbot.mouseClick(check, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: form.model.rowCount() == 1, timeout=15000)
        assert reads == [a]
        assert form.chips.value() == "remembered"
        assert form.model.item(0, 0).text() == "Remembered for next time"
        assert found.text() == "Remembered 1 file for next time."
        assert form.summary.note_label.text().endswith("Records for 1 of 1 file")
        assert not form.records.isVisible() and not form.tiles.isVisible()
        qtbot.waitUntil(check.isEnabled)
        check.click()
        qtbot.waitUntil(
            lambda: found.text() == "No file changed by itself. 1 file was compared.",
            timeout=15000,
        )
        assert form.steps.current == PAGE_REVIEW
        assert not form.table.isVisible()
        assert form.list_note.text() == "No checked file needs a look."
        form.chips.buttons["everything"].click()
        qtbot.waitUntil(lambda: form.model.rowCount() == 1)
        assert form.model.item(0, 0).text() == "The file matches"
        assert form.why.decide.isHidden() and form.why.trust.isHidden()
        replace(a, b"other")
        qtbot.waitUntil(check.isEnabled)
        qtbot.mouseClick(check, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                form.model.rowCount() == 1 and form.model.item(0, 0).text() == "Changed by itself"
            ),
            timeout=15000,
        )
        assert form.why.path.toolTip() == str(a) or str(a) in form.why.path.accessibleName()
        assert not form.model.item(0, 0).icon().isNull()
        assert found.text().startswith("1 file changed by itself")
        assert form.model.item(0, 2).text() == str(a.parent.relative_to(a.parent.parent.parent))
        assert form.chips.value() == "needs_look"
        assert {key: form.chips.count(key) for key in form.chips.buttons} == {
            "needs_look": 1,
            "sound_not_compared": 0,
            "saved_since": 0,
            "unchanged": 0,
            "remembered": 0,
            "could_not_read": 0,
            "everything": 1,
        }
        shown = []
        monkeypatch.setattr(form, "_open_folder", shown.append)
        form.why.buttons[0].click()
        assert shown == [a.parent]
        copied = []
        monkeypatch.setattr(form, "_copy_text", copied.append)
        form.why.buttons[1].click()
        assert copied == [str(a)]
        target = tmp_path / "changed.csv"
        monkeypatch.setattr(form, "_save_path", lambda: target)
        qtbot.waitUntil(form.export.isEnabled)
        form.export.click()
        # The CSV can exist before the worker has handed control back to the check.
        qtbot.waitUntil(lambda: target.exists() and check.isEnabled(), timeout=15000)
        assert str(a) in target.read_text(encoding="utf-8-sig")
        assert form.outcome.message_label.text() == "Saved the list."
        assert form.accept.isVisible() and form.accept.text() == "Use this file from now on…"
        # A normal tag save can be accepted only after the original finding
        # was resolved. Restore and compare the exact earlier bytes first.
        a.write_bytes(b"music")
        qtbot.mouseClick(check, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: found.text() == "No file changed by itself. 1 file was compared.",
            timeout=15000,
        )
        a.write_bytes(b"musicTAG" + bytes(125))
        qtbot.waitUntil(check.isEnabled)
        qtbot.mouseClick(check, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: form.chips.count("saved_since") == 1, timeout=15000)
        assert found.text() == "No file changed by itself."
        form.chips.buttons["saved_since"].click()
        qtbot.waitUntil(lambda: form.accept.isVisible() and form.accept.isEnabled(), timeout=15000)
        assert form.why.text.text() == (
            "Only the tags or the cover changed. That is normal after a save. "
            "BeatNeat can't tell a damaged tag from a changed one."
        )
        monkeypatch.setattr(form, "_confirm", lambda _row: False)
        form.accept.click()
        assert not form.job.active
        monkeypatch.setattr(form, "_confirm", lambda _row: True)
        form.accept.click()
        # The chip stays: its files show the new record.
        qtbot.waitUntil(
            lambda: (
                form.model.rowCount() == 1 and form.model.item(0, 0).text() == "New record accepted"
            ),
            timeout=15000,
        )
        assert form.chips.value() == "saved_since"
        assert form.outcome.message_label.text() == ("BeatNeat uses 1 present file from now on.")
        assert a.read_bytes() == b"musicTAG" + bytes(125)
        opened_tools = []
        monkeypatch.setattr(window.tools_wiring, "open_tool", opened_tools.append)
        form.why.decide.button.click()
        assert opened_tools == ["backup_compare"]
        window.close()

        # A fresh form can load saved results without a locally started job.
        from beatneat.ui.changed_files_page import ChangedFilesPage

        opened = ChangedFilesPage(lambda: service)
        qtbot.addWidget(opened)
        opened.show()
        try:
            qtbot.waitUntil(lambda: opened.steps.current == PAGE_REVIEW)
            assert opened.chips.value() == "needs_look"
            assert not opened.model.rowCount()
        finally:
            opened.shutdown()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_controls_are_named_and_opening_a_paused_run_only_follows_it(
    qtbot, tmp_path, monkeypatch, language
):
    from types import SimpleNamespace

    from beatneat.automation import changed_files
    from beatneat.ui.changed_files_page import ChangedFilesPage

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        selected = song(service)
        scope = {}
        if language in {"en", "de"}:
            song(service, "other.mp3")
            scope = {"paths": [str(selected)]}
        # Expire only the initial session. Continue gets its full hour even on a busy PC.
        ticks = iter([0.0])
        clock = SimpleNamespace(
            monotonic=lambda: next(ticks, 3601.0), time_ns=changed_files.time.time_ns
        )
        with monkeypatch.context() as patch:
            patch.setattr(changed_files, "time", clock)
            run = service.submit_operation_run(
                "library.changed_files.run", {"hours": 1, "remember": True, **scope}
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
            qtbot.addWidget(form)
            form.resize(575, 600)
            if language == "de":
                form.open_selection((selected,))
            form.show()
            try:
                line = form.run_line
                qtbot.waitUntil(lambda: form.job.can_continue, timeout=10000)
                qtbot.waitUntil(line.isVisible)
                assert not seen.is_set()
                # One Continue while paused, and no second way to start.
                assert line.continue_button.isEnabled() and not line.pause_button.isVisible()
                assert not form.summary.isVisible()
                assert form.steps.current == PAGE_CHECK and form.steps.stopped
                assert form.folder.accessibleName() and form.speed.accessibleName()
                assert form.hours.accessibleName() and form.table.accessibleName()
                if language == "en":
                    assert line.title_label.text() == "Paused after 0 of 1 file"
                    assert form.folder.currentText() == "Selected in Library (1)"
                line.continue_button.click()
                qtbot.waitUntil(lambda: form.model.rowCount() == 1, timeout=10000)
                assert seen.is_set()
                assert not form.page_scroll.horizontalScrollBar().maximum()
                assert form.table.columnWidth(form.table.FILE) >= 100
                assert form.why.facts.pairs
            finally:
                form.shutdown()


def test_no_all_clear_for_partial_or_unreadable_results():
    from beatneat.ui import review_messages as words
    from beatneat.ui.changed_files_results import headline, review_fact
    from beatneat.ui.home_decisions import duration_text

    assert words.CHANGED_ETA(time=duration_text(60)) == "about 1 min left"

    totals = {
        "groups": {"everything": 11, "could_not_read": 0, "saved_since": 1, "unchanged": 8},
        "total": 11,
        "counts": {"different": 1, "sound": 1, "tags": 1, "same": 8},
    }
    assert headline(totals, True) == (
        "2 files changed by themselves · 1 was saved since then · 8 unchanged"
    )
    totals["counts"] = {"same": 11}
    totals["groups"].update(saved_since=0, unchanged=11)
    assert headline(totals, True) == "No file changed by itself. All 11 were compared."
    assert headline(totals, False) == "The latest check did not end · 11 unchanged"
    totals["groups"]["unchanged"] = 10
    for issue, expected in (
        ("conflict", "1 file needs a look"),
        ("uncovered", "1 not checked"),
        ("unreadable", "1 could not be read"),
        ("unstable", "1 file changed during the check"),
        ("audio_unknown", "The sound of 1 file could not be compared"),
        ("saved", "The sound of 1 saved file was not compared"),
        ("missing", "1 file is missing"),
    ):
        totals["counts"] = {"same": 10, issue: 1}
        assert headline(totals, True) == f"{expected} · 10 unchanged"
        # A first record beside it doesn't turn that into an all-clear.
        totals["counts"]["remembered"] = 2
        said = headline(totals, True)
        assert "No file changed" not in said and expected in said
    # A file that no check has reached yet.
    totals["counts"] = {"same": 10}
    totals["groups"]["everything"] = 10
    assert headline(totals, True) == "1 not checked · 10 unchanged"
    totals["groups"]["everything"] = 11
    totals["counts"] = {"same": 8, "remembered": 3}
    totals["groups"].update(could_not_read=0, unchanged=8)
    assert headline(totals, True) == (
        "No file changed by itself. Remembered 3 files for next time."
    )
    totals["counts"] = {"remembered": 11}
    totals["groups"].update(unchanged=0)
    assert headline(totals, True) == "Remembered 11 files for next time."
    # 0.9.10: files the last scan could not reach are in no other number.
    away = {**totals, "out_of_reach_count": 3, "gone_count": 2}
    assert headline(away, True) == "Remembered 11 files for next time. 3 could not be reached"
    away["counts"], away["groups"] = {"same": 11}, {**totals["groups"], "unchanged": 11}
    assert headline(away, True) == "3 could not be reached · 11 unchanged"
    assert review_fact(away, True) == "3 could not be reached"
    away["out_of_reach_count"] = 0  # what somebody deleted stands against nothing
    assert headline(away, True) == "No file changed by itself. All 11 were compared."
    totals["counts"] = {"missing": 5, "remembered": 6}
    assert headline(totals, True) == "5 files are missing · 6 recorded for the first time"


@pytest.mark.parametrize("outcome", ["sound_lost", "sound_uncertain"])
def test_unreadable_sound_gets_a_warning_in_the_row_headline_and_help(outcome):
    from beatneat.automation.changed_files import RESULTS
    from beatneat.ui import review_messages as words
    from beatneat.ui.changed_files_results import RESULT_WORDS, headline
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
    assert headline(totals, True) == "1 file needs a look"
    assert RESULT_WORDS[outcome]() in ("Sound unreadable", "Smaller file")


def test_describe_sound_only_and_browse_saved_rows_during_a_check(qtbot, tmp_path, monkeypatch):
    from beatneat.automation.changed_files import RESULTS
    from beatneat.ui.changed_files_page import ChangedFilesPage

    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        song(service)
        service.invoke("library.changed_files.run", {"remember": True})
        form = ChangedFilesPage(lambda: service)
        qtbot.addWidget(form)
        form.show()
        try:
            qtbot.waitUntil(lambda: form.model.rowCount() == 1)
            row = form.table.rows[0]
            row.update(outcome="sound", comparison="Sound only")
            form._show_row()
            assert "tags" in form.why.text.text() and "cover" in form.why.text.text()
            for outcome in ("sound_lost", "sound_uncertain"):
                row.update(outcome=outcome)
                form._show_row()
                assert form.why.text.text() == RESULTS[outcome]
            row.update(outcome="remembered", comparison="Whole file")
            form._show_row()
            assert form.why.text.isHidden()

            # Simulate the progress delivered by the shared job.
            monkeypatch.setattr(type(form.job), "active", property(lambda job: job is form.job))
            form._update()
            assert form.steps.current == PAGE_CHECK
            assert form.run_line.isVisible() and not form.summary.isVisible()
            assert form.chips.isVisible() and form.table.isVisible()
            assert form.chips.isEnabled() and not form.export.isEnabled()
            assert form.list_note.text().startswith("These are the saved results.")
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
            assert "The sound changed in 1 saved file" in form.summary.headline_label.text()
            assert not form.use_present.isVisible()
            form.table.selectAll()
            assert form.accept.text() == "Use these 2 files from now on…"
            qtbot.waitUntil(form.accept.isEnabled)
            form.accept.click()
            assert "2 selected files" in prompts[-1]
            assert "The earlier record is given up." in prompts[-1]
            assert not form.job.active
            form.chips.buttons["everything"].click()
            qtbot.waitUntil(lambda: form.model.rowCount() == 5 and form.use_present.isEnabled())
            assert form.use_present.isVisible()
            assert form.use_present.text() == "Use 3 saved files from now on…"
            assert form.bar.selection_label.text() == (
                "BeatNeat still compares 3 saved files with their earlier records."
            )
            # A finding and a save can't be decided together.
            form.table.selectAll()
            assert not form.accept.isVisible()
            form.use_present.click()
            assert "3 saved files" in prompts[-1] and "5 saved" not in prompts[-1]
            assert not form.job.active
            monkeypatch.setattr(form, "_confirm_saves", lambda count: count == 3)
            form.use_present.click()
            qtbot.waitUntil(lambda: form._preview["counts"].get("accepted") == 3, timeout=15000)
            assert form.outcome.message_label.text() == (
                "BeatNeat uses 3 present files from now on."
            )
            assert form.chips.value() == "everything" and not form.use_present.isVisible()
            form.chips.buttons["needs_look"].click()
            qtbot.waitUntil(lambda: form.model.rowCount() == 2 and form.accept.isEnabled())
            form.table.selectAll()
            monkeypatch.setattr(form, "_confirm_findings", lambda rows: len(rows) == 2)
            form.accept.click()
            qtbot.waitUntil(lambda: form._preview["counts"].get("accepted") == 5, timeout=15000)
            assert paths[3].read_bytes() == b"other"
        finally:
            form.shutdown()

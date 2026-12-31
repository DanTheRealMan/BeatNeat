"""0.9.10: the Undo of "Use this file from now on" on Files that changed by themselves."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel
from sqlalchemy import text
from tests.unit.automation.test_changed_files import song
from tests.unit.automation.test_v0910_comparison_undo import _SAVED, rows, saved, undone

from beatneat.automation.service import AutomationService
from beatneat.platform_paths import AppPaths
from beatneat.ui.changed_files_page import ChangedFilesPage


@pytest.fixture
def opened(qtbot: Any, tmp_path: Path) -> Iterator[tuple[ChangedFilesPage, AutomationService]]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        saved(service, 3)
        form = ChangedFilesPage(lambda: service)
        qtbot.addWidget(form)
        form.resize(1300, 700)
        form.show()
        qtbot.waitUntil(form.check_button.isEnabled, timeout=15_000)
        try:
            yield form, service
        finally:
            form.shutdown()


def _show(qtbot: Any, form: ChangedFilesPage, group: str, count: int) -> None:
    form.chips.buttons[group].click()
    qtbot.waitUntil(
        lambda: form.model.rowCount() == count and form.check_button.isEnabled(), timeout=15_000
    )


def _said(form: ChangedFilesPage) -> str:
    return form.outcome.message_label.text()


def _accept_all(qtbot: Any, form: ChangedFilesPage, monkeypatch: Any) -> list[str]:
    asked: list[str] = []

    def agree(_question: str, message: str, _action: str, *_paths: Any, undo: bool = True) -> bool:
        asked.append(message + (" with undo" if undo else ""))
        return True

    monkeypatch.setattr(form, "_ask", agree)
    _show(qtbot, form, "saved_since", 3)
    assert not form.undo.isVisible() and not form.undo_latest.isVisible()
    form.use_present.click()
    qtbot.waitUntil(form.undo_latest.isVisible, timeout=15_000)
    qtbot.waitUntil(form.check_button.isEnabled, timeout=15_000)
    return asked


def test_the_latest_decision_is_undone_after_one_question(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    form, service = opened
    before = rows(service)
    asked = _accept_all(qtbot, form, monkeypatch)
    assert asked[0].endswith("with undo")
    assert form.bar.done.hint_label.text().startswith("3 files were accepted on")
    assert not form.use_present.isVisible()
    questions: list[tuple[str, str]] = []
    answers = iter([False, True])

    def ask(question: str, message: str, *_rest: Any, undo: bool = True) -> bool:
        assert not undo
        questions.append((question, message))
        return next(answers)

    monkeypatch.setattr(form, "_ask", ask)
    form.undo_latest.click()
    qtbot.waitUntil(lambda: len(questions) == 1, timeout=15_000)
    assert not form.undo_job.active and undone(service) == 0
    qtbot.waitUntil(lambda: form.undo_latest.isEnabled(), timeout=15_000)
    form.undo_latest.click()
    qtbot.waitUntil(lambda: not form.undo_latest.isVisible(), timeout=15_000)
    assert questions[1][0] == "Bring back the earlier records of 3 files?"
    assert "Your music stays untouched." in questions[1][1]
    assert _said(form) == "The earlier records of 3 files are back."
    assert form.outcome.tone == "ok"
    assert rows(service) == before


def test_selected_files_are_undone_and_a_changed_one_stays(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    form, service = opened
    _accept_all(qtbot, form, monkeypatch)
    _show(qtbot, form, "saved_since", 3)
    assert form.undo.isVisible() and form.undo.isEnabled() and not form.accept.isVisible()
    assert form.undo.text() == "Undo…"
    first, second = (Path(form._rows[number]["path"]) for number in (0, 1))
    form.table.selectionModel().select(
        form.model.index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert form.undo.text() == "Undo for 2 files…"
    first.write_bytes(b"saved again")
    form.undo.click()
    qtbot.waitUntil(lambda: undone(service) == 1, timeout=15_000)
    qtbot.waitUntil(lambda: "is back" in _said(form), timeout=15_000)
    # What stays is said with its reason, and which file it is.
    assert _said(form).splitlines() == [
        "The earlier record of 1 file is back.",
        "1 file keeps its record: Saved again after the decision.",
        f"{first.name}: Saved again after the decision.",
    ]
    assert form.outcome.tone == "neutral"
    assert first.read_bytes() == b"saved again" and second.read_bytes() == _SAVED


def test_a_decision_from_before_the_undo_says_so(qtbot: Any, opened: Any, monkeypatch: Any) -> None:
    form, service = opened
    _accept_all(qtbot, form, monkeypatch)
    with service.session_factory.begin() as session:
        session.execute(text("DROP TRIGGER file_comparison_decisions_delete_guard"))
        session.execute(text("DELETE FROM file_comparison_decisions"))
    form.refresh()
    qtbot.waitUntil(lambda: not form.undo_latest.isVisible(), timeout=15_000)
    qtbot.waitUntil(form.check_button.isEnabled, timeout=15_000)
    _show(qtbot, form, "saved_since", 3)
    assert not form.undo.isVisible() and form.why.trusted.isVisible()
    assert form.why.trusted.text.text().startswith("This decision has no Undo.")


def test_nothing_starts_when_nothing_can_be_undone(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    form, service = opened
    _accept_all(qtbot, form, monkeypatch)
    run = form._preview["latest_decision"]["run_id"]
    with service.session_factory.begin() as session:
        session.execute(text("DELETE FROM inventory_records"))

    def unexpected(*_args: Any, **_kwargs: Any) -> bool:
        pytest.fail("There is nothing to agree to.")

    monkeypatch.setattr(form, "_ask", unexpected)
    form._plan_undo({"run_id": run})
    qtbot.waitUntil(lambda: "Nothing can be undone" in _said(form), timeout=15_000)
    assert "3 files keep their records: No longer in the Library." in _said(form)


def test_a_paused_undo_blocks_other_work_and_continues_after_a_restart(
    qtbot: Any, opened: Any, monkeypatch: Any
) -> None:
    from beatneat.automation import comparison_undo
    from beatneat.db import comparison_decisions

    form, service = opened
    before = rows(service)
    _accept_all(qtbot, form, monkeypatch)
    monkeypatch.setattr(comparison_decisions, "PAGE", 1)
    original = comparison_undo._on_disk
    reached, release = threading.Event(), threading.Event()

    def hold(row: Any) -> Any:
        reached.set()
        assert release.wait(10)
        return original(row)

    monkeypatch.setattr(comparison_undo, "_on_disk", hold)
    service.operation_runs.background = True
    plan = service.invoke(comparison_undo.PREVIEW, {})
    confirmed = {key: plan[key] for key in ("run_id", "confirmation_id")}
    name = service.submit_operation_run(comparison_undo.EXECUTE, confirmed)["run_id"]
    assert reached.wait(10)
    service.pause_operation_run(name)
    release.set()
    service.operation_runs.wait(name, 10)
    assert service.get_operation_run(name)["status"] == "paused"
    again = ChangedFilesPage(lambda: service)
    qtbot.addWidget(again)
    again.show()
    try:
        qtbot.waitUntil(lambda: again.undo_job.can_continue, timeout=15_000)
        assert not again.job.can_continue
        line = again.run_line
        qtbot.waitUntil(line.continue_button.isVisible, timeout=15_000)
        assert not again.check_button.isVisible()
        assert line.property("writes") and line.note_label.text() == (
            "Only BeatNeat's records change."
        )
        again._start(remember=True)
        assert _said(again) == "Continue or cancel the earlier check first."
        line.continue_button.click()
        qtbot.waitUntil(lambda: undone(service) == 3, timeout=15_000)
        qtbot.waitUntil(again.check_button.isVisible, timeout=15_000)
        assert rows(service) == before
    finally:
        again.shutdown()


def test_the_question_names_its_undo(qtbot: Any, opened: Any, monkeypatch: Any) -> None:
    from PySide6.QtWidgets import QMessageBox

    form, _service = opened
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.informativeText()) or 0)
    assert not form._confirm_saves(3)
    assert "Undo brings the earlier record back" in shown[0]
    assert "no Undo" not in shown[0]


def test_both_jobs_join_the_window(qtbot: Any, tmp_path: Path, monkeypatch: Any) -> None:
    from beatneat.ui.main_window import MainWindow

    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    with closing(AutomationService.open(paths)) as service:
        service.paths.data_dir.joinpath("Music").mkdir()
        song(service)
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        window.open_changed_files()
        keys = {job.key for job in window.tool_jobs()}
        assert {"changed_files", "changed_files_undo"} <= keys
        window.close()

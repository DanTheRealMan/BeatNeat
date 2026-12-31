"""Choose between two independent libraries without modifying the unselected one."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from beatneat import APP_NAME
from beatneat.data_folders import FolderChoiceRequired, FolderSummary, choice_file
from beatneat.file_locations import choice_reset_hint
from beatneat.ui.notices import show_notice


def _application() -> QApplication:
    return cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)


def _message(text: str) -> QMessageBox:
    box = show_notice("box")
    box.setWindowTitle(APP_NAME)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    return box


def inform_desktop(text: str, *, error: bool) -> QApplication:
    application = _application()
    box = _message(text)
    box.setIcon(QMessageBox.Icon.Warning if error else QMessageBox.Icon.Information)
    box.exec()
    return application


def _details(summary: FolderSummary) -> str:
    if summary.reason:
        detail = summary.reason
    else:
        count = "1 song" if summary.songs == 1 else f"{summary.songs:,} songs"
        if summary.songs == 0:
            count = "No songs yet"
        detail = f"{count}. Last change {summary.last_change}."
    return f"{summary.path}\n{detail}"


def choice_prompt(problem: FolderChoiceRequired) -> str:
    if problem.legacy.reason or problem.current.reason:
        return str(problem)
    from beatneat.application.upgrade_reservation import API_SERVER_KIND, MCP_SERVER_KIND
    from beatneat.db.writer_lease import live_holder_record
    from beatneat.platform_paths import DATABASE_FILE_NAME

    prompt = (
        "Which library should BeatNeat open? It will remember your choice. "
        "The other library stays where it is. Nothing is merged."
    )
    path = choice_file(problem.legacy.path, problem.current.path)
    if hint := choice_reset_hint(path, before_save=True):
        prompt += " " + hint
    for library in (problem.legacy, problem.current):
        holder = live_holder_record(library.path / DATABASE_FILE_NAME)
        if holder and holder.kind in (API_SERVER_KIND, MCP_SERVER_KIND):
            return prompt + " Restart the server afterwards, so it uses the same library."
    return prompt


def ask_desktop(problem: FolderChoiceRequired) -> tuple[Path | None, QApplication]:
    application = _application()
    unavailable = problem.legacy.reason or problem.current.reason
    prompt = choice_prompt(problem)
    if unavailable:
        # The prompt already names the first library that could not be read.
        other = problem.current if problem.legacy.reason else problem.legacy
        box = _message(f"{prompt}\n\n{_details(other)}")
    else:
        box = _message(
            f"{prompt}\n\n1. {_details(problem.legacy)}\n\n2. {_details(problem.current)}"
        )
    box.setIcon(QMessageBox.Icon.Warning if unavailable else QMessageBox.Icon.Question)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    choices = {}
    if unavailable:
        for library in (problem.legacy, problem.current):
            if not library.reason:
                button = box.addButton(
                    "Open the other one this time", QMessageBox.ButtonRole.ActionRole
                )
                button.setAccessibleName(f"Open {library.path} this time without saving the choice")
                choices[button] = library.path
    else:
        for index, library in enumerate((problem.legacy, problem.current), 1):
            button = box.addButton(f"Open library &{index}", QMessageBox.ButtonRole.ActionRole)
            button.setAccessibleName(f"Open library {index} at {library.path}")
            choices[button] = library.path
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return next((path for button, path in choices.items() if button is clicked), None), application

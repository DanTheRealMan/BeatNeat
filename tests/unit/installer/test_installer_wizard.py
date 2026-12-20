"""The guided setup's five screens use a preview before execution."""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from tests.installer_fixtures import add_fake_tool, make_minimal_source, make_session

from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.flows import install_summary_rows
from beatneat.installer.options import AnswersError, InstallOptions, ToolChoice
from beatneat.installer.planner import Detected
from beatneat.installer.setup_terminal import TerminalSetupConsole
from beatneat.installer.setup_wizard import InstallDraft, program_choices
from beatneat.installer.sources import prepare_local
from beatneat.installer.system import ProcessCheckError
from beatneat.installer.terminal import plain_caps
from beatneat.installer.tools import FPCALC
from beatneat.optional_addons import ESSENTIA_LICENSE, ESSENTIA_MODEL_PAGE


def _draft(sandbox: Path, make_env: Callable[[], InstallerEnvironment]) -> InstallDraft:
    session = make_session(make_env())
    source = make_minimal_source(sandbox / "source", "0.8.57")
    prepared = prepare_local(source, sandbox / "temp")
    return InstallDraft(
        session.env,
        session.layout,
        session.system,
        prepared,
        Detected(platform="win32", machine="AMD64"),
        InstallOptions(
            tools={"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")},
            program_route="link-only",
        ),
    )


def test_review_builds_exact_plan_without_writing(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    draft = _draft(sandbox, make_env)
    preview = draft.review()
    assert preview.plan.manifest.options["program_route"] == "link-only"
    assert not draft.layout.root.exists()
    draft.options.program_route = "auto"
    assert preview.plan.manifest.options["program_route"] == "link-only"


def test_review_preserves_process_check_advice_when_the_program_folder_changes(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _draft(sandbox, make_env)
    draft.program_root = sandbox / "other"

    def unknown(roots):
        raise ProcessCheckError("BeatNeat could not check which programs are running. Try again.")

    monkeypatch.setattr(draft.system, "processes_under", unknown)
    with pytest.raises(AnswersError, match=r"could not check.*Try again"):
        draft.review()
    assert not draft.program_root.exists()


def test_review_rejects_recovery_location_inside_music(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    draft = _draft(sandbox, make_env)
    music = sandbox / "Music"
    music.mkdir()
    draft.options.library_folders = [str(music)]
    draft.options.recovery_folder = str(music / "Recovery")
    with pytest.raises(AnswersError, match="outside"):
        draft.review()
    assert not draft.layout.root.exists()


def test_review_names_every_music_folder_and_the_mood_licence(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    draft = _draft(sandbox, make_env)
    draft.options.set_extras(["mood"])
    folders = [sandbox / "Music", sandbox / "Archive" / "Music"]
    for folder in folders:
        folder.mkdir(parents=True)
    draft.options.library_folders = [str(folder) for folder in folders]
    selected = draft.review()
    summary = "\n".join(
        install_summary_rows(
            selected.plan, selected.options, selected.secrets, draft.prepared.version
        )
    )
    assert all(str(folder) in summary for folder in folders)
    assert "BY-NC-SA 4.0" in summary and "BY-NC-ND 4.0" in summary
    assert ESSENTIA_MODEL_PAGE in summary and ESSENTIA_LICENSE in summary


def test_terminal_names_the_manual_macos_ffmpeg_route(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    draft = _draft(sandbox, make_env)
    draft.detected = Detected(platform="darwin", machine="arm64")
    output = io.StringIO()
    terminal = TerminalSetupConsole(plain_caps(), out=output, read_key=lambda _: "enter")
    terminal._programs(draft)
    assert "No verified download for this system" in output.getvalue()
    assert "Homebrew or point at a copy" in output.getvalue()


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_graphical_wizard_does_not_install_before_the_review_button(
    qtbot: Any,
    qapp: QApplication,
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    theme: str,
) -> None:
    from beatneat.installer.setup_qt import InstallWizard, apply_setup_theme

    before = qapp.styleSheet()
    apply_setup_theme(qapp, theme)
    draft = _draft(sandbox, make_env)
    wizard = InstallWizard(draft)
    qtbot.addWidget(wizard)
    wizard.show()
    next_button = wizard.findChild(QPushButton, "setupNext")
    assert next_button is not None
    recovery = next(
        label
        for label in wizard.findChildren(QLabel)
        if "outside your music folders" in label.text()
    )
    assert "Full file backup (the default) keeps the originals for Undo." in recovery.text()
    assert "each library change" not in recovery.text()
    assert next_button.text() == "Next: Programs"
    next_button.click()
    assert next_button.text() == "Next: Extras"
    next_button.click()
    assert next_button.text() == "Next: AI apps"
    next_button.click()
    assert next_button.text() == "Next: Review"
    next_button.click()
    change = next(
        button
        for button in wizard.findChildren(QPushButton)
        if button.accessibleName() == "Choose the program folder"
    )
    assert not change.isEnabled()
    qtbot.waitUntil(lambda: next_button.isEnabled() and next_button.text() == "Install")
    assert change.isEnabled()
    assert not draft.layout.root.exists()
    next_button.click()
    assert wizard.selection is not None
    assert not draft.layout.root.exists()
    qapp.setStyleSheet(before)


def test_graphical_review_keeps_a_tool_path_supplied_in_answers(
    qtbot: Any, sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    from beatneat.installer.setup_qt import InstallWizard

    draft = _draft(sandbox, make_env)
    ffmpeg = add_fake_tool(sandbox, "ffmpeg", draft.env.platform)
    draft.options.tools["ffmpeg"] = ToolChoice("path", str(ffmpeg))
    wizard = InstallWizard(draft)
    qtbot.addWidget(wizard)
    wizard.show()
    wizard._go(4)
    next_button = wizard.findChild(QPushButton, "setupNext")
    assert next_button is not None
    qtbot.waitUntil(next_button.isEnabled)
    next_button.click()
    assert wizard.selection is not None
    assert wizard.selection.options.tools["ffmpeg"].path == str(ffmpeg)


def test_review_keeps_the_selected_folder_spellings(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _draft(sandbox, make_env)
    music = sandbox / "Mapped Music"
    music.mkdir()
    recovery = sandbox / "Mapped Recovery"
    alias = sandbox / "Different spelling"
    alias.mkdir()
    actual_resolve = Path.resolve

    def resolve(path: Path, strict: bool = False) -> Path:
        if path in {music, recovery}:
            return alias
        return actual_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    draft.options.library_folders = [str(music)]
    draft.options.recovery_folder = str(recovery)
    selection = draft.review()
    assert selection.options.library_folders == [str(music)]
    assert selection.options.recovery_folder == str(recovery)
    settings = next(step for step in selection.plan.steps if step.kind == "settings.apply")
    assert settings.params["add_roots"] == [str(music)]


def test_programs_recommends_the_verified_archive_over_an_old_manager_candidate(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    from dataclasses import replace

    draft = _draft(sandbox, make_env)
    draft.env = replace(draft.env, offline=False)
    draft.options.tools.clear()
    draft.options.program_route = "auto"
    draft.detected = Detected(
        platform="linux",
        machine="x86_64",
        package_manager="apt",
        package_versions={"fpcalc": "1.5.1"},
    )
    choices, default = program_choices(FPCALC, draft)
    assert "install" not in {key for key, _, _ in choices}
    assert default == "archive"
    draft.options.program_route = "package-manager-only"
    choices, default = program_choices(FPCALC, draft)
    assert not {"install", "archive"}.intersection(key for key, _, _ in choices)
    assert default == "skip"


def test_terminal_accepts_quoted_paths_from_the_file_manager(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _draft(sandbox, make_env)
    music = sandbox / "Library folder"
    music.mkdir()
    recovery = sandbox / "Recovery folder"
    executable = add_fake_tool(sandbox, "fpcalc")
    terminal = TerminalSetupConsole(plain_caps(), out=io.StringIO(), read_key=lambda _: "enter")
    actions = iter(["add", "recovery", "next", "link-only", "path", "skip", "next"])
    answers = iter([f'"{music}"', f'"{recovery}"', f'"{executable}"'])
    monkeypatch.setattr(terminal, "choose", lambda *_args, **_kwargs: next(actions))
    monkeypatch.setattr(terminal, "ask", lambda *_args, **_kwargs: next(answers))
    terminal._music(draft)
    terminal._programs(draft)
    assert draft.options.library_folders == [str(music)]
    assert draft.options.recovery_folder == str(recovery)
    assert draft.options.tools["fpcalc"].path == str(executable)


@pytest.mark.parametrize("recovery_exists", [True, False])
def test_review_rejects_overlapping_folders_reached_through_a_link(
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    monkeypatch: pytest.MonkeyPatch,
    recovery_exists: bool,
) -> None:
    draft = _draft(sandbox, make_env)
    shelf = sandbox / "Shelf"
    shelf.mkdir()
    alias = sandbox / "Mapped Shelf"
    alias.mkdir()
    recovery = shelf / "Recovery"
    if recovery_exists:
        recovery.mkdir()
    draft.options.recovery_folder = str(recovery)
    draft.program_root = alias / "Recovery" / "Programs"
    readlink = Path.readlink

    def link_target(path: Path) -> Path:
        return shelf if path == alias else readlink(path)

    monkeypatch.setattr(Path, "readlink", link_target)
    with pytest.raises(AnswersError, match="outside"):
        draft.review()
    assert not draft.program_root.exists()

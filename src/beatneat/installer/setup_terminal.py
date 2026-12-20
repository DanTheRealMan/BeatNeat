"""Keyboard setup and live progress for interactive terminals."""

from __future__ import annotations

import os
import sys
import time
import webbrowser
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TextIO

from beatneat.application.job_progress import eta_text
from beatneat.installer import ai_app_texts
from beatneat.installer.flows import (
    ai_app_notes,
    choose_ai_apps,
    choose_sign_in,
    install_summary_rows,
)
from beatneat.installer.logs import OperationLog
from beatneat.installer.options import AnswersError, ToolChoice
from beatneat.installer.planner import CheckRow
from beatneat.installer.plex_discovery import discover_plex
from beatneat.installer.programs import (
    DOWNLOAD_PAGES,
    no_archive_message,
    program_archive,
    route_choices,
)
from beatneat.installer.progress import InstallControl, InstallProgress
from beatneat.installer.setup_labels import addon_title, pause_label, tool_title
from beatneat.installer.setup_wizard import (
    NEVER_TOUCHED,
    SETUP_STEPS,
    STEP_LABELS,
    InstallDraft,
    InstallSelection,
    program_choices,
    program_links,
)
from beatneat.installer.terminal import Caps, clear_screen, progress_bar, rule, style, truncate
from beatneat.installer.tools import SPEECH_MODELS, TOOLS
from beatneat.installer.transaction import TransactionResult
from beatneat.installer.ui import Cancelled, Console, Toggle, pasted_path
from beatneat.optional_addons import ADDONS
from beatneat.ui import review_messages as words

_KEYS = {"\r": "enter", "\n": "enter", " ": "space", "\x1b": "escape", "\x03": "s"}
_ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}
_WIN_ARROWS = {"H": "up", "P": "down", "M": "right", "K": "left"}
_SPINNER = ("◐", "◓", "◑", "◒")


class _Back(Exception):
    pass


if sys.platform == "win32":

    def _read_key(timeout: float | None = None) -> str | None:
        import msvcrt

        deadline = time.monotonic() + timeout if timeout is not None else None
        while not msvcrt.kbhit():
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(0.015)
        key = msvcrt.getwch()
        if key in {"\x00", "\xe0"}:
            return _WIN_ARROWS.get(msvcrt.getwch())
        return _KEYS.get(key, key.casefold())
else:

    def _read_key(timeout: float | None = None) -> str | None:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            if not select.select([fd], [], [], timeout)[0]:
                return None
            value = os.read(fd, 1).decode("ascii", errors="ignore")
            if not value:
                return "q"
            if value == "\x1b" and select.select([fd], [], [], 0.025)[0]:
                prefix = os.read(fd, 1)
                if prefix in {b"[", b"O"} and select.select([fd], [], [], 0.025)[0]:
                    return _ARROWS.get(os.read(fd, 1).decode("ascii", errors="ignore"))
                return "escape"
            return _KEYS.get(value, value.casefold())
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def _printable(line: str) -> str:
    return "".join(character if character.isprintable() else " " for character in line)


def render_progress(
    caps: Caps, state: InstallProgress, log_tail: Sequence[str], *, tick: int
) -> list[str]:
    titles = state.titles
    position = state.index
    meters = f"{round(state.fraction * 100)}%"
    recent = state.detail
    stage = {
        "pause-requested": (
            "Saving the model download" if state.downloading else "Pausing after this step"
        ),
        "paused": "Download paused" if state.downloading else "Paused",
        "stop-requested": (
            "Stopping the model download"
            if state.downloading
            else "Stopping after the current step"
        ),
        "undoing": "Putting setup changes back",
        "finishing": "Finishing",
        "finished": "Setup finished",
    }.get(state.state, "Installing BeatNeat")
    remaining = eta_text(state.eta) or "estimating time left"
    if not caps.vt:
        current = titles[position] if 0 <= position < len(titles) else ""
        return [f"{meters}  {stage}  {current}  {_printable(recent)}  {remaining}".strip()]

    bar = progress_bar(caps, state.fraction * 100, 100, width=min(34, caps.width - 10))
    lines = [
        style(caps, words.INSTALLER_TITLE(), "bold", "cyan"),
        rule(caps, stage),
        f" {bar}  {remaining}",
    ]
    if 0 <= position < len(titles):
        lines.append(f" Step {position + 1} of {len(titles)}")
    limit = max(3, caps.height - 13)
    start = min(max(0, position - limit // 2), max(0, len(titles) - limit))
    spinner = _SPINNER[tick % len(_SPINNER)] if caps.unicode else "|/-\\"[tick % 4]
    for index in range(start, min(len(titles), start + limit)):
        complete = state.durations[index]
        if complete is not None:
            mark = "✓" if caps.unicode else "+"
            lines.append(style(caps, f" {mark}  {titles[index]}  {complete:.0f} s", "green"))
        elif index == position:
            lines.append(style(caps, f" {spinner}  {titles[index]}", "cyan", "bold"))
            if state.step_fraction > 0:
                mini = progress_bar(caps, state.step_fraction * 100, 100, width=15)
                lines.append(f"    {mini}  {truncate(_printable(recent), caps.width - 25)}")
            elif recent:
                lines.append(f"    {truncate(_printable(recent), caps.width - 4)}")
        else:
            lines.append(style(caps, f"   {index + 1:2d}  {titles[index]}", "dim"))
    if log_tail:
        lines.extend(
            style(caps, f" log  {truncate(_printable(item), caps.width - 6)}", "dim")
            for item in log_tail[-2:]
        )
    lines.append(style(caps, NEVER_TOUCHED, "dim"))
    lines.append(
        f" p {pause_label(state)}   s {words.INSTALLER_STOP()}   l {words.INSTALLER_SHOW_LOG()}"
    )
    return lines


class TerminalSetupConsole(Console):
    def __init__(
        self,
        caps: Caps,
        *,
        out: TextIO | None = None,
        inp: TextIO | None = None,
        read_key: Callable[[float | None], str | None] = _read_key,
    ) -> None:
        super().__init__(caps, out=out, inp=inp)
        self._get_key = read_key
        self._title = words.INSTALLER_TITLE()
        self._stage: tuple[int, int] | None = None
        self._checks: tuple[CheckRow, ...] = ()
        self._in_wizard = False
        self._notes: Sequence[str] = ()

    def screen(self, title: str, step: tuple[int, int] | None = None) -> None:
        self._title = title
        self._stage = step
        self._notes = ()
        self._draw()

    def _draw(self) -> None:
        super().screen(self._title, self._stage)
        if self._stage is None or self._stage[1] != len(SETUP_STEPS):
            return
        active = self._stage[0]
        reflow = [
            style(self.caps, f" {index} {name()} ", "reverse", "bold")
            if active == index
            else style(self.caps, f" {index} {name()} ", "dim")
            for index, name in enumerate(STEP_LABELS, 1)
        ]
        if self.caps.width < 84:
            self.write(" · ".join(reflow[:2]))
            self.write(" · ".join(reflow[2:]))
        else:
            self.write(" · ".join(reflow))
        if active == 1:
            self.paragraph("Nothing changes until you confirm Install.", "dim")
            for check in self._checks:
                self.status(check.status, check.title, check.detail)
        for note in self._notes:
            self.paragraph(note, "dim")
        self.write()

    def _keyboard_choice(
        self,
        question: str,
        choices: Sequence[tuple[str, str, str]],
        default: int,
        toggles: dict[str, bool] | None = None,
    ) -> int:
        current = default
        while True:
            self._draw()
            self.paragraph(question, "bold")
            reserved = 13 + len(self._checks) if self._stage == (1, len(SETUP_STEPS)) else 11
            reserved += 2 * len(self._notes)
            visible = max(3, (self.caps.height - reserved) // 2)
            start = max(0, min(current - visible // 2, len(choices) - visible))
            for row in range(start, min(len(choices), start + visible)):
                key, title, detail = choices[row]
                pointer = ("▸" if self.caps.unicode else ">") if row == current else " "
                mark = "" if toggles is None else ("[x] " if toggles[key] else "[ ] ")
                item = f" {pointer} {mark}{title}"
                self.write(style(self.caps, item, "cyan", "bold") if row == current else item)
                if detail:
                    self.write("     " + truncate(detail, self.caps.width - 5))
            toggle_hint = " · Space toggles" if toggles is not None else ""
            self.write(f" Arrows move{toggle_hint} · Enter continues · Esc goes back · Q quits")
            keypress = self._get_key(None)
            if keypress == "up":
                current = max(0, current - 1)
            elif keypress == "down":
                current = min(len(choices) - 1, current + 1)
            elif keypress == "space" and toggles is not None:
                key = choices[current][0]
                toggles[key] = not toggles[key]
            elif keypress in {"enter", "space"}:
                return current
            elif keypress == "q":
                raise Cancelled
            elif keypress == "escape":
                if self._in_wizard:
                    raise _Back
                raise Cancelled

    def choose(self, question: str, options: Sequence[tuple[str, str, str]], default: str) -> str:
        index = next((row for row, (key, _, _) in enumerate(options) if default == key), 0)
        return options[self._keyboard_choice(question, options, index)][0]

    def toggles(
        self, items: list[Toggle], *, redraw: Callable[[], None] | None = None
    ) -> dict[str, bool]:
        values = {item.key: item.value for item in items}
        if items:
            self._keyboard_choice(
                "Choose what you want to keep",
                [(item.key, item.label, item.detail) for item in items],
                0,
                values,
            )
        return values

    def run_install_wizard(self, draft: InstallDraft) -> InstallSelection | None:
        self._in_wizard = True
        step = 0
        pages = (self._music, self._programs, self._extras, self._ai_apps)
        try:
            while True:
                try:
                    if step < len(pages):
                        pages[step](draft)
                        step += 1
                    else:
                        selected = draft.review()
                        self.screen(STEP_LABELS[-1](), (len(SETUP_STEPS), len(SETUP_STEPS)))
                        self.box(
                            "What will happen",
                            install_summary_rows(
                                selected.plan,
                                selected.options,
                                selected.secrets,
                                draft.prepared.version,
                                detected=draft.detected,
                            ),
                        )
                        self.paragraph(NEVER_TOUCHED, "green")
                        if self.confirm("Install the reviewed setup now?", False, writes=True):
                            return selected
                        step = len(pages) - 1
                except _Back:
                    step = max(0, step - 1)
                except (OSError, AnswersError) as exc:
                    self.status("fail", "Check your choices", str(exc))
                    self.pause()
                    step = min(step, len(pages) - 1)
        finally:
            self._in_wizard = False

    def _music(self, draft: InstallDraft) -> None:
        self._checks = tuple(
            check
            for check in draft.detected.rows
            if check.title in {"Operating system", "Free disk space"}
        )
        self.screen(STEP_LABELS[0](), (1, len(SETUP_STEPS)))
        choices = [
            Toggle(path, path, "", path in draft.options.library_folders, recommended=False)
            for path in draft.music_candidates()
        ]
        if choices:
            selected = self.toggles(choices)
            draft.options.library_folders = [path for path, use in selected.items() if use]
        while True:
            action = self.choose(
                "Where is your music?",
                [
                    ("add", "Add a folder", ", ".join(draft.options.library_folders)),
                    (
                        "recovery",
                        "Choose the recovery folder",
                        draft.options.recovery_folder or "Optional now",
                    ),
                    ("next", "Next: Programs", ""),
                ],
                "next",
            )
            if action == "next":
                return
            if action == "add":
                folder = pasted_path(self.ask("Music folder"))
                if folder:
                    path = Path(folder).expanduser()
                    if not path.is_dir():
                        self.status("warn", "That folder could not be opened", str(path))
                        self.pause()
                    elif str(path) not in draft.options.library_folders:
                        draft.options.library_folders.append(str(path))
            else:
                draft.options.recovery_folder = pasted_path(self.ask(words.HOME_RECOVERY())) or None

    def _programs(self, draft: InstallDraft) -> None:
        self.screen(STEP_LABELS[1](), (2, len(SETUP_STEPS)))
        options = draft.options
        options.program_route = self.choose(
            words.INSTALLER_ROUTE_INFO(),
            route_choices(),
            options.program_route,
        )
        for tool in TOOLS:
            title = tool_title(tool.name)
            detected = draft.detected
            if (
                tool.name == "ffmpeg"
                and program_archive(tool.name, detected.platform, detected.machine) is None
            ):
                title += " · " + no_archive_message(detected.platform)
            choices, default = program_choices(tool, draft)
            choices.append(
                ("download", "Open the official download page", DOWNLOAD_PAGES[tool.name])
            )
            while True:
                action = self.choose(title, choices, default)
                if action == "download":
                    if draft.env.sandbox is None:
                        webbrowser.open(DOWNLOAD_PAGES[tool.name])
                    continue
                path = (
                    pasted_path(self.ask(f"Path of {tool.executable}"))
                    if action == "path"
                    else None
                )
                if action == "path" and not path:
                    continue
                options.tools[tool.name] = ToolChoice(action, path)
                break
        links = program_links()
        while True:
            choice = self.choose(
                "Optional programs",
                [
                    (str(index), name, f"{detail} {url}")
                    for index, (name, detail, url) in enumerate(links)
                ]
                + [("next", "Next: Extras", "")],
                "next",
            )
            if choice == "next":
                return
            if draft.env.sandbox is None:
                webbrowser.open(links[int(choice)][2])

    def _extras(self, draft: InstallDraft) -> None:
        self.screen(STEP_LABELS[2](), (3, len(SETUP_STEPS)))
        options = draft.options
        extras = [
            ("desktop", words.INSTALLER_DESKTOP(), "Open the workbench to scan and review."),
            ("cli", words.INSTALLER_CLI(), "Use BeatNeat in a terminal."),
            ("add_to_path", words.INSTALLER_ADD_COMMAND(), ""),
            ("start_menu_shortcut", words.INSTALLER_SHORTCUT(), ""),
            ("desktop_shortcut", words.INSTALLER_DESKTOP_SHORTCUT(), ""),
            ("use_server", words.INSTALLER_SERVER_USE(), words.INSTALLER_SERVER_DETAIL()),
            ("online_lookups", "Online lookups", "Fingerprints and short searches only."),
        ]
        flags = [
            Toggle(key, title, detail, bool(getattr(options, key))) for key, title, detail in extras
        ]
        toggles = flags + [
            Toggle(
                addon.key,
                addon_title(addon.key),
                addon.setup_text,
                addon.key in options.extras(),
                False,
            )
            for addon in ADDONS
        ]
        first = not options.use_server
        selected = self.toggles(toggles)
        for flag in flags:
            setattr(options, flag.key, selected[flag.key])
        choose_sign_in(self, options, first=first)
        options.set_extras([addon.key for addon in ADDONS if selected[addon.key]])
        if options.speech:
            options.speech_model = self.choose(
                "Which speech model?",
                [(name, name, size) for name, size in SPEECH_MODELS.items()],
                options.speech_model,
            )
            options.speech_model_download = self.confirm(
                "Download the speech model now?", options.speech_model_download
            )
        if not draft.env.offline and self.confirm(words.INSTALLER_FIND_PROMPT(), False):
            servers = discover_plex(draft.env)
            if servers:
                options.plex_server_url = (
                    self.choose(
                        "Use a discovered Plex server?",
                        [(server.address, server.name, server.address) for server in servers]
                        + [("", "Enter a different address", "")],
                        options.plex_server_url or "",
                    )
                    or None
                )
            else:
                self.status("info", "No Plex server answered", "Enter an address or continue.")
        options.plex_server_url = (
            self.ask(words.SETUP_PLEX_ADDRESS(), options.plex_server_url or "") or None
        )
        options.musicbrainz_mirror_url = (
            self.ask("MusicBrainz mirror address", options.musicbrainz_mirror_url or "") or None
        )

    def _ai_apps(self, draft: InstallDraft) -> None:
        self.screen(STEP_LABELS[3](), (4, len(SETUP_STEPS)))
        self._notes = ai_app_notes(draft.detected)
        if not draft.detected.ai_apps:
            self.choose(
                ai_app_texts.LIST_TITLE, [("next", words.INSTALLER_NEXT_REVIEW(), "")], "next"
            )
            return
        choose_ai_apps(self, draft.options, draft.detected)

    def run_install_progress(
        self, run: Callable[[], TransactionResult], control: InstallControl, log: OperationLog
    ) -> TransactionResult:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="setup") as worker:
            pending = worker.submit(run)
            tick = 0
            expanded_log = True
            try:
                while not pending.done():
                    state = control.snapshot()
                    # A Unix package manager may ask for sudo on the same terminal.
                    if state.detail.startswith("installing ") and state.detail.endswith(
                        (" with apt", " with dnf", " with pacman", " with brew")
                    ):
                        time.sleep(0.15)
                        continue
                    tail = list(log.iter_lines())[-2:] if expanded_log else []
                    self.out.write(clear_screen(self.caps))
                    self.lines(render_progress(self.caps, state, tail, tick=tick))
                    key = self._get_key(0.15)
                    if key == "p":
                        control.pause_or_continue()
                    elif key in {"s", "q"}:
                        control.stop()
                    elif key == "l":
                        expanded_log = not expanded_log
                    tick += 1
            except KeyboardInterrupt:
                control.stop()
                self.write("Stopping safely and putting setup changes back…")
            return pending.result()

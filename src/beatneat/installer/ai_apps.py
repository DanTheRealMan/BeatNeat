"""The AI apps on this computer and their connection to BeatNeat (0.8.67).

Setup, the desktop's Settings and Uninstall all work through this module, so each can remove what
another made. What an app has in its own settings is the only record: BeatNeat keeps no list that
could differ from it.

* **Finding** reads files and looks for programs. It never starts an app's command, since ``claude
  mcp get`` would start BeatNeat's server to test it.
* **Connecting** uses the app's own command where it has a documented one (Claude Code, Codex).
  Otherwise, and for an entry with options of its own, it changes that entry in the app's file
  (ai_app_files.py).
* **A file that can't be read is left alone.** The app is then ``blocked``.
* An entry counts as BeatNeat's when it starts the full tool server, whatever its name: BeatNeat's
  own command, or a launcher that setup installed. The playback-only server is another thing and is
  never touched, nor is another program with a similar name.
* **Undo** (:meth:`AiApps.restore`) puts back each file's entries with their options. An entry that
  somebody changed meanwhile stays as it is now.

Standard library only: setup runs it before BeatNeat's packages exist.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from itertools import chain, count
from pathlib import Path
from typing import Any, Final, Literal

from .ai_app_files import (
    Changes,
    ExchangeUnavailable,
    Format,
    LeftAlone,
    Plan,
    RecoveryRequired,
    UnreadableSettings,
    change_servers,
    read_servers,
)
from .environment import CommandResult
from .layout import InstallLayout

type State = Literal["found", "connected", "blocked"]
type Runner = Callable[[Sequence[str | Path]], CommandResult]
# Each settings file of an app, and BeatNeat's entries in it.
type Entries = dict[str, dict[str, dict[str, Any]]]
type Remember = Callable[[str, dict[str, dict[str, Any]], str | None], None]

ENTRY_NAME: Final = "beatneat"
_PROGRAM: Final = re.compile(
    r"(?:beatneat|mp3[-_]cleaner)(?:\.exe|\.cmd|\.bat|\.py)?", re.IGNORECASE
)
_PYTHON: Final = re.compile(r"(?:py|pythonw?(?:\d+(?:\.\d+)?)?)(?:\.exe)?", re.IGNORECASE)
_OTHER_SERVERS: Final = frozenset({"--playback-only", "--client"})
# What an app writes into every entry by itself.
_PLAIN: Final = frozenset({"command", "args", "type"})
# They can hold passwords, so setup's record of what it changed names them without their content.
_PRIVATE: Final = ("env", "headers")


@dataclass(frozen=True, slots=True)
class AiApp:
    """One app: its name, and what the person does once after connecting it."""

    key: str
    name: str
    after: str
    done: str
    # How the person removes the entry when BeatNeat can't.
    by_hand: str


APPS: Final[tuple[AiApp, ...]] = (
    AiApp(
        "claude_code",
        "Claude Code",
        "Afterwards: start a new session in it.",
        "Claude Code is connected. Start a new session in it.",
        "In a terminal, run claude mcp remove {entry}.",
    ),
    AiApp(
        "claude_app",
        "Claude app",
        "Afterwards: quit it completely, then open it again.",
        "The Claude app is connected. Quit it completely, also beside the clock, then open it "
        "again.",
        "In the Claude app, open Settings > Developer > Edit Config and delete the entry {entry}.",
    ),
    AiApp(
        "codex",
        "Codex and the ChatGPT app",
        "Afterwards: restart the one you use.",
        "Codex and the ChatGPT app are connected. Restart the one you use.",
        "In a terminal, run codex mcp remove {entry}.",
    ),
    AiApp(
        "grok_build",
        "Grok Build",
        "Called Cursor until November 2026. Afterwards: restart it.",
        "Grok Build is connected. Restart it.",
        "Delete the entry {entry} in the file .cursor/mcp.json in your user folder.",
    ),
    AiApp(
        "antigravity",
        "Antigravity",
        "Afterwards: restart it.",
        "Antigravity is connected. Restart it.",
        "In Antigravity, open Customizations > Installed and delete {entry} under MCP Servers.",
    ),
)
APP: Final[Mapping[str, AiApp]] = {app.key: app for app in APPS}


@dataclass(frozen=True, slots=True)
class Change:
    """How connecting or disconnecting one app ended. ``message`` explains a failure."""

    ok: bool
    message: str = ""
    conflict: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class CommandRenewal:
    """One preview. No environment variables, private options or serialized record."""

    key: str
    path: Path
    name: str
    before: tuple[str, ...]
    after: tuple[str, ...]
    summary: str


def _earlier_program(parts: list[str]) -> int | None:
    """Find an earlier full-server command even when it needs a manual update."""
    if not _invocation(parts):
        return None
    index = 0
    if _name(parts[0]).casefold() in {"uv", "uv.exe"}:
        index = 4 if parts[1] == "--directory" else 2
    program = _name(parts[index])
    if _PYTHON.fullmatch(program):
        return index if parts[index + 1 : index + 3] == ["-m", "mp3_cleaner"] else None
    return index if program.casefold().startswith(("mp3-cleaner", "mp3_cleaner")) else None


def _renewal(key: str, path: Path, servers: Mapping[str, Any]) -> CommandRenewal | None:
    """Recognize one plain full-server invocation. Never infer identity from its label."""
    names = _ours(servers)
    if len(names) != 1 or _uncertain(servers):
        return None
    name = names[0]
    parts = _command(servers[name])
    if not parts:
        return None
    invocation = _invocation(parts)
    if not invocation or not _plain_arguments(invocation[1]):
        return None
    index = _earlier_program(parts)
    if index is None:
        return None
    before = tuple(parts)
    program = parts[index]
    if _PYTHON.fullmatch(_name(program)):
        parts[index + 2] = "beatneat"
        summary = "Change -m mp3_cleaner to -m beatneat."
    elif re.fullmatch(r"mp3-cleaner(?:\.exe|\.cmd)?", _name(program), re.IGNORECASE):
        old = _name(program)
        new = "beatneat" + Path(old).suffix
        if old != program:
            source = Path(program)
            if (
                source.name != old
                or not source.is_absolute()
                or program.startswith(("//", "\\\\"))
                or ".." in source.parts
            ):
                return None
            target = source.with_name(new)
            if not target.is_file() or target.is_symlink() or target.is_junction():
                return None
        parts[index] = program[: -len(old)] + new
        summary = f"Change {old} to {new}."
    else:
        return None
    return CommandRenewal(key, path, name, before, tuple(parts), summary)


def starts_beatneat(entry: object) -> bool:
    """Only a full server command, or setup's launcher in a marked installation."""

    parts = _command(entry)
    return bool(parts and _invocation(parts))


def _command(entry: object) -> list[str] | None:
    """What an entry starts, with its arguments."""

    if not isinstance(entry, Mapping):
        return None
    command, arguments = entry.get("command"), entry.get("args") or ()
    if (
        not isinstance(command, str)
        or not isinstance(arguments, list | tuple)
        or not all(isinstance(part, str) for part in arguments)
    ):
        return None
    return [command, *arguments]


def _name(part: str) -> str:
    return re.split(r"[\\/]", part)[-1]


def _invocation(parts: list[str]) -> tuple[str, list[str]] | None:
    """The program or installed launcher to which this connection belongs, and its options."""

    if _OTHER_SERVERS.intersection(parts):
        return None
    program, args = parts[0], parts[1:]
    if _name(program).casefold() in {"uv", "uv.exe"}:
        if args[:1] == ["--directory"]:
            args = args[2:]
        if len(args) < 2 or args[0] != "run":
            return None
        program, args = args[1], args[2:]
    if _PYTHON.fullmatch(_name(program)):
        if args[:4] in (
            ["-m", "beatneat", "automation", "mcp"],
            ["-m", "mp3_cleaner", "automation", "mcp"],
        ):
            return program, args[4:]
        if len(args) >= 2 and args[1] == "mcp" and _installed_by_setup(args[0]):
            return args[0], args[2:]
    elif _PROGRAM.fullmatch(_name(program)) and args[:2] == ["automation", "mcp"]:
        return program, args[2:]
    return None


def _installed_by_setup(launcher: str) -> bool:
    """The marker survives a missing launcher during Repair. Never read a script to identify it."""

    path = Path(launcher)
    if not path.is_absolute() or launcher.startswith(("//", "\\\\")) or ".." in path.parts:
        return False
    layout = InstallLayout(path.parent.parent)
    if path != layout.bin / "launcher.py":
        return False
    try:
        return layout.marker.is_file() and not any(
            part.is_symlink() or part.is_junction()
            for part in (layout.root, layout.marker, layout.bin, path)
        )
    except (OSError, ValueError):
        return False


def _uncertain(servers: Mapping[str, Any]) -> bool:
    """A launcher or wrapper that looks relevant but cannot be attributed to this program."""

    for entry in servers.values():
        parts = _command(entry)
        if not parts or _OTHER_SERVERS.intersection(parts) or _invocation(parts):
            continue
        if any(
            (_name(word).casefold() == "launcher.py" and parts[i + 1 : i + 2] == ["mcp"])
            or (_PROGRAM.fullmatch(_name(word)) and parts[i + 1 : i + 3] == ["automation", "mcp"])
            for i, word in enumerate(parts)
        ):
            return True
    return False


class AiApps:
    """The AI apps of one person on one computer."""

    def __init__(
        self,
        *,
        home: Path,
        roaming: Path,
        run: Runner,
        local: Path | None = None,
        platform: str = sys.platform,
        environ: Mapping[str, str] | None = None,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._home, self._roaming, self._local = home, roaming, local
        self._run, self._which, self._platform = run, which, platform
        self._environ = os.environ if environ is None else environ

    # -- finding --------------------------------------------------------------------------------
    def look(self) -> dict[str, State]:
        """The apps on this computer in their fixed order, and whether each is connected."""

        return {app.key: self._state(app.key) for app in APPS if self._present(app.key)}

    def look_for_review(self) -> tuple[dict[str, State], dict[str, CommandRenewal | None]]:
        """Collect each connected app's earlier command, or None for manual review, in one pass."""
        earlier: dict[str, CommandRenewal | None] = {}
        states = {app.key: self._state(app.key, earlier) for app in APPS if self._present(app.key)}
        return states, earlier

    def entries(self, key: str) -> Entries:
        """BeatNeat's entries in each settings file of an app that can be read, for setup's record
        and its Undo. What may be private in them is only named (``_left_out``)."""

        found: Entries = {}
        for path in self._files(key):
            with suppress(UnreadableSettings):
                servers = self._servers(key, path)
                found[str(path)] = {name: _record(servers[name]) for name in _ours(servers)}
        return found

    def names(self, key: str, *, only_in: Path | None = None) -> list[str]:
        """The names of BeatNeat's entries in one app."""

        found: dict[str, None] = {}
        for path in self._files(key):
            with suppress(UnreadableSettings):
                found |= dict.fromkeys(_ours(self._servers(key, path), only_in))
        return list(found)

    def connected_to(self, folder: Path) -> list[str]:
        """The apps that start the program in this folder."""

        return [app.key for app in APPS if self.names(app.key, only_in=folder)]

    def earlier_command(self, key: str) -> CommandRenewal | None:
        """Preview exactly one entry in one file. Multiple copies need a manual review."""
        files = self._files(key)
        if len(files) != 1:
            return None
        path = files[0]
        return _renewal(key, path, self._servers(key, path))

    def renew_command(self, preview: CommandRenewal) -> Change:
        """Update the reviewed invocation in place, rechecking on each atomic retry."""
        key = preview.key

        def plan(servers: Mapping[str, Any]) -> Changes:
            if (
                self._files(key) != [preview.path]
                or _renewal(key, preview.path, servers) != preview
            ):
                raise LeftAlone("the command changed after the preview")
            return {preview.name: _entry(preview.after)}

        try:
            if self.earlier_command(key) != preview:
                raise LeftAlone("the command changed after the preview")
            change_servers(_format(key), preview.path, plan)
        except (OSError, ValueError) as error:
            return Change(False, f"{APP[key].name}: {_why(error)}")
        return Change(True, f"Restart {APP[key].name} to use the new command.")

    def _state(self, key: str, earlier: dict[str, CommandRenewal | None] | None = None) -> State:
        try:
            paths = self._files(key)
            files = [self._servers(key, path) for path in paths]
        except UnreadableSettings:
            return "blocked"
        if any(map(_uncertain, files)):
            return "blocked"
        # Every copy of its settings the app may read has to have the entry.
        if not files or not all(map(_ours, files)):
            return "found"
        if earlier is not None and any(
            _earlier_program(parts) is not None
            for servers in files
            for entry in servers.values()
            if (parts := _command(entry))
        ):
            earlier[key] = None
            if len(files) == 1:
                with suppress(OSError, ValueError):
                    earlier[key] = _renewal(key, paths[0], files[0])
        return "connected"

    def _present(self, key: str) -> bool:
        if key == "claude_code":
            return self._program(key) is not None
        if key == "codex":
            return self._program(key) is not None or self._codex_home().is_dir()
        if key == "grok_build":
            return (self._home / ".cursor").is_dir()
        if key == "antigravity":
            folders = ("config", "antigravity", "antigravity-cli")
            return self._which("agy") is not None or any(
                (self._home / ".gemini" / name).is_dir() for name in folders
            )
        return bool(self._files(key))

    def _program(self, key: str) -> str | None:
        """The app's own command, by its real path: a link would hold a handle per start."""

        name = {"claude_code": "claude", "codex": "codex"}.get(key)
        found = self._which(name) if name else None
        if found is None:
            return None
        with suppress(OSError, ValueError):
            return os.path.realpath(found)
        return found

    def _codex_home(self) -> Path:
        chosen = self._environ.get("CODEX_HOME")
        return Path(chosen) if chosen else self._home / ".codex"

    def _files(self, key: str) -> list[Path]:
        if key == "claude_code":
            chosen = self._environ.get("CLAUDE_CONFIG_DIR")
            return [(Path(chosen) if chosen else self._home) / ".claude.json"]
        if key == "codex":
            return [self._codex_home() / "config.toml"]
        if key == "grok_build":
            return [self._home / ".cursor" / "mcp.json"]
        if key == "antigravity":
            return [self._home / ".gemini" / "config" / "mcp_config.json"]
        name = "claude_desktop_config.json"
        if self._platform == "darwin":
            folders = [self._home / "Library" / "Application Support" / "Claude"]
        elif self._platform == "win32":
            folders = [self._roaming / "Claude"]
            if self._local is not None:
                # The app from the Microsoft Store reads its own copy of the roaming folder.
                with suppress(OSError):
                    folders += sorted(
                        (self._local / "Packages").glob("Claude_*/LocalCache/Roaming/Claude")
                    )
        else:
            folders = [self._home / ".config" / "Claude"]
        return [folder / name for folder in folders if folder.is_dir()]

    @staticmethod
    def _servers(key: str, path: Path) -> dict[str, Any]:
        return read_servers(_format(key), path)

    # -- changing -------------------------------------------------------------------------------
    def connect(
        self,
        key: str,
        command: Sequence[str],
        *,
        only_in: Path | None = None,
        remember: Remember | None = None,
    ) -> Change:
        """Let the app start BeatNeat's tool server with ``command``. A connection it has already
        keeps its name, since the app's permission rules can refer to it, and its own options.
        ``only_in``: renew just the entries that start the program in this folder (Repair leaves
        another copy's alone)."""

        entry = _entry(command)
        if not starts_beatneat(entry):
            return Change(
                False,
                f"{APP[key].name}: BeatNeat couldn't verify the command and left the file alone.",
            )

        def plan(servers: Mapping[str, Any]) -> Changes:
            ours = _ours(servers, only_in)
            if only_in is not None:
                # Repair can reconnect a moved launcher. It cannot consent to
                # replacing an earlier command, including on a file retry.
                if not ours:
                    raise LeftAlone("the connection to this installation changed")
                if any(
                    _earlier_program(parts) is not None
                    for name in ours
                    if (parts := _command(servers[name]))
                ):
                    raise LeftAlone("choose Review earlier commands in AI apps first")
            return dict.fromkeys(ours) | {ours[0] if ours else _free_name(servers): entry}

        def done(servers: Mapping[str, Any]) -> bool:
            found = _ours(servers, only_in)
            return bool(found) and all(_command(servers[name]) == [*command] for name in found)

        return self._change(key, plan, done, remember)

    def disconnect(
        self, key: str, *, only_in: Path | None = None, remember: Remember | None = None
    ) -> Change:
        """Remove BeatNeat from the app's tools. ``only_in``: just the entries that start the
        program in this folder (Uninstall leaves another copy's connection alone)."""

        return self._change(
            key,
            lambda servers: dict.fromkeys(_ours(servers, only_in)),
            lambda servers: not _ours(servers, only_in),
            remember,
        )

    def restore(
        self,
        key: str,
        before: Entries,
        *,
        wrote: Sequence[str] | None = None,
        written: Mapping[str, str] | None = None,
    ) -> Change:
        """Undo only the entries in setup's record, never a later alias or a reassigned name."""

        app = APP[key]
        conflicts: dict[str, list[str]] = {}
        missing: dict[str, set[str]] = {}

        def back(path: Path) -> Plan:
            file = str(path)
            wanted = before[file]
            # Older records did not name newly added entries. Never search for a command
            # under arbitrary aliases. A known prior name or the default is the only candidate.
            added = written.get(file) if written is not None else next(iter(wanted), ENTRY_NAME)

            def plan(servers: Mapping[str, Any]) -> Changes:
                conflicts[file], missing[file] = [], set()
                changes: dict[str, Mapping[str, Any] | None] = {}
                if wrote and added is not None and added not in wanted and added in servers:
                    if _command(servers[added]) == list(wrote) and not _options(servers[added]):
                        changes[added] = None
                    else:
                        conflicts[file].append(f"{added} changed")
                for name, entry in wanted.items():
                    command = _command(entry)
                    if not command:
                        conflicts[file].append(f"{name} needs its private arguments")
                    elif name not in servers:
                        changes[name] = {k: v for k, v in entry.items() if k != _LEFT_OUT}
                        missing[file].update(_lost(entry))
                    elif _command(servers[name]) == command:
                        continue  # already back, including after an earlier retry
                    elif name == added and wrote and _command(servers[name]) == list(wrote):
                        changes[name] = _entry(command)
                    else:
                        conflicts[file].append(f"{name} changed")
                return changes

            return plan

        files = {str(path): path for path in self._files(key)}
        for file, entries in before.items():
            if file not in files:
                if entries:
                    conflicts[file] = ["the settings folder is missing"]
                continue
            try:
                change_servers(_format(key), files[file], back(files[file]))
            except ExchangeUnavailable as error:
                return Change(
                    False, f"{app.name}: {_why(error)} {_manual(app, files[file], bool(entries))}"
                )
            except (OSError, ValueError) as error:
                return Change(False, f"{app.name}: {_why(error)}")
        problems = [
            f"{file} ({', '.join(reasons)})" for file, reasons in conflicts.items() if reasons
        ]
        if problems:
            return Change(
                False,
                f"{app.name}: setup could not restore {', '.join(problems)}. "
                "Review those entries in the app.",
                conflict=True,
            )
        lost = sorted({option for fields in missing.values() for option in fields})
        if lost:
            return Change(
                True,
                f"{app.name} is connected again. Setup keeps no copy of what can be private in an "
                f"entry: add {', '.join(lost)} to it again.",
            )
        return Change(True)

    def _change(
        self,
        key: str,
        plan: Plan,
        done: Callable[[Mapping[str, Any]], bool],
        remember: Remember | None,
    ) -> Change:
        def checked(servers: Mapping[str, Any], path: Path) -> Changes:
            if _uncertain(servers):
                raise LeftAlone(
                    "BeatNeat could not verify the server command and left the file alone"
                )
            changes = {} if done(servers) else plan(servers)
            if remember is not None:
                # The app may have claimed a name since the first read. Checkpoint the
                # actual plan for every retry, before changing this file or invoking the app.
                before = {n: _record(servers[n]) for n in changes if n in servers}
                written = next((n for n, fields in changes.items() if fields is not None), None)
                remember(str(path), before, written)
            return changes

        app, program, files = APP[key], self._program(key), self._files(key)
        changed = 0
        try:
            for path in files:
                servers = self._servers(key, path)
                changes = checked(servers, path)
                if not changes:
                    continue
                if program is None or any(_options(servers.get(name)) for name in changes):
                    try:
                        change_servers(_format(key), path, partial(checked, path=path))
                    except ExchangeUnavailable as error:
                        adding = any(entry is not None for entry in changes.values())
                        return Change(
                            False, f"{app.name}: {_why(error)} {_manual(app, path, adding)}"
                        )
                elif problem := self._run_changes(key, program, servers, changes):
                    return Change(False, f"{app.name}: {problem}")
                changed += 1
            if not files or not all(done(self._servers(key, path)) for path in files):
                return Change(False, f"{app.name} didn't keep the change in its settings.")
        except (OSError, ValueError) as error:
            rest = " Another settings file of it was changed already." if changed else ""
            return Change(False, f"{app.name}: {_why(error)}{rest}")
        return Change(True)

    def _run_changes(
        self, key: str, program: str, servers: Mapping[str, Any], changes: Changes
    ) -> str | None:
        """Make the changes with the app's own command, one after the other."""

        def run(*arguments: str) -> str | None:
            result = self._run([program, "mcp", *arguments])
            return None if result.ok else result.summary()

        def add(name: str, entry: object) -> str | None:
            return run("add", *scope, name, "--", *(_command(entry) or ()))

        scope = ["--scope", "user"] if key == "claude_code" else []
        removed: list[str] = []
        problem = None
        for name in (name for name in changes if name in servers):
            if problem := run("remove", *scope, name):
                break
            removed.append(name)
        if problem is None:
            for name, entry in changes.items():
                if entry is not None and (problem := add(name, entry)):
                    break
        if problem is None or not removed:
            return problem
        # The entries that were there before come back.
        if any([add(name, servers[name]) for name in removed]):
            return f"{problem} Its earlier connection is gone; connect it again."
        return f"{problem} Its earlier connection was put back."


_LEFT_OUT: Final = "_left_out"


def _format(key: str) -> Format:
    return "toml" if key == "codex" else "json"


def _free_name(servers: Mapping[str, Any]) -> str:
    names = chain((ENTRY_NAME, f"{ENTRY_NAME}-library"), (f"{ENTRY_NAME}-{n}" for n in count(2)))
    return next(name for name in names if name not in servers)


def _ours(servers: Mapping[str, Any], only_in: Path | None = None) -> list[str]:
    """Only the actual server program or installed launcher identifies its folder."""

    names = []
    for name, entry in servers.items():
        parts = _command(entry)
        if parts and (invocation := _invocation(parts)):
            program = Path(os.path.normpath(invocation[0]))
            if only_in is None or program.is_relative_to(only_in):
                names.append(name)
    return names


def _entry(command: Sequence[str]) -> dict[str, Any]:
    return {"command": str(command[0]), "args": [str(part) for part in command[1:]]}


def _options(entry: object) -> bool:
    """Whether an entry says more than what it starts."""

    return isinstance(entry, Mapping) and any(
        value not in ({}, [], None) for name, value in entry.items() if name not in _PLAIN
    )


def _record(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Setup may record a known invocation and plain options, never arbitrary arguments."""

    kept: dict[str, Any] = {}
    omitted: set[str] = set()
    parts = _command(entry)
    invocation = _invocation(parts) if parts else None
    if parts and invocation and _plain_arguments(invocation[1]) and "--directory" not in parts:
        kept = _entry(parts)
    else:
        omitted.add("arguments")
    for name, value in entry.items():
        if name in {"command", "args"}:
            continue
        if (
            (name == "type" and value == "stdio")
            or (name in {"enabled", "disabled"} and isinstance(value, bool))
            or (
                name in {"timeout", "startup_timeout_sec", "tool_timeout_sec"}
                and isinstance(value, int)
            )
        ):
            kept[name] = value
        elif name in _PRIVATE:
            if value:
                omitted.add(name)
        else:
            omitted.add("other options")
    return kept | ({_LEFT_OUT: sorted(omitted)} if omitted else {})


def _plain_arguments(args: list[str]) -> bool:
    """Allow only the full server's switches with bounded, non-private values."""

    while args:
        if args[0] == "--foreign-key-check":
            args = args[1:]
            continue
        if len(args) < 2:
            return False
        flag, value = args[:2]
        if not (
            (flag == "--port" and re.fullmatch("[0-9]{1,5}", value) and int(value) <= 65535)
            or (flag == "--host" and value in {"127.0.0.1", "localhost", "::1"})
            or (flag == "--transport" and value in {"stdio", "streamable-http"})
        ):
            return False
        args = args[2:]
    return True


def _lost(entry: Mapping[str, Any]) -> Sequence[str]:
    return entry.get(_LEFT_OUT) or ()


def _manual(app: AiApp, path: Path, adding: bool) -> str:
    if adding and app.key in {"claude_code", "codex"}:
        program = "claude" if app.key == "claude_code" else "codex"
        return f"Connect it by hand with {program} mcp add. See Using BeatNeat with AI."
    action = "add" if adding else "remove"
    return f"Close the app and {action} BeatNeat's tool entry by hand in {path}."


def _why(error: OSError | ValueError) -> str:
    if isinstance(error, RecoveryRequired):
        return str(error.strerror)
    if isinstance(error, OSError):
        reason = error.strerror or type(error).__name__
        return f"its settings file can't be changed ({reason})."
    return "its settings file can't be read."


__all__ = [
    "APP",
    "APPS",
    "ENTRY_NAME",
    "AiApp",
    "AiApps",
    "Change",
    "Entries",
    "Remember",
    "State",
    "starts_beatneat",
]

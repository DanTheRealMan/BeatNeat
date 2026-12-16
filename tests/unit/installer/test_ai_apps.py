"""The AI apps of 0.8.67: found, connected and disconnected without touching anything else."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from beatneat.installer import ai_app_files
from beatneat.installer.ai_apps import APPS, AiApps, Change, starts_beatneat
from beatneat.installer.environment import CommandResult
from beatneat.installer.layout import InstallLayout

COMMAND = [
    "C:\\Programs\\beatneat-app\\beatneat.exe",
    "automation",
    "mcp",
]
_OTHER = {"command": "npx", "args": ["-y", "music"], "env": {"TOKEN": "synthetic"}}


class _Computer:
    """One person's folders, and stand-ins for the apps' own commands."""

    def __init__(self, root: Path) -> None:
        self.home, self.roaming, self.local = root / "home", root / "roaming", root / "local"
        for folder in (self.home, self.roaming, self.local):
            folder.mkdir()
        self.programs: set[str] = set()
        self.ran: list[list[str]] = []
        self.refuses = False
        self.forgets = False

    def apps(self, platform: str = "win32") -> AiApps:
        return AiApps(
            home=self.home,
            roaming=self.roaming,
            local=self.local,
            run=self.run,
            platform=platform,
            environ={},
            which=lambda name: name if name in self.programs else None,
        )

    def run(self, argv: Sequence[str | Path]) -> CommandResult:
        parts = [str(part) for part in argv]
        name = Path(parts[0]).name
        self.ran.append([name, *parts[1:]])
        if self.refuses:
            return CommandResult(tuple(parts), 1, "", "not signed in")
        if self.forgets:
            return CommandResult(tuple(parts), 0)
        rest = [part for part in parts[2:] if part not in {"--scope", "user"}]
        path = self.home / (".claude.json" if name == "claude" else ".codex/config.toml")
        path.parent.mkdir(exist_ok=True)
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        field = "mcpServers" if name == "claude" else "mcp_servers"
        document = (json.loads(text or "{}") if name == "claude" else tomllib.loads(text)) or {}
        servers = document.setdefault(field, {})
        if rest[0] == "remove":
            if servers.pop(rest[1], None) is None:
                return CommandResult(tuple(parts), 1, "", "no such server")
        elif rest[1] in servers:
            return CommandResult(tuple(parts), 1, "", "already exists")
        else:
            servers[rest[1]] = {"command": rest[3], "args": rest[4:]}
        if name == "claude":
            path.write_text(json.dumps(document), encoding="utf-8")
        else:
            lines = [
                f"{key} = {json.dumps(value)}" for key, value in document.items() if key != field
            ]
            for server, entry in servers.items():
                lines += [f"[{field}.{server}]", f"command = {json.dumps(entry['command'])}"]
                lines += [f"args = {json.dumps(entry['args'])}"]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return CommandResult(tuple(parts), 0)


@pytest.fixture
def computer(tmp_path: Path) -> _Computer:
    return _Computer(tmp_path)


@pytest.mark.parametrize(
    "program,prefix",
    [
        ("mp3-cleaner", []),
        ("python", ["-m", "mp3_cleaner"]),
        ("uv", ["run", "mp3-cleaner"]),
        ("uv", ["--directory", "my project", "run", "python", "-m", "mp3_cleaner"]),
    ],
)
def test_renewal_changes_only_a_confirmed_full_server_command(
    computer: _Computer, program: str, prefix: list[str]
) -> None:
    path = _file(computer, "claude_app")
    original = {
        "command": program,
        "args": [*prefix, "automation", "mcp", "--port", "19321"],
        "enabled": False,
        "env": {"OTHER": "personal"},
    }
    playback = {"command": "mp3-cleaner", "args": ["automation", "mcp", "--playback-only"]}
    document = {"mcpServers": {"my library": original, "listen": playback, "third": _OTHER}}
    before = json.dumps(document)
    path.write_text(before, encoding="utf-8")
    apps = computer.apps()
    proposed = apps.earlier_command("claude_app")
    assert proposed is not None and path.read_text(encoding="utf-8") == before
    assert "personal" not in repr(proposed) and "personal" not in proposed.summary
    assert apps.renew_command(proposed).ok
    original["command"] = "beatneat" if program == "mp3-cleaner" else program
    if prefix:
        original["args"][len(prefix) - 1] = "beatneat"
    assert json.loads(path.read_text(encoding="utf-8")) == document
    assert apps.earlier_command("claude_app") is None
    assert computer.ran == []


def test_renewal_refuses_a_changed_or_ambiguous_entry(computer: _Computer) -> None:
    path = _file(computer, "codex")
    entry = 'command = "mp3-cleaner"\nargs = ["automation", "mcp"]\n'
    before = "[mcp_servers.personal]\n" + entry
    path.write_text(before, encoding="utf-8")
    apps = computer.apps()
    proposed = apps.earlier_command("codex")
    assert proposed is not None
    for changed in (
        before.replace("personal", "another"),
        before + "[mcp_servers.second]\n" + entry,
        before.replace('"mcp"', '"mcp", "--client", "other"'),
        before.replace('"mcp"', '"mcp", "--unknown", "private"'),
    ):
        path.write_text(changed, encoding="utf-8")
        assert not apps.renew_command(proposed).ok
        assert path.read_text(encoding="utf-8") == changed
    path.write_text(before, encoding="utf-8")
    assert apps.renew_command(proposed).ok
    assert path.read_text(encoding="utf-8") == before.replace("mp3-cleaner", "beatneat")


def test_the_background_look_carries_earlier_commands_without_rereading(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(computer, "claude_app")
    entry = {"command": "python", "args": ["-m", "mp3_cleaner", "automation", "mcp"]}
    path.write_text(json.dumps({"mcpServers": {"mine": entry}}), encoding="utf-8")
    apps = computer.apps()
    reads = []
    read = apps._servers

    def counted(key: str, location: Path) -> dict[str, Any]:
        reads.append(location)
        return read(key, location)

    monkeypatch.setattr(apps, "_servers", counted)
    states, earlier = apps.look_for_review()
    assert reads == [path]
    assert states == {"claude_app": "connected"}
    assert earlier["claude_app"] is not None
    assert earlier["claude_app"].before == ("python", *entry["args"])
    path.write_text(json.dumps({"mcpServers": {"one": entry, "two": entry}}), encoding="utf-8")
    assert apps.look_for_review()[1] == {"claude_app": None}


def test_review_requires_an_existing_sibling_and_keeps_a_racing_save(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(computer, "claude_app")
    program = computer.home / "mp3-cleaner.exe"
    program.touch()
    entry = {"command": str(program), "args": ["automation", "mcp"]}
    path.write_text(json.dumps({"mcpServers": {"mine": entry}}), encoding="utf-8")
    apps = computer.apps()
    assert apps.earlier_command("claude_app") is None
    program.with_name("beatneat.exe").touch()
    proposed = apps.earlier_command("claude_app")
    assert proposed is not None and proposed.after[0] == str(program.with_name("beatneat.exe"))
    changed = json.dumps({"mcpServers": {"mine": _OTHER}})
    exchange = ai_app_files._exchange

    def meanwhile(staged: Path, target: Path) -> bool:
        path.write_text(changed, encoding="utf-8")
        return exchange(staged, target)

    monkeypatch.setattr(ai_app_files, "_exchange", meanwhile)
    assert not apps.renew_command(proposed).ok
    assert path.read_text(encoding="utf-8") == changed


def _file(computer: _Computer, key: str) -> Path:
    path = {
        "claude_app": computer.roaming / "Claude/claude_desktop_config.json",
        "grok_build": computer.home / ".cursor/mcp.json",
        "antigravity": computer.home / ".gemini/config/mcp_config.json",
        "codex": computer.home / ".codex/config.toml",
        "claude_code": computer.home / ".claude.json",
    }[key]
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_only_the_apps_of_this_computer_are_listed_in_one_order(computer: _Computer) -> None:
    assert computer.apps().look() == {}
    for key in ("antigravity", "codex", "claude_app", "grok_build"):
        _file(computer, key)
    computer.programs = {"claude"}
    assert list(computer.apps().look()) == [app.key for app in APPS]
    assert set(computer.apps().look().values()) == {"found"}
    assert computer.ran == []  # looking starts no app


@pytest.mark.parametrize(
    ("entry", "ours"),
    [
        ({"command": COMMAND[0], "args": COMMAND[1:]}, True),
        (
            {
                "command": "uv",
                "args": ["--directory", "D:/mp3-cleaner", "run", "beatneat", "automation", "mcp"],
            },
            True,
        ),
        ({"command": "/opt/mp3-cleaner", "args": ["automation", "mcp", "--port", "8766"]}, True),
        ({"command": "beatneat", "args": ["automation", "mcp", "--playback-only"]}, False),
        ({"command": "beatneat", "args": ["automation", "mcp", "--client"]}, False),
        ({"command": "beatneat", "args": ["automation", "api"]}, False),
        ({"command": "other", "args": ["automation", "mcp"]}, False),
        ({"url": "https://beatneat.example"}, False),
        ({"command": "beatneat", "args": "automation mcp"}, False),
        (None, False),
    ],
)
def test_an_entry_is_known_by_what_it_starts(entry: Any, ours: bool) -> None:
    assert starts_beatneat(entry) is ours


@pytest.mark.parametrize("key", ["claude_app", "grok_build", "antigravity"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_json_file_keeps_everything_else(computer: _Computer, key: str, newline: str) -> None:
    path = _file(computer, key)
    before = {"theme": "dark", "mcpServers": {"music": _OTHER}, "größe": [1, 2.5, None]}
    text = json.dumps(before, indent=4, ensure_ascii=False).replace("\n", newline) + newline
    path.write_bytes(text.encode("utf-8"))
    apps = computer.apps()
    assert apps.look() == {key: "found"}
    assert apps.connect(key, COMMAND).ok and apps.look() == {key: "connected"}
    connected = json.loads(path.read_text(encoding="utf-8"))
    assert connected["mcpServers"].pop("beatneat") == {"command": COMMAND[0], "args": COMMAND[1:]}
    assert connected == before
    written = path.read_bytes()
    assert apps.connect(key, COMMAND).ok and path.read_bytes() == written
    assert apps.disconnect(key).ok and path.read_bytes() == text.encode("utf-8")
    assert list(path.parent.iterdir()) == [path] and computer.ran == []


def test_a_first_connection_makes_the_file_and_the_last_one_leaves_it_empty(
    computer: _Computer,
) -> None:
    path = _file(computer, "claude_app")
    apps = computer.apps()
    assert apps.connect("claude_app", COMMAND).ok and path.is_file()
    assert apps.disconnect("claude_app").ok
    assert json.loads(path.read_text(encoding="utf-8")) == {"mcpServers": {}}


def test_both_copies_of_the_claude_apps_settings_get_the_entry(computer: _Computer) -> None:
    store = computer.local / "Packages/Claude_abc/LocalCache/Roaming/Claude"
    store.mkdir(parents=True)
    path = _file(computer, "claude_app")
    apps = computer.apps()
    assert apps.connect("claude_app", COMMAND).ok
    assert path.is_file() and (store / path.name).is_file()
    path.write_text("{}", encoding="utf-8")
    assert apps.look() == {"claude_app": "found"}


@pytest.mark.parametrize(
    "content",
    [b"{", b"[]", b'{"mcpServers": []}', b'{"a": 1, "a": 2}', b"\xff\xfe{}", b"// note\n{}"],
)
def test_a_file_that_cannot_be_read_stays_as_it_is(computer: _Computer, content: bytes) -> None:
    path = _file(computer, "grok_build")
    path.write_bytes(content)
    apps = computer.apps()
    assert apps.look() == {"grok_build": "blocked"}
    for change in (apps.connect("grok_build", COMMAND), apps.disconnect("grok_build")):
        assert not change.ok and "can't be read" in change.message
    assert path.read_bytes() == content


@pytest.mark.parametrize(("key", "program"), [("claude_code", "claude"), ("codex", "codex")])
def test_an_apps_own_command_makes_the_change(computer: _Computer, key: str, program: str) -> None:
    computer.programs = {program}
    apps = computer.apps()
    assert apps.connect(key, COMMAND).ok and apps.look() == {key: "connected"}
    scope = ["--scope", "user"] if key == "claude_code" else []
    add = [program, "mcp", "add", *scope, "beatneat", "--", *COMMAND]
    assert computer.ran == [add]
    assert apps.connect(key, COMMAND).ok and computer.ran == [add]
    # Another place for the program: the entry is renewed under its name.
    moved = [COMMAND[0].replace("Programs", "Moved"), *COMMAND[1:]]
    assert apps.connect(key, moved).ok
    remove = [program, "mcp", "remove", *scope, "beatneat"]
    assert computer.ran[1:] == [remove, [*add[:-3], *moved]]
    assert apps.disconnect(key).ok and apps.look() == {key: "found"}
    assert computer.ran[-1] == remove

    computer.forgets = True
    assert "didn't keep the change" in apps.connect(key, COMMAND).message
    computer.refuses = True
    assert "not signed in" in apps.connect(key, COMMAND).message


def test_codex_without_its_command_keeps_the_rest_of_its_file_as_typed(
    computer: _Computer,
) -> None:
    path = _file(computer, "codex")
    before = (
        '# my notes\nmodel = "gpt"\n\n[mcp_servers."mp3-cleaner"]\ncommand = "uv"\n'
        'args = ["run", "mp3-cleaner", "automation", "mcp"]\n\n[mcp_servers."mp3-cleaner".env]\n'
        'A = "1"\n\n[mcp_servers.music] # mine\ncommand = "npx"\n\n[tools]\nweb = true\n'
    )
    path.write_text(before, encoding="utf-8", newline="\n")
    apps = computer.apps()
    assert apps.look() == {"codex": "connected"}
    assert apps.connect("codex", COMMAND).ok
    servers = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
    # The entry keeps what the person added to it.
    assert servers["mp3-cleaner"] == {
        "command": COMMAND[0],
        "args": COMMAND[1:],
        "env": {"A": "1"},
    }
    assert apps.disconnect("codex").ok
    assert path.read_text(encoding="utf-8") == (
        '# my notes\nmodel = "gpt"\n\n\n[mcp_servers.music] # mine\ncommand = "npx"\n\n[tools]\n'
        "web = true\n"
    )


@pytest.mark.parametrize(
    "content",
    [
        'mcp_servers = { music = { command = "npx" } }\n',
        'note = """\n[mcp_servers.beatneat]\n"""\n[mcp_servers.beatneat]\ncommand = "beatneat"\n'
        'args = ["automation", "mcp"]\n',
    ],
)
def test_codex_settings_written_another_way_are_left_alone(
    computer: _Computer, content: str
) -> None:
    path = _file(computer, "codex")
    path.write_text(content, encoding="utf-8", newline="\n")
    change = computer.apps().connect("codex", COMMAND)
    assert not change.ok and path.read_text(encoding="utf-8") == content


def test_another_servers_name_is_never_taken(computer: _Computer) -> None:
    path = _file(computer, "grok_build")
    playback = {"command": "beatneat", "args": ["automation", "mcp", "--playback-only"]}
    path.write_text(json.dumps({"mcpServers": {"beatneat": playback}}), encoding="utf-8")
    apps = computer.apps()
    assert apps.connect("grok_build", COMMAND).ok
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["beatneat"] == playback and servers["beatneat-library"]["args"] == COMMAND[1:]
    assert apps.disconnect("grok_build").ok
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {"beatneat": playback}


def test_uninstall_removes_only_the_entries_of_its_own_program(
    computer: _Computer, tmp_path: Path
) -> None:
    path = _file(computer, "grok_build")
    program = tmp_path / "beatneat-app"
    layout = InstallLayout(program)
    layout.bin.mkdir(parents=True)
    layout.marker.touch()
    mine = {
        "command": str(program / "python.exe"),
        "args": [str(layout.bin / "launcher.py"), "mcp"],
    }
    clone = {
        "command": "uv",
        "args": ["--directory", "D:/mp3-cleaner", "run", "beatneat", "automation", "mcp"],
    }
    path.write_text(
        json.dumps({"mcpServers": {"beatneat": mine, "clone": clone}}), encoding="utf-8"
    )
    assert computer.apps().disconnect("grok_build", only_in=program).ok
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {"clone": clone}


@pytest.mark.parametrize("saves", [1, 2])
def test_a_change_the_app_makes_at_the_same_moment_is_kept(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch, saves: int
) -> None:
    path = _file(computer, "claude_app")
    path.write_text("{}", encoding="utf-8")
    exchange, calls = ai_app_files._exchange, []

    def meanwhile(staged: Path, target: Path) -> bool:
        calls.append(target)
        if len(calls) <= saves:
            path.write_text(json.dumps({"saved": len(calls)}), encoding="utf-8")
        return exchange(staged, target)

    monkeypatch.setattr(ai_app_files, "_exchange", meanwhile)
    assert computer.apps().connect("claude_app", COMMAND).ok
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["saved"] == saves and "beatneat" in document["mcpServers"]
    assert list(path.parent.iterdir()) == [path]


def test_a_new_file_never_replaces_one_the_app_makes_meanwhile(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(computer, "claude_app")
    publish = ai_app_files._publish_new

    def meanwhile(staged: Path, target: Path) -> bool:
        if not path.exists():
            path.write_text('{"theme": "light"}', encoding="utf-8")
        return publish(staged, target)

    monkeypatch.setattr(ai_app_files, "_publish_new", meanwhile)
    assert computer.apps().connect("claude_app", COMMAND).ok
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["theme"] == "light" and "beatneat" in document["mcpServers"]


def test_an_app_that_saves_all_the_time_is_left_alone(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(computer, "grok_build")
    path.write_text("{}", encoding="utf-8")

    def never(_target: Path, _before: bytes | None, _after: bytes) -> bool:
        return False

    monkeypatch.setattr(ai_app_files, "_put", never)
    change = computer.apps().connect("grok_build", COMMAND)
    assert not change.ok and "is saving it right now" in change.message


def test_a_system_without_an_exchange_gives_a_manual_step(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(computer, "grok_build")
    path.write_text('{"a": 1}', encoding="utf-8")
    monkeypatch.setattr(ai_app_files, "_exchange", lambda _staged, _target: False)
    result = computer.apps().connect("grok_build", COMMAND)
    assert not result.ok and "by hand" in result.message and str(path) in result.message
    assert path.read_bytes() == b'{"a": 1}'


_JSON = [
    ("{}", "pretty"),
    ('{"a":1}', "one line"),
    ('{"mcpServers":{}}\n', "one line"),
    ('{\n\t"mcpServers": {\n\t}\n}\n', "pretty"),
    ('{\r\n  "a": [1,2],\r\n  "mcpServers": {"x": {"url": "u"}}\r\n}', "pretty"),
    ('{\n    "mcpServers": {\n        "x": {}\n    },\n    "z": null\n}\n', "pretty"),
]


@pytest.mark.parametrize(("text", "layout"), _JSON)
def test_a_json_files_layout_stays(computer: _Computer, text: str, layout: str) -> None:
    path = _file(computer, "grok_build")
    path.write_bytes(text.encode())
    apps = computer.apps()
    assert apps.connect("grok_build", COMMAND).ok
    connected = path.read_bytes().decode()
    assert ("\n" in connected.strip()) is (layout == "pretty")
    assert connected.count("\r\n") == (connected.count("\n") if "\r\n" in text else 0)
    assert apps.disconnect("grok_build").ok
    left = json.loads(path.read_bytes())
    before = json.loads(text)
    assert left == before or left == before | {"mcpServers": {}}
    if before.get("mcpServers"):
        assert path.read_bytes() == text.encode()


def test_a_renewed_entry_keeps_its_options(computer: _Computer) -> None:
    computer.programs = {"claude", "codex"}
    old = [COMMAND[0].replace("Programs", "Old"), *COMMAND[1:]]
    claude, codex = _file(computer, "claude_code"), _file(computer, "codex")
    entry = {"type": "stdio", "command": old[0], "args": old[1:], "env": {"A": "secret"}}
    claude.write_text(json.dumps({"mcpServers": {"songs": entry}}), encoding="utf-8")
    codex.write_text(
        f"[mcp_servers.songs]\n# mine\ncommand = {json.dumps(old[0])}\nargs = [\n  "
        f'{json.dumps(old[1])},\n  "mcp",\n]\nstartup_timeout_sec = 60\n',
        encoding="utf-8",
        newline="\n",
    )
    apps = computer.apps()
    for key in ("claude_code", "codex"):
        before = apps.entries(key)
        assert "secret" not in json.dumps(before)
        assert apps.connect(key, COMMAND).ok
        assert apps.restore(key, before, wrote=COMMAND) == Change(True)
    assert computer.ran == []  # their commands would drop the options
    assert json.loads(claude.read_text(encoding="utf-8"))["mcpServers"]["songs"] == entry
    text = codex.read_text(encoding="utf-8")
    assert "# mine\n" in text and "startup_timeout_sec = 60\n" in text
    assert tomllib.loads(text)["mcp_servers"]["songs"]["args"] == old[1:]


def test_an_undone_disconnection_names_what_setup_keeps_no_copy_of(computer: _Computer) -> None:
    path = _file(computer, "grok_build")
    entry = {"command": COMMAND[0], "args": COMMAND[1:], "env": {"A": "secret"}, "timeout": 5}
    path.write_text(json.dumps({"mcpServers": {"songs": entry}}), encoding="utf-8")
    apps = computer.apps()
    before = apps.entries("grok_build")
    assert apps.disconnect("grok_build").ok
    change = apps.restore("grok_build", before)
    assert change.ok and "add env to it again" in change.message
    kept = {name: value for name, value in entry.items() if name != "env"}
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {"songs": kept}


def test_a_failed_renewal_puts_the_earlier_entry_back(
    computer: _Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    computer.programs = {"claude"}
    path = _file(computer, "claude_code")
    old = {"command": COMMAND[0].replace("Programs", "Old"), "args": COMMAND[1:]}
    path.write_text(json.dumps({"mcpServers": {"beatneat": old}}), encoding="utf-8")
    run = computer.run

    def refuses_the_new_one(argv: Sequence[str | Path]) -> CommandResult:
        if COMMAND[0] in map(str, argv):
            return CommandResult(tuple(map(str, argv)), 1, "", "no room")
        return run(argv)

    monkeypatch.setattr(computer, "run", refuses_the_new_one)
    change = computer.apps().connect("claude_code", COMMAND)
    assert not change.ok and "Its earlier connection was put back." in change.message
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {"beatneat": old}


def test_a_launcher_requires_the_installed_folder(tmp_path: Path) -> None:
    def entry(folder: str, text: str | None) -> dict[str, Any]:
        launcher = tmp_path / folder / "bin" / "launcher.py"
        if text is not None:
            launcher.parent.mkdir(parents=True)
            launcher.write_text(text, encoding="utf-8")
        return {"command": "python", "args": [str(launcher), "mcp"]}

    tools = entry("Tools", "import beatneat")
    assert not starts_beatneat(tools)
    assert not starts_beatneat(entry("beatneat-app", None))
    InstallLayout(tmp_path / "Tools").marker.touch()
    assert starts_beatneat(tools)
    assert not starts_beatneat(entry("beatneat-archive", "import archive"))
    assert not starts_beatneat(entry("gone", None))


@pytest.mark.parametrize("app", ["claude_code", "claude_app", "codex"])
def test_an_undone_setup_puts_back_exactly_the_entries_it_found(
    computer: _Computer, app: str
) -> None:
    file = {
        "claude_code": computer.home / ".claude.json",
        "claude_app": computer.roaming / "Claude" / "claude_desktop_config.json",
        "codex": computer.home / ".codex" / "config.toml",
    }[app]
    computer.programs = {"claude"}
    file.parent.mkdir(parents=True, exist_ok=True)
    if app == "codex":
        file.write_text(
            '[mcp_servers.old]\ncommand = "beatneat"\nargs = ["automation", "mcp"]\n\n'
            '[mcp_servers.music]\ncommand = "npx"\nargs = []\n',
            encoding="utf-8",
        )
    else:
        servers = {"old": {"command": "beatneat", "args": ["automation", "mcp"]}, "music": _OTHER}
        file.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    apps = computer.apps()
    before = apps.entries(app)
    old = {"command": "beatneat", "args": ["automation", "mcp"]}
    assert before == {str(file): {"old": old}}
    assert apps.connect(app, COMMAND).ok
    assert apps.entries(app) == {str(file): {"old": {"command": COMMAND[0], "args": COMMAND[1:]}}}
    assert apps.restore(app, before, wrote=COMMAND).ok and apps.entries(app) == before
    assert apps.disconnect(app).ok and apps.names(app) == []
    assert apps.restore(app, before).ok and apps.entries(app) == before
    # A first connection is taken back, an entry somebody made meanwhile is not.
    assert apps.disconnect(app).ok
    nothing = apps.entries(app)
    assert apps.connect(app, COMMAND).ok
    assert not apps.restore(app, nothing, wrote=[*COMMAND[:2], "other"]).ok and apps.names(app)
    assert apps.restore(app, nothing, wrote=COMMAND).ok and apps.names(app) == []
    assert "music" in file.read_text(encoding="utf-8")


def test_repair_renews_only_the_entry_of_its_own_folder(computer: _Computer) -> None:
    computer.programs = {"claude"}
    folder = computer.home / "app"
    mine = {"command": str(folder / "old" / "beatneat.exe"), "args": COMMAND[1:]}
    other = {"command": "beatneat", "args": ["automation", "mcp"]}
    file = computer.home / ".claude.json"
    file.write_text(json.dumps({"mcpServers": {"other": other, "mine": mine}}), encoding="utf-8")
    renewed = [str(folder / "beatneat.exe"), *COMMAND[1:]]
    assert computer.apps().connect("claude_code", renewed, only_in=folder).ok
    servers = json.loads(file.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["other"] == other
    assert servers["mine"] == {"command": renewed[0], "args": renewed[1:]}


def test_repair_cannot_merge_a_mixed_pair_of_commands_without_review(computer: _Computer) -> None:
    computer.programs = {"claude"}
    folder = computer.home / "app"
    earlier = {"command": str(folder / "mp3-cleaner.exe"), "args": COMMAND[1:]}
    moved = {"command": str(folder / "old" / "beatneat.exe"), "args": COMMAND[1:]}
    file = computer.home / ".claude.json"
    file.write_text(
        json.dumps({"mcpServers": {"first": moved, "second": earlier}}), encoding="utf-8"
    )
    before = file.read_bytes()
    renewed = [str(folder / "beatneat.exe"), *COMMAND[1:]]

    result = computer.apps().connect("claude_code", renewed, only_in=folder)
    assert not result.ok and "Review earlier commands" in result.message
    assert file.read_bytes() == before
    assert not computer.ran


def test_repair_does_not_reconnect_an_app_that_dropped_the_old_entry(computer: _Computer) -> None:
    computer.programs = {"claude"}
    folder = computer.home / "app"
    file = computer.home / ".claude.json"
    file.write_text(json.dumps({"mcpServers": {"music": _OTHER}}), encoding="utf-8")
    before = file.read_bytes()
    renewed = [str(folder / "beatneat.exe"), *COMMAND[1:]]

    result = computer.apps().connect("claude_code", renewed, only_in=folder)
    assert not result.ok and "changed" in result.message
    assert file.read_bytes() == before
    assert not computer.ran

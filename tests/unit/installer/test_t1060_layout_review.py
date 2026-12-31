"""Byte comparisons for the settings of invented desktop apps."""

from __future__ import annotations

import json
from codecs import BOM_UTF8
from itertools import product
from pathlib import Path

import pytest

from beatneat.installer.ai_app_files import change_servers

_COMMAND = {"command": "beatneat", "args": ["automation", "mcp"]}
_ENDINGS = ("\n", "\r\n")
_MARKS = (b"", BOM_UTF8)
_EXTRAS = ("", "\n", " \t", "\n\n\n", "\t \n\n")


def test_adding_a_toml_table_preserves_the_entire_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    settings = (
        '# Language\nlanguage = "fr"',
        "[mcp_servers.'a.b'.env]\n'flag' = 'go'\n# Leave this note here",
        'banner = """\n[not_a_table]\n"""\n# Fin',
        '[projects."Ω"]\nweight = 0.1234567890123456789\n# Préférences',
    )
    changed = []
    for mark, nl, table, extra in product(_MARKS, _ENDINGS, settings, _EXTRAS):
        before = mark + (table + extra).replace("\n", nl).encode()
        path.write_bytes(before)
        assert change_servers("toml", path, lambda _: {"music": _COMMAND})
        if not path.read_bytes().startswith(before):
            changed.append(before)
    assert not changed, (len(changed), changed[:1])


def test_removing_a_toml_table_preserves_the_next_comment_and_its_line_end(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    names = ("music", '"my.name"', "'🎼 with spaces'", '"m\\u0075sic"')
    changed = []
    for mark, nl, name, nested, extra in product(_MARKS, _ENDINGS, names, (False, True), _EXTRAS):
        root = f' "mcp_servers" . {name}'
        before = mark + nl.join(["[log]", "enabled = true", ""]).encode()
        ours = [
            f"[{root} ] # ours",
            "command = 'beatneat'",
            "args = [",
            '    "automation", "mcp",',
            "]",
        ]
        if nested:
            ours += [f"[{root} .env ]", 'sample = "value"']
        suffix = ("# Preserve this note" + extra).replace("\n", nl).encode()
        path.write_bytes(before + (nl.join(ours) + nl).encode() + suffix)
        assert change_servers("toml", path, lambda servers: dict.fromkeys(servers))
        if path.read_bytes() != before + suffix:
            changed.append((name, extra))
    assert not changed, (len(changed), changed[:1])


def test_renewing_a_toml_entry_preserves_its_neighbors(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    names = ("music", '"a.b"', "'hello world'", '"m\\u0075sic"')
    commands = (
        "command = 'old'\nargs = []",
        '"command" = "old"\nargs = [\n  "old", # old command\n]',
        'command = """old"""\n"args" = ["x", "y"]',
    )
    for mark, nl, name, command, extra in product(_MARKS, _ENDINGS, names, commands, _EXTRAS):
        start = 'title = "♬"\n# Above\n[ "mcp_servers".' + name + " ] # server\n"
        end = (
            f"# Keep\n[mcp_servers.{name}.env]\nfoo = 'yes'\n"
            "\n# Neighbor\n[[history]]\nwhen = 2026-01-01\n"
            '[mcp_servers."x.y"]\nargs = ["[brackets]", "#"]' + extra
        )
        prefix = mark + start.replace("\n", nl).encode()
        suffix = end.replace("\n", nl).encode()
        path.write_bytes(prefix + (command + "\n").replace("\n", nl).encode() + suffix)
        assert change_servers("toml", path, lambda servers: {next(iter(servers)): _COMMAND})
        after = path.read_bytes()
        assert after.startswith(prefix) and after.endswith(suffix)


# Three durable file replacements per case; split the 240 combinations so a slow
# volume does not have to complete all 720 replacements in one test's time budget.
@pytest.mark.parametrize("mark", _MARKS, ids=("plain", "bom"))
@pytest.mark.parametrize("nl", _ENDINGS, ids=("lf", "crlf"))
def test_renewing_and_adding_json_entries_preserves_unrelated_bytes(
    tmp_path: Path, mark: bytes, nl: str
) -> None:
    path = tmp_path / "settings.json"
    names = ("music", 'two "quotes"', "Ω", "a.b")
    for name, gap, extra in product(names, ("", " ", "\n\t"), _EXTRAS):
        label = json.dumps(name)
        start = (
            '{ "threshold":0.1234567890123456789,\n"mcp\\u0053ervers":{'
            + gap
            + label
            + ' : {"env": {"sample":"}, {"}, "command"  :  '
        )
        end = (
            ', "args" : ["automation", "mcp"] },'
            + gap
            + '"other":{"a":[10.00, {"x": true}]} }, "extra": 2e9 }'
            + extra
        )
        prefix = mark + start.replace("\n", nl).encode()
        suffix = end.replace("\n", nl).encode()
        path.write_bytes(prefix + b'"old"' + suffix)
        assert change_servers("json", path, lambda _, name=name: {name: _COMMAND})
        renewed = prefix + b'"beatneat"' + suffix
        assert path.read_bytes() == renewed
        assert change_servers("json", path, lambda _: {"added": _COMMAND})
        assert change_servers("json", path, lambda _: {"added": None})
        assert path.read_bytes() == renewed

"""Plugins that propose, phase 2: the plugin world and the pinned author tool agree."""

from __future__ import annotations

import re
from pathlib import Path

from scripts import plugin_author_tools

from beatneat.application.plugin_frames import API_MAJOR, API_MINOR


def test_the_world_is_the_one_manifests_name() -> None:
    wit = (plugin_author_tools.WIT / "plugin.wit").read_text(encoding="utf-8")
    assert wit.startswith(f"package beatneat:plugin@{API_MAJOR}.{API_MINOR}.0;\n")
    assert re.search(r"^world plugin \{$", wit, re.MULTILINE)
    assert "import host: func(frame: string) -> string;" in wit
    assert "export handle: func(frame: string) -> string;" in wit


def test_componentize_py_is_pinned_by_version_and_every_wheel_hash() -> None:
    text = plugin_author_tools.requirements()
    assert text.startswith("componentize-py==0.25.1 \\\n")
    hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", text)
    assert hashes == list(plugin_author_tools.COMPONENTIZE_PY_SHA256) and len(hashes) == 6
    # The Windows x64 wheel this was checked with.
    assert "c7fd552fb0849858b0c1e8981543ed5dff4b0cc1597a8ea0bc26a495786dc0c6" in hashes


def test_the_build_command_uses_the_world_and_never_a_shell(tmp_path: Path) -> None:
    command = plugin_author_tools.build_command(
        tmp_path, tmp_path / "src", "app", tmp_path / "plugin.wasm"
    )
    assert command[1:5] == ["-d", str(plugin_author_tools.WIT), "-w", "plugin"]
    assert command[5:] == [
        "componentize",
        "-p",
        str(tmp_path / "src"),
        "app",
        "-o",
        str(tmp_path / "plugin.wasm"),
    ]
    assert Path(command[0]).name.startswith("componentize-py")
    assert (
        plugin_author_tools.main(
            [
                "build",
                "--tools",
                str(tmp_path),
                "--source",
                "x",
                "--output",
                str(tmp_path / "o.wasm"),
            ]
        )
        == 2
    )

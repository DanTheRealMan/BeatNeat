"""The pinned author tool that builds a plugin's WebAssembly component from Python source.

componentize-py turns a Python plugin into a component of the plugin world
(``src/beatneat/assets/plugins/wit/plugin.wit``). It is an author-side tool: never an app
dependency, never in ``pyproject.toml``. It is pinned here, by version and by the SHA-256 of
every wheel PyPI publishes for that version, and installed into a folder of its own::

    uv run --frozen python scripts/plugin_author_tools.py requirements > tools.txt
    uv venv <tools folder>/venv
    uv pip install --python <tools folder>/venv --require-hashes -r tools.txt

Then it builds a plugin (``app.py`` in the source folder, which defines ``WitWorld``)::

    uv run --frozen python scripts/plugin_author_tools.py build --tools <tools folder> \\
        --source <plugin source> --module app --output plugin.wasm

A component componentize-py builds is not reproducible byte for byte (two builds of one source
differ), so the reviewed list names the component the reviewer built from the reviewed source and
signs that one. The host's own tests use hand-written components instead
(``scripts/plugin_test_components.py``).
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess  # nosec B404 # runs the pinned componentize-py the author installed
import sys
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[1]
WIT: Final = ROOT / "src" / "beatneat" / "assets" / "plugins" / "wit"
WORLD: Final = "plugin"
COMPONENTIZE_PY_VERSION: Final = "0.25.1"
# Every wheel of componentize-py 0.25.1 on PyPI (it has no dependencies). The Windows x64 wheel,
# componentize_py-0.25.1-cp39-abi3-win_amd64.whl (15,285,843 bytes), is the one checked here.
COMPONENTIZE_PY_SHA256: Final = (
    "65fbc4a94df1de8acf7da50a1f5ed1711230188844e53e6332d99029be4e0afa",
    "7b6a87c520358166843af0daa86d2312d7af4cbcbbf1e598951085cf7f2991ca",
    "8623cd8cab8453cb0cd8bf03f3c7103420d06f2f3d360186a280a70a1ca5e89f",
    "a556991534cc496207a9d2ca733c4b0f17ed38ef56a8d6b5f1847fdf1225dd1b",
    "c7fd552fb0849858b0c1e8981543ed5dff4b0cc1597a8ea0bc26a495786dc0c6",
    "e4087e916b06171303f803c8ffdd5f177e2422e87d9bed6ffe55cc41b2248aa8",
)


def requirements() -> str:
    """The hashed requirement ``uv pip install --require-hashes`` installs."""

    hashes = " \\\n".join(f"    --hash=sha256:{digest}" for digest in COMPONENTIZE_PY_SHA256)
    return f"componentize-py=={COMPONENTIZE_PY_VERSION} \\\n{hashes}\n"


def tool(tools: Path) -> Path:
    """The installed componentize-py in ``tools``."""

    folder = tools / "venv" / ("Scripts" if sys.platform == "win32" else "bin")
    return folder / ("componentize-py.exe" if sys.platform == "win32" else "componentize-py")


def build_command(tools: Path, source: Path, module: str, output: Path) -> list[str]:
    """The exact command that builds ``module`` in ``source`` into ``output``."""

    return [
        str(tool(tools)),
        "-d",
        str(WIT),
        "-w",
        WORLD,
        "componentize",
        "-p",
        str(source),
        module,
        "-o",
        str(output),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("requirements", help="print the hashed requirement")
    build = commands.add_parser("build", help="build a plugin's component")
    build.add_argument("--tools", type=Path, required=True)
    build.add_argument("--source", type=Path, required=True)
    build.add_argument("--module", default="app")
    build.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if arguments.command == "requirements":
        sys.stdout.write(requirements())
        return 0
    executable = tool(arguments.tools)
    if not executable.is_file():
        print(f"componentize-py is not installed in {arguments.tools}.", file=sys.stderr)
        return 2
    command = build_command(arguments.tools, arguments.source, arguments.module, arguments.output)
    completed = subprocess.run(command, check=False)  # nosec B603 # fixed arguments, no shell
    if completed.returncode != 0:
        return completed.returncode
    data = arguments.output.read_bytes()
    print(f"{arguments.output.name}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

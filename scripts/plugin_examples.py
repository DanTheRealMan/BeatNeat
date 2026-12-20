"""Build and check the example plugins (``examples/plugins``) with the pinned author tool.

Each example is Python on the SDK; its component is built from its ``src`` folder by the pinned
componentize-py (``scripts/plugin_author_tools.py``, installed in a tools folder of its own)::

    uv run --frozen --extra plugins python scripts/plugin_examples.py --tools <tools> --write <out>
    uv run --frozen --extra plugins python scripts/plugin_examples.py --tools <tools> --check

``--write`` builds each example's component into ``<out>/<id>.wasm``; ``--check`` builds them
into a temporary folder and runs the plugin check on each folder with its component (the
manifest, the README, the package rules, the memory it needs and a contract run in
WebAssembly). Either way the SDK copies in each example must be the SDK unchanged.

The components are **not committed**: componentize-py's components are not the same bytes from
one build to the next, so the repository keeps the reviewed source and its tests, the tests build
the components when the tool is there, and the reviewer builds the component the reviewed list
names from the reviewed source. ``BEATNEAT_PLUGIN_TOOLS`` names the tools folder for the
tests.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "plugins"
SDK = EXAMPLES / "sdk" / "beatneat_plugin"
NAMES = ("library-catalogue-source", "capital-letters-check", "credits-index")
TOOLS_VARIABLE = "BEATNEAT_PLUGIN_TOOLS"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def sdk_differences() -> list[str]:
    """The examples whose copy of the SDK is not the SDK, file by file."""

    differ = []
    expected = {path.name: path.read_bytes() for path in SDK.glob("*.py")}
    for name in NAMES:
        copy = EXAMPLES / name / "src" / "beatneat_plugin"
        found = {path.name: path.read_bytes() for path in copy.glob("*.py")}
        if found != expected:
            differ.append(name)
    return differ


def tools_folder(given: Path | None = None) -> Path | None:
    """The pinned componentize-py's folder, when it is installed."""

    from scripts.plugin_author_tools import tool

    override = os.environ.get(TOOLS_VARIABLE)
    folder = given or (Path(override) if override else None)
    if folder is None or not tool(folder).is_file():
        return None
    return folder


def build(name: str, tools: Path, output: Path) -> bytes:
    """Build one example's component into ``output``; its bytes."""

    import subprocess  # nosec B404 # the pinned componentize-py, fixed arguments, no shell

    from scripts.plugin_author_tools import build_command

    command = build_command(tools, EXAMPLES / name / "src", "app", output)
    completed = subprocess.run(  # nosec B603 # fixed arguments, no shell
        command, capture_output=True, check=False, timeout=600
    )
    if completed.returncode != 0:
        raise RuntimeError(f"{name}: componentize-py failed: {completed.stderr.decode()[-2000:]}")
    return output.read_bytes()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tools", type=Path, help="the componentize-py tools folder")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", type=Path, metavar="FOLDER", help="build into FOLDER")
    action.add_argument("--check", action="store_true", help="build and check every example")
    arguments = parser.parse_args(argv)
    differ = sdk_differences()
    if differ:
        print("The SDK copy differs from examples/plugins/sdk in:", *differ, file=sys.stderr)
        return 1
    if "MP3_CLEANER_PLUGIN_TOOLS" in os.environ and TOOLS_VARIABLE not in os.environ:
        print(
            "Change MP3_CLEANER_PLUGIN_TOOLS to BEATNEAT_PLUGIN_TOOLS and keep its value.",
            file=sys.stderr,
        )
    tools = tools_folder(arguments.tools)
    if tools is None:
        print("componentize-py is not installed (scripts/plugin_author_tools.py).", file=sys.stderr)
        return 2
    from beatneat.application.plugin_author import check_folder

    with tempfile.TemporaryDirectory() as temporary:
        folder = arguments.write or Path(temporary)
        folder.mkdir(parents=True, exist_ok=True)
        failed = 0
        for name in NAMES:
            data = build(name, tools, folder / f"{name}.wasm")
            print(f"{name}.wasm: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
            if arguments.check:
                report = check_folder(EXAMPLES / name, data)
                for line in report.problems:
                    print(f"  problem: {line}")
                for line in report.warnings:
                    print(f"  warning: {line}")
                failed += not report.passed
        return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

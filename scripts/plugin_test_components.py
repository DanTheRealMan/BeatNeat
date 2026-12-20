"""Build the test plugin components from their WebAssembly text, byte for byte.

The components in ``tests/plugin_components`` are written by hand in the WebAssembly text
format (``*.wat``, the exact source) and committed with their binaries (``*.wasm``). They are
built with wasmtime's own text parser, from the pinned wasmtime of the ``plugins`` add-on, so the
same source always gives the same bytes::

    uv run --frozen --extra plugins python scripts/plugin_test_components.py --write
    uv run --frozen --extra plugins python scripts/plugin_test_components.py --check

``--check`` fails when a committed binary is not exactly what its source builds (the tests run
the same check). They are TEST ONLY: one well-behaved component and the hostile ones the host's
tests run (an endless loop, a memory hog, one that starts past a small memory cap, an undeclared
host, malformed and oversized frames, an oversized proposal, a trap mid-batch, a wait on a WASI
clock), and an ordinary component of two memories at the memory budget.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ROOT / "tests" / "plugin_components"


def build(source: Path) -> bytes:
    """The component ``source`` (WebAssembly text) builds to."""

    import wasmtime

    return bytes(wasmtime.wat2wasm(source.read_text(encoding="utf-8")))


def stale() -> list[str]:
    """The sources whose committed binary is missing or differs from a fresh build."""

    found = []
    for source in sorted(COMPONENTS.glob("*.wat")):
        binary = source.with_suffix(".wasm")
        if not binary.is_file() or binary.read_bytes() != build(source):
            found.append(binary.relative_to(ROOT).as_posix())
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="build every component")
    parser.add_argument("--check", action="store_true", help="fail when a binary is stale")
    arguments = parser.parse_args(argv)
    if arguments.write:
        for source in sorted(COMPONENTS.glob("*.wat")):
            data = build(source)
            source.with_suffix(".wasm").write_bytes(data)
            print(
                f"{source.with_suffix('.wasm').name}: {len(data)} bytes, sha256 "
                f"{hashlib.sha256(data).hexdigest()}"
            )
        return 0
    found = stale()
    if found:
        print("Stale test components; run with --write:", *found, sep="\n  ", file=sys.stderr)
        return 1
    print("Every test component is exactly what its source builds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

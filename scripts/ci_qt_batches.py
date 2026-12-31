"""Run one CI Qt shard in successive fresh processes, keeping a single evidence pair."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from coverage import CoverageData
from scripts.ci_qt_slots import qt_slot

# Roughly 250 tests per process on the current five shards. Full collection of cycles
# on the GUI thread is essential but grows expensive over thousands of windows.
BATCH_SIZE = 96


def file_batches(files: list[str], batch_size: int = BATCH_SIZE) -> list[list[str]]:
    """Every shard uses the same ordered partition, *then* balances cases in each part."""
    if not files or len(set(files)) != len(files):
        raise ValueError("Empty or duplicate Qt file list")
    for name in files:
        if not name.startswith("tests/ui/") or not name.endswith(".py") or ".." in Path(name).parts:
            raise ValueError(f"Unexpected Qt test path: {name!r}")
    if batch_size < 1:
        raise ValueError("Invalid Qt batch size")
    # Spread the remainder: a tail of one small file could leave a shard empty.
    count = (len(files) + batch_size - 1) // batch_size
    edges = [i * len(files) // count for i in range(count + 1)]
    return [files[start:end] for start, end in pairwise(edges)]


def run(args: list[str], *, batch_size: int = BATCH_SIZE) -> int:
    """Keep running after ordinary failures. Never retry or hide an incomplete batch."""
    if not args or not args[0].startswith("@"):
        raise ValueError("Expected the CI Qt @file list")
    files = Path(args[0][1:]).read_text(encoding="utf-8-sig").splitlines()
    batches = file_batches(files, batch_size)
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--junitxml", required=True, type=Path)
    parser.add_argument("--basetemp", type=Path)
    options, common = parser.parse_known_args(args[1:])
    output = Path(os.environ["COVERAGE_FILE"])
    for path in (output, options.junitxml):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to reuse prior shard evidence: {path}")
    merged = CoverageData(basename=str(output))
    suites = ET.Element("testsuites")
    failed = False
    for index, part in enumerate(batches, 1):
        print(f"Planned Qt batch {index}: {len(part)} files, {part[0]} through {part[-1]}")
    for index, part in enumerate(batches, 1):
        print(f"Qt batch {index}/{len(batches)}: {part[0]} through {part[-1]}", flush=True)
        with TemporaryDirectory(dir=options.basetemp.parent if options.basetemp else None) as tmp:
            base = Path(tmp)
            xml = base / "results.xml"
            partition = base / "partition.json"
            cov = base / ".coverage"
            command = [
                sys.executable,
                "-m",
                "pytest",
                *part,
                *common,
                f"--junitxml={xml}",
                f"--basetemp={base / 'lane'}",
            ]
            if os.environ.get("CI_DUAL_QT") == "true" and "scripts.ci_shard_plugin" in common:
                command.append(f"--ci-qt-partition={partition}")
            code = subprocess.call(command, env={**os.environ, "COVERAGE_FILE": str(cov)})
            # Collection failures (exit 2) can leave a useful report, even without coverage.
            # Keep it before stopping. A killed process may have no report at all.
            document = ET.parse(xml) if xml.is_file() else None
            if document is not None:
                if partition.is_file():
                    (suite,) = document.findall("./testsuite")
                    suite.attrib.update(json.loads(partition.read_text(encoding="utf-8")))
                suites.extend(document.findall("./testsuite"))
                ET.ElementTree(suites).write(
                    options.junitxml, encoding="utf-8", xml_declaration=True
                )
            if code not in (0, 1):
                print(f"Qt exit {code}; {len(batches) - index} batches not started")
                return code if code > 0 else 1
            if document is None:
                raise FileNotFoundError(f"Missing JUnit report for Qt batch {index}")
            if not document.findall("./testsuite/testcase"):
                raise ValueError(f"Missing JUnit cases for Qt batch {index}")
            failed |= bool(code or document.findall(".//failure") or document.findall(".//error"))
            data = CoverageData(basename=str(cov))
            data.read()
            if not data.has_arcs() or not data.measured_files():
                raise ValueError(f"Missing branch coverage for Qt batch {index}")
            merged.update(data)
            merged.write()
    return int(failed)


if __name__ == "__main__":
    with qt_slot():
        raise SystemExit(run(sys.argv[1:]))

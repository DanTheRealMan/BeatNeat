"""Fetch the Matroska and WebM test files that ``tests/fixtures/matroska/manifest.json`` pins.

The files are not in Git. Each manifest entry names its source (a public download URL, or the
FFmpeg or mkvmerge command that generated it), its licence, its size and its SHA-256. This
script copies each file from a store folder (the coordinator's share keeps them), downloads it
from its URL, or generates it again with its command, and keeps it only when its size and
SHA-256 match the manifest.

Downloads are untrusted data: each goes into a new, empty folder of its own, nothing downloaded
is ever run, and a file whose digest differs is deleted, not kept.

Usage::

    uv run --frozen python scripts/fetch_matroska_test_files.py --dest <folder>
        [--store <folder>] [--download] [--generate] [--only <name> ...]

``--dest`` (or ``MP3_CLEANER_MATROSKA_TEST_FILES``) is where the tests look for the files.
``--store`` (or ``MP3_CLEANER_MATROSKA_TEST_STORE``) is the folder the files are copied from.
``--download`` fetches the entries that have a URL (HTTPS only). ``--generate`` runs the
recorded command of a generated entry (FFmpeg on PATH; mkvmerge from ``MP3_CLEANER_MKVTOOLNIX``
or the portable MKVToolNix folder); an FFmpeg of another version may give other bytes, which
are then reported and not kept. ``--record`` (maintainers) writes the size and SHA-256 of the
files in ``--dest`` into the manifest. The exit code is 0 when every requested file is in place
and verified, else 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess  # nosec B404 - runs FFmpeg and mkvmerge with argument lists, no shell
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "fixtures" / "matroska" / "manifest.json"
INPUTS = MANIFEST.parent
DEFAULT_MKVTOOLNIX = Path(r"C:\mp3dev\test-tools\mkvtoolnix-104.0\mkvtoolnix")
_MAX_BYTES = 512 * 1024 * 1024
_CHUNK = 1024 * 1024


def load_manifest(path: Path = MANIFEST) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1:
        raise SystemExit(f"{path} is not a version 1 test-file manifest.")
    return document


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verified(path: Path, entry: dict[str, Any]) -> bool:
    return (
        path.is_file()
        and entry.get("size") == path.stat().st_size
        and entry.get("sha256") == sha256_of(path)
    )


def _safe_name(name: str) -> str:
    if not name or name != Path(name).name or name.startswith("."):
        raise SystemExit(f"The manifest names an unsafe file name: {name!r}")
    return name


def mkvtoolnix_folder() -> Path:
    configured = os.environ.get("MP3_CLEANER_MKVTOOLNIX")
    return Path(configured) if configured else DEFAULT_MKVTOOLNIX


def _download(url: str, entry: dict[str, Any], dest: Path) -> bool:
    if not url.startswith("https://"):
        print(f"  refused: {url} is not HTTPS")
        return False
    if entry["size"] > _MAX_BYTES:
        print(f"  refused: {entry['name']} is larger than {_MAX_BYTES:,} bytes")
        return False
    # A new, empty folder for this one download.
    folder = Path(tempfile.mkdtemp(prefix="matroska-download-", dir=dest))
    target = folder / _safe_name(entry["name"])
    request = urllib.request.Request(url, headers={"User-Agent": "test-file-fetcher"})
    try:
        # HTTPS only (checked above); the bytes are never run, only hashed and read.
        with (
            urllib.request.urlopen(request, timeout=60) as response,  # nosec B310
            target.open("xb") as out,
        ):
            received = 0
            while chunk := response.read(_CHUNK):
                received += len(chunk)
                if received > entry["size"]:
                    raise ValueError("the download is larger than the manifest says")
                out.write(chunk)
    except (OSError, ValueError) as exc:
        print(f"  download failed: {exc}")
        shutil.rmtree(folder, ignore_errors=True)
        return False
    if not verified(target, entry):
        print(f"  refused: {entry['name']} does not match its SHA-256; deleted")
        shutil.rmtree(folder, ignore_errors=True)
        return False
    os.replace(target, dest / entry["name"])
    shutil.rmtree(folder, ignore_errors=True)
    return True


def _command(entry: dict[str, Any], dest: Path) -> list[str] | None:
    ffmpeg = shutil.which("ffmpeg")
    mkvmerge = mkvtoolnix_folder() / "mkvmerge.exe"
    values = {
        "{ffmpeg}": ffmpeg,
        "{mkvmerge}": str(mkvmerge) if mkvmerge.is_file() else None,
        "{out}": str(dest / entry["name"]),
    }
    command: list[str] = []
    for part in entry["command"]:
        if part in values:
            value = values[part]
            if value is None:
                return None
            command.append(value)
        elif part.startswith("{dest}/"):
            command.append(str(dest / part.removeprefix("{dest}/")))
        elif part.startswith("{inputs}/"):
            command.append(str(INPUTS / part.removeprefix("{inputs}/")))
        else:
            command.append(part)
    return command


def _generate(entry: dict[str, Any], dest: Path) -> bool:
    command = _command(entry, dest)
    if command is None:
        print("  generate: FFmpeg or mkvmerge is not available")
        return False
    target = dest / entry["name"]
    target.unlink(missing_ok=True)
    completed = subprocess.run(  # nosec B603 - an argument list of trusted local tools
        command, capture_output=True, check=False
    )
    # mkvmerge returns 1 for warnings and still writes the file.
    if completed.returncode not in {0, 1} or not target.is_file():
        print(f"  generate failed ({completed.returncode})")
        return False
    return True


def fetch(
    dest: Path,
    store: Path | None,
    *,
    download: bool,
    generate: bool,
    only: set[str] | None = None,
) -> int:
    manifest = load_manifest()
    dest.mkdir(parents=True, exist_ok=True)
    missing = 0
    for entry in manifest["files"]:
        name = _safe_name(entry["name"])
        if only and name not in only:
            continue
        target = dest / name
        if verified(target, entry):
            print(f"ok        {name}")
            continue
        if store is not None and verified(store / name, entry):
            shutil.copyfile(store / name, target)
            print(f"copied    {name}")
            continue
        url = entry.get("url")
        if download and url and _download(url, entry, dest):
            print(f"fetched   {name}")
            continue
        if generate and entry.get("command") and _generate(entry, dest):
            if verified(target, entry):
                print(f"generated {name}")
                continue
            print(f"  generated {name} differs from the manifest (another tool version?)")
        source = url or "generated: " + " ".join(entry.get("command", []))
        print(f"MISSING   {name} ({source})")
        missing += 1
    return 1 if missing else 0


def record(dest: Path) -> int:
    """Write the size and SHA-256 of every file present in ``dest`` into the manifest."""

    manifest = load_manifest()
    for entry in manifest["files"]:
        path = dest / _safe_name(entry["name"])
        if path.is_file():
            entry["size"] = path.stat().st_size
            entry["sha256"] = sha256_of(path)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the pinned Matroska test files.")
    parser.add_argument("--dest", default=os.environ.get("MP3_CLEANER_MATROSKA_TEST_FILES"))
    parser.add_argument("--store", default=os.environ.get("MP3_CLEANER_MATROSKA_TEST_STORE"))
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args(argv)
    if args.dest is None:
        parser.error("--dest (or MP3_CLEANER_MATROSKA_TEST_FILES) is required")
    dest = Path(args.dest)
    if args.record:
        return record(dest)
    return fetch(
        dest,
        None if args.store is None else Path(args.store),
        download=args.download,
        generate=args.generate,
        only=set(args.only) if args.only else None,
    )


if __name__ == "__main__":
    sys.exit(main())

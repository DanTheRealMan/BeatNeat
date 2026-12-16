"""Check the manual Windows build and stage just the two updater files and their evidence."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from scripts.generate_release_evidence import _git, _project_version, generate_release_evidence


def _check_checkout(root: Path, commit: str) -> None:
    if _git(root, "rev-parse", "HEAD") != commit or _git(root, "status", "--porcelain"):
        raise ValueError("Expected a clean checkout of the selected commit.")


def _verify_archives(root: Path, commit: str, wheel: Path, archive: Path) -> None:
    subprocess.run(
        [
            sys.executable,
            "scripts/verify_release_artifacts.py",
            "--tree",
            commit,
            "--public",
            "--wheel",
            str(wheel),
            "--sdist",
            str(archive),
        ],
        cwd=root,
        check=True,
    )


def _check_file(path: Path) -> None:
    if path.resolve(strict=True) != path or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Expected a plain, nonempty build output for {path.name}.")


def stage(root: Path, commit: str) -> None:
    root = root.resolve()
    _check_checkout(root, commit)
    version = _project_version(root)
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a three-part release version.")
    dist = root / "dist"
    installer = dist / "windows-installer" / f"beatneat-{version}-setup.exe"
    desktop = dist / "windows-app/BeatNeat/BeatNeat Desktop.exe"
    archive = dist / f"beatneat-{version}.tar.gz"
    wheel = dist / f"beatneat-{version}-py3-none-any.whl"
    for path in (installer, desktop, archive, wheel):
        _check_file(path)

    # Never reuse a staging directory. An upload of dist/ would also collect the
    # uninstalled app, its dependencies and a second, different set of checksums.
    output = dist / "setup-candidate"
    output.mkdir()
    setup_copy = output / installer.name
    archive_copy = output / archive.name
    shutil.copyfile(installer, setup_copy)
    shutil.copyfile(archive, archive_copy)
    _verify_archives(root, commit, wheel, archive_copy)

    # The native builder records the desktop and installer immediately after compilation.
    # Require all three records to agree with the copied installer and this checkout.
    proof = dist / "native-recheck"
    proof.mkdir()
    for expected in generate_release_evidence(root, (desktop, setup_copy), proof):
        recorded = dist / "release-evidence" / expected.name
        _check_file(recorded)
        if recorded.read_bytes() != expected.read_bytes():
            raise ValueError(f"Native build evidence differs in {recorded.name}.")

    evidence = generate_release_evidence(root, (setup_copy, archive_copy), output)
    files = {setup_copy, archive_copy, *evidence}
    if set(output.iterdir()) != files:
        raise ValueError("Unexpected files in the setup candidate.")
    for path in files:
        _check_file(path)
    _check_checkout(root, commit)
    print(f"Verified unsigned setup candidate for {commit}")
    print((output / "checksums.sha256").read_text(encoding="utf-8"))


if __name__ == "__main__":
    stage(Path(__file__).resolve().parents[1], os.environ["GITHUB_SHA"])

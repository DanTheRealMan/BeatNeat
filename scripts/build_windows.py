"""Build the pinned PyInstaller app bundle and optional per-user Inno installer."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path


def _project_version(root: Path) -> str:
    with (root / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def _verified_output(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    if root.resolve() not in target.parents:
        raise RuntimeError("Build output escaped the repository root.")
    return target


def _remove_build_output(root: Path, relative: str) -> Path:
    target = _verified_output(root, relative)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    return target


def _verify_bundle(bundle: Path) -> None:
    required = (
        bundle / "BeatNeat Desktop.exe",
        bundle / "beatneat.exe",
        bundle / "_internal/beatneat/assets/acoustid-application.txt",
    )
    if missing := [path.name for path in required if path.is_symlink() or not path.is_file()]:
        raise RuntimeError(f"PyInstaller did not produce {', '.join(missing)}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build BeatNeat for Windows.")
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--iscc", type=Path, help="Absolute path to Inno Setup ISCC.exe")
    parser.add_argument(
        "--keep-sqlite-package",
        action="store_true",
        help="Build with uv.lock's pysqlite3 as it is (default: upgrade to the newest first).",
    )
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        parser.error("The supported BeatNeat package is built on Windows.")
    root = Path(__file__).resolve().parents[1]
    if not args.keep_sqlite_package:
        # 0.7.95: every installer carries the newest bundled SQLite (pysqlite3), since an
        # installed build cannot update it itself (scripts/check_sqlite_package.py).
        subprocess.run(
            [sys.executable, str(root / "scripts/check_sqlite_package.py"), "--upgrade", "--sync"],
            cwd=root,
            check=True,
        )
    version = _project_version(root)
    app_output = _remove_build_output(root, "dist/windows-app")
    work_output = _remove_build_output(root, "build/pyinstaller")
    environment = os.environ.copy()
    environment.setdefault("SOURCE_DATE_EPOCH", "0")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(app_output),
            "--workpath",
            str(work_output),
            str(root / "packaging" / "windows" / "beatneat.spec"),
        ],
        cwd=root,
        env=environment,
        check=True,
    )
    bundle = app_output / "BeatNeat"
    executable = bundle / "BeatNeat Desktop.exe"
    _verify_bundle(bundle)
    print(f"Built Windows application: {executable}")
    if args.skip_installer:
        _generate_release_evidence(root, executable)
        return 0
    iscc = args.iscc or (Path(command) if (command := shutil.which("ISCC.exe")) else None)
    if iscc is None or not iscc.is_file():
        raise RuntimeError(
            "Inno Setup 6 ISCC.exe is required for the per-user installer. "
            "Install it from https://jrsoftware.org/isinfo.php or use --skip-installer."
        )
    subprocess.run(
        [str(iscc), f"/DAppVersion={version}", str(root / "packaging/windows/beatneat.iss")],
        cwd=root,
        check=True,
    )
    installer = _verified_output(root, f"dist/windows-installer/beatneat-{version}-setup.exe")
    if not installer.is_file():
        raise RuntimeError("Inno Setup did not produce the expected installer executable.")
    _generate_release_evidence(root, executable, installer)
    print(f"Built per-user installer under {_verified_output(root, 'dist/windows-installer')}")
    return 0


def _generate_release_evidence(root: Path, *artifacts: Path) -> None:
    command = [
        sys.executable,
        str(root / "scripts/generate_release_evidence.py"),
        "--output-dir",
        str(root / "dist/release-evidence"),
    ]
    for artifact in artifacts:
        command.extend(("--artifact", str(artifact)))
    subprocess.run(command, cwd=root, check=True)


if __name__ == "__main__":
    raise SystemExit(main())

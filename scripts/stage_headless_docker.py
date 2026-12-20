"""Stage an offline Docker context from explicit, already available inputs."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_ROOT: Final = Path(__file__).resolve().parents[1]
_DOCKERFILE: Final = _ROOT / "packaging" / "docker" / "Dockerfile"
_APP_WHEEL = re.compile(r"beatneat-[a-zA-Z0-9_.+-]+-py3-none-any\.whl")


def _regular_file(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file at {path}.")


def _digest(path: Path) -> str:
    with path.open("rb") as contents:
        return hashlib.file_digest(contents, "sha256").hexdigest()


def _verify_digest(path: Path, expected: str) -> None:
    _regular_file(path)
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or _digest(path) != expected:
        raise ValueError(f"Expected SHA-256 does not match {path.name}.")


def stage_context(
    context: Path,
    *,
    uv_binary: Path,
    uv_sha256: str,
    app_wheel: Path,
    app_sha256: str,
    wheelhouse: Path,
    addons: str = "",
) -> None:
    """Read the named artifacts and export locked requirements into a fresh context."""
    selected = addons.split(",") if addons else []
    with (_ROOT / "pyproject.toml").open("rb") as project:
        available = tomllib.load(project)["project"]["optional-dependencies"]
    if any(key not in available for key in selected) or len(selected) != len(set(selected)):
        raise ValueError("Choose unique add-ons from " + ", ".join(sorted(available)) + ".")
    if context.exists() or context.is_symlink() or context.is_junction():
        raise ValueError("Choose a new Docker context directory.")
    if not _APP_WHEEL.fullmatch(app_wheel.name):
        raise ValueError("Choose the verified BeatNeat application wheel.")
    _verify_digest(uv_binary, uv_sha256)
    _verify_digest(app_wheel, app_sha256)
    if wheelhouse.is_symlink() or wheelhouse.is_junction() or not wheelhouse.is_dir():
        raise ValueError("Choose a regular directory containing the locked dependency wheels.")
    if context.resolve().is_relative_to(wheelhouse.resolve()):
        raise ValueError("Keep the Docker context outside the dependency wheelhouse.")
    dependencies = sorted(wheelhouse.iterdir())
    if not dependencies or any(wheel.suffix != ".whl" for wheel in dependencies):
        raise ValueError("The dependency wheelhouse must contain only wheel files.")
    for wheel in dependencies:
        _regular_file(wheel)

    context.mkdir()
    (context / "application").mkdir()
    staged_app = context / "application" / app_wheel.name
    staged_uv = context / "uv"
    shutil.copyfile(_DOCKERFILE, context / "Dockerfile")
    shutil.copyfile(
        _DOCKERFILE.with_name("Dockerfile.dockerignore"), context / "Dockerfile.dockerignore"
    )
    shutil.copyfile(uv_binary, staged_uv)
    shutil.copyfile(app_wheel, staged_app)
    _verify_digest(staged_uv, uv_sha256)
    _verify_digest(staged_app, app_sha256)
    (context / "wheelhouse").mkdir()
    for wheel in dependencies:
        shutil.copyfile(wheel, context / "wheelhouse" / wheel.name)
    (context / "addon-selection.txt").write_text(addons + "\n", encoding="ascii")
    extra_flags = [argument for key in selected for argument in ("--extra", key)]
    subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--offline",
            "--no-config",
            "--no-dev",
            "--no-emit-project",
            "--no-header",
            *extra_flags,
            "--format",
            "requirements-txt",
            "--output-file",
            str((context / "requirements.txt").resolve()),
        ],
        cwd=_ROOT,
        env={**os.environ, "UV_NO_ENV_FILE": "1"},
        timeout=60,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--uv-binary", type=Path, required=True)
    parser.add_argument("--uv-sha256", required=True)
    parser.add_argument("--app-wheel", type=Path, required=True)
    parser.add_argument("--app-sha256", required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument(
        "--with", dest="addons", default="", help="comma-separated extras from pyproject.toml"
    )
    args = parser.parse_args(argv)
    try:
        stage_context(**vars(args))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Public package contract tests."""

import tomllib
from pathlib import Path


def test_package_exposes_name_and_version() -> None:
    """The package exposes stable application identity metadata."""
    from beatneat import APP_NAME, __version__

    assert APP_NAME == "BeatNeat"
    project = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert __version__ == project["project"]["version"]

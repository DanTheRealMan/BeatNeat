"""Guided setup must work even when the application environment is gone."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_installer_helpers_need_only_the_standard_library(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[3] / "src"
    # The native launch helpers and Qt screens run in the packaged environment.
    # __main__ runs setup on import. Exercise its cli module without starting it.
    probe = """
import importlib
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
packaged = {"native_backup", "native_uninstall", "setup_qt", "setup_qt_runtime"}
for path in sorted((Path(sys.argv[1]) / "beatneat" / "installer").glob("*.py")):
    if path.stem not in packaged | {"__main__", "__init__"}:
        importlib.import_module("beatneat.installer." + path.stem)

# Delayed imports on removal. Never enumerate the computer's actual profiles.
from beatneat.application import filesystem_safety, plugin_sandbox_cleanup as cleanup
from beatneat.application import plugin_sandbox_windows as windows
with patch.object(windows, "registered_profiles", return_value=["Example.Test", "Other"]):
    expected = ("Example.Test",) if sys.platform == "win32" else ()
    assert cleanup.profiles(prefix="Example") == expected
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", probe, str(source)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr

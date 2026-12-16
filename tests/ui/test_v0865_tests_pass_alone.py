"""0.8.65: a test that once passed only after other tests passes alone too.

``test_the_recommended_choice_says_so`` built a settings widget without a QApplication of its
own. After another test it found that test's QApplication; alone, building the widget ended the
process. It is run here by itself in a fresh interpreter.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.timeout(480)  # a whole pytest start on a busy computer; the child says where it is
@pytest.mark.parametrize(
    "node", ["tests/ui/test_v0825_ui_fixes.py::test_the_recommended_choice_says_so"]
)
def test_it_passes_in_a_fresh_interpreter(node: str) -> None:
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    environment.pop("PYTEST_XDIST_WORKER", None)
    finished = subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist"),
            *("-o", "faulthandler_timeout=300", "--timeout=360", node),
        ],
        cwd=_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=420,
        check=False,
    )
    assert finished.returncode == 0, finished.stdout[-2000:] + finished.stderr[-2000:]
    assert "1 passed" in finished.stdout

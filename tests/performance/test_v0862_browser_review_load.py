"""Review in a browser under load on a large sandbox (0.8.62, T0913).

The same synthetic load as ``scripts/browser_review_scale.py``: two threads spinning Python
and a third approving and withdrawing decisions, in the server's own process, while the browser
asks for first pages and filtered pages for 20 seconds. Before the reads moved to worker
processes, a first page took 3 to 24 s under it (the GIL convoy of every SQLite step).

It needs a copy of a large synthetic sandbox (``scripts/seed_scale_sandbox.py``; it writes
decisions to it): set ``MP3_CLEANER_SCALE_SANDBOX_COPY`` to the copy's ``mp3-cleaner-uat-*``
folder. Without it the test skips.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.performance

P95_MS = 600.0
MAX_MS = 2_500.0
LOOP_P95_MS = 50.0


def _harness() -> Any:
    path = Path(__file__).resolve().parents[2] / "scripts" / "browser_review_scale.py"
    spec = importlib.util.spec_from_file_location("browser_review_scale", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.allow_loopback  # the module's marker is the performance lane's exact one
def test_requests_under_load_meet_their_p95_and_maximum() -> None:
    copy = os.environ.get("MP3_CLEANER_SCALE_SANDBOX_COPY")
    if not copy:
        pytest.skip("set MP3_CLEANER_SCALE_SANDBOX_COPY to a copy of a large synthetic sandbox")
    from beatneat.application.interpreter_lock import answer_while_working

    harness = _harness()
    # As the automation API server runs: requests are answered while Python works.
    restore = answer_while_working()
    try:
        report = harness._load_only(harness._guard(Path(copy)))
    finally:
        restore()
    assert report["reads_in_workers"] is True, report
    requests = report["requests_under_load"]
    assert requests["n"] >= 10
    assert requests["p95_ms"] <= P95_MS, requests
    assert requests["max_ms"] <= MAX_MS, requests
    assert report["event_loop_under_load"]["p95_ms"] <= LOOP_P95_MS, report
    assert not report["busy_answers_under_load"], report

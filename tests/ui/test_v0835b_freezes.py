"""0.8.35 (part QB): the last freezes of the Review cover search and the Tools audits.

* The automatic cover search a Review selection starts built its provider clients (five HTTP
  transports, each loading the certificate store) on the GUI thread. The lookup's worker builds
  the service now, once per settings, shared by later lookups.
* Each Tools audit runs as a long-lived build in the desktop: no full garbage collection while it
  runs (55-174 ms each on production, on the audit's worker, with the interpreter lock held).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import artist_names_tool, tool_adapters_tags, tool_catalog, whole_check_tool
from beatneat.ui.main_window import MainWindow


def test_the_cover_search_service_is_built_by_the_worker_once_per_settings(
    qtbot: Any, tmp_path: Path
) -> None:
    built: list[tuple[UserSettings, str]] = []
    release = threading.Event()

    def factory(settings: UserSettings) -> object:
        built.append((settings, threading.current_thread().name))
        release.wait(5)
        return object()

    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(online_lookup_enabled=True),
        artwork_service_factory=factory,
    )
    qtbot.addWidget(window)
    controller = window.artwork_lookup_controller
    settings = window._user_settings

    source = controller._artwork_service_for(settings)
    assert built == []  # asking for it builds nothing on the GUI thread
    results: list[object] = []
    workers = [
        threading.Thread(target=lambda: results.append(source()), name=f"lookup-{index}")
        for index in range(4)
    ]
    for worker in workers:
        worker.start()
    release.set()
    for worker in workers:
        worker.join(10)
    assert len(built) == 1 and built[0][1].startswith("lookup-")
    assert len(results) == 4 and all(result is results[0] for result in results)
    assert controller._artwork_service_for(settings)() is results[0]
    other = UserSettings(online_lookup_enabled=True, cache_ttl_days=settings.cache_ttl_days + 1)
    assert controller._artwork_service_for(other)() is not results[0]
    assert len(built) == 2


class _Service:
    def audit_artist_names(self, **_kwargs: object) -> dict[str, object]:
        return {"items": [], "summary": {}, "sources": {}, "next_offset": None}

    def _page(self, **_kwargs: object) -> dict[str, object]:
        return {"items": [], "offset": 0, "scanned": 0, "written_files_total": 0, "limit": 100}

    audit_release_ids = audit_credits = audit_comment_frames = _page


@pytest.mark.parametrize("key", ["artist_names", "release_ids", "credits", "comment_frames"])
def test_each_tools_audit_runs_as_a_long_lived_build(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered: list[str] = []

    @contextmanager
    def recorded() -> Iterator[None]:
        entered.append("in")
        yield
        entered.append("out")

    # Release IDs, Credits and Copied comments share the check of ``whole_check_tool``.
    for module in (tool_adapters_tags, artist_names_tool, whole_check_tool):
        monkeypatch.setattr(module, "long_lived_build", recorded)
    adapter = tool_catalog.ADAPTERS[key]
    outcome = adapter.audit(_Service(), lambda *_args: None, lambda: False)

    assert entered == ["in", "out"]
    assert outcome.rows == ()

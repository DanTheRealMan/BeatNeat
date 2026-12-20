"""0.8.65: the Genre explorer's plays check beside the automation server.

The shared plays cache answers at once; the server is asked afterwards, only for Owned and
played, for what it alone knows (its running read and its last attempt). A server that is slow,
silent or gone never greys a view, and its Pause and Cancel stay in place between two answers.
Only Owned and played shows the status, so only it has every play and account summed.

Synthetic tracks, a fake Plex server and a stand-in automation server; no network.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.test_v0864_played_fallback_ui import CacheControl
from tests.ui.test_v0864_played_in_review_ui import Sample, _at, _rock, make_sample
from tests.ui.test_v0864_played_in_ui import _played_item, _section
from tests.ui.test_v0864_played_in_ui import plex_library as plex_library
from tests.unit.application.plex_plays_support import FakeHistory

from beatneat.application.genre_history.cube import CUBES
from beatneat.application.plex_plays import PlexPlaysKeeper
from beatneat.automation import plex_plays_operations
from beatneat.automation.desktop_server import API_SERVER_KIND, DesktopServerUnavailable
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.genres_time_section import GenresTimeSection
from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

WAIT = 8_000
HOLDER = LeaseHolder(API_SERVER_KIND, os.getpid(), "synthetic-host:1:writer")


class Server:
    """The automation server: it reads all plays again, and answers only while ``open``."""

    def __init__(self, cache: CacheControl) -> None:
        self.cache = cache
        self.reading = True
        self.failure = ""
        self.last_attempt: dict[str, Any] | None = None
        self.asked = Event()
        self.open = Event()
        self.open.set()
        self.calls = 0

    def local(self) -> dict[str, Any]:
        """What the shared plays cache says in this program."""

        return {
            **self.cache.status(),
            "reading_elsewhere": self.reading,
            "reader_process_id": HOLDER.process_id if self.reading else None,
        }

    def connect(self, *, expected_holder: LeaseHolder) -> Server:
        assert expected_holder == HOLDER
        return self

    def call(self, operation: str, _arguments: Mapping[str, Any]) -> dict[str, Any]:
        assert operation == plex_plays_operations.STATUS
        self.calls += 1
        self.asked.set()
        assert self.open.wait(20)
        if self.failure:
            raise DesktopServerUnavailable(self.failure)
        return {
            **self.cache.status(),
            "reading": self.reading,
            "progress": {"again": True, "tracks": 1_234} if self.reading else {},
            "last_attempt": self.last_attempt,
        }


@pytest.fixture
def server(tmp_path: Path, plex_library: Any, monkeypatch: pytest.MonkeyPatch) -> Server:
    found = Server(CacheControl(tmp_path / "cache"))
    monkeypatch.setattr(plex_plays_operations, "status", lambda _service: found.local())
    lease = SimpleNamespace(tool_server_holder=lambda: HOLDER, connect_tool_server=found.connect)
    control = DesktopPlexPlays(SimpleNamespace(writer_lease_controller=lease))
    monkeypatch.setattr(control, "service", SimpleNamespace)
    plex_library.plays_control = control
    return found


def _idle(qtbot: Any, section: GenresTimeSection) -> None:
    qtbot.waitUntil(
        lambda: not section._played_runner.busy and not section._server_runner.busy, timeout=WAIT
    )


def test_the_cache_answers_first_and_the_servers_controls_stay_between_its_answers(
    qtbot: Any, plex_library: Any, server: Server
) -> None:
    section = _section(qtbot, plex_library)
    section._background = lambda: True  # type: ignore[method-assign]
    server.open.clear()
    section.show_view("played")
    view = section._owned_view()
    assert view is not None
    qtbot.waitUntil(server.asked.is_set, timeout=WAIT)
    # The server has not answered: the view and Played in already follow the local cache.
    assert _played_item(section).isEnabled() and section._played_problem == ""
    assert "Reading plays from Plex" in view.freshness.text()
    assert not view.pause_button.isVisible()
    server.open.set()
    _idle(qtbot, section)
    assert view.pause_button.isVisible() and view.cancel_button.isVisible()
    assert "The automation server is reading all plays from Plex again" in view.freshness.text()
    # The next check waits for a slow answer: nothing it had shown goes meanwhile.
    server.open.clear()
    server.asked.clear()
    section.check_plays()
    qtbot.waitUntil(server.asked.is_set, timeout=WAIT)
    assert view.pause_button.isVisible() and view.cancel_button.isVisible()
    assert "1,234 tracks so far" in view.freshness.text()
    # Its read ended: the local cache says so at once, whatever the server does.
    server.reading = False
    section.check_plays()
    qtbot.waitUntil(lambda: not view.pause_button.isVisible(), timeout=WAIT)
    assert view.read_button.isEnabled()
    server.open.set()
    _idle(qtbot, section)


def test_only_owned_and_played_asks_the_server(
    qtbot: Any, plex_library: Any, server: Server
) -> None:
    section = _section(qtbot, plex_library)
    for view in ("stream", "decades", "stream"):
        section.show_view(view)
        section.check_plays()
    assert server.calls == 0 and _played_item(section).isEnabled()
    section.show_view("played")
    assert server.calls > 0


def test_a_server_that_does_not_answer_is_named_only_while_it_reads(
    plex_library: Any, server: Server
) -> None:
    control = plex_library.plays_control
    server.failure = "The automation server did not answer."
    assert control.status()["reader_connection_error"] == server.failure
    assert control.local_status()["reader_connection_error"] == server.failure
    server.reading = False
    assert "reader_connection_error" not in control.local_status()
    assert "reader_connection_error" not in control.status()


def test_the_last_attempt_shown_is_the_newer_of_this_programs_and_the_servers(
    plex_library: Any, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = plex_library.plays_control
    server.reading = False
    server.last_attempt = {"status": "kept", "finished_at": "2026-12-12T10:00:00+00:00"}
    assert control.status()["last_attempt"] == server.last_attempt
    assert control.local_status()["last_attempt"] == server.last_attempt
    # Read plays from Plex now, pressed here afterwards, failed: that is the news.
    here = {"status": "failed", "finished_at": "2026-12-12T11:00:00+00:00"}
    monkeypatch.setattr(
        plex_plays_operations,
        "status",
        lambda _service: {**server.local(), "last_attempt": here},
    )
    assert control.local_status()["last_attempt"] == here
    assert control.status()["last_attempt"] == here


def test_only_owned_and_played_sums_the_plays(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample: Sample = make_sample(tmp_path)
    assert sample.publish()["history_read"]
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    monkeypatch.setattr(
        plex_plays_operations, "status", lambda _service: keeper.status("synthetic")
    )
    summed: list[str] = []
    summary = PlexPlaysStore.summary

    def counted(store: PlexPlaysStore, configuration: str) -> Any:
        summed.append(configuration)
        return summary(store, configuration)

    monkeypatch.setattr(PlexPlaysStore, "summary", counted)
    control = DesktopPlexPlays(SimpleNamespace())
    monkeypatch.setattr(control, "service", SimpleNamespace)
    section = _section(qtbot, sample.desktop(control))
    section.show_view("stream")
    section.set_basis("played")
    section.set_year_range(2021, 2021)
    assert _rock(section).tracks == 1
    section.show_view("decades")
    section.show_view("stream")
    assert summed == []
    section.show_view("played")
    assert summed
    # Back on Streams: nothing summed again, and nothing moved only because less was asked.
    generation, count = section._changed_at.get("plays"), len(summed)
    section.show_view("stream")
    section.check_plays()
    assert section._changed_at.get("plays") == generation and len(summed) == count
    # A newer read is still seen there.
    sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 10))
    assert sample.publish()["history_read"]
    section.check_plays()
    assert _rock(section).tracks == 2 and len(summed) == count
    CUBES.clear()

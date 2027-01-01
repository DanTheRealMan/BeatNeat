"""0.8.61: Tools > Missing albums, its read-only steps, its CSV export and its start from a
Library track (0.9.9: on the redesigned page; more in ``test_v099k_missing_albums.py``). A fake
MusicBrainz discography answers every page; nothing reaches the network, and only the CSV file the
test chooses is written."""

from __future__ import annotations

import csv
import io
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from tests.albums_fixtures import SeedTrack, seed_tracks
from tests.unit.automation.test_v0861_missing_albums import (
    ARTIST,
    ARTIST_ID,
    OTHER_ID,
    FakeMusicBrainz,
    FakeSearch,
    _sources,
)

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.providers.musicbrainz_artist_profile import ArtistCandidate
from beatneat.ui.missing_albums_tool import (
    EXPORT_CSV,
    USE_ARTIST,
    MissingAlbumsTool,
    parse_years,
    report_arguments,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, tool_steps
from beatneat.ui.tool_run import READ_ONLY_STEP_NAMES, ToolRunPage
from beatneat.ui.tool_steps import PAGE_REVIEW
from beatneat.ui.track_context_menu import menu_action

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def service(tmp_path: Path) -> Any:
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    seed_tracks(
        opened.session_factory,
        tmp_path / "Library",
        (
            SeedTrack("Glasshouse", ARTIST, "Intro", artist=ARTIST, track=1),
            SeedTrack("Northern Shore", ARTIST, "Tide", artist=ARTIST, track=1),
        ),
    )
    try:
        yield opened
    finally:
        opened.close()


def _page(qtbot: Any, service: Any) -> ToolRunPage:
    page = ToolRunPage(lambda: service, confirm=lambda _parent, _spec: True)
    qtbot.addWidget(page)
    page.resize(1100, 700)
    page.show()
    return page


def _wait(qtbot: Any, page: ToolRunPage) -> None:
    qtbot.waitUntil(lambda: not page.busy, timeout=15_000)
    QApplication.processEvents()


def test_the_years_and_the_filters_become_the_operations_arguments() -> None:
    assert parse_years("") == (None, None)
    assert parse_years("1994") == (1994, 1994)
    assert parse_years("1990-1999") == (1990, 1999)
    assert parse_years("1990 \N{EN DASH} 1999") == (1990, 1999)
    assert parse_years("1990-") == (1990, None)
    assert parse_years("-1999") == (None, 1999)
    with pytest.raises(ValueError, match="Years"):
        parse_years("the nineties")
    with pytest.raises(ValueError, match="Type an artist"):
        report_arguments({"artist": "  "}, {})
    arguments = report_arguments(
        {"artist": " Juniper  Vale ", "years": "2015-", "types": "ep", "releases": "all"},
        {"junipervale": ARTIST_ID},
    )
    assert arguments == {
        "artist": "Juniper Vale",
        # 0.9.9: the albums you have are always read with the missing ones, under their own chip.
        "include_owned": True,
        "types": ["ep"],
        "official_only": False,
        "year_from": 2015,
        "artist_id": ARTIST_ID,
    }
    preset = report_arguments({"artist": ARTIST, "types": "albums"}, {})
    assert preset["types"] == ["album"] and preset["include_owned"] is True
    assert "types" not in report_arguments({"artist": ARTIST, "types": ""}, {})


def test_the_tool_only_reads_and_exports_only_a_whole_report(
    qtbot: Any, service: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert TOOLS_BY_KEY["missing_albums"].writes is False
    assert tool_steps("missing_albums") == READ_ONLY_STEP_NAMES
    assert isinstance(ADAPTERS["missing_albums"], MissingAlbumsTool)
    client = FakeMusicBrainz()
    _sources(monkeypatch, client)
    target = tmp_path / "Exports" / "missing.csv"
    target.parent.mkdir()
    asked: list[str] = []

    def choose(artist: str) -> Path:
        asked.append(artist)
        return target

    tool = MissingAlbumsTool(choose_path=choose)
    page = _page(qtbot, service)
    page.open_tool(tool, last_audit=None)
    page.set_filter_values({"artist": ARTIST, "types": "all"})
    tool._chosen["junipervale"] = ARTIST_ID
    page.audit()
    _wait(qtbot, page)
    titles = [row.cells[0] for row in page.visible_rows()]
    assert "Ember Tides" in titles and "Glasshouse" not in titles
    assert all(not row.selectable for row in page.rows)
    assert page.table.isColumnHidden(0)  # no check boxes: nothing to write
    assert page.current_step() == PAGE_REVIEW
    by_title = {row.cells[0]: row for row in page.rows}
    assert by_title["Small Hours"].cells[1:] == ("EPs", "2017-10", "Missing")
    assert "no file of yours" in by_title["Small Hours"].why

    # The export writes the listed albums, with the filters of their check, and reads nothing.
    requests = len(client.requests)
    page.set_filter_values({"types": "single", "releases": "all"})
    page.run_action(EXPORT_CSV)
    _wait(qtbot, page)
    assert asked == [ARTIST]
    assert len(client.requests) == requests
    data = target.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")  # UTF-8 with a byte-order mark
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert {row["title"].lstrip("'") for row in rows} == set(titles)
    assert not target.with_name("missing.csv.partial").exists()

    # A run that could not read the whole discography is not exported, and no file is asked.
    target.unlink()
    client.fail_at = 0
    page.audit()
    _wait(qtbot, page)
    assert "MusicBrainz did not answer" in page.note_label.text()
    assert not page.rows  # nothing was read: there is nothing to export
    page.run_action(EXPORT_CSV)
    _wait(qtbot, page)
    assert asked == [ARTIST] and not target.exists()


def test_pause_keeps_the_results_and_continue_reads_on(
    qtbot: Any, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0861_missing_albums import OFFICIAL, _group

    fillers = [_group(200 + n, f"Single {n:03d}", "Single", date="2001") for n in range(140)]
    client = FakeMusicBrainz([*OFFICIAL, *fillers])
    _sources(monkeypatch, client)
    gate = threading.Event()
    original: Callable[..., dict[str, Any]] = client.request_json

    def slow(request: Any) -> dict[str, Any]:
        result = original(request)
        if "offset=0&" in request.url:
            gate.wait(10)
        return result

    client.request_json = slow  # type: ignore[method-assign]
    tool = MissingAlbumsTool()
    tool._chosen["junipervale"] = ARTIST_ID
    page = _page(qtbot, service)
    page.open_tool(tool, last_audit=None)
    page.set_filter_values({"artist": ARTIST, "types": "single"})
    page.audit()
    qtbot.waitUntil(lambda: len(client.requests) == 1, timeout=10_000)
    # 0.8.61 (job controls): Pause keeps the results for Continue (it was Stop).
    page.pause()
    gate.set()
    _wait(qtbot, page)
    assert len(page.visible_rows()) == len(page.rows) == 91
    assert page.headline_label.text() == "91 found so far"
    assert page.audit_run.can_continue
    # 0.9.9: with another artist or type on the page it does not go on (two scopes in one list).
    asked = len(client.requests)
    page.set_filter_values({"types": "albums", "artist": "Someone Else"})
    page.continue_audit()
    assert not page.busy and len(client.requests) == asked and len(page.rows) == 91
    # With the first run's filters back it does.
    page.set_filter_values({"types": "single", "artist": ARTIST})
    page.continue_audit()
    _wait(qtbot, page)
    assert len(page.rows) == 141
    assert page.headline_label.text() == "141 missing of 141"
    titles = [row.cells[0] for row in page.rows]
    assert titles[:2] == ["Single 000", "Single 001"] and titles[-1] == "Ember"
    assert len({row.key for row in page.rows}) == 141


def test_several_artists_of_the_name_are_offered_and_one_is_used(
    qtbot: Any, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = FakeSearch(
        ArtistCandidate(artist_id=ARTIST_ID, name=ARTIST, disambiguation="folk band"),
        ArtistCandidate(artist_id=OTHER_ID, name=ARTIST, disambiguation="DJ"),
    )
    _sources(monkeypatch, FakeMusicBrainz(), search)
    tool = MissingAlbumsTool()
    page = _page(qtbot, service)
    page.open_tool(tool, last_audit=None)
    page.set_filter_values({"artist": ARTIST})
    page.audit()
    _wait(qtbot, page)
    assert [row.cells[0] for row in page.rows] == [f"{ARTIST} · folk band", f"{ARTIST} · DJ"]
    assert page.headline_label.text() == f"Which {ARTIST}?"
    page.table.selectRow(0)
    QApplication.processEvents()
    page.run_action(USE_ARTIST)
    _wait(qtbot, page)
    qtbot.waitUntil(lambda: any(row.cells[0] == "Ember Tides" for row in page.rows), timeout=15_000)
    assert tool._chosen == {"junipervale": ARTIST_ID}


def test_a_library_track_opens_the_tool_for_its_artist(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.main_window import MainWindow

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(
        factory,
        tmp_path / "Music",
        (SeedTrack("Glasshouse", ARTIST, "Intro", artist=ARTIST, track=1),),
    )
    _sources(monkeypatch, FakeMusicBrainz())
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    try:
        qtbot.waitUntil(lambda: window.library_page.inventory_table.model().rowCount() == 1)
        window.library_page.inventory_table.selectRow(0)
        installer = window.track_menu_controller.installers["library"]
        menu = installer.build()
        assert menu is not None
        action = menu_action(menu, "missing_albums")
        assert action is not None and action.text() == "Missing albums of this artist…"
        assert action.property("trackGroup") == "identify"
        ADAPTERS["missing_albums"]._chosen["junipervale"] = ARTIST_ID
        action.trigger()
        page = window.tools_workspace.run_page
        assert window.current_workspace() == Workspace.TOOLS
        assert page.adapter is ADAPTERS["missing_albums"]
        assert page.filter_value("artist") == ARTIST
        assert not page.busy and not page.rows
        assert "search hint" in page._view.shell.header.description_label.text()
        page.audit_button.click()
        qtbot.waitUntil(lambda: not page.busy and bool(page.rows), timeout=20_000)
        assert "Ember Tides" in [row.cells[0] for row in page.rows]

        # A compilation's track names its own artist; a Various Artists album has no item.
        from types import SimpleNamespace

        monkeypatch.setattr(
            window.library_actions_controller,
            "first_selected_inventory_record",
            lambda: SimpleNamespace(album_artist="Various Artists", artist="Saltmarsh Choir"),
        )
        assert window.tools_wiring.selected_artist() == "Saltmarsh Choir"
        controller = window.track_menu_controller
        assert controller._missing_albums_item("Various Artists", Workspace.LIBRARY) is None
        assert controller._missing_albums_item("Saltmarsh Choir", Workspace.LIBRARY) is not None
    finally:
        ADAPTERS["missing_albums"]._chosen.clear()
        window.writer_lease_controller._database_writer = None
        window.close()


def test_a_long_report_lists_a_page_at_a_time(qtbot: Any, service: Any) -> None:
    """5,000 albums (the most one check reads) fill a page of the table, not all of it; the
    chips and the heading count them all."""

    class LongReport(MissingAlbumsTool):
        pass

    albums = [
        {
            "release_group_id": f"group-{n}",
            "title": f"Album {n:04d}",
            "release_type": "album",
            "first_release_date": "2001",
            "in_library": n % 5 == 0,
            "matched_by": "title" if n % 5 == 0 else None,
            "library_albums": [f"Album {n:04d}"] if n % 5 == 0 else [],
        }
        for n in range(5_000)
    ]

    class Service:
        def missing_albums_report(self, **_arguments: Any) -> dict[str, Any]:
            return {
                "status": "complete",
                "artist": {"name": ARTIST, "found_by": "library"},
                "albums": albums,
                "groups": [{"release_type": "album", "missing": 4_000, "in_library": 1_000}],
                "read": 5_000,
                "total": 5_000,
            }

    page = _page(qtbot, Service())
    page.open_tool(LongReport(), last_audit=None)
    page.set_filter_values({"artist": ARTIST})
    page.audit()
    _wait(qtbot, page)
    assert page.headline_label.text() == "4,000 missing of 5,000"
    assert page.table.rowCount() == page._result_page_size < 5_000
    page.set_filter_values({"show": "both"})
    assert len(page.visible_rows()) == 5_000
    assert page.select_key("group-4999")
    assert page.table.item(page.table.rowCount() - 1, 1).text() == "Album 4999"

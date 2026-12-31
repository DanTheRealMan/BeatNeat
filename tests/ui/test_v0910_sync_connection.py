"""0.9.10: Sync to Plex tests the saved connection itself, and what is wrong with it stays.

The owner's report: with "Selected tracks" or "Folders in Scan Scope" no files showed up. The
page asked for a test in Settings, and choosing a card wiped that off: an empty list was left,
with a button that was off."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.plex_connection_check import check_saved_connection
from beatneat.application.plex_integration import (
    PlexAccessRefusedError,
    PlexIntegrationError,
    PlexLibrary,
    PlexServerStatus,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import PlexVerificationRepository, UserSettingsRepository
from beatneat.db.sync_tracks import ListedTracks
from beatneat.ui import review_messages as msg
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.plex_sync_form import FOLDERS, TRACKS, PlexSyncForm
from beatneat.ui.tool_status_line import OutcomeCard

WAIT_MS = 20_000
_NAMES = ("Lantern Song", "Cinder", "Pier")


class _Server:
    """A made-up Plex server, as the connection test asks it."""

    def __init__(self) -> None:
        self.problem: Exception | None = None
        self.libraries = (PlexLibrary("1", "Music", "artist", ("/music",)),)
        self.asked = 0

    def status(self) -> PlexServerStatus:
        self.asked += 1
        if self.problem is not None:
            raise self.problem
        return PlexServerStatus("Lantern", "1.0", "made-up", True)

    def list_music_libraries(self) -> tuple[PlexLibrary, ...]:
        return self.libraries


@pytest.mark.parametrize(
    ("root", "locations", "problem"),
    [
        ("/music", ("/music",), ""),
        ("/music/Albums", ("/music",), ""),
        ("/data", ("/data/music", "/more"), ""),
        ("/share/Music", ("/share/CACHEDEV1_DATA/Music",), ""),
        ("/music", (), ""),
        ("/music", ("/songs",), "mapping"),
    ],
)
def test_the_connection_test_compares_the_mapped_folder_with_the_librarys(
    root: str, locations: tuple[str, ...], problem: str
) -> None:
    server = _Server()
    server.libraries = (PlexLibrary("1", "Music", "artist", locations),)
    assert check_saved_connection(server, library_key="1", plex_root=root) == problem


def test_the_connection_test_names_what_stands_in_the_way() -> None:
    server = _Server()
    assert check_saved_connection(server, library_key="2", plex_root="/music") == "library"
    server.problem = PlexAccessRefusedError("HTTP 401", status=401)
    assert check_saved_connection(server, library_key="1", plex_root="/music") == "refused"
    server.problem = PlexIntegrationError("Plex server is unavailable.")
    assert check_saved_connection(server, library_key="1", plex_root="/music") == "unreachable"


def test_what_a_tool_needs_stands_until_it_is_met(qtbot: Any) -> None:
    card = OutcomeCard()
    qtbot.addWidget(card)
    pressed: list[str] = []
    card.show_need(
        "Plex needs its token.", actions=(("Open settings", lambda: pressed.append("x")),)
    )
    assert not card.isHidden() and card.close_button.isHidden()

    card.show_outcome("")  # another scope was chosen
    assert card.message_label.text() == "Plex needs its token." and not card.isHidden()
    button = card.buttons[0]
    card.show_need("Plex needs its token.", actions=(("Open settings", lambda: None),))
    assert card.buttons == [button]  # the focus stays on it

    card.show_outcome("Choose a folder first.")
    assert card.message_label.text() == "Choose a folder first."
    card.close_button.click()
    assert card.message_label.text() == "Plex needs its token."

    card.show_need("")
    assert card.isHidden() and card.buttons == []


@pytest.fixture
def owner(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A window with complete Plex settings that nobody tested, and three selected tracks."""

    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:beatneat/plex",
        plex_library_key="1",
        plex_windows_root=str(tmp_path / "Music"),
        plex_server_root="/music",
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    controller, server = window.plex_sync_controller, _Server()
    compared: list[list[str]] = []

    def preview(paths: list[Path], **_options: Any) -> dict[str, Any]:
        if server.problem is not None:
            raise ValueError("Plex connection test failed; verify the server and stored token.")
        compared.append([path.stem for path in paths])
        return {
            "confirmation_id": "one",
            "preview": {
                "sources": [{"path": str(path)} for path in paths],
                "comparisons": [
                    {
                        "source_path": str(path),
                        "status": "different",
                        "differences": {"title": (path.stem, "Old")},
                        "expected": {"title": path.stem},
                    }
                    for path in paths
                ],
            },
        }

    service = SimpleNamespace(
        preview_plex_sync=preview,
        preview_plex_folder_sync=lambda _roots, **options: preview(list(paths), **options),
    )
    paths = tuple(tmp_path / "Music" / f"{name}.mp3" for name in _NAMES)
    monkeypatch.setattr(
        "beatneat.ui.plex_sync_controller.PlexClient", lambda _url, *, token: server
    )
    monkeypatch.setattr(
        "beatneat.ui.plex_sync_controller.SecureCredentialResolver",
        lambda: SimpleNamespace(resolve=lambda _reference: "made-up"),
    )
    monkeypatch.setattr(controller, "_new_sync_service", lambda: _SyncService(lambda: service))
    monkeypatch.setattr(controller, "selected_sync_roots", lambda: (tmp_path / "Music",))
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: len(paths))
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: paths)

    def songs(*_scope: Any) -> tuple[ListedTracks, list[dict[str, Any]]]:
        return ListedTracks.of((str(path), path.stem, "", "", None) for path in paths), []

    monkeypatch.setattr("beatneat.ui.tools_open_plex._read_songs", songs)

    def ended() -> None:
        page = window.tools_workspace.pages.currentWidget()

        def idle() -> bool:
            return not (page.reading or controller.sync_job.active())

        qtbot.waitUntil(idle, timeout=WAIT_MS)
        qtbot.wait(20)
        # After its last comparison the page asks on the next turn of the event loop.
        while not idle():
            qtbot.waitUntil(idle, timeout=WAIT_MS)
            qtbot.wait(20)

    def open_page() -> PlexSyncForm:
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_wiring.open_plex_sync_scope()
        page = window.tools_workspace.pages.currentWidget()
        assert isinstance(page, PlexSyncForm)
        return page

    yield SimpleNamespace(
        window=window,
        controller=controller,
        server=server,
        compared=compared,
        ended=ended,
        open_page=open_page,
        factory=factory,
        settings=settings,
    )
    window.close()


@pytest.mark.parametrize("card", [TRACKS, FOLDERS])
def test_a_complete_setup_that_nobody_tested_is_tested_by_compare(owner: Any, card: str) -> None:
    page = owner.open_page()
    assert owner.controller.connection_untested()
    assert page.outcome.isHidden()  # nothing is missing

    page.scope_cards.cards[card].button.click()
    assert page.compare_button.isEnabled()
    page.compare()
    owner.ended()

    assert owner.server.asked == 1 and owner.compared == [list(_NAMES)]
    assert page.table.rows.rowCount() == len(_NAMES)
    assert not owner.controller.connection_untested()
    with owner.factory() as session:  # and the next start knows it too
        assert PlexVerificationRepository(session).load_digest() is not None
    page.compare()
    owner.ended()
    assert owner.server.asked == 1


@pytest.mark.parametrize(
    ("problem", "said"),
    [
        (PlexIntegrationError("Plex server is unavailable."), msg.PLEX_SYNC_TEST_FAILED),
        (PlexAccessRefusedError("HTTP 401", status=401), msg.PLEX_SYNC_REFUSED),
    ],
)
def test_what_is_wrong_with_the_connection_stays_whatever_card_is_chosen(
    owner: Any, problem: Exception, said: Any
) -> None:
    page = owner.open_page()
    owner.server.problem = problem
    page.scope_cards.cards[FOLDERS].button.click()
    page.compare()
    owner.ended()
    outcome = page.outcome
    assert owner.compared == [] and outcome.message_label.text() == said()

    for card in (TRACKS, FOLDERS):
        page.scope_cards.cards[card].button.click()
        assert outcome.message_label.text() == said() and not outcome.isHidden()
    owner.window.navigation.setCurrentRow(Workspace.LIBRARY)
    assert owner.open_page().outcome.message_label.text() == said()

    owner.server.problem = None
    outcome.buttons[0].click()  # Try again
    owner.ended()
    assert outcome.isHidden() and page.table.rows.rowCount() == len(_NAMES)


def test_a_token_that_cannot_be_read_is_said_without_asking_plex(
    owner: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "beatneat.ui.plex_sync_controller.SecureCredentialResolver",
        lambda: SimpleNamespace(resolve=lambda _reference: None),
    )
    page = owner.open_page()
    page.compare()
    owner.ended()
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_NO_TOKEN()
    assert owner.server.asked == 0 and owner.compared == []


def test_a_mapping_that_the_library_does_not_use_is_said_before_anything_is_compared(
    owner: Any,
) -> None:
    owner.server.libraries = (PlexLibrary("1", "Music", "artist", ("/songs",)),)
    page = owner.open_page()
    page.compare()
    owner.ended()

    assert owner.compared == []
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_NO_FOLDER(folder="/music")
    opened: list[str] = []
    page.settings_requested.disconnect()
    page.settings_requested.connect(lambda: opened.append("settings"))
    page.outcome.buttons[1].click()
    assert opened == ["settings"]


def test_a_connection_that_worked_and_is_gone_says_so(owner: Any) -> None:
    page = owner.open_page()
    page.compare()
    owner.ended()
    owner.server.problem = PlexIntegrationError("Plex server is unavailable.")
    page.compare()
    owner.ended()
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_TEST_FAILED()


def test_an_incomplete_setup_stays_on_the_page_and_a_test_that_waits_for_save_is_named(
    owner: Any,
) -> None:
    owner.window._user_settings = owner.settings.model_copy(update={"plex_server_root": None})
    page = owner.open_page()
    needed = page.outcome.message_label.text()
    assert needed == msg.SYNC_DIALOG_MAPPING()
    page.scope_cards.cards[FOLDERS].button.click()
    assert page.outcome.message_label.text() == needed and not page.outcome.isHidden()
    assert not page.compare_button.isEnabled()

    # Test & Discover in Settings found the folder, but Settings wasn't saved.
    owner.window._plex_verified_configuration = ("a", "b", "1", "c", "/music")
    page.hide()
    page.show()
    assert page.outcome.message_label.text() == msg.PLEX_SYNC_TEST_OTHER()


def test_library_offers_the_sync_before_anybody_tested_the_connection(owner: Any) -> None:
    owner.window.library_actions_controller.update_library_actions()
    library = owner.window.library_page
    assert library.plex_setup_button.isHidden()
    owner.window.navigation.setCurrentRow(Workspace.LIBRARY)
    owner.controller.start_manual_plex_sync()
    owner.ended()
    assert owner.compared == [list(_NAMES)]

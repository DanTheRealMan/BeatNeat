"""0.9.9: what Activity says and does with an Undo that is whole, partly possible, stopped or gone:
the covers of several songs, folder images, names after the format and Plex artist items.

The changes come from the services themselves (``test_v099_undo_stays``). Synthetic data.
"""

from __future__ import annotations

import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui import test_v099_undo_stays as stays
from tests.ui.measuring_pages import FakeRuns
from tests.ui.slow_server import HOLDER
from tests.unit.automation.test_v0770_cover_only_writes import _png

from beatneat.application.activity_feed import (
    COVER_UNDO,
    ActivityChunk,
    ActivityEntry,
    entry_document,
    find_entry,
    read_activity,
    read_activity_detail,
    read_home_activity,
)
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.automation.folder_art_operations import FolderArtOperations
from beatneat.automation.service import AutomationService
from beatneat.ui import activity_wiring
from beatneat.ui.change_undo import images_back, undo_covers
from beatneat.ui.home_activity import row_detail, series_words
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_server_service import NoAnswer
from beatneat.ui.tools_workspace import ToolsWorkspace

pytestmark = pytest.mark.allow_loopback
covers = stays.covers
songs = stays.songs
restart = stays.restart


@pytest.fixture
def warned(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(
        MainWindow, "_show_operation_warning", lambda _self, title, text: said.append(text)
    )
    return said


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch, restart: Any) -> list[Any]:
    """After ``restart``, which answers every question with yes."""

    questions: list[Any] = []
    monkeypatch.setattr(
        activity_wiring, "confirm_write", lambda _parent, spec, **_o: questions.append(spec) or True
    )
    return questions


def _row(change: stays.Change, title: str = "Embedded 3 covers") -> ActivityEntry:
    entries = read_activity(change.service.session_factory).entries
    [row] = [row for row in entries if row.title.startswith(title)]
    return row


def _offered(qtbot: Any, window: MainWindow, older: set[str]) -> dict[str, Any]:
    """The Undo buttons that the window shows, by the key of their row."""

    shown = stays._offered(qtbot, window, older)
    return {name.rsplit(", ", 1)[-1]: button for name, button in shown.items()}


def _press(qtbot: Any, window: MainWindow) -> str:
    """The one Undo of a whole change that the window offers, and what the page says after it."""

    [button] = [
        button
        for key, button in _offered(qtbot, window, set()).items()
        if not key.startswith("plex_artist:")  # one artist of the run
    ]
    button.click()
    _offered(qtbot, window, set())
    return window.activity_workspace.status_label.text()


@pytest.fixture
def three(request: pytest.FixtureRequest) -> stays.Change:
    change = stays.covers_of_songs(stays.Case(request))
    change.write()
    return change


def _songs(change: stays.Change) -> list[Path]:
    row = _row(change)
    return [Path(part.title) for part in row.undo_parts]


# Covers of several songs --------------------------------------------------------------------------


def test_the_covers_of_several_songs_go_back_together_or_one_by_one(
    three: stays.Change, qtbot: Any, restart: Any, asked: list[Any], warned: list[str]
) -> None:
    factory = three.service.session_factory
    window = restart(three.service)
    [(key, button)] = _offered(qtbot, window, set()).items()
    assert "3" in button.text() and "3" in window.activity_workspace._rows[key].title_label.text()

    # One song, in the row's details. An answer of the service names each one's own Undo.
    entry = window.activity_workspace._rows[key].entry
    document = entry_document(entry)
    assert (document["undo_operation"], document["undo_operation_id"]) == (None, None)
    items = read_activity_detail(factory, entry).undo_items
    assert [item.undo_operation for item in items] == [COVER_UNDO] * 3
    assert [item.title for item in items] == list(map(str, _songs(three)))
    before = {path: path.read_bytes() for path in _songs(three)}
    # 0.9.10: a row can be the newest part of a longer series. One song's question is about it.
    series = replace(entry, at_least=True)
    [stay] = activity_wiring.tool_undo_spec(series).problems
    assert stay.startswith("The older songs of this series stay as they are.")
    assert "Undo takes back only these 3," in series_words(series)
    window.activity_controller.undo_chunk(series, items[1])
    _offered(qtbot, window, set())
    assert asked[-1].problems == ()
    changed = [path for path, data in before.items() if path.read_bytes() != data]
    assert changed == [Path(items[1].title)]
    assert asked[-1].scope == items[1].title and "1 file" in asked[-1].title

    # Then the rest.
    row = _row(three)
    assert "1 already put back" in row.title and row.undo_count == 2
    assert "Undo takes back only these 2," in series_words(replace(row, at_least=True))
    items = read_activity_detail(factory, row).undo_items
    assert [item.undone for item in items] == [False, True, False]
    said = _press(qtbot, window)
    assert "2 files" in asked[-1].title and "2 songs have their original files back" in said
    row = _row(three)
    assert (row.outcome, row.undo_operation, row.undo_parts) == ("undone", None, ())
    assert not warned and all(path.read_bytes() != data for path, data in before.items())


def test_a_song_that_changed_since_is_named_and_the_others_are_back(
    three: stays.Change, qtbot: Any, restart: Any, warned: list[str]
) -> None:
    second = _songs(three)[1]
    second.write_bytes(second.read_bytes() + b"by another program")
    kept = second.read_bytes()
    window = restart(three.service)
    said = _press(qtbot, window)
    assert "2 songs have their original files back. 1 could not be put back" in said
    assert second.name in said and warned == [warned[0]] and second.name in warned[0]
    assert second.read_bytes() == kept
    # The row says so, and its Undo is for the one that is left.
    row = _row(three)
    assert row.outcome == "done" and "2 already put back" in row.title
    assert [part.title for part in row.undo_parts] == [str(second)]
    home = read_home_activity(three.service.session_factory)
    [shown] = [entry for entry in home.entries if entry.key == row.key]
    assert shown.undo_parts == row.undo_parts and "already put back" in shown.title
    assert row_detail(shown).count("already put back") == 0  # the title has it


def test_a_released_cover_is_named_and_excluded_before_confirmation(three: stays.Change) -> None:
    from beatneat.db.activity_repository import ActivityRepository
    from beatneat.ui.change_undo import change_undo_question

    factory = three.service.session_factory
    initial = _row(three)
    missing = initial.operation_ids[1]
    with factory() as session:
        path, backup = ActivityRepository(session).cover_writes([missing])[missing]
        Path(backup).unlink()
    row = _row(three)
    assert row.undo_count == 2
    assert missing not in {part.operation_id for part in row.undo_parts}
    assert path in " ".join(change_undo_question(row, row.title).problems)
    detail = three.service.activity_row_detail(row.key)
    assert path in detail["undo_unavailable"]
    assert all(not item["undone"] for item in detail["undo_items"])


def test_covers_without_a_backup_offer_nothing_and_say_why(three: stays.Change) -> None:
    factory = three.service.session_factory
    [row] = [row for row in read_activity(factory).entries if row.undo_operation == COVER_UNDO]
    from beatneat.db.activity_repository import ActivityRepository

    with factory() as session:
        for _song, backup in ActivityRepository(session).cover_writes(row.operation_ids).values():
            assert backup is not None
            Path(backup).unlink()
    row = _row(three)
    assert row.undo_operation is None and row.undo_parts == ()
    assert "None of the songs left has a backup to go back to" in row.detail
    assert read_activity_detail(factory, row).undo_items == ()
    assert find_entry(factory, row.key) == row


def test_a_song_that_got_two_covers_goes_back_to_its_first_picture(
    request: pytest.FixtureRequest, qtbot: Any, restart: Any
) -> None:
    seeded = request.getfixturevalue("covers")
    service = stays.Case(request).keep(AutomationService.open(seeded.app_paths))
    before = seeded.values_track.read_bytes()
    for colour in ("navy", "olive"):
        image = seeded.media_directory.parent / f"{colour}.png"
        image.write_bytes(_png(colour, size=400))
        ready = service.preview_cover_only(seeded.values_track, image_path=str(image))
        service.execute_cover_only(
            seeded.values_track, confirmation_id=ready["confirmation_id"], synchronize_plex=False
        )
    factory = service.session_factory
    [row] = [row for row in read_activity(factory).entries if row.undo_operation == COVER_UNDO]
    assert row.title.startswith("Embedded 2 covers") and row.undo_count == 2
    # On its own, only the newest of the two can go back.
    [item] = read_activity_detail(factory, row).undo_items
    assert item.operation_id == row.operation_ids[0]
    said = _press(qtbot, restart(service))
    assert "1 song has its original file back." in said  # 0.9.10: one song, not its two covers
    assert seeded.values_track.read_bytes() == before


class _Server:
    """The automation server holds writing. Each run is the service's own operation."""

    def __init__(self, service: Any) -> None:
        self.service, self.runs = service, []

    def run_operation(self, operation: str, arguments: Any, **options: Any) -> Any:
        self.runs.append(operation)
        if options["control"]() == "cancel":
            return {"cancelled": True}
        return self.service.invoke(operation, dict(arguments))


def test_the_server_that_holds_writing_takes_them_back(
    three: stays.Change, qtbot: Any, restart: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, server = restart(three.service), _Server(three.service)
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_holder", lambda: HOLDER)
    monkeypatch.setattr(lease, "connect_tool_server", lambda **_options: server)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: pytest.fail("not here"))
    window.activity_controller.update_undo_state()
    _press(qtbot, window)
    assert server.runs == [COVER_UNDO] * 3
    assert _row(three).outcome == "undone"


PARTS = [ActivityChunk(name, 1, COVER_UNDO, title=f"C:\\Music\\{name}.mp3") for name in "abc"]


def _undo(answers: list[Any], *, cancel_after: int = 9) -> tuple[Any, list[str]]:
    done: list[str] = []

    def undo(operation: str) -> Any:
        done.append(operation)
        answer = answers.pop(0) if answers else {}
        if isinstance(answer, Exception):
            raise answer
        return answer

    result = undo_covers(PARTS, undo, lambda *_: None, lambda: len(done) >= cancel_after)
    return result, done


def test_an_undo_of_several_covers_stops_between_two_songs_and_never_guesses() -> None:
    result, done = _undo([], cancel_after=1)
    assert done == ["a"] and result["cancelled"]
    assert [item["operation_id"] for item in result["results"]] == ["a"]

    result, done = _undo([{}, {"cancelled": True, "desktop_paused_run_id": "run"}])
    assert done == ["a", "b"] and result["cancelled"] and len(result["results"]) == 1
    assert result["desktop_paused_run_id"] == "run"

    result, done = _undo([ValueError("The file changed."), OSError("In use.")])
    assert done == ["a", "b", "c"]
    assert [item.get("error") for item in result["results"]] == [
        "a.mp3: The file changed.",
        "b.mp3: In use.",
        None,
    ]

    lost = NoAnswer()
    assert _undo([{}, lost]) == (lost, ["a", "b"])  # what came back isn't known
    gone = DesktopServerUnavailable("Another writer.")
    with pytest.raises(DesktopServerUnavailable):
        _undo([gone])
    result, done = _undo([{}, gone])
    assert done == ["a", "b"]
    assert [item["state"] for item in result["results"]] == ["UNDONE", "REFUSED", "REFUSED"]


def test_an_undo_of_covers_counts_songs() -> None:
    """0.9.10: a song is back once each of its covers is, whatever the others of the row do."""

    parts = [
        ActivityChunk(name, 1, COVER_UNDO, title=f"C:\\Music\\{name[0]}.mp3")
        for name in ("a2", "b2", "a1", "b1", "c1")
    ]

    def undone(refused: str = "", cancel_after: int = 9) -> tuple[int, int, str]:
        done: list[str] = []

        def undo(operation: str) -> object:
            done.append(operation)
            if operation[0] == refused:
                raise ValueError("The file changed.")
            return {}

        result = undo_covers(parts, undo, lambda *_: None, lambda: len(done) >= cancel_after)
        said = undo_result(result)
        return said.back, said.left, said.words

    assert undone() == (3, 0, "3 songs have their original files back.")
    assert undone(refused="b") == (
        2,
        1,
        "2 songs have their original files back. 1 could not be put back: b.mp3: The file changed.",
    )
    # Cancelled: the first cover of a song is still in it, so that song has no original yet.
    assert undone(cancel_after=2) == (0, 0, "")
    assert undone(cancel_after=3) == (1, 0, "1 song has its original file back.")


# Names after the format ---------------------------------------------------------------------------


@stays.needs_ffmpeg
def test_each_run_of_new_endings_has_its_own_undo_in_any_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any, restart: Any, asked: list[Any]
) -> None:
    music = tmp_path / "Music" / "Neon Atlas"
    paths = [stays._aac_under_mp3(music / name) for name in ("01 Rain.mp3", "02 Road.mp3")]
    service, _playlists, _synced = stays._service(tmp_path, monkeypatch)
    with closing(service):
        for path in paths:
            stays._confirmed(service, "library.content_mismatch.rename", {"paths": [str(path)]})
        window = restart(service)
        offered = _offered(qtbot, window, set())
        assert len(offered) == 2  # so close after each other, and still a row each
        first = min(offered, key=lambda key: window.activity_workspace._rows[key].entry.at)
        offered[first].click()
        _offered(qtbot, window, set())
        assert paths[0].exists() and not paths[1].exists()
        assert "1 file" in asked[-1].title
        assert _offered(qtbot, restart(service), set()).keys() == offered.keys() - {first}


@stays.needs_ffmpeg
@pytest.mark.parametrize("make", [stays.names_after_the_format, stays.artist_names])
def test_a_refused_undo_of_names_says_so_with_its_reason(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    qtbot: Any,
    restart: Any,
    monkeypatch: pytest.MonkeyPatch,
    make: Any,
) -> None:
    change = make(stays.Case(request))
    before = change.state()
    change.write()
    for name, data in change.state().items():
        if data != before.get(name):
            [path] = [
                path
                for path in tmp_path.rglob(Path(name).name)
                if str(path).endswith(name) and path.read_bytes() == data
            ]
            path.write_bytes(data + b"written since")
    now = change.state()
    [row] = [
        row
        for row in read_activity(change.service.session_factory).entries
        if row.undo_applies and row.undo_operation
    ]
    window = restart(change.service)
    warned: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda title, text: warned.append((title, text))
    )
    window.activity_controller.undo(row)
    qtbot.waitUntil(lambda: bool(warned), timeout=60_000)
    [(title, why)] = warned
    assert title == "Undo refused" and "changed" in why, (title, why)
    qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=60_000)
    assert window.activity_workspace.status_label.text() == why
    assert change.state() == now


# Folder images ------------------------------------------------------------------------------------


def test_folder_images_come_back_and_one_whose_place_is_taken_stays(
    request: pytest.FixtureRequest, tmp_path: Path, qtbot: Any, restart: Any, warned: list[str]
) -> None:
    change = stays.folder_images(stays.Case(request))
    before = change.state()
    change.write()
    row = _row(change, "Moved")
    assert row.title == "Moved 3 folder images to recovery" and row.undo_count == 3
    question = activity_wiring.tool_undo_spec(row)
    assert len(question.rows) == 3 and question.filename_notes == ()
    for move in question.rows:
        assert Path(move.before).is_file() and not Path(move.after).exists()
        assert Path(move.before).name == Path(move.after).name
        assert move.before in question.other_files and move.after in question.other_files
    [folder] = [
        path.parent for path in tmp_path.rglob("Darude - Sandstorm.mp3") if len(before) == 7
    ]
    taken = folder / "Folder.jpg"
    taken.write_bytes(b"a new picture")
    window = restart(change.service)
    said = _press(qtbot, window)
    # 0.9.10: which picture stays away, and why.
    assert said == (
        "Restored 2 images. 1 image could not be put back. "
        f"{folder.name}{os.sep}Folder.jpg: A file is still at this place, so nothing is restored "
        "over it."
    )
    assert warned == [said]
    row = _row(change, "Moved")
    assert row.outcome == "done" and row.undo_count == 1
    assert [move.after for move in activity_wiring.tool_undo_spec(row).rows] == [str(taken)]
    taken.unlink()
    _press(qtbot, window)
    assert change.state() == before
    titles = [row.title for row in read_activity(change.service.session_factory).entries]
    assert "Restored 3 images" in titles  # both, so close after each other


def test_a_whole_undo_of_folder_images_counts_nothing_that_stays() -> None:
    whole = {"restored_count": 3, "blocked_count": 0, "restores": []}
    assert images_back(whole) == "Restored 3 images."


def test_many_images_that_stay_away_are_named_up_to_three() -> None:
    why = "The original folder no longer exists."
    blocked = [{"path": f"M:/Album/{number}.jpg", "message": why} for number in range(5)]
    said = images_back(
        {"restored_count": 0, "blocked_count": 5, "restores": [{"blocked": blocked}]}
    )
    named = [f"Album{os.sep}{number}.jpg: {why.rstrip('.')}" for number in range(3)]
    assert said == f"5 images could not be put back. {'; '.join(named)}; and 2 more files."


def test_images_in_the_recycle_bin_have_no_undo_here(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows brings those back, so a row of nothing else promises nothing."""

    change = stays.folder_images(stays.Case(request))
    monkeypatch.setattr(FolderArtOperations, "network_path", lambda _path: False)
    monkeypatch.setattr(FolderArtOperations, "recycle", os.unlink)
    change.service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    change.write()
    row = _row(change, "Moved 3 folder images")
    assert (row.undo_operation, row.undo_parts, row.outcome) == (None, (), "done")


# Plex artist items --------------------------------------------------------------------------------


def test_plex_artist_items_go_back_as_far_as_plex_lets_them(
    request: pytest.FixtureRequest, qtbot: Any, restart: Any, asked: list[Any], warned: list[str]
) -> None:
    change = stays.plex_artists(stays.Case(request))
    change.write()
    row = _row(change, "Plex artist items")
    assert row.title.startswith("Plex artist items") and row.undo_count == 2
    _settings, client, _mapper = change.service._configured_plex()
    plex = client._transport
    plex.refuse_match = True  # Plex takes the title back, but not the match of the second artist
    window = restart(change.service)
    said = _press(qtbot, window)
    assert "1 artist is back as it was." in said
    assert "1 could not be put back" in said and "Choose Undo again for the rest." in said
    assert len(warned) == 1 and "2 artist" in asked[-1].title
    row = _row(change, "Plex artist items")
    assert "1 already put back" in row.title and row.undo_count == 1
    plex.refuse_match = False
    said = _press(qtbot, window)
    assert "1 artist is back as it was." in said and "1 artist" in asked[-1].title
    row = _row(change, "Plex artist items")
    assert (row.outcome, row.undo_operation) == ("undone", None) and "undone later" in row.detail


def test_an_artist_that_changed_in_plex_since_stays(
    request: pytest.FixtureRequest, qtbot: Any, restart: Any, warned: list[str]
) -> None:
    change = stays.plex_artists(stays.Case(request))
    change.write()
    _settings, client, _mapper = change.service._configured_plex()
    client._transport.artists["185471"]["title"] = "By hand"
    said = _press(qtbot, restart(change.service))
    assert "1 item changed in Plex since the repair and stays as it is." in said and warned
    assert client._transport.artists["185471"]["title"] == "By hand"


# The page of the tool -----------------------------------------------------------------------------


class _Tool:
    def __init__(self, left: set[str] | None = None) -> None:
        if left is not None:
            self.undone_elsewhere = lambda _undo, operations: bool(left - set(operations))


@pytest.mark.parametrize(
    ("left", "taken_back", "stays_offered"),
    [
        (None, ("one",), False),
        (None, ("other",), True),
        ({"a", "b"}, ("a",), True),
        ({"a", "b"}, ("a", "b"), False),
    ],
)
def test_the_page_does_not_offer_what_activity_took_back(
    qtbot: Any, left: set[str] | None, taken_back: tuple[str, ...], stays_offered: bool
) -> None:
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    page.adapter = _Tool(left)
    updates: list[None] = []
    page._update = lambda: updates.append(None)  # type: ignore[method-assign]
    page._undo_operation, page._applied = "one", SimpleNamespace(count=1)  # type: ignore[assignment]
    page.undone_elsewhere(taken_back)
    assert (page._undo_operation == "one") is (page._applied is not None) is stays_offered
    assert len(updates) == (not stays_offered)


def test_no_other_page_offers_what_activity_took_back(qtbot: Any) -> None:
    """0.9.10: Audio leveling has an Undo for each file, as the Sound workshop has."""

    runs = FakeRuns()
    leveling = LevelingWorkbench(lambda: runs)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(leveling)
    leveling.show()
    leveling.changes = {"Low Lamp.mp3": "one", "Paper Boats.mp3": "two"}
    tools: Any = SimpleNamespace(_run_pages=lambda: (), _tool_forms=[leveling])

    def offered() -> str:
        bar = leveling.bar
        return "" if bar.done.isHidden() else bar.undo_button.text()

    leveling._update()
    assert offered() == "Undo 2 changes…"
    for taken_back, left in (("other", "Undo 2 changes…"), ("one", "Undo 1 change…"), ("two", "")):
        ToolsWorkspace.undone_elsewhere(tools, (taken_back,))
        assert offered() == left
    leveling.shutdown()

"""A playlist as a file, and as a copy for Kodi, Navidrome (0.9.11) or JRiver (0.9.12)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any, cast

import pytest
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton
from tests.fake_playlists import FakePlaylists, FakePlaylistServer
from tests.ui.playlists_page_fakes import PageService, open_named, playlists_page, ready

from beatneat.application.playlist_contract import blocked
from beatneat.application.playlist_export import LEFT_OUT_REASONS, PLAYLIST_FORMATS
from beatneat.application.playlist_jriver_copies import GO_ON
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.playlist_arrange_history import ArrangeHistory
from beatneat.ui.playlist_arrange_model import (
    ReadPlaylist,
    Switches,
    notice_words,
    playlist_words,
    shown,
)
from beatneat.ui.playlist_arrange_questions import ending, settle_question
from beatneat.ui.playlist_copy_dialog import (
    _REASONS,
    FORMATS,
    Kind,
    PlaylistCopyDialog,
    ask_copy_name,
)
from beatneat.ui.thread_lifetime import detached_thread_count

UNDO = "Undo is in Activity. Under Copies you can let BeatNeat renew this copy every night."
LONG = "Long drive"
SPREAD = Switches(spread=True)


def copy_dialog(
    qtbot: Any,
    kind: Kind,
    *,
    name: str = LONG,
    switches: Switches = SPREAD,
    prepare: Callable[[PageService], object] = lambda _service: None,
    wait: bool = True,
    **options: Any,
) -> tuple[PlaylistCopyDialog, PageService]:
    plex = FakePlaylists("plex")
    ref = str(plex.add(name, "aabbcA"))
    service = PageService(FakePlaylistServer(plex))
    copies = service.copies
    if copies is None:
        raise AssertionError("The fake has copies.")
    prepare(service)
    read = service.server.invoke("library.playlists.read", {"playlist": ref, "limit": 10_000})
    dialog = PlaylistCopyDialog(
        shown(ReadPlaylist(read), switches),
        lambda: cast("Any", service),
        copies.targets,
        kind,
        folder=Path("C:/Lists"),
        delay=0,
        **options,
    )
    dialog.show()
    if wait:  # otherwise the test deletes the window itself
        qtbot.addWidget(dialog)
        settled(qtbot, dialog)
    return dialog, service


def settled(qtbot: Any, dialog: PlaylistCopyDialog) -> None:
    qtbot.waitUntil(lambda: not (dialog._timer.isActive() or dialog._runner.busy), timeout=10_000)


def asked(service: PageService, step: str) -> list[dict[str, Any]]:
    return [values for name, values in service.exported if name == step]


def left_out(dialog: PlaylistCopyDialog) -> list[str]:
    return [dialog.left.item(row).text() for row in range(dialog.left.count())]


def card(dialog: PlaylistCopyDialog) -> str:
    return "" if dialog.outcome.isHidden() else dialog.outcome.message_label.text()


def test_the_window_knows_every_format_and_every_reason() -> None:
    assert tuple(FORMATS) == PLAYLIST_FORMATS
    assert {code: words() for code, words in _REASONS.items()} == LEFT_OUT_REASONS


def test_a_file_is_looked_at_first_and_written_with_one_click(qtbot: Any) -> None:
    dialog, service = copy_dialog(qtbot, "file")
    assert dialog.path.text() == str(Path("C:/Lists", f"{LONG}.m3u8"))
    assert dialog.status.text() == "All 6 songs go along."
    look = asked(service, "preview")[0]
    assert look["order"] == dialog._item.order and look["digest"]
    assert asked(service, "execute") == []
    dialog.write_button.click()
    settled(qtbot, dialog)
    copies = service.copies
    assert copies is not None and len(copies.files[f"C:\\Lists\\{LONG}.m3u8"]) == 6
    assert "replace" not in asked(service, "execute")[0]
    assert card(dialog) == (
        f"Saved: C:\\Lists\\{LONG}.m3u8\nBeatNeat read it back and compared every song."
    )
    assert dialog.outcome.tone == "ok" and dialog.write_button.isHidden()


def test_preview_names_excerpts_and_legacy_titles_before_save(qtbot: Any) -> None:
    def prepare(service: PageService) -> None:
        copies = cast("Any", service.copies)
        look = copies._preview
        copies._preview = lambda values: {
            **look(values),
            "warnings": [
                {"place": 2, "title": "Intro", "reason": "whole_file"},
                {"place": 4, "title": "Encore", "reason": "title"},
            ],
        }

    dialog, service = copy_dialog(qtbot, "file", prepare=prepare)
    lines = left_out(dialog)
    assert "Intro" in lines[0] and "whole file" in lines[0]
    assert "Encore" in lines[1] and "M3U8" in lines[1]
    assert "Windows-1252" in FORMATS["m3u"]() and "recommended" in FORMATS["m3u8"]()
    assert not asked(service, "execute")


def test_the_ending_follows_the_kind_of_file(qtbot: Any) -> None:
    dialog, service = copy_dialog(qtbot, "file")
    dialog.format.setCurrentIndex(dialog.format.findData("xspf"))
    settled(qtbot, dialog)
    assert dialog.path.text().endswith(".xspf")
    assert asked(service, "preview")[-1]["format"] == "xspf"
    dialog.path.setText("somewhere")
    settled(qtbot, dialog)
    assert dialog.status.text() == "Choose a full file name that ends in .xspf."
    assert not dialog.write_button.isEnabled()


@pytest.mark.parametrize(
    ("titles", "said"),
    [
        (0, ""),
        (1, "M3U can't write every letter of 1 title. M3U8 keeps them."),
        (3, "M3U can't write every letter of 3 titles. M3U8 keeps them."),
    ],
)
def test_titles_that_lose_letters_are_said_before_the_file_is_written(
    qtbot: Any, titles: int, said: str
) -> None:
    def prepare(service: PageService) -> None:
        copies = cast("Any", service.copies)
        look = copies._preview
        copies._preview = lambda values: {**look(values), "titles_changed": titles}

    dialog, _service = copy_dialog(qtbot, "file", prepare=prepare)
    assert dialog.warning.text() == said and dialog.warning.isHidden() == (not said)
    assert dialog.write_button.isEnabled()


def test_a_file_that_is_there_is_replaced_only_after_it_was_said(qtbot: Any) -> None:
    there = f"C:\\Lists\\{LONG}.m3u8"

    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.there.add(there)

    dialog, service = copy_dialog(qtbot, "file", prepare=prepare)
    assert "This file is there already." in dialog.warning.text()
    assert dialog.write_button.text() == "Replace file"
    dialog.write_button.click()
    settled(qtbot, dialog)
    assert asked(service, "execute")[0]["replace"] is True


def test_the_order_of_now_can_be_saved_too(qtbot: Any) -> None:
    dialog, service = copy_dialog(qtbot, "file")
    dialog.order.buttons["now"].click()
    settled(qtbot, dialog)
    assert "order" not in asked(service, "preview")[-1]
    # Without a switch there is only one order, so nothing is asked.
    dialog, service = copy_dialog(qtbot, "file", switches=Switches())
    assert dialog.order_part.isHidden() and "order" not in asked(service, "preview")[-1]


@pytest.mark.parametrize("kind", ["file", "program"])
def test_every_song_that_stays_behind_is_named_with_its_reason(qtbot: Any, kind: Kind) -> None:
    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.no_file.add("Song 1")
            service.copies.outside.add("Song 3")

    dialog, _service = copy_dialog(qtbot, kind, switches=Switches(), prepare=prepare)
    if kind == "file":
        assert dialog.status.text() == "4 of 6 songs go along. These stay behind:"
    else:
        assert dialog.status.text().startswith("4 of 6 paths included.")
    assert left_out(dialog) == [
        "1. Song 1 · Artist A: BeatNeat knows no file for this song.",
        "3. Song 3 · Artist B: Its file is outside the folders the other program knows.",
    ]
    dialog.write_button.click()
    settled(qtbot, dialog)
    # Written, but not the whole playlist: no green card, and the songs are still named.
    assert dialog.outcome.tone == "neutral" and len(left_out(dialog)) == 2
    assert dialog.status.text().startswith("4 of 6 songs" if kind == "file" else "4 of 6 paths")


def test_a_copy_for_kodi_and_one_for_navidrome(qtbot: Any) -> None:
    dialog, service = copy_dialog(qtbot, "program")
    programs = [dialog.program.itemText(row) for row in range(dialog.program.count())]
    assert programs == ["Kodi: Living room", "Kodi: Attic", "Navidrome", "JRiver"]
    look = asked(service, "preview")[0]
    assert (look["program"], look["device"], look["name"]) == ("kodi", "Living room", LONG)
    assert dialog.warning.text() == f"Goes to K:\\Lists\\{LONG}.m3u8"
    # A device that is not ready says what is missing, and nothing can be written.
    dialog.program.setCurrentIndex(1)
    settled(qtbot, dialog)
    assert dialog.status.text().startswith("BeatNeat doesn't know where Attic keeps")
    assert not dialog.write_button.isEnabled() and dialog.settings_button.isVisible()
    dialog.program.setCurrentIndex(2)
    dialog.name.setText("On the road")
    settled(qtbot, dialog)
    dialog.write_button.click()
    settled(qtbot, dialog)
    last = asked(service, "preview")[-1]
    assert last["name"] == "On the road" and last["folder"] == "D:\\Music"
    assert card(dialog).splitlines() == [
        "The copy for Navidrome is written.",
        "BeatNeat read it back and compared every song.",
        "Navidrome shows it after its next scan.",
        UNDO,
    ]


def test_copy_now_warns_about_a_song_that_holds_up_the_night(qtbot: Any) -> None:
    dialog, _service = copy_dialog(qtbot, "program")
    dialog._show_looked({**dialog._looked, "waiting_song": "A song is missing."})
    assert "nightly" in dialog.warning.text() and "missing" in dialog.warning.text()
    assert dialog.write_button.isEnabled()


def test_a_copy_for_jriver_fills_a_playlist_that_is_there(qtbot: Any) -> None:
    """0.9.12: no file and no folder. JRiver takes any name, so the name stays as it is."""

    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.not_listed.add("Song 1")

    name = "Rain: slow/fast"
    dialog, service = copy_dialog(qtbot, "program", name=name, switches=Switches(), prepare=prepare)
    assert dialog.name.text() != name  # a file name can't hold it
    dialog.program.setCurrentIndex(3)
    settled(qtbot, dialog)
    assert dialog.name.text() == name
    look = asked(service, "preview")[-1]
    assert (look["program"], look["name"]) == ("jriver", name)
    assert look.keys() == {"playlist", "digest", "program", "name"}
    assert card(dialog) == (
        f'JRiver has no playlist with the name "{name}". Make an empty playlist with this name in '
        "JRiver, then check again."
    )
    assert not dialog.write_button.isEnabled()
    copies = service.copies
    assert copies is not None
    copies.jriver[name] = []
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowActivate))  # back from JRiver
    settled(qtbot, dialog)
    assert dialog.status.text() == "5 of 6 songs go along. These stay behind:"
    assert left_out(dialog) == [
        "1. Song 1 · Artist A: JRiver doesn't list this file. Import it in JRiver first."
    ]
    assert dialog.warning.text() == f"Goes into the playlist {name} in JRiver"
    dialog.write_button.click()
    settled(qtbot, dialog)
    assert len(copies.jriver[name]) == 5 and "replace" not in asked(service, "execute")[-1]
    assert card(dialog).splitlines() == [
        "The copy for JRiver is written.",
        "BeatNeat read it back and compared every song.",
        UNDO,
    ]


def test_a_name_somebody_wrote_stays_when_the_program_changes(qtbot: Any) -> None:
    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.jriver["Mine"] = ["Song 9"]

    dialog, service = copy_dialog(qtbot, "program", prepare=prepare)
    dialog.name.setText("Mine")
    dialog.program.setCurrentIndex(3)
    settled(qtbot, dialog)
    assert dialog.name.text() == "Mine"
    assert "This replaces the copy that BeatNeat wrote there before." in dialog.warning.text()
    dialog.write_button.click()
    settled(qtbot, dialog)
    assert asked(service, "execute")[-1]["replace"] is True


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_what_the_server_says_of_jriver_is_said_in_the_readers_language(language: str) -> None:
    detail = "JRiver lets BeatNeat read only. Enter a JRiver user who may change things."
    notices = [
        blocked("copy_missing", name="Car"),
        blocked("copy_not_ours", name="Car"),
        blocked("copy_same", name="Car"),
        blocked("no_answer", program="JRiver"),
        blocked("cannot_fill", detail=detail),
    ]
    said = [
        'Copied 1 song to "Car" in JRiver.',
        'Copied 1,200 songs to "Car" in JRiver.',
        'BeatNeat stopped while it was filling "Car" in JRiver. Songs can be missing there.',
        'The old list of "Car" in JRiver is back.',
        "Nothing was changed in JRiver.",
        GO_ON,
    ]
    with using_catalog(load_catalog(language)):
        for notice in notices:
            reason, helps = notice_words(notice.document())
            same = (reason == notice.reason, helps == notice.help)
            assert same == ((True, True) if language == "en" else (False, False))
            assert "{" not in reason and ("Car" in reason or "JRiver" in reason)
        for sentence in said:
            assert (playlist_words(sentence) == sentence) == (language == "en")


def test_history_asks_before_it_gives_jriver_its_old_list_back(qtbot: Any) -> None:
    change = {
        "change_id": "1" * 32,
        "playlist": "file:Drive.m3u8",
        "program": "files",
        "name": "Drive",
        "copy_name": "Car",
        "copy_program": "jriver",
        "state": "done",
        "changed_at": "2026-12-20T10:00:00+00:00",
        "message": 'Copied 4 songs to "Car" in JRiver.',
        "choices": ["undo"],
    }
    history = ArrangeHistory()
    qtbot.addWidget(history)
    history.show_changes([change])
    shown = history.table.item(0, 2)
    assert shown is not None and shown.text() == "Copy in JRiver: Car"
    spec = settle_question(change, "undo")
    assert spec is not None and spec.summary == "Car" and "JRiver" in spec.title
    said = ending([{**change, "status": "undone"}], []).text
    assert said == "Car in JRiver has its old list again."


def test_without_kodi_or_navidrome_the_window_leads_to_settings(qtbot: Any) -> None:
    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.targets.clear()

    dialog, service = copy_dialog(qtbot, "program", prepare=prepare)
    assert dialog.status.text() == "Set up Kodi, Navidrome or JRiver in Settings first."
    assert dialog.write_button.isHidden() and asked(service, "preview") == []
    with qtbot.waitSignal(dialog.settings_requested) as fields:
        dialog.settings_button.click()
    assert fields.args == ["media_server_kodi"]


@pytest.mark.parametrize(
    ("status", "tone"), [("refused", "danger"), ("stopped", "neutral"), ("interrupted", "danger")]
)
def test_a_write_that_did_not_end_well_never_looks_done(qtbot: Any, status: str, tone: str) -> None:
    def prepare(service: PageService) -> None:
        if service.copies is not None:
            service.copies.ends = (status, "The writer's own words.")

    dialog, _service = copy_dialog(qtbot, "file", prepare=prepare)
    dialog.write_button.click()
    settled(qtbot, dialog)
    assert card(dialog) == "The writer's own words." and dialog.outcome.tone == tone
    assert "read it back" not in card(dialog) and dialog.status.text() == ""
    # Refused or stopped: nothing was written, so the window stays open for another try.
    assert (dialog.written is None) == (status != "interrupted")


def test_a_look_that_failed_and_a_write_without_an_answer(qtbot: Any) -> None:
    def fail(step: str) -> Callable[[PageService], None]:
        def prepare(service: PageService) -> None:
            service.errors[f"export.{step}"] = ValueError("The folder is not there.")

        return prepare

    dialog, _service = copy_dialog(qtbot, "file", prepare=fail("preview"))
    assert card(dialog) == "The folder is not there." and not dialog.write_button.isEnabled()
    dialog, _service = copy_dialog(qtbot, "file", prepare=fail("execute"))
    dialog.write_button.click()
    settled(qtbot, dialog)
    assert "The folder is not there." in card(dialog) and dialog.outcome.tone == "danger"


def test_closing_the_window_while_it_looks_leaves_the_look_to_end_by_itself(qtbot: Any) -> None:
    """Deleting a thread that still runs would end the whole program."""

    go_on, entered = Event(), Event()

    def prepare(service: PageService) -> None:
        def wait(operation: str) -> None:
            if operation.endswith("export.preview"):
                entered.set()
                go_on.wait(10)

        service.before_call = wait

    dialog, _service = copy_dialog(qtbot, "file", prepare=prepare, wait=False)
    qtbot.waitUntil(entered.is_set)
    before = detached_thread_count()
    dialog.reject()
    assert not dialog.isVisible() and detached_thread_count() == before + 1
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    go_on.set()
    qtbot.waitUntil(lambda: detached_thread_count() == before, timeout=10_000)


def test_the_page_offers_files_only_when_this_beatneat_can_write_them(qtbot: Any) -> None:
    opened: list[PlaylistCopyDialog] = []

    def run(dialog: PlaylistCopyDialog) -> int:
        opened.append(dialog)
        return 0

    page, service, _asked = playlists_page(qtbot, run_copy=run)
    open_named(qtbot, page, "Recently added")  # its order can't be changed, a file is fine
    assert page.bar.more_button.isVisible()
    assert [action.text() for action in page.bar.more_menu.actions()] == [
        "Save as a file…",
        "Copy to another program…",
    ]
    page.file_action.trigger()
    page.program_action.trigger()
    assert [dialog._kind for dialog in opened] == ["file", "program"]
    service.copies = None
    page.read_list()
    ready(qtbot, page)
    open_named(qtbot, page, LONG)
    assert not page.bar.more_button.isVisible()


def test_a_window_that_only_reads_asks_before_it_opens(qtbot: Any) -> None:
    opened: list[object] = []
    page, _service, _asked = playlists_page(qtbot, run_copy=opened.append)
    open_named(qtbot, page, LONG)
    page.write_blocker = lambda _action, _retry: "Another window writes."
    page.file_action.trigger()
    assert opened == [] and "Another window writes." in page.outcome.message_label.text()


@pytest.mark.parametrize(("key", "answer"), [("Return", "Mine"), ("Escape", None)])
def test_the_name_of_a_new_playlist_is_asked_with_the_keys_alone(
    qtbot: Any, key: str, answer: str | None
) -> None:
    page, _service, _asked = playlists_page(qtbot)
    seen: list[str] = []

    def type_a_name() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QDialog):
            return
        field = dialog.findChild(QLineEdit)
        go = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Go on")
        seen.append(field.text())
        field.clear()
        seen.append(str(go.isEnabled()))
        QTest.keyClicks(field, "Mine")
        QTest.keyClick(field, getattr(Qt.Key, f"Key_{key}"))

    QTimer.singleShot(50, type_a_name)
    assert ask_copy_name(page, LONG) == answer
    assert seen == [f"{LONG} (arranged)", "False"]

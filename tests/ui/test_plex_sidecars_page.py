"""0.9.9: Plex music sidecars on the redesigned page. Every name and file is made up."""

from __future__ import annotations

from pathlib import Path
from threading import Event, Semaphore
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.ui.plex_sidecar_page import (
    ALBUM_FILE,
    ALBUM_XML,
    ARTIST_FILE,
    CREDIT,
    FOLDER,
    GROUP,
    OLD_XML,
    RELEASE,
    TRACK,
    SidecarService,
    cells,
    settle,
    sidecar_page,
)

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage, details_that_leave, existing_values
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE


def test_a_new_sidecar_shows_its_scope_fields_and_file(qtbot: Any) -> None:
    service = SidecarService()
    page, asked = sidecar_page(qtbot, service)
    assert service.calls == [("plex.nfo.audit", {"path": str(TRACK), "kind": "album"})]
    assert page.track_label.text() == words.PLEX_SIDECARS_FOR(track="01 Lantern Song")
    assert page.badge.text() == words.PLEX_SIDECARS_NEW_FILE()
    assert page.target_label.text() == str(ALBUM_FILE)
    assert page.existing_label.text() == words.PLEX_SIDECARS_NOTHING_THERE(file="album.nfo")
    assert page.replace_box.isHidden()
    # No file is there, so there is no column for it.
    assert cells(page) == [
        ("Album title", "Harbor Lights"),
        ("MusicBrainz release ID", RELEASE),
        ("MusicBrainz release-group ID", GROUP),
        ("Album artist", "Mara Quill"),
        ("MusicBrainz album artist ID", CREDIT),
    ]
    assert page.steps.current == PAGE_REVIEW
    assert page.summary.headline_label.text() == words.PLEX_SIDECARS_READY_NEW(file="album.nfo")
    assert "14 tracks in the folder" in page.summary.note_label.text()
    assert page.bar.selection_label.text() == words.PLEX_SIDECARS_ONE(file="album.nfo")
    assert page.apply_button.isEnabled() and page.apply_button.property("kind") == "write"
    assert not asked


def test_an_existing_sidecar_is_compared_and_needs_its_tick(qtbot: Any) -> None:
    service = SidecarService(existing=OLD_XML)
    page, asked = sidecar_page(qtbot, service)
    assert page.badge.text() == words.PLEX_SIDECARS_REPLACES()
    assert cells(page) == [
        ("Album title", "Harbour Lights", "Harbor Lights"),
        ("MusicBrainz release ID", "(none)", RELEASE),
        ("MusicBrainz release-group ID", GROUP, "same"),
        ("Album artist", "Mara Quill", "same"),
        ("MusicBrainz album artist ID", "(none)", CREDIT),
        # Another program's field leaves the file, so it is shown.
        ("year", "2019", "(none)"),
    ]
    assert page.summary.headline_label.text() == words.PLEX_SIDECARS_CHANGED_COUNT(n=4)
    assert "311" in page.existing_label.text()
    assert not page.apply_button.isEnabled()
    assert page.bar.why_label.text() == words.PLEX_SIDECARS_WHY_TICK()
    calls = len(service.calls)
    page.replace_box.click()
    assert page.apply_button.isEnabled() and len(service.calls) == calls

    page.apply_button.click()
    settle(qtbot, page)
    assert service.named("preview") == [
        {"path": str(TRACK), "kind": "album", "replace_existing": True}
    ]
    assert service.named("execute") == [{"confirmation_id": "e" * 32}]
    (spec,) = asked
    assert spec.title == spec.confirm_label == words.PLEX_SIDECARS_CONFIRM_REPLACE(file="album.nfo")
    assert spec.scope == str(ALBUM_FILE)
    # The confirmation lists what changes, also what leaves the file, and nothing else.
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        ("Album title", "Harbour Lights", "Harbor Lights"),
        ("MusicBrainz release ID", None, RELEASE),
        ("MusicBrainz album artist ID", None, CREDIT),
        ("year", "2019", None),
    ]
    assert spec.extra_details == ALBUM_XML
    # The tick belongs to that file only.
    page.summary.check_button.click()
    settle(qtbot, page)
    assert not page.replace_box.isChecked()


def test_the_same_fields_need_no_write_and_the_artist_is_one_click_away(qtbot: Any) -> None:
    service = SidecarService(existing=ALBUM_XML)
    page, _asked = sidecar_page(qtbot, service)
    assert page.badge.text() == words.PLEX_SIDECARS_CURRENT()
    assert {row[-1] for row in cells(page)} == {"same"}
    assert not page.apply_button.isEnabled()
    assert page.bar.why_label.text() == words.PLEX_SIDECARS_NOTHING_TO_WRITE()
    assert page.other_button.text() == words.PLEX_SIDECARS_MAKE_ARTIST()
    page.other_button.click()
    settle(qtbot, page)
    assert page.kind.value() == "artist" and service.named("audit")[-1]["kind"] == "artist"
    assert page.target_label.text() == str(ARTIST_FILE)
    assert cells(page) == [("Artist name", "Mara Quill"), ("Artist sort name", "Quill, Mara")]
    assert page.apply_button.isEnabled()


def test_the_xml_can_be_read_and_copied(qtbot: Any) -> None:
    page, _asked = sidecar_page(qtbot, SidecarService())
    page.view.buttons["xml"].click()
    assert page.table.isHidden() and not page.xml_view.isHidden()
    assert page.xml_view.toPlainText() == ALBUM_XML and page.xml_view.isReadOnly()
    page.copy_button.click()
    assert QApplication.clipboard().text() == ALBUM_XML
    page.view.buttons["fields"].click()
    assert page.xml_view.isHidden() and page.copy_button.isHidden()


def test_a_declined_confirmation_writes_nothing(qtbot: Any) -> None:
    service = SidecarService()
    page, asked = sidecar_page(qtbot, service, answer=False)
    page.apply_button.click()
    settle(qtbot, page)
    assert len(asked) == 1 and not service.named("execute")
    assert page.outcome.message_label.text() == words.PLEX_SIDECARS_DECLINED()
    assert page.apply_button.isEnabled() and page.steps.current == PAGE_REVIEW


@pytest.mark.parametrize("existing", [None, OLD_XML])
def test_write_then_undo_puts_back_what_was_there(qtbot: Any, existing: str | None) -> None:
    service = SidecarService(existing=existing)
    page, asked = sidecar_page(qtbot, service)
    page.replace_box.setChecked(existing is not None)
    page.apply_button.click()
    settle(qtbot, page)
    assert page.outcome.message_label.text() == words.PLEX_SIDECARS_DONE(file="album.nfo")
    assert page.steps.current == PAGE_DONE
    assert page.apply_button.isHidden() and page.plex_button.isVisible()
    # What was there is gone from the page: the file now holds the written fields.
    assert page.table.isColumnHidden(1) and page.existing_label.isHidden()
    assert page.badge.text() == words.PLEX_SIDECARS_CURRENT()
    assert page.bar.undo_button.isVisible()
    page.bar.undo_button.click()
    settle(qtbot, page)
    assert service.named("undo") == [{"operation_id": "f" * 32}] and len(asked) == 2
    text = words.PLEX_SIDECARS_UNDONE_REPLACED if existing else words.PLEX_SIDECARS_UNDONE_NEW
    assert page.outcome.message_label.text() == text(file="album.nfo")
    # The page read the folder again and can write again.
    assert page.steps.current == PAGE_REVIEW and not page.bar.undo_button.isVisible()
    assert not page.replace_box.isChecked() and service.existing == existing


def test_a_declined_undo_keeps_the_written_file(qtbot: Any) -> None:
    service = SidecarService()
    page, asked = sidecar_page(qtbot, service)
    page.apply_button.click()
    settle(qtbot, page)
    page._confirm = lambda _page, spec: asked.append(spec) is not None
    page.bar.undo_button.click()
    settle(qtbot, page)
    assert not service.named("undo") and page.bar.undo_button.isEnabled()


def test_a_file_that_changed_since_the_check_is_not_replaced(qtbot: Any) -> None:
    service = SidecarService(existing=OLD_XML)
    page, asked = sidecar_page(qtbot, service)
    page.replace_box.setChecked(True)
    service.size = 999  # another program wrote it again
    page.apply_button.click()
    settle(qtbot, page)
    assert not asked and not service.named("execute")
    assert page.outcome.message_label.text() == words.PLEX_SIDECARS_CHANGED_SINCE()
    # The page shows the new file, and it needs its own tick.
    assert "999" in page.existing_label.text()
    assert not page.replace_box.isChecked() and not page.apply_button.isEnabled()


@pytest.mark.parametrize("step", ["preview", "execute"])
def test_a_refused_step_says_why_and_reads_the_folder_again(qtbot: Any, step: str) -> None:
    service = SidecarService()
    service.errors[step] = "The sidecar changed while its bytes were verified."
    page, _asked = sidecar_page(qtbot, service)
    page.apply_button.click()
    settle(qtbot, page)
    assert page.outcome.message_label.text() == service.errors[step]
    assert len(service.named("audit")) == 2 and not page.bar.undo_button.isVisible()


def test_an_unknown_answer_never_claims_that_nothing_was_written(qtbot: Any) -> None:
    class Unsure(SidecarService):
        def invoke(self, operation: str, arguments: Any, *, controls: Any = None) -> dict[str, Any]:
            answer = super().invoke(operation, arguments)
            return {**answer, "status": "prepared"} if operation == "plex.nfo.execute" else answer

    page, _asked = sidecar_page(qtbot, Unsure())
    page.apply_button.click()
    settle(qtbot, page)
    assert page.outcome.message_label.text() == words.PLEX_SIDECARS_UNSURE()
    assert not page.bar.undo_button.isVisible()


def test_a_failed_check_is_said_and_can_be_repeated(qtbot: Any) -> None:
    service = SidecarService()
    service.errors["audit"] = "The track is outside the available library folders."
    page, _asked = sidecar_page(qtbot, service)
    assert page.summary.note_label.text() == service.errors["audit"]
    assert page.steps.current == PAGE_CHECK and page.steps.stopped
    assert not page.apply_button.isEnabled() and page.content.isHidden()
    service.errors.clear()
    page.summary.check_button.click()
    settle(qtbot, page)
    assert page.steps.current == PAGE_REVIEW and page.apply_button.isEnabled()


def test_plex_is_compared_with_the_written_fields(qtbot: Any) -> None:
    service = SidecarService()
    page, _asked = sidecar_page(qtbot, service)
    page.apply_button.click()
    settle(qtbot, page)
    service.plex = {
        "status": "checked",
        "fields": [
            {"field": "title", "status": "matched", "observed": "Harbor Lights"},
            {"field": "albumArtistCredits/artist", "status": "different", "observed": "M. Quill"},
            {"field": "musicbrainzalbumid", "status": "unavailable", "observed": None},
        ],
    }
    page.plex_button.click()
    settle(qtbot, page)
    assert service.named("check") == [{"operation_id": "f" * 32}]
    shown = {row[0]: row[-1] for row in cells(page)}
    assert shown["Album title"] == words.PLEX_SIDECARS_PLEX_MATCHES()
    assert shown["Album artist"] == words.PLEX_SIDECARS_PLEX_DIFFERENT(value="M. Quill")
    assert shown["MusicBrainz release ID"] == words.PLEX_SIDECARS_PLEX_MISSING()
    assert words.PLEX_SIDECARS_PLEX_COUNT(matched=1, n=3) in page.outcome.message_label.text()
    assert "Album title" in page.outcome.message_label.text()
    assert page.bar.undo_button.isVisible()

    service.plex = {"status": "unavailable", "fields": [], "message": "Plex has no such track."}
    page.plex_button.click()
    settle(qtbot, page)
    assert page.table.isColumnHidden(3)
    assert "Plex has no such track." in page.outcome.message_label.text()


def test_without_the_setting_the_page_says_what_to_turn_on(qtbot: Any) -> None:
    on = [False]
    service = SidecarService()
    page, _asked = sidecar_page(qtbot, service, enabled=lambda: on[0])
    fields: list[str] = []
    page.settings_requested.connect(fields.append)
    assert page.start_panel.isVisible() and not service.calls
    assert page.start_heading.text() == words.PLEX_SIDECARS_OFF()
    assert not page.bar.isVisible() and page.steps.current == PAGE_SCOPE
    page.settings_button.click()
    assert fields == ["plex_music_nfo_enabled"]
    # Back from Settings, the page goes on with the same track.
    page.hide()
    on[0] = True
    page.show()
    settle(qtbot, page)
    assert not page.start_panel.isVisible() and page.apply_button.isEnabled()


def test_none_or_several_tracks_need_a_choice(qtbot: Any) -> None:
    service = SidecarService()
    page, _asked = sidecar_page(qtbot, service, track=None)
    opened: list[bool] = []
    page.library_requested.connect(lambda: opened.append(True))
    assert page.start_heading.text() == words.PLEX_SIDECARS_CHOOSE_ONE()
    assert page.first_button.isHidden() and page.settings_button.isHidden()
    page.library_button.click()
    assert opened == [True] and not service.calls
    page.open_for(None, selected=3, first=TRACK)
    assert page.start_note.text() == words.PLEX_SIDECARS_MANY_NOTE(n=3)
    page.first_button.click()
    settle(qtbot, page)
    assert page.track == TRACK and page.apply_button.isEnabled()


def test_a_read_only_window_compares_and_each_write_asks(qtbot: Any) -> None:
    asked_for: list[tuple[str, Any]] = []

    def blocked(action: str, retry: Any, *_more: Any) -> bool:
        asked_for.append((action, retry))
        return True

    service = SidecarService()
    page, asked = sidecar_page(qtbot, service)
    page.write_blocker = blocked
    page.apply_button.click()
    settle(qtbot, page)
    assert [action for action, _retry in asked_for] == ["write a Plex sidecar"]
    assert page.apply_button.isEnabled() and not asked
    assert [name for name, _values in service.calls] == ["plex.nfo.audit"]
    # Writing is available now: the same click goes on.
    page.write_blocker = None
    asked_for[0][1]()
    settle(qtbot, page)
    assert len(asked) == 1 and service.named("execute")


def test_this_window_reads_itself_while_the_background_server_writes(qtbot: Any) -> None:
    from beatneat.ui.tool_server_service import ToolServerService

    local = SidecarService()
    client = SimpleNamespace(call=lambda *_args, **_more: pytest.fail("a read went out"))
    server = ToolServerService(local, client)  # type: ignore[arg-type]
    page, _asked = sidecar_page(qtbot, server)
    assert len(local.named("audit")) == 1 and page.apply_button.isEnabled()


def test_a_plan_and_a_write_on_the_server_are_runs_that_count_the_songs(qtbot: Any) -> None:
    """An artist's folder can hold hundreds of songs, more than one request can wait for."""

    from beatneat.ui.tool_server_service import ToolServerService

    local, sent, answer = SidecarService(), [], Semaphore(0)

    class Server:
        def run_operation(self, operation: str, arguments: Any, *, progress: Any) -> Any:
            progress(120, 412, "Server")
            sent.append(operation)
            assert answer.acquire(timeout=10)
            return local.invoke(operation, arguments)

        def call(self, operation: str, _arguments: Any, **_more: Any) -> Any:
            pytest.fail(f"{operation} went out as one request")

    page, _asked = sidecar_page(qtbot, ToolServerService(local, Server()))  # type: ignore[arg-type]
    page.apply_button.click()
    said = words.PLEX_SIDECARS_READ_COUNT(done=120, total=412)
    for operation in ("plex.nfo.preview", "plex.nfo.execute"):
        qtbot.waitUntil(lambda name=operation: sent[-1:] == [name], timeout=5_000)
        qtbot.waitUntil(lambda: page.run_line.progress_label.text() == said, timeout=5_000)
        assert page.run_line.isVisible() and page.run_line.progress_bar.maximum() == 412
        answer.release()
    qtbot.waitUntil(lambda: bool(page._written), timeout=5_000)
    assert sent == ["plex.nfo.preview", "plex.nfo.execute"]


def test_the_check_counts_the_songs_it_reads(qtbot: Any) -> None:
    entered, release = Event(), Event()

    class Slow(SidecarService):
        def invoke(self, operation: str, arguments: Any, *, controls: Any = None) -> dict[str, Any]:
            controls.hooks("progress")["progress"](7, 14, "")
            entered.set()
            assert release.wait(10)
            return super().invoke(operation, arguments)

    page = PlexSidecarsPage(Slow)
    qtbot.addWidget(page)
    page.open_for(TRACK)
    qtbot.waitUntil(entered.is_set, timeout=5_000)
    said = words.PLEX_SIDECARS_READ_COUNT(done=7, total=14)
    try:
        qtbot.waitUntil(lambda: page.summary.note_label.text() == said, timeout=5_000)
    finally:
        release.set()
    settle(qtbot, page)
    assert page.summary.note_label.text() != said


def test_everything_works_with_the_keyboard(qtbot: Any) -> None:
    service = SidecarService(existing=OLD_XML)
    page, _asked = sidecar_page(qtbot, service)
    page.activateWindow()
    page.replace_box.setFocus()
    qtbot.keyClick(page.replace_box, Qt.Key.Key_Space)
    assert page.apply_button.isEnabled()
    qtbot.keyClick(page.apply_button, Qt.Key.Key_Space)
    settle(qtbot, page)
    assert service.named("execute")
    qtbot.keyClick(page.bar.undo_button, Qt.Key.Key_Space)
    settle(qtbot, page)
    assert service.named("undo")


def test_a_sidecar_of_another_program_is_read_with_care() -> None:
    assert existing_values(None) is None
    assert existing_values("not xml") is None
    assert existing_values("<movie><title>Sea</title></movie>") is None
    assert (
        existing_values("<!DOCTYPE a [<!ENTITY b 'c'>]><album><title>&b;</title></album>") is None
    )
    assert existing_values("<album><genre>Folk</genre><genre>Jazz</genre><x/></album>") == {
        "genre": "Folk, Jazz"
    }


def test_the_file_is_never_shown_as_read_when_it_is_not(qtbot: Any) -> None:
    page, _asked = sidecar_page(qtbot, SidecarService(existing="plain text"))
    assert {row[1] for row in cells(page)} == {"—"}
    assert page.field_note.text() == words.PLEX_SIDECARS_NOT_READ()
    page.replace_box.click()
    assert page.apply_button.isEnabled()  # its bytes go to recovery first


def test_the_track_name_is_shown_as_it_is(qtbot: Any) -> None:
    page, _asked = sidecar_page(qtbot, SidecarService(), track=Path("Library/A/B/Salt & Sea.mp3"))
    assert "Salt & Sea" in page.track_label.text()
    page.open_for(None, selected=2, first=Path("Library/A/B/Salt & Sea.mp3"))
    assert "Salt && Sea" in page.first_button.text()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_the_confirmation_keeps_its_evidence_in_every_language(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        page, asked = sidecar_page(qtbot, SidecarService(existing=OLD_XML), answer=False)
        page.replace_box.setChecked(True)
        page.apply_button.click()
        settle(qtbot, page)
    (spec,) = asked
    assert spec.scope == str(ALBUM_FILE) and spec.extra_details == ALBUM_XML
    assert "c" * 64 in spec.summary and "album.nfo" in spec.title
    assert spec.rows[0].field != "Album title" and spec.rows[0].after == "Harbor Lights"


def test_text_of_another_program_is_never_read_as_markup(qtbot: Any) -> None:
    title = "&lt;img src='//server/share/x.png'&gt;"
    page, _asked = sidecar_page(
        qtbot, SidecarService(existing=f"<album><title>{title}</title></album>")
    )
    cell = page.table.item(0, 1)
    assert cell.text() == "<img src='//server/share/x.png'>"
    assert "<img" not in cell.toolTip() and "&lt;img" in cell.toolTip()


# -- the review of 0.9.9 -------------------------------------------------------------------------


def test_a_plan_that_ends_while_another_page_is_open_asks_and_writes_nothing(qtbot: Any) -> None:
    entered, release = Event(), Event()
    service = SidecarService(existing=OLD_XML)

    def hold(name: str) -> None:
        if name == "preview":
            entered.set()
            release.wait(10)

    service.on_call = hold
    page, asked = sidecar_page(qtbot, service)
    page.replace_box.setChecked(True)
    page.apply_button.click()
    qtbot.waitUntil(entered.is_set, timeout=5_000)
    page.hide()
    release.set()
    settle(qtbot, page)
    assert asked == [] and service.named("execute") == []
    page.show()
    assert page.outcome.message_label.text().startswith("You left this page before the question")
    assert page.apply_button.isEnabled()


def test_a_track_opened_during_a_write_is_shown_after_it(qtbot: Any) -> None:
    entered, release = Event(), Event()
    service = SidecarService()

    def hold(name: str) -> None:
        if name == "execute":
            entered.set()
            release.wait(10)

    service.on_call = hold
    page, _ = sidecar_page(qtbot, service)
    page.apply_button.click()
    qtbot.waitUntil(entered.is_set, timeout=5_000)
    other = FOLDER.parent / "Low Tide" / "02 Tidewater.mp3"
    page.open_for(other)
    assert page.track == TRACK and page.writing
    release.set()
    qtbot.waitUntil(lambda: page.track == other, timeout=5_000)
    settle(qtbot, page)
    assert service.named("audit")[-1]["path"] == str(other)
    written = Path("Harbor Lights") / "album.nfo"
    assert page.outcome.message_label.text() == f"Wrote {written} and verified it."
    assert page.bar.done.isHidden()


def test_a_file_that_cannot_be_read_as_a_sidecar_is_named_before_it_goes(qtbot: Any) -> None:
    page, asked = sidecar_page(qtbot, SidecarService(existing="my own notes"), answer=False)
    assert (
        page.summary.headline_label.text()
        == "The album.nfo in the folder can't be read as a sidecar"
    )
    page.replace_box.setChecked(True)
    page.apply_button.click()
    settle(qtbot, page)
    (problem,) = asked[0].problems
    assert "All of it is replaced" in problem


def test_comments_attributes_and_empty_entries_that_leave_are_counted(qtbot: Any) -> None:
    more = ALBUM_XML.replace(
        "<title>", '<!-- my own notes --><locked/><title lang="en">', 1
    ).replace("<album>", "<album>\n  <!-- another -->", 1)
    page, asked = sidecar_page(qtbot, SidecarService(existing=more), answer=False)
    line = "4 comments, attributes or empty entries leave the file too."
    assert page.field_note.text().startswith(line)
    page.replace_box.setChecked(True)
    page.apply_button.click()
    settle(qtbot, page)
    assert asked[0].problems == (line,)
    # An ordinary file of another program loses fields only, and those are in the table.
    page, asked = sidecar_page(qtbot, SidecarService(existing=OLD_XML), answer=False)
    assert "leave the file" not in page.field_note.text()
    page.replace_box.setChecked(True)
    page.apply_button.click()
    settle(qtbot, page)
    assert asked[0].problems == ()


@pytest.mark.parametrize(
    ("existing", "count"),
    [
        (None, 0),
        ("not a sidecar", 0),
        (ALBUM_XML, 0),
        ("<!-- before --><album><title>Old</title></album>", 1),
        # The new file fills the empty title, so the table lists it.
        ("<album><title/></album>", 0),
        ("<album>loose words<title>Old</title></album>", 1),
        ("<album><?tool keep?><title>Old</title></album>", 1),
        ('<album><thumb aspect="cover" type="front">x.jpg</thumb></album>', 2),
    ],
)
def test_what_leaves_beside_the_fields(existing: str | None, count: int) -> None:
    assert details_that_leave(existing, ALBUM_XML) == count


def test_return_from_library_drops_old_sidecar_and_consent(qtbot: Any) -> None:
    service = SidecarService()
    page, _asked = sidecar_page(qtbot, service, track=None)
    selection = [TRACK]
    page.library_selection = lambda: tuple(selection)
    page.hide()
    page.show()
    settle(qtbot, page)
    assert page.track == TRACK
    page.replace_box.setChecked(True)
    page.hide()
    selection[:] = [TRACK.with_name("Rain.flac")]
    page.show()
    settle(qtbot, page)
    assert page.track == selection[0]
    assert not page.replace_box.isChecked()
    page.hide()
    selection.clear()
    page.show()
    settle(qtbot, page)
    assert page.track is None and not page.apply_button.isEnabled()


def test_sidecar_badge_uses_library_selection() -> None:
    from beatneat.application.tool_states import ToolState
    from beatneat.ui.tools_list import row_facts

    state = ToolState("unknown", "")
    assert row_facts("plex_sidecars", state).badge
    assert not row_facts("plex_sidecars", state, selected=1).badge

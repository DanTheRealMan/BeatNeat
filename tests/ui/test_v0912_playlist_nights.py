"""0.9.12: the Copies view of the Playlists page: which copies are renewed every night, how that
went, and when it happens next. Made-up copies and no program."""

from __future__ import annotations

from string import Formatter
from typing import Any

import pytest
from tests.ui.playlists_page_fakes import playlists_page, ready

from beatneat.application.jriver_follow_up import GONE_ENTRY
from beatneat.application.playlist_contract import (
    BLOCKS,
    FILES_MISSING_HELP,
    SONG_WAITS_HELP,
    blocked,
)
from beatneat.application.playlist_copies import _OTHER_SONGS
from beatneat.application.playlist_file_writer import _WRITTEN_AGAIN
from beatneat.application.playlist_jriver_copies import (
    CHANGED_SINCE,
    NOTHING_DONE,
    READ_ONLY,
    WRITTEN_AGAIN,
)
from beatneat.application.playlist_nightly_copies import CHOICES_LOST
from beatneat.db.m3u_previews import SavedArrangements
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_model import notice_words
from beatneat.ui.playlist_copies_view import last_words, schedule_words
from beatneat.ui.playlists_page import ARRANGE, COPIES


def _copy(name: str, program: str = "jriver", **more: Any) -> dict[str, Any]:
    return {
        "copy_id": name.lower(),
        "program": program,
        "device": None,
        "folder": None,
        "name": name,
        "path": None,
        "playlist": "file:Drive.m3u8",
        "playlist_name": "Drive",
        "written_at": "2026-12-20T10:00:00+00:00",
        "change_id": "0" * 32,
        "every_night": False,
        "by_app": False,
        "blocked": None,
        "open": None,
        "last": None,
        **more,
    }


def _last(status: str, code: str = "", **more: Any) -> dict[str, Any]:
    fields = more.pop("fields", {})
    notice = blocked(code, **fields) if code else None
    return {
        "status": status,
        "at": "2026-12-24T02:01:00+00:00",
        "code": code,
        "message": "" if notice is None else notice.reason,
        "help": "" if notice is None else notice.help,
        "change_id": None,
        "written": 0,
        "left_out": 0,
        "songs": [],
        **more,
    }


def _shown(page: Any) -> list[list[str]]:
    table = page.copies.table
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def _page(qtbot: Any, *copies: dict[str, Any], **more: Any) -> tuple[Any, Any]:
    page, service, _asked = playlists_page(qtbot, wait=False, **more)
    service.copies.nights = list(copies)
    page.show()
    ready(qtbot, page)
    page.show_view(COPIES)
    ready(qtbot, page)
    return page, service


def test_the_choice_is_off_at_first_and_is_saved(qtbot: Any) -> None:
    page, service = _page(qtbot, _copy("Car"), _copy("Road", "kodi", device="Den"))
    assert [row[:3] for row in _shown(page)] == [
        ["Drive", "Car in JRiver", "Off"],
        ["Drive", "Road in Kodi (Den)", "Off"],
    ]
    assert "No copy is renewed every night now." in page.copies.schedule.text()
    assert "02:00" in page.copies.schedule.text() and "06:30" in page.copies.schedule.text()
    box = page.copies.every_night
    assert box.text() == "Renew this copy every night"
    assert not box.isEnabled() and not box.isChecked()  # no copy is chosen yet
    page.copies.table.selectRow(1)
    assert box.isEnabled() and not box.isChecked() and "Written" in page.copies.detail.text()
    box.click()
    ready(qtbot, page)
    assert [row["every_night"] for row in service.copies.nights] == [False, True]
    assert box.isChecked() and page.copies.current["name"] == "Road"
    assert _shown(page)[1][2] == "On" and "Next time:" in page.copies.schedule.text()
    box.click()
    ready(qtbot, page)
    assert not service.copies.nights[1]["every_night"] and not box.isChecked()


def test_a_choice_that_is_not_saved_does_not_look_saved(qtbot: Any) -> None:
    page, service = _page(qtbot, _copy("Car"))
    page.copies.table.selectRow(0)
    service.errors["copies.set"] = ValueError("The disk is full.")
    page.copies.every_night.click()
    ready(qtbot, page)
    assert not page.copies.every_night.isChecked()
    assert "The disk is full." in page.outcome.message_label.text()
    # A window that only reads says so, and the checkbox goes back too.
    del service.errors["copies.set"]
    page.write_blocker = lambda _action, _click: "Another window writes."
    page.copies.every_night.click()
    ready(qtbot, page)
    assert not page.copies.every_night.isChecked() and not service.copies.nights[0]["every_night"]
    assert "Another window writes." in page.outcome.message_label.text()


def test_the_page_says_what_the_last_night_did(qtbot: Any) -> None:
    fields = {"name": "Road", "program": "Navidrome"}
    page, service = _page(
        qtbot,
        _copy("Car", every_night=True, last=_last("renewed", written=2, left_out=1)),
        _copy(
            "Road",
            "navidrome",
            every_night=True,
            last=_last("left", "copy_changed", fields=fields),
        ),
    )
    assert _shown(page)[0][3].startswith("Renewed · ")
    assert _shown(page)[1][3].startswith("Left alone · ")
    page.copies.table.selectRow(0)
    assert page.copies.detail.text() == (
        "Renewed with 2 songs. 1 song could not go along. You can undo it in Activity."
    )
    page.copies.table.selectRow(1)
    assert 'Somebody changed the copy "Road" in Navidrome' in page.copies.detail.text()
    # A night passed while the page was open: coming back to the view reads it again.
    service.copies.last_run = {
        "at": "2026-12-24T02:01:00+00:00",
        "renewed": 1,
        "current": 0,
        "left": 1,
        "kept": 1,
        "failed": 0,
    }
    page.show_view(ARRANGE)
    page.show_view(COPIES)
    ready(qtbot, page)
    said = page.copies.schedule.text()
    assert "Last time:" in said and "1 copy renewed." in said and "Next time:" in said
    assert "2 copies were not renewed." in said and "needed nothing" not in said


def test_the_songs_that_stay_behind_have_names(qtbot: Any) -> None:
    fields = {"count": "7"}
    names = [f"Artist - Song {number}" for number in range(1, 6)]
    page, _service = _page(
        qtbot,
        _copy(
            "Car",
            every_night=True,
            last=_last("kept", "songs_not_listed", fields=fields, left_out=7, songs=names),
        ),
        _copy(
            "Road",
            every_night=True,
            last=_last("renewed", written=2, left_out=1, songs=["Song 9"]),
        ),
    )
    page.copies.table.selectRow(0)
    said = page.copies.detail.text()
    assert "JRiver doesn't list now: 7. The copy stays as it was." in said
    assert "Songs: Artist - Song 1, " in said and "Artist - Song 5 and more." in said
    assert said.index("Songs: ") < said.index("After a Rename")
    page.copies.table.selectRow(1)
    said = page.copies.detail.text()
    assert "1 song could not go along. Songs: Song 9." in said


def test_a_song_that_waits_for_plex_says_what_helps(qtbot: Any) -> None:
    waits = _last("kept", "waiting_song", help=SONG_WAITS_HELP)
    late = _last("kept", "song_overdue")
    page, _service = _page(
        qtbot,
        _copy("Car", every_night=True, last=waits),
        _copy("Road", every_night=True, last=late),
    )
    assert _shown(page)[0][3].startswith(words.LISTS_COPIES_KEPT())
    for row, last in enumerate((waits, late)):
        page.copies.table.selectRow(row)
        assert page.copies.detail.text() == f"{last['message']} {last['help']}"


def test_choices_that_could_not_be_read_are_named_until_the_person_chooses(qtbot: Any) -> None:
    page, service = _page(qtbot, _copy("Car"))
    assert not page.copies.lost.isVisible()
    service.copies.unreadable = True
    page.show_view(COPIES)
    ready(qtbot, page)
    assert page.copies.lost.isVisible() and page.copies.lost.text() == CHOICES_LOST
    page.copies.table.selectRow(0)
    page.copies.every_night.click()
    ready(qtbot, page)
    assert not page.copies.lost.isVisible()


def test_a_copy_settings_have_no_place_for_says_why(qtbot: Any) -> None:
    block = blocked("copy_off", program="JRiver").document()
    page, service = _page(
        qtbot,
        _copy("Car", every_night=True, blocked=block, last=_last("renewed", written=2)),
        _copy("Road", blocked=block, last=_last("renewed", written=2)),
    )
    assert _shown(page)[0][2:] == ["On", "Not renewed"]
    page.copies.table.selectRow(0)
    assert "JRiver is switched off in Settings" in page.copies.detail.text()
    page.copies.table.selectRow(1)  # it isn't renewed anyway
    assert "Renewed with 2 songs." in page.copies.detail.text()
    page.copies.table.selectRow(0)
    page.copies.every_night.click()  # and the choice can be taken back on such a day
    ready(qtbot, page)
    assert not service.copies.nights[0]["every_night"]


def test_the_page_says_that_an_ai_app_chose_it(qtbot: Any) -> None:
    page, _service = _page(qtbot, _copy("Car", every_night=True, by_app=True))
    page.copies.table.selectRow(0)
    assert page.copies.detail.text().endswith("An AI app chose the nightly renewal.")


def test_a_copy_that_was_cut_off_offers_the_ways_on(qtbot: Any) -> None:
    words_in_jriver = (
        'BeatNeat stopped while it was filling "Car" in JRiver. Songs can be missing there.'
    )
    change = {
        "change_id": "1" * 32,
        "playlist": "file:Drive.m3u8",
        "name": "Drive",
        "copy_name": "Car",
        "program": "jriver",
        "state": "open",
        "changed_at": "2026-12-24T02:01:00+00:00",
        "message": words_in_jriver,
        "choices": ["continue", "put_back"],
    }
    page, _service = _page(qtbot, _copy("Car", every_night=True, open=change), _copy("Road"))
    assert _shown(page)[0][3] == "Stopped halfway"
    ways = page.copies.ways
    assert not ways["continue"].isVisible() and not ways["put_back"].isVisible()
    page.copies.table.selectRow(0)
    assert page.copies.detail.text() == words_in_jriver
    assert ways["continue"].isVisible() and ways["put_back"].isVisible()
    asked: list[tuple[str, str]] = []
    page.copies.decided.disconnect(page._decide)
    page.copies.decided.connect(lambda of, choice: asked.append((of["change_id"], choice)))
    for way in ways.values():
        way.click()
    assert asked == [("1" * 32, "continue"), ("1" * 32, "put_back")]
    page.copies.table.selectRow(1)
    assert not ways["continue"].isVisible()


def test_no_copies_and_copies_that_cannot_be_read_differ(qtbot: Any) -> None:
    page, service = _page(qtbot)
    assert page.copies.empty.text() == words.LISTS_COPIES_EMPTY()
    assert not page.copies.every_night.isVisible() and page.views.value() == COPIES
    assert not page.bar.isVisible() and not page.summary.isVisible()
    service.errors["copies.list"] = ValueError("No answer came.")
    page.show_view(COPIES)
    ready(qtbot, page)
    assert page.copies.empty.text() == f"{words.LISTS_COPIES_NOT_READ()} No answer came."


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_every_reason_is_in_the_readers_language(language: str) -> None:
    cases = [
        _last("renewed", written=2),
        _last("current", message="The copy already has these songs in this order."),
        _last("current", "copy_undone"),
        _last("left", "copy_changed", fields={"name": "Car", "program": "JRiver"}),
        _last("left", "copy_gone", fields={"name": "Car", "program": "JRiver"}),
        _last("kept", "source_empty"),
        _last("kept", "songs_away", fields={"count": "3", "folder": "Q:\\"}),
        _last("kept", "copy_moved", fields={"program": "Kodi (Den)"}),
        _last("kept", "no_answer", fields={"program": "JRiver"}),
        _last("kept", "songs_missing", fields={"count": "3"}, left_out=3, songs=["A"]),
        _last("kept", "songs_not_listed", fields={"count": "3"}, left_out=3, songs=["A"]),
        _last("kept", "none_listed"),
        _last("kept", "copy_off", fields={"program": "JRiver"}),
        _last("kept", "copy_elsewhere", fields={"program": "JRiver"}),
        _last("kept", "other_playlist"),
        _last("kept", "waiting_song", help=SONG_WAITS_HELP),
        _last("kept", "song_overdue"),
        *(_last("kept", "refused", fields={"detail": detail}) for detail in REFUSED),
    ]
    english = [last_words(_copy("Car", last=last)) for last in cases]
    listed = {
        "schedule": {"start": "02:00", "end": "06:30"},
        "next_at": None,
        "last_run": None,
    }
    plain = schedule_words(listed)
    with using_catalog(load_catalog(language)):
        for last, text in zip(cases, english, strict=True):
            said = last_words(_copy("Car", last=last))
            assert said != text and "{" not in said
        assert schedule_words(listed) != plain


# What a writer of copies can say, as it says it.
REFUSED = (
    GONE_ENTRY,
    WRITTEN_AGAIN,
    CHANGED_SINCE,
    NOTHING_DONE,
    _WRITTEN_AGAIN,
    _OTHER_SONGS,
    SavedArrangements._STALE,
    "The disk is full.",
    "The folder Q:\\Out is not there.",
    "Road.m3u8 is not an ordinary file.",
    "Road.m3u8 is too large to be a playlist.",
    "Road.m3u8 could not be written.",
    "There now is a file with the name Road.m3u8.",
    "Road.m3u8 changed after the preview. Preview again.",
    "Road.m3u8 could not be kept, so it was not replaced.",
    "Road.m3u8 changed after BeatNeat wrote it. Undo left it alone.",
)


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_no_reason_and_no_help_stays_english(language: str) -> None:
    """Every notice of the playlists, and every sentence of the writers of copies."""

    for code, (text, _help, _copy_helps) in BLOCKS.items():
        fields = {name: "7" for _text, name, _spec, _kind in Formatter().parse(text) if name}
        details = REFUSED if code == "refused" else (READ_ONLY,)
        for detail in details:
            notice = blocked(code, **{**fields, "detail": detail}).document()
            with using_catalog(load_catalog(language)):
                reason, helps = notice_words(notice)
            assert reason != notice["reason"], (code, reason)
            assert helps != notice["help"], (code, helps)
    with using_catalog(load_catalog(language)):
        for code, text in (
            ("songs_missing", FILES_MISSING_HELP),
            ("waiting_song", SONG_WAITS_HELP),
        ):
            assert notice_words({"code": code, "reason": "", "help": text})[1] != text
        assert words.LISTS_COPIES_LOST() != words.LISTS_COPIES_LOST.text == CHOICES_LOST

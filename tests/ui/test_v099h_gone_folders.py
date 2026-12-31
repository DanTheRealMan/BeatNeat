"""0.9.9 (second review of Media servers): a Clean whose list holds whole folders waits until the
person says that they were really deleted, and the page tells how the job it started ended.
Every name and answer is made up."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QLabel, QPlainTextEdit, QPushButton
from tests.ui.test_v099h_media_servers import (
    _SCOPE,
    CONFIRMATION,
    _choose,
    _message,
    _open,
    _Service,
)
from tests.ui.tool_pages import apply, idle

from beatneat.ui import review_messages as words
from beatneat.ui.kodi_library_tool import GoneFolders
from beatneat.ui.media_servers_page import KODI_CLEAN, KODI_PICTURES
from beatneat.ui.server_job_watch import JobWatch
from beatneat.ui.tool_run import ToolRunPage

CHECK = "media_servers.kodi.clean.preview"
RUN = "d" * 32


def _answer(
    folders: int, songs: int = 40, *, confirmation: str = CONFIRMATION, small: int = 0
) -> dict[str, Any]:
    """A check with ``folders`` whole folders gone, the largest first, and ``small`` ones with 12
    songs each."""

    gone = [{"folder": f"M:\\Music\\Disk{n}", "songs": songs - n} for n in range(folders)]
    lines = [
        {
            "songid": 1_000 * n + at,
            "file": f"smb://nas/Music/Disk{n}/{at:02}.mp3",
            "history": {"plays": 0, "rating": None},
        }
        for n, item in enumerate(gone or [{"songs": 2}])
        for at in range(int(str(item["songs"])))
    ]
    return {
        "status": "ready",
        "device": "Den",
        "count": len(lines),
        "lines": lines,
        "more": 0,
        "confirmation_id": confirmation,
        "gone_folders": gone,
        "small_folders": {
            "count": small,
            "songs": 12 * small,
            "folders": [{"folder": f"M:\\Music\\Single{n}", "songs": 12} for n in range(small)],
        },
    }


def _checked(qtbot: Any, answer: Any, **more: Any) -> tuple[ToolRunPage, list[Any], _Service]:
    service = _Service(**{CHECK: answer, **more})
    page, specs = _open(qtbot, service, KODI_CLEAN)
    _choose(page, **_SCOPE[KODI_CLEAN])
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(page.rows))
    return page, specs, service


def _box(page: ToolRunPage) -> QCheckBox:
    (box,) = page.findChildren(QCheckBox, "kodiFoldersDeleted")
    return box


def _seen(page: ToolRunPage) -> bool:
    return bool(_box(page).isVisibleTo(page))


def _folders(page: ToolRunPage) -> str:
    (label,) = page.findChildren(QLabel, "kodiGoneFolderList")
    return str(label.text())


def _why(page: ToolRunPage) -> str:
    return page._view.shell.bar.why_label.text()  # type: ignore[union-attr]


def _tick_all(page: ToolRunPage) -> list[str]:
    keys = [row.key for row in page.rows]
    page.set_checked(keys)
    return keys


# -- the folders ---------------------------------------------------------------------------------


def test_clean_waits_until_the_gone_folders_are_said_to_be_deleted(qtbot: Any) -> None:
    page, specs, service = _checked(qtbot, _answer(7))
    assert _seen(page) and not _box(page).isChecked()
    assert _box(page).text() == "These folders were really deleted"
    lines = _folders(page).splitlines()
    assert lines[1:] == [f"M:\\Music\\Disk{n}: {40 - n} songs" for n in range(5)] + [
        "and 2 more folders"
    ]

    keys = _tick_all(page)
    assert not page.apply_button.isEnabled() and _why(page) == words.KODI_DELETED_FIRST()
    page.apply_checked()
    assert _message(page) == words.KODI_DELETED_FIRST() and specs == [] and service.jobs == []

    _box(page).click()
    assert page.apply_button.isEnabled() and str(len(keys)) in page.apply_button.text()
    # Off again with the box.
    _box(page).click()
    assert not page.apply_button.isEnabled()
    _box(page).click()

    apply(qtbot, page, keys)
    (spec,) = specs
    assert spec.kind == "remove" and spec.no_undo and spec.required_acknowledgement
    assert list(spec.problems) == lines
    # The job gets every folder of the check, also the ones that are only counted.
    assert service.jobs == [
        (
            "media_servers.kodi.clean",
            {
                "confirmation_id": CONFIRMATION,
                "deleted_folders": [f"M:\\Music\\Disk{n}" for n in range(7)],
            },
        )
    ]
    # Nothing is left to say once the list was sent.
    qtbot.waitUntil(lambda: not _seen(page))


@pytest.mark.parametrize("folders", [0, 1, 7])
@pytest.mark.parametrize("small", [0, 1, 40])
def test_the_smaller_folders_are_counted_and_can_be_seen(
    qtbot: Any, folders: int, small: int
) -> None:
    """The page and the question give their number and their songs together, and list them all."""

    page, specs, _service = _checked(qtbot, _answer(folders, small=small))
    (note,) = page.findChildren(GoneFolders)
    (show,) = page.findChildren(QPushButton, "kodiShowSmallFolders")
    (listed,) = page.findChildren(QPlainTextEdit, "kodiSmallFolderList")
    assert note.isVisibleTo(page) is bool(folders or small)
    assert show.isVisibleTo(page) is bool(small) and not listed.isVisibleTo(page)
    # Only the large ones need the person's word: a drive with single songs would ask each time.
    assert _seen(page) is bool(folders)
    said = ""
    if small:
        songs = "12 songs" if small == 1 else "480 songs"
        noun = "folder" if small == 1 else "folders"
        said = f"{small} {'smaller ' if folders else 'small '}{noun} ({songs})"
        assert said in _folders(page).splitlines()[-1]
        show.click()
        assert listed.isVisibleTo(page)
        assert listed.toPlainText().splitlines() == [
            f"M:\\Music\\Single{n}: 12 songs" for n in range(small)
        ]
        show.click()
        assert not listed.isVisibleTo(page)

    keys = _tick_all(page)
    if folders:
        _box(page).click()
    apply(qtbot, page, keys)
    (spec,) = specs
    assert spec.no_undo and spec.kind == "remove"
    text = " ".join((spec.summary, *spec.problems, spec.reversibility))
    assert "ratings" in text and "play" in text  # what Kodi loses with them
    assert len(spec.extra_details.splitlines()) == folders + small
    if small:
        assert said in spec.problems[-1] and spec.details_problem == spec.problems[-1]
        assert spec.extra_details_name == words.KODI_FOLDERS_LIST()


def test_one_folder_is_named_as_one(qtbot: Any) -> None:
    page, _specs, _service = _checked(qtbot, _answer(1))
    assert _box(page).text() == "This folder was really deleted"
    assert _folders(page).splitlines()[1:] == ["M:\\Music\\Disk0: 40 songs"]


def test_a_check_without_gone_folders_asks_nothing(qtbot: Any) -> None:
    page, specs, service = _checked(qtbot, _answer(0))
    assert not _seen(page)
    apply(qtbot, page, _tick_all(page))
    assert specs[0].problems == ()
    assert service.jobs == [("media_servers.kodi.clean", {"confirmation_id": CONFIRMATION})]


@pytest.mark.parametrize("second", ["the same", "it fails", "nothing gone"])
def test_every_new_check_asks_again(qtbot: Any, second: str) -> None:
    answers = [_answer(1)]
    answers.append(
        {"status": "not_answering", "message": "Kodi is off."}
        if second == "it fails"
        else _answer(1 if second == "the same" else 0)
    )
    page, _specs, _service = _checked(qtbot, lambda _arguments: answers.pop(0))
    _tick_all(page)
    _box(page).click()
    assert page.apply_button.isEnabled()

    page.audit()
    idle(qtbot, page, lambda: not answers)
    if second == "nothing gone":
        qtbot.waitUntil(lambda: not _seen(page))
        return
    qtbot.waitUntil(lambda: not _box(page).isChecked())
    assert _seen(page)
    _tick_all(page)
    assert not page.apply_button.isEnabled() and _why(page) == words.KODI_DELETED_FIRST()


def test_the_box_goes_with_the_task(qtbot: Any) -> None:
    page, _specs, _service = _checked(qtbot, _answer(1))
    page.set_filter_values({"task": KODI_PICTURES})
    qtbot.waitUntil(lambda: not page.findChildren(QCheckBox, "kodiFoldersDeleted"))
    page.set_filter_values({"task": KODI_CLEAN})
    assert not _seen(page) and page.rows == ()


# -- how the job ended ---------------------------------------------------------------------------


def _ways(page: ToolRunPage) -> dict[str, QPushButton]:
    return {button.text(): button for button in page._view.shell.outcome.buttons}  # type: ignore[union-attr]


def _sent(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, *states: dict[str, Any]
) -> tuple[ToolRunPage, _Service, list[str]]:
    """A Clean was started; each look at its job finds the next state (the last one stays)."""

    monkeypatch.setattr("beatneat.ui.server_job_watch._POLL_MS", 10)
    asked: list[str] = []
    waiting = list(states)

    def look(_self: Any, run_id: str, *, items_limit: int) -> dict[str, Any]:
        assert items_limit == 0
        asked.append(run_id)
        return waiting.pop(0) if len(waiting) > 1 else waiting[0]

    monkeypatch.setattr(_Service, "get_operation_run", look, raising=False)
    page, _specs, service = _checked(qtbot, _answer(0))
    apply(qtbot, page, _tick_all(page))
    return page, service, asked


def test_the_page_says_that_the_clean_is_done(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    done = {"status": "completed", "result": {"status": "completed", "removed": 2}}
    page, _service, asked = _sent(
        qtbot, monkeypatch, {"status": "queued"}, {"status": "running"}, done
    )
    qtbot.waitUntil(lambda: _message(page) == "Kodi removed 2 songs.")
    assert set(asked) == {RUN}
    looks = len(asked)
    qtbot.wait(60)
    assert len(asked) == looks, "it stops asking when the job has ended"


def test_a_refused_clean_says_why_and_offers_a_new_check(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    why = "Nothing was sent to Kodi. M:\\Music isn't reachable on this computer. Check again."
    page, service, _asked = _sent(
        qtbot,
        monkeypatch,
        {"status": "completed", "result": {"status": "refused", "message": why}},
    )
    qtbot.waitUntil(lambda: _message(page) == why)
    # The page checks once by itself when the job ends. The reason stays until the person's check.
    idle(qtbot, page)
    before = len(service.called(CHECK))
    assert before == 2 and _message(page) == why
    _ways(page)["Check again"].click()
    idle(qtbot, page, lambda: len(service.called(CHECK)) == before + 1)
    qtbot.wait(60)
    assert _message(page) != why


def test_a_paused_clean_is_said_once_and_then_how_it_ended(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    states: dict[str, Any] = {"status": "paused"}
    page, _service, _asked = _sent(qtbot, monkeypatch, states)
    qtbot.waitUntil(lambda: _message(page) == words.SERVERS_JOB_PAUSED())
    opened: list[str] = []
    page.open_requested.connect(opened.append)
    _ways(page)["Open Activity"].click()
    assert opened == ["kodi_playlist_activity"]
    states.update(status="failed", result=None)
    qtbot.waitUntil(lambda: _message(page) == words.SERVERS_JOB_UNFINISHED())


def test_a_new_check_ends_the_story_of_the_old_job(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    states: dict[str, Any] = {"status": "running"}
    page, _service, asked = _sent(qtbot, monkeypatch, states)
    qtbot.waitUntil(lambda: bool(asked))
    page.audit()
    idle(qtbot, page, lambda: page.apply_button.isEnabled() or bool(page.rows))
    states.update(status="completed", result={"status": "refused", "message": "Old news."})
    qtbot.wait(80)
    assert _message(page) != "Old news."
    (watch,) = page.findChildren(JobWatch)
    assert not watch._timer.isActive()

"""0.9.9: Media servers says that all is well only when everything of its scope was compared.

One table: each way an item can go unchecked, times each task and scope. None may show the heading
of a clear result, a green Check or Review step, or save a check that the Tools list calls "OK".
Every name and answer is made up.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.ui.test_v099h_media_servers import (
    _SCOPE,
    CONFIRMATION,
    FOLDER,
    RECEIPTS,
    _choose,
    _cover,
    _message,
    _open,
    _refresh_preview,
    _Service,
)
from tests.ui.tool_pages import audit, idle, open_page

from beatneat.application.media_server_health import MediaServerHealth
from beatneat.application.server_checks import _WAITING
from beatneat.automation.media_server_operations import MAX_REFRESH_RECEIPTS
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.media_servers_page import (
    _ANSWERS,
    _CLEAR,
    _TROUBLE,
    JRIVER_PLACES,
    KODI_CLEAN,
    KODI_COVERS,
    KODI_PICTURES,
    KODI_PLAYLISTS,
    OVERVIEW,
    REFRESH,
    MediaServersHome,
)
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

NOW = datetime.now(UTC)
OK = MediaServerHealth("Den", "ok", NOW)
# What each task says when everything of its scope was compared and nothing is to do.
CLEAR: dict[str, Message] = {
    OVERVIEW: words.SERVERS_NOTHING,
    REFRESH: words.SERVERS_NO_WRITES,
    KODI_COVERS: words.KODI_COVERS_NONE,
    KODI_PLAYLISTS: words.KODI_ENTRIES_NONE,
    KODI_PICTURES: words.KODI_PICTURES_NONE,
    KODI_CLEAN: words.KODI_GONE_NONE,
    JRIVER_PLACES: words.JRIVER_NONE,
}
ALL_CLEAR = (*CLEAR.values(), words.SERVERS_WRITES_ELSEWHERE)
PREVIEWS = {
    REFRESH: "media_servers.refresh.preview",
    KODI_PLAYLISTS: "media_servers.kodi.playlists.repair.preview",
    KODI_PICTURES: "media_servers.kodi.covers.preview",
    KODI_CLEAN: "media_servers.kodi.clean.preview",
    JRIVER_PLACES: "media_servers.jriver.playlists.repair.preview",
}


@dataclass(frozen=True)
class _Case:
    """One check: its task, its scope, what the service answers, and what stays open."""

    task: str
    answer: Any
    unread: int = 0
    unsolved: int = 0
    says: str = ""
    scope: dict[str, str] = field(default_factory=dict)
    more: dict[str, Any] = field(default_factory=dict)


def _activity(count: int, *, truncated: bool = False) -> Callable[[Any], dict[str, Any]]:
    entry = {"at": NOW.isoformat(), "title": "Edited tags", "writes_files": True}
    ids = [f"{number:032x}" for number in range(count)]
    entries = [{**entry, "operation_ids": [receipt]} for receipt in ids]
    return lambda _arguments: {"entries": entries, "truncated": truncated}


def _written(**changed: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """A refresh preview in which no write can be sent."""

    def answer(arguments: dict[str, Any]) -> dict[str, Any]:
        result = _refresh_preview(arguments)
        for item in result["items"]:
            item.update(mapped_change_count=0, mapped_servers=[])
        result.update({"mapped_change_count": 0, **changed})
        return result

    return answer


def _covers(*items: dict[str, Any], not_mapped: int = 0) -> dict[str, Any]:
    return {"items": list(items), "not_mapped": not_mapped}


def _pictures(reason: str, **more: Any) -> dict[str, Any]:
    device = "" if reason in {"folder_unread", "too_many_files"} else "Attic"
    left = {"device": device, "reason": reason, "message": f"Said {reason}.", **more}
    return {"status": "nothing_cached", "lines": [], "not_checked": [left]}


def _lists(**more: Any) -> dict[str, Any]:
    return {"device": "Den", "playlists": [], "playlist_problems": [], **more}


def _places(**more: Any) -> dict[str, Any]:
    return {"status": "nothing_to_change", "items": [], "not_changed": [], "counts": {}, **more}


def _stuck(action: str) -> dict[str, Any]:
    place = {"playlist_id": 5, "playlist_name": "Road trip", "position": 8}
    return {**place, "removed_path": "M:/Music/Old/08 Song.mp3", "action": action}


HELD = _cover("Cinder", "held", "Two songs of this folder have different covers.")
OFF = {**_cover("Ember", "held", "The album folder could not be verified."), "unread": True}
SAME = _cover("Night Ferry", "unchanged")
ONE = {"scope": "one", "scope_value": RECEIPTS[0]}
IN_FOLDER = {"scope": "folder", "scope_value": FOLDER}
PARTY = "K:/playlists/music/Party.m3u"
JOURNAL = {
    "repairs": [
        {
            "operation_id": "a" * 32,
            "started_at": NOW.isoformat(),
            "playlists": [{"name": "Road trip", "changes": 3, "state": "cut_off", "undo": True}],
            "continue": {"confirmation_id": CONFIRMATION[:32]},
        }
    ]
}


def _table() -> dict[str, _Case]:
    cases = {
        "overview, never answered": _Case(
            OVERVIEW, (OK, MediaServerHealth("Attic", "unknown")), 1, says="Attic"
        ),
        "covers, a folder that is off": _Case(
            KODI_COVERS, _covers(SAME, OFF), 1, says="1 album folder could not be checked"
        ),
        "covers, every folder is off": _Case(
            KODI_COVERS, _covers(OFF, OFF), 2, says="2 album folders could not be checked"
        ),
        "covers, a cover that can't be saved": _Case(KODI_COVERS, _covers(SAME, HELD), 0, 1),
        "covers, no shared folder": _Case(
            KODI_COVERS, _covers(SAME, not_mapped=3), 3, says="3 more albums"
        ),
        "covers, only outside": _Case(KODI_COVERS, _covers(not_mapped=3), 3, says="3 more albums"),
        "playlists, one unread": _Case(
            KODI_PLAYLISTS, _lists(unread_playlists=[PARTY]), 1, says="Party.m3u"
        ),
        "playlists, one unread with its reason": _Case(
            KODI_PLAYLISTS,
            _lists(
                unread_playlists=[PARTY],
                playlist_problems=[{"path": PARTY, "reason": "It could not be read."}],
            ),
            1,
            says="Party.m3u",
        ),
        "playlists, an entry without an answer": _Case(
            KODI_PLAYLISTS,
            _lists(playlist_problems=[{"path": PARTY, "reason": "Two songs have this name."}]),
            0,
            1,
        ),
        "playlists, more than the list holds": _Case(
            KODI_PLAYLISTS,
            _lists(
                playlist_problems=[
                    {"path": PARTY, "reason": "Two songs have this name."},
                    {"path": "", "reason": "And 7 more."},
                ],
                unlisted_problems=7,
            ),
            0,
            8,
            says="7 more entries",
        ),
        "clean, refused": _Case(
            KODI_CLEAN,
            {"status": "refused", "reasons": ["The drive is off."], "listed": 1_200},
            1_200,
            says="The drive is off.",
        ),
        "clean, refused before the list": _Case(
            KODI_CLEAN, {"status": "refused", "message": "Kodi scans."}, 1, says="Kodi scans."
        ),
    }
    for state in sorted(_ANSWERS.keys() - _CLEAR):
        silent = state not in _TROUBLE
        cases[f"overview, {state}"] = _Case(
            OVERVIEW,
            (OK, MediaServerHealth("Attic", state, NOW)),
            int(silent),
            int(not silent),
            says="Attic",
        )
    for name, scope in (("one", ONE), ("folder", IN_FOLDER), ("recent", {"scope": "recent"})):
        n = 1 if name == "one" else 2
        cases[f"refresh {name}, no shared folder"] = _Case(REFRESH, _written(), n, scope=scope)
        cases[f"refresh {name}, unreadable"] = _Case(
            REFRESH,
            _written(items=[], left_out=n, in_other_folders=0),
            n,
            says=words.TOOL_REFRESH_MISSING(n=n),
            scope=scope,
        )
    for name, scope in (("folder", IN_FOLDER), ("recent", {"scope": "recent"})):
        limit = words.SERVERS_WRITES_LIMIT(n=MAX_REFRESH_RECEIPTS)
        nothing = {"items": [], "left_out": MAX_REFRESH_RECEIPTS}
        cases[f"refresh {name}, more writes than it reads"] = _Case(
            REFRESH,
            _written(**nothing, in_other_folders=MAX_REFRESH_RECEIPTS),
            4,
            says=limit,
            scope=scope,
            more={"history.activity": _activity(MAX_REFRESH_RECEIPTS + 4)},
        )
        cases[f"refresh {name}, Activity has more"] = _Case(
            REFRESH,
            _written(**nothing, in_other_folders=MAX_REFRESH_RECEIPTS),
            1,
            says=limit,
            scope=scope,
            more={"history.activity": _activity(MAX_REFRESH_RECEIPTS, truncated=True)},
        )
    for name, scope in (
        ("one", _SCOPE[KODI_PICTURES]),
        ("every", {"device": "", "folder": FOLDER}),
    ):
        for reason in (
            "not_answering",
            "credential_rejected",
            "version_not_tested",
            "not_configured",
            "not_mapped",
            "folder_unread",
        ):
            cases[f"pictures {name}, {reason}"] = _Case(
                KODI_PICTURES,
                _pictures(reason),
                1,
                says=words.KODI_PICTURES_FOLDER() if reason == "folder_unread" else "Attic",
                scope=scope,
            )
        cases[f"pictures {name}, too_many_files"] = _Case(
            KODI_PICTURES,
            _pictures("too_many_files", count=2_300, limit=2_000),
            300,
            says=words.KODI_PICTURES_LIMIT(n=2_000),
            scope=scope,
        )
    for name in ("since_last_repair", "all"):
        for left, unread, unsolved, says in (
            (_places(unreadable_playlists=["Evening"]), 1, 0, "Evening"),
            (_places(counts={"removals_not_mapped": 3}), 3, 0, words.JRIVER_OUTSIDE(n=3)),
            (_places(not_changed=[_stuck("target_not_in_jriver")]), 0, 1, ""),
            (_places(not_changed=[_stuck("no_retained_copy")]), 0, 1, ""),
            (
                _places(
                    not_changed=[_stuck("too_many_changes")],
                    counts={"too_many_changes": 1},
                    too_many_changes=["Road trip"],
                ),
                0,
                1,
                "Road trip",
            ),
        ):
            key = next(iter({*left["counts"], *(i["action"] for i in left["not_changed"])}), "")
            cases[f"jriver {name}, {key or 'unreadable'}"] = _Case(
                JRIVER_PLACES, left, unread, unsolved, says, {"removals": name}
            )
        cases[f"jriver {name}, a repair that stopped"] = _Case(
            JRIVER_PLACES,
            _places(unfinished_playlists=["Road trip"]),
            1,
            says="Road trip",
            scope={"removals": name},
            more={"media_servers.jriver.playlists.journal": JOURNAL},
        )
    return cases


CASES = _table()


class _Asked(_Service):
    """0.9.10: the Overview asks each server now. ``servers``: how each answers, in their order;
    one without a time never does."""

    def __init__(self, servers: tuple[MediaServerHealth, ...], tags: str = "clear") -> None:
        super().__init__()
        self._servers, self.tags = iter(servers), tags

    def _now(self) -> str:
        server = next(self._servers)
        if server.checked_at is None:
            raise OSError("It does not answer.")
        return server.state

    def test_stored_credential(self, _name: str) -> Any:
        return SimpleNamespace(status=self._now())

    def test_kodi(self, *, device: str | None) -> dict[str, str]:
        return {"status": self._now()}

    def test_jriver(self) -> dict[str, str]:
        return {"status": self._now()}

    def check_lidarr_tag_settings(self) -> dict[str, str]:
        return {"status": self.tags}


def _check(
    qtbot: Any, case: _Case, known: tuple[MediaServerHealth, ...] = ()
) -> tuple[ToolRunPage, ToolAuditRecord]:
    """``known``: what BeatNeat had saved about the Overview's servers before (else the same)."""

    saved: list[tuple[int, str]] = []
    if case.task == OVERVIEW:
        tool = MediaServersHome(lambda _service: known or case.answer)
        page, _specs = open_page(qtbot, _Asked(case.answer), tool)
    else:
        key = PREVIEWS.get(case.task, "covers.check")
        page, _specs = _open(qtbot, _Service(**{key: case.answer, **case.more}), case.task)
        _choose(page, **(_SCOPE[case.task] | case.scope))
    page.audited.connect(lambda _key, found, summary: saved.append((found, summary)))
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    ((found, summary),) = saved
    left = page.left_open
    return page, ToolAuditRecord(NOW, found, summary, "", left.unread, left.unsolved)


@pytest.fixture(autouse=True)
def covers_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The album covers' check answers with a whole result, not only its rows."""

    def check(self: _Service, device: str, **_controls: Any) -> dict[str, Any]:
        answer = self.answers["covers.check"]
        return {"total": len(answer["items"]), **answer}

    monkeypatch.setattr(_Service, "check_kodi_album_covers", check)


@pytest.mark.parametrize("name", CASES)
def test_nothing_unchecked_ends_as_all_clear(qtbot: Any, name: str) -> None:
    case = CASES[name]
    page, saved = _check(qtbot, case)
    heading = page.headline_label.text()
    assert not any(heading.startswith(clear()) for clear in ALL_CLEAR), heading
    assert (page.left_open.unread, page.left_open.unsolved) == (case.unread, case.unsolved)
    assert case.says in page.note_label.text()
    # No green Check or Review, and no "OK" in Tools.
    assert page._view is not None
    assert page._view.shell.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert not saved.clear


@pytest.mark.parametrize(
    "state",
    [
        "failed",
        "history_not_carried",
        "partial",
        "refused",
        "scan_problem",
        "startup_scan",
        "tag_settings",
    ],
)
def test_a_connection_that_works_does_not_clear_another_problem(qtbot: Any, state: str) -> None:
    """The Overview tests connections. That says nothing of a failed scan or a wrong setting."""

    before = datetime(2026, 2, 1, 11, tzinfo=UTC)
    known = (OK, MediaServerHealth("Attic", state, before))
    page, saved = _check(qtbot, _Case(OVERVIEW, (OK, replace(OK, label="Attic"))), known)
    assert page.headline_label.text().startswith(words.SERVERS_ANSWERED_NOTHING())
    assert (page.left_open.unread, page.left_open.unsolved) == (0, 1)
    assert "Attic" in page.note_label.text() and not saved.clear
    answers = {row.cells[0]: row.cells[1] for row in page.rows}
    assert answers["Den"].startswith(words.SERVERS_ANSWERED())
    assert answers["Attic"].startswith(_ANSWERS[state]())


def test_a_problem_with_the_connection_is_over_once_the_server_answers(qtbot: Any) -> None:
    known = (OK, MediaServerHealth("Attic", "not_answering", NOW))
    page, saved = _check(qtbot, _Case(OVERVIEW, (OK, replace(OK, label="Attic"))), known)
    assert page.headline_label.text() == words.SERVERS_NOTHING() and saved.clear


@pytest.mark.parametrize(
    ("key", "tags", "said"),
    [
        ("ok", "clear", words.TOOL_RECEIPT_CLEAR),
        ("ok", "unmapped", words.TOOL_RECEIPT_NONE),
        ("ok", "warning", words.TOOL_RECEIPT_WARNING),
        ("ok", "unavailable", words.TOOL_RECEIPT_UNAVAILABLE),
        # Without a shared folder the check of its tag settings asks nobody.
        ("unreachable", "unmapped", words.TOOL_RECEIPT_UNAVAILABLE),
    ],
)
@pytest.mark.parametrize("before", ["clear", "warning"])
def test_lidarr_answers_for_its_tag_settings(
    qtbot: Any, before: str, key: str, tags: str, said: Message
) -> None:
    """Its line tells whether it writes tags. A key that works doesn't show that."""

    known = MediaServerHealth("Lidarr", before, NOW)
    service = _Asked((replace(known, state=key),), tags)
    page, _specs = open_page(qtbot, service, MediaServersHome(lambda _service: (known,)))
    audit(qtbot, page, 1)
    assert page.rows[0].cells[1].startswith(said())
    clear = key == "ok" and tags in {"clear", "unmapped"}
    assert (page.headline_label.text() == words.SERVERS_NOTHING()) is clear


WELL: dict[str, Any] = {
    OVERVIEW: tuple(MediaServerHealth(f"Room {n}", s, NOW) for n, s in enumerate(sorted(_CLEAR))),
    KODI_COVERS: _covers(SAME),
    KODI_PLAYLISTS: _lists(),
    KODI_PICTURES: {"status": "nothing_cached", "lines": []},
    KODI_CLEAN: {"status": "nothing_to_clean"},
    JRIVER_PLACES: _places(),
}


@pytest.mark.parametrize("task", [*WELL, REFRESH])
def test_a_check_that_compared_everything_may_say_so(qtbot: Any, task: str) -> None:
    case = _Case(task, WELL.get(task))
    if task == REFRESH:
        case = _Case(task, _written(), more={"history.activity": _activity(0)})
    page, saved = _check(qtbot, case)
    assert page.headline_label.text() == CLEAR[task]()
    assert page._view is not None and not page._view.shell.steps.partial
    assert saved.clear


def _waits(state: str, count: int, device: str = "") -> dict[str, Any]:
    item = {"state": state, "change_count": count, **({"device": device} if device else {})}
    return {"change_count": count, "items": [item]}


JRIVER = MediaServerHealth("JRiver", "clear", NOW)
DEN = MediaServerHealth("Kodi", "clear", NOW, device="Den")
ATTIC = MediaServerHealth("Kodi", "clear", NOW, device="Attic")
SHORT = {"change_count": 0, "items": [], "unfinished_playlists": ["Road trip", "Late drive"]}
# What stopped halfway: the servers, what waits, the row that shows it, and what is named.
UNFINISHED: dict[str, tuple[tuple[MediaServerHealth, ...], dict[str, Any], str, str]] = {
    "a repair stopped": ((JRIVER,), {"jriver": SHORT}, "JRiver", "Road trip, Late drive"),
    "a repair stopped, and changes wait": (
        (JRIVER,),
        {"jriver": {**SHORT, "change_count": 2, "items": [{"state": "waiting"}]}},
        "JRiver",
        "Road trip, Late drive",
    ),
    "a repair stopped, JRiver is off now": (
        (DEN,),
        {"jriver": SHORT, "kodi": {"change_count": 0}},
        "",
        "Road trip, Late drive",
    ),
    "a repair stopped, JRiver never answered": (
        (MediaServerHealth("JRiver", "unknown"),),
        {"jriver": SHORT},
        "JRiver",
        "Road trip, Late drive",
    ),
    "a send stopped": ((JRIVER,), {"jriver": _waits("stopped", 0)}, "JRiver", ""),
    "a send to one Kodi stopped": (
        (DEN, ATTIC),
        {"kodi": _waits("stopped", 0, "Attic")},
        "Kodi \u00b7 Attic",
        "",
    ),
}


@pytest.mark.parametrize("name", UNFINISHED)
def test_the_overview_never_says_that_nothing_waits_while_a_change_is_half_done(
    qtbot: Any, name: str
) -> None:
    """In every place: the heading, the note, the row, the saved line and the Tools row."""

    servers, waiting, row, named = UNFINISHED[name]
    page, _specs = open_page(qtbot, _Service(waiting=waiting), MediaServersHome(lambda _s: servers))
    saved: list[tuple[int, str]] = []
    page.audited.connect(lambda _key, found, summary: saved.append((found, summary)))
    page.audit_button.click()
    idle(qtbot, page, lambda: bool(saved))
    count = sum(int(item.get("change_count") or 0) for item in waiting.values())
    heading = page.headline_label.text()
    assert heading.startswith(words.SERVERS_FOUND(n=count) if count else words.SERVERS_UNFINISHED())
    assert named in page.note_label.text()
    states = {item.cells[0]: item.cells[2] for item in page.rows}
    if row:
        assert states.pop(row) == words.SERVERS_UNFINISHED()
    assert set(states.values()) <= {words.SERVERS_NO_WAITING()}
    assert page._view is not None
    assert page._view.shell.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    ((found, summary),) = saved
    assert found == count and summary.startswith(heading.partition(" \u00b7 ")[0])
    left = page.left_open
    assert left.unread + left.unsolved >= 1
    assert _WAITING.match(summary)  # still the Overview's own line, not an older refresh's


def test_two_kodis_of_one_name_have_a_row_each(qtbot: Any) -> None:
    twins = (DEN, MediaServerHealth("Kodi", "unknown", device="Den"))
    page, _saved = _check(qtbot, _Case(OVERVIEW, twins))
    assert len({row.key for row in page.rows}) == 2 and page.left_open.unread == 1


def test_a_write_in_another_folder_is_not_one_of_this_folder(qtbot: Any, tmp_path: Path) -> None:
    answer = _written(items=[], left_out=2, in_other_folders=2)
    there = {"scope": "folder", "scope_value": str(tmp_path)}
    page, saved = _check(qtbot, _Case(REFRESH, answer, scope=there))
    assert page.headline_label.text() == words.SERVERS_WRITES_ELSEWHERE()
    assert saved.clear


@pytest.mark.parametrize(
    ("task", "status"),
    [
        (KODI_PICTURES, "not_answering"),
        (KODI_PICTURES, "not_checked"),
        (KODI_CLEAN, "not_answering"),
    ],
)
def test_a_check_that_reached_nothing_gives_the_reason_and_no_result(
    qtbot: Any, task: str, status: str
) -> None:
    left = {"device": "Den", "reason": status, "message": "Kodi did not answer."}
    answer = {"status": status, "message": "Kodi did not answer.", "not_checked": [left]}
    page, _specs = _open(qtbot, _Service(**{PREVIEWS[task]: answer}), task)
    saved: list[Any] = []
    page.audited.connect(lambda *said: saved.append(said))
    _choose(page, **_SCOPE[task])
    page.audit_button.click()
    idle(qtbot, page, lambda: "did not answer" in _message(page))
    assert not saved and page._audit_summary is None
    assert not any(clear() in page.headline_label.text() for clear in ALL_CLEAR)


@pytest.mark.parametrize("task", [KODI_COVERS, KODI_PICTURES, KODI_CLEAN, JRIVER_PLACES])
def test_a_check_that_was_stopped_is_never_a_result(qtbot: Any, task: str) -> None:
    stopped = {**_covers(SAME), "total": 9} if task == KODI_COVERS else {}
    key = PREVIEWS.get(task, "covers.check")
    service = _Service(**{key: {**stopped, "cancelled": True, "desktop_cancelled": True}})
    page, _specs = _open(qtbot, service, task)
    saved: list[Any] = []
    page.audited.connect(lambda *said: saved.append(said))
    _choose(page, **_SCOPE[task])
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audited_at is not None)
    heading = page.headline_label.text()
    assert not any(clear() in heading for clear in ALL_CLEAR), heading
    assert not saved and not page.check_complete
    assert page._view is not None
    assert {PAGE_CHECK, PAGE_REVIEW} <= page._view.shell.steps.partial

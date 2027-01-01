"""JRiver's address changes while a playlist is short (0.9.9): a new IP address, or a name instead.

BeatNeat's journal of a change belongs to the address it was sent to. A playlist that a change left
short is found all the same, by JRiver's own library, else by the playlist's id, name and files.
One table: how the playlist became short x what JRiver says about its library now x every place
that shows it or could change it. Every name is made up.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

import pytest
from tests.unit.automation.test_jriver_playlist_repair import Repair
from tests.unit.automation.test_v099h_jriver_cut_off import (  # noqa: F401
    _cancel,
    _cut,
    _keys,
    _run,
    _two,
    _well,
    fake,
    repair,
    verified,
)

from beatneat.application.jriver_follow_up import FollowUpRefused
from beatneat.automation import jriver_playlist_operations
from beatneat.ui.jriver_playlists_tool import _recent_repair

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]


@dataclass(frozen=True)
class _Now:
    """What JRiver says after its address changed. ``named``: whether it gives its library then
    and now. ``files``: whether its entries are still the files of the journal. ``held``: a new
    repair leaves the playlist alone. ``fills``: Continue and Undo fill it."""

    then: str
    now: str
    files: bool
    held: bool
    fills: bool
    path: bool = True  # whether JRiver says where its library is


NOW = {
    "the same library": _Now("Main Library", "Main Library", True, True, True),
    "never says its library": _Now("", "", True, True, True),
    "no longer says its library": _Now("Main Library", "", True, True, True),
    "the library was renamed": _Now("Main Library", "Music", True, True, True),
    "another library": _Now("Main Library", "Other", False, False, False),
    "another one, and it doesn't say": _Now("Main Library", "", False, True, False),
    # Two computers with the same Windows account name: JRiver's own name and path are the same.
    "another computer's": _Now("Main Library", "Main Library", False, True, False),
    "another computer's, no path": _Now("Main Library", "Main Library", False, True, False, False),
    "the same one, no path": _Now("Main Library", "Main Library", True, True, True, False),
}


def _elsewhere(repair: Repair, back: bool = False) -> None:  # noqa: F811
    old, new = ("127.0.0.1", "localhost") if not back else ("localhost", "127.0.0.1")
    connection = repair.world.settings["media_server_jriver"]
    connection["url"] = connection["url"].replace(old, new)


def _refused(call: Any) -> str:
    """Why nothing was done: a refusal, or a result that waits."""

    try:
        result = call()
    except FollowUpRefused as refusal:
        return str(refusal)
    assert result["status"] in {"waiting", "library_changed"}, result
    return str(result["message"])


class _Service:
    def __init__(self, repair: Repair) -> None:  # noqa: F811
        self._repair = repair

    def invoke(self, _operation: str, _arguments: Any, **_more: Any) -> Any:
        return self._repair.engine.journal(limit=50)

    def list_operation_runs(self, **_more: Any) -> Any:
        return {"runs": []}


@pytest.mark.parametrize("said", NOW)
@pytest.mark.parametrize("how", ["repair cut", "repair cancelled", "undo cut"])
@pytest.mark.parametrize("way", ["continue", "undo"])
def test_a_short_playlist_is_found_under_every_address(
    repair: Repair,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    said: str,
    how: str,
    way: str,
) -> None:
    case, jriver = NOW[said], repair.world.fake
    jriver.library_name = case.then
    if not case.path:
        jriver.library_description = "Fixture"
    before, after, second = _two(repair)
    if how == "undo cut":
        confirmation, sent = _run(repair)
        _cut(monkeypatch, second, 1)
        assert repair.engine.undo(sent["operation_id"])["status"] == "stopped"
    else:
        _cut(monkeypatch, second, 1)
        confirmation, sent = _run(repair)
        if how == "repair cancelled":
            _cancel(repair.world, confirmation, sent)
    _well(monkeypatch)
    operation = repair.engine.journal()["repairs"][0]["operation_id"]
    short = _keys(repair)

    _elsewhere(repair)
    jriver.library_name = case.now
    names = {key: entry.filename for key, entry in jriver.entries.items()}
    if not case.files:
        for key, entry in jriver.entries.items():
            entry.filename = f"Q:\\Elsewhere\\{key}.mp3"

    # Every place that shows it, without a network request: what waits, the journal, the page.
    assert repair.world.engine.waiting()["unfinished_playlists"] == ["Second"]
    (record,) = repair.engine.journal()["repairs"]
    assert record["operation_id"] == operation and record["former_address"] is True
    offered = _recent_repair(_Service(repair))
    assert offered is not None and offered.short == ("Second",) and offered.former

    # A new repair leaves it alone.
    if case.files:
        preview = repair.engine.preview(all_removals=True)
        assert preview["unfinished_playlists"] == (["Second"] if case.held else [])
        assert "Second" not in [item["name"] for item in preview["playlists"]]
    else:
        listed = repair.world.engine.unfinished_playlists(
            repair.world.engine.client(repair.world.engine.view()),
            jriver_playlists(repair),
            case.now or None,
        )
        assert list(listed.values()) == (["Second"] if case.held else [])

    def go_on() -> Any:
        if way == "undo":
            return repair.engine.undo(operation)
        return repair.engine.execute(confirmation_id=confirmation, continuing=True)

    if way == "continue" and how != "repair cut":
        return  # only a stopped repair can go on
    if not case.fills:
        why = _refused(go_on)
        assert "Second" in why and "former address" in why
        assert _keys(repair) == short  # nothing was sent
        # The way out: the former address and its library.
        _elsewhere(repair, back=True)
        jriver.library_name = case.then
        for key, name in names.items():
            jriver.entries[key].filename = name
    go_on()
    assert _keys(repair) == (after if way == "continue" else before)
    assert repair.world.engine.waiting()["unfinished_playlists"] == []
    if way == "continue":  # what went on here is undone here
        assert repair.engine.undo(operation)["status"] == "undone"
        assert _keys(repair) == before
    assert repair.engine.undo(operation)["status"] == "already_undone"


@pytest.mark.parametrize("said", [name for name, case in NOW.items() if case.fills])
@pytest.mark.parametrize("way", ["continue", "undo"])
def test_a_long_repair_goes_on_and_back_as_a_whole(
    repair: Repair,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    said: str,
    way: str,
) -> None:
    """Its first follow-up was finished under the former address, only the second is short."""

    monkeypatch.setattr(jriver_playlist_operations, "PLAYLISTS_PER_FOLLOW_UP", 1)
    case, jriver = NOW[said], repair.world.fake
    jriver.library_name = case.then
    if not case.path:
        jriver.library_description = "Fixture"
    before, after, second = _two(repair)
    _cut(monkeypatch, second, 1)
    confirmation, sent = _run(repair)
    _well(monkeypatch)
    operation = repair.engine.journal()["repairs"][0]["operation_id"]
    assert sent["status"] == "paused" and len(_record(repair)["follow_ups"]) == 2
    _elsewhere(repair)
    jriver.library_name = case.now
    if way == "continue":
        done = repair.engine.execute(confirmation_id=confirmation, continuing=True)
        assert done["status"] == "completed" and _keys(repair) == after
        assert _record(repair)["continue"] is None
    # The person renames the first one: the second still proves the library for both.
    next(iter(jriver.playlists.values())).name = "Renamed"
    undone = repair.engine.undo(operation)
    assert (undone["status"], undone["undone_count"]) == ("undone", 2)
    assert _keys(repair) == before


THEIRS = {
    "no such playlist": ("", ()),
    "its own songs": ("Second", (0, 1, 2)),
    "the same playlist, empty": ("Second", ()),
    "the same id, another name": ("Party", (0, 1)),
}


@pytest.mark.parametrize("theirs", THEIRS)
@pytest.mark.parametrize("path", [True, False], ids=["path", "no path"])
@pytest.mark.parametrize("how", ["repair cut", "undo cut"])
@pytest.mark.parametrize("way", ["continue", "undo"])
def test_the_other_computers_library_of_the_same_name_is_left_alone(
    repair: Repair,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    theirs: str,
    path: bool,
    how: str,
    way: str,
) -> None:
    """Two computers with the same Windows account name: a refusal, and back at the first one the
    short playlist is still named and can be filled. A refused Undo never counts as undone."""

    jriver = repair.world.fake
    if not path:
        jriver.library_description = "Fixture"
    before, _after, second = _two(repair)
    if how == "undo cut":
        confirmation, sent = _run(repair)
        _cut(monkeypatch, second, 1)
        repair.engine.undo(sent["operation_id"])
    else:
        _cut(monkeypatch, second, 1)
        confirmation, _sent = _run(repair)
    _well(monkeypatch)
    operation = _record(repair)["operation_id"]
    mine = copy.deepcopy((jriver.entries, jriver.playlists))

    # The other computer: the same keys are other files.
    _elsewhere(repair)
    for key, entry in jriver.entries.items():
        entry.filename = f"Q:\\Elsewhere\\{key}.mp3"
    own = [jriver.add(f"Q:\\Elsewhere\\own{number}.mp3") for number in range(3)]
    name, songs = THEIRS[theirs]
    if name:
        jriver.playlists[second].name = name
        jriver.playlists[second].keys = [own[number] for number in songs]
    else:
        del jriver.playlists[second]
    was = _keys(repair)

    if way == "undo" or how == "undo cut":
        why = _refused(lambda: repair.engine.undo(operation))
    else:
        why = _refused(lambda: repair.engine.execute(confirmation_id=confirmation, continuing=True))
    assert "Second" in why and "Nothing was changed" in why and "former address" in why
    assert _keys(repair) == was
    engine = repair.world.engine
    listed = engine.unfinished_playlists(
        engine.client(engine.view()), jriver_playlists(repair), engine.client().library().identity
    )
    assert list(listed.values()) == (["Second"] if name == "Second" else [])  # never "Party"

    # Back at the first computer.
    _elsewhere(repair, back=True)
    jriver.entries, jriver.playlists = mine
    assert engine.waiting()["unfinished_playlists"] == ["Second"]
    assert repair.engine.preview(all_removals=True)["unfinished_playlists"] == ["Second"]
    assert repair.engine.undo(operation)["status"] == "undone"
    assert _keys(repair) == before


def _record(repair: Repair) -> dict[str, Any]:  # noqa: F811
    (record,) = repair.engine.journal()["repairs"]
    return dict(record)


def jriver_playlists(repair: Repair) -> Any:  # noqa: F811
    engine = repair.world.engine
    return engine.client(engine.view()).playlists()


def test_the_hourly_retry_never_goes_on_under_another_address(
    repair: Repair,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _before, _after, second = _two(repair)
    _cut(monkeypatch, second, 1)
    _run(repair)
    _well(monkeypatch)
    short = _keys(repair)
    _elsewhere(repair)
    repair.world.engine.send_waiting_automatically()
    assert _keys(repair) == short


def test_a_finished_repair_stays_with_its_address(repair: Repair) -> None:  # noqa: F811
    """Only what is short crosses over: nothing else of the old address is offered or undone."""

    _two(repair)
    confirmation, sent = _run(repair)
    _elsewhere(repair)
    assert repair.engine.journal()["repairs"] == []
    assert repair.world.engine.waiting()["unfinished_playlists"] == []
    assert _recent_repair(_Service(repair)) is None
    with pytest.raises(ValueError, match="address"):
        repair.engine.undo(sent["operation_id"])
    with pytest.raises(ValueError, match="address"):
        repair.engine.execute(confirmation_id=confirmation, continuing=True)

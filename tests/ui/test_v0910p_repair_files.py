"""0.9.10: Repair files on the redesigned tool page.

Checks that the four repairs work as one tool on real small songs: nothing that may lose audio is
ticked for the person, a file that changed after the check is left out and named, one Undo brings
back every byte, the check walks one fixed list, and the background server does the plan, the
repairs and Undo as runs, however long they take.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.tool_pages import apply, audit, cell, idle, log, open_page, row_of
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import (
    _both,
    _checksum,
    _cut_flac,
    _healthy,
    _other_checksum,
)
from tests.unit.automation.test_v08xd_audio_repairs import _service, _store_audit
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a, _stale_media_size

from beatneat.automation import repair_files as engine
from beatneat.automation.desktop_server import (
    DesktopRunUnconfirmed,
    DesktopServer,
    DesktopServerDisconnected,
    FollowedRuns,
)
from beatneat.automation.service import AutomationService
from beatneat.ui import repair_files_tool as module
from beatneat.ui.repair_files_tool import FLAGGED, KINDS, PLACE, SELECTED, RepairFilesTool
from beatneat.ui.tool_server_service import ToolServerService

pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[Callable[..., AutomationService]]:
    services: list[AutomationService] = []

    def make(**settings: Any) -> AutomationService:
        services.append(_service(tmp_path, **settings))
        return services[-1]

    yield make
    for service in services:
        service.close()


def _music(tmp_path: Path) -> Path:
    folder = tmp_path / "Music"
    folder.mkdir()
    return folder


def _tool(service: Any, *paths: Path, **more: Any) -> RepairFilesTool:
    return RepairFilesTool(
        paths, len(paths), service_factory=lambda: service, blocker=lambda _fresh: None, **more
    )


def _page(qtbot: Any, service: Any, tool: RepairFilesTool, scope: str, **more: Any) -> Any:
    page, specs = open_page(qtbot, service, tool, **more)
    page.set_filter_values({"scope": scope})
    return page, specs


def _container(path: Path) -> Path:
    _stale_media_size(_aac_m4a(path))
    return path


def _said(page: Any) -> str:
    return str(page._view.shell.outcome.message_label.text())


def _ticked(page: Any) -> list[str]:
    return [row.key for row in page.checked_rows()]


def _songs(tmp_path: Path) -> dict[str, Path]:
    music = _music(tmp_path)
    return {
        "both": _both(music / "both.mp3"),
        "padding": fx.stray_padding_flac(music / "padding.flac"),
        "container": _container(music / "container.m4a"),
        "lossy": _cut_flac(music / "lossy.flac"),
        "fine": _healthy(music / "fine.mp3"),
    }


# ---- the check ----------------------------------------------------------------------------------


def test_one_check_names_every_repair_and_ticks_nothing_that_may_lose_audio(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service = opened()
    page, specs = _page(qtbot, service, _tool(service), PLACE)
    audit(qtbot, page, 5)

    # The list starts with what can be repaired; the other chips hold the rest.
    chips = page._view.chips["show"]
    assert {value: chips.count(value) for value in ("repair", "choice", "refused", "fine")} == {
        "repair": 4,
        "choice": 2,
        "refused": 0,
        "fine": 1,
    }
    shown = {
        name: cell(page, row_of(page, str(path)), 2)
        for name, path in songs.items()
        if name != "fine"
    }
    assert shown == {
        "both": "Broken ending, Playing time",
        "padding": "FLAC",
        "container": "MP4 size",
        "lossy": "FLAC",
    }
    assert page.headline_label.text() == "4 files can be repaired"
    # What may lose audio waits for the person; Tick all leaves it alone too.
    sure = {str(songs[name]) for name in ("padding", "container")}
    assert set(_ticked(page)) == sure
    page.set_checked([])
    page._view.shell.bar.all_button.click()
    assert set(_ticked(page)) == sure
    why = page._view.shell.bar.why_label
    assert "2 wait for your choice" in why.text()
    page.table.setCurrentCell(row_of(page, str(songs["both"])), 0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert "1 waits for your choice" in why.text()
    assert chips.count("choice") == 1
    chips.buttons["choice"].click()
    assert [row.key for row in page.visible_rows()] == [str(songs["lossy"])]
    page.table.setCurrentCell(0, 0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert chips.count("choice") == 0 and _ticked(page) == [str(songs["lossy"])]
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert chips.count("choice") == 1
    chips.buttons["repair"].click()
    assert set(_ticked(page)) == sure | {str(songs["both"])}
    page.set_checked([*sure, str(songs["both"]), str(songs["lossy"])])
    assert "for your choice" not in why.text()
    assert chips.count("choice") == 0
    page.set_checked(list(sure))
    assert chips.count("choice") == 2
    assert not specs
    assert {path: path.read_bytes() for path in songs.values()} == before


def test_the_repairs_not_ticked_are_not_looked_for(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    songs = _songs(tmp_path)
    service = opened()
    tool = _tool(service, *songs.values(), kinds=("final_frames",))
    outcome = tool.audit(
        service, lambda *_: None, lambda: False, query={"scope": SELECTED, "final_frames": True}
    )
    assert [row.key for row in outcome.rows if row.selectable] == [str(songs["both"])]
    assert outcome.counts is not None and outcome.counts["final_frames"] == 1
    assert outcome.counts["duration_header"] == 0
    # The other kinds of files were not looked at, and the page doesn't call them fine.
    assert (outcome.counts["fine"], outcome.counts["unread"]) == (1, 3)
    assert [option.default for option in tool.options] == [True, False, False, False, False]
    with pytest.raises(ValueError, match="at least one repair"):
        tool.audit(service, lambda *_: None, lambda: False, query={"scope": PLACE})


def test_the_flagged_card_holds_the_files_the_integrity_check_named(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    songs = _songs(tmp_path)
    service = opened()
    flagged = [{"code": "truncated_final_frame", "severity": "fail", "message": "cut short"}]
    _store_audit(service, songs["both"], flagged)
    tool = _tool(service)
    query = {"scope": FLAGGED, **dict.fromkeys(KINDS, True)}
    assert tool.coverage(service, query) == "1 file to check"
    outcome = tool.audit(service, lambda *_: None, lambda: False, query=query)
    assert [row.key for row in outcome.rows] == [str(songs["both"])]
    # Another repair than the one the finding asks for has nothing to check here.
    assert tool.coverage(service, {"scope": FLAGGED, "flac_rebuild": True}) == "No file to check."
    assert service.run_library_checkup(checks=["repair_files"])["items"][0]["found"] == 1
    # A script that names one of the old checks still gets its answer.
    assert service.run_library_checkup(checks=["final_frames"])["items"][0]["found"] == 1


def test_continue_walks_the_list_the_check_began_with(
    tmp_path: Path, opened: Callable[..., AutomationService], monkeypatch: Any
) -> None:
    # Stop comes with the report of the second file, however fast the files are read.
    monkeypatch.setattr("beatneat.ui.repair_files_tool._REPORT_EVERY", 0)
    music = _music(tmp_path)
    paths = [_checksum(music / f"{name}.mp3") for name in "bcdefghijklmnopqrst"]
    service = opened()
    tool = _tool(service)
    query = {"scope": PLACE, "folder": str(music), **dict.fromkeys(KINDS, True)}
    seen: list[int] = []
    first = tool.audit(
        service, lambda done, *_: seen.append(done), lambda: max(seen, default=0) >= 2, query=query
    )
    assert first.cancelled and first.next_offset is not None and first.next_offset < len(paths)
    _checksum(music / "a.mp3")
    service.scan(roots=[music])
    rest = tool.audit(
        service, lambda *_: None, lambda: False, offset=first.next_offset, query=query
    )
    assert [row.key for row in (*first.rows, *rest.rows)] == [str(path) for path in paths]
    assert not rest.cancelled and rest.next_offset is None


def test_check_reads_inventory_in_batches_without_building_confirmations(
    tmp_path: Path, opened: Callable[..., AutomationService], monkeypatch: Any
) -> None:
    music = _music(tmp_path)
    paths = [_checksum(music / f"{number}.mp3") for number in range(9)]
    paths.insert(4, music / "missing.mp3")
    service = opened()
    tool = _tool(service, *paths)
    reads = []
    lookup = service._library_records

    def counted(paths, *, maximum):
        reads.append(len(paths))
        return lookup(paths, maximum=maximum)

    monkeypatch.setattr(service, "_library_records", counted)
    monkeypatch.setattr(engine.RepairFiles, "_confirm", lambda *_: pytest.fail("unexpected plan"))
    outcome = tool.audit(
        service, lambda *_: None, lambda: False, query={"scope": SELECTED, "duration_header": True}
    )
    assert reads == [len(paths)]
    assert [row.key for row in outcome.rows] == list(map(str, paths))
    assert outcome.unread == 1 and outcome.rows[4].unread
    assert not outcome.rows[4].selectable
    assert all(row.selectable for row in outcome.rows if not row.unread)


def test_a_file_that_left_the_library_stops_no_other(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = _music(tmp_path)
    song = _checksum(music / "song.mp3")
    service = opened()
    tool = _tool(service, music / "gone.mp3", song)
    outcome = tool.audit(
        service, lambda *_: None, lambda: False, query={"scope": SELECTED, "duration_header": True}
    )
    gone, there = outcome.rows
    assert not gone.selectable and "no longer in the library" in gone.left_out.casefold()
    assert there.selectable


def test_missing_selected_tracks_are_reported_instead_of_checking_some(
    opened: Callable[..., AutomationService], tmp_path: Path
) -> None:
    _healthy(_music(tmp_path) / "one.mp3")
    service = opened()
    tool = RepairFilesTool((), 20_000, service_factory=lambda: service, blocker=lambda _fresh: None)
    query = {"scope": SELECTED, "final_frames": True}
    assert "20,000" in tool.coverage(service, query)
    with pytest.raises(ValueError, match="Select the tracks again"):
        tool.audit(service, lambda *_: None, lambda: False, query=query)


# ---- Apply and Undo -----------------------------------------------------------------------------


def test_apply_asks_once_repairs_all_and_one_undo_brings_back_every_byte(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service = opened()
    page, specs = _page(qtbot, service, _tool(service), PLACE)
    audit(qtbot, page, 5)
    page.set_checked([str(songs[name]) for name in ("both", "padding", "container")])
    apply(qtbot, page)

    (spec,) = specs
    assert spec.confirm_label == "Repair 3 files"
    assert spec.can_undo and "3 files" in spec.scope and "both.mp3" in spec.scope
    assert {row.track for row in spec.rows} == {"both.mp3", "padding.flac", "container.m4a"}
    assert len([row for row in spec.rows if row.track == "both.mp3"]) == 2
    assert "Undo" in spec.reversibility
    for name in ("both", "padding", "container"):
        assert songs[name].read_bytes() != before[songs[name]], name
    for name in ("lossy", "fine"):
        assert songs[name].read_bytes() == before[songs[name]], name
    assert "Repaired 3 files." in _said(page)
    assert "padding.flac" in page._view.shell.outcome.accessibleName()

    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert specs[1].confirm_label == "Undo the repair of 3 files"
    assert "both.mp3" in specs[1].scope and specs[1].unchanged
    assert {path: path.read_bytes() for path in songs.values()} == before
    assert "Put back 3 original files." in _said(page)
    assert "container.m4a" in page._view.shell.outcome.accessibleName()
    assert not _ticked(page)
    assert page._view.shell.scope.isHidden()
    assert not page._view.shell.outcome.names_label.autoFillBackground()


def test_a_file_that_may_lose_audio_is_repaired_only_when_ticked_and_the_question_says_so(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = _music(tmp_path)
    lossy = _cut_flac(music / "lossy.flac")
    unproven = _other_checksum(music / "unproven.flac", b"\x01" * 16)
    padding = fx.stray_padding_flac(music / "padding.flac")
    before = {path: path.read_bytes() for path in (lossy, unproven, padding)}
    service = opened()
    page, specs = _page(qtbot, service, _tool(service), PLACE)
    audit(qtbot, page, 3)
    assert _ticked(page) == [str(padding)]
    apply(qtbot, page, [str(padding), str(unproven)])
    (spec,) = specs
    assert spec.rows[0].track == "unproven.flac"  # it stands first
    assert any("1 file may be missing audio" in note for note in spec.problems)
    assert unproven.read_bytes() != before[unproven]
    assert lossy.read_bytes() == before[lossy]
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert {path: path.read_bytes() for path in before} == before


def test_a_length_tag_that_says_more_music_belongs_there_is_named(tmp_path: Path) -> None:
    said = "TLEN says 60,029 ms. The file plays for 28,682 ms."
    plan = {"manual_repair": "replace_vbri", "length_evidence": "unknown", "tlen_warning": said}
    step = {
        "kind": "duration_header",
        "status": "needs_choice",
        "reason": "may_lose_audio",
        "plan": plan,
        "messages": [said],
    }
    item = {"path": str(tmp_path / "song.mp3"), "status": "needs_choice", "repairs": [step]}
    row = module._row(module.seen(item), {})
    assert row.needs_choice and row.selectable
    why = _tool(None).why(row)
    assert "The length tag says that the song lasts longer" in why.text
    assert "gaps" not in why.text
    assert said in [value for _name, value in why.technical]
    gaps = {**plan, "manual_repair": "remove_zero_gaps"}
    both = module._row(module.seen({**item, "repairs": [{**step, "plan": gaps}]}), {})
    assert "gaps" in _tool(None).why(both).text and "length tag" in _tool(None).why(both).text


def test_a_file_that_changed_after_the_check_is_left_out_and_named(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = _music(tmp_path)
    changed = _checksum(music / "changed.mp3")
    _checksum(music / "same.mp3")
    service = opened()
    page, specs = _page(qtbot, service, _tool(service), PLACE)
    audit(qtbot, page, 2)
    _both(changed)
    newer = changed.read_bytes()
    apply(qtbot, page)
    (spec,) = specs
    assert spec.confirm_label == "Repair 1 file"
    assert {row.track for row in spec.rows} == {"same.mp3"}
    assert any("1 file changed since the check" in note for note in spec.problems)
    assert changed.read_bytes() == newer
    assert "changed.mp3: changed since the check, left out" in log(page)


def test_a_choice_whose_file_changed_is_not_taken_for_the_new_file(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = _music(tmp_path)
    song = _cut_flac(music / "song.flac")
    service = opened()
    tool = _tool(service, song)
    query = {"scope": SELECTED, "flac_rebuild": True}
    (row,) = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    assert row.needs_choice
    fx.stray_padding_flac(song)
    plan = tool.preview(service, [row], query=query)
    assert plan.spec is None and plan.count == 0
    assert "changed since the check" in plan.message


def test_what_can_no_longer_be_repaired_keeps_the_reason_and_the_hint(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    music = _music(tmp_path)
    _aac_m4a(music / "whole.m4a")
    cut = music / "cut.m4a"
    cut.write_bytes((music / "whole.m4a").read_bytes()[:-400])
    service = opened()
    tool = _tool(service, cut)
    query = {"scope": SELECTED, "mp4_container": True}
    (row,) = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    assert not row.selectable and row.left_out
    why = tool.why(row)
    assert why.text.startswith("MP4 size: ")
    assert "Compare with backup copies" in why.note


def test_an_undo_that_leaves_a_file_can_be_tried_again(
    qtbot: Any,
    tmp_path: Path,
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    music = _music(tmp_path)
    first, second = _checksum(music / "first.mp3"), _checksum(music / "second.mp3")
    before = {path: path.read_bytes() for path in (first, second)}
    service = opened()
    page, specs = _page(qtbot, service, _tool(service), PLACE)
    audit(qtbot, page, 2)
    apply(qtbot, page)
    real = engine.RepairFiles._undo_one

    def busy(self: Any, repair: Any) -> dict[str, Any]:
        if repair.path == first:
            return {"state": "failed", "error": "The song is in use."}
        return real(self, repair)

    with monkeypatch.context() as patch:
        patch.setattr(engine.RepairFiles, "_undo_one", busy)
        page.undo_button.click()
        idle(qtbot, page, lambda: len(specs) == 2)
    assert "1 file could not be put back" in _said(page)
    assert "first.mp3: The song is in use." in log(page)
    assert second.read_bytes() == before[second] and first.read_bytes() != before[first]
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 3)
    assert {path: path.read_bytes() for path in before} == before


def _many_songs(tmp_path: Path) -> dict[str, Path]:
    """Every kind of repair, two songs that need two, one with a wrong length only, and one
    that waits for the person's choice."""

    songs = _songs(tmp_path)
    music = songs["both"].parent
    return songs | {
        "both again": _both(music / "both again.mp3"),
        "wrong length": _checksum(music / "wrong length.mp3"),
    }


@pytest.mark.parametrize("through_server", [False, True], ids=["here", "server"])
def test_round_after_round_undo_brings_back_every_byte_also_right_after_apply(
    qtbot: Any,
    tmp_path: Path,
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
    through_server: bool,
) -> None:
    songs = _many_songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    chosen = [str(path) for name, path in songs.items() if name != "fine"]
    service = opened()
    writer = ToolServerService(service, _SlowServer(service)) if through_server else service
    checking, go_on = threading.Event(), threading.Event()
    real = RepairFilesTool.recheck

    def held(self: Any, *args: Any, **more: Any) -> Any:
        checking.set()
        assert go_on.wait(30)
        return real(self, *args, **more)

    monkeypatch.setattr(RepairFilesTool, "recheck", held)
    tool = RepairFilesTool((), 0, service_factory=lambda: writer, blocker=lambda _fresh: None)
    page, specs = _page(qtbot, service, tool, PLACE)
    audit(qtbot, page, len(songs))
    for turn in range(4):
        if turn % 2:  # every other round checks anew instead of going on with the same list
            audit(qtbot, page, len(songs))
        checking.clear()
        go_on.clear()
        specs.clear()
        page.set_checked(chosen)
        page.apply_button.click()
        qtbot.waitUntil(checking.is_set, timeout=60_000)
        repaired = {path: path.read_bytes() for path in before}
        same = [path.name for path in before if repaired[path] == before[path]]
        assert same == ["fine.mp3"], f"round {turn}"

        # The changed files are being read again: Undo waits for that, and changes none of them.
        page.undo_button.click()
        page.undo()
        assert len(specs) == 1
        assert {path: path.read_bytes() for path in before} == repaired
        go_on.set()
        idle(qtbot, page, page.undo_button.isEnabled)

        page.undo_button.click()
        idle(qtbot, page, lambda: len(specs) == 2)
        assert "Put back 6 original files." in _said(page), log(page)
        left = [path.name for path in before if path.read_bytes() != before[path]]
        assert left == [], f"round {turn}: {log(page)}"


@pytest.mark.parametrize("step", ["_repair", "_undo_one"], ids=["repair", "undo"])
def test_a_song_another_program_opens_for_a_moment_is_repaired_and_put_back(
    tmp_path: Path,
    opened: Callable[..., AutomationService],
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    """A scanner or a player opens a song just as its repair, or its Undo right after, begins."""

    songs = _many_songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service = opened()
    paths = [path for name, path in songs.items() if name != "fine"]
    choice = [songs["lossy"]]
    plan = service.preview_repair_files(paths, accept_possible_loss=choice)
    real = getattr(engine.RepairFiles, step)

    def looked_at(self: Any, song: Any, *args: Any, **more: Any) -> Any:
        opened_it = threading.Event()

        def read() -> None:
            with (song if isinstance(song, Path) else song.path).open("rb"):
                opened_it.set()
                time.sleep(0.12)

        reader = threading.Thread(target=read)
        reader.start()
        assert opened_it.wait(5)
        try:
            return real(self, song, *args, **more)
        finally:
            reader.join()

    monkeypatch.setattr(engine.RepairFiles, step, looked_at)
    done = service.execute_repair_files(
        paths, confirmation_id=plan["confirmation_id"], accept_possible_loss=choice
    )
    assert [item.get("error") for item in done["results"]] == [None] * len(paths)
    back = service.undo_repair_files(done["undo"]["arguments"]["operation_ids"])
    assert [item.get("error") for item in back["results"]] == [None] * (len(paths) + 2)
    assert {path: path.read_bytes() for path in songs.values()} == before


# ---- the writer ---------------------------------------------------------------------------------


def test_the_plan_and_its_write_use_one_writer_and_a_new_plan_looks_for_it_anew(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    song = _checksum(_music(tmp_path) / "song.mp3")
    service = opened()
    asked: list[bool] = []

    def blocker(fresh: bool) -> str | None:
        asked.append(fresh)
        return "Another program writes." if len(asked) == 3 else None

    tool = RepairFilesTool((song,), 1, service_factory=lambda: service, blocker=blocker)
    query = {"scope": SELECTED, "duration_header": True}
    rows = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    assert tool.write_blocker([song]) is None
    tool.preview(service, rows, query=query)
    assert tool.write_blocker([song]) is None
    assert tool.write_blocker([song]) == "Another program writes."
    # The refused plan is over: the next Apply starts with whoever writes then.
    assert tool.write_blocker([song]) is None
    assert asked == [True, False, False, True]


class _SlowServer(DesktopServer):
    """A background server whose single request ends after its limit, while runs take as long as
    they need. It answers with the real engine's work on real files. ``silent(name, operation)``
    says whether it does not answer a call now ("submit", "get", or "find": the look for a run by
    the name the window gave it): the work goes on."""

    def __init__(
        self,
        service: AutomationService,
        silent: Callable[[str, str], bool] = lambda _name, _operation: False,
    ) -> None:
        self._service = service
        self.runs: list[str] = []
        self.finished: dict[str, Any] = {}
        self._silent = silent
        self.waited = 0.0
        self._clock = lambda: self.waited
        self.workers: list[threading.Thread] = []
        self.followed = FollowedRuns()
        self._review_acquisition = 1

    def _sleep(self, seconds: float) -> None:
        self.waited += seconds
        time.sleep(0.01)

    def list(self, **_more: Any) -> dict[str, Any]:
        raise AssertionError("the runs of other windows are not looked at")

    def call(self, operation: str, arguments: Mapping[str, Any], **_more: Any) -> dict[str, Any]:
        raise AssertionError(f"{operation} was asked for as one request")

    def submit(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        raise AssertionError(f"{operation} was sent without a name")

    def _review_request_status(self, request_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/desktop/review/requests/{request_id}")

    def _request(self, method: str, path: str, body: Any = None, **_more: Any) -> dict[str, Any]:
        run_id = path.removeprefix("/v1/desktop/review/requests/")
        if method == "GET":
            if self._silent("find", str(self.finished[run_id]["operation"])):
                raise DesktopServerDisconnected("no answer")
            return {"request_state": "started", **self.get(run_id)}
        operation, arguments = body["operation"], body["arguments"]
        controls = SimpleNamespace(run_id=run_id, hooks=lambda _kind: {})
        self.runs.append(operation)
        self.finished[run_id] = {
            "status": "running",
            "polls": 0,
            "operation": operation,
            "arguments": dict(arguments),
        }

        def work() -> None:
            time.sleep(0.05)
            result = self._service.invoke(operation, dict(arguments), controls=controls)
            self.finished[run_id].update(status="completed", result=result)

        self.workers.append(threading.Thread(target=work, daemon=True))
        self.workers[-1].start()
        if self._silent("submit", operation):
            raise DesktopServerDisconnected("no answer")
        return self.get(run_id)

    def get(self, run_id: str, **_more: Any) -> dict[str, Any]:
        held = self.finished[run_id]
        if self._silent("get", str(held["operation"])):
            raise DesktopServerDisconnected("no answer")
        held["polls"] += 1
        time.sleep(0.01)
        return {
            "run_id": run_id,
            "progress": {"done": held["polls"], "total": 100, "message": "Reading"},
            "controls": {"pause": True, "cancel": True},
            **{
                key: held[key]
                for key in ("status", "result", "operation", "arguments")
                if key in held
            },
        }


@pytest.mark.parametrize("call", ["submit", "get"])
@pytest.mark.parametrize("phase", ["execute", "undo"])
def test_a_server_that_does_not_answer_for_a_moment_is_found_again(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService], call: str, phase: str
) -> None:
    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service, left = opened(), [3]

    def silent(name: str, operation: str) -> bool:
        if operation != f"audio.repair_files.{phase}" or name != call or not left[0]:
            return False
        left[0] = 0 if call == "submit" else left[0] - 1
        return True

    routed = ToolServerService(service, _SlowServer(service, silent))
    tool = RepairFilesTool((), 0, service_factory=lambda: routed, blocker=lambda _fresh: None)
    page, specs = _page(qtbot, service, tool, PLACE)
    audit(qtbot, page, 5)
    apply(qtbot, page, [str(songs[name]) for name in ("both", "padding", "container")])
    assert _said(page) == "Repaired 3 files."
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert "Put back 3 original files." in _said(page) and left == [0]
    assert {path: path.read_bytes() for path in songs.values()} == before


def test_a_server_that_is_gone_during_apply_leaves_the_real_result_and_its_undo(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    """The review's case: the server repaired everything, and the page showed no Undo, kept all
    ticks and said only that Apply did not finish."""

    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service, gone = opened(), [True]
    server = _SlowServer(service)

    def silent(_name: str, operation: str) -> bool:
        if not (gone[0] and operation.endswith("execute")):
            return False
        for worker in server.workers:
            worker.join(30)
        return True

    server._silent = silent
    routed = ToolServerService(service, server)
    tool = RepairFilesTool((), 0, service_factory=lambda: routed, blocker=lambda _fresh: None)
    page, specs = _page(qtbot, service, tool, PLACE)
    audit(qtbot, page, 5)
    names = ("both", "padding", "container")
    apply(qtbot, page, [str(songs[name]) for name in names])
    assert server.waited >= 60  # it looked for the run as long as a playlist request does
    assert "Repaired 3 files." in _said(page) and "did not finish" not in _said(page)
    assert _ticked(page) == [] and page.undo_button.isVisible()
    gone[0] = False
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert {path: path.read_bytes() for path in songs.values()} == before


def test_the_background_server_does_plan_repairs_and_undo_as_runs(
    qtbot: Any, tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    service = opened()
    server = _SlowServer(service)
    routed = ToolServerService(service, server)
    tool = RepairFilesTool((), 0, service_factory=lambda: routed, blocker=lambda _fresh: None)
    page, specs = _page(qtbot, service, tool, PLACE)
    audit(qtbot, page, 5)
    assert server.runs == []  # the check reads in the window
    # The person's own choice goes to the server with the plan.
    apply(qtbot, page, [str(songs[name]) for name in ("both", "padding", "container", "lossy")])
    assert "Repaired 4 files." in _said(page)
    page.undo_button.click()
    idle(qtbot, page, lambda: len(specs) == 2)
    assert {path: path.read_bytes() for path in songs.values()} == before
    assert server.runs == [
        # The choice is looked at first: whether the file is still the one the row showed.
        "audio.repair_files.preview",
        "audio.repair_files.preview",
        "audio.repair_files.execute",
        "audio.repair_files.undo",
    ]


def test_cancel_ends_the_servers_run_and_does_not_leave_it_paused(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    from beatneat.ui.tool_server_service import server_control

    asked = module._Stop(lambda: True)
    assert server_control(asked.is_cancelled) == "cancel"
    assert server_control(module._Stop(lambda: False).is_cancelled) is None


def _planned(service: Any, tool: RepairFilesTool) -> Any:
    """The rows of a check and the plan of all of them, as the page makes it."""

    query = {"scope": SELECTED, **dict.fromkeys(KINDS, True)}
    rows = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    return tool.preview(service, rows, query=query)


class _Answers:
    """A service whose write or Undo ends as ``ends`` says; everything else is the real one."""

    def __init__(self, service: AutomationService, ends: Callable[..., Any]) -> None:
        self._service = service
        self._ends = ends

    def execute_repair_files(self, *args: Any, **more: Any) -> Any:
        return self._ends(self._service.execute_repair_files, *args, **more)

    def undo_repair_files(self, *args: Any, **more: Any) -> Any:
        return self._ends(self._service.undo_repair_files, *args, **more)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._service, name)


def _two_songs(tmp_path: Path) -> tuple[Path, Path]:
    music = _music(tmp_path)
    return _both(music / "a.mp3"), fx.stray_padding_flac(music / "b.flac")


def test_a_run_another_window_cancelled_names_what_was_repaired_before(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    first, second = _two_songs(tmp_path)
    before = first.read_bytes(), second.read_bytes()
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)

    def cancelled_elsewhere(real: Any, *args: Any, **more: Any) -> Any:
        real(*args, **{**more, "is_cancelled": lambda: first.read_bytes() != before[0]})
        return {"cancelled": True, "desktop_cancelled": True}

    outcome = tool.apply(_Answers(service, cancelled_elsewhere), plan, lambda *_: None)
    # Its first song has the first of two repairs; the second song was not started.
    assert outcome.written == () and outcome.not_reached == (str(second),)
    assert "only the first of its two repairs" in outcome.message
    assert list(outcome.left_out) == [str(first)]
    tool.undo(service, str(outcome.undo_operation_id))
    assert (first.read_bytes(), second.read_bytes()) == before


@pytest.mark.parametrize("finished", [True, False], ids=["finished", "stopped half way"])
def test_a_lost_answer_is_not_nothing_happened(
    tmp_path: Path, opened: Callable[..., AutomationService], finished: bool
) -> None:
    """The server wrote, and then this window heard nothing any more."""

    first, second = _two_songs(tmp_path)
    before = first.read_bytes(), second.read_bytes()
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)

    def lost(real: Any, *args: Any, **more: Any) -> Any:
        # Before each song and before a song's second repair it looks whether to stop.
        stop = not finished
        real(*args, **{**more, "is_cancelled": lambda: stop and first.read_bytes() != before[0]})
        raise DesktopRunUnconfirmed("no answer")

    outcome = tool.apply(_Answers(service, lost), plan, lambda *_: None)
    if finished:
        # Only the answer was lost: everything is known, so nothing is left to worry about.
        assert outcome.message == "Repaired 2 files." and not outcome.problems
        assert set(outcome.written or ()) == {str(first), str(second)} and not outcome.left_out
    else:
        assert "Look in Activity" in " ".join(outcome.problems)
        assert "not known whether" in f"{outcome.message} {outcome.problems}"
        assert set(outcome.left_out) == {str(first), str(second)} - set(outcome.written or ())
        assert all("Look in Activity" in why for why in outcome.left_out.values())
    assert outcome.undo_operation_id
    tool.undo(service, str(outcome.undo_operation_id))
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_lost_answer_with_an_empty_journal_says_that_it_is_not_known(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    first, second = _two_songs(tmp_path)
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)

    def lost(_real: Any, *_args: Any, **_more: Any) -> Any:
        raise DesktopServerDisconnected("no answer")

    outcome = tool.apply(_Answers(service, lost), plan, lambda *_: None)
    assert outcome.message == "It is not known whether 2 files were repaired."
    assert outcome.problems == (
        "The background server does not answer. It may have gone on. Look in Activity.",
    )
    assert outcome.undo_operation_id is None and outcome.written == ()
    assert outcome.not_reached == () and len(outcome.left_out) == 2


@pytest.mark.parametrize("undone", [True, False], ids=["undone", "not known"])
def test_a_lost_answer_of_undo_asks_the_journal(
    tmp_path: Path, opened: Callable[..., AutomationService], undone: bool
) -> None:
    first, second = _two_songs(tmp_path)
    before = first.read_bytes(), second.read_bytes()
    service = opened()
    tool = _tool(service, first, second)
    outcome = tool.apply(service, _planned(service, tool), lambda *_: None)
    assert outcome.count == 2

    def lost(real: Any, *args: Any, **more: Any) -> Any:
        if undone:
            real(*args, **more)
        raise DesktopRunUnconfirmed("no answer")

    told = tool.undo(_Answers(service, lost), str(outcome.undo_operation_id))
    if undone:
        assert told.message == "The repairs of 2 files are undone." and not told.keep_undo
    else:
        assert "Look in Activity" in told.message and told.keep_undo
        tool.undo(service, str(outcome.undo_operation_id))
    assert (first.read_bytes(), second.read_bytes()) == before


@pytest.mark.parametrize("how", ["bytes", "gone", "time"])
def test_a_file_that_changes_while_the_question_is_open_is_left_out_alone(
    tmp_path: Path, opened: Callable[..., AutomationService], how: str
) -> None:
    first, second = _two_songs(tmp_path)
    before = second.read_bytes()
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)
    assert plan.count == 2
    if how == "bytes":
        first.write_bytes(first.read_bytes() + b"x" * 200)
    elif how == "gone":
        first.unlink()
    else:  # only its time: these are still the bytes the person confirmed
        os.utime(first, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    now = first.read_bytes() if first.exists() else None
    outcome = tool.apply(service, plan, lambda *_: None)
    assert second.read_bytes() != before and str(second) in (outcome.written or ())
    if how == "time":
        assert outcome.message == "Repaired 2 files."
        return
    assert (first.read_bytes() if first.exists() else None) == now
    assert outcome.written == (str(second),) and outcome.count == 1
    assert outcome.message == ("Repaired 1 file. 1 file changed since the check and is left out.")
    assert outcome.left_out == {str(first): "The file changed since the check."}
    assert "a.mp3: changed since the check, left out" in outcome.lines
    tool.undo(service, str(outcome.undo_operation_id))
    assert second.read_bytes() == before


def test_nothing_is_written_when_every_confirmed_file_changed(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    first, second = _two_songs(tmp_path)
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)
    for path in (first, second):
        path.write_bytes(path.read_bytes() + b"x" * 200)
    now = first.read_bytes(), second.read_bytes()
    outcome = tool.apply(service, plan, lambda *_: None)
    assert outcome.message == "Repaired 0 files. 2 files changed since the check and are left out."
    assert outcome.undo_operation_id is None and outcome.count == 0
    assert (first.read_bytes(), second.read_bytes()) == now


def test_repairs_that_another_window_makes_now_are_not_claimed(
    tmp_path: Path, opened: Callable[..., AutomationService], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two windows confirm the same repairs at once. The second one said "1 file has a repair that
    did not finish" and offered Undo for a repair of the first one."""

    first, second = _two_songs(tmp_path)
    before = first.read_bytes(), second.read_bytes()
    service = opened()
    one, two = _tool(service, first, second), _tool(service, first, second)
    plans = _planned(service, one), _planned(service, two)
    reached, go = threading.Event(), threading.Event()
    real = engine.RepairFiles._repair_song

    def held(this: Any, item: Any, *args: Any) -> Any:
        told = real(this, item, *args)
        reached.set()
        assert go.wait(20)
        return told

    monkeypatch.setattr(engine.RepairFiles, "_repair_song", held)
    done: list[Any] = []
    writer = threading.Thread(
        target=lambda: done.append(one.apply(service, plans[0], lambda *_: None)), daemon=True
    )
    writer.start()
    assert reached.wait(20)
    late = two.apply(service, plans[1], lambda *_: None)
    go.set()
    writer.join(20)
    assert late.message.startswith("Another window or program is making these repairs now.")
    assert late.undo_operation_id is None and not two.undo_paths()
    assert late.written == () and set(late.left_out) == {str(first), str(second)}
    assert done[0].count == 2
    one.undo(service, str(done[0].undo_operation_id))
    assert (first.read_bytes(), second.read_bytes()) == before


def test_other_settings_than_the_question_named_stop_the_repair(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    first, second = _two_songs(tmp_path)
    before = first.read_bytes(), second.read_bytes()
    service = opened()
    tool = _tool(service, first, second)
    plan = _planned(service, tool)
    other = tmp_path / "other backups"
    other.mkdir()
    service.update_settings({"backup_directory": str(other)})
    with pytest.raises(ValueError, match="Check them again"):
        tool.apply(service, plan, lambda *_: None)
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_song_selected_twice_is_one_file(tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    tool = _tool(None, song, song, tmp_path / "other.mp3")
    assert tool.coverage(None, {"scope": SELECTED, "final_frames": True}) == "2 files to check"


def test_a_stop_between_two_repairs_of_one_song_keeps_its_undo(
    tmp_path: Path, opened: Callable[..., AutomationService]
) -> None:
    song = _both(_music(tmp_path) / "both.mp3")
    before = song.read_bytes()
    service = opened()
    tool = _tool(service, song)
    query = {"scope": SELECTED, **dict.fromkeys(KINDS, True)}
    rows = tool.audit(service, lambda *_: None, lambda: False, query=query).rows
    plan = tool.preview(service, rows, query=query)
    outcome = tool.apply_with_stop(
        service, plan, lambda *_: None, lambda: song.read_bytes() != before
    )
    assert outcome.count == 1 and outcome.written == ()
    assert "only the first of its two repairs" in outcome.message
    undone = tool.undo(service, str(outcome.undo_operation_id))
    assert undone.message == "Put back 1 original file."
    assert song.read_bytes() == before


def test_thousands_of_quick_files_do_not_report_one_by_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10,000 reports in a second held the window up for 0.8 seconds."""

    clock = [0.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    seen: list[int] = []
    report = module._calm(lambda done, _total, _text: seen.append(done))
    for done in range(10_001):
        report(done, 10_000, "")
        clock[0] += 0.0001
    assert len(seen) < 30 and (seen[0], seen[-1]) == (0, 10_000)


def test_the_kinds_are_those_of_the_engine_and_preview_is_complete() -> None:
    assert module.KINDS == engine.KINDS
    assert getattr(RepairFilesTool, "preview_limit", None) is None

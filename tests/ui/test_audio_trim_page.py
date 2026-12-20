"""Tools > Trim song starts and ends: the list, the cut lines, and the trim behind a protocol."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from tests import trim_songs

from beatneat.application.tool_states import read_tool_states
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audio_trim import TrimRequest
from beatneat.domain.trim_evidence import CONFIDENCE_LABELS
from beatneat.ui import audio_trim_page
from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.audio_trim_work import CutBook, ServiceTrimmer
from beatneat.ui.help_topics import has_help_topic
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.trim_waveform import Side, TrimWaveform, WaveformPart
from beatneat.ui.write_confirmation import WriteConfirmationSpec

RATE = 44_100
FIND_RUN = "a" * 32
TRIM_RUN = "b" * 32
JOURNAL_RUN = "c" * 32
CONFIRMATION = "d" * 64


def _finding(number: int, folder: Path, **changes: Any) -> dict[str, Any]:
    """A two-minute invented song with its last 20 seconds to cut, unless ``changes`` differ."""

    start, end = changes.pop("start", 0.0), changes.pop("end", 20.0)
    start_reason = changes.pop("start_reason", "silence" if start else None)
    end_reason = changes.pop("end_reason", "silence" if end else None)
    total = 120 * RATE
    path = str(folder / f"Synthetic {number}.mp3")
    request = None
    if start or end:
        request = TrimRequest(
            path=path,
            size_bytes=1_000 + number,
            modified_time_ns=5_000 + number,
            sample_rate=RATE,
            total_samples=total,
            keep_from=round(start * RATE),
            keep_to=total - round(end * RATE),
            start_reason=start_reason,
            end_reason=end_reason,
        ).document()
    confidence = changes.pop("confidence", "sure")
    return {
        "id": number,
        "state": "new",
        "path": path,
        "track_id": number,
        "title": f"Song {number}",
        "artist": "Invented",
        "album": "",
        "offer": "trim" if request else "compare",
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS[confidence],
        "start_reason": start_reason,
        "end_reason": end_reason,
        "removed_start_seconds": start,
        "removed_end_seconds": end,
        "length_seconds": 120.0,
        "kept_seconds": 120.0 - start - end,
        "reasons": ["The last 20.5 s are exact silence."],
        "overlap_start_seconds": 0.0,
        "overlap_end_seconds": 0.0,
        "recording_seconds": None,
        "other_copy": None,
        "found_at": "2026-12-01T00:00:00+00:00",
        "problem": None,
        "request": request,
        **changes,
    }


def _run(run_id: str, status: str, **fields: Any) -> dict[str, Any]:
    return {"run_id": run_id, "status": status, "progress": {"percent": 100}, **fields}


@dataclass
class _Service:
    """The operations the finder has, answered from a list."""

    items: list[dict[str, Any]]
    measured: int = 7
    unreadable: int = 0
    last_run: dict[str, Any] = field(default_factory=dict)
    last_trim: dict[str, Any] = field(default_factory=dict)
    journal: list[dict[str, Any]] = field(default_factory=list)
    find_runs: list[dict[str, Any]] = field(default_factory=list)
    trim_runs: list[dict[str, Any]] = field(default_factory=list)
    allow_trim_finish: Event | None = None
    list_error: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    operation_runs: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(background=False)
    )

    def derived_writes_allowed(self) -> bool:
        return True

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        if operation == "audio.trim.dismiss":
            for item in self.items:
                if item["id"] in arguments["ids"]:
                    item["state"] = "new" if arguments["restore"] else "dismissed"
            return {
                "changed": len(arguments["ids"]),
                "state": "new" if arguments["restore"] else "dismissed",
            }
        assert operation == "audio.trim.findings", operation
        if self.list_error:
            raise ValueError(self.list_error)
        here = [item for item in self.items if item["state"] == arguments["state"]]
        counts: dict[str, dict[str, int]] = {"reasons": {}, "confidences": {}}
        for item in here:
            names = {item["start_reason"], item["end_reason"]} - {None}
            for name in names or {"compare"}:
                counts["reasons"][name] = counts["reasons"].get(name, 0) + 1
            sure = item["confidence"]
            counts["confidences"][sure] = counts["confidences"].get(sure, 0) + 1
        shown = [
            item
            for item in here
            if (not arguments["confidences"] or item["confidence"] in arguments["confidences"])
            and (
                not arguments["reasons"]
                or {item["start_reason"], item["end_reason"]} & set(arguments["reasons"])
            )
        ]
        page = shown[arguments["offset"] : arguments["offset"] + arguments["limit"]]
        return {
            "items": [dict(item) for item in page],
            "count": len(page),
            "total": len(shown),
            "offset": arguments["offset"],
            "state": arguments["state"],
            "counts": counts,
            "measured_files": self.measured,
            "unreadable_files": self.unreadable,
        }

    def list_operation_runs(self, *, operation: str, limit: int) -> dict[str, Any]:
        assert limit == 1
        run = {"audio.trim.find": self.last_run, "audio.trim.execute": self.last_trim}[operation]
        return {"runs": [run] if run else []}

    def lossless_repairs_journal(self, *, limit: int, run_id: str | None = None) -> dict[str, Any]:
        assert run_id in {None, JOURNAL_RUN}
        return {"entries": self.journal[:limit]}

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert transport == "desktop" and self.operation_runs.background
        assert operation == "audio.trim.find"
        self.calls.append((operation, arguments))
        return self.find_runs.pop(0)

    def get_operation_run(self, run_id: str) -> dict[str, Any]:
        if (
            run_id == TRIM_RUN
            and self.allow_trim_finish is not None
            and not self.allow_trim_finish.is_set()
        ):
            return _run(TRIM_RUN, "running", progress={"done": 0, "total": 1, "percent": 0})
        return (self.find_runs if run_id == FIND_RUN else self.trim_runs).pop(0)

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("pause", {"run_id": run_id}))
        return _run(run_id, "paused", controls={"resume": True})

    def resume_operation_run(self, run_id: str, *, arguments: Any = None) -> dict[str, Any]:
        assert arguments is None and self.operation_runs.background
        self.calls.append(("resume", {"run_id": run_id}))
        return self.find_runs.pop(0)

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("cancel", {"run_id": run_id}))
        return _run(run_id, "cancelled")


@dataclass
class _Trimmer:
    """The trim tool the page knows only by :class:`SongTrimmer`."""

    service: _Service
    refuse: dict[str, str] = field(default_factory=dict)
    # Songs that were trimmed before: they need no trim.
    trimmed: set[str] = field(default_factory=set)
    previews: list[list[dict[str, Any]]] = field(default_factory=list)
    trims: list[tuple[list[dict[str, Any]], str]] = field(default_factory=list)
    resumed: list[str] = field(default_factory=list)
    undone: list[str] = field(default_factory=list)
    undo_results: list[dict[str, Any]] = field(default_factory=lambda: [{"state": "UNDONE"}])
    # What the trim tool says about a ready song besides its cuts.
    facts: dict[str, Any] = field(default_factory=dict)

    def preview(self, requests: Sequence[dict[str, Any]]) -> dict[str, Any]:
        self.previews.append([dict(request) for request in requests])
        items: list[dict[str, Any]] = []
        for document in requests:
            request = TrimRequest.from_document(document)
            message = self.refuse.get(Path(request.path).name)
            if message is not None:
                items.append({"path": request.path, "status": "refused", "error": message})
                continue
            if Path(request.path).name in self.trimmed:
                done = {"status": "not_needed", "reason": "already_trimmed"}
                items.append({"path": request.path, **done})
                continue
            rate, total = request.sample_rate, request.total_samples
            items.append(
                {
                    "path": request.path,
                    "status": "ready",
                    "length_before_seconds": total / rate,
                    "length_after_seconds": request.kept_samples / rate,
                    "removed": {
                        "start_seconds": request.keep_from / rate,
                        "start_reason": request.start_reason,
                        "end_seconds": (total - request.keep_to) / rate,
                        "end_reason": request.end_reason,
                    },
                    **self.facts,
                }
            )
        ready = [item for item in items if item["status"] == "ready"]
        return {
            "items": items,
            "ready_count": len(ready),
            "confirmation_id": CONFIRMATION if ready else None,
            "removed_seconds": sum(
                item["removed"]["start_seconds"] + item["removed"]["end_seconds"] for item in ready
            ),
        }

    def trim(
        self, requests: Sequence[dict[str, Any]], confirmation_id: str, paused_run: str = ""
    ) -> dict[str, Any]:
        self.trims.append(([dict(request) for request in requests], confirmation_id))
        self.resumed.append(paused_run)
        run = self.service.trim_runs.pop(0)
        results = (run.get("result") or {}).get("results") or [{}]
        for item in self.service.items:
            # A song that could not be trimmed is still to decide.
            if item["path"] in {request["path"] for request in requests} and not all(
                result.get("state") == "FAILED" for result in results
            ):
                item["state"] = "trimmed"
        return run

    def undo(self, run_ids: Sequence[str]) -> dict[str, Any]:
        self.undone.extend(run_ids)
        return {"results": list(self.undo_results)}


@dataclass
class _Desk:
    page: AudioTrimPage
    service: _Service
    trimmer: _Trimmer
    asked: list[WriteConfirmationSpec]
    answers: list[bool]
    # The files whose sound was read.
    heard: list[str]


@pytest.fixture
def open_page(qtbot: Any) -> Callable[..., _Desk]:
    def build(items: list[dict[str, Any]], *, wait: bool = True, **service: Any) -> _Desk:
        fake = _Service(items, **service)
        trimmer = _Trimmer(fake)
        asked: list[WriteConfirmationSpec] = []
        answers: list[bool] = []
        heard: list[str] = []

        def levels(path: Path, _ffmpeg: str | None, _cancelled: Callable[[], bool]) -> list[float]:
            heard.append(path.name)
            return [-18.0] * 10_000 + [-100.0] * 2_000

        def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
            asked.append(spec)
            return answers.pop(0) if answers else True

        page = AudioTrimPage(
            lambda: fake,  # type: ignore[arg-type, return-value]
            confirm=confirm,
            trimmer=lambda _service: trimmer,
            levels=levels,
        )
        qtbot.addWidget(page)
        page.resize(1100, 850)
        page.show()
        page.open_selection((), UserSettings(), selection_count=0)
        if wait:
            qtbot.waitUntil(lambda: _idle(page))
        return _Desk(page, fake, trimmer, asked, answers, heard)

    return build


def _idle(page: AudioTrimPage) -> bool:
    return not (page._reader.busy or page._work.busy or page._sound.busy)


def _cells(page: AudioTrimPage, row: int) -> tuple[str, ...]:
    model = page.songs.model()
    return tuple(model.data(model.index(row, column)) or "" for column in range(6))


def test_the_list_says_what_goes_where_and_how_sure_it_is(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    desk = open_page(
        [
            _finding(1, tmp_path),
            _finding(
                2,
                tmp_path,
                start=12.5,
                end=0.0,
                start_reason="previous_song",
                confidence="check",
                offer="compare",
                other_copy=str(tmp_path / "Other.flac"),
            ),
            _finding(3, tmp_path, end=0.0, other_copy=str(tmp_path / "Third.flac")),
        ]
    )
    page = desk.page
    assert _cells(page, 0) == (
        "Invented - Song 1",
        "—",
        "20.0 s · silence",
        "2:00.0 → 1:40.0",
        "Sure",
        "",
    )
    assert _cells(page, 1)[1:] == (
        "12.5 s · maybe another song",
        "—",
        "2:00.0 → 1:47.5",
        "Check it yourself",
        "Compare first",
    )
    assert _cells(page, 2)[1:4] == ("—", "—", "2:00.0")
    assert _cells(page, 2)[5] == "Compare first"
    assert page.list_text.text() == "3 songs"
    assert page.reason.itemText(page.reason.findData("silence")) == "Silence (1)"
    assert page.sure.itemText(page.sure.findData("likely")) == "Likely"


def test_the_filters_ask_for_a_reason_and_a_confidence(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page(
        [
            _finding(1, tmp_path),
            _finding(2, tmp_path, end_reason="next_song", confidence="check"),
        ]
    )
    page = desk.page
    page.reason.setCurrentIndex(page.reason.findData("next_song"))
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 1)
    assert _cells(page, 0)[0] == "Invented - Song 2"
    page.sure.setCurrentIndex(page.sure.findData("sure"))
    qtbot.waitUntil(lambda: page.list_pages.currentWidget() is page.empty)
    assert page.empty.text() == "No songs match these filters."
    qtbot.waitUntil(lambda: _idle(page))
    assert desk.service.calls[-1][1]["reasons"] == ["next_song"]
    assert desk.service.calls[-1][1]["confidences"] == ["sure"]
    assert not page.trim_button.isEnabled() and not page.dismiss_button.isEnabled()


def test_a_library_nobody_looked_at_says_how_to_begin(open_page: Callable[..., _Desk]) -> None:
    page = open_page([], measured=0).page
    assert page.list_pages.currentWidget() is page.empty
    assert page.empty.text().startswith("No files read yet.")
    assert page.find_button.isEnabled() and not page.run_controls.isVisible()


def test_a_library_with_nothing_to_trim_says_so(open_page: Callable[..., _Desk]) -> None:
    page = open_page([], measured=1_200).page
    assert page.empty.text() == "Nothing to trim. 1,200 files have been read."


def test_a_list_that_cannot_be_read_gives_the_reason(open_page: Callable[..., _Desk]) -> None:
    page = open_page([], list_error="The database is busy. Try again.").page
    assert page.empty.text() == "The database is busy. Try again."


def test_looking_follows_its_run_and_lists_what_it_found(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {
        "read": 5,
        "reused": 2,
        "found": 1,
        "unreadable": 1,
        "not_checked": 1,
        "problems": [
            {"path": str(tmp_path / "Odd.mp3"), "message": "The sound could not be read."},
            {"path": str(tmp_path / "Other.mp3"), "message": "This song could not be checked."},
        ],
        "not_supported": 3,
    }
    desk = open_page(
        [],
        measured=0,
        find_runs=[
            _run(
                FIND_RUN,
                "running",
                progress={"done": 3, "total": 10, "percent": 30},
                controls={"pause": True, "cancel": True},
            ),
            _run(FIND_RUN, "completed", result=result),
        ],
    )
    page = desk.page
    page.find_button.click()
    qtbot.waitUntil(lambda: page.run_controls.isVisible())
    assert "3 of 10 files done" in page.status.text()
    assert page.pause_button.isEnabled() and page.cancel_button.isEnabled()
    assert not page.find_button.isEnabled()
    desk.service.items.append(_finding(1, tmp_path))
    desk.service.measured = 7
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 1, timeout=10_000)
    assert not page.run_controls.isVisible()
    assert page.status.text() == (
        "7 files read, 1 song to look at. 2 could not be read, for example Odd.mp3. "
        "3 are in a format BeatNeat cannot trim."
    )
    assert page.status.toolTip().splitlines() == [
        "Odd.mp3: The sound could not be read.",
        "Other.mp3: This song could not be checked.",
    ]
    assert ("audio.trim.find", {}) in desk.service.calls


@pytest.mark.parametrize(
    ("numbers", "words"),
    [
        (
            {"unreachable": 48, "changed_or_unavailable": 48},
            "48 files could not be reached. When they are there again, look again: that reads "
            "them.",
        ),
        (
            {"unreachable": 1, "changed_or_unavailable": 3},
            "1 file could not be reached. When it is there again, look again: that reads it. "
            "2 files changed since the last scan. Scan their folder, then look again.",
        ),
    ],
)
def test_files_that_went_away_during_a_look_are_counted(
    open_page: Callable[..., _Desk], qtbot: Any, numbers: dict[str, int], words: str
) -> None:
    result = {"read": 10, "found": 0, **numbers}
    page = open_page([], find_runs=[_run(FIND_RUN, "completed", result=result)]).page
    page.find_button.click()
    qtbot.waitUntil(lambda: "read" in page.status.text())
    assert page.status.text() == f"10 files read, 0 songs to look at. {words}"


def test_looking_without_the_add_on_says_that_only_silence_was_looked_for(
    open_page: Callable[..., _Desk], qtbot: Any
) -> None:
    message = "Only silence was looked for. Finding other songs needs the audio-analysis add-on."
    desk = open_page(
        [],
        find_runs=[
            _run(
                FIND_RUN,
                "completed",
                result={"read": 1, "found": 0, "radio_check_message": message},
            )
        ],
    )
    desk.page.find_button.click()
    qtbot.waitUntil(lambda: message in desk.page.status.text())


def test_a_failed_look_shows_its_reason_and_can_start_again(
    open_page: Callable[..., _Desk], qtbot: Any
) -> None:
    why = "Another BeatNeat program holds the writing role."
    desk = open_page([], find_runs=[_run(FIND_RUN, "failed", error={"message": why})])
    desk.page.find_button.click()
    qtbot.waitUntil(lambda: desk.page.status.text() == why)
    qtbot.waitUntil(lambda: _idle(desk.page))
    assert desk.page.find_button.isEnabled()


def test_the_selected_tracks_are_looked_at_by_path(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page([], find_runs=[_run(FIND_RUN, "completed", result={"read": 2, "found": 0})])
    page = desk.page
    paths = (tmp_path / "One.mp3", tmp_path / "Two.mp3")
    page.open_selection(paths, UserSettings(), selection_count=2)
    assert page.scope.currentText() == "Selected tracks (2)"
    qtbot.waitUntil(lambda: _idle(page))
    page.find_button.click()
    qtbot.waitUntil(lambda: page.status.text().startswith("2 files read"))
    assert ("audio.trim.find", {"paths": [str(path) for path in paths]}) in desk.service.calls


def test_a_selection_that_is_too_large_is_refused_before_anything_runs(
    open_page: Callable[..., _Desk], qtbot: Any
) -> None:
    desk = open_page([])
    desk.page.open_selection((), UserSettings(), selection_count=20_000)
    qtbot.waitUntil(lambda: _idle(desk.page))
    desk.page.find_button.click()
    assert desk.page.status.text() == ("Select up to 10,000 tracks, or look in the entire Library.")


def _selected(page: AudioTrimPage) -> list[str]:
    return [str(item["title"]) for item in page._chosen()]


def _select(page: AudioTrimPage, *rows: int) -> None:
    flags = QItemSelectionModel.SelectionFlag
    page.songs.selectRow(rows[0])
    for row in rows[1:]:
        page.songs.selectionModel().select(
            page.songs.model().index(row, 0), flags.Select | flags.Rows
        )


def test_the_songs_chosen_and_the_place_in_the_list_stay_when_a_look_ends(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    songs = [_finding(number, tmp_path) for number in range(10, 60)]
    running = _run(FIND_RUN, "running", progress={"done": 3, "total": 10, "percent": 30})
    desk = open_page(
        songs, find_runs=[running, _run(FIND_RUN, "completed", result={"read": 9, "found": 4})]
    )
    page = desk.page
    _select(page, 40, 42, 45)
    page._cut_moved("end", 90.0)
    qtbot.waitUntil(lambda: _idle(page))
    place = page.songs.verticalScrollBar().value()
    assert place > 0
    heard = list(desk.heard)
    page.find_button.click()
    qtbot.waitUntil(lambda: page.run_controls.isVisible())
    # Two more songs turn up before the ones that were chosen.
    songs[:0] = [_finding(1, tmp_path), _finding(2, tmp_path)]
    qtbot.waitUntil(lambda: page.status.text().startswith("9 files"), timeout=10_000)
    qtbot.waitUntil(lambda: _idle(page) and page.songs.model().rowCount() == 52)
    assert _selected(page) == ["Song 50", "Song 52", "Song 55"]
    assert page._current is not None and page._current["title"] == "Song 50"
    assert page.songs.verticalScrollBar().value() == place
    # The chosen song did not change: its sound is not read again and its cut stays.
    assert desk.heard == heard
    assert page.detail.edges["end"].cut == pytest.approx(90.0)


def test_a_song_that_leaves_the_list_gives_its_place_to_the_next(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    page = open_page([_finding(number, tmp_path) for number in range(1, 8)]).page
    page.songs.selectRow(3)
    page.dismiss_button.click()
    qtbot.waitUntil(lambda: _idle(page) and page.songs.model().rowCount() == 6)
    assert _selected(page) == ["Song 5"]


def test_what_was_found_is_listed_while_a_look_runs_and_when_it_is_paused(
    open_page: Callable[..., _Desk],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = _run(FIND_RUN, "running", progress={"done": 3, "total": 10, "percent": 30})
    desk = open_page([], find_runs=[running] * 50)
    page = desk.page
    assert page.empty.text() == "Nothing to trim. 7 files have been read."
    page.find_button.click()
    qtbot.waitUntil(lambda: page.run_controls.isVisible() and _idle(page))
    desk.service.items.append(_finding(1, tmp_path))
    monkeypatch.setattr(audio_trim_page, "_LIST_EVERY_MS", 1)
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 1, timeout=10_000)
    assert page.run_controls.isVisible() and page.list_pages.currentWidget() is page.songs
    monkeypatch.setattr(audio_trim_page, "_LIST_EVERY_MS", 100_000)
    desk.service.items.append(_finding(2, tmp_path))
    qtbot.waitUntil(lambda: _idle(page))
    page.pause_button.click()
    qtbot.waitUntil(lambda: page.status.text() == "Paused")
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 2)


def test_a_look_that_found_nothing_yet_says_so(open_page: Callable[..., _Desk], qtbot: Any) -> None:
    paused = _run(FIND_RUN, "paused", controls={"resume": True})
    page = open_page([], last_run=paused).page
    qtbot.waitUntil(lambda: page.empty.text().startswith("Nothing to trim so far."))
    page = open_page([], last_run=paused, measured=0).page
    qtbot.waitUntil(lambda: page.empty.text().startswith("No files read yet. The songs"))


def test_chosen_songs_and_unreadable_files_can_be_looked_at_again(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    songs = [_finding(number, tmp_path) for number in (1, 2, 3)]
    done = _run(FIND_RUN, "completed", result={"read": 2, "found": 0})
    desk = open_page(songs, unreadable=4, find_runs=[done, done, done])
    page = desk.page

    def looked() -> dict[str, Any]:
        qtbot.waitUntil(lambda: page.status.text().startswith("2 files read") and _idle(page))
        page.status.setText("")
        return [arguments for name, arguments in desk.service.calls if name == "audio.trim.find"][
            -1
        ]

    _select(page, 0, 2)
    assert page.again_button.text() == "Look again"
    page.again_button.click()
    assert looked() == {"paths": [songs[0]["path"], songs[2]["path"]], "again": True}

    index = page.scope.findData("unreadable")
    assert page.scope.itemText(index) == "Files that could not be read (4)"
    page.scope.setCurrentIndex(index)
    desk.service.unreadable = 0
    page.find_button.click()
    assert looked() == {"only_unreadable": True}
    page.scope.setCurrentIndex(0)
    page.refresh()
    qtbot.waitUntil(lambda: _idle(page))
    assert page.scope.findData("unreadable") < 0

    # Tracks chosen in Library that were read before.
    assert not page.read_again.isVisible()
    page.open_selection((tmp_path / "A.mp3", tmp_path / "B.mp3"), UserSettings(), selection_count=2)
    assert page.read_again.isVisible()
    page.read_again.setChecked(True)
    qtbot.waitUntil(lambda: _idle(page))
    page.find_button.click()
    assert looked() == {
        "paths": [str(tmp_path / "A.mp3"), str(tmp_path / "B.mp3")],
        "again": True,
    }


def test_a_look_left_paused_goes_on_from_the_page(
    open_page: Callable[..., _Desk], qtbot: Any
) -> None:
    desk = open_page(
        [],
        last_run=_run(
            FIND_RUN,
            "paused",
            progress={"done": 4, "total": 9, "percent": 44},
            controls={"resume": True, "cancel": True},
        ),
        find_runs=[_run(FIND_RUN, "completed", result={"read": 9, "found": 0})],
    )
    page = desk.page
    assert page.run_controls.isVisible() and page.status.text() == "Paused"
    with answer_with(start="continue"):
        page.find_button.click()
    qtbot.waitUntil(lambda: page.status.text().startswith("9 files read"))
    assert ("resume", {"run_id": FIND_RUN}) in desk.service.calls


def test_the_sound_shows_only_the_end_that_is_cut(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    page = open_page([_finding(1, tmp_path)]).page
    start, end = page.detail.edges["start"], page.detail.edges["end"]
    assert not start.isVisible() and end.isVisible()
    assert end.heading.text() == "End: 20.0 s of silence removed"
    assert end.waveform.cut == pytest.approx(100.0)
    assert end.waveform.minimum() == 9_000 and end.waveform.maximum() == 12_000
    assert not end.put_back.isVisible()


def test_keys_move_the_line_and_put_back_returns_it(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    page = open_page([_finding(1, tmp_path)]).page
    edge = page.detail.edges["end"]
    edge.waveform.setFocus()
    qtbot.keyClick(edge.waveform, Qt.Key.Key_Right)
    assert edge.waveform.cut == pytest.approx(100.01)
    qtbot.keyClick(edge.waveform, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    assert edge.waveform.cut == pytest.approx(99.91)
    qtbot.keyClick(edge.waveform, Qt.Key.Key_PageUp)
    assert edge.waveform.cut == pytest.approx(100.91)
    assert edge.heading.text() == "End: 19.1 s of silence removed"
    assert _cells(page, 0)[2] == "19.1 s · silence"
    edge.put_back.click()
    assert edge.waveform.cut == pytest.approx(100.0)
    assert _cells(page, 0)[2] == "20.0 s · silence"


def test_the_mouse_wheel_scrolls_the_page_and_never_moves_the_cut(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    page = open_page([_finding(1, tmp_path)]).page
    page.resize(1100, 430)
    qtbot.waitUntil(lambda: page.detail.verticalScrollBar().maximum() > 0)
    waveform, bar = page.detail.edges["end"].waveform, page.detail.verticalScrollBar()
    cut = waveform.cut
    waveform.setFocus()
    middle = QPointF(waveform.rect().center())
    for turn in (-120, 120):
        before = bar.value()
        event = QWheelEvent(
            middle,
            QPointF(waveform.mapToGlobal(middle.toPoint())),
            QPoint(0, 0),
            QPoint(0, turn),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        # As Qt does with a real one: whatever leaves it alone passes it to its parent.
        receiver: QWidget | None = waveform
        while receiver is not None:
            event.setAccepted(True)
            QApplication.sendEvent(receiver, event)
            receiver = None if event.isAccepted() else receiver.parentWidget()
        assert (bar.value() > before) == (turn < 0)
        assert waveform.cut == cut


def test_dragging_moves_the_line_but_some_of_the_song_always_stays(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    page = open_page([_finding(1, tmp_path, start=10.0, end=100.0)]).page
    edge = page.detail.edges["start"]
    wave = edge.waveform
    middle = wave.height() // 2
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, pos=QPoint(10, middle))
    QTest.mouseMove(wave, QPoint(wave.width() // 2, middle))
    QTest.mouseRelease(wave, Qt.MouseButton.LeftButton, pos=QPoint(wave.width() // 2, middle))
    assert wave.cut == pytest.approx(10.0, abs=0.1)
    # The end is cut at 20 s, so the start can go no further than 15 s.
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, pos=QPoint(wave.width() - 4, middle))
    assert wave.cut == pytest.approx(15.0)
    assert edge.heading.text() == "Start: 15.0 s of silence removed"


def test_the_buttons_play_what_goes_and_how_the_song_starts_and_ends_then(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    item = _finding(1, tmp_path, start=12.0, end=20.0)
    page = open_page([item]).page
    played: list[tuple[Path, float, float]] = []
    page.play_requested.connect(lambda *part: played.append(part))
    for side in ("start", "end"):
        page.detail.edges[side].hear_removed.click()
        page.detail.edges[side].hear_kept.click()
    path = Path(item["path"])
    assert played == [
        (path, 0.0, 12.0),
        (path, 12.0, 10.0),
        (path, 100.0, 20.0),
        (path, 90.0, 10.0),
    ]
    page.set_playback("Playing Synthetic 1.mp3", True)
    assert page.detail.stop_button.isVisible()
    stopped: list[bool] = []
    page.stop_requested.connect(lambda: stopped.append(True))
    page.detail.stop_button.click()
    assert stopped == [True]


def _radio(number: int, folder: Path, **changes: Any) -> dict[str, Any]:
    """A recording beside another copy of the song: the song before it at its start."""

    found = {
        "start": 12.0,
        "end": 0.0,
        "start_reason": "previous_song",
        "confidence": "check",
        "offer": "compare",
        "other_copy": str(folder / "Other.flac"),
    }
    return _finding(number, folder, **{**found, **changes})


def test_a_song_with_another_copy_is_trimmed_only_when_it_is_chosen(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    songs = [_radio(1, tmp_path), _finding(2, tmp_path), _radio(3, tmp_path)]
    desk = open_page(songs, trim_runs=[_run(TRIM_RUN, "failed")])
    page = desk.page
    # The first song is selected when the page opens, and the two copies come first.
    assert _selected(page) == ["Song 1"]
    assert _cells(page, 0)[1] == "12.0 s · maybe another song"
    assert _cells(page, 0)[5] == "Compare first"
    words = page.detail.copy_text.text()
    assert "Other.flac" in words and "can't tell which of the two is complete" in words
    anyway = page.detail.anyway
    assert anyway.isVisible() and not anyway.isChecked()
    assert anyway.text() == "Trim this file anyway"
    assert not page.trim_button.isEnabled()
    assert "Trim this file anyway" in page.trim_button.toolTip()
    asked: list[Any] = []
    page.library_requested.connect(lambda paths, label: asked.append((paths, label)))
    page.duplicates_requested.connect(lambda: asked.append("duplicates"))
    page.detail.copies_button.click()
    page.detail.duplicates_button.click()
    both = (Path(songs[0]["path"]), tmp_path / "Other.flac")
    assert asked == [(both, "Invented - Song 1"), "duplicates"]
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim selected…"
    assert "2 selected songs have another copy" in page.trim_button.toolTip()

    # The person chooses one of them.
    page.songs.selectRow(0)
    anyway.click()
    assert page.trim_button.isEnabled()
    assert _cells(page, 0)[5] == "Trim anyway"
    page.songs.selectRow(2)
    assert not anyway.isChecked() and not page.trim_button.isEnabled()
    page.songs.selectRow(0)
    assert anyway.isChecked()
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim 2 selected…"
    page.trim_button.click()
    qtbot.waitUntil(lambda: bool(desk.trimmer.trims))
    assert [request["path"] for request in desk.trimmer.previews[0]] == [
        songs[0]["path"],
        songs[1]["path"],
    ]
    assert "One of them is Check it yourself: listen before you trim." in desk.asked[0].summary
    assert [(row.field, row.before, row.after) for row in desk.asked[0].rows[:2]] == [
        ("Length", "2:00.0", "1:48.0"),
        ("Start", "12.0 s, maybe of the previous song", "removed"),
    ]


def test_all_the_sure_ones_are_silence(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """The filter and Select all: no song with another song at an end is among them, also not one
    that was chosen before."""

    songs = [
        _radio(1, tmp_path),
        _finding(2, tmp_path),
        _finding(3, tmp_path, end_reason="next_song", confidence="check"),
        _finding(4, tmp_path, confidence="likely"),
        _finding(5, tmp_path, start=4.0),
    ]
    desk = open_page(songs)
    desk.answers.append(False)
    page = desk.page
    page.detail.anyway.click()
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim 5 selected…"
    page.sure.setCurrentIndex(page.sure.findData("sure"))
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 2 and _idle(page))
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: bool(desk.asked))
    assert "yourself" not in desk.asked[0].summary
    assert [request["path"] for request in desk.trimmer.previews[0]] == [
        songs[1]["path"],
        songs[4]["path"],
    ]
    assert {
        request[f"{side}_reason"]
        for request in desk.trimmer.previews[0]
        for side in ("start", "end")
    } == {"silence", None}


def test_a_file_that_is_only_to_be_compared_cannot_be_trimmed(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    sentence = (
        "This file starts with about 12 s of something else and ends about 12 s early. The other "
        "copy is complete."
    )
    item = _finding(
        1,
        tmp_path,
        end=0.0,
        offer="compare",
        confidence="check",
        other_copy=str(tmp_path / "Other.flac"),
        reasons=[sentence, "The extra part holds speech: nothing is cut."],
    )
    page = open_page([item, _finding(2, tmp_path)]).page
    assert _cells(page, 0)[1:3] == ("—", "—") and _cells(page, 0)[5] == "Compare first"
    words = page.detail.copy_text.text()
    assert "Other.flac" in words and sentence in words and "can't tell" not in words
    assert page.detail.copies_button.isVisible() and not page.detail.anyway.isVisible()
    assert not page.trim_button.isEnabled()
    # What cannot be ticked is not offered.
    assert "Trim this file anyway" not in page.trim_button.toolTip()
    assert "compare" in page.trim_button.toolTip()
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim selected…" and page.trim_button.isEnabled()
    assert page.reason.findData("compare") > 0
    # Kept reasons that can't be read leave the copy's name.
    nowhere: dict[Side, float | None] = {"start": None, "end": None}
    page.detail.show_finding({**item, "reasons": []}, nowhere, {"start": False, "end": False})
    assert page.detail.copy_text.text() == "Another copy is in your library: Other.flac."


@pytest.mark.parametrize("state", ["dismissed", "trimmed"])
def test_only_a_song_to_decide_can_be_chosen(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path, state: str
) -> None:
    page = open_page([_radio(1, tmp_path, state=state)]).page
    page.shown.setCurrentIndex(page.shown.findData(state))
    qtbot.waitUntil(lambda: _idle(page) and page.songs.model().rowCount() == 1)
    assert page.detail.copy_offer.isVisible() and not page.detail.anyway.isVisible()


def test_a_choice_and_a_moved_cut_end_with_the_file_they_were_made_for(tmp_path: Path) -> None:
    item = _radio(1, tmp_path)
    cuts = CutBook()
    assert cuts.request(item) is None and cuts.kept_seconds(item) == 108.0
    cuts.choose(item, True)
    cuts.move(item, "start", 13.0)
    assert cuts.request(item) == {**item["request"], "keep_from": 13 * RATE}
    changed = {**item, "request": {**item["request"], "modified_time_ns": 9}}
    assert cuts.request(changed) is None and not cuts.moved(changed, "start")
    cuts.choose(item, False)
    assert cuts.request(item) is None


def test_an_odd_song_is_listed_with_its_reason_beside_the_others(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    said = "What was kept about this song can't be read. Look for songs to trim again."
    odd = _finding(
        2,
        tmp_path,
        end=0.0,
        title=None,
        artist="<b>Odd</b>",
        path="   ",
        offer="trim",
        confidence="check",
        length_seconds=0.0,
        kept_seconds=0.0,
        reasons=[said],
        problem=said,
    )
    strange = _finding(
        3, tmp_path, title="<i>%s</i>\n{0}" + "\U0001f3b5" * 2_000, artist="\u202eback"
    )
    strange["confidence"], strange["confidence_label"] = "certain", "Certain"
    desk = open_page([_finding(1, tmp_path), odd, strange])
    page = desk.page
    assert page.songs.model().rowCount() == 3
    for row in range(3):
        page.songs.selectRow(row)
        qtbot.waitUntil(lambda: _idle(page))
        assert page.detail.reasons.isVisible()
        page.grab()
    assert _cells(page, 1)[1:4] == ("—", "—", "—")
    page.songs.selectRow(1)
    assert said in page.detail.reasons.text()
    assert not page.trim_button.isEnabled() and page.dismiss_button.isEnabled()
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim 2 selected…"


def test_trimming_shows_the_preview_asks_and_can_be_undone(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 1,
        "results": [{"state": "REPAIRED"}],
    }
    songs = [
        _finding(
            1,
            tmp_path,
            start=12.5,
            end=0.0,
            start_reason="previous_song",
            overlap_start_seconds=3.2,
        ),
        _finding(2, tmp_path),
        _finding(3, tmp_path, end=0.0),
    ]
    desk = open_page(
        songs,
        trim_runs=[
            _run(TRIM_RUN, "running", progress={"done": 0, "total": 1, "percent": 0}),
            _run(TRIM_RUN, "completed", result=result),
        ],
    )
    page, trimmer = desk.page, desk.trimmer
    trimmer.refuse["Synthetic 2.mp3"] = "The file has changed. Look again first."
    page.songs.selectAll()
    assert page.trim_button.text() == "Trim 2 selected…"
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    # Keep the polled run active until the window's in-progress state has been observed.
    desk.service.allow_trim_finish = Event()
    try:
        page.trim_button.click()
        qtbot.waitUntil(lambda: bool(trimmer.trims) and page.writing)

        # The song with nothing to cut is never asked for.
        assert [Path(request["path"]).name for request in trimmer.previews[0]] == [
            "Synthetic 1.mp3",
            "Synthetic 2.mp3",
        ]
        spec = desk.asked[0]
        assert spec.title == "Trim 1 song?" and spec.button_label == "Trim 1 song"
        assert spec.problems == ("Synthetic 2.mp3: The file has changed. Look again first.",)
        assert [(row.field, row.before, row.after) for row in spec.rows] == [
            ("Length", "2:00.0", "1:47.5"),
            (
                "Start",
                "12.5 s, maybe of the previous song",
                "removed, and 3.2 s of it may be this song's own start",
            ),
        ]
        assert trimmer.trims == [(trimmer.previews[0], CONFIRMATION)]
        assert page.writing
        assert not page.trim_button.isEnabled()
    finally:
        desk.service.allow_trim_finish.set()

    qtbot.waitUntil(lambda: page.undo_button.isVisible(), timeout=10_000)
    assert page.status.text() == "1 song trimmed. 1 left out."
    assert wrote == [True] and not page.writing
    qtbot.waitUntil(lambda: _idle(page) and page.undo_button.isEnabled())
    page.undo_button.click()
    qtbot.waitUntil(lambda: page.status.text() == "1 song has its original file back.")
    assert trimmer.undone == [JOURNAL_RUN] and wrote == [True, True]
    assert not page.undo_button.isVisible()


def test_a_moved_cut_is_the_one_that_is_trimmed(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    item = _finding(
        1, tmp_path, end_reason="next_song", overlap_end_seconds=2.0, confidence="check"
    )
    desk = open_page([item])
    desk.answers.append(False)
    edge = desk.page.detail.edges["end"]
    edge.waveform.setValue(9_500)
    desk.page.trim_button.click()
    qtbot.waitUntil(lambda: bool(desk.asked))
    assert desk.trimmer.previews[0] == [{**item["request"], "keep_to": 95 * RATE}]
    # How much of the song lies under the other one is known for BeatNeat's own cut only.
    assert desk.asked[0].rows[1].after == "removed"
    assert desk.page.status.text() == "Nothing was trimmed." and not desk.trimmer.trims


def test_a_cut_moved_to_the_very_end_is_no_cut(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    page = open_page([_finding(1, tmp_path)]).page
    assert page.trim_button.isEnabled()
    page.detail.edges["end"].waveform.setValue(12_000)
    assert not page.trim_button.isEnabled()


def test_songs_the_trim_tool_refuses_are_named_and_nothing_is_asked(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page([_finding(1, tmp_path)])
    desk.trimmer.refuse["Synthetic 1.mp3"] = "This MP3 cannot be cut without re-encoding."
    desk.page.trim_button.click()
    qtbot.waitUntil(
        lambda: (
            desk.page.status.text()
            == "Nothing was trimmed. This MP3 cannot be cut without re-encoding."
        )
    )
    assert not desk.asked and not desk.trimmer.trims


def test_a_trim_that_fails_says_why_and_offers_no_undo(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 0,
        "results": [{"state": "FAILED", "error": "The folder is full."}],
    }
    desk = open_page(
        [_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "completed", result=result)]
    )
    desk.page.trim_button.click()
    qtbot.waitUntil(
        lambda: (
            desk.page.status.text()
            == "1 could not be trimmed and stayed as it was: The folder is full."
        )
    )
    assert not desk.page.undo_button.isVisible()
    # A confirmation is good for one trim: another try asks for a preview again.
    desk.answers.append(False)
    qtbot.waitUntil(lambda: desk.page.trim_button.isEnabled() and _idle(desk.page))
    desk.page.trim_button.click()
    qtbot.waitUntil(lambda: len(desk.asked) == 2)
    assert len(desk.trimmer.previews) == 2 and len(desk.trimmer.trims) == 1


def test_dismissed_songs_leave_the_list_and_can_come_back(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page([_finding(1, tmp_path), _finding(2, tmp_path)])
    page = desk.page
    page.dismiss_button.click()
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 1)
    assert page.status.text() == "1 song dismissed."
    page.shown.setCurrentIndex(page.shown.findData("dismissed"))
    qtbot.waitUntil(lambda: _idle(page) and _cells(page, 0)[0] == "Invented - Song 1")
    assert page.dismiss_button.text() == "Bring back" and not page.trim_button.isEnabled()
    page.dismiss_button.click()
    qtbot.waitUntil(lambda: page.list_pages.currentWidget() is page.empty)
    assert page.status.text() == "1 song back."
    assert page.empty.text() == "You have dismissed no songs."


def test_choosing_the_next_song_stops_reading_the_last_one(qtbot: Any, tmp_path: Path) -> None:
    service = _Service([_finding(1, tmp_path), _finding(2, tmp_path)])
    started, stopped = Event(), Event()

    def levels(path: Path, _ffmpeg: str | None, cancelled: Callable[[], bool]) -> list[float]:
        if path.name == "Synthetic 1.mp3":
            started.set()
            while not cancelled():
                stopped.wait(0.005)
            stopped.set()
            raise ValueError("The sound of this file could not be read.")
        return [-20.0] * 12_000

    page = AudioTrimPage(lambda: service, levels=levels)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.show()
    page.open_selection((), UserSettings(), selection_count=0)
    qtbot.waitUntil(started.is_set)
    page.songs.selectRow(1)
    qtbot.waitUntil(stopped.is_set)
    edge = page.detail.edges["end"]
    qtbot.waitUntil(lambda: edge.waveform.cut is not None)
    assert page.detail.title.text() == "Invented - Song 2" and edge.waveform.message == ""
    page.shutdown()


def test_the_line_is_a_slider_to_a_screen_reader(qtbot: Any) -> None:
    wave = TrimWaveform("start")
    qtbot.addWidget(wave)
    wave.show_part(WaveformPart(0.0, [-20.0] * 3_000), 12.35)
    assert wave.accessibleName() == "Cut at the start"
    assert wave.accessibleDescription().startswith("At 0:12.35.")
    assert (wave.minimum(), wave.value(), wave.maximum()) == (0, 1_235, 3_000)
    wave.show_part(WaveformPart(0.0, [-20.0] * 3_000), None)
    assert not wave.isEnabled() and wave.accessibleDescription() == "Nothing is cut here."


def test_the_cuts_keep_their_exact_samples_until_they_are_moved(tmp_path: Path) -> None:
    item = _finding(1, tmp_path)
    item["request"]["keep_to"] = 100 * RATE + 7
    cuts = CutBook()
    assert cuts.request(item) == item["request"]
    cuts.move(item, "end", 99.0)
    assert cuts.request(item) == {**item["request"], "keep_to": 99 * RATE}
    cuts.reset(item, "end")
    assert cuts.request(item) == item["request"]


def test_the_real_trimmer_uses_the_operations_of_the_trim_tool() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def call(operation: str, arguments: dict[str, Any], **_extra: Any) -> dict[str, Any]:
        calls.append((operation, arguments))
        return {}

    service = SimpleNamespace(
        derived_writes_allowed=lambda: True,
        invoke=call,
        submit_operation_run=call,
        resume_operation_run=call,
        operation_runs=SimpleNamespace(background=False),
    )
    trimmer = ServiceTrimmer(service)  # type: ignore[arg-type]
    request = {"path": "Synthetic.mp3"}
    trimmer.preview([request])
    trimmer.trim([request], CONFIRMATION)
    trimmer.trim([request], CONFIRMATION, TRIM_RUN)
    trimmer.undo([TRIM_RUN, JOURNAL_RUN])
    assert calls == [
        ("audio.trim.preview", {"requests": [request]}),
        ("audio.trim.execute", {"requests": [request], "confirmation_id": CONFIRMATION}),
        (TRIM_RUN, {"requests": [request], "confirmation_id": CONFIRMATION}),
        ("audio.trim.undo", {"run_id": TRIM_RUN}),
        ("audio.trim.undo", {"run_id": JOURNAL_RUN}),
    ]


def test_the_songs_list_supports_more_than_one_song(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    page = open_page([_finding(number, tmp_path) for number in range(1, 4)]).page
    selection = page.songs.selectionModel()
    flags = QItemSelectionModel.SelectionFlag
    selection.select(page.songs.model().index(2, 0), flags.Select | flags.Rows)
    assert page.trim_button.text() == "Trim 2 selected…"


def test_starting_over_discards_the_paused_look_first(
    open_page: Callable[..., _Desk], qtbot: Any
) -> None:
    desk = open_page(
        [],
        last_run=_run(FIND_RUN, "paused", controls={"resume": True, "cancel": True}),
        find_runs=[_run(FIND_RUN, "completed", result={"read": 4, "found": 0})],
    )
    with answer_with(start="start_over"):
        desk.page.find_button.click()
    qtbot.waitUntil(lambda: desk.page.status.text().startswith("4 files read"))
    names = [name for name, _arguments in desk.service.calls]
    assert names.index("cancel") < names.index("audio.trim.find")


def test_cancel_asks_first_and_ends_the_look(open_page: Callable[..., _Desk], qtbot: Any) -> None:
    desk = open_page(
        [], last_run=_run(FIND_RUN, "paused", controls={"resume": True, "cancel": True})
    )
    with answer_with(cancel=False):
        desk.page.cancel_button.click()
    assert "cancel" not in [name for name, _arguments in desk.service.calls]
    with answer_with(cancel=True):
        desk.page.cancel_button.click()
    qtbot.waitUntil(lambda: not desk.page.run_controls.isVisible())
    assert ("cancel", {"run_id": FIND_RUN}) in desk.service.calls


def test_the_tool_opens_from_tools_finds_silence_and_plays_it(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole way with the real service: one invented song with silence at its end."""

    pytest.importorskip("numpy")
    ffmpeg = trim_songs.ffmpeg()
    music = tmp_path / "Music"
    music.mkdir()
    quiet = trim_songs.write_song(
        music / "Invented ending.flac",
        trim_songs.joined(trim_songs.faded(trim_songs.song(5, 12), end=1.0), trim_songs.silence(6)),
    )
    plain = trim_songs.write_song(
        music / "Invented song.flac", trim_songs.faded(trim_songs.song(6, 12), end=1.0)
    )
    data = tmp_path / "data"
    data.mkdir()
    sessions = create_session_factory(create_database(data / "inventory.sqlite3"))
    with sessions.begin() as session:
        for path in (quiet, plain):
            identity = path.stat()
            InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ready",
            )
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(update={"ffmpeg_executable": ffmpeg})
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    qtbot.waitUntil(lambda: "audio_trim" in window.tools_workspace.rows, timeout=20_000)
    window.tools_workspace.rows["audio_trim"].open_button.click()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, AudioTrimPage)
    assert has_help_topic(TOOLS_BY_KEY["audio_trim"].help_topic)
    assert window.guidance._topic_for(page.songs) == "trim-songs"
    qtbot.waitUntil(lambda: _idle(page), timeout=20_000)
    assert page.empty.text().startswith("No files read yet.")

    page.find_button.click()
    qtbot.waitUntil(lambda: not page._working() and _idle(page), timeout=60_000)
    assert page.songs.model().rowCount() == 1, (page.status.text(), page._run)
    assert page.status.text().startswith("2 files read, 1 song to look at.")
    # The page follows the run in memory; its row is written a moment later.
    qtbot.waitUntil(lambda: "audio_trim" in read_tool_states(sessions), timeout=10_000)
    assert read_tool_states(sessions)["audio_trim"].text == "Last run · just now"
    assert _cells(page, 0)[0] == "Invented ending.flac"
    edge = page.detail.edges["end"]
    qtbot.waitUntil(lambda: edge.waveform.cut is not None, timeout=20_000)
    assert edge.waveform.cut == pytest.approx(12.5, abs=0.05)

    played: list[tuple[Path, float, float]] = []
    monkeypatch.setattr(window._desktop_playback(), "play_part", lambda *part: played.append(part))
    edge.hear_removed.click()
    assert played[0][0] == quiet
    assert played[0][1:] == (pytest.approx(12.5, abs=0.05), pytest.approx(5.5, abs=0.05))
    window._show_playback_status("Playing Invented ending.flac", True)
    assert page.detail.playback.text() == "Playing Invented ending.flac"
    page.activity_button.click()
    assert window.navigation.currentRow() == Workspace.ACTIVITY


def test_a_paused_trim_goes_on_after_a_fresh_preview(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {"run_id": JOURNAL_RUN, "repaired_count": 2, "results": []}
    desk = open_page(
        [_finding(1, tmp_path), _finding(2, tmp_path)],
        trim_runs=[
            _run(TRIM_RUN, "paused", controls={"resume": True, "cancel": True}),
            _run(TRIM_RUN, "completed", result=result),
        ],
    )
    page, trimmer = desk.page, desk.trimmer
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled())
    assert page.status.text() == "Paused" and not page.trim_button.isEnabled()
    desk.answers.append(False)
    page.continue_button.click()
    qtbot.waitUntil(lambda: len(desk.asked) == 2 and _idle(page))
    assert page.status.text() == "Paused" and page.continue_button.isEnabled()
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.status.text() == "2 songs trimmed.")
    assert trimmer.resumed == ["", TRIM_RUN]
    assert trimmer.previews[0] == trimmer.previews[1] == trimmer.previews[2]


def test_the_songs_trimmed_before_a_pause_are_not_left_out(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    first = {"run_id": JOURNAL_RUN, "repaired_count": 2, "results": []}
    second = {"run_id": "e" * 32, "repaired_count": 1, "results": []}
    desk = open_page(
        [_finding(number, tmp_path) for number in (1, 2, 3, 4)],
        trim_runs=[
            _run(TRIM_RUN, "paused", controls={"resume": True}, result=first),
            _run(
                TRIM_RUN,
                "completed",
                result=second,
                segments=[{"segment": 1, "result": first}, {"segment": 2, "result": second}],
            ),
        ],
    )
    page, trimmer = desk.page, desk.trimmer
    trimmer.refuse["Synthetic 4.mp3"] = "It is read-only."
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled())
    trimmer.trimmed = {"Synthetic 1.mp3", "Synthetic 2.mp3"}
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    assert page.status.text() == "3 songs trimmed. 1 left out."


def test_a_trim_that_was_refused_says_why_when_no_song_changed(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """What changed is named with the real service (``test_audio_trim_end_to_end``)."""

    error = {"message": "The backup folder has no room for the originals.", "error": "refused"}
    desk = open_page([_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "refused", error=error)])
    page = desk.page
    page.trim_button.click()
    qtbot.waitUntil(lambda: len(desk.trimmer.previews) == 2 and _idle(page))
    assert page.status.text() == (
        "Nothing was trimmed. The backup folder has no room for the originals."
    )
    assert not page.stopped.isVisible() and not page.undo_button.isVisible()


def test_a_refused_continue_says_what_was_trimmed_before_the_pause(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    first = {"run_id": JOURNAL_RUN, "repaired_count": 2, "results": []}
    error = {"message": "The confirmation does not match.", "error": "refused"}
    began = "2026-12-18T10:00:00+00:00"
    desk = open_page(
        [_finding(number, tmp_path) for number in (1, 2, 3)],
        trim_runs=[
            _run(TRIM_RUN, "paused", controls={"resume": True}, result=first),
            _run(
                TRIM_RUN,
                "failed",
                error=error,
                started_at=began,
                segments=[{"segment": 1, "result": first}],
            ),
        ],
    )
    page, trimmer = desk.page, desk.trimmer
    wrote: list[bool] = []
    page.wrote.connect(lambda: wrote.append(True))
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled())
    desk.service.journal[:] = [_entry("REPAIRED"), _entry("REPAIRED")]
    trimmer.trimmed = {"Synthetic 1.mp3", "Synthetic 2.mp3"}
    real = page._confirm

    def meddle(*arguments: Any) -> bool:
        trimmer.refuse["Synthetic 3.mp3"] = "The file changed."
        return real(*arguments)

    page._confirm = meddle
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.stopped.isVisible() and _idle(page))
    assert page.status.text() == "The trim stopped. Synthetic 3.mp3: The file changed."
    assert page.stopped_text.text() == (
        "2 songs were trimmed, and no other was changed. Undo is in Activity."
    )
    assert page.undo_button.isVisible() and wrote == [True]


def test_an_error_is_shown_though_the_journal_cannot_be_read(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = {"message": "(sqlite3.OperationalError) disk I/O error\n[SQL: UPDATE]"}
    desk = open_page([_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "failed", error=error)])

    def broken(**_arguments: Any) -> dict[str, Any]:
        raise ValueError("The journal cannot be read.")

    monkeypatch.setattr(desk.service, "lossless_repairs_journal", broken)
    desk.page.trim_button.click()
    qtbot.waitUntil(lambda: "stopped" in desk.page.status.text() and _idle(desk.page))
    assert desk.page.status.text() == "The trim stopped. Disk I/O error."


# -- after the program was killed ------------------------------------------------------------------


def _entry(state: str, at: str = "2026-12-18T10:05:00+00:00", kind: str = "edge_trim") -> Any:
    return {
        "id": "f" * 32,
        "scope": "Synthetic.mp3",
        "state": state,
        "message": "",
        "started_at": at,
        "started": {"kind": kind},
        "outcome": {},
    }


def test_a_trim_that_was_stopped_is_said_on_the_next_visit(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page(
        [_finding(1, tmp_path)],
        last_trim=_run(TRIM_RUN, "interrupted", started_at="2026-12-18T10:00:00+00:00"),
        journal=[
            _entry("REPAIRED"),
            _entry("FAILED"),
            _entry("REPAIRED"),
            _entry("REPAIRED", kind="duration_header"),
            _entry("REPAIRED", at="2026-12-17T10:00:00+00:00"),
        ],
    )
    page = desk.page
    assert page.stopped.isVisible()
    assert page.stopped_text.text() == (
        "The last trim was stopped before it was finished. 2 songs were trimmed, and no other was "
        "changed. Undo is in Activity."
    )
    asked: list[bool] = []
    page.activity_requested.connect(lambda: asked.append(True))
    page.activity_button.click()
    assert asked == [True]
    # It is said once.
    page.open_selection((), UserSettings(), selection_count=0)
    qtbot.waitUntil(lambda: _idle(page))
    assert not page.stopped.isVisible()


@pytest.mark.parametrize(
    ("status", "journal", "words"),
    [
        ("interrupted", [], "No song was trimmed and no file was changed."),
        ("paused", [_entry("REPAIRED")], "1 song was trimmed, and no other was changed."),
        (
            "interrupted",
            [_entry("UNDONE"), _entry("REPAIRED"), _entry("UNDO_FAILED")],
            "2 songs were trimmed, 1 song has its original back, and no other was changed.",
        ),
        # Undone since, or finished: nothing to say.
        ("interrupted", [_entry("UNDONE")], ""),
        ("completed", [_entry("REPAIRED")], ""),
    ],
)
def test_what_is_said_about_the_last_trim(
    open_page: Callable[..., _Desk], status: str, journal: list[Any], words: str
) -> None:
    page = open_page(
        [],
        last_trim=_run(TRIM_RUN, status, started_at="2026-12-18T10:00:00+00:00"),
        journal=journal,
    ).page
    assert page.stopped.isVisible() == bool(words)
    assert words in page.stopped_text.text()
    assert page.activity_button.isVisibleTo(page) == ("trimmed," in words)


_LATER = "Not finished. If no BeatNeat program is working on it now, each start looks at it again."
_AWAY = "The drive Z:\\ is not connected or does not answer."
_KEPT = "The original is in the backup folder: B:\\copies\\f\\Song.mp3"


@pytest.mark.parametrize(
    ("state", "outcome", "message", "words"),
    [
        ("STARTED", {}, "Trim of Song.mp3.", _LATER),
        ("STAGED", {"staged_path": "Z:\\.new.mp3"}, "The repaired file is written.", _LATER),
        ("ORIGINAL_RECOVERED", {}, "The original is in the backup folder.", _LATER),
        ("ORIGINAL_RECOVERED", {"problem": _AWAY}, f"{_AWAY} {_KEPT}", f"{_AWAY} {_KEPT}"),
        ("UNDO_FAILED", {"undo_began": True}, "The Undo began.", _LATER),
        (
            "UNDO_FAILED",
            {"undo_began": True, "problem": _AWAY},
            f"The Undo stopped. {_AWAY} {_KEPT}",
            f"The Undo stopped. {_AWAY} {_KEPT}",
        ),
        # Over, also when a person may ask for the Undo again: no start looks at these.
        ("UNDO_FAILED", {"problem": "The file changed."}, "The Undo stopped.", None),
        ("REPAIRED", {}, "", None),
        ("UNDONE", {}, "", None),
        ("FAILED", {"code": "interrupted"}, "The original is at its place.", None),
    ],
)
def test_an_open_trim_is_said_with_the_words_of_activity(
    open_page: Callable[..., _Desk],
    state: str,
    outcome: dict[str, Any],
    message: str,
    words: str | None,
) -> None:
    entry = {**_entry(state), "scope": "Z:/Music/Song.mp3", "message": message, "outcome": outcome}
    page = open_page([], journal=[entry]).page
    assert page.stopped.isVisible() == page.activity_button.isVisible() == (words is not None)
    assert page.stopped_text.text() == ("" if words is None else f"Song.mp3 · {words}")


def test_an_older_trim_that_is_open_is_no_part_of_a_refused_one(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """The refused trim changed nothing, whatever an older one left behind."""

    entry = _entry("ORIGINAL_RECOVERED", at="2026-12-17T10:00:00+00:00")
    error = {"message": "The backup folder is full.", "error": "refused"}
    refused = _run(TRIM_RUN, "refused", error=error, started_at="2026-12-18T10:00:00+00:00")
    desk = open_page([_finding(1, tmp_path)], journal=[entry], trim_runs=[refused])
    page = desk.page
    said = page.stopped_text.text()
    assert said == f"Synthetic.mp3 · {_LATER}"
    page.trim_button.click()
    qtbot.waitUntil(lambda: "Nothing" in page.status.text() and _idle(page))
    assert page.status.text() == "Nothing was trimmed. The backup folder is full."
    assert page.stopped.isVisible() and page.stopped_text.text() == said


@pytest.mark.parametrize(
    ("trimmed", "status"),
    [(2, "The trim stopped. It was cancelled."), (0, "Nothing was trimmed. It was cancelled.")],
)
def test_a_trim_that_lost_its_result_is_told_from_the_journal(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path, trimmed: int, status: str
) -> None:
    """Interrupted in the middle, then cancelled: the run has no result."""

    began = "2026-12-18T10:00:00+00:00"
    stopped = _run(TRIM_RUN, "interrupted", started_at=began, controls={"cancel": True})
    desk = open_page([_finding(number, tmp_path) for number in (1, 2, 3)], trim_runs=[stopped])
    page = desk.page
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.cancel_button.isEnabled() and _idle(page))
    assert page.status.text() == "Interrupted. Continue to go on where it stopped."
    desk.service.journal[:] = [_entry("REPAIRED")] * trimmed

    def cancelled(run_id: str) -> dict[str, Any]:
        return _run(run_id, "cancelled", started_at=began)

    desk.service.cancel_operation_run = cancelled  # type: ignore[method-assign]
    page._send_cancel()
    qtbot.waitUntil(lambda: page.status.text() == status and _idle(page))
    assert page.stopped.isVisible() == bool(trimmed)
    if trimmed:
        assert page.stopped_text.text() == (
            "2 songs were trimmed, and no other was changed. Undo is in Activity."
        )


def test_several_open_trims_are_named_and_the_rest_is_counted(
    open_page: Callable[..., _Desk], monkeypatch: pytest.MonkeyPatch
) -> None:
    said = [f"Song {number}.mp3 · {_LATER}" for number in range(5)]
    told = {"run_id": "", "trimmed": 0, "back": 0, "half": 0, "open": said}
    monkeypatch.setattr(audio_trim_page, "unfinished_trims", lambda _service, _run: told)
    page = open_page([]).page
    assert page.stopped_text.text().splitlines() == [*said[:3], "2 more are in Activity."]
    assert page.activity_button.isVisible()
    # While a trim runs, its song is between two steps on purpose.
    page = open_page([], last_trim=_run(TRIM_RUN, "running")).page
    assert not page.stopped.isVisible()


def test_tab_leaves_the_list_and_reaches_what_is_below_in_order(
    open_page: Callable[..., _Desk], tmp_path: Path
) -> None:
    page = open_page([_finding(number, tmp_path) for number in (1, 2, 3)]).page
    page.activateWindow()
    page.songs.setFocus()
    seen: list[QWidget] = []
    while len(seen) < 30:
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        reached = QApplication.focusWidget()
        assert reached is not None
        if reached is page.back_button:
            break
        seen.append(reached)
    end = page.detail.edges["end"]
    # The part below the list can be scrolled with the keys, so it is a stop of its own.
    assert seen == [page.detail, end.waveform, end.hear_removed, end.hear_kept]
    for button in (page.again_button, page.dismiss_button, page.trim_button):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        assert QApplication.focusWidget() is button


def test_undo_after_a_pause_takes_every_part_of_the_trim_back(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """Each part of a trim that was paused has its own run in the journal."""

    later = "e" * 32
    first = {"run_id": JOURNAL_RUN, "repaired_count": 1, "results": [{"state": "REPAIRED"}]}
    second = {
        "run_id": later,
        "repaired_count": 1,
        "results": [{"state": "REPAIRED"}, {"state": "FAILED", "error": "It is in use."}],
    }
    songs = [_finding(number, tmp_path) for number in (1, 2, 3)]
    desk = open_page(
        songs,
        trim_runs=[
            _run(TRIM_RUN, "paused", controls={"resume": True}, result=first),
            _run(
                TRIM_RUN,
                "completed",
                result=second,
                segments=[{"segment": 1, "result": first}, {"segment": 2, "result": second}],
            ),
        ],
    )
    page, trimmer = desk.page, desk.trimmer
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.continue_button.isEnabled())
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    assert page.status.text() == (
        "2 songs trimmed. 1 could not be trimmed and stayed as it was: It is in use."
    )
    # A song whose trim failed has nothing to put back, and is not a problem.
    trimmer.undo_results = [{"state": "UNDONE"}, {"state": "FAILED"}, {"state": "UNDONE"}]
    page.undo_button.click()
    qtbot.waitUntil(lambda: page.status.text() == "2 songs have their original files back.")
    assert trimmer.undone == [later, JOURNAL_RUN]
    assert not page.undo_button.isVisible()


def test_an_undo_that_fails_says_why_and_can_be_tried_again(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {"run_id": JOURNAL_RUN, "repaired_count": 1, "results": [{"state": "REPAIRED"}]}
    desk = open_page(
        [_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "completed", result=result)]
    )
    page, trimmer = desk.page, desk.trimmer
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    trimmer.undo_results = [{"state": "UNDO_FAILED", "error": "The song is open elsewhere."}]
    page.undo_button.click()
    qtbot.waitUntil(lambda: "could not be put back" in page.status.text())
    assert "The song is open elsewhere." in page.status.text()
    assert "0 songs" not in page.status.text()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and page.undo_button.isEnabled())


def test_a_trim_that_stays_open_is_told_until_its_undo(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """The reason is said once, and the line goes with the trim."""

    why = "Another file is at Z:\\Song.mp3 now, so the original could not go back."
    result = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 0,
        "results": [{"state": "ORIGINAL_RECOVERED", "error": why}],
    }
    desk = open_page(
        [_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "completed", result=result)]
    )
    page = desk.page
    desk.service.journal[:] = [
        {**_entry("ORIGINAL_RECOVERED"), "message": why, "outcome": {"problem": why}}
    ]
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    assert page.status.text() == "1 song is not finished yet."
    assert page.stopped_text.text() == f"Synthetic.mp3 · {why}"

    # The Undo found the original at its place.
    desk.trimmer.undo_results = [{"state": "FAILED", "resumed": True}]
    desk.service.journal[:] = [_entry("FAILED")]
    page.undo_button.click()
    qtbot.waitUntil(lambda: page.status.text() == "1 song has its original file back.")
    qtbot.waitUntil(lambda: _idle(page) and not page.stopped.isVisible())
    assert not page.undo_button.isVisible()


def test_songs_undone_in_activity_are_counted_when_one_comes_back(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {
        "run_id": JOURNAL_RUN,
        "repaired_count": 3,
        "results": [{"state": "REPAIRED"}] * 3,
    }
    songs = [_finding(number, tmp_path) for number in (1, 2, 3)]
    desk = open_page(songs, trim_runs=[_run(TRIM_RUN, "completed", result=result)])
    page = desk.page
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    read = len(desk.service.calls)

    def come_back(*states: str) -> str:
        desk.service.journal[:] = [_entry(state) for state in states]
        page.hide()
        page.show()
        qtbot.waitUntil(lambda: _idle(page))
        return page.status.text()

    assert come_back("REPAIRED", "REPAIRED", "REPAIRED") == "3 songs trimmed."
    # The list is read again too: an undone song can be trimmed once more.
    assert len(desk.service.calls) > read
    assert come_back("UNDONE", "REPAIRED", "REPAIRED") == (
        "1 song has its original file back. 2 songs are still trimmed."
    )
    assert page.undo_button.isVisible()
    # What was said since stays, as long as no other song is undone.
    page.status.setText("Something else.")
    assert come_back("UNDONE", "REPAIRED", "REPAIRED") == "Something else."
    assert come_back("UNDONE", "UNDONE", "UNDONE") == "3 songs have their original files back."
    assert not page.undo_button.isVisible()


_LOCKED = {"error": "Another program keeps the library locked."}


def test_a_song_the_library_could_not_follow_is_said(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    """The file is right, but the list has the old one until its folder is scanned."""

    results = [
        {"state": "REPAIRED", "registration": {"inventory": "updated"}},
        {"state": "REPAIRED", "registration": _LOCKED},
    ]
    result = {"run_id": JOURNAL_RUN, "repaired_count": 2, "results": results}
    desk = open_page(
        [_finding(1, tmp_path)], trim_runs=[_run(TRIM_RUN, "completed", result=result)]
    )
    page = desk.page
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and _idle(page))
    assert page.status.text() == (
        "2 songs trimmed. The Library could not be updated for 1 song: scan its folder."
    )
    desk.trimmer.undo_results = [
        {"state": "UNDONE", "registration": _LOCKED},
        {"state": "UNDONE", "registration": {"inventory": "scanned", "scan": "It is in use."}},
    ]
    page.undo_button.click()
    qtbot.waitUntil(lambda: "back." in page.status.text())
    assert page.status.text() == (
        "2 songs have their original files back. The Library could not be updated for 2 songs: "
        "scan their folders."
    )


def test_the_confirmation_says_what_else_a_trim_changes(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    desk = open_page([_finding(1, tmp_path), _finding(2, tmp_path)])
    desk.answers.append(False)
    desk.trimmer.facts = {
        "plan": {
            "tag_changes": [
                {"name": "ReplayGain", "action": "removed", "reason": "Old.", "value": None},
                {"name": "Length", "action": "set", "reason": "New.", "value": "100000 ms"},
            ]
        },
        "header_ignored": {
            "silence_before_ms": 20.0,
            "old_audio_before_ms": 25.5,
            "old_audio_after_ms": 12.0,
        },
        "library_note": "Its proposal in Review was made from the old audio.",
    }
    page = desk.page
    page.songs.selectAll()
    page.trim_button.click()
    qtbot.waitUntil(lambda: bool(desk.asked))
    spec = desk.asked[0]
    assert [(row.field, row.before, row.after) for row in spec.rows[:5]] == [
        ("Length", "2:00.0", "1:40.0"),
        ("End", "20.0 s of silence", "removed"),
        ("ReplayGain", None, "removed"),
        ("Length", None, "set to the new length"),
        ("Review", None, "Its proposal in Review was made from the old audio."),
    ]
    assert spec.rows[2].tooltip == "Old."
    assert spec.unchanged == ("all other tags", "cover art", "file names")
    assert "without gapless playback" in spec.summary
    assert "up to 0.05 s more at the start and 0.01 s more at the end" in spec.summary


def test_a_look_paused_before_a_trim_can_still_go_on_after_it(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    result = {"run_id": JOURNAL_RUN, "repaired_count": 1, "results": []}
    desk = open_page(
        [_finding(1, tmp_path)],
        last_run=_run(FIND_RUN, "paused", controls={"resume": True, "cancel": True}),
        trim_runs=[_run(TRIM_RUN, "completed", result=result)],
    )
    page = desk.page
    page.trim_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible())
    qtbot.waitUntil(lambda: page.continue_button.isVisible() and page.continue_button.isEnabled())
    assert page.status.text() == "1 song trimmed."
    assert page._run["run_id"] == FIND_RUN


def test_the_trimmed_songs_still_say_what_went(
    open_page: Callable[..., _Desk], qtbot: Any, tmp_path: Path
) -> None:
    # The file has changed, so there is no request any more.
    page = open_page([{**_finding(1, tmp_path), "state": "trimmed", "request": None}]).page
    page.shown.setCurrentIndex(page.shown.findData("trimmed"))
    qtbot.waitUntil(lambda: page.songs.model().rowCount() == 1)
    assert _cells(page, 0)[2:4] == ("20.0 s · silence", "2:00.0 → 1:40.0")
    assert not page.trim_button.isEnabled() and not page.dismiss_button.isVisible()

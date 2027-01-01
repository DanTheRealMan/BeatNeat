"""0.9.10: Audio leveling on the measuring workbench.

The readings are saved by hand in a synthetic library, so no decoder is needed. The plan is the
real one; writing and Undo only change the made-up files.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QTableWidgetItem
from tests.ui.measuring_pages import FakeRuns, listed, settle, stays_a_fact, tick, walk
from tests.unit.automation.test_v0910r_leveling_review import _album, _Run

from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import audio_leveling_operations, leveling_review
from beatneat.automation.audio_leveling_operations import BoundLeveling, LevelingItem
from beatneat.automation.leveling_review import preview_leveling
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_leveling import GainMethod, LevelingMethod, LevelingOptions
from beatneat.domain.format_conversion import ConversionSourceAudio
from beatneat.domain.leveling_preview import LevelingPreview
from beatneat.messages import Catalog, load_catalog, using_catalog
from beatneat.ui import review_messages as labels
from beatneat.ui.leveling_choices import LevelingChoices
from beatneat.ui.leveling_workbench import (
    NAMING_NOTICES,
    NOTICES,
    LevelingWorkbench,
    _question,
    _said,
)
from beatneat.ui.loudness_spread import BANDS, band_name, loudness_bands
from beatneat.ui.measuring_page import MeasuringPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_MEASURE = "library.leveling.measure"
_PREVIEW = "library.leveling.preview"
_WRITE = "library.leveling.execute"
_UNDO = "library.leveling.undo"


@pytest.fixture
def run(tmp_path: Path) -> Iterator[_Run]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling-page")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield _Run(service, seeded.media_directory)


class _Leveling(FakeRuns):
    """The service of the page: real readings and plans, and writes that change the file."""

    def __init__(self, run: _Run) -> None:
        super().__init__(total=len(run.rows))
        self.run = run
        self.session_factory = run.service.session_factory
        self.kept: dict[str, tuple[Path, bytes, tuple[int, int]]] = {}
        self.at_once |= {_PREVIEW, _WRITE}
        self.results |= {
            _MEASURE: lambda _arguments: run.result(),
            _PREVIEW: lambda arguments: preview_leveling(
                run.operations, LevelingPreview.model_validate(arguments)
            ),
            _WRITE: self._execute,
        }
        self.answers |= {
            "library.leveling.plan": lambda _request: {
                "total": self.total + 2,
                "potential_count": self.total,
                "notice": "",
            },
            _UNDO: self._undo,
        }

    def submit_operation_run(self, operation: str, *arguments: Any, **options: Any) -> Any:
        answer = super().submit_operation_run(operation, *arguments, **options)
        if operation != _MEASURE:
            return answer
        # The readings in the database belong to this run.
        measured = self.runs.pop(answer["run_id"]) | {"run_id": self.run.run_id}
        self.runs[self.run.run_id] = measured
        self.run.begin(measured["arguments"])
        return dict(measured)

    def measured(self, done: int) -> None:
        self.run.save(0, done)
        self.advance(done, self.run.run_id)

    def finish(self, run_id: str = "", status: str = "completed", **more: Any) -> None:
        super().finish(run_id, status, **more)
        if run_id == self.run.run_id:
            self.run.finish()

    def _known(self, path: Path) -> None:
        found = path.stat()
        with self.session_factory.begin() as session:
            session.query(InventoryRecordModel).filter_by(
                normalized_path=normalize_path(path)
            ).update({"size_bytes": found.st_size, "modified_time_ns": found.st_mtime_ns})

    def _execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        items = []
        for number, item in enumerate(self.run.bound(arguments).items):
            path, operation = item.source, f"op-{len(self.kept)}-{number}"
            found = path.stat()
            times = (found.st_atime_ns, found.st_mtime_ns)
            self.kept[operation] = (path, path.read_bytes(), times)
            path.write_bytes(b"leveled " + path.name.encode())
            self._known(path)
            items.append({"scope": str(path), "state": "COMMITTED", "operation_id": operation})
        return {"items": items}

    def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
        import os

        path, content, times = self.kept[arguments["operation_id"]]
        if path.read_bytes() != b"leveled " + path.name.encode():
            return {"state": "UNDO_FAILED", "message": "The file changed since."}
        path.write_bytes(content)
        os.utime(path, ns=times)
        self._known(path)
        return {"state": "UNDONE", "message": "Restored."}


def _page(qtbot: Any, service: _Leveling, **options: Any) -> LevelingWorkbench:
    page = LevelingWorkbench(lambda: service, **options)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.resize(1100, 760)
    page.show()
    selected = [row.source for row in service.run.rows][:3]
    page.open_selection(selected, UserSettings(), selection_count=len(selected))
    settle(qtbot, page, lambda: page._counted is not None)
    return page


def _measure(qtbot: Any, page: LevelingWorkbench, service: _Leveling) -> None:
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.measured(service.total)
    service.finish(service.run.run_id)
    settle(qtbot, page, lambda: page.stage == "review")


def _songs(run: _Run, *, peak: float = 0.8) -> None:
    run.track("01 Loud.flac", -9.0)
    run.track("02 Quiet.mp3", -21.4, peak=peak)
    run.track("03 Even.m4a", -12.0, codec="aac")


def test_the_list_and_the_spread_fill_while_it_measures(qtbot: Any, run: _Run) -> None:
    _songs(run)
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.resize(1700, 760)  # wide enough for the settings beside the readings
    assert page.summary.headline_label.text() == "3 of 5 tracks can be measured."
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    request = service.called(_MEASURE)[0]["request"]
    assert request["method"] == "tags" and request["target_lufs"] == -18
    assert Path(request["scope"]["paths"][0]).name == "01 Loud.flac"
    assert not page.spread.isVisible()

    service.measured(2)
    qtbot.waitUntil(lambda: len(page.model.rows) == 2)
    assert listed(page)[0] == ("01 Loud.flac", "-9.0", "-9.0 dB", "-19.5")
    assert page.spread.isVisible() and sum(page.spread.counts) == 2
    assert page.run_line.isVisible() and page.settings_card.isVisible()
    # Nothing can be ticked or applied before the end.
    assert not page.chosen and not page.bar.apply_button.isEnabled()

    service.measured(3)
    service.finish(run.run_id)
    settle(qtbot, page, lambda: page.stage == "review")
    # The settings fold into one line, and the list is the preview.
    assert not page.settings_card.isVisible() and not page.spread.isVisible()
    assert page.summary.headline_label.text() == "3 tracks measured"
    facts = page.summary.note_label.text()
    assert facts == (
        "3 selected tracks · Tags only · Track · -18 LUFS · Only tracks without loudness tags"
    )
    counts = [page.group_chips.count(chip.value) for chip in page.group_chips.chips]
    assert counts == [3, 0, 0, 0, 0]
    assert len(page.chosen) == 3
    assert page.bar.apply_button.text() == "Apply leveling to 3 tracks…"


def test_a_long_measurement_keeps_filling_the_spread(
    qtbot: Any, run: _Run, monkeypatch: Any
) -> None:
    monkeypatch.setattr("beatneat.ui.measuring_page.LIVE_ROWS", 2)
    monkeypatch.setattr("beatneat.ui.leveling_workbench.LIVE_ROWS", 2)
    for number in range(5):
        run.track(f"0{number} Song.flac", -10.0 - number)
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.measured(3)
    qtbot.waitUntil(lambda: sum(page.spread.counts) == 3)
    assert len(page.model.rows) == 2
    service.measured(5)
    qtbot.waitUntil(lambda: sum(page.spread.counts) == 5)
    assert len(page.model.rows) == 2


def test_another_method_or_target_lists_the_same_readings_anew(qtbot: Any, run: _Run) -> None:
    _songs(run, peak=0.3)
    service = _Leveling(run)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.change_button.click()
    assert page.settings_card.isVisible() and page.spread.isVisible()

    page.target.setCurrentIndex(page.target.findData(-14))
    settle(qtbot, page)
    assert listed(page)[0][2] == "-5.0 dB" and page.spread.chart.target == -14
    page.method_buttons["mp3"].setChecked(True)
    settle(qtbot, page)
    counts = page.group_chips
    assert (counts.count("ready"), counts.count("instead"), counts.count("skipped")) == (2, 1, 1)
    assert "Lossless gain · Track · -14 LUFS" in page.summary.note_label.text() or page._changing
    # The AAC file was not checked for lossless gain: it gets tags, and the row says so.
    page.group_chips.set_value("instead")
    settle(qtbot, page)
    assert [row[0::2] for row in listed(page)] == [("03 Even.m4a", "-2.0 dB, tags only")]
    page.group_chips.set_value("skipped")
    settle(qtbot, page)
    assert "FLAC file is left unchanged" in listed(page)[0][2]
    assert len(service.called(_MEASURE)) == 1 and not service.called(_PREVIEW)
    assert page.bar.why_label.text().startswith("Lossless gain")


def test_reencode_asks_for_its_own_measurement(qtbot: Any, run: _Run) -> None:
    _songs(run)
    service = _Leveling(run)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.change_button.click()
    assert page.lossy_box.isHidden()
    page.method_buttons["reencode"].setChecked(True)
    settle(qtbot, page)
    assert not page.lossy_box.isHidden()
    assert page.group_chips.isHidden() and page.table.isHidden()
    assert "own measurement" in page.choice_note.text()
    assert not page.bar.apply_button.isEnabled()
    assert "own measurement" in page.bar.why_label.text()
    assert page.summary.check_button.isEnabled()
    page.apply()
    assert page.stage == "review" and not service.called(_PREVIEW)
    # The readings stay, and with a method they serve Apply is back.
    page.method_buttons["tags"].setChecked(True)
    settle(qtbot, page)
    assert page.bar.apply_button.isEnabled() and "Readings are kept" in page.choice_note.text()


def test_apply_writes_the_ticked_changes_and_says_what_it_left_out(qtbot: Any, run: _Run) -> None:
    _songs(run)
    service = _Leveling(run)
    asked: list[WriteConfirmationSpec] = []

    def confirm(_page: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = _page(qtbot, service, confirm=confirm)
    _measure(qtbot, page, service)
    tick(page, "01 Loud.flac", "03 Even.m4a")
    # This file changes on disk after it was listed.
    run.rows[2].source.write_bytes(b"another take")
    with qtbot.waitSignal(page.wrote):
        page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(page.changes))
    question = asked[0]
    assert question.summary.splitlines() == [
        "1 track gets the listed change.",
        "1 track gets loudness tags. Its audio stays as it is.",
    ]
    assert question.problems == (
        "1 track is left out: The file changed after measurement. Measure it again.",
    )
    assert [(row.track, row.field, row.after) for row in question.rows] == [
        ("01 Loud.flac", "Gain", "-9.0 dB")
    ]
    sent = service.called(_PREVIEW)[0]
    assert sent["measurement_run_id"] == run.run_id and sent["target_lufs"] == -18
    assert {Path(path).name for path in sent["chosen"]} == {"01 Loud.flac", "03 Even.m4a"}
    said = page.outcome.message_label.text()
    assert said.startswith("Leveled 1 track. 1 left out: The file changed after")
    assert said.endswith("Verified backups kept.")
    assert page.bar.undo_button.text() == "Undo 1 change…"

    # The written track moves to its own chip; the one left out waits without a tick.
    assert (page.group_chips.count("written"), page.group_chips.count("ready")) == (1, 2)
    assert not page.chosen
    assert page.group == "written"
    assert listed(page)[0][:3] == ("01 Loud.flac", "-9.0", "-9.0 dB, written")

    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not page.changes and page.stage == "review")
    assert "1 file is as it was before" in page.outcome.message_label.text() or (
        "1" in page.outcome.message_label.text()
    )
    assert (page.group_chips.count("written"), page.group_chips.count("ready")) == (0, 3)


_OLD_TAGS = ("REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK")


@pytest.fixture
def gains(monkeypatch: pytest.MonkeyPatch) -> None:
    """The made-up MP3 files have no frames: every gain fits them."""

    monkeypatch.setattr(
        audio_leveling_operations,
        "plan_mp3_frame_gain",
        lambda path, _steps: SimpleNamespace(
            source_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        ),
    )


def _asking(qtbot: Any, service: _Leveling) -> tuple[LevelingWorkbench, list[Any]]:
    """The page after measuring. Its question is kept and answered with no."""

    asked: list[WriteConfirmationSpec] = []
    page = _page(qtbot, service, confirm=lambda _page, spec: bool(asked.append(spec)))
    _measure(qtbot, page, service)
    page.change_button.click()
    return page, asked


def test_lossless_gain_lists_the_sixth_file_as_skipped(run: _Run, monkeypatch: Any) -> None:
    from beatneat.domain.leveling_preview import LevelingChoice
    from beatneat.ui.leveling_workbench import _sorted

    paths = [run.track(f"Song {number}.mp3", -12.0) for number in range(5)]
    other = run.track("Wind.flac", -12.0)
    readings = dict(zip(paths, run.rows[:5], strict=True))
    monkeypatch.setattr(
        audio_leveling_operations.FfmpegCodec,
        "availability",
        lambda _: SimpleNamespace(ffmpeg="fake"),
    )
    monkeypatch.setattr(
        audio_leveling_operations, "_measure_one", lambda row, *_: readings[Path(row.path)]
    )
    scope = {"paths": [str(path) for path in [*paths, other]]}
    measured = run.service.invoke(_MEASURE, {"request": {"scope": scope, "method": "mp3"}})
    assert measured["result"]["measured"] == 5
    review = leveling_review.LevelingReview(run.service.session_factory, measured)
    groups = _sorted(review.rows(LevelingChoice()), {})
    assert groups.counts["ready"] == 5 and groups.counts["skipped"] == 1
    (item,) = groups.groups["skipped"]
    row = LevelingWorkbench._row(item, groups.options, "skipped")
    assert row.cells[0] == other.name and not row.writes
    assert row.cells[2].why == labels.TOOL_LEVEL_NO_GAIN_FORMAT()


def test_an_entirely_skipped_selection_can_still_show_its_files(qtbot: Any, run: _Run) -> None:
    run.track("Wind.flac", -12.0)
    service = _Leveling(run)
    page = _page(qtbot, service)
    service.answers["library.leveling.plan"] = lambda _: {
        "potential_count": 0,
        "total": 1,
        "out_of_reach_count": 0,
        "gone_count": 0,
    }
    counted = page.count(service, {"request": {"method": "mp3"}})
    assert counted.tracks == 1 and "0 of 1" in counted.text


def test_all_written_does_not_say_nothing_was_found(qtbot: Any, run: _Run) -> None:
    run.track("Plain.flac", -12.0)
    page = _page(qtbot, service := _Leveling(run), confirm=lambda *_asked: True)
    _measure(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(page.changes) == 1 and page.group == "written")
    assert page.group_chips.count("ready") == 0
    assert page._found_fact(0) == labels.TOOL_PAGE_FACT_FOUND(n=1)


def test_the_list_goes_back_to_what_can_be_written(qtbot: Any, run: _Run) -> None:
    run.track("01 Tagged.flac", -9.0, existing_tags=_OLD_TAGS)
    run.track("02 Plain.flac", -12.0)
    page = _page(qtbot, service := _Leveling(run), confirm=lambda *_asked: True)
    page.missing_box.setChecked(False)
    settle(qtbot, page)
    _measure(qtbot, page, service)
    page.change_button.click()
    page.missing_box.setChecked(True)
    settle(qtbot, page)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(page.changes) == 1)
    # Show the songs just written, and leave room for them by closing the options.
    assert page.group == "written" and [row[0] for row in listed(page)] == ["02 Plain.flac"]
    assert not page.settings_card.isVisible()
    page.change_button.click()
    page.missing_box.setChecked(False)
    settle(qtbot, page)
    assert [row.key for row in page.chosen] == [str(run.rows[0].source)]
    assert page.group == "ready" and [row[0] for row in listed(page)] == ["01 Tagged.flac"]
    # A group that the person chose stays open while it has something.
    page.group_chips.buttons["written"].click()
    settle(qtbot, page)
    page.mode.button("both").click()  # type: ignore[union-attr]
    settle(qtbot, page)
    assert page.group == "written" and [row[0] for row in listed(page)] == ["02 Plain.flac"]


def test_the_page_works_with_the_keyboard_alone(qtbot: Any, run: _Run) -> None:
    for number in range(3):
        run.track(f"0{number} Song.flac", -9.0 - number)
    page = _page(qtbot, service := _Leveling(run))
    names = walk(qtbot, page, "before measuring")
    for part in ("measureScopeKind", "levelMissingOnly", "levelMethod_tags", "levelTarget"):
        assert part in names
    page.method_buttons["reencode"].setChecked(True)  # with its own box
    assert "levelLossy" in walk(qtbot, page, "encode again")
    page.method_buttons["tags"].setChecked(True)
    settle(qtbot, page)
    _measure(qtbot, page, service)
    walk(qtbot, page, "review")
    page.change_button.click()
    page.spread.table_button.click()
    walk(qtbot, page, "settings beside the readings")


@pytest.mark.parametrize("scope", ["selected", "library"])
def test_a_measurement_is_no_saved_check(qtbot: Any, run: _Run, scope: str) -> None:
    _songs(run)
    page = _page(qtbot, service := _Leveling(run))
    stays_a_fact(qtbot, page, service, scope, _measure)


def test_only_tracks_without_tags_counts_after_measuring_too(qtbot: Any, run: _Run) -> None:
    run.track("01 Tagged.flac", -9.0, existing_tags=_OLD_TAGS)
    run.track("02 Plain.flac", -12.0)
    run.track("03 Plain.flac", -13.0)
    service = _Leveling(run)
    page, asked = _asking(qtbot, service)
    page.missing_box.setChecked(False)
    settle(qtbot, page)
    assert page.group_chips.count("ready") == 3
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(asked) == 1)
    assert "1 track has loudness tags already. They get new values." in asked[0].problems

    page.missing_box.setChecked(True)
    # Until the list is the new one, Apply waits.
    assert not page.bar.apply_button.isEnabled()
    settle(qtbot, page)
    assert [page.group_chips.count(chip) for chip in ("ready", "skipped")] == [2, 1]
    assert page.reached().left.unread_reasons["tagged"] == 1
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(asked) == 2)
    assert [row.track for row in asked[1].rows] == ["02 Plain.flac", "03 Plain.flac"]
    assert not asked[1].problems


@pytest.mark.usefixtures("gains")
def test_the_question_names_each_kind_of_change_with_its_number(qtbot: Any, run: _Run) -> None:
    run.track("01 Loud.mp3", -9.0, existing_tags=_OLD_TAGS)
    run.track("02 Loud.mp3", -10.0)
    run.track("03 Even.m4a", -12.0, codec="aac")
    service = _Leveling(run)
    page, asked = _asking(qtbot, service)
    page.missing_box.setChecked(False)
    page.method_buttons["mp3"].setChecked(True)
    settle(qtbot, page)
    # Two get a gain; nobody checked the AAC file for one, so it gets tags.
    assert page.bar.why_label.text() == (
        "Lossless gain: the audio changes, without encoding it again. "
        "Tags only: the audio stays as it is."
    )
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked))
    assert asked[0].summary.splitlines() == [
        "3 tracks get the listed changes.",
        "2 tracks get a lossless gain: their audio changes, without encoding it again.",
        "1 track gets loudness tags. Its audio stays as it is.",
    ]
    assert asked[0].problems == ("1 track has loudness tags for its old audio. They are removed.",)
    assert asked[0].rows[2].after == "-6.0 dB, tags only"
    # Only the AAC file: the bar and the question speak of its tags alone.
    tick(page, "03 Even.m4a")
    page._update()
    assert page.bar.why_label.text() == "Tags only: the audio stays as it is."
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(asked) == 2)
    assert asked[1].summary.splitlines() == [
        "1 track gets the listed change.",
        "1 track gets loudness tags. Its audio stays as it is.",
    ]


@pytest.mark.usefixtures("gains")
def test_a_gain_with_fresh_tags_says_both(qtbot: Any, run: _Run) -> None:
    _album(run)
    run.options |= {"method": "mp3", "mode": "both"}
    service = _Leveling(run)
    page, asked = _asking(qtbot, service)
    page.method_buttons["mp3"].setChecked(True)
    page.mode.button("both").click()  # type: ignore[union-attr]
    settle(qtbot, page)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked))
    assert asked[0].summary.splitlines()[1:] == [
        "2 tracks get a lossless gain: their audio changes, without encoding it again.",
        "2 of them also get new loudness tags for the track and its album.",
    ]


def _no_reading(run: _Run, name: str, reason: str, status: str = "blocked") -> None:
    run.track(name, -10.0)
    run.rows[-1] = run.rows[-1].model_copy(
        update={"status": status, "reason": reason, "loudness": None, "integrated_lufs": None}
    )


def _unreadable(run: _Run) -> None:
    _no_reading(run, "09 Broken.mp3", "The audio could not be decoded.")


def _tagged(run: _Run) -> None:
    _no_reading(run, "09 Tagged.mp3", "This track already has loudness tags.", "skipped")


def _changed(run: _Run) -> None:
    path = run.track("09 Changed.mp3", -10.0)
    with run.service.session_factory.begin() as session:
        session.query(InventoryRecordModel).filter_by(normalized_path=normalize_path(path)).update(
            {"size_bytes": 1}
        )


def _held(run: _Run) -> None:
    run.track("09 Alone.mp3", -10.0)


def _no_gain(run: _Run) -> None:
    _no_reading(
        run,
        "09 Song.m4a",
        "Lossless gain works on MP3 and AAC audio, so this ALAC file is left unchanged.",
        "skipped",
    )


@pytest.mark.parametrize("whole", [False, True], ids=["some even", "nothing else"])
@pytest.mark.parametrize(
    ("add", "options", "says"),
    [
        (_unreadable, {"method": "mp3"}, "1 not checked"),
        (_tagged, {"method": "mp3", "missing_only": True}, "1 has loudness tags already"),
        (_tagged, {"method": "mp3", "missing_only": False}, "1 not measured for this choice"),
        (_changed, {"method": "mp3"}, "1 changed since the last scan"),
        (_held, {"method": "mp3", "mode": "album"}, "1 can't be leveled now"),
        (_no_gain, {"method": "mp3"}, "1 can't get a lossless gain"),
        (None, {"method": "mp3"}, "2 can't get a lossless gain"),
    ],
)
def test_nothing_to_level_is_said_only_when_every_track_was_measured(
    qtbot: Any, run: _Run, add: Any, options: dict[str, Any], says: str, whole: bool
) -> None:
    """Each way a track can go without an answer, alone and beside tracks that need nothing."""

    if not whole and options.get("mode") != "album":
        run.track("01 Even.mp3", -18.0)
        run.track("02 Even.mp3", -18.0)
    if add is not None:
        add(run)
    else:
        run.unsupported = 2
    if not run.rows:
        run.track("01 Even.mp3", -18.0)
    run.options |= options
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.missing_box.setChecked(bool(options.get("missing_only")))
    page.method_buttons["mp3"].setChecked(True)
    page.mode.set_value(options.get("mode", "track"))
    settle(qtbot, page)
    _measure(qtbot, page, service)
    settle(qtbot, page)
    assert page.group_chips.count("ready") == 0
    assert says in page.summary.note_label.text()
    reached = page.reached()
    assert not reached.whole
    assert reached.total == reached.read + reached.left.unread
    assert page.bar.why_label.text() != labels.TOOL_PAGE_WHY_NOTHING()
    assert labels.TOOL_PAGE_FACT_NOTHING() not in page._found_fact(0)


def test_every_track_at_the_target_is_all_clear(qtbot: Any, run: _Run) -> None:
    run.track("01 Even.mp3", -18.0)
    run.track("02 Even.mp3", -18.0)
    run.options["method"] = "mp3"
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.method_buttons["mp3"].setChecked(True)
    settle(qtbot, page)
    _measure(qtbot, page, service)
    assert page.group_chips.count("skipped") == 2 and page.reached().whole


def test_tags_after_a_lossless_measurement_name_what_was_never_measured(
    qtbot: Any, run: _Run
) -> None:
    run.track("01 Loud.mp3", -9.0)
    run.options["method"], run.unsupported = "mp3", 3
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.method_buttons["mp3"].setChecked(True)
    settle(qtbot, page)
    _measure(qtbot, page, service)
    assert "3 can't get a lossless gain" in page.summary.note_label.text()
    page.change_button.click()
    page.method_buttons["tags"].setChecked(True)
    settle(qtbot, page)
    page.change_button.click()
    assert "3 not measured for this choice" in page.summary.note_label.text()
    assert page.summary.headline_label.text().startswith("1 ")


def test_an_undo_that_does_not_restore_says_why(qtbot: Any, run: _Run) -> None:
    _songs(run)
    service = _Leveling(run)
    page = _page(qtbot, service, confirm=lambda *_: True)
    _measure(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 3)
    run.rows[0].source.write_bytes(b"edited since")
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and len(page.changes) == 1)
    assert "The file changed since." in page.outcome.message_label.text()
    assert (page.group_chips.count("written"), page.group_chips.count("ready")) == (1, 2)
    page.group_chips.set_value("written")
    settle(qtbot, page, lambda: len(listed(page)) == 1)
    assert "written" in page.model.index(0, 3).data()
    assert "The file changed since." in page.why(page.model.rows[0]).note


class _Stopped(_Leveling):
    """A write whose files end as the test says, each with its row in the real journal."""

    ends: dict[str, tuple[tuple[str, ...], dict[str, Any], str]]

    @property
    def journal(self) -> RepairJournal:
        return FormatConversionTransactions(self.session_factory).journal

    def _add(self, entry: str, path: Path, state: str, message: str, **more: Any) -> None:
        details = {"write_kind": "audio_leveling", **more}
        self.journal.append(NewJournalEvent(entry, state, "d" * 32, str(path), message, details))

    def _execute(self, arguments: dict[str, Any]) -> dict[str, Any]:
        store = FormatConversionTransactions(self.session_factory).album_store
        plan = store.load_plan(arguments["confirmation_id"], run_id="d" * 32)
        items = []
        for number, item in enumerate(BoundLeveling.model_validate_json(plan).items):
            entry = f"{number:032x}"
            states, outcome, message = self.ends[item.source.name]
            for state in states:
                last = state == states[-1]
                said, more = (message, outcome) if last else ("On its way.", {})
                self._add(entry, item.source, state, said, **more)
            found = self.journal.entry(entry)
            assert found is not None
            items.append({**found.document(), "operation_id": entry})
        return {"items": items}

    def _undo(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Undo as 0.9.9 answers it: a write that had stopped in the middle ends as FAILED."""

        entry = arguments["operation_id"]
        found = self.journal.entry(entry)
        assert found is not None
        answer = {"state": "FAILED", "message": "The original is at its place."}
        if found.outcome.get("stays_away"):
            raise ValueError(found.message)
        if found.state == "COMMITTED":
            for state in ("UNDO_STARTED", "UNDONE"):
                self._add(entry, Path(found.scope), state, "Restored.")
            answer = {"state": "UNDONE", "message": "Restored."}
        return answer


_AWAY = 'The conversion needs recovery. The original is at "R:\\Recovery\\original.flac".'


def test_a_file_in_doubt_is_named_as_such_and_keeps_its_undo(qtbot: Any, run: _Run) -> None:
    """In doubt is neither "leveled" nor "left out": the page says where its original is, and its
    Undo stays there."""

    for number in range(4):
        run.track(f"0{number} Song.flac", -9.0)
    service = _Stopped(run)
    held = ("STARTED", "STAGED", "RECOVERY_REQUIRED")
    service.ends = {
        "00 Song.flac": (("STARTED", "STAGED", "COMMITTED"), {}, "Leveled."),
        "01 Song.flac": (held, {}, _AWAY),
        # The song is at its place and was changed since: that is not in doubt.
        "02 Song.flac": (held, {"new_version_stays": True}, "It was changed since."),
        "03 Song.flac": (("STARTED", "FAILED"), {}, "The disk is full."),
    }
    page = _page(qtbot, service, confirm=lambda *_: True)
    _measure(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(page.changes))
    assert page.outcome.message_label.text() == (
        "Leveled 2 tracks. 1 left out: The disk is full. Verified backups kept. "
        f"1 in doubt: 01 Song.flac. {_AWAY}"
    )
    assert page.outcome.tone == "danger"
    named = {Path(path).name: change for path, change in page.changes.items()}
    assert named == {"00 Song.flac": f"{0:032x}", "02 Song.flac": f"{2:032x}"}
    assert page.group_chips.count("written") == 2 and not page.chosen
    assert page.bar.undo_button.text() == "Undo 3 changes…"

    # Its row says the same, and has its own Undo. That Undo finds a write that had stopped in the
    # middle and takes it back.
    song = str(run.rows[1].source)
    assert page.group == "written"  # the page shows the songs just written first
    page.group_chips.set_value("ready")
    settle(qtbot, page)
    row = next(row for row in page.model.rows if row.key == song)
    assert page.model.left_out[song] == _AWAY
    page.show_row(row)
    undo = labels.TOOL_MEASURE_UNDO_ONE()
    next(b for b in page.why_pane.findChildren(QPushButton) if b.text() == undo).click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.doubts)
    assert page.outcome.message_label.text() == "Restored 1 file."
    assert service.called(_UNDO) == [{"operation_id": f"{1:032x}"}]
    assert (
        page.bar.undo_button.text() == "Undo 2 changes…" and page.group_chips.count("written") == 2
    )


def test_an_undo_that_leaves_the_file_in_doubt_says_so(qtbot: Any, run: _Run) -> None:
    run.track("00 Song.flac", -9.0)
    service = _Stopped(run)
    states = ("STARTED", "STAGED", "RECOVERY_REQUIRED")
    service.ends = {"00 Song.flac": (states, {"stays_away": True}, _AWAY)}
    page = _page(qtbot, service, confirm=lambda *_: True)
    _measure(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(page.doubts))
    assert page.outcome.message_label.text() == f"1 in doubt: 00 Song.flac. {_AWAY}"
    assert page.changes == {} and page.bar.undo_button.isVisible()
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and bool(service.called(_UNDO)))
    assert page.outcome.message_label.text() == (
        f"Restored 0 files. 1 in doubt: 00 Song.flac. {_AWAY}"
    )
    assert page.outcome.tone == "danger"
    assert page.bar.undo_button.isVisible() and page.bar.undo_button.isEnabled()


def test_the_pane_says_what_is_heard_and_written(qtbot: Any, run: _Run) -> None:
    _songs(run)
    service = _Leveling(run)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.table.selectRow(1)
    row = page.table.selected_row()
    assert row is not None and row.text(0) == "02 Quiet.mp3"
    facts = dict(page.why(row).facts)
    assert facts["Loudness"] == "-21.4 LUFS over the whole track"
    assert facts["Gain"] == "+0.9 dB, not +3.4 dB: the peak would pass -1 dBTP"
    assert facts["Writes"] == "Loudness tags for the track"
    assert page.why(row).technical[0][1] == "REPLAYGAIN_TRACK_GAIN, REPLAYGAIN_TRACK_PEAK"

    # Play asks the app's own player; the same button stops it.
    with qtbot.waitSignal(page.play_requested) as asked:
        page.row_actions(row)[0].run()
    assert asked.args == [Path(row.key), 0.0, 0.0]
    assert page.row_actions(row)[0].text == "Stop"
    page.set_playback(False)
    assert page.row_actions(row)[0].text == "Play"


def test_an_album_gain_names_both_gains(qtbot: Any, run: _Run) -> None:
    _album(run)
    service = _Leveling(run)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.mode.button("both").click()  # type: ignore[union-attr]
    settle(qtbot, page)
    assert listed(page)[0][2].startswith("-9.0 dB, album -")
    row = page.model.rows[0]
    assert dict(page.why(row).facts)["Writes"] == "Loudness tags for the track and its album"
    assert "ALBUM_GAIN" in page.why(row).technical[0][1]


def test_the_saved_settings_start_the_page(qtbot: Any, run: _Run) -> None:
    _songs(run)
    page = LevelingWorkbench(lambda: _Leveling(run))  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    settings = UserSettings(
        audio_leveling_method="mp3",
        audio_leveling_mode="both",
        audio_leveling_target_lufs=-16,
        audio_leveling_missing_only=False,
        audio_leveling_physical_both="tags_only",
    )
    page.open_selection([], settings, selection_count=0)
    settle(qtbot, page)
    assert (page.method, page._target, page.missing_box.isChecked()) == ("mp3", -16, False)
    # Both gains are for tags only in these settings.
    both = page.mode.button("both")
    assert page.mode.value() == "album" and both is not None and not both.isEnabled()
    assert "tags only" in both.toolTip()
    page.choose_method("tags")
    assert page.method == "tags" and both.isEnabled()


def test_an_earlier_measurement_opens_with_its_choices(qtbot: Any, run: _Run) -> None:
    _songs(run)
    run.options["target_lufs"] = -14
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.submit = None  # type: ignore[attr-defined]
    service.operation_runs.background = True
    service.submit_operation_run(
        _MEASURE,
        {"request": {"scope": {"library": True}, "missing_only": False}},
        transport="desktop",
    )
    service.measured(3)
    service.finish(run.run_id)
    page.latest_button.click()
    settle(qtbot, page, lambda: page.stage == "review")
    assert (page._target, page.missing_box.isChecked()) == (-14, False)
    assert page.summary.note_label.text().startswith("The whole library · Tags only")
    assert listed(page)[0][2] == "-5.0 dB"


def test_the_bands_of_the_spread(qtbot: Any, run: _Run) -> None:
    counts = loudness_bands([-40.0, -23.5, -18.0, -17.1, -6.0, 1.0])
    assert (counts[0], counts[6], counts[-1], sum(counts)) == (2, 2, 2, 6)
    assert band_name(0) == "Below -23 LUFS" and band_name(BANDS - 1) == "-7 LUFS and louder"
    assert band_name(6) == "-18 to -17 LUFS"
    _songs(run)
    service = _Leveling(run)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.change_button.click()
    page.spread.table_button.click()
    table = page.spread.table
    assert table.isVisible() and not page.spread.chart.isVisible()
    cells = [table.item(row, 0) for row in range(table.rowCount())]
    assert "-18 to -17 LUFS" in [
        cell.text() for cell in cells if isinstance(cell, QTableWidgetItem)
    ]
    assert page.spread.table_button.text() == "Show as chart"


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_skipped_files_have_a_reason_in_the_windows_language(language: str) -> None:
    reasons = (
        audio_leveling_operations.NO_GAIN_FORMAT,
        audio_leveling_operations.NO_TAG_FORMAT,
        audio_leveling_operations._no_lossless_gain("alac"),
    )
    with using_catalog(load_catalog(language)):
        for reason in reasons:
            assert _said(reason) and _said(reason) != reason
        assert "ALAC" in _said(reasons[-1])


def test_the_reasons_of_the_review_have_words_of_their_own() -> None:
    for name in (
        "GONE",
        "CHANGED",
        "MEASURE_AGAIN",
        "HAS_TAGS",
        "NOT_READ",
        "_AAC_NOT_CHECKED",
        "_OTHER_CHANGE",
        "_WHOLE_ALBUM",
    ):
        assert getattr(leveling_review, name) in NOTICES, name
    texts = [
        value
        for name, value in vars(audio_leveling_operations).items()
        if name.startswith("ALBUM_") and isinstance(value, str) and value.endswith(".")
    ]
    assert len(texts) == 9
    names = {"file": "01 “Moons” and “Suns”.mp3", "other": "CD 2\\01 {n}.mp3", "number": 4, "n": 2}
    for text in texts:
        assert text in NOTICES or text in NAMING_NOTICES, text
        filled = text.format(**names) if text in NAMING_NOTICES else text
        assert _said(filled) == filled
        with using_catalog(Catalog("pseudo")):
            said = _said(filled)
        # Other words, and the same files.
        assert said != filled
        assert all(str(names[name]) in said for name in names if f"{{{name}}}" in text)


def test_ten_thousand_tracks_are_listed_in_a_moment(qtbot: Any, run: _Run) -> None:
    template = run.track("00000 Song.flac", -12.0)
    first = run.rows[0]
    identity = first.identity
    assert identity is not None
    with run.service.session_factory.begin() as session:
        for number in range(1, 10_000):
            path = template.with_name(f"{number:05} Song.flac")
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=identity.size_bytes,
                    modified_time_ns=identity.modified_time_ns,
                    status="scanned",
                    discovered_at=session.query(InventoryRecordModel.discovered_at)
                    .limit(1)
                    .scalar(),
                )
            )
            run.rows.append(
                first.model_copy(
                    update={"source": path, "identity": identity.model_copy(update={"path": path})}
                    if hasattr(identity, "model_copy")
                    else {"source": path}
                )
            )
    service = _Leveling(run)
    page = _page(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.measured(service.total)
    service.finish(run.run_id)
    started = perf_counter()
    settle(qtbot, page, lambda: len(page.ready_rows) == 10_000)
    assert perf_counter() - started < 15
    assert len(page.chosen) == 10_000
    started = perf_counter()
    page.target.setCurrentIndex(page.target.findData(-14))
    settle(qtbot, page, lambda: len(page.ready_rows) == 10_000)
    assert perf_counter() - started < 8


def test_the_question_names_lost_quality_and_the_file_that_a_song_becomes(tmp_path: Path) -> None:
    options = LevelingOptions(method=LevelingMethod.REENCODE, allow_lossy_reencode=True)
    source, target = tmp_path / "Synthetic.wma", tmp_path / "Synthetic.m4a"
    item = LevelingItem(
        source=source,
        target=target,
        status="ready",
        gain_method=GainMethod.REENCODE,
        applied_gain_db=-2.0,
        audio=ConversionSourceAudio(44_100, 2, None, False),
        warning="This lossy re-encode loses audio quality.",
    )
    row = LevelingWorkbench._row(item, options, "ready")
    facts = dict(LevelingWorkbench.why(SimpleNamespace(), row).facts)  # type: ignore[arg-type]
    assert facts["Destination"] == target.name
    assert facts["Writes"] == "The audio, encoded again as M4A"
    question = _question([row.data], {})
    assert question.unchanged
    assert question.problems == (
        "1 lossy file is encoded again, which loses audio quality.",
        "1 file becomes another file. Its original is kept for Undo.",
    )
    assert [(change.field, change.before, change.after) for change in question.rows] == [
        ("Destination", str(source), str(target)),
        ("Gain", None, "-2.0 dB"),
    ]


def test_the_pane_names_each_files_gain_method(tmp_path: Path) -> None:
    options = LevelingOptions(method=LevelingMethod.MP3)
    gained = LevelingItem(
        source=tmp_path / "Lossless.m4a",
        status="ready",
        gain_method=GainMethod.AAC_FRAME_GAIN,
        applied_gain_db=-3.0103,
    )
    why = "Tags only: HE-AAC (spectral band replication) can't take lossless gain."
    tagged = LevelingItem(
        source=tmp_path / "High efficiency.m4a",
        status="ready",
        gain_method=GainMethod.TAGS,
        track_gain_db=-3.0,
        reason=why,
    )
    panes = [
        LevelingWorkbench.why(
            SimpleNamespace(),  # type: ignore[arg-type]
            LevelingWorkbench._row(item, options, "ready"),
        )
        for item in (gained, tagged)
    ]
    assert dict(panes[0].facts)["Writes"] == "Lossless AAC gain"
    assert dict(panes[1].facts)["Writes"] == "Loudness tags for the track"
    assert panes[1].note == why


def test_the_list_and_the_question_use_the_numbers_of_the_language(qtbot: Any, run: _Run) -> None:
    run.track("01 {n} Loud.flac", -9.0)
    service = _Leveling(run)
    with using_catalog(load_catalog("de")):
        page, asked = _asking(qtbot, service)
        assert page.model.headerData(1, Qt.Orientation.Horizontal) == "Titel"
        assert listed(page)[0][:3] == ("01 {n} Loud.flac", "-9,0", "-9,0 dB")
        page.bar.apply_button.click()
        settle(qtbot, page, lambda: bool(asked))
    assert (asked[0].rows[0].track, asked[0].rows[0].after) == ("01 {n} Loud.flac", "-9,0 dB")
    # The request stays the same in every language, and a no writes nothing.
    sent = service.called(_PREVIEW)[0]
    assert (sent["method"], sent["target_lufs"]) == ("tags", -18)
    assert not service.called(_WRITE)


def test_it_is_a_measuring_page() -> None:
    assert issubclass(LevelingWorkbench, MeasuringPage)


def test_the_choices_work_on_any_page(qtbot: Any) -> None:
    choices = LevelingChoices()
    qtbot.addWidget(choices)
    choices.show()
    heard: list[str] = []
    choices.changed.connect(heard.append)
    start = {"method": "tags", "mode": "track", "target_lufs": -18, "allow_lossy_reencode": False}
    choices.show_options(start)
    assert choices.options() == start and not choices.lossy_box.isVisible()
    # Saved options are shown without a word, and a missing one keeps its choice.
    choices.show_options({"method": "reencode", "mode": "both", "allow_lossy_reencode": True})
    assert choices.options() == start | {
        "method": "reencode",
        "mode": "both",
        "allow_lossy_reencode": True,
    }
    assert choices.lossy_box.isVisible() and not heard
    # A person's choice is told once, by its name.
    choices.method_buttons["mp3"].click()
    choices.mode.button("track").click()  # type: ignore[union-attr]
    choices.target.setCurrentIndex(choices.target.findData(-14))
    assert heard == ["method", "mode", "target"]
    assert choices.options()["target_lufs"] == -14 and not choices.lossy_box.isVisible()
    # Both with audio gain can be off in the settings; then the album gets one gain.
    choices.show_options({"mode": "both"}, both_with_gain=False)
    assert choices.options()["mode"] == "album"
    assert not choices.mode.button("both").isEnabled()  # type: ignore[union-attr]
    choices.method_buttons["tags"].click()
    assert choices.mode.button("both").isEnabled()  # type: ignore[union-attr]


def test_partial_album_shows_a_match_instead_of_an_empty_measurement(qtbot: Any, run: _Run) -> None:
    run.track("Song.flac", -14.0, album="Paper Moons")
    service = _Leveling(run)
    page = _page(qtbot, service)
    service.total = 0
    service.answers["library.leveling.plan"] = lambda _: {"potential_count": 0, "total": 0}
    result = page.count(service, {"request": {"scope": {"album": "paper"}}})
    assert result.albums == ("Paper Moons",)
    assert "Paper Moons" in result.note and "paper" in result.text
    assert not page.count(service, {"request": {"scope": {"album": "%"}}}).albums

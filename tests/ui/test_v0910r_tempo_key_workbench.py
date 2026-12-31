"""0.9.10: BPM and key on the measuring workbench.

What the songs sound like is saved by hand, so no decoder is needed. The plans, the writes and
Undo are the real ones, on synthetic songs.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2
from sqlalchemy import text
from tests.ui.measuring_pages import FakeRuns, listed, settle, stays_a_fact, tick, walk
from tests.unit.automation.tempo_key_songs import TempoSongs

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio import quality_analysis, tempo_signal
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.audio.tempo_signal import DECODER_NOTE, TempoKeyMeasurement
from beatneat.automation import tempo_key_batch, tempo_key_operations
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_review import preview_tempo_key
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.tempo_key_choice import TempoKeyBatchPreview
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as labels
from beatneat.ui import tempo_key_workbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.measuring_page import MeasuringPage
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tempo_key_workbench import NOTICES, TempoKeyWorkbench, _last_reading
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_MEASURE = "library.tempo_key.batch.measure"
_PREVIEW = "library.tempo_key.batch.preview"
_WRITES = "library.tempo_key.batch.writes"
_UNDO = "library.tempo_key.batch.undo"
_WRITE = "library.tempo_key.batch.execute"


@pytest.fixture(autouse=True)
def _with_addon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempo_key_workbench, "addon_available", lambda _name: True)


@pytest.fixture
def songs(tmp_path: Path) -> Iterator[TempoSongs]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-page")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield TempoSongs(service, seeded.source_path)


class _Tempo(FakeRuns):
    """The service of the page: a made-up measurement, and the real preview, write and Undo."""

    def __init__(self, songs: TempoSongs) -> None:
        super().__init__(total=len(songs.heard))
        self.songs = songs
        self.session_factory = songs.service.session_factory
        self.at_once |= {_PREVIEW, _WRITE, _UNDO}
        self.results |= {
            _PREVIEW: lambda arguments: preview_tempo_key(
                songs.service, TempoKeyBatchPreview.model_validate(arguments)
            ),
            _WRITE: lambda arguments: songs.service.invoke(_WRITE, arguments)["result"],
            _UNDO: lambda arguments: songs.service.invoke(_UNDO, arguments),
        }
        self.found: dict[str, Any] = {}
        self.answers |= {
            "library.tempo_key.batch.plan": lambda _request: {
                "total": self.total + 1,
                "potential_count": self.total,
                **self.found,
            },
            _WRITES: lambda arguments: songs.service.invoke(_WRITES, arguments),
        }

    def submit_operation_run(self, operation: str, *arguments: Any, **options: Any) -> Any:
        answer = super().submit_operation_run(operation, *arguments, **options)
        if operation != _MEASURE:
            return answer
        # The readings in the database belong to this run.
        measured = self.runs.pop(answer["run_id"]) | {"run_id": self.songs.run_id}
        self.runs[self.songs.run_id] = measured
        self.songs.begin(measured["arguments"])
        return dict(measured)

    def heard(self, done: int) -> None:
        self.songs.hear(0, done)
        self.advance(done, self.songs.run_id)

    def measured(self) -> None:
        self.heard(self.total)
        self.songs.finish()
        self.finish(self.songs.run_id)


def _page(qtbot: Any, service: _Tempo, settings: Any = None, **options: Any) -> TempoKeyWorkbench:
    page = TempoKeyWorkbench(lambda: service, **options)  # type: ignore[arg-type, return-value]
    qtbot.addWidget(page)
    page.resize(1100, 760)
    page.show()
    paths = [Path(path) for path in service.songs.paths]
    page.open_selection(paths, settings or UserSettings(), selection_count=len(paths))
    settle(qtbot, page, lambda: page._counted is not None)
    return page


def _measure(qtbot: Any, page: TempoKeyWorkbench, service: _Tempo) -> None:
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.measured()
    settle(qtbot, page, lambda: page.stage == "review")


def _counts(page: TempoKeyWorkbench) -> list[int | None]:
    return [page.group_chips.count(chip.value) for chip in page.group_chips.chips]


def _library(songs: TempoSongs) -> None:
    songs.song("01 Empty.mp3", bpm=123.6, key="C minor")
    songs.song("02 Has both.mp3", bpm=98.0, key="F major", tags=("98", "F"))
    songs.song("03 Other tempo.mp3", bpm=132.0, key="A minor", votes=(3, 2), tags=("90", ""))
    songs.song("04 One place.mp3", bpm=87.0, votes=(1, 0))
    songs.song("05 Quiet.mp3", status="insufficient_signal")
    songs.song("06 Broken.mp3", status="decode_failed", failure_kind="no_audio")


def test_nothing_is_ticked_and_every_song_is_in_one_group(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    assert page.summary.headline_label.text() == "6 of 7 tracks can be measured."
    page.summary.check_button.click()
    settle(qtbot, page, lambda: bool(page.run))
    service.heard(2)
    qtbot.waitUntil(lambda: len(page.model.rows) == 2)
    assert listed(page)[0][0] == "01 Empty.mp3"
    assert not page.bar.apply_button.isEnabled()

    service.measured()
    settle(qtbot, page, lambda: page.stage == "review")
    assert _counts(page) == [3, 1, 1, 1, 0, 0]
    assert not page.chosen and not page.bar.apply_button.isEnabled()
    assert page.summary.note_label.text() == (
        "6 selected tracks · BPM and key · Fill empty tags only · 1 gave no clear answer · "
        "1 could not be read"
    )
    assert page.summary.headline_label.text() == "5 tracks measured"
    assert listed(page) == [
        ("01 Empty.mp3", "(empty) → 124", "(empty) → Cm", "3 of 3"),
        ("03 Other tempo.mp3", "90", "(empty) → Am", "2 of 3"),
        ("04 One place.mp3", "(empty) → 87", "", "1 of 3"),
    ]
    page.group_chips.set_value("failed")
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == ["06 Broken.mp3"]
    page.group_chips.set_value("blank")
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == ["05 Quiet.mp3"]


def test_the_choices_list_the_same_readings_anew(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.change_button.click()
    page.replace_button.setChecked(True)
    settle(qtbot, page)
    assert listed(page)[1] == (
        "03 Other tempo.mp3",
        "90 → 132",
        "(empty) → Am",
        "BPM 3, key 2 of 3",
    )
    page.tag_boxes["bpm"].setChecked(False)
    settle(qtbot, page)
    # One tag stays chosen, so the last one can't be unticked.
    assert not page.tag_boxes["initial_key"].isEnabled()
    assert [row[0] for row in listed(page)] == ["01 Empty.mp3", "03 Other tempo.mp3"]
    page.change_button.click()
    assert " · Initial key · Other values too · 2 gave no clear answer" in (
        page.summary.note_label.text()
    )
    assert len(service.called(_MEASURE)) == 1


def test_settings_choose_the_start_and_protect_a_tag(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    service = _Tempo(songs)
    page = _page(
        qtbot,
        service,
        UserSettings(field_policy_bpm="never_change", field_policy_initial_key="propose"),
    )
    box = page.tag_boxes["bpm"]
    assert not box.isChecked() and not box.isEnabled()
    assert box.toolTip() == "Settings never changes this tag from a measurement."
    assert page.replace_button.isChecked()

    both = {"field_policy_bpm": "never_change", "field_policy_initial_key": "never_change"}
    page.open_selection([Path(songs.paths[0])], UserSettings(**both), selection_count=1)
    settle(qtbot, page, lambda: page._counted is not None)
    assert not page.summary.check_button.isEnabled()
    assert "Settings keeps the BPM and key tags" in page.summary.note_label.text()


def test_the_pane_names_the_votes_and_plays_the_measured_places(
    qtbot: Any, songs: TempoSongs
) -> None:
    _library(songs)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.table.selectRow(2)
    why = page.why(page.model.rows[2])
    assert dict(why.facts) == {
        "BPM": "87, 1 of 3 places agree",
        "Key": "No clear answer",
    }
    assert why.note == "Only one place gave this tempo. Listen before you write it."
    first = page.why(page.model.rows[0])
    assert ("Key", "C minor (Cm), 3 of 3 places agree") in first.facts
    played: list[tuple[Any, float, float]] = []
    page.play_requested.connect(lambda path, start, length: played.append((path, start, length)))
    actions = page.row_actions(page.model.rows[2])
    assert [action.text for action in actions] == ["Play", "Play at 1:12", "Play at 2:24"]
    actions[1].run()
    assert [(Path(path), start, length) for path, start, length in played] == [
        (Path(songs.paths[3]), 72.0, 15.0)
    ]


def test_apply_writes_the_ticked_values_and_undo_takes_them_back(
    qtbot: Any, songs: TempoSongs
) -> None:
    _library(songs)
    service = _Tempo(songs)
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = _page(qtbot, service, confirm=confirm)
    page.replace_button.setChecked(True)
    _measure(qtbot, page, service)
    empty, other = Path(songs.paths[0]), Path(songs.paths[2])
    before = {path: path.read_bytes() for path in (empty, other)}
    tick(page, "01 Empty.mp3", "03 Other tempo.mp3")
    assert page.bar.apply_button.text() == "Apply tags to 2 tracks…"
    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.bar.apply_button.click()
    settle(qtbot, page)
    question = asked[0]
    assert "2 files" in question.scope and "03 Other tempo.mp3" in question.scope
    assert [(row.track, row.field, row.before, row.after) for row in question.rows] == [
        ("01 Empty.mp3", "BPM", None, "124"),
        ("01 Empty.mp3", "Initial key", None, "Cm"),
        ("03 Other tempo.mp3", "BPM", "90", "132"),
        ("03 Other tempo.mp3", "Initial key", None, "Am"),
    ]
    assert question.problems == ("1 tag that has a value gets another one.",)
    assert ID3(other)["TBPM"].text == ["132"] and ID3(empty)["TKEY"].text == ["Cm"]
    assert page.outcome.message_label.text() == (
        "Wrote the tags of 2 tracks. Verified backups kept."
    )
    assert _counts(page) == [1, 1, 1, 1, 2, 0]
    read = page.reached()

    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.undo()
    settle(qtbot, page)
    assert {path: path.read_bytes() for path in before} == before
    # A restored file is another version than the measured one. It was measured all the same.
    assert _counts(page) == [1, 1, 1, 1, 0, 2]
    assert page.reached() == read
    page.group_chips.set_value("undone")
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == ["01 Empty.mp3", "03 Other tempo.mp3"]
    assert "Measure it again" in page.why(page.model.rows[0]).text
    page.group_chips.set_value("failed")
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == ["06 Broken.mp3"]


def _apply(qtbot: Any, page: TempoKeyWorkbench, *names: str) -> None:
    tick(page, *names)
    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.bar.apply_button.click()
    settle(qtbot, page, lambda: not page._fills_reader.busy)


def test_every_apply_keeps_its_undo_also_in_another_window(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    for path, title in ((songs.paths[0], "Harbour Lights"), (songs.paths[3], "Copper Wire")):
        tags = ID3(path)
        tags.setall("TIT2", [TIT2(encoding=3, text=[title])])
        tags.save(path)
    page = _page(qtbot, service := _Tempo(songs), confirm=lambda *_: True)
    _measure(qtbot, page, service)
    empty, place = Path(songs.paths[0]), Path(songs.paths[3])
    before = {path: path.read_bytes() for path in (empty, place)}
    _apply(qtbot, page, "01 Empty.mp3")
    assert page.bar.undo_button.text() == "Undo 1 change…"
    assert "after a restart" in page.bar.done.hint_label.text()
    _apply(qtbot, page, "04 One place.mp3")
    assert page.bar.undo_button.text() == "Choose what to undo…"

    # The page of a later window offers both, before anything is measured or listed.
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    later = _page(qtbot, service, confirm=confirm)
    settle(qtbot, later, lambda: len(later.fills) == 2)
    later.bar.undo_button.click()
    later.fill_menu.hide()
    lines = [action.text().rpartition(" · ")[2] for action in later.fill_menu.actions()]
    assert lines == ["Copper Wire", "Harbour Lights"]
    later.fill_menu.actions()[1].trigger()
    settle(qtbot, later, lambda: not later.outcome.isHidden() and len(later.fills) == 1)
    (question,) = asked
    assert question.title == "Undo the BPM and key tags of 1 track?"
    assert ": Harbour Lights. Each file gets back" in question.summary
    assert empty.read_bytes() == before[empty] and place.read_bytes() != before[place]
    assert later.outcome.message_label.text() == "Restored 1 file."
    assert later.bar.undo_button.text() == "Undo 1 change…"


def test_one_track_has_its_undo_and_activity_may_undo_the_rest(
    qtbot: Any, songs: TempoSongs
) -> None:
    _library(songs)
    page = _page(qtbot, service := _Tempo(songs), confirm=lambda *_: True)
    _measure(qtbot, page, service)
    empty, place = Path(songs.paths[0]), Path(songs.paths[3])
    before = {path: path.read_bytes() for path in (empty, place)}
    _apply(qtbot, page, "01 Empty.mp3", "04 One place.mp3")
    one, other = page.changes[str(empty)], page.changes[str(place)]
    page._undo_one(str(empty))
    settle(qtbot, page, lambda: len(page.changes) == 1 and not page._fills_reader.busy)
    assert service.called(_UNDO) == [{"operation_ids": [one]}]
    assert empty.read_bytes() == before[empty] and place.read_bytes() != before[place]
    assert page.bar.undo_button.text() == "Undo 1 change…"
    assert _counts(page)[-2:] == [1, 1]

    songs.service.undo_review_apply(other)
    page.hide()
    page.show()
    settle(qtbot, page, lambda: not page.changes)
    settle(qtbot, page)
    assert not page.bar.done.isVisible() and _counts(page)[-2:] == [0, 2]


def test_the_page_works_with_the_keyboard_alone(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    page = _page(qtbot, service := _Tempo(songs))
    walk(qtbot, page, "before measuring")
    _measure(qtbot, page, service)
    walk(qtbot, page, "review")
    page.change_button.click()
    page.bar.all_button.click()
    walk(qtbot, page, "settings beside the readings")


@pytest.mark.parametrize("scope", ["selected", "library"])
def test_a_measurement_is_no_saved_check(qtbot: Any, songs: TempoSongs, scope: str) -> None:
    _library(songs)
    page = _page(qtbot, service := _Tempo(songs))
    stays_a_fact(qtbot, page, service, scope, _measure)


def test_a_tick_for_the_key_never_agrees_to_another_tempo(qtbot: Any, songs: TempoSongs) -> None:
    _library(songs)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    tick(page, "01 Empty.mp3", "03 Other tempo.mp3")
    page.change_button.click()
    page.replace_button.setChecked(True)
    settle(qtbot, page)
    # The first song gets the same change; the other one would get a new tempo too.
    assert [Path(row.key).name for row in page.chosen] == ["01 Empty.mp3"]


def _failed(status: str, **more: Any) -> Any:
    return lambda songs: songs.song("09 Song.mp3", status=status, **more)


def _changed(songs: TempoSongs) -> None:
    songs.song("09 Song.mp3", status="source_changed")


def _quiet(songs: TempoSongs) -> None:
    songs.song("09 Song.mp3", status="insufficient_signal")


def _old(songs: TempoSongs) -> None:
    songs.song(
        "09 Song.mp3",
        bpm=120.0,
        key="C minor",
        tag_comparison={"current": {}, "proposed": {}, "measurement_revision": None},
    )


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside tagged songs"])
@pytest.mark.parametrize(
    ("add", "says", "unread"),
    [
        (_failed("decode_failed", failure_kind="no_audio"), "1 could not be read", 1),
        (_failed("read_failed"), "1 could not be read", 1),
        (_failed("tag_read_failed"), "1 could not be read", 1),
        (_failed("unavailable"), "1 not checked", 1),
        (_failed("unsupported_format"), "1 is of a kind this tool can't measure", 1),
        (_changed, "1 changed since the last scan", 1),
        (_old, "1 must be measured again", 1),
        (_quiet, "1 gave no clear answer", 0),
        (None, "2 are of a kind this tool can't measure", 2),
    ],
)
def test_nothing_to_write_is_said_only_when_every_song_was_measured(
    qtbot: Any, songs: TempoSongs, add: Any, says: str, unread: int, beside: bool
) -> None:
    """Each way a song can go without an answer, alone and beside songs that need nothing."""

    if beside or add is None:
        songs.song("01 Tagged.mp3", bpm=98.0, key="F major", tags=("98", "F"))
    if add is not None:
        add(songs)
    service = _Tempo(songs)
    count = len(songs.heard)
    service.results[_MEASURE] = lambda _arguments: {
        "total": count + (2 if add is None else 0),
        "potential_count": count,
    }
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    assert page.group_chips.count("suggested") == 0
    assert says in page.summary.note_label.text()
    reached = page.reached()
    assert not reached.whole and reached.left.unread == unread
    assert reached.total == reached.read + unread
    assert page.bar.why_label.text() != labels.TOOL_PAGE_WHY_NOTHING()
    assert labels.TOOL_PAGE_FACT_NOTHING() not in page._found_fact(0)


def test_every_song_with_its_tags_is_all_clear(qtbot: Any, songs: TempoSongs) -> None:
    songs.song("01 Tagged.mp3", bpm=98.0, key="F major", tags=("98", "F"))
    songs.song("02 Same.mp3", bpm=120.0, key="C# minor", tags=("120.00", "Dbm"))
    service = _Tempo(songs)
    service.results[_MEASURE] = lambda _arguments: {"total": 2, "potential_count": 2}
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    page.change_button.click()
    page.replace_button.setChecked(True)
    settle(qtbot, page)
    assert _counts(page) == [0, 2, 0, 0, 0, 0] and page.reached().whole
    assert page.bar.why_label.text() == labels.TOOL_PAGE_WHY_NOTHING()


def test_a_song_that_changed_is_left_out_and_named(qtbot: Any, songs: TempoSongs) -> None:
    for number in range(1, 4):
        songs.song(f"0{number} Song.mp3", bpm=100.0 + number)
    service = _Tempo(songs)
    asked: list[WriteConfirmationSpec] = []
    page = _page(qtbot, service, confirm=lambda _parent, spec: bool(asked.append(spec)) or True)
    _measure(qtbot, page, service)
    page.bar.all_button.click()
    changed = Path(songs.paths[1])
    changed.write_bytes(changed.read_bytes() + b"more")
    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.bar.apply_button.click()
    settle(qtbot, page)
    assert asked[0].problems[0].startswith("02 Song.mp3 — ")
    assert [row.track for row in asked[0].rows] == ["01 Song.mp3", "03 Song.mp3"]
    assert "Wrote the tags of 2 tracks. 1 left out: " in page.outcome.message_label.text()
    assert "TBPM" not in ID3(changed)


def test_a_tag_that_the_library_could_not_follow_is_in_doubt(
    qtbot: Any, songs: TempoSongs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is written, and an error came before the write was finished. It is not left out,
    and the Undo of this Apply takes it as well."""

    for number in range(1, 4):
        songs.song(f"0{number} Song.mp3", bpm=100.0 + number)
    page = _page(qtbot, service := _Tempo(songs), confirm=lambda *_: True)
    _measure(qtbot, page, service)
    before = {path: Path(path).read_bytes() for path in songs.paths}
    project = FileProjectionService.project
    asked: list[str] = []

    def busy(projection: FileProjectionService, operation_id: str) -> Any:
        asked.append(operation_id)
        if len(asked) == 2:
            raise ValueError("The Library is busy.")
        return project(projection, operation_id)

    monkeypatch.setattr(FileProjectionService, "project", busy)
    page.bar.all_button.click()
    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.bar.apply_button.click()
    settle(qtbot, page, lambda: not page._fills_reader.busy)
    open_song = songs.paths[1]
    assert "TBPM" in ID3(open_song) and open_song not in page.changes
    assert page.outcome.message_label.text() == (
        "Wrote the tags of 2 tracks. Verified backups kept. "
        "1 in doubt: 02 Song.mp3. The Library is busy. Not known if it was changed. "
        "Look in Activity."
    )
    assert page.outcome.tone == "danger" and not page.chosen
    page.undo()
    settle(qtbot, page, lambda: not page.changes and not page._fills_reader.busy)
    assert {path: Path(path).read_bytes() for path in songs.paths} == before


def test_a_rule_that_changed_meanwhile_writes_nothing_unlisted(
    qtbot: Any, songs: TempoSongs
) -> None:
    songs.song("01 Both.mp3", bpm=124.0, key="C minor")
    songs.song("02 Tempo.mp3", bpm=99.0)
    service = _Tempo(songs)
    asked: list[WriteConfirmationSpec] = []
    page = _page(qtbot, service, confirm=lambda _parent, spec: bool(asked.append(spec)))
    _measure(qtbot, page, service)
    page.bar.all_button.click()
    songs.service.update_settings({"field_policy_initial_key": "never_change"})
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked))
    # The first song would get only its tempo now: that was not listed.
    assert [(row.track, row.after) for row in asked[0].rows] == [("02 Tempo.mp3", "99")]
    assert asked[0].problems == (
        "01 Both.mp3 — Its suggestion is no longer the one that was listed. Look at it again.",
    )
    assert not service.called(_WRITE)


def test_many_ticked_songs_start_with_fifty(
    qtbot: Any, songs: TempoSongs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TempoKeyWorkbench, "pilot_from", 3)
    monkeypatch.setattr(TempoKeyWorkbench, "pilot_size", 2)
    for number in range(1, 6):
        songs.song(f"0{number} Song.mp3", bpm=100.0 + number)
    service = _Tempo(songs)
    asked: list[WriteConfirmationSpec] = []
    page = _page(
        qtbot,
        service,
        UserSettings(tools_write_pilot_first=True),
        confirm=lambda _parent, spec: bool(asked.append(spec)) or True,
    )
    _measure(qtbot, page, service)
    page.bar.all_button.click()
    assert page.pilot_box.isVisible() and page.pilot_box.isChecked()
    assert page.bar.apply_button.text() == "Apply tags to 2 tracks…"
    with qtbot.waitSignal(page.wrote, timeout=20_000):
        page.bar.apply_button.click()
    settle(qtbot, page)
    assert asked[0].problems == ("3 more ticked tracks wait for another Apply.",)
    assert page.outcome.message_label.text() == (
        "Wrote the tags of 2 tracks. 3 more ticked tracks wait for another Apply. "
        "Verified backups kept."
    )
    assert page.bar.apply_button.text() == "Apply tags to 3 tracks…"


def test_without_the_addon_saved_readings_can_still_be_written(
    qtbot: Any, songs: TempoSongs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempo_key_workbench, "addon_available", lambda _name: False)
    songs.song("01 Song.mp3", bpm=124.0)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    assert not page.summary.check_button.isEnabled()
    with qtbot.waitSignal(page.addons_requested):
        page.addon_button.click()
    songs.finish()
    service.runs[songs.run_id] = {
        "run_id": songs.run_id,
        "operation": _MEASURE,
        "arguments": {"scope": {"paths": songs.paths}},
        "status": "completed",
        "controls": {},
        "progress": {"done": 1, "total": 1, "percent": 100},
        "result": {},
    }
    page.open_latest()
    settle(qtbot, page, lambda: page.stage == "review")
    page.bar.all_button.click()
    assert page.bar.apply_button.isEnabled()


def test_one_measured_song_says_what_the_last_measurement_found(
    qtbot: Any, songs: TempoSongs
) -> None:
    songs.song("01 Song.mp3", bpm=124.0)
    service = _Tempo(songs)
    service.found = {
        "current_measurement": {
            "bpm": 124.0,
            "initial_key": "C minor",
            "windows_read": 3,
            "bpm_agreements": 2,
            "key_agreements": 3,
        }
    }
    page = _page(qtbot, service)
    assert "2 of 3" in page.summary.note_label.text()
    assert "C minor" in page.summary.note_label.text()


def test_the_reasons_of_the_service_have_words_of_their_own() -> None:
    assert tempo_key_operations._MEASUREMENT_CHANGED in NOTICES


def test_ten_thousand_songs_are_listed_in_a_moment(qtbot: Any, songs: TempoSongs) -> None:
    first = Path(songs.song("00000 Song.mp3", bpm=124.0, key="C minor"))
    songs.finish()
    with songs.service.session_factory.begin() as session:
        numbers = [
            {"place": number + 1, "path": str(path), "key": normalize_path(path)}
            for number in range(1, 10_000)
            for path in (first.with_name(f"{number:05} Song.mp3"),)
        ]
        own = {"id", "normalized_path", "path"}
        columns = ", ".join(
            column.name
            for column in InventoryRecordModel.__table__.columns
            if column.name not in own
        )
        session.execute(
            text(
                f"INSERT INTO inventory_records (normalized_path, path, {columns}) "
                f"SELECT :key, :path, {columns} FROM inventory_records "
                "WHERE normalized_path = :first"
            ),
            [{**row, "first": normalize_path(first)} for row in numbers],
        )
        session.execute(
            text(
                "INSERT INTO tempo_key_batch_tracks (run_id, ordinal, inventory_id, "
                "normalized_path, path, size_bytes, modified_time_ns, outcome, "
                "measurement_document, has_suggestion) SELECT run_id, :place, "
                "(SELECT id FROM inventory_records WHERE normalized_path = :key), "
                ":key, :path, "
                "size_bytes, modified_time_ns, outcome, "
                "json_set(measurement_document, '$.path', :path), has_suggestion "
                "FROM tempo_key_batch_tracks WHERE run_id = :run AND ordinal = 1"
            ),
            [{**row, "run": songs.run_id} for row in numbers],
        )
    service = _Tempo(songs)
    service.runs[songs.run_id] = {
        "run_id": songs.run_id,
        "operation": _MEASURE,
        "arguments": {"scope": {"paths": [str(first)]}},
        "status": "completed",
        "controls": {},
        "progress": {"done": 10_000, "total": 10_000, "percent": 100},
        "result": {},
    }
    page = _page(qtbot, service)
    started = perf_counter()
    page.open_run(songs.run_id)
    settle(qtbot, page, lambda: page.stage == "review" and len(page.model.rows) == 10_000)
    opened = perf_counter() - started
    started = perf_counter()
    page.replace_button.setChecked(True)
    settle(qtbot, page, lambda: len(page.model.rows) == 10_000)
    print(f"opened {opened:.2f} s, other choice {perf_counter() - started:.2f} s", _counts(page))
    assert opened < 12 and perf_counter() - started < 8


def test_it_is_a_measuring_page() -> None:
    assert issubclass(TempoKeyWorkbench, MeasuringPage)
    tool = TOOLS_BY_KEY["tempo_key"]
    assert (tool.name, tool.opens) == ("BPM and key", "run")
    (group,) = (group for group in TOOL_GROUPS if tool in group.tools)
    assert group.key == "audio"


def test_an_unconfirmed_earlier_key_and_a_skipped_spot_are_named(
    qtbot: Any, songs: TempoSongs
) -> None:
    songs.song("01 Song.mp3", bpm=124.0, retained_initial_key="A minor", decoder_note=DECODER_NOTE)
    service = _Tempo(songs)
    page = _page(qtbot, service)
    _measure(qtbot, page, service)
    # The earlier key is no suggestion: only the pane names it, and that it was not confirmed.
    assert list(page.ready_rows[0].data.proposed) == ["bpm"]
    why = page.why(page.ready_rows[0])
    assert dict(why.facts)["Earlier reading"] == "A minor (unconfirmed)"
    assert why.note == "A small part of the song could not be read. Listen before saving."


def test_numbers_follow_the_language_and_tags_do_not(qtbot: Any, songs: TempoSongs) -> None:
    path = songs.song("BPM {n}.mp3", bpm=128.5, votes=(2, 0))
    service = _Tempo(songs)
    with using_catalog(load_catalog("es")):
        page = _page(qtbot, service)
        _measure(qtbot, page, service)
        (row,) = page.ready_rows
        assert dict(page.why(row).facts)["BPM"].startswith("128,5")
        assert "128,5" in _last_reading({"bpm": 128.5})
        # The file name and the tag stay as the file has them.
        assert row.key == str(path) and row.text(0) == "BPM {n}.mp3"
        assert row.text(1).endswith(" 129") and row.data.proposed == {"bpm": 129}


def test_a_whole_trip_through_the_real_service(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measure, write and Undo of one song. Only the listening is made up."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-trip")
    track = seeded.source_path
    original = track.read_bytes()
    heard = TempoKeyMeasurement(
        "measured", 108.7, "C minor", 12, (sha256(b"synthetic PCM").hexdigest(),)
    )

    def listen(path: Path, **_options: object) -> TempoKeyMeasurement:
        assert path == track
        return heard

    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", listen)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", listen)
    specs: list[WriteConfirmationSpec] = []
    with closing(AutomationService.open(seeded.app_paths)) as service:

        class Shared:
            """The one service of this test: the page closes only its own."""

            def __getattr__(self, name: str) -> Any:
                return getattr(service, name)

            def close(self) -> None:
                return None

        page = TempoKeyWorkbench(
            Shared,  # type: ignore[arg-type]
            confirm=lambda _page, spec: specs.append(spec) or True,  # type: ignore[func-returns-value]
        )
        qtbot.addWidget(page)
        page.open_selection([track], UserSettings(), selection_count=1)
        page.show()
        settle(qtbot, page, lambda: page._counted is not None)
        page.summary.check_button.click()
        settle(qtbot, page, lambda: page.stage == "review")
        (row,) = page.ready_rows
        assert dict(page.why(row).facts)["BPM"].startswith("108.7")
        assert row.data.proposed == {"bpm": 109, "initial_key": "Cm"} and not specs
        assert track.read_bytes() == original

        tick(page, track.name)
        with qtbot.waitSignal(page.wrote, timeout=30_000):
            page.bar.apply_button.click()
        settle(qtbot, page, lambda: bool(page.changes))
        assert [change.after for change in specs[0].rows] == ["109", "Cm"]
        assert read_musical_tags(track) == {"bpm": ("109",), "initial_key": ("Cm",)}

        page.bar.undo_button.click()
        settle(qtbot, page, lambda: not page.changes)
        assert track.read_bytes() == original and len(specs) == 2
        page.shutdown()


def test_home_opens_the_suggestions_of_a_night_and_back_returns_there(
    qtbot: Any, songs: TempoSongs
) -> None:
    songs.song("01 Song.mp3", bpm=124.0, key="C minor")
    songs.song("02 Song.mp3", bpm=98.0, tags=("98", "F"))
    songs.finish()
    window = MainWindow(songs.service.session_factory)
    qtbot.addWidget(window)
    window.show()
    window.tools_wiring.open_tempo_key_run(songs.run_id)
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, TempoKeyWorkbench)
    settle(qtbot, page, lambda: page.stage == "review")
    assert _counts(page) == [1, 1, 0, 0, 0, 0]
    assert not page.chosen
    page.header.back_button.click()
    assert window.navigation.currentRow() == Workspace.HOME
    # The window keeps one page for the tool, and closes it with itself.
    window.tools_wiring.open_tempo_key()
    assert window.tools_workspace.pages.currentWidget() is page
    window.close()
    assert page._closed

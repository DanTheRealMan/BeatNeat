"""0.9.11: the songs of the Sound workshop: checked, reviewed, written and undone.

Nothing on this page may be false: "all well" only when every song of the scope was checked, a
tick only for a plan the person saw, and nothing is written without the question.
"""

from __future__ import annotations

from pathlib import Path
from time import perf_counter
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from tests.ui.measuring_pages import listed, settle, tick, walk
from tests.ui.sound_pages import (  # noqa: F401
    CHECK,
    FOLDER,
    PREVIEW,
    UNDO,
    WRITE,
    FakeRoom,
    FakeSound,
    check_songs,
    journal,
    song,
    steps_page,
)
from tests.ui.test_sound_listening import FakePlayer

from beatneat.automation.measured_writes import FileWrite
from beatneat.config import UserSettings
from beatneat.domain.sound_chain import (
    CutStep,
    LoudnessStep,
    SaveStep,
    SoundChain,
    SoundPlace,
    StepKind,
    ToneStep,
)
from beatneat.ui import measuring_page as pages
from beatneat.ui.action_availability import ReadOnlyReason
from beatneat.ui.sound_samples_panel import SoundSamplesPanel
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_CAR = SoundChain(
    steps=(CutStep(), LoudnessStep(target_lufs=-14), SaveStep()),
    place=SoundPlace.MIRROR_TREE,
    folder=r"E:\Car",
)
_IN_PLACE = SoundChain(steps=(ToneStep(), SaveStep()), place=SoundPlace.REPLACE)
_SCOPES = ("paths", "album", "folder", "library")

pytestmark = pytest.mark.usefixtures("journal")


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10), ("_LOOK_SECONDS", 0.0)):
        monkeypatch.setattr(pages, name, value)


def _open(
    qtbot: Any,
    service: FakeSound,
    chain: SoundChain = _CAR,
    *,
    says_yes: bool = True,
    scope: str = "library",
) -> tuple[SoundSteps, list[WriteConfirmationSpec]]:
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return says_yes

    page = steps_page(qtbot, service, confirm=confirm)
    page.resize(1240, 900)
    page.show()
    paths = [Path(item["path"]) for item in service.songs][:3]
    page.open_selection(paths, UserSettings(), selection_count=len(paths))
    page.tracks.album.setText("Paper Moons")
    page.tracks.folder.setText(FOLDER)
    page.tracks.choose(scope)
    page.show_chain(chain, StepKind.CUT, "")
    settle(qtbot, page)
    return page, asked


def _counts(page: SoundSteps) -> dict[str, int | None]:
    return {chip.value: page.group_chips.count(chip.value) for chip in page.group_chips.chips}


def _said(page: SoundSteps) -> str:
    """Every word that is on the page now."""

    return "\n".join(label.text() for label in page.findChildren(QLabel) if label.isVisible())


# Checking ---------------------------------------------------------------------------------------


def test_nothing_is_checked_or_written_by_itself(qtbot: Any) -> None:
    service = FakeSound()
    page, asked = _open(qtbot, service)
    page.tracks.choose("folder")
    page.show_chain(_IN_PLACE, StepKind.SAVE, "")
    settle(qtbot, page)
    assert not service.runs and not asked
    assert not page.bar.apply_button.isEnabled()


def test_a_check_lists_each_song_with_what_happens_to_it(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    assert page.summary.headline_label.text() == "6 songs chosen"
    check_songs(qtbot, page, service)
    request = service.called(CHECK)[0]
    assert request["request"]["scope"] == {"library": True}
    assert request["request"]["chain"]["place"] == "mirror_tree"
    assert "recipe_id" not in request["request"] and "readings_from" not in request
    assert _counts(page) == {
        "write": 3,
        "copy": 1,
        "held": 1,
        "refused": 1,
        "unneeded": 1,
        "written": 0,
    }
    assert listed(page) == [
        (
            "01 Lantern Song.flac",
            "FLAC, 24 bit, 96 kHz",
            "Cut silence 1.6 s at the start · Same loudness +5.4 dB · Save as MP3, about 245 kbps",
            "MP3, about 8.40 MB",
            "Changes the sound",
        ),
        (
            "02 Tidewater.flac",
            "FLAC, 24 bit, 96 kHz",
            "Cut silence 1.6 s at the start · Same loudness +5.4 dB · Save as MP3, about 245 kbps",
            "MP3, about 8.40 MB",
            "Changes the sound",
        ),
        (
            "03 Shoreline.mp3",
            "MP3 320 kbps",
            "Copied as it is",
            "MP3, about 48.0 MB",
            "Keeps the sound",
        ),
    ]
    assert page.bar.apply_button.text() == "Save 3 new files…"
    page.group_chips.buttons["refused"].click()
    settle(qtbot, page)
    assert "The file could not be read." in listed(page)[0][2]


def test_the_songs_appear_while_the_check_runs(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring")
    service.advance(2)
    qtbot.waitUntil(lambda: len(page.model.rows) == 2)
    assert not page.chosen and not page.bar.apply_button.isEnabled()
    page.run_line.pause_button.click()
    qtbot.waitUntil(lambda: page.stage == "paused")
    page.run_line.continue_button.click()
    settle(qtbot, page, lambda: bool(service.called("resume")) and page.stage == "measuring")
    service.advance(6)
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    assert len(service.called(CHECK)) == 1 and len(page.chosen) == 3


@pytest.mark.parametrize(
    ("chain", "said"),
    [
        (_CAR.placed(SoundPlace.MIRROR_TREE), "Choose the folder for the new files."),
        (
            _CAR.placed(SoundPlace.MIRROR_TREE, "Car"),
            "Choose the folder for the new files.",
        ),
    ],
)
def test_a_missing_folder_is_asked_for_before_anything_runs(
    qtbot: Any, chain: SoundChain, said: str
) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service, chain)
    assert not page.summary.check_button.isEnabled()
    assert said in _said(page)


@pytest.mark.parametrize(
    ("facts", "said"),
    [
        ({"missing": ["loudness", "tone"]}, "can't do this: Tone, Same loudness."),
        ({"blocked": "Set a recovery folder first."}, "Set a recovery folder first."),
        ({"page": "trim"}, "Audio leveling or Trim does this."),
    ],
)
def test_what_can_not_be_done_here_is_said_before_the_check(
    qtbot: Any, facts: dict[str, Any], said: str
) -> None:
    service = FakeSound()
    vars(service).update(facts)
    page, _asked = _open(qtbot, service)
    assert said in _said(page)
    assert not page.summary.check_button.isEnabled()


def test_songs_that_have_the_format_already_are_named_as_such(qtbot: Any) -> None:
    service = FakeSound()
    service.scope = {"total": 9, "potential_count": 0}
    page, _asked = _open(qtbot, service)
    assert "These songs have this format already. There is nothing to do." in _said(page)
    assert not page.summary.check_button.isEnabled()
    service.scope = {"total": 9, "potential_count": 6}
    page.settings_changed()
    settle(qtbot, page)
    assert "9 songs chosen · 3 have this format already" in _said(page)
    assert page.summary.check_button.isEnabled()


def test_the_next_check_need_not_read_the_same_songs_again(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    first = service.last
    page.show_chain(_CAR.without(StepKind.CUT), StepKind.SAVE, "recipe-1")
    settle(qtbot, page)
    assert "The steps changed. Check again to see what they do now." in _said(page)
    assert not page.bar.apply_button.isEnabled()
    page.change_button.setChecked(True)
    check_songs(qtbot, page, service)
    again = service.called(CHECK)[-1]
    assert again["readings_from"] == first and again["request"]["recipe_id"] == "recipe-1"
    assert page.bar.apply_button.isEnabled()


# "All is well" ------------------------------------------------------------------------------------


def _even() -> list[dict[str, Any]]:
    return [song(f"0{n} Pier.mp3", "unneeded", reason="It is loud enough.") for n in range(1, 4)]


@pytest.mark.parametrize("scope", _SCOPES)
def test_all_is_well_when_every_song_was_checked(qtbot: Any, scope: str) -> None:
    service = FakeSound(_even())
    page, _asked = _open(qtbot, service, scope=scope)
    check_songs(qtbot, page, service)
    assert page.steps.fact(PAGE_REVIEW) == "Nothing found" and not page.steps.partial
    assert page.bar.why_label.text() == "There is nothing to change."


def test_a_file_that_is_gone_is_named_and_missed_by_nobody(qtbot: Any) -> None:
    service = FakeSound(_even())
    service.gone = 2
    page, _asked = _open(qtbot, service)
    assert "2 files are no longer there" in _said(page), "said before the check too"
    check_songs(qtbot, page, service)
    assert "2 files are no longer there" in page.summary.note_label.text()


@pytest.mark.parametrize("scope", _SCOPES)
@pytest.mark.parametrize(
    "how",
    ["away", "stopped", "uncounted", "unread", "changed", "held", "refused", "lost"],
)
def test_all_is_never_well_while_a_song_is_open(qtbot: Any, scope: str, how: str) -> None:
    """Each way a song can go unchecked, in each scope."""

    songs = _even()
    more = {
        "unread": song("09 Gull.flac", "refused", why="unreadable"),
        "changed": song("09 Gull.flac", "refused", why="changed"),
        "held": song("09 Gull.flac", "held"),
        "refused": song("09 Gull.flac", "refused"),
    }
    if how in more:
        songs.append(more[how])
    service = FakeSound(songs)
    if how == "away":
        service.away = 2
    elif how == "stopped":
        service.stopped = True
    elif how == "uncounted":
        service.scope = {"checked_count": None}
    elif how == "lost":
        service.scope = {"checked_count": 2}
    page, _asked = _open(qtbot, service, scope=scope)
    check_songs(qtbot, page, service)
    assert not page.reached().whole and not page.bar.apply_button.isEnabled()
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    assert page.steps.fact(PAGE_REVIEW) != "Nothing found"
    assert page.bar.why_label.text() != "There is nothing to change."


# The question and the write -------------------------------------------------------------------


def test_only_the_ticked_plans_are_written_after_a_yes(qtbot: Any) -> None:
    service = FakeSound()
    page, asked = _open(qtbot, service, says_yes=False)
    check_songs(qtbot, page, service)
    tick(page, "01 Lantern Song.flac", "03 Shoreline.mp3")
    assert page.bar.apply_button.text() == "Save 2 new files…"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked) and page.stage == "review")
    assert service.called(PREVIEW)[0]["chosen"] == {
        rf"{FOLDER}\01 Lantern Song.flac": "plan of 01 Lantern Song.flac",
        rf"{FOLDER}\03 Shoreline.mp3": "plan of 03 Shoreline.mp3",
    }
    assert not service.called(WRITE), "a no writes nothing"
    question = asked[0]
    assert question.title == "Save 2 new files?" and question.confirm_label == "Save 2 new files"
    assert question.summary.startswith("Take all songs in the Library, cut silence at the start")
    assert "About 25.2 MB in new files. 90.0 GB are free there." in question.summary
    assert "1 song sounds different after this." in question.summary
    assert [(row.track, row.before, row.after) for row in question.rows] == [
        ("01 Lantern Song.flac", None, r"Car\01 Lantern Song.mp3"),
        ("03 Shoreline.mp3", None, r"Car\03 Shoreline.mp3"),
    ]
    assert question.rows[0].tooltip.endswith(r"→ E:\Car\01 Lantern Song.mp3")
    assert not question.no_undo and "The originals stay as they are." in question.reversibility
    assert question.problems == ()


def test_a_question_that_replaces_songs_says_what_they_lose(qtbot: Any) -> None:
    songs = [
        song("01 Lantern Song.flac", target=rf"{FOLDER}\01 Lantern Song.flac"),
        song("02 Tidewater.flac", target=rf"{FOLDER}\02 Tidewater.m4a", notes=["A note."]),
    ]
    service = FakeSound(songs)
    service.review = {
        "estimate": {"new_bytes": 5_000_000, "backup_bytes": 9_000_000, "free_bytes": 1_000}
    }
    page, asked = _open(qtbot, service, _IN_PLACE)
    check_songs(qtbot, page, service)
    assert page.bar.apply_button.text() == "Replace 2 songs…"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(asked) and page.stage == "review")
    question = asked[0]
    assert question.title == "Replace 2 songs?"
    assert question.unchanged
    assert question.problems == (
        "There may not be enough room: about 5.00 MB are needed and 1.00 KB are free.",
        "2 songs sound different after this.",
        "1 song: A note.",
    )
    assert question.steps[0] == "Keep a verified copy of each original."
    whole = rf"{FOLDER}\02 Tidewater.flac → {FOLDER}\02 Tidewater.m4a"
    assert question.rows[1].tooltip.endswith(whole)
    assert question.rows[1].before == r"Paper Moons\02 Tidewater.flac"
    assert question.rows[1].after == r"Paper Moons\02 Tidewater.m4a"
    assert question.reversibility == "Undo brings the originals back."


def test_what_was_not_written_comes_back_unticked_with_its_reason(qtbot: Any) -> None:
    service = FakeSound()
    second, third = (item["path"] for item in service.songs[1:3])
    service.left_out = {second: "The file changed since the check."}
    service.fails = {third: "The disk is full."}
    page, asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.called(WRITE)) and page.stage == "review")
    assert asked[0].problems == ("1 track is left out: The file changed since the check.",)
    assert [row.track for row in asked[0].rows] == [
        "01 Lantern Song.flac",
        "03 Shoreline.mp3",
    ]
    said = page.outcome.message_label.text()
    assert said.startswith("Saved 1 new file.") and "2" in said
    assert _counts(page)["write"] == 2 and _counts(page)["written"] == 1
    rows = {row.key: row for row in page.model.rows}
    assert set(rows) == {second, third} and not page.chosen
    assert page.model.left_out == {
        second: "The file changed since the check.",
        third: "The disk is full.",
    }
    assert page.bar.undo_button.isVisible()


def test_nothing_that_can_be_written_says_so(qtbot: Any) -> None:
    service = FakeSound()
    service.left_out = {item["path"]: "The file changed." for item in service.songs}
    page, asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.isVisible())
    assert not asked and not service.called(WRITE)
    assert "None of the ticked songs can be written now. No file changed." in _said(page)


def test_undo_takes_the_new_files_away_again(qtbot: Any) -> None:
    service = FakeSound()
    page, asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.called(WRITE)) and page.stage == "review")
    assert _counts(page)["write"] == 0 and _counts(page)["unneeded"] == 1
    page.group_chips.buttons["written"].click()
    settle(qtbot, page)
    assert [row[2] for row in listed(page)] == ["Saved"] * 3
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: bool(service.called(UNDO)) and page.stage == "review")
    assert asked[-1].summary == "3 new files go away. Their originals stay as they are."
    assert service.called(UNDO) == [{"operation_ids": ["op-3", "op-2", "op-1"]}]
    assert page.outcome.message_label.text() == "Took 3 new files away."
    assert _counts(page)["written"] == 0 and _counts(page)["write"] == 3
    assert not page.chosen, "what was undone is not ticked again by itself"


def test_the_undo_of_two_checks_says_what_happens_to_each_file(qtbot: Any) -> None:
    """The question goes by how each file was written, not by the steps that are shown now."""

    songs = [song("01 Lantern Song.flac"), song("02 Tidewater.flac")]
    service = FakeSound(songs)
    page, asked = _open(qtbot, service, _IN_PLACE)
    check_songs(qtbot, page, service)
    tick(page, "01 Lantern Song.flac")
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(service.called(WRITE)) == 1 and page.stage == "review")
    page.show_chain(_CAR, StepKind.CUT, "")
    page.start_over()
    assert page.bar.undo_button.isVisible() and not page.has_readings
    page.bar.undo_button.click()  # "1 original", although the steps make copies now
    settle(qtbot, page, lambda: len(service.called(UNDO)) == 1 and page.stage == "setup")
    assert asked[-1].summary == "1 original comes back, exactly as it was."
    assert page.outcome.message_label.text() == "Brought 1 original back."

    for chain in (_IN_PLACE, _CAR):
        page.start_over()
        page.show_chain(chain, StepKind.SAVE, "")
        check_songs(qtbot, page, service)
        tick(page, "01 Lantern Song.flac" if chain.in_place else "02 Tidewater.flac")
        before = len(service.called(WRITE))
        page.bar.apply_button.click()
        settle(
            qtbot,
            page,
            lambda count=before: len(service.called(WRITE)) > count and page.stage == "review",
        )
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: len(service.called(UNDO)) == 2 and page.stage == "review")
    assert asked[-1].summary == (
        "1 original comes back, exactly as it was. "
        "1 new file goes away. Its original stays as it is."
    )
    said = page.outcome.message_label.text()
    assert said == "Brought 1 original back. Took 1 new file away."


def test_songs_without_an_undo_wait_for_a_tick_and_are_said_before(qtbot: Any) -> None:
    songs = [song("01 Lantern Song.flac"), song("02 Tidewater.flac", can_undo=False)]
    service = FakeSound(songs)
    page, asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    # Even a service that asks for a tick gets none for a song without an Undo.
    assert [row.key for row in page.chosen] == [songs[0]["path"]]
    assert "Can be undone" not in _said(page)
    page.model.set_ticks(row.key for row in page.ready_rows)
    page._update()
    assert "1 of the ticked songs has no Undo." in _said(page)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.called(WRITE)) and page.stage == "review")
    assert asked[0].no_undo and "1 of these songs has no Undo." in asked[0].reversibility
    assert "1 of these songs has no Undo." in page.outcome.message_label.text()
    assert _counts(page)["written"] == 2, "a file without an Undo was written all the same"
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: bool(service.called(UNDO)) and page.stage == "review")
    assert service.called(UNDO) == [{"operation_ids": ["op-1"]}]
    assert _counts(page)["written"] == 1


def test_a_write_without_any_undo_says_so_and_offers_none(qtbot: Any) -> None:
    service = FakeSound([song("01 Lantern Song.flac", can_undo=False)])
    page, asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.model.set_ticks(row.key for row in page.ready_rows)
    page._update()
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.called(WRITE)) and page.stage == "review")
    assert asked[0].no_undo and asked[0].reversibility == "There is no Undo for this."
    assert not page.bar.undo_button.isVisible()
    assert _counts(page)["written"] == 1 and "Saved 1 new file." in _said(page)


def test_a_lost_answer_is_read_from_the_journal(qtbot: Any, journal: Any) -> None:  # noqa: F811
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    first = service.songs[0]["path"]
    service.at_once.discard(WRITE)
    service.results[WRITE] = lambda _asked: {}
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.stage == "writing")
    journal.files = (FileWrite(first, "written", "op-1", ""),)
    service.written["op-1"] = first
    service.finish(status="failed", error={"message": "The server stopped."})
    settle(qtbot, page, lambda: page.stage == "review")
    assert _counts(page)["written"] == 1 and _counts(page)["write"] == 2
    # The write never got to the other two, so their ticks stay as the person left them.
    assert {row.key for row in page.chosen} == {item["path"] for item in service.songs[1:3]}


def test_a_song_in_doubt_is_named_as_such_and_never_counted_as_saved(
    qtbot: Any,
    journal: Any,  # noqa: F811
) -> None:
    service = FakeSound()
    first = service.songs[0]["path"]
    service.fails = {first: "The computer was turned off."}
    journal.files = (FileWrite(first, "unfinished", "op-9", "The computer was turned off."),)
    journal.in_doubt = {"op-9"}
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(service.called(WRITE)) and page.stage == "review")
    said = _said(page)
    assert "Saved 2 new files." in said
    assert "1 in doubt: 01 Lantern Song.flac. The computer was turned off." in said
    assert _counts(page)["written"] == 2 and first not in {row.key for row in page.chosen}
    assert page.bar.undo_button.isVisible()


def test_a_window_that_only_reads_asks_before_it_checks(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    questions: list[str] = []

    def blocker(action: str, _again: Any) -> str:
        return ReadOnlyReason("This window only reads.", action, lambda: questions.append(action))

    page.write_blocker = blocker
    page.refresh_write_access()
    assert not page.summary.check_button.isEnabled()
    assert page.notice.isVisible() and page.notice.switch_button.isVisible()
    assert page.notice.accessibleDescription() == "This window only reads."
    assert not questions and not service.runs
    page.notice.switch_button.click()
    settle(qtbot, page)
    assert questions == ["make changes with this tool"] and not service.runs


# The pane, the picture and the rest -----------------------------------------------------------


def test_the_pane_names_each_step_what_is_left_out_and_the_mark(qtbot: Any, tmp_path: Path) -> None:
    songs = [
        song(
            "01 Lantern Song.flac",
            left_out=[{"step": "range", "reason": "The song is even enough."}],
            notes=["Made 0.5 dB quieter, so that the new file doesn't clip."],
            mark="adds",
        )
    ]
    service = FakeSound(songs)
    page, _asked = _open(qtbot, service)
    room = FakeRoom(tmp_path)
    page.set_listening(SoundSamplesPanel(FakePlayer(), room))
    check_songs(qtbot, page, service)
    page.table.selectRow(0)
    said = _said(page)
    assert "Left out: The song is even enough." in said and "Lift quiet parts" in said
    assert "Made 0.5 dB quieter" in said and "Adds new sound" in said
    assert "+5.4 dB" in said and r"E:\Car\01 Lantern Song.mp3" in said
    assert page.listening is not None
    page.listening.make_button.click()
    qtbot.waitUntil(lambda: bool(room.asked))
    assert room.asked == [(page.run["run_id"], songs[0]["path"], None)]
    spoken = page.picture.accessibleName()
    assert "Loudness: -19.4 LUFS, then -14.0 LUFS" in spoken
    assert "Quiet to loud: 9.1 LU." in spoken, "a value nobody knows yet is not guessed"
    assert not page.picture.grab().isNull()


def test_the_picture_draws_nothing_that_is_not_known(qtbot: Any) -> None:
    service = FakeSound([song("05 Gull.flac", "refused", before=None)])
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    page.group_chips.buttons["refused"].click()
    settle(qtbot, page)
    page.table.selectRow(0)
    assert not page.picture_card.isVisible() and page.picture.lines == ()


def test_the_spread_shows_beside_the_settings_with_the_target_of_the_step(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    assert not page.spread.isVisible()
    page.change_button.setChecked(True)
    settle(qtbot, page)
    assert page.spread.isVisible() and page.spread.chart.target == -14
    assert sum(page.spread.counts) == 3


def test_an_earlier_check_opens_with_its_steps(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    check_songs(qtbot, page, service)
    other = steps_page(qtbot, service)
    other.resize(1240, 900)
    other.show()
    opened: list[SoundChain] = []
    other.chain_opened.connect(opened.append)
    other.open_selection((), UserSettings())
    settle(qtbot, other)
    other.open_run(service.last)
    settle(qtbot, other, lambda: other.stage == "review")
    assert opened == [_CAR] and other.chain == _CAR
    assert _counts(other)["write"] == 3 and len(service.called(CHECK)) == 1
    assert other.bar.apply_button.isEnabled()


def test_it_works_with_the_keyboard_alone(qtbot: Any) -> None:
    service = FakeSound()
    page, _asked = _open(qtbot, service)
    walk(qtbot, page, "before the check")
    check_songs(qtbot, page, service)
    walk(qtbot, page, "review")


def test_ten_thousand_songs_are_listed_in_a_moment(qtbot: Any) -> None:
    songs = [song(f"{n:05} Song.flac") for n in range(10_000)]
    service = FakeSound(songs)
    page, _asked = _open(qtbot, service)
    began = perf_counter()
    check_songs(qtbot, page, service)
    settle(qtbot, page, lambda: len(page.model.rows) == 10_000)
    assert perf_counter() - began < 12
    assert _counts(page)["write"] == 10_000 and len(page.chosen) == 10_000
    began = perf_counter()
    page.bar.all_button.click()  # "Tick none"
    page.bar.all_button.click()
    assert len(page.chosen) == 10_000
    page.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    page.table.grab()
    assert perf_counter() - began < 2


def test_combined_recipe_labels_the_audio_target(qtbot: Any) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel

    from beatneat.ui.messages_settings import TOOL_AUDIO_TARGET

    page, _ = _open(qtbot, FakeSound())
    page.show_step(StepKind.LOUDNESS)
    target = page.step_settings.findChild(QComboBox, "soundLoudnessTarget")
    assert target and target.accessibleName() == TOOL_AUDIO_TARGET()
    assert any(
        label.buddy() is target and label.text() == TOOL_AUDIO_TARGET()
        for label in page.step_settings.findChildren(QLabel)
    )
    assert target.currentData() == -14

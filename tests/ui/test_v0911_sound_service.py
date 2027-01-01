"""0.9.11: the songs page of the Sound workshop with the real service: count, check, list, preview.

No file is written here: ``test_v0911_sound_page_writes.py`` does that."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.sound_fixtures import OldAbilities
from tests.ui.measuring_pages import listed, settle
from tests.ui.sound_pages import (  # noqa: F401
    CHECK,
    PLAN,
    PREVIEW,
    ROWS,
    WRITE,
    FakeSound,
    RealSound,
    check_folder,
    chip_counts,
    journal,
    real_sound,
    show_steps,
    song,
    steps_page,
)

from beatneat.config import UserSettings
from beatneat.domain.sound_chain import (
    LoudnessStep,
    RangeStep,
    SaveStep,
    SoundChain,
    SoundPlace,
    StepKind,
    to_document,
)
from beatneat.ui import measuring_page as pages
from beatneat.ui import sound_calls as calls
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW

_LOUD = LoudnessStep(target_lufs=-18)
_NEW = SoundChain(steps=(_LOUD, SaveStep()))

pytestmark = pytest.mark.usefixtures("journal")


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10), ("_LOOK_SECONDS", 0.0)):
        monkeypatch.setattr(pages, name, value)


def _said(page: SoundSteps) -> str:
    return "\n".join(label.text() for label in page.findChildren(QLabel) if label.isVisible())


def test_a_song_that_can_not_be_read_keeps_the_all_clear_away(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    real_sound.song("01 Lantern.wav", level_db=-18)
    real_sound.song("02 Gull.wav")
    real_sound.engine.fail = {"look": ("02 Gull.wav",)}
    page, _asked = show_steps(qtbot, real_sound, SoundChain(steps=(_LOUD, SaveStep())))
    check_folder(qtbot, page, real_sound)
    counts = chip_counts(page)
    assert counts["refused"] == 1 and not page.reached().whole
    assert page.steps.partial == {PAGE_CHECK, PAGE_REVIEW}
    page.group_chips.buttons["refused"].click()
    settle(qtbot, page)
    assert listed(page)[0][0] == "02 Gull.wav" and listed(page)[0][2]


def test_songs_that_have_the_format_are_counted_before_and_after(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    real_sound.song("01 Lantern.flac")
    real_sound.song("02 Tidewater.flac")
    page, _asked = show_steps(qtbot, real_sound, SoundChain(steps=(SaveStep(),)))
    assert "These songs have this format already. There is nothing to do." in _said(page)
    assert not page.summary.check_button.isEnabled()
    real_sound.song("03 Shoreline.wav")
    page.settings_changed()
    settle(qtbot, page)
    assert "3 songs chosen · 2 have this format already" in _said(page)
    check_folder(qtbot, page, real_sound)
    counts = chip_counts(page)
    assert (counts["write"], counts["unneeded"]) == (1, 2)
    assert page.reached().whole


@pytest.mark.parametrize(
    ("chain", "said"),
    [
        (SoundChain(steps=(_LOUD,)), "same names"),
        (SoundChain(steps=(SaveStep(),), place=SoundPlace.MIRROR_TREE), "Choose the folder"),
        (SoundChain(steps=(_LOUD,), place=SoundPlace.REPLACE), "Audio leveling or Trim does this."),
    ],
    ids=["beside itself", "no folder", "another page"],
)
def test_what_can_not_start_is_said_before(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
    chain: SoundChain,
    said: str,
) -> None:
    real_sound.song("01 Lantern.wav")
    page, _asked = show_steps(qtbot, real_sound, chain)
    assert said in _said(page) and not page.summary.check_button.isEnabled()


def test_new_files_without_room_are_not_asked_about(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.automation import sound_operations

    real_sound.song("01 Lantern.wav")
    page, asked = show_steps(qtbot, real_sound, _NEW)
    check_folder(qtbot, page, real_sound)
    monkeypatch.setattr(sound_operations, "free_bytes", lambda _folder: 10)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.isVisible())
    assert not asked and not real_sound.called(WRITE)
    assert "free, and the new files need about" in page.outcome.message_label.text()


def test_the_next_check_reads_nothing_again(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    real_sound.song("01 Lantern.wav")
    page, _asked = show_steps(qtbot, real_sound, _NEW)
    check_folder(qtbot, page, real_sound)
    real_sound.engine.calls.clear()
    page.show_chain(
        SoundChain(steps=(LoudnessStep(target_lufs=-14), SaveStep())), StepKind.LOUDNESS, ""
    )
    settle(qtbot, page)
    assert "The steps changed. Check again" in _said(page)
    page.change_button.setChecked(True)
    check_folder(qtbot, page, real_sound)
    assert real_sound.engine.calls == [] and chip_counts(page)["write"] == 1


def test_an_earlier_check_opens_with_its_steps(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    real_sound.song("01 Lantern.wav")
    page, _asked = show_steps(qtbot, real_sound, _NEW)
    check_folder(qtbot, page, real_sound)
    run_id = real_sound.service.list_operation_runs(operation=CHECK)["runs"][0]["run_id"]
    other = steps_page(qtbot, real_sound)
    other.show()
    other.open_selection((), UserSettings())
    settle(qtbot, other)
    other.open_run(run_id)
    settle(qtbot, other, lambda: other.has_readings)
    assert other.chain == _NEW and chip_counts(other)["write"] == 1


def test_only_the_chosen_kinds_of_files_are_checked(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    for name in ("01 Lantern.wav", "02 Gull.wave", "03 Tidewater.mp3", "04 Salt.aif"):
        real_sound.song(name)
    page, _asked = show_steps(qtbot, real_sound, _NEW)
    names = {kind: button.text().split() for kind, button in page.kinds.buttons.items()}
    assert names == {"wav": ["WAV", "2"], "aiff": ["AIFF", "1"], "mp3": ["MP3", "1"]}
    assert page.kinds.every() and page.summary.headline_label.text() == "4 songs chosen"
    page.kinds.buttons["mp3"].click()
    settle(qtbot, page)
    page.kinds.buttons["aiff"].click()
    settle(qtbot, page)
    assert page.summary.headline_label.text() == "2 songs chosen"
    assert set(page.kinds.buttons) == {"wav", "aiff", "mp3"}, "the others can come back"
    page.kinds.buttons["wav"].click()
    settle(qtbot, page)
    assert "Choose at least one kind of file." in _said(page)
    assert not page.summary.check_button.isEnabled()
    page.kinds.buttons["wav"].click()
    check_folder(qtbot, page, real_sound)
    assert sorted(row[0] for row in listed(page)) == ["01 Lantern.wav", "02 Gull.wave"]

    # The check opens again with the kinds it was made with.
    run_id = real_sound.service.list_operation_runs(operation=CHECK)["runs"][0]["run_id"]
    other = steps_page(qtbot, real_sound)
    other.show()
    other.open_selection((), UserSettings())
    settle(qtbot, other)
    other.open_run(run_id)
    settle(qtbot, other, lambda: other.has_readings)
    assert other.kinds.chosen() == {"wav"} and not other.kinds.isHidden()


def test_songs_with_more_channels_than_this_ffmpeg_can_do_are_said_before_the_check(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    for number, channels in enumerate((2, 6), 1):
        real_sound.song(f"0{number} Lantern.wav", channels=channels)
    real_sound.service.invoke("library.scan", {"roots": [str(real_sound.folder)]})
    real_sound.engine.can = OldAbilities()
    closer = SoundChain(steps=(RangeStep(), SaveStep()))
    page, _asked = show_steps(qtbot, real_sound, closer)
    said = "1 song has more than two channels"
    assert page.summary.headline_label.text() == "2 songs chosen"
    assert said in _said(page) and page.summary.check_button.isEnabled()
    page.show_chain(_NEW, StepKind.SAVE, "")
    settle(qtbot, page)
    assert said not in _said(page)
    page.show_chain(closer, StepKind.SAVE, "")
    check_folder(qtbot, page, real_sound)
    assert chip_counts(page)["refused"] == 1
    page.group_chips.buttons["refused"].click()
    settle(qtbot, page)
    assert [row[0] for row in listed(page)] == ["02 Lantern.wav"]
    assert "doesn't say which loudspeakers" in listed(page)[0][2]


# The made-up service ------------------------------------------------------------------------------


def test_the_made_up_service_answers_like_the_real_one(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    """Tests of rare cases use ``FakeSound``. A name that only one of the two knows shows here."""

    real_sound.song("01 Lantern.wav")
    page, _asked = show_steps(qtbot, real_sound, _NEW)
    check_folder(qtbot, page, real_sound)
    fake = FakeSound([song("01 Lantern.flac")])
    asked = {"request": calls.request({"library": True}, _NEW)["request"]}
    run = real_sound.service.list_operation_runs(operation=CHECK)["runs"][0]
    run_id = run["run_id"]
    real_run = real_sound.service.get_operation_run(run_id)
    fake_run = fake.submit_operation_run
    fake.operation_runs.background = True
    fake_id = fake_run(CHECK, asked, transport="desktop")["run_id"]
    fake.finish(fake_id)

    real_rows = real_sound.service.invoke(ROWS, {"check_run_id": run_id})
    fake_rows = fake.invoke(ROWS, {"check_run_id": fake_id, "offset": 0, "limit": 10})
    real_row, fake_row = real_rows["items"][0], fake_rows["items"][0]
    pairs = {
        "plan": (real_sound.service.invoke(PLAN, asked), fake.invoke(PLAN, asked)),
        "check": (real_run["result"], fake.runs[fake_id]["result"]),
        "rows": (real_rows, fake_rows),
        "row": (real_row, fake_row),
        "before": (real_row["before"], fake_row["before"]),
        "after": (real_row["after"], fake_row["after"]),
        "step": (real_row["steps"][0], fake_row["steps"][0]),
        "preview": (
            real_sound.service.invoke(PREVIEW, {"check_run_id": run_id, "chosen": None}),
            fake._preview({"chosen": {fake_row["path"]: fake_row["change"]}}),
        ),
    }
    invented = {name: sorted(set(made) - set(real)) for name, (real, made) in pairs.items()}
    assert invented == {name: [] for name in pairs}
    assert set(real_rows["counts"]) == set(fake_rows["counts"]) == set(calls.STATES)
    assert real_run["arguments"]["request"]["chain"] == to_document(_NEW)

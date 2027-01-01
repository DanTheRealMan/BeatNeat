"""0.9.11: the songs page of the Sound workshop writes and undoes for real: the real service, the
real sound engine, made-up songs. After each step the numbers are those of the files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.measuring_pages import listed, settle, tick
from tests.ui.sound_pages import (  # noqa: F401
    PREVIEW,
    ROWS,
    UNDO,
    WRITE,
    RealSound,
    check_folder,
    chip_counts,
    show_steps,
    steps_page,
    whole_sound,
)

from beatneat.config import UserSettings
from beatneat.domain.sound_chain import LoudnessStep, SaveStep, SoundChain, SoundPlace
from beatneat.ui import measuring_page as pages
from beatneat.ui.sound_steps import SoundSteps

_LOUD = LoudnessStep(target_lufs=-18)
_COPIES = SoundChain(steps=(_LOUD, SaveStep()))
_IN_PLACE = SoundChain(steps=(_LOUD, SaveStep()), place=SoundPlace.REPLACE)


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10), ("_LOOK_SECONDS", 0.0)):
        monkeypatch.setattr(pages, name, value)


def _files(service: RealSound) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(service.folder.iterdir())}


def _numbers(page: SoundSteps) -> dict[str, int | None]:
    """The chips that count a song."""

    return {name: count for name, count in chip_counts(page).items() if count}


def _apply(qtbot: Any, page: SoundSteps, service: RealSound) -> None:
    before = len(service.called(WRITE))
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: len(service.called(WRITE)) > before and page.stage == "review")


def _undo(qtbot: Any, page: SoundSteps, service: RealSound) -> None:
    before = len(service.called(UNDO))
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: len(service.called(UNDO)) > before and page.stage == "review")


def _names(qtbot: Any, page: SoundSteps, group: str) -> list[str]:
    page.group_chips.buttons[group].click()
    settle(qtbot, page)
    return [row[0] for row in listed(page)]


def _open(qtbot: Any, service: RealSound, chain: SoundChain) -> tuple[SoundSteps, list[Any]]:
    return show_steps(qtbot, service, chain, session_factory=service.service.session_factory)


def test_check_review_write_and_undo(qtbot: Any, whole_sound: RealSound) -> None:  # noqa: F811
    paths = [Path(whole_sound.song(f"0{n} Lantern.wav")) for n in range(1, 5)]
    page, asked = _open(qtbot, whole_sound, _COPIES)
    assert page.summary.headline_label.text() == "4 songs chosen"
    check_folder(qtbot, page, whole_sound)
    assert _numbers(page) == {"write": 4}
    first = listed(page)[0]
    assert first[0] == "01 Lantern.wav" and first[1] == "PCM, 16 bit, 8 kHz"
    assert "Same loudness +" in first[2] and "Save as FLAC" in first[2]
    assert first[3].startswith("FLAC, about") and first[4] == "Changes the sound"

    # One song changes between the check and Apply: it is left out with the reason.
    paths[1].write_bytes(paths[1].read_bytes() + b"\0\0")
    before = _files(whole_sound)
    _apply(qtbot, page, whole_sound)
    question = asked[0]
    assert question.title == "Save 3 new files?"
    assert [row.track for row in question.rows] == [paths[n].name for n in (0, 2, 3)]
    assert question.rows[0].tooltip.endswith(f"→ {paths[0].with_suffix('.flac')}")
    assert "The song changed after the check" in question.problems[0]
    assert "Undo" in question.reversibility and not question.no_undo
    sent = whole_sound.called(PREVIEW)[0]
    rows = whole_sound.service.invoke(ROWS, {"check_run_id": sent["check_run_id"]})["items"]
    assert sent["chosen"] == {row["path"]: row["change"] for row in rows}

    # The three new files are there, each song is counted once, and the original is untouched.
    now = _files(whole_sound)
    made = {f"0{n} Lantern.flac" for n in (1, 3, 4)}
    assert set(now) - set(before) == made and all(now[name][:4] == b"fLaC" for name in made)
    assert {name: now[name] for name in before} == before
    assert _numbers(page) == {"write": 1, "written": 3}, page.outcome.message_label.text()
    assert _names(qtbot, page, "written") == [paths[n].name for n in (0, 2, 3)]
    assert _names(qtbot, page, "write") == [paths[1].name]

    # After the Undo the page says that these songs need another check, and offers no write.
    _undo(qtbot, page, whole_sound)
    assert _files(whole_sound) == before
    assert _numbers(page) == {"write": 1, "held": 3}
    assert _names(qtbot, page, "held") == [paths[n].name for n in (0, 2, 3)]


def test_songs_are_written_in_two_parts_and_each_is_counted_once(
    qtbot: Any,
    whole_sound: RealSound,  # noqa: F811
) -> None:
    for number, level in enumerate((-30, -28, -26, -18), 1):
        whole_sound.song(f"0{number} Gull.wav", level_db=level)
    Path(whole_sound.song("05 Gull.wav", level_db=-24)).write_bytes(b"not a song")
    before = _files(whole_sound)
    page, asked = _open(qtbot, whole_sound, _IN_PLACE)
    check_folder(qtbot, page, whole_sound)
    checked = _numbers(page)
    assert sum(filter(None, checked.values())) == 5 and checked["write"] == 4

    tick(page, "01 Gull.wav", "02 Gull.wav")
    _apply(qtbot, page, whole_sound)
    assert asked[-1].title and _numbers(page) == {**checked, "write": 2, "written": 2}
    tick(page, "03 Gull.wav")
    _apply(qtbot, page, whole_sound)
    assert _numbers(page) == {**checked, "write": 1, "written": 3}
    assert sorted(_files(whole_sound)) == [
        "01 Gull.flac",
        "02 Gull.flac",
        "03 Gull.flac",
        "04 Gull.wav",
        "05 Gull.wav",
    ]

    # A page that is opened later knows only the journal: nothing to do for them, once each.
    run_id = str(page.run["run_id"])
    later = steps_page(qtbot, whole_sound, session_factory=whole_sound.service.session_factory)
    later.show()
    later.open_selection((), UserSettings())
    settle(qtbot, later)
    later.open_run(run_id)
    settle(qtbot, later, lambda: later.has_readings)
    assert _numbers(later) == {**checked, "write": 1, "unneeded": 3}
    assert _names(qtbot, later, "unneeded") == [f"0{n} Gull.wav" for n in (1, 2, 3)]
    assert listed(later)[0][2] == "It is written."

    _undo(qtbot, page, whole_sound)
    assert _files(whole_sound) == before
    assert _numbers(page) == {**checked, "write": 1, "held": 3}

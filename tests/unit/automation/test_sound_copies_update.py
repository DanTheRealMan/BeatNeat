"""Copies take over what was corrected in their originals, against a made-up part 3."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.sound_workshop import Workshop, open_workshop

from beatneat.automation import sound_copies_update, sound_new_songs
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.sound_copies_update import SOUND_COPIES_UPDATE, SoundCopiesUpdate


@dataclass(frozen=True)
class Copy:
    copy: Path
    original: Path
    status: str = "behind"
    reason: str = ""


@dataclass(frozen=True)
class Update:
    copy: Copy
    status: str
    reason: str = ""
    operation_id: str | None = None
    changed: tuple[str, ...] = ()
    stays: tuple[str, ...] = ()


@dataclass(frozen=True)
class Behind:
    copies: tuple[Copy, ...]
    checked: int


@dataclass
class Copies:
    copies: list[Copy] = field(default_factory=list)
    checked: int = 0
    becomes: str = "updated"
    asked: list[Any] = field(default_factory=list)
    stop_after: int = 1 << 30

    def copies_behind(self, _sessions: Any, originals: Collection[Path] | None = None) -> Behind:
        self.asked.append(originals)
        return Behind(tuple(self.copies), self.checked)

    def update_copies(
        self, _sessions: Any, _transactions: Any, copies: Sequence[Copy], **more: Any
    ) -> Iterator[Update]:
        for copy in list(copies):
            if more["should_stop"]() or self.stop_after <= 0:
                return
            self.stop_after -= 1
            if copy.status != "behind":
                yield Update(copy, copy.status, copy.reason)
                continue
            if self.becomes == "updated":
                self.copies.remove(copy)
            yield Update(copy, self.becomes, "", "0" * 32, ("title",))


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    with open_workshop(tmp_path, monkeypatch) as found:
        yield found


@pytest.fixture
def copies(monkeypatch: pytest.MonkeyPatch) -> Copies:
    found = Copies()
    monkeypatch.setattr(sound_copies_update, "followers", lambda: found)
    return found


def _run(workshop: Workshop, **asked: Any) -> dict[str, Any]:
    run = workshop.service.invoke(SOUND_COPIES_UPDATE, asked)
    return workshop.service.get_operation_run(run["run_id"], wait_seconds=60)


def test_every_copy_is_listed_with_what_became_of_it(workshop: Workshop, copies: Copies) -> None:
    song = workshop.song("one.wav")
    phone = song.parent.with_name("Phone")
    copies.checked = 9
    copies.copies = [
        Copy(phone / "one.mp3", song),
        Copy(phone / "two.mp3", song, "edited", "Somebody changed this copy since."),
        Copy(phone / "three.mp3", song, "away", "Its drive doesn't answer."),
        Copy(phone / "four.mp3", song, "missing", "The copy isn't there any more."),
    ]
    done = _run(workshop, originals=[str(song)])
    assert done["status"] == "completed", done["error"]
    result = done["result"]
    assert [item["state"] for item in result["items"]] == ["updated", "edited", "away"]
    assert [item["can_undo"] for item in result["items"]] == [True, False, False]
    assert result["items"][1]["message"] == "Somebody changed this copy since."
    assert (result["counts"]["updated"], result["counts"]["edited"]) == (1, 1)
    assert result["counts"]["missing"] == 1  # a person may delete a copy: it is only counted
    assert set(result["counts"]) == {
        "updated", "current", "edited", "missing", "away", "unsure", "failed",
    }  # fmt: skip
    assert (result["checked_count"], result["total"], result["stopped"]) == (9, 3, False)
    assert copies.asked == [(song,)]


def test_without_a_recovery_folder_nothing_is_written(
    workshop: Workshop, copies: Copies, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = workshop.song("one.wav")
    copies.copies = [Copy(song.with_suffix(".mp3"), song)]
    monkeypatch.setattr(FormatConversionOperations, "_recovery_root", lambda _self, _settings: None)
    done = _run(workshop)
    assert done["status"] in {"failed", "refused"} and copies.copies
    assert sound_copies_update.NO_RECOVERY in str(done["error"])


def test_a_correction_is_taken_over_by_itself_and_only_once(
    workshop: Workshop, copies: Copies
) -> None:
    song, now = workshop.song("one.wav"), datetime.now(UTC)
    copies.copies, copies.becomes = [Copy(song.with_suffix(".mp3"), song)], "unsure"
    task = SoundCopiesUpdate(workshop.service)

    def look(minutes: int) -> str:
        return task.look(now + timedelta(minutes=minutes), transport="test", scheduled_by="test")

    assert [look(0), look(5), look(16)] == ["updates", "waits", "nothing_new"]
    assert look(32) == "nothing_new"
    song.write_bytes(song.read_bytes() + b"\0\0")  # its original was changed once more
    assert look(48) == "updates"
    copies.becomes = "updated"
    assert look(48 + 24 * 60) == "updates"  # tried again after a day
    assert look(64 + 24 * 60) == "nothing_new" and not copies.copies


def test_the_look_of_the_writing_program_takes_both(workshop: Workshop, copies: Copies) -> None:
    song = workshop.song("one.wav")
    copies.copies = [Copy(song.with_suffix(".mp3"), song)]
    workshop.service.derived_writes_gate = lambda: True
    assert sound_new_songs.tick(workshop.service)["copies"] == "updates"
    runs = workshop.service.list_operation_runs(operation=SOUND_COPIES_UPDATE)["runs"]
    assert not copies.copies, workshop.service.get_operation_run(runs[0]["run_id"])["error"]


def test_a_job_that_changed_files_brings_the_look_forward(
    workshop: Workshop, copies: Copies, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, now, mark = workshop.song("one.wav"), datetime.now(UTC), [1]
    monkeypatch.setattr(sound_copies_update, "recovery_journal_mark", lambda _s: tuple(mark))
    task, works = SoundCopiesUpdate(workshop.service), [True]

    def look(minutes: int) -> str:
        return task.look(now + timedelta(minutes=minutes), transport="test", scheduled_by="test")

    assert [look(0), look(2)] == ["nothing_new", "waits"]
    copies.copies, mark[0] = [Copy(song.with_suffix(".mp3"), song)], 2
    with monkeypatch.context() as scoped:
        scoped.setattr(SoundCopiesUpdate, "_a_job_works", lambda _self: works[0])
        assert look(4) == "waits"  # that job still writes
        works[0] = False
        assert look(6) == "updates"
    assert not copies.copies

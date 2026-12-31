"""0.9.10: every Apply of Mood and of BPM and key is one recorded run, with one Undo."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from tests.unit.automation.mood_songs import mood_library, reading
from tests.unit.automation.tempo_key_songs import TempoSongs

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import tag_batch_writes
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.bulk_write_runs import (
    MOOD_FILL,
    TEMPO_KEY_FILL,
    BulkWriteRuns,
    FileRun,
    FillGroup,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import ProviderCacheRepository

_NAMES = ("Quiet Hours", "Lantern", "Tidewater", "Driftwood")


class Songs:
    """Songs that one of the two tools can write, all at once or some of them."""

    def __init__(
        self, service: AutomationService, tool: str, paths: list[Path], measured: str | None
    ) -> None:
        self.service = service
        self.tool = tool
        self.paths = paths
        self.provider = MOOD_FILL if tool == "mood" else TEMPO_KEY_FILL
        self._asked = {} if measured is None else {"run_id": measured}

    def plan(self, *paths: Path) -> str:
        found = self.service.invoke(
            f"library.{self.tool}.batch.preview",
            {**self._asked, "paths": [str(path) for path in paths or self.paths]},
        )
        assert found["ready_count"] == len(paths or self.paths)
        return str(found["confirmation_id"])

    def write(self, *paths: Path) -> dict[str, Any]:
        """Apply, however the run ends."""

        return self.service.submit_operation_run(
            f"library.{self.tool}.batch.execute", {"confirmation_id": self.plan(*paths)}
        )

    def undo(self, **named: Any) -> dict[str, Any]:
        run = self.service.invoke(f"library.{self.tool}.batch.undo", named)
        assert run["status"] == "completed", run
        return dict(run["result"])

    def writes(self, **asked: Any) -> list[dict[str, Any]]:
        return list(self.service.invoke(f"library.{self.tool}.batch.writes", asked)["writes"])

    @property
    def runs(self) -> BulkWriteRuns:
        return BulkWriteRuns(self.service.session_factory)

    def recorded(self, run_id: str) -> list[str]:
        return [chunk.chunk_operation_id for chunk in self.runs.chunks(run_id)]

    def forget(self, *what: str) -> None:
        """What an older version, or the time that passed, leaves out."""

        with self.service.session_factory.begin() as session:
            for table in what:
                session.execute(text(f"DELETE FROM {table}"))


@pytest.fixture(params=["mood", "tempo_key"])
def songs(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Songs]:
    if request.param == "mood":
        calm = reading(("Low", 0.9), ("Positive", 0.9), "Calm")
        with mood_library(tmp_path, dict.fromkeys(_NAMES, calm)) as (service, paths):
            yield Songs(service, "mood", [paths[name] for name in _NAMES], None)
        return
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-one-run")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        measured = TempoSongs(service, seeded.source_path)
        paths = [measured.song(f"{name}.mp3", bpm=90.0, key="A minor") for name in _NAMES]
        for _path, heard in measured.heard:
            heard["tag_comparison"]["proposed"] = {"bpm": 90, "initial_key": "Am"}
        measured.begin()
        measured.finish()
        yield Songs(service, "tempo_key", paths, measured.run_id)


def _receipts(run: dict[str, Any]) -> list[str]:
    return [item["operation_id"] for item in run["result"]["items"] if "operation_id" in item]


def _fail_at(monkeypatch: pytest.MonkeyPatch, place: int, error: Exception) -> None:
    write, begun = TempoKeyOperations._execute_claimed_track, []

    def broken(self: TempoKeyOperations, path: Path, payload: Any) -> Any:
        begun.append(path)
        if len(begun) == place:
            raise error
        return write(self, path, payload)

    monkeypatch.setattr(TempoKeyOperations, "_execute_claimed_track", broken)


def test_an_apply_is_recorded_as_one_run_with_every_file(songs: Songs) -> None:
    first, second = songs.write(*songs.paths[:3]), songs.write(songs.paths[3])

    assert songs.recorded(first["run_id"]) == _receipts(first)
    assert songs.recorded(second["run_id"]) == _receipts(second)
    assert songs.runs.newest_file_runs(5) == [
        FileRun(run["run_id"], songs.provider, _receipts(run)[-1]) for run in (second, first)
    ]
    groups = {first["run_id"], second["run_id"]}
    assert songs.runs.fill_groups(groups) == {
        first["run_id"]: FillGroup(3, True, 0, songs.provider),
        second["run_id"]: FillGroup(1, True, 0, songs.provider),
    }
    # One song is undone on its own: the counts follow, although they are remembered.
    songs.service.undo_review_apply(_receipts(first)[1])
    assert songs.runs.fill_groups(groups)[first["run_id"]].undone == 1


def test_undo_by_run_restores_everything_the_apply_wrote(songs: Songs) -> None:
    originals = [path.read_bytes() for path in songs.paths]
    run = songs.write()
    songs.service.undo_review_apply(_receipts(run)[1])

    undone = songs.undo(run_id=run["run_id"])
    assert undone["restored"] == [str(songs.paths[place]) for place in (3, 2, 0)]
    assert undone["already_undone"] == [str(songs.paths[1])]
    assert [path.read_bytes() for path in songs.paths] == originals
    (listed,) = songs.writes()
    assert (listed["written_count"], listed["standing_count"]) == (4, 0)
    assert songs.writes(standing=True) == []


def test_undo_by_run_still_works_when_the_plan_and_the_run_are_no_longer_kept(
    songs: Songs,
) -> None:
    originals = [path.read_bytes() for path in songs.paths]
    run = songs.write()
    songs.forget("provider_cache_entries", "operation_run_items", "operation_runs")

    (listed,) = songs.writes(standing=True)
    assert (listed["run_id"], listed["status"]) == (run["run_id"], "completed")
    assert (listed["written_count"], listed["standing_count"]) == (4, 4)
    items = songs.service.invoke(f"library.{songs.tool}.batch.writes", {"run_id": run["run_id"]})[
        "items"
    ]
    assert [(item["path"], item["operation_id"]) for item in items] == list(
        zip(map(str, songs.paths), _receipts(run), strict=True)
    )
    assert songs.undo(run_id=run["run_id"])["restored_count"] == 4
    assert [path.read_bytes() for path in songs.paths] == originals


def test_an_apply_of_an_older_version_gets_its_run_at_the_next_start(songs: Songs) -> None:
    """The plan of an Apply is kept as long as its run, and it names every write exactly."""

    run = songs.write()
    songs.forget("bulk_write_runs")
    recover_media_transactions(songs.service.session_factory)
    assert songs.recorded(run["run_id"]) == _receipts(run)

    # Looked at once: a later start doesn't read the plan again.
    songs.forget("bulk_write_runs")
    recover_media_transactions(songs.service.session_factory)
    assert songs.recorded(run["run_id"]) == []


def test_a_write_whose_program_ended_before_it_was_recorded_joins_its_run(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, recorded = BulkWriteRuns.record_files, []

    def broken(self: BulkWriteRuns, **named: Any) -> None:
        recorded.append(named)
        if len(recorded) == 2:
            raise RuntimeError("the program was closed")
        record(self, **named)

    with monkeypatch.context() as patched:
        patched.setattr(BulkWriteRuns, "record_files", broken)
        run = songs.write()
    assert run["status"] == "failed"
    assert len(songs.recorded(run["run_id"])) == 1
    recover_media_transactions(songs.service.session_factory)
    assert len(songs.recorded(run["run_id"])) == 2
    assert songs.undo(run_id=run["run_id"])["restored_count"] == 2


def test_an_undo_refuses_the_run_of_another_tool_and_one_that_wrote_nothing(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        _fail_at(patched, 1, RuntimeError("the program was closed"))
        empty = songs.write()
    assert empty["status"] == "failed"

    def refusal(tool: str, **named: Any) -> str:
        run = songs.service.invoke(f"library.{tool}.batch.undo", named)
        assert run["status"] == "refused"
        return str(run["error"]["message"])

    assert "wrote no" in refusal(songs.tool, run_id=empty["run_id"])
    run = songs.write()
    other = "tempo_key" if songs.tool == "mood" else "mood"
    with pytest.raises(ValueError, match="Choose the run that wrote"):
        songs.service.invoke(f"library.{other}.batch.undo", {"run_id": run["run_id"]})
    assert "Undo operation IDs of written" in refusal(other, operation_ids=_receipts(run))


def test_a_large_apply_is_adopted_with_a_few_questions(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = songs.write()
    songs.forget("bulk_write_runs")
    asked: list[int] = []
    committed: Callable[..., Any] = tag_batch_writes.decision_writes

    def counted(session: Any, decisions: Any) -> Any:
        asked.append(len(decisions))
        return committed(session, decisions)

    monkeypatch.setattr(tag_batch_writes, "decision_writes", counted)
    tag_batch_writes.record_earlier_batches(songs.service.session_factory)
    assert asked == [4]
    assert len(songs.recorded(run["run_id"])) == 4


def test_the_files_of_an_apply_are_not_searched_for_the_group_of_another_write(
    songs: Songs,
) -> None:
    receipts = _receipts(songs.write())
    asked: list[str] = []
    engine = songs.service.session_factory.kw["bind"]
    listen = (engine, "before_cursor_execute", lambda *said: asked.append(said[2]))
    event.listen(*listen)
    try:
        at = datetime.now(UTC)
        assert songs.runs.chunk_with_member(receipts[0], at) == receipts[0]
        asked.clear()
        assert songs.runs.chunk_with_member("f" * 32, at) is None
    finally:
        event.remove(*listen)
    assert not [query for query in asked if "json_each" in query]


# A file that is written while its Library entry can't follow -----------------------------------


def _library_stops(monkeypatch: pytest.MonkeyPatch, place: int, error: Exception) -> list[str]:
    """The Library can't follow the file in this place of the write, nor when it is tried again."""

    project, asked = FileProjectionService.project, []

    def stops(self: FileProjectionService, operation_id: str) -> None:
        if operation_id not in asked:
            asked.append(operation_id)
        if asked.index(operation_id) == place - 1:
            raise error
        project(self, operation_id)

    monkeypatch.setattr(FileProjectionService, "project", stops)
    return asked


@pytest.mark.parametrize(
    ("error", "wrote"),
    [
        # A song's own error lets the write go on, a locked Library stops it.
        (OSError(5, "Access is denied"), 4),
        (OperationalError("UPDATE", {}, Exception("database is locked")), 2),
    ],
    ids=["one song", "locked library"],
)
def test_an_undo_finishes_the_file_whose_library_entry_could_not_follow(
    songs: Songs, monkeypatch: pytest.MonkeyPatch, error: Exception, wrote: int
) -> None:
    originals = [path.read_bytes() for path in songs.paths]
    with monkeypatch.context() as patched:
        _library_stops(patched, 2, error)
        run = songs.write()
    assert len(songs.recorded(run["run_id"])) == wrote - 1

    undone = songs.undo(run_id=run["run_id"])
    assert (undone["status"], undone["total"], undone["restored_count"]) == (
        "completed",
        wrote,
        wrote,
    )
    assert [path.read_bytes() for path in songs.paths] == originals
    assert len(songs.recorded(run["run_id"])) == wrote
    assert songs.writes(standing=True) == []


def test_a_file_that_an_undo_cannot_finish_is_named_and_joins_its_run_later(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    originals = [path.read_bytes() for path in songs.paths]
    with monkeypatch.context() as patched:
        _library_stops(patched, 2, OperationalError("UPDATE", {}, Exception("is locked")))
        run = songs.write()
        first = songs.undo(run_id=run["run_id"])
        # The Library is still locked at the next start.
        recover_media_transactions(songs.service.session_factory, collect_failures=True)
    assert (first["status"], first["total"], first["restored_count"]) == ("partial", 2, 1)
    (left,) = first["left_out"]
    assert left["path"] == str(songs.paths[1])
    assert left["reason"] == "Another program keeps the library locked."
    assert (first["not_started_count"], first["already_undone_count"]) == (0, 0)

    recover_media_transactions(songs.service.session_factory)
    assert len(songs.recorded(run["run_id"])) == 2
    (listed,) = songs.writes(standing=True)
    assert (listed["written_count"], listed["standing_count"]) == (2, 1)
    assert songs.undo(run_id=run["run_id"])["restored"] == [str(songs.paths[1])]
    assert [path.read_bytes() for path in songs.paths] == originals


class _Killed(BaseException):
    pass


def _killed_at_the_second_file(songs: Songs, monkeypatch: pytest.MonkeyPatch, *paths: Path) -> str:
    """The program ends right after it wrote the second file, before it could note that."""

    append, seen = FileTransactionEventStore.append, []

    def dying(self: FileTransactionEventStore, **named: Any) -> Any:
        if named["transaction_kind"] == "file_apply" and (
            named["event_type"] == "FILESYSTEM_COMMITTED"
        ):
            seen.append(named)
            if len(seen) == 2:
                raise _Killed
        return append(self, **named)

    with monkeypatch.context() as patched:
        patched.setattr(FileTransactionEventStore, "append", dying)
        with pytest.raises(_Killed):
            songs.write(*paths)
    operation = f"library.{songs.tool}.batch.execute"
    (run,) = songs.service.list_operation_runs(operation=operation, limit=10)["runs"]
    return str(run["run_id"])


@pytest.mark.parametrize("again", ["undo", "start"])
def test_a_file_on_a_drive_that_was_away_at_the_start_stays_in_its_run(
    songs: Songs, monkeypatch: pytest.MonkeyPatch, again: str
) -> None:
    originals = [path.read_bytes() for path in songs.paths]
    run_id = _killed_at_the_second_file(songs, monkeypatch, *songs.paths)
    folder = songs.paths[0].parent
    away = folder.with_name("drive-away")
    shutil.move(folder, away)
    recover_media_transactions(songs.service.session_factory)
    shutil.move(away, folder)
    assert len(songs.recorded(run_id)) == 1

    if again == "start":
        recover_media_transactions(songs.service.session_factory)
        assert len(songs.recorded(run_id)) == 2
    undone = songs.undo(run_id=run_id)
    assert (undone["status"], undone["restored_count"], undone["left_out"]) == ("completed", 2, [])
    assert [path.read_bytes() for path in songs.paths] == originals


def test_a_file_that_nobody_looked_at_since_the_write_stopped_is_named(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = _killed_at_the_second_file(songs, monkeypatch, *songs.paths)
    undone = songs.undo(run_id=run_id)
    assert (undone["status"], undone["restored_count"]) == ("partial", 1)
    assert [(left["path"], left["reason"]) for left in undone["left_out"]] == [
        (
            str(songs.paths[1]),
            "An interrupted tag change of this file is still open. Restart BeatNeat or the "
            "background server to check it again.",
        )
    ]


# Two Undos of one run ---------------------------------------------------------------------------


def test_a_second_undo_of_a_run_is_refused_while_the_first_goes_on(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, other = songs.write(*songs.paths[:2]), songs.write(songs.paths[2])
    name = f"library.{songs.tool}.batch.undo"
    undo, refused = AutomationService.undo_review_apply, []

    def meanwhile(self: AutomationService, operation_id: str, **named: Any) -> Any:
        if not refused:
            refused.append("")
            with closing(AutomationService.open(songs.service.paths)) as window:
                with pytest.raises(ValueError) as submitted:
                    window.invoke(name, {"run_id": run["run_id"]})
                # Both were asked for before either began.
                with pytest.raises(ValueError) as begun:
                    window.undo_tag_batch(name, run_id=run["run_id"])
            refused.extend([str(submitted.value), str(begun.value)])
            # Another run is none of its business.
            refused.append(songs.undo(run_id=other["run_id"])["restored_count"])
        return undo(self, operation_id, **named)

    with monkeypatch.context() as patched:
        patched.setattr(AutomationService, "undo_review_apply", meanwhile)
        undone = songs.undo(run_id=run["run_id"])
    assert refused[1:] == ["This run is already being undone."] * 2 + [1]
    assert undone["restored_count"] == 2
    # Once it has ended, asking again is no error.
    assert songs.undo(run_id=run["run_id"])["already_undone_count"] == 2


def test_a_file_that_came_back_while_the_undo_went_on_is_not_left_out(
    songs: Songs, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = songs.write()
    busy = _receipts(run)[3]
    undo, asked = AutomationService.undo_review_apply, []

    def beside(self: AutomationService, operation_id: str, **named: Any) -> Any:
        asked.append(operation_id)
        if operation_id == busy:  # the Undo of this one song goes on in another window
            raise ValueError("File Apply already has an active or completed Undo.")
        if len(asked) == 2:
            undo(self, busy)
        return undo(self, operation_id, **named)

    with monkeypatch.context() as patched:
        patched.setattr(AutomationService, "undo_review_apply", beside)
        undone = songs.undo(run_id=run["run_id"])
    assert (undone["status"], undone["left_out"], undone["left_out_count"]) == ("completed", [], 0)
    assert undone["already_undone"] == [str(songs.paths[3])]
    assert (undone["already_undone_count"], undone["restored_count"]) == (1, 3)
    assert undone["not_started_count"] == 0


# A plan that can't be read ----------------------------------------------------------------------


@pytest.mark.parametrize("without_text", [False, True])
def test_one_plan_that_cannot_be_read_stops_no_other(songs: Songs, without_text: bool) -> None:
    plans = [songs.plan(path) for path in songs.paths[:3]]
    first, strange, last = (
        songs.service.submit_operation_run(
            f"library.{songs.tool}.batch.execute", {"confirmation_id": plan}
        )
        for plan in plans
    )
    songs.forget("bulk_write_runs")
    provider = "mood-tag-batch-preview" if songs.tool == "mood" else "tempo-key-batch-preview"
    with songs.service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        kept = cache.get(provider=provider, key=plans[1])
        assert kept is not None
        payload = {name: value for name, value in kept.payload.items() if name != "items"}
        cache.upsert(provider=provider, key=plans[1], payload=payload, expires_at=kept.expires_at)
        if without_text:
            session.execute(
                text("UPDATE provider_cache_entries SET payload = '{' WHERE cache_key = :key"),
                {"key": plans[1]},
            )

    recover_media_transactions(songs.service.session_factory)
    assert [len(songs.recorded(run["run_id"])) for run in (first, strange, last)] == [1, 0, 1]
    refused = songs.service.invoke(
        f"library.{songs.tool}.batch.undo", {"run_id": strange["run_id"]}
    )
    assert refused["status"] == "refused"
    assert refused["error"]["message"] == (
        "The details of this run can't be read. Undo its songs in Activity."
    )

"""Database history only: a finished write's backup goes only while the written song is there.

One look at the name decides, right before the removal. Nothing is read for it.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.application.test_v092_file_ids import _id_reports
from tests.unit.application.wsl_drive import save_over
from tests.unit.automation import test_v0717_single_rewrite as rewrite
from tests.unit.automation.test_v0752_reviewer_artwork import _image
from tests.unit.automation.test_v0757_comment_frames import _written
from tests.unit.automation.test_v0863_rolled_back_approvals import (
    _library,
)
from tests.unit.automation.test_v0865_saved_cover_server_writes import _apply_without_embedding

from beatneat.application import (
    backup_policy,
    exact_files,
    metadata_mutation,
    stopped_review_apply,
)
from beatneat.application.metadata_mutation import MetadataMutationError, MetadataMutationExecutor
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import isolated_writes
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService

ROOT = Path(backup_policy.__file__).resolve().parents[1]
_RELEASE = backup_policy.release_after_write
type _Start = Callable[[], None]
type _Write = Callable[[Path, _Start], tuple[AutomationService, list[str]]]


class _Releases(list[Any]):
    armed = False

    def start(self) -> None:
        """What came before was only the preparation."""
        self.armed = True


def _each_release(patch: pytest.MonkeyPatch, before: Callable[[Any], object]) -> _Releases:
    receipts = _Releases()

    def release(receipt: Any, root: Path) -> str | None:
        if not receipts.armed:
            return _RELEASE(receipt, root)
        receipts.append(receipt)
        before(receipt)
        return _RELEASE(receipt, root)

    for module in (service_module, isolated_writes, stopped_review_apply):
        patch.setattr(module, "release_after_write", release)
    return receipts


def _song(receipt: Any) -> Path:
    return Path(getattr(receipt, "target_path", receipt.source_path))


def _single(
    tmp_path: Path, start: _Start, *, bulk: bool = False
) -> tuple[AutomationService, list[str]]:
    start()
    service, choices = _library(tmp_path, "release", 2 if bulk else 1)
    service.update_settings({"backup_strategy": "database_history"})
    args: dict[str, Any] = {"selections": choices} if bulk else dict(choices[0])
    prefix = "review.apply." + ("bulk_" if bulk else "")
    preview = service.invoke(prefix + "preview", args)
    confirmed = {key: preview[key] for key in ("confirmation_id", "source_removal_confirmation_id")}
    result = service.invoke(prefix + "execute", {**args, **confirmed})
    if not bulk:
        assert result["backup_retained"] is bool(result.get("backup_notices"))
    return service, result.get("backup_notices", [])


def _bulk(tmp_path: Path, start: _Start) -> tuple[AutomationService, list[str]]:
    return _single(tmp_path, start, bulk=True)


def _saved_cover(tmp_path: Path, start: _Start) -> tuple[AutomationService, list[str]]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-release-cover")
    service = AutomationService.open(seed.app_paths)
    service.update_settings(
        {"backup_directory": str(seed.backup_directory), "backup_strategy": "database_history"}
    )
    _apply_without_embedding(service, seed)
    start()
    preview = service.preview_saved_covers()
    result = service.execute_saved_covers(preview["confirmation_id"])
    assert result["embedded_count"] == 1
    return service, result.get("backup_notices", [])


def _cover(tmp_path: Path, start: _Start) -> tuple[AutomationService, list[str]]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-release-embed")
    service = AutomationService.open(seed.app_paths)
    service.update_settings({"backup_strategy": "database_history"})
    image = tmp_path / "front.png"
    image.write_bytes(_image())
    start()
    preview = service.preview_cover_only(seed.source_path, image_path=str(image))
    result = service.execute_cover_only(
        seed.source_path, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    return service, result.get("backup_notices", [])


def _batch_repair(tmp_path: Path, start: _Start) -> tuple[AutomationService, list[str]]:
    with pytest.MonkeyPatch.context() as patch:
        service, _seeded, target = _written(tmp_path, patch)
    service.update_settings({"backup_strategy": "database_history"})
    start()
    preview = service.preview_comment_frames_repair(paths=[target])
    result = service.execute_comment_frames_repair(
        confirmation_id=str(preview["confirmation_id"]), paths=[target]
    )
    assert result["status"] == "completed"
    return service, [item["backup_notice"] for item in result["files"] if "backup_notice" in item]


@pytest.mark.parametrize("write", [_single, _bulk, _saved_cover, _cover, _batch_repair])
def test_the_original_stays_if_another_program_saved_after_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: _Write
) -> None:
    def save(receipt: Any) -> None:
        save_over(_song(receipt), b"somebody's version")

    receipts = _each_release(monkeypatch, save)
    service, notices = write(tmp_path, receipts.start)
    with closing(service):
        assert receipts
        for receipt in receipts:
            backup = Path(receipt.backup_path)
            assert backup.stat().st_size == receipt.before.size_bytes
            (notice,) = _all(notices, backup)
            assert f'"{_song(receipt)}"' in notice and "Another program changed" in notice
            assert _song(receipt).read_bytes() == b"somebody's version"


def _all(notices: list[str], backup: Path) -> Iterator[str]:
    return (notice for notice in notices if f'the original at "{backup}"' in notice)


@pytest.mark.parametrize("numbers", ["lasting", "missing", "changing"])
@pytest.mark.parametrize("write", [_single, _bulk, _saved_cover, _cover, _batch_repair])
def test_the_backup_goes_while_the_written_song_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: _Write, numbers: str
) -> None:
    """With or without lasting file numbers, as the setting says."""
    if numbers != "lasting":
        _id_reports(monkeypatch, numbers)
    receipts = _each_release(monkeypatch, lambda _receipt: None)
    service, notices = write(tmp_path, receipts.start)
    with closing(service):
        assert receipts and notices == []
        assert not any(Path(receipt.backup_path).exists() for receipt in receipts)


def test_a_stopped_batch_says_which_originals_it_keeps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _library(tmp_path, "stopped-release", 2)
    with closing(service):
        service.update_settings({"backup_strategy": "database_history"})
        receipts = _each_release(
            monkeypatch, lambda receipt: save_over(_song(receipt), b"somebody's version")
        )
        preview = service.preview_bulk_review_apply(selections)
        receipts.start()
        apply, calls = MetadataMutationExecutor.apply, list[int]()

        def second_fails(executor: MetadataMutationExecutor, **options: Any) -> Any:
            calls.append(1)
            if len(calls) == 2:
                raise MetadataMutationError("The second song can't be written.")
            return apply(executor, **options)

        monkeypatch.setattr(MetadataMutationExecutor, "apply", second_fails)
        with pytest.raises(RuntimeError) as told:
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=preview["confirmation_id"],
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
                synchronize_plex=False,
            )
        (receipt,) = receipts
        assert Path(receipt.backup_path).is_file()
        assert f'the original at "{receipt.backup_path}"' in str(told.value)


# -- the one look ------------------------------------------------------------------------------


@pytest.fixture
def written(tmp_path: Path) -> Any:
    song, backup = tmp_path / "song.mp3", tmp_path / "backups" / "1" / "song.mp3"
    backup.parent.mkdir(parents=True)
    song.write_bytes(b"the new tags")
    backup.write_bytes(b"the original")
    found = song.lstat()
    return SimpleNamespace(
        source_path=tmp_path / "old name.mp3",
        target_path=song,
        backup_path=backup,
        written=found,
        after=SimpleNamespace(size_bytes=found.st_size, modified_time_ns=found.st_mtime_ns),
    )


@pytest.mark.parametrize("known", ["by number", "from the journal"])
@pytest.mark.parametrize("now", ["there", "gone", "folder gone", "other size", "other time"])
def test_one_look_decides_and_reads_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: Any, known: str, now: str
) -> None:
    song = written.target_path
    if known == "from the journal":
        written.written = None
    if now == "gone":
        song.unlink()
    elif now == "folder gone":
        written.target_path = tmp_path / "gone" / "song.mp3"
    elif now == "other size":
        save_over(song, b"somebody's longer version")
    elif now == "other time":
        os.utime(song, ns=(1, 1))
    monkeypatch.setattr(exact_files, "descriptor_content", lambda *_a, **_k: pytest.fail("read"))
    monkeypatch.setattr(exact_files, "named_content", lambda *_a: pytest.fail("read"))
    notice = _RELEASE(written, tmp_path / "backups")
    assert (notice is None) is (now == "there") is not written.backup_path.exists()
    if notice:
        assert f'"{written.target_path}"' in notice and f'"{written.backup_path}"' in notice


def test_a_lasting_number_shows_a_save_of_equal_size_and_time(tmp_path: Path, written: Any) -> None:
    save_over(written.target_path, b"another's di")
    assert written.target_path.stat().st_size == written.written.st_size
    assert "changed or moved" in str(_RELEASE(written, tmp_path / "backups"))
    assert written.backup_path.is_file()


def test_a_drive_that_does_not_answer_is_no_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: Any
) -> None:
    look = Path.lstat

    def lstat(path: Path) -> os.stat_result:
        if path == written.target_path:
            raise OSError(5, "no answer")
        return look(path)

    monkeypatch.setattr(Path, "lstat", lstat)
    assert "can't be seen right now" in str(_RELEASE(written, tmp_path / "backups"))
    assert written.backup_path.is_file()


def test_every_release_asks_whether_the_song_is_there() -> None:
    """No default answer, and no caller that answers for itself without a reason."""
    callers = {}
    for path in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "release_committed_backup"
            ):
                assert "still" in {item.arg for item in node.keywords}
                callers[path.stem] = callers.get(path.stem, 0) + 1
    assert callers == {
        "backup_policy": 1,  # release_after_write: each tag and cover write
        "frame_trim_receipts": 1,  # the repaired song is held and proven
        "service": 1,  # a frame repair that stopped before it changed anything
    }
    with pytest.raises(TypeError, match="still"):
        backup_policy.release_committed_backup(Path("a"), Path("b"))  # type: ignore[call-arg]


@pytest.mark.parametrize("saved", [False, True])
def test_a_frame_repair_that_stopped_early_keeps_the_only_copy_of_a_changed_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, saved: bool
) -> None:
    service, choices = _library(tmp_path, "early-stop", 1)
    song = Path(choices[0]["path"])
    original, copies = song.read_bytes(), list[Path]()

    def stops(source: Path, *, backup_root: Path, operation_id: str, **_options: Any) -> None:
        copies.append(backup_root / operation_id / source.name)
        copies[0].parent.mkdir(parents=True)
        copies[0].write_bytes(original)
        if saved:
            save_over(source, b"somebody's version")
        raise service_module.TruncatedFrameRepairError("The repair was refused.")

    monkeypatch.setattr(service_module, "repair_truncated_final_frame", stops)
    with closing(service):
        item = service._repair_truncated_frame(song)
    assert item["outcome"] == "failed" and copies[0].exists() is saved
    assert (f'"{copies[0]}"' in item["message"]) is saved


@pytest.mark.parametrize("steps", ["one write", "cover, then tags"])
def test_full_auto_names_the_original_in_the_entry_of_the_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: str
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-release")
    service, settings = rewrite._service(seeded, monkeypatch), rewrite._settings

    def history_only(*args: Any) -> None:
        settings(*args)
        service.update_settings({"backup_strategy": "database_history"})

    monkeypatch.setattr(rewrite, "_settings", history_only)
    if steps != "one write":
        stage = metadata_mutation.stage_id3_copy

        def tags_only(*args: Any, **options: Any) -> Path:
            if options.get("artwork") is not None:
                raise rewrite.ID3WriteError("No combined write today")
            return stage(*args, **options)

        monkeypatch.setattr(metadata_mutation, "stage_id3_copy", tags_only)

    def save_after_the_tags(receipt: Any) -> None:
        if hasattr(receipt, "target_path"):
            save_over(receipt.target_path, b"somebody's version")

    receipts = _each_release(monkeypatch, save_after_the_tags)
    receipts.start()
    with closing(service):
        (item,) = rewrite._run_full_auto(service, seeded, [], monkeypatch)["items"]
    if steps == "one write":
        # A write with a cover keeps its original for Undo, whatever the setting (0.9.10).
        assert not receipts and not item["warnings"] and item["backup_retained"] is True
        (original,) = seeded.backup_directory.rglob("*.mp3")
        assert original.is_file()
        return
    (tags,) = receipts  # the cover's own write kept its original too
    assert Path(tags.backup_path).is_file() and item["requires_attention"] is True
    (warning,) = (text for text in item["warnings"] if "keeps the original" in text)
    assert f'"{tags.backup_path}"' in warning

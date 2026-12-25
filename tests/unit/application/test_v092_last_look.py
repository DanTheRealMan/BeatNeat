"""The last look at a name comes after the last long read, and asks for the right number.

Another program saves its own version while BeatNeat reads a song. What it saved stays.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_filename_rename as names
from tests.unit.application import test_format_conversion_transactions as formats
from tests.unit.application import test_v0742_lossless_conversion_service as lossless
from tests.unit.application import test_v0865_apply_safety as tags
from tests.unit.application.test_v092_file_ids import _id_reports
from tests.unit.application.wsl_drive import WslDrive, save_over

from beatneat.application import artwork_mutation as artwork
from beatneat.application import (
    cover_originals,
    duplicate_recycle,
    exact_files,
    filesystem_safety,
    plex_nfo_planning,
    restored_file,
)
from beatneat.application import metadata_mutation as mutation
from beatneat.application.exact_files import Opened
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.automation import recovery_transaction
from beatneat.automation.album_review_operations import _AlbumSource
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository

_SONG, _RIVAL, _OTHER = b"the approved song", b"somebody's edits!", b"the prepared file"


def _proof(data: bytes) -> exact_files.Content:
    return len(data), hashlib.sha256(data).hexdigest()


@pytest.fixture(params=["this computer", "WSL"])
def drive(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "WSL":
        WslDrive(monkeypatch)
    return str(request.param)


@pytest.fixture
def song(tmp_path: Path) -> Path:
    path = tmp_path / "song.mp3"
    path.write_bytes(_SONG)
    os.utime(path, ns=(10**18,) * 2)
    return path


class _Rival:
    """Saves over ``song`` once, right after BeatNeat has read ``during`` for the n-th time."""

    def __init__(
        self, patch: pytest.MonkeyPatch, song: Path, during: bytes = _SONG, read: int = 1
    ) -> None:
        self.saved, self.refused, left = False, False, [read]
        digest = exact_files.descriptor_content

        def after_the_read(fd: int, **options: Any) -> exact_files.Content:
            data = digest(fd, **options)
            if data == _proof(during):
                left[0] -= 1
                if not left[0]:
                    try:
                        save_over(song, _RIVAL)
                        self.saved = True
                    except PermissionError:  # Windows keeps a file that is held for a move
                        song.with_name(f"{song.name}.saving").unlink()
                        self.refused = True
            return data

        patch.setattr(exact_files, "descriptor_content", after_the_read)


def _numbers_are_known(path: Path) -> None:
    """As in the product: many looks at the name happen while the file is open."""
    path.lstat()


# -- each step that removes, moves or replaces a file ------------------------------------------


@pytest.mark.parametrize("readonly", [False, True])
def test_a_removal_leaves_the_version_that_arrived_during_the_read(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str, readonly: bool
) -> None:
    rival = _Rival(monkeypatch, song)
    if drive == "this computer" and readonly and os.name == "nt":
        # A picture with the mark is held, so that nobody else can save it.
        exact_files.retire(song, _proof(_SONG), readonly_picture=True)
        assert rival.refused and not song.exists()
        return
    with pytest.raises(exact_files.Changed, match="BeatNeat removed nothing there"):
        exact_files.retire(song, _proof(_SONG), readonly_picture=readonly)
    assert song.read_bytes() == _RIVAL
    assert song.with_name("song.mp3.replaced").read_bytes() == _SONG


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_without_numbers_another_size_shows_the_other_version(
    song: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _id_reports(monkeypatch, mode)
    digest, saved = exact_files.descriptor_content, list[Path]()

    def then_saved(fd: int, **options: Any) -> exact_files.Content:
        data = digest(fd, **options)
        if not saved:
            saved.append(save_over(song, b"another length"))
        return data

    monkeypatch.setattr(exact_files, "descriptor_content", then_saved)
    with pytest.raises(exact_files.Changed):
        exact_files.retire(song, _proof(_SONG))
    assert song.read_bytes() == b"another length"


def test_a_read_only_picture_that_arrived_keeps_its_mark(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        pytest.skip("Only Windows has the mark")
    WslDrive(monkeypatch)
    song.chmod(0o444)
    _Rival(monkeypatch, song)
    marks: list[int] = []
    monkeypatch.setattr(
        filesystem_safety, "set_folder_art_attributes", lambda _fd, value: marks.append(value)
    )
    with pytest.raises(exact_files.Changed):
        exact_files.retire(song, _proof(_SONG), readonly_picture=True)
    assert not marks and song.read_bytes() == _RIVAL


def test_the_other_copy_stays_if_the_song_goes_while_that_copy_is_read(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    copy = song.with_name("copy.mp3")
    copy.write_bytes(_SONG)
    rival = _Rival(monkeypatch, song, read=2)
    with exact_files.hold(song, _proof(_SONG)) as kept:
        if drive == "this computer" and os.name == "nt":
            exact_files.retire(copy, _proof(_SONG), keep=kept)
            assert rival.refused and song.read_bytes() == _SONG
            return
        with pytest.raises(exact_files.Changed):
            exact_files.retire(copy, _proof(_SONG), keep=kept)
    assert song.read_bytes() == _RIVAL and copy.read_bytes() == _SONG


def test_a_recovery_copy_stays_if_the_song_goes_before_the_last_question(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    WslDrive(monkeypatch)
    copy = song.with_name("copy.mp3")
    copy.write_bytes(_SONG)
    hold = exact_files.hold

    @contextmanager
    def replaced_and_looked_at(path: Path, *args: Any, **options: Any) -> Any:
        with hold(path, *args, **options) as held:
            if path == song and song.read_bytes() == _SONG:
                save_over(song, _RIVAL)
                _numbers_are_known(song)  # an indexer or a player
            yield held

    monkeypatch.setattr(exact_files, "hold", replaced_and_looked_at)
    notice = restored_file.release_recovery_copy(song, _proof(_SONG), copy)
    assert song.read_bytes() == _RIVAL and copy.read_bytes() == _SONG
    assert notice is not None and "Another program changed" in notice and f'"{copy}"' in notice


def test_equal_bytes_never_stand_for_the_restored_song(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two saves: the first one has equal bytes, the second one arrives while those are read."""
    WslDrive(monkeypatch)
    copy, read, saves = song.with_name("copy.mp3"), exact_files.descriptor_content, [_SONG, _RIVAL]
    copy.write_bytes(_SONG)

    def during(fd: int, **options: Any) -> exact_files.Content:
        data = read(fd, **options)
        if armed and saves:
            save_over(song, saves.pop(0))
        return data

    armed: list[int] = []
    monkeypatch.setattr(exact_files, "descriptor_content", during)
    with exact_files.hold(song, _proof(_SONG)) as kept:
        armed.append(1)
        with pytest.raises(exact_files.Changed):
            exact_files.retire(copy, _proof(_SONG), keep=kept, last_original=True)
    assert copy.read_bytes() == _SONG


def test_a_move_leaves_the_version_that_arrived_during_the_read(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    target = song.with_name("new name.mp3")
    rival = _Rival(monkeypatch, song)
    if drive == "WSL" or os.name != "nt":
        with pytest.raises(exact_files.Changed):
            exact_files.move(song, target, _proof(_SONG))
        assert song.read_bytes() == _RIVAL and not target.exists()
    else:
        exact_files.move(song, target, _proof(_SONG))
        assert rival.refused and target.read_bytes() == _SONG


@pytest.mark.parametrize("during", [_SONG, _OTHER])
def test_a_replacement_leaves_the_version_that_arrived_during_the_reads(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str, during: bytes
) -> None:
    stage = song.with_name("stage")
    stage.write_bytes(_OTHER)
    rival = _Rival(monkeypatch, song, during)
    if drive == "WSL" or os.name != "nt":
        with pytest.raises(exact_files.Changed):
            exact_files.replace(stage, song, current=_proof(_SONG), incoming=_proof(_OTHER))
        assert song.read_bytes() == _RIVAL and stage.read_bytes() == _OTHER
    else:
        exact_files.replace(stage, song, current=_proof(_SONG), incoming=_proof(_OTHER))
        assert rival.refused and song.read_bytes() == _OTHER


def test_the_recycle_bin_never_gets_the_version_that_arrived_during_the_read(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    _Rival(monkeypatch, song)
    with pytest.raises(exact_files.Changed):
        exact_files.recycle(song, lambda _: pytest.fail("sent"), approved=song.lstat())
    assert song.read_bytes() == _RIVAL


def test_publishing_never_removes_another_file_at_the_staged_name(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    WslDrive(monkeypatch)
    target, link = song.with_name("target.mp3"), os.link

    def linked(one: Any, other: Any, **options: Any) -> None:
        link(one, other, **options)
        save_over(song, _RIVAL)

    monkeypatch.setattr(os, "link", linked)
    with exact_files.hold(song, _proof(_SONG), move=True) as held:
        exact_files.publish_link(held, target)
    assert target.read_bytes() == _SONG and song.read_bytes() == _RIVAL


def test_a_hidden_file_that_changed_while_its_backup_was_read_stays(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy, look = song.with_name("backup.mp3"), recovery_transaction.seen
    copy.write_bytes(_SONG)

    def seen(path: Path, *args: Any) -> str | None:
        found = look(path, *args)
        if path.name == copy.name:
            save_over(song, _RIVAL)
        return found

    monkeypatch.setattr(recovery_transaction, "seen", seen)
    left: list[dict[str, Any]] = []
    recovery_transaction.discard(song, _proof(_SONG)[1], left, copy)
    assert song.read_bytes() == _RIVAL and [item["path"] for item in left] == [str(song)]


# -- each answer to "is this still the file that is open?" -------------------------------------


def _held(path: Path) -> Any:
    with exact_files.hold(path, _proof(_SONG), share_delete=True) as held:
        yield (lambda: held.reaches(path)), held.unchanged, held.check, held.provable


def _open_file(path: Path) -> Any:
    fd = Opened(filesystem_safety.open_for_change(path, delete=False, share_delete=True))
    try:
        yield (
            lambda: exact_files.bound(path, fd),
            lambda: exact_files.bound(path, fd, data=_proof(_SONG)),
            lambda: exact_files.still_named(path, fd),
            lambda: fd.at(path),
            lambda: mutation._identity_from_open_handle(path, fd),
            lambda: mutation._copy_from_open_handle(path, fd, path.with_name("copy 1")),
            lambda: artwork._identity_from_open_handle(path, fd),
            lambda: artwork._copy_from_open_handle(path, fd, path.with_name("copy 2")),
        )
    finally:
        os.close(fd)


def _album(path: Path) -> Any:
    with exact_files.hold(path, _proof(_SONG), share_delete=True) as held:
        yield (_AlbumSource(held, path.lstat()).check,)


@pytest.mark.parametrize("source", [_held, _open_file, _album])
def test_an_open_file_never_stands_for_its_successor(
    song: Path, monkeypatch: pytest.MonkeyPatch, drive: str, source: Callable[[Path], Any]
) -> None:
    for number in range(8):
        turn = song.with_name(f"{number}.mp3")
        turn.write_bytes(_SONG)
        os.utime(turn, ns=(10**18,) * 2)
        answers = source(turn)
        found = next(answers)
        if number >= len(found):
            answers.close()
            return
        ask = found[number]
        save_over(turn, _RIVAL)
        _numbers_are_known(turn)
        try:
            answer = ask()
        except (exact_files.Changed, OSError, RuntimeError):
            answer = False
        finally:
            answers.close()
        assert answer is False, f"question {number} of {source.__name__}"


@pytest.mark.parametrize(
    "read",
    [
        lambda path: mutation.capture_file_identity(path).sha256_hex,
        lambda path: artwork._identity(path).sha256,
        lambda path: exact_files.named_content(path)[1],
        lambda path: plex_nfo_planning.read_sidecar_file(path, maximum_bytes=99)[0],
        lambda path: cover_originals._matches(path, _proof(_SONG)[1], len(_SONG)) or None,
    ],
    ids=["file", "cover", "bytes at a name", "sidecar", "original picture"],
)
def test_no_read_gives_old_bytes_to_a_name_that_has_new_ones(
    song: Path, monkeypatch: pytest.MonkeyPatch, read: Callable[[Path], object]
) -> None:
    """Saved while BeatNeat reads, then looked at by anybody."""
    drive, fdopen, done = WslDrive(monkeypatch), os.fdopen, []

    def opened(fd: int, *args: Any, **options: Any) -> Any:
        stream = fdopen(fd, *args, **options)
        if not done and fd in drive.files:
            done.append(fd)
            save_over(song, _RIVAL)
            _numbers_are_known(song)
        return stream

    monkeypatch.setattr(os, "fdopen", opened)
    try:
        found = read(song)
    except (OSError, RuntimeError, ValueError):
        found = None
    assert done and found is None


def test_the_number_is_taken_once(song: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A late number can't get into the comparison, neither by type nor by asking again."""
    WslDrive(monkeypatch)
    fd = filesystem_safety.open_for_change(song, delete=False, share_delete=True)
    try:
        opened = Opened(fd)
        save_over(song, _RIVAL)
        _numbers_are_known(song)
        assert exact_files.same_id(os.fstat(fd), song.lstat())  # the trap
        assert not Opened(opened).at(song) and Opened(opened) is opened
        for question in (exact_files.bound, exact_files.still_named):
            with pytest.raises(AttributeError):
                question(song, fd)  # type: ignore[arg-type]
    finally:
        os.close(fd)


# -- what the person is told -------------------------------------------------------------------


def _library_delete(folder: Path, arrive: Callable[[Path], None]) -> tuple[Path, bytes, str]:
    song = folder / "music" / "song.mp3"
    song.parent.mkdir()
    (folder / "recovery").mkdir()
    song.write_bytes(_SONG)
    found = song.stat()
    with closing(AutomationService.open(AppPaths.from_base(folder / "app"))) as service:
        service.update_settings({"backup_directory": str(folder / "recovery")})
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=song,
                size_bytes=found.st_size,
                modified_time_ns=found.st_mtime_ns,
                status="ok",
            )
        preview = service.preview_library_delete([song])
        arrive(song)
        run = service.execute_library_delete([song], confirmation_id=preview["confirmation_id"])
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(song)
            assert record is not None and record.status == "ok"
    assert run["completed_count"] == 0
    return song, _SONG, run["failed"][0]["message"]


def _rename(folder: Path, arrive: Callable[[Path], None]) -> tuple[Path, bytes, str]:
    engine = create_database(folder / "app.sqlite3")
    factory = create_session_factory(engine)
    song = names._seed_track(factory, folder / "music")
    original, service = song.read_bytes(), FilenameRenameService(factory)
    plan = service.preview(
        (song,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=folder / "backups",
    ).plan
    arrive(song)
    with pytest.raises(RuntimeError) as told:
        service.execute(plan, confirmation_id=plan.plan_id)
    engine.dispose()
    return song, original, str(told.value)


def _apply(folder: Path, arrive: Callable[[Path], None]) -> tuple[Path, bytes, str]:
    store, manifest, song = tags._move_manifest(folder, "moved")
    original = song.read_bytes()
    arrive(song)
    with pytest.raises(RuntimeError) as told:
        tags._apply(store, manifest)
    return song, original, str(told.value)


def _lossless(folder: Path, arrive: Callable[[Path], None]) -> tuple[Path, bytes, str]:
    harness = lossless.Harness(folder)
    song = harness.media / "song.wav"
    lossless.write_wav(song)
    original, service = song.read_bytes(), harness.service()
    arrive(song)
    (item,) = lossless._convert(service, song)["items"]
    harness.engine.dispose()
    return song, original, item["message"]


def _format(folder: Path, arrive: Callable[[Path], None]) -> tuple[Path, bytes, str]:
    codec = formats.FakeCodec()
    _factory, recovery, item, transaction = formats._setup(folder, "Track.wav", codec)
    original = item.source.read_bytes()
    arrive(item.source)
    outcome = transaction.execute(
        item,
        options=formats._OPTIONS,
        recovery_root=recovery,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda *_: None,
    )
    return item.source, original, outcome.message


@pytest.mark.parametrize("operation", [_library_delete, _rename, _apply, _lossless, _format])
def test_the_text_says_where_both_files_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str, operation: Callable[..., Any]
) -> None:
    """The other program removes the old file and saves its own. On Windows, the file that
    BeatNeat has open then has no name left. So "BeatNeat removed it" would not be true."""
    marked: list[str] = []
    remove = filesystem_safety.remove_verified_file_by_handle

    def arrive(song: Path) -> None:
        def removed(path: Path, verifier: Callable[[int], bool], **options: Any) -> bool:
            def during(fd: int) -> bool:
                verified = verifier(fd)
                if path == song and not marked:
                    marked.append(str(path))
                    song.unlink()
                    song.write_bytes(_RIVAL)
                return verified

            return remove(path, during, **options)

        monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", removed)

    song, original, text = operation(tmp_path, arrive)
    assert marked and song.read_bytes() == _RIVAL
    assert f'"{song}"' in text and "open in another program" not in text
    (place,) = re.findall(r'(?:before|original) is (?:in recovery )?at "([^"]+)"', text)
    assert Path(place).read_bytes() == original


def test_a_copy_that_changed_is_never_named_as_the_version_from_before(
    song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    WslDrive(monkeypatch)
    found, root = song.lstat(), song.parent / "recovery"
    remove = filesystem_safety.remove_verified_file_by_handle

    def after_the_copy_changed(path: Path, *args: Any, **options: Any) -> bool:
        (copy,) = root.rglob("song.mp3")
        save_over(copy, _RIVAL)
        return remove(path, *args, **options)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", after_the_copy_changed)
    with pytest.raises(duplicate_recycle.DuplicateRecycleError) as told:
        duplicate_recycle._move_to_managed_recovery(
            source=song,
            recovery_directory=root,
            expected_size=found.st_size,
            expected_mtime_ns=found.st_mtime_ns,
        )
    assert song.read_bytes() == _SONG and "is at" not in str(told.value)

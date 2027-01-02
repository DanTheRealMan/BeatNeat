"""Re-audit historical copies through later renames and removals on a synthetic Library."""

from pathlib import Path
from types import SimpleNamespace
from weakref import ref

import pytest
from tests.moved_folder_world import World, remember, take_over_folder
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _mp3, _recording, _scan
from tests.unit.automation.test_v0766_duplicate_whole_albums import _album, _prove, _track
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    _profile,
    _remove,
    _store,
)
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    library as library,
)

from beatneat.audio.playback import PlaybackError
from beatneat.automation.duplicate_reaudit import DuplicateReaudit, Item
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository


def _rename(service: AutomationService, path: Path) -> tuple[Path, str]:
    service.update_settings({"path_update_mode": "standardized"})
    plan = service.preview_filename_rename([path])
    (change,) = plan["changes"]
    result = service.execute_filename_rename([path], confirmation_id=plan["confirmation_id"])
    return Path(change["target"]), result["operation_id"]


def _singles(service: AutomationService, music: Path) -> tuple[Path, Path, Path]:
    first, middle, last = (
        _mp3(music / folder / "Echo.mp3", title="Echo", track=1, kbps=rate, marker=marker)
        for folder, rate, marker in (
            ("Copy A", 128, b"AA"),
            ("Copy B", 192, b"BB"),
            ("Copy C", 256, b"CC"),
        )
    )
    _scan(service, music)
    service.fingerprint([first, middle, last])
    return first, middle, last


def _compared(service: AutomationService, run_ids: list[str] | None) -> list[Item]:
    return DuplicateReaudit(service)._plan(
        run_ids=run_ids, group_keys=None, limit=10, offset=0, require_analysis=False
    )["items"]


def test_unproved_folder_history_cannot_identify_the_kept_copy(library):
    from beatneat.db.inventory_path_history import record_path_left

    service, music = library
    first, kept, _last = _singles(service, music)
    run = _remove(service, [first, kept])["run_id"]
    with service.session_factory.begin() as session:
        record_path_left(
            session,
            inventory_record_id=_record_id(service, kept),
            path=str(kept),
            reason="folder_moved",
            operation_id="b" * 32,
        )
    assert service.preview_duplicates_reaudit(run_ids=[run], require_analysis=False)[
        "by_verdict"
    ] != {"kept": 1}


def test_the_kept_copy_follows_a_proved_takeover_and_its_undo(library, tmp_path):
    service, music = library
    first, kept, _last = _singles(service, music)
    run = _remove(service, [first, kept])["run_id"]
    remember(service, kept)
    new = music.rename(tmp_path / "Moved")
    move = take_over_folder(service, music, new)
    (item,) = _compared(service, [run])
    assert item.kept_paths == [str(new / kept.relative_to(music))]
    assert service.preview_duplicates_reaudit(run_ids=[run], require_analysis=False)[
        "by_verdict"
    ] == {"kept": 1}
    World(service, tmp_path).undo(move["move_id"])
    new.rename(music)
    (item,) = _compared(service, [run])
    assert item.kept_paths == [str(kept)]
    assert service.preview_duplicates_reaudit(run_ids=[run], require_analysis=False)[
        "by_verdict"
    ] == {"kept": 1}


@pytest.mark.parametrize("scoped", [False, True], ids=["all-removals", "first-run-only"])
def test_a_renamed_kept_copy_leads_through_its_later_removal(library, scoped):
    service, music = library
    first, middle, last = _singles(service, music)
    earlier = _remove(service, [first, middle])
    assert earlier["groups"][0]["kept_path"] == str(middle)
    moved, _operation = _rename(service, middle)
    later = _remove(service, [moved, last])
    assert later["groups"][0]["kept_path"] == str(last)
    assert not first.exists() and not middle.exists() and not moved.exists()

    selected = [earlier["run_id"]] if scoped else None
    preview = service.preview_duplicates_reaudit(run_ids=selected, require_analysis=False)
    assert preview["by_verdict"] == {"kept": 1}, preview
    (item,) = _compared(service, selected)
    assert item.kept_paths == [str(last)]
    assert item.remove == []
    assert preview["confirmation_id"] is None
    assert last.is_file()


def test_whole_albums_follow_later_removals_of_the_kept_tracks(library):
    service, music = library
    service.update_settings(
        {
            "duplicate_copies_keep_whole_albums": True,
            "duplicate_copies_recording_proof": "fingerprints_agree",
        }
    )
    first, middle, last = (
        _album(music / folder, rate)
        for folder, rate in (("Copy A", 128), ("Copy B", 192), ("Copy C", 256))
    )
    _scan(service, music)
    _prove(service, first, middle, last)
    earlier = _remove(service, [*first, *middle])
    _remove(service, [*middle, *last])
    assert not any(path.exists() for path in [*first, *middle])

    preview = service.preview_duplicates_reaudit(
        run_ids=[earlier["run_id"]], require_analysis=False
    )
    assert preview["by_verdict"] == {"kept": 1}, preview
    (item,) = _compared(service, [earlier["run_id"]])
    assert item.kind == "album"
    assert set(item.kept_paths) == set(map(str, last))
    assert item.remove == []
    assert all(path.is_file() for path in last)


def _swap_after_rename(
    service: AutomationService, music: Path
) -> tuple[Path, Path, Path, list[str]]:
    first, middle, last = _singles(service, music)
    earlier = _remove(service, [first, middle])
    moved, _operation = _rename(service, middle)
    _remove(service, [moved, last])
    restored_copy = earlier["groups"][0]["removed"][0]["recovery_path"]
    _store(service, restored_copy, _profile())
    _store(service, last, _profile(errors=40))
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    return first, last, Path(restored_copy), [earlier["run_id"]]


def test_failed_restore_after_a_rename_preserves_the_last_current_copy(library, monkeypatch):
    service, music = library
    first, last, _recovery, run_ids = _swap_after_rename(service, music)
    preview = service.preview_duplicates_reaudit(run_ids=run_ids)
    assert preview["by_verdict"] == {"swap": 1}, preview
    (item,) = preview["items"]
    assert item["remove"] == [str(last)]
    assert [entry["path"] for entry in item["restore"]] == [str(first)]
    remaining_bytes = last.read_bytes()

    def refuse_restore(_operation: str, **_options: object):
        raise OSError("Restoring the replacement failed")

    monkeypatch.setattr(service, "restore_duplicate", refuse_restore)
    result = service.execute_duplicates_reaudit(
        run_ids=run_ids, confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["files_restored"] == result["files_removed"] == 0
    assert last.read_bytes() == remaining_bytes
    assert not first.exists()


def test_swap_samples_follow_the_measured_survivor_after_rename(library, monkeypatch):
    service, music = library
    _first, last, recovery, run_ids = _swap_after_rename(service, music)
    assert service.propose_duplicates_reaudit(run_ids=run_ids)["actionable"] == 1
    (proposal,) = service.duplicates_reaudit_proposals()["proposals"]
    played = []

    def play(request):
        played.append(request.path)
        return {}

    player = SimpleNamespace(needs_decoder=lambda _path: False, play=play)
    monkeypatch.setattr(service, "_playback_engine", lambda: player)
    loads = 0
    original_removals = DuplicateReaudit._removals

    def count_removals(reaudit: DuplicateReaudit):
        nonlocal loads
        loads += 1
        return original_removals(reaudit)

    monkeypatch.setattr(DuplicateReaudit, "_removals", count_removals)
    service.play_duplicate_swap_sample(proposal["key"], preferred=False)
    service.play_duplicate_swap_sample(proposal["key"], preferred=True)
    assert played == [last, recovery]
    assert loads == 1
    last.write_bytes(last.read_bytes() + b"new bytes")
    with pytest.raises(PlaybackError, match="No matching managed-recovery sample"):
        service.play_duplicate_swap_sample(proposal["key"], preferred=False)
    assert loads == 1 and played == [last, recovery]


def test_a_reused_rename_destination_never_leads_to_another_recording(library):
    service, music = library
    first, middle, unused = _singles(service, music)
    unused.unlink()
    earlier = _remove(service, [first, middle])
    moved, _operation = _rename(service, middle)
    other = _mp3(music / "Other" / "Song.mp3", title="Song", track=1, kbps=192)
    better = _mp3(music / "Other Copy" / "Song.mp3", title="Song", track=1, kbps=256)
    _scan(service, music)
    for path in (other, better):
        _recording(service, path, "9f821abe-fb12-4a66-8717-81df9d95d580")
    assert other.stat().st_size == moved.stat().st_size
    moved.unlink()
    other.rename(moved)
    with service.session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.mark_source_unavailable(path=moved, reason="Missing from the synthetic library")
        stat = moved.stat()
        inventory.relocate_filename_only(
            source_path=other,
            target_path=moved,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
        )

    run_ids = [earlier["run_id"]]
    preview = service.preview_duplicates_reaudit(run_ids=run_ids, require_analysis=False)
    assert preview["by_verdict"] == {"kept_copy_missing": 1}
    _remove(service, [moved, better])
    preview = service.preview_duplicates_reaudit(run_ids=run_ids, require_analysis=False)
    assert preview["by_verdict"] == {"kept_copy_missing": 1}
    assert preview["files_removed"] == 0 and better.is_file()


def test_album_reaudit_leaves_a_track_without_a_historical_replacement(library):
    service, music = library
    service.update_settings(
        {
            "duplicate_copies_keep_whole_albums": True,
            "duplicate_copies_recording_proof": "fingerprints_agree",
        }
    )
    first = _album(music / "Copy A", 128)
    middle = _album(music / "Copy B", 192)
    last = _album(music / "Copy C", 256, total=7)
    unique = _track(music / "Copy C" / "07 Bonus.mp3", title="Bonus", number=7, total=7)
    _scan(service, music)
    _prove(service, first, middle, last)
    earlier = _remove(service, [*first, *middle])
    service.update_settings({"duplicate_copies_keep_whole_albums": False})
    _remove(service, [*middle, *last])
    assert not any(path.exists() for path in [*first, *middle])
    for group in earlier["groups"]:
        for removed in group["removed"]:
            _store(service, removed["recovery_path"], _profile())
    for path in [*last, unique]:
        _store(service, path, _profile(errors=40))
    service.update_settings(
        {"duplicate_copies_keep_whole_albums": True, "duplicate_copies_quality_model": "detailed"}
    )

    preview = service.preview_duplicates_reaudit(run_ids=[earlier["run_id"]])
    assert preview["by_verdict"] == {"restore_keep_both": 1}, preview
    (item,) = preview["items"]
    assert item["remove"] == []
    assert {entry["path"] for entry in item["restore"]} == set(map(str, first))
    assert unique.is_file()


@pytest.mark.parametrize("replacement_removed", [False, True])
@pytest.mark.parametrize("same_size", [False, True])
def test_a_later_scan_reuses_the_renamed_record_after_its_own_removal(
    library, replacement_removed, same_size
):
    service, music = library
    first, middle, survivor = _singles(service, music)
    earlier = _remove(service, [first, middle])
    moved, _operation = _rename(service, middle)
    original = moved.read_bytes()
    _remove(service, [moved, survivor])
    record_id = _record_id(service, moved)
    other = _mp3(moved, title="Echo", track=1, kbps=192 if same_size else 160, marker=b"YY")
    assert other.read_bytes() != original
    assert (other.stat().st_size == len(original)) is same_size
    better = _mp3(music / "Other Copy" / "Echo.mp3", title="Echo", track=1, kbps=320)
    _scan(service, music)
    assert _record_id(service, moved) == record_id
    for path in (other, better):
        _recording(service, path, "9f821abe-fb12-4a66-8717-81df9d95d580")
    if replacement_removed:
        _remove(service, [other, better])

    (item,) = _compared(service, [earlier["run_id"]])
    assert item.verdict == "kept"
    assert item.kept_paths == [str(survivor)]
    assert item.remove == []


@pytest.mark.parametrize("same_size", [False, True])
@pytest.mark.parametrize("replacement_removed", [False, True])
def test_a_later_scan_cannot_supply_a_successor_for_a_replaced_renamed_file(
    library, same_size, replacement_removed
):
    service, music = library
    first, middle, _third = _singles(service, music)
    earlier = _remove(service, [first, middle])
    moved, _operation = _rename(service, middle)
    original = moved.read_bytes()
    record_id = _record_id(service, moved)
    moved.unlink()
    other = _mp3(moved, title="Echo", track=1, kbps=192 if same_size else 160, marker=b"YY")
    assert other.read_bytes() != original
    assert (other.stat().st_size == len(original)) is same_size
    better = _mp3(music / "Other Copy" / "Echo.mp3", title="Echo", track=1, kbps=320)
    _scan(service, music)
    assert _record_id(service, moved) == record_id
    for path in (other, better):
        _recording(service, path, "9f821abe-fb12-4a66-8717-81df9d95d580")
    if replacement_removed:
        _remove(service, [other, better])

    (item,) = _compared(service, [earlier["run_id"]])
    assert item.verdict == "kept_copy_missing"
    assert item.restore == item.remove == []


def _record_id(service: AutomationService, path: Path) -> int:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record.id


@pytest.mark.parametrize("reuse", [False, True])
def test_reaudit_checks_the_output_identity_of_a_review_apply_move(library, reuse):
    service, music = library
    first, middle, survivor = _singles(service, music)
    _prove(service, [first], [middle], [survivor])
    earlier = _remove(service, [first, middle])
    candidate = service.approve_values(
        middle, title="Echo", evidence_note="Synthetic title confirmed for the move"
    )["candidate_id"]
    plan = service.preview_review_apply(middle, candidate, path_update_mode="standardized")
    receipt = service.execute_review_apply(
        middle,
        candidate,
        path_update_mode="standardized",
        confirmation_id=plan["confirmation_id"],
        source_removal_confirmation_id=plan["source_removal_confirmation_id"],
        synchronize_plex=False,
    )
    moved = Path(receipt["target_path"])
    assert moved != middle and not middle.exists()
    if reuse:
        data = moved.read_bytes()
        moved.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        _scan(service, music)
    _fingerprint(service, [moved, survivor], "e" * 64)
    _remove(service, [moved, survivor])

    (item,) = _compared(service, [earlier["run_id"]])
    if reuse:
        assert item.verdict == "kept_copy_missing"
    else:
        assert item.verdict == "kept" and item.kept_paths == [str(survivor)]
    assert item.remove == [] and survivor.is_file()


def test_whole_album_removals_converging_on_one_current_album_restore_only_the_best(library):
    service, music = library
    service.update_settings(
        {
            "duplicate_copies_keep_whole_albums": True,
            "duplicate_copies_recording_proof": "fingerprints_agree",
        }
    )
    first, middle, last = (
        _album(music / folder, rate)
        for folder, rate in (("Copy A", 128), ("Copy B", 192), ("Copy C", 256))
    )
    _scan(service, music)
    _prove(service, first, middle, last)
    removals = (_remove(service, [*first, *middle]), _remove(service, [*middle, *last]))
    assert not any(path.exists() for path in [*first, *middle])
    unique = _track(music / "Copy C" / "07 Bonus.mp3", title="Bonus", number=7, total=7)
    _scan(service, music)
    for result in removals:
        removed = [each for group in result["groups"] for each in group["removed"]]
        for number, each in enumerate(removed):
            # One track of Copy A is damaged, none of Copy B, and every track of Copy C.
            errors = 1 if result is removals[0] and number == 0 else 0
            _store(service, each["recovery_path"], _profile(errors=errors))
    for path in [*last, unique]:
        _store(service, path, _profile(errors=40))
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    for result in removals:
        assert service.preview_duplicates_reaudit(run_ids=[result["run_id"]])["by_verdict"] == {
            "restore_keep_both": 1
        }

    preview = service.preview_duplicates_reaudit()
    assert preview["by_verdict"] == {"restore_keep_both": 1}, preview
    (item,) = preview["items"]
    assert item["remove"] == []
    assert {entry["path"] for entry in item["restore"]} == set(map(str, middle))
    assert unique.is_file()


def test_propose_releases_each_pages_comparison_data(library, monkeypatch):
    service, _music = library
    reaudit = DuplicateReaudit(service)
    seeded = [
        Item(key=key, kind="track", run_id="run", group_id=key, removals=[], kept_paths=[])
        for key in ("first", "second")
    ]
    monkeypatch.setattr(reaudit, "_items", lambda *_args, **_kwargs: seeded)
    monkeypatch.setattr("beatneat.automation.duplicate_reaudit.MAX_LIMIT", 1)

    class Comparison:
        pass

    comparisons = []

    def judge(item, *_args, **_kwargs):
        assert all(previous() is None for previous in comparisons)
        comparison = Comparison()
        comparisons.append(ref(comparison))
        item.detail = {"derived_comparison": comparison}

    monkeypatch.setattr(reaudit, "_judge", judge)
    result = reaudit.propose()
    assert result["groups_total"] == 2
    assert result["by_verdict"] == {"kept": 2}
    assert all(previous() is None for previous in comparisons)


@pytest.mark.parametrize("whole_second", [False, True])
def test_a_renamed_kept_copy_whose_share_reports_whole_seconds_is_still_the_kept_copy(
    library, whole_second
):
    """0.8.61: on production the library's share reported a renamed file's time to the whole
    second once it was closed (the journal had recorded the finer time), and 68 groups came back
    as missing their kept copy."""

    import os

    service, music = library
    first, middle, _last = _singles(service, music)
    earlier = _remove(service, [first, middle])
    stat = middle.stat()
    whole = stat.st_mtime_ns - stat.st_mtime_ns % 1_000_000_000
    os.utime(middle, ns=(stat.st_atime_ns, whole + 123_456_700))
    _scan(service, music)
    moved, _operation = _rename(service, middle)
    assert moved.stat().st_mtime_ns == whole + 123_456_700
    if whole_second:
        os.utime(moved, ns=(stat.st_atime_ns, whole))
        _scan(service, music)

    (item,) = _compared(service, [earlier["run_id"]])
    assert item.verdict != "kept_copy_missing", item.reason
    assert item.kept_paths == [str(moved)]

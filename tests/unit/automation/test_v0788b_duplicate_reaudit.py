"""0.7.88 part B: re-auditing past duplicate removals with the detailed quality model.

A removal made with the 0.7.87 ranking kept the copy in the preferred folder; its removed copy
waits in a temporary managed-recovery store. With profiles (the kept copy's decode reports
errors, the removed copy is clean, analysed where it sits) the re-audit lists the group as a
swap; the execute restores the removed copy and removes the kept one through the duplicates
removal itself, and ``library.duplicates.restore`` undoes that. A kept copy in a whole album is
never removed for a loose copy (restore_keep_both). Real MPEG frames, temporary folders only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (
    _mp3,
    _network,
    _scan,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import _album, _track

from beatneat.application.audio_quality import clear_memo
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.audio_quality_repository import AudioQualityStore, ProfileEntry, profile_key
from beatneat.domain import audio_quality as aq


class _Fpcalc:
    """A fake fpcalc: one fingerprint per song title in the file name (copies share it)."""

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def availability(self) -> FingerprintAvailability:
        return FingerprintAvailability(available=True, executable="fpcalc", reason="")

    def fingerprint(self, path: Path) -> FingerprintResult:
        song = path.stem.split(" ", 1)[-1] if path.stem[:2].isdigit() else path.stem
        return FingerprintResult(fingerprint=f"AQAD-{song}", duration_seconds=10.0)


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path]]:
    clear_memo()
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
            "duplicate_copies_quality_model": "basic",
            "duplicate_copies_analysis_on_preview": "off",
            # 0.8.36 part DQ: the 0.8.35 execute (a confirmed page) and proof (the recording
            # id alone); tests/unit/automation/test_v0836dq_reaudit.py covers the reviewed list.
            "duplicate_reaudit_execute": "confirmed_page",
            "duplicate_copies_recording_proof": "recording_id",
        }
    )
    service.add_root(music)
    _network(monkeypatch)
    monkeypatch.setattr("beatneat.automation.service.ChromaprintAdapter", _Fpcalc)
    monkeypatch.setattr("beatneat.automation.duplicate_reaudit.ChromaprintAdapter", _Fpcalc)
    try:
        yield service, music
    finally:
        service.close()
        clear_memo()


def _profile(errors: int = 0) -> aq.QualityProfile:
    return aq.QualityProfile(
        header=aq.HeaderFacts(codec="mp3", bitrate_kbps=192.0, bitrate_mode="cbr"),
        decoded=aq.DecodedFacts(
            seconds=10.0, cutoff_hz=19_500.0, cutoff_sharpness_db=50.0, decode_errors=errors
        ),
        status="analysed",
    )


def _store(service: AutomationService, path: Path | str, profile: aq.QualityProfile) -> None:
    identity = Path(path).stat()
    AudioQualityStore(service.session_factory).put_many(
        [ProfileEntry(str(path), identity.st_size, identity.st_mtime_ns, profile)]
    )


def _remove(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
    )
    assert result["status"] == "completed", result
    return result


def _removed_once(service: AutomationService, music: Path) -> tuple[Path, Path, dict[str, Any]]:
    filed = _mp3(music / "Main Library" / "B-52s" / "Roam.mp3", title="Roam", kbps=192)
    backup = _mp3(
        music / "Device Copies" / "F01" / "Roam.mp3", title="Roam", kbps=192, marker=b"BBBB"
    )
    _scan(service, music)
    service.fingerprint([filed, backup])
    result = _remove(service, [filed, backup])
    (outcome,) = result["groups"]
    (removed,) = outcome["removed"]
    assert removed["path"] == str(backup) and not backup.exists()
    return filed, backup, removed


def test_a_removed_copy_that_now_wins_is_swapped_and_the_swap_can_be_undone(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed, backup, removed = _removed_once(service, music)
    recovery = Path(str(removed["recovery_path"]))
    assert recovery.is_file()
    # Analysed: the past removals' scope names the removed copy (in recovery) and the kept one.
    counted = service.audio_quality_missing(scope="past_removals", count_only=True)
    assert counted["selected"] == 2 and counted["kept_copies_in_scope"] == 1
    _store(service, filed, _profile(errors=40))
    _store(service, recovery, _profile())
    service.update_settings({"duplicate_copies_quality_model": "detailed"})

    preview = service.invoke("library.duplicates.reaudit.preview", {})
    assert preview["read_only"] and preview["by_verdict"] == {"swap": 1}
    (item,) = preview["items"]
    assert item["verdict"] == "swap" and item["remove"] == [str(filed)]
    assert [entry["path"] for entry in item["restore"]] == [str(backup)]
    assert "decoder error" in item["reason"] and preview["confirmation_id"]
    assert preview["files_restored"] == 1 and preview["files_removed"] == 1
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_duplicates_reaudit(confirmation_id="0" * 64)

    result = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
    )
    assert result["status"] == "completed", result
    assert result["files_restored"] == 1 and result["files_removed"] == 1
    assert result["files_fingerprinted"] == 1
    assert backup.is_file() and not filed.exists()
    (outcome,) = result["items"]
    assert outcome["removal"]["removed"] == [str(filed)]
    # The restored copy kept its profile; the removal of the kept copy is restorable.
    store = AudioQualityStore(service.session_factory)
    assert profile_key(backup) in store.current(
        [(str(backup), backup.stat().st_size, backup.stat().st_mtime_ns)]
    )
    undo = service.restore_duplicate_copies(str(result["run_id"]))
    assert undo["restored_count"] == 1 and filed.is_file()
    # Nothing left to re-audit: the swap is history (its removal was restored).
    again = service.preview_duplicates_reaudit()
    assert again["confirmation_id"] is None


def test_kept_needs_analysis_and_states_that_cannot_be_reaudited(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    filed, _backup, removed = _removed_once(service, music)
    recovery = Path(str(removed["recovery_path"]))
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    preview = service.preview_duplicates_reaudit()
    assert preview["by_verdict"] == {"needs_analysis": 1} and preview["confirmation_id"] is None
    (item,) = preview["items"]
    assert item["verdict"] == "needs_analysis" and len(item["album"]["without_profile"]) == 2
    # Without require_analysis the header-only comparison keeps the decision.
    relaxed = service.preview_duplicates_reaudit(require_analysis=False)
    assert relaxed["by_verdict"] == {"kept": 1}
    _store(service, filed, _profile())
    _store(service, recovery, _profile())
    assert service.preview_duplicates_reaudit()["by_verdict"] == {"kept": 1}
    recovery.unlink()
    gone = service.preview_duplicates_reaudit()
    assert gone["by_verdict"] == {"recovery_missing": 1}
    assert gone["not_listed"] == {"recovery_missing": 1}
    with pytest.raises(ValueError, match="No past removal group"):
        service.preview_duplicates_reaudit(group_keys=["nope"])
    with pytest.raises(ValueError, match="32-hex"):
        service.preview_duplicates_reaudit(run_ids=["short"])


def test_a_better_loose_copy_is_restored_beside_a_whole_albums_copy(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    album = _album(music / "Main Library" / "Rush" / "A Farewell To Kings", 192)
    loose = _track(
        music / "Device Copies" / "F02" / "Xanadu.mp3",
        title="Xanadu",
        number=None,
        kbps=192,
        marker=b"LOOS",
    )
    xanadu = next(path for path in album if "Xanadu" in path.name)
    service.update_settings({"duplicate_copies_keep_whole_albums": True})
    _scan(service, music)
    service.fingerprint([xanadu, loose])
    result = _remove(service, [*album, loose])
    removed = next(
        entry for group in result["groups"] for entry in group["removed"] if entry["path"]
    )
    assert removed["path"] == str(loose)
    _store(service, xanadu, _profile(errors=40))
    _store(service, removed["recovery_path"], _profile())
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    preview = service.preview_duplicates_reaudit()
    (item,) = preview["items"]
    assert item["verdict"] == "restore_keep_both" and item["remove"] == []
    assert "whole album" in item["reason"]
    result = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
    )
    assert result["files_restored"] == 1 and result["files_removed"] == 0
    assert loose.is_file() and xanadu.is_file()


def test_the_reaudit_is_in_every_interface() -> None:
    from beatneat.automation.runs import spec_of
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item for item in _CAPABILITIES}
    assert not catalog["library.duplicates.reaudit.preview"].mutates_media
    execute = catalog["library.duplicates.reaudit.execute"]
    assert execute.mutates_media and execute.confirmation == "preview_id"
    spec = spec_of("library.duplicates.reaudit.execute")
    assert spec.resume == "all_new_confirmation"
    assert spec.preview == "library.duplicates.reaudit.preview"


def test_named_swap_confirmation_approves_only_matching_proposal(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    kept, alternative, removed = _removed_once(service, music)
    recovery = Path(str(removed["recovery_path"]))
    _store(service, kept, _profile(errors=40))
    _store(service, recovery, _profile())
    service.update_settings(
        {
            "duplicate_copies_quality_model": "detailed",
            "duplicate_reaudit_execute": "approved_proposals",
        }
    )
    service.propose_duplicates_reaudit()
    listing = service.duplicates_reaudit_proposals(pattern="decoder_errors")
    (proposal,) = listing["proposals"]
    assert listing["pattern_counts"]["decoder_errors"] == 1
    assert proposal["pattern"] == "decoder_errors"
    assert not service.duplicates_reaudit_proposals(pattern="bitrate")["proposals"]
    assert proposal["state"] == "proposed"
    keys = [proposal["key"]]
    preview = service.preview_duplicates_reaudit(group_keys=keys)

    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_duplicates_reaudit(
            confirmation_id="0" * 64,
            group_keys=keys,
            confirm_review=True,
            synchronize_plex=False,
        )
    assert service.duplicates_reaudit_proposals()["proposals"][0]["state"] == "proposed"
    assert kept.is_file() and not alternative.exists()

    service.decide_duplicates_reaudit(keys=keys, decision="reject")
    with pytest.raises(ValueError, match="changed or gone"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(preview["confirmation_id"]),
            group_keys=keys,
            confirm_review=True,
            synchronize_plex=False,
        )
    assert service.duplicates_reaudit_proposals()["proposals"][0]["state"] == "rejected"
    service.decide_duplicates_reaudit(keys=keys, decision="reopen")
    result = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]),
        group_keys=keys,
        confirm_review=True,
        synchronize_plex=False,
    )
    assert result["files_restored"] == result["files_removed"] == 1
    assert service.duplicates_reaudit_proposals()["proposals"][0]["state"] == "applied"
    assert alternative.is_file() and not kept.exists()


def test_reaudit_binds_local_playlist_before_retiring_the_former_kept_copy(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    original, restored, removed = _removed_once(service, music)
    _store(service, original, _profile(errors=40))
    _store(service, Path(removed["recovery_path"]), _profile())
    service.update_settings({"duplicate_copies_quality_model": "detailed"})

    playlist = music / "Order.m3u8"
    first = original.relative_to(music).as_posix().encode()
    second = restored.relative_to(music).as_posix().encode()
    before = b"#EXTM3U\r\n" + first + b"\r\nOutro.mp3\r\n" + first + b"\r\n"
    playlist.write_bytes(before)
    preview = service.preview_duplicates_reaudit()
    (edit,) = preview["playlist_edits"]
    assert [entry["after"].encode() for entry in edit["entries"]] == [second, second]
    assert not restored.exists()

    playlist.write_bytes(before + b"# manual edit")
    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_duplicates_reaudit(
            confirmation_id=preview["confirmation_id"], synchronize_plex=False
        )
    assert original.is_file() and not restored.exists()
    playlist.write_bytes(before)
    preview = service.preview_duplicates_reaudit()
    result = service.execute_duplicates_reaudit(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["files_removed"] == 1, result
    assert not original.exists() and restored.is_file()
    assert playlist.read_bytes() == before.replace(first, second)

    undo = service.restore_duplicate_copies(result["run_id"])
    assert undo["restored_count"] == 1
    assert original.is_file() and restored.is_file()
    assert playlist.read_bytes() == before


@pytest.mark.parametrize("choice", ["use_recovery", "leave_playlists"])
def test_reaudit_requires_an_explicit_recycle_bin_choice_for_local_playlists(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    from beatneat.application import duplicate_recycle

    service, music = library
    original, restored, removed = _removed_once(service, music)
    _store(service, original, _profile(errors=40))
    _store(service, Path(removed["recovery_path"]), _profile())
    service.update_settings(
        {
            "duplicate_copies_quality_model": "detailed",
            "local_removal_destination": "windows_recycle_bin",
        }
    )
    recycled = music.parent / "$Recycle.Bin" / "Recycled.mp3"
    recycled.parent.mkdir()
    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda path: False)
    monkeypatch.setattr(duplicate_recycle, "send2trash", lambda path: Path(path).rename(recycled))
    playlist = music / "Order.m3u8"
    before = original.relative_to(music).as_posix().encode() + b"\r\n"
    playlist.write_bytes(before)
    first = service.preview_duplicates_reaudit()
    assert first["confirmation_id"] is None and first["playlist_choice_required"]
    assert {item["value"] for item in first["playlist_removal_choices"]} == {
        "use_recovery",
        "leave_playlists",
    }
    preview = service.invoke(
        "library.duplicates.reaudit.preview", {"playlist_removal_choice": choice}
    )
    result = service.invoke(
        "library.duplicates.reaudit.execute",
        {
            "confirmation_id": preview["confirmation_id"],
            "playlist_removal_choice": choice,
            "synchronize_plex": False,
        },
    )
    assert result["files_removed"] == 1, result
    assert not original.exists() and restored.exists()
    if choice == "use_recovery":
        assert not recycled.exists()
        assert playlist.read_bytes() == restored.relative_to(music).as_posix().encode() + b"\r\n"
        assert service.restore_duplicate_copies(result["run_id"])["restored_count"] == 1
    else:
        assert recycled.is_file()
    assert playlist.read_bytes() == before


def test_reaudit_does_not_hide_the_playlist_undo_of_an_earlier_removal(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    playlist = music / "Order.m3u8"
    playlist.write_bytes(b"Device Copies/F01/Roam.mp3\n")
    original, removed_copy, removed = _removed_once(service, music)
    _store(service, original, _profile(errors=40))
    _store(service, Path(removed["recovery_path"]), _profile())
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    after_first_removal = playlist.read_bytes()
    assert after_first_removal == original.relative_to(music).as_posix().encode() + b"\n"

    with pytest.raises(ValueError, match="review its playlist Undo separately"):
        service.preview_duplicates_reaudit()
    assert original.is_file() and not removed_copy.exists()
    assert playlist.read_bytes() == after_first_removal

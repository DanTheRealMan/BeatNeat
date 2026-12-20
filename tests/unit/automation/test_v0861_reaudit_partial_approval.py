"""0.8.61: when only some approved swaps changed since approval, the preview of every approved
swap covers exactly the unchanged ones, as execute does.

The changed ones are named apart ("changed since you approved; not included") and take no part in
the confirmation, the counts or the playlist effects: a playlist only a changed swap would edit
asks for no choice and cannot block the swaps that are carried out. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import (  # noqa: F401 - the fixture
    _profile,
    _remove,
    _store,
    library,
)

from beatneat.automation.duplicate_reaudit import APPROVAL_CHANGED_NOTE
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_swap_repository import SwapProposalStore
from beatneat.ui import duplicate_swaps_flow as flow


def _song(service: AutomationService, music: Path, title: str) -> tuple[Path, Path]:
    """A removal whose removed copy now wins: the kept copy is restored over, then removed."""

    filed = _mp3(music / "Main Library" / "B-52s" / f"{title}.mp3", title=title, kbps=192)
    backup = _mp3(
        music / "Device Copies" / "F01" / f"{title}.mp3", title=title, kbps=192, marker=b"BBBB"
    )
    _scan(service, music)
    service.fingerprint([filed, backup])
    result = _remove(service, [filed, backup])
    ((removed,),) = (group["removed"] for group in result["groups"])
    assert removed["path"] == str(backup) and not backup.exists()
    _store(service, filed, _profile(errors=40))
    _store(service, Path(removed["recovery_path"]), _profile())
    return filed, backup


def _two_approved(
    service: AutomationService, music: Path
) -> tuple[dict[str, tuple[Path, Path]], str, str]:
    songs = {title: _song(service, music, title) for title in ("Roam", "Love Shack")}
    service.update_settings(
        {
            "duplicate_copies_quality_model": "detailed",
            "duplicate_reaudit_execute": "approved_proposals",
        }
    )
    service.propose_duplicates_reaudit(require_analysis=False)
    store = SwapProposalStore(service.session_factory)
    keys = sorted(store.active_keys())
    assert len(keys) == 2
    service.decide_duplicates_reaudit(keys=keys, decision="approve")
    by_song = {
        title: next(
            key
            for key in keys
            if any(
                copy["path"] == str(songs[title][1])
                for copy in store.get_many([key])[key].document["keep"]
            )
        )
        for title in songs
    }
    # The plan approved then is not the plan now for Love Shack (what a change to its copies
    # does); Roam is unchanged.
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE duplicate_swap_proposals SET authority_digest = :digest "
                "WHERE proposal_key = :key"
            ),
            {"digest": "0" * 64, "key": by_song["Love Shack"]},
        )
    return songs, by_song["Roam"], by_song["Love Shack"]


@pytest.mark.parametrize("name_the_swaps", [True, False])
def test_only_the_unchanged_approved_swaps_are_previewed_confirmed_and_carried_out(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    name_the_swaps: bool,
) -> None:
    from beatneat.application import duplicate_recycle

    service, music = library
    songs, unchanged, changed = _two_approved(service, music)
    (roam_filed, roam_backup), (shack_filed, shack_backup) = songs["Roam"], songs["Love Shack"]
    # A playlist only the changed swap would edit, with removals going to the Recycle Bin: it
    # needed a playlist choice and so blocked Roam's swap until 0.8.61.
    service.update_settings({"local_removal_destination": "windows_recycle_bin"})
    recycled = music.parent / "$Recycle.Bin" / "Recycled.mp3"
    recycled.parent.mkdir()
    monkeypatch.setattr(duplicate_recycle, "is_network_path", lambda path: False)
    monkeypatch.setattr(duplicate_recycle, "send2trash", lambda path: Path(path).rename(recycled))
    playlist = music / "Shack.m3u8"
    before = shack_filed.relative_to(music).as_posix().encode() + b"\r\n"
    playlist.write_bytes(before)

    preview = service.preview_duplicates_reaudit(approved=True, require_analysis=False)

    assert preview["group_keys"] == [unchanged]
    assert [item["key"] for item in preview["items"]] == [unchanged]
    assert preview["actionable_count"] == 1
    assert preview["files_restored"] == preview["files_removed"] == 1
    assert preview["approval_changed"] == [changed]
    (left_out,) = preview["not_included"]
    assert left_out["key"] == changed and left_out["note"] == APPROVAL_CHANGED_NOTE
    assert [copy["path"] for copy in left_out["keep"]] == [str(shack_backup)]
    assert not preview["playlist_choice_required"] and preview["playlist_edits"] == []
    assert preview["confirmation_id"]

    spec = flow.confirmation(preview)
    assert spec.title == "Carry out 1 swap"
    assert spec.problems == (
        f"{flow.copies_words(left_out['keep'])}: changed since you approved; not included.",
    )
    assert "1 approved swap changed since you approved and is not included." in spec.summary
    assert all(str(shack_filed) != row.tooltip for row in spec.rows)
    assert {row.tooltip for row in spec.rows} == {str(roam_filed), str(roam_backup)}

    result: dict[str, Any] = service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]),
        group_keys=preview["group_keys"] if name_the_swaps else None,
        approved=True,
        require_analysis=False,
        synchronize_plex=False,
    )

    assert result["files_restored"] == result["files_removed"] == 1, result
    assert roam_backup.is_file() and not roam_filed.exists() and recycled.is_file()
    assert shack_filed.is_file() and not shack_backup.exists()
    assert playlist.read_bytes() == before
    states = {
        key: proposal.state
        for key, proposal in SwapProposalStore(service.session_factory)
        .get_many([unchanged, changed])
        .items()
    }
    assert states == {unchanged: "applied", changed: "approved"}


def test_an_execute_with_the_whole_plans_confirmation_is_refused_when_some_changed(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    songs, unchanged, changed = _two_approved(service, music)
    both = service.preview_duplicates_reaudit(
        group_keys=[unchanged, changed], require_analysis=False
    )
    assert both["actionable_count"] == 2 and both["confirmation_id"]

    with pytest.raises(ValueError, match="changed since the preview"):
        service.execute_duplicates_reaudit(
            confirmation_id=str(both["confirmation_id"]),
            approved=True,
            require_analysis=False,
            synchronize_plex=False,
        )
    for filed, backup in songs.values():
        assert filed.is_file() and not backup.exists()

"""The last member of a selection gets the same preview and recovery as the first."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from beatneat.automation import duplicate_user_data_operations as carries
from beatneat.automation import plex_regroup_operations as regroup
from beatneat.automation import tranche_operations as tranche
from beatneat.automation.api import StaleFramesRewriteUndoRequest
from beatneat.automation.stale_frames_operations import StaleFramesRewriteOperations


@pytest.mark.parametrize("n", [1, 1001, 10001])
def test_receipt_reaches_bulk_undo(monkeypatch, n):
    ids = [f"{i:032x}" for i in range(n)]
    service = NS(session_factory=nullcontext, undo_review_apply=Mock(return_value={}))
    ops = tranche.TrancheOperations(service)
    monkeypatch.setattr(tranche, "TrancheJobRepository", lambda _: NS(item_counts=lambda _: {}))
    ops._job = lambda _: NS(steps={}, tranche_id="run", name="run", item_count=n, created_at="")
    ops._items = lambda _: [
        NS(
            decision="keep",
            outcome=None,
            state="written",
            pilot=False,
            verification=None,
            unwritten_check=None,
            detail={"full_auto": {"backup_retained": True, "metadata_operation_id": key}},
        )
        for key in ids
    ]
    undo = ops._step_receipt(NS(tranche_id="run"))["undo"]
    assert undo["count"] == n
    assert undo["operation_ids"] == ids
    request = StaleFramesRewriteUndoRequest(**undo["bulk"]["arguments"])
    result = StaleFramesRewriteOperations(service).undo_rewrite(request.operation_ids)
    assert [item["operation_id"] for item in result["undone"]] == ids


def test_regroup_keeps_every_ignored_path_in_preview_and_summary():
    paths = [Path(f"song{i}") for i in range(501)]
    ops = regroup.PlexRegroupOperations(NS(_configured_plex=lambda: (Mock(), None, None)))
    ops.units = lambda *a, **kw: [1]
    items = [{"path": str(path), "status": "not_in_plex"} for path in paths]
    ops._plan_unit = lambda *a, **kw: {"status": "held", "ignored_tags": items}
    preview = ops.preview(paths, check={"items": items})
    for result in (preview, regroup._summary(preview)):
        assert result["ignored_tags_count"] == 501
        assert result["ignored_tags_paths"] == list(map(str, paths))
        assert result["not_in_plex_paths"] == list(map(str, paths))


def test_restore_includes_old_carries_and_all_targets():
    ops = carries.DuplicateUserDataOperations(None)
    entries = [
        NS(
            entry_id=str(i),
            last_sequence=i,
            state="CARRIED",
            started={"removed": [{"path": f"song{i}"}]},
        )
        for i in range(10001, 0, -1)
    ]
    ops._journal = lambda: NS(
        list_recent=lambda limit: entries[:limit],
        recent_page=lambda limit, run_id, before: [
            e for e in entries if before is None or e.last_sequence < before
        ][:limit],
    )
    assert len(ops.carried_removed_paths()) == len(entries)
    targets = [
        NS(target_path=f"song{i:05}", carries=True, plex_changes=False) for i in range(10001)
    ]
    assert carries._restore_targets(targets[::-1], live=True) == targets


def test_cancel_does_not_write_frames_ahead_of_the_journal():
    ops = carries.DuplicateUserDataOperations(
        NS(_settings=lambda: NS(duplicate_user_data_restore_plan="check"))
    )
    bound = [carries.TargetCarry(str(i), f"song{i}", "") for i in range(2001)]
    ops._retro_plan = lambda **kw: {"bound": bound, "confirmation_id": "ok", "backup": {}}
    written = []

    def write(targets, *_):
        written.extend(targets)
        return {}

    ops._write_frames = write
    ops._begin = lambda target, **kw: NS(plex_key=None)
    ops._finish = lambda *_: {"state": "CARRIED"}
    result = ops.execute(
        backup_path=Path("copy"), confirmation_id="ok", is_cancelled=lambda: bool(written)
    )
    assert result["status"] == "cancelled"
    assert 0 < len(written) <= 256
    assert len(result["items"]) == len(written)


def test_mixed_covers_keep_explicit_selection_and_large_album(monkeypatch):
    import hashlib

    from beatneat.automation import mixed_covers_operations as covers
    from beatneat.automation.api import MixedCoversExecuteRequest, MixedCoversPreviewRequest
    from beatneat.automation.service import _ArtworkPlan

    keys = [str(i) for i in range(501)]
    choices = dict.fromkeys(keys, "a" * 64)
    assert covers._keys_argument(keys, required=True) == keys
    assert covers._choices_argument(choices, keys) == choices
    assert MixedCoversPreviewRequest(keys=keys, choices=choices).keys == keys
    ids = list(range(10001))
    assert (
        MixedCoversExecuteRequest(
            confirmation_id="id", keys=keys, choices=choices, record_ids=ids
        ).record_ids
        == ids
    )
    ops = covers.MixedCoversOperations(Mock())
    album = NS(
        key="one",
        release_id=None,
        selection_reason="majority",
        title="Set",
        owner="Band",
        source="one.mp3",
        source_size=1,
        source_mtime_ns=2,
        sha256=hashlib.sha256(b"x").hexdigest(),
    )
    tracks = [NS(path=f"song{i}.mp3", size_bytes=1, modified_time_ns=2) for i in ids[:501]]
    monkeypatch.setattr(covers, "_identity", lambda _: (1, 2))
    monkeypatch.setattr(
        covers, "read_front_picture", lambda _: NS(data=b"x", mime_type="image/jpeg")
    )
    groups = []

    def plan(_, group, *args):
        groups.append(len(group))
        return Mock(spec=_ArtworkPlan)

    ops._artwork_plan = plan
    monkeypatch.setattr(covers, "replace", lambda plan, **_: plan)
    ops._service._execute_confirmed_artwork_plan.return_value = {}
    ops._write_album(album, tracks, Mock(), True)
    assert groups == [500, 1]


def test_large_album_and_folder_requests_keep_the_last_entry():
    from beatneat.automation import api
    from beatneat.automation import plex_va_split_operations as splits

    keys = [str(i) for i in range(10001)]
    assert api.PlexAlbumConsolidationPreviewRequest(group_ids=keys).group_ids == keys
    for request in (api.FolderArtQuarantinePreviewRequest, api.PlexFolderArtRepairPreviewRequest):
        assert request(folders=keys).folders[-1] == Path(keys[-1])
    assert api.PlexVariousArtistsSplitsRepairPreviewRequest(folders=keys).folders == keys
    paths = [str(i) for i in range(100001)]
    assert (
        api.PlexVariousArtistsSplitsRepairRequest(paths=paths, confirmation_id="ok").paths == paths
    )
    settings = NS(
        batch_failure_policy="stop",
        batch_failure_limit=3,
        plex_various_artists_tag_authority="enforce",
        plex_check_resync_pause_seconds=0,
        plex_check_resync_batch_size=50,
    )
    ops = splits.PlexVariousArtistsSplitOperations(NS(_settings=lambda: settings))
    units = [
        NS(
            paths=paths[i : i + 10],
            track_count=len(paths[i : i + 10]),
            folder=str(Path(str(i)).absolute()),
            document=lambda _, i=i: {"folder": str(i)},
        )
        for i in range(0, len(paths), 10)
    ]
    ops._snapshot = lambda **kw: (
        NS(units=units, albums=[], authority="a", taken_at="now", counts={}, research_units=[]),
        0,
    )
    ops._authority = lambda paths: {"settings": {}, "paths": paths}
    preview = ops.preview(folders=[u.folder for u in units])
    assert len(preview["folders"]) == 10001 and preview["paths"] == paths

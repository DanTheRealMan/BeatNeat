"""Plex re-sync accounts for individual songs even when a request returns normally."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_v0721_renamed_reverification import _plex_service
from tests.unit.automation.test_v0789_va_splits import _splitting

from beatneat.application.plex_followup import followup_notes
from beatneat.automation.plex_check_operations import PlexCheckOperations
from beatneat.automation.service import (
    _combine_plex_lane_results,
    _record_full_auto_plex_verification,
)
from beatneat.automation.tranche_operations import TrancheOperations
from beatneat.config import UserSettings


def _engine(calls: list[list[Path]], reply: dict[str, Any], **settings: Any) -> PlexCheckOperations:
    def execute(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
        calls.append(paths)
        return reply if len(calls) == 1 else {"status": "accepted", "failed_count": 0}

    service = SimpleNamespace(
        _settings=lambda: UserSettings(**settings),
        preview_plex_sync=lambda *a, **kw: {"confirmation_id": "preview"},
        execute_plex_sync=execute,
    )
    return PlexCheckOperations(service)


@pytest.mark.parametrize("policy", ["stop", "continue"])
def test_wholly_failed_reply_obeys_batch_policy(tmp_path: Path, policy: str) -> None:
    paths = [str(tmp_path / folder / "song.mp3") for folder in ("first", "second")]
    calls: list[list[Path]] = []
    engine = _engine(
        calls,
        {"status": "attention", "failed_count": 1, "failed_items": [{"path": paths[0]}]},
        batch_failure_policy=policy,
    )
    result = engine.resync_paths(paths, fields=None, batch_size=1, pause_seconds=0, verify=False)
    stop = policy == "stop"
    assert len(calls) == (1 if stop else 2)
    assert result["stop_reason"] == ("batch_failed" if stop else None)
    assert result["batches_failed"] == 1
    assert result["file_counts"] == {"failed": 1, "skipped": 0, "not_started": int(stop)}
    assert result["synchronized_paths_count"] == int(not stop)


def test_pausing_again_during_continue_keeps_the_failed_song(
    tmp_path: Path,
) -> None:
    from beatneat.application.batch_planning import plan_digest
    from beatneat.automation.batch_failures import continuation

    songs = [tmp_path / f"{i}.mp3" for i in range(3)]
    names = list(map(str, songs))
    calls = []
    ops = _engine(
        calls,
        {"status": "failed"},
        batch_failure_policy="pause",
        batch_failure_limit=1,
        plex_check_resync_verify=False,
    )
    token = plan_digest(ops._resync_authority(names, None))
    first = ops.execute_resync(songs, confirmation_id=token)
    assert first["status"] == "paused"
    with continuation([{"status": "paused", "result": first}]):
        middle = ops.execute_resync(songs, confirmation_id=token, is_cancelled=lambda: True)
    assert middle["status"] == "cancelled"
    with continuation([{"status": "paused", "result": middle}]):
        final = ops.execute_resync(songs, confirmation_id=token)
    assert calls == [[song] for song in songs]
    assert final["file_counts"]["failed"] == 1
    assert final["remaining_batches"] == [{"index": 0, "paths": names[:1]}]
    assert final["status"] == "partial"


@pytest.mark.parametrize("requests", [1, 3])
def test_a_failure_is_retried_once_and_only_successes_are_checked(
    tmp_path: Path, requests: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [str(tmp_path / f"{i}.mp3") for i in range(3)]
    engine = _engine(
        [],
        {
            "status": "attention",
            "failed_count": requests,
            "failed_items": [{"path": paths[1]}] * requests,
        },
    )
    checked = []

    def check(batch: list[Path], **kwargs: Any) -> None:
        checked.extend(map(str, batch))
        raise ValueError("offline")

    monkeypatch.setattr(engine, "check", check)
    result = engine.resync_paths(paths, fields=None, batch_size=5, pause_seconds=0, verify=True)
    assert result["status"] == "partial"
    assert result["synchronized_paths_count"] == 2
    assert result["file_counts"]["failed"] == 1
    assert result["remaining_batches"] == [{"index": 0, "paths": [paths[1]]}]
    assert checked == paths[::2]


@pytest.mark.parametrize(
    "reply",
    [
        {"status": "partial", "failed_count": 1},
        {"status": "attention", "failed_items": [{"path": "elsewhere.mp3"}]},
        {"status": "attention", "failed_items": [None]},
        {"status": "accepted", "failed_count": "unknown"},
        {"status": "accepted", "verification": {"items": [None]}},
        {"status": "attention"},
        {"status": "accepted", "verification": {"items": []}},
        {},
    ],
)
def test_an_uncertain_reply_cannot_identify_any_success(
    tmp_path: Path, reply: dict[str, Any]
) -> None:
    paths = [str(tmp_path / f"{i}.mp3") for i in range(3)]
    result = _engine([], reply).resync_paths(
        paths, fields=None, batch_size=5, pause_seconds=0, verify=False
    )
    assert result["synchronized_paths_count"] == 0
    assert result["status"] == "partial"
    assert result["remaining_batches"] == [{"index": 0, "paths": paths}]
    assert "not confirmed" in result["batches"][0]["message"]


def test_read_back_and_individual_receipts_must_agree(tmp_path: Path) -> None:
    paths = [str(tmp_path / f"{i}.mp3") for i in range(6)]
    reply = {
        "status": "attention",
        "failed_items": [{"path": paths[0]}],
        "not_compared": [{"paths": [paths[1]]}],
        "sync_rows": [{"path": paths[2], "state": "unconfirmed"}],
        "verification": {
            "items": [
                {"source_path": path, "status": "synchronized" if i != 3 else "different"}
                for i, path in enumerate(paths[:5])
            ]
        },
    }
    result = _engine([], reply).resync_paths(
        paths, fields=None, batch_size=10, pause_seconds=0, verify=False
    )
    assert result["synchronized_paths_count"] == 1
    assert result["remaining_batches"] == [{"index": 0, "paths": paths[:4] + paths[5:]}]
    assert result["status"] == "partial"


def test_a_stop_keeps_the_later_field_groups_in_the_retry_list(tmp_path: Path) -> None:
    paths = [str(tmp_path / f"{i}.mp3") for i in range(3)]
    result = _engine([], {"status": "failed"}).resync_paths(
        paths,
        fields=None,
        batch_size=10,
        pause_seconds=0,
        verify=False,
        field_scopes={paths[0]: ["title"]},
    )
    assert result["remaining_batches"] == [
        {"index": 0, "paths": paths[:1]},
        {"index": 1, "paths": paths[1:]},
    ]
    assert result["file_counts"]["not_started"] == 2


def test_tranche_does_not_promote_a_failed_song_omitted_from_the_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [tmp_path / f"{i}.mp3" for i in range(2)]
    checked = [{"path": str(path), "status": "different"} for path in paths]
    reply = {
        "status": "partial",
        "remaining_batches": [{"index": 0, "paths": [str(paths[1])]}],
        "synchronized_paths_count": 1,
        "verification": {"remaining_paths": []},
    }
    service = SimpleNamespace(
        _settings=lambda: UserSettings(plex_sync_mode="automatic", plex_regroup_after_write="off"),
        plex_check=lambda *a, **kw: {"items": checked},
        _plex_check=lambda: SimpleNamespace(resync_paths=lambda *a, **kw: reply),
    )
    operations = TrancheOperations(service)
    monkeypatch.setattr(operations, "_current", lambda item: paths[item.index])
    saved = {}
    monkeypatch.setattr(
        operations, "_update_item", lambda key, i, detail: saved.update({i: detail})
    )
    context = SimpleNamespace(tranche_id="job", cancelled=lambda: False, is_cancelled=None)
    summary = operations._plex_check_and_resync(
        context, [SimpleNamespace(index=i, detail={}) for i in range(2)]
    )
    assert summary["resynchronized"] == summary["synchronized"] == 1
    assert saved[1]["plex"]["status"] == "different"
    assert not saved[1]["plex"].get("resynchronized")


def test_full_auto_does_not_promote_failed_or_unconfirmed_matches(tmp_path: Path) -> None:
    paths = [str(tmp_path / f"{i}.mp3") for i in range(3)]
    result = {
        "status": "attention",
        "failed_count": 1,
        "failed_items": [{"path": paths[0]}],
        "sync_rows": [{"path": paths[1], "state": "unconfirmed"}],
        "verification": {
            "items": [{"source_path": path, "status": "synchronized"} for path in paths]
        },
    }
    combined = _combine_plex_lane_results({"after": result})
    assert combined and combined["verification"]["counts"]["synchronized"] == 1
    items = [{"path": path, "outcome": "no_changes", "warnings": []} for path in paths]
    _record_full_auto_plex_verification(items, combined)
    assert [item["outcome"] for item in items] == [
        "no_changes",
        "no_changes",
        "no_changes_plex_synchronized",
    ]
    assert all(item["requires_attention"] for item in items[:2])


def test_followup_keeps_an_unconfirmed_song_beside_a_named_failure(tmp_path: Path) -> None:
    paths = tuple(tmp_path / f"{i}.mp3" for i in range(3))
    notes = followup_notes(
        {
            "status": "attention",
            "failed_items": [{"path": str(paths[0]), "message": "busy"}],
            "not_compared": [{"paths": [str(paths[1])]}],
        },
        paths,
    )
    assert set(notes) == set(paths[:2])
    assert "not confirmed" in notes[paths[1]].message


def test_sync_page_does_not_show_matches_when_the_failure_was_unnamed(tmp_path: Path) -> None:
    from beatneat.ui.plex_sync_rows import read_back

    paths = [str(tmp_path / f"{i}.mp3") for i in range(2)]
    back = read_back(
        {
            "status": "attention",
            "failed_count": 1,
            "verification": {
                "items": [{"source_path": path, "status": "synchronized"} for path in paths]
            },
        }
    )
    assert not back.matched
    assert back.unread == set(paths)


def test_renamed_song_is_not_counted_before_the_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, fake, path = _plex_service(tmp_path, monkeypatch, "beatneat-uat-renamed")
    try:
        service.compare_plex([path], verify_artwork_content=False)
        fake.readd()
        monkeypatch.setattr(
            service, "_automatic_plex_after_apply", lambda *a, **kw: {"status": "failed"}
        )
        _, summary = service._plex_regroup_pass(
            [path],
            allowed_fields_by_path=None,
            progress=None,
            is_cancelled=None,
            reverify_paths=[path],
            settle_seconds=0,
        )
        assert summary["status"] == "failed" and summary["candidate_count"] == 1
        assert summary["renamed_resynchronized_count"] == 0
        assert not summary["renamed_resynchronized_paths"]
    finally:
        service.close()


def test_various_artists_repair_keeps_a_failed_song_for_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, _, _ = _splitting(tmp_path)
    try:
        op = "plex.various_artists_splits.repair."
        plan = service.invoke(op + "preview", {})
        execute = service.execute_plex_sync

        def partial(paths: list[Path], **kwargs: Any) -> dict[str, Any]:
            result = execute(paths, **kwargs)
            return {
                **result,
                "status": "attention",
                "failed_count": 1,
                "failed_items": [{"path": plan["paths"][0]}],
            }

        monkeypatch.setattr(service, "execute_plex_sync", partial)
        result = service.invoke(
            op + "execute", {"paths": plan["paths"], "confirmation_id": plan["confirmation_id"]}
        )
        assert result["counts"]["repaired"] == 1
        assert result["counts"]["failed"] == 1
        assert result["remaining_batches"] == [{"index": 0, "paths": plan["paths"][:1]}]
    finally:
        service.close()

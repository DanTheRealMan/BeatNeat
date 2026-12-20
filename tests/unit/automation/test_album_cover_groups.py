"""A group owns exactly the new pictures that were selected, even after a stop."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.unit.application.test_album_cover_plan import _IMAGE, picture, saved_album
from tests.unit.automation.test_kodi_album_cover_files import PREFIX, _execute, _undo
from tests.unit.automation.test_v0861_repair_on_apply import _candidate

from beatneat.application.saved_covers import save_approved_cover
from beatneat.automation.service import AutomationService
from beatneat.providers.artwork import validate_artwork_bytes

GROUP = PREFIX + "group."


def _more(service: AutomationService, track: Path, count: int = 1) -> list[Path]:
    tracks = [track]
    payload = validate_artwork_bytes(
        url=_IMAGE.image_url, data=picture(), content_type="image/jpeg"
    )
    for i in range(count):
        second = track.parent / str(i) / "Two.mp3"
        second.parent.mkdir()
        copyfile(track, second)
        service.scan(selected_files=[second])
        candidate = _candidate(service, second, f"Album {i}")
        with service.session_factory.begin() as session:
            save_approved_cover(
                session, path=second, candidate_id=candidate, image=_IMAGE, payload=payload
            )
        tracks.append(second)
    return tracks


def _preview(service: AutomationService, device: str, tracks: list[Path]) -> dict[str, Any]:
    return service.invoke(GROUP + "preview", {"device": device, "paths": list(map(str, tracks))})


def _run(
    service: AutomationService, preview: dict[str, Any], *, undo: bool = False, controls: Any = None
) -> dict[str, Any]:
    return service.invoke(
        GROUP + ("undo.execute" if undo else "execute"),
        {"confirmation_id": preview["confirmation_id"]},
        controls=controls,
    )


def _review(service: AutomationService, group_id: str) -> dict[str, Any]:
    return service.invoke(GROUP + "undo.preview", {"group_id": group_id})


def test_one_confirmation_binds_distinct_folders_and_their_child_previews(tmp_path: Path) -> None:
    service, track, device, data = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track)
        for invalid in ([], [track, track], [track, track.parent / "other.mp3"]):
            with pytest.raises(ValueError):
                _preview(service, device, invalid)
        target = track.parent / "folder.jpg"
        target.write_bytes(picture("red"))
        with pytest.raises(ValueError):
            _preview(service, device, tracks)
        target.unlink()
        preview = _preview(service, device, tracks)
        assert preview["count"] == 2 and preview["expires_at"]
        assert [p["path"] for p in preview["items"]] == list(map(str, tracks))
        child = preview["items"][0]["operation_id"]
        with pytest.raises(ValueError):
            _execute(service, child)
        assert not target.exists()
        with pytest.raises(ValueError):
            _run(service, preview, undo=True)
        result = _run(service, preview)
        assert target.read_bytes() == data
        assert result["operation_ids"] == [p["operation_id"] for p in preview["items"]]
        with pytest.raises(ValueError):
            _run(service, preview)
        _undo(service, child)
        check = _review(service, result["group_id"])
        assert check["count"] == 1 and check["skipped"][0]["state"] == "undone"
        assert _run(service, check, undo=True)["done_count"] == 1
        with pytest.raises(ValueError):
            _run(service, check, undo=True)
        assert not any(p.with_name("folder.jpg").exists() for p in tracks)


def test_changed_picture_stays_in_place_and_is_named_beside_the_matching_subset(
    tmp_path: Path,
) -> None:
    service, track, device, data = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track, 2)
        result = _run(service, _preview(service, device, tracks))
        group = result["group_id"]
        targets = [p.parent / "folder.jpg" for p in tracks]
        other = picture("green")
        targets[1].write_bytes(other)
        check = _review(service, group)
        assert check["count"] == 2
        assert [p["target"] for p in check["items"]] == [str(targets[2]), str(targets[0])]
        assert len(check["skipped"]) == 1 and check["skipped"][0]["reason"]
        assert check["skipped"][0]["target"] == str(targets[1])
        undone = _run(service, check, undo=True)
        assert undone["done_count"] == 2
        assert (
            targets[1].read_bytes() == other and not targets[0].exists() and not targets[2].exists()
        )
        again = _review(service, group)
        assert again["count"] == 0 and not again["confirmation_id"]
        with service.session_factory() as session:
            phases = (
                session.execute(
                    text(
                        "SELECT phase FROM album_cover_file_events WHERE "
                        "operation_id=:op ORDER BY event_index"
                    ),
                    {"op": result["operation_ids"][1]},
                )
                .scalars()
                .all()
            )
            assert phases[-1] == "COMMITTED"
        for i in (0, 2):
            recovery = (
                Path(service._settings().backup_directory)
                / "album-covers"
                / result["operation_ids"][i]
            )
            assert any(p.read_bytes() == data for p in recovery.glob("undo-*.jpg"))


def test_stop_and_activity_group_do_not_depend_on_the_receipt_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import activity_feed

    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track, 2)
        preview = _preview(service, device, tracks)
        seen = []
        controls = SimpleNamespace(
            hooks=lambda _kind: dict(
                progress=lambda done, total, _label: seen.append((done, total)),
                is_cancelled=lambda: (2, 3) in seen,
            )
        )
        result = _run(service, preview, controls=controls)
        assert result["cancelled"] and result["done_count"] == 2
        assert not tracks[-1].with_name("folder.jpg").exists()
        with pytest.raises(ValueError):
            _execute(service, preview["items"][-1]["operation_id"])
        with pytest.raises(ValueError):
            _run(service, preview)
        monkeypatch.setattr(activity_feed, "TOOL_JOURNAL_LIMIT", 1)
        rows = [
            row
            for row in service.activity_rows()["entries"]
            if row["key"].startswith("album_cover")
        ]
        assert len(rows) == 1 and rows[0]["key"] == "album_cover_group:" + result["group_id"]
        assert "2 of 3" in rows[0]["title"]
        assert len(rows[0]["tracks"]) == 3
        assert rows[0]["undo_operation"] == GROUP + "undo.preview"
        assert service.activity_row_detail(rows[0]["key"])["steps"]
        check = _review(service, result["group_id"])
        assert check["count"] == 2 and len(check["skipped"]) == 1
        assert _run(service, check, undo=True)["done_count"] == 2


def test_lost_reply_never_replays_and_undo_rechecks_the_first_changed_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.album_cover_transactions import AlbumCoverTransactions

    class Interrupted(BaseException):
        pass

    service, track, device, data = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track)
        preview = _preview(service, device, tracks)
        execute = AlbumCoverTransactions.execute

        def interrupt(*args, **kwargs):
            execute(*args, **kwargs)
            raise Interrupted

        with monkeypatch.context() as patch:
            patch.setattr(AlbumCoverTransactions, "execute", interrupt)
            with pytest.raises(Interrupted):
                _run(service, preview)
        with pytest.raises(ValueError):
            _run(service, preview)
        assert track.with_name("folder.jpg").read_bytes() == data
        assert not tracks[1].with_name("folder.jpg").exists()
        review = _review(service, preview["group_id"])
        assert review["count"] == 1
        other = picture("blue")
        track.with_name("folder.jpg").write_bytes(other)
        result = _run(service, review, undo=True)
        assert result["done_count"] == 0 and result["problems"]
        assert track.with_name("folder.jpg").read_bytes() == other
        with pytest.raises(ValueError):
            _run(service, review, undo=True)


def test_group_guards_refuse_replaced_members_forged_heads_or_direct_intent(tmp_path: Path) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        preview = _preview(service, device, _more(service, track))
        for statement in (
            "DELETE FROM album_cover_group_events",
            "UPDATE album_cover_group_members SET position=position+2",
            "INSERT OR REPLACE INTO album_cover_group_members "
            "SELECT * FROM album_cover_group_members",
            "INSERT INTO album_cover_group_members SELECT :fake,position,"
            "operation_id,target_key,head_sequence FROM album_cover_group_members LIMIT 1",
            "INSERT INTO album_cover_group_events(confirmation_id,group_id,phase,total,"
            "occurred_at) SELECT :fake,group_id,'PREVIEWED',total,occurred_at "
            "FROM album_cover_group_events",
            "INSERT INTO album_cover_file_events(operation_id,target_key,event_index,phase,"
            "plan_document,details_document,occurred_at) SELECT operation_id,target_key,2,"
            "'INTENT_RECORDED',plan_document,'{}',occurred_at FROM album_cover_file_events LIMIT 1",
        ):
            with pytest.raises(IntegrityError), service.session_factory.begin() as session:
                session.execute(text(statement), {"fake": "b" * 32})
        assert _run(service, preview)["done_count"] == 2


@contextmanager
def _sqlite_clock(service: AutomationService, now: Callable[[], int]) -> Iterator[None]:
    from sqlalchemy import event

    with service.session_factory() as session:
        engine = session.get_bind()
    engine.dispose()

    @event.listens_for(engine, "connect")
    def clock(connection, *_args):
        connection.create_function("strftime", 2, lambda *_: str(now()))

    try:
        yield
    finally:
        event.remove(engine, "connect", clock)
        engine.dispose()


@pytest.mark.parametrize("undo", [False, True])
def test_long_selection_renews_at_each_result(tmp_path: Path, monkeypatch, undo: bool) -> None:
    from beatneat.db import album_cover_groups as groups
    from beatneat.db import plex_nfo_repository as sidecars

    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track, 29)
        preview = _preview(service, device, tracks)
        if undo:
            preview = _review(service, _run(service, preview)["group_id"])
        now = int(groups.time())
        monkeypatch.setattr(groups, "time", lambda: now)
        monkeypatch.setattr(sidecars, "time", lambda: now)

        def advance(done, *_args):
            nonlocal now
            if done:
                now += 50

        with _sqlite_clock(service, lambda: now):
            result = _run(
                service,
                preview,
                undo=undo,
                controls=SimpleNamespace(hooks=lambda _: dict(progress=advance)),
            )
            assert result["done_count"] == 30, result["problems"]
            assert all(t.with_name("folder.jpg").exists() != undo for t in tracks)


def test_claim_time_allows_a_late_first_intent_but_not_a_stale_one(
    tmp_path: Path, monkeypatch
) -> None:
    from beatneat.db import album_cover_groups as groups

    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        preview = _preview(service, device, [track])
        now = int(groups.time()) + 1100
        monkeypatch.setattr(groups, "time", lambda: now)
        with _sqlite_clock(service, lambda: now):
            with service.session_factory() as session:
                stamp, preview_time = session.execute(
                    text(
                        "SELECT CAST(strftime('%s','now') AS INTEGER),occurred_at "
                        "FROM album_cover_group_events"
                    )
                ).one()
                assert stamp == now and 1100 <= stamp - preview_time < 1200
            selection = groups.AlbumCoverGroups(service.session_factory).claim(
                preview["confirmation_id"], undo=False
            )
            now += 200
            statement = text(
                "INSERT INTO album_cover_file_events(operation_id,target_key,event_index,phase,"
                "plan_document,details_document,occurred_at) SELECT operation_id,target_key,2,"
                "'INTENT_RECORDED',plan_document,json_object('confirmation_id',:id),:now "
                "FROM album_cover_file_events WHERE sequence=:seq"
            )
            with service.session_factory.begin() as session:

                def attempt():
                    session.execute(
                        statement,
                        dict(
                            id=selection.confirmation_id, seq=selection.files[0].sequence, now=now
                        ),
                    )

                savepoint = session.begin_nested()
                attempt()
                savepoint.rollback()
                now += 1300
                with pytest.raises(IntegrityError, match="confirmed album cover group"):
                    attempt()


def test_confirmation_expires_between_members_and_an_older_undo_is_superseded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db import album_cover_groups as groups

    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track)
        preview = _preview(service, device, tracks)
        current = groups.time()

        def advance(done, total, label):
            if done == 1:
                monkeypatch.setattr(groups, "time", lambda: current + 1500)

        saved = _run(
            service, preview, controls=SimpleNamespace(hooks=lambda _: dict(progress=advance))
        )
        assert saved["problems"] and saved["done_count"] == 1
        assert not tracks[1].with_name("folder.jpg").exists()
        monkeypatch.undo()
        remaining = _preview(service, device, tracks[1:])
        assert _run(service, remaining)["done_count"] == 1
        first = _review(service, saved["group_id"])
        second = _review(service, saved["group_id"])
        with pytest.raises(ValueError):
            _run(service, first, undo=True)
        assert _run(service, second, undo=True)["done_count"] == 1


def test_partial_undo_stops_before_the_next_picture_and_reviews_the_remainder(
    tmp_path: Path,
) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        tracks = _more(service, track)
        result = _run(service, _preview(service, device, tracks))
        review = _review(service, result["group_id"])
        progress = []
        hooks = dict(progress=lambda n, *_: progress.append(n), is_cancelled=lambda: 1 in progress)
        done = _run(service, review, undo=True, controls=SimpleNamespace(hooks=lambda _: hooks))
        assert done["done_count"] == 1 and done["cancelled"]
        assert not tracks[1].with_name("folder.jpg").exists()
        assert tracks[0].with_name("folder.jpg").exists()
        with pytest.raises(ValueError):
            _run(service, review, undo=True)
        again = _review(service, result["group_id"])
        assert again["count"] == 1
        assert _run(service, again, undo=True)["done_count"] == 1


def test_300_members_are_not_limited_by_the_recent_receipt_page(tmp_path: Path) -> None:
    from dataclasses import replace

    from beatneat.application.album_cover_plan import plan_album_cover
    from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
    from beatneat.db.album_cover_groups import AlbumCoverGroups

    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        factory = service.session_factory
        plan, _ = plan_album_cover(
            factory,
            service._settings(),
            reviewed_cover_store_for(service.paths.data_dir),
            device,
            track,
        )
        # Simulate a lost reply after the group claim and before the first intent.
        plans = []
        for i in range(300):
            folder = track.parent / str(i)
            member = replace(
                plan,
                owner=replace(plan.owner, path=folder / track.name),
                target=folder / "folder.jpg",
            )
            plans.append((member.target_key, member.serialize()))
        groups = AlbumCoverGroups(factory)
        choice = groups.preview(plans)
        groups.claim(choice.group_id, undo=False)
        assert [f.operation_id for f in groups.heads(choice.group_id)] == [
            f.operation_id for f in choice.files
        ]
        assert len(groups.recent(1)[choice.group_id]) == 300
        review = _review(service, choice.group_id)
        assert review["count"] == 0 and len(review["skipped"]) == 300
        assert not review["confirmation_id"]

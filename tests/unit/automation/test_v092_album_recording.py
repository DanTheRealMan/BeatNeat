"""An outside save before preview must not stale that very album confirmation.

A save that changes a value under Now ends the approval since 0.9.10. A picture changes none.
"""

from __future__ import annotations

import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_review_album_mode import album as album
from tests.unit.automation.test_v0864_preview_reservations import _counted, _reserved
from tests.unit.automation.test_v092_reader_previews import Album, _prepare
from tests.unit.automation.test_v092_review_recording import _PRINT, _row, _sound, _touch, _writing
from tests.unit.automation.test_v092_writer_recording import _outside_edit, _outside_picture

from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation.album_review_operations import AlbumReviewAuthority
from beatneat.db.models import InventoryRecordModel
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.pipeline import FingerprintState

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]

_ALBUM = "review.album.apply.preview"
_BULK = "review.apply.bulk_preview"


@pytest.mark.parametrize("operation", ["review.apply.preview", _BULK, _ALBUM])
def test_the_writer_releases_room_for_a_refusal_before_intent(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    service, tracks, _other = album
    args = _prepare(album, tmp_path)[operation]
    original = {path: path.read_bytes() for path in tracks}
    _counted(service)
    observed = []

    def lost_role(*_args: object, **_kwargs: object) -> None:
        observed.append(sum(files for _, files, _ in _reserved(service)))
        raise WriterLeaseUnavailableError("The writer changed during the final check.")

    with _writing(service):
        preview = service.invoke(operation, args)
        assert not _reserved(service)
        execute = operation.replace("preview", "execute")
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(execute, {**args, "confirmation_id": "0" * 64})
        assert not _reserved(service)
        monkeypatch.setattr(service, "require_moves_read_by_navidrome", lost_role)
        with pytest.raises(WriterLeaseUnavailableError):
            service.invoke(execute, {**args, "confirmation_id": preview["confirmation_id"]})
    assert observed == [1 if operation == "review.apply.preview" else 2]
    assert not _reserved(service)
    assert {path: path.read_bytes() for path in tracks} == original


def _changed(
    album: Album, tmp_path: Path, *, both: bool, title: bool = False, picture: bool = False
) -> dict[str, Any]:
    service, (one, two, _), _other = album
    args = _prepare(album, tmp_path)
    for song in [one, two] if both else [one]:
        with service.session_factory.begin() as session:
            row = session.get(InventoryRecordModel, _row(service, song).id)
            assert row is not None
            row.fingerprint_state = FingerprintState.READY.value
            row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
        if title:
            _outside_edit(song)
        elif picture:
            _outside_picture(song)
        else:
            _touch(song)
    args[_ALBUM]["review_id"] = service.invoke("review.album.inspect", {"path": str(one)})[
        "review_id"
    ]
    return args


@pytest.mark.parametrize("operation", [_ALBUM, _BULK])
def test_all_recordings_refused_names_the_first_and_counts_the_rest(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    service, (first, second, _), _other = album
    args = _changed(album, tmp_path, both=True)[operation]
    _sound(monkeypatch, None)
    with pytest.raises(ValueError) as refusal:
        service.invoke(operation, args)
    detail = str(refusal.value)
    assert first.name in detail and "1 more" in detail
    assert second.name not in detail and str(first.parent) not in detail


@pytest.mark.parametrize(
    ("operation", "writer", "both", "picture"),
    [
        (_ALBUM, True, False, False),
        (_ALBUM, True, True, False),
        (_ALBUM, True, True, True),
        (_ALBUM, False, False, False),
        (_ALBUM, False, True, True),
        (_BULK, True, True, True),
        (_BULK, False, False, False),
    ],
)
def test_apply_accepts_its_first_exact_plan_after_an_outside_edit(
    album: Album,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    writer: bool,
    both: bool,
    picture: bool,
) -> None:
    service, (first, second, outlier), other = album
    args = _changed(album, tmp_path, both=both, picture=picture)[operation]
    originals = {p: p.read_bytes() for p in (first, second, outlier, other)}
    reads = _sound(monkeypatch, _PRINT)
    with _writing(service) if writer else nullcontext():
        preview = service.invoke(operation, args)
    checked = [first, second] if both else [first]
    assert reads == checked
    if operation == _ALBUM:
        with _writing(service) if writer else nullcontext():
            view = service.invoke("review.album.inspect", {"path": str(first)})
            assert view["review_id"] == args["review_id"]
            second_preview = service.invoke(operation, args)
            assert second_preview["confirmation_id"] == preview["confirmation_id"]
            assert (
                service.invoke("review.album.inspect", {"path": str(first)})["review_id"]
                == args["review_id"]
            )
        if picture:
            assert _row(service, first).artwork_count == 1  # a preview saves nothing
        assert reads == checked * 2
    with _writing(service):
        result = service.invoke(
            operation.replace("preview", "execute"),
            {**args, "confirmation_id": preview["confirmation_id"]},
        )
        if operation == _ALBUM:
            assert reads == checked * 3
        assert len(result["member_receipts"]) == 2
        assert all(path.read_bytes() != originals[path] for path in (first, second))
        assert all(path.read_bytes() == originals[path] for path in (outlier, other))
        service.undo_bulk_review_apply(result["operation_id"])
    assert all(path.read_bytes() == data for path, data in originals.items())


@pytest.mark.parametrize("operation", [_ALBUM, _BULK])
def test_a_title_changed_outside_needs_a_new_approval(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    service, (first, second, outlier), other = album
    args = _changed(album, tmp_path, both=False, title=True)[operation]
    originals = {p: p.read_bytes() for p in (first, second, outlier, other)}
    _sound(monkeypatch, _PRINT)
    with _writing(service), pytest.raises(ValueError, match="values under Now changed") as left:
        service.invoke(operation, args)
    assert first.name in str(left.value) and second.name not in str(left.value)
    assert all(path.read_bytes() == data for path, data in originals.items())


@pytest.mark.parametrize("changed", ["file", "row", "proposal", "digest", "another_refresh"])
def test_album_does_not_accept_unrelated_changes(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    service, (first, second, outlier), other = album
    operations = _changed(album, tmp_path, both=False, picture=True)
    args = operations[_ALBUM]
    _sound(monkeypatch, _PRINT)
    with _writing(service):
        preview = service.invoke(_ALBUM, args)
        if changed == "file":
            _touch(first)
        elif changed == "row":
            with service.session_factory.begin() as session:
                row = session.get(InventoryRecordModel, _row(service, first).id)
                assert row is not None
                row.modified_time_ns += 1
        elif changed == "digest":
            info = first.stat()
            content = first.read_bytes()
            first.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
            os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
        elif changed == "another_refresh":
            service.invoke("review.apply.preview", operations["review.apply.preview"])
        else:
            service.record_reviewer_decision(first, kind="hold", note="Recheck the title")
        originals = {p: p.read_bytes() for p in (first, second, outlier, other)}
        before = _row(service, first)
        with pytest.raises(ValueError):
            service.invoke(
                "review.album.apply.execute",
                {**args, "confirmation_id": preview["confirmation_id"]},
            )
        assert _row(service, first) == before
        assert all(path.read_bytes() == data for path, data in originals.items())


@pytest.mark.parametrize("race", ["album", "same_stamp", "hold", "after_refresh", "rollback"])
def test_only_the_confirmed_matches_can_change_the_album_view(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, race: str
) -> None:
    service, (first, second, outlier), other = album
    args = _changed(album, tmp_path, both=True, picture=True)[_ALBUM]
    _sound(monkeypatch, _PRINT)
    with _writing(service):
        preview = service.invoke(_ALBUM, args)
        originals = {p: p.read_bytes() for p in (first, second, outlier, other)}
        original_first = _row(service, first)
        save = AlbumReviewAuthority.save_matches
        called = []

        def competing_change(authority, sessions, matches, selections):
            called.append(True)
            assert len(matches) == 2
            if race == "same_stamp":
                info = second.stat()
                data = originals[second]
                originals[second] = data[:-1] + bytes([data[-1] ^ 1])
                second.write_bytes(originals[second])
                os.utime(second, ns=(info.st_atime_ns, info.st_mtime_ns))
            if race == "hold":
                service.record_reviewer_decision(first, kind="hold", note="New hold")
            if race in {"album", "rollback"}:
                with sessions.begin() as session:
                    row = session.get(
                        InventoryRecordModel,
                        _row(service, outlier if race == "album" else second).id,
                    )
                    assert row is not None
                    if race == "album":
                        row.modified_time_ns += 1
                    else:
                        # The print isn't in review_id. The conditional refresh must
                        # still refuse this row and roll back the first update.
                        row.fingerprint_duration_seconds = 18.0
            refreshed = save(authority, sessions, matches, selections)
            if race == "after_refresh":
                assert _row(service, first).artwork_count == 2
                with sessions.begin() as session:
                    row = session.get(InventoryRecordModel, original_first.id)
                    assert row is not None
                    row.modified_time_ns += 1
            return refreshed

        monkeypatch.setattr(AlbumReviewAuthority, "save_matches", competing_change)
        with pytest.raises(WriteRefusedError if race == "rollback" else ValueError):
            service.invoke(
                "review.album.apply.execute",
                {**args, "confirmation_id": preview["confirmation_id"]},
            )
        assert called == [True]
        assert all(path.read_bytes() == data for path, data in originals.items())
        if race not in {"after_refresh", "hold"}:
            assert _row(service, first) == original_first


def test_full_auto_checks_two_members_without_reusing_album_review_authority(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, (first, second, _), _other = album
    _changed(album, tmp_path, both=True, title=True)

    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )
    # The selected fixture has no online research. Stop at fresh proposal selection.
    monkeypatch.setattr(service, "_full_auto_review_selection", lambda _source: (None, False))

    def unexpected(*_args, **_kwargs):
        pytest.fail("Full Auto must not reuse a Review album ID")

    monkeypatch.setattr(AlbumReviewAuthority, "read", unexpected)
    monkeypatch.setattr(service, "process_library", lambda *_args, **_kwargs: {"requested": 2})
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_args, **_kwargs: None)
    paths = [first, second]
    old = {path: path.read_bytes() for path in paths}
    events = []
    plan = service.preview_full_auto(paths)
    result = service.execute_full_auto(
        paths, confirmation_id=plan["confirmation_id"], event_callback=events.append
    )
    assert result["processed_count"] == 2
    assert any(event.get("rescanned_count") == 2 for event in events)
    assert all(path.read_bytes() == data for path, data in old.items())

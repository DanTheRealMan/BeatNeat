"""A queued server Apply can recheck the plan without replacing its original confirmation."""

from __future__ import annotations

from pathlib import Path
from typing import cast
from unittest.mock import Mock

import pytest

from beatneat.application.backup_policy import backup_confirmation
from beatneat.ui.server_review_apply import ServerApplyPreview, ServerReviewApply


@pytest.mark.parametrize("retained", [False, True])
@pytest.mark.parametrize("move", [False, True])
def test_queue_submits_only_the_confirmation_actually_shown(
    retained: bool, move: bool, tmp_path: Path
) -> None:
    path = tmp_path / "song.mp3"
    tracks = ((path, "candidate"),)
    server = Mock()
    server.busy.return_value = False
    progress = Mock()
    server._task.start.side_effect = lambda _phase, work: work(progress)
    writer = Mock()

    def preview(keep: bool) -> ServerApplyPreview:
        confirmation = backup_confirmation("a" * 64, keep)
        args: dict[str, object] = {
            "path": str(path),
            "candidate_id": "candidate",
            "confirmation_id": confirmation,
            "saved_cover_decisions": ["decision"],
        }
        if move:
            args["source_removal_confirmation_id"] = confirmation
        return ServerApplyPreview(writer, "review.apply.execute", args, Mock())

    original = preview(retained)
    fresh = preview(not retained)
    server._preview.return_value = fresh
    ServerReviewApply.start_confirmed(cast(ServerReviewApply, server), original, tracks, Mock())
    server._run_review.assert_called_once_with(
        writer, original.operation, original.arguments, progress
    )
    server._run_review.reset_mock()
    for change in (
        {"saved_cover_decisions": []},
        {"confirmation_id": "b" * 64},
        {"source_removal_confirmation_id": "c" * 64},
        {"path": str(tmp_path / "different.mp3")},
    ):
        server._preview.return_value = ServerApplyPreview(
            writer, fresh.operation, {**fresh.arguments, **change}, Mock()
        )
        with pytest.raises(ValueError, match="changed"):
            ServerReviewApply.start_confirmed(
                cast(ServerReviewApply, server), original, tracks, Mock()
            )
    server._run_review.assert_not_called()


@pytest.mark.parametrize("choice", ["cancel", "write", "exclude"])
def test_server_needs_a_fresh_review_when_moves_are_unread(
    choice: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import navidrome_tag_choice, server_review_apply

    first, second = tmp_path / "a.mp3", tmp_path / "b.mp3"
    scope = ((first, "one"), (second, "two"))
    writer = Mock()
    server = Mock()
    server._queue_preview = None
    server._still_selected.return_value = True
    server._task.start.side_effect = lambda _phase, work: work(Mock())
    monkeypatch.setattr(navidrome_tag_choice, "ask_unread_moves", lambda *_a, **_kw: choice)
    confirm = Mock(return_value=True)
    monkeypatch.setattr(server_review_apply, "confirm_write", confirm)
    preview = ServerApplyPreview(
        writer, "review.apply.bulk_execute", {}, Mock(), unread_moves=(str(first),), scope=scope
    )
    ServerReviewApply._finished(cast(ServerReviewApply, server), "preview", preview)
    confirm.assert_not_called()
    server._run_review.assert_not_called()
    if choice == "cancel":
        server._preview.assert_not_called()
        server._settled.assert_called_once()
        return
    server._preview.assert_called_once()
    assert server._preview.call_args.args == (writer, scope if choice == "write" else scope[1:])
    assert server._preview.call_args.kwargs["write_now"] is (choice == "write")


@pytest.mark.parametrize("unsafe", ["wrong_path", "missing_note", "unsolicited", "missing_choice"])
def test_server_declines_a_mismatched_loss_preview(
    unsafe: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import server_review_apply

    path = tmp_path / "a.mp3"
    writer = Mock()
    writer.call.return_value = {
        "confirmation_manifests": [{}],
        "confirmation_id": "exact",
        "navidrome_unread_moves": [str(tmp_path / "b.mp3" if unsafe == "wrong_path" else path)],
        "navidrome_wait_note": ""
        if unsafe == "missing_note"
        else "Navidrome loses the plays of these songs.",
        "navidrome_write_now": unsafe == "unsolicited",
    }
    manifest = Mock(requires_source_removal=False)
    manifest.source.path = path
    monkeypatch.setattr(
        server_review_apply, "deserialize_mutation_manifest", lambda _value: manifest
    )
    monkeypatch.setattr(server_review_apply, "_review_confirmation", Mock())
    with pytest.raises(ValueError, match="Navidrome"):
        ServerReviewApply._preview(
            cast(ServerReviewApply, Mock()),
            writer,
            ((path, "one"),),
            write_now=unsafe == "missing_choice",
        )

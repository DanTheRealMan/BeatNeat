"""A moved song keeps its identity until Navidrome proves it has read its new place."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_move_after_tags import library as library
from tests.unit.automation.test_v0861_repair_on_apply import _apply, _candidate

from beatneat.automation.move_after_tags import moves_note
from beatneat.automation.service import AutomationService


def moved(setup: Any) -> tuple[AutomationService, Path, Any]:
    seeded, service, server = setup
    server.away = True
    _apply(service, seeded.source_path, seeded.candidate_id)
    server.away = False
    rename = service.preview_filename_rename([seeded.source_path])
    renamed = service.execute_filename_rename(
        [seeded.source_path], confirmation_id=rename["confirmation_id"]
    )
    place = Path(renamed["changes"][0]["target"])
    assert server.scans == 1
    server.away = True
    return service, place, server


def test_offline_apply_keeps_the_approval_and_retry_preserves_plays(library: Any) -> None:
    service, path, server = moved(library)
    candidate = _candidate(service, path, "Another Title")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Navidrome hasn't read the move yet"):
        _apply(service, path, candidate)
    assert path.read_bytes() == before
    assert server.scans == 1
    server.away = False
    applied = _apply(service, path, candidate)
    server.request_scan()
    assert server.plays(applied.get("current_path") or path) == 5


def test_unread_move_blocks_bulk_before_the_write_begins(library: Any) -> None:
    service, path, server = moved(library)
    from shutil import copyfile

    other = path.with_name("Another song.mp3")
    copyfile(path, other)
    service.scan(selected_files=[other])
    selection = [
        {"path": str(path), "candidate_id": _candidate(service, path, "Different Title")},
        {"path": str(other), "candidate_id": _candidate(service, other, "Second title")},
    ]
    second_before = other.read_bytes()
    preview = service.preview_bulk_review_apply(selection)
    before = path.read_bytes()
    entered: list[bool] = []
    with pytest.raises(ValueError, match="Navidrome hasn't read the move yet"):
        service.execute_bulk_review_apply(
            selection,
            confirmation_id=preview["confirmation_id"],
            before_write=lambda: entered.append(True),
        )
    assert not entered and path.read_bytes() == before and other.read_bytes() == second_before
    assert server.scans == 1


def test_editor_leaves_the_exact_file_and_its_confirmation_when_offline(library: Any) -> None:
    service, path, server = moved(library)
    service.update_settings({"tag_editor_enabled": True})
    request = {
        "tracks": [
            {
                "inventory_id": service.get_inventory(path)["id"],
                "path": str(path),
                "actions": [{"action": "set", "field": "title", "value": "A new title"}],
            }
        ]
    }
    preview = service.invoke("library.tags.preview", request)
    confirmation = {"confirmation_id": preview["confirmation_id"]}
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Navidrome hasn't read the move yet"):
        service.invoke("library.tags.apply", confirmation)
    assert path.read_bytes() == before
    server.away = False
    service.invoke("library.tags.apply", confirmation)
    server.request_scan()
    assert server.plays(path) == 5


def test_a_move_note_never_promises_a_play_count_before_a_scan() -> None:
    for count in (1, 2):
        note = moves_note({Path(str(i)): Path("later") / str(i) for i in range(count)})
        assert note and "plays stay" not in note


def test_tag_protection_is_separate_from_allowing_a_later_move(library: Any) -> None:
    service, path, _server = moved(library)
    candidate = _candidate(service, path, "Yet Another Title")
    preview = service.preview_review_apply(path, candidate)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Navidrome hasn't read the move yet"):
        service.execute_review_apply(
            path, candidate, confirmation_id=preview["confirmation_id"], navidrome_unread="move"
        )
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        service.execute_review_apply(
            path, candidate, confirmation_id=preview["confirmation_id"], navidrome_write_now=True
        )
    preview = service.preview_review_apply(path, candidate, navidrome_write_now=True)
    service.execute_review_apply(
        path, candidate, confirmation_id=preview["confirmation_id"], navidrome_write_now=True
    )
    assert path.read_bytes() != before


def test_one_lookup_of_move_evidence_for_the_whole_selection(library: Any) -> None:
    from sqlalchemy import event

    service, path, _server = moved(library)
    engine = service.session_factory.kw["bind"]
    queries: list[str] = []

    def record(*args: Any) -> None:
        queries.append(args[2])

    event.listen(engine, "before_cursor_execute", record)
    try:
        nav = service.media_server_operations.navidrome
        assert nav is not None
        assert nav.unread_moves([path]) == frozenset([path])
        single = len(queries)
        queries.clear()
        assert nav.unread_moves(
            [path, *[path.with_name(f"Other{i}.mp3") for i in range(250)]]
        ) == frozenset([path])
        assert len(queries) == single
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_a_slow_scan_has_time_to_prove_the_move_and_stop_prevents_the_write(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import navidrome_operations
    from beatneat.providers.media_server_navidrome import NavidromeScanResult

    service, path, server = moved(library)
    server.away = False
    candidate = _candidate(service, path, "Now slow")
    preview = service.preview_review_apply(path, candidate)
    before = path.read_bytes()
    started = server.now
    first = server.read_status

    def slow(**kwargs: Any) -> NavidromeScanResult:
        if server.now < started + 36:
            return NavidromeScanResult("running", True, "quick", None)
        return first(**kwargs)

    monkeypatch.setattr(server, "read_status", slow)
    monkeypatch.setattr(
        navidrome_operations,
        "time",
        type("Clock", (), {"monotonic": staticmethod(lambda: server.now)}),
    )
    messages: list[str] = []
    with pytest.raises(ValueError, match="Stopped"):
        service.execute_review_apply(
            path,
            candidate,
            confirmation_id=preview["confirmation_id"],
            is_cancelled=lambda: server.now > started + 5,
            progress=messages.append,
        )
    assert path.read_bytes() == before and any("Navidrome" in m for m in messages)
    _apply(service, path, candidate)
    assert server.now >= started + 36


def test_large_edit_checks_every_chunk_before_writing_the_first(library: Any) -> None:
    service, path, server = moved(library)
    service.update_settings({"tag_editor_enabled": True, "tag_editor_batch_size": None})
    request = {
        "tracks": [{"inventory_id": service.get_inventory(path)["id"], "path": str(path)}],
        "actions": [{"action": "set", "field": "title", "value": "Another title"}],
    }
    before = path.read_bytes()
    preview = service.invoke("library.tags.batch.preview", request)["result"]
    assert preview["navidrome_unread_moves"] == [str(path)]
    assert "1 of 1 song" in preview["navidrome_wait_note"]
    result = service.invoke(
        "library.tags.batch.apply", {"confirmation_id": preview["confirmation_id"]}
    )
    assert "Navidrome hasn't read the move yet" in str(result)
    assert path.read_bytes() == before and server.scans == 1
    accepted = service.invoke(
        "library.tags.batch.preview", {**request, "navidrome_write_now": True}
    )["result"]
    with pytest.raises(ValueError):
        service.invoke("library.tags.batch.apply", {"confirmation_id": accepted["confirmation_id"]})
    done = service.invoke(
        "library.tags.batch.apply",
        {"confirmation_id": accepted["confirmation_id"], "navidrome_write_now": True},
    )
    assert done["status"] == "completed" and path.read_bytes() != before


def test_generic_commands_require_a_fresh_loss_choice_and_an_actual_boolean(library: Any) -> None:
    service, path, _server = moved(library)
    service.update_settings({"tag_editor_enabled": True})
    request = {
        "tracks": [
            {
                "inventory_id": service.get_inventory(path)["id"],
                "path": str(path),
                "actions": [{"action": "set", "field": "title", "value": "Corrected title"}],
            }
        ]
    }
    before = path.read_bytes()
    preview = service.invoke("library.tags.preview", request)
    for bad in ("true", 1, None, True):
        with pytest.raises(ValueError):
            service.invoke(
                "library.tags.apply",
                {"confirmation_id": preview["confirmation_id"], "navidrome_write_now": bad},
            )
    assert path.read_bytes() == before
    opted = service.invoke("library.tags.preview", {**request, "navidrome_write_now": True})
    assert "loses" in opted["navidrome_wait_note"]
    with pytest.raises(ValueError):
        service.invoke("library.tags.apply", {"confirmation_id": opted["confirmation_id"]})
    service.invoke(
        "library.tags.apply",
        {"confirmation_id": opted["confirmation_id"], "navidrome_write_now": True},
    )
    assert path.read_bytes() != before


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("forbidden", "The player key must belong to a Navidrome administrator to scan folders."),
        ("rejected", "Navidrome rejected the player key. Check whether it was revoked."),
        (
            "password_rejected",
            "Navidrome rejected the stored password. Store a player key instead.",
        ),
        (
            "wrong_user",
            "The player key belongs to a different account. Check the saved username and key.",
        ),
    ],
)
def test_scan_and_apply_share_check_connections_safe_explanation(
    library: Any, monkeypatch: pytest.MonkeyPatch, reason: str, expected: str
) -> None:
    from beatneat.providers.media_server_http import MediaServerRequestError

    service, path, server = moved(library)

    def refused(**kwargs: Any) -> None:
        raise MediaServerRequestError("private provider reply", reason=reason)

    monkeypatch.setattr(server, "read_status", refused)
    nav = service.media_server_operations.navidrome
    assert nav is not None
    result = nav.scan_now()
    assert result["message"] == expected
    with pytest.raises(ValueError) as blocked:
        _apply(service, path, _candidate(service, path, "New tags"))
    assert expected in str(blocked.value)
    assert "private provider reply" not in str(blocked.value)


def test_a_scan_error_names_the_move_choice(library: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.application.navidrome_scans import NavidromeScanWorker

    seeded, service, _server = library
    problem = NavidromeScanWorker.problem("scan_error")
    nav = service.media_server_operations.navidrome
    assert nav is not None
    monkeypatch.setattr(nav, "read_before_moving", lambda **_kwargs: problem["message"])
    result = _apply(service, seeded.source_path, seeded.candidate_id)
    assert "Move the files even if Navidrome" in result["navidrome_moves"]["message"]


@pytest.mark.parametrize("large", [False, True])
def test_genre_alone_does_not_wait_for_a_move(library: Any, large: bool) -> None:
    service, path, server = moved(library)
    service.update_settings({"tag_editor_enabled": True, "tag_editor_batch_size": None})
    track = {"inventory_id": service.get_inventory(path)["id"], "path": str(path)}
    actions = [{"action": "set", "field": "genre", "value": "Blues"}]
    request = (
        {"tracks": [track], "actions": actions}
        if large
        else {"tracks": [{**track, "actions": actions}]}
    )
    prefix = "library.tags.batch" if large else "library.tags"
    result = service.invoke(prefix + ".preview", request)
    preview = result["result"] if large else result
    assert not preview.get("navidrome_unread_moves")
    done = service.invoke(prefix + ".apply", {"confirmation_id": preview["confirmation_id"]})
    assert done["status"] in {"written", "completed", "ok"}
    from beatneat.audio.media import inspect_media

    assert inspect_media(path).metadata.genre == "Blues"
    assert server.scans == 1


@pytest.mark.parametrize("operation", ["picture", "conversion"])
def test_pictures_and_conversions_preserving_the_song_do_not_wait(
    operation: str, library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.lossless_conversion_support import write_wav
    from tests.unit.automation.test_v0752_reviewer_artwork import _image

    from beatneat.audio.lossless_codec import FfmpegCodec

    seeded, service, server = library
    server.away = True
    nav = service.media_server_operations.navidrome
    assert nav is not None
    monkeypatch.setattr(nav, "unread_moves", lambda paths: frozenset(paths))

    def unexpected(*_a: Any, **_kw: Any) -> None:
        pytest.fail("An edit preserving identity tried to wait for a move.")

    monkeypatch.setattr(nav, "read_moves_first", unexpected)
    if operation == "picture":
        source = seeded.source_path
        photo = seeded.media_directory / "Picture.jpeg"
        photo.write_bytes(_image("JPEG"))
        original = source.read_bytes()
        preview = service.preview_artwork_embed(
            source, seeded.candidate_id, image_path=str(photo), scope="exact"
        )
        receipt = service.execute_artwork_embed(
            source,
            seeded.candidate_id,
            image_path=str(photo),
            confirmation_id=preview["confirmation_id"],
            scope="exact",
        )
        assert source.read_bytes() != original
        service.undo_artwork(receipt["operation_id"])
        assert source.read_bytes() == original
    else:
        if not FfmpegCodec().availability().available:
            pytest.skip("Synthetic conversion requires FFmpeg.")
        source = seeded.media_directory / "Choice.wav"
        write_wav(source, info={"INAM": "Synthetic title"})
        preview = service.invoke(
            "library.convert_formats.preview",
            {"request": {"scope": {"paths": [str(source)]}, "target": "flac"}},
        )
        run = service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        done = service.get_operation_run(run["run_id"], wait_seconds=30)
        assert done["status"] == "completed"
        assert done["result"]["items"][0]["state"] == "COMMITTED"
        assert source.with_suffix(".flac").is_file()


@pytest.mark.parametrize("enabled", [True, False])
def test_move_check_does_not_scale_with_a_clean_selection(library: Any, enabled: bool) -> None:
    from sqlalchemy import event

    seeded, service, server = library
    if not enabled:
        service.update_settings({"media_server_navidrome": {"enabled": False}})
    engine = service.session_factory.kw["bind"]
    counts = []
    statements = 0

    def count(*_args: Any) -> None:
        nonlocal statements
        statements += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        for size in (1, 251):
            statements = 0
            paths = [seeded.source_path.with_name(f"Other{i}.mp3") for i in range(size)]
            assert not service.unread_navidrome_moves(paths)
            counts.append(statements)
        assert counts[0] == counts[1]
        assert server.scans == 0
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_a_changed_second_chunk_read_cannot_silently_skip_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale second read that omits a waiting file cannot authorize the original chunk."""
    from unittest.mock import Mock

    from beatneat.automation.tag_editor_batches import TagEditorBatches, _digest

    path = tmp_path / "song.mp3"
    service = Mock()
    service.unread_navidrome_moves.return_value = frozenset((path,))
    batches = TagEditorBatches(service)
    chunk = {"writes": [{"path": str(path)}]}
    header = {"plan": "selection", "chunks": [{"digest": _digest(chunk)}]}
    controls = Mock(arguments={})
    controls.should_stop.return_value = False
    monkeypatch.setattr(batches, "_read", Mock(side_effect=[chunk, {"writes": []}]))
    with pytest.raises(ValueError):
        batches._check_moves(header, controls)
    service.require_moves_read_by_navidrome.assert_not_called()

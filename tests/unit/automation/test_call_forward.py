"""A terminal process and an independently listening API writer on synthetic libraries."""

from __future__ import annotations

import json
import multiprocessing
import socket
import threading
import time
from base64 import b64decode
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import get_args

import pytest
import uvicorn
from mutagen.id3 import ID3
from pydantic import BaseModel
from tests.unit.automation.test_tag_import import _request
from tests.unit.automation.test_tag_import import library as library
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _REVIEWED

from beatneat import __version__
from beatneat.automation import api, call_client, desktop_server
from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    writer_binding,
)
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_import import TAG_IMPORT_PREVIEW
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.writer_lease import PROGRAM_NAMES, WriterLease

# What a person reads for the kind that the lease stores.
SERVER_NAME = PROGRAM_NAMES[API_SERVER_KIND]


def _terminal(pipe, directory):
    """Each command opens and closes its own service, as the installed CLI does."""
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(directory)
        patch.delenv("BEATNEAT_API_TOKEN", raising=False)
        patch.delenv("MP3_CLEANER_API_TOKEN", raising=False)
        patch.setattr("beatneat.automation.access.default_token_directory", lambda: directory)
        patch.setattr("beatneat.automation.access.token_store_factory", lambda: None)
        while (command := pipe.recv()) is not None:
            paths, args = command
            patch.setattr(AppPaths, "from_platform", classmethod(lambda cls, p=paths: p))
            stdout, stderr = StringIO(), StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["automation", "call", *args])
            pipe.send((status, stdout.getvalue(), stderr.getvalue()))


@contextmanager
def _commands(tmp_path, paths):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    terminal = context.Process(target=_terminal, args=(child, tmp_path))
    terminal.start()
    child.close()

    def call(operation, arguments=None, *flags, database=paths, expected=0):
        args = [operation, *flags]
        if arguments is not None:
            args.extend(["--input", json.dumps(arguments)])
        parent.send((database, args))
        assert parent.poll(120)
        status, out, err = parent.recv()
        assert status == expected, err
        if expected:
            assert out == ""
            return err
        return json.loads(out), err

    try:
        yield call
    finally:
        if terminal.is_alive():
            parent.send(None)
        parent.close()
        terminal.join(30)
        if terminal.is_alive():
            terminal.terminate()
            terminal.join(10)
        assert terminal.exitcode == 0


@contextmanager
def _writer(service):
    lease = WriterLease(service.engine, kind=API_SERVER_KIND)
    ready = WriterReadiness(recover=lambda: {}, writes_in_flight=service.activity.writes_in_flight)
    ready.attach(lease)
    service.writer_lease = lease
    service.writer_readiness = ready
    service.activity.write_gate = ready.admit_operation
    try:
        assert lease.start() and ready.writes_accepted
        yield
    finally:
        lease.stop()


@contextmanager
def _listening(service):
    access = ApiTokens("synthetic-local-access", "argument")
    app = create_api_app(service, api_token=access.full)
    posted = []

    async def observe(scope, receive, send):
        if scope["method"] == "POST":
            posted.append(scope["path"].rsplit("/", 1)[-1])

        async def deliver(message):
            # Cut the reply after the real change committed and headers went out.
            if (
                scope["path"].endswith("/library.roots.remove")
                and message["type"] == "http.response.body"
            ):
                await send({**message, "body": b"", "more_body": True})
                return
            await send(message)

        await app(scope, receive, deliver)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert port != 8765
        published = publish_api_access(service._settings(), access, host="127.0.0.1", port=port)
        assert published.connection_file is not None and published.token_file is not None
        server = uvicorn.Server(
            uvicorn.Config(observe, lifespan="off", ws="none", log_level="critical")
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.02)
            yield posted
        finally:
            server.should_exit = True
            thread.join(30)
            assert not thread.is_alive()


@pytest.mark.allow_loopback
def test_terminal_uses_only_the_matching_writer_and_never_repeats_a_change(tmp_path, library):
    service, _ = library
    other = AutomationService.open(AppPaths.from_base(tmp_path / "other"))
    settings = {
        "automation_token_file": str(tmp_path / "local.txt"),
        "automation_playback_token_enabled": False,
    }
    service.update_settings(settings)
    other.update_settings(settings)
    added = tmp_path / "extra"
    added.mkdir()
    args = {"path": str(added)}
    try:
        with (
            _commands(tmp_path, service.paths) as call,
            _writer(service),
            _writer(other),
            _listening(service) as posted,
        ):
            # Same computer, PID and publication. Only the writer binding differs.
            error = call("library.roots.add", args, database=other.paths, expected=2)
            assert SERVER_NAME in error and "No change started" in error
            assert not posted and not other.list_roots()["count"]
            result, err = call("library.roots.add", args)
            assert result["path"] == str(added)
            assert len([line for line in err.splitlines() if "server" in line]) == 1
            roots, err = call("library.roots.list")
            assert roots == service.list_roots() and "server" not in err
            assert posted == ["library.roots.add"]
            error = call("library.roots.add", {"path": "extra"}, expected=2)
            assert "absolute path" in error and posted == ["library.roots.add"]
            error = call("library.roots.add", {"path": str(tmp_path / "absent")}, expected=2)
            assert "existing directory" in error
            error = call("library.roots.remove", args, expected=2)
            assert "may have run" in error and "Activity" in error
            assert posted == ["library.roots.add", "library.roots.add", "library.roots.remove"]
            assert service.list_roots()["count"] == 1
    finally:
        other.close()


@pytest.mark.allow_loopback
def test_terminal_previews_and_executes_in_the_writer_and_undo_restores_exact_bytes(
    tmp_path, library
):
    service, (track, second) = library
    before = track.read_bytes()
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "local.txt"),
            "automation_playback_token_enabled": False,
        }
    )
    request = _request((str(track), "Edited title"))
    (tmp_path / "data.csv").write_bytes(b64decode(request.pop("csv_base64")))
    (tmp_path / "mapping.json").write_text(json.dumps(request), encoding="utf-8")
    with _commands(tmp_path, service.paths) as call:
        local, _ = call("review.approve_all.preview")
        durable, _ = call(TAG_IMPORT_PREVIEW, _request((str(second), "Saved before start")))
        original = second.read_bytes()
        with _writer(service), _listening(service) as posted:
            approval = "review.approve_all.confirmed"
            expired, message = call(approval, {"confirmation_id": local["confirmation_id"]})
            assert expired == {"status": "preview_expired"}
            assert "preview again" in message and "server" in message
            preview, err = call("review.approve_all.preview")
            assert "server" in err
            result, _ = call(approval, {"confirmation_id": preview["confirmation_id"]})
            assert result["status"] == "completed"
            preview, _ = call(
                TAG_IMPORT_PREVIEW, None, "--csv-file", "data.csv", "--input-file", "mapping.json"
            )
            assert preview["status"] == "ready" and track.read_bytes() == before
            apply = {"confirmation_id": preview["confirmation_id"]}
            result, _ = call("library.tags.apply", apply)
            assert result["written"] == 1 and ID3(track)["TIT2"].text == ["Edited title"]
            assert Path(result["backup_paths"][0]).read_bytes() == before
            call("library.tags.apply", apply, expected=2)
            call(result["undo_operation"], {"operation_id": result["operation_id"]})
            assert track.read_bytes() == before
            saved, _ = call("library.tags.apply", {"confirmation_id": durable["confirmation_id"]})
            assert ID3(second)["TIT2"].text == ["Saved before start"]
            call(saved["undo_operation"], {"operation_id": saved["operation_id"]})
            assert second.read_bytes() == original
            assert posted == [
                approval,
                "review.approve_all.preview",
                approval,
                TAG_IMPORT_PREVIEW,
                "library.tags.apply",
                "library.tags.apply",
                result["undo_operation"],
                "library.tags.apply",
                saved["undo_operation"],
            ]


@pytest.mark.allow_loopback
def test_cover_preview_must_be_held_by_the_writer_before_any_write(tmp_path, library):
    service, (track, _) = library
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "local.txt"),
            "automation_playback_token_enabled": False,
            "embed_artwork": True,
        }
    )
    cover = tmp_path / "front.png"
    cover.write_bytes(_REVIEWED)
    before = track.read_bytes()
    preview = "artwork.cover_only.preview"
    execute = "artwork.cover_only.execute"
    args = {"path": str(track), "image_path": str(cover), "scope": "exact"}
    change = {"path": str(track), "synchronize_plex": False}
    with _commands(tmp_path, service.paths) as call:
        local, _ = call(preview, args)
        with _writer(service), _listening(service) as posted:
            change["confirmation_id"] = local["confirmation_id"]
            error = call(execute, change, expected=2)
            assert "preview again" in error and "both steps" in error
            assert track.read_bytes() == before
            plan, _ = call(preview, args)
            change["confirmation_id"] = plan["confirmation_id"]
            written, _ = call(execute, change)
            assert track.read_bytes() != before
            call("artwork.undo", {"operation_id": written["undo"]["operation_ids"][0]})
            assert track.read_bytes() == before
            assert posted == [execute, preview, execute, "artwork.undo"]


@pytest.fixture
def verified_writer(tmp_path, monkeypatch):
    """Record the exact requests and timeouts without making a socket connection."""
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    service = AutomationService.open(paths)
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "local.txt"),
            "automation_playback_token_enabled": False,
        }
    )
    sent = []
    try:
        with _writer(service):
            access = ApiTokens("synthetic-local-access", "argument")
            publish_api_access(service._settings(), access, host="127.0.0.1", port=45891)

            def exchange(endpoint, credential, method, path, body, *, timeout, binding):
                assert endpoint == ("127.0.0.1", 45891)
                assert credential == access.full
                assert binding == writer_binding(service.writer_lease.holder)
                if method == "GET":
                    assert path == "/v1/status/busy"
                    return {
                        "process": {"pid": multiprocessing.current_process().pid},
                        "ready": {"writes": True},
                        "application_version": __version__,
                        "desktop_writer_binding": binding,
                    }
                sent.append((path, body, timeout))
                return {"csv": "title\nCafé\n"}

            monkeypatch.setattr("beatneat.automation.desktop_server._local_exchange", exchange)
            yield sent
    finally:
        service.close()


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("library.scan", {"selected_files": ["one.mp3"]}),
        ("library.tags.preview", {"tracks": [{"path": "one.mp3"}]}),
        ("library.leveling.measure", {"request": {"scope": {"folder": "."}}}),
        ("library.delete.execute", {"successor_paths": {"first.mp3": "second.mp3"}}),
        ("library.full_auto.execute", {"artwork_choices": {"one.mp3": {"keep_current": True}}}),
        ("artwork.cover_only.preview", {"image_path": "../cover.jpg"}),
        ("settings.update", {"changes": {"backup_directory": "backup"}}),
        ("settings.update", {"changes": {"ffmpeg_executable": "./tools/ffmpeg"}}),
        ("settings.profile.apply_import", {"source": "settings.json"}),
        ("library.duplicates.remove.execute", {"keep": {"group-id": "relative.mp3"}}),
        (
            "operations.runs.submit",
            {"operation": "library.saved_views.export", "arguments": {"target": "out.csv"}},
        ),
        ("operations.runs.submit", {"operation": "library.scan", "arguments": {"roots": [".."]}}),
    ],
)
def test_relative_paths_never_reach_another_working_directory(
    operation, arguments, verified_writer, capsys
):
    assert main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 2
    assert not verified_writer
    assert "absolute path" in capsys.readouterr().err


def test_calls_wait_for_the_work_and_write_the_terminals_csv_output(
    verified_writer, tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    song = str(tmp_path / "one.mp3")
    cover = {"path": song, "image_id": 1}
    action = {"action": "set", "field": "title", "value": "A/B"}
    tags = {"tracks": [{"inventory_id": 1, "path": song, "actions": [action]}]}
    for operation, args in (
        ("artwork.embed.preview", cover),
        ("artwork.cover_only.preview", cover),
        ("library.tags.preview", tags),
    ):
        assert main(["automation", "call", operation, "--input", json.dumps(args)]) == 0
        assert verified_writer.pop() == (
            f"/v1/operations/{operation}",
            {"arguments": args},
            call_client._ANSWER_TIMEOUT_SECONDS,
        )
    capsys.readouterr()
    assert main(["automation", "call", "library.scan", "--csv-output", "out.csv"]) == 0
    assert verified_writer == [
        ("/v1/operations/library.scan", {"arguments": {}}, call_client._ANSWER_TIMEOUT_SECONDS)
    ]
    assert json.loads(capsys.readouterr().out) == {"csv": "title\nCafé\n"}
    assert (tmp_path / "out.csv").read_bytes() == "title\nCafé\n".encode("utf-8-sig")


@pytest.mark.parametrize("kind", ["desktop app", "automation MCP server", API_SERVER_KIND])
def test_non_api_or_remote_writer_never_triggers_discovery(kind, tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    monkeypatch.setattr(
        desktop_server, "read_publication", lambda *a, **kw: pytest.fail("Unexpected discovery")
    )
    service = AutomationService.open(paths)
    lease = WriterLease(service.engine, kind=kind)
    if kind == API_SERVER_KIND:
        lease.holder = f"elsewhere-{lease.holder}"
    try:
        assert lease.start()
        assert main(["automation", "call", "library.scan"]) == 2
        message = capsys.readouterr().err
        assert PROGRAM_NAMES.get(kind, kind) in message
        assert "holds the database writer lease" in message
        assert "No change started" in message and "close" in message
        assert "automation runs submit" not in message
    finally:
        lease.stop()
        service.close()


@pytest.mark.parametrize("wrong", ["version", "binding", "pid", "recovering"])
def test_unverified_or_unready_writer_named_before_dispatch(
    verified_writer, monkeypatch, capsys, wrong
):
    exchange = desktop_server._local_exchange

    def probe(*args, **kwargs):
        reply = exchange(*args, **kwargs)
        if wrong == "version":
            reply.pop("application_version")
        elif wrong == "binding":
            reply["desktop_writer_binding"] = "another-library"
        elif wrong == "pid":
            reply["process"]["pid"] += 1
        else:
            reply["ready"]["writes"] = False
        return reply

    monkeypatch.setattr(desktop_server, "_local_exchange", probe)
    assert main(["automation", "call", "library.scan"]) == 2
    assert not verified_writer
    message = capsys.readouterr().err
    assert SERVER_NAME in message and "holds the database writer lease" in message
    assert "No change started" in message and "Sending this request" not in message
    if wrong == "version":
        assert "version" in message


def test_stopping_the_terminal_says_that_the_server_goes_on(verified_writer, monkeypatch, capsys):
    def stopped(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(desktop_server.DesktopServer, "call", stopped)
    assert main(["automation", "call", "library.scan"]) == 2
    message = capsys.readouterr().err
    assert "The server goes on with the change. Check Activity" in message


def _names_a_path(annotation):
    return annotation is Path or any(_names_a_path(part) for part in get_args(annotation))


def _models(base):
    for model in base.__subclasses__():
        yield model
        yield from _models(model)


def test_split_paths_are_bound_by_the_writer_only(tmp_path):
    from pydantic import ValidationError

    from beatneat.domain.split_album_requests import (
        SplitAlbumExecuteRequest,
        SplitAlbumPreviewRequest,
    )

    for extra in ({"source": "song.wav"}, {"songs": [{"number": 1, "target": "song.wav"}]}):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            SplitAlbumPreviewRequest.model_validate({"path": tmp_path / "album.wav", **extra})
        with pytest.raises(ValidationError, match="extra_forbidden"):
            SplitAlbumExecuteRequest.model_validate({"confirmation_id": "a" * 64, **extra})


def test_every_path_a_request_can_hold_is_checked():
    """A new path field must not reach the server as a name relative to the wrong folder."""
    # The export's target is listed by operation. The others are results, never arguments.
    known = {("ExportRequest", "target"), ("MeasuredLevel", "source")}
    known |= {("LevelingItem", "source"), ("LevelingItem", "target")}
    # The writer creates and verifies the split binding. Neither request accepts it.
    known |= {("BoundSong", "target"), ("BoundSplit", "source")}
    unchecked = set()
    assert api.create_api_app  # its request models are loaded
    for model in _models(BaseModel):
        if not model.__module__.startswith("beatneat."):
            continue
        for name, field in model.model_fields.items():
            if not _names_a_path(field.annotation) or (model.__name__, name) in known:
                continue
            value = {"one": "song.mp3"} if name in call_client._PATH_PAIRS else "song.mp3"
            try:
                call_client._check_paths("library.scan", {name: value})
            except ValueError:
                continue
            if name not in {"ffmpeg_executable", "fingerprint_executable"}:
                unchecked.add((model.__name__, name))
    assert not unchecked

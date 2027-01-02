"""Only temporary playlists and invented servers."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_playlist_export_operations import service as service

from beatneat.automation.service import AutomationService

ADD = "playlists.songs.add."


def run(service: AutomationService, action: str, **values: Any) -> dict[str, Any]:
    return service.invoke(ADD + action, values)


def confirm(
    service: AutomationService, preview: dict[str, Any], undo: bool = False
) -> dict[str, Any]:
    return run(
        service, "undo.execute" if undo else "execute", confirmation_id=preview["confirmation_id"]
    )


def test_new_file_and_only_our_files(service: AutomationService, tmp_path: Path) -> None:
    folder = tmp_path / "Music"
    folder.mkdir(exist_ok=True)
    paths = [str(folder / f"{i}.flac") for i in [3, 2, 1]]
    for path in paths:
        Path(path).write_bytes(b"song")
    target = folder / "Set.m3u8"
    other = folder / "Other.m3u8"
    other.write_bytes(b"#EXTM3U\n1.flac\n")
    args = dict(program="file", folder=str(folder))
    rows = run(service, "preview", **args)["playlists"]
    assert rows[0]["reason"] and not rows[0]["available"]
    preview = run(service, "preview", **args, name="Set", paths=paths[:2])
    assert preview["new"] == 2 and not target.exists()
    first = confirm(service, preview)
    assert first["status"] == "added"
    saved = target.read_bytes()
    assert saved.index(b"3.flac") < saved.index(b"2.flac")
    assert other.read_bytes() == b"#EXTM3U\n1.flac\n"
    args.update(playlist_id=first["playlist_id"])
    more = run(service, "preview", **args, paths=paths)
    assert (more["new"], more["already"]) == (1, 2)
    added = confirm(service, more)
    assert target.read_bytes().count(b"1.flac") == 1
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert target.read_bytes() == saved
    last = run(service, "preview", **args, paths=paths)
    target.write_bytes(b"#EXTM3U\nother.flac\n")
    assert confirm(service, last)["status"] == "changed"
    assert target.read_bytes() == b"#EXTM3U\nother.flac\n"


class Stop(BaseException):
    pass


class Program:
    def __init__(self, scope: str) -> None:
        self.scope = scope
        self.entries = [("old", "2")]
        self.calls = 0
        self.stop = ""
        self.serial = 0

    def playlists(self) -> list[Any]:
        from beatneat.application.playlist_additions import Target

        if self.stop == "offline":
            raise OSError("private detail")
        return [Target("1", "Set", len(self.entries)), Target("2", "Mix", 0, smart=True)]

    def read(self, key: str) -> list[tuple[str, str]]:
        assert key == "1"
        return self.entries.copy()

    def resolve(self, paths: list[str]) -> dict[str, str]:
        return {p: Path(p).stem for p in paths if Path(p).stem.isdigit()}

    def append(self, key: str, items: list[str]) -> None:
        self.calls += 1
        if self.stop == "before":
            raise Stop
        for item in items:
            self.serial += 1
            self.entries.append((str(self.serial), item))
        if self.stop == "after":
            raise Stop

    def remove(self, key: str, entries: list[tuple[str, str]]) -> None:
        removed = {entry for entry, _item in entries}
        self.entries = [pair for pair in self.entries if pair[0] not in removed]
        if self.stop == "undo":
            raise Stop


@pytest.fixture
def programs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Program]:
    from beatneat.automation import playlist_add_operations as operations

    servers = {name: Program(name) for name in ("plex", "emby")}
    monkeypatch.setattr(
        operations, "program", lambda service, request, controls: servers[request["program"]]
    )
    return servers


def songs(tmp_path: Path) -> dict[str, Any]:
    return dict(
        program="plex",
        playlist_id="1",
        paths=[str(tmp_path / f"{n}.flac") for n in ("3", "2", "missing", "4", "3")],
    )


def test_order_duplicate_unknown_and_exact_undo(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    args = songs(tmp_path)
    for name, server in programs.items():
        args["program"] = name
        preview = run(service, "preview", **args)
        assert (preview["new"], preview["already"], preview["unknown"]) == (2, 1, 1)
        result = confirm(service, preview)
        assert server.entries == [("old", "2"), ("1", "3"), ("2", "4")]
        with pytest.raises(ValueError):
            confirm(service, preview)
        # The same song by somebody else, before ours. The first song went away.
        server.entries[:] = [("later", "3"), ("1", "3"), ("other", "4"), ("2", "4")]
        undo = run(service, "undo.preview", addition_id=result["addition_id"])
        assert confirm(service, undo, True)["status"] == "undone"
        assert server.entries == [("later", "3"), ("other", "4")]


def test_blocked_and_changed(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    args = songs(tmp_path)
    server = programs["plex"]
    preview = run(service, "preview", **args)
    server.entries.append(("extra", "5"))
    assert confirm(service, preview)["status"] == "changed"
    args["playlist_id"] = "2"
    assert run(service, "preview", **args)["status"] == "blocked"
    server.stop = "offline"
    failed = run(service, "preview", **args)
    assert failed["status"] == "unavailable" and "private detail" not in str(failed)
    assert server.calls == 0


@pytest.mark.parametrize("stop", ["before", "after", "undo"])
def test_restart(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program], stop: str
) -> None:
    from beatneat.automation.playlist_add_operations import recover_additions

    server = programs["plex"]
    preview = run(service, "preview", **songs(tmp_path))
    if stop == "undo":
        added = confirm(service, preview)
        preview = run(service, "undo.preview", addition_id=added["addition_id"])
    server.stop = stop
    with pytest.raises(Stop):
        confirm(service, preview, stop == "undo")
    server.stop = ""
    assert recover_additions(service) == 1
    assert recover_additions(service) == 0
    if stop == "undo":
        # Plex removes just one ID at a time. Never replay the second request at startup.
        assert server.entries == [("old", "2"), ("2", "4")]
        rest = run(service, "undo.preview", addition_id=preview["addition_id"])
        assert rest["remove"] == 1
        assert confirm(service, rest, True)["status"] == "undone"
    if stop == "after":
        undo = run(service, "undo.preview", addition_id=preview["addition_id"])
        assert confirm(service, undo, True)["status"] == "undone"
    assert server.entries == [("old", "2")]


def test_bounded(service: AutomationService, tmp_path: Path, programs: dict[str, Program]) -> None:
    paths = [str(tmp_path / f"{n}.flac") for n in range(10000)]
    args = dict(program="plex", playlist_id="1")
    with pytest.raises(ValueError):
        run(service, "preview", **args, paths=paths + paths[:1])
    preview = run(service, "preview", **args, paths=paths)
    assert confirm(service, preview)["status"] == "added"
    assert len(programs["plex"].entries) == 10000 and programs["plex"].calls > 1


def test_undo_never_reuses_changed_entry_or_confirmation(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["plex"]
    args = songs(tmp_path)
    preview = run(service, "preview", **args)
    added = confirm(service, preview)
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    server.entries.append(("other", "3"))
    assert confirm(service, undo, True)["status"] == "changed"
    server.entries[1] = ("1", "6")
    assert run(service, "undo.preview", addition_id=added["addition_id"])["status"] == "changed"
    assert server.entries == [("old", "2"), ("1", "6"), ("2", "4"), ("other", "3")]


def test_preview_without_writer_and_cancelled_before_start(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.automation.playlist_add_operations import additions

    monkeypatch.setattr(service, "derived_writes_gate", lambda: False)
    preview = run(service, "preview", **songs(tmp_path))
    assert preview["status"] == "ready"
    engine = additions(service, dict(is_cancelled=lambda: True))
    assert engine.execute(preview["confirmation_id"], False, lambda: None) == {"status": "stopped"}
    assert not engine.history.pending() and not programs["plex"].calls


def test_wrong_program_and_unknown_only(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    args = songs(tmp_path)
    preview = run(service, "preview", **args)
    programs["plex"].scope = "different"
    assert confirm(service, preview)["status"] == "changed"
    assert not programs["plex"].calls
    args["paths"] = [str(tmp_path / "missing.flac")]
    row = run(service, "preview", **args)
    assert row["new"] == 0 and row["unknown"] == 1 and "confirmation_id" not in row


def test_program_stops_mid_batch_and_retry_is_exact(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    from beatneat.automation.playlist_add_operations import recover_additions

    server = programs["plex"]
    args = dict(
        program="plex", playlist_id="1", paths=[str(tmp_path / f"{n}.flac") for n in range(502)]
    )
    preview = run(service, "preview", **args)
    server.stop = "after"
    with pytest.raises(Stop):
        confirm(service, preview)
    server.stop = ""
    assert recover_additions(service) == 1
    retry = run(service, "preview", **args)
    assert retry["already"] == 251 and retry["new"] == 251
    assert confirm(service, retry)["status"] == "added"
    assert len(set(v for _, v in server.entries)) == len(server.entries) == 502
    undo = run(service, "undo.preview", addition_id=preview["addition_id"])
    assert undo["remove"] == 250
    assert confirm(service, undo, True)["status"] == "undone"
    assert len(server.entries) == 252


def test_desktop_runs() -> None:
    from beatneat.automation.playlist_add_operations import CATALOG
    from beatneat.automation.runs import RUN_SPECS
    from beatneat.ui import tool_server_service

    operations = {name for name, _, _ in CATALOG}
    assert len(operations) == 4
    assert operations == tool_server_service._PLAYLIST_ADDITION_RUNS
    assert operations <= tool_server_service._INVOKE and operations <= RUN_SPECS.keys()


@pytest.mark.parametrize("name", ["../Set", "Jazz/Set", "CON", "Set?", " Set"])
def test_a_name_no_file_can_have_asks_for_another_name(
    service: AutomationService, tmp_path: Path, name: str
) -> None:
    from beatneat.ui import messages_playlist_additions as words

    folder = tmp_path / "Music"
    folder.mkdir(exist_ok=True)
    (folder / "1.flac").write_bytes(b"song")
    row = run(
        service,
        "preview",
        program="file",
        folder=str(folder),
        name=name,
        paths=[str(folder / "1.flac")],
    )
    assert (row["status"], row["message"]) == ("blocked", words.ADD_CHOOSE())
    assert not list(tmp_path.rglob("*.m3u8"))


def test_one_song_with_an_impossible_name_stops_no_other(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    odd = str(tmp_path / "Line\nbreak.flac")
    args = dict(program="plex", playlist_id="1", paths=[str(tmp_path / "3.flac"), odd])
    preview = run(service, "preview", **args)
    assert (preview["new"], preview["unknown"], preview["unknown_paths"]) == (1, 1, [odd])
    assert confirm(service, preview)["status"] == "added"
    # A path that isn't a full one is a mistake of the caller.
    with pytest.raises(ValueError):
        run(service, "preview", **{**args, "paths": ["3.flac"]})


def test_a_busy_writer_is_named_and_not_taken_for_a_lost_connection(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    preview = run(service, "preview", **songs(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(service, "derived_writes_allowed", lambda: False)
        with pytest.raises(WriterLeaseUnavailableError):
            confirm(service, preview)
    # Nothing was used up: the same confirmation works once writing is possible.
    assert not programs["plex"].calls
    assert confirm(service, preview)["status"] == "added"


class Several(Program):
    def playlists(self) -> list[Any]:
        from beatneat.application.playlist_additions import Target

        return [Target(key, f"Set {key}", 1) for key in ("1", "3", "4")]

    def read(self, key: str) -> list[tuple[str, str]]:
        return self.entries.copy()


def test_the_start_asks_a_silent_program_only_once(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    """Until the last answer, no change can be saved. Each question to a server that is off can
    take ten seconds."""

    from beatneat.automation.playlist_add_operations import recover_additions

    # One playlist never has two unanswered additions.
    programs.update({name: Several(name) for name in ("plex", "emby")})
    for name, key in (("plex", "1"), ("plex", "3"), ("plex", "4"), ("emby", "1")):
        path = str(tmp_path / f"1{key}.flac")
        preview = run(service, "preview", program=name, playlist_id=key, paths=[path])
        programs[name].stop = "after"
        with pytest.raises(Stop):
            confirm(service, preview)
        programs[name].stop = ""
    asked: list[str] = []

    def silent(name: str) -> Any:
        def playlists() -> list[Any]:
            asked.append(name)
            raise OSError("no answer")

        return playlists

    plex = programs["plex"]
    answers = plex.playlists
    plex.playlists = silent("plex")  # type: ignore[method-assign]
    assert recover_additions(service) == 1  # Emby answered
    assert asked == ["plex"]
    plex.playlists = answers  # type: ignore[method-assign]
    assert recover_additions(service) == 3
    assert recover_additions(service) == 0

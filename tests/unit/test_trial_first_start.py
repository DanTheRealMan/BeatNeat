"""The first-start trial keeps every isolation check for real paths."""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts.trial import fake_plex, prove, setup


def test_restart_after_mood_and_leveling_keeps_checking_media(tmp_path, monkeypatch):
    from beatneat.audio import mood_detector
    from beatneat.db.compressed_text import encode
    from beatneat.filesystem import executables

    model = str(tmp_path / "models" / "clap")
    program = str(tmp_path / "tools" / "ffmpeg.exe")
    monkeypatch.setattr(mood_detector, "installed_mood_model_root", lambda: tmp_path / "models")
    monkeypatch.setattr(executables, "find_executable", lambda name: program)
    db = tmp_path / "trial.db"
    with sqlite3.connect(db) as con:
        con.execute("create table provider_cache_entries(provider, payload)")
        con.execute("create table operation_runs(operation, arguments_document, result_document)")

        def cache(provider, document):
            con.execute(
                "insert into provider_cache_entries values (?,?)",
                (provider, encode(json.dumps(document), enabled=True)),
            )

        def run(name, args, result):
            con.execute(
                "insert into operation_runs values (?,?,?)",
                (name, json.dumps(args), json.dumps(result)),
            )

        mood = {"_mood_settings": {"model": model}}
        leveling = {"ffmpeg": program}
        preview = {"policies": [model, "ffmpeg", "quiet"]}
        cache("mood-tag-preview", preview)
        cache("mood-tag-batch-preview", {"items": [{"payload": preview}]})
        run("library.mood.batch.measure", mood, {})
        run("library.leveling.measure", {}, leveling)
        con.commit()
        assert prove.stored_paths(db, lambda _: False)[1] == []

        other = str(tmp_path / "elsewhere" / "ffmpeg.exe")
        cache("another-preview", preview)
        cache("mood-tag-preview", {"policies": [other, model], "path": program})
        cache("mood-tag-batch-preview", {"items": [{"payload": preview, "path": model}]})
        run("library.leveling.measure", leveling, {"ffmpeg": other, "nested": leveling})
        run("library.mood.batch.measure", {"_mood_settings": {"model": other}}, mood)
        run("another.operation", mood, leveling)
        con.commit()
        assert sorted(prove.stored_paths(db, lambda _: False)[1]) == sorted(
            [model] * 5 + [program] * 4 + [other] * 3
        )


def test_only_known_jriver_fields_are_remote(tmp_path):
    db = tmp_path / "trial.db"
    remote = r"M:\Music\Orchard\Snow.flac"
    with sqlite3.connect(db) as con:
        con.execute(
            "create table media_server_follow_up_events(follow_up_id, event_type, payload_document)"
        )
        con.execute("create table inventory_records(path)")

        def event(identifier, kind, **details):
            con.execute(
                "insert into media_server_follow_up_events values(?,?,?)",
                (identifier, kind, json.dumps({"details": details})),
            )

        event(1, "STARTED", server="jriver")
        event(
            1,
            "PREVIEWED",
            lines=[
                {"action": "point", "field": "Filename", "now": remote, "new": remote},
                {"action": "import", "server_path": remote},
            ],
        )
        event(1, "ENTRY_BACKUP", values={"Filename": remote})
        con.commit()
        assert prove.stored_paths(db, lambda _: False)[1] == []
        event(2, "STARTED", server="kodi")
        event(2, "PREVIEWED", lines=[{"server_path": remote}])
        event(1, "PREVIEWED", lines=[{"file": remote, "from_file": remote, "new": remote}])
        con.execute("insert into inventory_records values(?)", (remote,))
        bad = [
            r"M:\Music\..\other.flac",
            r"M:\Musical\A.flac",
            r"D:\Music\A.flac",
            r"M:\Music\A.flac:stream",
        ]
        event(1, "PREVIEWED", lines=[{"server_path": path} for path in bad])
        con.commit()
        assert sorted(prove.stored_paths(db, lambda _: False)[1]) == sorted([remote] * 5 + bad)


@pytest.mark.parametrize("platform, roots", [("nt", []), ("posix", ["/"])])
def test_trial_restart_with_a_jriver_playlist_preview(tmp_path, monkeypatch, platform, roots):
    # Exercise both path policies without changing the host's os module or pathlib.
    monkeypatch.setattr(prove, "os", SimpleNamespace(name=platform))
    db = tmp_path / "trial.db"
    remote = r"M:\Music\Old player\Lamp.flac"
    line = {"action": "playlist", "paths": {"146": [remote, "\\"]}}
    with sqlite3.connect(db) as con:
        con.execute(
            "create table media_server_follow_up_events(follow_up_id, event_type, payload_document)"
        )

        def event(event_type, **details):
            con.execute(
                "insert into media_server_follow_up_events values(1,?,?)",
                (event_type, json.dumps({"details": details})),
            )

        event("STARTED", server="jriver", kind="playlist_repair")
        event("PREVIEWED", lines=[line])
        con.commit()
        assert prove.stored_paths(db, lambda _: False)[1] == []
        event("UNDONE")
        event("PREVIEWED", lines=[{**line, "targets": {"87": [remote, "\\"]}}])
        con.commit()
        assert prove.stored_paths(db, lambda _: False)[1] == []

        bad = [
            r"M:\Other\Lamp.flac",
            r"M:\Music\..\Lamp.flac",
            r"M:\Music\Lamp.flac:stream",
            r"M:\Music\Lamp.\Tune.flac",
            r"M:\Music\L*mp.flac",
            r"M:\Music\NUL.flac",
        ]
        event("PREVIEWED", lines=[{**line, "paths": {"1": [p, "\\"]}} for p in bad])
        event("PREVIEWED", lines=[{**line, "action": "report"}, {**line, "file": remote}])
        event("PREVIEWED", lines=[{**line, "paths": {"x": [remote, "\\"], "2": [remote, "/"]}}])
        event("PREVIEWED", other=[line])
        event("APPLIED", lines=[line])
        con.commit()
        # In the malformed pair, "/" is an absolute path on POSIX, a separator on Windows.
        outside = [remote] * 6 + bad + roots
        assert sorted(prove.stored_paths(db, lambda _: False)[1]) == sorted(outside)


def test_fake_save_retries_only_brief_sharing_failures(tmp_path, monkeypatch):
    plex = fake_plex.FakePlex(tmp_path, tmp_path, "demo")
    replace = Path.replace
    clock = [0.0]

    def locked(path, target):
        if clock[0] < 0.15:
            raise PermissionError()
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", locked)
    monkeypatch.setattr(fake_plex.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        fake_plex.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    plex.save()
    assert 0.15 <= clock[0] < 2
    assert (tmp_path / "plex.json").is_file()
    start = clock[0]

    def stuck(path, target):
        raise PermissionError()

    monkeypatch.setattr(Path, "replace", stuck)
    with pytest.raises(PermissionError):
        plex.save()
    assert 2 <= clock[0] - start <= 2.1


def test_empty_trial_is_explicit_and_does_not_excuse_an_outside_file(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "python_of", lambda tree: tree / "python.exe")
    setup.write_files(tmp_path, tmp_path, low=True, empty=True)
    assert (tmp_path / "First start.cmd").is_file()
    assert json.loads((tmp_path / setup.CONFIGURATION).read_text())["empty"] is True
    from beatneat.config import AppPaths
    from beatneat.db.engine import create_database

    db = tmp_path / "trial.db"
    create_database(db).dispose()
    monkeypatch.setattr(AppPaths, "from_platform", lambda: type("Paths", (), {"database_path": db}))
    monkeypatch.setattr(
        prove.isolation,
        "active",
        lambda: type(
            "Walls",
            (),
            {"data": tmp_path, "may_write": lambda path: Path(path).is_relative_to(tmp_path)},
        ),
    )
    from scripts.trial import demo_database

    from beatneat.db.engine import create_session_factory
    from beatneat.db.settings_repository import UserSettingsRepository
    from beatneat.db.ui_state_repository import FirstStartRepository

    for empty in (False, True):
        proof = prove.Prover({}, low=False, empty=empty)
        proof.library()
        assert proof.lines[-1].holds is empty
    seeder = demo_database.Seeder(tmp_path)
    indexes = []
    monkeypatch.setattr(seeder, "fingerprint", lambda *, index: indexes.append(index))
    monkeypatch.setattr(demo_database.servers.Servers, "set_up", lambda *args: None)
    seeder.first_start()
    assert indexes == [False]
    engine = create_database(db)
    with create_session_factory(engine)() as session:
        assert FirstStartRepository(session).waiting()
        settings = UserSettingsRepository(session).read()
        assert settings.update_check_schedule == "on_request"
        assert Path(settings.backup_directory).is_relative_to(tmp_path)
    engine.dispose()
    proof.library()
    assert proof.lines[-1].holds
    with sqlite3.connect(db) as con:
        con.execute("create table elsewhere(path)")
        con.execute("insert into elsewhere values(?)", (r"D:\Other\Outside.flac",))
    proof.library()
    assert not proof.lines[-1].holds

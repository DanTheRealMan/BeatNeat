"""Scheduled Inbox checks with a synthetic folder, a clock and no connected programs."""

from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from beatneat.application.standing_permission import running_grant
from beatneat.automation import inbox_run as run
from beatneat.config import UserSettings
from beatneat.db.models import AppSettingModel
from beatneat.domain.inbox import InboxChoices, InboxFolder, InboxGrant

REAL_COMPARE = run._compare
REAL_SETTLE = run._settle_playlist


class Permit:
    active = True

    def __call__(self):
        return self.active

    def holds_in(self, session):
        return self.active


class Fake:
    def __init__(self, root):
        engine = create_engine("sqlite://")
        from beatneat.db.models import InventoryRecordModel, ScanRootModel

        AppSettingModel.__table__.create(engine)
        InventoryRecordModel.__table__.create(engine)
        ScanRootModel.__table__.create(engine)
        self.session_factory = sessionmaker(engine, expire_on_commit=False)
        self.operation_runs = SimpleNamespace(fenced=lambda permit: nullcontext())
        self.folder = root / "Inbox"
        self.folder.mkdir()
        self.recovery = root / "Recovery"
        self.recovery.mkdir()
        (root / "Library").mkdir()
        self.choices = InboxChoices(
            mode="clean_and_file",
            destination=root / "Library",
            playlist="List",
            playlist_programs=("plex",),
        )
        self.permit = Permit()
        self.allowed = True
        self.full = False
        self.unknown = False
        self.silent = False
        self.question = None
        self.seen = {}
        self.calls = []
        self.writes = Counter()
        self.now = datetime.now(UTC) + timedelta(hours=1)

    def songs(self, count, album="Blue"):
        directory = self.folder / album
        directory.mkdir(exist_ok=True)
        for position in range(count):
            (directory / f"{position:02}.flac").write_bytes(b"made up")

    def _settings(self):
        return UserSettings(intake_folders=[str(self.folder)], online_lookup_enabled=True)

    def _backup_root(self):
        return self.recovery

    def _recovery_capacity(self, *args, **kwargs):
        return True

    def _require_recovery_capacity(self, room):
        assert room

    def folders(self):
        return [
            InboxFolder(self.folder, self.choices, permission="given" if self.allowed else "none")
        ]

    def grant(self, folder):
        return InboxGrant(1, folder, self.choices) if self.allowed else None

    def scan(self, *, selected_files):
        self.calls.append(("scan", tuple(selected_files)))
        return {}

    def process_library(self, paths, **kwargs):
        self.calls.append(("process", tuple(paths)))
        return {}

    def plan_full_auto(self, paths, **kwargs):
        self.calls.append(("plan", running_grant()))
        return {
            "items": [
                dict(
                    path=str(p),
                    expected_outcome="applied",
                    requires_attention=(self.question is not None and p.stem == "00"),
                    route="candidate",
                    research_due="provider_retry_due" if self.silent else None,
                    hold={"reason": self.question} if self.question else None,
                )
                for p in paths
            ]
        }

    def invoke(self, operation, arguments):
        self.calls.append((operation, arguments))
        if operation.endswith("preview"):
            if self.unknown:
                return dict(status="unchanged", unknown_paths=arguments["paths"])
            return dict(
                status="ready",
                confirmation_id="confirmed",
                addition_id="added",
                unknown_paths=[],
                new=len(arguments.get("paths", [])),
            )
        self.writes["playlist"] += 1
        return dict(
            status="undone" if "undo" in operation else "added",
            addition_id="added",
            playlist_id="list",
        )


@pytest.fixture
def service(tmp_path, monkeypatch):
    s = Fake(tmp_path)

    class Repo:
        def __init__(self, session):
            pass

        def add(self, songs):
            for item in songs:
                s.seen.setdefault(item.path, replace(item, id=len(s.seen) + 1))
            return len(songs)

        def move_on(self, song, step, state, reason="", run_id="", *, library_path=None, now=None):
            assert song.id == s.seen[song.path].id
            s.seen[song.path] = replace(
                s.seen[song.path],
                size_bytes=song.size_bytes,
                modified_time_ns=song.modified_time_ns,
                step=step,
                state=state,
                reason=reason,
                run_id=run_id,
                library_path=library_path,
            )

        def counts(self, folder=None):
            return Counter((row.step, row.state) for row in s.seen.values())

        def of_run(self, run_id):
            return tuple(row for row in s.seen.values() if row.run_id == run_id)

        def taken(self, songs):
            return set()

        def forget(self, songs):
            for song in songs:
                del s.seen[song.path]

        def copy_count(self, folder):
            return sum(
                row.state == "waits" and row.reason == "copy" and row.folder == folder
                for row in s.seen.values()
            )

        def today(self, folder, *, since=None):
            return len(s.seen)

        def filed_today(self, folder, *, now=None):
            return sum(row.folder == folder and row.state == "filed" for row in s.seen.values())

        def page(self, folder=None, state=None, *, limit=100, offset=0):
            rows = [row for row in s.seen.values() if not state or row.state == state]
            return rows[offset : offset + limit], len(rows)

        def undone(self, songs):
            for song in songs:
                s.seen[song.path] = replace(song, state="undone")

    monkeypatch.setattr(run, "InboxRepository", Repo)
    monkeypatch.setattr(run, "InboxRules", lambda sessions: s)
    monkeypatch.setattr(run, "holds", lambda grant, session: grant == s.grant(s.folder))
    monkeypatch.setattr("beatneat.application.inbox_rules.holds", run.holds)
    monkeypatch.setattr(run, "may_write", lambda service: s.permit.active)
    monkeypatch.setattr(run.WriterPermit, "admit", lambda service: s.permit)
    monkeypatch.setattr(run, "app_fills_screen", lambda: s.full)
    monkeypatch.setattr(run, "_remember", lambda *args: None)
    monkeypatch.setattr(run, "_compare", lambda context: None)
    monkeypatch.setattr(run, "_track_total", lambda *args: 0)
    monkeypatch.setattr(run, "rules_now", lambda folder, session: repr(s.choices))
    monkeypatch.setattr(run, "inner_folders", lambda folder, session: ())
    # What only the real journals can tell (tests/unit/automation/test_inbox_run_real.py).
    monkeypatch.setattr(run, "_answers", lambda service, paths: {})
    monkeypatch.setattr(run, "_taken_out", lambda service, addition: False)
    monkeypatch.setattr(run, "_settle_playlist", lambda context: False)
    return s


def dummy(name):
    def prepare(context):
        context.service.calls.append(("preview", name))
        return context.paths

    def apply(context, plan):
        context.service.calls.append(("apply", name))
        context.service.writes[name] += 1
        return {"operation_id": name}

    def read_back(context, receipt):
        context.service.calls.append(("checked", name))
        return receipt["operation_id"] == name

    def undo(service, receipt):
        service.calls.append(("undo", name))
        return True

    return run.Step(name, prepare, apply, read_back, undo)


@pytest.fixture
def actions(monkeypatch):
    steps = [
        dummy(step.name) if step.name in {"repair", "measure", "write", "file", "tell"} else step
        for step in run.steps()
    ]
    monkeypatch.setattr(run, "steps", lambda: tuple(steps))
    return steps


@pytest.mark.parametrize("kind", ["missing", "withdrawn", "wider", "other", "prepare", "unknown"])
def test_no_permission_no_write_anywhere(service, actions, monkeypatch, kind):
    s = service
    s.songs(3)
    if kind == "missing":
        s.allowed = False
    elif kind == "withdrawn":
        monkeypatch.setattr(run, "holds", lambda grant, session: False)
    elif kind == "prepare":
        s.choices = replace(s.choices, mode="prepare_only")
    elif kind == "unknown":
        monkeypatch.setattr(run, "step_names", lambda: (*[a.name for a in actions], "future"))
    else:
        grant = s.grant(s.folder)
        if kind == "wider":
            s.choices = replace(s.choices, mood=True)
        else:
            grant = replace(grant, folder=s.recovery)
        s.grant = lambda folder: grant
    before = {path: path.read_bytes() for path in s.folder.rglob("*.flac")}
    run.tick(s, now=s.now)
    assert s.writes == Counter()
    assert all(
        call[0] not in {"preview", "apply"} and "playlist" not in call[0] for call in s.calls
    )
    assert all(p.read_bytes() == b for p, b in before.items())
    assert len(s.seen) == 3 and all(row.step == "compare" for row in s.seen.values())
    if kind == "unknown":
        assert "prepare" in run.status(s)["folders"][0]["message"].lower()


def test_one_notice_one_playlist_and_inserted_step(service, actions):
    s = service
    actions.insert(next(i for i, a in enumerate(actions) if a.name == "file"), dummy("extra"))
    s.songs(3)
    run.tick(s, now=s.now)
    assert s.writes == dict(repair=3, measure=3, write=3, extra=3, file=3, tell=1, playlist=1)
    assert ("plan", s.grant(s.folder)) in s.calls and running_grant() is None
    assert [value for call, value in s.calls if call == "apply"][:5] == [
        "repair",
        "measure",
        "write",
        "extra",
        "file",
    ]
    assert all(row.state == "filed" for row in s.seen.values())
    assert run.arrivals_list(s, limit=2)["total"] == 3
    assert run.status(s)["folders"][0]["counts"] == {"playlist": 3}
    run.tick(s, now=s.now + timedelta(days=3))
    assert s.writes["write"] == 3


@pytest.mark.parametrize(("question", "done"), [("track", 9), ("cue_sheet_review_required", 0)])
def test_question_holds_only_affected_songs(service, actions, question, done):
    s = service
    s.songs(10)
    s.question = question
    run.tick(s, now=s.now)
    assert s.writes["write"] == done
    waiting = [song for song in s.seen.values() if song.state == "waits"]
    assert len(waiting) == 10 - done
    s.question = None
    run.answered(s, waiting, now=s.now + timedelta(seconds=2))
    assert s.writes["write"] == 10


def test_wait_and_retry_without_rewriting(service, actions):
    s = service
    s.songs(1)
    s.silent = True
    run.tick(s, now=s.now)
    assert not s.writes
    s.silent = False
    s.unknown = True
    run.tick(s, now=s.now + timedelta(minutes=15))
    assert s.writes["write"] == 1 and not s.writes["playlist"]
    s.unknown = False
    run.tick(s, now=s.now + timedelta(minutes=30))
    assert s.writes["write"] == s.writes["tell"] == s.writes["playlist"] == 1


def test_only_the_songs_that_the_program_does_not_know_wait(service, actions):
    s = service
    s.songs(3)
    late = str(s.folder / "Blue" / "01.flac")
    original = s.invoke

    def invoke(operation, arguments):
        if operation.endswith("add.preview") and late in arguments["paths"]:
            others = len(arguments["paths"]) - 1
            status = "ready" if others else "unchanged"
            return original(operation, arguments) | {"status": status, "unknown_paths": [late]}
        return original(operation, arguments)

    s.invoke = invoke
    run.tick(s, now=s.now)
    assert {path.name: row.reason for path, row in s.seen.items()} == {
        "00.flac": "",
        "01.flac": "playlist_retry",
        "02.flac": "",
    }
    added = [args for operation, args in s.calls if operation.endswith("add.preview")][-1]
    assert late not in added["paths"] and len(added["paths"]) == 2
    s.invoke = original
    run.tick(s, now=s.now + timedelta(minutes=16))
    assert {row.state for row in s.seen.values()} == {"filed"}
    assert s.writes["playlist"] == 2 and s.writes["write"] == 3


def test_a_program_that_is_off_is_asked_again(service, actions):
    """A server that is off at night is no question for the person."""

    s = service
    s.songs(1)
    original = s.invoke
    s.invoke = lambda operation, arguments: {"status": "unavailable", "message": "off"}
    run.tick(s, now=s.now)
    assert [row.reason for row in s.seen.values()] == ["playlist_retry"]
    s.invoke = original
    run.tick(s, now=s.now + timedelta(minutes=16))
    assert [row.state for row in s.seen.values()] == ["filed"]


def test_over_limit_away_and_missed_times(service, actions):
    s = service
    s.choices = replace(s.choices, daily_limit=2)
    run.tick(s, now=s.now)
    s.songs(3)
    run.tick(s, now=s.now + timedelta(minutes=8))
    assert not s.seen
    run.tick(s, now=s.now + timedelta(days=2))
    assert len(s.seen) == 3 and not s.writes
    assert {row.reason for row in s.seen.values()} == {"daily_limit"}
    s.folder.rename(s.folder.with_name("Away"))
    run.tick(s, now=s.now + timedelta(days=3))
    assert run.status(s)["folders"][0]["reason"] == "away"
    assert len(s.seen) == 3


@pytest.mark.parametrize("stop", ["grant", "role", "full", "person", "space"])
def test_every_write_checks_again(service, actions, monkeypatch, stop):
    s = service
    s.songs(2)

    def preview(context):
        if stop == "grant":
            s.allowed = False
        if stop == "role":
            s.permit.active = False
        if stop == "full":
            s.full = True
        if stop == "person":
            run.pause(s, s.folder)
        if stop == "space":
            monkeypatch.setattr(run.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
        return context.paths

    index = next(i for i, a in enumerate(actions) if a.name == "repair")
    actions[index] = replace(actions[index], prepare=preview)
    run.tick(s, now=s.now)
    if stop in {"full", "person"}:
        assert s.writes["write"] == 1
        s.full = False
        actions[index] = dummy("repair")
        run.tick(s, now=s.now + timedelta(minutes=1))
        assert s.writes["write"] == (1 if stop == "person" else 2)
        if stop == "person":
            run.resume(s, s.folder)
            run.tick(s, now=s.now + timedelta(minutes=2))
            assert s.writes["write"] == 2
    else:
        assert not s.writes


@pytest.mark.parametrize(
    "step", ["read", "name", "compare", "repair", "measure", "write", "file", "tell", "playlist"]
)
def test_restart_after_each_saved_step(service, actions, monkeypatch, step):
    s = service
    s.songs(1)

    def checkpoint(*args):
        if any(row.step == step for row in s.seen.values()):
            raise InterruptedError

    with pytest.raises(InterruptedError):
        run.tick(s, now=s.now, checkpoint=checkpoint)
    run.tick(s, now=s.now + timedelta(minutes=16))
    assert s.writes == dict(repair=1, measure=1, write=1, file=1, tell=1, playlist=1)


def test_longer_than_interval_and_manual_pause(service, actions):
    s = service
    s.songs(1)

    def preview(context):
        run.tick(s, now=s.now + timedelta(hours=2))
        return context.paths

    index = next(i for i, a in enumerate(actions) if a.name == "write")
    actions[index] = replace(actions[index], prepare=preview)
    run.tick(s, now=s.now)
    assert s.writes["write"] == 1 and len([a for a in s.calls if a[0] == "scan"]) == 1


def test_whole_albums_and_restart_after_seven_hundred():
    sizes = [10] * 200
    plans = list(
        run.batches(
            [tuple(range(i, i + size)) for i, size in zip(range(0, 2000, 10), sizes, strict=True)],
            250,
        )
    )
    assert list(map(len, plans)) == [250] * 8
    left = [tuple(range(i, i + 10)) for i in range(700, 2000, 10)]
    assert [n for group in run.batches(left, 250) for n in group] == list(range(700, 2000))
    assert [len(p) for p in run.batches([tuple(range(246)), tuple(range(8))], 250)] == [246, 8]


def test_reverse_preview_single_use_and_leave_undone_alone(service, actions):
    s = service
    s.songs(1)
    run.tick(s, now=s.now)
    row = next(iter(s.seen.values()))
    preview = run.undo_preview(s, run_id=row.run_id, song=row.path)
    assert preview["status"] == "ready"
    assert not any(a[0] == "undo" for a in s.calls)
    result = run.undo_execute(s, confirmation_id=preview["confirmation_id"])
    assert result["status"] == "undone"
    assert [v for call, v in s.calls if call == "undo"] == ["file", "write", "measure", "repair"]
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["status"] != "undone"
    run.tick(s, now=s.now + timedelta(hours=1))
    assert s.seen[row.path].state == "undone" and s.writes["write"] == 1


@pytest.mark.parametrize(
    ("schedule", "minutes"),
    [
        ("every_15_minutes", 15),
        ("every_30_minutes", 30),
        ("hourly", 60),
        ("every_2_hours", 120),
        ("every_6_hours", 360),
        ("every_12_hours", 720),
    ],
)
def test_interval(schedule, minutes):
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert run.next_check(InboxChoices(check_schedule=schedule), now) == now + timedelta(
        minutes=minutes
    )


def test_daily_and_off():
    local = datetime(2026, 1, 1, 12).astimezone()
    assert run.next_check(
        InboxChoices(check_schedule="daily", check_time="13:30"), local
    ) == local.replace(hour=13, minute=30)
    assert run.next_check(InboxChoices(check_schedule="off"), local) is None


def test_no_writer_or_fullscreen_does_not_start(service, actions):
    s = service
    s.songs(1)
    s.permit.active = False
    assert run.tick(s, now=s.now)["status"] == "not_writer"
    s.permit.active = True
    s.full = True
    run.tick(s, now=s.now)
    assert not s.calls
    s.full = False
    run.tick(s, now=s.now + timedelta(seconds=5))
    assert s.writes["write"] == 1


def test_three_failures_pause_until_resume(service, actions):
    s = service
    s.songs(6)

    def fail(context):
        raise ValueError

    index = next(i for i, a in enumerate(actions) if a.name == "repair")
    actions[index] = replace(actions[index], prepare=fail)
    run.tick(s, now=s.now)
    assert sum(song.reason == "failed" for song in s.seen.values()) == 3
    run.tick(s, now=s.now + timedelta(days=1))
    assert sum(song.reason == "failed" for song in s.seen.values()) == 3
    assert run.status(s)["folders"][0]["reason"] == "failures"


def test_missed_readback_must_not_replay(service, actions):
    s = service
    s.songs(1)
    index = next(i for i, a in enumerate(actions) if a.name == "write")
    actions[index] = replace(actions[index], read_back=lambda context, receipt: False)
    run.tick(s, now=s.now)
    run.tick(s, now=s.now + timedelta(hours=1))
    assert s.writes["write"] == 1
    assert s.writes["file"] == 0
    assert next(iter(s.seen.values())).state == "waits"


def test_new_bytes_after_preview_cannot_be_used(service, actions):
    s = service
    s.songs(1)

    def change(context):
        song = context.paths[0]
        original = song.stat()
        song.write_bytes(b"changed")
        import os

        os.utime(song, ns=(original.st_atime_ns, original.st_mtime_ns))
        return context.paths

    index = next(i for i, a in enumerate(actions) if a.name == "write")
    actions[index] = replace(actions[index], prepare=change)
    run.tick(s, now=s.now)
    assert s.writes["write"] == s.writes["file"] == 0
    assert next(iter(s.seen.values())).state == "waits"


def test_program_does_not_know_song_within_time(service, actions):
    s = service
    s.songs(1)
    s.unknown = True
    run.tick(s, now=s.now)
    run.tick(s, now=s.now + timedelta(hours=25))
    assert next(iter(s.seen.values())).reason == "playlist"
    assert s.writes["write"] == s.writes["tell"] == 1
    assert s.writes["playlist"] == 0


def test_real_measurement_and_move_calls(service, monkeypatch):
    from beatneat.audio.synthetic_media import write_flac

    s = service
    (s.folder / "Blue").mkdir()
    write_flac(s.folder / "Blue" / "00.flac", comments={"TITLE": "First"})
    s.choices = replace(s.choices, mood=True, loudness="playback_tags", repair=False)
    previews = []

    def mask(context):
        previews.append(context.song.fields)
        return None

    steps = list(run.steps())
    steps[steps.index(next(a for a in steps if a.name == "write"))] = run.Step("write", mask)
    monkeypatch.setattr(run, "steps", lambda: tuple(steps))
    s.measure_tempo_key = lambda path, **kw: {
        "status": "measured",
        "tag_comparison": {"proposed": {"bpm": "97"}},
    }
    s.preview_mood = lambda path, **kw: {"status": "ready", "proposed": {"mood": "Calm"}}
    s.preview_loudness_tags = lambda paths: {"items": [], "skipped": []}

    class Move:
        def __init__(self, sessions):
            pass

        def preview(self, paths, *, destination, grant):
            assert destination == s.choices.destination
            assert grant == s.grant(s.folder)
            member = SimpleNamespace(
                source=run.capture_source_identity(paths[0]),
                target_path=destination / paths[0].name,
            )
            plan = SimpleNamespace(plan_id="move", members=[member], waits_for_copy=False)
            return SimpleNamespace(plan=plan, skipped=(), playlist_problems=(), numbered_names=())

        def execute(self, plan, *, confirmation_id, grant):
            assert confirmation_id == plan.plan_id
            assert grant == s.grant(s.folder)
            member = plan.members[0]
            member.target_path.parent.mkdir(exist_ok=True)
            member.source.path.rename(member.target_path)
            return SimpleNamespace(operation_id="move", plan=plan)

    def carry(source, target):
        s.calls.append(("carried", source, target))

    s._plex_playlists = lambda: SimpleNamespace(
        scope=lambda *args, **kwargs: nullcontext(SimpleNamespace(moved=carry))
    )
    monkeypatch.setattr(run, "_move", lambda service: Move(service.session_factory))
    s.media_server_operations = SimpleNamespace(
        enabled=lambda: True,
        refresh_receipts=lambda ids, **kw: (
            s.calls.append(("notice", ids)) or {"status": "reported"}
        ),
    )
    run.tick(s, now=s.now)
    assert previews == [{"bpm": ["97"], "mood": ["Calm"]}]
    assert ("notice", ["move"]) in s.calls
    assert ("carried", s.folder / "Blue" / "00.flac", s.choices.destination / "00.flac") in s.calls
    assert s.writes["playlist"] == 1
    assert any(
        a[0].endswith("add.preview") and a[1]["paths"] == [str(s.choices.destination / "00.flac")]
        for a in s.calls
    )


def test_two_thousand_checked_in_eight_runs_with_a_restart(service, actions, monkeypatch):
    s = service
    s.choices = replace(s.choices, daily_limit=2500)
    for index in range(200):
        s.songs(10, f"Album {index:03}")

    def stop_after_700(*args):
        if s.writes["file"] == 700:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        run.tick(s, now=s.now, checkpoint=stop_after_700)
    run.tick(s, now=s.now + timedelta(hours=1))
    assert s.writes["file"] == s.writes["write"] == 2000
    assert s.writes["tell"] == s.writes["playlist"] == 8
    assert sorted(Counter(song.run_id for song in s.seen.values()).values()) == [250] * 8
    assert len({(song.run_id, song.path.parent) for song in s.seen.values()}) == 200


def test_estimate_and_cancel_between_songs(service, actions):
    s = service
    s.songs(3)
    estimates = []

    def progress(done, total, step):
        if done and step == "write":
            estimates.append(run.status(s)["folders"][0]["seconds_left"])

    run.tick(s, now=s.now, checkpoint=progress)
    assert estimates and all(isinstance(n, int) and n >= 0 for n in estimates)


def test_wait_for_album_until_the_second_delivery(service, actions, monkeypatch):
    s = service
    s.songs(1)
    monkeypatch.setattr(run, "_track_total", lambda *_: 2)
    now = datetime.now(UTC) + timedelta(minutes=6)
    run.tick(s, now=now)
    assert not s.writes
    s.songs(2)
    run.tick(s, now=now + timedelta(minutes=20))
    assert s.writes["write"] == 2 and s.writes["tell"] == 1


def test_unknown_stored_step_keeps_other_songs_in_prepare(service, actions):
    s = service
    s.songs(1)
    run.tick(s, now=s.now)
    path = next(iter(s.seen))
    s.seen[path] = replace(s.seen[path], step="not_here")
    s.songs(1, "Other")
    run.tick(s, now=s.now + timedelta(hours=1))
    assert s.writes["write"] == 1
    assert "prepare" in run.status(s)["folders"][0]["message"].lower()


def test_changed_file_refuses_undo_before_playlists(service, actions):
    s = service
    s.songs(1)
    run.tick(s, now=s.now)
    song = next(iter(s.seen.values()))
    preview = run.undo_preview(s, run_id=song.run_id)
    song.path.write_bytes(b"another revision")
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["status"] == "changed"
    assert s.writes["playlist"] == 1


def test_undo_whole_run_once_per_program(service, actions):
    s = service
    s.songs(2)
    run.tick(s, now=s.now)
    song = next(iter(s.seen.values()))
    assert run.undo_preview(s, run_id=song.run_id, song=song.path)["status"] == "blocked"
    preview = run.undo_preview(s, run_id=song.run_id)
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["count"] == 2
    assert s.writes["playlist"] == 2
    assert {song.state for song in s.seen.values()} == {"undone"}


def test_synthetic_tag_write_projects_and_undo_restores_bytes(service, tmp_path, request):
    from beatneat.audio.synthetic_media import write_flac
    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths
    from beatneat.db.repositories import InventoryRepository

    s = service
    real = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    request.addfinalizer(real.close)
    s.session_factory = real.session_factory
    real.update_settings({"intake_folders": [str(s.folder)]})
    path = write_flac(s.folder / "new.flac", comments={"TITLE": "First", "ARTIST": "Group"})
    original = path.read_bytes()
    source = run.capture_source_identity(path)
    with s.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=source.size_bytes,
            modified_time_ns=source.modified_time_ns,
            status="ok",
        )
    s._inventory_records = lambda *a, **kw: [SimpleNamespace(title="First", artist="Group")]
    s.choices = replace(s.choices, move=False, playlist=None, tempo_key=False)
    s.media_server_operations = SimpleNamespace(enabled=lambda: False)
    s.plan_full_auto = lambda paths, **kwargs: {
        "items": [
            {
                "path": str(path),
                "expected_outcome": "applied",
                "fields": {"write": {"title": {"current": "First", "planned": "Second"}}},
            }
        ]
    }
    run.tick(s, now=s.now)
    row = s.seen[path]
    assert row.state == "filed", row
    assert read_editable_tags(path)["title"] == ("Second",)
    assert (
        len([p for p in s.recovery.rglob("*") if p.is_file() and p.read_bytes() == original]) == 1
    )
    from beatneat.application.activity_feed import read_activity

    entries = read_activity(s.session_factory).entries
    assert any(entry.source == "inbox" and entry.undo_applies for entry in entries)
    s.undo_review_apply = real.undo_review_apply
    preview = run.undo_preview(s, run_id=row.run_id)
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["status"] == "undone"
    assert path.read_bytes() == original


def test_a_song_is_planned_again_when_the_permission_changes(service, actions):
    """What the old permission planned is never written. The new one does not make it wait."""

    s = service
    s.songs(1)

    def checkpoint(done, total, step):
        if step == "measure":
            raise InterruptedError

    with pytest.raises(InterruptedError):
        run.tick(s, now=s.now, checkpoint=checkpoint)
    s.grant = lambda folder: InboxGrant(2, folder, s.choices)
    run.tick(s, now=s.now + timedelta(days=1))
    assert [grant.id for call, grant in s.calls if call == "plan"] == [1, 2]
    assert s.writes["repair"] == s.writes["write"] == 1


def test_previews_and_undo_for_both_safe_repairs(service, monkeypatch):
    s = service
    path = s.folder / "song.mp3"
    path.write_bytes(b"synthetic")
    called = []
    s.preview_duration_header_repair = lambda paths: {
        "items": [{"status": "ready"}],
        "confirmation_id": "first",
    }
    s.preview_truncated_frame_repair = lambda paths: {
        "items": [{}],
        "repairable_count": 1,
        "preview_id": "second",
    }

    def fix_header(paths, *, confirmation_id):
        called.append(confirmation_id)
        return {"repaired_count": 1, "run_id": "duration"}

    def fix_frame(paths, preview_id):
        called.append(preview_id)
        return {"repaired_count": 1, "items": [{"operation_id": "frame"}]}

    s.execute_duration_header_repair = fix_header
    s.execute_truncated_frame_repair = fix_frame
    s.undo_truncated_frame_repair = lambda operation: (
        called.append(operation) or {"outcome": "undone"}
    )
    s.undo_lossless_repairs = lambda run_id: called.append(run_id) or {"undone_count": 1}
    monkeypatch.setattr(
        "beatneat.db.audio_repair_repository.AudioRepairRepository",
        lambda session: SimpleNamespace(get=lambda operation: None),
    )
    s.choices = replace(s.choices, tempo_key=False, move=False, playlist=None)
    s.media_server_operations = SimpleNamespace(enabled=lambda: False)
    run.tick(s, now=s.now)
    preview = run.undo_preview(s, run_id=s.seen[path].run_id)
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["status"] == "undone"
    assert called == ["first", "second", "frame", "duration"]


def test_unavailable_repository_cannot_report_a_clean_check(service, actions, monkeypatch):
    from beatneat.db.inbox_repository import InboxRepository

    s = service
    s.songs(1)
    stand_in = run.InboxRepository
    monkeypatch.setattr(run, "InboxRepository", InboxRepository)
    result = run.tick(s, now=s.now)
    assert result["status"] == "incomplete"
    monkeypatch.setattr(run, "InboxRepository", stand_in)
    assert run.status(s)["folders"][0]["reason"] == "failed"
    assert not s.writes


def test_unknown_playlist_songs_do_not_delay_other_programs(service, actions):
    s = service
    s.songs(1)
    s.choices = replace(s.choices, playlist_programs=("plex", "jellyfin"))
    original = s.invoke

    def invoke(operation, arguments):
        if operation.endswith("preview") and arguments["program"] == "plex":
            return {"status": "unchanged", "unknown_paths": arguments["paths"]}
        return original(operation, arguments)

    s.invoke = invoke
    run.tick(s, now=s.now)
    assert s.writes["playlist"] == 1
    s.invoke = original
    run.tick(s, now=s.now + timedelta(minutes=30))
    assert s.writes["playlist"] == 2
    assert s.writes["tell"] == 1


def test_withdrawal_after_first_song_cannot_start_a_second(service, actions):
    s = service
    s.songs(3)

    def withdraw(done, total, step):
        if step == "file":
            s.allowed = False

    run.tick(s, now=s.now, checkpoint=withdraw)
    assert s.writes == dict(repair=1, measure=1, write=1, file=1)
    assert run.status(s)["folders"][0]["reason"] == "permission"


def test_resumed_plan_cannot_target_another_file(service, actions):
    s = service
    s.songs(1)

    def stop(done, total, step):
        if step == "measure":
            raise InterruptedError

    with pytest.raises(InterruptedError):
        run.tick(s, now=s.now, checkpoint=stop)
    track = next(iter(s.seen.values()))
    other = s.recovery / "other.flac"
    other.write_bytes(track.path.read_bytes())
    with s.session_factory.begin() as session:
        key = run._key("song", track.path, track.run_id)
        data = run._load(session, key)
        data["current"] = str(other)
        run._save(session, key, data)
    run.tick(s, now=s.now + timedelta(minutes=20))
    assert not s.writes["write"] and not s.writes["file"]
    assert s.seen[track.path].reason == "changed"


def test_over_limit_does_not_clear_at_midnight(service, actions, monkeypatch):
    s = service
    s.songs(2)
    s.choices = replace(s.choices, daily_limit=1)
    run.tick(s, now=s.now)
    monkeypatch.setattr(run.InboxRepository, "today", lambda self, folder, **kwargs: 0)
    run.tick(s, now=s.now + timedelta(days=1))
    assert not s.writes
    assert {song.reason for song in s.seen.values()} == {"daily_limit"}


def test_copy_decision_calls_part_three_and_holds_ambiguous_matches(service, monkeypatch):
    from beatneat.automation import intake_operations
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.domain.inbox import ArrivedSong

    s = service
    s.songs(1)
    s.session_factory = create_session_factory(create_database(s.recovery / "index.sqlite3"))
    path = next(s.folder.rglob("*.flac"))
    s.seen[path] = ArrivedSong(path, s.folder, 7, 0)
    row = SimpleNamespace(fingerprint_state="ready", current_fingerprint_id=5)
    s._inventory_records = lambda *a, **kw: [row]
    monkeypatch.setattr(intake_operations, "_copy_facts", lambda *a, **kwargs: "new song")

    def decide(song, copies, choices, ranking):
        assert song == "new song" and copies == [] and choices == s.choices
        return SimpleNamespace(result="ask")

    monkeypatch.setattr(run, "import_module", lambda name: SimpleNamespace(decide=decide))
    context = run.Context(
        s,
        s.folders()[0],
        s.grant(s.folder),
        s.permit,
        s.now,
        [run.Track(str(path), "run", list(run.step_names()), str(path))],
    )
    with pytest.raises(run.Wait) as exc:
        REAL_COMPARE(context)
    assert exc.value.reason == "copy"


def _context(s, path):
    from uuid import uuid4

    song = run.Track(str(path), str(uuid4()), list(run.step_names()), str(path))
    song.digest = run.capture_source_identity(path).sha256_hex
    return run.Context(s, s.folders()[0], s.grant(s.folder), s.permit, s.now, [song])


@pytest.mark.parametrize("manual", [True, False])
def test_full_auto_protects_only_the_person_after_a_fresh_proposal(
    service, tmp_path, monkeypatch, manual
):
    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_v0930_release_folders import researched
    from tests.unit.automation.test_v0950_full_auto_names import _run

    from beatneat.db.models import IdentificationCandidateModel
    from beatneat.db.review_repository import IdentificationReviewRepository

    with named_library(tmp_path, path_update_mode="keep_current") as library:
        song = library.song("Incoming/01 - Shore.mp3", title="Shore")
        real = library.service
        first = researched(library, song, approve=manual, secondary=(), duration=0.7)
        if manual:
            library.apply(song, first)
        else:
            service.folder = song.parent
            service.session_factory = real.session_factory
            service._inventory_records = real._inventory_records
            service.plan_full_auto = lambda paths, **kwargs: {
                "items": [
                    {
                        "path": str(song),
                        "candidate": {"id": first},
                        "expected_outcome": "applied",
                        "fields": {"write": {"date": {"planned": "1969"}}},
                    }
                ]
            }
            context = _context(service, song)
            real.update_settings({"intake_folders": [str(song.parent)]})
            with real.session_factory() as session:
                context.rules = run.rules_now(song.parent, session)
            run._name(context)
            with run.running(context.grant):
                run._apply_tags(context, run._write(context))
            real.update_settings({"intake_folders": []})
        with real.session_factory() as session:
            reviews = IdentificationReviewRepository(session)
            latest = reviews.get_latest_decision(song)
            assert bool(latest and latest.origin == "manual") is manual
            assert session.get(IdentificationCandidateModel, first).status == "applied"
            if not manual:
                history = reviews.list_decision_history(limit=1, offset=0)[0]
                assert history.provider == "inbox" and history.origin == "inbox"
        before = song.read_bytes()
        researched(library, song, year="1969-02-05", approve=False, secondary=(), duration=0.7)
        plan, result = _run(library, [song], monkeypatch)
        item = result["items"][0]
        if manual:
            assert plan["items"][0]["hold"]["reason"] == "manual_decision_protected"
            assert item["recovery_classification"]["reason"] == "manual_decision_protected"
            assert song.read_bytes() == before
        else:
            assert item["outcome"] == "applied", plan["items"][0].get("hold")
            assert song.read_bytes() != before


@pytest.mark.parametrize(
    "suffix, expected",
    [
        (".mp3", {"keep_artist_list_version": True}),
        (".wav", {"riff_info": False, "riff_info_text": "utf8"}),
        (".mka", {"matroska_ffmpeg_names": False}),
    ],
)
def test_combined_preview_binds_saved_format_choices(service, suffix, expected):
    path = service.folder / ("Song" + suffix)
    path.write_bytes(b"synthetic")
    service._settings = lambda: UserSettings(
        fill_missing_song_artists=True,
        wav_riff_info_tags=False,
        wav_riff_info_text="utf8",
        matroska_ffmpeg_names=False,
    )
    service._inventory_records = lambda *a, **kw: [SimpleNamespace(title="First", artist="Group")]
    context = _context(service, path)
    context.song.fields = {"title": ["Second"]}
    values = run._write(context).manifest.managed_values
    assert {name: getattr(values, name) for name in expected} == expected


def test_existing_measurements_leave_other_changes_available(service):
    from beatneat.audio.synthetic_media import write_flac

    path = write_flac(
        service.folder / "New.flac", comments={"BPM": "81", "MOOD": "Quiet", "KEY": "G"}
    )
    service.choices = replace(service.choices, tempo_key=True, mood=True)
    service.measure_tempo_key = lambda *a, **k: {
        "tag_comparison": {"proposed": {"bpm": 88, "initial_key": "C"}}
    }
    service.preview_mood = lambda *a, **k: {"proposed": {"mood": "Calm"}}
    context = _context(service, path)
    context.song.fields["title"] = ["Second"]
    run._measure(context)
    assert context.song.fields == {"title": ["Second"]}


def test_stop_during_combined_write_names_the_song_and_the_step(service, actions):
    s = service
    s.songs(1)

    def fail(context, plan):
        raise OSError("stopped")

    index = next(i for i, step in enumerate(actions) if step.name == "write")
    actions[index] = replace(actions[index], apply=fail)
    run.tick(s, now=s.now)
    item = run.arrivals_list(s)["items"][0]
    assert item["reason"] == "write_interrupted" and "copy" in item["message"]
    assert not s.writes["file"]


def test_file_playlist_needs_its_own_folder_choice(service, actions):
    service.songs(1)
    service.choices = replace(service.choices, playlist_programs=("playlist_file",))
    run.tick(service, now=service.now)
    row = next(iter(service.seen.values()))
    assert row.reason == "playlist_folder"
    assert "folder" in run.arrivals_list(service)["items"][0]["message"]
    assert not service.writes["playlist"]
    # The choice itself is the answer: nobody has to tell each song.
    service.choices = replace(service.choices, playlist_folder=service.recovery)
    run.tick(service, now=service.now + timedelta(minutes=16))
    assert [row.state for row in service.seen.values()] == ["filed"]
    assert service.writes["write"] == service.writes["playlist"] == 1


def test_id_survives_a_stop_after_creation_and_is_used_for_the_next_batch(service, actions):
    s = service
    s.songs(1)
    invoke = s.invoke

    def created(operation, arguments):
        reply = invoke(operation, arguments)
        if operation.endswith("execute"):
            reply.update(status="pending", playlist_id="stable")
        return reply

    s.invoke = created
    run.tick(s, now=s.now)
    assert next(iter(s.seen.values())).state == "waits"
    s.songs(1, album="Next")
    run.tick(s, now=s.now + timedelta(days=1))
    request = [args for operation, args in s.calls if operation.endswith("add.preview")][-1]
    assert request.get("playlist_id") == "stable" and "name" not in request


def test_partial_playlist_reply_never_marks_a_batch_as_filed(service, actions):
    s = service
    s.songs(2)
    invoke = s.invoke

    def partial(operation, arguments):
        result = invoke(operation, arguments)
        if operation.endswith("execute"):
            result["added"] = 1
        return result

    s.invoke = partial
    run.tick(s, now=s.now)
    assert {row.state for row in s.seen.values()} == {"waits"}


def test_whole_run_previews_each_addition_even_if_another_program_is_waiting(service, actions):
    s = service
    s.songs(2)
    s.choices = replace(s.choices, playlist_programs=("plex", "jellyfin"))
    invoke = s.invoke

    def add(operation, arguments):
        if arguments.get("program") == "jellyfin":
            return dict(status="unchanged", unknown_paths=arguments["paths"])
        return invoke(operation, arguments)

    s.invoke = add
    run.tick(s, now=s.now)
    row = next(iter(s.seen.values()))
    assert row.reason == "playlist_retry"
    assert run.undo_preview(s, run_id=row.run_id, song=row.path)["status"] == "blocked"
    preview = run.undo_preview(s, run_id=row.run_id)
    assert all(item["steps"][0] == "playlist" for item in preview["items"])
    assert run.undo_execute(s, confirmation_id=preview["confirmation_id"])["status"] == "undone"
    assert s.writes["playlist"] == 2


def test_withdrawn_grant_rolls_back_playlist_intent(tmp_path):
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths
    from beatneat.db.playlist_additions import Additions

    real = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        history = Additions(real.session_factory)
        with (
            run.running(InboxGrant(1, tmp_path, InboxChoices())),
            pytest.raises(ValueError, match="permission"),
        ):
            history.begin("a" * 32, {"request": {"program": "file"}}, lambda session: None)
        assert history.pending() == []
    finally:
        real.close()


def test_withdrawn_grant_stops_both_repair_intents(tmp_path):
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths
    from beatneat.db.audio_repair_repository import AudioRepairRepository

    real = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    path = tmp_path / "new.mp3"
    path.write_bytes(b"music")
    identity = run.capture_source_identity(path)
    item = dict(
        path=str(path),
        size_bytes=identity.size_bytes,
        modified_time_ns=identity.modified_time_ns,
        sha256=identity.sha256_hex,
    )
    try:
        with run.running(InboxGrant(1, tmp_path, InboxChoices())):
            with (
                pytest.raises(ValueError, match="permission"),
                real.session_factory.begin() as session,
            ):
                AudioRepairRepository(session).add(
                    operation_id="a" * 32,
                    inventory_record_id=None,
                    path=path,
                    removed_bytes=1,
                    before_size=5,
                    before_sha256="a" * 64,
                    after_size=4,
                    after_sha256="b" * 64,
                    backup_path=None,
                    state="pending",
                )
            with (
                pytest.raises(ValueError, match="permission"),
                real._audio_repairs()._working(
                    item, run="b" * 32, backup=tmp_path, message="Repair", kind="duration_header"
                ),
            ):
                pytest.fail("Repair started without permission")
    finally:
        real.close()


def test_whole_run_undo_uses_real_file_playlist_and_one_confirmation(
    service, actions, tmp_path, monkeypatch
):
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths
    from beatneat.db.inbox_repository import InboxRepository
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.scope import ScanRoot

    s = service
    real = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        # The file playlist now checks the very same saved arrivals as the run.
        monkeypatch.setattr(run, "InboxRepository", InboxRepository)
        s.session_factory = real.session_factory
        real.update_settings({"backup_directory": str(s.recovery)})
        with real.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(s.folder), available=True)
        s.songs(2)
        s.choices = replace(
            s.choices, playlist_programs=("playlist_file",), playlist_folder=s.folder
        )
        s.invoke = real.invoke
        run.tick(s, now=s.now)
        with real.session_factory() as session:
            rows, count = InboxRepository(session).page()
        assert count == 2
        row = rows[0]
        assert row.state == "filed", row
        playlist = s.folder / "List.m3u8"
        saved = playlist.read_bytes()
        assert saved.count(b".flac") == 2
        preview = run.undo_preview(s, run_id=row.run_id)
        assert playlist.read_bytes() == saved
        assert preview["status"] == "ready"
        confirmation = preview["confirmation_id"]
        assert run.undo_execute(s, confirmation_id=confirmation)["status"] == "undone"
        assert not playlist.exists()
        assert run.undo_execute(s, confirmation_id=confirmation)["status"] == "stale"
    finally:
        real.close()


def test_inbox_receipts_never_hide_a_pending_human_approval(tmp_path):
    from uuid import UUID, uuid4

    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_v0930_release_folders import researched

    from beatneat.application.home_status import recent_decision_weeks
    from beatneat.application.review_pace import recent_review_paces
    from beatneat.db.activity_repository import ActivityRepository
    from beatneat.db.later_intent import authority_stamp
    from beatneat.db.models import ReviewDecisionModel
    from beatneat.db.review_repository import IdentificationReviewRepository

    with named_library(tmp_path, path_update_mode="keep_current") as library:
        path = library.song("Incoming/01 - Shore.mp3", title="Shore")
        candidate = researched(library, path, secondary=(), duration=0.7)
        with library.service.session_factory.begin() as session:
            reviews = IdentificationReviewRepository(session)
            manual = reviews.get_latest_decision(path)
            assert manual.candidate_id == candidate
            arguments = dict(
                record_id=manual.inventory_record_id, path=str(path), normalized_path=str(path)
            )
            stamp = authority_stamp(session, **arguments)
            now = datetime.now(UTC) + timedelta(minutes=2)
            for i, batch in enumerate(["a", "b", "c", "c"]):
                session.add(
                    ReviewDecisionModel(
                        id=str(uuid4()),
                        batch_id=str(UUID(batch * 32)),
                        inventory_record_id=manual.inventory_record_id,
                        candidate_id=str(uuid4()),
                        path=str(path),
                        decision="approved",
                        provider="inbox",
                        origin="manual",
                        proposed_artist="Group",
                        proposed_title="Second",
                        confidence_score=1,
                        decided_at=now - timedelta(seconds=50 - i * 5),
                    )
                )
            session.flush()
            assert reviews.get_latest_decision(path).id == manual.id
            assert authority_stamp(session, **arguments) == stamp
            activity = ActivityRepository(session)
            assert activity.pending_approvals(activity.recent_decisions()) == {manual.id}
            assert sum(week.approved for week in recent_decision_weeks(session, now=now)) == 1
            pace = recent_review_paces(
                session,
                now=now,
                settings=UserSettings(review_pace_min_decisions=2, review_pace_min_bulk_actions=1),
            )
            assert pace.single is None and pace.bulk is None


def test_creation_id_survives_a_stop_before_the_first_playlist_read(
    service, actions, tmp_path, monkeypatch
):
    from tests.unit.automation.test_playlist_additions import Program, Stop

    from beatneat.application.playlist_additions import Target
    from beatneat.automation import playlist_add_operations
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    class NewList(Program):
        key = ""
        crash = True

        def playlists(self):
            if self.key and self.crash:
                self.crash = False
                raise Stop
            return [Target(self.key, "List", 0)] if self.key else []

        def create(self, name):
            self.key = "1"
            return self.key

    monkeypatch.setattr(run, "_settle_playlist", REAL_SETTLE)
    dest = NewList("plex")
    dest.entries = []
    monkeypatch.setattr(playlist_add_operations, "program", lambda *args: dest)
    real = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        s = service
        s.session_factory = real.session_factory
        s.invoke = real.invoke
        s.songs(1)
        with pytest.raises(Stop):
            run.tick(s, now=s.now)
        assert not dest.entries
        s.songs(1, album="Next")
        run.tick(s, now=s.now + timedelta(days=1))
        assert dest.entries == [("1", "00")]
        assert dest.calls == 1
    finally:
        real.close()


@pytest.mark.parametrize(
    ("reason", "sentence"),
    [
        ("lossless_for_lossy", "The other copy would replace a lossless recording."),
        ("not_checked", "The new copy still needs a sound check."),
        ("sound_changed", "The sound of one copy has been changed."),
        ("damaged", "One of the copies is damaged."),
        ("weak_proof", "BeatNeat could not confirm that these are the same recording."),
    ],
)
def test_only_the_matching_wait_uses_a_copy_question(tmp_path, reason, sentence):
    from beatneat.domain.inbox import ArrivedSong

    path = tmp_path / "Song.mp3"
    row = ArrivedSong(path, tmp_path, 11, 3, run_id="run", reason="copy", state="waits")
    track = run.Track(str(path), "run", [], str(path), reason="copy", question=reason)
    assert run._details(row, track)["message"] == sentence
    assert run._details(replace(row, run_id="other"), track)["message"] != sentence
    assert run._details(replace(row, reason="changed"), track)["message"] != sentence


def test_wav_needs_conversion_only_on_the_conversion_route(tmp_path):
    from beatneat.domain.inbox import ArrivedSong

    path = tmp_path / "Harbor.wav"
    row = ArrivedSong(path, tmp_path, 11, 3, run_id="run", reason="review", state="waits")
    track = run.Track(str(path), "run", [], str(path), reason="review")
    plan = {"route": "lossless_conversion", "tier": "strong", "expected_outcome": "held"}
    track.question = run._review_question(None, track, plan)
    assert run._details(row, track)["message"] == "Convert this song to FLAC first."
    assert run._review_question(None, track, dict(plan, route="tag_in_place")) == ""


def test_copy_sound_and_unknown_length_are_different_decisions():
    from beatneat.application.duplicate_copies import AuditSettings
    from beatneat.domain.duplicate_copies import CopyFacts

    new = CopyFacts("new.flac", True, 900000, "pass", "none", duration=80)
    old = CopyFacts("old.mp3", False, 128000, "pass", "none", duration=80)
    assert run._copy_question(new, old, "your_choice", AuditSettings(), False) == "better"
    unknown = replace(new, duration=None)
    assert (
        run._copy_question(unknown, old, "your_choice", AuditSettings(), False) == "length_unknown"
    )


def test_live_progress_is_folder_wide_and_disappears_on_stop(service, actions):
    service.choices = replace(service.choices, run_songs=2)
    service.songs(2, "A")
    service.songs(2, "B")
    seen = []

    def check(*_):
        state = run.status(service)["folders"][0]
        if state.get("progress"):
            seen.append(state["progress"])

    run.tick(service, now=service.now, checkpoint=check)
    assert seen and all(s["total"] == 4 for s in seen)
    assert any(s["done"] >= 2 for s in seen)
    assert any(s["filed"] == 2 and s["waits"] == 0 for s in seen)
    assert seen[-1]["filed"] == 4
    assert not run.status(service)["folders"][0].get("progress")


@pytest.mark.parametrize(
    ("missing", "reason"),
    [
        ({"destination": None}, "destination"),
        ({"playlist_programs": ()}, "playlist_program"),
        ({"playlist_programs": ("playlist_file",)}, "playlist_folder"),
    ],
)
def test_missing_choice_precedes_every_write(service, actions, missing, reason):
    service.songs(2)
    before = service.choices
    service.choices = replace(before, **missing)
    run.tick(service, now=service.now)
    assert not service.writes
    assert [(r.state, r.reason) for r in service.seen.values()] == [("waits", reason)] * 2
    service.choices = before
    run.tick(service, now=service.now + timedelta(minutes=16))
    assert service.writes["write"] == 2


def test_missing_choice_after_old_move_resumes_only_the_playlist(service, actions, monkeypatch):
    service.songs(1)
    service.choices = replace(service.choices, playlist_programs=("playlist_file",))
    # Reproduce a pre-release run which discovered the missing choice after filing.
    with monkeypatch.context() as patch:
        patch.setattr(run, "missing_choice", lambda choices: "", raising=False)
        run.tick(service, now=service.now)
    assert service.writes["file"] == 1
    assert next(iter(service.seen.values())).reason == "playlist_folder"
    service.choices = replace(service.choices, playlist_folder=service.recovery)
    run.tick(service, now=service.now + timedelta(minutes=16))
    assert next(iter(service.seen.values())).state == "filed"
    assert service.writes["file"] == service.writes["playlist"] == 1

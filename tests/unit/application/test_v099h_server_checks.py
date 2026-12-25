"""0.9.9: the last checks of Media servers' tasks: one each, and one result for the Tools list."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_root

from beatneat.application.library_checkup import read_checkup_audits
from beatneat.application.server_checks import (
    _TASKS,
    REFRESH_PART_CHECK,
    read_task_checks,
    save_check_servers,
    waiting_summary,
)
from beatneat.application.tool_states import read_tool_states
from beatneat.automation.service import _CAPABILITIES
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository

NOW = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """A Library with one song: in an empty one no tool says that all is well."""

    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        add_root(engine, tmp_path / "Music")
        seed_rows(engine, tmp_path / "Music", [{"relative": "Song.mp3"}])
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _save(
    factory: sessionmaker[Session], *, noted: bool = True, **checks: tuple[int | str, ...]
) -> None:
    """Each check by its key: hours ago, findings, summary, then what it left open (``unread``,
    ``unsolved``). As the window does it, each is noted for the servers that are on now; a Kodi
    check for the first device."""

    with factory.begin() as session:
        kodi = UserSettingsRepository(session).load().media_server_kodi
        for key, (hours, found, summary, *left) in checks.items():
            at = NOW - timedelta(hours=int(hours))
            record = ToolAuditRecord(at, int(found), str(summary), "", *map(int, left))
            ToolAuditRepository(session).save(key, record)
            if noted:
                device = kodi[0].name if kodi and key.startswith("kodi") else ""
                save_check_servers(session, key, at, device)


def _tool(factory: sessionmaker[Session]) -> ToolAuditRecord | None:
    return read_tool_states(factory, now=NOW)["media_servers"].audit


def test_the_tool_s_result_adds_its_tasks_up_and_names_them(
    factory: sessionmaker[Session],
) -> None:
    _save(
        factory,
        media_servers=(1, 0, waiting_summary(0)),
        media_servers_refresh=(2, 12, "12 writes can be sent"),
        kodi_clean=(5, 41, "41 songs to remove"),
        kodi_pictures=(3, 0, "Kodi keeps no picture of this folder"),
        artist_names=(1, 7, "7 names"),
    )
    audit = _tool(factory)
    assert audit is not None and audit.found == 53
    assert audit.summary == "Refresh: 12 writes can be sent \u00b7 Kodi clean: 41 songs to remove"
    # As old as the oldest check it speaks of.
    assert audit.at == NOW - timedelta(hours=5)
    with factory() as session:
        audits = read_checkup_audits(session)
    assert set(audits) == {"media_servers", "artist_names"}


def test_a_tool_without_findings_names_every_task(factory: sessionmaker[Session]) -> None:
    _save(
        factory,
        media_servers=(1, 0, waiting_summary(0)),
        kodi_clean=(5, 0, "Nothing to clean"),
    )
    audit = _tool(factory)
    assert audit is not None and audit.found == 0
    assert audit.summary == "Waiting: Nothing waiting \u00b7 Kodi clean: Nothing to clean"


def _servers(
    factory: sessionmaker[Session], *kodi: str, jriver: bool = False, others: tuple[str, ...] = ()
) -> None:
    """These servers are on. Each Kodi has a playlist folder; "Attic" has none. ``others``: more
    programs, such as "navidrome"."""

    music = [{"local_root": "M:/Music", "server_root": "smb://nas.test/Music"}]
    with factory.begin() as session:
        settings = UserSettingsRepository(session)
        document = settings.load().model_dump()
        document["media_server_kodi"] = [
            {
                "enabled": True,
                "name": name,
                "url": f"http://{name.casefold()}.test:8080",
                "username": "kodi",
                "mappings": music,
                "playlist_folder": ""
                if name == "Attic"
                else str(Path(f"/Playlists/{name}").absolute()),
            }
            for name in kodi
        ]
        document["media_server_jriver"]["enabled"] = jriver
        for name in others:
            document[f"media_server_{name}"].update(enabled=True, url=f"http://{name}.test:9000")
        settings.save(UserSettings.model_validate(document))


_ALL_WELL = {
    "media_servers": (1, 0, waiting_summary(0)),
    "media_servers_refresh": (2, 0, "No recent writes"),
    "kodi_album_covers": (3, 0, "0 covers available"),
    "kodi_playlists": (3, 0, "0 proposed replacements"),
    "kodi_clean": (5, 0, "Nothing to clean"),
    "jriver_playlists": (4, 0, "0 places"),
}


@pytest.mark.parametrize("missing", ["", *_ALL_WELL])
def test_all_is_well_only_when_every_task_was_checked(
    factory: sessionmaker[Session], missing: str
) -> None:
    _servers(factory, "Den", jriver=True)
    _save(factory, **{key: check for key, check in _ALL_WELL.items() if key != missing})
    audit = _tool(factory)
    assert audit is not None and audit.found == 0
    names = {task.key: task.name for task in _TASKS}
    said = f"Not checked: {names[missing]}" if missing else ""
    assert audit.summary.partition("Not checked")[1:] == (
        ("Not checked", said.removeprefix("Not checked")) if missing else ("", "")
    )
    # The Overview and the refresh are for both servers, every other task is for one.
    both = missing in {"media_servers", "media_servers_refresh"}
    assert (audit.unread, audit.clear) == (0 if not missing else 2 if both else 1, not missing)


@pytest.mark.parametrize(
    ("older", "well"), [((), True), (("kodi_pictures",), True), (("jriver_playlists",), False)]
)
def test_a_result_of_an_earlier_version_is_never_all_well(
    factory: sessionmaker[Session], older: tuple[str, ...], well: bool
) -> None:
    """Such a result can come from a part of the Library. Cached pictures is always for one folder
    and speaks for nothing else."""

    checks = {**_ALL_WELL, "kodi_pictures": (2, 0, "Nothing cached")}
    _save(factory, **checks)
    with factory.begin() as session:
        audits = ToolAuditRepository(session)
        for key in older:
            audits.save(key, replace(audits.load_all()[key], whole=False))
    audit = _tool(factory)
    assert audit is not None and (audit.unread, audit.clear) == (0, well)


def test_a_result_holds_as_long_as_that_of_every_task(factory: sessionmaker[Session]) -> None:
    """BeatNeat's own cover files after a check don't make it old, when they were read again."""

    _save(factory, media_servers=(1, 0, waiting_summary(0)), kodi_album_covers=(3, 0, "0 covers"))
    with factory.begin() as session:
        audits = ToolAuditRepository(session)
        audits.save("kodi_album_covers", replace(audits.load_all()["kodi_album_covers"], holds=NOW))
    audit = _tool(factory)
    assert audit is not None and audit.at == NOW - timedelta(hours=3)
    assert not audit.older_than(NOW - timedelta(hours=2))
    assert audit.older_than(NOW - timedelta(minutes=30)), "the Overview's check is an hour old"


def test_a_check_of_one_kodi_does_not_speak_for_the_others(factory: sessionmaker[Session]) -> None:
    _servers(factory, "Den", "Loft", "Attic", jriver=True)
    _save(factory, **_ALL_WELL)
    audit = _tool(factory)
    assert audit is not None
    assert audit.summary.endswith(
        "Not checked: Kodi album covers on Loft, Attic, "
        "Kodi playlists on Loft, Kodi clean on Loft, Attic"
    )
    assert audit.unread == 5 and not audit.clear


_EVERY = ("Waiting", "Refresh", "Kodi album covers", "Kodi playlists", "Kodi clean")


@pytest.mark.parametrize(
    ("now", "open_now"),
    [
        # Each: what is on after the checks (they were for Den and JRiver), and what counts as
        # not checked then.
        ({"kodi": ("Den",), "jriver": True}, ""),
        ({"kodi": ("Den",)}, ""),  # one server less
        # A server took the place of another one: the number is the same.
        (
            {"kodi": ("Loft",), "jriver": True},
            "Waiting on Loft, Refresh on Loft, Kodi album covers, Kodi playlists, Kodi clean",
        ),
        (
            {"kodi": ("Den", "Loft"), "jriver": True},
            "Waiting on Loft, Refresh on Loft, Kodi album covers on Loft, "
            "Kodi playlists on Loft, Kodi clean on Loft",
        ),
        (
            {"kodi": ("Den",), "jriver": True, "others": ("navidrome", "jellyfin", "emby")},
            "Waiting on Jellyfin, Emby, Navidrome, Refresh on Jellyfin, Emby, Navidrome",
        ),
        (
            {"kodi": ("Den",), "others": ("navidrome",)},
            "Waiting on Navidrome, Refresh on Navidrome",
        ),
    ],
)
def test_a_check_counts_only_for_the_servers_it_was_for(
    factory: sessionmaker[Session], now: dict[str, Any], open_now: str
) -> None:
    _servers(factory, "Den", jriver=True)
    _save(factory, **_ALL_WELL)
    audit = _tool(factory)
    assert audit is not None and audit.clear
    _servers(factory, *now["kodi"], jriver=now.get("jriver", False), others=now.get("others", ()))
    audit = _tool(factory)
    assert audit is not None
    assert audit.summary.partition("Not checked: ")[2] == open_now
    assert audit.clear is (not open_now)


def test_a_server_at_a_new_address_was_not_checked_yet(factory: sessionmaker[Session]) -> None:
    _servers(factory, "Den", jriver=True)
    _save(factory, **_ALL_WELL)
    with factory.begin() as session:
        repository = UserSettingsRepository(session)
        document = repository.load().model_dump()
        document["media_server_jriver"]["url"] = "http://den-pc.test:52199"
        repository.save(UserSettings.model_validate(document))
    audit = _tool(factory)
    assert audit is not None and not audit.clear
    assert audit.summary.endswith(
        "Not checked: Waiting on JRiver, Refresh on JRiver, JRiver playlists"
    )


def test_a_check_without_a_note_of_its_servers_proves_nothing(
    factory: sessionmaker[Session],
) -> None:
    """Saved before 0.9.9, or by a window that could not add the note: also after an earlier
    check that has one."""

    _servers(factory, "Den")
    _save(factory, noted=False, **_ALL_WELL)
    audit = _tool(factory)
    assert audit is not None and audit.summary.endswith("Not checked: " + ", ".join(_EVERY))
    _save(factory, **_ALL_WELL)
    audit = _tool(factory)
    assert audit is not None and audit.clear
    _save(factory, noted=False, kodi_clean=(1, 0, "Nothing to clean"))
    audit = _tool(factory)
    assert audit is not None and audit.summary.endswith("Not checked: Kodi clean")


def test_with_several_kodis_a_check_without_a_name_is_for_none(
    factory: sessionmaker[Session],
) -> None:
    _servers(factory, "Den", "Loft")
    _save(factory, noted=False, kodi_clean=(1, 0, "Nothing to clean"))
    with factory.begin() as session:
        save_check_servers(session, "kodi_clean", NOW - timedelta(hours=2), "")
    audit = _tool(factory)
    assert audit is not None and audit.summary.endswith("Kodi clean")


def test_what_a_check_found_does_not_hide_what_was_not_checked(
    factory: sessionmaker[Session],
) -> None:
    _servers(factory, "Den")
    _save(
        factory,
        kodi_clean=(5, 41, "41 songs to remove"),
        kodi_pictures=(3, 0, "Kodi keeps no picture of this folder"),
    )
    audit = _tool(factory)
    assert audit is not None and audit.found == 41
    assert audit.summary == (
        "Kodi clean: 41 songs to remove \u00b7 "
        "Not checked: Waiting, Refresh, Kodi album covers, Kodi playlists"
    )


def test_a_folder_without_pictures_never_speaks_for_the_library(
    factory: sessionmaker[Session],
) -> None:
    _servers(factory, "Den")
    _save(factory, kodi_pictures=(3, 0, "Kodi keeps no picture of this folder"))
    audit = _tool(factory)
    assert audit is not None and audit.summary.endswith("Kodi playlists, Kodi clean")


def test_what_a_task_left_open_is_added_up(factory: sessionmaker[Session]) -> None:
    """The tool's saved check has the numbers of all its tasks, and names those with any."""

    _servers(factory, "Den", jriver=True)
    kodi, jriver = "Nothing to change \u00b7 2 not checked", "No place \u00b7 1 can't be put right"
    checks = {"kodi_playlists": (3, 0, kodi, 2, 0), "jriver_playlists": (4, 0, jriver, 0, 1)}
    _save(factory, **(_ALL_WELL | checks))
    audit = _tool(factory)
    assert audit is not None and not audit.clear
    assert (audit.found, audit.unread, audit.unsolved) == (0, 2, 1)
    assert audit.summary == f"Kodi playlists: {kodi} \u00b7 JRiver playlists: {jriver}"


def test_the_overview_s_line_is_never_taken_for_an_older_refresh(
    factory: sessionmaker[Session],
) -> None:
    unclear = waiting_summary(0, ("JRiver", "Kodi"))
    assert unclear == "Nothing waiting, no clear answer from JRiver, Kodi"
    # The page words that line too.
    for line in (unclear, "Nothing waits for the servers that answered \u00b7 1 not checked"):
        _save(factory, media_servers=(1, 0, line))
        assert set(read_task_checks(factory)) == {"media_servers"}


def test_a_refresh_of_one_folder_never_speaks_for_every_write(
    factory: sessionmaker[Session],
) -> None:
    _servers(factory, "Den")
    checks = {key: check for key, check in _ALL_WELL.items() if key != "media_servers_refresh"}
    _save(factory, **checks, **{REFRESH_PART_CHECK: (1, 0, "No write can be sent")})
    audit = _tool(factory)
    assert audit is not None and audit.summary.endswith("Not checked: Refresh")
    with factory() as session:
        assert set(read_checkup_audits(session)) == {"media_servers"}


@pytest.mark.parametrize(
    ("old", "summary", "task"),
    [
        ("media_servers", "12 receipts ready to preview", "media_servers_refresh"),
        ("media_servers", "No media server is enabled", "media_servers_refresh"),
        ("media_servers", "1 change waiting", "media_servers"),
        ("media_servers", "1,204 changes waiting", "media_servers"),
        ("kodi_library", "41 songs to remove", "kodi_clean"),
        ("kodi_library", "Clean is refused", "kodi_clean"),
        ("kodi_library", "3 cached covers", "kodi_pictures"),
        ("kodi_library", "Kodi keeps pictures of 3 files", "kodi_pictures"),
        ("jriver_playlists", "4 places", "jriver_playlists"),
    ],
)
def test_an_older_check_counts_for_its_own_task_until_the_next(
    factory: sessionmaker[Session], old: str, summary: str, task: str
) -> None:
    _save(factory, **{old: (9, 4, summary)})
    checks = read_task_checks(factory)
    assert {key: check.summary for key, check in checks.items()} == {task: summary}
    again = waiting_summary(0) if task == "media_servers" else "Checked again"
    _save(factory, **{task: (1, 0, again)})
    assert read_task_checks(factory)[task].summary == again


def _run(factory: sessionmaker[Session], operation: str, hours_ago: int) -> None:
    at = (NOW - timedelta(hours=hours_ago)).isoformat()
    row = {
        "run_id": uuid4().hex,
        "operation": operation,
        "lane": "write",
        "status": "queued",
        "transport": "desktop",
        "arguments_document": "{}",
        "progress_document": "{}",
        "segments_document": "[]",
        "segment": 1,
        "item_count": 0,
        "submitted_at": at,
        "updated_at": at,
    }
    names, values = ", ".join(row), ", ".join(f":{name}" for name in row)
    with factory.begin() as session:
        session.execute(text(f"INSERT INTO operation_runs ({names}) VALUES ({values})"), row)


def test_a_check_is_out_of_date_once_its_job_started(factory: sessionmaker[Session]) -> None:
    """After a Clean its songs wait no longer, whichever window or server started it."""

    _save(
        factory,
        kodi_clean=(5, 41, "41 songs to remove"),
        kodi_pictures=(1, 2, "Kodi keeps pictures of 2 files"),
    )
    _run(factory, "media_servers.kodi.clean", 6)
    assert set(read_task_checks(factory)) == {"kodi_clean", "kodi_pictures"}
    _run(factory, "media_servers.kodi.clean", 4)
    # The check of the pictures is newer than its last refresh.
    _run(factory, "media_servers.kodi.covers.refresh", 3)
    assert set(read_task_checks(factory)) == {"kodi_pictures"}
    audit = _tool(factory)
    assert audit is not None and audit.found == 2
    _run(factory, "media_servers.kodi.covers.refresh", 0)
    assert read_task_checks(factory) == {}
    assert "media_servers" not in read_tool_states(factory, now=NOW)


@pytest.mark.parametrize("days", [30, 7])
def test_a_used_check_does_not_come_back_when_its_job_is_deleted(
    factory: sessionmaker[Session], days: int
) -> None:
    """Activity keeps a finished job for a while only. Without it nobody knows that the 41 songs
    of that check went long ago."""

    with factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update={"operation_run_retention_days": days}))
    _save(
        factory,
        media_servers=(days * 24 + 5, 3, waiting_summary(3)),
        kodi_clean=(days * 24 + 5, 41, "41 songs to remove"),
        kodi_pictures=(days * 24 - 5, 2, "Kodi keeps pictures of 2 files"),
    )
    _run(factory, "media_servers.kodi.clean", days * 24 + 4)
    assert "kodi_clean" not in read_task_checks(factory)
    with factory.begin() as session:  # the job ends, and is deleted when its time is over
        for status in ("running", "completed"):
            session.execute(
                text("UPDATE operation_runs SET status = :status, finished_at = :at"),
                {"status": status, "at": NOW.isoformat() if status == "completed" else None},
            )
        session.execute(text("DELETE FROM operation_runs"))
    # What waits is not a check that a job uses up: it stays, with its date.
    assert set(read_task_checks(factory)) == {"media_servers", "kodi_pictures"}
    audit = _tool(factory)
    assert audit is not None and "songs to remove" not in audit.summary


def test_the_jobs_are_operations_that_exist() -> None:
    names = {item.name for item in _CAPABILITIES}
    assert {job for task in _TASKS for job in task.jobs} <= names


def test_more_than_thirty_two_checks_are_kept(factory: sessionmaker[Session]) -> None:
    """Each task has one now, so an installation with every tool passes the old limit."""

    _save(factory, **{f"tool_{number}": (1, number, "Checked") for number in range(40)})
    with factory() as session:
        assert len(ToolAuditRepository(session).load_all()) == 40

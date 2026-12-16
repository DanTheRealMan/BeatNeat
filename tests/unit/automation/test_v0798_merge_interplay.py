"""The 0.7.98 merge: part A's user-data carry beside part B's Plex outage handling, Plex database
folder and Plex health tracker.

* ``user_data_unreadable`` (Plex did not answer part A's read of a copy's user data) is, like part
  B's ``playlists_unreadable``, never remembered as a standing refusal, is named first ("Plex
  unavailable") and pauses a batch preview under ``duplicates_plex_outage`` =
  ``pause_and_resume`` while Plex does not answer;
* a bare backup file name given to ``library.duplicates.user_data.*`` is a backup in
  ``plex_database_folder`` (part B's machine-local setting); the live database's name is refused;
* part A's Plex calls (user-data reads, ratings, scrobbles, tag edits), the artwork fetch and the
  poster upload tell part B's Plex health tracker whether Plex answers.

Synthetic MPEG files, temporary databases, tiny synthetic Plex-like backups and in-process fakes.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0798a_user_data_restore import _backup, _past_removal

from beatneat.application import plex_integration
from beatneat.application.batch_planning import RefusalMemory
from beatneat.application.plex_backup_user_data import PlexBackupError, resolve_backup_path
from beatneat.application.plex_integration import PlexClient, PlexUnavailableError
from beatneat.automation.batched_operations import TRANSIENT_DUPLICATE_REFUSALS
from beatneat.automation.runs import self_paused


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _batches_preview(library: _Library) -> dict[str, Any]:
    return library.service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": [str(path) for path in library.paths], "synchronize_plex": False},
    )


def test_user_data_unreadable_is_transient_and_never_a_standing_refusal(
    library: _Library,
) -> None:
    assert sorted(TRANSIENT_DUPLICATE_REFUSALS) == ["playlists_unreadable", "user_data_unreadable"]
    library.service.update_settings({"duplicates_plex_outage": "refuse"})
    library.plex.fail_reads = True

    refused = _batches_preview(library)
    library.plex.fail_reads = False
    again = _batches_preview(library)

    assert next(iter(refused)) == "headline"
    assert refused["headline"].startswith("Plex did not answer")
    assert "user data" in refused["headline"]
    assert refused["refused_by_reason"] == {"user_data_unreadable": 1}
    assert refused["plex_unavailable"]["groups_refused"] == 1
    assert refused["batch_count"] == 0
    assert RefusalMemory(library.service.session_factory).summary() == {}
    assert again["standing_refusal_count"] == 0 and again["batch_count"] == 1
    assert "headline" not in again


def test_user_data_unreadable_pauses_the_batch_preview_while_plex_does_not_answer(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.plex.fail_reads = True
    # Plex answers the check before planning, then stops answering during the plan.
    answers = iter([True])
    monkeypatch.setattr(library.service, "plex_answers", lambda: next(answers, False))

    paused = _batches_preview(library)

    assert next(iter(paused)) == "headline"
    assert paused["headline"].startswith("Plex unavailable")
    assert paused["paused"] is True and paused["stop_reason"] == "plex_unreachable"
    assert self_paused(paused) == "plex_unreachable"
    assert paused["plex_unavailable"]["checked"] == "while planning"
    assert paused["batch_count"] == 0 and paused["confirmation_id"] is None
    assert RefusalMemory(library.service.session_factory).summary() == {}


def test_a_bare_backup_name_is_read_from_the_plex_database_folder(
    library: _Library, tmp_path: Path
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    audit = "library.duplicates.user_data.audit"

    # Without the folder a bare name is used as given (no such file here).
    with pytest.raises(PlexBackupError, match="not a file"):
        library.service.invoke(audit, {"backup_path": backup.name})

    library.service.update_settings({"plex_database_folder": str(backup.parent)})
    found = library.service.invoke(audit, {"backup_path": backup.name})
    full = library.service.invoke(audit, {"backup_path": str(backup)})

    assert found["counts"]["restorable"] == 1
    assert Path(found["backup"]["path"]) == backup.absolute()
    assert found["counts"] == full["counts"]
    with pytest.raises(PlexBackupError, match="live database"):
        library.service.invoke(audit, {"backup_path": "com.plexapp.plugins.library.db"})
    assert library.plex.writes() == []


def test_resolve_backup_path_only_completes_bare_names(tmp_path: Path) -> None:
    folder = str(tmp_path / "Databases")
    name = "com.plexapp.plugins.library.db-2026-10-28"

    assert resolve_backup_path(name, folder) == Path(folder) / name
    assert resolve_backup_path(name, None) == Path(name)
    assert resolve_backup_path(name, "  ") == Path(name)
    assert resolve_backup_path(tmp_path / name, folder) == tmp_path / name
    assert resolve_backup_path(Path("copies") / name, folder) == Path("copies") / name
    with pytest.raises(PlexBackupError, match="live database"):
        resolve_backup_path("com.plexapp.plugins.library.blobs.db", folder)


def test_every_plex_request_tells_the_health_tracker(monkeypatch: pytest.MonkeyPatch) -> None:
    heard: list[str] = []
    monkeypatch.setattr(
        plex_integration, "observe_unavailable", lambda cause, _message: heard.append(cause)
    )
    monkeypatch.setattr(plex_integration, "observe_answered", lambda: heard.append("answered"))
    state = {"down": True}

    def transport(
        _method: str, url: str, _headers: Mapping[str, str], _timeout: float, _limit: int
    ) -> bytes:
        if state["down"]:
            raise PlexUnavailableError("Plex rejected the request with HTTP 503.", cause="http_503")
        return b'{"MediaContainer": {"Metadata": []}}' if "/library/metadata/1?" in url else b""

    def upload(*_args: object) -> bytes:
        if state["down"]:
            raise PlexUnavailableError("Plex did not answer in time.", cause="timeout")
        return b""

    client = PlexClient("http://127.0.0.1:32400", transport=transport, upload_transport=upload)
    calls = (
        lambda: client.read_user_data(["1"]),
        lambda: client.rate_item("1", 8.0),
        lambda: client.scrobble_item("1"),
        lambda: client.unscrobble_item("1"),
        lambda: client.add_item_tags("1", "1", "collection", ["Road Trip"], existing=[]),
        lambda: client.remove_item_tags("1", "1", "collection", ["Road Trip"], locked=False),
        lambda: client.artwork_bytes("/library/metadata/1/thumb/2", maximum_bytes=1_000),
        lambda: client.set_item_artwork("1", b"\xff\xd8\xff", "image/jpeg"),
    )
    for call in calls:
        with pytest.raises(PlexUnavailableError):
            call()
    state["down"] = False
    for call in calls:
        call()

    assert heard == ["http_503"] * 7 + ["timeout"] + ["answered"] * 8

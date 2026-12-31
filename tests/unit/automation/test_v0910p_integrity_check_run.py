"""0.9.10: Integrity check's run takes other files than the outdated ones too.

``library.integrity_recheck.run`` checked the files an older version of the audit checked. The
merged Integrity check also takes the files never checked, a folder or the selected files. The
defaults and the old names of the counts stay (synthetic files only).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v0863_stale_verdicts import CURRENT_DAMAGE, OLD_DAMAGE, _store

from beatneat.automation import integrity_recheck_runs
from beatneat.automation.integrity_check_results import (
    checked_files,
    integrity_coverage,
    verdicts_before,
)
from beatneat.automation.integrity_recheck_runs import OPERATION, count_targets
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION


@pytest.fixture
def library(tmp_path: Path) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    names = {"Old": "One", "Fresh": "One", "New": "One", "Other New": "Two"}
    files = {
        name: track(music / "Synthetic Act" / album / f"{name}.mp3", title=name)
        for name, album in names.items()
    }
    service.add_root(music)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    _store(service, files["Old"], OLD_DAMAGE, version="media-structural-v6")
    _store(service, files["Fresh"], [], version=AUDIT_VERSION, state="pass")
    try:
        yield service, music, files
    finally:
        service.close()


def _versions(service: AutomationService, files: dict[str, Path]) -> dict[str, str | None]:
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        records = {name: repository.get_by_path(path) for name, path in files.items()}
    return {
        name: None if record is None else record.audio_integrity_version
        for name, record in records.items()
    }


def test_the_run_counts_each_choice(library: Any) -> None:
    service, music, files = library
    never = service.invoke(OPERATION, {"count_only": True, "which": "never_checked"})
    assert (never["which"], never["matching"], never["selected"]) == ("never_checked", 2, 2)
    # The old names belong to the outdated files: they would be wrong here.
    assert "outdated" not in never and "named_not_outdated" not in never
    every = service.invoke(OPERATION, {"count_only": True, "which": "all"})
    assert every["matching"] == 4
    folder = str(music / "Synthetic Act" / "One")
    below = service.invoke(OPERATION, {"count_only": True, "which": "all", "folder": folder})
    assert below["matching"] == 3
    named = service.invoke(
        OPERATION,
        {"count_only": True, "which": "all", "paths": [str(files["Fresh"]), str(music / "x")]},
    )
    assert (named["matching"], named["named_not_matching"]) == (1, 1)
    # Without the new arguments nothing changed.
    old = service.invoke(OPERATION, {"count_only": True})
    assert (old["outdated"], old["selected"], old["named_not_outdated"]) == (1, 1, 0)
    assert (old["which"], old["matching"]) == ("outdated", 1)
    assert count_targets(service.session_factory, "never_checked", folder=Path(folder)) == 1


def test_a_folder_does_not_take_its_neighbour_with_a_longer_name(library: Any) -> None:
    service, music, _files = library
    part = str(music / "Synthetic Act" / "On")
    assert (
        service.invoke(OPERATION, {"count_only": True, "which": "all", "folder": part})["matching"]
        == 0
    )


def test_never_checked_files_get_todays_verdict_and_the_others_keep_theirs(library: Any) -> None:
    service, _music, files = library
    before = {name: path.read_bytes() for name, path in files.items()}
    done = service.invoke(OPERATION, {"which": "never_checked"})
    assert (done["processed"], done["checked"]) == (2, 2)
    assert _versions(service, files) == {
        "Old": "media-structural-v6",
        "Fresh": AUDIT_VERSION,
        "New": AUDIT_VERSION,
        "Other New": AUDIT_VERSION,
    }
    assert {name: path.read_bytes() for name, path in files.items()} == before
    assert service.invoke(OPERATION, {"which": "never_checked"})["matching"] == 0


def test_continue_of_a_check_of_all_files_reads_no_file_twice(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = library
    monkeypatch.setattr(integrity_recheck_runs, "CHUNK", 1)
    started, release = threading.Event(), threading.Event()
    audited: list[str] = []
    real = integrity_recheck_runs.inspect_audio_integrity

    def observed(record: Any, **arguments: Any) -> Any:
        audited.append(record.path.name)
        if len(audited) == 2:
            started.set()
            assert release.wait(timeout=20)
        return real(record, **arguments)

    monkeypatch.setattr(integrity_recheck_runs, "inspect_audio_integrity", observed)
    service.operation_runs.background = True
    arguments = {"which": "all", "checked_before": datetime.now(UTC).isoformat()}
    run_id = str(service.submit_operation_run(OPERATION, arguments)["run_id"])
    try:
        assert started.wait(timeout=20)
        service.pause_operation_run(run_id)
    finally:
        release.set()
    assert service.get_operation_run(run_id, wait_seconds=25)["status"] == "paused"
    service.resume_operation_run(run_id)
    done = service.get_operation_run(run_id, wait_seconds=25)
    assert done["status"] == "completed", done
    assert sorted(audited) == sorted(path.name for path in files.values())
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    again = service.invoke(OPERATION, {"which": "all", "checked_before": later, "count_only": True})
    assert again["matching"] == 4


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        ({"which": "some"}, "which"),
        ({"checked_before": "2026-11-01T08:00:00"}, "time zone"),
        ({"checked_before": "yesterday"}, "ISO"),
    ],
)
def test_a_wrong_choice_is_refused_before_any_file_is_read(
    library: Any, arguments: dict[str, Any], words: str
) -> None:
    service, _music, files = library
    with pytest.raises(ValueError, match=words):
        service.invoke(OPERATION, arguments)
    assert _versions(service, files)["New"] is None


def test_the_progress_says_again_only_for_files_checked_before(library: Any) -> None:
    service, _music, _files = library
    said: list[str] = []

    def heard(_done: int, _total: int, text: str) -> None:
        said.append(text)

    service.recheck_outdated_integrity(which="never_checked", progress=heard)
    service.recheck_outdated_integrity(progress=heard)
    begins = [text for text in said if text.startswith("Checking")]
    assert begins == [
        "Checking 2 file(s) with today's integrity check.",
        "Checking 1 file(s) again with today's integrity check.",
    ]


def test_the_run_names_the_files_it_could_not_check(library: Any) -> None:
    service, _music, files = library
    files["New"].write_bytes(files["New"].read_bytes() + b"\0")
    done = service.invoke(OPERATION, {"which": "never_checked"})
    assert done["by_outcome"]["changed_since_scan"] == 1
    assert done["not_checked"] == [{"path": str(files["New"]), "reason": "changed_since_scan"}]
    assert _versions(service, files)["New"] is None


@pytest.mark.parametrize("which", ["outdated", "never_checked", "all"])
def test_a_file_the_scan_could_not_read_belongs_to_every_choice(library: Any, which: str) -> None:
    """Those are the most damaged ones. Before, the run left them out and named none of them."""

    service, _music, files = library
    broken = files["Old" if which == "outdated" else "New"]
    with service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET status = 'error' WHERE filename = :name"),
            {"name": broken.name},
        )
    counted = {"outdated": 1, "never_checked": 2, "all": 4}[which]
    assert service.invoke(OPERATION, {"which": which, "count_only": True})["matching"] == counted
    done = service.invoke(OPERATION, {"which": which})
    assert done["selected"] == done["checked"] == counted and done["not_checked"] == []
    name = next(name for name, path in files.items() if path == broken)
    assert _versions(service, files)[name] == AUDIT_VERSION


def test_every_file_of_the_choice_is_counted_once(library: Any) -> None:
    """Checked now, checked before the pause, or left out with a reason: together all of them."""

    service, music, files = library
    started = datetime.now(UTC)
    service.invoke(OPERATION, {"paths": [str(files["Old"])], "which": "all"})
    files["New"].write_bytes(files["New"].read_bytes() + b"\0")
    files["Other New"].unlink()
    unknown = music / "Not Scanned.mp3"
    done = service.invoke(
        OPERATION,
        {
            "which": "all",
            "paths": [str(path) for path in (*files.values(), unknown)],
            "checked_before": started.isoformat(),
        },
    )
    assert done["already_checked"] == 1 and done["checked"] == 1
    assert {item["path"]: item["reason"] for item in done["not_checked"]} == {
        str(files["New"]): "changed_since_scan",
        str(files["Other New"]): "missing",
        str(unknown): "not_in_library",
    }


# ---- what the page reads -------------------------------------------------------------------------


def test_the_coverage_counts_the_library_once(library: Any) -> None:
    service, _music, _files = library
    coverage = integrity_coverage(service.session_factory)
    assert (coverage.tracks, coverage.checked, coverage.outdated) == (4, 2, 1)
    assert coverage.never_checked == 2


def test_the_results_say_what_was_known_before_and_what_today_says(library: Any) -> None:
    service, music, files = library
    factory = service.session_factory
    before = verdicts_before(factory, "all")
    with factory() as session:
        repository = InventoryRepository(session)
        ids = {name: repository.get_by_path(path).id for name, path in files.items()}  # type: ignore[union-attr]
    # A file never checked has no earlier verdict, and what an older version said is marked.
    assert set(before) == {ids["Old"], ids["Fresh"]}
    assert before[ids["Old"]].older and before[ids["Old"]].read().damaged
    assert not before[ids["Fresh"]].older and before[ids["Fresh"]].findings == ""
    assert verdicts_before(factory, "never_checked") == {}
    assert set(verdicts_before(factory, "all", paths=[files["Fresh"]])) == {ids["Fresh"]}

    started = datetime.now(UTC)
    service.invoke(OPERATION, {"which": "outdated"})
    done = checked_files(factory, started)
    assert [item.record_id for item in done.files] == [ids["Old"]]
    assert done.total == 1 and not done.files[0].today.older
    _store(service, files["Fresh"], CURRENT_DAMAGE, version=AUDIT_VERSION, checked_at=started)
    # The worst comes first; the counts hold every file, the list only what fits.
    listed = checked_files(factory, started, limit=1)
    assert [item.kind for item in listed.files] == ["damaged"] and listed.total == 2
    assert checked_files(factory, started, folder=music / "Synthetic Act" / "Two").total == 0
    assert checked_files(factory, started, paths=[files["Old"]]).total == 1

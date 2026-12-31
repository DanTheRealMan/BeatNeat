"""0.8.63: the app stops trusting saved integrity verdicts from older audit versions.

A read-only look at files marked as damaged found saved findings from older audits
(media-structural-v4 and v6) that today's audit judges correctly. Apply already judged such a
verdict again; these tests cover the rest of the app (synthetic files and names only):

* one notion of a current verdict (``domain/audit_currency``): an outdated verdict is shown as
  "Checked by an older version: check again", never Damaged, and counts apart from current
  damage in the Library filters, Tools and Home's count;
* bulk planners treat it as unknown: the shared read judges an outdated damage verdict again
  in memory (read-only, nothing saved), and asks for a check where it cannot;
* the "check these again" job (``library.integrity_recheck.run``): an operation run that
  pauses and continues, saves today's verdicts and never writes a media file.
"""

from __future__ import annotations

import hashlib
import json
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.cover_facts_support import track

from beatneat.application import tool_states
from beatneat.application.write_readiness import (
    RECHECK_OPERATION,
    damaged_source_refusal,
    record_integrity,
    stored_integrity,
    write_refusal,
)
from beatneat.automation import integrity_recheck_runs
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.integrity_recheck_runs import OPERATION, count_outdated
from beatneat.automation.runs import spec_of
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION, OUTDATED_STATE
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.domain.source_damage import OUTDATED_LABEL, SOURCE_INTEGRITY_LABELS
from beatneat.ui.inventory_table_model import audio_integrity_tooltip

# What an audit older than media-structural-v9 saved for audio it could not place: "No MPEG
# audio header found near the start" (today's audit reads these synthetic files as audio).
OLD_DAMAGE = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]
# A current damage verdict (today's version), for the files that stay damaged.
CURRENT_DAMAGE = [
    {
        "code": "parser_failed",
        "severity": "fail",
        "summary": "The audio parser could not read the file.",
    }
]


@pytest.fixture
def library(tmp_path: Path) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        name: track(music / "Synthetic Act" / f"{index:02d} {name}.mp3", title=name)
        for index, name in enumerate(("Old One", "Old Two", "Old Three", "Damaged", "Fresh"), 1)
    }
    service.add_root(music)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    for name in ("Old One", "Old Two", "Old Three"):
        _store(service, files[name], OLD_DAMAGE, version="media-structural-v6")
    _store(service, files["Damaged"], CURRENT_DAMAGE, version=AUDIT_VERSION)
    _store(service, files["Fresh"], [], version=AUDIT_VERSION, state="pass")
    try:
        yield service, music, files
    finally:
        service.close()


def _store(
    service: AutomationService,
    path: Path,
    findings: list[dict[str, str]],
    *,
    version: str,
    state: str = "fail",
    checked_at: datetime = datetime(2026, 11, 1, tzinfo=UTC),
) -> None:
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state=state,
            summary=f"{state.title()} · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings, separators=(",", ":"), sort_keys=True),
            audit_version=version,
            checked_at=checked_at,
        )


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _names(service: AutomationService, pipeline: str) -> set[str]:
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        found = repository.list_page(
            limit=100,
            offset=0,
            inventory_filter=InventoryFilter(pipeline=pipeline),  # type: ignore[arg-type]
        )
        assert repository.count(
            inventory_filter=InventoryFilter(pipeline=pipeline)  # type: ignore[arg-type]
        ) == len(found)
    return {Path(record.filename).stem.split(" ", 1)[1] for record in found}


def _digests(files: dict[str, Path]) -> dict[str, str]:
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}


# ---- the badge ----------------------------------------------------------------------------------


def test_an_outdated_verdict_is_shown_as_checked_by_an_older_version_never_damaged(
    library: Any,
) -> None:
    service, _music, files = library
    old = _record(service, files["Old One"])
    assert old.audio_integrity_state == "fail"  # the saved row is untouched
    assert old.integrity_class == "outdated"
    assert not old.damaged_source and old.damage_summary is None and old.damage_findings == ()
    assert SOURCE_INTEGRITY_LABELS["outdated"] == OUTDATED_LABEL
    assert OUTDATED_LABEL == "Checked by an older version: check again"
    tooltip = audio_integrity_tooltip(old)
    assert tooltip.startswith(OUTDATED_LABEL)
    assert "check it again" in tooltip.casefold()
    assert "No MPEG audio header found near the start" in tooltip  # what the older audit said
    assert "Damaged" not in tooltip
    damaged = _record(service, files["Damaged"])
    assert damaged.integrity_class == "damaged" and damaged.damaged_source
    assert _record(service, files["Fresh"]).integrity_class == "pass"


# ---- the filter and the counts --------------------------------------------------------------


def test_the_library_filters_count_outdated_verdicts_apart_from_current_damage(
    library: Any,
) -> None:
    service, _music, _files = library
    assert _names(service, "damaged_source") == {"Damaged"}
    assert _names(service, "integrity_fail") == {"Damaged"}
    assert _names(service, "integrity_outdated") == {"Old One", "Old Two", "Old Three"}
    listed = service.invoke(
        "library.inventory.list", {"pipeline": "integrity_outdated", "limit": 10}
    )
    assert {item["integrity_class"] for item in listed["items"]} == {"outdated"}
    assert not any(item["damaged_source"] for item in listed["items"])
    # The Library's Damaged need is today's damage only.
    with service.session_factory() as session:
        need = InventoryRepository(session).count(
            inventory_filter=InventoryFilter(browse=LibraryBrowse(need="damaged"))
        )
    assert need == 1


def test_tools_and_home_count_outdated_verdicts_apart(library: Any) -> None:
    service, _music, files = library
    assert count_outdated(service.session_factory) == 3
    states = tool_states.read_tool_states(service.session_factory)
    # 0.9.10: one tool, Integrity check. Damage comes first, then the outdated verdicts.
    assert states["integrity"].text == "1 damaged"
    assert "integrity_recheck" not in states
    _store(service, files["Damaged"], [], version=AUDIT_VERSION, state="pass")
    recheck = tool_states.read_tool_states(service.session_factory)["integrity"]
    assert recheck.state == "ready" and recheck.text == "3 to check again"
    assert "older version of the integrity check" in recheck.tooltip


# ---- decisions treat an outdated verdict as unknown ---------------------------------------------


def test_the_shared_read_judges_an_outdated_damage_verdict_again_in_memory(
    library: Any,
) -> None:
    service, _music, files = library
    ids = {name: _record(service, path).id for name, path in files.items()}
    before = _digests(files)
    found = stored_integrity(service.session_factory, ids.values())
    state, findings = found[ids["Old One"]]
    # Today's verdict, judged from the bytes: the synthetic file is audio, not damaged.
    assert state in {"pass", "attention"}
    assert "mpeg_header_missing" not in str(findings)
    assert damaged_source_refusal(state, findings) is None
    assert found[ids["Damaged"]][0] == "fail"
    assert damaged_source_refusal(*found[ids["Damaged"]]).reason == "damaged_source"  # type: ignore[union-attr]
    # Read-only: nothing saved, no file touched.
    saved = _record(service, files["Old One"])
    assert saved.audio_integrity_version == "media-structural-v6"
    assert "mpeg_header_missing" in str(saved.audio_integrity_findings)
    assert _digests(files) == before

    # Past the bound the verdict stays unknown, and a write asks for a check first.
    bounded = stored_integrity(service.session_factory, ids.values(), recheck_limit=0)
    assert bounded[ids["Old One"]][0] == OUTDATED_STATE
    refusal = write_refusal(
        files["Old One"],
        integrity_state=bounded[ids["Old One"]][0],
        integrity_findings=bounded[ids["Old One"]][1],
    )
    assert refusal is not None and refusal.reason == "integrity_outdated"
    assert refusal.message.startswith(OUTDATED_LABEL)
    assert "Damaged source" not in refusal.message
    assert refusal.next_step == {
        "operation": RECHECK_OPERATION,
        "arguments": {"paths": [str(files["Old One"])]},
    }
    # An outdated pass is unknown, never a refusal.
    _store(service, files["Fresh"], [], version="media-structural-v3", state="pass")
    fresh = stored_integrity(service.session_factory, [ids["Fresh"]], recheck_limit=0)
    assert fresh[ids["Fresh"]][0] == OUTDATED_STATE
    assert damaged_source_refusal(*fresh[ids["Fresh"]]) is None


def test_a_single_write_judges_one_outdated_verdict_again(library: Any) -> None:
    service, _music, files = library
    state, findings = record_integrity(_record(service, files["Old Two"]))
    assert state in {"pass", "attention"} and "mpeg_header_missing" not in str(findings)
    assert record_integrity(_record(service, files["Damaged"]))[0] == "fail"
    assert _record(service, files["Old Two"]).audio_integrity_version == "media-structural-v6"


def test_the_artist_unify_planner_plans_an_outdated_damaged_file_instead_of_refusing_it(
    tmp_path: Path,
) -> None:
    """A bulk planner (artist names unify, over the shared read) leaves a file out only for
    today's damage; an older audit's "damaged" is judged again in memory and planned."""

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    spellings = ("Juniper Vale", "Juniper Vale", "Juniper Vale", "JUNIPER VALE", "JUNIPER VALE")
    # Valid MPEG audio today's audit reads (cover_facts_support.track).
    paths = [
        track(
            music / "JV" / f"{index} Song {index}.mp3",
            title=f"Song {index}",
            artist=artist,
            album_artist=artist,
            album="Glasshouse",
        )
        for index, artist in enumerate(spellings)
    ]
    (tmp_path / "backups").mkdir()
    with closing(service):
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings({"backup_directory": str(tmp_path / "backups")})
        outdated, damaged = paths[3], paths[4]
        _store(service, outdated, OLD_DAMAGE, version="media-structural-v4")
        _store(service, damaged, CURRENT_DAMAGE, version=AUDIT_VERSION)
        originals = {path: path.read_bytes() for path in paths}
        invalidate_artist_name_model_cache()
        preview = service.preview_artist_name_unify(identity_ids=["k:junipervale"])

        refused = {Path(item["path"]).name: item for item in preview["refused"]}
        assert set(refused) == {damaged.name}, refused
        assert refused[damaged.name]["reason"] == "damaged_source"
        assert preview["refused_by_reason"] == {"damaged_source": 1}
        planned = {Path(item["path"]).name for item in preview["files"]}
        assert outdated.name in planned and damaged.name not in planned
        # The preview judged the outdated verdict in memory: nothing saved, nothing written.
        saved = _record(service, outdated)
        assert saved.audio_integrity_version == "media-structural-v4"
        assert saved.integrity_class == "outdated"
        assert {path: path.read_bytes() for path in paths} == originals


# ---- the "check these again" job ----------------------------------------------------------------


def test_the_job_is_an_operation_run_that_counts_first(library: Any) -> None:
    service, _music, _files = library
    names = {item["name"] for item in service.capabilities()["operations"]}
    assert OPERATION in names
    spec = spec_of(OPERATION)
    assert spec.stop == "between_items" and spec.resume == "all" and spec.hooks == "items"
    counted = service.invoke(OPERATION, {"count_only": True})
    assert counted["read_only"] and counted["outdated"] == 3 and counted["selected"] == 3
    assert counted["media_changed"] is False


def test_the_job_pauses_continues_and_changes_only_the_saved_findings(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _music, files = library
    monkeypatch.setattr(integrity_recheck_runs, "CHUNK", 1)
    before = _digests(files)
    started = threading.Event()
    release = threading.Event()
    audited: list[str] = []
    real = integrity_recheck_runs.inspect_audio_integrity

    def observed(record: Any, **arguments: Any) -> Any:
        audited.append(record.path.name)
        if len(audited) == 2:
            # Pause while the second file is being read.
            started.set()
            assert release.wait(timeout=20)
        return real(record, **arguments)

    monkeypatch.setattr(integrity_recheck_runs, "inspect_audio_integrity", observed)
    service.operation_runs.background = True
    run_id = str(service.submit_operation_run(OPERATION, {})["run_id"])
    try:
        assert started.wait(timeout=20)
        service.pause_operation_run(run_id)
    finally:
        release.set()
    paused = service.get_operation_run(run_id, wait_seconds=25)
    assert paused["status"] == "paused", paused
    left = count_outdated(service.session_factory)
    assert 1 <= left < 3
    assert paused["controls"]["resume"]

    service.resume_operation_run(run_id)
    done = service.get_operation_run(run_id, wait_seconds=25)
    assert done["status"] == "completed", done
    assert count_outdated(service.session_factory) == 0
    for name in ("Old One", "Old Two", "Old Three"):
        record = _record(service, files[name])
        assert record.audio_integrity_version == AUDIT_VERSION
        assert record.integrity_class in {"pass", "attention"}
        assert "mpeg_header_missing" not in str(record.audio_integrity_findings)
    # Every file was read once (the paused one again by Continue at most), none was written.
    assert set(audited) == {files[name].name for name in ("Old One", "Old Two", "Old Three")}
    assert _digests(files) == before
    # Today's damage is not "checked again": it was never outdated.
    assert _record(service, files["Damaged"]).integrity_class == "damaged"
    assert service.invoke(OPERATION, {"count_only": True})["selected"] == 0

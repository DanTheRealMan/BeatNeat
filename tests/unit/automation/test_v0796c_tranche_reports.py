"""0.7.96 part C: the tranche reports of the group-processing analysis's Tier 3.

- F6: ``library.tranche.preview`` lists the other unfinished jobs naming the same tracks, and a
  file the freeze skips names the journaled write (and its tranche) that changed it;
- A5: tranche items carry ``depends_on`` / ``question`` / ``decided_by`` (and the rules their
  notes cite), and ``library.ruling_impact.preview`` lists the decided rows a changed setting,
  question or deciding copy affects, with a follow-up document (0.8.36: rules by name and setting
  key, never by code);
- A4: ``library.tranche.accuracy`` compares a tranche's decisions with a Full Auto plan made
  before the review, in the analysis's categories.

The synthetic UAT seed (three researched copies of one track), fakes for artwork, Plex and
providers, a temporary database.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

from beatneat.application import tool_accuracy
from beatneat.automation import ruling_dependencies
from beatneat.config import UserSettings


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    opened = Library(tmp_path, monkeypatch, "v0796c")
    try:
        opened.service.update_settings({"tranche_pilot_size": 0})
        yield opened
    finally:
        opened.close()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _by_index(document: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["index"]): item for item in document["items"]}


# ---- F6 ----------------------------------------------------------------------------------------


def test_the_preview_warns_of_another_unfinished_job_naming_the_same_track(
    library: Library,
) -> None:
    library.service.update_settings({"tranche_pilot_size": 1})
    first = library.run(library.items(), name="group-36 rest", stop_after_pilot=True)
    assert first["status"] == "paused"

    second = library.service.preview_tranche(
        [{"path": str(library.paths[2]), "decision": "keep", "note": "Comedy follow-up."}],
        name="comedy follow-up",
    )

    assert second["problems"] == [] and second["confirmation_id"]  # a warning only
    (overlap,) = second["overlaps"]
    assert overlap["tranche_id"] == first["tranche_id"]
    assert overlap["name"] == "group-36 rest" and overlap["status"] == "paused"
    assert overlap["count"] == 1 and overlap["paths"] == [str(library.paths[2])]
    assert second["overlap_count"] == 1
    assert "group-36 rest" in second["overlap_warning"]
    # A finished job is no overlap; neither is the same document's own job.
    finished = library.service.execute_tranche(tranche_id=first["tranche_id"])
    assert finished["status"] == "completed"
    again = library.service.preview_tranche(
        [{"path": str(library.paths[2]), "decision": "keep", "note": "Comedy follow-up."}],
        name="comedy follow-up",
    )
    assert again["overlaps"] == [] and again["overlap_warning"] is None


def test_the_freeze_names_the_journaled_write_that_changed_a_frozen_file(
    library: Library,
) -> None:
    reviewed = _sha(library.paths[0])
    written = library.run(
        [
            {
                "path": str(library.paths[0]),
                "decision": "candidate",
                "release_id": RELEASE,
                "note": "Written first by the comedy follow-up.",
            }
        ],
        name="comedy follow-up",
    )
    assert written["status"] == "completed"
    (item,) = written["items"]
    operation = item["detail"]["full_auto"]["metadata_operation_id"]
    assert _sha(Path(item["current_path"])) != reviewed

    later = library.run(
        [
            {
                "path": str(library.paths[0]),
                "decision": "keep",
                "note": "Reviewed earlier.",
                "sha256": reviewed,
            }
        ],
        name="group-36 rest",
    )

    (skipped,) = later["items"]
    assert skipped["outcome"] == "source_changed_since_review"
    changed = skipped["detail"]["changed_by"]
    assert changed["operation_id"] == operation and changed["kind"] == "metadata"
    assert changed["tranche"]["name"] == "comedy follow-up"
    assert "comedy follow-up" in changed["message"]


# ---- A5 ----------------------------------------------------------------------------------------


def test_dependencies_are_normalized_with_the_value_decided_under() -> None:
    settings = UserSettings()

    found = ruling_dependencies.normalize(
        {
            "depends_on": ["album_choice_edition_recording", "(cg)", "Q7"],
            "question": "group-39 Q12",
        },
        note="Coconut: the release's billing (cg), not Plex's; (Nilsson, 3:52).",
        settings=settings,
        resolve=lambda _path: None,
    )

    assert {
        "setting": "album_choice_edition_recording",
        "value": "recording_first_release",
    } in found
    # A legacy code (an older document, a reviewer's note) resolves to its setting; the entry
    # names the rule, never the code (0.8.36).
    assert {
        "setting": "artist_name_release_billing",
        "value": "release_credit",
        "rule": "Act billed shorter than Plex",
    } in found
    assert all("ruling" not in entry for entry in found)
    assert {"question": "Q7"} in found and {"question": "group-39 Q12"} in found
    # The note's (cg) is the same dependency as the explicit one: listed once.
    assert sum(entry.get("setting") == "artist_name_release_billing" for entry in found) == 1
    with pytest.raises(ValueError, match="depends_on") as refused:
        ruling_dependencies.normalize(
            {"depends_on": "Q7"}, note=None, settings=settings, resolve=lambda _path: None
        )
    assert "(ch)" not in str(refused.value) and "ruling" not in str(refused.value)
    with pytest.raises(ValueError, match="decided_by"):
        ruling_dependencies.normalize(
            {"decided_by": "C:/nowhere.mp3"},
            note=None,
            settings=settings,
            resolve=lambda _path: None,
        )


def test_the_ruling_impact_lists_the_rows_a_changed_ruling_affects(library: Library) -> None:
    items = [
        {
            "path": str(library.paths[0]),
            "decision": "candidate",
            "release_id": RELEASE,
            "note": "The first release under ruling (ch).",
            "depends_on": ["Q7"],
        },
        {
            "path": str(library.paths[1]),
            "decision": "keep",
            "note": "Kept: the copy the contradictions audit's deciding copy decided.",
            "decided_by": str(library.paths[0]),
        },
        {"path": str(library.paths[2]), "decision": "keep", "note": "No dependency."},
    ]
    done = library.run(items, name="group-39 rest")
    assert done["status"] == "completed"
    service = library.service

    unchanged = service.preview_ruling_impact(setting="album_choice_edition_recording")
    assert unchanged["count"] == 0  # the saved value is the one decided under

    # 0.8.36: the setting names the rule (no ruling argument); the note's (ch) was recorded as
    # its setting.
    changed = service.preview_ruling_impact(
        setting="album_choice_edition_recording", value="ruled_edition", value_given=True
    )
    (row,) = changed["rows"]
    assert row["index"] == 0 and row["tranche_name"] == "group-39 rest"
    assert row["reasons"] == [
        'album_choice_edition_recording is now "ruled_edition"; the row was decided under '
        '"recording_first_release"'
    ]
    assert "ruling" not in changed["subject"]
    (follow_up,) = changed["follow_up"]["items"]
    assert follow_up["decision"] == "candidate" and follow_up["release_id"] == RELEASE
    assert follow_up["note"].startswith("Re-decide (album_choice_edition_recording=")
    assert follow_up["depends_on"] == ["Q7", "album_choice_edition_recording"]
    # The stored item names the rule, never its code.
    stored = service.get_tranche(done["tranche_id"])["items"][0]["decided"]
    assert {
        "setting": "album_choice_edition_recording",
        "value": "recording_first_release",
        "rule": "Ruled edition with another recording",
    } in stored["depends_on"]
    # The follow-up document previews as a tranche (with the dependencies it carries).
    preview = service.preview_tranche(changed["follow_up"]["items"], name="ruling impact")
    assert preview["problems"] == []

    question = service.preview_ruling_impact(question="q7")
    assert [row["index"] for row in question["rows"]] == [0]
    deciding = service.preview_ruling_impact(decided_by=Path(done["items"][0]["current_path"]))
    assert [row["index"] for row in deciding["rows"]] == [1]
    with pytest.raises(ValueError, match="one of"):
        service.preview_ruling_impact()
    with pytest.raises(ValueError, match="Unknown setting"):
        service.preview_ruling_impact(setting="(ch)")


# ---- A4 ----------------------------------------------------------------------------------------


def test_the_categories_follow_the_analysis() -> None:
    lead = {
        "route": "full",
        "candidate": {
            "id": "c1",
            "artist": "Paul Carrack",
            "album": "One Good Reason",
            "date": "1987",
            "release": {"provider_release_id": "r1"},
        },
        "fields": {"write": {"album": {"current": "Hits", "planned": "One Good Reason"}}},
        "album_artist": "Paul Carrack",
        "hold": None,
        "settle": None,
    }
    rows = [
        {"index": 0, "decision": "automatic", "chosen": {}, "plan": lead},
        {
            "index": 1,
            "decision": "values",
            "chosen": {
                "album": "One Good Reason",
                "date": "1987-11-01",
                "album_artist": "Paul Carrack",
            },
            "note": "As decided for group 37 (its written twin's date).",
            "plan": lead,
        },
        {"index": 2, "decision": "candidate", "chosen": {"release_id": "r1"}, "plan": lead},
        {"index": 3, "decision": "keep", "chosen": {}, "plan": lead},
        {"index": 4, "decision": "hold", "chosen": {}, "plan": {**lead, "hold": {"outcome": "x"}}},
        {"index": 5, "decision": "values", "chosen": {"album": "A"}, "plan": None},
    ]

    report = tool_accuracy.compare(rows)

    assert report["eligible_count"] == 3 and report["tool_alone_right_count"] == 2
    assert report["tool_alone_share"] == pytest.approx(0.6667, abs=0.001)
    assert report["categories"] == {"date_precision": 1, "plan_wrote_reviewer_kept": 1}
    assert report["note_tags"] == {"date_precision:prior_decision": 1}
    assert report["unmatched_count"] == 1
    assert report["baseline"]["share"] == 0.461


def test_the_tranche_accuracy_compares_a_plan_made_before_the_review(library: Library) -> None:
    plan = library.service.plan_full_auto(list(library.paths))
    done = library.run(library.items(), name="group-40 rest")
    assert done["status"] == "completed"

    report = library.service.tranche_accuracy(done["tranche_id"], plan=plan)

    assert report["plan_source"] == "inline" and report["plan_count"] == 3
    assert report["compared_count"] == 3 and report["unmatched_count"] == 0
    assert report["by_decision"] == {"automatic": 1, "candidate": 1, "keep": 1}
    assert report["eligible_count"] == 2
    assert report["media_changed"] is False and report["database_changed"] is False
    with pytest.raises(ValueError, match="Choose either the plan or its operation run"):
        library.service.tranche_accuracy(done["tranche_id"])

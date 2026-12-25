"""0.9.9: what each group of a genre plan holds, and one group's page of a kept plan.

Only the desktop's Genres page asks for them; the operations for programs stay as they are."""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.automation.test_v08xp2_genre_repair import _copy, library  # noqa: F401

from beatneat.application import genre_repair
from beatneat.automation.genre_repair_operations import MAX_PAGE, SAMPLE_PER_SOURCE


def _row(reason: str, current: str, values: list[str], **more: Any) -> dict[str, Any]:
    return {
        "reason": reason,
        "current": current,
        "current_genres": [current] if current else [],
        "values": values,
        "proposed": values[0] if values else None,
        "source": "musicbrainz",
        "held": None,
        "size_bytes": 10,
        **more,
    }


def test_groups_count_files_bytes_sources_and_the_commonest_changes() -> None:
    rows = [
        _row("junk", "Other", ["Folk"]),
        _row("junk", "Unknown", ["Jazz"], source="backups"),
        _row("junk", "Unknown", ["Jazz"]),
        _row("missing", "", ["Soul"]),
    ]
    found = genre_repair.groups(rows)
    assert list(found) == ["junk", "missing"]
    junk = found["junk"]
    assert (junk["files"], junk["bytes"]) == (3, 30)
    assert junk["sources"] == {"musicbrainz": 2, "backups": 1}
    assert junk["examples"][0] == {"current": ["Unknown"], "values": ["Jazz"], "files": 2}
    assert found["missing"]["examples"] == [{"current": [], "values": ["Soul"], "files": 1}]
    assert genre_repair.groups([]) == {}


def test_a_group_keeps_a_few_examples_only() -> None:
    rows = [_row("junk", f"Junk {number}", ["Rock"]) for number in range(20)]
    assert len(genre_repair.groups(rows)["junk"]["examples"]) == genre_repair.GROUP_EXAMPLES


def test_rows_a_preview_leaves_out_are_one_group_with_their_reasons() -> None:
    rows = [
        _row("junk", "Other", []),
        _row("refused", "80's", ["80's"], proposed=None, held="refused"),
        _row("list", "Rock/Pop", ["Rock", "Pop"], held="genre_rules"),
        _row("junk", "Other", ["Folk"]),
    ]
    found = genre_repair.groups(rows)
    assert found["left_alone"]["held"] == {"no_source": 1, "refused": 1, "genre_rules": 1}
    assert found["left_alone"]["examples"] == [] and found["left_alone"]["sources"] == {}
    assert found["junk"]["files"] == 1
    total, page = genre_repair.page(rows, group="left_alone", limit=2)
    assert total == 3 and page == rows[:2]
    assert genre_repair.page(rows, group="junk") == (1, [rows[3]])


def test_a_groups_number_is_what_the_preview_takes(library: Any) -> None:  # noqa: F811
    seeded, service = library
    _copy(service, seeded, "Merged", "Rock Music")
    _copy(service, seeded, "Lonely", "BadMusic", identify=False)
    plan = service.plan_genre_repair(groups=True)
    for key, group in plan["groups"].items():
        page = service.plan_genre_repair(plan_id=plan["plan_id"], group=key, limit=MAX_PAGE)
        assert page["rows_total"] == group["files"] == len(page["rows"])
        assert page["recovery"] is None  # the recovery folder is measured once, by the check
        if key == "left_alone":
            continue
        preview = service.preview_genre_repair(plan_id=plan["plan_id"], reasons=[key])
        assert preview["file_count"] == group["files"]
    assert "groups" not in service.plan_genre_repair()
    with pytest.raises(ValueError, match="Name the plan"):
        service.plan_genre_repair(group="junk")


def test_a_question_about_what_nothing_can_undo_names_every_file(library: Any) -> None:  # noqa: F811
    seeded, service = library
    for index in range(SAMPLE_PER_SOURCE + 3):
        _copy(service, seeded, f"Merged {index}", "Rock Music")
    plan_id = service.plan_genre_repair()["plan_id"]
    few = service.preview_genre_repair(plan_id=plan_id, reasons=["merge"])
    every = service.preview_genre_repair(plan_id=plan_id, reasons=["merge"], every_row=True)
    assert len(few["samples"]["merge"]) == SAMPLE_PER_SOURCE
    assert len(every["samples"]["merge"]) == every["file_count"] == SAMPLE_PER_SOURCE + 3
    assert every["confirmation_id"] == few["confirmation_id"]


def test_programs_do_not_get_the_desktops_arguments() -> None:
    from beatneat.automation.api import GenreRepairPlanRequest, GenreRepairPreviewRequest

    assert not {"groups", "group"} & set(GenreRepairPlanRequest.model_fields)
    assert "every_row" not in GenreRepairPreviewRequest.model_fields


def test_a_group_says_what_each_source_holds() -> None:
    """The page can show and repair the tracks of one source."""

    rows = [
        _row("junk", "Unknown", ["Jazz"], source="backups"),
        _row("junk", "Unknown", ["Jazz"]),
        _row("junk", "Other", ["Folk"]),
        _row("junk", "Other", ["Folk"]),
        _row("junk", "Other", []),
    ]
    found = genre_repair.groups(rows)
    parts = found["junk"]["by_source"]
    assert {name: (part["files"], part["bytes"]) for name, part in parts.items()} == {
        "backups": (1, 10),
        "musicbrainz": (3, 30),
    }
    assert parts["musicbrainz"]["examples"] == [
        {"current": ["Other"], "values": ["Folk"], "files": 2},
        {"current": ["Unknown"], "values": ["Jazz"], "files": 1},
    ]
    assert found["left_alone"]["by_source"] == {}


def test_other_groups_and_an_undone_group_are_previewed_from_the_same_check(
    library: Any,  # noqa: F811
) -> None:
    """A repair of one group leaves the plan good for the others, and after its Undo for the
    group itself: the preview reads every track again."""

    seeded, service = library
    _copy(service, seeded, "Merged", "Rock Music")
    _copy(service, seeded, "Listed", "Rock/Pop/Soul")
    plan = service.plan_genre_repair(groups=True)
    keys = [key for key in plan["groups"] if key != "left_alone"]
    assert len(keys) > 1

    def preview(key: str) -> dict[str, Any]:
        found: dict[str, Any] = service.preview_genre_repair(plan_id=plan["plan_id"], reasons=[key])
        return found

    first, *others = keys
    wanted = {key: preview(key)["file_count"] for key in keys}
    done = service.execute_genre_repair(
        confirmation_id=preview(first)["confirmation_id"], synchronize_plex=False
    )
    assert done["written"] == wanted[first] and preview(first)["changed_since_plan"]
    assert {key: preview(key)["file_count"] for key in others} == {
        key: wanted[key] for key in others
    }
    for operation in reversed(done["undo"]["operation_ids"]):
        service.undo_genre_repair(operation)
    assert preview(first)["file_count"] == wanted[first]
    assert not preview(first)["changed_since_plan"]


def test_a_check_works_out_the_key_of_a_name_once() -> None:
    """It asks for the same few hundred names for every track."""

    from beatneat.domain.genre_text import genre_key
    from beatneat.domain.genre_vocabulary import GenreMerges

    merges = GenreMerges.parse(["Rock Music=Rock", "Rock/Pop=Pop Rock"])
    genre_key.cache_clear()
    first = merges.wholes()
    asked = genre_key.cache_info().misses
    assert first == {"rock music", "rock", "rock/pop", "pop rock"}
    assert merges.wholes() == first and genre_key.cache_info().misses == asked
    assert genre_key("  ROCK \u00a0 Music ") == "rock music"

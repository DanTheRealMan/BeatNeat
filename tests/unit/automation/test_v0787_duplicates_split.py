"""0.7.87: a planned duplicates removal splits a component larger than one batch.

Example: the plan of 83,149 files set one component of 51,133 files aside as
``oversized`` (``component_too_large``) without a word in its summary. Here a compilation in a
mixed folder links two albums that each have a copy in another folder: one component of 24
files, with the batch limit lowered to 14 files. It is split along whole albums (no album is
split), the group that spans the two batches is reported, and ``oversized_summary`` and
``attention`` say so with their counts, in the preview and in the run's result. With
``duplicates_batch_split_groups`` ``refuse`` (the default) that group's files are held in both
batches (never grouped, kept or removed); with ``plan_parts`` each batch plans its part.
Synthetic MP3 files (real MPEG frames) and temporary databases only.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _network,
    _scan,
    library,
)
from tests.unit.automation.test_v0766_duplicate_whole_albums import TITLES, _album, _track

from beatneat.automation import batched_operations
from beatneat.automation.service import AutomationService

HEMISPHERES = ("Prelude", "Apollo", "Dionysus", "Armageddon")


def _hemispheres(folder: Path) -> list[Path]:
    return [
        _track(
            folder / f"{number:02d} {title}.mp3",
            title=title,
            number=number,
            total=4,
            album="Hemispheres",
            frames=600 + 20 * number,
            marker=f"H{number:02d}".encode(),
        )
        for number, title in enumerate(HEMISPHERES, start=1)
    ]


def _copy(paths: list[Path], folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    return [Path(shutil.copy2(path, folder / path.name)) for path in paths]


def _library(music: Path) -> dict[str, list[Path]]:
    """Two Rush albums in Main Library and Shared Archive, and a four-track compilation
    in a mixed folder whose first two tracks copy a track of each album."""

    farewell = _album(music / "Main Library" / "Rush" / "A Farewell To Kings")
    hemispheres = _hemispheres(music / "Main Library" / "Rush" / "Hemispheres")
    archive = music / "Shared Archive" / "Rush"
    farewell_copy = _copy(farewell, archive / "A Farewell To Kings")
    hemispheres_copy = _copy(hemispheres, archive / "Hemispheres")
    mixed = music / "Assorted" / "Rush Hits"
    hits = [
        # The audio of "Xanadu" (the album's track 2) and of "Prelude", under the compilation.
        _track(mixed / "01 Xanadu.mp3", title="Xanadu", number=1, total=4, album="Rush Hits"),
        _track(
            mixed / "02 Prelude.mp3",
            title="Prelude",
            number=2,
            total=4,
            album="Rush Hits",
            frames=620,
            marker=b"H01",
        ),
        _track(
            mixed / "03 Hit Three.mp3",
            title="Hit Three",
            number=3,
            total=4,
            album="Rush Hits",
            frames=900,
            marker=b"C03",
        ),
        _track(
            mixed / "04 Hit Four.mp3",
            title="Hit Four",
            number=4,
            total=4,
            album="Rush Hits",
            frames=940,
            marker=b"C04",
        ),
    ]
    assert TITLES[1] == "Xanadu"
    return {
        "farewell": farewell,
        "farewell_copy": farewell_copy,
        "hemispheres": hemispheres,
        "hemispheres_copy": hemispheres_copy,
        "hits": hits,
    }


def _prepare(
    service: AutomationService, music: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, list[Path]]:
    files = _library(music)
    _scan(service, music)
    _network(monkeypatch)
    # One batch holds 14 files: the 24-file component is beyond it.
    monkeypatch.setattr(batched_operations, "DUPLICATES_HARD_MAX_FILES", 14)
    service.update_settings({"duplicates_batch_max_files": 14})
    return files


def _named(files: dict[str, list[Path]]) -> list[str]:
    return [str(path) for paths in files.values() for path in paths]


def test_the_component_is_split_and_the_group_spanning_batches_is_refused_and_held(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    files = _prepare(service, music, monkeypatch)

    plan = service.invoke("library.duplicates.remove.batches.preview", {"paths": _named(files)})

    summary = plan["oversized_summary"]
    assert summary["components_split"] == 1
    assert summary["files_in_split_components"] == 24
    assert summary["batches_from_split_components"] == 2
    assert summary["groups_spanning_batches"] == 1
    assert summary["groups_refused_spanning_batches"] == 1
    assert summary["held_files"] == 3  # Xanadu's two album copies and the compilation's
    # Of the five whole albums, both A Farewell To Kings copies and the compilation hold one.
    assert summary["albums_in_split_components"] == 5
    assert summary["albums_holding_held_files"] == 3
    assert summary["components_not_planned"] == 0 and summary["attention_needed"] is True
    assert any("split along whole albums" in line for line in plan["attention"])
    assert any("were refused" in line for line in plan["attention"])
    assert plan["oversized"] == []
    assert plan["split_settings"] == {
        "duplicates_batch_oversized": "split_by_album",
        "duplicates_batch_split_groups": "refuse",
    }
    (spanning,) = plan["groups_spanning_batches"]
    assert spanning["status"] == "refused_held" and spanning["item_count"] == 3
    # A Farewell To Kings cannot be decided without its Xanadu group: both copies stay. The
    # Hemispheres copy is removed whole in the other batch.
    assert plan["batches_without_removals"] == 1
    (batch,) = plan["batches"]
    assert batch["files_removed"] == 4 and batch["split_component"] == 0
    assert batch["held_paths"] == [str(files["hits"][0])]
    assert set(batch["paths"]) == {
        str(path) for path in (*files["hemispheres"], *files["hemispheres_copy"], *files["hits"])
    }
    assert batch["plan_oversized"] == summary
    # A changed held list is another plan.
    tampered = [dict(batch, held_paths=[])]
    with pytest.raises(ValueError, match="changed since the plan"):
        service.invoke(
            "library.duplicates.remove.batches.execute",
            {"batches": tampered, "confirmation_id": plan["confirmation_id"]},
        )

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
    )

    assert result["status"] == "completed", result
    assert result["files_removed"] == 4
    assert result["oversized_summary"] == summary
    assert result["batches_from_split_components"] == 1 and result["held_files"] == 1
    assert not any(path.exists() for path in files["hemispheres_copy"])
    remaining = ("farewell", "farewell_copy", "hemispheres", "hits")
    assert all(path.is_file() for name in remaining for path in files[name])


def test_plan_parts_lets_each_batch_decide_the_copies_it_holds(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    files = _prepare(service, music, monkeypatch)

    plan = service.invoke(
        "library.duplicates.remove.batches.preview",
        {"paths": _named(files), "split_groups": "plan_parts"},
    )

    summary = plan["oversized_summary"]
    assert summary["groups_planned_in_parts"] == 1 and summary["held_files"] == 0
    assert any("planned in parts" in line for line in plan["attention"])
    assert plan["batch_count"] == 2 and plan["files_removed"] == 10
    assert all("held_paths" not in batch for batch in plan["batches"])

    result = service.invoke(
        "library.duplicates.remove.batches.execute",
        {"batches": plan["batches"], "confirmation_id": plan["confirmation_id"]},
    )

    assert result["status"] == "completed", result
    assert result["files_removed"] == 10
    assert not any(path.exists() for path in (*files["farewell_copy"], *files["hemispheres_copy"]))
    assert all(path.is_file() for path in (*files["farewell"], *files["hemispheres"]))
    assert all(path.is_file() for path in files["hits"])


def test_with_the_split_off_the_component_is_reported_as_not_planned(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    files = _prepare(service, music, monkeypatch)
    service.update_settings({"duplicates_batch_oversized": "refuse"})

    plan = service.invoke("library.duplicates.remove.batches.preview", {"paths": _named(files)})

    assert plan["batch_count"] == 0 and plan["confirmation_id"] is None
    assert [entry["code"] for entry in plan["oversized"]] == ["component_too_large"]
    summary = plan["oversized_summary"]
    assert summary["components_not_planned"] == 1 and summary["files_not_planned"] == 24
    assert any("larger than a batch" in line for line in plan["attention"])
    with pytest.raises(ValueError, match="split_groups"):
        service.invoke(
            "library.duplicates.remove.batches.preview",
            {"paths": _named(files), "split_groups": "sometimes"},
        )


def test_a_plan_within_the_limits_is_unchanged(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    files = _library(music)
    _scan(service, music)
    _network(monkeypatch)

    plan = service.invoke("library.duplicates.remove.batches.preview", {"paths": _named(files)})

    assert plan["oversized_summary"]["attention_needed"] is False
    assert plan["attention"] == [] and plan["split_components"] == []
    assert plan["batch_count"] == 1
    (batch,) = plan["batches"]
    assert not {"held_paths", "split_component", "plan_oversized"} & set(batch)
    assert batch["files_removed"] == 10

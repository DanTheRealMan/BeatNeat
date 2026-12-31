"""Full Auto names compared with real writes and the next Rename on synthetic albums."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0782_full_auto_plan import _CANONICAL, _NoArtwork
from tests.unit.automation.test_v0930_release_folders import researched

from beatneat.automation import service as automation_module
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel


def _songs(library: NamedLibrary, year: str | None) -> list[Path]:
    return [
        library.song(f"Incoming/{n:02d} - Song {n}.mp3", title=f"Song {n}", track=n, year=year)
        for n in range(1, 7)
    ]


def _saved_research(library: NamedLibrary) -> None:
    with library.service.session_factory.begin() as session:
        for row in session.scalars(select(InventoryRecordModel)):
            row.provider_lookup_state = "completed"
            # A written song keeps its research run, but its proposal is used up.
            if row.review_state != "approved" and row.candidate_count:
                row.review_state = "required"
        for candidate in session.scalars(select(IdentificationCandidateModel)):
            if candidate.status not in {"selected", "applied"}:
                candidate.provider = "musicbrainz-deep-research"
                candidate.release_group_id = "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
                candidate.recording_confidence_score = 0.98
                candidate.confidence_score = 0.98
                candidate.query_summary = _CANONICAL


def _prepare(library: NamedLibrary, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use saved research and no network. Full Auto chooses, approves and writes the songs."""
    service = library.service
    _saved_research(library)
    service.update_settings(
        {
            "plex_sync_mode": "manual",
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    monkeypatch.setattr(
        service, "process_library", lambda paths, **_kwargs: {"requested": len(paths)}
    )


def _run(
    library: NamedLibrary, songs: list[Path], monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any]]:
    _prepare(library, monkeypatch)
    service = library.service
    before = {path: path.read_bytes() for path in songs}
    plan = service.plan_full_auto(songs)
    preview = service.preview_full_auto(songs)
    assert before == {path: path.read_bytes() for path in songs}
    return plan, service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])


@pytest.mark.parametrize("old_year", [None, "1999"])
def test_new_approvals_use_the_planned_year(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_year: str | None
) -> None:
    with named_library(tmp_path) as library:
        songs = _songs(library, old_year)
        for song in songs:
            researched(library, song, approve=False, duration=0.7)
        plan, result = _run(library, songs, monkeypatch)
        assert {item["approval"]["origin"] for item in plan["items"]} == {"full_auto"}
        expected = {item["filename"]["target_path"] for item in plan["items"]}
        assert {item["target_path"] for item in result["items"]} == expected
        assert library.folders() == {"The Alders/Coastlines (1969)": len(songs)}
        paths = sorted(library.root.rglob("*.mp3"))
        assert not library.service.preview_filename_rename(paths)["changes"]


@pytest.mark.parametrize("first", [None, "Remastered"])
def test_two_versions_appear_in_the_plan_before_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str | None
) -> None:
    from tests.unit.automation.test_v0930_release_folders import OTHER, PATTERN, RELEASE

    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = _songs(library, "1999")
        for n, song in enumerate(songs):
            researched(
                library,
                song,
                duration=0.7,
                release=RELEASE if n < 3 else OTHER,
                edition=first if n < 3 else "Deluxe",
                approve=False,
            )
        plan, result = _run(library, songs, monkeypatch)
        assert all(row["expected_outcome"] == "manual_release_review" for row in plan["items"])
        assert all(row["outcome"] == "manual_release_review" for row in result["items"])
        assert all(
            library.service.get_inventory(song)["review_state"] == "required" for song in songs
        )
        (note,) = result["album_years"]
        assert note["folder_notice"] == "tie"
        assert plan.get("album_years") == [note]

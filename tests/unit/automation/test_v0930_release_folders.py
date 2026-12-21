"""Approved release evidence used only for album folders. All files and names are synthetic."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from mutagen.id3 import ID3
from tests.naming_fixtures import NamedLibrary, named_library

from beatneat.application.review_queue_paths import (
    review_item_path_change_kind,
    review_item_proposed_relative_path,
)
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

PATTERN = "{album_artist}/{album}< ({edition})>< [{release_type}]>/{disc_track} - {title}.mp3"
PLAIN = "{album_artist}/{album}/{disc_track} - {title}.mp3"
RELEASE = "12345678-1234-4234-9234-1234567890ab"
OTHER = "12345678-1234-4234-9234-1234567890bc"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path, naming_template=PATTERN) as value:
        yield value


def researched(
    library: NamedLibrary,
    song: Path,
    *,
    release: str = RELEASE,
    year: str = "1969",
    edition: str | None = "2012 remaster",
    secondary: tuple[str, ...] = ("Live",),
    approve: bool = True,
    store: bool = True,
    recording: str | None = None,
    proposed_artist: str | None = None,
    proposed_title: str | None = None,
    proposed_album: str | None = None,
    duration: float = 180.0,
    **changes: Any,
) -> str:
    recording = recording or str(uuid4())
    now = datetime.now(UTC)
    with library.service.session_factory.begin() as session:
        record = InventoryRepository(session).get_by_path(song)
        assert record is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=str(uuid4()),
            duration_seconds=duration,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=record.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=now,
        )
        entry = {
            "release_id": release,
            "title": proposed_album or record.album,
            "primary_type": "Album",
            "secondary_types": list(secondary),
            "disambiguation": edition,
            **changes,
        }
        if store:
            work.store_provider_result(
                identification_run_id=run.id,
                provider_lookup_job_id=None,
                provider="musicbrainz",
                result_kind="recording",
                external_id=recording,
                payload={
                    "recording_id": recording,
                    "releases": [
                        {**entry, "release_id": str(uuid4()), "disambiguation": "Different"},
                        entry,
                    ],
                },
                from_cache=False,
                retrieved_at=now,
            )
        (proposal,) = IdentificationReviewRepository(session).replace_candidates(
            song,
            (
                CandidateProposal(
                    provider="acoustid+musicbrainz",
                    provider_recording_id=recording,
                    provider_release_id=release,
                    title=proposed_title or record.title,
                    artist=record.artist,
                    album=proposed_album or record.album,
                    album_artist=proposed_artist or record.album_artist,
                    release_group_id=None,
                    release_date=year,
                    original_release_date=year,
                    edition="US · Official",
                    source_url=None,
                    genre=None,
                    confidence_score=0.95,
                    release_confidence_score=0.95,
                    rank=1,
                    query_summary="Synthetic release",
                    retrieved_at=now,
                ),
            ),
            identification_run_id=run.id,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="matched",
            summary="Synthetic release",
            now=now,
        )
    if approve:
        library.service.approve(song, proposal.id)
    return proposal.id


def test_apply_uses_approved_release_comment_and_never_changes_the_album_tag(
    library: NamedLibrary,
) -> None:
    songs = library.album("Incoming", 2)
    approvals = [researched(library, song) for song in songs]
    for song, candidate in zip(songs, approvals, strict=True):
        preview = library.service.preview_review_apply(song, candidate)
        assert preview["manifest"]["managed_values"]["album"] == "Coastlines"
        assert "Coastlines (2012 remaster) [Live]" in preview["manifest"]["target_path"]
        result = library.apply(song, candidate)
        assert str(ID3(result["target_path"])["TALB"]) == "Coastlines"
    assert library.folders() == {"The Alders/Coastlines (2012 remaster) [Live]": 2}


def test_rename_uses_only_applied_evidence_and_undo_restores_every_byte(
    library: NamedLibrary,
) -> None:
    paths = library.album("The Alders/Coastlines", 2)
    approvals = [researched(library, song) for song in paths]
    preview = library.service.preview_filename_rename(paths)
    assert all("remaster" not in change["target"] for change in preview["changes"])
    songs = [
        Path(library.apply(song, candidate)["target_path"])
        for song, candidate in zip(paths, approvals, strict=True)
    ]
    assert library.folders() == {"The Alders/Coastlines": 2}
    assert not library.service.preview_filename_rename(songs[:1])["changes"]
    cue = songs[0].with_name("album.cue")
    cue.write_bytes(b"Synthetic")
    before = {song: song.read_bytes() for song in [*songs, cue]}
    moved = library.rename(songs)
    assert library.folders() == {"The Alders/Coastlines (2012 remaster) [Live]": 2}
    for song, data in before.items():
        assert (
            library.root / "The Alders/Coastlines (2012 remaster) [Live]" / song.name
        ).read_bytes() == data
    assert not library.service.preview_filename_rename(sorted(library.root.rglob("*.mp3")))[
        "changes"
    ]
    library.service.undo_filename_rename(moved["operation_id"])
    assert {song: song.read_bytes() for song in before} == before


def test_rename_uses_the_previous_release_after_apply_is_undone(library: NamedLibrary) -> None:
    library.service.update_settings({"path_update_mode": "keep_current"})
    song = library.album("Incoming", 1)[0]
    library.apply(song, researched(library, song))
    latest = researched(library, song, release=OTHER, edition="Deluxe", year="1971")
    result = library.apply(song, latest)
    library.service.undo_review_apply(result["operation_id"])
    library.service.update_settings({"path_update_mode": "standardized"})
    preview = library.service.preview_filename_rename([song])
    assert Path(preview["changes"][0]["target"]).parent.name == "Coastlines (2012 remaster) [Live]"


def test_an_album_artist_spelling_is_not_release_evidence(library: NamedLibrary) -> None:
    song = library.album("Incoming", 1, album_artist="Alders")[0]
    candidate = researched(library, song, proposed_artist="The Alders", approve=False)
    library.service.approve(song, candidate, lock_album_artist=True)
    assert "Coastlines (2012 remaster) [Live]" in library.target(song, candidate)


def test_too_long_is_explained_without_losing_the_type(library: NamedLibrary) -> None:
    song = library.album("Incoming", 1)[0]
    candidate = researched(library, song, edition="w" * 41)
    preview = library.service.preview_review_apply(song, candidate)
    assert "Coastlines [Live]" in preview["manifest"]["target_path"]
    assert "40" in preview["album_years"][0]["message"]


@pytest.mark.parametrize("issue", ("missing", "waiting", "other_release", "later_run"))
def test_only_the_exact_recording_counts_and_missing_songs_abstain(
    library: NamedLibrary, issue: str
) -> None:
    one, two = library.album("Intake", 2)
    recording = str(uuid4())
    candidate = researched(library, one, recording=recording, store=issue != "later_run")
    if issue == "later_run":
        researched(library, two, recording=recording, approve=False)
    elif issue == "waiting":
        researched(library, two, approve=False)
    elif issue == "other_release":
        researched(library, two, release_id=OTHER)
    preview = library.service.preview_review_apply(one, candidate)
    expected = "Coastlines" if issue == "later_run" else "Coastlines (2012 remaster) [Live]"
    assert Path(preview["manifest"]["target_path"]).parent.name == expected
    assert not preview["album_years"]


def test_one_folder_with_disagreeing_releases_is_never_split(library: NamedLibrary) -> None:
    one, two = library.album("The Alders/Coastlines", 2)
    first = researched(library, one)
    second = researched(library, two, release=OTHER, edition="Expanded")
    songs = [
        Path(library.apply(one, first)["target_path"]),
        Path(library.apply(two, second)["target_path"]),
    ]
    preview = library.service.preview_filename_rename(songs)
    assert preview["album_years"][0]["release_note"] == "disputed"
    library.rename(songs)
    assert library.folders() == {"The Alders/Coastlines [Live]": 2}


def test_unrequested_comment_does_not_trigger_a_warning(library: NamedLibrary) -> None:
    library.service.update_settings({"naming_template": "<{release_type}/>{album}/{title}.mp3"})
    song = library.album("Incoming", 1)[0]
    candidate = researched(library, song, edition="m" * 41, secondary=())
    preview = library.service.preview_review_apply(song, candidate)
    assert library.below(Path(preview["manifest"]["target_path"])) == "Album/Coastlines/Song 1.mp3"
    assert preview["album_years"] == []


def test_no_lookup_for_existing_patterns(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import album_name_parts

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("A pattern without a release queried provider evidence")

    monkeypatch.setattr(album_name_parts, "read_approved_releases", unexpected)
    library.service.update_settings({"naming_template": "{album}< ({year})>/{title}.mp3"})
    song = library.album("Incoming", 1)[0]
    candidate = researched(library, song)
    assert library.target(song, candidate) == "Coastlines (1969)/Song 1.mp3"
    assert library.service.preview_filename_rename([song])["changes"]


def test_review_recognizes_a_filed_folder_without_reading_the_release(library: NamedLibrary):
    song = library.song("The Alders/Coastlines (Paris, 1987) [Live]/01 - Song.mp3", title="Song")
    candidate = researched(library, song)
    with library.service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(song)
    assert item is not None
    assert library.target(song, candidate) == library.below(song)
    assert (
        review_item_path_change_kind(
            item, settings=library.service._settings(), available_roots=(library.root,)
        )
        == "none"
    )


def test_review_shows_the_folder_for_the_displayed_candidate_before_approval(library):
    song = library.album("Inbox", 1)[0]
    candidate = researched(library, song, approve=False, proposed_title="New song")
    with library.service.session_factory() as session:
        item = IdentificationReviewRepository(session).get_queue_item(song)
    assert item is not None
    projected = review_item_proposed_relative_path(
        item,
        settings=library.service._settings(),
        available_roots=(library.root,),
        session_factory=library.service.session_factory,
    )
    library.service.approve(song, candidate)
    assert projected is not None
    assert projected[1].replace("\\", "/") == library.target(song, candidate)


@pytest.mark.parametrize("part", ["edition", "release_type"])
def test_one_note_per_affected_album_in_each_preview(library, part):
    from beatneat.automation.browser_review.app import _standalone_model
    from beatneat.automation.browser_review.apply_preview import BrowserApplyPreview

    library.service.update_settings(
        {"naming_template": PLAIN.replace("{album}", "{album}< ({" + part + "})>")}
    )
    songs = library.album("Incoming", 4)
    other = researched(library, songs[0], secondary=(), edition=None)
    selections = [
        {
            "path": str(song),
            "candidate_id": other if index == 0 else researched(library, song, release=OTHER),
        }
        for index, song in enumerate(songs)
    ]
    note = (
        "Two versions of this album share one folder. "
        "Give them different album titles to keep them apart."
    )
    preview = library.service.preview_review_apply(songs[0], other)
    assert note in preview["album_years"][0]["message"]
    preview = library.service.preview_bulk_review_apply(selections)
    assert sum(note in item["message"] for item in preview["album_years"]) == 1
    model = _standalone_model(library.service, library.service._settings)
    with library.service.session_factory() as session:
        review = IdentificationReviewRepository(session)
        refs = [model.refs.row(review.get_queue_item(song).inventory_record_id) for song in songs]
    browser = BrowserApplyPreview(library.service, model)
    assert browser.prepare(refs, library.service._settings())[1]["album_years"] == [
        preview["album_years"][0]["message"]
    ]
    library.service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    preview = library.service.preview_filename_rename(list(library.root.rglob("*.mp3")))
    assert sum(note in item["message"] for item in preview["album_years"]) == 1
    assert len(library.folders()) == 1


def test_full_auto_shows_the_minority_notice_once_and_moves_only_the_majority(library, monkeypatch):
    from tests.unit.automation.test_v0920_album_folders_everywhere import _full_auto

    songs = library.album("Incoming", 4, year="1999")
    approved = {
        path: researched(
            library, path, release=OTHER if n else RELEASE, edition="Deluxe" if n else None
        )
        for n, path in enumerate(songs)
    }
    previews = []
    preview = library.service.preview_full_auto

    def record(*args, **kwargs):
        value = preview(*args, **kwargs)
        previews.append(value)
        return value

    monkeypatch.setattr(library.service, "preview_full_auto", record)
    before = songs[0].read_bytes()
    plan, result = _full_auto(library, approved, monkeypatch)
    planned = {Path(item["path"]): item for item in plan["items"]}
    written = {Path(item["path"]): item for item in result["items"]}
    for song in songs:
        assert planned[song]["expected_outcome"] == written[song]["outcome"]
        if song == songs[0]:
            assert written[song]["outcome"] == "manual_release_review"
            assert song.read_bytes() == before
        else:
            assert planned[song]["filename"]["target_path"] == written[song]["target_path"]
    for document in (plan, previews[0]["preview"], result):
        (note,) = document["album_years"]
        assert note["folder_notice"] == "minority"
        assert "another release" in note["message"]
    assert library.folders() == {"Incoming": 1, "The Alders/Coastlines (Deluxe) [Live]": 3}


def test_short_path_budget_explains_why_the_edition_was_omitted(library: NamedLibrary):
    from beatneat.application.album_name_parts import NamedSong, with_album_parts
    from beatneat.domain.naming import FilenameLimits, NamingMetadata

    song = library.album("Inbox", 1)[0]
    researched(library, song)
    item = NamedSong(song, NamingMetadata("The Alders", "Coastlines", "Song 1", None, None, 1, 1))
    result = with_album_parts(
        library.service.session_factory,
        item,
        template=PATTERN,
        library_root=library.root,
        limits=FilenameLimits(relative_path_characters=60),
    )
    assert result.album_parts.folder == ("The Alders", "Coastlines")
    assert result.album_parts.release_note == "path_limit"


def test_a_literal_album_title_owns_its_folder(library: NamedLibrary) -> None:
    title = "Coastlines (Remaster) [Live]"
    library.song("The Alders/" + title + "/Original.mp3", album=title, title="Original")
    song = library.album("Incoming", 1)[0]
    candidate = researched(library, song, edition="Remaster")
    preview = library.service.preview_review_apply(song, candidate)
    assert Path(preview["manifest"]["target_path"]).parent.name != title
    assert title in preview["album_years"][0]["message"]


@pytest.mark.parametrize("seed", [23, 143])
def test_mixed_pressings_follow_the_year_folder_in_both_orders(tmp_path, seed):
    import random

    from tests.naming_fixtures import YEAR_PATTERN

    order = list(range(6))
    random.Random(seed).shuffle(order)
    results = []
    for variant, pattern in enumerate((YEAR_PATTERN, PATTERN)):
        where = tmp_path / str(variant)
        where.mkdir()
        with named_library(where, naming_template=pattern) as lib:
            paths = lib.album("Incoming", 3) + lib.album("Other", 3)
            files = []
            for i in order:
                song = paths[i]
                proposal = researched(
                    lib,
                    song,
                    release=RELEASE if i < 3 else OTHER,
                    edition=None if i < 3 else "Deluxe",
                    year="1972" if i < 3 else "1973",
                )
                files.append(Path(lib.apply(song, proposal)["target_path"]))
                assert len({p.parent for p in files}) == 1
            lib.rename(files)
            assert len(lib.folders()) == 1
            now = sorted(lib.root.rglob("*.mp3"))
            assert not lib.service.preview_filename_rename(list(reversed(now)))["changes"]
            results.append([p.name for p in now])
    assert results[0] == results[1]

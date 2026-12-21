"""The album's folder in Full Auto, with Navidrome, in a Plex library and in kept-path writes
(0.9.2). Every title, artist and folder here is invented."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library
from tests.unit.automation.test_move_after_tags import _with_navidrome
from tests.unit.automation.test_v0786_removed_folder_rescan import (  # noqa: F401
    ScanningPlex,
    plexed,
)

from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path) as found:
        yield found


def _full_auto(
    library: NamedLibrary, approved: dict[Path, str], monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Full Auto's plan and run over ``approved`` songs, without research or covers."""

    service = library.service
    service.update_settings(
        {
            "plex_sync_mode": "manual",
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )

    class NoCovers:
        @staticmethod
        def discover(*_args: object, **_kwargs: object) -> ArtworkDiscovery:
            return ArtworkDiscovery(
                release=None, candidates=(), context_id="none", collection_binding=None
            )

    monkeypatch.setattr(
        service_module, "create_artwork_discovery_service", lambda *_args, **_kwargs: NoCovers()
    )
    items = {}
    for path in approved:
        item = service._review_queue_item(path)
        assert item is not None
        items[path] = replace(
            item, reason="High-confidence provider evidence agrees with the explicit filename."
        )
    monkeypatch.setattr(
        service, "process_library", lambda paths, **_kwargs: {"requested": len(paths)}
    )
    monkeypatch.setattr(
        service, "_full_auto_review_selection", lambda path: (items[Path(path)], False)
    )
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    paths = list(approved)
    plan = service.plan_full_auto(paths)
    preview = service.preview_full_auto(paths)
    return plan, service.execute_full_auto(paths, confirmation_id=str(preview["confirmation_id"]))


@pytest.mark.parametrize(
    ("dates", "held"),
    (
        (("1969",) * 4, 0),
        (("1970", "1969", "1969", "1969"), 1),
        (("1969", "1970", "1969", "1970"), 4),
    ),
)
def test_full_auto_writes_an_album_into_one_folder_and_its_plan_says_so(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, dates: tuple[str, ...], held: int
) -> None:
    songs = library.album("Incoming/rip", 4, year="1999")
    approved = {
        song: library.approve(song, date=date) for song, date in zip(songs, dates, strict=True)
    }
    before = {song: song.read_bytes() for song in songs}
    plan, result = _full_auto(library, approved, monkeypatch)
    planned = {Path(item["path"]): item for item in plan["items"]}
    written = {Path(item["path"]): item for item in result["items"]}
    assert planned.keys() == written.keys() == set(songs)
    for song in songs:
        assert planned[song]["expected_outcome"] == written[song]["outcome"]
        if song in songs[:held]:
            assert written[song]["outcome"] == "manual_release_review"
            assert not written[song].get("target_path")
            assert song.read_bytes() == before[song]
        else:
            assert written[song]["outcome"] == "applied"
            assert planned[song]["filename"]["target_path"] == written[song]["target_path"]
    assert library.folders() == {
        **({"The Alders/Coastlines (1969)": 4 - held} if held < 4 else {}),
        **({"Incoming/rip": held} if held else {}),
    }


def test_full_auto_and_review_share_the_folder(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = library.album("Incoming/rip", 4, year="1999")
    by_hand = library.approve(songs[0], date="1969")
    library.apply(songs[0], by_hand)
    approved = {song: library.approve(song, date="1971") for song in songs[1:3]}
    _full_auto(library, approved, monkeypatch)
    library.apply(songs[3], library.approve(songs[3], date="1999", keep_date=True))
    assert library.folders() == {"The Alders/Coastlines (1969)": 4}


def test_with_navidrome_the_tags_go_first_and_the_album_stays_together(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = library.album("Incoming/rip", 3, year="1999")
    approved = {song: library.approve(song, date="1969") for song in songs}
    _with_navidrome(library.service, library.root)
    _plan, result = _full_auto(library, approved, monkeypatch)
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}, result["items"]


def test_a_plex_library_never_sees_a_split_album(
    plexed: tuple[AutomationService, Path, ScanningPlex],  # noqa: F811
) -> None:
    service, music, plex = plexed
    service.update_settings({"plex_sync_mode": "automatic", "naming_template": YEAR_PATTERN})
    library = NamedLibrary(service, music)
    songs = library.album("The Alders/Coastlines", 3, year="1999")
    for song in songs:
        plex.index(song)

    def in_plex() -> set[str]:
        return {track["path"].rpartition("/")[0] for track in plex.tracks.values()}

    candidate = library.approve(songs[0], date="1969")
    library.apply(songs[0], candidate)
    assert in_plex() == {"/music/The Alders/Coastlines"}

    operation = library.rename(sorted(music.rglob("*.mp3")))["operation_id"]
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}
    assert in_plex() == {"/music/The Alders/Coastlines (1969)"}
    assert len(plex.tracks) == 3

    # Undo asks Plex for the same two folders, so the renamed album does not stay in Plex.
    service.undo_filename_rename(operation)
    assert library.folders() == {"The Alders/Coastlines": 3}
    assert in_plex() == {"/music/The Alders/Coastlines"}
    assert len(plex.tracks) == 3


def test_keep_current_path_moves_no_song(library: NamedLibrary) -> None:
    songs = library.album("The Alders/Coastlines", 2, year="1969", genre="Folk")
    before = library.folders()
    service = library.service
    service.update_settings({"path_update_mode": "keep_current"})
    for song in songs:
        candidate = library.approve(song, date="1987")
        assert library.target(song, candidate) == library.below(song)
        library.apply(song, candidate)
    assert library.folders() == before


def test_a_path_too_long_to_keep_joins_its_album(library: NamedLibrary) -> None:
    """Keep current path renames only a file whose path is too long, with the saved pattern."""

    from beatneat.application.album_name_parts import album_namer
    from beatneat.application.over_long_paths import write_target
    from beatneat.domain.naming import FilenameLimits, NamingMetadata

    library.album("The Alders/Coastlines (1969)", 2, year="1969")
    late = library.song(f"Incoming/{'long-' * 12}/late.mp3", title="Late", track=9, year="1987")
    limits = FilenameLimits(relative_path_characters=60)
    metadata = NamingMetadata("The Alders", "Coastlines", "Late", 1, 1, 9, 9, "The Alders")
    found = write_target(
        source=late,
        library_root=library.root,
        mode="keep_current",
        template=YEAR_PATTERN,
        metadata=metadata,
        include_disc_when_single=False,
        limits=limits,
        album_names=album_namer(
            library.service.session_factory,
            source=late,
            template=YEAR_PATTERN,
            library_root=library.root,
            limits=limits,
            date="1987",
            genre=None,
        ),
    )
    assert found.renamed_to_fit
    assert found.relative.parent.parts == ("The Alders", "Coastlines (1969)")


def test_pictures_and_lyrics_move_with_the_album(library: NamedLibrary) -> None:
    songs = library.album("The Alders/Coastlines", 2, year="1969")
    (songs[0].parent / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0picture")
    songs[0].with_suffix(".lrc").write_text("[00:01.00]Low tide\n", encoding="utf-8")
    (library.root / "list.m3u8").write_text(
        "#EXTM3U\n" + "\n".join(library.below(song) for song in songs) + "\n", encoding="utf-8"
    )
    done = library.rename(songs)
    folder = library.root / "The Alders/Coastlines (1969)"
    assert sorted(path.name for path in folder.iterdir()) == [
        "01 - Song 1.lrc",
        "01 - Song 1.mp3",
        "02 - Song 2.mp3",
        "cover.jpg",
    ]
    playlist = (library.root / "list.m3u8").read_text(encoding="utf-8").replace("\\", "/")
    assert "The Alders/Coastlines (1969)/01 - Song 1.mp3" in playlist
    library.service.undo_filename_rename(done["operation_id"])
    assert (songs[0].parent / "cover.jpg").is_file()
    assert library.folders() == {"The Alders/Coastlines": 2}

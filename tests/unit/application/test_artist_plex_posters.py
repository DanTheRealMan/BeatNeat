"""Verified Plex artist poster transaction over synthetic snapshots."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from beatneat.application.artist_plex_posters import ArtistPlexPosterTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.plex_integration import PlexArtistPosterItem, PlexPoster
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.artist_images import ArtistImage

_ARTIST = "01234567-0123-4123-8123-012345678901"
_OTHER = "01234567-0123-4123-8123-012345678902"


def _picture(color: str) -> bytes:
    output = BytesIO()
    Image.new("RGB", (250, 250), color).save(output, format="PNG")
    return output.getvalue()


class _Plex:
    def __init__(self) -> None:
        self.artist_id = _ARTIST
        self.bytes = _picture("blue")
        self.original = self.bytes
        self.selection = "metadata://posters/original"
        self.version = 1
        self.writes: list[object] = []

    def status(self) -> SimpleNamespace:
        return SimpleNamespace(machine_identifier="fixture-server")

    def artist_poster_item(self, library_key: str, rating_key: str) -> PlexArtistPosterItem:
        assert (library_key, rating_key) == ("4", "55")
        return PlexArtistPosterItem(
            rating_key,
            "Fixture Artist",
            (self.artist_id,),
            f"/library/metadata/55/thumb/{self.version}",
        )

    def list_item_posters(self, rating_key: str) -> tuple[PlexPoster, ...]:
        assert rating_key == "55"
        return (
            PlexPoster(self.selection, None, True, None, None),
            PlexPoster("metadata://posters/original", None, False, None, None),
        )

    def artwork_bytes(self, path: str, *, maximum_bytes: int) -> bytes:
        assert path == f"/library/metadata/55/thumb/{self.version}"
        assert len(self.bytes) <= maximum_bytes
        return self.bytes

    def set_item_artwork(self, rating_key: str, data: bytes, mime_type: str) -> None:
        assert (rating_key, mime_type) == ("55", "image/png")
        self.writes.append(data)
        self.bytes = data
        self.selection = "upload://posters/fixture"
        self.version += 1

    def select_item_poster(self, rating_key: str, poster_rating_key: str) -> None:
        assert (rating_key, poster_rating_key) == ("55", "metadata://posters/original")
        self.writes.append(poster_rating_key)
        self.bytes = self.original
        self.selection = poster_rating_key
        self.version += 1


@pytest.fixture
def service(tmp_path: Path) -> ArtistPlexPosterTransactions:
    return ArtistPlexPosterTransactions(
        create_session_factory(create_database(tmp_path / "test.sqlite"))
    )


def _candidate() -> ArtistImage:
    return ArtistImage(
        _ARTIST,
        "wikimedia",
        "https://upload.wikimedia.org/wikipedia/commons/a/ab/Fixture.png",
        "https://commons.wikimedia.org/wiki/File:Fixture.png",
        "https://upload.wikimedia.org/wikipedia/commons/a/ab/Fixture.png",
        license_name="CC BY 4.0",
    )


def test_plex_artist_upload_and_exact_restore(
    service: ArtistPlexPosterTransactions, tmp_path: Path
) -> None:
    plex = _Plex()
    image = _picture("red")
    plan, current = service.plan(plex, "4", "55", tmp_path / "backup", _candidate(), image)
    assert current == plex.original
    preview = service.preview(plan)
    assert plex.writes == []
    done = service.execute(plex, plan, preview.operation_id, image)
    assert done.phase == "COMMITTED"
    assert plex.bytes == image
    assert service.undo(plex, done.operation_id).phase == "UNDONE"
    assert plex.bytes == plex.original
    assert plex.writes == [image, "metadata://posters/original"]


def test_plex_artist_refuses_wrong_identity_and_later_selection(
    service: ArtistPlexPosterTransactions, tmp_path: Path
) -> None:
    plex = _Plex()
    image = _picture("red")
    plan, _ = service.plan(plex, "4", "55", tmp_path / "backup", _candidate(), image)
    preview = service.preview(plan)
    plex.artist_id = _OTHER
    with pytest.raises(CompanionFileError, match="MusicBrainz"):
        service.execute(plex, plan, preview.operation_id, image)
    assert plex.writes == []
    plex.artist_id = _ARTIST
    done = service.execute(plex, plan, preview.operation_id, image)
    plex.selection = "metadata://posters/newer"
    with pytest.raises(CompanionFileError, match="changed"):
        service.undo(plex, done.operation_id)
    assert len(plex.writes) == 1


def test_plex_refuses_undo_when_verified_original_changes(
    service: ArtistPlexPosterTransactions, tmp_path: Path
) -> None:
    plex = _Plex()
    image = _picture("red")
    plan, _ = service.plan(plex, "4", "55", tmp_path / "backup", _candidate(), image)
    preview = service.preview(plan)
    receipt = service.execute(plex, plan, preview.operation_id, image)
    plan.backup_path(receipt.operation_id, "original").write_bytes(_picture("orange"))
    with pytest.raises(CompanionFileError, match="recovery copy"):
        service.undo(plex, receipt.operation_id)
    assert plex.bytes == image
    assert len(plex.writes) == 1


def test_plex_refuses_false_success_after_server_picks_a_different_image(
    service: ArtistPlexPosterTransactions, tmp_path: Path
) -> None:
    class PicksAnother(_Plex):
        def set_item_artwork(self, rating_key: str, data: bytes, mime_type: str) -> None:
            super().set_item_artwork(rating_key, data, mime_type)
            self.bytes = _picture("orange")

    plex = PicksAnother()
    image = _picture("red")
    plan, _ = service.plan(plex, "4", "55", tmp_path / "backup", _candidate(), image)
    preview = service.preview(plan)
    result = service.execute(plex, plan, preview.operation_id, image)
    assert result.phase == "RECOVERY_REQUIRED"
    assert plan.backup_path(result.operation_id, "original").read_bytes() == plex.original

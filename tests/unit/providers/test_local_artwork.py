"""Bounded local folder artwork discovery and decoding."""

from pathlib import Path

from PySide6.QtGui import QColor, QImage

from beatneat.providers.local_artwork import LocalArtworkGateway, LocalArtworkImageClient


def test_local_folder_art_is_bounded_to_approved_names(tmp_path: Path) -> None:
    album_directory = tmp_path / "Artist" / "Album"
    album_directory.mkdir(parents=True)
    source = album_directory / "track.mp3"
    source.write_bytes(b"synthetic")
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    assert image.save(str(album_directory / "cover.png"), "PNG")
    assert image.save(str(album_directory / "unrelated.png"), "PNG")

    images = LocalArtworkGateway().search_context(
        source_path=source,
        artist="Artist",
        album="Album",
        title="Track",
    )
    decoded = LocalArtworkImageClient().fetch(images[0].image_url, maximum_bytes=1_000_000)

    assert len(images) == 1
    assert images[0].provider_key == "local"
    assert decoded.content_type == "image/png"
    assert (decoded.width, decoded.height) == (2, 2)


def test_local_folder_art_is_rejected_in_heterogeneous_library_bucket(tmp_path: Path) -> None:
    bucket = tmp_path / "Unfiled"
    bucket.mkdir()
    source = bucket / "Lenny Kravitz - It Ain't Over 'Til It's Over.mp3"
    source.write_bytes(b"synthetic")
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    assert image.save(str(bucket / "folder.jpg"), "JPEG")

    images = LocalArtworkGateway().search_context(
        source_path=source,
        artist="Lenny Kravitz",
        album="Mama Said",
        title="It Ain't Over 'Til It's Over",
    )

    assert images == ()

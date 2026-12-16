"""Plan Navidrome's exact album-cover companion from an approved front image."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from beatneat.application import cover_companions
from beatneat.application.media_server_settings import NavidromeConnection, NavidromePathMapping
from beatneat.config import UserSettings
from beatneat.providers.artwork import ArtworkImageBytes


def test_navidrome_cover_is_opt_in_mapped_and_never_replaces_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "Music"
    track = root / "Artist" / "Album" / "Track.mp3"
    track.parent.mkdir(parents=True)
    other = tmp_path / "Other Library" / "Artist" / "Album" / "Track.mp3"
    other.parent.mkdir(parents=True)
    tracks = (track, other)
    folders = (
        cover_companions._Folder(track, root, frozenset({1})),
        cover_companions._Folder(other, tmp_path / "Other Library", frozenset({1})),
    )
    monkeypatch.setattr(cover_companions, "_single_album_folders", lambda *args: folders)
    image = BytesIO()
    Image.new("RGB", (40, 40), "navy").save(image, "JPEG")
    front = ArtworkImageBytes(
        "https://covers.example.test/image.jpg", "image/jpeg", image.getvalue(), 40, 40
    )
    connection = NavidromeConnection(
        enabled=True,
        url="https://navidrome.example.test",
        username="listener",
        mappings=(NavidromePathMapping(local_root=str(root), library_id=1),),
        save_cover_file=True,
    )
    backup = tmp_path / "Recovery"
    settings = UserSettings(
        media_server_navidrome=connection, backup_directory=str(backup), backup_strategy="full_file"
    )

    def plan(options):
        return cover_companions.plan_cover_companions(
            None,
            tracks,
            settings=options,
            backup_root=backup,
            front=front,
            release=None,
            load_image=lambda *_unused: pytest.fail("The approved front bytes are already known."),
        )[1]

    off = settings.model_copy(
        update={"media_server_navidrome": connection.model_copy(update={"save_cover_file": False})}
    )
    assert plan(off) == ()
    (companion,) = plan(settings)
    target = track.parent / "cover.jpg"
    assert companion.target == target and not target.exists()
    cover_companions.verify_cover_companions(
        None,
        tracks,
        (companion,),
        settings=settings,
        backup_root=backup,
        backup_retained=True,
    )
    with pytest.raises(ValueError, match="settings changed"):
        cover_companions.verify_cover_companions(
            None,
            tracks,
            (companion,),
            settings=off,
            backup_root=backup,
            backup_retained=True,
        )
    foreign = target.with_suffix(".png")
    foreign.write_bytes(b"foreign cover")
    with pytest.raises(ValueError, match="already exists"):
        plan(settings)
    assert foreign.read_bytes() == b"foreign cover" and not target.exists()

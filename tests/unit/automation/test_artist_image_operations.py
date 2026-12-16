from __future__ import annotations

from base64 import b64decode
from contextlib import closing
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from shutil import copyfile

import pytest
from mutagen.id3 import ID3, TALB, TPE2, TXXX
from PIL import Image

from beatneat.application.artist_image_discovery import ArtistImageResults
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation import artist_image_operations
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.providers.artist_images import ArtistImage
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.representative_sources import MusicBrainzArtworkArtist

_ARTIST = "01234567-0123-4123-8123-012345678901"
_IMAGE_URL = f"https://assets.fanart.tv/fanart/music/{_ARTIST}/artistthumb/portrait.jpg"
_IMAGE = ArtistImage(
    _ARTIST,
    "fanarttv",
    _IMAGE_URL,
    f"https://fanart.tv/artist/{_ARTIST}",
    _IMAGE_URL,
    author="Fixture Photographer",
)
_SETTING = "artwork_allow_artist_images_without_licence"


def test_personal_use_permission_does_not_override_stated_restrictions() -> None:
    restricted = replace(_IMAGE, license_name="Fair use", license_restricted=True)
    settings = UserSettings(artwork_allow_artist_images_without_licence=True)
    document = artist_image_operations._image_document(restricted, settings)
    assert not document["save_allowed"]
    assert not document["requires_personal_use_confirmation"]
    with pytest.raises(ValueError, match="restricts saving"):
        artist_image_operations._require_licence(restricted, settings, True)


@pytest.mark.parametrize(
    ("destination", "offline"),
    [
        ("folder", False),
        ("folder", True),
        ("navidrome", False),
        ("navidrome", True),
        ("kodi", False),
    ],
)
def test_shared_artist_image_permissions_and_history_are_exact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, destination: str, offline: bool
) -> None:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-artist-images")
    root = tmp_path / "Library"
    track = root / "North Quay" / "A Quiet Sound" / "01 Tide.mp3"
    track.parent.mkdir(parents=True)
    copyfile(seed.source_path, track)
    tags = ID3(track)
    tags.setall("TPE2", [TPE2(encoding=3, text=["North Quay"])])
    tags.setall("TALB", [TALB(encoding=3, text=["A Quiet Sound"])])
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist ID", text=[_ARTIST]))
    tags.save(track)
    original = track.read_bytes()
    output = BytesIO()
    Image.new("RGB", (240, 240), "blue").save(output, format="JPEG")
    image_data = output.getvalue()
    sources: list[bool] = []

    class Discovery:
        def discover(self, artist_id: str) -> ArtistImageResults:
            assert artist_id == _ARTIST
            return ArtistImageResults(
                MusicBrainzArtworkArtist(_ARTIST, "North Quay", None),
                (_IMAGE,),
                (),
                {_IMAGE.selection_id: (240, 240)},
            )

        def image(self, image: ArtistImage, *, thumbnail: bool) -> ArtworkImageBytes:
            assert image == _IMAGE
            return ArtworkImageBytes(_IMAGE_URL, "image/jpeg", image_data, 240, 240)

    def build(_factory: object, _settings: object, *, include_wikimedia: bool) -> Discovery:
        sources.append(include_wikimedia)
        return Discovery()

    monkeypatch.setattr(artist_image_operations, "build_artist_image_discovery", build)
    with closing(AutomationService.open(seed.app_paths)) as service:
        ScanService(service.session_factory, inspector=inspect_media).scan(
            OperationScope(roots=(ScanRoot(root, recursive=True),))
        )
        args = {"path": str(track)}
        # 0.8.55: on by default; turned off here to prove discovery only.
        assert UserSettings().artwork_allow_artist_images_without_licence
        service.update_settings({_SETTING: False})
        gallery = service.invoke("artwork.artist_images.discover", args)
        assert not any(sources)
        poster = track.parents[1] / "artist-poster.jpg"
        if destination == "kodi":
            assert not gallery["kodi_available"]
            with pytest.raises(ValueError, match="Kodi"):
                service.invoke(
                    "artwork.artist_images.preview",
                    {**args, "selection_id": _IMAGE.selection_id, "destination": "kodi"},
                )
            service.update_settings(
                {
                    "media_server_kodi": [
                        {
                            "enabled": True,
                            "name": "Living room",
                            "mappings": [
                                {"local_root": str(root), "server_root": "smb://kodi.invalid/Music"}
                            ],
                        }
                    ]
                }
            )
            gallery = service.invoke("artwork.artist_images.discover", args)
            assert gallery["kodi_available"]
            poster.write_bytes(b"Unrelated artist picture")
        if destination == "navidrome":
            assert not gallery["navidrome_available"]
            service.update_settings(
                {
                    "media_server_navidrome": {
                        "enabled": True,
                        "url": "https://navidrome.example.test",
                        "username": "test-user",
                        "mappings": [
                            {"local_root": str(root), "library_id": 1, "server_folder": ""}
                        ],
                    }
                }
            )
            gallery = service.invoke("artwork.artist_images.discover", args)
            assert gallery["navidrome_available"]
        assert gallery["images"][0]["license_label"] == "Licence not stated"
        assert not gallery["images"][0]["save_allowed"]
        assert gallery["images"][0]["original_width"] == 240
        assert gallery["images"][0]["original_height"] == 240
        chosen = {**args, "selection_id": _IMAGE.selection_id}
        assert service.invoke("artwork.artist_images.thumbnail", chosen)["width"] == 240
        with pytest.raises(ValueError, match="no stated reuse licence"):
            service.invoke(
                "artwork.artist_images.preview",
                {**chosen, "destination": destination, "personal_use_confirmed": True},
            )
        service.update_settings({_SETTING: True})
        # No separate personal-use confirmation since 0.8.55.
        allowed = service.invoke("artwork.artist_images.discover", args)["images"][0]
        assert allowed["save_allowed"]
        assert not allowed["requires_personal_use_confirmation"]
        if destination == "kodi":
            jpeg = image_data
            png = BytesIO()
            Image.new("RGB", (240, 240), "red").save(png, format="PNG")
            image_data = png.getvalue()
            with pytest.raises(ValueError, match="JPEG"):
                service.invoke(
                    "artwork.artist_images.preview", {**chosen, "destination": destination}
                )
            image_data = jpeg
            alias = track.parents[1] / "ARTIST.JPG"
            alias.write_bytes(jpeg)
            with pytest.raises(ValueError, match=r"ARTIST\.JPG"):
                service.invoke(
                    "artwork.artist_images.preview",
                    {**chosen, "destination": destination, "replace_existing": True},
                )
            assert alias.read_bytes() == jpeg
            alias.rename(tmp_path / "preserved.jpg")
        preview = service.invoke(
            "artwork.artist_images.preview", {**chosen, "destination": destination}
        )
        target = Path(preview["target"])
        expected_name = "artist-poster.jpg" if destination == "folder" else "artist.jpg"
        assert target == track.parents[1] / expected_name
        assert preview["destination"] == destination
        assert not target.exists()
        assert preview["current_preview_png_base64"] is None
        confirm = {"confirmation_id": preview["confirmation_id"]}
        if destination == "kodi":
            devices = service._settings().media_server_kodi
            service.update_settings({"media_server_kodi": []})
            with pytest.raises(ValueError, match="Kodi"):
                service.invoke("artwork.artist_images.execute", confirm)
            assert not target.exists()
            service.update_settings({"media_server_kodi": devices})
        if destination == "navidrome":
            connection = service._settings().media_server_navidrome
            service.update_settings(
                {"media_server_navidrome": connection.model_copy(update={"enabled": False})}
            )
            with pytest.raises(ValueError, match="no longer mapped"):
                service.invoke("artwork.artist_images.execute", confirm)
            assert not target.exists()
            service.update_settings({"media_server_navidrome": connection})
        service.update_settings({_SETTING: False})
        with pytest.raises(ValueError, match="no stated reuse licence"):
            service.invoke("artwork.artist_images.execute", confirm)
        assert not target.exists()
        service.update_settings({_SETTING: True})
        if offline:
            from tests.unit.automation.test_sidecar_waiting import check_offline_publication

            check_offline_publication(
                service,
                monkeypatch,
                "artwork.artist_images.execute",
                confirm,
                "artist_image",
                target,
            )
            return
        receipt = service.invoke("artwork.artist_images.execute", confirm)
        assert receipt["status"] == "committed"
        assert receipt["destination"] == destination
        if destination == "kodi":
            assert poster.read_bytes() == b"Unrelated artist picture"
        if destination == "navidrome":
            waiting = receipt["media_server_refresh"]["servers"]["navidrome"]
            assert waiting["status"] == "waiting"
            assert service.media_server_operations.navidrome.waiting()["change_count"] == 1
        assert b"Fixture Photographer" in target.read_bytes()
        assert track.read_bytes() == original
        changed = BytesIO()
        Image.new("RGB", (240, 240), "red").save(changed, format="JPEG")
        image_data = changed.getvalue()
        current = service.invoke(
            "artwork.artist_images.preview",
            {
                **chosen,
                "destination": destination,
                "replace_existing": True,
                "personal_use_confirmed": True,
            },
        )
        assert current["action"] == "replace"
        assert target.read_bytes().count(b"Fixture Photographer") == 1
        with Image.open(BytesIO(b64decode(current["current_preview_png_base64"]))) as previous:
            assert previous.size == (240, 240)
            assert previous.getpixel((10, 10))[2] > 240
        with pytest.raises(ValueError, match="again"):
            service.invoke("artwork.artist_images.execute", confirm)
        history = service.invoke("history.list", {"limit": 10})["artist_image_transactions"]
        assert "Fixture Photographer" in history[0]["plan_document"]
        activity = service.invoke("history.activity", {"query": "Fixture Photographer"})["entries"]
        assert len(activity) == 1
        assert activity[0]["undo_operation"] == "artwork.artist_images.undo"
        detail = service.invoke("history.activity.detail", {"key": activity[0]["key"]})
        assert [step["event_type"] for step in detail["steps"]] == [
            "PREVIEWED",
            "INTENT_RECORDED",
            "PREPARED",
            "COMMITTED",
        ]
        service.update_settings({_SETTING: False})
        assert (
            service.invoke("artwork.artist_images.undo", {"operation_id": receipt["operation_id"]})[
                "status"
            ]
            == "undone"
        )
        assert not target.exists()
        assert track.read_bytes() == original
        if destination == "kodi":
            assert poster.read_bytes() == b"Unrelated artist picture"

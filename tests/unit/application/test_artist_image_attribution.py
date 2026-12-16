from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image, PngImagePlugin

from beatneat.application.artist_image_attribution import with_artist_attribution
from beatneat.providers.artist_images import ArtistImage

_ARTIST_ID = "01234567-0123-4123-8123-012345678901"
_URL = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Portrait.jpg"
_CANDIDATE = ArtistImage(
    _ARTIST_ID,
    "wikimedia",
    _URL,
    "https://commons.wikimedia.org/wiki/File:Portrait.jpg",
    _URL,
    license_name="CC BY 4.0",
    license_url="https://creativecommons.org/licenses/by/4.0/",
    author="José Example",
)


@pytest.mark.parametrize("format_name", ["JPEG", "PNG"])
def test_attribution_is_embedded_without_changing_pixels_or_existing_metadata(
    format_name: str,
) -> None:
    output = BytesIO()
    source = Image.new("RGB", (220, 230), "blue")
    if format_name == "PNG":
        png = PngImagePlugin.PngInfo()
        png.add_text("Legacy", "Original credit")
        source.save(output, format=format_name, pnginfo=png)
    else:
        source.save(output, format=format_name, comment=b"Original credit")
    original = output.getvalue()
    stamped = with_artist_attribution(original, _CANDIDATE)
    assert b"Original credit" in stamped
    assert "José Example".encode() in stamped
    with Image.open(BytesIO(original)) as before, Image.open(BytesIO(stamped)) as after:
        assert after.tobytes() == before.tobytes()
        if format_name == "PNG":
            assert after.info["MP3 Cleaner Attribution"].startswith("Wikimedia Commons")
        else:
            assert b"CC BY 4.0" in after.info["comment"]

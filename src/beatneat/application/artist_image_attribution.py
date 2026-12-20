"""Keep source and licence with image bytes using lossless JPEG and PNG metadata."""

from __future__ import annotations

from binascii import crc32

from beatneat.application.artist_image_transactions import artist_image_mime
from beatneat.application.companion_files import CompanionFileError
from beatneat.providers.artist_images import ArtistImage

_PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def with_artist_attribution(data: bytes, image: ArtistImage) -> bytes:
    mime = artist_image_mime(data)
    credit = "\n".join(
        text.replace("\x00", "")
        for text in (
            image.provider_name,
            image.title,
            image.author,
            image.credit,
            image.license_label,
            image.license_url,
            image.restrictions,
            image.source_url,
            image.original_source_url,
        )
        if text
    ).encode()
    if mime == "image/jpeg":
        data = _jpeg_comment(data, credit)
    elif mime == "image/png" and data.endswith(_PNG_END):
        payload = b"MP3 Cleaner Attribution\x00\x00\x00\x00\x00" + credit
        chunk = b"iTXt" + payload
        data = data[:-12] + len(payload).to_bytes(4, "big") + chunk
        data += crc32(chunk).to_bytes(4, "big") + _PNG_END
    else:
        raise CompanionFileError("Select a JPEG or PNG artist image to save with its attribution.")
    artist_image_mime(data)
    return data


def _jpeg_comment(data: bytes, credit: bytes) -> bytes:
    # Insert before the first scan so JFIF, EXIF, ICC and any original comments stay intact.
    offset = 2
    while offset + 4 <= len(data) and data[offset] == 0xFF:
        marker_position = offset
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset + 2 >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker == 0xDA:
            comment = b"\xff\xfe" + (len(credit) + 2).to_bytes(2, "big") + credit
            return data[:marker_position] + comment + data[marker_position:]
        size = int.from_bytes(data[offset : offset + 2], "big")
        if size < 2:
            break
        offset += size
    raise CompanionFileError("The JPEG cannot safely keep the artist image attribution.")

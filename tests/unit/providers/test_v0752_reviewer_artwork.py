"""0.7.52: reviewer-chosen covers are validated exactly like provider images.

The requirement: covers for tracks no provider describes: live bootleg shows (a photo the taper
put in the show folder, ``sci2016-07-16.akg481.pic01.jpeg``), a "Test Tones" and a "Comedy"
album. A reviewer names a local image file or a trusted provider's image URL; both are checked
before anything is planned: the byte signature, a complete decode within the decoded-size limits,
the 25 MB limit, the file's identity while it is read, and the trusted image hosts.
"""

from __future__ import annotations

import hashlib
import os
import struct
import zlib
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.providers.artwork import ArtworkImageClient
from beatneat.providers.artwork_policy import (
    COVER_ART_ARCHIVE_IMAGE_POLICY,
    REVIEWER_FILE_PROVIDER,
    provider_artwork_url_permitted,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderResponseError,
    RateLimiter,
)
from beatneat.providers.reviewer_artwork import (
    ReviewerArtworkChanged,
    ReviewerArtworkError,
    ReviewerImageChoice,
    ReviewerImageFileClient,
    file_url_path,
    read_reviewer_image_file,
    reviewer_file_image_id,
    reviewer_file_url,
    reviewer_image_path,
    reviewer_url_provider,
)

_CAA = "https://coverartarchive.org/release/0a1b2c3d-1111-4222-8333-444455556666/12345.jpg"
_APPLE = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/aa/bb/cc/600x600bb.jpg"
_DEEZER = "https://cdn-images.dzcdn.net/images/cover/0123abcd/1000x1000-000000-80-0-0.jpg"
_DISCOGS = "https://i.discogs.com/abc/rs:fit/g:sm/q:90/h:600/w:600/R-1-1.jpeg"


def _image(fmt: str, size: tuple[int, int] = (64, 48), color: str = "navy") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _png_header_only(width: int, height: int) -> bytes:
    """A PNG whose header declares ``width`` x ``height`` (a decompression-bomb shape)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 16))
        + chunk(b"IEND", b"")
    )


def test_a_valid_png_and_jpeg_are_read_with_their_identity(tmp_path: Path) -> None:
    for name, fmt, kind in (
        ("folder.png", "PNG", "image/png"),
        ("sci2016-07-16.akg481.pic01.jpeg", "JPEG", "image/jpeg"),
    ):
        data = _image(fmt)
        path = tmp_path / name
        path.write_bytes(data)

        image_file = read_reviewer_image_file(path)

        assert image_file.sha256 == hashlib.sha256(data).hexdigest()
        assert image_file.size_bytes == len(data)
        assert (image_file.image.width, image_file.image.height) == (64, 48)
        assert image_file.image.content_type == kind
        assert image_file.image.data == data
        assert image_file.url == reviewer_file_url(path)
        assert provider_artwork_url_permitted(REVIEWER_FILE_PROVIDER, image_file.url)
        document = image_file.document()
        assert document["path"] == str(path) and document["sha256"] == image_file.sha256


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "absolute path"),
        ("relative/pic.jpg", "must be absolute"),
        (" C:/Shows/pic.jpg", "absolute path"),
        ("C:/Shows/pic.gif", "JPEG or PNG"),
        ("C:/Shows/pic.webp", "JPEG or PNG"),
        ("C:/Shows/pic", "JPEG or PNG"),
        ("C:/Shows/p\x00ic.jpg", "NUL"),
        (17, "absolute path"),
    ],
)
def test_image_path_arguments_are_refused_before_any_read(value: object, message: str) -> None:
    if isinstance(value, str) and value.startswith("C:") and os.name != "nt":
        value = value.replace("C:", "", 1)
    with pytest.raises(ReviewerArtworkError, match=message):
        reviewer_image_path(value)


def test_unc_paths_round_trip_through_the_file_url() -> None:
    if os.name != "nt":
        pytest.skip("UNC paths are a Windows form")
    path = Path(r"\\nas\music\Phish\2004-08-15 Coventry, VT\sci pic 01.jpeg")
    url = reviewer_file_url(path)

    assert url.startswith("file://nas/music/")
    assert provider_artwork_url_permitted(REVIEWER_FILE_PROVIDER, url)
    assert file_url_path(url) == path
    assert reviewer_image_path(str(path)) == path


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not an image at all, only text named like a photo", "not a JPEG or PNG"),
        (b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 32, "not a JPEG or PNG"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 40, "not a usable image"),
        (_png_header_only(20_000, 20), "not a usable image"),
        (_png_header_only(8_000, 6_000), "not a usable image"),
        (b"", "empty or larger"),
    ],
    ids=["text", "webp", "truncated-jpeg", "too-wide", "too-many-pixels", "empty"],
)
def test_bad_images_are_refused(tmp_path: Path, data: bytes, message: str) -> None:
    path = tmp_path / "cover.jpg"
    path.write_bytes(data)

    with pytest.raises(ReviewerArtworkError, match=message):
        read_reviewer_image_file(path)


def test_a_file_over_the_size_limit_is_refused_without_reading_it(tmp_path: Path) -> None:
    path = tmp_path / "huge.png"
    path.write_bytes(_image("PNG"))

    with pytest.raises(ReviewerArtworkError, match="larger than"):
        read_reviewer_image_file(path, maximum_bytes=16)


def test_missing_files_directories_and_links_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ReviewerArtworkError, match="cannot be read"):
        read_reviewer_image_file(tmp_path / "missing.jpg")
    directory = tmp_path / "folder.jpg"
    directory.mkdir()
    with pytest.raises(ReviewerArtworkError, match="not a regular file"):
        read_reviewer_image_file(directory)
    target = tmp_path / "real.png"
    target.write_bytes(_image("PNG"))
    link = tmp_path / "link.png"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links need a privilege this session lacks")
    with pytest.raises(ReviewerArtworkError, match="not a regular file"):
        read_reviewer_image_file(link)


def test_a_changed_file_is_refused_against_its_reviewed_sha256(tmp_path: Path) -> None:
    path = tmp_path / "pic01.jpeg"
    path.write_bytes(_image("JPEG", color="navy"))
    reviewed = read_reviewer_image_file(path).sha256
    path.write_bytes(_image("JPEG", color="maroon"))

    with pytest.raises(ReviewerArtworkChanged, match="changed since it was reviewed"):
        read_reviewer_image_file(path, expected_sha256=reviewed.upper())
    assert read_reviewer_image_file(path).sha256 != reviewed


@pytest.mark.parametrize(
    ("url", "provider"),
    [(_CAA, "coverartarchive"), (_APPLE, "itunes"), (_DEEZER, "deezer"), (_DISCOGS, "discogs")],
)
def test_trusted_image_hosts_name_their_provider(url: str, provider: str) -> None:
    assert reviewer_url_provider(url) == provider
    choice = ReviewerImageChoice.for_url(url)
    assert (choice.provider_key, choice.image_url, choice.kind) == (provider, url, "image_url")
    assert ReviewerImageChoice.for_url(url, provider_key=provider).image_id == choice.image_id


@pytest.mark.parametrize(
    ("url", "provider_key", "message"),
    [
        ("http://coverartarchive.org/release/x/1.jpg", None, "HTTPS"),
        ("https://example.com/cover.jpg", None, "not on a trusted artwork host"),
        ("https://images.evil.example/cover.jpg", "coverartarchive", "not on the coverartarchive"),
        ("https://user:pw@i.discogs.com/a.jpg", None, "credentials"),
        (_CAA + "?size=1200", None, "not on a trusted artwork host"),
        ("https://imgs.search.brave.com/x.jpg", None, "not on a trusted artwork host"),
        (_APPLE, "brave", "provider_key must be one of"),
        (_APPLE, "deezer", "not on the deezer artwork hosts"),
        ("ftp://i.discogs.com/a.jpg", None, "HTTPS"),
    ],
)
def test_untrusted_image_urls_are_refused(url: str, provider_key: str | None, message: str) -> None:
    with pytest.raises(ReviewerArtworkError, match=message):
        ReviewerImageChoice.for_url(url, provider_key=provider_key)


def test_a_cover_art_archive_original_keeps_its_thumbnail_fallback() -> None:
    image = ReviewerImageChoice.for_url(_CAA).cover_image()

    assert image.provider_key == "coverartarchive" and image.front and image.approved
    assert dict(image.thumbnail_urls)["1200"].endswith("/12345-1200.jpg")
    assert all(COVER_ART_ARCHIVE_IMAGE_POLICY.permits(url) for _size, url in image.thumbnail_urls)
    assert ReviewerImageChoice.for_url(_APPLE).cover_image().thumbnail_urls == ()


def test_file_choices_have_a_stable_case_insensitive_identity(tmp_path: Path) -> None:
    path = tmp_path / "Show" / "Pic01.JPEG"
    choice = ReviewerImageChoice.for_path(str(path), sha256="A" * 64)

    assert choice.kind == "image_path" and choice.provider_key == REVIEWER_FILE_PROVIDER
    assert choice.expected_sha256 == "a" * 64
    assert choice.image_id == reviewer_file_image_id(path)
    if os.name == "nt":
        assert reviewer_file_image_id(Path(str(path).lower())) == choice.image_id
    image = choice.cover_image()
    assert image.provider_key == "reviewer_file" and image.image_url == choice.image_url
    with pytest.raises(ReviewerArtworkError, match="64 hexadecimal"):
        ReviewerImageChoice.for_path(str(path), sha256="abc")


def test_the_file_provider_policy_admits_only_local_jpeg_and_png_urls() -> None:
    assert provider_artwork_url_permitted("reviewer_file", "file:///C:/Shows/pic01.jpeg")
    assert provider_artwork_url_permitted("reviewer_file", "file://nas/music/cover.PNG")
    for url in (
        "https://coverartarchive.org/release/x/1.jpg",
        "file:///C:/Shows/pic01.gif",
        "file:///C:/Shows/pic01.jpg?x=1",
        "file:///C:/Shows/pic01.jpg#frag",
        "file://user:pw@nas/music/cover.jpg",
        "mp3art:///abc",
    ):
        assert not provider_artwork_url_permitted("reviewer_file", url), url
    # The folder-art provider still admits only its fixed names.
    assert not provider_artwork_url_permitted("local", "file:///C:/Shows/pic01.jpeg")


def test_provenance_records_a_reviewer_file_by_its_file_url() -> None:
    digest = "0" * 64
    provenance = ArtworkProvenance(
        provider_key="reviewer_file",
        provider_name="Reviewer image file",
        candidate_id="17",
        context_id="candidate",
        expected_url="file:///C:/Shows/pic01.jpeg",
        final_url="file:///C:/Shows/pic01.jpeg",
        payload_sha256=digest,
    )
    assert provenance.provider_key == "reviewer_file"
    with pytest.raises(ValueError, match="HTTPS or a trusted local reference"):
        ArtworkProvenance(
            provider_key="reviewer_file",
            provider_name="Reviewer image file",
            candidate_id="17",
            context_id="candidate",
            expected_url="mp3art:///abc",
            final_url="mp3art:///abc",
            payload_sha256=digest,
        )
    with pytest.raises(ValueError):
        ArtworkProvenance(
            provider_key="coverartarchive",
            provider_name="Cover Art Archive",
            candidate_id="17",
            context_id="candidate",
            expected_url="file:///C:/Shows/pic01.jpeg",
            final_url="file:///C:/Shows/pic01.jpeg",
            payload_sha256=digest,
        )


def test_the_file_client_reads_and_validates_by_file_url(tmp_path: Path) -> None:
    data = _image("PNG")
    path = tmp_path / "Comedy Cover.png"
    path.write_bytes(data)
    url = reviewer_file_url(path)

    image = ReviewerImageFileClient().fetch(url, maximum_bytes=25_000_000)

    assert image.data == data and image.url == url and image.final_url == url
    with pytest.raises(ValueError, match="not a JPEG or PNG file"):
        ReviewerImageFileClient().fetch("https://i.discogs.com/a.jpg", maximum_bytes=10)
    with pytest.raises(RuntimeError, match="cancelled"):
        ReviewerImageFileClient().fetch(url, maximum_bytes=10, is_cancelled=lambda: True)


class _RedirectingTransport:
    """Answers with a final address the transport followed to (a redirect)."""

    def __init__(self, final_url: str, body: bytes) -> None:
        self.final_url = final_url
        self.body = body
        self.requests: list[str] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request.url)
        return HttpResponse(
            status=200,
            headers={"content-type": "image/png"},
            body=self.body,
            final_url=self.final_url,
        )


def test_the_provider_client_refuses_a_redirect_off_its_allow_list() -> None:
    """The image client a reviewer URL is fetched with checks the final address too."""

    transport = _RedirectingTransport("https://images.evil.example/cover.png", _image("PNG"))
    client = ArtworkImageClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100.0),
        url_policy=COVER_ART_ARCHIVE_IMAGE_POLICY,
    )

    with pytest.raises(ProviderResponseError, match="outside the provider allowlist"):
        client.fetch(_CAA, maximum_bytes=25_000_000)
    assert transport.requests == [_CAA]
    with pytest.raises(ValueError, match="outside the provider allowlist"):
        client.fetch("https://example.com/cover.png", maximum_bytes=25_000_000)
    assert transport.requests == [_CAA]

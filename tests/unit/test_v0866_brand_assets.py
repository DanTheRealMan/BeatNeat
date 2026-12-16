"""The brand drawings and every icon size must follow their source."""

from pathlib import Path

from PIL import Image
from scripts import build_brand_assets as brand

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src/beatneat/assets"


def test_beatneat_art_matches_generator() -> None:
    files = brand.outputs()
    assert set(files) == {
        ASSETS / "beatneat-icon.svg",
        ASSETS / "beatneat-icon-medium.svg",
        ASSETS / "beatneat-icon-small.svg",
        ASSETS / "beatneat-wordmark-dark.svg",
        ASSETS / "beatneat-wordmark-light.svg",
        ASSETS / "beatneat-lockup-dark.svg",
        ASSETS / "beatneat-lockup-light.svg",
        ASSETS / "beatneat.ico",
        ASSETS / "beatneat.icns",
        ROOT / "docs/images/beatneat-preview.png",
        ROOT / "docs/images/beatneat-preview-light.png",
    }
    assert not brand.stale_files(files)


def test_retired_icons_are_absent() -> None:
    for previous, current in (
        ("mp3-cleaner.ico", "beatneat.ico"),
        ("mp3-cleaner.svg", "beatneat-icon.svg"),
    ):
        old = ASSETS / previous
        assert not old.exists() and not old.is_symlink()
        assert (ASSETS / current).is_file()


def test_windows_icon_has_individually_drawn_sizes() -> None:
    with Image.open(ASSETS / "beatneat.ico") as icon:
        assert icon.format == "ICO"
        assert icon.info["sizes"] == {(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)}
        for size in (16, 32, 48):
            raster = icon.ico.getimage((size, size))
            assert raster.tobytes() == brand.icon_image(size).tobytes()
            assert raster.getpixel((0, 0))[3] == 0


def test_mac_icon_sizes() -> None:
    with Image.open(ASSETS / "beatneat.icns") as icon:
        assert icon.format == "ICNS"
        assert icon.size == (1024, 1024)
        assert (16, 16, 2) in icon.info["sizes"]


def test_github_previews_use_the_matching_surface_and_wordmark() -> None:
    for name, surface, ink, accent in (
        ("beatneat-preview.png", (17, 22, 33), (232, 236, 244), (124, 140, 248)),
        ("beatneat-preview-light.png", (255, 255, 255), (23, 26, 34), (69, 85, 216)),
    ):
        with Image.open(ROOT / "docs/images" / name) as preview:
            assert preview.format == "PNG"
            assert preview.mode == "RGB"
            assert preview.size == (1280, 640)
            assert preview.getpixel((0, 0)) == surface
            # The icon always uses the Midnight accent. Check just the lettering.
            colours = preview.crop((440, 0, 1280, 640)).getcolors(maxcolors=65536)
            assert colours is not None
            assert {ink, accent} <= {colour for _, colour in colours}


def test_brand_check_reports_missing_or_changed_files(tmp_path: Path) -> None:
    missing = tmp_path / "missing.svg"
    changed = tmp_path / "changed.svg"
    changed.write_bytes(b"<svg/>")
    assert brand.stale_files({missing: b"expected", changed: b"expected"}) == [missing, changed]
    assert changed.read_bytes() == b"<svg/>"
    assert not missing.exists()


def test_brand_comparison_checks_every_frame_even_across_png_encoders(tmp_path: Path) -> None:
    path = tmp_path / "icon.ico"
    original = Image.new("RGBA", (32, 32), "black")
    small = original.resize((16, 16))
    original.save(path, append_images=[small], sizes=[(16, 16), (32, 32)])
    files = {path: path.read_bytes()}
    small.putpixel((0, 0), (255, 0, 0, 255))
    original.save(path, append_images=[small], sizes=[(16, 16), (32, 32)])
    assert brand.stale_files(files) == [path]

    path = tmp_path / "preview.png"
    original.save(path, compress_level=1)
    files = {path: path.read_bytes()}
    original.save(path, compress_level=9)
    assert path.read_bytes() != files[path]
    assert not brand.stale_files(files)
    path.write_bytes(b"broken")
    assert brand.stale_files(files) == [path]

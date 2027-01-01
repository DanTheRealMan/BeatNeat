"""The brand drawings and every icon size must follow their source."""

from pathlib import Path

from PIL import Image
from scripts import build_brand_assets as brand

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src/beatneat/assets"
WINDOWS_SIZES = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 96, 128, 256)
GUIDE = ROOT / "scripts/guide_site/theme"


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
        GUIDE / "favicon-32.png",
        GUIDE / "apple-touch-icon.png",
        GUIDE / "icon-192.png",
        GUIDE / "icon-512.png",
        GUIDE / "icon-maskable-512.png",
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
        assert icon.info["sizes"] == {(n, n) for n in WINDOWS_SIZES}
        for size in (16, 20, 24, 30, 32, 36, 40, 48):
            raster = icon.ico.getimage((size, size))
            assert raster.tobytes() == brand.icon_image(size).tobytes()
            assert raster.getpixel((0, 0))[3] == 0


def _frames() -> list[tuple[str, Image.Image]]:
    frames = []
    with Image.open(ASSETS / "beatneat.ico") as icon:
        frames += [("ico", icon.ico.getimage(size).convert("RGBA")) for size in icon.info["sizes"]]
    with Image.open(ASSETS / "beatneat.icns") as icon:
        frames += [
            ("icns", icon.icns.getimage(size).convert("RGBA")) for size in icon.info["sizes"]
        ]
    return frames


def _luminance(colour: tuple[int, ...]) -> float:
    parts = [value / 255 for value in colour[:3]]
    red, green, blue = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(one: tuple[int, ...], two: tuple[int, ...]) -> float:
    low, high = sorted((_luminance(one), _luminance(two)))
    return (high + 0.05) / (low + 0.05)


def _bright_box(image: Image.Image) -> tuple[int, int, int, int]:
    """The pulse and its dot, without the dark tile, its outline or the glow."""
    box = image.convert("RGB").getchannel("G").point(lambda v: 255 if v > 90 else 0).getbbox()
    assert box is not None
    return box


def test_every_icon_size_fills_its_square_and_shows_a_large_clear_n() -> None:
    frames = _frames()
    assert {image.width for kind, image in frames if kind == "ico"} == set(WINDOWS_SIZES)
    assert {32, 64, 128, 256, 512, 1024} <= {i.width for kind, i in frames if kind == "icns"}
    for kind, image in frames:
        n = image.width
        where = f"{kind} {n}"
        alpha, middle = image.getchannel("A"), n // 2
        # No empty border: every side is solid over at least half its length.
        for side in (
            alpha.crop((0, 0, n, 1)),
            alpha.crop((0, n - 1, n, n)),
            alpha.crop((0, 0, 1, n)),
            alpha.crop((n - 1, 0, n, n)),
        ):
            assert side.tobytes().count(255) >= n / 2, where
        # The corners are round and all alike, so no side of the tile is cut off.
        assert all(alpha.getpixel(xy) == 0 for xy in ((0, 0), (n - 1, 0), (0, n - 1))), where
        for flip in (Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.FLIP_TOP_BOTTOM):
            assert alpha.transpose(flip).tobytes() == alpha.tobytes(), where
        left, top, right, bottom = _bright_box(image)
        # The left stem alone, because the dot is a little higher than the N.
        _left, stem_top, _right, stem_bottom = _bright_box(image.crop((0, 0, n // 2, n)))
        assert stem_bottom - stem_top >= 0.58 * n and right - left >= 0.8 * n, where
        # The mark, glow included, stays inside the outline.
        assert left >= 1 and top >= 1 and right <= n - 1 and bottom <= n - 1, where
        border = [image.getpixel((x, y)) for x in range(n) for y in (0, n - 1)]
        border += [image.getpixel((x, y)) for y in range(n) for x in (0, n - 1)]
        assert {pixel[:3] for pixel in border if pixel[3] == 255} == {
            brand.rgba(brand.TILE_EDGE)[:3]
        }, where
        grid = n if n in brand.PULSES else brand.LARGE
        stem = int(brand.PULSES[grid][1] * n / grid)
        ink, tile = image.getpixel((stem, middle)), image.getpixel((n * 9 // 10, n * 7 // 10))
        assert ink[:3] == brand.rgba(brand.PULSE)[:3], where
        assert _contrast(ink, tile) >= 6, where


def test_small_icons_are_sharp() -> None:
    """At its own size, each stem starts and ends exactly between two pixels."""
    for size in (16, 20, 24, 30, 32, 36, 40, 48):
        _x0, left, _x2, _x3, _top, _bottom, width, *_dot = brand.PULSES[size]
        row = [brand.icon_image(size).getpixel((x, size // 2)) for x in range(size)]
        first, last = int(left - width / 2), int(left + width / 2)
        assert set(row[first:last]) == {brand.rgba(brand.PULSE)}
        assert set(row[1:first]) == {brand.rgba(brand.TILE)}


def test_a_round_mask_never_cuts_the_guides_home_screen_icon() -> None:
    with Image.open(GUIDE / "icon-maskable-512.png") as icon:
        assert icon.mode == "RGB" and icon.size == (512, 512)
        tile, middle, safe = brand.rgba(brand.TILE)[:3], 255.5, 0.4 * 512
        painted = [(x, y) for x in range(512) for y in range(512) if icon.getpixel((x, y)) != tile]
    assert painted
    assert max((x - middle) ** 2 + (y - middle) ** 2 for x, y in painted) <= safe**2


def test_the_status_icon_uses_the_same_drawings() -> None:
    from beatneat.ui import tray_icon

    shared = brand.PULSES.keys() & tray_icon.PULSES.keys()
    assert {16, 20, 24, 32, 40, 48} <= shared
    for size in shared:
        assert tray_icon.PULSES[size] == brand.PULSES[size]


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

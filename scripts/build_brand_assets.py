"""Build the BeatNeat "Pulse N" artwork offline with --write, or verify it with --check.

This adapts the approved build_assets.py. The four outlines used to draw the name are
frozen in beatneat_outlines.json so builds don't need an installed font or FontTools.
Coordinates are in font units, with quadratic curves split at their implicit midpoints.
The Manrope Bold outlines (weight 700) come from google/fonts ofl/manrope at
b31870aff700ab7a1d74fa0c6887d95beb9e0037, Manrope[wght].ttf SHA-256
3ae11c49db0455a3cc33e37d380f20fdb8c7f8b41dc07625c177e3d87a9d6ae6.
Copyright 2018 The Manrope Project Authors, SIL Open Font License 1.1 (Manrope-OFL.txt).
"""

from __future__ import annotations

import argparse
import json
import math
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src/beatneat/assets"
PREVIEW = ROOT / "docs/images/beatneat-preview.png"
PREVIEW_DAYLIGHT = ROOT / "docs/images/beatneat-preview-light.png"
GUIDE = ROOT / "scripts/guide_site/theme"
OUTLINES = Path(__file__).with_name("beatneat_outlines.json")

type Shape = dict[str, Any]
type Point = tuple[float, float]

# palette (from the chosen board)
TILE = "#0E1020"
TILE_EDGE = "#424A88"
GLOW = "#202660"
PULSE = "#7C8CF8"
DOT = "#B7A6FF"
INK_ON_DARK = "#E8ECF4"
INK_ON_LIGHT = "#171A22"
PULSE_ON_LIGHT = "#4555D8"
PAGE_DARK = "#111621"
PAGE_LIGHT = "#FFFFFF"

# The icon. The tile fills the whole square, and the mark has its own drawing for each small size.
# The small drawings sit on whole pixels, so nothing is blurred at the size they are made for.
# The large drawing (64 px and up) adds a glow, which ends inside the tile. Its lines are on
# whole pixels at 64 and 128 px too.
# (lead-in x, left stem x, right stem x, lead-out x, top y, bottom y, line width, dot x, y, radius)
type Pulse = tuple[float, float, float, float, float, float, float, float, float, float]
PULSES: dict[int, Pulse] = {
    16: (2, 5, 11, 13, 4, 12, 2, 13, 4, 2),
    20: (2.5, 6.5, 13.5, 16.5, 4.5, 15.5, 3, 16.5, 4.5, 2.5),
    24: (3.5, 7.5, 16.5, 20.5, 5.5, 18.5, 3, 20.5, 5.5, 2.5),
    30: (4, 9, 21, 25, 8, 22, 4, 25, 8, 3),
    32: (4, 10, 22, 27, 8, 24, 4, 27, 8, 3),
    36: (4.5, 11.5, 24.5, 30.5, 9.5, 26.5, 5, 30.5, 9.5, 3.5),
    40: (5.5, 12.5, 27.5, 34.5, 10.5, 29.5, 5, 34.5, 10.5, 3.5),
    48: (6, 15, 33, 41, 12, 36, 6, 41, 12, 4),
    256: (34, 82, 174, 218, 62, 194, 28, 218, 62, 18),
}
RADII = {16: 3.5, 20: 4.5, 24: 5.5, 30: 6.5, 32: 7, 36: 8, 40: 9, 48: 10.5, 256: 56}
LARGE = 256
GLOW_WIDTH = 44
MASK_SCALE = 0.74


def pulse_shapes(grid: int, *, glow: float = 0) -> list[Shape]:
    x0, x1, x2, x3, top, bottom, width, dot_x, dot_y, radius = PULSES[grid]
    points = [(x0, bottom), (x1, bottom), (x1, top), (x2, bottom), (x2, top), (x3, top)]
    halo: list[Shape] = [{"t": "line", "pts": points, "w": glow, "stroke": GLOW}] if glow else []
    return [
        *halo,
        {"t": "line", "pts": points, "w": width, "stroke": PULSE},
        {"t": "dot", "c": (dot_x, dot_y), "r": radius, "fill": DOT},
    ]


def icon_shapes(grid: int, size: int = LARGE) -> list[Shape]:
    """The rounded icon, edge to edge. Its fine outline keeps the tile visible on dark tabs."""
    # Never thinner than a pixel, or the outline would fade between 64 and 96 px.
    edge = max(2.0, LARGE / size) if grid == LARGE else 1.0
    radius = RADII[grid]
    return [
        {"t": "rrect", "box": (0, 0, grid, grid), "r": radius, "fill": TILE_EDGE},
        {
            "t": "rrect",
            "box": (edge, edge, grid - edge, grid - edge),
            "r": radius - edge,
            "fill": TILE,
        },
        *pulse_shapes(grid, glow=GLOW_WIDTH if grid == LARGE else 0),
    ]


def square_shapes(scale: float) -> list[Shape]:
    """A full square for systems that cut the shape themselves, with a smaller mark if needed."""
    shapes = pulse_shapes(LARGE, glow=GLOW_WIDTH)
    _scale(shapes, scale, LARGE * (1 - scale) / 2)
    return [{"t": "rrect", "box": (0, 0, LARGE, LARGE), "r": 0, "fill": TILE}, *shapes]


def _scale(shapes: list[Shape], k: float, offset: float = 0) -> None:
    for shape in shapes:
        for key in ("r", "w"):
            if key in shape:
                shape[key] *= k
        for key in ("box", "c"):
            if key in shape:
                shape[key] = tuple(value * k + offset for value in shape[key])
        if "pts" in shape:
            shape["pts"] = [(x * k + offset, y * k + offset) for x, y in shape["pts"]]


# drawing to SVG
def num(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text if text else "0"


def shapes_svg(shapes: list[Shape], indent: str = "  ") -> str:
    out = []
    for s in shapes:
        if s["t"] == "rrect":
            x0, y0, x1, y1 = s["box"]
            out.append(
                f'{indent}<rect x="{num(x0)}" y="{num(y0)}" '
                f'width="{num(x1 - x0)}" height="{num(y1 - y0)}" '
                f'rx="{num(s["r"])}" fill="{s["fill"]}"/>'
            )
        elif s["t"] == "line":
            d = "M" + " L".join(f"{num(x)} {num(y)}" for x, y in s["pts"])
            cap = s.get("cap", "round")
            out.append(
                f'{indent}<path d="{d}" fill="none" stroke="{s["stroke"]}" '
                f'stroke-width="{num(s["w"])}" '
                f'stroke-linejoin="round" stroke-linecap="{cap}"/>'
            )
        elif s["t"] == "dot":
            out.append(
                f'{indent}<circle cx="{num(s["c"][0])}" cy="{num(s["c"][1])}" '
                f'r="{num(s["r"])}" fill="{s["fill"]}"/>'
            )
        elif s["t"] == "glyphs":
            out.append(f'{indent}<path d="{s["d"]}" fill="{s["fill"]}"/>')
    return "\n".join(out)


def svg_document(
    width: float,
    height: float,
    shapes: list[Shape],
    title: str,
    desc: str,
    *,
    px: tuple[int, int] | None = None,
) -> str:
    w, h = px or (round(width), round(height))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {num(width)} {num(height)}" '
        f'role="img" aria-labelledby="title description">\n'
        f'  <title id="title">{title}</title>\n'
        f'  <desc id="description">{desc}</desc>\n'
        f"{shapes_svg(shapes)}\n</svg>\n"
    )


# drawing to pixels (supersampled)
def rgba(colour: str, alpha: int = 255) -> tuple[int, int, int, int]:
    return (int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16), alpha)


def render(width: float, height: float, shapes: list[Shape], out_w: int, out_h: int) -> Image.Image:
    factor = 8 if max(out_w, out_h) <= 512 else 4
    big_w, big_h = out_w * factor, out_h * factor
    sx, sy = big_w / width, big_h / height
    image = Image.new("RGBA", (big_w, big_h), (0, 0, 0, 0))

    def layer() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        mask = Image.new("L", (big_w, big_h), 0)
        return mask, ImageDraw.Draw(mask)

    def put(mask: Image.Image, colour: str) -> None:
        # Each mask is binary. Supersampling smooths the edges on the final resize.
        image.paste(rgba(colour), (0, 0, big_w, big_h), mask)

    for s in shapes:
        mask, draw = layer()
        if s["t"] == "rrect":
            x0, y0, x1, y1 = s["box"]
            draw.rounded_rectangle(
                (x0 * sx, y0 * sy, x1 * sx - 1, y1 * sy - 1), radius=s["r"] * sx, fill=255
            )
            put(mask, s["fill"])
        elif s["t"] == "line":
            pts = [(x * sx, y * sy) for x, y in s["pts"]]
            half = s["w"] * sx / 2
            for (ax, ay), (bx, by) in pairwise(pts):
                dx, dy = bx - ax, by - ay
                length = (dx * dx + dy * dy) ** 0.5
                nx, ny = -dy / length * half, dx / length * half
                # Pillow counts a shape's last pixel too. Without this, a line on whole
                # pixels would smear into the next one.
                if dx == 0 or dy == 0:
                    draw.rectangle(
                        (
                            min(ax, bx) - abs(nx),
                            min(ay, by) - abs(ny),
                            max(ax, bx) + abs(nx) - 1,
                            max(ay, by) + abs(ny) - 1,
                        ),
                        fill=255,
                    )
                    continue
                draw.polygon(
                    [
                        (x - 0.5, y - 0.5)
                        for x, y in (
                            (ax + nx, ay + ny),
                            (bx + nx, by + ny),
                            (bx - nx, by - ny),
                            (ax - nx, ay - ny),
                        )
                    ],
                    fill=255,
                )
            round_caps = s.get("cap", "round") == "round"
            for index, (cx, cy) in enumerate(pts):
                if round_caps or 0 < index < len(pts) - 1:
                    draw.ellipse((cx - half, cy - half, cx + half - 1, cy + half - 1), fill=255)
            put(mask, s["stroke"])
        elif s["t"] == "dot":
            cx, cy, r = s["c"][0] * sx, s["c"][1] * sy, s["r"] * sx
            draw.ellipse((cx - r, cy - r, cx + r - 1, cy + r - 1), fill=255)
            put(mask, s["fill"])
        elif s["t"] == "glyphs":
            # The letters have overlapping contours. A non-zero winding fill
            # keeps their strokes solid where those contours overlap.
            rows: dict[int, list[tuple[float, int]]] = {}
            for contour in s["contours"]:
                pts = [(x * sx, y * sy) for x, y in contour]
                for (ax, ay), (bx, by) in pairwise(pts + pts[:1]):
                    if ay == by:
                        continue
                    direction = 1 if by > ay else -1
                    if direction < 0:
                        ax, ay, bx, by = bx, by, ax, ay
                    first = max(0, math.ceil(ay - 0.5))
                    last = min(big_h - 1, math.ceil(by - 0.5) - 1)
                    for row in range(first, last + 1):
                        rows.setdefault(row, []).append(
                            (ax + (row + 0.5 - ay) * (bx - ax) / (by - ay), direction)
                        )
            for row, crossings in rows.items():
                crossings.sort()
                winding, start = 0, 0.0
                for cross_x, direction in crossings:
                    before = winding
                    winding += direction
                    if before == 0 and winding != 0:
                        start = cross_x
                    elif before != 0 and winding == 0:
                        x_first, x_last = math.ceil(start - 0.5), math.ceil(cross_x - 0.5) - 1
                        if x_last >= x_first:
                            draw.rectangle((x_first, row, x_last, row), fill=255)
            put(mask, s["fill"])
    # A box filter is the exact share of each pixel. Sharper filters leave ghost lines.
    return image.resize((out_w, out_h), Image.Resampling.BOX)


# The Manrope letter positions are in units of 1/2000 em.
SCALE = 60 / 2000
CAP = 1440 * SCALE
ADVANCES = {"B": 1262, "e": 1204, "a": 1152, "t": 866, "N": 1436}
KERN_EA = -20
WORD_WIDTH = 4 + (sum(ADVANCES[ch] for ch in "BeatNeat") + 2 * KERN_EA) * SCALE
WORD_HEIGHT = CAP + 8
TILE_SIZE = WORD_HEIGHT * 1.9
TILE_OFFSET = TILE_SIZE * 1.16
LOCKUP_WIDTH = TILE_OFFSET + WORD_WIDTH


def wordmark(ink: str, pulse: str, *, beside_icon: bool) -> list[Shape]:
    """Keep exact quadratic curves in the SVG and sample them only for the bitmap."""
    outlines = json.loads(OUTLINES.read_text(encoding="utf-8"))
    x = 2.0 + (TILE_OFFSET if beside_icon else 0)
    baseline = 5.0 + CAP + ((TILE_SIZE - WORD_HEIGHT) / 2 if beside_icon else 0)
    paths: list[str] = []
    contours: list[list[Point]] = []
    # Match the font's stem width, increased by 12% for the pulse.
    stem = 240.662841796875 * SCALE
    for letter in "BeatNeat":
        if letter == "N":
            left = x + 140 * SCALE + stem / 2
            right = x + 1295.6639404296875 * SCALE - stem / 2
            n_points = [
                (left, baseline),
                (left, baseline - CAP + 2),
                (right, baseline - 2),
                (right, baseline - CAP),
            ]
        else:
            for op, *coords in outlines[letter]:
                paths.append(op)
                if op == "Z":
                    continue
                points = [
                    (x + coords[i] * SCALE, baseline - coords[i + 1] * SCALE)
                    for i in range(0, len(coords), 2)
                ]
                paths.append(" ".join(f"{num(px)} {num(py)}" for px, py in points))
                if op == "M":
                    contours.append(points)
                elif op == "L":
                    contours[-1].extend(points)
                elif op == "Q":
                    ax, ay = contours[-1][-1]
                    (bx, by), (cx, cy) = points
                    for step in range(1, 17):
                        t = step / 16
                        u = 1 - t
                        contours[-1].append(
                            (
                                u * u * ax + 2 * u * t * bx + t * t * cx,
                                u * u * ay + 2 * u * t * by + t * t * cy,
                            )
                        )
                else:
                    raise ValueError(f"Unsupported outline command {op}")
        x += ADVANCES[letter] * SCALE
        if letter == "e":
            x += KERN_EA * SCALE
    return [
        {"t": "glyphs", "d": "".join(paths), "contours": contours, "fill": ink},
        {"t": "line", "pts": n_points, "w": stem * 1.12, "stroke": pulse, "cap": "butt"},
    ]


def lockup(ink: str, pulse: str) -> list[Shape]:
    """Scale the large icon and place it next to the name."""
    shapes = icon_shapes(LARGE)
    _scale(shapes, TILE_SIZE / LARGE)
    return shapes + wordmark(ink, pulse, beside_icon=True)


def icon_image(size: int) -> Image.Image:
    grid = size if size in PULSES else LARGE
    return render(grid, grid, icon_shapes(grid, size), size, size)


def outputs() -> dict[Path, bytes]:
    """Build all files in memory, including individually drawn small icon frames."""
    files: dict[Path, bytes] = {}
    for grid, suffix in ((LARGE, ""), (48, "-medium"), (16, "-small")):
        files[ASSETS / f"beatneat-icon{suffix}.svg"] = svg_document(
            grid,
            grid,
            icon_shapes(grid),
            "BeatNeat application icon",
            "A pulse line that draws the letter N and ends on a beat dot, on a dark rounded tile.",
            px=(512, 512),
        ).encode()
    # Windows shows 16, 24 and 48 px icons, at 100, 125, 150 and 200 % of that size.
    ico_sizes = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 96, 128, 256)
    images = {size: icon_image(size) for size in (*ico_sizes, 512, 1024)}
    ico = BytesIO()
    images[256].save(
        ico,
        format="ICO",
        sizes=[(s, s) for s in ico_sizes],
        append_images=[images[s] for s in ico_sizes if s != 256],
    )
    files[ASSETS / "beatneat.ico"] = ico.getvalue()
    icns = BytesIO()
    images[1024].save(icns, format="ICNS", append_images=list(images.values()))
    files[ASSETS / "beatneat.icns"] = icns.getvalue()

    # The guide website. Phones and tablets cut their own shape out of a full square. A mask can
    # be a circle of 80% of the width, so the mark in that picture is smaller.
    touch = render(LARGE, LARGE, square_shapes(1), 180, 180)
    masked = render(LARGE, LARGE, square_shapes(MASK_SCALE), 512, 512)
    for name, picture in (
        ("favicon-32.png", images[32]),
        ("apple-touch-icon.png", touch.convert("RGB")),
        ("icon-192.png", icon_image(192)),
        ("icon-512.png", images[512]),
        ("icon-maskable-512.png", masked.convert("RGB")),
    ):
        png = BytesIO()
        picture.save(png, format="PNG", optimize=True)
        files[GUIDE / name] = png.getvalue()

    for theme, ink, pulse, surface, preview_path in (
        ("dark", INK_ON_DARK, PULSE, PAGE_DARK, PREVIEW),
        ("light", INK_ON_LIGHT, PULSE_ON_LIGHT, PAGE_LIGHT, PREVIEW_DAYLIGHT),
    ):
        files[ASSETS / f"beatneat-wordmark-{theme}.svg"] = svg_document(
            WORD_WIDTH,
            WORD_HEIGHT,
            wordmark(ink, pulse, beside_icon=False),
            "BeatNeat",
            "The BeatNeat wordmark: the N is one pulse stroke.",
            px=(round(WORD_WIDTH * 4), round(WORD_HEIGHT * 4)),
        ).encode()
        combined = lockup(ink, pulse)
        files[ASSETS / f"beatneat-lockup-{theme}.svg"] = svg_document(
            LOCKUP_WIDTH,
            TILE_SIZE,
            combined,
            "BeatNeat",
            "The BeatNeat icon beside the wordmark.",
            px=(round(LOCKUP_WIDTH * 3), round(TILE_SIZE * 3)),
        ).encode()
        # Leave at least half an icon's height clear on every side.
        width = 960
        height = round(width * TILE_SIZE / LOCKUP_WIDTH)
        page = Image.new("RGBA", (1280, 640), rgba(surface))
        logo = render(LOCKUP_WIDTH, TILE_SIZE, combined, width, height)
        page.alpha_composite(logo, ((page.width - width) // 2, (page.height - height) // 2))
        preview = BytesIO()
        page.convert("RGB").save(preview, format="PNG")
        files[preview_path] = preview.getvalue()
    return files


def _same_pixels(path: Path, generated: bytes) -> bool:
    """PNG compression differs across platforms. Require every frame and pixel to match."""
    fmt = path.suffix[1:].upper()
    if fmt not in {"ICO", "ICNS", "PNG"}:
        return False
    with (
        Image.open(path, formats=[fmt]) as saved,
        Image.open(BytesIO(generated), formats=[fmt]) as expected,
    ):
        if (saved.size, saved.mode, saved.info) != (expected.size, expected.mode, expected.info):
            return False
        if fmt == "PNG":
            return saved.tobytes() == expected.tobytes()
        source = saved.ico if fmt == "ICO" else saved.icns
        target = expected.ico if fmt == "ICO" else expected.icns
        for size in expected.info["sizes"]:
            left, right = source.getimage(size), target.getimage(size)
            if (
                left.size != right.size
                or left.mode != right.mode
                or left.tobytes() != right.tobytes()
            ):
                return False
        return True


def stale_files(files: dict[Path, bytes]) -> list[Path]:
    stale = []
    for path, data in files.items():
        try:
            if path.read_bytes() == data or _same_pixels(path, data):
                continue
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            pass
        stale.append(path)
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="rebuild the brand files")
    group.add_argument("--check", action="store_true", help="fail if a file differs")
    args = parser.parse_args(argv)
    files = outputs()
    if args.write:
        for path, data in files.items():
            path.write_bytes(data)
        print(f"Wrote {len(files)} brand files.")
        return 0
    stale = stale_files(files)
    if stale:
        print("Run scripts/build_brand_assets.py --write to update these files:")
        for path in stale:
            print(f"  {path.relative_to(ROOT).as_posix()}")
        return 1
    print(f"{len(files)} brand files current.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

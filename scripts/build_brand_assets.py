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
OUTLINES = Path(__file__).with_name("beatneat_outlines.json")

type Shape = dict[str, Any]
type Point = tuple[float, float]

# palette (from the chosen board)
TILE = "#0E1020"
TILE_EDGE = "#2A2F55"
GLOW = "#202660"
PULSE = "#7C8CF8"
DOT = "#B7A6FF"
INK_ON_DARK = "#E8ECF4"
INK_ON_LIGHT = "#171A22"
PULSE_ON_LIGHT = "#4555D8"
PAGE_DARK = "#111621"
PAGE_LIGHT = "#FFFFFF"

# the icon, three drawings
# Large (64 px and up): 256 grid, soft glow under the pulse.
# Medium (40 and 48 px): 256 grid, no glow, a heavier line and dot, a stronger edge.
# Small (16 to 32 px): its own 16 grid, snapped for sharp edges.
PULSE_256 = [(44, 164), (82, 164), (82, 92), (174, 164), (174, 92), (212, 92)]
PULSE_16 = [(2.5, 11.0), (5.0, 11.0), (5.0, 5.0), (11.0, 11.0), (11.0, 5.0), (13.0, 5.0)]


def icon_shapes(kind: str) -> tuple[float, list[Shape]]:
    """Return (grid size, shapes) for one of the three icon drawings."""
    if kind == "large":
        return 256.0, [
            {"t": "rrect", "box": (16, 16, 240, 240), "r": 52, "fill": TILE},
            {
                "t": "rrect",
                "box": (16.5, 16.5, 239.5, 239.5),
                "r": 51.5,
                "stroke": TILE_EDGE,
                "w": 1,
            },
            {"t": "line", "pts": PULSE_256, "w": 40, "stroke": GLOW},
            {"t": "line", "pts": PULSE_256, "w": 20, "stroke": PULSE},
            {"t": "dot", "c": (212, 92), "r": 13, "fill": DOT},
        ]
    if kind == "medium":
        return 256.0, [
            {"t": "rrect", "box": (16, 16, 240, 240), "r": 52, "fill": TILE},
            {"t": "rrect", "box": (16, 16, 240, 240), "r": 52, "stroke": TILE_EDGE, "w": 4},
            {"t": "line", "pts": PULSE_256, "w": 24, "stroke": PULSE},
            {"t": "dot", "c": (212, 92), "r": 16, "fill": DOT},
        ]
    if kind == "small":
        return 16.0, [
            {"t": "rrect", "box": (0.5, 0.5, 15.5, 15.5), "r": 3.5, "fill": TILE},
            {"t": "rrect", "box": (0.5, 0.5, 15.5, 15.5), "r": 3.5, "stroke": TILE_EDGE, "w": 0.5},
            {"t": "line", "pts": PULSE_16, "w": 2.0, "stroke": PULSE},
            {"t": "dot", "c": (13.0, 5.0), "r": 1.5, "fill": DOT},
        ]
    raise ValueError(kind)


def kind_for(size: int) -> str:
    return "small" if size <= 32 else "medium" if size <= 48 else "large"


# drawing to SVG
def num(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text if text else "0"


def shapes_svg(shapes: list[Shape], indent: str = "  ") -> str:
    out = []
    for s in shapes:
        if s["t"] == "rrect":
            x0, y0, x1, y1 = s["box"]
            paint = (
                f'fill="{s["fill"]}"'
                if "fill" in s
                else f'fill="none" stroke="{s["stroke"]}" stroke-width="{num(s["w"])}"'
            )
            out.append(
                f'{indent}<rect x="{num(x0)}" y="{num(y0)}" '
                f'width="{num(x1 - x0)}" height="{num(y1 - y0)}" '
                f'rx="{num(s["r"])}" {paint}/>'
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
            if "fill" in s:
                draw.rounded_rectangle(
                    (x0 * sx, y0 * sy, x1 * sx - 1, y1 * sy - 1), radius=s["r"] * sx, fill=255
                )
                put(mask, s["fill"])
            else:
                half = s["w"] / 2
                draw.rounded_rectangle(
                    (
                        (x0 - half) * sx,
                        (y0 - half) * sy,
                        (x1 + half) * sx - 1,
                        (y1 + half) * sy - 1,
                    ),
                    radius=(s["r"] + half) * sx,
                    fill=255,
                )
                draw.rounded_rectangle(
                    (
                        (x0 + half) * sx,
                        (y0 + half) * sy,
                        (x1 - half) * sx - 1,
                        (y1 - half) * sy - 1,
                    ),
                    radius=max(0.0, (s["r"] - half)) * sx,
                    fill=0,
                )
                put(mask, s["stroke"])
        elif s["t"] == "line":
            pts = [(x * sx, y * sy) for x, y in s["pts"]]
            half = s["w"] * sx / 2
            for (ax, ay), (bx, by) in pairwise(pts):
                dx, dy = bx - ax, by - ay
                length = (dx * dx + dy * dy) ** 0.5
                nx, ny = -dy / length * half, dx / length * half
                draw.polygon(
                    [
                        (ax + nx, ay + ny),
                        (bx + nx, by + ny),
                        (bx - nx, by - ny),
                        (ax - nx, ay - ny),
                    ],
                    fill=255,
                )
            round_caps = s.get("cap", "round") == "round"
            for index, (cx, cy) in enumerate(pts):
                if round_caps or 0 < index < len(pts) - 1:
                    draw.ellipse((cx - half, cy - half, cx + half, cy + half), fill=255)
            put(mask, s["stroke"])
        elif s["t"] == "dot":
            cx, cy, r = s["c"][0] * sx, s["c"][1] * sy, s["r"] * sx
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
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
    return image.resize((out_w, out_h), Image.Resampling.LANCZOS)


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
    grid, shapes = icon_shapes("large")
    k = TILE_SIZE / grid
    for shape in shapes:
        for key in ("r", "w"):
            if key in shape:
                shape[key] *= k
        for key in ("box", "c"):
            if key in shape:
                shape[key] = tuple(value * k for value in shape[key])
        if "pts" in shape:
            shape["pts"] = [(x * k, y * k) for x, y in shape["pts"]]
    return shapes + wordmark(ink, pulse, beside_icon=True)


def icon_image(size: int) -> Image.Image:
    grid, shapes = icon_shapes(kind_for(size))
    return render(grid, grid, shapes, size, size)


def outputs() -> dict[Path, bytes]:
    """Build all files in memory, including individually drawn small icon frames."""
    files: dict[Path, bytes] = {}
    for kind, suffix in (("large", ""), ("medium", "-medium"), ("small", "-small")):
        grid, shapes = icon_shapes(kind)
        files[ASSETS / f"beatneat-icon{suffix}.svg"] = svg_document(
            grid,
            grid,
            shapes,
            "BeatNeat application icon",
            "A pulse line that draws the letter N and ends on a beat dot, on a dark rounded tile.",
            px=(512, 512),
        ).encode()
    ico_sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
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

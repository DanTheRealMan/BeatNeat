"""A locally generated text cover: the album and artist set in clean type (0.7.86).

The last kind of representative cover (``generated_text_cover``): when no original front, no
cover of the act's own albums, no photo of the act and no free-licensed image of what the words
name is offered, a square image with the album and artist text stands in for a cover. It is
always marked generated and representative; it never claims to be the release's front.

The image is deterministic: the same album, artist and year give the same bytes with the same
Pillow build (the bundled scalable font of ``ImageFont.load_default``, a background colour from a
fixed palette chosen by the text's SHA-256, PNG without timestamps). Its address is the
specification itself, ``mp3gen:text-cover/v1/<base64url JSON>``, so the image can be drawn again
from a pin, the journal or the reviewed-cover store's source URL without any state; the
``generated`` image client draws it instead of downloading anything. A Pillow upgrade that draws
the text a few pixels differently is still the reviewed cover by its perceptual hash.

0.7.90 (part B): Pillow's bundled font (Aileron) has Basic Latin only, so accented and Cyrillic
letters were drawn as empty boxes. Text the bundled font covers is drawn
exactly as before (the same bytes); other text is drawn with the first installed font that covers
all of it (Segoe UI or Arial on Windows, DejaVu Sans or Noto Sans on Linux, Arial Unicode on
macOS ...), letter by letter with the next font that has the glyph when no one font covers it
(CJK beside Latin). Such a cover is deterministic per machine (its installed fonts); a letter no
font has is drawn as the last font's box. ``album`` is the headline: the album, the title, or
the act itself for an artist-only cover (0.7.90 part B; the artist line is then empty).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import sys
import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Final

from PIL import Image, ImageDraw, ImageFont

from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes

GENERATED_PROVIDER: Final = "generated"
GENERATED_PROVIDER_NAME: Final = "Generated text cover"
GENERATED_SCHEME: Final = "mp3gen"
GENERATED_STYLE: Final = "text-cover/v1"
GENERATED_SIZE: Final = 1000
_PREFIX: Final = f"{GENERATED_SCHEME}:{GENERATED_STYLE}/"
_MAX_TEXT: Final = 200
_MAX_URL: Final = 2_048
_YEAR = re.compile(r"\d{4}")
_ENCODED = re.compile(r"[A-Za-z0-9_-]{4,1900}")
# Deep, quiet backgrounds; the text is a warm off-white and the rule a lighter tint.
_PALETTE: Final[tuple[tuple[int, int, int], ...]] = (
    (32, 46, 74),
    (54, 34, 58),
    (28, 64, 60),
    (78, 40, 34),
    (40, 52, 36),
    (62, 54, 30),
    (36, 38, 44),
    (24, 54, 82),
    (72, 30, 52),
    (46, 70, 66),
    (86, 58, 36),
    (50, 44, 80),
)
_TEXT: Final = (245, 241, 232)
_MARGIN: Final = 90
# 0.7.90 (part B): installed fonts tried, in order, for text the bundled font cannot draw. Wide
# coverage first (Latin with every accent, Greek, Cyrillic), then scripts the first ones lack.
_FALLBACK_FONT_FILES: Final[tuple[str, ...]] = (
    # Windows (the Fonts folder)
    "segoeui.ttf",
    "arial.ttf",
    "tahoma.ttf",
    "seguisym.ttf",
    "msyh.ttc",
    "YuGothR.ttc",
    "msgothic.ttc",
    "malgun.ttf",
    "Nirmala.ttc",
    "Nirmala.ttf",
    "ebrima.ttf",
    # Linux (fontconfig's usual folders)
    "DejaVuSans.ttf",
    "NotoSans-Regular.ttf",
    "LiberationSans-Regular.ttf",
    "FreeSans.ttf",
    "NotoSansCJK-Regular.ttc",
    "NotoSansCJKsc-Regular.otf",
    "wqy-microhei.ttc",
    # macOS
    "Arial Unicode.ttf",
    "Helvetica.ttc",
    "PingFang.ttc",
    "AppleSDGothicNeo.ttc",
)
_FONT_DIRECTORIES_POSIX: Final[tuple[str, ...]] = (
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "/Library/Fonts",
    "/System/Library/Fonts",
)
# A character no font maps: its rendering is the font's missing-glyph box.
_MISSING_PROBE: Final = "\uffff"


class GeneratedCoverError(ValueError):
    """A generated-cover address is malformed or names text out of bounds."""


@dataclass(frozen=True, slots=True)
class GeneratedCoverSpec:
    """What a generated text cover shows: the album (or title), the artist and the year."""

    album: str
    artist: str = ""
    year: str | None = None

    def __post_init__(self) -> None:
        for name, value in (("album", self.album), ("artist", self.artist)):
            if not isinstance(value, str) or len(value) > _MAX_TEXT or "\x00" in value:
                raise GeneratedCoverError(
                    f"A generated cover's {name} is text of at most {_MAX_TEXT} characters."
                )
        if not self.album.strip():
            raise GeneratedCoverError("A generated cover needs the album (or title) text.")
        if self.year is not None and _YEAR.fullmatch(self.year) is None:
            raise GeneratedCoverError("A generated cover's year is four digits.")

    @classmethod
    def of(
        cls, *, album: str | None, artist: str | None, date: str | None = None
    ) -> GeneratedCoverSpec:
        """The spec for a track's album and act (whitespace folded, the date's year)."""

        year = None if not date else (date.strip()[:4] or None)
        return cls(
            album=" ".join((album or "").split())[:_MAX_TEXT],
            artist=" ".join((artist or "").split())[:_MAX_TEXT],
            year=year if year is not None and _YEAR.fullmatch(year) else None,
        )

    def document(self) -> dict[str, Any]:
        result: dict[str, Any] = {"album": self.album, "artist": self.artist}
        if self.year is not None:
            result["year"] = self.year
        return result

    def url(self) -> str:
        """The image's self-describing address (``mp3gen:text-cover/v1/...``)."""

        payload = json.dumps(
            self.document(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        return _PREFIX + encoded

    def image_id(self) -> int:
        """A stable image id for this spec (positive, at most 2**56)."""

        digest = hashlib.sha256(self.url().encode("utf-8")).digest()
        return int.from_bytes(digest[:7], "big") + 1

    @classmethod
    def from_url(cls, url: str) -> GeneratedCoverSpec:
        if not isinstance(url, str) or len(url) > _MAX_URL or not url.startswith(_PREFIX):
            raise GeneratedCoverError("Not a generated text cover address.")
        encoded = url[len(_PREFIX) :]
        if _ENCODED.fullmatch(encoded) is None:
            raise GeneratedCoverError("A generated cover address is malformed.")
        try:
            raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            document = json.loads(raw.decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
            raise GeneratedCoverError("A generated cover address is malformed.") from exc
        if not isinstance(document, dict) or not set(document) <= {"album", "artist", "year"}:
            raise GeneratedCoverError("A generated cover address names unknown fields.")
        album, artist, year = (
            document.get("album"),
            document.get("artist", ""),
            document.get("year"),
        )
        if not isinstance(album, str) or not isinstance(artist, str):
            raise GeneratedCoverError("A generated cover address names its text.")
        if year is not None and not isinstance(year, str):
            raise GeneratedCoverError("A generated cover's year is text.")
        spec = cls(album=album, artist=artist, year=year)
        if spec.url() != url:
            # One canonical address per image: the store, the journal and a pin agree.
            raise GeneratedCoverError("A generated cover address is not canonical.")
        return spec


def generated_cover_url_permitted(url: str) -> bool:
    """Whether ``url`` is a canonical generated-cover address."""

    try:
        GeneratedCoverSpec.from_url(url)
    except GeneratedCoverError:
        return False
    return True


def render_generated_cover(spec: GeneratedCoverSpec, *, size: int = GENERATED_SIZE) -> bytes:
    """Draw the cover: the album large and centred, a rule, the artist and year below (PNG)."""

    if not 300 <= size <= 3000:
        raise GeneratedCoverError("A generated cover is 300-3,000 pixels square.")
    scale = size / GENERATED_SIZE
    digest = hashlib.sha256(spec.url().encode("utf-8")).digest()
    background = _PALETTE[digest[0] % len(_PALETTE)]
    rule = tuple(min(255, channel + 70) for channel in background)
    image = Image.new("RGB", (size, size), background)
    draw = ImageDraw.Draw(image)
    margin = round(_MARGIN * scale)
    width = size - 2 * margin
    family = _family_for(f"{spec.album} {spec.artist}")
    title_lines, title_font = _fitted_lines(
        draw,
        spec.album,
        width,
        start=round(118 * scale),
        minimum=round(44 * scale),
        max_lines=5,
        family=family,
    )
    line_gap = round(title_font.size * 0.18)
    title_height = sum(_text_height(draw, line, title_font) for line in title_lines) + line_gap * (
        len(title_lines) - 1
    )
    footer = " · ".join(part for part in (spec.artist, spec.year or "") if part)
    footer_lines: list[str] = []
    footer_font = family.face(round(54 * scale))
    if footer:
        footer_lines, footer_font = _fitted_lines(
            draw,
            footer,
            width,
            start=round(54 * scale),
            minimum=round(30 * scale),
            max_lines=2,
            family=family,
        )
    footer_height = sum(_text_height(draw, line, footer_font) for line in footer_lines)
    rule_gap = round(46 * scale)
    block = title_height + (rule_gap * 2 + round(4 * scale) + footer_height if footer_lines else 0)
    top = max(margin, (size - block) // 2 - round(20 * scale))
    y = top
    for line in title_lines:
        y = _draw_centred(draw, line, title_font, y, size, stroke=max(1, round(1.2 * scale)))
        y += line_gap
    if footer_lines:
        y += rule_gap - line_gap
        rule_width = round(160 * scale)
        draw.rectangle(
            ((size - rule_width) // 2, y, (size + rule_width) // 2, y + round(4 * scale)),
            fill=rule,
        )
        y += round(4 * scale) + rule_gap
        for line in footer_lines:
            y = _draw_centred(draw, line, footer_font, y, size, stroke=0)
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=False, compress_level=9)
    return buffer.getvalue()


class GeneratedCoverImageClient:
    """The ``generated`` provider's image client: it draws the cover its address describes."""

    def __init__(self, *, size: int = GENERATED_SIZE) -> None:
        self._size = size

    def fetch(
        self,
        url: str,
        *,
        maximum_bytes: int,
        is_cancelled: Callable[[], bool] | None = None,
        use_cache: bool = True,
    ) -> ArtworkImageBytes:
        del use_cache  # drawn again every time; nothing is cached
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Generated cover drawing was cancelled.")
        spec = GeneratedCoverSpec.from_url(url)
        data = render_generated_cover(spec, size=self._size)
        if len(data) > maximum_bytes:
            raise GeneratedCoverError("The generated cover exceeds the image size limit.")
        return validate_artwork_bytes(url=url, content_type="image/png", data=data, final_url=url)


def _fitted_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    width: int,
    *,
    start: int,
    minimum: int,
    max_lines: int,
    family: _Family | None = None,
) -> tuple[list[str], _Face]:
    """The largest font (``start`` down to ``minimum``) whose wrapped lines fit ``width``."""

    chosen = family if family is not None else _family_for(text)
    size = start
    while True:
        font = chosen.face(size)
        lines = _wrapped(draw, text, font, width)
        if (
            len(lines) <= max_lines
            and all(_text_width(draw, line, font) <= width for line in lines)
        ) or (size <= minimum):
            break
        size = max(minimum, size - max(2, size // 12))
    if len(lines) > max_lines:
        lines = [
            *lines[: max_lines - 1],
            _ellipsized(draw, " ".join(lines[max_lines - 1 :]), font, width),
        ]
    lines = [
        line if _text_width(draw, line, font) <= width else _ellipsized(draw, line, font, width)
        for line in lines
    ]
    return lines, font


def _wrapped(draw: ImageDraw.ImageDraw, text: str, font: _Face, width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if not current or _text_width(draw, candidate, font) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _ellipsized(draw: ImageDraw.ImageDraw, text: str, font: _Face, width: int) -> str:
    value = text
    while value and _text_width(draw, value + "…", font) > width:
        value = value[:-1]
    return value.rstrip() + "…"


def _font(size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.load_default(size=size)
    if not isinstance(font, ImageFont.FreeTypeFont):  # pragma: no cover - Pillow without FreeType
        raise GeneratedCoverError("Generated covers need Pillow's FreeType support.")
    return font


# -- fonts (0.7.90 part B) -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _FontSource:
    """One font a cover may draw with: Pillow's bundled one (``path`` None) or a file."""

    path: str | None
    index: int = 0

    def load(self, size: int) -> ImageFont.FreeTypeFont:
        if self.path is None:
            return _font(size)
        return ImageFont.truetype(self.path, size=size, index=self.index)


_BUNDLED: Final = _FontSource(None)
_PROBE_SIZE: Final = 48
_coverage_lock = threading.Lock()
_coverage: dict[tuple[_FontSource, str], bool] = {}
_installed: list[_FontSource] | None = None


def _font_directories() -> list[Path]:
    directories: list[Path] = []
    if sys.platform == "win32":
        windows = os.environ.get("WINDIR") or os.environ.get("SYSTEMROOT") or "C:/Windows"
        directories.append(Path(windows) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            directories.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    else:
        directories.extend(Path(item) for item in _FONT_DIRECTORIES_POSIX)
        directories.append(Path.home() / ".fonts")
        directories.append(Path.home() / ".local" / "share" / "fonts")
    return [item for item in directories if item.is_dir()]


def installed_fallback_fonts() -> tuple[str, ...]:
    """The installed fonts generated covers fall back to, in order (their file paths)."""

    return tuple(source.path for source in _installed_sources() if source.path is not None)


def _installed_sources() -> list[_FontSource]:
    global _installed
    with _coverage_lock:
        if _installed is not None:
            return list(_installed)
    wanted = {name.casefold(): rank for rank, name in enumerate(_FALLBACK_FONT_FILES)}
    ranked: dict[int, str] = {}
    for directory in _font_directories():
        try:
            entries = (
                [entry for entry in directory.iterdir() if entry.is_file()]
                if sys.platform == "win32"
                else [entry for entry in directory.rglob("*") if entry.is_file()]
            )
        except OSError:
            continue
        for entry in entries:
            rank = wanted.get(entry.name.casefold())
            if rank is not None and rank not in ranked:
                ranked[rank] = str(entry)
    found: list[_FontSource] = []
    for rank in sorted(ranked):
        source = _FontSource(ranked[rank])
        try:
            source.load(_PROBE_SIZE)
        except (OSError, ValueError):
            continue
        found.append(source)
    with _coverage_lock:
        _installed = found
    return list(found)


def _glyph_signature(font: ImageFont.FreeTypeFont, character: str) -> tuple[Any, ...]:
    mask, offset = font.getmask2(character, mode="L")
    return (mask.size, offset, bytes(mask))


def _covers(source: _FontSource, character: str) -> bool:
    """Whether ``source`` has a glyph for ``character`` (not its missing-glyph box)."""

    if character.isspace() or unicodedata.category(character) in {"Cc", "Cf", "Mn", "Me"}:
        return True
    key = (source, character)
    with _coverage_lock:
        known = _coverage.get(key)
    if known is not None:
        return known
    try:
        font = source.load(_PROBE_SIZE)
        drawn = _glyph_signature(font, character)
        result = drawn != _glyph_signature(font, _MISSING_PROBE) and drawn[0] != (0, 0)
    except (OSError, ValueError):
        result = False
    with _coverage_lock:
        _coverage[key] = result
    return result


class _Family:
    """The fonts one cover draws with: the first covers the text when one font does; a letter it
    lacks is drawn with the next font that has it."""

    def __init__(self, sources: Sequence[_FontSource]) -> None:
        self.sources = tuple(sources)

    def face(self, size: int) -> _Face:
        return _Face(self, size)

    def source_for(self, character: str) -> int:
        for index, source in enumerate(self.sources):
            if _covers(source, character):
                return index
        return len(self.sources) - 1


def _family_for(text: str) -> _Family:
    """The fonts for ``text``: the bundled font when it covers every letter (the covers of
    0.7.86-0.7.89, byte for byte), else the first installed font that covers every letter, else
    the installed font covering the most letters first, then the others and the bundled one."""

    characters = sorted(set(unicodedata.normalize("NFC", text)))
    if all(_covers(_BUNDLED, character) for character in characters):
        return _Family((_BUNDLED,))
    installed = _installed_sources()
    for source in installed:
        if all(_covers(source, character) for character in characters):
            return _Family((source,))
    ordered = sorted(
        installed, key=lambda source: -sum(_covers(source, item) for item in characters)
    )
    return _Family((*ordered, _BUNDLED))


class _Face:
    """A family at one size: measures and draws a line, each run of letters in the font that
    has them."""

    def __init__(self, family: _Family, size: int) -> None:
        self.family = family
        self.size = size
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}

    def font(self, index: int = 0) -> ImageFont.FreeTypeFont:
        loaded = self._fonts.get(index)
        if loaded is None:
            loaded = self.family.sources[index].load(self.size)
            self._fonts[index] = loaded
        return loaded

    def runs(self, text: str) -> list[tuple[int, str]]:
        if len(self.family.sources) == 1:
            return [(0, text)]
        runs: list[tuple[int, str]] = []
        for character in text:
            index = (
                runs[-1][0]
                if runs and (character.isspace() or unicodedata.combining(character))
                else self.family.source_for(character)
            )
            if runs and runs[-1][0] == index:
                runs[-1] = (index, runs[-1][1] + character)
            else:
                runs.append((index, character))
        return runs

    def getmetrics(self) -> tuple[int, int]:
        metrics = [self.font(index).getmetrics() for index in range(len(self.family.sources))]
        return max(item[0] for item in metrics), max(item[1] for item in metrics)

    def width(self, draw: ImageDraw.ImageDraw, text: str) -> float:
        return float(
            sum(draw.textlength(part, font=self.font(index)) for index, part in self.runs(text))
        )

    def draw(self, draw: ImageDraw.ImageDraw, x: float, y: int, text: str, *, stroke: int) -> None:
        if len(self.family.sources) == 1:
            # One font: drawn exactly as 0.7.86-0.7.89 drew every cover.
            draw.text(
                (x, y),
                text,
                font=self.font(0),
                fill=_TEXT,
                stroke_width=stroke,
                stroke_fill=_TEXT,
            )
            return
        baseline = y + self.getmetrics()[0]
        for index, part in self.runs(text):
            font = self.font(index)
            draw.text(
                (x, baseline),
                part,
                font=font,
                fill=_TEXT,
                stroke_width=stroke,
                stroke_fill=_TEXT,
                anchor="ls",
            )
            x += float(draw.textlength(part, font=font))


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: _Face) -> float:
    return font.width(draw, text)


def _text_height(draw: ImageDraw.ImageDraw, text: str, font: _Face) -> int:
    del text
    ascent, descent = font.getmetrics()
    return int(ascent + descent)


def _draw_centred(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: _Face,
    y: int,
    size: int,
    *,
    stroke: int,
) -> int:
    width = _text_width(draw, text, font)
    font.draw(draw, (size - width) / 2, y, text, stroke=stroke)
    return y + _text_height(draw, text, font)


__all__ = [
    "GENERATED_PROVIDER",
    "GENERATED_PROVIDER_NAME",
    "GENERATED_SCHEME",
    "GeneratedCoverError",
    "GeneratedCoverImageClient",
    "GeneratedCoverSpec",
    "generated_cover_url_permitted",
    "installed_fallback_fonts",
    "render_generated_cover",
]

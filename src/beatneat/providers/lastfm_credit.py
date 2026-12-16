"""Display-only Last.fm links. A credit never requests a page or authorizes a fetch."""

from __future__ import annotations

import re
from urllib.parse import quote_plus, unquote_plus

HOME = "https://www.last.fm/"
CREDIT = "Data from Last.fm"
ATTRIBUTION = "Powered by AudioScrobbler and Last.fm"
_PAGE = re.compile(
    r"https://(?:www\.)?last\.fm/music/([A-Za-z0-9%+._~-]+)(?:/([A-Za-z0-9%+._~-]+))?"
)
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")


def catalog_link(value: object) -> str:
    """Allow a bounded artist or album page, even for old saved offers, or use the homepage."""
    if not isinstance(value, str) or len(value) > 2048 or not (page := _PAGE.fullmatch(value)):
        return HOME
    for part in page.groups():
        if part is None:
            continue
        if _BAD_ESCAPE.search(part):
            return HOME
        try:
            name = unquote_plus(part, errors="strict")
        except UnicodeError:
            return HOME
        if (
            not name.strip()
            or not name.isprintable()
            or "\\" in name
            or any(component in {".", ".."} for component in name.split("/"))
        ):
            return HOME
    return HOME + "music/" + value.partition("/music/")[2]


def music_page(artist: str, album: str | None) -> str:
    path = quote_plus(artist, safe="")
    if album is not None:
        path += "/" + quote_plus(album, safe="")
    return catalog_link(HOME + "music/" + path)


def document(source: str | None) -> dict[str, dict[str, str]]:
    return {
        "credit": {"text": CREDIT, "url": catalog_link(source)},
        "attribution": {"text": ATTRIBUTION, "url": HOME},
    }

"""How names compare: one album, one artist and one search word for every page (0.9.10).

SQLite's ``lower`` knows the letters A to Z alone, so a count in SQL took "ÉTÉ" and "été" for two
albums while the Albums view, which folds in Python, took them for one; and a search for "Straße"
found "STRASSE" but not "Straße" itself. Both ways use the rules here:

* :func:`folded_name`: a name without its spelling: letter case as Unicode folds it, and spacing;
* :func:`name_key`: the same in SQL, over one name or several joined with ``NAME_SEPARATOR``;
* :func:`contains_text`: a text search over some columns, letter case aside.

Python is slower than ``lower``. A name repeats over the songs of an album or an artist, so its
key is remembered; a search asks Python only for the few texts with a letter outside ASCII.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Final

from sqlalchemy import LargeBinary, and_, cast, func, or_
from sqlalchemy.sql.elements import ColumnElement

NAME_SEPARATOR: Final = "\x1f"
_NAME_KEY: Final = "mp3_cleaner_name_key"
_REMEMBERED_NAMES: Final = 16_384
_CONTAINS: Final = "mp3_cleaner_contains"
# The one letter that people write with ASCII letters too: "strasse" is "Straße".
_SHARP_S: Final = ("ß", "ẞ")


def folded_name(name: str) -> str:
    """``name`` as names compare: letter case and spacing aside."""

    return " ".join(name.split()).casefold()


@lru_cache(maxsize=_REMEMBERED_NAMES)
def _name_key(names: object) -> str | None:
    """``NULL`` when the last name is blank: an artist or a title that nobody can read is none."""

    if not isinstance(names, str):
        return None
    parts = [folded_name(name) for name in names.split(NAME_SEPARATOR)]
    return NAME_SEPARATOR.join(parts) if parts[-1] else None


def _contains(value: object, needle: object) -> bool:
    return isinstance(value, str) and isinstance(needle, str) and needle in value.casefold()


def register_folding_functions(dbapi_connection: Any) -> None:
    dbapi_connection.create_function(_NAME_KEY, 1, _name_key, deterministic=True)
    dbapi_connection.create_function(_CONTAINS, 2, _contains, deterministic=True)


def _ascii(value: ColumnElement[Any]) -> ColumnElement[bool]:
    """As many bytes as letters."""

    return func.length(value) == func.length(cast(value, LargeBinary))


def name_key(names: ColumnElement[Any]) -> ColumnElement[Any]:
    """:func:`folded_name` of each name in ``names`` (trimmed, joined with the separator)."""

    key: ColumnElement[Any] = getattr(func, _NAME_KEY)(names)
    return key


def contains_text(text: str, columns: tuple[Any, ...]) -> ColumnElement[bool]:
    """``text`` is part of one of ``columns``, letter case aside."""

    needle = text.casefold()
    joined: ColumnElement[Any] = func.coalesce(columns[0], "")
    for column in columns[1:]:
        joined = joined.op("||")("\n").op("||")(func.coalesce(column, ""))
    folded = and_(~_ascii(joined), getattr(func, _CONTAINS)(joined, needle) == 1)
    if not needle.isascii():
        return folded  # No text of ASCII letters has it.
    plain = joined
    if "ss" in needle:
        for letter in _SHARP_S:
            text = text.replace(letter, "ss")
            plain = func.replace(plain, letter, "ss")
    # SQLite's LIKE does not tell the case of ASCII letters.
    found: ColumnElement[bool] = plain.contains(needle, autoescape=True)
    # A sign for two letters, as "ﬁ": only who types it looks for it.
    return found if text.isascii() else or_(found, folded)


__all__ = [
    "NAME_SEPARATOR",
    "contains_text",
    "folded_name",
    "name_key",
    "register_folding_functions",
]

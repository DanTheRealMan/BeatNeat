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

import unicodedata
from functools import lru_cache
from string import ascii_lowercase, ascii_uppercase
from typing import Any, Final

from sqlalchemy import LargeBinary, SQLColumnExpression, case, cast, func
from sqlalchemy.sql.elements import ColumnElement

NAME_SEPARATOR: Final = "\x1f"
_NAME_KEY: Final = "mp3_cleaner_name_key"
_REMEMBERED_NAMES: Final = 16_384
_CONTAINS: Final = "mp3_cleaner_contains"


def folded_text(value: str) -> str:
    """Compare canonically equivalent spellings without changing spacing or punctuation."""
    return unicodedata.normalize("NFC", value).casefold()


@lru_cache(maxsize=_REMEMBERED_NAMES)
def _text_key(value: object) -> str | None:
    return folded_text(value) if isinstance(value, str) else None


def text_key(value: SQLColumnExpression[Any]) -> ColumnElement[Any]:
    """A single tag for an exact match, with the same folding as its parameter."""
    key: ColumnElement[Any] = func.mp3_cleaner_text_key(value)
    return key


_ASCII_LOWER: Final = str.maketrans(ascii_uppercase, ascii_lowercase)


def credit_key(value: str) -> str:
    """Exact artist spelling for the Full Auto split check. ß and ss can be separate credits."""
    return unicodedata.normalize("NFC", value).lower()


def written_ways(name: str) -> frozenset[str]:
    """What SQLite's ``lower`` gives for the usual ways to write ``name``: as it is, in small or
    capital letters or folded, accents in one character or two. For a read by an index on
    ``lower``, which knows the letters A to Z alone. The caller decides which are one."""

    return frozenset(
        unicodedata.normalize(form, way).translate(_ASCII_LOWER)
        for way in (
            name,
            name.lower(),
            name.upper(),
            name.title(),
            name.casefold(),
            name.lower().replace("ß", "ẞ"),
        )
        for form in ("NFC", "NFD")
    )


def folded_name(name: str) -> str:
    """``name`` as names compare: letter case and spacing aside."""

    return folded_text(" ".join(name.split()))


@lru_cache(maxsize=_REMEMBERED_NAMES)
def _name_key(names: object) -> str | None:
    """``NULL`` when the last name is blank: an artist or a title that nobody can read is none."""

    if not isinstance(names, str):
        return None
    parts = [folded_name(name) for name in names.split(NAME_SEPARATOR)]
    return NAME_SEPARATOR.join(parts) if parts[-1] else None


def _contains(value: object, needle: object) -> bool:
    return isinstance(value, str) and isinstance(needle, str) and needle in folded_text(value)


def register_folding_functions(dbapi_connection: Any) -> None:
    dbapi_connection.create_function("mp3_cleaner_text_key", 1, _text_key, deterministic=True)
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

    needle = folded_text(text)
    joined: ColumnElement[Any] = func.coalesce(columns[0], "")
    for column in columns[1:]:
        joined = joined.op("||")("\n").op("||")(func.coalesce(column, ""))
    # A raw LIKE can find a bare letter inside a decomposed accent. Only use that
    # shortcut for all-ASCII rows. CASE keeps SQLite from calling Python for those.
    found: ColumnElement[bool] = case(
        (_ascii(joined), joined.contains(needle, autoescape=True) if needle.isascii() else False),
        else_=getattr(func, _CONTAINS)(joined, needle) == 1,
    )
    return found


__all__ = [
    "NAME_SEPARATOR",
    "contains_text",
    "folded_name",
    "folded_text",
    "name_key",
    "register_folding_functions",
    "text_key",
    "written_ways",
]

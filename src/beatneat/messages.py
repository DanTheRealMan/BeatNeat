"""Explicit, offline presentation of BeatNeat messages. No ambient language selection."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import lru_cache
from gettext import GNUTranslations, NullTranslations
from pathlib import Path
from struct import error as StructError
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from PySide6.QtCore import QLocale

Field = Literal["text", "number", "date"]
_PLACE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_UNSAFE = re.compile(r"[{}<\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
LANGUAGES = ("de", "fr", "es")
RESOURCES = Path(__file__).parent / "assets" / "messages"


def valid_form(form: str, fields: Mapping[str, Field]) -> bool:
    """Only plain, complete forms. No markup, indexes, expressions or format specifiers."""

    return (
        bool(form.strip())
        and not _UNSAFE.search(_PLACE.sub("", form))
        and sorted(_PLACE.findall(form)) == sorted(fields)
    )


@dataclass(frozen=True, slots=True)
class Message:
    """An English source message. Only display code calls it to render the current language."""

    context: str
    text: str
    note: str
    plural: str = ""
    fields: Mapping[str, Field] = field(default_factory=dict)

    def __call__(self, /, **values: object) -> str:
        return _active.get().render(self, **values)


def _expand(form: str) -> str:
    """Stress words independently. A placeholder stays intact, even when it contains letters."""

    accents = str.maketrans("aeiouAEIOU", "áëïöüÁËÏÖÜ")

    def stretch(match: re.Match[str]) -> str:
        word = match.group()
        # Single capitals other than the English words A and I denote key caps.
        shortcut = len(word) == 1 and word.isupper() and word not in ("A", "I")
        if word.startswith("{") or shortcut:
            return word
        return word.translate(accents) + "ë" * ((len(word) * 35 + 99) // 100)

    return re.sub(r"\{[a-z][a-z0-9_]*\}|[A-Za-z]+", stretch, form)


@dataclass(frozen=True, slots=True)
class Catalog:
    language: str
    translations: NullTranslations = field(default_factory=NullTranslations)

    def render(self, message: Message, /, **values: object) -> str:
        n = values.get("n")
        if message.plural and (type(n) is not int or n < 0):
            raise ValueError("A count must be a nonnegative integer.")
        if values.keys() != message.fields.keys() | ({"n"} if message.plural else set()):
            raise ValueError("The message arguments do not match.")
        source = message.plural if message.plural and n != 1 else message.text
        if not valid_form(source, message.fields):
            raise ValueError("The English message is incomplete.")
        if self.language == "pseudo":
            form = _expand(source)
        elif self.language == "en":
            form = source
        else:
            if message.plural and isinstance(n, int):
                form = self.translations.npgettext(message.context, message.text, message.plural, n)
            else:
                form = self.translations.pgettext(message.context, message.text)
            if not valid_form(form, message.fields):
                form = source
        if not message.fields:
            return form
        parts = {key: self._display(values[key], kind) for key, kind in message.fields.items()}
        return _PLACE.sub(lambda match: parts[match[1]], form)

    def _display(self, value: object, kind: Field) -> str:
        if kind == "text" and isinstance(value, str):
            return value
        if kind == "number" and (type(value) is int or type(value) is float):
            return _number(value, self.language)
        if kind == "date" and isinstance(value, date) and not isinstance(value, datetime):
            return _short_date(value, _message_locale(self.language))
        raise ValueError("The message argument has the wrong type.")


_ENGLISH = Catalog("en")
_active: ContextVar[Catalog] = ContextVar("beatneat_messages", default=_ENGLISH)


def _message_locale(language: str) -> QLocale:
    # Message fields have always used English formatting in English and pseudo.
    # Keep gettext usable before importing Qt. Never set the process locale.
    from PySide6.QtCore import QLocale

    return QLocale("en" if language == "pseudo" else language)


def text_locale() -> QLocale:
    """The language of the texts, for words that become part of a sentence: an English sentence
    stays English on a computer that is set to another language, or to none."""

    return _message_locale(_active.get().language)


def display_locale() -> QLocale:
    """The trial language, or the user's system formats for ordinary desktop clocks."""

    from PySide6.QtCore import QLocale

    language = _active.get().language
    return _message_locale(language) if language in LANGUAGES else QLocale.system()


def _number(value: int | float, language: str, decimals: int | None = None) -> str:
    if decimals is None:
        if type(value) is int:
            return (
                f"{value:,}"
                if language in ("en", "pseudo")
                else _message_locale(language).toString(value)
            )
        return _message_locale(language).toString(value, "g", 15)
    if language in ("en", "pseudo"):
        return f"{value:,.{decimals}f}"
    # Keep the same rounding at ties as Python's fixed-point labels.
    return _message_locale(language).toString(round(float(value), decimals), "f", decimals)


def display_number(value: int | float, *, decimals: int | None = None) -> str:
    """Format a separate numeric label with the same locale as a message field."""

    return _number(value, _active.get().language, decimals)


def _short_date(value: date, locale: QLocale) -> str:
    from PySide6.QtCore import QDate, QLocale

    return locale.toString(
        QDate(value.year, value.month, value.day), QLocale.FormatType.ShortFormat
    )


def display_date(value: date) -> str:
    """A short calendar date. Convert timestamps to local time before taking the date."""

    return _short_date(value, display_locale())


def display_time(value: datetime, *, seconds: bool = False) -> str:
    """Show a stored moment in local time. SQLite's offset-free timestamps are UTC."""

    from PySide6.QtCore import QLocale, QTime

    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    local = aware.astimezone()
    clock = QTime(local.hour, local.minute, local.second)
    locale = display_locale()
    if seconds:
        return locale.toString(clock, "HH:mm:ss")
    return locale.toString(clock, QLocale.FormatType.ShortFormat)


def current_catalog() -> Catalog:
    """Capture the viewer's catalog for a worker preparing display rows."""
    return _active.get()


def viewing_draft() -> bool:
    """The trial can adapt its layout without changing the normal desktop."""

    return _active.get().language != "en"


def inline_field(label: str) -> str:
    """Tag names in a confirmation sentence. German nouns keep their capitals."""

    return label if _active.get().language == "de" else label.lower()


@contextmanager
def using_catalog(catalog: Catalog) -> Iterator[None]:
    """Scope one viewer's messages, restoring the previous catalog even after an error."""

    token = _active.set(catalog)
    try:
        yield
    finally:
        _active.reset(token)


@lru_cache(maxsize=5)
def load_catalog(language: str) -> Catalog:
    """Only the developer trial selects a language. Never use an unknown name as a path."""

    if language == "pseudo":
        return Catalog(language)
    if language in LANGUAGES:
        try:
            with (RESOURCES / f"{language}.mo").open("rb") as stream:
                return Catalog(language, GNUTranslations(stream))
        except (OSError, EOFError, StructError, ValueError, LookupError):
            return _ENGLISH
    return _ENGLISH

"""Present known naming reasons without changing the validator or its diagnostics."""

from collections.abc import Callable
from functools import lru_cache
from string import Formatter

from beatneat.domain.naming_parts import NAMING_PARTS, PARTS_BY_NAME
from beatneat.messages import Catalog, Message, viewing_draft
from beatneat.ui import review_messages as words


@lru_cache(maxsize=1)
def _known_reasons() -> dict[str, Callable[[], str]]:
    """Index exact English sentences. Only render in the viewer's language on demand."""

    english = Catalog("en")
    reasons: dict[str, Callable[[], str]] = {}
    signs = {"left": "<", "right": ">"}

    def add(message: Message, *, legacy: bool = False, **fields: str) -> None:
        source = english.render(message, **fields)

        def render() -> str:
            return message(**fields)

        reasons[source] = render
        if legacy:
            # The same four errors are notes on older patterns, which still work.
            note = words.NAMEERROR_LEGACY
            original = english.render(note, problem=source, replacement="_", **signs)
            reasons[original] = lambda: note(problem=render(), replacement="_", **signs)

    add(words.NAMEERROR_TEXT)
    add(words.NAMEERROR_SPACE)
    add(words.NAMEERROR_ROOT, slash="/")
    add(words.NAMEERROR_EMPTY, slashes="//", dots="..")
    add(words.NAMEERROR_BRACE, left="{", right="}")
    add(words.NAMEERROR_NESTED, legacy=True, sign="<", **signs)
    add(words.NAMEERROR_LEFT, legacy=True, **signs)
    add(words.NAMEERROR_RIGHT, legacy=True, **signs)
    add(words.NAMEERROR_NO_PART, legacy=True, part=PARTS_BY_NAME["year"].field, **signs)
    add(words.NAMEERROR_REQUIRED, part=PARTS_BY_NAME["title"].field)
    add(words.NAMEERROR_BRACKETS, legacy=False, insert=PARTS_BY_NAME["year"].insert, **signs)
    add(words.NAMEERROR_EXTENSION, extension=".mp3")
    add(words.NAMEERROR_PLAIN_EXTENSION, extension=".mp3")
    add(words.NAMEERROR_LENGTH, platform="Windows")
    add(words.NAMEERROR_ALBUM)
    add(words.NAMEERROR_FOLDER)
    for part in NAMING_PARTS:
        add(words.NAMEERROR_FORMAT, part=part.field)
        if part.optional:
            add(
                words.NAMEERROR_OPTIONAL, legacy=False, part=part.field, insert=part.insert, **signs
            )
        if part.name in {"edition", "release_type"}:
            add(words.NAMEERROR_FOLDER_ONLY, part=part.field, slash="/")
        if part.file_name_only or part.name == "disc_track":
            add(words.NAMEERROR_FILE_ONLY, part=part.field, slash="/")
    return reasons


def profile_naming_error(text: str) -> str:
    """Only a recognized complete naming refusal belongs to the profile message."""

    message = words.NAMING_PROFILE_ERROR
    prefix = message.text.removesuffix("{problem}")
    if viewing_draft() and text.startswith(prefix):
        problem = text[len(prefix) :]
        translated = naming_error_text(problem)
        if translated != problem:
            return message(problem=translated)
    return text


def naming_error_text(text: str) -> str:
    """Translate an exact validation reason or pattern note, preserving unknown text."""

    if not viewing_draft():
        return text
    render = _known_reasons().get(text)
    if render is not None:
        return render()

    # Only an unknown part contains user text. Require the complete current list and
    # pass the unrecognized token as data, never as a message or formatting instruction.
    message = words.NAMEERROR_UNKNOWN
    prefix, _, suffix = message.text.partition("{part}")
    parts = ", ".join(part.field for part in NAMING_PARTS)
    suffix = suffix.replace("{parts}", parts)
    if text.startswith(prefix + "{") and text.endswith("}" + suffix):
        token = text[len(prefix) : -len(suffix)]
        # Require a single token, even if a diagnostic joins two complete reasons.
        # Like the validator, parse the syntax without resolving any field or index.
        try:
            [(_, name, _, _)] = Formatter().parse(token)
        except ValueError:
            return text
        if name == token[1:-1] and name not in PARTS_BY_NAME:
            return message(part=token, parts=parts)
    return text

"""0.8.59: private library folder names and library examples never ship in src/ or docs/.

Private paths and library folder names are never released (docs,
screenshots, fixtures, artifacts). 0.8.59 removed the last ones: the hard-coded library container
folders became the setting Library container folders (``library_container_folders``) with
generic defaults, and the informationals that quoted personal albums now use
invented ones.

This test keeps them out. The names are stored only as SHA-256 hashes of their folded words, so
this file does not repeat them either:

* a **phrase** is a run of whole words (case, accents and punctuation folded: "a.b" is "a b"),
  found anywhere in a text file;
* a **folder** is one path segment: a name directly before or after a backslash or slash.

Every text file under ``src/`` and ``docs/`` is read, except ``docs/changelog/``: the archived
release notes move verbatim (``scripts/docs_split.py``) and record what each release did.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Iterator
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("src", "docs")
SKIPPED = (ROOT / "docs" / "changelog",)
SUFFIXES = frozenset(
    {".py", ".md", ".svg", ".html", ".json", ".txt", ".toml", ".yaml", ".yml", ".css", ".qss"}
)

# (hash of the first word, number of words, hash of the whole phrase).
DENIED_PHRASES: tuple[tuple[str, int, str], ...] = (
    (
        "5017133fdc0a9bbba5d2bb1be9e45a3cbf7c40f50b1d2c474bb5e238ad7a1c61",
        2,
        "aa1739bc872879e49ec676f094db08a4138477388801ea8ffb4daeaad3595cf3",
    ),
    (
        "d9546af1ece2ded9ad1eef2aa58cdfde1a1f588921b388aaa62ad71128b41774",
        1,
        "d9546af1ece2ded9ad1eef2aa58cdfde1a1f588921b388aaa62ad71128b41774",
    ),
    (
        "3c8b91a8890b3d75c372e1b9d52b6a298973797c59368b23e69aa8f46f3d28f9",
        2,
        "1716a2116c5ed55e13d733bae57672b5c5778ed97b99e51bf643574d8201ec1b",
    ),
    (
        "d0c92c764c5647d43d7166efc3e7d350751de063c1388bd2e113fab4865529d3",
        3,
        "00250aca5e44e0f6a4b74bab331e3379939a023d37591724014b8792cab0c9af",
    ),
    (
        "bd8803f91c7aec8d1e0451c384de98ba9f9b92990164d91f62e2a7b0addaa833",
        2,
        "0762afe8351674bf15ca915e5860b581c2b62d59204bf653da7694b04338342a",
    ),
    (
        "bd8803f91c7aec8d1e0451c384de98ba9f9b92990164d91f62e2a7b0addaa833",
        4,
        "4ec85f66dfb52e0aef70e1df339682b5164bc77a6c821878d1f7a2d30c5217f2",
    ),
    (
        "a6b988796bd91c209657d13fc7c14b8a7c9652cec0232f97046adb2e916ed5cc",
        5,
        "fa9fb05912c584c40e6bf788befee12b3d08dec1ff3f6d648b0cec70386cd00e",
    ),
    (
        "f0ce52dfab7d1fefcadca2b593142680e3c9486c342e4a707bf6d2a78f27d5ed",
        1,
        "f0ce52dfab7d1fefcadca2b593142680e3c9486c342e4a707bf6d2a78f27d5ed",
    ),
)
# Hashes of folder names denied as a path segment.
DENIED_FOLDERS: frozenset[str] = frozenset(
    {"94fe812e9549a33eb625712722d02e9fc7510dc634a2890f06980948220fb74b"}
)

_WORD = re.compile(r"[0-9a-z]+")
# The segments of a path-like word: the names around its backslashes and slashes
# ("X:\Audio\<name>\...", "<name>/..."), each read as its words.
_SEPARATOR = re.compile(r"[\\/]+")


_COMBINING = re.compile(r"[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]")


def _fold(text: str) -> str:
    folded = text.casefold()
    if folded.isascii():
        return folded
    return _COMBINING.sub("", unicodedata.normalize("NFKD", folded))


def _digest(words: Iterable[str]) -> str:
    return _text_digest(" ".join(words))


@cache
def _text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _files() -> Iterator[Path]:
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*")):
            if (
                path.is_file()
                and path.suffix.casefold() in SUFFIXES
                and "__pycache__" not in path.parts
                and not any(path.is_relative_to(skipped) for skipped in SKIPPED)
            ):
                yield path


def denied_in(
    text: str,
    phrases: tuple[tuple[str, int, str], ...] = DENIED_PHRASES,
    folders: frozenset[str] = DENIED_FOLDERS,
) -> list[str]:
    """Which denied entries ``text`` holds, as "phrase <n>" / "folder" with the hash's start."""

    found: list[str] = []
    folded = _fold(text)
    words = _WORD.findall(folded)
    first_words = {first for first, _size, _whole in phrases}
    # Hash each distinct word once; only a word that starts a denied phrase opens a window.
    starts = {word for word in set(words) if _text_digest(word) in first_words}
    if starts:
        by_first: dict[str, list[tuple[int, str]]] = {}
        for first, size, whole in phrases:
            by_first.setdefault(first, []).append((size, whole))
        for index, word in enumerate(words):
            if word not in starts:
                continue
            for size, whole in by_first[_text_digest(word)]:
                window = words[index : index + size]
                if len(window) == size and _digest(window) == whole:
                    found.append(f"phrase {size} {whole[:12]}")
    segments = {
        " ".join(_WORD.findall(segment))
        for token in folded.split()
        if "\\" in token or "/" in token
        for segment in _SEPARATOR.split(token)
    }
    for segment in segments:
        if segment and _digest((segment,)) in folders:
            found.append(f"folder {_digest((segment,))[:12]}")
    return found


def test_no_owner_folder_or_library_name_in_src_or_docs() -> None:
    hits = {}
    for path in _files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        found = denied_in(text)
        if found:
            hits[str(path.relative_to(ROOT))] = sorted(set(found))
    assert hits == {}, (
        f"owner-specific folder or library names (SCOPE-8); use invented generic names: {hits}"
    )


def test_the_check_finds_a_denied_phrase_and_folder_and_nothing_else() -> None:
    """The scanner itself, with a denylist of invented names built here."""

    phrase = ("glasshouse", "live")
    phrases = ((_digest(phrase[:1]), 2, _digest(phrase)),)
    folders = frozenset({_digest(("inbox",))})
    assert denied_in("Juniper Vale's GLASSHOUSE  Live album", phrases, folders) == [
        f"phrase 2 {_digest(phrase)[:12]}"
    ]
    assert denied_in("Glasshouse-Live (the dash is punctuation)", phrases, folders)
    assert denied_in("Glasshouse is live", phrases, folders) == []
    assert denied_in(r"X:\Audio\Inbox\Glasshouse", phrases, folders) == [
        f"folder {_digest(('inbox',))[:12]}"
    ]
    assert denied_in("D:/Music/INBOX", phrases, folders)
    # A folder name is denied as a path segment only, not as a word of a sentence.
    assert denied_in("Put new albums in the inbox first.", phrases, folders) == []


def test_the_default_container_folders_are_generic() -> None:
    from beatneat.config import UserSettings
    from beatneat.domain.placeholder_tags import DEFAULT_LIBRARY_CONTAINER_FOLDERS

    text = ", ".join(DEFAULT_LIBRARY_CONTAINER_FOLDERS)
    assert UserSettings().library_container_folders == text
    assert denied_in(text) == []
    assert denied_in("\\".join(DEFAULT_LIBRARY_CONTAINER_FOLDERS) + "\\") == []

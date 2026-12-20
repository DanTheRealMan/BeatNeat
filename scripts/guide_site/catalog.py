"""Check a language against live English, never against a previous inventory snapshot."""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .integrity import validate_translation
from .sections import STORE, Pages

PENDING = {
    "de": "Auf Englisch · Übersetzung steht noch aus",
    "es": "En inglés · Traducción pendiente",
    "fr": "En anglais · Traduction en attente",
}


@dataclass(frozen=True)
class Trial:
    language: str
    current: dict[str, str]
    issues: dict[str, str]

    def summary(self) -> str:
        counts = Counter(self.issues.values())
        return (
            self.language
            + " Help: "
            + ", ".join(f"{counts[kind]} {kind}" for kind in ("missing", "stale", "unapproved"))
        )

    def require_approval(self) -> None:
        if self.issues:
            raise ValueError(f"Language release blocked. {self.summary()}")


def _review_text(folder: Path, key: str, entry: dict[str, object]) -> str:
    """Rejoin small review files before checking a single heading, digest and approval."""
    count = entry["parts"]
    if (
        not re.fullmatch("[a-z][a-z0-9.-]*", key)
        or not isinstance(count, int)
        or not 2 <= count <= 4
        or not isinstance(entry["continued_list"], bool)
    ):
        raise ValueError(f"Invalid review parts for {key}")
    texts = []
    for number in range(1, count + 1):
        part = folder / f"{key}.{number}.md"
        if not part.is_file() or part.is_symlink():
            raise ValueError(f"Missing review file {part.name}")
        text = part.read_text("utf8").rstrip("\n")
        if not text.strip():
            raise ValueError(f"Empty review file {part.name}")
        texts.append(text)
    separator = "\n" if entry["continued_list"] else "\n\n"
    return separator.join(texts) + "\n"


def _entries(language: str, path: Path) -> dict[str, dict[str, object]]:
    if not path.exists():
        return {}
    doc = tomllib.loads(path.read_text("utf8"))
    if (
        set(doc) != {"language", "sections"}
        or doc["language"] != language
        or not isinstance(doc["sections"], dict)
    ):
        raise ValueError(f"Invalid language or sections in {path.name}")
    for key, entry in doc["sections"].items():
        if isinstance(entry, dict) and set(entry) == {
            "source_sha256",
            "approved",
            "parts",
            "continued_list",
        }:
            text = _review_text(path.parent / "review" / language, key, entry)
            entry.pop("parts")
            entry.pop("continued_list")
            entry["text"] = text
        if (
            not isinstance(entry, dict)
            or set(entry) != {"source_sha256", "approved", "text"}
            or not isinstance(entry["approved"], bool)
            or not isinstance(entry["source_sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", entry["source_sha256"])
            or not isinstance(entry["text"], str)
            or not entry["text"].strip()
        ):
            raise ValueError(f"Invalid {language} Help entry for {key}")
    return doc["sections"]


def inspect_language(language: str, pages: Pages, path: Path | None = None) -> Trial:
    if language not in PENDING:
        raise ValueError("Unknown Help language")
    entries = _entries(language, path or STORE / f"{language}.toml")
    current: dict[str, str] = {}
    issues: dict[str, str] = {}
    for parts in pages.values():
        for section in parts:
            key = section.key
            entry = entries.pop(key, None)
            if entry is None:
                issues[key] = "missing"
            elif entry["source_sha256"] != section.digest:
                issues[key] = "stale"
            else:
                text = str(entry["text"])
                try:
                    validate_translation(section.markdown, text)
                except ValueError as exc:
                    raise ValueError(f"Invalid {language} Help for {key}: {exc}") from exc
                current[key] = text
                if not entry["approved"]:
                    issues[key] = "unapproved"
    if entries:
        raise ValueError(f"Unknown {language} Help IDs: {', '.join(entries)}")
    return Trial(language, current, issues)

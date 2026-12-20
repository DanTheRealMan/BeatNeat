"""0.8.61: an info button only where the informational adds something, and no repetition.

Keep a Settings info (i) button only where it adds information.

- A row gets its info button unless every setting on it is ``row_only``
  (``SettingDetails.row_only``, ``setting_info.row_has_info_button``): the informational adds
  nothing beyond the default and the scope. Such a row shows its default as a chip; F1, Shift+F1,
  the Settings search and Documentation > Settings in detail still reach the text.
- A computed rule keeps the flag honest. ``row_additions`` scores what an informational adds
  beyond what its row shows (title, description, choice bullets, chips, the default and the
  scope), leaving out the default section, the scope line and sentences many settings share. A
  setting whose informational only repeats its row and still has a button fails, and so does a
  ``row_only`` setting whose informational adds real content (it must keep its button).
- "What it decides" never opens by repeating the row's description.

The UI side (no button, the captions, the default chip, F1, the search, tooltips, the Tab
order) is in ``tests/ui/test_v0861_info_button_rows.py``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache

import pytest
from scripts.settings_details import render_page, settings_pages

from beatneat.ui.documentation_business_logic import (
    SETTINGS_BY_FIELD,
    SETTINGS_REFERENCE,
    SettingReference,
)
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import ROW_ONLY_NOTE
from beatneat.ui.setting_info import _row_summary, row_has_info_button
from beatneat.ui.settings_row_traits import setting_badges
from beatneat.ui.settings_subgroups import choice_lines

# The decision's 26 rows: their informationals add only the default (and the scope, already a
# chip). A new row-only setting joins this list in the same change that flags it.
ROW_ONLY_FIELDS = frozenset(
    {
        "library_track_details_open",
        "library_track_cover_thumbnails",
        "duplicate_copies_compare_after_scan",
        "duplicate_copies_collect_steps",
        "duplicate_copies_pattern_pilot_groups",
        "duplicate_copies_compact_threshold",
        "loudness_tags_write_mode",
        "audio_leveling_missing_only",
        "loudness_tags_reference_lufs",
        "loudness_tags_true_peak",
        "audio_leveling_allow_lossy_reencode",
        "audio_leveling_physical_both",
        "library_manifest_check_day",
        "plex_check_resync_verify",
        "documentation_width",
        "startup_screen",
        "library_checkup",
        "home_sections",
        "review_pace_break_seconds",
        "review_pace_window_days",
        "home_system_refresh_seconds",
        "home_provider_refresh_minutes",
        "home_recovery_warning_percent",
        "home_backup_warning_days",
        "home_acoustid_warning_days",
        "home_fpcalc_minimum_version",
    }
)

# -- the computed rule ---------------------------------------------------------------------------

_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "else",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "for",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "which",
        "who",
        "whom",
        "whose",
        "what",
        "when",
        "where",
        "why",
        "how",
        "not",
        "no",
        "nor",
        "so",
        "than",
        "too",
        "very",
        "can",
        "could",
        "should",
        "would",
        "will",
        "may",
        "might",
        "must",
        "do",
        "does",
        "did",
        "done",
        "has",
        "have",
        "had",
        "having",
        "into",
        "onto",
        "out",
        "over",
        "under",
        "up",
        "down",
        "off",
        "again",
        "further",
        "once",
        "only",
        "own",
        "same",
        "such",
        "both",
        "each",
        "few",
        "more",
        "most",
        "other",
        "some",
        "any",
        "all",
        "every",
        "per",
        "via",
        "also",
        "just",
        "about",
        "above",
        "below",
        "after",
        "before",
        "between",
        "through",
        "during",
        "while",
        "until",
        "because",
        "whether",
        "either",
        "neither",
        "yet",
        "still",
        "even",
        "ever",
        "never",
        "always",
        "one",
        "two",
        "three",
        "four",
        "five",
        "first",
        "second",
        "new",
        "old",
        "you",
        "your",
        "yours",
        "we",
        "our",
        "they",
        "them",
        "their",
        "he",
        "she",
        "his",
        "her",
        "i",
        "me",
        "my",
        "isnt",
        "doesnt",
        "dont",
        "cant",
        "wont",
        "thats",
        "theres",
        "lets",
        "let",
        "gets",
        "get",
        "got",
        "set",
        "sets",
        "uses",
        "use",
        "used",
        "using",
        "makes",
        "make",
        "made",
        "takes",
        "take",
        "took",
        "keeps",
        "keep",
        "kept",
        "goes",
        "go",
        "went",
        "comes",
        "come",
        "came",
        "shows",
        "show",
        "shown",
        "says",
        "say",
        "said",
        "like",
        "unless",
        "whatever",
        "whichever",
        "otherwise",
        "instead",
        "rather",
        "within",
        "without",
        "among",
        "across",
        "toward",
        "towards",
        "upon",
        "whose",
        "itself",
        "themselves",
    ]
)
_WORD = re.compile(r"[a-z0-9][a-z0-9_.'-]*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'`])")
_CODE = re.compile(r"`([a-z][a-z0-9_]*)`")
# A sentence this many informationals share is boilerplate (the research-stamp note, the "only
# orders and labels research proposals" line, the Home rows' shared lines).
_SHARED_BY = 5
# Below this many words of its own (outside the default and the scope) and with no kind of
# content, an informational only repeats its row.
_REPEATS_ROW_BELOW = 12


def _stem(word: str) -> str:
    word = word.strip("._'-")
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def words(text: str) -> set[str]:
    """The content words of ``text``: lower case, stemmed, common words left out."""

    return {
        _stem(word)
        for word in _WORD.findall(text.lower().replace("`", " "))
        if word not in _STOP and len(word) >= 3
    }


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]


def _normal(sentence: str) -> str:
    return " ".join(sentence.lower().replace("`", "").split())


@cache
def _shared_sentences() -> frozenset[str]:
    counts: Counter[str] = Counter()
    for details in SETTING_DETAILS.values():
        seen: set[str] = set()
        for part in (
            details.decides,
            details.default,
            details.example,
            details.interactions,
            details.when_to_change,
            details.safety,
            *(option.effect for option in details.options),
        ):
            seen.update(_normal(sentence) for sentence in _sentences(part))
        counts.update(seen)
    return frozenset(sentence for sentence, count in counts.items() if count >= _SHARED_BY)


def _own(text: str) -> str:
    """``text`` without the sentences many informationals share."""

    shared = _shared_sentences()
    return " ".join(sentence for sentence in _sentences(text) if _normal(sentence) not in shared)


def row_text(references: Sequence[SettingReference]) -> str:
    """What a row shows: the name, the description, the choices (the control lists them; a short
    choice list also as bullets), the chips and the default."""

    parts = [references[0].label, _row_summary(references[0])]
    for reference in references:
        details = reference.details
        if details is None:
            continue
        parts.extend(option.name for option in details.options)
        if 2 <= len(details.options) <= 4 and all(option.value for option in details.options):
            parts.extend(f"{name} {clause}" for name, clause in choice_lines(details.options))
        parts.append(reference.default)
    parts.extend(setting_badges(reference.field for reference in references))
    return " ".join(parts)


def _other_settings(references: Sequence[SettingReference]) -> set[str]:
    fields = {reference.field for reference in references}
    found: set[str] = set()
    for reference in references:
        details = reference.details
        if details is None:
            continue
        text = f"{details.interactions} {details.example}"
        found.update(
            key
            for key in _CODE.findall(f"{text} {details.decides}")
            if key in SETTINGS_BY_FIELD and key not in fields
        )
        lowered = text.lower()
        for other in SETTINGS_REFERENCE:
            if other.field in fields:
                continue
            if any(
                len(name) >= 12 and name.lower() in lowered for name in {other.label, other.topic}
            ):
                found.add(other.field)
    return found


@dataclass(frozen=True, slots=True)
class RowAdditions:
    """What a row's informational adds beyond what the row shows."""

    kinds: tuple[str, ...]
    own_words: int

    @property
    def repeats_row(self) -> bool:
        """Nothing but the row, the default and the scope (and shared boilerplate)."""

        return not self.kinds and self.own_words < _REPEATS_ROW_BELOW


def row_additions(references: Sequence[SettingReference]) -> RowAdditions:
    """Score a row's informational: its kinds of real content (an example, what each choice
    does beyond the bullets, other settings it works with, a guarantee, when to change it, more
    on what it decides) and how many words of its own it has outside the default section."""

    visible = words(row_text(references))
    sections: Counter[str] = Counter()
    example_words = 0
    for reference in references:
        details = reference.details
        if details is None:
            continue
        default = words(details.default)
        for name, text in (
            ("decides", details.decides),
            ("choices", " ".join(option.effect for option in details.options)),
            ("example", details.example),
            ("works with", details.interactions),
            ("when to change", details.when_to_change),
            ("what never changes", details.safety),
        ):
            sections[name] += len(words(_own(text)) - visible)
        example_words += len(words(_own(details.example)) - visible - default)
    kinds = []
    if example_words >= 8:
        kinds.append("example")
    if sections["choices"] >= 10:
        kinds.append("choice meanings")
    if _other_settings(references):
        kinds.append("works with other settings")
    if sections["what never changes"] >= 8:
        kinds.append("what never changes")
    if sections["when to change"] >= 8:
        kinds.append("when to change")
    if sections["decides"] >= 15:
        kinds.append("what it decides")
    return RowAdditions(tuple(kinds), sum(sections.values()))


def settings_rows() -> list[tuple[SettingReference, ...]]:
    """The Settings rows of the groups: the references that share a row (a provider row holds
    its switch and its credential), in reference order."""

    rows: dict[tuple[str, str], list[SettingReference]] = {}
    for reference in SETTINGS_REFERENCE:
        if reference.details is not None:
            rows.setdefault((reference.tab, reference.label), []).append(reference)
    return [tuple(row) for row in rows.values()]


def _row_id(row: Iterable[SettingReference]) -> str:
    return "+".join(reference.field for reference in row)


# -- tests ---------------------------------------------------------------------------------------


def test_the_flag_marks_exactly_the_decided_rows() -> None:
    flagged = {field for field, details in SETTING_DETAILS.items() if details.row_only}

    assert flagged == ROW_ONLY_FIELDS


def test_an_informational_that_only_repeats_its_row_has_no_button() -> None:
    """The computed rule: an informational adding nothing beyond its row, default and scope
    keeps no button (flag it ``row_only``, or give it an example, the settings it works with or
    what never changes)."""

    repeating = {
        _row_id(row): row_additions(row).own_words
        for row in settings_rows()
        if row_has_info_button(row) and row_additions(row).repeats_row
    }

    assert repeating == {}


@pytest.mark.parametrize("field", sorted(ROW_ONLY_FIELDS))
def test_a_row_only_informational_adds_only_minor_items(field: str) -> None:
    """A flagged informational must not hide real content behind F1: no worked example, no
    choice meanings beyond the bullets, no other settings to follow, no guarantee and no advice
    the row lacks ("What it decides" may say more: its opening adds what changes and when)."""

    reference = SETTINGS_BY_FIELD[field]
    additions = row_additions((reference,))

    assert set(additions.kinds) <= {"what it decides"}, additions


@pytest.mark.parametrize("field", sorted(ROW_ONLY_FIELDS))
def test_a_row_without_a_button_reaches_its_details(field: str) -> None:
    """Its informational stays complete, the row shows its default, and Documentation >
    Settings in detail (the generated page) carries the text and says how to open it."""

    reference = SETTINGS_BY_FIELD[field]
    details = reference.details
    assert details is not None and details.row_only
    assert not row_has_info_button((reference,))
    assert details.decides and details.example and details.safety and len(details.options) >= 2
    assert reference.default.strip()
    page = next(page for page in settings_pages() if reference in page.references)
    text = render_page(page)
    anchor = f'<a id="setting-{field.replace("_", "-")}"></a>'
    assert anchor in text
    block = text[text.index(anchor) :].split("</details>", 1)[0]
    assert ROW_ONLY_NOTE in block


def test_a_row_of_two_settings_keeps_its_button_unless_both_are_row_only() -> None:
    fanart = (SETTINGS_BY_FIELD["fanarttv_enabled"], SETTINGS_BY_FIELD["fanarttv_credential_ref"])

    assert row_has_info_button(fanart)
    assert not row_has_info_button((SETTINGS_BY_FIELD["home_system_refresh_seconds"],))
    assert row_has_info_button(
        (SETTINGS_BY_FIELD["home_system_refresh_seconds"], SETTINGS_BY_FIELD["theme"])
    )


# "What it decides" opens with what changes and when, not with the row's description: at most
# this share of the opening sentence's words are the description's, and it holds at most this
# share of the description's words.
OPENING_FROM_DESCRIPTION = 0.6
OPENING_COVERS_DESCRIPTION = 0.8


def test_no_opening_sentence_repeats_its_row_description() -> None:
    repeating: dict[str, tuple[float, float]] = {}
    for row in settings_rows():
        description = words(_row_summary(row[0]))
        if not description:
            continue
        for reference in row:
            details = reference.details
            assert details is not None
            opening = words(_sentences(details.decides)[0])
            shared = description & opening
            from_description = len(shared) / max(1, len(opening))
            covers = len(shared) / len(description)
            if from_description > OPENING_FROM_DESCRIPTION or covers > OPENING_COVERS_DESCRIPTION:
                repeating[reference.field] = (round(from_description, 2), round(covers, 2))

    assert repeating == {}

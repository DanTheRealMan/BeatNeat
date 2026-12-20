"""Display-equivalent metadata comparison shared by UI and automation boundaries."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Final, Literal

_ASCII_CONTROLS = re.compile(r"[\x00-\x1f\x7f]")
_DISPLAY_PUNCTUATION = str.maketrans(
    {
        "\N{LEFT SINGLE QUOTATION MARK}": "'",
        "\N{RIGHT SINGLE QUOTATION MARK}": "'",
        "\N{MODIFIER LETTER APOSTROPHE}": "'",
        "\N{PRIME}": "'",
        "\N{LEFT DOUBLE QUOTATION MARK}": '"',
        "\N{RIGHT DOUBLE QUOTATION MARK}": '"',
        "\N{EN DASH}": "-",
        "\N{EM DASH}": "-",
        "\N{MINUS SIGN}": "-",
        "\N{HYPHEN}": "-",
        "\N{NON-BREAKING HYPHEN}": "-",
        "\N{FIGURE DASH}": "-",
    }
)
# Filename-safe look-alikes that an older tagger wrote for characters Windows filenames forbid
# (0.7.20). Plex shows and splits them literally ("Sammy Davis Jr<U+2024>", "Album<U+2236>
# Title", "<U+2217>NSYNC"). The ellipsis and typographic apostrophes and dashes are real
# characters, not look-alikes, and are never replaced.
_LOOKALIKE_PUNCTUATION = str.maketrans(
    {
        "\N{ONE DOT LEADER}": ".",
        "\N{RATIO}": ":",
        "\N{FRACTION SLASH}": "/",
        "\N{DIVISION SLASH}": "/",
        "\N{ASTERISK OPERATOR}": "*",
        "\N{REVERSE SOLIDUS OPERATOR}": "\\",
    }
)
# U+01C0 LATIN LETTER DENTAL CLICK is a letter ("<U+01C0>Xam"); it stands for "|" only where no
# letter touches it ("Artist <U+01C0> Title").
_LOOKALIKE_PIPE = re.compile(r"(?<![^\W\d_])\u01c0(?![^\W\d_])")
# U+FF1F FULLWIDTH QUESTION MARK is the right mark in Chinese, Japanese or Korean text.
_CJK_TEXT = re.compile(r"[\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff66-\uff9f]")
# 0.8.37 (part LA): the typographic marks research writes and their plain ASCII marks
# (setting research_punctuation = plain): apostrophes and primes, double quotes, hyphens and
# dashes, the minus sign and the ellipsis.
PLAIN_PUNCTUATION: dict[str, str] = {
    "\N{LEFT SINGLE QUOTATION MARK}": "'",
    "\N{RIGHT SINGLE QUOTATION MARK}": "'",
    "\N{MODIFIER LETTER APOSTROPHE}": "'",
    "\N{PRIME}": "'",
    "\N{LEFT DOUBLE QUOTATION MARK}": '"',
    "\N{RIGHT DOUBLE QUOTATION MARK}": '"',
    "\N{DOUBLE PRIME}": '"',
    "\N{HYPHEN}": "-",
    "\N{NON-BREAKING HYPHEN}": "-",
    "\N{FIGURE DASH}": "-",
    "\N{EN DASH}": "-",
    "\N{EM DASH}": "-",
    "\N{MINUS SIGN}": "-",
    "\N{HORIZONTAL ELLIPSIS}": "...",
}


def repair_lookalike_punctuation(value: str) -> str:
    """``value`` with each filename-safe look-alike written as the real character (0.7.20).

    U+2024 -> ".", U+2236 -> ":", U+2044 and U+2215 -> "/", U+2217 -> "*", U+29F5 -> "\\",
    U+01C0 -> "|" where it stands for a pipe, and U+FF1F -> "?" outside CJK text.
    """

    if value.isascii():
        return value
    repaired = _LOOKALIKE_PIPE.sub("|", value.translate(_LOOKALIKE_PUNCTUATION))
    if "\N{FULLWIDTH QUESTION MARK}" in repaired and not _CJK_TEXT.search(repaired):
        repaired = repaired.replace("\N{FULLWIDTH QUESTION MARK}", "?")
    return repaired


type DifferenceKind = Literal[
    "same",
    "capitals",
    "spaces",
    "punctuation_style",
    "look_alike",
    "invisible",
    "unicode_form",
    "changed",
]
type DifferenceRun = tuple[str, bool]

DIFFERENCE_LABELS: Final[dict[DifferenceKind, str]] = {
    "same": "",
    "capitals": "Capitals only",
    "spaces": "Spaces only",
    "punctuation_style": "Punctuation style",
    "look_alike": "Look-alike characters",
    "invisible": "Invisible characters",
    "unicode_form": "Same letters, stored differently",
    "changed": "",
}
_STYLE_PUNCTUATION = str.maketrans(PLAIN_PUNCTUATION)


def _without_invisible_characters(value: str) -> str:
    return "".join(
        char
        for char in value
        if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
        and char not in {"\N{VARIATION SELECTOR-15}", "\N{VARIATION SELECTOR-16}"}
    )


def review_values_differ(current: str | None, proposed: str | None) -> bool:
    """Compare the exact tag text that Review will write."""
    return (current or "") != (proposed or "")


def describe_difference(current: str | None, proposed: str | None) -> DifferenceKind:
    """Classify the exact tag spelling, including changes that look identical."""
    if not review_values_differ(current, proposed):
        return "same"
    left, right = current or "", proposed or ""
    if unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right):
        return "unicode_form"
    if len(left) == len(right) and left.lower() == right.lower():
        return "capitals"
    if "".join(left.split()) == "".join(right.split()):
        return "spaces"
    if repair_lookalike_punctuation(left) == repair_lookalike_punctuation(right):
        return "look_alike"
    if left.translate(_STYLE_PUNCTUATION) == right.translate(_STYLE_PUNCTUATION):
        return "punctuation_style"
    if _without_invisible_characters(left) == _without_invisible_characters(right):
        return "invisible"
    return "changed"


def display_spelling_differs(current: str | None, proposed: str | None) -> bool:
    """Identify display-only changes with the same classes as Review comparisons."""
    return bool(current and proposed) and describe_difference(current, proposed) in {
        "capitals",
        "spaces",
        "punctuation_style",
    }


def keep_file_display_spelling(
    current: str | None, proposed: str | None, setting: str
) -> str | None:
    """The spelling Apply is allowed to write under the owner's setting."""
    if setting == "never" and display_spelling_differs(current, proposed):
        return current
    return proposed


def difference_runs(
    current: str,
    proposed: str,
) -> tuple[tuple[DifferenceRun, ...], tuple[DifferenceRun, ...]]:
    """Return the unescaped text runs of each side and whether each run changed."""
    if current == proposed:
        equal = ((current, False),) if current else ()
        return equal, equal
    # Keep repetitive or unusually large tags bounded in the desktop and browser.
    if not current or not proposed or len(current) * len(proposed) > 40_000:
        return ((current, True),) if current else (), ((proposed, True),) if proposed else ()
    matcher = SequenceMatcher(a=current, b=proposed, autojunk=False)
    old: list[DifferenceRun] = []
    new: list[DifferenceRun] = []
    for action, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if old_start < old_end:
            old.append((current[old_start:old_end], action != "equal"))
        if new_start < new_end:
            new.append((proposed[new_start:new_end], action != "equal"))
    return tuple(old), tuple(new)


def _visible_text(value: str | None) -> str:
    """What the user sees of a tag value: real punctuation and one space, case kept."""

    if not value:
        return ""
    if value.isascii():
        visible = value if value.isprintable() else _ASCII_CONTROLS.sub(" ", value)
        return " ".join(visible.split())
    normalized = unicodedata.normalize("NFKC", repair_lookalike_punctuation(value)).translate(
        _DISPLAY_PUNCTUATION
    )
    visible = "".join(
        " "
        if unicodedata.category(character) in {"Cc", "Cf", "Cs"}
        or character in {"\N{VARIATION SELECTOR-15}", "\N{VARIATION SELECTOR-16}"}
        else character
        for character in normalized
    )
    return " ".join(visible.split())


def _display_key(value: str | None) -> str:
    """What the user sees of a tag value: real punctuation, one space, no case."""

    return _visible_text(value).casefold()


def metadata_values_differ(current: str | None, proposed: str | None) -> bool:
    """Return whether two tag values differ in a way the user can see.

    Look-alike punctuation counts as its real character (see ``repair_lookalike_punctuation``):
    "Album<U+2236> Title" and "Album: Title" name the same album. Whether a write should still
    spell it with the real character is ``metadata_write_differs``.
    """

    return current != proposed and _display_key(current) != _display_key(proposed)


# Letters an ASCII fold writes as other letters because Unicode does not decompose them into a
# base letter and a mark (0.7.25): "Røyksopp" -> "Royksopp", "Łódź" -> "Lodz", "Æon" -> "Aeon".
# Display keys are casefolded, so only lower-case forms occur ("ß" is already "ss").
_ASCII_FOLDED_LETTERS = str.maketrans(
    {
        "\N{LATIN SMALL LETTER O WITH STROKE}": "o",
        "\N{LATIN SMALL LETTER L WITH STROKE}": "l",
        "\N{LATIN SMALL LETTER D WITH STROKE}": "d",
        "\N{LATIN SMALL LETTER H WITH STROKE}": "h",
        "\N{LATIN SMALL LETTER T WITH STROKE}": "t",
        "\N{LATIN SMALL LETTER DOTLESS I}": "i",
        "\N{LATIN SMALL LETTER ETH}": "d",
        "\N{LATIN SMALL LETTER THORN}": "th",
        "\N{LATIN SMALL LETTER AE}": "ae",
        "\N{LATIN SMALL LIGATURE OE}": "oe",
    }
)


def _without_diacritics(character: str) -> str:
    """``character`` without its combining marks, ASCII-folded ("" for a lone mark)."""

    decomposed = unicodedata.normalize("NFKD", character)
    return "".join(part for part in decomposed if not unicodedata.combining(part)).translate(
        _ASCII_FOLDED_LETTERS
    )


def drops_only_diacritics(current: str | None, proposed: str | None) -> bool:
    """``proposed`` is ``current`` with some of its diacritics removed, and nothing else (0.7.25).

    "Yael Naïm" -> "Yael Naim", "Motörhead" -> "Motorhead", "Hüsker Dü" -> "Husker Du",
    "Røyksopp" -> "Royksopp": MusicBrainz or a catalog spells the act's own name or album in
    plain letters. The file keeps its spelling. Case, look-alike punctuation and typographic
    marks do not count, as in ``metadata_values_differ``. Adding diacritics the file lacks
    ("Celine Dion" -> "Céline Dion") is a correction, not this, and so is a proposal that adds
    one mark while it drops another.
    """

    if (
        not current
        or not proposed
        or current == proposed
        or (current.isascii() and proposed.isascii())
    ):
        return False
    current_key = _display_key(current)
    proposed_key = _display_key(proposed)
    if current_key == proposed_key:
        return False
    position = 0
    dropped = False
    for character in current_key:
        if proposed_key.startswith(character, position):
            position += 1
            continue
        plain = _without_diacritics(character)
        if plain == character:
            return False
        if not plain:
            dropped = True  # a lone combining mark ("İ" casefolds to "i" and a dot above)
            continue
        if not proposed_key.startswith(plain, position):
            return False
        position += len(plain)
        dropped = True
    return dropped and position == len(proposed_key)


# Punctuation that separates or pads a value rather than naming it (0.7.26): a credit that loses
# a trailing comma or a leading dash was cleaned, not respelled.
_SEPARATOR_PUNCTUATION = frozenset(",;:")


def _credit_edge_punctuation(character: str) -> bool:
    """Punctuation an act's name can begin or end with: ".38 Special", "*NSYNC", "'Til Tuesday",
    "...And You Will Know Us by the Trail of Dead", "Wham!", "Sammy Davis Jr." (0.7.26).

    Dashes, underscores and separators (",", ";", ":") pad a value; they name nothing.
    """

    category = unicodedata.category(character)
    return (
        category.startswith("P")
        and category not in {"Pd", "Pc"}
        and character not in _SEPARATOR_PUNCTUATION
    )


def _edge_run(text: str) -> int:
    """How many characters at the start of ``text`` are credit edge punctuation."""

    return next(
        (index for index, character in enumerate(text) if not _credit_edge_punctuation(character)),
        len(text),
    )


def _without_credit_punctuation(value: str) -> set[str]:
    """``value`` without some of its leading or trailing punctuation, without its look-alike
    dots, or both; look-alikes are repaired and ``value`` itself is not included (0.7.26)."""

    repaired = repair_lookalike_punctuation(value).strip()
    forms = {repaired}
    if "\N{ONE DOT LEADER}" in value:
        forms.add(repair_lookalike_punctuation(value.replace("\N{ONE DOT LEADER}", "")).strip())
    variants: set[str] = set()
    for text in forms:
        lead = _edge_run(text)
        trail = _edge_run(text[::-1])
        for start in range(min(lead, len(text)) + 1):
            for end in range(max(len(text) - trail, start + 1), len(text) + 1):
                variants.add(text[start:end].strip())
    variants.discard(repaired)
    variants.discard("")
    return variants


def drops_only_credit_punctuation(current: str | None, proposed: str | None) -> bool:
    """``proposed`` is the artist credit ``current`` without some of its leading or trailing
    punctuation or its look-alike dots, and nothing else (0.7.26).

    "<U+2024>38 Special" (".38 Special" written with a one-dot leader) -> "38 Special":
    MusicBrainz credits some releases of the band without the dot. The act's name keeps the
    file's spelling, as a credit that only drops the file's diacritics does
    (``drops_only_diacritics``); both at once count too. A proposal that adds punctuation ("38
    Special" -> ".38 Special") is a correction, and a look-alike written with the real character
    ("Jr<U+2024>" -> "Jr.") is the 0.7.20 repair; neither is this. Dashes, underscores and
    separators are padding, not part of a name (``_credit_edge_punctuation``).
    """

    if not current or not proposed:
        return False
    proposed_key = _display_key(proposed)
    if _display_key(current) == proposed_key:
        return False
    return any(
        _display_key(variant) == proposed_key or drops_only_diacritics(variant, proposed)
        for variant in _without_credit_punctuation(current)
    )


def _removable_styling(character: str) -> bool:
    """A space, punctuation mark or symbol: what a lossy title restyle drops (0.7.32)."""

    return character.isspace() or unicodedata.category(character)[0] in {"P", "S"}


# Brackets that hold no letter or digit ("[-]", "()"): a tagger's filler, not part of a title.
_EMPTY_BRACKETS = re.compile(r"\s*[(\[{][^\w(\[{)\]}]*[)\]}]")


def _without_title_filler(text: str) -> str:
    """``text`` without what only pads a title (0.7.32): bracket pairs that hold no letter or
    digit ("If I'd Been the One [-]"), and leading or trailing dashes, underscores, commas,
    semicolons, colons and one trailing period ("Hold On Loosely."). Removing them cleans the
    title; it loses nothing."""

    cleaned = _EMPTY_BRACKETS.sub("", text)
    while True:
        previous = cleaned
        cleaned = cleaned.strip()
        while cleaned and _title_padding(cleaned[0]):
            cleaned = cleaned[1:].lstrip()
        while cleaned and _title_padding(cleaned[-1]):
            cleaned = cleaned[:-1].rstrip()
        if cleaned.endswith(".") and not cleaned.endswith(".."):
            cleaned = cleaned[:-1].rstrip()
        if cleaned == previous:
            return cleaned


def _title_padding(character: str) -> bool:
    return unicodedata.category(character) in {"Pd", "Pc"} or character in _SEPARATOR_PUNCTUATION


def drops_only_title_styling(current: str | None, proposed: str | None) -> bool:
    """``proposed`` is the title ``current`` with only information lost (0.7.32).

    It lowers every capital to all-lowercase, removes spaces, or removes punctuation (a hyphen,
    an apostrophe, a question mark, brackets) or turns it into a space, and does nothing else.
    "Exhale (Shoop Shoop)" -> "exhale(shoop shoop)" (a Chinese compilation's lowercase
    listing); "It Keeps Right On A-Hurtin'" -> "It Keeps Right on a Hurtin<U+2019>" (MusicBrainz,
    while the proposed album itself is "It Keeps Right on a<U+2010>Hurtin<U+2019>"). The file
    keeps its title. Typographic apostrophes, quotes and dashes, look-alikes and runs of spaces
    compare as their plain forms, as in ``metadata_values_differ``. A proposal that improves the
    title anywhere is no loss and is written: title case ("Hot For Teacher" -> "Hot for
    Teacher"), a corrected spelling, added punctuation ("Do I Have to Say the Words" -> "Do I
    Have to Say the Words?") or a typographic apostrophe. A tagger's filler the proposal drops
    (empty brackets, edge dashes, a trailing period) is cleaned, not lost
    (``_without_title_filler``).
    """

    if not current or not proposed:
        return False
    current_text = _visible_text(current)
    proposed_text = _visible_text(proposed)
    if current_text == proposed_text:
        return False
    current_text = _without_title_filler(current_text) or current_text
    current_key = current_text.casefold()
    proposed_key = proposed_text.casefold()
    lost = False
    position = 0
    for character in current_key:
        if position < len(proposed_key) and proposed_key[position] == character:
            position += 1
        elif (
            position < len(proposed_key)
            and proposed_key[position] == " "
            and _removable_styling(character)
        ):
            # Punctuation written as a space ("A-Hurtin'" -> "a Hurtin'").
            position += 1
            lost = True
        elif _removable_styling(character):
            lost = True
        else:
            return False
    if position != len(proposed_key):
        return False
    lowered = (
        proposed_text == proposed_text.lower()
        and current_text != current_text.lower()
        and any(character.isalpha() for character in proposed_text)
    )
    return lost or lowered


def keeps_file_spelling(
    current: str | None, proposed: str | None, *, credit: bool = False, title: bool = False
) -> bool:
    """Research only respells the file's value: it drops the file's diacritics (0.7.25) or, for
    an artist credit (``credit``), its edge punctuation or look-alike dots (0.7.26), or, for a
    title (``title``), it only loses capitals, spaces or punctuation (0.7.32,
    ``drops_only_title_styling``)."""

    return (
        drops_only_diacritics(current, proposed)
        or (credit and drops_only_credit_punctuation(current, proposed))
        or (title and drops_only_title_styling(current, proposed))
    )


def spelling_dropped(
    current: str | None, proposed: str | None, *, credit: bool = False, title: bool = False
) -> str | None:
    """What research drops from the file's value when the file keeps its spelling, for the
    Review and Full Auto notes: "diacritics" (0.7.25), "punctuation" for an artist credit
    (0.7.26), "capitals, spaces or punctuation" for a title (0.7.32); None when the file does not
    keep its spelling (``keeps_file_spelling``)."""

    if drops_only_diacritics(current, proposed):
        return "diacritics"
    if credit and drops_only_credit_punctuation(current, proposed):
        return "punctuation"
    if title and drops_only_title_styling(current, proposed):
        return "capitals, spaces or punctuation"
    return None


def with_file_spelling(
    current: str | None,
    proposed: str | None,
    *,
    credit: bool = False,
    title: bool = False,
    plain_punctuation: bool = False,
) -> str | None:
    """The value to write for ``proposed``: the file's own spelling when research only drops its
    diacritics (``drops_only_diacritics``) or, for an artist credit (``credit``), its edge
    punctuation (``drops_only_credit_punctuation``), or, for a title (``title``), when research
    only loses its capitals, spaces or punctuation (``drops_only_title_styling``); otherwise
    ``proposed`` (0.7.25, 0.7.26, 0.7.32).

    A kept spelling is repaired like any written value when the proposal spells a filename-safe
    look-alike with the real character ("Beyoncé Jr<U+2024>" for "Beyonce Jr.") or drops it
    (".38 Special" for "<U+2024>38 Special" researched as "38 Special").

    ``plain_punctuation`` (0.8.37, part LA; a title or an album under ``research_punctuation``
    ``plain``, never an artist credit): the value's typographic marks are written as plain ASCII
    marks unless the file's value uses the same mark (``with_plain_punctuation``).
    """

    value, _reason = projected_file_spelling(
        current, proposed, credit=credit, title=title, plain_punctuation=plain_punctuation
    )
    return value


def projected_file_spelling(
    current: str | None,
    proposed: str | None,
    *,
    credit: bool = False,
    title: bool = False,
    plain_punctuation: bool = False,
) -> tuple[str | None, str | None]:
    """Return the proposed value and the reason for keeping the file's spelling, if any."""

    if current == proposed:
        return proposed, None
    if current is not None and proposed is not None:
        reason = spelling_dropped(current, proposed, credit=credit, title=title)
        if reason is not None:
            kept = (
                repair_lookalike_punctuation(current)
                if repair_lookalike_punctuation(proposed) == proposed
                else current
            )
            return kept, reason
    return (with_plain_punctuation(current, proposed) if plain_punctuation else proposed), None


def with_plain_punctuation(current: str | None, proposed: str | None) -> str | None:
    """``proposed`` with each typographic mark (``PLAIN_PUNCTUATION``) written as its plain ASCII
    mark, except a mark the file's own value ``current`` already uses (0.8.37, part LA).

    "It's a Hard-Knock Life" researched as "It\u2019s a Hard\u2010Knock Life" is written as the
    file spells it; research's correction of the file's "Its a Hard Knock Life" becomes "It's a
    Hard-Knock Life"; a file that already writes "Don\u2019t" keeps its curly apostrophe.
    """

    if not proposed or proposed.isascii():
        return proposed
    used = set(current or "")
    return "".join(
        character
        if character in used or character not in PLAIN_PUNCTUATION
        else PLAIN_PUNCTUATION[character]
        for character in proposed
    )


def metadata_change_proposed(
    current: str | None, proposed: str | None, *, credit: bool = False, title: bool = False
) -> bool:
    """Whether writing a researched value changes what the user sees (0.7.25).

    ``metadata_values_differ``, except that a proposal that only drops the file's diacritics,
    an artist credit's edge punctuation (``credit``, 0.7.26), or a title's capitals, spaces or
    punctuation (``title``, 0.7.32), changes nothing: the file keeps its spelling
    (``with_file_spelling``).
    """

    return metadata_values_differ(current, proposed) and not keeps_file_spelling(
        current, proposed, credit=credit, title=title
    )


def lookalike_punctuation_differs(current: str | None, proposed: str | None) -> bool:
    """``proposed`` spells with the real character what ``current`` writes with a look-alike.

    "Sammy Davis Jr<U+2024>" -> "Sammy Davis Jr.": nothing else visible changes, so
    ``metadata_values_differ`` calls them equal, yet writing the proposal is a style fix like a
    punctuation correction (0.7.20). A proposal that itself carries a look-alike fixes nothing.
    """

    return bool(
        current
        and proposed
        and repair_lookalike_punctuation(current) != current
        and repair_lookalike_punctuation(proposed) == proposed
        and not metadata_values_differ(current, proposed)
    )


def metadata_write_differs(current: str | None, proposed: str | None) -> bool:
    """Whether writing ``proposed`` changes the tag: a visible change or a look-alike fix."""

    return current != proposed and (
        metadata_values_differ(current, proposed)
        or lookalike_punctuation_differs(current, proposed)
    )


def kept_value_as_approved(current: str | None, approved: str | None) -> str | None:
    """The value a Keep Current lock writes: ``current``, as the approval spelled it (0.7.20).

    An approval that writes the file records a kept value with its look-alike punctuation
    repaired, and the Apply manifest must carry the approved value exactly. Any other
    difference keeps ``current`` unchanged.
    """

    if (
        current is not None
        and approved is not None
        and repair_lookalike_punctuation(current) == approved
    ):
        return approved
    return current

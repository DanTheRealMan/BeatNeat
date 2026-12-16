"""Which same-named act a Plex artist's files are by: names, disambiguations, active years.

0.7.98 part B. Example: Plex matched a local artist "The Other Ones" to the Australian-German band
(MusicBrainz 221bdb79...) and a few of its files carried that same wrong id, so
``domain/plex_agent_mismatch.judge`` called the match confirmed; the right entry ("American rock
band formed by former Grateful Dead members", 1998-2002) was among Plex's Fix Match candidates. The
MusicBrainz ids alone cannot tell such acts apart when the files carry the wrong one; what
MusicBrainz says about each candidate can be weighed against what the files say about themselves:

* **name**: the candidate's name against the Plex artist's title and the artist's folder names
  (case, punctuation, "&"/"and" and a leading "The" do not count): another name is no candidate
  for a same-named act (``name_differs``);
* **disambiguation terms**: the candidate's disambiguation words (the generic ones left out:
  "band", "formed", "members" ...) and its areas found in the files' folders and tags (album,
  album artist, genre, comment): "Grateful Dead" in a folder or comment supports the offshoot;
* **active years**: the years the files name (dates, years in folder names) inside or outside
  the candidate's life span.

:func:`weigh` scores one candidate (``supported``, ``neutral``, ``contradicted``, ``name_differs``);
:func:`doubt` says when another same-named candidate fits the files better than the current
match. Read-only facts only; nothing here talks to Plex or MusicBrainz.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, Final, Literal

type IdentityVerdict = Literal["supported", "neutral", "contradicted", "name_differs"]

_WORD: Final = re.compile(r"[a-z0-9]+")
_YEAR: Final = re.compile(r"(?<!\d)(19[0-9]{2}|20[0-9]{2})(?!\d)")
# Words a disambiguation uses for any act: they say nothing about which one.
_GENERIC: Final = frozenset(
    {
        "a",
        "an",
        "and",
        "act",
        "artist",
        "band",
        "by",
        "da",
        "de",
        "del",
        "der",
        "di",
        "do",
        "du",
        "early",
        "ensemble",
        "for",
        "formed",
        "former",
        "formerly",
        "from",
        "group",
        "in",
        "is",
        "known",
        "la",
        "late",
        "le",
        "member",
        "members",
        "music",
        "musical",
        "musician",
        "musicians",
        "named",
        "not",
        "of",
        "on",
        "or",
        "project",
        "s",
        "side",
        "the",
        "to",
        "who",
        "with",
    }
)
_MIN_WORD: Final = 3
_MAX_YEARS: Final = 64


def fold_name(value: str | None) -> str:
    """A name as two spellings of one act compare: accents, case, punctuation, "&" and a
    leading "The" left out."""

    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(character for character in text if not unicodedata.combining(character))
    words = _WORD.findall(text.casefold().replace("&", " and "))
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def _words(value: str | None) -> list[str]:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(character for character in text if not unicodedata.combining(character))
    return _WORD.findall(text.casefold())


@dataclass(frozen=True, slots=True)
class FilesContext:
    """What one artist's files say about themselves: folder names and tag texts, and years."""

    texts: tuple[str, ...]
    years: tuple[int, ...]
    folder_names: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        *,
        folder_names: Iterable[str],
        tag_texts: Iterable[str | None],
        dates: Iterable[str | None] = (),
    ) -> FilesContext:
        folders = tuple(dict.fromkeys(name for name in folder_names if name))
        texts = tuple(dict.fromkeys([*folders, *(text for text in tag_texts if text)]))
        years: list[int] = []
        for source in (*texts, *(date for date in dates if date)):
            years.extend(int(match) for match in _YEAR.findall(source))
        return cls(texts=texts, years=tuple(sorted(set(years)))[:_MAX_YEARS], folder_names=folders)

    def joined_words(self) -> str:
        return " " + " ".join(" ".join(_words(text)) for text in self.texts) + " "


@dataclass(frozen=True, slots=True)
class CandidateFacts:
    """What MusicBrainz says about one candidate (any of it may be unknown)."""

    musicbrainz_id: str | None
    name: str | None
    disambiguation: str | None = None
    country: str | None = None
    area: str | None = None
    begin_area: str | None = None
    first_year: int | None = None
    last_year: int | None = None


@dataclass(frozen=True, slots=True)
class IdentityCheck:
    """One candidate weighed against the files (see the module)."""

    musicbrainz_id: str | None
    name: str | None
    disambiguation: str | None
    verdict: IdentityVerdict
    score: int
    name_agrees: bool
    terms_found: tuple[str, ...] = ()
    years_inside: tuple[int, ...] = ()
    years_outside: tuple[int, ...] = ()
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def document(self) -> dict[str, Any]:
        return {
            "musicbrainz_id": self.musicbrainz_id,
            "name": self.name,
            "disambiguation": self.disambiguation,
            "verdict": self.verdict,
            "score": self.score,
            "name_agrees": self.name_agrees,
            "terms_found": list(self.terms_found),
            "years_inside": list(self.years_inside),
            "years_outside": list(self.years_outside),
            "reasons": list(self.reasons),
        }


def _terms(facts: CandidateFacts) -> tuple[list[str], list[str]]:
    """The candidate's telling words and two-word phrases (disambiguation, areas)."""

    words: list[str] = []
    phrases: list[str] = []
    for source in (facts.disambiguation, facts.area, facts.begin_area):
        tokens = _words(source)
        telling = [token for token in tokens if len(token) >= _MIN_WORD and token not in _GENERIC]
        words.extend(telling)
        for left, right in pairwise(tokens):
            if left in telling and right in telling:
                phrases.append(f"{left} {right}")
    own = set(_words(facts.name))
    # The candidate's own name words prove nothing: every same-named candidate shares them.
    return (
        list(dict.fromkeys(word for word in words if word not in own)),
        list(dict.fromkeys(phrases)),
    )


def weigh(
    facts: CandidateFacts,
    *,
    artist_title: str | None,
    context: FilesContext,
    now_year: int | None = None,
) -> IdentityCheck:
    """One candidate against the artist's title, folder names, tags and years."""

    wanted = {fold_name(artist_title)} - {""}
    wanted.update(fold_name(name) for name in context.folder_names)
    folded = fold_name(facts.name)
    name_agrees = bool(folded) and (folded == fold_name(artist_title) or folded in wanted)
    words, phrases = _terms(facts)
    haystack = context.joined_words()
    found_phrases = [phrase for phrase in phrases if f" {phrase} " in haystack]
    found_words = [word for word in words if f" {word} " in haystack]
    year_now = now_year or datetime.now(UTC).year
    inside: list[int] = []
    outside: list[int] = []
    if facts.first_year is not None:
        last = facts.last_year if facts.last_year is not None else year_now
        for year in context.years:
            (inside if facts.first_year <= year <= last else outside).append(year)
    score = 2 * len(found_words) + 2 * len(found_phrases)
    score += min(len(inside), 3) - min(len(outside), 3)
    reasons: list[str] = []
    if found_phrases or found_words:
        reasons.append(
            "the files name "
            + ", ".join(repr(term) for term in (*found_phrases, *found_words)[:6])
            + " from its MusicBrainz description"
        )
    if inside:
        reasons.append(f"{len(inside)} year(s) the files name fall in its active years")
    if outside:
        reasons.append(f"{len(outside)} year(s) the files name fall outside its active years")
    verdict: IdentityVerdict
    if not name_agrees:
        verdict = "name_differs"
        reasons.insert(0, "its name is not the artist's (nor a folder's)")
    elif score > 0:
        verdict = "supported"
    elif score < 0:
        verdict = "contradicted"
    else:
        verdict = "neutral"
    return IdentityCheck(
        musicbrainz_id=facts.musicbrainz_id,
        name=facts.name,
        disambiguation=facts.disambiguation,
        verdict=verdict,
        score=score,
        name_agrees=name_agrees,
        terms_found=tuple((*found_phrases, *found_words)),
        years_inside=tuple(inside),
        years_outside=tuple(outside),
        reasons=tuple(reasons),
    )


def doubt(current: IdentityCheck | None, others: Sequence[IdentityCheck]) -> IdentityCheck | None:
    """The same-named candidate the files support better than the current match (its score
    positive and above the current match's), else None."""

    contenders = [
        check
        for check in others
        if check.name_agrees
        and check.score > 0
        and (current is None or check.musicbrainz_id != current.musicbrainz_id)
    ]
    if not contenders:
        return None
    best = max(contenders, key=lambda check: check.score)
    if current is not None and current.score >= best.score:
        return None
    return best


# -- 0.7.99: one file's own MusicBrainz artist id against the chosen match --------

type FileActVerdict = Literal["rewrite", "distinct_act_same_name", "identity_unknown"]
# What a title of an act's own catalog (a release group or recording the file's title or album
# names) adds to that act's score: a stronger sign than a description word.
TITLE_POINTS: Final = 3
_PARENTHESIS: Final = re.compile(r"\s*[\(\[][^)\]]*[\)\]]\s*$")


def _title_keys(value: str | None) -> set[str]:
    """A title's fold and its fold without a trailing "(Remastered)" / "[Live]"."""

    if not value:
        return set()
    keys = {fold_name(value), fold_name(_PARENTHESIS.sub("", value))}
    keys.discard("")
    return keys


def catalog_titles_found(
    titles: Iterable[str] | None, *, title: str | None, album: str | None
) -> tuple[str, ...]:
    """Which of the file's title and album an act's catalog titles name ("title", "album")."""

    if not titles:
        return ()
    keys = set().union(*(_title_keys(entry) for entry in titles))
    found: list[str] = []
    if _title_keys(title) & keys:
        found.append("title")
    if _title_keys(album) & keys:
        found.append("album")
    return tuple(found)


@dataclass(frozen=True, slots=True)
class FileActCheck:
    """0.7.99: whether one file's contradicting MusicBrainz artist id is wrong (the
    chosen match's act fits the file better: ``rewrite``) or names another act of the same name
    (``distinct_act_same_name``: its own id fits better, a minority act sharing the Plex
    artist); ``identity_unknown`` when the evidence is even or a lookup failed (``blind``)."""

    verdict: FileActVerdict
    own: IdentityCheck | None
    target: IdentityCheck | None
    own_titles: tuple[str, ...] = ()
    target_titles: tuple[str, ...] = ()
    blind: bool = False
    reasons: tuple[str, ...] = ()

    @property
    def own_score(self) -> int:
        return (0 if self.own is None else self.own.score) + TITLE_POINTS * len(self.own_titles)

    @property
    def target_score(self) -> int:
        return (0 if self.target is None else self.target.score) + TITLE_POINTS * len(
            self.target_titles
        )

    def document(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "own_id": None if self.own is None else self.own.document(),
            "target": None if self.target is None else self.target.document(),
            "own_catalog_titles": list(self.own_titles),
            "target_catalog_titles": list(self.target_titles),
            "own_score": self.own_score,
            "target_score": self.target_score,
            "blind": self.blind,
            "reasons": list(self.reasons),
        }


def judge_file_act(
    own: IdentityCheck | None,
    target: IdentityCheck | None,
    *,
    own_titles: Sequence[str] = (),
    target_titles: Sequence[str] = (),
    blind: bool = False,
) -> FileActCheck:
    """The file's own id against the chosen match (see :class:`FileActCheck`).

    ``distinct_act_same_name`` when the own id's act shares the artist's name and the file
    supports it (its description words, active years, or a release group or recording named by
    the file's title or album) more than the chosen match; ``rewrite`` when the chosen match is
    supported more; else, or when MusicBrainz could not be asked about either act,
    ``identity_unknown``: nothing proves the id wrong, so it is not rewritten unless a reviewer
    includes the file."""

    check = FileActCheck("identity_unknown", own, target, tuple(own_titles), tuple(target_titles))
    reasons: list[str] = []
    if own is not None and own.reasons:
        reasons.append("its own id: " + "; ".join(own.reasons))
    if own_titles:
        reasons.append(
            "its own id's act released a title the file's " + " and ".join(own_titles) + " names"
        )
    if target is not None and target.reasons:
        reasons.append("the chosen match: " + "; ".join(target.reasons))
    if target_titles:
        reasons.append(
            "the chosen match released a title the file's " + " and ".join(target_titles) + " names"
        )
    if blind or own is None or target is None:
        reasons.insert(0, "MusicBrainz could not be asked about both acts (identity check blind)")
        return FileActCheck(
            "identity_unknown",
            own,
            target,
            check.own_titles,
            check.target_titles,
            blind=True,
            reasons=tuple(reasons),
        )
    if own.name_agrees and check.own_score > max(check.target_score, 0):
        verdict: FileActVerdict = "distinct_act_same_name"
    elif check.target_score > check.own_score:
        verdict = "rewrite"
    else:
        verdict = "identity_unknown"
        reasons.insert(0, "the files' evidence fits neither act better")
    return FileActCheck(
        verdict, own, target, check.own_titles, check.target_titles, False, tuple(reasons)
    )


__all__ = [
    "TITLE_POINTS",
    "CandidateFacts",
    "FileActCheck",
    "FileActVerdict",
    "FilesContext",
    "IdentityCheck",
    "IdentityVerdict",
    "catalog_titles_found",
    "doubt",
    "fold_name",
    "judge_file_act",
    "weigh",
]

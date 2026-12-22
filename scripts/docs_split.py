"""Split the long documents into pages GitHub can show, and keep every link pointing at its page.

GitHub stops showing a Markdown file somewhere above 500 KB ("we can't show files that are this
big right now"), and a page of several hundred kilobytes is more than a reader can take in. This
script keeps each long document as a short index (its purpose, its contents and its short
sections) and moves its long sections to pages of their own in a folder named like the document
(``docs/user-guide.md`` → ``docs/user-guide/``). ``SPLITS`` says which sections move:

* a top-level section (``##``) moves to one page: its heading becomes the page's title and every
  heading below it moves up one level;
* a section that is too long for one page moves subsection by subsection (``###``): its heading
  and introduction stay in the index, followed by a list of links to its pages.

The CHANGELOG keeps the newer versions; older ones move to archive pages in ``docs/changelog/``
(``ARCHIVES``), linked from its top. Past entries move unchanged.

The text moves verbatim. Only what a move needs changes: heading levels, relative paths (a link,
an image or an icon written from ``docs/`` is rebased to the page's folder) and links whose
anchor now lives on another page (each anchor is followed to the line it moved with, so a
repeated heading's ``-1`` / ``-2`` anchor finds its own page). Each page gets a navigation line
under its title and at its end. Every link in the repository's Markdown (the README, the root
files, ``docs/**``) is then checked: a link to an anchor that moved is pointed at its page.

The two generators run in the same pass, so their pages and indexes are current:
``scripts/settings_details.py`` (the settings reference, ``docs/business-logic/settings/``) and
``scripts/operation_reference.py`` (the operation reference, ``docs/automation/reference/``).

The split is idempotent: once a document is split, its index holds none of the sections
``SPLITS`` names and only the link check runs. After merging changes made to a document in its
unsplit form, restore that form and run ``--write`` again: the pages are rebuilt from it.

``python scripts/docs_split.py --write`` writes the pages, the indexes and the relinked files;
``--check`` exits 1 when a document still needs splitting or a link points at an anchor that
moved; without an option it lists what it would change.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
# A page past this budget is reported (GitHub's limit is about 500 KB; the documentation test
# fails there).
PAGE_BUDGET = 400_000

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_EXPLICIT = re.compile(r"<a\s+(?:id|name)=\"([^\"]+)\"", re.I)
_ANCHOR_LINE = re.compile(r"^\s*<a\s+(?:id|name)=\"[^\"]+\"\s*>\s*</a>\s*$", re.I)
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
# The target of a Markdown link or image: "](target)", "](<target>)", "](target "title")". The
# link text may start on an earlier line, so only the closing part is matched.
_MARKDOWN_TARGET = re.compile(r"\]\(\s*(<?)([^)\s>]+)(>?)(\s+\"[^\"]*\")?\s*\)")
_HTML_TARGET = re.compile(r"<(?:a|img|source)\b[^>]*?\b(?:href|src|srcset)=\"([^\"]+)\"", re.I)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
_GENERATED_BLOCK = re.compile(
    r"<!-- (settings-details|operation-reference|changelog-archives|contents):begin"
)


def github_slug(heading: str) -> str:
    """GitHub's anchor for a heading's text (before the ``-1`` suffix of a repeat); the same
    rule as ``tests/unit/test_documentation_links.py``."""

    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("*", "")
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def plain_title(heading: str) -> str:
    """A heading's text as a link shows it: no images, tags or emphasis."""

    text = re.sub(r"<[^>]+>", "", heading)
    return " ".join(text.replace("**", "").split())


# ---- the plan ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Move:
    """A section that moves to a page: its heading's anchor, and the page's file name."""

    anchor: str
    page: str = ""

    @property
    def file_name(self) -> str:
        return self.page or f"{self.anchor}.md"


@dataclass(frozen=True, slots=True)
class Split:
    document: str  # relative to the repository root
    title: str  # the document's name in a page's navigation line
    moves: tuple[Move, ...]
    # The business-logic index's contents is a table of its parts (0.8.36, part SP).
    contents_table: bool = False

    @property
    def folder(self) -> str:
        return self.document.removesuffix(".md")


def _moves(*anchors: str, **pages: str) -> tuple[Move, ...]:
    return tuple(Move(anchor, pages.get(anchor.replace("-", "_"), "")) for anchor in anchors)


SPLITS: tuple[Split, ...] = (
    Split(
        "docs/business-logic.md",
        "How BeatNeat works",
        _moves(
            # Deep Research and the original-release policy: one page per subsection.
            "how-deep-research-works",
            "the-original-release-policy-in-brief",
            "rules-settings-and-full-auto",
            "what-counts-as-the-acts-album",
            "singles-and-their-later-albums",
            "various-artists-originals-soundtracks-and-cast-albums",
            "editions-bonus-tracks-special-deluxe-and-later-editions",
            "hits-and-career-collections",
            "earlier-albums-much-later-albums-and-reused-proposals",
            "edits-longer-takes-remixes-and-re-recordings",
            "live-albums",
            "dates-and-date-precision",
            "much-longer-files-and-the-fingerprints-own-recordings",
            "credits-album-artist-duets-bands-and-spellings",
            "titles-track-numbers-and-album-frames",
            "ranking-safeguards-flagged-releases-and-other-acts-recordings",
            "the-accuracy-engine-and-accuracy-evidence",
            "non-music-content",
            "approved-copies-twins-and-contradictions",
            "rule-conflicts-and-precedence",
            "reviewer-decisions",
            # Naming, artwork, duplicates and Plex: one page per subsection.
            "tags-and-names-a-write-produces",
            "artwork-and-covers",
            "duplicate-copies",
            "lossless-conversion-and-file-formats",
            "plex-synchronization",
            # Whole sections.
            "safety-gates",
            "operations-providers-and-performance",
            various_artists_originals_soundtracks_and_cast_albums="various-artists-originals.md",
            editions_bonus_tracks_special_deluxe_and_later_editions="editions.md",
            earlier_albums_much_later_albums_and_reused_proposals="earlier-and-later-albums.md",
            edits_longer_takes_remixes_and_re_recordings="edits-remixes-and-re-recordings.md",
            much_longer_files_and_the_fingerprints_own_recordings="much-longer-files.md",
            credits_album_artist_duets_bands_and_spellings="credits.md",
            ranking_safeguards_flagged_releases_and_other_acts_recordings="ranking-safeguards.md",
            the_accuracy_engine_and_accuracy_evidence="accuracy-engine.md",
            approved_copies_twins_and_contradictions="approved-copies-and-twins.md",
        ),
        contents_table=True,
    ),
    Split(
        "docs/automation.md",
        "Automation",
        _moves(
            "safety-model",
            "servers-clients-and-runs",
            "library",
            "review-and-apply",
            "full-auto-batches-and-tranche-jobs",
            "artwork-and-covers",
            "duplicates",
            "tags-names-and-identifiers",
            "plex",
            "playback-and-track-links",
            "maintenance-settings-and-updates",
            full_auto_batches_and_tranche_jobs="full-auto.md",
        ),
    ),
    Split(
        "docs/user-guide.md",
        "User guide",
        _moves(
            "the-desktop-app",
            "scanning-and-the-library",
            "fingerprinting",
            "providers-and-accounts",
            "identification-and-research",
            "review-and-apply",
            "full-auto-and-batch-processing",
            "duplicates",
            "activity-undo-and-recovery",
            "tools",
            "plex",
            "diagnostics-and-maintenance",
            "working-with-the-automation-server",
            "the-assistant",
            "settings",
            full_auto_and_batch_processing="full-auto.md",
            working_with_the_automation_server="automation-server.md",
        ),
    ),
    Split(
        "docs/developer-reference.md",
        "Developer reference",
        _moves(
            "scanning-inventory-and-paths",
            "audio-formats-conversions-and-repairs",
            "identification-and-the-musicbrainz-mirror",
            "deep-research-and-the-release-engine",
            "review-reviewer-decisions-and-history",
            "full-auto-tranches-batches-and-operation-runs",
            "the-write-path",
            "artwork",
            "genres-junk-genres-the-genre-rules-and-the-genre-repair",
            "remembered-reads-and-their-invalidation",
            "duplicates",
            "plex",
            "library-audits",
            "settings-curation-rules-and-profiles",
            "automation-service-and-transports",
            "desktop-ui",
            "database-migrations-and-retention",
            "providers-and-network",
            "tests-and-ci",
            identification_and_the_musicbrainz_mirror="identification.md",
            deep_research_and_the_release_engine="deep-research.md",
            review_reviewer_decisions_and_history="review-and-history.md",
            full_auto_tranches_batches_and_operation_runs="full-auto-and-runs.md",
            genres_junk_genres_the_genre_rules_and_the_genre_repair="genres.md",
            remembered_reads_and_their_invalidation="remembered-reads.md",
            settings_curation_rules_and_profiles="settings-and-rules.md",
            automation_service_and_transports="automation-service.md",
            database_migrations_and_retention="database.md",
        ),
    ),
    Split(
        "docs/album-choice-rules.md",
        "Album choice rules",
        _moves(
            # Rules by topic: one page per subsection.
            "identity-which-recording-the-file-holds",
            "singles-and-their-later-albums",
            "various-artists-originals-soundtracks-and-cast-albums",
            "edits-longer-takes-remixes-and-re-recordings",
            "editions-bonus-tracks-special-deluxe-regional-and-later-editions",
            "hits-collections-compilations-and-b-sides-collections",
            "ranking-safeguards-flagged-releases-and-other-acts-recordings",
            "credits-album-artist-featured-artists-duets-bands-and-joint-credits",
            "dates",
            "titles-track-numbers-and-album-frames",
            "covers",
            "non-music-content",
            "approved-copies-twins-and-contradictions",
            "mpeg-layer-ii-files",
            "the-accuracy-engine",
            "accuracy-evidence-discogs-proof-and-the-credit-model",
            identity_which_recording_the_file_holds="identity.md",
            various_artists_originals_soundtracks_and_cast_albums="various-artists-originals.md",
            edits_longer_takes_remixes_and_re_recordings="edits-remixes-and-re-recordings.md",
            editions_bonus_tracks_special_deluxe_regional_and_later_editions="editions.md",
            hits_collections_compilations_and_b_sides_collections="hits-and-compilations.md",
            ranking_safeguards_flagged_releases_and_other_acts_recordings="ranking-safeguards.md",
            credits_album_artist_featured_artists_duets_bands_and_joint_credits="credits.md",
            accuracy_evidence_discogs_proof_and_the_credit_model="accuracy-evidence.md",
        ),
    ),
    Split(
        "docs/project-status.md",
        "Project status",
        _moves(
            # Current capabilities: one page per subsection.
            "library-and-scanning",
            "formats-conversions-and-repairs",
            "identification",
            "deep-research-and-the-release-engine",
            "review-and-history",
            "full-auto-tranches-and-operation-runs",
            "the-write-path-and-recovery",
            "artwork",
            "duplicates",
            "plex",
            "library-audits",
            "settings-curation-rules-and-profiles",
            "automation-interfaces",
            "desktop",
            "database",
            "providers",
            "packaging-and-ci",
            # A whole section.
            "known-limitations-and-caveats",
            deep_research_and_the_release_engine="deep-research.md",
            full_auto_tranches_and_operation_runs="full-auto-and-runs.md",
            settings_curation_rules_and_profiles="settings-and-rules.md",
            known_limitations_and_caveats="known-limitations.md",
        ),
    ),
    Split(
        "docs/data-safety.md",
        "Data safety",
        _moves(
            "repairs-of-earlier-writes",
            "audio-repairs-and-conversions",
            "artwork",
            "duplicates",
            "plex",
            "research-and-curation-rules",
            "full-auto-batches-and-runs",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Archive:
    """A CHANGELOG archive page and the versions it holds (inclusive)."""

    page: str
    first: tuple[int, int, int]
    last: tuple[int, int, int]

    @property
    def label(self) -> str:
        return f"{'.'.join(map(str, self.first))} to {'.'.join(map(str, self.last))}"


CHANGELOG = "CHANGELOG.md"
# Newest first. A new archive goes at the top when the CHANGELOG nears the page budget.
ARCHIVES: tuple[Archive, ...] = (
    Archive("docs/changelog/0.8.60-0.8.69.md", (0, 8, 60), (0, 8, 69)),
    Archive("docs/changelog/0.8.50-0.8.59.md", (0, 8, 50), (0, 8, 59)),
    Archive("docs/changelog/0.8.40-0.8.49.md", (0, 8, 40), (0, 8, 49)),
    Archive("docs/changelog/0.8.30-0.8.39.md", (0, 8, 30), (0, 8, 39)),
    Archive("docs/changelog/0.8.20-0.8.29.md", (0, 8, 20), (0, 8, 29)),
    Archive("docs/changelog/0.8.0-0.8.19.md", (0, 8, 0), (0, 8, 19)),
    Archive("docs/changelog/0.7.70-0.7.99.md", (0, 7, 70), (0, 7, 99)),
    Archive("docs/changelog/0.1.0-0.7.69.md", (0, 1, 0), (0, 7, 69)),
)
_ENTRY = re.compile(r"^## (\d+)\.(\d+)\.(\d+|x)\b")
_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
ARCHIVES_BEGIN = "<!-- changelog-archives:begin (generated by scripts/docs_split.py) -->"
ARCHIVES_END = "<!-- changelog-archives:end -->"
CONTENTS_BEGIN = "<!-- contents:begin (generated by scripts/docs_split.py) -->"
CONTENTS_END = "<!-- contents:end -->"


# ---- documents as lines with their origin ------------------------------------------------------


@dataclass(slots=True)
class Line:
    """One output line, and where its relative links were written from."""

    text: str
    origin: Path  # the file whose folder the line's relative links are relative to
    number: int | None = None  # its line index in ``origin`` (None for a new line)
    generated: bool = False  # written by a generator: never relinked


@dataclass(slots=True)
class Heading:
    index: int
    level: int
    text: str
    anchor: str


def headings(texts: list[str]) -> list[Heading]:
    """The headings outside fenced blocks, with their GitHub anchors (repeats numbered)."""

    found: list[Heading] = []
    seen: dict[str, int] = defaultdict(int)
    for index, text in _prose(texts):
        match = _HEADING.match(text)
        if match:
            base = github_slug(match.group(2))
            count = seen[base]
            seen[base] += 1
            anchor = base if count == 0 else f"{base}-{count}"
            found.append(Heading(index, len(match.group(1)), match.group(2), anchor))
    return found


def _prose(texts: list[str]) -> Iterable[tuple[int, str]]:
    fence: str | None = None
    for index, text in enumerate(texts):
        match = _FENCE.match(text)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence) and not match.group(2).strip():
                fence = None
            continue
        if fence is None:
            yield index, text


def anchors_by_line(texts: list[str]) -> dict[int, list[str]]:
    """Every anchor of a document, by the line that holds it."""

    found: dict[int, list[str]] = defaultdict(list)
    for index, text in _prose(texts):
        found[index].extend(_EXPLICIT.findall(text))
    for heading in headings(texts):
        found[heading.index].append(heading.anchor)
    return found


def _section_start(texts: list[str], index: int) -> int:
    """A heading's section starts at the explicit anchors directly above it."""

    start = index
    probe = index - 1
    while probe >= 0 and (not texts[probe].strip() or _ANCHOR_LINE.match(texts[probe])):
        if _ANCHOR_LINE.match(texts[probe]):
            start = probe
        probe -= 1
    return start


def _trim(lines: list[Line]) -> list[Line]:
    while lines and not lines[0].text.strip():
        lines.pop(0)
    while lines and not lines[-1].text.strip():
        lines.pop()
    return lines


def _collapse_blank_runs(lines: list[Line]) -> list[Line]:
    result: list[Line] = []
    for line in lines:
        if not line.text.strip() and result and not result[-1].text.strip():
            continue
        result.append(line)
    return result


def _relative(target: Path, start: Path) -> str:
    return Path(os.path.relpath(target, start)).as_posix()


# ---- splitting one document ---------------------------------------------------------------------


@dataclass(slots=True)
class Unit:
    move: Move
    heading: Heading
    start: int
    end: int  # exclusive
    page: Path


@dataclass(slots=True)
class Result:
    """What a pass produces: every output file, the anchor moves and the pages' title anchors."""

    files: dict[Path, list[Line]] = field(default_factory=dict)
    moved: dict[tuple[Path, str], tuple[Path, int]] = field(default_factory=dict)
    titles: dict[Path, frozenset[str]] = field(default_factory=dict)
    pages: set[Path] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _units(split: Split, texts: list[str], root: Path) -> list[Unit]:
    found = headings(texts)
    by_anchor = {heading.anchor: heading for heading in found}
    units: list[Unit] = []
    for move in split.moves:
        heading = by_anchor.get(move.anchor)
        if heading is None or heading.level not in (2, 3):
            continue
        later = [
            other for other in found if other.index > heading.index and other.level <= heading.level
        ]
        end = _section_start(texts, later[0].index) if later else len(texts)
        page = root / split.folder / move.file_name
        units.append(Unit(move, heading, _section_start(texts, heading.index), end, page))
    units.sort(key=lambda unit: unit.start)
    for previous, current in pairwise(units):
        if current.start < previous.end:
            raise SystemExit(
                f"{split.document}: {current.move.anchor} lies inside {previous.move.anchor}"
            )
    return units


def _navigation(
    split: Split, unit: Unit, units: list[Unit], texts: list[str], index_path: Path
) -> str:
    """The page's navigation line: the document (and the parent section), previous and next."""

    found = headings(texts)
    level = unit.heading.level
    parent = None
    if level == 3:
        parent = max(
            (heading for heading in found if heading.level == 2 and heading.index < unit.start),
            key=lambda heading: heading.index,
        )
    siblings = [
        heading
        for heading in found
        if heading.level == level
        and heading.anchor not in {"contents", "see-also", "related-documentation"}
        and (
            parent is None
            or parent.index
            < heading.index
            < min(
                (h.index for h in found if h.level <= 2 and h.index > parent.index),
                default=len(texts),
            )
        )
    ]
    pages = {other.heading.anchor: other.page for other in units}
    page_folder = unit.page.parent

    def link(heading: Heading) -> str:
        title = plain_title(heading.text)
        if heading.anchor in pages:
            return f"[{title}]({_relative(pages[heading.anchor], page_folder)})"
        return f"[{title}]({_relative(index_path, page_folder)}#{heading.anchor})"

    home = f"[{split.title}]({_relative(index_path, page_folder)})"
    if parent is not None:
        home += f" > {link(parent)}"
    parts = [f"**{home}**"]
    position = next(
        i for i, heading in enumerate(siblings) if heading.anchor == unit.heading.anchor
    )
    if position > 0:
        parts.append(f"Previous: {link(siblings[position - 1])}")
    if position + 1 < len(siblings):
        parts.append(f"Next: {link(siblings[position + 1])}")
    return " · ".join(parts)


def _contents_table(split: Split, texts: list[str], units: list[Unit], index: Path) -> list[str]:
    """The index's contents as a table: each part (a section of the index or a page) and its
    topics."""

    pages = {unit.heading.anchor: unit.page for unit in units}
    found = headings(texts)
    folder = index.parent

    def link(heading: Heading, part_page: Path | None) -> str:
        title = plain_title(heading.text)
        if heading.anchor in pages:
            return f"[{title}]({_relative(pages[heading.anchor], folder)})"
        if part_page is not None:
            return f"[{title}]({_relative(part_page, folder)}#{heading.anchor})"
        return f"[{title}](#{heading.anchor})"

    rows = ["| Part | Topics |", "|---|---|"]
    tops = [heading for heading in found if heading.level == 2 and heading.anchor != "contents"]
    for position, top in enumerate(tops):
        stop = tops[position + 1].index if position + 1 < len(tops) else len(texts)
        part_page = pages.get(top.anchor)
        topics = [
            link(heading, part_page)
            for heading in found
            if heading.level == 3 and top.index < heading.index < stop
        ]
        rows.append(f"| {link(top, None)} | {' · '.join(topics)} |")
    return [CONTENTS_BEGIN, "", *rows, "", CONTENTS_END]


def split_document(split: Split, text: str, root: Path, result: Result) -> list[Line] | None:
    """The document's index as lines, its pages into ``result``; None when nothing moves."""

    path = root / split.document
    texts = text.split("\n")
    units = _units(split, texts, root)
    if not units:
        return None
    anchors = anchors_by_line(texts)
    listed = _listed_in_introduction(texts, units)
    # Where each original line goes: (output file, position), filled while building.
    placement: dict[int, tuple[Path, int]] = {}
    index_lines: list[Line] = []
    cursor = 0
    for number, unit in enumerate(units):
        for original in range(cursor, unit.start):
            index_lines.append(Line(texts[original], path, original))
        cursor = unit.end
        if unit.heading.level == 3 and unit.page not in listed:
            previous = units[number - 1] if number else None
            if previous is None or previous.end != unit.start or previous.heading.level != 3:
                index_lines.append(Line("", path))
            title = plain_title(unit.heading.text)
            index_lines.append(Line(f"- [{title}]({_relative(unit.page, path.parent)})", path))
            following = units[number + 1] if number + 1 < len(units) else None
            if following is None or following.start != unit.end or following.heading.level != 3:
                index_lines.append(Line("", path))
        page_lines = _page(split, unit, units, texts, path)
        result.files[unit.page] = page_lines
        result.pages.add(unit.page)
        result.titles[unit.page] = frozenset(
            anchor
            for original in range(unit.start, unit.heading.index + 1)
            for anchor in anchors.get(original, [])
        )
    for original in range(cursor, len(texts)):
        index_lines.append(Line(texts[original], path, original))
    index_lines = _collapse_blank_runs(index_lines)
    if split.contents_table:
        index_lines = _with_contents_table(split, texts, units, path, index_lines)
    result.files[path] = index_lines
    for output, lines in [
        (path, index_lines),
        *((unit.page, result.files[unit.page]) for unit in units),
    ]:
        for position, line in enumerate(lines):
            if line.origin == path and line.number is not None:
                placement[line.number] = (output, position)
    for original, names in anchors.items():
        if original in placement:
            for name in names:
                result.moved[(path, name)] = placement[original]
    return index_lines


def _listed_in_introduction(texts: list[str], units: list[Unit]) -> set[Path]:
    """The pages of a run of subsections whose section's introduction already links each of
    them: the run then needs no list of links of its own."""

    found = headings(texts)
    listed: set[Path] = set()
    runs: list[list[Unit]] = []
    for unit in units:
        if unit.heading.level != 3:
            continue
        if runs and runs[-1][-1].end == unit.start:
            runs[-1].append(unit)
        else:
            runs.append([unit])
    for run in runs:
        parent = max(
            (heading for heading in found if heading.level == 2 and heading.index < run[0].start),
            key=lambda heading: heading.index,
            default=None,
        )
        if parent is None:
            continue
        introduction = "\n".join(texts[parent.index : run[0].start])
        linked = set(re.findall(r"\]\(#([\w-]+)\)", introduction))
        if all(unit.heading.anchor in linked for unit in run):
            listed.update(unit.page for unit in run)
    return listed


def _page(split: Split, unit: Unit, units: list[Unit], texts: list[str], index: Path) -> list[Line]:
    shift = unit.heading.level - 1
    lines: list[Line] = []
    for original in range(unit.start, unit.heading.index):
        if _ANCHOR_LINE.match(texts[original]):
            lines.append(Line(texts[original], index, original))
    navigation = _navigation(split, unit, units, texts, index)
    heading_text = texts[unit.heading.index]
    lines.append(Line(heading_text[shift:], index, unit.heading.index))
    lines.append(Line("", unit.page))
    lines.append(Line(navigation, unit.page))
    lines.append(Line("", unit.page))
    body: list[Line] = []
    prose = {position for position, _ in _prose(texts)}
    for original in range(unit.heading.index + 1, unit.end):
        text = texts[original]
        if original in prose and _HEADING.match(text):
            text = text[shift:]
        body.append(Line(text, index, original))
    lines.extend(_trim(body))
    lines.extend((Line("", unit.page), Line(navigation, unit.page), Line("", unit.page)))
    return lines


def _with_contents_table(
    split: Split, texts: list[str], units: list[Unit], index: Path, lines: list[Line]
) -> list[Line]:
    table = [Line(text, index) for text in _contents_table(split, texts, units, index)]
    position = next((i for i, line in enumerate(lines) if line.text.strip() == "## Contents"), None)
    if position is None:
        return lines
    stop = next(
        (
            i
            for i in range(position + 1, len(lines))
            if _HEADING.match(lines[i].text) or _ANCHOR_LINE.match(lines[i].text)
        ),
        len(lines),
    )
    return [*lines[: position + 1], Line("", index), *table, Line("", index), *lines[stop:]]


# ---- the CHANGELOG archives ----------------------------------------------------------------------


def _version(match: re.Match[str]) -> tuple[int, int, int]:
    patch = match.group(3)
    return int(match.group(1)), int(match.group(2)), 999 if patch == "x" else int(patch)


def _archive_of(version: tuple[int, int, int]) -> Archive | None:
    for archive in ARCHIVES:
        if archive.first <= version <= archive.last:
            return archive
    return None


def split_changelog(text: str, root: Path, result: Result) -> list[Line]:
    path = root / CHANGELOG
    texts = text.split("\n")
    anchors = anchors_by_line(texts)
    entries: list[tuple[int, int, Archive | None]] = []
    found = [heading for heading in headings(texts) if heading.level == 2]
    for position, heading in enumerate(found):
        stop = found[position + 1].index if position + 1 < len(found) else len(texts)
        match = _ENTRY.match(texts[heading.index])
        entries.append((heading.index, stop, _archive_of(_version(match)) if match else None))
    archived: dict[str, list[int]] = defaultdict(list)
    keep: list[int] = list(range(found[0].index if found else len(texts)))
    for start, stop, archive in entries:
        if archive is None:
            keep.extend(range(start, stop))
        else:
            archived[archive.page].extend(range(start, stop))
    lines = [Line(texts[index], path, index) for index in keep]
    for archive in ARCHIVES:
        page = root / archive.page
        numbers = archived.get(archive.page)
        if not numbers:
            # A new archive changes the previous page's neighbour, even though no
            # release entries move into that page. Keep its original line numbers.
            if page.is_file():
                existing = _read(page)
                for line in existing:
                    if line.text.startswith("**[Changelog](../../CHANGELOG.md)** · Newer: "):
                        line.text = _archive_navigation(archive)
                result.files[page] = existing
            continue
        result.files[page] = _archive_page(
            archive, [Line(texts[i], path, i) for i in numbers], page
        )
        result.pages.add(page)
        result.titles[page] = frozenset()
    if archived:
        for output, output_lines in [
            (path, lines),
            *((root / a, result.files[root / a]) for a in archived),
        ]:
            for position, line in enumerate(output_lines):
                if line.origin == path and line.number is not None:
                    for name in anchors.get(line.number, []):
                        result.moved[(path, name)] = (output, position)
    return _with_archive_list(lines, path, root, result)


def _archive_navigation(archive: Archive) -> str:
    position = ARCHIVES.index(archive)
    newer = (
        f"[{ARCHIVES[position - 1].label}]({Path(ARCHIVES[position - 1].page).name})"
        if position
        else "[Recent releases](../../CHANGELOG.md)"
    )
    older = (
        f"[{ARCHIVES[position + 1].label}]({Path(ARCHIVES[position + 1].page).name})"
        if position + 1 < len(ARCHIVES)
        else ""
    )
    return f"**[Changelog](../../CHANGELOG.md)** · Newer: {newer}" + (
        f" · Older: {older}" if older else ""
    )


def _archive_page(archive: Archive, entries: list[Line], page: Path) -> list[Line]:
    navigation = _archive_navigation(archive)
    purpose = (
        f"The changelog entries of versions {archive.label}, most recent first. They moved here "
        "from the [changelog](../../CHANGELOG.md) as they were written, so that each page stays "
        "small enough for GitHub to show; the changelog keeps the newer versions."
    )
    head = [f"# Changelog: {archive.label}", "", navigation, "", purpose, ""]
    lines = [Line(text, page) for text in head]
    lines.extend(_trim(list(entries)))
    lines.extend((Line("", page), Line(navigation, page), Line("", page)))
    return lines


def _archive_list(root: Path, result: Result, path: Path) -> list[str]:
    rows = []
    for archive in ARCHIVES:
        page = root / archive.page
        lines = result.files.get(page)
        texts = (
            [line.text for line in lines]
            if lines is not None
            else page.read_text(encoding="utf-8").split("\n")
            if page.is_file()
            else []
        )
        dates = sorted(date for text in texts if _ENTRY.match(text) for date in _DATE.findall(text))
        span = f" ({dates[0]} to {dates[-1]})" if dates else ""
        rows.append(f"- [{archive.label}]({_relative(page, path.parent)}){span}")
    return [
        ARCHIVES_BEGIN,
        "",
        "**Older versions** are on archive pages, so that each page stays small enough for GitHub "
        "to show:",
        "",
        *rows,
        "",
        ARCHIVES_END,
    ]


def _with_archive_list(lines: list[Line], path: Path, root: Path, result: Result) -> list[Line]:
    if not ARCHIVES:
        return lines
    block = [Line(text, path) for text in _archive_list(root, result, path)]
    texts = [line.text for line in lines]
    if ARCHIVES_BEGIN in texts and ARCHIVES_END in texts:
        start, end = texts.index(ARCHIVES_BEGIN), texts.index(ARCHIVES_END)
        return [*lines[:start], *block, *lines[end + 1 :]]
    # First time: after the paragraph that says where each series starts.
    anchor = next(
        (i for i, text in enumerate(texts) if text.startswith("**Where each series starts:**")),
        None,
    )
    if anchor is None:
        anchor = next(i for i, text in enumerate(texts) if text.startswith("## "))
        return [*lines[:anchor], *block, Line("", path), *lines[anchor:]]
    stop = next(i for i in range(anchor, len(texts)) if not texts[i].strip())
    return [*lines[:stop], Line("", path), *block, *lines[stop:]]


# ---- the generators -----------------------------------------------------------------------------


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return sys.modules[name]


def _generated(files: dict[Path, list[Line]], root: Path, result: Result) -> None:
    """Run the settings and operation generators over the indexes in ``files``."""

    for name in ("settings_details", "operation_reference"):
        module = _load(name)
        index = Path(
            module.BUSINESS_LOGIC_DOC if name == "settings_details" else module.AUTOMATION_DOC
        )
        index = root / index.relative_to(ROOT)
        lines = files.get(index)
        if lines is None:
            lines = _read(index)
            files[index] = lines
        outputs: Mapping[Path, str] = module.outputs("\n".join(line.text for line in lines))
        for target, content in outputs.items():
            target = root / Path(target).relative_to(ROOT)
            if target == index:
                files[index] = _merge_generated(lines, content.split("\n"), index)
            else:
                files[target] = [Line(text, target, generated=True) for text in content.split("\n")]
                result.pages.add(target)
                result.titles[target] = frozenset(
                    anchors_by_line(content.split("\n")).get(_first_title(content), [])
                )


def _first_title(content: str) -> int:
    return next((i for i, text in enumerate(content.split("\n")) if text.startswith("# ")), 0)


def _merge_generated(lines: list[Line], generated: list[str], path: Path) -> list[Line]:
    """``lines`` with the generator's blocks taken from ``generated`` (the same document with
    its blocks current); other lines keep their origin."""

    result: list[Line] = []
    source = 0
    target = 0
    while source < len(lines):
        text = lines[source].text
        match = _GENERATED_BLOCK.match(text.strip())
        if match and match.group(1) in ("settings-details", "operation-reference"):
            end_marker = f"<!-- {match.group(1)}:end -->"
            while source < len(lines) and lines[source].text.strip() != end_marker:
                source += 1
            while generated[target].strip() != text.strip():
                target += 1
            stop = generated.index(end_marker, target)
            result.extend(Line(item, path, generated=True) for item in generated[target : stop + 1])
            target = stop + 1
            source += 1
            continue
        result.append(lines[source])
        source += 1
        target += 1
    return result


# ---- relinking ----------------------------------------------------------------------------------


def _read(path: Path) -> list[Line]:
    return [
        Line(text, path, number)
        for number, text in enumerate(path.read_text(encoding="utf-8").split("\n"))
    ]


def _documents(root: Path) -> list[Path]:
    return sorted([*root.glob("*.md"), *(root / "docs").rglob("*.md")])


def _folders(root: Path) -> dict[Path, Path]:
    folders = {root / split.document: root / split.folder for split in SPLITS}
    folders[root / CHANGELOG] = root / "docs" / "changelog"
    return folders


@dataclass(slots=True)
class Linker:
    root: Path
    files: dict[Path, list[Line]]
    result: Result
    anchors: dict[Path, frozenset[str]] = field(default_factory=dict)
    broken: list[str] = field(default_factory=list)
    changed: int = 0
    folders: dict[Path, Path] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for path, lines in self.files.items():
            self.anchors[path] = frozenset(
                name
                for names in anchors_by_line([line.text for line in lines]).values()
                for name in names
            )
        self.folders = _folders(self.root)

    def _anchors_of(self, path: Path) -> frozenset[str]:
        if path not in self.anchors:
            texts = path.read_text(encoding="utf-8").split("\n") if path.is_file() else []
            self.anchors[path] = frozenset(
                name for names in anchors_by_line(texts).values() for name in names
            )
        return self.anchors[path]

    def _position_anchor(self, output: Path, position: int, original: str) -> str | None:
        texts = [line.text for line in self.files[output]]
        names = anchors_by_line(texts).get(position, [])
        if original in names:
            return original
        heading = [name for name in names if not _EXPLICIT.search(texts[position])]
        return heading[0] if heading else (names[0] if names else None)

    def resolve(self, target: Path, fragment: str) -> tuple[Path, str] | None:
        moved = self.result.moved.get((target, fragment))
        if moved is not None:
            output, position = moved
            name = self._position_anchor(output, position, fragment)
            if name is not None:
                return output, name
        if fragment in self._anchors_of(target):
            return target, fragment
        # A split document's pages, and the generated pages, live in its folder.
        folder = self.folders.get(target, target.with_suffix(""))
        if folder is not None:
            candidates = [
                path
                for path in self.files
                if path.is_relative_to(folder) and fragment in self._anchors_of(path)
            ]
            if len(candidates) == 1:
                return candidates[0], fragment
        return None

    def rewrite(self, path: Path, line: Line, target: str) -> str:
        if not target or _SCHEME.match(target) or target.startswith("//"):
            return target
        file_part, hash_mark, fragment = target.partition("#")
        base = line.origin.parent
        destination = Path(os.path.normpath(base / file_part)) if file_part else line.origin
        new_file, new_fragment = destination, fragment
        if hash_mark and fragment and destination.suffix == ".md":
            resolved = self.resolve(destination, fragment)
            if resolved is None:
                self.broken.append(f"{_relative(path, self.root)}: {target}")
            else:
                new_file, new_fragment = resolved
        if (
            new_file in self.result.pages
            and new_fragment in self.result.titles.get(new_file, frozenset())
            and new_file != path
        ):
            new_fragment = ""
        if (
            new_file == destination
            and new_fragment == fragment
            and path.parent == base
            and not (file_part == "" and path != line.origin)
        ):
            return target
        if new_file == path and new_fragment:
            rewritten = f"#{new_fragment}"
        else:
            rewritten = _relative(new_file, path.parent) + (
                f"#{new_fragment}" if new_fragment else ""
            )
            if new_file.is_dir() or file_part.endswith("/"):
                rewritten = rewritten.rstrip("/") + "/"
        if rewritten != target:
            self.changed += 1
        return rewritten

    def relink(self, path: Path, lines: list[Line]) -> list[Line]:
        fence: str | None = None
        generated_block = False
        output: list[Line] = []
        for line in lines:
            text = line.text
            match = _FENCE.match(text)
            if match:
                marker = match.group(1)
                if fence is None:
                    fence = marker[0] * 3
                elif marker.startswith(fence) and not match.group(2).strip():
                    fence = None
                output.append(line)
                continue
            block = _GENERATED_BLOCK.match(text.strip())
            if block and block.group(1) in ("settings-details", "operation-reference"):
                generated_block = True
            if text.strip() in (
                "<!-- settings-details:end -->",
                "<!-- operation-reference:end -->",
            ):
                generated_block = False
            if fence is not None or line.generated or generated_block:
                output.append(line)
                continue
            output.append(Line(self._relink_text(path, line), line.origin, line.number))
        return output

    def _relink_text(self, path: Path, line: Line) -> str:
        text = line.text
        code = [(m.start(), m.end()) for m in _INLINE_CODE.finditer(text)]

        def outside(position: int) -> bool:
            return not any(start <= position < end for start, end in code)

        pieces: list[tuple[int, int, str]] = []
        for match in _MARKDOWN_TARGET.finditer(text):
            if outside(match.start()):
                start, end = match.span(2)
                pieces.append((start, end, self.rewrite(path, line, match.group(2))))
        for match in _HTML_TARGET.finditer(text):
            if outside(match.start()):
                start, end = match.span(1)
                value = match.group(1)
                if "srcset" in match.group(0)[: match.start(1) - match.start()].lower():
                    candidates = [part.strip() for part in value.split(",")]
                    rewritten = ", ".join(
                        " ".join(
                            [self.rewrite(path, line, part.split(" ")[0]), *part.split(" ")[1:]]
                        )
                        for part in candidates
                    )
                else:
                    rewritten = self.rewrite(path, line, value)
                pieces.append((start, end, rewritten))
        for start, end, replacement in sorted(pieces, reverse=True):
            text = text[:start] + replacement + text[end:]
        return text


# ---- the pass -----------------------------------------------------------------------------------


def run(
    root: Path = ROOT, only: frozenset[str] | None = None
) -> tuple[dict[Path, str], Result, Linker]:
    """Every file the pass writes, with its new content."""

    result = Result()
    originals = {path: path.read_text(encoding="utf-8") for path in _documents(root)}
    files: dict[Path, list[Line]] = {}
    for split in SPLITS:
        if only is not None and split.document not in only:
            continue
        path = root / split.document
        if path not in originals:
            continue
        index = split_document(split, originals[path], root, result)
        if index is not None:
            files.update({page: lines for page, lines in result.files.items()})
            result.notes.append(f"split {split.document}")
    changelog = root / CHANGELOG
    if changelog.is_file() and (only is None or CHANGELOG in only):
        files[changelog] = split_changelog(originals[changelog], root, result)
        files.update({page: lines for page, lines in result.files.items() if page not in files})
    for path in originals:
        if path not in files:
            files[path] = _read(path)
    _generated(files, root, result)
    linker = Linker(root, files, result)
    relinked = {path: linker.relink(path, lines) for path, lines in files.items()}
    contents = {path: "\n".join(line.text for line in lines) for path, lines in relinked.items()}
    return contents, result, linker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="write the pages and relinked files")
    parser.add_argument("--check", action="store_true", help="fail when anything would change")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    # Split only these documents (repeatable; "none" splits nothing and only relinks).
    parser.add_argument("--only", action="append", help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    only = frozenset(arguments.only) if arguments.only else None
    contents, result, linker = run(root, only)
    changed = {
        path: content
        for path, content in contents.items()
        if not path.is_file() or path.read_text(encoding="utf-8") != content
    }
    for note in result.notes:
        print(note)
    for path, content in sorted(contents.items()):
        size = len(content.encode("utf-8"))
        if size > PAGE_BUDGET:
            print(f"warning: {_relative(path, root)} is {size:,} bytes (budget {PAGE_BUDGET:,})")
    for item in linker.broken:
        print(f"unresolved link: {item}", file=sys.stderr)
    if arguments.check:
        for path in sorted(changed):
            print(f"stale: {_relative(path, root)}", file=sys.stderr)
        return 1 if changed else 0
    if arguments.write:
        for path, content in changed.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        print(f"wrote {len(changed)} files; {linker.changed} links rewritten")
        return 0
    for path in sorted(changed):
        print(f"would write {_relative(path, root)}")
    print(f"{linker.changed} links would be rewritten")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

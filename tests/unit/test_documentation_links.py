"""Links, anchors and a light lint over every document and the in-app Help (0.8.36, part DOC).

Every internal link of the README, the root documents and ``docs/**`` must reach a file, and its
``#fragment`` an anchor of that file as GitHub makes them (heading slugs with ``-1``, ``-2`` for a
repeated heading, and explicit ``<a id>`` / ``<a name>``). Images and ``<picture>`` sources must
exist and carry alt text. The lint keeps the page shape the style guide asks for
(``docs/developer/documentation-style.md``): one H1, no skipped heading level, a language on
every fenced block, well-formed alerts and Mermaid blocks, no rule codes in any document (the
CHANGELOG's history aside) or in the app's Help, no paragraph of more than 20 sentences, and no
page too big for GitHub to show (500 KB; 0.8.36, part SP). Links inside code (spans and fenced
blocks) are examples, not links. No network access: external links are not fetched.
"""

from __future__ import annotations

import re
from collections import defaultdict
from functools import cache
from itertools import pairwise
from pathlib import Path

import pytest

from beatneat.ui.documentation_contents import DOCUMENTATION_CHAPTERS
from beatneat.ui.documentation_glossary import GLOSSARY_TERMS
from beatneat.ui.documentation_model import (
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocTable,
    DocText,
)
from beatneat.ui.documentation_related import (
    DO_NEXT,
    HELP_TOPIC_ID,
    RELATED_TOPICS,
    SETTINGS,
    STATE_BADGES_TOPIC_ID,
    TOOLS,
    UNDERSTAND,
    opening_sentence,
)
from beatneat.ui.documentation_workspace import (
    DOCUMENTATION_SECTIONS,
    GUIDE_FOOTERS,
    SECTION_ANCHORS,
    SECTION_IDS,
)
from beatneat.ui.help_topics import help_topics

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS: tuple[Path, ...] = tuple(
    sorted(
        [*PROJECT_ROOT.glob("*.md"), *(PROJECT_ROOT / "docs").rglob("*.md")],
        key=lambda path: path.relative_to(PROJECT_ROOT).as_posix(),
    )
)
# The history: past CHANGELOG entries (and their archive pages) are never rewritten, so the
# checks of today's wording (rule codes, paragraph length) skip them. LICENSE.md is the licence's
# verbatim text.
HISTORY: tuple[str, ...] = ("CHANGELOG.md", "docs/changelog/", "LICENSE.md")
# 0.8.36 (part SP): no document names a rule by its internal code; the app, the
# API and every page name it by its name and its setting.
CURRENT: tuple[Path, ...] = tuple(
    path for path in DOCUMENTS if not path.relative_to(PROJECT_ROOT).as_posix().startswith(HISTORY)
)
# GitHub stops showing a file somewhere above this ("we can't show files that are this big right
# now"; docs/business-logic.md was 2.37 MB). The style guide's budget is 400 KB a page.
MAX_PAGE_BYTES = 500_000
# A prose paragraph (outside code blocks, tables and quotes) of more sentences than this is a
# wall of text. The style guide asks for three or four; 20 is a backstop that fails only a
# paragraph nobody can read in one go, without flagging a long but structured one.
MAX_PARAGRAPH_SENTENCES = 20
RULING_CODE = re.compile(
    r"\(ruling [a-d][a-z]\)|\bruling [a-d][a-z]\b|\((?:aa|ab|ac|ad|ae|af|ag|ah|ai|aj|"
    r"ak|al|am|ao|ap|aq|ar|au|av|aw|ax|ay|az|ba|bb|bc|bd|bf|bg|bh|bi|bj|bk|bl|bm|bn|bo|bp|bq|br|"
    r"bs|bt|bu|bv|bw|bx|bz|ca|cb|cc|cd|ce|cf|cg|ch|ci|cj|ck|cl|cm|cn|co|cp|cq|cr|cs|ct|cu|cv|cw|"
    r"cx|cy|cz|da|db|dc|dd|de|df|dg|dh|di|dj|dk|dl|dm|dn|dp|dq|dr|ds|dt|du|dv|dw|dx|dy|dz)\)"
)
# "rule code `cl`": a code named in code, in a user-facing page.
RULE_CODE_SPAN = re.compile(r"\brule codes? `[a-z]{1,2}`")
ALERT_TYPES = ("NOTE", "TIP", "IMPORTANT", "WARNING", "CAUTION")
MERMAID_TYPES = (
    "flowchart",
    "graph",
    "sequenceDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "classDiagram",
    "erDiagram",
    "gantt",
    "pie",
    "journey",
    "timeline",
    "mindmap",
    "quadrantChart",
    "xychart-beta",
)

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_LINK = re.compile(r"(!?)\[((?:[^\]\[]|\[[^\]]*\])*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_HTML_ATTRIBUTE = re.compile(r"<(a|img|source)\b[^>]*?\b(href|src|srcset)=\"([^\"]+)\"[^>]*>", re.I)
_EXPLICIT_ANCHOR = re.compile(r"<a\s+(?:id|name)=\"([^\"]+)\"", re.I)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)


def _relative(path: Path) -> str:
    return (
        path.relative_to(PROJECT_ROOT).as_posix()
        if path.is_relative_to(PROJECT_ROOT)
        else path.name
    )


@cache
def _prose_lines(path: Path, *, keep_code: bool = False) -> tuple[tuple[int, str], ...]:
    """The document's lines outside fenced blocks, with code spans blanked out (kept with
    ``keep_code``)."""

    lines: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = _FENCE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence) and not match.group(2).strip():
                fence = None
            continue
        if fence is None and keep_code:
            lines.append((number, line))
        elif fence is None:
            lines.append((number, _INLINE_CODE.sub(lambda m: " " * len(m.group(0)), line)))
    return tuple(lines)


def github_slug(heading: str) -> str:
    """GitHub's anchor for a heading's text (before the ``-1`` suffix of a repeat)."""

    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("*", "")
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


@cache
def anchors(path: Path) -> frozenset[str]:
    found: set[str] = set()
    seen: dict[str, int] = defaultdict(int)
    fence: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _FENCE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence) and not match.group(2).strip():
                fence = None
            continue
        if fence is not None:
            continue
        found.update(_EXPLICIT_ANCHOR.findall(line))
        heading = _HEADING.match(line)
        if heading:
            base = github_slug(heading.group(2))
            count = seen[base]
            found.add(base if count == 0 else f"{base}-{count}")
            seen[base] += 1
    return frozenset(found)


def _targets(path: Path) -> list[tuple[int, str, str, str]]:
    """(line, kind, target, alt) of every link and image in the document's prose."""

    found: list[tuple[int, str, str, str]] = []
    for number, line in _prose_lines(path):
        for bang, text, target in _LINK.findall(line):
            found.append((number, "image" if bang else "link", target, text))
        for tag, attribute, value in _HTML_ATTRIBUTE.findall(line):
            if attribute.lower() == "srcset":
                for candidate in value.split(","):
                    found.append((number, "image", candidate.strip().split(" ")[0], "<source>"))
            else:
                alt = re.search(r'\balt="([^"]*)"', line)
                kind = "image" if tag.lower() == "img" else "link"
                found.append((number, kind, value, alt.group(1) if alt else "\0missing"))
    return found


def _broken(path: Path) -> list[str]:
    problems: list[str] = []
    for number, _kind, target, _alt in _targets(path):
        if _SCHEME.match(target) or target.startswith("//"):
            continue
        file_part, _, fragment = target.partition("#")
        destination = (path.parent / file_part).resolve() if file_part else path
        if file_part and not destination.exists():
            problems.append(f"{_relative(path)}:{number}: {target} (no such file)")
            continue
        if fragment and destination.suffix == ".md" and fragment not in anchors(destination):
            problems.append(f"{_relative(path)}:{number}: {target} (no such anchor)")
    return problems


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_every_internal_link_and_anchor_resolves(document: Path) -> None:
    assert _broken(document) == []


def test_the_checker_sees_github_slugs_and_broken_links(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "# Page\n\n## Help (F1 or ?)\n\n## Appearance & updates\n\n## Repeat\n\n## Repeat\n\n"
        '<a id="kept"></a>\n\n## `library.play` and *more*\n\n'
        "```text\n[ignored](nowhere.md)\n```\n\n"
        "[a](#help-f1-or-) [b](#appearance--updates) [c](#repeat-1) [d](#kept) "
        "[e](#libraryplay-and-more) [f](#missing) [g](other.md) `[h](nowhere.md)`\n",
        encoding="utf-8",
    )
    problems = _broken(page)

    assert len(problems) == 2
    assert "#missing (no such anchor)" in problems[0]
    assert "other.md (no such file)" in problems[1]


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_images_exist_and_carry_alt_text(document: Path) -> None:
    missing = [
        f"{number}: {target}"
        for number, kind, target, alt in _targets(document)
        if kind == "image" and alt == "\0missing"
    ]
    empty_markdown = [
        f"{number}: {target}"
        for number, line in _prose_lines(document)
        for target in re.findall(r"!\[\]\(([^)]+)\)", line)
    ]

    assert missing == []
    assert empty_markdown == []


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_one_title_and_no_skipped_heading_level(document: Path) -> None:
    if document.name == "LICENSE.md":  # the licence's verbatim text
        return
    levels = [
        len(match.group(1))
        for _number, line in _prose_lines(document)
        if (match := _HEADING.match(line)) is not None
    ]

    assert levels.count(1) == 1, "one H1 per document"
    assert levels[0] == 1, "the H1 comes first"
    skips = [(a, b) for a, b in pairwise(levels) if b > a + 1]
    assert skips == []


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_fenced_blocks_name_their_language_and_mermaid_names_its_diagram(document: Path) -> None:
    bare: list[int] = []
    mermaid: list[int] = []
    lines = document.read_text(encoding="utf-8").splitlines()
    fence: str | None = None
    for index, line in enumerate(lines):
        match = _FENCE.match(line)
        if not match:
            continue
        marker, info = match.group(1), match.group(2).strip()
        if fence is None:
            fence = marker[0] * 3
            if not info:
                bare.append(index + 1)
            if info == "mermaid":
                body = next((text.strip() for text in lines[index + 1 :] if text.strip()), "")
                if body.split(" ")[0] not in MERMAID_TYPES:
                    mermaid.append(index + 1)
        elif marker.startswith(fence) and not info:
            fence = None

    assert fence is None, "an unclosed fenced block"
    assert bare == []
    assert mermaid == []


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_alerts_are_well_formed(document: Path) -> None:
    wrong = [
        f"{number}: {line.strip()[:60]}"
        for number, line in _prose_lines(document)
        if "[!" in line
        and re.search(r"\[![A-Z]+\]", line)
        and not re.match(rf"^>\s?\[!(?:{'|'.join(ALERT_TYPES)})\]\s*$", line)
    ]

    assert wrong == []


@pytest.mark.parametrize("document", CURRENT, ids=_relative)
def test_no_document_shows_a_rule_code(document: Path) -> None:
    """0.8.58: code spans count too. A stored marker is shown in the plain words Review shows
    ("(rule: Joint album's album artist)"), never as the literal coded string."""

    found = [
        f"{number}: {hit}"
        for number, line in _prose_lines(document, keep_code=True)
        for hit in RULING_CODE.findall(line)
    ]
    raw = document.read_text(encoding="utf-8")

    assert found == []
    assert RULE_CODE_SPAN.findall(raw) == []


def test_changelog_archive_navigation_follows_real_versions() -> None:
    from scripts.docs_split import ARCHIVES, CHANGELOG

    current = (PROJECT_ROOT / CHANGELOG).read_text(encoding="utf-8")
    for index, archive in enumerate(ARCHIVES):
        page = (PROJECT_ROOT / archive.page).read_text(encoding="utf-8")
        if index:
            newer = ARCHIVES[index - 1]
            link = f"Newer: [{newer.label}]({Path(newer.page).name})"
            assert page.count(link) == 2
        else:
            assert f"({archive.page})" in current
            assert page.count("Newer: [Recent releases](../../CHANGELOG.md)") == 2


def test_the_rule_code_check_reads_inside_code_spans(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "Marked `joint album: kept whole (ruling cj) v1`, see (du).\n", encoding="utf-8"
    )

    lines = [line for _number, line in _prose_lines(page, keep_code=True)]

    assert [hit for line in lines for hit in RULING_CODE.findall(line)] == ["(ruling cj)", "(du)"]


@pytest.mark.parametrize("document", DOCUMENTS, ids=_relative)
def test_every_page_is_small_enough_for_github_to_show(document: Path) -> None:
    """0.8.36 (part SP): a long document is an index and pages (``scripts/docs_split.py``);
    the generated references are a page per Settings group and per operation area."""

    size = document.stat().st_size
    assert size <= MAX_PAGE_BYTES, (
        f"{_relative(document)} is {size:,} bytes: split it "
        "(scripts/docs_split.py SPLITS, or a CHANGELOG archive in ARCHIVES)"
    )


_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_SENTENCE_END = re.compile(r"[.!?][\"')\]*_]*\s+(?=[A-Z0-9(`\"'*\[_])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "No.", "approx.", "cf.", "a.k.a.")


def _sentences(text: str) -> int:
    """The sentences of a paragraph's visible text (links, tags and backticks removed)."""

    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[((?:[^\]\[]|\[[^\]]*\])*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text).replace("`", "")
    for abbreviation in _ABBREVIATIONS:
        text = text.replace(abbreviation, abbreviation.replace(".", ""))
    return len([part for part in _SENTENCE_END.split(" ".join(text.split())) if part.strip()])


def _paragraphs(document: Path) -> list[tuple[int, str]]:
    """(first line, text) of each prose paragraph and list item. Code blocks, tables, quotes,
    headings and HTML lines end a paragraph and are not counted."""

    found: list[tuple[int, str]] = []
    current: list[str] = []
    start = 0
    previous = 0
    for number, line in _prose_lines(document):
        stripped = line.strip()
        if current and number != previous + 1:  # a fenced block in between
            found.append((start, " ".join(current)))
            current = []
        previous = number
        if (
            not stripped
            or stripped.startswith(("|", ">", "#", "<!--"))
            or (stripped.startswith("<") and stripped.endswith(">"))
        ):
            if current:
                found.append((start, " ".join(current)))
            current = []
            continue
        if _ITEM.match(line) or not current:
            if current:
                found.append((start, " ".join(current)))
            start = number
            current = [_ITEM.sub("", line)]
            continue
        current.append(stripped)
    if current:
        found.append((start, " ".join(current)))
    return found


@pytest.mark.parametrize("document", CURRENT, ids=_relative)
def test_no_paragraph_is_a_wall_of_text(document: Path) -> None:
    long = [
        f"{number}: {count} sentences"
        for number, text in _paragraphs(document)
        if (count := _sentences(text)) > MAX_PARAGRAPH_SENTENCES
    ]

    assert long == []


def test_the_paragraph_check_counts_sentences_and_skips_code_and_tables(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    sentence = "One `library.scan` call, e.g. a rescan, reads it. "
    page.write_text(
        "# Page\n\n"
        + sentence * 21
        + "\n\n- "
        + sentence * 3
        + "\n\n```text\n"
        + "A. B. C. D. " * 30
        + "\n```\n\n| "
        + "A. B. " * 30
        + "|\n",
        encoding="utf-8",
    )

    counts = [_sentences(text) for _number, text in _paragraphs(page)]

    assert counts == [21, 3]


def test_no_in_app_paragraph_is_a_wall_of_text() -> None:
    long = [
        (section, count)
        for section, text in _in_app_texts()
        for piece in re.split(r"<p>|</p>|<li>|</li>|<br\s*/?>|<ul>|</ul>|<ol>|</ol>", text)
        if (count := _sentences(piece)) > MAX_PARAGRAPH_SENTENCES
    ]

    assert long == []


def _in_app_texts() -> list[tuple[str, str]]:
    """(section id, text) of every string the full guide and the Help panel show."""

    texts: list[tuple[str, str]] = []

    def items(section: str, entries: tuple[DocItem, ...]) -> None:
        for entry in entries:
            texts.append((section, entry.text))
            items(section, entry.children)

    def walk(section: str, block: object) -> None:
        if isinstance(block, (DocText, DocCallout)):
            texts.append((section, block.text))
            if isinstance(block, DocCallout):
                texts.append((section, block.title))
        elif isinstance(block, DocList):
            items(section, block.items)
        elif isinstance(block, DocTable):
            texts.extend(
                (section, cell) for cell in (*block.headers, *(c for r in block.rows for c in r))
            )
        elif isinstance(block, DocHeading):
            texts.append((section, block.text))
        elif isinstance(block, DocDiagram):
            texts.extend(((section, block.title), (section, block.description)))
        elif isinstance(block, DocCode):
            texts.append((section, block.text))
        elif isinstance(block, DocCollapsible):
            texts.extend(((section, block.title), (section, block.summary)))
            for inner in block.blocks:
                walk(section, inner)

    for section in DOCUMENTATION_SECTIONS:
        texts.extend((section.section_id, text) for text in (section.title, section.summary))
        texts.extend((section.section_id, text) for text in section.details)
        for block in section.blocks:
            walk(section.section_id, block)
    for topic in help_topics():
        texts.append((f"help:{topic.topic_id}", topic.intro))
    return texts


def test_the_in_app_help_shows_no_ruling_codes() -> None:
    found = [
        (section, match)
        for section, text in _in_app_texts()
        for match in RULING_CODE.findall(re.sub(r"<[^>]+>", " ", text))
    ]

    assert found == []


def test_documents_the_in_app_help_names_exist() -> None:
    named = {
        (section, path)
        for section, text in _in_app_texts()
        for path in re.findall(r"\bdocs/[\w./-]+\.md\b", text)
    }

    assert named, "the app names its GitHub documents"
    assert [(s, p) for s, p in sorted(named) if not (PROJECT_ROOT / p).is_file()] == []


def test_in_app_doc_links_reach_a_section_or_anchor() -> None:
    hrefs = {
        (section, target)
        for section, text in _in_app_texts()
        for target in re.findall(r'href="doc:([^"]+)"', text)
    }

    assert hrefs
    assert [(s, t) for s, t in sorted(hrefs) if t not in SECTION_IDS | SECTION_ANCHORS] == []


def test_related_groups_resolve_and_cards_use_the_destination_summary() -> None:
    sections = {section.section_id: section for section in DOCUMENTATION_SECTIONS}
    help_only = {HELP_TOPIC_ID, STATE_BADGES_TOPIC_ID}
    assert RELATED_TOPICS.keys() == sections.keys() | help_only
    assert GUIDE_FOOTERS.keys() == sections.keys()
    for topic, groups in RELATED_TOPICS.items():
        named = {name for name, _ids in groups}
        assert named and named <= {DO_NEXT, UNDERSTAND, SETTINGS, TOOLS}
        assert len(named) == len(groups)
        targets = [target for _group, ids in groups for target in ids]
        assert targets and len(targets) == len(set(targets)) and topic not in targets
        assert set(targets) <= sections.keys() | help_only
        if topic in GUIDE_FOOTERS:
            footer = GUIDE_FOOTERS[topic]
            expected = tuple(
                (name, tuple(target for target in ids if target not in help_only))
                for name, ids in groups
                if any(target not in help_only for target in ids)
            )
            assert (
                tuple(
                    (name, tuple(card.section_id for card in cards))
                    for name, cards in footer.groups
                )
                == expected
            )
            for _name, cards in footer.groups:
                for card in cards:
                    assert card.summary and card.summary == opening_sentence(
                        sections[card.section_id]
                    )
            assert all(anchor in SECTION_ANCHORS for _word, anchor in footer.words)


def test_previous_and_next_follow_chapter_contents() -> None:
    order = [section_id for _chapter, ids in DOCUMENTATION_CHAPTERS for section_id in ids]
    for index, section_id in enumerate(order):
        footer = GUIDE_FOOTERS[section_id]
        assert (footer.previous.section_id if footer.previous else None) == (
            order[index - 1] if index else None
        )
        assert (footer.following.section_id if footer.following else None) == (
            order[index + 1] if index + 1 < len(order) else None
        )


def test_the_in_app_glossary_and_docs_glossary_hold_the_same_terms() -> None:
    glossary = PROJECT_ROOT / "docs" / "glossary.md"
    terms = [
        match.group(1)
        for _number, line in _prose_lines(glossary)
        if (match := re.match(r"^### (.+)$", line)) is not None
    ]

    assert terms == sorted(terms, key=str.casefold)
    assert list(GLOSSARY_TERMS) == terms


def test_the_documentation_diagrams_are_current() -> None:
    """scripts/docs_diagrams.py writes each diagram's Mermaid block and its SVG from one
    definition; both must match it."""

    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "docs_diagrams", PROJECT_ROOT / "scripts" / "docs_diagrams.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("docs_diagrams", module)
    spec.loader.exec_module(module)
    stale = [
        path.relative_to(PROJECT_ROOT).as_posix()
        for path, content in module.outputs().items()
        if path.read_text(encoding="utf-8") != content
    ]

    assert stale == []


def test_glossary_lookup_discloses_both_acoustid_keys() -> None:
    from beatneat.ui.documentation_glossary import GLOSSARY_GROUPS

    terms = {name: meaning for _, _, entries in GLOSSARY_GROUPS for name, meaning in entries}
    manual = (PROJECT_ROOT / "docs/glossary.md").read_text(encoding="utf8")
    for entry in (terms["Fingerprint"], manual.split("### Fingerprint")[1].split("###")[0]):
        text = " ".join(entry.split())
        assert "For a lookup" in text
        assert "fingerprint, duration and both keys" in text
        assert "never audio" in text


def test_glossary_and_applied_badge_qualify_file_undo() -> None:
    from beatneat.ui import review_messages
    from beatneat.ui.design_system import STATE_VOCABULARY

    applied = next(state for state in STATE_VOCABULARY if state.key == "applied")
    assert applied.meaning == review_messages.LIBRARY_BADGE_APPLIED_TIP.text
    assert "Undo" in applied.meaning and "backup" in applied.meaning
    manual = (PROJECT_ROOT / "docs/glossary.md").read_text(encoding="utf8")
    assert applied.meaning in manual
    assert "**What each state badge means**" in manual


def test_start_guide_names_the_fingerprints_section() -> None:
    from beatneat.ui.settings_layout import GROUPS_BY_KEY

    group = GROUPS_BY_KEY["identification"]
    label = group.section("fingerprints").label
    guide = (PROJECT_ROOT / "docs/user-guide.md").read_text(encoding="utf8")
    assert f"**Settings > {group.label} > {label}**" in guide.split("## Current limitations")[-1]


def test_start_guide_attaches_the_larger_limit_to_all_groups() -> None:
    from beatneat.ui.review_messages import LOOK_ALL

    guide = (PROJECT_ROOT / "docs/user-guide.md").read_text(encoding="utf8")
    assert f"**{LOOK_ALL.text}**" in guide
    assert "100 groups and 256 moves" in " ".join(guide.split(f"**{LOOK_ALL.text}**")[1].split())


def test_naming_genre_help_matches_the_songs_that_have_a_genre() -> None:
    from beatneat.domain.album_name_rule import AlbumSong, settled_parts
    from beatneat.domain.naming_parts import NAMING_PARTS
    from beatneat.ui.review_messages import NAMING_ABOUT_GENRE

    folk, blank, rock = AlbumSong(genre="Folk"), AlbumSong(), AlbumSong(genre="Rock")
    assert settled_parts([folk, blank]).genre == "Folk"
    assert settled_parts([folk, rock, blank]).genre is None
    researched = AlbumSong(genre="Jazz", genre_researched=True)
    assert settled_parts([folk, rock, blank, researched]).genre == "Jazz"
    part = next(part for part in NAMING_PARTS if part.name == "genre")
    assert part.explanation == NAMING_ABOUT_GENRE.text
    assert "research" in part.explanation and "songs with a genre" in part.explanation
    guide = (PROJECT_ROOT / "docs/user-guide/review-and-apply.md").read_text(encoding="utf8")
    table = next(line for line in guide.splitlines() if line.startswith("| `{genre}` |"))
    assert "songs with a genre" in table
    assert "Songs without a genre" in guide.split("### One album, one folder")[1]


def test_rename_guide_explains_when_another_album_outnumbers_the_first() -> None:
    guide = (PROJECT_ROOT / "docs/user-guide/review-and-apply.md").read_text(encoding="utf8")
    explanation = guide.split("**Two albums whose names look alike**")[1].split("\n- **")[0]
    assert "songs from other albums outnumber its own" in " ".join(explanation.split())

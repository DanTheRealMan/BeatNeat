"""0.8.x (unreleased, part X): the AI and command-line examples, on GitHub and in the app.

docs/ai-and-cli-examples.md and the full guide's chapter "Using BeatNeat with AI"
(``ui/documentation_ai_examples.py``) name operations and commands a reader will type or hand to
an assistant. Every operation they name must be in the catalog, every command must parse (a dry
parse, nothing runs), the two must tell the same examples, the page must be linked where readers
look for it, and the texts must use generic paths and names only and no rule codes.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.automation.service import _CAPABILITIES
from beatneat.cli import build_parser
from beatneat.ui.documentation_ai_examples import (
    AI_EXAMPLES_SECTION,
    CLAUDE_CODE_SETUP,
    CLAUDE_DESKTOP_SETUP,
    COMMAND_RECIPES,
    EXAMPLE_GOALS,
    MORE_PROMPTS,
    OPERATION_CHIP,
    SECTION_ID,
    ExampleScenario,
    chapter_operations,
)
from beatneat.ui.documentation_estimates import block_lines, code_lines
from beatneat.ui.documentation_model import (
    DocCallout,
    DocCode,
    DocCollapsible,
    DocHeading,
    DocItem,
    DocList,
    DocTable,
    DocText,
)
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.help_topics import help_topic, plain_text, search_help

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "ai-and-cli-examples.md"
# 0.8.x (unreleased; part Y7): the project README links the page relatively.
PAGE_LINK = "](docs/ai-and-cli-examples.md"
OPERATIONS = frozenset(capability.name for capability in _CAPABILITIES)
GROUPS = frozenset(name.split(".", 1)[0] for name in OPERATIONS)
# A dotted lowercase name in backticks, an operation chip, a call or a route.
_DOTTED = r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+"
_BACKTICKED = re.compile(rf"`({_DOTTED})`")
_CALLED = re.compile(rf"(?:automation call|runs submit|/v1/operations/)\s*({_DOTTED})")
_FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.MULTILINE | re.DOTALL)
_RULE_CODE = re.compile(r"\(([a-z]{2})\)")


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _fences(text: str) -> list[tuple[str, str]]:
    return [(match.group(1), match.group(2)) for match in _FENCE.finditer(text)]


def _chapter_blocks() -> Iterator[object]:
    """Every block of the chapter, the blocks inside its Show/Hide groups too."""

    for block in AI_EXAMPLES_SECTION.blocks:
        yield block
        if isinstance(block, DocCollapsible):
            yield from block.blocks


def _items(entries: tuple[DocItem, ...]) -> Iterator[str]:
    for entry in entries:
        yield entry.text
        yield from _items(entry.children)


def _chapter_texts() -> list[str]:
    """The chapter's words: its summary, paragraphs, lists, callouts, tables, cards and code."""

    section = AI_EXAMPLES_SECTION
    texts = [section.title, section.summary, *section.details]
    for block in _chapter_blocks():
        if isinstance(block, (DocText, DocHeading)):
            texts.append(block.text)
        elif isinstance(block, DocList):
            texts.extend(_items(block.items))
        elif isinstance(block, DocCallout):
            texts.extend((block.title, block.text))
        elif isinstance(block, DocTable):
            texts.extend((*block.headers, *(cell for row in block.rows for cell in row)))
        elif isinstance(block, DocCollapsible):
            texts.extend((block.title, block.summary))
        elif isinstance(block, DocCode):
            texts.extend((block.language_label, block.text))
    return texts


def _chapter_codes() -> list[DocCode]:
    return [block for block in _chapter_blocks() if isinstance(block, DocCode)]


def _scenarios() -> list[ExampleScenario]:
    return [scenario for goal in EXAMPLE_GOALS for scenario in goal.scenarios]


def _scenario_operations(scenario: ExampleScenario) -> set[str]:
    names = {name for step in scenario.steps for name, _tone in step.operations}
    names |= set(scenario.undo)
    names |= set(OPERATION_CHIP.findall(scenario.undo_note))
    return names


# -- every operation exists --------------------------------------------------------------


def test_every_operation_the_page_names_is_in_the_catalog() -> None:
    page = _page()
    named = {
        name
        for name in (*_BACKTICKED.findall(page), *_CALLED.findall(page))
        if name.split(".", 1)[0] in GROUPS
    }

    assert len(named) > 90
    assert sorted(named - OPERATIONS) == []
    # Every scenario's operations, the further prompts' and the recipes' calls are on the page.
    assert set(chapter_operations()) <= named


def test_every_operation_the_chapter_names_is_in_the_catalog() -> None:
    chips = {name for text in _chapter_texts() for name in OPERATION_CHIP.findall(text)}
    called = {name for code in _chapter_codes() for name in _CALLED.findall(code.text)}

    assert len(chips) > 90
    assert chips == set(chapter_operations())
    assert sorted((chips | called) - OPERATIONS) == []
    # 0.8.27's operations have their examples: the lossless repairs, the content-mismatch
    # rename and the approval-divergence reopen.
    for name in (
        "audio.repair_duration_header.execute",
        "audio.rebuild_flac.execute",
        "audio.replace_from_backup.execute",
        "audio.lossless_repairs.undo",
        "library.content_mismatch.rename.execute",
        "review.approval_divergence.reopen.execute",
    ):
        assert name in chips, name


# -- every command parses ---------------------------------------------------------------


def _commands(code: str) -> Iterator[str]:
    """The ``beatneat`` command lines of a code block (continuations joined, comments,
    pipes and redirections left out, placeholders filled), as the shell would split them."""

    joined = re.sub(r"`\n\s*", " ", code)  # PowerShell's line continuation
    joined = re.sub(r"\\\n\s*", " ", joined)  # a POSIX shell's
    for raw in joined.splitlines():
        line = raw.strip()
        if "beatneat" not in line or line.startswith("#"):
            continue
        start = line.find("beatneat ")
        if start < 0 or (start and not line[:start].rstrip().endswith(("=", "run"))):
            continue
        command = line[start:]
        command = command.replace("<run id>", "RUN_ID")
        for cut in (" #", " |", " >"):
            if cut in command:
                command = command[: command.index(cut)]
        yield command.strip()


def _argv(command: str) -> list[str]:
    parts = shlex.split(command, posix=False)
    words = [
        part[1:-1] if len(part) > 1 and part[0] == part[-1] and part[0] in "'\"" else part
        for part in parts
    ]
    assert words[0] == "beatneat", command
    return words[1:]


def _parses(argv: list[str]) -> None:
    namespace = build_parser().parse_args(argv)
    if getattr(namespace, "operation", None):
        assert namespace.operation in OPERATIONS, argv


def test_every_command_on_the_page_and_in_the_chapter_parses() -> None:
    page = [code for language, code in _fences(_page()) if language in {"powershell", "bash"}]
    page_commands = [command for code in page for command in _commands(code)]
    chapter_commands = [command for code in _chapter_codes() for command in _commands(code.text)]
    commands = page_commands + chapter_commands

    # Every recipe's commands, the same on the page and in the app (the page has a few more).
    assert len(chapter_commands) >= 20
    assert set(chapter_commands) <= set(page_commands)
    for command in commands:
        _parses(_argv(command))
    # The documented flags are the parser's (spelled exactly).
    flags = {word for command in commands for word in _argv(command) if word.startswith("--")}
    assert {"--json", "--integrity", "--input-file", "--stop-runs", "--output"} <= flags
    assert {"--root", "--timeout"} <= flags


def test_the_mcp_setup_starts_the_mcp_server() -> None:
    page = _page()
    # Claude Code: everything after "--" is the server's command line.
    assert CLAUDE_CODE_SETUP in page
    server = CLAUDE_CODE_SETUP.split(" -- ", 1)[1].split()
    assert server[:3] == ["uv", "--directory", "D:\\Apps\\BeatNeat"]
    _parses(server[server.index("run") + 2 :])
    # The Claude app: the JSON on the page and in the chapter is the same, valid configuration.
    documents = [json.loads(code) for language, code in _fences(page) if language == "json"]
    desktop = json.loads(CLAUDE_DESKTOP_SETUP)
    assert desktop in documents
    args = desktop["mcpServers"]["beatneat"]["args"]
    assert desktop["mcpServers"]["beatneat"]["command"] == "uv"
    _parses(args[args.index("run") + 2 :])


# -- the page and the chapter tell the same examples -------------------------------------


def _page_sections(page: str) -> dict[str, str]:
    """Each ``###`` heading's text and what follows it up to the next heading."""

    parts = re.split(r"^#{2,3} (.+)$", page, flags=re.MULTILINE)
    return {parts[index].strip(): parts[index + 1] for index in range(1, len(parts) - 1, 2)}


def test_the_page_and_the_chapter_tell_the_same_examples() -> None:
    page = _page()
    sections = _page_sections(page)
    scenarios = _scenarios()

    assert len(scenarios) == 27
    for goal in EXAMPLE_GOALS:
        assert f'<a id="{goal.key}"></a>' in page, goal.key
    for scenario in scenarios:
        body = sections.get(scenario.title)
        assert body is not None, scenario.title
        prompt = re.search(r"```text\n(.*?)```", body, flags=re.DOTALL)
        assert prompt is not None, scenario.title
        assert " ".join(prompt.group(1).split()) == scenario.prompt
        named = set(_BACKTICKED.findall(body))
        assert named == _scenario_operations(scenario), scenario.title
    for prompt_text, name in MORE_PROMPTS:
        assert f'"{prompt_text}" | `{name}`' in page
    powershell = [code.rstrip("\n") for language, code in _fences(page) if language == "powershell"]
    for recipe in COMMAND_RECIPES:
        assert recipe.title in sections, recipe.title
        assert recipe.code in powershell, recipe.title


def test_the_readme_counts_match_the_examples() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert f"{len(_scenarios())} real-world examples" in " ".join(readme.split())
    assert len(COMMAND_RECIPES) == 10 and "ten command-line recipes" in " ".join(readme.split())


# -- the page is linked where readers look ---------------------------------------------


def test_the_page_is_linked_from_the_readmes_automation_and_the_user_guide() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    automation = (ROOT / "docs" / "automation.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "user-guide.md").read_text(encoding="utf-8")

    # The project README links repository files relatively (0.8.x, part Y7).
    assert readme.count(PAGE_LINK) >= 3
    assert "](ai-and-cli-examples.md)" in index
    # The automation guide: near the top, at the MCP quick start and in the MCP reference.
    link = "](ai-and-cli-examples.md"
    top = automation[: automation.index("## Contents")]
    mcp_start = automation[automation.index("### MCP\n") : automation.index("## Authentication")]
    mcp_reference = automation[
        automation.index("## MCP reference") : automation.index("## Interface")
    ]
    assert link in top and link in mcp_start and link in mcp_reference
    # 0.8.36 (part SP): the chapter is a page of its own, its headings one level up.
    chapter = (ROOT / "docs" / "user-guide" / "automation-server.md").read_text(encoding="utf-8")
    assert "](user-guide/automation-server.md)" in guide
    section = chapter[chapter.index("# Working with the automation server") :]
    assert "](../ai-and-cli-examples.md" in section[: section.index("\n## ")]


# -- generic paths and names, no rule codes ---------------------------------------------

# The only paths an example may show: generic ones, and the application's own data folder.
_ALLOWED_PATH = re.compile(
    r"^(D:\\\\?(Apps|Music|Backups|Reports|Sandbox)\b|\\\\nas\\|(\$env:|%)LOCALAPPDATA%?\\)"
)
_PATHS = re.compile(
    r"(?:[A-Za-z]:\\\\?|\\\\[A-Za-z0-9.]+\\|(?:\$env:|%)LOCALAPPDATA%?\\)[^\s\"'`)]*"
)


@pytest.mark.parametrize("source", ["page", "chapter"])
def test_examples_use_generic_paths_and_names_only(source: str) -> None:
    text = _page() if source == "page" else "\n".join(_chapter_texts())

    paths = _PATHS.findall(text)
    assert paths, source
    assert [path for path in paths if not _ALLOWED_PATH.match(path)] == []
    assert "\\Users\\" not in text and "/Users/" not in text
    # No e-mail address, no token-like string, no personal or production name.
    assert re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text) is None
    assert re.search(r"\b(?=\w*\d)(?=\w*[A-Za-z])\w{24,}\b", text) is None
    # No private network address, short (8.3) user folder, local drive letter or NAS share name.
    private_address = r"\b(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b"
    assert re.search(private_address, text) is None
    for private in ("~1\\", "Y:\\", "E:\\", "Multimedia"):
        assert private not in text, private
    # The application's data folder is the only place the vendor name appears.
    assert all(
        "BeatNeat" in text[match.end() : match.end() + 14]
        for match in re.finditer(r"DanTheRealMan\\", text)
    )


@pytest.mark.parametrize("source", ["page", "chapter"])
def test_examples_show_no_rule_codes(source: str) -> None:
    text = _page() if source == "page" else plain_text("\n".join(_chapter_texts()))

    assert _RULE_CODE.findall(text) == []


# -- the chapter in the guide and in Help -----------------------------------------------


def test_the_chapter_follows_the_automation_material() -> None:
    ids = [section.section_id for section in DOCUMENTATION_SECTIONS]

    assert ids.index(SECTION_ID) > ids.index("maintenance") > ids.index("assistant")
    anchors = [
        block.anchor
        for block in AI_EXAMPLES_SECTION.blocks
        if isinstance(block, DocHeading) and block.anchor
    ]
    assert [f"{SECTION_ID}/{goal.key}" for goal in EXAMPLE_GOALS] == anchors[2:8]
    cards = [
        block
        for block in AI_EXAMPLES_SECTION.blocks
        if isinstance(block, DocCollapsible) and block.style == "card"
    ]
    assert len(cards) == len(_scenarios()) + len(COMMAND_RECIPES)
    assert all(card.summary for card in cards)


@pytest.mark.parametrize(
    "query", ["AI", "Claude", "MCP", "command line", "CLI", "script", "PowerShell"]
)
def test_help_search_finds_the_chapter_first(query: str) -> None:
    results = search_help(query)

    assert results and results[0].topic_id == SECTION_ID, [r.title for r in results[:4]]


def test_code_blocks_are_searchable_in_help() -> None:
    topic = help_topic(SECTION_ID)

    assert topic.intro and "assistant" in topic.intro
    assert {"assistant", "maintenance"} <= {
        target for _group, targets in topic.related for target in targets
    }
    for words in (
        "claude mcp add --scope user",
        "convertfrom-json",
        "runs wait <run id>",
        "mcpservers",
        "invoke-restmethod",
    ):
        assert words in topic.search_text, words
        assert SECTION_ID in [result.topic_id for result in search_help(words)], words
    # Undo: still the Apply topic's word first (a whole word in its title).
    assert search_help("undo")[0].topic_id == "apply"


def test_code_and_card_estimates() -> None:
    code = DocCode("a\n" + "b" * 200, "PowerShell")

    # A label bar, one short line and a long line wrapped at the narrower monospaced width.
    assert block_lines(code, 80) == code_lines(code.text, 80)
    assert code_lines(code.text, 80) > code_lines(code.text, 400) >= 2 + 2
    card = DocCollapsible("Title", (DocText("p"),), summary="s" * 300, style="card")
    plain = DocCollapsible("Title", (DocText("p"),))
    assert block_lines(card, 80) > block_lines(plain, 80)
    with pytest.raises(ValueError):
        DocCode("   ")

"""Documentation completeness contracts: settings, links, operations, icons and diagrams."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from dataclasses import fields
from pathlib import Path

import pytest

from beatneat.automation.service import _CAPABILITIES
from beatneat.config import UserSettings
from beatneat.ui.action_icons import icon_key
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.documentation_model import (
    SETTINGS_TAB_KEYS,
    DocCallout,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocSettingsLinks,
    DocTable,
    DocText,
)
from beatneat.ui.documentation_rendering import (
    _CALLOUT_ICONS,
    DIAGRAM_DIRECTORY,
    DIAGRAM_TOKENS,
    ICON_DIRECTORY,
    callout_icon_key,
    themed_svg,
)
from beatneat.ui.documentation_workspace import (
    DOCUMENTATION_SECTIONS,
    SECTION_ANCHORS,
    SECTION_IDS,
)
from beatneat.ui.settings_layout import LEGACY_FIELDS
from beatneat.ui.settings_workspace import SettingsTabFactories
from beatneat.ui.theme import THEME_TOKENS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UI_ROOT = PROJECT_ROOT / "src" / "beatneat" / "ui"
BUSINESS_LOGIC_DOC = PROJECT_ROOT / "docs" / "business-logic.md"
# 0.8.36 (part SP): the long parts and the settings reference are pages of their own.
BUSINESS_LOGIC_PAGES: tuple[Path, ...] = (
    BUSINESS_LOGIC_DOC,
    *sorted((PROJECT_ROOT / "docs" / "business-logic").rglob("*.md")),
)
AUTOMATION_PAGES: tuple[Path, ...] = (
    PROJECT_ROOT / "docs" / "automation.md",
    *sorted((PROJECT_ROOT / "docs" / "automation").rglob("*.md")),
)


def _joined(paths: tuple[Path, ...]) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


# Settings deliberately absent from docs/business-logic.md's reference table. Keep empty unless a
# field is internal-only. The in-app reference must still cover every field.
UNDOCUMENTED_SETTINGS: frozenset[str] = frozenset()


def _rich_text() -> list[str]:
    """Every rich-text string shown by the documentation workspace (a code block's text is
    plain, not rich text)."""

    texts: list[str] = []

    def items(entries: tuple[DocItem, ...]) -> None:
        for entry in entries:
            texts.append(entry.text)
            items(entry.children)

    def walk(block: object) -> None:
        if isinstance(block, DocText):
            texts.append(block.text)
        elif isinstance(block, DocList):
            items(block.items)
        elif isinstance(block, DocTable):
            texts.extend(cell for row in block.rows for cell in row)
        elif isinstance(block, DocCallout):
            texts.append(block.text)
        elif isinstance(block, DocCollapsible):
            # 0.8.x (unreleased, part X): groups hold lists, callouts and code blocks too.
            for inner in block.blocks:
                walk(inner)

    for section in DOCUMENTATION_SECTIONS:
        texts.extend((section.summary, *section.details))
        for block in section.blocks:
            walk(block)
    return texts


def test_every_user_setting_is_in_the_in_app_settings_reference() -> None:
    documented = [item.field for item in SETTINGS_REFERENCE]

    assert len(documented) == len(set(documented)), "A setting is documented twice."
    assert set(documented) == set(UserSettings.model_fields) - LEGACY_FIELDS
    assert set(SETTINGS_BY_FIELD) == set(UserSettings.model_fields)
    assert {item.field for item in SETTINGS_BY_FIELD.values() if not item.control} == LEGACY_FIELDS
    assert all(item.tab in SETTINGS_TAB_KEYS for item in SETTINGS_REFERENCE)
    assert all(item.control and item.default and item.governs for item in SETTINGS_REFERENCE)


def test_every_user_setting_is_in_the_business_logic_markdown() -> None:
    markdown = _joined(BUSINESS_LOGIC_PAGES)
    missing = [
        field
        for field in UserSettings.model_fields
        if field not in UNDOCUMENTED_SETTINGS
        and field not in LEGACY_FIELDS
        and f"`{field}`" not in markdown
    ]

    assert missing == []
    assert set(UserSettings.model_fields) >= UNDOCUMENTED_SETTINGS


def test_settings_tab_keys_match_the_settings_workspace_factories() -> None:
    assert set(SETTINGS_TAB_KEYS) == {field.name for field in fields(SettingsTabFactories)}


def test_every_documentation_link_button_names_an_existing_section() -> None:
    pattern = re.compile(r'DocumentationLinkButton\(\s*"([^"]+)"')
    referenced = {
        (path.name, match)
        for path in UI_ROOT.glob("*.py")
        for match in pattern.findall(path.read_text(encoding="utf-8"))
    }

    assert referenced, "No documentation links were found."
    assert {(name, section) for name, section in referenced if section not in SECTION_IDS} == set()


def test_every_in_app_link_resolves() -> None:
    hrefs = [href for text in _rich_text() for href in re.findall(r'href="([^"]+)"', text)]
    for section in DOCUMENTATION_SECTIONS:
        hrefs.extend(link.href for link in section.settings_links)
        for block in section.blocks:
            if isinstance(block, DocSettingsLinks):
                hrefs.extend(link.href for link in block.links)

    assert hrefs
    for href in hrefs:
        scheme, _separator, target = href.partition(":")
        if scheme == "doc":
            assert target in SECTION_IDS | SECTION_ANCHORS, href
        else:
            assert scheme == "settings", href
            assert target.partition("/")[0] in SETTINGS_TAB_KEYS, href


def test_section_ids_and_anchors_are_unique() -> None:
    ids = [section.section_id for section in DOCUMENTATION_SECTIONS]
    anchors = [
        block.anchor
        for section in DOCUMENTATION_SECTIONS
        for block in section.blocks
        if isinstance(block, DocHeading) and block.anchor
    ]

    assert len(ids) == len(set(ids))
    assert len(anchors) == len(set(anchors))
    assert not set(ids) & set(anchors)
    assert "business-logic" in ids


def test_every_documentation_icon_is_packaged() -> None:
    names = {section.icon_name for section in DOCUMENTATION_SECTIONS}
    names |= {
        block.icon_name
        for section in DOCUMENTATION_SECTIONS
        for block in section.blocks
        if isinstance(block, DocHeading) and block.icon_name
    }
    names |= {"settings", "documentation", "chevron-down"}
    names |= {name for text in _rich_text() for name in re.findall(r"\{icon:([a-z0-9-]+)\}", text)}

    assert {name for name in names if not (ICON_DIRECTORY / f"{name}.svg").is_file()} == set()


def _callouts() -> list[DocCallout]:
    found: list[DocCallout] = []

    def walk(blocks: tuple[object, ...]) -> None:
        for block in blocks:
            if isinstance(block, DocCallout):
                found.append(block)
            elif isinstance(block, DocCollapsible):
                walk(block.blocks)

    for section in DOCUMENTATION_SECTIONS:
        walk(section.blocks)
    return found


def test_every_callout_icon_is_a_drawn_glyph() -> None:
    """0.8.62: a callout shows a small unboxed glyph from the compact vocabulary, never a boxed
    navigation icon; a callout that names an icon names one the vocabulary draws."""

    callouts = _callouts()

    assert {block.tone for block in callouts} == set(_CALLOUT_ICONS)
    assert {tone: icon_key(key) for tone, key in _CALLOUT_ICONS.items()} == _CALLOUT_ICONS
    named = {block.icon_name for block in callouts if block.icon_name}
    assert named, "No callout names its own icon."
    assert {name for name in named if icon_key(name) != name} == set()
    assert {callout_icon_key(block) for block in callouts if block.icon_name} == named


def test_no_in_text_icon_is_a_boxed_menu_icon() -> None:
    """0.8.62: an icon inside a line of text is an unboxed one (the left menu's icons draw a
    box, too heavy among words)."""

    names = {name for text in _rich_text() for name in re.findall(r"\{icon:([a-z0-9-]+)\}", text)}
    # The menu's icons: a 48-unit drawing on a rounded square.
    menu = {
        path.stem
        for path in ICON_DIRECTORY.glob("*.svg")
        if 'viewBox="0 0 48 48"' in (text := path.read_text(encoding="utf-8")) and "<rect" in text
    }

    assert names, "No in-text icon was found."
    assert {"documentation", "history", "safety"} <= menu
    assert names & menu == set()


def _diagram_assets() -> set[str]:
    return {
        block.asset
        for section in DOCUMENTATION_SECTIONS
        for block in section.blocks
        if isinstance(block, DocDiagram)
    }


def test_every_referenced_diagram_is_packaged_and_every_packaged_diagram_is_used() -> None:
    packaged = {path.stem for path in DIAGRAM_DIRECTORY.glob("*.svg")}

    assert _diagram_assets() == packaged


@pytest.mark.parametrize("asset", sorted(path.stem for path in DIAGRAM_DIRECTORY.glob("*.svg")))
def test_diagrams_are_valid_svg_using_only_themeable_design_tokens(asset: str) -> None:
    source = (DIAGRAM_DIRECTORY / f"{asset}.svg").read_text(encoding="utf-8")
    root = ElementTree.fromstring(source)
    midnight = {THEME_TOKENS["midnight"][token].upper() for token in DIAGRAM_TOKENS}
    colours = {colour.upper() for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", source)}

    assert root.tag.endswith("svg")
    assert root.get("viewBox")
    assert root.find("{http://www.w3.org/2000/svg}title") is not None
    assert root.find("{http://www.w3.org/2000/svg}desc") is not None
    assert colours <= midnight
    light = themed_svg(source, "light")
    light_colours = {colour.upper() for colour in re.findall(r"#[0-9A-Fa-f]{6}\b", light)}
    assert light_colours <= {THEME_TOKENS["light"][token].upper() for token in DIAGRAM_TOKENS}


def test_diagram_theme_tokens_map_one_to_one() -> None:
    midnight = [THEME_TOKENS["midnight"][token].upper() for token in DIAGRAM_TOKENS]

    assert len(midnight) == len(set(midnight))


def test_every_automation_operation_is_documented() -> None:
    automation = _joined(AUTOMATION_PAGES)

    assert [cap.name for cap in _CAPABILITIES if f"`{cap.name}`" not in automation] == []


def test_business_logic_markdown_is_linked_and_its_images_exist() -> None:
    assets: list[tuple[Path, str]] = []
    for page in BUSINESS_LOGIC_PAGES:
        markdown = page.read_text(encoding="utf-8")
        found = re.findall(r"\]\((\.\./[^)#\s]+)\)", markdown)
        found += re.findall(r'src="(\.\./[^"]+)"', markdown)
        assets += [(page, relative) for relative in found]
    assert len(assets) > 10
    for page, relative in assets:
        assert (page.parent / relative).resolve().is_file(), (page.name, relative)
    assert "```mermaid" in _joined(BUSINESS_LOGIC_PAGES)
    for name in ("user-guide.md", "architecture.md", "automation.md"):
        assert "business-logic.md" in (PROJECT_ROOT / "docs" / name).read_text(encoding="utf-8")
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "](docs/business-logic.md" in readme  # relative since 0.8.x (part Y7)


def _markdown_anchors(text: str) -> set[str]:
    anchors = set(re.findall(r'<a id="([^"]+)"></a>', text))
    for heading in re.findall(r"^#{1,6} (.+)$", text, flags=re.MULTILINE):
        plain = re.sub(r"<[^>]+>", "", heading).strip().lower()
        anchors.add(re.sub(r"[^\w\- ]", "", plain).replace(" ", "-"))
    return anchors


def test_links_into_the_business_logic_document_hit_real_anchors() -> None:
    anchors = _markdown_anchors(BUSINESS_LOGIC_DOC.read_text(encoding="utf-8"))
    fragments: list[tuple[str, str]] = []
    for document in (PROJECT_ROOT / "docs").rglob("*.md"):
        text = document.read_text(encoding="utf-8")
        fragments += [(document.name, f) for f in re.findall(r"business-logic\.md#([\w-]+)", text)]
        if document == BUSINESS_LOGIC_DOC:
            fragments += [(document.name, f) for f in re.findall(r"\]\(#([\w-]+)\)", text)]

    assert fragments
    assert [(name, fragment) for name, fragment in fragments if fragment not in anchors] == []


def test_readme_and_docs_link_repository_files_relatively() -> None:
    """0.8.x (unreleased; part Y7): no absolute link to a file of the repository (it opens the
    public repository, not the one being viewed); releases, issues and badges stay absolute."""

    documents = [
        PROJECT_ROOT / "README.md",
        PROJECT_ROOT / "CHANGELOG.md",
        PROJECT_ROOT / "SECURITY.md",
        *sorted((PROJECT_ROOT / "docs").rglob("*.md")),
    ]
    absolute = re.compile(r"github\.com/DanTheRealMan/beatneat/(?:blob|tree)/")
    found = [
        str(document.relative_to(PROJECT_ROOT))
        for document in documents
        if absolute.search(document.read_text(encoding="utf-8"))
    ]

    assert found == []


def test_relative_links_between_markdown_documents_resolve() -> None:
    # 0.8.x (unreleased; part Y7): README.md's relative links too.
    documents = [
        *sorted((PROJECT_ROOT / "docs").rglob("*.md")),
        PROJECT_ROOT / "AGENTS.md",
        PROJECT_ROOT / "README.md",
    ]
    broken: list[str] = []
    for document in documents:
        text = document.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            if path and not (document.parent / path).resolve().exists():
                broken.append(f"{document.relative_to(PROJECT_ROOT)} -> {target}")

    assert broken == []

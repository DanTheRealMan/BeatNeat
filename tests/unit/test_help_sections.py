"""Only reviewed and current sections can pass the offline Help release check."""

import json

import pytest
from scripts.guide_site import sections
from scripts.guide_site.integrity import validate_translation
from scripts.guide_site.program_help import program_pages
from scripts.guide_site.render import ROOT, source_html

SAMPLE = """# A page
<!-- help:page.intro -->

The first
sentence.

## A warning
<!-- help:page.check -->

> [!WARNING]
> Keep a backup.

[Read more](about.md#details)

```text
a   b
```
"""


def test_english_inventory_is_reproducible_and_covers_the_important_pages() -> None:
    inventory = sections.inventory(sections.english_pages())
    assert json.loads(sections.INDEX.read_text("utf8")) == inventory
    assert inventory.keys() == set(sections.IMPORTANT) | program_pages().keys()
    for page, entry in inventory.items():
        assert entry["words"] > 0
        assert entry["sections"]
        if page.startswith("app/"):
            continue
        source = (ROOT / page).read_text("utf8")
        parts = sections.parse_sections(source)
        assert "".join(part.html for part in parts) == source_html(sections.without_ids(source))
        assert len(parts) == len(entry["sections"])


def test_app_sources_can_pass_the_same_translation_checks() -> None:
    pages = sections.english_pages()
    for page, entries in program_pages().items():
        assert [section.key for section in pages[page]] == list(entries)
        for section in pages[page]:
            validate_translation(section.markdown, section.markdown)


def test_ids_survive_new_titles_and_only_the_edited_section_becomes_stale() -> None:
    before = sections.parse_sections(SAMPLE)
    after = sections.parse_sections(SAMPLE.replace("A page", "New title"))
    assert [s.key for s in after] == ["page.intro", "page.check"]
    assert before[0].digest != after[0].digest
    assert before[1].digest == after[1].digest
    wrapped = sections.parse_sections(SAMPLE.replace("first\n", "first "))
    assert before[0].digest == wrapped[0].digest


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("WARNING", "NOTE"),
        ("Keep a backup", "Keep two backups"),
        ("about.md#details", "about.md#cost"),
        ("a   b", "a b"),
        ("[Read more]", "![Read more]"),
    ],
)
def test_warning_link_picture_or_example_changes_the_digest(old: str, new: str) -> None:
    changed = SAMPLE.replace(old, new)
    assert sections.parse_sections(changed)[1].digest != sections.parse_sections(SAMPLE)[1].digest


@pytest.mark.parametrize(
    "broken",
    [
        SAMPLE.replace("<!-- help:page.intro -->", ""),
        SAMPLE.replace("page.intro", "page.check"),
        SAMPLE.replace("page.intro", "../x"),
        SAMPLE + "\n## Unmarked\n",
        "Orphan text\n\n" + SAMPLE,
        SAMPLE + "\n<!-- help:extra -->\n",
        "",
    ],
)
def test_unmarked_or_ambiguous_english_is_never_silently_skipped(broken: str) -> None:
    with pytest.raises(ValueError):
        sections.parse_sections(broken)


def test_code_does_not_start_a_section_and_counts_exclude_urls_and_examples() -> None:
    source = "# Title\n<!-- help:one -->\n\nSee https://github.com and `skip`.\n\n"
    source += "![An image](name.png)\n\n```md\n## Ignore this\n```\n"
    (section,) = sections.parse_sections(source)
    assert section.words == 5

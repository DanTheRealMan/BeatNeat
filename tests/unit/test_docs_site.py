"""Offline checks for the guide trial. No Zensical installation needed."""

from __future__ import annotations

import json
import re
from unittest import TestCase

from scripts.docs_site import search_records
from scripts.guide_site.check import audit_resources, compare, validate_start
from scripts.guide_site.render import REFERENCE, build_pages, render, source_html


class GuideTrial(TestCase):
    def test_markdown_structure_survives(self) -> None:
        text = """# First steps

> [!NOTE]
> Read this first.

1. Outer
   - Inner

<details>
<summary>More</summary>

| Field | Value |
| --- | --- |
| Track | 1 |

```text
Exact   spaces
```

</details>

[Read](other.md#start) [Read elsewhere](../developer-guide.md#code)
"""
        page = "docs/user-guide/first.md"
        pages = {page, "docs/user-guide/other.md"}
        original = source_html(text)
        actual = render(page, original, pages)
        assert 'href="other.html#start"' in actual
        assert "/blob/master/docs/developer-guide.md#code" in actual
        assert "markdown-alert-note" in actual
        assert "<details>" in actual
        assert "<ul>" in actual and "<ol>" in actual
        assert not compare(page, original, actual, pages)
        for old, new in [
            ("<h1", "<h2"),
            ("<ul>", "<ol>"),
            ("<td>1", "<td>2"),
            ("Exact   spaces", "Exact spaces"),
            ("other.html", "another.html"),
            ("#code", "#setup"),
            ("<details>", ""),
        ]:
            assert compare(page, original, actual.replace(old, new), pages), old

    def test_guide_scope_and_reference(self) -> None:
        pages = build_pages()
        settings = [p for p in pages if p.startswith("docs/business-logic/settings/")]
        assert len(pages.keys() - set(settings) - {REFERENCE}) == 32
        assert "docs/beatneat-upgrade.md" in pages
        assert "settings-in-detail" in pages[REFERENCE]
        assert 'id="tuning-opportunities"' not in pages[REFERENCE]
        assert settings

    def test_unsafe_requests_cannot_hide_in_an_article(self) -> None:
        for element in [
            '<img src="//example.test/fetch">',
            '<script src="https://example.test/fetch"></script>',
            '<link rel="preload" href="https://example.test/fetch">',
            '<img src="data:image/png;base64,AA" onload="alert()">',
            '<a href="javascript:alert()">Do not click</a>',
            '<iframe src="file:///private"></iframe>',
        ]:
            with self.assertRaises(ValueError):
                audit_resources(element)
        audit_resources('<a href="https://musicbrainz.org/read">Explicit link</a>')

    def test_diagram_replaces_only_the_mermaid_source(self) -> None:
        text = '```mermaid\nflowchart LR\n A["First"] -->|yes| B[Last]\n```\n'
        original = source_html(text)
        body = render("docs/test.md", original, set())
        assert "<figure" in body and "First" in body and "yes" in body
        assert "language-mermaid" not in body
        assert "Diagram source" not in body
        assert compare("docs/test.md", original, "", set())
        assert compare("docs/test.md", original, body.replace("Last", "Lost"), set())
        assert not compare("docs/test.md", original, body, set())

    def test_settings_links_avoid_other_technical_sections(self) -> None:
        text = "[A](business-logic.md#settings-in-detail) [B](business-logic.md#overview)"
        body = render("docs/user-guide.md", source_html(text), {REFERENCE})
        assert 'href="business-logic.html#settings-in-detail"' in body
        assert "/blob/master/docs/business-logic.md#overview" in body

    def test_search_links_to_the_closed_setting(self) -> None:
        text = 'foo\n<a id="setting-check"></a>\n<details>\n<summary>Check now</summary>\n'
        text += "\nChoose when to check.\n\n</details>"
        body = render("docs/test.md", source_html(text), set())
        records = search_records("test.html", "Test", body)
        assert ["test.html#setting-check", "Test", "Check now", "Choose when to check."] in records

    def test_folded_content_remains_searchable_without_an_anchor(self) -> None:
        text = "# Home\n\n<details>\n<summary>More</summary>\n\nRead this.\n\n</details>"
        records = search_records(
            "test.html", "Test", render("docs/test.md", source_html(text), set())
        )
        assert "Read this." in records[0][3]

    def test_upgrade_covers_beatneat_updates_and_keeps_its_anchors(self) -> None:
        # 0.9.0: the first public release. The page explains later updates, not the old name.
        path = "docs/beatneat-upgrade.md"
        pages = build_pages()
        body = render(path, pages[path], set(pages))
        assert not re.search(r"mp3[\s_-]?cleaner", body, re.IGNORECASE)
        assert "beatneat-setup update" in body
        ids = audit_resources(body).ids
        assert {"before-you-update", "going-back", "missing-from-installed-apps"} <= ids
        assert not compare(path, pages[path], body, set(pages))
        changed = body.replace("beatneat-setup update", "beatneat-setup install")
        assert compare(path, pages[path], changed, set(pages))

    def test_data_safety_preserves_existing_fragments(self) -> None:
        pages = build_pages()
        path = "docs/data-safety.md"
        body = render(path, pages[path], set(pages))
        index = audit_resources(body)
        for link in index.links:
            if link.startswith("#"):
                assert link[1:] in index.ids

    def test_start_requires_the_goal_links_in_addition_to_the_menu(self) -> None:
        with self.assertRaises(ValueError):
            validate_start("<main><article><h1>BeatNeat Guide</h1></article></main>")

    def test_start_links_to_upgrade_inside_the_main_content(self) -> None:
        links = (
            "user-guide.html#quick-start",
            "user-guide/scanning-and-the-library.html",
            "user-guide/review-and-apply.html#write-a-cover",
            "user-guide/duplicates.html",
            "user-guide/activity-undo-and-recovery.html",
            "user-guide/plex.html",
        )
        goals = "".join(f'<a href="{link}">Read</a>' for link in links)
        upgrade = '<a href="beatneat-upgrade.html">Upgrade BeatNeat</a>'
        with self.assertRaises(ValueError):
            validate_start(f'<nav>{upgrade}</nav><main id="bn-main">{goals}</main>')
        validate_start(f'<main id="bn-main">{goals}{upgrade}</main>')

    def test_plain_urls_become_links_only_in_prose(self) -> None:
        text = "See https://musicbrainz.org/read. Or paste `https://musicbrainz.org/code`."
        body = source_html(text)
        assert 'href="https://musicbrainz.org/read"' in body
        assert body.count("href=") == 1
        assert body.count("See ") == 1

    def test_local_examples_remain_readable_without_becoming_links(self) -> None:
        examples = [
            "http://localhost:1234/v1",
            "https://192.168.1.20:52200",
            "https://plex.example.test:32400",
            "https://nas.home.arpa",
        ]
        body = source_html("Try " + " or ".join(examples))
        assert all(example in body for example in examples)
        assert not audit_resources(body).links

    def test_explicit_links_cannot_take_readers_to_private_hosts(self) -> None:
        for url in [
            "//localhost/path",
            "https://[::1]/",
            "https://[::ffff:127.0.0.1]/",
            "https://127.1",
            "https://10.0.0.1",
            "https://169.254.169.254",
            "https://0x7f000001",
            "https://2130706433",
            "https://musicbrainz.org@localhost/",
            "https://intranet.local",
            "https://github.com.lan",
            "https://localhost\\@github.com",
            "https://localhost&#47;@github.com",
            "https://github.com:8765/",
            "///localhost/example",
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                audit_resources(f'<a href="{url}">Private</a>')

    def test_only_local_theme_scripts_can_load(self) -> None:
        with self.assertRaises(ValueError):
            audit_resources('<script src="other.js"></script>')

    def test_keep_one_copy_of_navigation_at_the_end(self) -> None:
        top = "**[User guide](../user-guide.md)** · Previous: [A](a.md) · Next: [B](b.md)"
        for footer in ("", top):
            source = source_html(f"# Reading\n\n{top}\n\nStart here.\n\n{footer}")
            page = "docs/user-guide/test.md"
            body = render(page, source, {page})
            assert body.index("Start here.") < body.index("Previous:")
            assert body.count("Next:") == 1
            assert not compare(page, source, body, {page})
            assert compare(page, source, body.replace("b.md", "c.md"), {page})

    def test_the_page_and_its_manifest_only_name_icons_that_the_build_copies(self) -> None:
        from scripts.docs_site import ASSETS, BRAND_ICONS, THEME, WEB_ICONS

        template = (THEME / "main.html").read_text("utf8")
        named = set(re.findall(r"guide/([\w-]+\.(?:svg|png|webmanifest))", template))
        assert named == {
            *BRAND_ICONS,
            "favicon-32.png",
            "apple-touch-icon.png",
            "site.webmanifest",
        }
        assert "manifest-src 'self'" in template
        manifest = json.loads((THEME / "site.webmanifest").read_text("utf8"))
        assert named | {icon["src"] for icon in manifest["icons"]} == {*BRAND_ICONS, *WEB_ICONS}
        assert all((THEME / name).is_file() for name in WEB_ICONS)
        assert all((ASSETS / name).is_file() for name in BRAND_ICONS)

    def test_header_search_label_is_a_single_unit(self) -> None:
        from scripts.docs_site import THEME

        template = (THEME / "main.html").read_text("utf8")
        assert '<span class="label">Search<span> the guide</span></span>' in template
        assert "white-space: pre;" not in (THEME / "guide.css").read_text("utf8")

    def test_guide_diagram_shares_the_page_fonts(self) -> None:
        source = source_html(
            "<!-- diagram:review-states:begin (generated) -->\n\n"
            "```mermaid\nflowchart LR\n  A --> B\n```\n"
        )
        body = render("docs/test.md", source, set())
        assert "<svg" in body and '<img src="diagrams/' not in body
        assert 'font-family="Barlow"' in body and 'font-family="IBM Plex Sans"' in body
        assert "<desc>" in body and "<title>" in body
        assert not compare("docs/test.md", source, body, set())

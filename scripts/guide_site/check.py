"""Independently inspect the final HTML, including content inside folded sections."""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from html.parser import HTMLParser
from itertools import zip_longest
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .render import chapter_footer, destination, draw_diagrams, local_image, public_link

STRUCTURE = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "li",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "pre",
    "code",
    "summary",
    "details",
    "a",
    "figure",
    "picture",
    "source",
    "img",
}


class Outline(HTMLParser):
    """Record order, nesting, targets, labels, cell values and exact preformatted text."""

    def __init__(self, page: str, source: bool, pages: set[str]) -> None:
        super().__init__()
        self.page, self.source, self.pages = page, source, pages
        self.events: list[tuple[str, str]] = []
        self.preformatted = False
        self.counts: Counter[str] = Counter()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag == "pre":
            self.preformatted = True
        value = ""
        if tag == "a":
            value = fields.get("href") or ""
            if not value:
                return
            if self.source:
                value = destination(self.page, value, self.pages)
        elif tag in ("img", "source"):
            value = fields.get("src") or fields.get("srcset") or ""
            if self.source:
                value = local_image(self.page, value)
            value += "|" + (fields.get("alt") or "")
        elif tag == "code":
            value = fields.get("class") or ""
        elif tag == "ol":
            value = fields.get("start") or "1"
        elif tag == "div" and (fields.get("class") or "").startswith("markdown-alert "):
            value = fields["class"] or ""
            tag = "alert"
        elif tag not in STRUCTURE:
            return
        self.events.append((tag, value))
        self.counts[tag] += 1

    def handle_data(self, data: str) -> None:
        text = data if self.preformatted else " ".join(data.split())
        if text:
            self.events.append(("text", text))

    def handle_endtag(self, tag: str) -> None:
        if tag in STRUCTURE:
            self.events.append(("/" + tag, ""))
        if tag == "pre":
            self.preformatted = False


def compare(
    page: str, original: str, result: str, pages: set[str], totals: Counter[str] | None = None
) -> list[str]:
    """Show the first mismatch per page, not thousands of shifted rows after one omission."""
    expected, actual = Outline(page, True, pages), Outline(page, False, pages)
    # Two intentional structural changes: keep chapter navigation once at the end and
    # compare the drawn figure (including its labels) in place of Mermaid code.
    expected.feed(draw_diagrams(chapter_footer(original)))
    actual.feed(result)
    if totals is not None:
        totals.update(actual.counts)
    for index, (left, right) in enumerate(zip_longest(expected.events, actual.events)):
        if left != right:
            return [f"{page} event {index} expected {str(left)[:100]!r}, got {str(right)[:100]!r}"]
    return []


class Resources(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.assets: set[str] = set()
        self.links: set[str] = set()
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag in {"iframe", "object", "base", "embed", "style", "form"}:
            raise ValueError(f"Unexpected active element {tag}")
        if tag == "meta" and (fields.get("http-equiv") or "").lower() == "refresh":
            raise ValueError("Page redirects without a click")
        if tag == "script" and not re.fullmatch(
            r"(?:\.{1,2}/)*guide/guide\.js", fields.get("src") or ""
        ):
            raise ValueError("Unexpected script")
        if fields.get("id"):
            name = fields["id"] or ""
            if name in self.ids:
                raise ValueError(f"Duplicate id {name}")
            self.ids.add(name)
        for key, value in attrs:
            if key.startswith("on") or key in ("ping", "srcdoc", "xlink:href"):
                raise ValueError(f"Unexpected active attribute {key}")
            if not value:
                continue
            if key == "style" and not re.fullmatch(r"text-align:(left|center|right);?", value):
                raise ValueError("Unexpected inline style")
            if key == "href" and tag == "a":
                url = urlsplit(value)
                if (
                    value != value.strip()
                    or value.startswith("/")
                    or "\\" in value
                    or ((url.scheme or url.netloc) and not public_link(value))
                ):
                    raise ValueError("Guide links must be relative or use a reviewed HTTPS site")
                self.links.add(value)
            elif key in ("src", "srcset", "href", "poster"):
                if not re.fullmatch(r"[a-zA-Z0-9._/-]+", value) or value.startswith("/"):
                    raise ValueError(f"Unexpected external resource in {tag}")
                self.assets.add(value)


def audit_resources(document: str) -> Resources:
    resources = Resources()
    resources.feed(document)
    return resources


def validate_start(document: str) -> None:
    """A local index URL is not always marked as the homepage by the builder."""
    main = document.partition('<main id="bn-main">')[2].partition("</main>")[0]
    required = {
        "user-guide.html#quick-start",
        "beatneat-upgrade.html",
        "user-guide/scanning-and-the-library.html",
        "user-guide/review-and-apply.html#write-a-cover",
        "user-guide/duplicates.html",
        "user-guide/activity-undo-and-recovery.html",
        "user-guide/plex.html",
    }
    if not required <= audit_resources(main).links:
        raise ValueError("The start page is missing one or more goals")


def check_site(output: Path, pages: dict[str, str]) -> Counter[str]:
    """Compare every article, then verify all local navigation and asset references."""
    index: dict[str, Resources] = {}
    totals: Counter[str] = Counter()
    errors = []
    for page, source in pages.items():
        path = page.removeprefix("docs/").removesuffix(".md") + ".html"
        document = (output / path).read_text("utf8")
        index[path] = audit_resources(document)
        body = document.split("<article>", 1)[1].split("</article>", 1)[0]
        errors.extend(compare(page, source, body, set(pages), totals))
    start = (output / "index.html").read_text("utf8")
    validate_start(start)
    index["index.html"] = audit_resources(start)
    if {p.relative_to(output).as_posix() for p in output.rglob("*.html")} != set(index):
        raise ValueError("Unexpected page in the guide export")
    for path, info in index.items():
        for link in info.links | info.assets:
            url = urlsplit(link)
            if url.scheme:
                continue
            folder = posixpath.dirname(path)
            target = posixpath.normpath(posixpath.join(folder, url.path)) if url.path else path
            if link in info.assets:
                if target.startswith("../") or not (output / target).is_file():
                    errors.append(f"{path} missing asset {link}")
            elif target not in index or (
                url.fragment and unquote(url.fragment) not in index[target].ids
            ):
                errors.append(f"{path} broken link {link}")
    if errors:
        raise ValueError(
            f"{len(errors)} differences or broken references\n" + "\n".join(errors[:25])
        )
    return totals

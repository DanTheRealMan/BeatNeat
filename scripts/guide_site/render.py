"""Render GitHub-flavoured blocks to portable HTML for Zensical's temporary pages."""

from __future__ import annotations

import html
import posixpath
import re
import tomllib
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src/beatneat/assets"
REFERENCE = "docs/business-logic.md"
REPO = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["urls"]["Repository"]
GITHUB = f"{REPO}/blob/master/"
HEADING = re.compile(r"<h([1-6])>(.*?)</h\1>", re.S)
CHAPTER_NAVIGATION = re.compile(
    r'</h1>\s*(<p><strong><a href="[^"]+">'
    r"(?:User guide|Data safety|Settings in detail|Documentation)"
    r"</a></strong>(?: · (?:(?!</p>).)*)?</p>)",
    re.S,
)
MARKER = re.compile(r"^<!-- help:([a-z][a-z0-9.-]*) -->\n?", re.M)
ANCHOR = re.compile(r'<a id="([^"]+)"></a>')
URL = re.compile(r"(?<![\w@])(?:https?://|www\.)[a-zA-Z0-9][^\s<>]*[\w/#=-]")
DIAGRAM = re.compile(
    r"(?:<!-- diagram:([\w-]+):begin [^\n]*?-->\s*)?"
    r'<pre><code class="language-mermaid">(.*?)</code></pre>',
    re.S,
)

# Keep the build offline. Review new destinations explicitly instead of trying to
# resolve hosts or guess whether a domain or an alternate IP spelling is public.
PUBLIC_HOSTS = frozenset(
    [
        "acoustid.org",
        "ai.google.dev",
        "aistudio.google.com",
        "audd.io",
        "console.x.ai",
        "coverartarchive.org",
        "dev.emby.media",
        "developers.openai.com",
        "docs.astral.sh",
        "docs.docker.com",
        "docs.x.ai",
        "essentia.upf.edu",
        "ffmpeg.org",
        "forums.plex.tv",
        "github.com",
        "hub.docker.com",
        "huggingface.co",
        "kodi.wiki",
        "kotlin-sdk.jellyfin.org",
        "lidarr.audio",
        "lists.apache.org",
        "lrclib.net",
        "metabrainz.org",
        "musicbrainz.org",
        "navidrome.org",
        "ollama.com",
        "opensubsonic.github.io",
        "platform.claude.com",
        "platform.openai.com",
        "www.discogs.com",
        "www.kernel.org",
        "www.last.fm",
        "www.rfc-editor.org",
        "www.wikidata.org",
    ]
)


def public_link(link: str) -> bool:
    """Match the whole HTTPS authority, excluding ports, credentials and escaped hosts."""
    return (
        link.startswith("https://")
        and "\\" not in link
        and not any(c.isspace() or ord(c) < 32 for c in link)
        and urlsplit(link).netloc in PUBLIC_HOSTS
    )


def source_html(text: str, *, join_lines: bool = False) -> str:
    """Use the project's locked Markdown reader, including GFM tables, task lists and alerts."""
    reader = MarkdownIt("gfm-like2", {"linkify": False})
    # Preserve these angle-bracketed examples literally, not as custom HTML elements.
    text = text.replace("<twin path>", "&lt;twin path&gt;").replace("<date>", "&lt;date&gt;")
    blocks = reader.parse(text)
    # The project does not install markdown-it's optional linkify package. The guide has bare
    # web addresses in settings explanations. Match them only in ordinary unlinked prose.
    for block in blocks:
        if not block.children:
            continue
        linked = False
        children: list[Token] = []
        for child in block.children:
            if join_lines and child.type == "softbreak":
                children.append(Token("text", "", 0, content=" "))
                continue
            if child.type in ("link_open", "link_close"):
                linked = child.type == "link_open"
            if linked or child.type != "text":
                children.append(child)
                continue
            start = 0
            for match in URL.finditer(child.content):
                url = match[0]
                target = "https://" + url if url.startswith("www.") else url
                if not public_link(target):
                    continue  # Local service examples stay readable as ordinary text.
                children.extend(
                    (
                        Token("text", "", 0, content=child.content[start : match.start()]),
                        Token("link_open", "a", 1, attrs={"href": target}),
                        Token("text", "", 0, content=url),
                        Token("link_close", "a", -1),
                    )
                )
                start = match.end()
            child.content = child.content[start:]
            children.append(child)
        block.children = children
    return reader.renderer.render(blocks, reader.options, {})


def plain(markup: str) -> str:
    return html.unescape(re.sub("<[^>]*>", "", markup)).strip()


def slug(text: str) -> str:
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")


@cache
def reference_text() -> str:
    source = (ROOT / REFERENCE).read_text("utf8")
    start = source.index('<a id="settings-reference">')
    end = source.index('<a id="limits-tuning-opportunities-and-caveats">', start)
    return source[start:end]


@cache
def reference_ids() -> set[str]:
    body = source_html(reference_text())
    return set(ANCHOR.findall(body)) | {slug(plain(title)) for _, title in HEADING.findall(body)}


def destination(page: str, link: str, pages: set[str]) -> str:
    """Keep the local guide navigable on file://, including the partial reference page."""
    url = urlsplit(link)
    if url.netloc or url.scheme:
        if not public_link(link):
            raise ValueError(f"Invalid link in {page}")
        return link
    folder = posixpath.dirname(page)
    target = posixpath.normpath(posixpath.join(folder, unquote(url.path))) if url.path else page
    if target.startswith(("/", "../")) or "\\" in target:
        raise ValueError(f"Link outside the repository in {page}")
    suffix = link[len(url.path) :]
    if target in pages and (target != REFERENCE or unquote(url.fragment) in reference_ids()):
        if target == page and not url.path:
            return suffix
        return posixpath.relpath(target, folder).removesuffix(".md") + ".html" + suffix
    return GITHUB + target + suffix


def local_image(page: str, src: str) -> str:
    """Accept only the documented static image directories."""
    target = posixpath.normpath(posixpath.join(posixpath.dirname(page), src))
    if re.fullmatch(r"docs/images/[\w-]+\.png", target):
        path = target
    elif re.fullmatch(r"src/beatneat/assets/icons/[\w-]+\.svg", target):
        path = "docs/icons/" + posixpath.basename(target)
    else:
        raise ValueError(f"Unknown image in {page}")
    if not (ROOT / target).is_file():
        raise ValueError(f"Missing guide image {target}")
    return posixpath.relpath(path, posixpath.dirname(page))


def _flowchart(source: str) -> str:
    """The hand-written charts use a small subset of Mermaid. Refuse unsupported syntax."""
    nodes: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []
    first, *lines = source.strip().splitlines()
    if first not in ("flowchart LR", "flowchart TD"):
        raise ValueError(f"Unknown diagram kind {first}")
    for line in lines:
        edge = re.fullmatch(
            r"(\w+)(?:\[([^\]]+)\]|\{([^}]+)\})?"
            r'(?:\s+(?:-- "([^"]+)" )?(?:-->|-\.->)(?:\|([^|]+)\|)?\s+'
            r"(\w+)(?:\[([^\]]+)\]|\{([^}]+)\})?)?",
            line.strip(),
        )
        if not edge:
            raise ValueError(f"Unsupported flowchart line {line!r}")
        start, box, choice, branch, label, end, dest, decision = edge.groups()
        for name, text in ((start, box or choice), (end, dest or decision)):
            if text:
                nodes[name] = html.escape(text.strip('"')).replace("&lt;br/&gt;", "<br>")
        if end:
            edges.append((start, html.escape((label or branch or "").strip('"')), end))
    return "".join(
        f'<div class="edge"><span>{nodes[a]}</span><b>{label} →</b><span>{nodes[b]}</span></div>'
        for a, label, b in edges
    )


def _diagram(match: re.Match[str]) -> str:
    """An inline SVG inherits the same bundled typefaces as the rest of the page."""
    key, body = match.groups()
    if key:
        view = (ASSETS / "docs" / f"{key}.svg").read_text("utf8")
    else:
        view = _flowchart(html.unescape(body))
    return f'<figure class="diagram">{view}</figure>'


def draw_diagrams(body: str) -> str:
    return DIAGRAM.sub(_diagram, body)


def chapter_footer(body: str) -> str:
    """Keep navigation once at the end, moving unique chapter links without dropping them."""
    first = CHAPTER_NAVIGATION.search(body)
    if not first:
        return body
    navigation = first[1]
    body = body[: first.start(1)] + body[first.end(1) :]
    if not body.rstrip().endswith(navigation):
        body += "\n" + navigation + "\n"
    return body


def heading_ids(body: str) -> Iterator[str]:
    """Use the English order to disambiguate repeated headings in every language."""
    seen: set[str] = set()
    explicit = set(ANCHOR.findall(body))
    for _, title in HEADING.findall(body):
        base = slug(plain(title))
        name = base
        suffix = 1
        while name in seen:
            name = f"{base}-{suffix}"
            suffix += 1
        seen.add(name)
        yield "" if name in explicit else name


def render(page: str, body: str, pages: set[str]) -> str:
    """Protect nested lists and the insides of details elements from a second Markdown parse."""
    names = heading_ids(body)

    def heading(match: re.Match[str]) -> str:
        level, title = match.groups()
        name = next(names)
        if not name:
            return match[0]
        return f'<h{level} id="{name}">{title}</h{level}>'

    def link(match: re.Match[str]) -> str:
        target = destination(page, html.unescape(match[1]), pages)
        return f'href="{html.escape(target)}"'

    def image(match: re.Match[str]) -> str:
        return f'{match[1]}="{local_image(page, match[2])}"'

    body = HEADING.sub(heading, chapter_footer(body))
    body = re.sub(r'href="([^"]*)"', link, body)
    body = re.sub(r'\b(src|srcset)="([^"]+)"', image, body)
    body = draw_diagrams(body)
    return f'<div class="guide-body">\n{body}\n</div>'


def without_ids(source: str) -> str:
    return MARKER.sub("", source)


def build_pages() -> dict[str, str]:
    """Include the user pages and the settings reference only."""
    docs = ROOT / "docs"
    paths = [
        *(
            docs / f"{name}.md"
            for name in (
                "user-guide",
                "beatneat-upgrade",
                "data-safety",
                "privacy",
                "glossary",
                "providers",
                "ai-and-cli-examples",
            )
        ),
        *sorted((docs / "user-guide").glob("*.md")),
        *sorted((docs / "data-safety").glob("*.md")),
    ]
    if len(paths) != 32:
        raise ValueError("The guide changed. Check its page inventory and goal menu.")
    paths.extend(sorted((docs / "business-logic/settings").glob("*.md")))
    sources = {p.relative_to(ROOT).as_posix(): p.read_text("utf8") for p in paths}
    sources[REFERENCE] = reference_text()
    return {key: source_html(without_ids(text)) for key, text in sources.items()}

"""Compare a draft Help section with the structure of its English source."""

from __future__ import annotations

import re

from .check import Resources
from .render import URL, source_html

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_FIELD = re.compile(r"\{[^{}\n]*\}|[{}]")
_VOID = {"br", "hr", "img", "input", "source"}


def _prose(text: str) -> tuple[bool, list[str], list[str]]:
    """Keep placeholders and literal addresses, including examples that are not links."""
    if _CONTROL.search(text):
        raise ValueError("Unexpected control character in Help")
    return bool(text.strip()), sorted(_FIELD.findall(text)), URL.findall(text)


# Only text inside flowchart boxes, decisions and edge labels may vary. Keep every
# delimiter, line break, identifier and arrow, including the direction of dashed arrows.
_LABEL = re.compile(r'(?<=[\[{|])("[^"\n]*"|[^\[\]{}|"\n]+)(?=[\]}|])')


def _diagram_structure(source: str) -> object:
    if not source.startswith(("flowchart LR\n", "flowchart TD\n")):
        return source
    parts: list[object] = []
    end = 0
    for match in _LABEL.finditer(source):
        text = match[0].strip('"')
        if re.search(r"[\[\]{}|\\]|<(?!br/>)|-->|-\.->|%%", text):
            raise ValueError("Unexpected markup in diagram label")
        parts.append(source[end : match.start()])
        parts.append((match[0].startswith('"'), [_prose(line) for line in text.split("<br/>")]))
        end = match.end()
    return [*parts, source[end:]]


class _Section(Resources):
    """Use the site's resource checks and keep the order and attributes of every element."""

    def __init__(self, markdown: str) -> None:
        super().__init__()
        self.events: list[object] = []
        self.stack: list[tuple[str, list[str]]] = []
        self.mermaid = False
        self.feed(source_html(markdown))
        self.close()
        if self.stack:
            raise ValueError("Unclosed markup in Help")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        super().handle_starttag(tag, attrs)
        if tag == "code":
            self.mermaid = attrs == [("class", "language-mermaid")]
        fields: list[tuple[str, object]] = []
        for key, value in attrs:
            if tag == "img" and key == "alt":
                fields.append((key, _prose(value or "")))
            else:
                fields.append((key, value))
        self.events.append((tag, fields))
        if tag not in _VOID:
            self.stack.append((tag, []))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID:
            raise ValueError("Unexpected self-closing tag in Help")
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        if self.stack:
            self.stack[-1][1].append(data)
        elif data.strip():
            raise ValueError("Unexpected text outside a Help block")

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack[-1][0] != tag:
            raise ValueError("Unbalanced markup in Help")
        _, parts = self.stack.pop()
        # Prose may move around inline labels, but not disappear from a warning or a step.
        text = "".join(parts)
        if tag == "code" and self.mermaid:
            self.events.append(("/code", _diagram_structure(text)))
            self.mermaid = False
        else:
            self.events.append(("/" + tag, text if tag in {"code", "pre", "kbd"} else _prose(text)))

    def handle_comment(self, data: str) -> None:
        # Generated diagram names are used when the renderer substitutes a local SVG.
        self.events.append(("comment", data))

    def handle_decl(self, decl: str) -> None:
        raise ValueError("Unexpected declaration in Help")

    def unknown_decl(self, data: str) -> None:
        raise ValueError("Unexpected declaration in Help")

    def handle_pi(self, data: str) -> None:
        raise ValueError("Unexpected processing instruction in Help")


def validate_translation(english: str, translated: str) -> None:
    """Reject changed instructions, links or markup before a translation can enter a preview."""
    if _CONTROL.search(translated) or not re.match(r"^#{1,6}[ \t]+\S", translated):
        raise ValueError("Invalid Help section or heading")
    if _Section(english).events != _Section(translated).events:
        raise ValueError("Help structure, link, image, code or placeholder differs from English")

"""The page that ``walk.py`` leaves behind: what looks wrong first, then every picture with the
page's own sentences, so that a reader needs the pictures only to look closer."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Any, Final

Step = dict[str, Any]
Wrong = tuple[int, str, list[Step]]

WEIGHTS: Final = {
    1: "Broken",
    2: "Never ends or never asks",
    3: "Gap in the words",
    4: "Unclear",
    5: "Hard to read",
}
_STYLE: Final = """
:root{color-scheme:light dark;--line:#8884}
body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;margin:0 auto;max-width:1180px;padding:20px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:20px;margin:36px 0 8px;border-top:1px solid
var(--line);padding-top:16px}h3{font-size:15px;margin:0 0 4px}p{margin:4px 0}
nav{columns:4 200px;margin:12px 0}nav a{display:block}
article{display:grid;grid-template-columns:320px 1fr;gap:16px;margin:0 0 20px}
article img{width:320px;height:auto;border:1px solid var(--line);border-radius:6px}
.wrong{color:#c03a22;font-weight:600}.off{opacity:.75}ul{margin:4px 0;padding-left:20px}
pre{white-space:pre-wrap;font:13px/1.4 Consolas,monospace;margin:6px 0;padding:8px;
border:1px solid var(--line);border-radius:6px}
@media(max-width:760px){article{grid-template-columns:1fr}article img{width:100%}}
"""


def wrongs(steps: Sequence[Step]) -> list[Wrong]:
    """Each thing that looks wrong once, with the steps that show it; the worst first."""

    found: dict[tuple[int, str], list[Step]] = {}
    for step in steps:
        for fault in step["faults"]:
            shown = found.setdefault((fault["weight"], fault["text"]), [])
            if step not in shown:
                shown.append(step)
    ordered = sorted(found.items(), key=lambda item: (item[0][0], item[1][0]["number"]))
    return [(weight, text, shown) for (weight, text), shown in ordered]


def _where(shown: Sequence[Step]) -> str:
    """Links to the first few steps that show a fault, a tool at most once."""

    tools = list({step["tool"]: step for step in reversed(shown)}.values())[::-1]
    links = [
        f'<a href="#{escape(step["picture"] or step["tool"])}">'
        f"{escape(step['name'])}, {escape(step['step'])}</a>"
        for step in tools[:4]
    ]
    more = f" and {len(tools) - 4} more" if len(tools) > 4 else ""
    return ", ".join(links) + more


def _step(step: Step) -> str:
    picture = escape(step["picture"])
    faults = "".join(f'<li class="wrong">{escape(f["text"])}</li>' for f in step["faults"])
    buttons = "".join(
        f'<li class="{"on" if button["on"] else "off"}"><b>{escape(button["text"])}</b>'
        f"{'' if button['on'] else ' (off)'}{': ' if button['says'] else ''}"
        f"{escape(button['says'])}</li>"
        for button in step["buttons"]
    )
    words = "".join(f"<p>{escape(word)}</p>" for word in step["words"])
    lists = "".join(f"<pre>{escape(text)}</pre>" for text in step["lists"])
    seen = (
        f'<a href="{picture}"><img loading="lazy" src="{picture}" '
        f'alt="{escape(step["name"])}, {escape(step["step"])}"></a>'
        if picture
        else "<p>No picture</p>"
    )
    return (
        f'<article id="{picture or escape(step["tool"])}">{seen}<div>'
        f"<h3>{escape(step['step'])} · {step['seconds']:.0f} s</h3><ul>{faults}</ul>{words}{lists}"
        f"<details><summary>{len(step['buttons'])} buttons</summary><ul>{buttons}</ul></details>"
        "</div></article>"
    )


def page(steps: Sequence[Step], *, version: str) -> str:
    """The whole index."""

    ordered = sorted(steps, key=lambda step: step["number"])
    names = {step["number"]: step["name"] for step in ordered}
    sizes = sorted({tuple(step["size"]) for step in ordered if step["picture"]}, reverse=True)
    pictures = sum(1 for step in ordered if step["picture"])
    shown_at = " and ".join(f"{width} x {height}" for width, height in sizes)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8"><title>A walk through the tools</title>',
        f"<style>{_STYLE}</style></head><body><h1>A walk through the tools</h1>",
        f"<p>{escape(version)}, {pictures} pictures of {shown_at}. "
        "Made-up music, without a screen.</p>",
        "<h2>What looks wrong</h2>",
    ]
    listed = wrongs(ordered)
    for weight, title in WEIGHTS.items():
        lines = [
            f'<li><span class="wrong">{escape(text)}</span> ({_where(shown)})</li>'
            for found, text, shown in listed
            if found == weight
        ]
        if lines:
            parts.append(f"<h3>{title}</h3><ul>{''.join(lines)}</ul>")
    if not listed:
        parts.append("<p>Nothing was noted.</p>")
    links = [f'<a href="#n{number}">{escape(name)}</a>' for number, name in names.items()]
    parts.append(f"<nav>{''.join(links)}</nav>")
    for number, name in names.items():
        parts.append(f'<h2 id="n{number}">{escape(name)}</h2>')
        parts.extend(_step(step) for step in ordered if step["number"] == number)
    return "\n".join([*parts, "</body></html>\n"])

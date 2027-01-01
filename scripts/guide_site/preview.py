"""Prepare a developer guide preview without changing its English navigation targets."""

from __future__ import annotations

import html

from .catalog import PENDING, Trial
from .render import CHAPTER_NAVIGATION, HEADING, chapter_footer, heading_ids, source_html
from .sections import Pages


def notice(language: str) -> str:
    return f'<p lang="{language}"><strong>{PENDING[language]}</strong></p>\n'


def localized_pages(pages: dict[str, str], important: Pages, trial: Trial) -> dict[str, str]:
    result = {}
    for page, original in pages.items():
        if page not in important:
            result[page] = notice(trial.language) + original
            continue
        blocks = []
        navigation = CHAPTER_NAVIGATION.search(original)
        repeated = navigation and original[navigation.end() :].rstrip().endswith(navigation[1])
        # Render separately so a reference definition in one translation cannot
        # silently retarget a link in a different section.
        for part, name in zip(important[page], heading_ids(original), strict=True):
            text = trial.current.get(part.key)
            body = part.html if text is None else source_html(text)
            if text is not None and part.key in {"recovery.intro", "review.intro"}:
                # Use the translated flowchart, not the pre-rendered English SVG.
                body = body.replace("<!-- diagram:", "<!-- translated diagram:")
            heading = HEADING.match(body)
            if not heading:
                raise ValueError(f"Missing heading for {part.key}")
            level, title = heading.groups()
            anchor = f' id="{html.escape(name)}"' if name else ""
            title_tag = f"<h{level}{anchor}>{title}</h{level}>"
            rest = body[heading.end() :]
            # The verified translation has the same paragraph structure as the
            # source. The labels can differ when the last section is in English.
            if not blocks and repeated and rest.lstrip().startswith("<p><strong><a "):
                rest = rest.partition("</p>")[2]
            if text is None:
                label = notice(trial.language)
                start = label + title_tag if level == "1" else title_tag + label
                blocks.append(start + rest)
            else:
                blocks.append(f'<section lang="{trial.language}">{title_tag}{rest}</section>')
        result[page] = chapter_footer("".join(blocks))
    return result

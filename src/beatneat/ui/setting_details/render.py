"""Render a setting's explanation as Qt rich text, plain text or Markdown.

The same ``SettingDetails`` feeds the Settings info popup and What's This help (rich text), the
Settings search and accessible descriptions (plain text), the in-app Documentation (rich text)
and the settings pages of ``docs/business-logic/settings/`` (Markdown, written by
``scripts/settings_details.py``).
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from dataclasses import replace
from typing import Protocol

from beatneat.application.settings_profile import (
    _MACHINE_LOCAL_FIELDS,
    _PORTABLE_FIELDS,
    V0859_PROFILE_FIELDS,
)
from beatneat.ui.review_messages import LOCAL_LYRICS_DECIDES
from beatneat.ui.setting_details.model import SettingDetails, SettingOption
from beatneat.ui.setting_details.safety import external_edit_details
from beatneat.ui.setting_details.v0797a import taken_name_details
from beatneat.ui.settings_layout import setting_location

# The headings of the explanation, in reading order.
DECIDES_HEADING = "What it decides"
OPTIONS_HEADING = "Choices and their effect"
DEFAULT_HEADING = "Default"
# The setting's example, after the default.
EXAMPLE_HEADING = "Example"
INTERACTIONS_HEADING = "Works with other settings"
WHEN_HEADING = "When to change it"
SAFETY_HEADING = "What never changes"

_CODE_SPAN = re.compile(r"`([^`]+)`")
_MARKDOWN_SPECIAL = re.compile(r"([\\*_\[\]<>])")
# A sentence ends at ".", "!" or "?" before a space and a capital, a digit, a quote, a parenthesis
# or a code span (0.8.36, part DOC); "e.g." and the like do not end one.
_SENTENCE_END = re.compile(r"([.!?][)\"']?)\s+(?=[A-Z0-9(\"'`])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "No.", "approx.", "cf.")
# A part with more sentences than this is shown as paragraphs of at most three.
LONG_PART_SENTENCES = 4


def paragraphs(text: str) -> list[str]:
    """``text`` as paragraphs: whole when it has at most ``LONG_PART_SENTENCES`` sentences, else
    cut at sentence ends (never inside a code span) into paragraphs of at most three sentences,
    so no part of an explanation reads as a wall (0.8.36, part DOC). Every word is kept."""

    masked = _CODE_SPAN.sub(lambda match: "x" * len(match.group(0)), text)
    cuts = [
        (match.end(1), match.end())
        for match in _SENTENCE_END.finditer(masked)
        if not masked[: match.start(1) + 1].endswith(_ABBREVIATIONS)
    ]
    if len(cuts) < LONG_PART_SENTENCES:
        return [text]
    sentences: list[str] = []
    start = 0
    for end, next_start in cuts:
        sentences.append(text[start:end])
        start = next_start
    sentences.append(text[start:])
    groups = [sentences[index : index + 3] for index in range(0, len(sentences), 3)]
    if len(groups) > 1 and len(groups[-1]) == 1:
        # 3 + 1 reads as an afterthought: make it 2 + 2.
        groups[-1].insert(0, groups[-2].pop())
    return [" ".join(group) for group in groups]


class SettingLike(Protocol):
    """The parts of ``SettingReference`` a rendering needs."""

    @property
    def field(self) -> str: ...

    @property
    def tab(self) -> str: ...

    @property
    def label(self) -> str: ...

    @property
    def default(self) -> str: ...

    @property
    def governs(self) -> str: ...


def topic(reference: SettingLike, details: SettingDetails | None) -> str:
    """The name of the setting: its own title when it shares a row, else the row's label."""

    return details.title if details is not None and details.title else reference.label


def portability(field: str) -> str:
    """Whether settings profiles carry the setting (``application/settings_profile.py``)."""

    if field in _MACHINE_LOCAL_FIELDS:
        return "machine-local: settings profiles do not export it"
    if field in V0859_PROFILE_FIELDS and field not in _PORTABLE_FIELDS:
        return "stays on this computer with v101 profiles and is portable starting with v102"
    return "exported and imported with settings profiles"


def location(reference: SettingLike) -> str:
    """Where the setting lives: "Settings → Library and scanning → Folders and scanning → Default
    location", with "Advanced" before the label of a setting the group folds
    (``ui/settings_layout.py``)."""

    return setting_location(reference.field, reference.label, reference.tab)


def choices_summary(details: SettingDetails) -> str:
    """The values of a setting in one line: stored values of a list, else the options' names."""

    if details.option_values():
        return " · ".join(f"`{option.value}`" for option in details.options if option.value)
    return " · ".join(option.name for option in details.options)


def inline_html(text: str) -> str:
    """Escape ``text`` for rich text; a backtick span becomes ``<code>``."""

    parts: list[str] = []
    position = 0
    for match in _CODE_SPAN.finditer(text):
        parts.append(html.escape(text[position : match.start()], quote=False))
        parts.append(f"<code>{html.escape(match.group(1), quote=False)}</code>")
        position = match.end()
    parts.append(html.escape(text[position:], quote=False))
    return "".join(parts)


def inline_markdown(text: str) -> str:
    """Escape Markdown outside backtick spans; the spans stay code."""

    parts: list[str] = []
    position = 0
    for match in _CODE_SPAN.finditer(text):
        parts.append(_MARKDOWN_SPECIAL.sub(r"\\\1", text[position : match.start()]))
        parts.append(match.group(0))
        position = match.end()
    parts.append(_MARKDOWN_SPECIAL.sub(r"\\\1", text[position:]))
    return "".join(parts)


def _option_html(option: SettingOption) -> str:
    return f"<li><b>{inline_html(option.name)}</b>: {inline_html(option.effect)}</li>"


def _option_markdown(option: SettingOption) -> str:
    value = f" (`{option.value}`)" if option.value else ""
    return f"- **{inline_markdown(option.name)}**{value}: {inline_markdown(option.effect)}"


def _sections(details: SettingDetails, field: str = "") -> Iterable[tuple[str, str]]:
    # The desktop follows the viewer's language. The generated Markdown stays in English.
    decides = LOCAL_LYRICS_DECIDES() if field == "local_lyrics_enabled" else details.decides
    yield DECIDES_HEADING, decides
    yield DEFAULT_HEADING, details.default
    if details.example.strip():
        yield EXAMPLE_HEADING, details.example
    if details.interactions.strip():
        yield INTERACTIONS_HEADING, details.interactions
    yield WHEN_HEADING, details.when_to_change
    yield SAFETY_HEADING, details.safety


def _display_details(reference: SettingLike, details: SettingDetails) -> SettingDetails:
    if reference.field == "tranche_filename_collisions":
        return taken_name_details(translated=True)
    if reference.field == "external_edit_response":
        return external_edit_details(translated=True)
    if reference.field == "tools_write_pilot_first":
        from beatneat.ui.setting_details.appearance import batch_details

        return batch_details(display=True)
    if reference.field == "diagnostics_file_kib":
        from beatneat.ui.setting_details.appearance import log_size_options

        return replace(details, options=log_size_options(display=True))
    if reference.field == "full_auto_reviewed_metadata":
        from beatneat.ui.setting_details.library_general import reviewed_metadata_details

        return reviewed_metadata_details(display=True)
    if reference.field in {"full_auto_recovery_response", "secondary_recovery_directory"}:
        from beatneat.ui.setting_details.safety import recovery_details

        return recovery_details(reference.field, display=True)
    return details


def details_html(reference: SettingLike, details: SettingDetails, *, footer: bool = True) -> str:
    """The explanation as Qt rich text (paragraphs with bold run-in headings, a list)."""

    details = _display_details(reference, details)
    blocks: list[str] = []
    for heading, text in _sections(details, reference.field):
        if heading == DEFAULT_HEADING:
            blocks.append(f"<p><b>{OPTIONS_HEADING}</b></p>")
            blocks.append(
                "<ul>" + "".join(_option_html(item) for item in details.options) + "</ul>"
            )
        first, *rest = paragraphs(text)
        blocks.append(f"<p><b>{inline_html(heading)}.</b> {inline_html(first)}</p>")
        blocks.extend(f"<p>{inline_html(part)}</p>" for part in rest)
    if footer:
        blocks.append(
            f"<p><i>{html.escape(location(reference), quote=False)} · "
            f"{portability(reference.field)}.</i></p>"
        )
    return "".join(blocks)


def details_plain(reference: SettingLike, details: SettingDetails) -> str:
    """The explanation as one plain text (the Settings search, accessible descriptions)."""

    details = _display_details(reference, details)
    lines = [f"{topic(reference, details)}."]
    for heading, text in _sections(details, reference.field):
        if heading == DEFAULT_HEADING:
            lines.append(f"{OPTIONS_HEADING}:")
            lines.extend(f"{option.name}: {option.effect}" for option in details.options)
        lines.append(f"{heading}. {text}")
    return "\n".join(line.replace("`", "") for line in lines)


def details_markdown(reference: SettingLike, details: SettingDetails) -> str:
    """The explanation as a collapsible Markdown block for its Settings group's page in
    ``docs/business-logic/settings/``."""

    summary = (
        f"<b>{html.escape(topic(reference, details), quote=False)}</b> · "
        f"<code>{reference.field}</code> · default: "
        f"{html.escape(reference.default, quote=False)}"
    )
    lines = [
        f'<a id="setting-{reference.field.replace("_", "-")}"></a>',
        "<details>",
        f"<summary>{summary}</summary>",
        "",
    ]
    for heading, text in _sections(details):
        if heading == DEFAULT_HEADING:
            lines.extend((f"**{OPTIONS_HEADING}**", ""))
            lines.extend(_option_markdown(option) for option in details.options)
            lines.append("")
        first, *rest = paragraphs(text)
        lines.extend((f"**{heading}.** {inline_markdown(first)}", ""))
        for part in rest:
            lines.extend((inline_markdown(part), ""))
    row = f" · {ROW_ONLY_NOTE}" if details.row_only else ""
    lines.extend(
        (
            f"*{inline_markdown(location(reference))} · {portability(reference.field)}{row}.*",
            "",
            "</details>",
        )
    )
    return "\n".join(lines)


# 0.8.61: a setting whose informational adds nothing beyond its default and scope
# (``SettingDetails.row_only``) has no info button in Settings.
ROW_ONLY_NOTE = (
    "in Settings its row shows the default and has no info button; F1 on the setting opens "
    "this text"
)


__all__ = [
    "DECIDES_HEADING",
    "DEFAULT_HEADING",
    "EXAMPLE_HEADING",
    "INTERACTIONS_HEADING",
    "OPTIONS_HEADING",
    "ROW_ONLY_NOTE",
    "SAFETY_HEADING",
    "WHEN_HEADING",
    "SettingLike",
    "choices_summary",
    "details_html",
    "details_markdown",
    "details_plain",
    "inline_html",
    "inline_markdown",
    "location",
    "paragraphs",
    "portability",
    "topic",
]

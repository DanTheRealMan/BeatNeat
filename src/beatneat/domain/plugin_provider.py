"""The reserved provider of plugin proposals and their origin badge (plugins that propose).

A plugin's proposal is an ordinary Review candidate whose provider is the reserved name
``plugin:<id>``. One predicate, :func:`is_plugin_provider`, says that a candidate came from a
plugin. Every automatic approval path checks it: Full Auto (and the intake and tranche jobs that
run it), Approve All, Album mode's approval and standing reviewer decisions. Evidence a plugin
supplies has the kind ``plugin`` and a ``plugin:<id>`` source, and :func:`is_plugin_evidence`
keeps it out of the evidence confidence: it is never a kind of evidence, whatever its words say.

The host writes the badge and the proposal's summary; a plugin never names its own origin.
"""

from __future__ import annotations

import re
from typing import Final

PLUGIN_PROVIDER_PREFIX: Final = "plugin:"
# The kind of every evidence item a plugin supplies (never one of research's kinds).
PLUGIN_EVIDENCE_KIND: Final = "plugin"
# A plugin id: lower case words joined by single hyphens, at most 48 characters, so that
# ``plugin:<id>`` fits the 64-character provider and source columns.
PLUGIN_ID_MAX_LENGTH: Final = 48
PLUGIN_ID_PATTERN: Final = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
# The origin badge Review shows on a plugin's proposal: "From a plugin · Example Tag Tidy 1.2.0".
PLUGIN_BADGE_PREFIX: Final = "From a plugin \N{MIDDLE DOT} "
# Between the badge and the plugin's reason in a proposal's summary.
PLUGIN_SUMMARY_SEPARATOR: Final = " \N{EM DASH} "
# Why a plugin's proposal is in Review, in the Why panel's words.
PLUGIN_REVIEW_REASON: Final = "A plugin proposed this; plugin proposals always need your review."
# Why an automatic path left a plugin's proposal alone.
PLUGIN_NEEDS_REVIEW: Final = (
    "A plugin proposed this change. Nothing approves a plugin's proposal automatically; "
    "review it yourself."
)
PLUGIN_ONE_AT_A_TIME: Final = (
    "This plugin's proposals are approved one at a time. Approve each one on its own."
)
# The tag fields a plugin's evidence names, in the words Review uses (phase 5 part 2: the
# host's label of a source's evidence in Deep Research).
PLUGIN_FIELD_WORDS: Final = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Label",
    "track": "Track number",
    "disc": "Disc number",
}


def valid_plugin_id(value: object) -> bool:
    """Whether ``value`` is a well-formed plugin id."""

    return (
        isinstance(value, str)
        and 1 <= len(value) <= PLUGIN_ID_MAX_LENGTH
        and PLUGIN_ID_PATTERN.fullmatch(value) is not None
    )


def is_plugin_provider(provider: object) -> bool:
    """Whether a candidate's provider (or an evidence item's source) is a plugin.

    The test ignores case and surrounding spaces, so ``" Plugin:x"`` cannot pass as another
    provider."""

    return isinstance(provider, str) and provider.strip().casefold().startswith(
        PLUGIN_PROVIDER_PREFIX
    )


def is_plugin_evidence(kind: object, source: object) -> bool:
    """Whether an evidence item came from a plugin (its kind or its source says so)."""

    return (
        isinstance(kind, str) and kind.strip().casefold() == PLUGIN_EVIDENCE_KIND
    ) or is_plugin_provider(source)


def plugin_provider(plugin_id: str) -> str:
    """The reserved provider of ``plugin_id``'s proposals."""

    if not valid_plugin_id(plugin_id):
        raise ValueError("A plugin id is lower case words joined by hyphens, at most 48 long.")
    return f"{PLUGIN_PROVIDER_PREFIX}{plugin_id}"


def plugin_id_of(provider: object) -> str | None:
    """The plugin id a reserved provider names, else ``None``."""

    if not is_plugin_provider(provider):
        return None
    candidate = str(provider).strip()[len(PLUGIN_PROVIDER_PREFIX) :]
    return candidate if valid_plugin_id(candidate) else None


def origin_badge(name: str, version: str) -> str:
    """The badge of a plugin's proposals: "From a plugin · Example Tag Tidy 1.2.0"."""

    return f"{PLUGIN_BADGE_PREFIX}{name} {version}"


def proposal_summary(name: str, version: str, reason: str) -> str:
    """A plugin proposal's summary as the host writes it: the badge, then the plugin's reason."""

    return f"{origin_badge(name, version)}{PLUGIN_SUMMARY_SEPARATOR}{reason}"


def badge_of(provider: object, summary: object) -> str | None:
    """The origin badge of a candidate, or ``None`` for a candidate no plugin proposed.

    The host-written summary carries the plugin's name and version; a summary without them (a
    plugin's candidate written another way) still gets a badge naming the plugin id."""

    if not is_plugin_provider(provider):
        return None
    text = summary if isinstance(summary, str) else ""
    if text.startswith(PLUGIN_BADGE_PREFIX):
        return text.split(PLUGIN_SUMMARY_SEPARATOR, 1)[0]
    plugin_id = plugin_id_of(provider) or "unknown"
    return f"{PLUGIN_BADGE_PREFIX}{plugin_id}"


__all__ = [
    "PLUGIN_BADGE_PREFIX",
    "PLUGIN_EVIDENCE_KIND",
    "PLUGIN_FIELD_WORDS",
    "PLUGIN_ID_MAX_LENGTH",
    "PLUGIN_ID_PATTERN",
    "PLUGIN_NEEDS_REVIEW",
    "PLUGIN_ONE_AT_A_TIME",
    "PLUGIN_PROVIDER_PREFIX",
    "PLUGIN_REVIEW_REASON",
    "PLUGIN_SUMMARY_SEPARATOR",
    "badge_of",
    "is_plugin_evidence",
    "is_plugin_provider",
    "origin_badge",
    "plugin_id_of",
    "plugin_provider",
    "proposal_summary",
    "valid_plugin_id",
]

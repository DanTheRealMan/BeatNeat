"""Related destinations shared by the full guide and contextual Help."""

from __future__ import annotations

import html
import re

from beatneat.ui.documentation_glossary import GLOSSARY_GROUPS
from beatneat.ui.documentation_model import DocRelated, DocumentationSection, RelatedSection
from beatneat.ui.guide_tasks import TASKS

HELP_TOPIC_ID = "help"
STATE_BADGES_TOPIC_ID = "state-badges"

DO_NEXT = "Do next"
UNDERSTAND = "Understand"
SETTINGS = "Settings"
TOOLS = "Tools"

RelatedTopics = tuple[tuple[str, tuple[str, ...]], ...]

RELATED_TOPICS: dict[str, RelatedTopics] = {
    **{topic: ((UNDERSTAND, (task.more,)),) for topic, task in TASKS.items()},
    "overview": ((DO_NEXT, ("library", "review", "activity")), (UNDERSTAND, ("glossary",))),
    "library": (
        (DO_NEXT, ("albums", "fingerprinting")),
        (UNDERSTAND, ("audio-integrity", "providers")),
    ),
    "albums": ((TOOLS, ("cover-only",)), (UNDERSTAND, ("library", STATE_BADGES_TOPIC_ID))),
    "fingerprinting": ((DO_NEXT, ("providers",)), (UNDERSTAND, ("library",))),
    "audio-integrity": ((DO_NEXT, ("damaged-sources",)), (UNDERSTAND, ("library",))),
    "damaged-sources": ((DO_NEXT, ("review",)), (UNDERSTAND, ("audio-integrity",))),
    "lossless-conversion": ((DO_NEXT, ("history",)), (UNDERSTAND, ("library",))),
    "providers": ((DO_NEXT, ("deep-research",)), (UNDERSTAND, ("fingerprinting",))),
    "review": (
        (DO_NEXT, ("apply", "activity")),
        (UNDERSTAND, ("reviewer-decisions", "deep-research")),
        (SETTINGS, ("settings-details",)),
    ),
    "reviewer-decisions": ((DO_NEXT, ("apply",)), (UNDERSTAND, ("review",))),
    "plex": ((DO_NEXT, ("apply",)), (SETTINGS, ("settings",))),
    "media-servers": ((UNDERSTAND, ("plex", "apply")), (SETTINGS, ("settings",))),
    "deep-research": ((DO_NEXT, ("review",)), (UNDERSTAND, ("providers",))),
    "apply": ((DO_NEXT, ("activity",)), (UNDERSTAND, ("review",))),
    "cover-only": ((DO_NEXT, ("apply",)), (UNDERSTAND, ("review",))),
    "cover-facts": ((UNDERSTAND, ("library",)), (TOOLS, ("cover-only",))),
    "trim-songs": ((DO_NEXT, ("activity",)), (UNDERSTAND, ("duplicates", "audio-integrity"))),
    "split-albums": (
        (DO_NEXT, ("activity",)),
        (UNDERSTAND, ("library", "lossless-conversion")),
    ),
    "musicbrainz-recheck": ((DO_NEXT, ("review",)), (UNDERSTAND, ("deep-research",))),
    "duplicates": ((DO_NEXT, ("activity",)), (UNDERSTAND, ("library",))),
    "history": ((DO_NEXT, ("activity",)), (UNDERSTAND, ("apply",))),
    "activity": (
        (UNDERSTAND, ("history", "apply")),
        (TOOLS, ("tool-release-ids", "tool-credits", "tool-comment-frames")),
    ),
    "tools": ((TOOLS, ("tool-folder-art", "tool-sound-workshop", "deep-research", "plex")),),
    "tool-genres": ((SETTINGS, ("settings-details",)), (TOOLS, ("tools",))),
    "tool-artist-names": ((UNDERSTAND, ("plex",)), (TOOLS, ("tools",))),
    "tool-release-ids": ((UNDERSTAND, ("plex",)), (TOOLS, ("tools",))),
    "tool-credits": ((TOOLS, ("tools", "tool-comment-frames")),),
    "tool-backup-compare": ((UNDERSTAND, ("history",)), (TOOLS, ("tools",))),
    "tool-missing-albums": ((UNDERSTAND, ("library",)), (TOOLS, ("tools",))),
    "tool-rolled-back-approvals": ((DO_NEXT, ("review",)), (UNDERSTAND, ("apply",))),
    "tool-comment-frames": ((TOOLS, ("tools", "tool-credits")),),
    "analytics": ((DO_NEXT, ("library", "activity")),),
    "business-logic": ((UNDERSTAND, ("review",)), (SETTINGS, ("settings-details",))),
    "settings-details": ((UNDERSTAND, ("business-logic",)), (SETTINGS, ("settings",))),
    "settings": ((SETTINGS, ("settings-details", "settings-profiles")),),
    "settings-profiles": ((UNDERSTAND, ("maintenance",)), (SETTINGS, ("settings",))),
    "maintenance": (
        (UNDERSTAND, ("history", "ai-and-cli-examples")),
        (SETTINGS, ("settings-profiles",)),
    ),
    "your-data": (
        (UNDERSTAND, ("apply", "history", "maintenance")),
        (SETTINGS, ("settings",)),
    ),
    "ai-and-cli-examples": (
        (DO_NEXT, ("apply", "activity")),
        (UNDERSTAND, ("assistant", "maintenance")),
    ),
    "review-in-a-browser": (
        (DO_NEXT, ("review", "apply")),
        (SETTINGS, ("settings",)),
    ),
    "assistant": (
        (DO_NEXT, ("review",)),
        (UNDERSTAND, ("deep-research", "ai-and-cli-examples")),
        (SETTINGS, ("settings",)),
    ),
    "plugins": (
        (DO_NEXT, ("review",)),
        (UNDERSTAND, ("apply", "activity", "plugin-authoring")),
        (SETTINGS, ("settings",)),
    ),
    "plugin-authoring": (
        (UNDERSTAND, ("plugins", "ai-and-cli-examples")),
        (SETTINGS, ("settings",)),
    ),
    "glossary": ((UNDERSTAND, ("overview", "review", "business-logic")),),
    HELP_TOPIC_ID: ((DO_NEXT, ("overview",)), (SETTINGS, ("settings",))),
    STATE_BADGES_TOPIC_ID: ((UNDERSTAND, ("review", "library")),),
}

_WORD_ANCHORS = {
    term: anchor for _letters, anchor, entries in GLOSSARY_GROUPS for term, _meaning in entries
}
_WORD_ANCHORS.update(
    {
        "Confidence": _WORD_ANCHORS["Recording confidence and release confidence"],
        "Held": "glossary/state-words",
        "Applied": "glossary/state-words",
    }
)
RELATED_WORDS: dict[str, tuple[str, ...]] = {
    "overview": ("Scan", "Fingerprint", "Proposal"),
    "library": ("Scan", "Album artist", "Fingerprint"),
    "fingerprinting": ("Fingerprint", "Provider"),
    "review": ("Proposal", "Confidence", "Held", "Applied"),
    "deep-research": ("Evidence", "Confidence", "Provider"),
    "apply": ("Preview", "Backup", "Undo"),
    "activity": ("Undo", "Backup", "Operation run"),
    "history": ("Undo", "Backup"),
    "duplicates": ("Duplicate copy", "Backup"),
    "settings-profiles": ("Profile (settings profile)",),
}


def related_words(section_id: str) -> tuple[tuple[str, str], ...]:
    return tuple((word, _WORD_ANCHORS[word]) for word in RELATED_WORDS.get(section_id, ()))


def opening_sentence(section: DocumentationSection) -> str:
    """Extract a plain-text sentence from the guide's opening summary."""

    text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", section.summary)).split())
    return re.split(r"(?<=[.!?])\s+(?=[A-Z])", text, maxsplit=1)[0]


def guide_footers(
    sections: tuple[DocumentationSection, ...], order: tuple[str, ...]
) -> dict[str, DocRelated]:
    links = {
        section.section_id: RelatedSection(
            section.section_id, section.title, section.icon_name, opening_sentence(section)
        )
        for section in sections
    }
    settings_links = {section.section_id: section.settings_links for section in sections}
    footers = {}
    for index, section_id in enumerate(order):
        groups = []
        for relation, destinations in RELATED_TOPICS[section_id]:
            cards = tuple(links[target] for target in destinations if target in links)
            if cards:
                groups.append((relation, cards))
        footers[section_id] = DocRelated(
            section_id,
            tuple(groups),
            related_words(section_id),
            links[order[index - 1]] if index else None,
            links[order[index + 1]] if index + 1 < len(order) else None,
            settings_links[section_id],
        )
    return footers

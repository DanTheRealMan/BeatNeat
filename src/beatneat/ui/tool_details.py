"""The words the Artist names and Release IDs tool pages show (0.8.36, part RD: 6A stage 1).

Until 0.8.36 each of these tools also had a window of its own (Library > Artist Names, Library >
Release IDs), with every option the five-step page left out. The redesign moved those options
onto the page (``ui/tool_run.py``, the adapters in ``ui/tool_catalog.py``) and retired the
windows; their labels, filters and the readable account of a selected row moved here unchanged.
The Credits and Comment frames tools' texts are in ``ui/credit_details.py`` (0.8.37: their
windows retired, with the ``CreditsDialog`` base the duplicate-copies and Plex-artist windows
shared).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

# -- Artist names -----------------------------------------------------------------------------

CLASS_LABELS: Final[Mapping[str, str]] = {
    "auto": "Auto (spelling only)",
    "featured": "Featured credit",
    "review": "Review (alias, typo, diacritics)",
    "needs_decision": "Needs a decision",
    "keep_separate": "Keep separate",
}
SOURCE_LABELS: Final[Mapping[str, str]] = {
    "user_override": "Your choice",
    "plex": "Plex",
    "musicbrainz": "MusicBrainz",
    "majority": "Most files",
}
# The class filter: (label, the audit's class or None for every class).
CLASS_FILTERS: Final[tuple[tuple[str, str | None], ...]] = (
    ("All identities", None),
    ("Auto (spelling only)", "auto"),
    ("Featured credits", "featured"),
    ("Review", "review"),
    ("Needs a decision", "needs_decision"),
    ("Keep separate", "keep_separate"),
)


def identity_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one identity: canonical spelling, sources, variants, Plex items."""

    alternatives = item.get("alternatives")
    lines = [
        f"{item.get('name')} ({item.get('identity_id')})",
        "Canonical: "
        + (repr(item.get("canonical")) if item.get("canonical") else "— (choose one)")
        + f" · source: {SOURCE_LABELS.get(str(item.get('canonical_source')), '—')}"
        + f" · status: {str(item.get('status', '')).replace('_', ' ')}",
    ]
    if isinstance(alternatives, Mapping) and alternatives:
        lines.append(
            "Sources: "
            + "; ".join(f"{name}: {value!r}" for name, value in alternatives.items() if value)
        )
    for message in item.get("status_messages") or []:
        if isinstance(message, Mapping):
            lines.append(f"  • {message.get('message')}")
    lines.append("")
    lines.append("Spellings in the library (files: artist / album artist):")
    for spelling in item.get("spellings") or []:
        if not isinstance(spelling, Mapping):
            continue
        marks = (" · canonical" if spelling.get("canonical") else "") + (
            " · look-alike stand-in" if spelling.get("lookalike") else ""
        )
        lines.append(
            f"  {spelling.get('value')!r}: {spelling.get('artist_files', 0)} / "
            f"{spelling.get('album_artist_files', 0)}{marks}"
        )
    variants = [variant for variant in item.get("variants") or [] if isinstance(variant, Mapping)]
    if variants:
        lines.append("")
        lines.append("Variants:")
        for variant in variants:
            target = variant.get("target")
            reasons = "; ".join(str(text) for text in variant.get("reason_messages") or [])
            files = variant.get("files")
            lines.append(
                f"  [{CLASS_LABELS.get(str(variant.get('class')), variant.get('class'))}] "
                f"{variant.get('field')} {variant.get('value')!r} "
                f"({files} {'file' if files == 1 else 'files'})"
                + (f" → {target!r}" if target else "")
                + (f" · {', '.join(variant.get('kinds') or [])}" if variant.get("kinds") else "")
                + (f" · {reasons}" if reasons else "")
                + (
                    f" · proof: {' '.join(str(part) for part in variant.get('proof') or [])}"
                    if variant.get("proof")
                    else ""
                )
            )
    plex = [entry for entry in item.get("plex_artists") or [] if isinstance(entry, Mapping)]
    if plex:
        lines.append("")
        lines.append("Plex artists:")
        for entry in plex:
            lines.append(
                f"  {entry.get('rating_key')} {entry.get('title')!r} · {entry.get('role')} · "
                f"{entry.get('guid') or 'no guid'}"
            )
    return "\n".join(lines)


def canonical_choices(item: Mapping[str, Any]) -> list[str]:
    """The spellings offered as an identity's canonical spelling (no look-alike stand-ins)."""

    choices: list[str] = []
    alternatives = item.get("alternatives")
    if item.get("canonical"):
        choices.append(str(item["canonical"]))
    if isinstance(alternatives, Mapping):
        choices.extend(str(value) for value in alternatives.values() if value)
    for spelling in item.get("spellings") or []:
        if isinstance(spelling, Mapping) and not spelling.get("lookalike"):
            choices.append(str(spelling.get("value")))
    return list(dict.fromkeys(choice for choice in choices if choice))


# -- Release IDs ------------------------------------------------------------------------------

RELEASE_STATUS_LABELS: Final[Mapping[str, str]] = {
    "ok": "Consistent",
    "set_release": "Write the chosen release",
    "remove_stale": "Remove the former release",
    "unverified": "Unverified former release",
    "changed_since_write": "Changed since the write",
    "unreadable": "Unreadable",
    "not_album_write": "Artist spelling only",
}
# What the audit lists by default: the files a repair can change (unverified ones need a choice).
RELEASE_REPAIR_STATUSES: Final[tuple[str, ...]] = ("set_release", "remove_stale", "unverified")
# The status filter: (label, the audit's statuses).
RELEASE_STATUS_FILTERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("Files to repair", RELEASE_REPAIR_STATUSES),
    ("Write the chosen release", ("set_release",)),
    ("Remove the former release", ("remove_stale",)),
    ("Unverified", ("unverified",)),
    ("Every written file", tuple(RELEASE_STATUS_LABELS)),
)


def release_changes_text(item: Mapping[str, Any]) -> str:
    """ "set Album Id, Release Group Id; remove Barcode, ASIN" from a planned repair."""

    planned = item.get("planned")
    changes = planned.get("changes") if isinstance(planned, Mapping) else None
    if not isinstance(changes, list) or not changes:
        return "none"
    written = [str(change.get("field")) for change in changes if change.get("action") == "set"]
    removed = [str(change.get("field")) for change in changes if change.get("action") == "remove"]
    parts = []
    if written:
        parts.append("set " + ", ".join(written))
    if removed:
        parts.append("remove " + ", ".join(removed))
    return "; ".join(parts)


def release_file_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one audited file: the write, the identifiers, the evidence."""

    write = item.get("write") if isinstance(item.get("write"), Mapping) else {}
    lines = [
        str(item.get("path")),
        f"Album {item.get('album')!r} · album artist {item.get('album_artist')!r} · status: "
        + RELEASE_STATUS_LABELS.get(str(item.get("status")), str(item.get("status"))),
        str(item.get("reason") or ""),
    ]
    if isinstance(write, Mapping) and write:
        lines.append(
            f"Written by operation {write.get('operation_id')} ({write.get('occurred_at')}) · "
            f"decision {write.get('decision_provider')} · candidate "
            f"{write.get('candidate_provider')} {write.get('candidate_album')!r}"
        )
    context = item.get("release_context")
    if isinstance(context, Mapping):
        lines.append(
            f"MusicBrainz release of the write: {context.get('release_id')} · release group "
            f"{context.get('release_group_id')} · recording {context.get('recording_id')}"
        )
    evidence = item.get("evidence")
    if isinstance(evidence, Mapping):
        lines.append(
            f"The file's release is {evidence.get('release_title')!r} "
            f"(evidence: {evidence.get('source')})"
        )
    if item.get("release_group_conflict"):
        lines.append("The file names another release group than the write chose.")
    if item.get("conflict_group"):
        lines.append(
            f"Release {item.get('conflict_group')} is on written files of different albums."
        )
    lines.append("")
    current = item.get("current") if isinstance(item.get("current"), Mapping) else {}
    planned = item.get("planned") if isinstance(item.get("planned"), Mapping) else {}
    written = planned.get("written") if isinstance(planned, Mapping) else None
    lines.append("Current identifiers:")
    for name, values in (current or {}).items():
        lines.append(f"  {name}: {', '.join(str(value) for value in values)}")
    if isinstance(written, Mapping):
        lines.append("After the repair:")
        for name, values in written.items():
            lines.append(f"  {name}: {', '.join(str(value) for value in values)}")
    return "\n".join(lines)


__all__ = [
    "CLASS_FILTERS",
    "CLASS_LABELS",
    "RELEASE_REPAIR_STATUSES",
    "RELEASE_STATUS_FILTERS",
    "RELEASE_STATUS_LABELS",
    "SOURCE_LABELS",
    "canonical_choices",
    "identity_details_text",
    "release_changes_text",
    "release_file_details_text",
]

"""The words of the Plex tools on the five-step page (0.8.37, part RD2: 6A stage 2).

Until 0.8.37 Tools > Plex > Plex artist items opened a window of its own
(``ui/plex_artists_dialog.py``, 0.7.62; the merge of duplicate items 0.7.63). The redesign
moved it onto the five-step tool page (``ui/tool_run.py``, its adapter in
``ui/tool_adapters_plex.py``) and the window retired; its labels and the readable account of an
artist item moved here unchanged, with real plurals ("1 track", "3 tracks").

An artist item disagrees with its tracks' tags when its title is another spelling of its artist
(the online agent's styling, Plex's ASCII punctuation), it holds another act's tracks, it holds
several acts, or two items stand for one artist. A repair sets the artist-name authority's
spelling as the title and locks it, removes an agent match that names another act and re-files
other acts' tracks by their tags; a merge folds an artist's duplicate items into its primary.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from beatneat.domain.plex_artist_repair import BLOCKER_MESSAGES, CLASS_MESSAGES
from beatneat.ui.credit_details import code_text
from beatneat.ui.tool_common import entries as _entries
from beatneat.ui.tool_common import mapping as _mapping

CLASS_LABELS: Final[Mapping[str, str]] = {
    "ok": "Agrees with the tags",
    "title_differs": "Title differs",
    "unrelated": "Another act's tracks",
    "mixed": "Several acts",
    "duplicate_items": "Duplicate items",
    "unknown_tracks": "No inventory tracks",
    "empty": "Empty",
    "repaired": "Repaired",
    "merged": "Merged",
}
RELATION_LABELS: Final[Mapping[str, str]] = {
    "exact": "canonical",
    "spelling": "another spelling",
    "inverted": "Last, First",
    "diacritics": "diacritics",
    "tag_spelling": "the tags' spelling",
    "featured": "featured credit",
    "alias": "MusicBrainz alias",
    "joint": "joint credit",
    "partial": "partial name",
    "tags_inverted": "tags 'Last, First'",
    "none": "another act",
}


def _tracks(count: object) -> str:
    number = int(count) if isinstance(count, int | float) and not isinstance(count, bool) else 0
    return f"{number:,} track" + ("" if number == 1 else "s")


def merge_text(item: Mapping[str, Any]) -> str | None:
    """The planned merge of a duplicate item in a few words (``None``: not part of one)."""

    merge = _mapping(item.get("merge"))
    if not merge:
        return None
    key = str(item.get("rating_key"))
    primary = str(merge.get("primary_rating_key") or "")
    if merge.get("mergeable"):
        if key == primary:
            count = len(merge.get("duplicate_rating_keys") or [])
            retitle = _mapping(merge.get("retitle"))
            return f"keep; merge {count} {'duplicate' if count == 1 else 'duplicates'} into it" + (
                f", title -> {retitle.get('title')}" if retitle else ""
            )
        if key in [str(value) for value in merge.get("duplicate_rating_keys") or []]:
            return f"merge into {primary}"
    refused = next(
        (entry for entry in _entries(merge.get("refused")) if str(entry.get("rating_key")) == key),
        None,
    )
    if refused is not None:
        return "not merged: " + code_text(refused.get("code"))
    codes = [str(entry.get("code")) for entry in _entries(merge.get("blockers"))]
    return "not merged: " + ", ".join(code_text(code) for code in codes) if codes else None


def plan_text(item: Mapping[str, Any]) -> str:
    """The planned repair (or merge), or why the item is not repaired, in a few words."""

    merged = merge_text(item) if item.get("class") == "duplicate_items" else None
    if merged is not None:
        return merged
    plan = _mapping(item.get("plan"))
    steps = _entries(plan.get("steps"))
    if plan.get("repairable"):
        words: list[str] = []
        for step in steps:
            if step.get("kind") == "unmatch":
                words.append("remove the agent match")
            elif step.get("kind") == "retitle":
                words.append(
                    f"title -> {step.get('title')}" + (" (locked)" if step.get("lock") else "")
                )
            elif step.get("kind") == "refile":
                words.append(f"re-file {_tracks(step.get('track_count'))} by their tags")
        return "; ".join(words)
    codes = [str(entry.get("code")) for entry in _entries(plan.get("blockers"))]
    return "not repaired: " + ", ".join(code_text(code) for code in codes) if codes else "-"


def item_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one artist item: its identities, the plan and the reasons."""

    item_class = str(item.get("class"))
    lines = [
        f"{item.get('title')} · rating key {item.get('rating_key')} · "
        f"{CLASS_LABELS.get(item_class, item_class)}",
        str(item.get("class_message") or CLASS_MESSAGES.get(item_class, "")),
        f"Agent match: {item.get('guid') or 'none'}"
        + (" (online agent)" if item.get("agent_matched") else " (local)"),
        f"Tracks: {item.get('track_count', 0)} ({item.get('unknown_track_count', 0)} not "
        "inventory files)",
        "",
        "Artists of its tracks (by their tags):",
    ]
    for group in _entries(item.get("identities")):
        relation = str(group.get("relation"))
        spellings = ", ".join(
            f"{entry.get('value')} ({entry.get('tracks')})"
            for entry in _entries(group.get("tag_spellings"))[:4]
        )
        lines.append(
            f"  {group.get('canonical') or group.get('key')} · {_tracks(group.get('track_count'))}"
            f" · the title is {RELATION_LABELS.get(relation, relation)}"
            + (f" · tags: {spellings}" if spellings else "")
        )
    others = _entries(item.get("other_items"))
    if others:
        lines.append(
            "Other Plex items for this artist: "
            + ", ".join(f"{other.get('title')} ({other.get('rating_key')})" for other in others)
        )
    plan = _mapping(item.get("plan"))
    lines.append("")
    if plan.get("repairable"):
        lines.append("Repair:")
        for step in _entries(plan.get("steps")):
            kind = step.get("kind")
            if kind == "unmatch":
                lines.append("  1. remove the online agent match (it names another act)")
            elif kind == "retitle":
                lines.append(
                    f"  set the title to {step.get('title')!r}"
                    + (
                        f", the sort title to {step.get('title_sort')!r}"
                        if step.get("title_sort")
                        else ""
                    )
                    + (", locked" if step.get("lock") else ", unlocked")
                )
            elif kind == "refile":
                lines.append(f"  re-file {_tracks(step.get('track_count'))} by their tags:")
                for track in _entries(step.get("tracks"))[:20]:
                    lines.append(
                        f"    {track.get('path')} -> {track.get('album_artist')} / "
                        f"{track.get('album')}"
                    )
    for entry in _entries(plan.get("blockers")):
        code = str(entry.get("code"))
        lines.append(f"Not repaired ({code_text(code)}): {BLOCKER_MESSAGES.get(code, '')}")
    for note in plan.get("notes") or []:
        lines.append(f"Note: {note}")
    for entry in _entries(plan.get("skipped_tracks")):
        lines.append(f"Skipped: {entry.get('path')} ({code_text(entry.get('reason'))})")
    lines.extend(_merge_lines(item))
    if item.get("next_action") and not plan.get("repairable"):
        lines.append(f"Next: {item.get('next_action')}")
    return "\n".join(lines)


def _merge_lines(item: Mapping[str, Any]) -> list[str]:
    merge = _mapping(item.get("merge"))
    if not merge:
        return []
    lines = ["", f"Merge of the artist {merge.get('canonical') or merge.get('identity_id')}:"]
    source = merge.get("canonical_source")
    if source == "agent_matched_item":
        # 0.7.65: no artist-name decision; the only agent-matched item's title is the spelling.
        lines.append("  spelling: the only agent-matched item's title (the Plex name)")
    elif source == "musicbrainz_name":
        # 0.7.68: two or more agent matches; the title that is the artist's MusicBrainz name.
        lines.append(
            "  spelling: the agent-matched item whose title is the artist's MusicBrainz name "
            "(several agent matches; MusicBrainz spelling)"
        )
    elif source == "most_tracks":
        lines.append(
            "  spelling: the agent-matched item holding the most of the artist's tracks "
            "(several agent matches; spelling of the item with more tracks)"
        )
    review = _mapping(merge.get("spelling_review"))
    if review:
        lines.append(
            f"  spelling left for review ({code_text(review.get('code'))}): {review.get('message')}"
        )
    if merge.get("mergeable"):
        lines.append(
            f"  primary {merge.get('primary_rating_key')} ({merge.get('primary_reason_text')}); "
            "merged into it: "
            + ", ".join(str(key) for key in merge.get("duplicate_rating_keys") or [])
        )
        retitle = _mapping(merge.get("retitle"))
        if retitle:
            lines.append(
                f"  then the title is set to {retitle.get('title')!r}"
                + (", locked" if retitle.get("lock") else "")
            )
    for entry in _entries(merge.get("blockers")):
        lines.append(f"  Not merged ({code_text(entry.get('code'))}): {entry.get('message')}")
    for entry in _entries(merge.get("refused")):
        lines.append(
            f"  {entry.get('title')} ({entry.get('rating_key')}) stays: "
            f"{code_text(entry.get('code'))}"
        )
    for note in merge.get("notes") or []:
        lines.append(f"  Note: {note}")
    return lines


# -- Duplicate albums (0.7.44; 0.8.37: on the five-step page) ----------------------------------

ALBUM_CAUSE_LABELS: Final[Mapping[str, str]] = {
    "album_artist_tag_differs": "Album artist tag differs",
    "title_spelling_differs": "Title spelling differs",
    "disc_suffix_differs": "Disc suffix (CD1, Disc 2)",
    "edition_differs": "Edition words differ",
    "year_differs": "Year differs",
    "year_missing": "Year missing on some",
    "same_agent_match_folders_only": "Same Plex match, other folders",
    "folders_only_no_agent_match": "Other folders, no Plex match",
    "no_visible_difference": "No visible difference",
}
ALBUM_REASON_LABELS: Final[Mapping[str, str]] = {
    "placeholder_title": "no album title",
    "different_agent_releases": "different Plex releases",
    "album_artist_conflict": "different album artists",
    "edition_conflict": "different editions",
    "release_group_conflict": "different MusicBrainz release groups",
    "year_conflict_unproven": "years differ, unproven",
    "various_artists_unproven": "Various Artists title only",
    "too_many_containers": "too many albums",
    "container_unreadable": "an album could not be read",
}
ALBUM_OUTCOME_LABELS: Final[Mapping[str, str]] = {
    "verified": "merged and verified",
    "unverified": "merged, not verified (see the journal)",
    "failed": "Plex refused the merge",
}


def _tracks_or_unknown(count: object) -> str:
    return "? tracks" if count is None or count == "" else _tracks(count)


def _files(count: object) -> str:
    number = int(count) if isinstance(count, int | float) and not isinstance(count, bool) else 0
    return f"{number:,} file" + ("" if number == 1 else "s")


def proposal_text(item: Mapping[str, Any]) -> str:
    """ "Merge into 36895" or "Keep separate: different Plex releases"."""

    if item.get("status") == "merged":
        return f"Merged in Plex into {item.get('primary_rating_key')}"
    if item.get("status") == "consolidate":
        duplicates = item.get("duplicate_rating_keys") or []
        return f"Merge {len(duplicates)} into {item.get('primary_rating_key')}"
    reasons = [
        ALBUM_REASON_LABELS.get(str(code), str(code))
        for code in item.get("keep_separate_reasons") or []
    ]
    return "Keep separate: " + (", ".join(reasons) or "unknown")


def album_group_details_text(item: Mapping[str, Any]) -> str:
    """A readable account of one group: containers, folders, reasons and tag disagreements."""

    artist = item.get("artist") if isinstance(item.get("artist"), Mapping) else {}
    lines = [
        f"{artist.get('title') if isinstance(artist, Mapping) else '?'} — {item.get('title')}",
        f"Group {item.get('group_id')} · cause: "
        + ", ".join(
            ALBUM_CAUSE_LABELS.get(str(cause), str(cause)) for cause in item.get("causes", [])
        )
        + f" · Plex match: {str(item.get('agent_identity', '')).replace('_', ' ')}",
        proposal_text(item),
    ]
    for message in item.get("keep_separate_messages") or []:
        if isinstance(message, Mapping):
            lines.append(f"  • {message.get('message')}")
    lines.append("")
    for container in item.get("containers") or []:
        if not isinstance(container, Mapping):
            continue
        role = container.get("role")
        marker = " (primary)" if role == "primary" else " (duplicate)" if role else ""
        formats = container.get("formats")
        format_text = (
            ", ".join(f"{count} {name}" for name, count in formats.items())
            if isinstance(formats, Mapping)
            else ""
        )
        lines.append(
            f"Album {container.get('rating_key')}{marker}: {container.get('title')!r} · year "
            f"{container.get('year') or '—'} · {_tracks_or_unknown(container.get('track_count'))}"
            + (f" · {format_text}" if format_text else "")
            + f" · {container.get('guid') or 'no guid'}"
        )
        for folder in container.get("folders") or []:
            lines.append(f"    {folder}")
        if container.get("error"):
            lines.append(f"    could not be read: {container.get('error')}")
    disagreements = item.get("tag_disagreements")
    if isinstance(disagreements, Mapping):
        fields = disagreements.get("fields")
        if isinstance(fields, Mapping) and fields:
            lines.append("")
            lines.append(
                "Tags that differ among the files (a later tag write would set the target):"
            )
            for name, field in fields.items():
                if not isinstance(field, Mapping):
                    continue
                values = ", ".join(
                    f"{value.get('value')!r} ({value.get('count')})"
                    for value in field.get("values", [])[:6]
                    if isinstance(value, Mapping)
                )
                lines.append(
                    f"  {name}: {values}"
                    + (f", missing ({field.get('missing')})" if field.get("missing") else "")
                    + f" → target {field.get('target')!r} ({_files(field.get('files_to_change'))})"
                )
    return "\n".join(lines)


__all__ = [
    "ALBUM_CAUSE_LABELS",
    "ALBUM_OUTCOME_LABELS",
    "ALBUM_REASON_LABELS",
    "CLASS_LABELS",
    "RELATION_LABELS",
    "album_group_details_text",
    "item_details_text",
    "merge_text",
    "plan_text",
    "proposal_text",
]

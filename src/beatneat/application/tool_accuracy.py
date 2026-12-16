"""How often the tool alone would have been right (0.7.96, part C: A4).

The reviewers' ``tool_lead_right`` (46.1 % over a measured set of reviewed rows) compares research's
lead candidate with their choice, not what Full Auto would have written. ``library.full_auto.plan``
(the database rehearsal, 0.7.82) run over a group **before** review says what Full Auto would
write; after review ``library.tranche.accuracy`` compares that plan with the tranche's reviewed
decisions, row by row, in the categories of that measurement, so the result compares directly
with the 46.1 % baseline.

Pure: the plan items and the decisions come in as documents.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, Final

# The baseline: eligible non-cover-only reviewed rows whose lead the reviewers kept.
BASELINE: Final = {
    "tool_lead_right": 2_853,
    "eligible": 6_189,
    "share": 0.461,
    "source": "reviewed rows of a measured library (research's lead, not the plan)",
}
CATEGORIES: Final = (
    "no_candidate",
    "unknown_choice",
    "album_spelling",
    "album_artist",
    "credit_spelling",
    "date_year",
    "date_precision",
    "track_numbers_or_release",
    "same_album_other_release",
    "edition_release_title",
    "va_original_or_soundtrack",
    "compilation_as_album",
    "other_act_or_credit",
    "single_vs_album",
    "wrong_version",
    "other_album",
)
# Decision-level disagreements (the analysis counted only eligible rows; these say why a keep or
# a hold differed from the plan).
DECISION_CATEGORIES: Final = (
    "plan_wrote_reviewer_kept",
    "plan_wrote_reviewer_held",
    "plan_held_reviewer_wrote",
    "plan_held_reviewer_kept",
    "plan_kept_reviewer_wrote",
    "plan_kept_reviewer_held",
)
_COMPILATION: Final = re.compile(
    r"\b(hits?|best of|greatest|collection|anthology|essential|gold|platinum|now that'?s|now \d|"
    r"billboard|top \d+|hot 100|singles|classics?|ultimate|definitive|very best|number ones|"
    r"#1'?s|retrospective|compilation|the \d{4}s|jukebox|oldies|years|memories|love songs|"
    r"ballads|party|club|dance mix|mix usa|radio|power|legends|masters|treasury|time ?life|"
    r"ronco|k-tel|vol\.?|volume)\b",
    re.IGNORECASE,
)
_EDITION: Final = re.compile(
    r"\s*[\(\[][^\)\]]*(edition|remaster|deluxe|expanded|anniversary|version|reissue|bonus|mono|"
    r"stereo|special|legacy|collector)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
NOTE_TAGS: Final = (
    (
        "prior_decision",
        r"as decided for|written twin|approved twin|as an earlier lane|as its twin|earlier lane|"
        r"library cop(y|ies)",
    ),
    ("owner_ruling", r"ruling|owner answer|owner ruling"),
    ("fingerprint", r"fingerprint"),
    (
        "edit_version",
        r"radio edit|single version|\bedit\b|7\" version|long version|extended|remix|\bmix\b",
    ),
    ("live_rerecord", r"\blive\b|re-record|rerecord|acoustic"),
    ("soundtrack", r"soundtrack|original cast|motion picture|\bost\b"),
    ("single", r"\bsingle\b"),
    ("compilation", r"compilation|hits collection|greatest hits|best of"),
    (
        "track_numbers",
        r"track \d+|track number|tracks? \d+ of|original[- ]edition|reissue numbering|bonus",
    ),
    (
        "spelling",
        r"spell|punctuation|as the library|apostrophe|library-majority|library majority",
    ),
    ("date", r"placeholder|1970|first release date|release date|dated|date "),
    (
        "musicbrainz_missing",
        r"musicbrainz has (only|no)|not on musicbrainz|no musicbrainz|musicbrainz lacks|"
        r"missing from musicbrainz|discogs",
    ),
    (
        "other_act",
        r"another act|other act|wrong act|different act|research named another|homonym|"
        r"same-named",
    ),
)
_WRITING_DECISIONS: Final = frozenset({"automatic", "candidate", "values"})


def fold(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.casefold().replace("&", " and "))


def _fold_edition(value: object) -> str:
    return fold(_EDITION.sub("", str(value or "")))


def _year(value: object) -> str | None:
    match = re.match(r"(\d{4})", str(value or ""))
    return match.group(1) if match else None


def note_tags(note: str | None) -> list[str]:
    return [tag for tag, pattern in NOTE_TAGS if re.search(pattern, note or "", re.IGNORECASE)]


def plan_lead(item: Mapping[str, Any]) -> dict[str, Any]:
    """What a plan item says Full Auto would do: its route, and the lead it would write (the
    candidate's artist, album and date, the planned album artist and track number)."""

    raw_candidate = item.get("candidate")
    candidate: Mapping[str, Any] | None = (
        raw_candidate if isinstance(raw_candidate, Mapping) else None
    )
    raw_fields = item.get("fields")
    fields: Mapping[str, Any] = raw_fields if isinstance(raw_fields, Mapping) else {}
    raw_planned = fields.get("write")
    planned: Mapping[str, Any] = raw_planned if isinstance(raw_planned, Mapping) else {}

    def value(name: str) -> object:
        entry = planned.get(name)
        if isinstance(entry, Mapping) and "planned" in entry:
            return entry.get("planned")
        return None if candidate is None else candidate.get(name)

    route = str(item.get("route") or "")
    raw_release = None if candidate is None else candidate.get("release")
    release: Mapping[str, Any] = raw_release if isinstance(raw_release, Mapping) else {}
    return {
        "route": route,
        "expected_outcome": item.get("expected_outcome"),
        "candidate_id": None if candidate is None else candidate.get("id"),
        "release_id": release.get("provider_release_id"),
        "artist": value("artist"),
        "album": value("album"),
        "date": value("date"),
        "album_artist": item.get("album_artist") or value("album_artist"),
        # A held row (route hold, write_refused, source_health) writes nothing; a settled row
        # (verified as it is) keeps its tags; any other with planned field writes writes.
        "holds": item.get("hold") is not None,
        "writes": bool(planned) and item.get("hold") is None and item.get("settle") is None,
    }


def categorise(
    lead: Mapping[str, Any], chosen: Mapping[str, Any], note: str | None
) -> tuple[str, list[str]]:
    """``overrides.py``'s category of a row whose written values differ from the lead."""

    tags = note_tags(note)
    if not lead.get("candidate_id"):
        return "no_candidate", tags
    lead_artist, lead_album, lead_date = lead.get("artist"), lead.get("album"), lead.get("date")
    album, date, album_artist = chosen.get("album"), chosen.get("date"), chosen.get("album_artist")
    if album is None:
        return "unknown_choice", tags
    if fold(lead_album) == fold(album):
        if str(lead_album) != str(album):
            return "album_spelling", tags
        if (
            album_artist
            and fold(album_artist) != fold(lead_artist)
            and fold(album_artist) not in fold(lead_artist)
            and fold(lead_artist) not in fold(album_artist)
        ):
            return "album_artist", tags
        if album_artist and fold(album_artist) == fold(lead_artist) and album_artist != lead_artist:
            return "credit_spelling", tags
        if _year(lead_date) != _year(date):
            return "date_year", tags
        if str(lead_date or "") != str(date or ""):
            return "date_precision", tags
        if chosen.get("track_number") is not None:
            return "track_numbers_or_release", tags
        return "same_album_other_release", tags
    if _fold_edition(lead_album) == _fold_edition(album):
        return "edition_release_title", tags
    if fold(album_artist) == "variousartists":
        return "va_original_or_soundtrack", tags
    if _COMPILATION.search(str(lead_album or "")) and not _COMPILATION.search(str(album or "")):
        return "compilation_as_album", tags
    if (
        album_artist
        and fold(album_artist) != fold(lead_artist)
        and fold(album_artist) not in fold(lead_artist)
        and fold(lead_artist) not in fold(album_artist)
    ):
        return "other_act_or_credit", tags
    if "single" in tags:
        return "single_vs_album", tags
    if "live_rerecord" in tags or "edit_version" in tags:
        return "wrong_version", tags
    return "other_album", tags


def agrees(lead: Mapping[str, Any], chosen: Mapping[str, Any]) -> bool:
    """Whether the reviewer wrote what the plan would have: the same release, or the same
    album (spelled the same), album artist and date."""

    if chosen.get("release_id") and chosen.get("release_id") == lead.get("release_id"):
        return True
    return (
        chosen.get("album") is not None
        and str(chosen.get("album")) == str(lead.get("album"))
        and str(chosen.get("date") or "") == str(lead.get("date") or "")
        and (
            not chosen.get("album_artist")
            or fold(chosen.get("album_artist")) == fold(lead.get("album_artist") or "")
            or fold(chosen.get("album_artist")) == fold(lead.get("artist") or "")
        )
    )


def compare(
    rows: Sequence[Mapping[str, Any]],
    *,
    item_limit: int = 200,
) -> dict[str, Any]:
    """Each row: ``{index, path, decision, cover_only, note, chosen, plan}`` (``plan`` a plan
    item or None). Returns the tool-alone share, the categories and the bounded items."""

    categories: Counter[str] = Counter()
    decisions: Counter[str] = Counter()
    tag_counts: Counter[str] = Counter()
    eligible = right = unmatched = 0
    agreed_decisions = 0
    items: list[dict[str, Any]] = []
    for row in rows:
        plan = row.get("plan")
        if not isinstance(plan, Mapping):
            unmatched += 1
            continue
        lead = plan_lead(plan)
        decision = str(row.get("decision"))
        chosen = dict(row.get("chosen") or {})
        category: str | None = None
        tags: list[str] = []
        if decision in _WRITING_DECISIONS:
            if row.get("cover_only"):
                decisions["cover_only"] += 1
                continue
            eligible += 1
            if lead["holds"]:
                category = "plan_held_reviewer_wrote"
            elif decision == "automatic" or agrees(lead, chosen):
                right += 1
            elif not lead["writes"] and lead.get("candidate_id") is None:
                category, tags = "no_candidate", note_tags(row.get("note"))
            elif not lead["writes"]:
                category = "plan_kept_reviewer_wrote"
            else:
                category, tags = categorise(lead, chosen, row.get("note"))
        elif decision == "keep":
            category = (
                "plan_held_reviewer_kept"
                if lead["holds"]
                else "plan_wrote_reviewer_kept"
                if lead["writes"]
                else None
            )
        elif decision == "hold":
            category = (
                None
                if lead["holds"]
                else "plan_wrote_reviewer_held"
                if lead["writes"]
                else "plan_kept_reviewer_held"
            )
        decisions[decision] += 1
        if category is None:
            agreed_decisions += 1
            continue
        categories[category] += 1
        tag_counts.update(f"{category}:{tag}" for tag in tags)
        if len(items) < item_limit:
            items.append(
                {
                    "index": row.get("index"),
                    "path": row.get("path"),
                    "decision": decision,
                    "category": category,
                    "tags": tags,
                    "plan": {
                        key: lead.get(key)
                        for key in ("route", "artist", "album", "date", "album_artist")
                    },
                    "chosen": {
                        key: chosen.get(key)
                        for key in ("album_artist", "album", "date", "release_id")
                        if chosen.get(key) is not None
                    },
                    "note": str(row.get("note") or "")[:300],
                }
            )
    compared = sum(decisions.values())
    return {
        "compared_count": compared,
        "unmatched_count": unmatched,
        "eligible_count": eligible,
        "tool_alone_right_count": right,
        "tool_alone_share": round(right / eligible, 4) if eligible else None,
        "decisions_agreed_count": agreed_decisions,
        "by_decision": dict(sorted(decisions.items())),
        "categories": {
            name: categories[name]
            for name in (*CATEGORIES, *DECISION_CATEGORIES)
            if categories[name]
        },
        "note_tags": dict(tag_counts.most_common(60)),
        "items": items,
        "baseline": BASELINE,
    }

"""Research markers by the rule's name, as every client reads them (0.8.37, part LE).

Research appends markers to a candidate's evidence sentence (``query_summary``): fixed phrases of
``application/release_policy`` that later research and the audits search for, so the stored text
never changes (no migration). A few markers were written with the internal code of the rule they
follow ("... the LP leads (ruling cw) v1", "album artist by ruling bw v1") or name a rule by the
date it was decided ("for a ruling of 2026-11-01"). No client reads a rule code.
:func:`plain_summary` swaps each such marker for the same words with the rule's name
(``domain/curation_rule_names.RULE_NAMES``) wherever a client reads the evidence sentence: the
candidates (``review.candidates.list``, ``review.dossier.get``), the Review queue's ``reason``
(``review.queue.list``), ``review.why.get``'s text and the desktop's Why this proposal.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import cache
from typing import Final

from beatneat.application import release_policy
from beatneat.application.rule_conflicts import RULE_CONFLICT_MARKER
from beatneat.domain.curation_rule_names import RULE_NAMES

# A marker with a rule code in it: "(ruling cw)", "by ruling bw", "a ruling of 2026-11-01" or "a
# ruling names" (the rule a setting names).
_CODED: Final = re.compile(r"\bruling\b")
_PARENTHESIZED: Final = re.compile(r"\(ruling ([a-d]?[a-z])\)")
_BY_RULING: Final = re.compile(r"\bby ruling ([a-d]?[a-z])\b")
_DATED: Final = re.compile(r"\ba ruling of \d{4}-\d{2}-\d{2}\b")
_FINDINGS: Final = {
    "duration_mismatch": "Length mismatch",
    "twin_conflict": "Conflicting duplicate copy",
    "identity_conflict_fingerprint": "Fingerprint identifies a different recording",
    "identity_risk_fingerprint": "Fingerprint match needs review",
    "track_position_ambiguous": "Track position is unclear",
}
_FINDING_PREFIX: Final = re.compile(r"\b(" + "|".join(_FINDINGS) + r")(?=:)")
_FINDING_SUFFIX: Final = re.compile(r" \((?:" + "|".join(_FINDINGS) + r")\)")
# These exact annotations were written in saved candidate sentences before they used labels.
_SETTINGS_ANNOTATIONS: Final = {
    "identity_fingerprint_conflict = hold_for_listen": "Fingerprint names another act",
    "stereo_rerecording_signal": "Stereo re-recordings",
    "album_choice_near_match_mix = review": "Soundtrack mix close to the album version",
    "album_choice_library_fingerprint_holds = report": "Unresolved rows against library copies",
    "album_choice_library_fingerprint_holds = settle": "Unresolved rows against library copies",
    "album_choice_machine_renamed_file_name = tags_and_folder": "Machine-renamed file name",
    "album_choice_length_fingerprint_identity = length_and_fingerprint": (
        "Length and fingerprint over tags"
    ),
    "duration_mismatch_hold = hold_for_listen": "Damaged or joined file (length mismatch)",
    "album_choice_fingerprint_edit": "Fingerprint-confirmed edit",
    "album_choice_independent_debut = major_label_album": "Independent debut replaced later",
    "album_choice_remaster_outtake_date = edition_date": "Outtake on a remaster",
    "album_choice_demo_album = not_album": "Act's own demo album",
}
_SETTINGS_SUFFIX: Final = re.compile(
    r" \((" + "|".join(map(re.escape, _SETTINGS_ANNOTATIONS)) + r")\)"
)


def _name(code: str) -> str:
    return RULE_NAMES.get(f"({code})", "an album-choice rule")


def plain_marker(marker: str) -> str:
    """One marker's words with the rule's name instead of its code ("(ruling cw)" becomes
    "(rule: Long version on an LP and a 12-inch)")."""

    text = _PARENTHESIZED.sub(lambda match: f"(rule: {_name(match.group(1))})", marker)
    text = _BY_RULING.sub(lambda match: f"by the rule {_name(match.group(1))}", text)
    text = _DATED.sub("an album-choice rule", text)
    return text.replace("a ruling names", "a rule names")


@cache
def plain_markers() -> Mapping[str, str]:
    """Every ``release_policy`` marker written with a rule code, and its plain words."""

    found: dict[str, str] = {}
    for name, value in vars(release_policy).items():
        if not name.endswith("_MARKER") or not isinstance(value, str):
            continue
        if _CODED.search(value):
            found[value] = plain_marker(value)
    # The longest first, so a marker inside another one is never cut in two.
    return dict(sorted(found.items(), key=lambda item: -len(item[0])))


def plain_summary(text: str | None) -> str | None:
    """Translate old marker and setting annotations in an evidence sentence for display."""

    if not text:
        return text
    if "ruling" in text:
        for marker, plain in plain_markers().items():
            if marker in text:
                text = text.replace(marker, plain)
    text = text.replace(
        RULE_CONFLICT_MARKER, "two rules disagreed and the rule order decided which one applied"
    )
    text = _FINDING_SUFFIX.sub("", text)
    text = _SETTINGS_SUFFIX.sub(
        lambda match: f" (setting: {_SETTINGS_ANNOTATIONS[match[1]]})", text
    )
    return _FINDING_PREFIX.sub(lambda match: _FINDINGS[match[1]], text)


__all__ = ["plain_marker", "plain_markers", "plain_summary"]

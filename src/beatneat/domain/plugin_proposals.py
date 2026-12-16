"""What a plugin may propose into Review, checked before anything is stored (plugins that propose).

A plugin's output arrives as JSON frames. A tag proposal names one track of the run by its
opaque reference, the granted fields it would change, a reason of at most 500 characters and up
to 10 evidence items. :func:`proposal_from_document` reads one strictly and :func:`check_proposal`
applies the grants: only granted fields that the contribution declares, values within their
limits, texts in plain words, links only on declared and granted hosts. A refused proposal is
journaled with its reason and never shown.

Everything here is pure.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

from beatneat.domain.plugin_manifest import (
    PROPOSABLE_FIELDS,
    PluginManifestError,
    shown_text,
)

MAX_REASON_LENGTH: Final = 500
MAX_EVIDENCE_ITEMS: Final = 10
MAX_EVIDENCE_SUMMARY_LENGTH: Final = 300
MAX_TAG_VALUE_LENGTH: Final = 500
MAX_URL_LENGTH: Final = 2_000
MAX_TRACK_REFERENCE_LENGTH: Final = 16
_TRACK_REFERENCE: Final = re.compile(r"^t[1-9][0-9]{0,8}$")
_DATE: Final = re.compile(r"^\d{4}(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$")
_NUMBER_FIELDS: Final = frozenset({"track", "disc"})
_NUMBER_LIMITS: Final = {"track": 999, "disc": 99}


class PluginProposalRefused(ValueError):
    """A plugin output this host refuses, with the reason the journal records."""


@dataclass(frozen=True, slots=True)
class PluginEvidence:
    """One evidence item a plugin attaches: shown labelled with the plugin, never scored."""

    supports: bool
    weight: float
    summary: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class PluginProposal:
    """One checked tag proposal for one track of a run."""

    track: str
    fields: Mapping[str, str | int]
    reason: str
    evidence: tuple[PluginEvidence, ...] = ()


def proposal_from_document(document: object) -> PluginProposal:
    """A proposal frame's body, read strictly (unknown keys, wrong types refused)."""

    if not isinstance(document, Mapping):
        raise PluginProposalRefused("A proposal is an object.")
    # Refusals never repeat what the plugin sent: the journal records the host's words only.
    if any(key not in {"track", "fields", "reason", "evidence"} for key in document):
        raise PluginProposalRefused("A proposal holds entries this version does not read.")
    track = document.get("track")
    if (
        not isinstance(track, str)
        or len(track) > MAX_TRACK_REFERENCE_LENGTH
        or _TRACK_REFERENCE.fullmatch(track) is None
    ):
        raise PluginProposalRefused(
            "A proposal names its track by the run's reference, such as t12."
        )
    fields = document.get("fields")
    if not isinstance(fields, Mapping) or not fields:
        raise PluginProposalRefused("A proposal names at least one field and its value.")
    reason = document.get("reason")
    evidence_documents = document.get("evidence", [])
    if not isinstance(evidence_documents, list) or len(evidence_documents) > MAX_EVIDENCE_ITEMS:
        raise PluginProposalRefused("A proposal carries at most 10 evidence items.")
    evidence = tuple(_evidence(item) for item in evidence_documents)
    return PluginProposal(
        track=track,
        fields={str(key): value for key, value in fields.items()},
        reason=reason if isinstance(reason, str) else "",
        evidence=evidence,
    )


def _evidence(document: object) -> PluginEvidence:
    if not isinstance(document, Mapping):
        raise PluginProposalRefused("An evidence item is an object.")
    if any(key not in {"supports", "weight", "summary", "url"} for key in document):
        raise PluginProposalRefused("An evidence item holds entries this version does not read.")
    supports = document.get("supports")
    weight = document.get("weight")
    summary = document.get("summary")
    url = document.get("url")
    if not isinstance(supports, bool):
        raise PluginProposalRefused("An evidence item says whether it supports, true or false.")
    if (
        isinstance(weight, bool)
        or not isinstance(weight, int | float)
        or not math.isfinite(float(weight))
        or not 0.0 <= float(weight) <= 1.0
    ):
        raise PluginProposalRefused("An evidence item's weight is a number from 0 to 1.")
    if url is not None and not isinstance(url, str):
        raise PluginProposalRefused("An evidence item's link is text.")
    return PluginEvidence(
        supports=supports,
        weight=float(weight),
        summary=summary if isinstance(summary, str) else "",
        url=url,
    )


def check_proposal(
    proposal: PluginProposal,
    *,
    allowed_fields: Collection[str],
    hosts: Collection[str],
    current: Mapping[str, object] | None = None,
) -> PluginProposal:
    """``proposal`` with its values checked against the grants, or :class:`PluginProposalRefused`.

    ``allowed_fields``: the granted fields the contribution declares; ``hosts``: the declared
    and granted network hosts a link may name; ``current``: the track's current values (a
    proposal that changes nothing is refused)."""

    if any(name not in PROPOSABLE_FIELDS for name in proposal.fields):
        raise PluginProposalRefused("A proposal names fields Review does not show.")
    outside = sorted(name for name in proposal.fields if name not in allowed_fields)
    if outside:
        raise PluginProposalRefused(
            f"A proposal names fields outside its grants: {', '.join(outside)}."
        )
    values: dict[str, str | int] = {}
    for name in PROPOSABLE_FIELDS:
        if name in proposal.fields:
            values[name] = _value(name, proposal.fields[name])
    try:
        reason = shown_text(proposal.reason, "A proposal's reason", MAX_REASON_LENGTH)
        evidence = tuple(
            PluginEvidence(
                supports=item.supports,
                weight=item.weight,
                summary=shown_text(
                    item.summary, "An evidence summary", MAX_EVIDENCE_SUMMARY_LENGTH
                ),
                url=_link(item.url, hosts),
            )
            for item in proposal.evidence
        )
    except PluginManifestError as exc:
        raise PluginProposalRefused(str(exc)) from exc
    if current is not None and all(
        _same(value, current.get(name)) for name, value in values.items()
    ):
        raise PluginProposalRefused("A proposal changes nothing the track holds now.")
    return PluginProposal(proposal.track, values, reason, evidence)


def _value(name: str, value: object) -> str | int:
    if name in _NUMBER_FIELDS:
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= _NUMBER_LIMITS[name]
        ):
            raise PluginProposalRefused(
                f"A proposed {PROPOSABLE_FIELDS[name].lower()} is a whole number from 1 to "
                f"{_NUMBER_LIMITS[name]}."
            )
        return value
    if not isinstance(value, str):
        raise PluginProposalRefused(f"A proposed {PROPOSABLE_FIELDS[name].lower()} is text.")
    text = unicodedata.normalize("NFC", value).strip()
    if not text or len(text) > MAX_TAG_VALUE_LENGTH:
        raise PluginProposalRefused(
            f"A proposed {PROPOSABLE_FIELDS[name].lower()} is between 1 and 500 characters."
        )
    if any(unicodedata.category(character) in {"Cc", "Cf", "Cs", "Co"} for character in text):
        raise PluginProposalRefused(
            f"A proposed {PROPOSABLE_FIELDS[name].lower()} holds control characters."
        )
    if name == "date" and _DATE.fullmatch(text) is None:
        raise PluginProposalRefused("A proposed date is a year, a year and month, or a full date.")
    return text


def _link(url: str | None, hosts: Collection[str]) -> str | None:
    if url is None:
        return None
    if len(url) > MAX_URL_LENGTH or any(character.isspace() for character in url):
        raise PluginProposalRefused("An evidence link is too long or holds spaces.")
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    if parts.scheme != "https" or not host or parts.username or parts.password or parts.port:
        raise PluginProposalRefused("An evidence link is an https:// address without a port.")
    if host not in {item.casefold() for item in hosts}:
        raise PluginProposalRefused("An evidence link names a host the plugin may not reach.")
    return url


def _same(value: str | int, current: object) -> bool:
    if isinstance(value, int):
        return isinstance(current, int) and not isinstance(current, bool) and current == value
    return isinstance(current, str) and current.strip() == value


def proposal_document(proposal: PluginProposal) -> dict[str, Any]:
    """A checked proposal as the journal and the operations report it (never shown in Review
    when refused)."""

    return {
        "track": proposal.track,
        "fields": dict(proposal.fields),
        "reason": proposal.reason,
        "evidence": [
            {
                "supports": item.supports,
                "weight": item.weight,
                "summary": item.summary,
                **({"url": item.url} if item.url else {}),
            }
            for item in proposal.evidence
        ],
    }


__all__ = [
    "MAX_EVIDENCE_ITEMS",
    "MAX_REASON_LENGTH",
    "PluginEvidence",
    "PluginProposal",
    "PluginProposalRefused",
    "check_proposal",
    "proposal_document",
    "proposal_from_document",
]

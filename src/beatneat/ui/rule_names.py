"""Name curation rules by their setting label wherever the desktop shows them.

Each curation rule has an internal identifier: a rule code such as ``(cf)`` (``RULE_CODES``) or a
short name such as ``A8`` (``application/rule_conflicts.RULES``). The identifiers stay inside the
code; since 0.8.36 the API, the MCP tools and newly written evidence name a rule by its name
(``domain/curation_rule_names.RULE_NAMES``, equal to :func:`rule_label` without its quotation
marks). A person reading the desktop sees the rule's Settings label in quotation marks ("Song only
on a foreign edition"). This module names the rules of the rule-conflict row of Settings and its
tooltip, and translates evidence text: the codes of evidence stored before 0.8.36 and the plain
names of evidence written since.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from functools import cache

from beatneat import APP_NAME, DATA_FOLDER_NAME
from beatneat.application.rule_conflicts import RULE_NAMES, RULES, RuleConflict, unresolvable
from beatneat.domain.identification import EvidenceItem
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details.rule_codes import RULE_CODES

# A lettered rule code in running text: "(v)", "(cf)", never directly after a letter or "(" (the
# plural "file(s)" and "((ce)" stay as they are).
_CODE = re.compile(r"(?<![A-Za-z(])\([a-d]?[a-z]\)")
# The rule_conflict evidence summary (application/rule_conflicts.rule_conflict_evidence): the rules
# by code before 0.8.36 ("Rules (ce), (v), (ch) disagreed; (ch) won ..."), by name since ("Rules
# Song only on a foreign edition, Longer take and Ruled edition with another recording
# disagreed; Ruled edition with another recording won ...").
_CONFLICT = re.compile(r"^Rules (?P<rules>.+?) disagreed; (?P<winner>.+?) won by precedence: ")
_UNKNOWN = "another rule"


def display_evidence(item: EvidenceItem) -> EvidenceItem:
    """Keep retained and third-party evidence intact. Translate only our three old labels."""
    for suffix in (" rules", " audio", " transaction history"):
        if item.source == DATA_FOLDER_NAME + suffix:
            return replace(item, source=APP_NAME + suffix)
    return item


@cache
def _settings_by_code() -> dict[str, str]:
    by_code: dict[str, str] = {}
    for field, code in RULE_CODES.items():
        by_code.setdefault(code, field)
    for ruling, rule in RULES.items():
        by_code.setdefault(ruling, rule.setting)
    return by_code


@cache
def _identifiers_by_name() -> dict[str, str]:
    """A rule's identifier by its name (the first identifier of a name two share)."""

    by_name: dict[str, str] = {}
    for identifier, name in RULE_NAMES.items():
        by_name.setdefault(name, identifier)
    return by_name


@cache
def _names_longest_first() -> tuple[str, ...]:
    return tuple(sorted(_identifiers_by_name(), key=len, reverse=True))


def rule_setting(ruling: str) -> str | None:
    """The setting key of one rule identifier ("(cf)", "A8", "Plex name") or name ("B-side first
    on a bonus disc"), or ``None``."""

    for identifier in (ruling, _identifiers_by_name().get(ruling)):
        if identifier is None:
            continue
        rule = RULES.get(identifier)
        if rule is not None:
            return rule.setting
        found = _settings_by_code().get(identifier)
        if found is not None:
            return found
    return None


def rule_label(ruling: str) -> str:
    """The rule's Settings label in quotation marks (“Longer take”) for its identifier or its
    name; "another rule" when it is neither, so a code never shows."""

    setting = rule_setting(ruling.strip())
    reference = SETTINGS_BY_FIELD.get(setting) if setting is not None else None
    if reference is None:
        return _UNKNOWN
    title = reference.details.title if reference.details is not None else ""
    return f"“{title or reference.label}”"


def _joined(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _named_rules(text: str) -> list[str] | None:
    """The rule names of "A, B and C" (names may hold ", " or " and " themselves), or None."""

    if not text:
        return []
    for name in _names_longest_first():
        if not text.startswith(name):
            continue
        rest = text[len(name) :]
        if not rest:
            return [name]
        for separator in (", ", " and "):
            if rest.startswith(separator):
                tail = _named_rules(rest[len(separator) :])
                if tail:
                    return [name, *tail]
    return None


def _conflict_rules(text: str) -> list[str]:
    """The rules of a rule_conflict summary: codes before 0.8.36, names since."""

    coded = text.split(", ")
    if all(part in RULES or part in _settings_by_code() for part in coded):
        return coded
    return _named_rules(text) or coded


def plain_rule_text(text: str) -> str:
    """``text`` with every rule identifier and rule name in quotation marks as its setting label.

    "Rules (ce), (v), (ch) disagreed; (ch) won by precedence: …" (stored before 0.8.36) and
    "Rules Song only on a foreign edition, Longer take and Ruled edition with another recording
    disagreed; Ruled edition with another recording won by precedence: …" both become "Rules “Song
    only on a foreign edition”, “Longer take” and “Ruled edition with another recording”
    disagreed; “Ruled edition with another recording” won by precedence: …"; a lettered code
    elsewhere in the text becomes its label too.
    """

    match = _CONFLICT.match(text)
    if match is not None:
        rules = [rule_label(name) for name in _conflict_rules(match.group("rules"))]
        winner = rule_label(match.group("winner"))
        text = (
            f"Rules {_joined(rules)} disagreed; {winner} won by precedence: " + text[match.end() :]
        )
    return _CODE.sub(lambda code: rule_label(code.group(0)), text)


def conflict_status(conflicts: Iterable[RuleConflict]) -> str:
    """The Settings row's line: how many rule pairs can disagree, named by setting label."""

    items = list(conflicts)
    bad = unresolvable(items)
    if bad:
        return f"{len(bad)} rule conflict(s) without a winner: " + " ".join(
            plain_rule_text(conflict.resolution) for conflict in bad
        )
    decided = [conflict for conflict in items if conflict.kind == "precedence"]
    inert = [conflict for conflict in items if conflict.kind == "inert"]
    parts = [f"{len(decided)} rule pair(s) can disagree on a track; the precedence decides each"]
    if inert:
        parts.append(
            f"{len(inert)} setting(s) have no effect under the others ("
            + "; ".join(
                " / ".join(rule_label(rule.ruling) for rule in item.rules) for item in inert
            )
            + ")"
        )
    return "; ".join(parts) + "."


def conflict_lines(conflicts: Iterable[RuleConflict]) -> list[str]:
    """One tooltip line per conflict: the rules and the winner, by setting label."""

    lines = []
    for conflict in conflicts:
        rules = " / ".join(rule_label(rule.ruling) for rule in conflict.rules)
        if conflict.kind == "unresolvable":
            outcome = f"no winner. {plain_rule_text(conflict.resolution)}"
        elif conflict.kind == "inert":
            outcome = "one has no effect under the other"
        elif conflict.winner is None:
            outcome = "the precedence decides"
        else:
            outcome = f"{rule_label(conflict.winner)} wins"
        lines.append(f"{rules}: {outcome}")
    return lines


__all__ = [
    "conflict_lines",
    "conflict_status",
    "plain_rule_text",
    "rule_label",
    "rule_setting",
]

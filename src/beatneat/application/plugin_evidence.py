"""Plugin evidence in Deep Research (plugins that propose, phase 5 part 2).

A plugin's source sends evidence for tracks in a plugin run (``library.plugins.run``); the host
keeps each track's newest from each plugin and source (``plugin_evidence``,
``application/plugin_proposals``). While **Plugins allowed** is on and **Plugin evidence in Deep
Research** (``plugin_evidence_in_deep_research``) is on, :func:`plugin_evidence_step` gives Deep
Research a step that adds that evidence to every proposal it makes for the track:

* each item is labelled with its plugin, as the host writes it ("From a plugin · Library
  Catalogue Source 1.0.0 — Date: ..."), with the reserved source ``plugin:<id>`` and the kind
  ``plugin``, so it is never a kind of evidence (``application/evidence_confidence``): values,
  ranks and scores stay exactly as research made them;
* only the evidence of plugins that are enabled now, from their installed version and package;
* Why this proposal names the plugin as a source in the host's words
  (``application/why_builder``), never with the plugin's own text.

No plugin code runs inside Deep Research: it reads what plugin runs stored. Turning the setting
off (or Plugins allowed off) leaves plugin evidence out of Deep Research entirely.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Final

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.plugin_repository import PluginRepository, StoredEvidence
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.plugin_provider import (
    PLUGIN_EVIDENCE_KIND,
    PLUGIN_FIELD_WORDS,
    PLUGIN_SUMMARY_SEPARATOR,
    origin_badge,
    plugin_provider,
)

# The tag fields a source's evidence names, in the words Review uses.
FIELD_WORDS: Final = PLUGIN_FIELD_WORDS

type EvidenceStep = Callable[
    [InventoryRecord, tuple[CandidateProposal, ...]], tuple[CandidateProposal, ...]
]


def field_words(field: str) -> str:
    return FIELD_WORDS.get(field, field.replace("_", " ").capitalize())


def evidence_summary(item: StoredEvidence) -> str:
    """The host's label, then the field, then the plugin's summary."""

    badge = origin_badge(item.plugin_name, item.plugin_version)
    return f"{badge}{PLUGIN_SUMMARY_SEPARATOR}{field_words(item.field)}: {item.summary}"


def evidence_item(item: StoredEvidence) -> EvidenceItem:
    """One stored item as research evidence: the plugin's kind and source, labelled."""

    retrieved = item.recorded_at or datetime.now(UTC)
    return EvidenceItem(
        source=plugin_provider(item.plugin_id),
        kind=PLUGIN_EVIDENCE_KIND,
        supports=item.supports,
        weight=item.weight,
        summary=evidence_summary(item),
        source_url=item.source_url,
        retrieved_at=retrieved if retrieved.tzinfo else retrieved.replace(tzinfo=UTC),
    )


class PluginEvidenceStep:
    """Deep Research's plugin evidence step over one database (see the module)."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def __call__(
        self, inventory: InventoryRecord, proposals: tuple[CandidateProposal, ...]
    ) -> tuple[CandidateProposal, ...]:
        if not proposals:
            return proposals
        with self._session_factory() as session:
            stored = PluginRepository(session).evidence_for(inventory.id)
        if not stored:
            return proposals
        items = tuple(evidence_item(item) for item in stored)
        return tuple(
            replace(proposal, evidence=(*proposal.evidence, *items)) for proposal in proposals
        )


def plugin_evidence_enabled(settings: UserSettings) -> bool:
    """Whether plugin evidence may join Deep Research: Plugins allowed and the setting."""

    return settings.plugins_allowed == "reviewed" and settings.plugin_evidence_in_deep_research


def plugin_evidence_step(
    settings: UserSettings, session_factory: SessionFactory
) -> EvidenceStep | None:
    """Deep Research's plugin evidence step, or None while plugin evidence stays out of it."""

    if not plugin_evidence_enabled(settings):
        return None
    return PluginEvidenceStep(session_factory)


__all__ = [
    "FIELD_WORDS",
    "EvidenceStep",
    "PluginEvidenceStep",
    "evidence_item",
    "evidence_summary",
    "field_words",
    "plugin_evidence_enabled",
    "plugin_evidence_step",
]

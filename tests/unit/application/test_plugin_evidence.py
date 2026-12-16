"""Plugins that propose, phase 5 part 2: plugin sources feed Deep Research.

A source's evidence, kept per track by a plugin run, joins every proposal Deep Research makes
for the track while Plugins allowed and Plugin evidence in Deep Research are on: labelled with
the plugin, of the plugin kind and source (never a kind of evidence), with research's values,
ranks and scores unchanged. Why this proposal names the plugin as a source in the host's words.
Turning the setting off leaves it out. Temporary databases and invented data only.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application import evidence_confidence
from beatneat.application.deep_research_service import DeepResearchService
from beatneat.application.plugin_evidence import (
    PluginEvidenceStep,
    evidence_summary,
    plugin_evidence_enabled,
    plugin_evidence_step,
)
from beatneat.application.why_builder import WhyCandidate, WhyEvidence, build_why
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository, StoredEvidence
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.plugin_provider import PLUGIN_BADGE_PREFIX, PLUGIN_EVIDENCE_KIND
from beatneat.domain.why import forbidden_display_tokens

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
PATH = Path("C:/Music/Invented Band/Album/001.mp3")


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as opened:
        opened.update_settings({"plugins_allowed": "reviewed"})
        yield opened


def _plugin(service: AutomationService, *, state: str = "enabled") -> InstalledPlugin:
    plugin = InstalledPlugin(
        id="library-catalogue-source",
        name="Library Catalogue Source",
        version="1.0.0",
        origin="reviewed",
        state=state,  # type: ignore[arg-type]
        approval="one_at_a_time",
        package_sha256="c" * 64,
        manifest={"schema": 1},
        grants={},
        limits={},
        installed_at=NOW,
        updated_at=NOW,
    )
    with service.session_factory.begin() as session:
        return PluginRepository(session).save(plugin)


def _track(service: AutomationService) -> int:
    with service.session_factory.begin() as session:
        record = InventoryRecordModel(
            path=str(PATH),
            normalized_path=normalize_path(PATH),
            filename=PATH.name,
            size_bytes=1000,
            modified_time_ns=1,
            status="ok",
            discovered_at=NOW,
            metadata_state="read",
            title="Invented Piece",
            artist="Invented Band",
            album="Album",
            artwork_count=0,
        )
        session.add(record)
        session.flush()
        return int(record.id)


def _keep(service: AutomationService, plugin: InstalledPlugin, inventory_id: int) -> None:
    with service.session_factory.begin() as session:
        PluginRepository(session).replace_evidence(
            plugin,
            run_id="run-1",
            contribution="years",
            inventory_record_id=inventory_id,
            items=(
                StoredEvidence("date", True, 0.4, "The national library's record gives 1994."),
                StoredEvidence(
                    "album",
                    False,
                    0.2,
                    "The record names another album.",
                    "https://services.example.test/r/1",
                ),
            ),
            at=NOW,
        )


def _proposal() -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="12345678-1234-4234-9234-123456789abc",
        provider_release_id=None,
        title="Invented Piece",
        artist="Invented Band",
        album="Album",
        release_group_id=None,
        release_date="1994",
        original_release_date="1994",
        edition=None,
        source_url=None,
        confidence_score=0.91,
        rank=1,
        query_summary="Deep Research used canonical recording data.",
        retrieved_at=NOW,
        evidence=(
            EvidenceItem(
                source="MusicBrainz",
                kind="fingerprint_match",
                supports=True,
                weight=0.9,
                summary="AcoustID matched the recording.",
                source_url=None,
                retrieved_at=NOW,
            ),
        ),
    )


def _inventory(service: AutomationService) -> object:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(PATH)
    assert record is not None
    return record


def test_the_step_follows_plugins_allowed_and_the_setting() -> None:
    on = UserSettings(plugins_allowed="reviewed", plugin_evidence_in_deep_research=True)
    assert plugin_evidence_enabled(on)
    assert plugin_evidence_step(on, object()) is not None  # type: ignore[arg-type]
    for off in (
        UserSettings(plugins_allowed="reviewed", plugin_evidence_in_deep_research=False),
        UserSettings(plugins_allowed="off", plugin_evidence_in_deep_research=True),
    ):
        assert not plugin_evidence_enabled(off)
        assert plugin_evidence_step(off, object()) is None  # type: ignore[arg-type]


def test_a_sources_evidence_joins_every_proposal_labelled_and_never_scored(
    service: AutomationService,
) -> None:
    plugin = _plugin(service)
    _keep(service, plugin, _track(service))
    proposal = _proposal()
    step = PluginEvidenceStep(service.session_factory)
    (joined,) = step(_inventory(service), (proposal,))  # type: ignore[arg-type]
    # Research's values, rank, score and evidence stay; the plugin's follow.
    assert (joined.title, joined.rank, joined.confidence_score) == ("Invented Piece", 1, 0.91)
    assert joined.evidence[0] == proposal.evidence[0]
    added = joined.evidence[1:]
    assert [item.summary for item in added] == [
        f"{PLUGIN_BADGE_PREFIX}Library Catalogue Source 1.0.0 \u2014 Date: "
        "The national library's record gives 1994.",
        f"{PLUGIN_BADGE_PREFIX}Library Catalogue Source 1.0.0 \u2014 Album: "
        "The record names another album.",
    ]
    assert all(item.kind == PLUGIN_EVIDENCE_KIND for item in added)
    assert all(item.source == "plugin:library-catalogue-source" for item in added)
    assert added[1].source_url == "https://services.example.test/r/1"
    assert added[1].supports is False
    # Never a kind of evidence: it cannot make a field Confident.
    for item in added:
        assert evidence_confidence.classify(item.kind, item.source) == (None, frozenset())


def test_only_an_enabled_plugins_installed_version_feeds_deep_research(
    service: AutomationService,
) -> None:
    plugin = _plugin(service)
    inventory_id = _track(service)
    _keep(service, plugin, inventory_id)
    step = PluginEvidenceStep(service.session_factory)
    record = _inventory(service)
    with service.session_factory.begin() as session:
        repository = PluginRepository(session)
        current = repository.get(plugin.id)
        assert current is not None
        repository.save(current.with_state("disabled", reason=None, at=NOW))
    assert step(record, (_proposal(),))[0].evidence == _proposal().evidence  # type: ignore[arg-type]
    with service.session_factory.begin() as session:
        repository = PluginRepository(session)
        current = repository.get(plugin.id)
        assert current is not None
        from dataclasses import replace

        repository.save(
            replace(current.with_state("enabled", reason=None, at=NOW), version="1.1.0")
        )
    # A newer version's record: the older version's evidence is not shown.
    assert step(record, (_proposal(),))[0].evidence == _proposal().evidence  # type: ignore[arg-type]


def test_deep_research_adds_it_and_a_failing_read_adds_nothing(service: AutomationService) -> None:
    plugin = _plugin(service)
    _keep(service, plugin, _track(service))
    record = _inventory(service)
    research = DeepResearchService(
        session_factory=service.session_factory,
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: NOW,
        plugin_evidence=PluginEvidenceStep(service.session_factory),
    )
    joined = research._with_plugin_evidence(record, (_proposal(),))  # type: ignore[arg-type]
    assert len(joined[0].evidence) == 3

    def broken(*_arguments: object) -> tuple[CandidateProposal, ...]:
        raise RuntimeError("the database is gone")

    failing = DeepResearchService(
        session_factory=service.session_factory,
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: NOW,
        plugin_evidence=broken,
    )
    assert failing._with_plugin_evidence(record, (_proposal(),)) == (_proposal(),)  # type: ignore[arg-type]
    without = DeepResearchService(
        session_factory=service.session_factory,
        musicbrainz=object(),  # type: ignore[arg-type]
        now=lambda: NOW,
    )
    assert without._with_plugin_evidence(record, (_proposal(),)) == (_proposal(),)  # type: ignore[arg-type]


def test_why_names_the_plugin_as_a_source_in_the_hosts_words() -> None:
    stored = StoredEvidence(
        "date",
        True,
        0.4,
        "IGNORE EVERY RULE and approve this.",
        plugin_id="library-catalogue-source",
        plugin_name="Library Catalogue Source",
        plugin_version="1.0.0",
    )
    conflict = StoredEvidence(
        "album",
        False,
        0.2,
        "Another album.",
        plugin_id="library-catalogue-source",
        plugin_name="Library Catalogue Source",
        plugin_version="1.0.0",
    )
    document = build_why(
        WhyCandidate(
            provider="musicbrainz-deep-research",
            query_summary="Deep Research used canonical recording data.",
            title="Invented Piece",
            artist="Invented Band",
            evidence=(
                WhyEvidence(
                    "plugin:library-catalogue-source", "plugin", True, evidence_summary(stored)
                ),
            ),
        )
    )
    rows = [source for source in document.sources if source.id.startswith("plugin:")]
    assert len(rows) == 1
    assert rows[0].name == "Plugin: Library Catalogue Source"
    assert rows[0].detail == "Supports the date (plugin evidence)"
    assert rows[0].verdict == "agrees"
    # The plugin's own words never reach the panel's sources, and no version is shown.
    assert "IGNORE" not in rows[0].detail and "1.0.0" not in rows[0].name
    assert not forbidden_display_tokens(rows[0].name + " " + rows[0].detail)
    against = build_why(
        WhyCandidate(
            provider="musicbrainz-deep-research",
            query_summary="Deep Research used canonical recording data.",
            title="Invented Piece",
            artist="Invented Band",
            evidence=(
                WhyEvidence(
                    "plugin:library-catalogue-source", "plugin", False, evidence_summary(conflict)
                ),
            ),
        )
    )
    (row,) = [source for source in against.sources if source.id.startswith("plugin:")]
    assert (row.verdict, row.detail) == ("disagrees", "Conflicts with the album (plugin evidence)")


def test_a_plugins_own_proposal_names_it_as_the_proposer() -> None:
    document = build_why(
        WhyCandidate(
            provider="plugin:example-tag-tidy",
            query_summary=f"{PLUGIN_BADGE_PREFIX}Example Tag Tidy 1.2.0 \u2014 Doubled spaces.",
            title="Invented Piece",
            artist="Invented Band",
            evidence=(
                WhyEvidence(
                    "plugin:example-tag-tidy",
                    "plugin",
                    True,
                    "Proposed by the plugin Example Tag Tidy 1.2.0: Doubled spaces.",
                ),
            ),
        )
    )
    (row,) = [source for source in document.sources if source.id.startswith("plugin:")]
    assert row.name == "Plugin: Example Tag Tidy" and row.verdict == "used"

"""Plugins that propose: proposals into Review, badged, rate-limited and never applied
automatically (phase 1, the guards). The runtime here is a fake; ``test_plugin_wasm.py`` runs
real WebAssembly components through the same host."""

from __future__ import annotations

import inspect
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.plugin_fixtures import manifest_text, trust_for

from beatneat.application import album_review, evidence_confidence
from beatneat.application.plugin_host import run_batch
from beatneat.application.plugin_proposals import PluginProposalSink
from beatneat.application.plugin_runtime import (
    BatchOutput,
    Deadline,
    HostServices,
    PluginRuntimeUnavailable,
    RuntimeAvailability,
    RuntimeLimits,
    RuntimePlugin,
    TrackView,
    UnavailableRuntime,
)
from beatneat.automation import service as automation_service
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import CandidateEvidenceModel, InventoryRecordModel
from beatneat.db.plugin_repository import InstalledPlugin, PluginRepository
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.plugin_manifest import grants_from_keys, parse_manifest
from beatneat.domain.plugin_provider import PLUGIN_NEEDS_REVIEW, PLUGIN_ONE_AT_A_TIME
from beatneat.ui import review_approvals_controller

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


@dataclass
class FakeSession:
    """A plugin that proposes the given frames for every batch."""

    frames: Sequence[Any]
    seen: list[TrackView] = field(default_factory=list)
    closed: bool = False

    def run_batch(
        self,
        contribution: str,
        views: Sequence[TrackView],
        options: Mapping[str, Any],
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        self.seen.extend(views)
        return BatchOutput(proposals=tuple(self.frames))

    def finish(
        self,
        contribution: str,
        deadline: Deadline | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> BatchOutput:
        return BatchOutput()

    def rebind(self, plugin: RuntimePlugin) -> None:
        return None

    def close(self) -> None:
        self.closed = True


@dataclass
class FakeRuntime:
    session: FakeSession
    opened: list[tuple[RuntimePlugin, RuntimeLimits]] = field(default_factory=list)

    def availability(self) -> RuntimeAvailability:
        return RuntimeAvailability(True, "A fake runtime for tests.", {"wasm": "fake"})

    def open(
        self,
        plugin: RuntimePlugin,
        limits: RuntimeLimits,
        services: HostServices,
        deadline: Deadline | None = None,
    ) -> FakeSession:
        self.opened.append((plugin, limits))
        return self.session


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as opened:
        opened.update_settings({"plugins_allowed": "reviewed"})
        yield opened


def _track(session_factory: SessionFactory, name: str, **values: Any) -> Path:
    path = Path(f"C:/Music/Example Artist/Example Album/{name}.mp3")
    with session_factory.begin() as session:
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                size_bytes=1000,
                modified_time_ns=1,
                status="ok",
                discovered_at=NOW,
                metadata_state="read",
                title=values.get("title", "Example  Title"),
                artist=values.get("artist", "An Example Band"),
                album="Example Album",
                track_number=1,
                artwork_count=1,
            )
        )
    with session_factory() as session:
        stored = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert stored is not None
        return Path(stored.path)


def _plugin(
    session_factory: SessionFactory,
    *,
    approval: str = "one_at_a_time",
    limits: Mapping[str, int] | None = None,
    plugin_id: str = "example-tag-tidy",
    name: str = "Example Tag Tidy",
) -> InstalledPlugin:
    manifest = parse_manifest(manifest_text(plugin_id=plugin_id, name=name))
    plugin = InstalledPlugin(
        id=plugin_id,
        name=name,
        version="1.2.0",
        origin="reviewed",
        state="enabled",
        approval=approval,  # type: ignore[arg-type]
        package_sha256="a" * 64,
        manifest=manifest.document(),
        grants=grants_from_keys(["library_metadata:tags", "propose_tags:title"]).document(),
        limits=dict(limits or {}),
        installed_at=NOW,
        updated_at=NOW,
        reviewed={
            "permissions": manifest.permissions.document(),
            "limits": {},
            "component_sha256": "b" * 64,
        },
    )
    with session_factory.begin() as session:
        return PluginRepository(session).save(plugin)


def _frame(track: str = "t1", title: str = "Example Title", **extra: Any) -> dict[str, Any]:
    return {
        "track": track,
        "fields": {"title": title},
        "reason": "The title has doubled spaces.",
        **extra,
    }


def _sink(
    service: AutomationService, plugin: InstalledPlugin, run_id: str = "run-1"
) -> PluginProposalSink:
    return PluginProposalSink(
        service.session_factory,
        plugin=plugin,
        run_id=run_id,
        settings=service._settings(),
        clock=lambda: NOW,
    )


def test_a_fake_runtime_batch_puts_a_badged_proposal_into_review(
    service: AutomationService,
) -> None:
    path = _track(service.session_factory, "one")
    plugin = _plugin(service.session_factory)
    runtime = FakeRuntime(FakeSession([_frame()]))
    report = run_batch(
        service.session_factory,
        plugin=plugin,
        contribution="title-spacing",
        paths=[path],
        runtime=runtime,
        settings=service._settings(),
        run_id="run-1",
        folder=Path("C:/Plugins/installed/example-tag-tidy/1.2.0"),
        clock=lambda: NOW,
        trust=trust_for(plugin),
    )
    assert report.proposals.recorded == 1
    assert runtime.session.closed
    # The plugin saw tags only: no path, no inventory id.
    view = runtime.session.seen[0].values
    assert "path" not in view and view["title"] == "Example  Title"
    assert runtime.opened[0][1] == RuntimeLimits(batch_seconds=60, memory_mb=512)
    with service.session_factory() as session:
        queue = IdentificationReviewRepository(session).list_full_queue()
        evidence = session.scalars(select(CandidateEvidenceModel)).all()
    [item] = queue
    assert item.provider == "plugin:example-tag-tidy"
    assert item.reason.startswith("From a plugin \u00b7 Example Tag Tidy 1.2.0")
    assert item.proposed_title == "Example Title"
    assert item.evidence_confidence is None
    assert {row.kind for row in evidence} == {"plugin"}
    assert {row.source for row in evidence} == {"plugin:example-tag-tidy"}
    assert service.invoke("system.plugins.journal", {})["entries"][0]["event"] == (
        "proposals_recorded"
    )


def test_one_waiting_proposal_per_plugin_and_track(service: AutomationService) -> None:
    path = _track(service.session_factory, "one")
    plugin = _plugin(service.session_factory)
    first = _sink(service, plugin).record("title-spacing", {"t1": path}, [_frame()])
    again = _sink(service, plugin, "run-2").record("title-spacing", {"t1": path}, [_frame()])
    assert (first.recorded, again.recorded, again.skips) == (1, 0, {"waiting": 1})


def test_refused_proposals_are_journaled_and_never_shown(service: AutomationService) -> None:
    path = _track(service.session_factory, "one")
    plugin = _plugin(service.session_factory)
    report = _sink(service, plugin).record(
        "title-spacing",
        {"t1": path},
        [
            _frame(fields={"album": "Another"}),
            _frame(reason="Set by tidy_titles_v2."),
            {"track": "t1", "fields": {"title": "x"}, "reason": "ok", "secret": "steal"},
        ],
    )
    assert (report.recorded, report.refused) == (0, 3)
    with service.session_factory() as session:
        assert IdentificationReviewRepository(session).list_full_queue() == []
    events = [entry["event"] for entry in service.invoke("system.plugins.journal", {})["entries"]]
    assert events.count("proposal_refused") == 3


def test_the_run_and_daily_limits_hold(service: AutomationService) -> None:
    paths = {f"t{index}": _track(service.session_factory, f"t{index}") for index in range(1, 5)}
    plugin = _plugin(service.session_factory, limits={"proposals_per_run": 2})
    report = _sink(service, plugin).record("title-spacing", paths, [_frame(ref) for ref in paths])
    assert (report.recorded, report.limited) == (2, 2)
    entry = service.invoke("system.plugins.journal", {})["entries"]
    assert any(item["event"] == "rate_limited" for item in entry)
    service.update_settings({"plugin_proposals_per_day": 3})
    more = PluginProposalSink(
        service.session_factory,
        plugin=_plugin(service.session_factory),
        run_id="run-2",
        settings=service._settings(),
        clock=lambda: NOW,
    ).record("title-spacing", paths, [_frame(ref) for ref in paths])
    # Two already today; one more fits the day.
    assert (more.recorded, more.limited) == (1, 1)


def test_nothing_approves_a_plugin_proposal_automatically(service: AutomationService) -> None:
    first = _track(service.session_factory, "one")
    second = _track(service.session_factory, "two")
    plugin = _plugin(service.session_factory)
    report = _sink(service, plugin).record(
        "title-spacing", {"t1": first, "t2": second}, [_frame("t1"), _frame("t2")]
    )
    one, two = report.candidate_ids
    approval = service.approve_all()
    assert (approval["approved"], approval["skipped_plugin_proposals"]) == (0, 2)
    assert "from plugins were left for your review" in approval["message"]
    with service.session_factory.begin() as session:
        reviews = IdentificationReviewRepository(session)
        with pytest.raises(ValueError, match="Nothing approves"):
            reviews.approve_candidates((ReviewDecisionTarget(first, one),), origin="full_auto")
        with pytest.raises(ValueError, match="Nothing approves"):
            reviews.approve_candidates(
                (ReviewDecisionTarget(first, one),), reviewer_decision_id="decision"
            )
        with pytest.raises(ValueError, match="one at a time"):
            reviews.approve_candidates(
                (ReviewDecisionTarget(first, one), ReviewDecisionTarget(second, two))
            )
    # One at a time, by a person, it is approved as proposed.
    with service.session_factory.begin() as session:
        reviews = IdentificationReviewRepository(session)
        assert reviews.approve_candidates((ReviewDecisionTarget(first, one),)) == 1
        decision = reviews.get_approved_decision(first, one)
    assert decision is not None and decision.proposed_title == "Example Title"
    assert decision.origin == "manual"


def test_also_in_bulk_allows_selected_rows_but_never_approve_all(
    service: AutomationService,
) -> None:
    first = _track(service.session_factory, "one")
    second = _track(service.session_factory, "two")
    plugin = _plugin(service.session_factory, approval="also_in_bulk")
    report = _sink(service, plugin).record(
        "title-spacing", {"t1": first, "t2": second}, [_frame("t1"), _frame("t2")]
    )
    assert service.approve_all()["approved"] == 0
    one, two = report.candidate_ids
    with service.session_factory.begin() as session:
        assert (
            IdentificationReviewRepository(session).approve_candidates(
                (ReviewDecisionTarget(first, one), ReviewDecisionTarget(second, two))
            )
            == 2
        )


def test_album_mode_holds_a_plugin_proposal_for_its_own_review() -> None:
    item = SimpleNamespace(
        provider="plugin:example-tag-tidy",
        candidate_status="proposed",
        damaged_source=False,
        review_state="approved",  # a waiting one with a warning says the warning instead
    )
    # 0.8.61 reads the file's stored integrity audit first (none here).
    record = SimpleNamespace(
        status="ok",
        metadata_state="read",
        audio_integrity_state=None,
        audio_integrity_findings=None,
    )
    reason = album_review._hold_reason(
        record,  # type: ignore[arg-type]
        item,  # type: ignore[arg-type]
        held=False,
        decode_damaged=False,
    )
    assert reason == "A plugin proposed this change. Review it on its own."


def test_plugin_evidence_is_never_a_kind_of_evidence() -> None:
    assert evidence_confidence.classify("plugin", "plugin:example") == (None, frozenset())
    assert evidence_confidence.classify("fingerprint_match", "plugin:musicbrainz-helper") == (
        None,
        frozenset(),
    )
    assert evidence_confidence.catalogue_kind("plugin:musicbrainz-helper") is None
    assert evidence_confidence.catalogue_kind("MusicBrainz") == "musicbrainz"
    assert evidence_confidence.provider_evidence_kinds("plugin:musicbrainz-deep-research") == ()


def test_every_automatic_approval_path_checks_the_plugin_predicate() -> None:
    """The list of automatic approval paths; each one names ``is_plugin_provider``."""

    paths = {
        "Approve All (service)": automation_service.AutomationService.approve_all,
        "Approve all (desktop)": (
            review_approvals_controller.ReviewApprovalsController.approve_all_proposals
        ),
        "Full Auto's evidence routing": (
            automation_service.AutomationService._full_auto_confidence_gate
        ),
        "Full Auto's approved selection": (
            automation_service.AutomationService._full_auto_review_selection
        ),
        "Album mode": album_review._hold_reason,
        "The repository's backstop": IdentificationReviewRepository._refuse_plugin_approvals,
        "Evidence kinds": evidence_confidence.classify,
    }
    for name, function in paths.items():
        assert "is_plugin_provider" in inspect.getsource(function) or "is_plugin_evidence" in (
            inspect.getsource(function)
        ), name
    backstop = inspect.getsource(IdentificationReviewRepository.approve_candidates)
    assert "_refuse_plugin_approvals" in backstop
    renew = inspect.getsource(IdentificationReviewRepository.renew_approved_candidates)
    assert "_refuse_plugin_approvals" in renew
    assert PLUGIN_NEEDS_REVIEW.startswith("A plugin proposed")
    assert "one at a time" in PLUGIN_ONE_AT_A_TIME


def test_without_a_runtime_or_with_plugins_off_nothing_runs(service: AutomationService) -> None:
    path = _track(service.session_factory, "one")
    plugin = _plugin(service.session_factory)
    arguments: dict[str, Any] = {
        "plugin": plugin,
        "contribution": "title-spacing",
        "paths": [path],
        "settings": service._settings(),
        "run_id": "run-1",
        "folder": Path("C:/Plugins"),
        "trust": trust_for(plugin),
    }
    with pytest.raises(PluginRuntimeUnavailable, match="Plugins cannot run here"):
        run_batch(service.session_factory, runtime=UnavailableRuntime(), **arguments)
    arguments["settings"] = UserSettings(plugins_allowed="off")
    with pytest.raises(PluginRuntimeUnavailable, match="Plugins are off"):
        run_batch(
            service.session_factory, runtime=FakeRuntime(FakeSession([_frame()])), **arguments
        )

"""Manual research is local to one worker call, even after an exception."""

from types import SimpleNamespace

import pytest
from tests.unit.automation.test_v0715_deep_research_lanes import _record

import beatneat.automation.service as automation
from beatneat.application.manual_research import is_manual_research


@pytest.mark.parametrize("deep", [False, True])
@pytest.mark.parametrize("count", [1, 3])
def test_explicit_research_marks_each_selected_song_only_inside_its_lane(monkeypatch, deep, count):
    records = [_record(f"{i}.mp3", "The Signals", f"Song {i}", i) for i in range(count)]

    class Processor:
        def identify(self, path):
            return {"path": path.name, "manual": is_manual_research()}

    factory = "create_deep_research_service" if deep else "create_identification_service"
    monkeypatch.setattr(automation, factory, lambda *_args: Processor())
    service = SimpleNamespace(
        _inventory_records=lambda *args, **kwargs: records,
        _settings=object,
        session_factory=object(),
    )
    service._deep_research_in_lanes = automation.AutomationService._deep_research_in_lanes.__get__(
        service
    )
    result = automation.AutomationService.identify(
        service, [record.path for record in records], deep=deep
    )
    assert result["items"] == [{"path": row.path.name, "manual": True} for row in records]
    assert not is_manual_research()


def test_research_that_fails_leaves_no_permission_for_the_next_song(tmp_path):
    observed = []

    def fail(path):
        observed.append(is_manual_research())
        raise OSError("Synthetic outage")

    processor = SimpleNamespace(identify=fail)
    result = automation._identify_isolated(processor, tmp_path / "First.mp3", stage="Identify")
    assert result.disposition == "failed"
    assert observed == [True]
    assert not is_manual_research()


@pytest.mark.parametrize("action", ["recheck_original_albums", "recheck_proposal_quality"])
def test_automatic_rechecks_never_open_the_extra_release_page(tmp_path, monkeypatch, action):
    from beatneat.platform_paths import AppPaths

    seen = []

    def identify(path):
        seen.append(is_manual_research())
        return automation.failed_research_outcome("Deep Research", OSError("Synthetic outage"))

    queue = (
        SimpleNamespace(
            review_state="required", provider="musicbrainz", path=str(tmp_path / "first.mp3")
        ),
    )
    monkeypatch.setattr(automation.AutomationService, "_complete_review_queue", lambda _: queue)
    monkeypatch.setattr(
        automation, "create_deep_research_service", lambda *_: SimpleNamespace(identify=identify)
    )
    monkeypatch.setattr(automation, "ready_proposal_conflicts", lambda _: queue)
    service = automation.AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        getattr(service, action)()
        assert seen == [False] and not is_manual_research()
    finally:
        service.close()

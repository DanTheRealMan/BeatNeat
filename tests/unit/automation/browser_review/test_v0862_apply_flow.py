"""The browser Apply facade dispatches only its exact, once-confirmed shared run."""

from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.browser_review.app import BrowserReviewRuntime
from beatneat.automation.browser_review.apply_authority import ApplyAuthority, ApplyRefused
from beatneat.automation.browser_review.apply_flow import BrowserApply
from beatneat.automation.service import AutomationService
from beatneat.db.browser_apply_repository import BrowserApplyConsentRepository
from beatneat.db.review_repository import IdentificationReviewRepository

from .conftest import BOUND, Review
from .test_v0862_apply_authority import session

pytestmark = pytest.mark.allow_loopback


@pytest.mark.parametrize("changed", [False, True], ids=["same", "retention_changed"])
def test_confirm_uses_the_durable_shared_run_exactly_once(review: Review, changed: bool) -> None:
    service = review.service
    seed = review.seeded
    review.settings(path_update_mode="keep_current", backup_strategy="full_file")
    old = seed.source_path.read_bytes()
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert row is not None
    refs = [review.runtime.refs.row(row.inventory_record_id)]
    now = [0.0]
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    flow = BrowserApply(
        service,
        review.runtime.model,
        current=lambda _: (service._settings(), authority),
        clock=lambda: now[0],
    )
    tab = session()
    projection = flow.preview(tab, refs)
    ref = projection["preview"]
    assert flow.begin_verification(tab, ref) is None
    grant = flow.grant(tab, ref)
    assert grant is not None
    if changed:
        review.settings(backup_strategy="database_history")
    outcome = flow.confirm(tab, ref, grant, retire_originals=False)
    assert flow.confirm(tab, ref, grant, retire_originals=False) == outcome
    assert outcome[0] == "recorded"
    run = service.operation_runs.document(outcome[1])
    assert run["status"] == "completed"
    assert run["item_count"] == 1
    assert run["result"]["backup_retained"] is True
    assert seed.source_path.read_bytes() != old
    service.undo_review_apply(run["result"]["operation_id"])
    assert seed.source_path.read_bytes() == old

    with pytest.raises(ApplyRefused):
        flow.confirm(session(), ref, grant, retire_originals=False)


def test_dispatched_write_rechecks_current_authority(review: Review) -> None:
    service = review.service
    seed = review.seeded
    review.settings(path_update_mode="keep_current", backup_strategy="full_file")
    old = seed.source_path.read_bytes()
    service.approve(seed.source_path, seed.candidate_id)
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(seed.source_path)
    assert row is not None
    refs = [review.runtime.refs.row(row.inventory_record_id)]
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    remaining_checks = [100]

    def current(_tab):
        remaining_checks[0] -= 1
        observed = authority if remaining_checks[0] else replace(authority, revision=2)
        return service._settings(), observed

    flow = BrowserApply(service, review.runtime.model, current=current, clock=lambda: 0.0)
    tab = session()
    ref = flow.preview(tab, refs)["preview"]
    flow.begin_verification(tab, ref)
    grant = flow.grant(tab, ref)
    assert grant is not None
    remaining_checks[0] = 3  # initial request and writer admission pass, dispatch fails
    state, run_id = flow.confirm(tab, ref, grant, retire_originals=False)
    assert state == "recorded"
    assert service.operation_runs.document(run_id)["status"] == "refused"
    assert seed.source_path.read_bytes() == old


@pytest.mark.parametrize("conflict", ["source_changed", "destination_occupied"])
def test_confirm_never_overwrites_bytes_that_changed_after_preview(
    review: Review, conflict: str
) -> None:
    service = review.service
    seed = review.seeded
    source = seed.source_path
    original = source.read_bytes()
    review.settings(
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        backup_strategy="full_file",
    )
    service.approve(source, seed.candidate_id)
    with service.session_factory() as db:
        row = IdentificationReviewRepository(db).get_queue_item(source)
    assert row is not None
    refs = [review.runtime.refs.row(row.inventory_record_id)]
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    flow = BrowserApply(
        service,
        review.runtime.model,
        current=lambda _: (service._settings(), authority),
        clock=lambda: 0.0,
    )
    tab = session()
    ref = flow.preview(tab, refs)["preview"]
    flow.begin_verification(tab, ref)
    grant = flow.grant(tab, ref)
    assert grant is not None
    shared = service.preview_review_apply(source, seed.candidate_id)
    target = Path(shared["manifest"]["target_path"])
    assert target != source and not target.exists()

    if conflict == "source_changed":
        source.write_bytes(original + b"SYNTHETIC EDIT")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"SYNTHETIC OCCUPANT")
    before = source.read_bytes()
    _, run_id = flow.confirm(tab, ref, grant, retire_originals=True)
    assert service.operation_runs.document(run_id)["status"] == "refused"
    assert source.read_bytes() == before
    if conflict == "source_changed":
        assert not target.exists()
    else:
        assert target.read_bytes() == b"SYNTHETIC OCCUPANT"


@pytest.mark.parametrize("fenced", [False, True])
def test_restarted_browser_apply_can_only_continue_before_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fenced: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-browser-continue")
    original = seeded.source_path.read_bytes()
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    first = AutomationService.open(seeded.app_paths)
    try:
        first.update_settings({"path_update_mode": "keep_current", "backup_strategy": "full_file"})
        first.approve(seeded.source_path, seeded.candidate_id)
        first_runtime = BrowserReviewRuntime(first, generation="a" * 24, bound=BOUND)
        with first.session_factory() as db:
            row = IdentificationReviewRepository(db).get_queue_item(seeded.source_path)
        assert row is not None
        refs = [first_runtime.refs.row(row.inventory_record_id)]
        flow = BrowserApply(
            first,
            first_runtime.model,
            current=lambda _: (first._settings(), authority),
            clock=lambda: 0.0,
        )
        tab = session()
        preview = flow.preview(tab, refs)["preview"]
        flow.begin_verification(tab, preview)
        grant = flow.grant(tab, preview)
        assert grant is not None

        def interrupted(run, admission) -> None:
            if fenced:
                admission.before_dispatch(run.run_id)
                with first.engine.begin() as connection:
                    BrowserApplyConsentRepository(connection).fence_dispatch(run.run_id)

        monkeypatch.setattr(first.operation_runs, "_execute", interrupted)
        state, old_run = flow.confirm(tab, preview, grant, retire_originals=False)
        assert state == "recorded"
        assert seeded.source_path.read_bytes() == original
    finally:
        first.close()

    restarted = AutomationService.open(seeded.app_paths)
    try:
        restarted.operation_runs.recover_interrupted()
        next_runtime = BrowserReviewRuntime(restarted, generation="a" * 24, bound=BOUND)
        next_authority = replace(authority, writer=(UUID(int=2), 0))
        reopened = BrowserApply(
            restarted,
            next_runtime.model,
            current=lambda _: (restarted._settings(), next_authority),
            clock=lambda: 1.0,
        )
        tab = session()
        consent = reopened.read_interrupted(tab, old_run)
        assert consent is not None and consent.resumable is not fenced
        # The shared Continue never takes a browser Apply: it names where it can continue.
        expected = "session that confirmed it" if not fenced else "needs a new confirmation"
        with pytest.raises(ValueError, match=expected):
            restarted.operation_runs.resume(old_run)
        document = restarted.operation_runs.document(old_run)
        assert document["controls"]["continue"] is False
        assert document["controls"]["cancel"] is True
        assert seeded.source_path.read_bytes() == original
        if fenced:
            with pytest.raises(ApplyRefused):
                reopened.continue_run(tab, old_run)
            assert seeded.source_path.read_bytes() == original
            return
        changed = replace(tab, generation="b" * 24)
        with pytest.raises(ApplyRefused):
            reopened.continue_run(changed, old_run)
        assert seeded.source_path.read_bytes() == original
        successor = reopened.continue_run(tab, old_run)
        assert reopened.continue_run(tab, old_run) == successor
        assert successor != old_run
        run = restarted.operation_runs.document(successor)
        assert run["status"] == "completed"
        assert seeded.source_path.read_bytes() != original
        restarted.undo_review_apply(run["result"]["operation_id"])
        assert seeded.source_path.read_bytes() == original
    finally:
        restarted.close()


def test_cancel_ends_an_interrupted_browser_apply_for_good(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.62 integration: the shared Cancel of an Apply interrupted before it wrote discards
    its consent: neither the browser nor the shared Continue takes it again."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-browser-cancel")
    original = seeded.source_path.read_bytes()
    authority = ApplyAuthority((UUID(int=1), 0), 1, "no_check", 1800, 900)
    first = AutomationService.open(seeded.app_paths)
    try:
        first.update_settings({"path_update_mode": "keep_current", "backup_strategy": "full_file"})
        first.approve(seeded.source_path, seeded.candidate_id)
        first_runtime = BrowserReviewRuntime(first, generation="a" * 24, bound=BOUND)
        with first.session_factory() as db:
            row = IdentificationReviewRepository(db).get_queue_item(seeded.source_path)
        assert row is not None
        flow = BrowserApply(
            first,
            first_runtime.model,
            current=lambda _: (first._settings(), authority),
            clock=lambda: 0.0,
        )
        tab = session()
        preview = flow.preview(tab, [first_runtime.refs.row(row.inventory_record_id)])["preview"]
        flow.begin_verification(tab, preview)
        grant = flow.grant(tab, preview)
        assert grant is not None
        monkeypatch.setattr(first.operation_runs, "_execute", lambda run, admission: None)
        state, old_run = flow.confirm(tab, preview, grant, retire_originals=False)
        assert state == "recorded"
    finally:
        first.close()

    restarted = AutomationService.open(seeded.app_paths)
    try:
        restarted.operation_runs.recover_interrupted()
        next_runtime = BrowserReviewRuntime(restarted, generation="a" * 24, bound=BOUND)
        reopened = BrowserApply(
            restarted,
            next_runtime.model,
            current=lambda _: (restarted._settings(), replace(authority, writer=(UUID(int=2), 0))),
            clock=lambda: 1.0,
        )
        tab = session()
        consent = reopened.read_interrupted(tab, old_run)
        assert consent is not None and consent.resumable
        answer = restarted.operation_runs.cancel(old_run)
        assert answer["outcome"] == "cancelled" and answer["status"] == "cancelled"
        consent = reopened.read_interrupted(tab, old_run)
        assert consent is not None and consent.cancelled and not consent.resumable
        with pytest.raises(ApplyRefused, match="cancelled"):
            reopened.continue_run(tab, old_run)
        with pytest.raises(ValueError, match="cancelled"):
            restarted.operation_runs.resume(old_run)
        with pytest.raises(ValueError, match="already cancelled"):
            restarted.operation_runs.cancel(old_run)
        assert seeded.source_path.read_bytes() == original
    finally:
        restarted.close()

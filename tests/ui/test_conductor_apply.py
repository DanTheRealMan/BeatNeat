"""Preview a recording's conductor before writing it from desktop Review."""

import json
import os
from contextlib import closing
from datetime import UTC, datetime

import pytest
from mutagen.id3 import ID3
from tests.ui.test_uat_workflow import _select_and_approve
from tests.ui.test_v0861_repair_on_apply_ui import _damage
from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved, _different_audio, _idle
from tests.unit.automation.test_classical_review_apply import _cache_recording
from tests.unit.providers.test_musicbrainz_performance_roles import cache_performance

from beatneat.application.mutation_plan import serialize_mutation_manifest
from beatneat.application.uat_seed import _RECORDING_ID, seed_synthetic_uat
from beatneat.automation import apply_repairs
from beatneat.automation.service import AutomationService
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.conductor import ConductorPlan
from beatneat.ui import review_apply_controller
from beatneat.ui.conductor import conductor_note, conductor_reason
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_album_dialog import _confirmation
from beatneat.ui.server_review_apply import _review_confirmation


@pytest.mark.parametrize(
    "plan",
    [
        ConductorPlan("excluded", approval="full_auto", proof="position"),
        ConductorPlan("conflict", approval="unproven"),
        ConductorPlan("conflict"),
        ConductorPlan("present", existing="Personal spelling"),
        ConductorPlan("unknown"),
        ConductorPlan("unsupported"),
    ],
)
def test_skipped_conductor_keeps_the_exact_reason(plan):
    assert conductor_reason(plan) == plan.reason
    assert plan.reason in conductor_note(plan)
    if plan.existing:
        assert plan.existing in conductor_note(plan)


@pytest.mark.parametrize(
    "conflict",
    [
        "txxx",
        "performer",
        "apev2",
        "conductedby",
        "mp4_lowercase",
        "duplicate_conductor",
        "exact_values",
        "conductors",
        "spellings",
        "partial",
        "medley",
        "works",
        "qualified",
    ],
)
def test_desktop_apply_and_fill_keep_the_same_specific_reason_in_each_language(conflict):
    from beatneat.application.conductor import conductor_preview
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.release_fill_dialog import _notes

    plan = ConductorPlan("conflict", conflict=conflict)
    row = {"conductor": conductor_preview(plan), "notes": {"conductor": plan.reason}}
    assert conductor_reason(plan) == plan.reason
    assert plan.reason in _notes(row, detailed=True)
    for language in ("de", "es", "fr"):
        with using_catalog(load_catalog(language)):
            translated = conductor_reason(plan)
            assert translated and translated != plan.reason
            assert translated in _notes(row)
            assert translated in _notes(row, detailed=True)
            assert translated in conductor_note(plan)
            if plan.other_field:
                assert plan.other_field in translated


@pytest.mark.parametrize("proof", ["position", "fingerprint"])
def test_preview_distinguishes_what_confirmed_a_full_auto_recording(proof):
    plan = ConductorPlan(
        "ready",
        "vorbis",
        recording_id=_RECORDING_ID,
        decision_id="decision",
        evidence_digest="a" * 64,
        artist_id="33333333-3333-4333-8333-333333333333",
        canonical_name="Mira Dahl",
        value="Mira Dahl",
        source="canonical",
        approval="full_auto",
        proof=proof,
    )
    note = conductor_note(plan)
    assert "Full Auto" in note and proof in note
    assert "No linked work." in note and plan.reason in note


def _prepare(qtbot, tmp_path, *, bulk=False, researched=True):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-conductor-apply")
    songs = [seeded.source_path]
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"fill_missing_conductor": True, "apply_changes_immediately": True})
        if researched:
            with service.session_factory.begin() as session:
                cache_performance(
                    ProviderCacheRepository(session),
                    _RECORDING_ID,
                    now=datetime.now(UTC),
                    credited_name="M. Dahl",
                )
        if bulk:
            service.approve(seeded.source_path, seeded.candidate_id)
            songs.append(_approved(service, seeded, "Next.mp3", "Second Song", "Another Album"))
    window = MainWindow(create_session_factory(create_database(seeded.app_paths.database_path)))
    qtbot.addWidget(window)
    if not bulk:
        _select_and_approve(window)
    return window, seeded, songs


def _start(qtbot, window, songs):
    if len(songs) == 1:
        window.review_apply_controller.apply_review_selection()
    else:
        window.review_apply_controller.start_bulk_apply(tuple(songs), scope="selected")
    _idle(qtbot, window)


def _check_confirmation(spec):
    (row,) = [r for r in spec.rows if r.field == "Conductor"]
    assert row.before is None and row.after == "Mira Dahl"
    for text in (row.tooltip, " ".join(spec.steps)):
        assert "Mira Dahl is credited as M. Dahl." in text
        assert _RECORDING_ID in text
    assert "Conductor" in spec.summary


@pytest.mark.parametrize("bulk", [False, True])
def test_desktop_asks_even_with_immediate_apply(qtbot, tmp_path, monkeypatch, bulk):
    window, _, songs = _prepare(qtbot, tmp_path, bulk=bulk)
    originals = [path.read_bytes() for path in songs]
    shown = []

    def decline(_parent, spec, **_kwargs):
        shown.append(spec)
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    _start(qtbot, window, songs)
    assert len(shown) == 1, window.review_page.review_action_status.text()
    _check_confirmation(shown[0])
    if bulk:
        assert any("Next.mp3" in line and "Review" in line for line in shown[0].steps)
    assert [path.read_bytes() for path in songs] == originals


@pytest.mark.parametrize("researched", [False, True])
def test_server_and_album_show_evidence_or_skip_without_a_false_change(qtbot, tmp_path, researched):
    window, _, _ = _prepare(qtbot, tmp_path, researched=researched)
    manifest, _ = window.review_apply_controller._selected_file_manifest()
    preview = {
        "plan": {"members": [{"manifest": json.loads(serialize_mutation_manifest(manifest))}]},
        "path_change_holds": [],
        "skipped_occupied_destinations": [],
        "recovery_capacity": {"planned_bytes": 1234, "low_disk_warning": False, "allowed": True},
        "backup_retained": True,
    }
    for spec in (
        _confirmation(preview),
        _review_confirmation(preview, [manifest], {}, keeping_current_cover=False),
    ):
        if researched:
            _check_confirmation(spec)
        else:
            assert all(row.field != "Conductor" for row in spec.rows)
            assert "Needs research first" in spec.summary
            assert _RECORDING_ID in " ".join(spec.steps)


@pytest.mark.parametrize(
    ("bulk", "change"),
    [
        (False, "setting"),
        (True, "evidence"),
        (False, "spelling"),
        (True, "approval"),
        (False, "bytes"),
        (False, "confirmed"),
        (True, "confirmed"),
    ],
)
def test_local_apply_rechecks_the_conductor_after_confirmation(
    qtbot, tmp_path, monkeypatch, bulk, change
):
    window, seeded, songs = _prepare(qtbot, tmp_path, bulk=bulk)
    originals = [path.read_bytes() for path in songs]
    shown = []

    def accept(_parent, spec, **_kwargs):
        shown.append(spec)
        with closing(AutomationService.open(seeded.app_paths)) as service:
            if change == "setting":
                service.update_settings({"fill_missing_conductor": False})
            elif change == "evidence":
                _cache_recording(service)
            elif change == "spelling":
                ArtistNameAuthorityStore(service.session_factory).set_override(
                    artist_spelling_key("Mira Dahl"), "Mira DAHL"
                )
            elif change == "approval":
                with service.session_factory.begin() as session:
                    assert IdentificationReviewRepository(session).withdraw_approval(songs[0])
            elif change == "bytes":
                stat = songs[0].stat()
                originals[0] = _different_audio(originals[0])
                songs[0].write_bytes(originals[0])
                os.utime(songs[0], ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return True

    monkeypatch.setattr(review_apply_controller, "confirm_write", accept)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args, **kwargs: None)
    _start(qtbot, window, songs)
    assert len(shown) == 1
    _check_confirmation(shown[0])
    if change == "confirmed":
        assert ID3(songs[0])["TPE3"].text == ["Mira Dahl"]
        if bulk:
            assert "TPE3" not in ID3(songs[1])
    else:
        assert [path.read_bytes() for path in songs] == originals
        status = window.review_page.review_action_status
        if change not in {"approval", "bytes"}:
            assert "conductor" in (status.text() + status.toolTip()).lower()


def test_setting_off_preserves_immediate_apply(qtbot, tmp_path, monkeypatch):
    window, _, songs = _prepare(qtbot, tmp_path)
    manifest, _ = window.review_apply_controller._selected_file_manifest()
    assert manifest.managed_values.conductor.value == "Mira Dahl"
    window.settings_controls.accuracy_evidence_settings.controls[
        "fill_missing_conductor"
    ].setChecked(False)
    window.save_settings()
    manifest, _ = window.review_apply_controller._selected_file_manifest()
    assert manifest.managed_values.conductor is None
    monkeypatch.setattr(
        review_apply_controller, "confirm_write", lambda *_args, **_kwargs: pytest.fail()
    )
    _start(qtbot, window, songs)
    tags = ID3(songs[0])
    assert tags["TIT2"].text == ["Synthetic Verified Title"]
    assert "TPE3" not in tags


@pytest.mark.parametrize("bulk", [False, True])
def test_a_conductor_setting_change_during_repairs_puts_back_the_repairs(
    qtbot, tmp_path, monkeypatch, bulk
):
    window, seeded, songs = _prepare(qtbot, tmp_path, bulk=bulk)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        _damage(service, songs[0], "truncated_final_frame")
    original = [path.read_bytes() for path in songs]
    shown = []
    repaired = []
    run_repairs = apply_repairs.run_repairs

    def accept(_parent, spec, **_kwargs):
        shown.append(spec)
        return True

    def switch_off(service, *args, **kwargs):
        done = run_repairs(service, *args, **kwargs)
        repaired.extend(done)
        with service.session_factory.begin() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.read().model_copy(update={"fill_missing_conductor": False}))
        return done

    monkeypatch.setattr(apply_repairs, "run_repairs", switch_off)
    monkeypatch.setattr(review_apply_controller, "confirm_write", accept)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *args, **kwargs: None)
    _start(qtbot, window, songs)
    assert len(shown) == 1
    _check_confirmation(shown[0])
    assert repaired
    assert [path.read_bytes() for path in songs] == original

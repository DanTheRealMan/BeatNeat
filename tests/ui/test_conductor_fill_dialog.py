"""Fill in Library shows the exact recording and preserves the reviewed conductor choice."""

from contextlib import closing
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_conductor_approval import automatic, automatic_position
from tests.unit.application.test_disc_titles import DISC, cache_release, release
from tests.unit.automation.test_conductor_fill import origin as origin
from tests.unit.automation.test_conductor_fill import song as song
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor

from beatneat.audio.disc_titles import read_disc_title
from beatneat.automation.service import AutomationService
from beatneat.ui.release_fill_dialog import ReleaseFillDialog


def _dialog(qtbot, service, tracks=(), *, disc=False, confirm=pytest.fail):
    selected = [(row["inventory_id"], Path(row["path"])) for row in tracks]
    dialog = ReleaseFillDialog(
        lambda: service,
        track_source=lambda: iter(selected),
        selected_count=len(selected),
        disc=disc,
        sorts=False,
        conductor=True,
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def _preview(qtbot, dialog):
    dialog.preview.click()
    qtbot.waitUntil(
        lambda: (
            not dialog._runner.busy
            and dialog._run.get("status") == "completed"
            and dialog.table.model().rowCount() > 0
        ),
        timeout=20000,
    )


def test_whole_library_filter_invalidates_confirmation_and_leaves_disc_titles_eligible(
    qtbot, tmp_path, monkeypatch
):
    seed = automatic(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"fill_missing_disc_titles": True})
        cache_release(service, release())
        dialog = _dialog(qtbot, service, disc=True, confirm=lambda *_: True)
        assert dialog.scope.currentData() == "whole_library" and not dialog.only_manual.isChecked()
        _preview(qtbot, dialog)
        first = dialog._report
        assert not first["conductor_only_manual"]
        assert first["fields_changed"] == {"disc_title": 1, "conductor": 1}
        assert "Full Auto with proof 1" in dialog.conductor_counts.text()
        assert "fingerprint" in dialog.detail.text()
        assert dialog.write.isEnabled()
        dialog.only_manual.click()
        assert not dialog.write.isEnabled() and not dialog._report
        assert not dialog.detail.text() and not dialog.summary.text()
        _preview(qtbot, dialog)
        assert dialog._report["conductor_only_manual"]
        assert dialog._report["fields_changed"] == {"disc_title": 1}
        assert dialog._report["confirmation_id"] != first["confirmation_id"]
        assert "Only songs I approved myself" in dialog.detail.text()
        assert "Filtered out 1" in dialog.conductor_counts.text()
        with qtbot.waitSignal(dialog.changed, timeout=20000):
            dialog.write.click()
        assert dialog._report["written"] == 1
        tags = ID3(seed.source_path)
        assert "TPE3" not in tags and read_disc_title(tags, kind="id3") == DISC


def test_selected_song_rechecks_changed_research_at_confirmation(qtbot, song):
    service, path, selection, save = song
    original = path.read_bytes()
    save()

    def confirm(_parent, _spec):
        save(credited_name="M. Dahl")
        return True

    dialog = _dialog(qtbot, service, selection["tracks"], confirm=confirm)
    dialog.only_manual.click()
    _preview(qtbot, dialog)
    assert dialog._report["conductor_only_manual"]
    with qtbot.waitSignal(dialog.changed, timeout=20000):
        dialog.write.click()
    qtbot.waitUntil(lambda: not dialog._runner.busy, timeout=15000)
    assert dialog._report["written"] == 0 and path.read_bytes() == original
    assert dialog.retry.isEnabled()
    dialog.retry.click()
    qtbot.waitUntil(dialog.write.isEnabled, timeout=20000)
    assert dialog._report["conductor_only_manual"]
    assert "credited as M. Dahl" in dialog.detail.text()


def test_credit_and_approval_counts_show_the_context_of_a_conductor_without_a_work(qtbot, song):
    service, path, selection, save = song
    original = path.read_bytes()
    save(relations=[_conductor(**{"target-credit": "M. Dahl"})])
    shown = []
    dialog = _dialog(
        qtbot, service, selection["tracks"], confirm=lambda parent, spec: shown.append(spec)
    )
    dialog.resize(760, 550)
    _preview(qtbot, dialog)
    assert dialog.table.model().index(0, 4).data() == "Mira Dahl"
    assert dialog.table.viewport().height() >= dialog.table.rowHeight(0)
    assert dialog.conductor_counts.isVisible()
    assert "No linked work 1 of 1" in dialog.conductor_counts.text()
    row = dialog._report["items"][0]
    for part in (
        "Mira Dahl",
        "credited as M. Dahl",
        "No linked work",
        row["conductor"]["recording_id"],
    ):
        assert part in dialog.detail.text()
    # Clearing the presentation must not remove evidence from the confirmation.
    dialog.conductor_counts.clear()
    dialog.write.click()
    (spec,) = shown
    assert "Approved by you 1" in spec.summary and "No linked work 1" in spec.summary
    assert "songs with an orchestra" in spec.summary
    assert spec.rows[0].field == "Conductor"
    assert row["conductor"]["recording_id"] in spec.rows[0].tooltip
    assert path.read_bytes() == original


def test_a_filter_change_while_confirming_never_submits_the_old_preview(qtbot, song):
    service, path, selection, save = song
    original = path.read_bytes()
    save()

    def confirm(dialog, _spec):
        dialog.only_manual.click()
        return True

    dialog = _dialog(qtbot, service, selection["tracks"], confirm=confirm)
    _preview(qtbot, dialog)
    dialog.write.click()
    assert not dialog._runner.busy and not dialog.write.isEnabled()
    assert dialog.only_manual.isChecked() and not dialog.conductor_counts.text()
    assert path.read_bytes() == original


def test_unproven_automatic_approval_stays_visible_and_unwritable(qtbot, tmp_path, monkeypatch):
    seed = automatic_position(tmp_path, monkeypatch)
    with closing(AutomationService.open(seed.app_paths)) as service:
        dialog = _dialog(qtbot, service)
        _preview(qtbot, dialog)
        assert not dialog.write.isEnabled()
        text = dialog.conductor_counts.text()
        assert "Full Auto with proof 0" in text and "Full Auto without proof 1" in text
        assert "Check in Review 0" in text
        assert "Full Auto found the work, but not exactly this recording." in dialog.detail.text()
        assert dialog.kind.currentData() == "left_out"
        cache_release(service, release())
        _preview(qtbot, dialog)
        assert dialog.write.isEnabled()
        assert "position on the release" in dialog.detail.text()
        assert "Full Auto with proof 1" in dialog.conductor_counts.text()


def test_repeated_conductor_is_explained_in_the_preview(qtbot, song):
    service, _, selection, save = song
    save(relations=[_conductor(), _conductor()])
    dialog = _dialog(qtbot, service, selection["tracks"])
    _preview(qtbot, dialog)
    assert "same conductor more than once" in dialog.detail.text()
    assert not dialog.write.isEnabled()


def test_conductor_skip_reasons_keep_requested_counts_separate(qtbot, song):
    service, _, selection, save = song
    dialog = _dialog(qtbot, service, selection["tracks"])
    _preview(qtbot, dialog)
    assert not dialog.write.isEnabled()
    assert "Need research 1" in dialog.conductor_counts.text()
    assert "No current performance credits" in dialog.detail.text()
    save(relations=[])
    _preview(qtbot, dialog)
    assert "Need research 0" in dialog.conductor_counts.text()
    assert "No known conductor 1" in dialog.conductor_counts.text()
    assert "MusicBrainz lists no conductor" in dialog.detail.text()
    assert dialog.kind.currentData() == "unchanged"


def test_interrupted_manual_only_preview_keeps_its_choice_on_reopen(qtbot, song, monkeypatch):
    from tests.ui.test_release_fill_resume import _interrupt

    from beatneat.automation.release_fill import PREVIEW

    service, path, selection, save = song
    save()
    _interrupt(service, monkeypatch, PREVIEW, {**selection, "conductor_only_manual": True}, True)
    dialog = _dialog(qtbot, service)
    qtbot.waitUntil(dialog.resume.isEnabled, timeout=15000)
    assert dialog.only_manual.isChecked()
    dialog.resume.click()
    qtbot.waitUntil(dialog.write.isEnabled, timeout=20000)
    assert dialog.only_manual.isChecked() and dialog._report["conductor_only_manual"]
    assert path.name in dialog.detail.text()

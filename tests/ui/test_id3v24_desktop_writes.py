"""The desktop's own Apply, Fill and cover writes change and keep the tag version for the list."""

from contextlib import closing
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TXXX
from tests.ui.test_uat_workflow import _select_and_approve
from tests.ui.test_v0863_bulk_apply_hardening_ui import _idle, _window
from tests.ui.test_v0864_kodi_notes_ui import _confirmations
from tests.ui.test_v0864_preview_reservations_ui import _choose_cover, _embed
from tests.unit.application.test_song_artist_plan import IDS, NAMES, duet_seed
from tests.unit.automation import test_sort_guest_changes as guests
from tests.unit.automation.test_sort_names_apply import _confirm, _preview

from beatneat.automation.service import AutomationService
from beatneat.ui import review_apply_controller
from beatneat.ui.release_fill_dialog import ReleaseFillDialog

LISTS = {"featured_artist_policy": "include_featured", "fill_missing_song_artists": True}
SWITCH = {**LISTS, "song_artists_id3v24": True}
WARNING = "1 file changes to ID3v2.4 for the separate artists."


def _tags(path):
    return ID3(path, translate=False)


@pytest.fixture
def older(tmp_path, monkeypatch):
    """A duet whose MP3 has an ID3v2.3 tag."""
    seed = duet_seed(tmp_path, monkeypatch, id3_version=3)
    assert _tags(seed.source_path).version[1] == 3
    return seed


@pytest.mark.parametrize("strategy", ["full_file", "database_history"])
def test_desktop_apply_asks_changes_the_version_and_undoes_every_byte(
    qtbot, older, monkeypatch, strategy
):
    original = older.source_path.read_bytes()
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    window = _window(
        qtbot, older, backup_strategy=strategy, apply_changes_immediately=True, **SWITCH
    )
    _select_and_approve(window)
    window.review_apply_controller.apply_review_selection()
    _idle(qtbot, window)
    (spec,) = shown
    (row,) = [row for row in spec.rows if row.field == "Tag version"]
    assert (row.before, row.after) == ("ID3v2.3", "ID3v2.4")
    assert any(problem.startswith(WARNING) for problem in spec.problems)
    receipt = window._last_file_receipt
    assert receipt is not None, window.review_page.review_action_status.text()
    tags = _tags(receipt.target_path)
    assert tags.version[1] == 4 and tags["TXXX:ARTISTS"].text == list(NAMES)
    assert tags["TXXX:MusicBrainz Artist Id"].text == list(IDS)
    window.review_apply_controller.undo_last_file_changes()
    _idle(qtbot, window)
    qtbot.waitUntil(older.source_path.is_file, timeout=30_000)
    assert older.source_path.read_bytes() == original


def test_desktop_apply_without_the_choice_keeps_the_older_tag(qtbot, older, monkeypatch):
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    window = _window(qtbot, older, **LISTS)
    _select_and_approve(window)
    window.review_apply_controller.apply_review_selection()
    _idle(qtbot, window)
    assert not any(row.field == "Tag version" for row in shown[0].rows)
    assert not any("ID3v2.4" in problem for problem in shown[0].problems)
    tags = _tags(window._last_file_receipt.target_path)
    assert tags.version[1] == 3 and "TXXX:ARTISTS" not in tags


def test_desktop_fill_previews_and_writes_the_new_version(qtbot, older):
    shown = []
    path = older.source_path
    with closing(AutomationService.open(older.app_paths)) as service:
        service.update_settings(LISTS)
        service.approve(path, older.candidate_id)
        path = Path(_confirm(service, older, _preview(service, older))["target_path"])
        assert _tags(path).version[1] == 3
        service.update_settings(SWITCH)
        inventory_id = service.get_inventory(path)["id"]
        dialog = ReleaseFillDialog(
            lambda: service,
            track_source=lambda: ((inventory_id, path),),
            selected_count=1,
            disc=False,
            sorts=False,
            artists=True,
            confirm=lambda _parent, spec: shown.append(spec) or True,
        )
        qtbot.addWidget(dialog)
        dialog.show()
        dialog.preview.click()
        qtbot.waitUntil(dialog.write.isEnabled, timeout=20_000)
        dialog.write.click()
        # Only then read the song: Windows locks it while it is written.
        qtbot.waitUntil(lambda: dialog._report.get("written") == 1, timeout=30_000)
        assert _tags(path).version[1] == 4
        (spec,) = shown
        assert [row.field for row in spec.rows] == ["Separate artists", "Tag version"]
        assert any(problem.startswith(WARNING) for problem in spec.problems)
        assert _tags(path)["TXXX:ARTISTS"].text == list(NAMES)
        qtbot.waitUntil(dialog.close, timeout=30_000)


@pytest.mark.parametrize("with_list, version", [(True, 4), (False, 3)])
def test_a_desktop_cover_keeps_the_version_for_the_list_with_both_options_off(
    qtbot, tmp_path, monkeypatch, with_list, version
):
    """The list itself keeps the version. Without one a cover saves ID3v2.3, as before."""
    write = guests._song

    def newer(path, *args, **_options):
        write(path, *args, id3_version=3)
        tags = ID3(path)
        if with_list:
            tags.add(TXXX(encoding=3, desc="ARTISTS", text=list(NAMES)))
        tags.save(path, v2_version=4)

    monkeypatch.setattr(guests, "_song", newer)
    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    before = path.read_bytes()
    assert _tags(path).version[1] == 4
    window = _window(qtbot, seed, embed_artwork=True, confirm_artwork_replacement=True)
    assert not window._user_settings.fill_missing_song_artists
    assert not window._user_settings.song_artists_id3v24
    _choose_cover(window)
    assert not _embed(qtbot, window, monkeypatch)
    tags = _tags(path)
    assert path.read_bytes() != before and tags.getall("APIC")
    assert tags.version[1] == version
    assert [frame.text for frame in tags.getall("TXXX:ARTISTS")] == [list(NAMES)] * with_list

"""Older playlist ranges stay literal until the person opts in."""

import pytest
from sqlalchemy import select
from tests.ui.plex_playlist_page import LATE, PlaylistService, playlist_page, settle
from tests.unit.application.library_statistics_support import Track, add_root, seed_tracks

from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput, PlaylistRule


@pytest.mark.parametrize(("low", "high", "value"), [(170, 190, 90), (65, 80, 142)])
def test_tempo_variants_are_optional_and_use_both_bounds(tmp_path, low, high, value):
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "music"
    add_root(engine, root)
    seed_tracks(engine, root, [Track(f"{i}.mp3") for i in range(4)])
    with create_session_factory(engine).begin() as session:
        rows = session.scalars(select(InventoryRecordModel).order_by(InventoryRecordModel.id)).all()
        for row, tempo in zip(rows, [value, low, 110, None], strict=True):
            row.playlist_audio_ready = True
            row.playlist_bpm = tempo
        session.flush()

        def selected(rule):
            recipe = PlaylistRecipeInput(name="Pace", rule=rule)
            return {track.id for track in select_playlist_tracks(session, recipe, root).tracks}

        original = PlaylistRule(bpm_min=low, bpm_max=high)
        assert "bpm_variants" not in original.model_dump()
        assert selected(original) == {rows[1].id}
        expanded = PlaylistRule(bpm_min=low, bpm_max=high, bpm_variants=True)
        assert selected(expanded) == {rows[0].id, rows[1].id}
    engine.dispose()


def test_empty_preview_suggests_only_an_explicit_edit(qtbot):
    service = PlaylistService(after=[], report={"half_double_tempo_matches": 1200})
    page, _ = playlist_page(qtbot, service)
    page.recipe.setCurrentIndex(page.recipe.findData(LATE))
    settle(qtbot, page)
    choice = page.rules.bpm_variants
    assert choice.text() == "Count half and double tempo too" and not choice.isChecked()
    said = page._report_words(page._preview)[1]
    assert said.startswith(f"1,200 songs match with “{choice.text()}” in the BPM rule.")
    page.rules.bpm_variants.click()
    settle(qtbot, page)
    changed = service.named(".preview")[-1]["recipe"]["rule"]
    assert changed["bpm_variants"] is True
    assert "half and double" not in page._report_words(page._preview)[1]
    # 0.9.12: without the count the page promises nothing.
    service.report = {}
    page.rules.bpm_variants.click()
    settle(qtbot, page)
    assert "half and double" not in page._report_words(page._preview)[1]
    page.rules.set_rule(changed)
    assert page.rules.bpm_variants.isChecked()
    page.rules.remove_rule("bpm")
    assert "bpm_variants" not in page.rules.rule()
    assert not page.rules.bpm_variants.isChecked()
    assert not service.writes

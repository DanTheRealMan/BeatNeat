"""Desktop for 0.7.91: rules (ay)-(bn) (second set) and the groups 34-36
findings in Settings > Naming below the rulings of 0.7.90: saved, reloaded, in the settings
reference with their informationals and found by the Settings search."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0791_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.curation_rule_0790_settings import ROWS as RULINGS_1030
from beatneat.ui.curation_rule_0791_settings import ROWS as ALL_ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

# 0.7.92 appends the rulings (bu)-(by) to the same group (tests/ui/test_v0792_settings.py).
ROWS = tuple(row for row in ALL_ROWS if row.field in V0791_PROFILE_FIELDS)

_COMBOS: dict[str, str] = {
    "album_choice_unordered_single_hits_collection": "review",
    "album_choice_later_main_edition_date": "edition_date",
    "album_choice_machine_renamed_file_name": "file_name",
    "album_choice_instrumental_file_name": "tags",
    "album_choice_credited_name": "performer",
    "album_choice_showcase_group_album": "various_artists",
    "album_choice_debut_edition_country": "earliest_date",
    "album_choice_new_mix_rerelease": "original_date",
    "album_choice_va_library_copy_evidence": "keep_with_copy",
    "album_choice_unordered_single_compilation": "compilation",
    "album_choice_debut_singles_collection": "collection",
    "album_choice_album_before_single": "single",
    "album_choice_reissue_only_catalog_date": "catalog_date",
    "album_artist_accompaniment_credit": "as_credited",
    "approved_copy_contradictions": "report_only",
    "album_choice_library_fingerprint_holds": "report",
    "album_choice_track_position_edition": "proposed_release",
    "approved_album_spelling": "as_researched",
    "album_title_source": "release_group_title",
    "album_choice_tag_year_original": "research_order",
    "album_choice_title_song_soundtrack": "composer",
    "album_choice_soundtrack_edit_single": "soundtrack",
    "album_choice_studio_cast_album": "release_credit",
    "album_choice_edit_b_side_parent": "soundtrack",
    "album_choice_long_version": "research_order",
    "album_choice_classical_va_copy": "keep_with_copy",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in ROWS} == set(_COMBOS) == set(V0791_PROFILE_FIELDS)
    for field in V0791_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        assert "owner" not in (details.decides + details.default).lower(), field
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert {value for _label, value in row.choices} == SETTING_DETAILS[
            row.field
        ].option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_follow_the_0790_rulings_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.curation_rule_0791_settings
    last_1030 = _form_row(
        window.settings_controls.curation_rule_0790_settings.controls[RULINGS_1030[-1].field]
    )
    assert last_1030 is not None
    first = _form_row(group.controls[ROWS[0].field])
    assert first is not None
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, RULINGS_1030[-1].field, *(row.field for row in ROWS))
    for row in ROWS:
        control = group.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), row.field), row.field
        placed = _form_row(control)
        assert placed is not None and placed[1] == row.label
        control.setCurrentIndex(control.findData(_COMBOS[row.field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _COMBOS.items():
        assert getattr(saved, field) == value, field
    reloaded, _factory = _window(qtbot, tmp_path)
    reloaded_values = reloaded.settings_controls.curation_rule_0791_settings.values()
    assert {field: reloaded_values[field] for field in _COMBOS} == _COMBOS


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "Kenny Rogers",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single and hits collection, unorderable",
        ),
        (
            "NSYNC",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Song added on a later main edition",
        ),
        (
            "chart folder",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Machine-renamed "
            "file name",
        ),
        (
            "a cappella",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Instrumental in the file name",
        ),
        (
            "Bill Parsons",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Credited name or performer",
        ),
        (
            "QB's Finest",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Label showcase album",
        ),
        (
            "Herman's Hermits",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Albums of two countries",
        ),
        (
            "Magic Carpet Ride",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Re-release with a new mix",
        ),
        (
            "reopen",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Approved copy on a VA compilation",
        ),
        (
            "Santa Baby",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single and VA compilation, unorderable",
        ),
        (
            "Kitty Wells",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Debut LP of collected singles",
        ),
        (
            "Night Train",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Album before the single",
        ),
        (
            "Marty Robbins",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Only a later CD catalogued",
        ),
        (
            "Neil Sedaka",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Orchestra in the album artist",
        ),
        (
            "contradiction",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Approved copies a later decision contradicts",
        ),
        (
            "Chromaprint",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Unresolved rows against library copies",
        ),
        (
            "track number",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Track position of an original",
        ),
        (
            "split album",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Approved album spelling",
        ),
        ("Rated R", "Albums and releases  \N{RIGHTWARDS ARROW}  Album title source"),
        (
            "re-recording",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Re-recordings against the tag year",
        ),
        (
            "Goldfinger",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Title song on a composer's soundtrack",
        ),
        (
            "Word Up",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single before a soundtrack of edits",
        ),
        ("Bali Ha'i", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Studio-cast album"),
        (
            "Roxy Music",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Soundtrack edit of a B-side",
        ),
        ("Der Kommissar", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Long version"),
        (
            "Hallelujah Chorus",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Classical excerpt on a VA copy",
        ),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]


def test_the_desktop_approval_records_the_librarys_album_spelling(
    qtbot: Any, tmp_path: Path
) -> None:
    """The desktop converges the album title (and the credit) into the values its approval
    records, as the service does: Apply writes exactly the approved values, which the
    transaction's durable authority requires. Locked fields keep the file's values."""

    window, session_factory = _window(qtbot, tmp_path)
    with session_factory.begin() as session:
        for index in range(3):
            peer = tmp_path / f"peer-{index}.mp3"
            session.add(
                InventoryRecordModel(
                    path=str(peer),
                    normalized_path=normalize_path(peer),
                    filename=peer.name,
                    size_bytes=1,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                    album="The Velvet Rope",
                    album_artist="Janet Jackson",
                    artist="Janet Jackson",
                    title=f"Track {index}",
                    artwork_count=0,
                )
            )
    item = SimpleNamespace(current_album=None, current_album_artist=None, current_artist=None)
    candidate = SimpleNamespace(
        provider="musicbrainz",
        album_artist="Janet Jackson",
        release_group_id=None,
        inventory_record_id=-1,
    )

    assert window.review_fields_controller.converged_approval_values(
        item, candidate, "Janet Jackson", "Velvet Rope"
    ) == (
        "Janet Jackson",
        "The Velvet Rope",
    )
    window.review_page.lock_album_field_checkbox.setChecked(True)
    assert window.review_fields_controller.converged_approval_values(
        item, candidate, "Janet Jackson", "Velvet Rope"
    ) == (
        "Janet Jackson",
        "Velvet Rope",
    )


def test_a_stale_review_row_shows_nothing_instead_of_raising(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row whose file another window moved or restored (a standardized move, an Undo) is no
    longer in the inventory: selecting it clears the inspector instead of raising "Unknown
    inventory path" in the Qt event loop (the 0.7.90 and 0.7.91 matrix flake of
    test_seeded_standardized_move_and_restart_undo_restore_path_and_bytes)."""

    from PySide6.QtWidgets import QListWidget, QTableView

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui.main_window import MainWindow

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-stale-row")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    assert navigation is not None and queue is not None
    navigation.setCurrentRow(Workspace.REVIEW)
    assert queue.model().rowCount() == 1

    def moved(_self: object, path: Path, **_kwargs: object) -> list[Any]:
        raise ValueError(f"Unknown inventory path: {path}")

    monkeypatch.setattr(IdentificationReviewRepository, "list_current_candidates", moved)
    queue.selectRow(0)
    window.review_selection_controller.on_review_selection_changed()

    assert window.review_selection.review_path is None
    assert window.review_selection.candidates == []


def test_a_row_moved_between_its_candidates_and_its_approval_shows_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.14: the same race one read later. A write (a standardized move) committed between
    reading the row's candidates and reading its approval, so the approval read found no
    inventory row; Linux CI raised in the event loop in
    test_seeded_standardized_move_and_restart_undo_restore_path_and_bytes."""

    from PySide6.QtWidgets import QListWidget, QTableView

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.ui.main_window import MainWindow

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-moved-approval")
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    navigation = window.findChild(QListWidget, "navigationRail")
    queue = window.findChild(QTableView, "reviewQueueTable")
    assert navigation is not None and queue is not None
    navigation.setCurrentRow(Workspace.REVIEW)
    assert queue.model().rowCount() == 1

    def moved(_self: object, path: Path, _candidate_id: object) -> object:
        raise ValueError(f"Unknown inventory path: {path}")

    monkeypatch.setattr(IdentificationReviewRepository, "get_approved_decision", moved)
    queue.selectRow(0)
    window.review_selection_controller.on_review_selection_changed()

    assert window.review_selection.review_path is None
    window.close()

"""Desktop for 0.7.86: the representative-cover rows of Settings > Artwork and the size rule's row
of Settings > Library (saved, reloaded, referenced, found by the search), and Write Cover Only's
Find a Representative Image, which lists the candidates marked representative.

Synthetic UAT sandbox, fake representative sources and image clients; no network.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget
from tests.ui.test_v0771c_cover_only_dialog import (  # noqa: F401
    _apply,
    _open_page,
    _picker,
    _review,
    _wait,
    seeded,
    service,
)
from tests.unit.automation.test_v0764_reviewed_cover_kept_album import _use_artwork
from tests.unit.automation.test_v0765_reviewed_cover_repair import _ImageClient, _NoDiscovery
from tests.unit.automation.test_v0786_representative_covers import (
    _ORGAN,
    _ORGAN_URL,
    _representative,
)

from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.settings_profile import (
    V0786_PROFILE_FIELDS,
    V0860_SHOW_POSTER_PROFILE_FIELDS,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.representative_cover import representative_types
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.generated_cover import GeneratedCoverImageClient
from beatneat.ui.cover_only_dialog import CoverSourcePicker, candidate_caption, cover_write_spec
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.representative_cover_settings import (
    ROW_LABELS,
    RepresentativeCoverSettingsGroup,
)
from beatneat.ui.rereview_settings import ROW_LABELS as REREVIEW_LABELS
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.write_confirmation import WriteConfirmationPanel


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def test_every_setting_has_a_row_a_reference_and_details_with_an_example() -> None:
    labels = {
        **{
            field: label
            for field, label in ROW_LABELS.items()
            # 0.7.90 (part B): the generated cover text (test_v0790b_settings.py); 0.7.95
            # (ruling ck): film or TV tie-ins (test_v0795_settings.py).
            if field
            not in {"representative_generated_cover_text", "representative_cover_tie_in"}
            | V0860_SHOW_POSTER_PROFILE_FIELDS
        },
        "reviewed_cover_below_minimum": REREVIEW_LABELS["reviewed_cover_below_minimum"],
    }
    assert set(labels) == set(V0786_PROFILE_FIELDS)
    for field, label in labels.items():
        reference = SETTINGS_BY_FIELD[field]
        assert reference.label == label and reference.governs.strip()
        details = SETTING_DETAILS[field]
        assert "owner" not in (details.decides + details.default).lower()
        assert len(details.example) >= 100, field
    assert "1949 78-rpm" in SETTING_DETAILS["reviewed_cover_below_minimum"].example
    assert "1949 78-rpm" in SETTING_DETAILS["reviewed_cover_min_pixels"].example
    assert SETTINGS_BY_FIELD["reviewed_cover_min_pixels"].label == (
        "Reviewed covers: preferred minimum size"
    )


def test_show_poster_source_is_off_and_can_be_saved(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.representative_cover_settings
    assert group.values()["artwork_show_posters_enabled"] is False
    button = window.findChild(QCheckBox, "artworkShowPostersCheckBox")
    assert button is not None and button.accessibleName() and not button.isChecked()
    button.setChecked(True)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.artwork_show_posters_enabled is True
    assert SETTINGS_BY_FIELD["artwork_show_posters_enabled"].label == "Look for show posters"
    assert "Example Hall" in SETTING_DETAILS["artwork_show_posters_enabled"].example


def test_the_kind_list_keeps_order_and_checks(qtbot: Any) -> None:
    group = RepresentativeCoverSettingsGroup(
        UserSettings(representative_cover_kinds=["keyword_image", "artist_album"])
    )
    qtbot.addWidget(group.kinds_panel)
    assert group.kind_order() == ["keyword_image", "artist_album"]
    assert group.kinds.item(2).checkState() == Qt.CheckState.Unchecked  # artist_photo, unchecked
    group.kinds.setCurrentRow(1)
    group.move_up.click()
    assert group.kind_order() == ["artist_album", "keyword_image"]
    group.kinds.item(2).setCheckState(Qt.CheckState.Checked)
    group.kinds.setCurrentRow(2)
    group.move_down.click()  # already last: nothing moves
    assert group.kind_order() == ["artist_album", "keyword_image", "artist_photo"]
    values = group.values()
    assert values["representative_cover_generated"] is True
    assert values["representative_cover_license"] == "free"
    assert values["full_auto_representative_covers"] == "pins_only"


def test_cover_confirmation_displays_the_poster_credit_and_links(qtbot: Any) -> None:
    panel = WriteConfirmationPanel(
        cover_write_spec(
            {
                "show_poster_credit": {
                    "attribution": "Example print by A. Example <Studio>",
                    "source": "https://commons.wikimedia.org/wiki/File:Example-poster.png",
                    "license_name": "CC BY-SA 4.0",
                    "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
                    "attribution_required": True,
                }
            }
        )
    )
    qtbot.addWidget(panel)
    label = panel.findChild(QLabel, "writeConfirmationCredit")
    assert label is not None and label.openExternalLinks()
    assert "A. Example &lt;Studio&gt;" in label.text()
    assert "https://creativecommons.org/licenses/by-sa/4.0/" in label.text()
    assert "https://commons.wikimedia.org/wiki/File:Example-poster.png" in label.text()
    assert "Keep this credit with any copy you share" in label.text()


def test_cover_confirmation_filters_untrusted_links_and_optional_credit() -> None:
    spec = cover_write_spec(
        {
            "show_poster_credit": {
                "attribution": "Example print, Public domain",
                "source": "https://commons.wikimedia.org.example.test/wiki/File:Poster.jpg",
                "license_name": "Public domain",
                "license_url": "file:///synthetic/invalid",
                "attribution_required": False,
            }
        }
    )
    assert spec.credit is not None
    assert spec.credit.links == ()
    assert not spec.credit.notice


def test_poster_picker_links_the_selected_commons_source_page(qtbot: Any) -> None:
    source = "https://commons.wikimedia.org/wiki/File:Example-poster.png"
    poster = ArtworkCandidate(
        image=CoverArtImage(
            image_id=1,
            image_url=_ORGAN_URL,
            thumbnail_urls=(),
            types=representative_types("show_poster"),
            front=False,
            back=False,
            approved=True,
            comment="Example print",
            provider_key="wikimedia",
            provider_url=source,
        ),
        thumbnail=None,
    )
    picker = CoverSourcePicker(("discovered",))
    qtbot.addWidget(picker)
    picker.set_discovery(ArtworkDiscovery(None, (poster,)), None, "Poster found")
    picker.show()

    link = picker.findChild(QLabel, "coverSourcePosterSource")
    assert link is not None and link.isVisible()
    assert link.openExternalLinks() and source in link.text()
    picker.set_discovery(None, None, "")
    assert not link.isVisible()


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.representative_cover_settings
    assert window.findChild(QListWidget, "representativeCoverKindsList") is group.kinds
    group.kinds.item(0).setCheckState(Qt.CheckState.Unchecked)
    group.generated.setChecked(False)
    license_combo = window.findChild(QComboBox, "representativeCoverLicenseComboBox")
    full_auto = window.findChild(QComboBox, "fullAutoRepresentativeCoversComboBox")
    below = window.findChild(QComboBox, "reviewedCoverBelowMinimumComboBox")
    assert license_combo is not None and full_auto is not None and below is not None
    assert below.currentData() == "allow_when_no_larger"
    license_combo.setCurrentIndex(license_combo.findData("public_domain"))
    full_auto.setCurrentIndex(full_auto.findData("never"))
    below.setCurrentIndex(below.findData("refuse"))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.representative_cover_kinds == ["artist_photo", "keyword_image"]
    assert saved.representative_cover_generated is False
    assert saved.representative_cover_license == "public_domain"
    assert saved.full_auto_representative_covers == "never"
    assert saved.reviewed_cover_below_minimum == "refuse"
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.representative_cover_settings.kind_order() == [
        "artist_photo",
        "keyword_image",
    ]


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "representative cover",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Representative covers: kinds",
        ),
        (
            "creative commons",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Representative covers: "
            "Wikimedia licences",
        ),
        (
            "small cover",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Reviewed covers: below the "
            "preferred size",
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


def test_find_a_representative_image_lists_marked_candidates_and_previews_one(
    qtbot: Any,
    seeded: Any,  # noqa: F811
    service: AutomationService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed, track = seeded
    images = _ImageClient({_ORGAN_URL: _ORGAN})
    _use_artwork(
        monkeypatch,
        _NoDiscovery(
            Mock(),
            None,
            provider_image_clients={"wikimedia": images, "generated": GeneratedCoverImageClient()},
        ),
    )
    service._representative_artwork_factory = lambda: _representative(images)  # type: ignore[attr-defined]
    service.update_settings({"online_lookup_enabled": True})
    questions: list[str] = []
    page = _open_page(qtbot, service, track, confirmations=questions, answer=False)
    dialog = _picker(page)
    picker = dialog.picker
    picker.set_source("discovered")
    picker.album_edit.setText("Wedding March, Processional")
    assert picker.representative_button.isEnabled()

    picker.representative_button.click()
    _wait(qtbot, dialog)

    listed = picker.discovered_list
    captions = [listed.item(row).text() for row in range(listed.count())]
    assert len(captions) == 2, dialog.status.text()
    assert all("representative:" in caption for caption in captions)
    assert "Wikimedia Commons" in captions[0] and "generated" in captions[1].casefold()
    assert listed.currentRow() == 0  # nearest first is selected
    assert "images can stand in" in picker.discovered_status.text()
    candidate = picker.selected_candidate()
    assert candidate is not None and "representative" in candidate_caption(candidate)
    assert picker.cover_only_arguments()["representative_kind"] == "keyword_image"

    _review(qtbot, page, dialog)
    before = track.read_bytes()
    preview = _apply(qtbot, page)
    assert preview["representative_kind"] == "keyword_image"
    (question,) = questions
    assert "stand-in" in question
    assert track.read_bytes() == before  # the answer was no
    assert preview["payload_sha256"] != hashlib.sha256(b"").hexdigest()

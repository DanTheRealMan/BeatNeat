"""A cover-led duplicate card uses facts from the saved comparison and preview."""

from __future__ import annotations

import dataclasses
import threading
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image
from PySide6.QtWidgets import QLabel, QProgressBar
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import _member, _settle
from tests.ui.test_v0864_duplicates_panes import SavedComparison, _two_copies

from beatneat.audio.id3_reader import EmbeddedArtworkPreview
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import duplicates_controller
from beatneat.ui.duplicates_presenter import group_view
from beatneat.ui.duplicates_workspace import _Waveform
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_cover_led_cards_show_the_comparison_facts(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    flac, mp3, compilation, no_cover = (
        (tmp_path / name).as_posix()
        for name in (
            "Northern Lines/03 - Coldwater.flac",
            "Northern Lines MP3/03 - Coldwater.mp3",
            "Compilation/11 - Coldwater.mp3",
            "Backups/JUVA.mp3",
        )
    )
    decode_threads: list[tuple[str, int]] = []
    main_thread = threading.get_ident()
    saved_cover = BytesIO()
    Image.new("RGB", (140, 140), "#306e81").save(saved_cover, format="PNG")

    def read_cover(path: Path) -> EmbeddedArtworkPreview | None:
        decode_threads.append((path.as_posix(), threading.get_ident()))
        return (
            None
            if path.as_posix() == no_cover
            else EmbeddedArtworkPreview(saved_cover.getvalue(), "image/png", "Synthetic cover")
        )

    monkeypatch.setattr(duplicates_controller, "read_media_embedded_front_cover", read_cover)
    ranking = {
        "rules": ("Keep the best copy of each format class.",),
        "rounds": [
            {
                "paths": [mp3, compilation, no_cover],
                "kept": mp3,
                "steps": [
                    {
                        "id": "bitrate",
                        "label": "Bit rate",
                        "state": "decides",
                        "values": ["320 kbps", "192 kbps", "128 kbps"],
                    }
                ],
            }
        ],
    }
    members = [
        _member(
            flac,
            kept=True,
            format="flac",
            lossless=True,
            duration_seconds=255,
            quality={"profile": {"header": {"bits_per_sample": 16}}},
        ),
        _member(mp3, kept=True, bitrate_kbps=320, duration_seconds=255, decided_by="bitrate"),
        _member(
            compilation,
            kept=False,
            duration_seconds=253.5,
            album="Synthetic Compilation",
            album_artist="Various Artists",
            successor_path=mp3,
        ),
        _member(no_cover, kept=False, bitrate_kbps=128, duration_seconds=254, successor_path=mp3),
    ]
    group = {
        **_two_copies(1, "Coldwater"),
        "members": members,
        "kept_path": flac,
        "remove_paths": [compilation, no_cover],
        "ranking": ranking,
    }

    class ComparisonWithCovers(SavedComparison):
        def _preview(self, paths: Any, keep: Any) -> dict[str, Any]:
            plan = super()._preview(paths, keep)
            carry = plan["user_data"][0]
            carry["target_path"] = mp3
            carry["plex"]["sources"][0]["view_count"] = 4
            carry["plex"]["plays_to_add"] = 4
            return plan

        def duplicate_waveforms(self, **options: Any) -> dict[str, Any]:
            return {
                "copies": [
                    {"path": path, "peaks": (0.1, 0.4, 0.5, 0.2)} for path in options["paths"]
                ]
            }

    service = ComparisonWithCovers([group])
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "recovery"), duplicate_copies_compact_threshold=4
        ),
    )
    qtbot.addWidget(window)
    build_page(window, Workspace.DUPLICATES)
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    comparison = window.duplicates_workspace.comparison
    _settle(
        qtbot,
        lambda: (
            len(comparison.cards) == 4
            and any(name == "preview" for name, _options in service.calls)
            and not controller.busy()
        ),
    )

    assert comparison.cards[0].findChild(QLabel, "duplicateCopyFormat").text() == (
        "FLAC lossless · 16-bit · 44.1 kHz"
    )
    artwork = comparison.cards[0].findChild(QLabel, "duplicateCopyArtwork")
    _settle(qtbot, lambda: not artwork.pixmap().isNull())
    if not comparison.copy_table.isHidden():
        # Disclosure of one copy reads one cover; the stacked mode can read all four.
        assert [path for path, _thread in decode_threads] == [flac]
        comparison.copy_table.setCurrentCell(1, 0)
    best_mp3 = comparison.cards[1]
    assert best_mp3.findChild(QLabel, "duplicateCopyDecides").text() == "Decides"
    flac_bar = comparison.cards[0].findChild(QProgressBar, "duplicateCopyQualityBar")
    best_bar = best_mp3.findChild(QProgressBar, "duplicateCopyQualityBar")
    if not comparison.copy_table.isHidden():
        comparison.copy_table.setCurrentCell(2, 0)
    weaker = comparison.cards[2]
    weaker_bar = weaker.findChild(QProgressBar, "duplicateCopyQualityBar")
    assert best_bar.maximum() == weaker_bar.maximum() == flac_bar.maximum()
    assert 0 < weaker_bar.value() < best_bar.value() <= flac_bar.value()

    notes = {label.text() for label in weaker.findChildren(QLabel, "duplicateCopyDifference")}
    assert "1.5 s shorter" in notes
    assert "4 plays carry to the kept copy" in notes
    _settle(
        qtbot,
        lambda: (
            "compilation cover"
            in {
                label.text()
                for label in comparison.cards[2].findChildren(QLabel, "duplicateCopyDifference")
            }
        ),
    )
    if not comparison.copy_table.isHidden():
        comparison.copy_table.setCurrentCell(3, 0)
    missing = comparison.cards[3].findChild(QLabel, "duplicateCopyArtwork")
    _settle(qtbot, lambda: missing.text() == "No cover")
    assert missing.pixmap().isNull()
    assert all(thread != main_thread for _path, thread in decode_threads)

    comparison.waveforms_button.click()
    _settle(qtbot, lambda: comparison.cards[3].findChild(_Waveform) is not None)
    waveform = comparison.cards[3].findChild(_Waveform)
    assert waveform.isVisible() and waveform.height() < 72
    window.close()


def test_a_copy_names_the_rating_its_removal_plan_will_carry() -> None:
    group = _two_copies(1, "Coldwater")
    kept, removed = group["members"]
    plan = {
        **group,
        "user_data": [
            {
                "target_path": kept["path"],
                "carries": True,
                "plex": {
                    "rating": {"before": 2, "after": 8},
                    "sources": [{"path": removed["path"], "rating_key": "12", "user_rating": 8}],
                },
            }
        ],
    }
    comparison = group_view(group, format_duration=str, preview_group=plan)
    card = next(copy for copy in comparison.copies if copy.path == removed["path"])
    assert card.plex_difference == "A rating of 4 stars carries to the kept copy"

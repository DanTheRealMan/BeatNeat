"""0.7.56: Safety > Restore joined genres and Restore ID3v1 comments (the credits repair)."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.credit_details import file_details_text
from beatneat.ui.main_window import MainWindow


def test_the_v0756_settings_save_and_reload(qtbot: object, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    safety = window.settings_controls.write_safety_settings

    assert safety.restore_genres.objectName() == "creditsRestoreGenresCheckBox"
    assert safety.restore_v1_comment.objectName() == "creditsRestoreId3v1CommentCheckBox"
    assert safety.restore_genres.isChecked() and safety.restore_v1_comment.isChecked()
    assert "joined" in safety.restore_genres.toolTip()
    assert "Full Auto" in safety.rehearse.toolTip()

    safety.restore_genres.setChecked(False)
    safety.restore_v1_comment.setChecked(False)
    window.save_settings()

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    assert settings.credits_restore_genres is False
    assert settings.credits_restore_id3v1_comment is False

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)  # type: ignore[attr-defined]
    assert not reloaded.settings_controls.write_safety_settings.restore_genres.isChecked()
    assert not reloaded.settings_controls.write_safety_settings.restore_v1_comment.isChecked()


def test_the_credits_dialog_explains_what_is_not_repaired() -> None:
    text = file_details_text(
        {
            "path": r"M:\Music\a.mp3",
            "status": "ok",
            "not_repaired": ["genre_values_translated", "id3v1_trailer_missing"],
            "planned": {
                "changes": [
                    {"field": "TCON", "before": ["A/B"], "after": ["A", "B"]},
                    {"field": "ID3v1:comment", "before": [], "after": ["Ripped"]},
                ]
            },
        }
    )
    assert "genres (TCON)" in text and "ID3v1 comment" in text
    # 0.9.8: plain words only, no raw reason code after them.
    assert "genre values translated" in text and "genre_values_translated" not in text
    assert "would read as another name" in text
    assert "never adds one" in text

"""0.8.62: the media servers that skip .webm and audio-only .mkv files point to the setting that
proposes their .mka names (``matroska_rename_to_mka``).

In Settings, the Plex connection (its Music library row) and the Jellyfin, Emby and Navidrome
connections each show a note while that server is enabled; Lidarr, which takes no Matroska file
under any name, shows none. In the Library, a note names the scope's .webm and .mkv files while
such a server is set up and the setting is off. Synthetic database only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QCheckBox, QLabel
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.media_server_settings import MediaServerConnection
from beatneat.application.mka_names import SETTING_PATH
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_the_setting_sits_beside_the_other_matroska_row(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    box = window.findChild(QCheckBox, "matroskaRenameToMkaCheckBox")
    assert box is not None and not box.isChecked() and box.accessibleName()
    assert SETTINGS_BY_FIELD["matroska_rename_to_mka"].control == box.objectName()
    assert_placed(window, "matroska_ffmpeg_names", "matroska_rename_to_mka")
    details = " ".join(SETTING_DETAILS["matroska_rename_to_mka"].texts())
    for words in (
        "Plex, Jellyfin, Emby and Navidrome",
        "Lidarr takes no Matroska file",
        "browsers play .webm files and not .mka files",
        "may treat the renamed file as a new item",
    ):
        assert words in details, words


def test_servers_that_skip_the_names_point_to_the_setting(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    for server, name in (("jellyfin", "Jellyfin"), ("emby", "Emby"), ("navidrome", "Navidrome")):
        note = window.findChild(QLabel, f"{server}MatroskaNamesNote")
        enabled = window.findChild(QCheckBox, f"{server}MediaServerEnabled")
        assert note is not None and enabled is not None
        assert note.isHidden() and not enabled.isChecked()
        enabled.setChecked(True)
        assert not note.isHidden()
        assert note.text().startswith(f"{name} skips .webm files") and SETTING_PATH in note.text()
        assert note.accessibleName()
        enabled.setChecked(False)
        assert note.isHidden()
    assert window.findChild(QLabel, "lidarrMatroskaNamesNote") is None

    plex = window.findChild(QLabel, "plexMatroskaNamesNote")
    plex_enabled = window.findChild(QCheckBox, "plexEnabledCheckBox")
    assert plex is not None and plex_enabled is not None
    assert plex.isHidden() and not plex_enabled.isChecked()
    plex_enabled.setChecked(True)
    assert not plex.isHidden() and plex.text().startswith("Plex skips .webm files")
    assert SETTING_PATH in plex.text()


def test_the_library_note_follows_the_servers_and_the_setting(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    page = window.library_page
    note = page.matroska_names_note
    page.show_matroska_names_note(3)
    assert note.isHidden()  # no media server is set up
    window._user_settings = window._user_settings.model_copy(
        update={
            "plex_enabled": True,
            "media_server_jellyfin": MediaServerConnection(enabled=True),
        }
    )
    page.show_matroska_names_note(3)
    assert not note.isHidden()
    assert note.text().startswith("Plex and Jellyfin skip the 3 .webm and .mkv files here.")
    assert SETTING_PATH in note.text()
    page.show_matroska_names_note(0)
    assert note.isHidden()
    window._user_settings = window._user_settings.model_copy(
        update={"matroska_rename_to_mka": True}
    )
    page.show_matroska_names_note(3)
    assert note.isHidden() and not note.text()


class _ToolService:
    """The calls the Files named as another format tool makes; nothing touches a file."""

    def content_mismatch_audit(self, **_kwargs: Any) -> dict[str, Any]:
        def item(name: str, **extra: Any) -> dict[str, Any]:
            path = f"M:\\Music\\Tide Pool\\{name}"
            return {
                "path": path,
                "kind": "mka_name",
                "content": "matroska",
                "content_label": "WebM audio only",
                "suggested_path": path.rsplit(".", 1)[0] + ".mka",
                "suggested_path_exists": False,
                "suggested_path_in_inventory": False,
                "suggested_path_claimed": False,
                **extra,
            }

        step = {"operation": "library.content_mismatch.rename.preview"}
        return {
            "counts": {
                "files": 6,
                "checked": 6,
                "mismatched": 0,
                "mka_names": 4,
                "mka_left_out": {"not_audio_only": 2, "tracks_unreadable": 1},
                "to_rename": 1,
            },
            "items": [
                item("01 Low Tide.webm", next_step=step),
                item("02 Held.webm", suggested_path_in_inventory=True),
                item("03 Twins.webm", suggested_path_claimed=True),
                item("03 Twins.mkv", suggested_path_claimed=True),
            ],
            "truncated": False,
        }

    def preview_content_mismatch_rename(self, paths: list[Path]) -> dict[str, Any]:
        return {
            "items": [
                {
                    "path": str(paths[0]),
                    "kind": "mka_name",
                    "target_path": str(paths[0].with_suffix(".mka")),
                    "status": "ready",
                }
            ],
            "confirmation_id": "c" * 32,
            "recovery_capacity": {"allowed": True},
        }


def test_the_tool_lists_the_mka_proposals_with_their_reason() -> None:
    from beatneat.application.mka_names import NEW_ITEM_NOTE
    from beatneat.ui.tool_catalog import ADAPTERS

    tool = ADAPTERS["content_mismatch"]
    service = _ToolService()
    audit = tool.audit(service, lambda *_a: None, lambda: False)
    assert [row.selectable for row in audit.rows] == [True, False, False, False]
    assert audit.found == 1 and audit.counts == {"rename": 1, "keep": 3, "unreadable": 1}
    assert "add the same file named .mka" in tool.why(audit.rows[0]).text
    assert audit.rows[0].cells == ("01 Low Tide.webm", "WebM, only audio", ".webm → .mka")
    assert tool.why(audit.rows[1]).text == (
        "The Library already lists 02 Held.mka. Check that entry before renaming."
    )
    assert tool.why(audit.rows[2]).text == (
        "Another file beside it would take the name 03 Twins.mka too, so both keep their name."
    )
    assert "2 .webm or .mkv files with video or subtitles keep" in audit.read_note
    assert "1 .webm or .mkv file whose tracks can't be read keeps" in audit.read_note
    preview = tool.preview(service, [audit.rows[0]])
    assert preview.spec is not None
    assert "gets the .mka name in the same folder" in preview.spec.summary
    assert NEW_ITEM_NOTE in preview.spec.summary
    (row,) = preview.spec.rows
    assert (row.before, row.after) == ("01 Low Tide.webm", "01 Low Tide.mka")


class _PlaylistToolService(_ToolService):
    """A preview whose file a local playlist names (0.8.60's playlist files follow it)."""

    def __init__(self, *, refused: bool = False) -> None:
        self.refused = refused

    def preview_content_mismatch_rename(self, paths: list[Path]) -> dict[str, Any]:
        preview = super().preview_content_mismatch_rename(paths)
        # Named by the platform's own path rules, as the tool reads it.
        playlist = str(Path("M:/Music/Favourites.m3u8"))
        if self.refused:
            return {
                **preview,
                "confirmation_id": None,
                "executable": False,
                "playlist_problems": [{"path": playlist, "reason": "Not UTF-8."}],
                "playlist_refusal": "A local playlist that may name these files cannot be "
                "checked, so nothing is renamed.",
            }
        return {
            **preview,
            "playlist_edits": [
                {
                    "original": {"identity": {"path": playlist}},
                    "entries": [
                        {
                            "line": 2,
                            "before": "Tide Pool/01 Low Tide.webm",
                            "after": "Tide Pool/01 Low Tide.mka",
                        }
                    ],
                }
            ],
        }


def test_the_rename_preview_shows_the_local_playlist_lines_that_follow() -> None:
    from beatneat.ui.tool_catalog import ADAPTERS

    tool = ADAPTERS["content_mismatch"]
    service = _PlaylistToolService()
    audit = tool.audit(service, lambda *_a: None, lambda: False)
    preview = tool.preview(service, [audit.rows[0]])
    assert preview.spec is not None
    file_row, playlist_row = preview.spec.rows
    assert (file_row.before, file_row.after) == ("01 Low Tide.webm", "01 Low Tide.mka")
    assert (playlist_row.track, playlist_row.field) == ("Favourites.m3u8", "Playlist line 2")
    assert (playlist_row.before, playlist_row.after) == (
        "Tide Pool/01 Low Tide.webm",
        "Tide Pool/01 Low Tide.mka",
    )
    assert "1 local playlist line follows the new names" in preview.spec.summary
    assert any("playlist" in step for step in preview.spec.steps)

    refused = tool.preview(_PlaylistToolService(refused=True), [audit.rows[0]])
    assert refused.spec is None and refused.count == 0
    assert "nothing is renamed" in refused.message and "Favourites.m3u8" in refused.message

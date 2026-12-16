"""Use the existing confirmation once per server and kind of risk for Immediate Apply."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from beatneat.application import move_warnings
from beatneat.config import UserSettings
from beatneat.ui.review_records import BulkApplyPreflight, FileApplyPreflight


def _kinds(document: Mapping[str, Any]) -> set[tuple[str, str]]:
    return {
        (row["server"], kind)
        for row in document.get("media_server_risks", ())
        for kind in ("playlists", "play_history")
        if row[kind]
    }


class HistoryNotices:
    """The main window owns these acknowledgements. They never grant write permission."""

    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def needs_confirmation(self, document: Mapping[str, Any]) -> bool:
        return not _kinds(document) <= self._seen

    def confirmed(self, document: Mapping[str, Any]) -> None:
        self._seen.update(_kinds(document))


def review_history(
    settings: UserSettings, preview: FileApplyPreflight | BulkApplyPreflight
) -> dict[str, Any]:
    servers = move_warnings.connections(settings)
    if not servers:
        return {}
    if isinstance(preview, FileApplyPreflight):
        manifest = preview.manifest
        return move_warnings.history_risks(
            servers,
            [
                (
                    manifest.source.path,
                    preview.moves_after or manifest.target_path,
                    move_warnings.song_tags_changed(preview.current, manifest.managed_values),
                )
            ],
        )
    return move_warnings.history_risks(
        servers,
        (
            (
                member.manifest.source.path,
                member.moves_after_navidrome or member.manifest.target_path,
                index < len(preview.currents)
                and move_warnings.song_tags_changed(
                    preview.currents[index], member.manifest.managed_values
                ),
            )
            for index, member in enumerate(preview.plan.members)
        ),
    )

"""0.9.11: a new order of a playlist file beside the other changes BeatNeat makes to such a file.
Synthetic songs only."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v098_whole_rename_playlists import (
    _albums,
    _expected,
    _library,
    _moves,
)
from tests.unit.automation.test_v099_rename_playlist_crashes import Crash, _ends_while_copying
from tests.unit.automation.test_whole_rename import EXECUTE, _preview

from beatneat.application import (
    kodi_playlist_recovery,
    playlist_file_writer,
    plex_nfo_transactions,
)
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlist_file_updates import require_playlist_roots
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService

ARRANGE = "library.playlists.arrange."


def _turned(service: AutomationService, playlist: Path) -> dict[str, Any]:
    """The preview of the playlist in another order."""

    for seed in range(20):
        asked = {"playlists": [f"file:{playlist}"], "shuffle": True, "seed": seed}
        row: dict[str, Any] = service.invoke(ARRANGE + "preview", asked)["playlists"][0]
        if row["status"] != "unchanged":
            return row
    raise RuntimeError("No seed changed the order.")


def _admit(edit: Any, service: AutomationService) -> None:
    """What a Rename, an Apply and a conversion ask before they change a playlist."""

    require_playlist_roots((edit,), service.session_factory, require_resolved_removals=True)


def test_an_open_rename_blocks_the_new_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        _songs, playlist, _lines = _library(library)
        service = library.service
        ready = _turned(service, playlist)
        assert ready["status"] == "ready", ready
        plan = _preview(service)
        with monkeypatch.context() as scoped:
            _ends_while_copying(scoped, whole=1, album=1, half=False)
            with pytest.raises(Crash):
                service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        held = playlist.read_bytes()
        row = _turned(service, playlist)
        block = row["blocked"]
        assert block["code"] == "open_change" and "Mix" in block["reason"]
        assert len(block["change_id"]) == 32 and "Home" in block["help"]
        late = service.invoke(
            ARRANGE + "execute", {"confirmation_ids": [ready["confirmation_id"]]}
        )["playlists"][0]
        assert late["status"] == "refused" and "stopped before" in late["message"]
        assert playlist.read_bytes() == held
        recover_media_transactions(service.session_factory)
        assert _turned(service, playlist)["status"] == "ready"


@pytest.mark.parametrize("external_save", [False, True])
def test_the_undo_of_an_older_rename_works_once_the_new_order_is_undone(
    tmp_path: Path, external_save: bool
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        service = library.service
        plan = _preview(service)
        service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        renamed = playlist.read_bytes()
        first, second = _albums(service, plan["preview_id"])
        assert renamed == _expected(playlist, lines, {**_moves(first), **_moves(second)})

        row = _turned(service, playlist)
        assert row["status"] == "ready" and "such as a Rename" in row["message"]
        done = service.invoke(ARRANGE + "execute", {"confirmation_ids": [row["confirmation_id"]]})
        assert done["all_applied"] and playlist.read_bytes() != renamed
        turned = playlist.read_bytes()
        rename = str(first[0]["operation_id"])
        with pytest.raises(
            (ValueError, RuntimeError, MetadataMutationError), match="Undo the newer change first"
        ):
            service.undo_filename_rename(rename)
        assert playlist.read_bytes() == turned  # refused: no song and no line moved
        assert not any(song.exists() for song in songs)

        change = done["playlists"][0]["change_id"]
        assert service.invoke(ARRANGE + "undo", {"change_id": change})["status"] == "undone"
        assert playlist.read_bytes() == renamed
        # An external save may reproduce the exact old order. Its journal entry
        # is already undone, so it must not keep the older rename blocked.
        if external_save:
            playlist.write_bytes(turned)
        service.undo_filename_rename(rename)
        if external_save:
            restored = {target: source for source, target in _moves(first).items()}
            assert playlist.read_bytes() == _expected(
                playlist, turned.decode("utf-8-sig").splitlines(), restored
            )
        else:
            assert playlist.read_bytes() == _expected(playlist, lines, _moves(second))


def test_a_new_order_that_stopped_holds_back_a_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        _songs, playlist, _lines = _library(library)
        service = library.service
        row = _turned(service, playlist)

        def crash(*_args: Any) -> None:
            raise Crash

        with monkeypatch.context() as patch, pytest.raises(Crash):
            patch.setattr(plex_nfo_transactions, "_retire", crash)
            service.invoke(ARRANGE + "execute", {"confirmation_ids": [row["confirmation_id"]]})
        edit = SimpleNamespace(path=playlist, library_root=library.root, kodi=None)
        with pytest.raises(MetadataMutationError, match="is still open"):
            _admit(edit, service)
        recover_media_transactions(service.session_factory)
        _admit(edit, service)


@pytest.mark.parametrize("journal", ["conversion", "removal", "kodi"])
def test_every_other_open_change_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: str
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        _songs, playlist, _lines = _library(library)
        factory = library.service.session_factory
        ask = playlist_file_writer.open_playlist_file_change
        assert ask(factory, playlist) is None
        other = "c" * 32
        if journal == "conversion":
            store = playlist_file_writer.FormatConversionPlaylistStore
            monkeypatch.setattr(store, "pending_change", lambda _self, _paths: other)
        elif journal == "removal":
            monkeypatch.setattr(
                playlist_file_writer, "pending_playlist_removal", lambda _paths, _factory: other
            )
        else:
            receipt = tmp_path / "receipt.json"
            monkeypatch.setattr(
                "beatneat.application.playlist_catch_up._check_writer", lambda: None
            )
            kodi_playlist_recovery.remember(factory, other, receipt, playlist, {"line": 1})
        assert ask(factory, playlist) == other
        block = _turned(library.service, playlist)["blocked"]
        assert (block["code"], block["change_id"]) == ("open_change", other)


def test_a_later_rename_finds_the_songs_in_their_new_places(tmp_path: Path) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        service = library.service
        early = _preview(service)  # planned while the playlist had its old order
        row = _turned(service, playlist)
        done = service.invoke(ARRANGE + "execute", {"confirmation_ids": [row["confirmation_id"]]})
        assert done["all_applied"]
        turned = playlist.read_bytes()
        service.invoke(EXECUTE, {"confirmation_id": early["confirmation_id"]})
        # It read another playlist, so it moves nothing. A new preview does.
        assert playlist.read_bytes() == turned and all(song.exists() for song in songs)
        plan = _preview(service)
        service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        first, second = _albums(service, plan["preview_id"])
        now = turned.decode("utf-8-sig").splitlines()
        assert sorted(now) == sorted(lines) and now != lines
        assert playlist.read_bytes() == _expected(
            playlist, now, {**_moves(first), **_moves(second)}
        )
        # The order can't be undone under the Rename.
        change = done["playlists"][0]["change_id"]
        refused = service.invoke(ARRANGE + "undo", {"change_id": change})
        assert refused["status"] == "refused" and "Undo left it alone" in refused["message"]

"""0.9.8: artist names in your own alphabet, end to end on synthetic MP3 files.

Count and confirm the lookup, see the name in Artist names, convert a whole artist in one
confirmed unification (journal, Rename, Undo), then check that nothing proposes the old name back:
approvals, the spelling audits, the "same act" comparisons, Full Auto and the Plex check (the
0.9.7 follow-up), also after the saved answers expire. Turned off, the converted names are
offered back. An approval converts only its candidate's own artists. Synthetic names and paths
only; MusicBrainz is a fake in-process client.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from sqlalchemy import delete, select, update
from tests.unit.automation.test_v0719_plex_artist_agent import AGENT_GUID, _Library
from tests.unit.automation.test_v0746_artist_names import write_mp3

from beatneat.application import playlist_file_updates, provider_runtime
from beatneat.application.artist_alphabet import (
    alphabet_names,
    full_auto_alphabet,
    invalidate_alphabet_names,
)
from beatneat.application.playlist_index import KnownPlaylists, PlaylistIndex
from beatneat.application.plex_followup import followup_notes
from beatneat.application.proposal_quality import credits_name_same_act, tags_name_another_act
from beatneat.automation.approved_contradiction_operations import ArtistSpellingAuthority
from beatneat.automation.artist_name_operations import (
    PLAYLISTS_BUSY,
    PLAYLISTS_INDEX_OFF,
    PLAYLISTS_NOT_CHECKED,
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.artist_alphabet import (
    CONVERTED_KEY,
    LIBRARY_PROVIDER,
    ConvertedName,
    read_alias_entries,
    read_converted,
)
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel, ProviderCacheEntryModel
from beatneat.db.repositories import (
    PRUNE_EXEMPT_PROVIDERS,
    PRUNE_KEPT_KEYS,
    ProviderCacheRepository,
)
from beatneat.db.review_repository import CandidateReleaseContext
from beatneat.domain import artist_alphabet
from beatneat.providers.http import HttpRequest
from beatneat.providers.musicbrainz_artist_profile import (
    ALIASES_PREFIX,
    MusicBrainzArtistProfileGateway,
)

FOX = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
LOOKUP = "library.artist_names.alphabet_lookup.run"
ALIASES = {
    "id": FOX,
    "name": "Тихий Лис",
    "sort-name": "Tikhiy Lis",
    "aliases": [
        {"name": "Tikhiy Lis", "locale": "en", "primary": True, "type": "Artist name"},
        {"name": "Tikhiy Lis Band", "locale": "en", "primary": False, "type": "Artist name"},
    ],
}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    invalidate_alphabet_names()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


class _MusicBrainz:
    requests_per_second = 1.0

    def __init__(self) -> None:
        self.requests: list[str] = []

    def request_json(self, request: HttpRequest) -> dict[str, Any]:
        self.requests.append(request.url)
        return ALIASES


def _musicbrainz(monkeypatch: pytest.MonkeyPatch) -> _MusicBrainz:
    http = _MusicBrainz()

    def gateway(sessions: Any, settings: Any, **_kwargs: Any) -> MusicBrainzArtistProfileGateway:
        return MusicBrainzArtistProfileGateway(
            http_client=http,  # type: ignore[arg-type]
            cache=provider_runtime.TransactionalProviderCache(sessions),
            now=lambda: datetime.now(UTC),
            cache_days=180,
        )

    monkeypatch.setattr(provider_runtime, "create_musicbrainz_artist_profile_gateway", gateway)
    return http


def _service(tmp_path: Path) -> tuple[AutomationService, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    for title in ("Song One", "Song Two"):
        write_mp3(
            library / "Тихий Лис" / f"Тихий Лис - {title}.mp3",
            title=title,
            artist="Тихий Лис",
            album_artist="Тихий Лис",
            album="Synthetic Album",
        )
    write_mp3(
        library / "Latin Band" / "Latin Band - Song Three.mp3",
        title="Song Three",
        artist="Latin Band",
        album_artist="Latin Band",
        album="Another Album",
    )
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "path_update_mode": "standardized",
            "naming_template": "{artist} - {title}.mp3",
            "online_lookup_enabled": True,
            "artist_names_alphabet": True,
        }
    )
    # The alias graph knows the artist's own name (as research's search answers record it).
    with service.session_factory.begin() as session:
        IdentificationWorkRepository(session).store_artist_alias_names(
            provider="musicbrainz",
            artist_id=FOX,
            names=["Тихий Лис"],
            retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    return service, library


def _artist_tags(path: Path) -> tuple[list[str], list[str]]:
    tags = ID3(path)
    return list(tags["TPE1"].text), list(tags["TPE2"].text)


def test_the_lookup_is_counted_then_confirmed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    http = _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    try:
        count = service.invoke(LOOKUP, {})
        assert http.requests == []  # the count sends nothing
        result = service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        with pytest.raises(ValueError, match="Count the artists to look up again"):
            service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        again = service.invoke(LOOKUP, {})
        with service.session_factory() as session:
            saved = read_alias_entries(session)
            graph = IdentificationWorkRepository(session).provider_artist_aliases_for_name(
                provider="musicbrainz", alias="Tikhiy Lis"
            )
    finally:
        service.close()

    assert (count["artists"], count["missing"], count["cached"]) == (1, 1, 0)
    assert "looks up one artist" in count["message"]
    assert http.requests == [f"https://musicbrainz.org/ws/2/artist/{FOX}?inc=aliases&fmt=json"]
    assert (result["looked_up"], result["remaining"]) == (1, 0)
    assert saved[FOX].name == "Тихий Лис"
    assert "Tikhiy Lis" in graph and "Тихий Лис" in graph
    assert (again["missing"], again["names_in_your_alphabet"]) == (0, 1)
    assert again["confirmation_id"] is None


def test_the_lookup_refuses_while_the_setting_is_off(tmp_path: Path) -> None:
    service, _library = _service(tmp_path)
    try:
        service.update_settings({"artist_names_alphabet": False})
        with pytest.raises(ValueError, match="Write artist names in your alphabet"):
            service.invoke(LOOKUP, {})
    finally:
        service.close()


def test_a_proven_alphabet_pair_can_be_picked_either_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, _ = _service(tmp_path)
    try:
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        audit = service.audit_artist_names(classes=["alphabet"], refresh=True)
        item = audit["items"][0]
        assert item["canonical"] == "Tikhiy Lis"
        assert set(item["one_artist"]) == {"k:tikhiylis", "k:тихийлис"}
        service.set_artist_name_override("Тихий Лис", identity_id="k:tikhiylis")
        again = service.audit_artist_names(classes=["alphabet"], refresh=True)["items"][0]
        assert again["canonical"] == "Тихий Лис"
        assert again["canonical_source"] == "user_override"
        assert "Tikhiy Lis" in again["alternatives"].values()
        service.set_artist_name_override("Tikhiy Lis", identity_id="k:тихийлис")
        preview = service.preview_artist_name_unify(identity_ids=["k:тихийлис"])
        assert preview["confirmation_id"]
    finally:
        service.close()


def test_an_unproven_namesake_cannot_be_reversed_through_alias_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        write_mp3(
            library / "Other" / "Song.mp3",
            title="Song",
            artist="Tikhiy Lis",
            album_artist="Tikhiy Lis",
            album="Unconfirmed",
        )
        service.scan(roots=[library])
        with service.session_factory.begin() as session:
            IdentificationWorkRepository(session).store_artist_alias_names(
                provider="musicbrainz",
                artist_id=FOX,
                names=["Тихий Лис", "Tikhiy Lis"],
                retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        item = service.audit_artist_names(classes=["alphabet"], refresh=True)["items"][0]
        assert item["alphabet"]["status"] == "name_taken"
        assert "review" not in item["classes"]
        with pytest.raises(ValueError):
            service.set_artist_name_override("Tikhiy Lis", identity_id="k:тихийлис")
    finally:
        service.close()


def test_a_whole_artist_converts_and_nothing_proposes_the_old_name_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        audit = service.audit_artist_names(classes=["alphabet"], refresh=True)
        items = {item["identity_id"]: item for item in audit["items"]}
        preview = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:tikhiylis"]
        )
        converted = sorted(path.name for path in (library / "Тихий Лис").iterdir())
        tags = _artist_tags(library / "Тихий Лис" / "Tikhiy Lis - Song One.mp3")
        after = service.audit_artist_names(refresh=True)
        filtered = service.audit_artist_names(classes=["alphabet"], refresh=True)
        settings = service._settings()
        # Approvals of research's "Тихий Лис" write "Tikhiy Lis" (and its featured credit) when
        # the candidate is that artist; another artist of that name, or none known, keeps it.
        approved = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        featured = service._converged_artist_spelling(
            "Тихий Лис feat. Latin Guest", artist_ids=lambda: {FOX}
        )
        namesake = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {OTHER})
        unknown = service._converged_artist_spelling("Тихий Лис")
        recorded_conversion = read_converted_now(service)
        songs = _converted_songs(service)
        # The spelling audits (approved contradictions, spelling splits) keep "Tikhiy Lis".
        authority = ArtistSpellingAuthority.read(service.session_factory, settings)
        names = alphabet_names(service.session_factory, settings)
        another_act = service._full_auto_credits_another_act("Tikhiy Lis", "Тихий Лис")
        with full_auto_alphabet():
            full_auto = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        recorded = service.artist_name_authority()
        undone = service.undo_artist_name_unify(result["operation_id"])
        restored = sorted(path.name for path in (library / "Тихий Лис").iterdir())
    finally:
        service.close()

    fox = items["k:tikhiylis"]
    assert (fox["canonical"], fox["canonical_source"]) == ("Tikhiy Lis", "alphabet")
    assert fox["alphabet"]["status"] == "in_your_alphabet"
    assert fox["alphabet"]["original"] == "Тихий Лис" and fox["alphabet"]["artist_id"] == FOX
    assert {variant["kinds"][0] for variant in fox["variants"]} == {"alphabet"}
    assert audit["alphabet"]["names_in_your_alphabet"] == 1
    assert audit["alphabet"]["needs_lookup"] == 0
    assert preview["file_count"] == 2 and preview["fields_written"] == ["artist", "album_artist"]
    assert result["status"] == "completed" and result["file_count"] == 2
    assert converted == ["Tikhiy Lis - Song One.mp3", "Tikhiy Lis - Song Two.mp3"]
    assert tags == (["Tikhiy Lis"], ["Tikhiy Lis"])
    # Nothing to change after the conversion; Latin Band never changed.
    changes = {item["identity_id"]: item["files_to_change"] for item in after["items"]}
    assert changes.get("k:tikhiylis", 0) == 0 and "k:latinband" not in changes
    assert {item["identity_id"]: item["alphabet"]["status"] for item in filtered["items"]} == {
        "k:tikhiylis": "in_your_alphabet"
    }
    assert approved == "Tikhiy Lis" and featured == "Tikhiy Lis feat. Latin Guest"
    assert namesake == "Тихий Лис" and unknown == "Тихий Лис"
    # The conversion records exactly the files it wrote: their inventory records (kept when
    # they move) and where they are now.
    assert set(recorded_conversion) == {"tikhiylis"}
    record = recorded_conversion["tikhiylis"]
    assert (record.artist_id, record.original) == (FOX, "Тихий Лис")
    assert len(songs) == 2 and record.records == songs
    assert record.paths == {
        normalize_path(library / "Тихий Лис" / f"Tikhiy Lis - {title}.mp3")
        for title in ("Song One", "Song Two")
    }
    assert authority.spelling("Tikhiy Lis")[0] == "Tikhiy Lis"
    assert authority.spelling("Тихий Лис")[0] == "Tikhiy Lis"
    assert names is not None and names.same_artist("Tikhiy Lis", "Тихий Лис")
    assert credits_name_same_act("Tikhiy Lis", "Тихий Лис")
    assert not tags_name_another_act("Tikhiy Lis", "Тихий Лис")
    assert not another_act
    assert full_auto == "Tikhiy Lis"
    # The converted spelling is never recorded: the setting alone decides it.
    assert "tikhiylis" not in {item["spelling_key"] for item in recorded["items"]}
    assert undone["restored"] and restored == [
        "Тихий Лис - Song One.mp3",
        "Тихий Лис - Song Two.mp3",
    ]


def read_converted_now(service: AutomationService) -> dict[str, ConvertedName]:
    with service.session_factory() as session:
        return read_converted(session)


def _converted_songs(service: AutomationService) -> set[int]:
    """The record numbers of the converted songs. They follow the order in which the scan read
    the folders, which differs between systems."""
    with service.session_factory() as session:
        return set(
            session.scalars(
                select(InventoryRecordModel.id).where(
                    InventoryRecordModel.filename.startswith("Tikhiy Lis - ")
                )
            )
        )


def _convert(service: AutomationService) -> dict[str, Any]:
    count = service.invoke(LOOKUP, {})
    service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
    service.audit_artist_names(classes=["alphabet"], refresh=True)
    preview = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
    return service.execute_artist_name_unify(
        confirmation_id=preview["confirmation_id"], identity_ids=["k:tikhiylis"]
    )


def test_turned_off_the_converted_names_are_offered_back_and_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        _convert(service)
        service.update_settings({"artist_names_alphabet": False})
        invalidate_artist_name_model_cache()
        off = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        same_act = credits_name_same_act("Tikhiy Lis", "Тихий Лис")
        audit = service.audit_artist_names(refresh=True)
        item = {entry["identity_id"]: entry for entry in audit["items"]}["k:тихийлис"]
        preview = service.preview_artist_name_unify(identity_ids=["k:тихийлис"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:тихийлис"]
        )
        back = sorted(path.name for path in (library / "Тихий Лис").iterdir())
        tags = _artist_tags(library / "Тихий Лис" / "Тихий Лис - Song One.mp3")
        undone = service.undo_artist_name_unify(result["operation_id"])
        again = sorted(path.name for path in (library / "Тихий Лис").iterdir())
    finally:
        service.close()

    # New approvals keep the original alphabet, and the two names are no longer one act.
    assert off == "Тихий Лис" and not same_act
    assert audit["alphabet"] is None
    assert (item["canonical"], item["canonical_source"]) == ("Тихий Лис", "musicbrainz")
    assert {variant["kinds"][0] for variant in item["variants"]} == {"alphabet"}
    assert result["status"] == "completed" and result["file_count"] == 2
    assert back == ["Тихий Лис - Song One.mp3", "Тихий Лис - Song Two.mp3"]
    assert tags == (["Тихий Лис"], ["Тихий Лис"])
    assert undone["restored"] and again == [
        "Tikhiy Lis - Song One.mp3",
        "Tikhiy Lis - Song Two.mp3",
    ]


def test_turned_off_a_namesake_of_the_written_name_is_never_offered_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        _convert(service)
        # Later, a namesake's songs arrive already tagged "Tikhiy Lis" (nothing researched).
        for title in ("Other One", "Other Two", "Other Three"):
            write_mp3(
                library / "Namesake" / f"{title}.mp3",
                title=title,
                artist="Tikhiy Lis",
                album_artist="Tikhiy Lis",
                album="Namesake Album",
            )
        # And a new song of the converted artist, in its own alphabet.
        write_mp3(
            library / "Тихий Лис" / "Тихий Лис - Song Four.mp3",
            title="Song Four",
            artist="Тихий Лис",
            album_artist="Тихий Лис",
            album="Synthetic Album",
        )
        service.scan(roots=[library])
        # With the setting still on, the namesake stops the pair (the new song keeps its name);
        # the page names the namesake's files.
        invalidate_artist_name_model_cache()
        on = service.audit_artist_names(classes=["alphabet"], refresh=True)
        service.update_settings({"artist_names_alphabet": False})
        invalidate_artist_name_model_cache()
        audit = service.audit_artist_names(refresh=True)
        preview = service.preview_artist_name_unify(identity_ids=["k:тихийлис"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:тихийлис"]
        )
        namesake = sorted(_artist_tags(path) for path in (library / "Namesake").iterdir())
        again = service.audit_artist_names(refresh=True)
    finally:
        service.close()

    blocked = {item["identity_id"]: item for item in on["items"]}["k:тихийлис"]
    assert blocked["files_to_change"] == 0
    blocked = blocked["alphabet"]
    assert blocked["status"] == "name_taken" and blocked["name"] == "Tikhiy Lis"
    assert blocked["blocking"]["files"] == 3
    assert {Path(path).parent.name for path in blocked["blocking"]["paths"]} == {"Namesake"}
    items = {item["identity_id"]: item for item in audit["items"]}
    assert {
        (variant["field"], variant["value"], variant["target"], variant["files"])
        for variant in items["k:тихийлис"]["variants"]
        if variant["target"] not in {None, variant["value"]}
    } == {
        ("artist", "Tikhiy Lis", "Тихий Лис", 2),
        ("album_artist", "Tikhiy Lis", "Тихий Лис", 2),
    }
    assert items["k:тихийлис"]["files_to_change"] == 2
    # Nothing else changes "Tikhiy Lis" (the namesake's files among them).
    assert items["k:tikhiylis"]["files_to_change"] == 0
    assert all(
        variant["target"] in {None, "Tikhiy Lis"}
        for variant in items["k:tikhiylis"]["variants"]
        if variant["value"] == "Tikhiy Lis"
    )
    assert preview["file_count"] == 2
    assert sorted(Path(item["path"]).name for item in preview["files"]) == [
        "Tikhiy Lis - Song One.mp3",
        "Tikhiy Lis - Song Two.mp3",
    ]
    assert result["status"] == "completed" and result["file_count"] == 2
    assert namesake == [(["Tikhiy Lis"], ["Tikhiy Lis"])] * 3
    assert "k:тихийлис" not in {
        item["identity_id"] for item in again["items"] if item["files_to_change"]
    }


RENAME_PREVIEW = "library.rename.batch.preview"
RENAME_EXECUTE = "library.rename.batch.execute"
RENAME_ITEMS = "library.rename.batch.items"


def _rename_library(service: AutomationService) -> list[str]:
    """A whole-library Rename to another pattern; the operation IDs to undo it."""

    service.update_settings({"naming_template": "{album_artist}/{album}/{title}.mp3"})
    plan = service.invoke(RENAME_PREVIEW)["result"]
    done = service.invoke(RENAME_EXECUTE, {"confirmation_id": plan["confirmation_id"]})
    assert done["status"] == "completed"
    rows = service.invoke(RENAME_ITEMS, {"preview_id": plan["preview_id"], "kind": "move"})
    return sorted({str(row["operation_id"]) for row in rows["items"]})


def _songs(library: Path) -> list[str]:
    return sorted(path.relative_to(library).as_posix() for path in library.rglob("*.mp3"))


def test_a_converted_artist_stays_converted_after_a_rename_moves_its_songs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        _convert(service)
        _rename_library(service)
        moved = _songs(library)
        # A new song of the artist arrives in its own alphabet, and the names are looked up.
        write_mp3(
            library / "In" / "New Song.mp3",
            title="New Song",
            artist="Тихий Лис",
            album_artist="Тихий Лис",
            album="New Album",
        )
        service.scan(roots=[library])
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        invalidate_alphabet_names()
        invalidate_artist_name_model_cache()
        names = alphabet_names(service.session_factory, service._settings())
        approved = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        audit = service.audit_artist_names(refresh=True)
        # Turned off, the moved songs are offered their original name back.
        service.update_settings({"artist_names_alphabet": False})
        invalidate_artist_name_model_cache()
        off = service.audit_artist_names(refresh=True)
        preview = service.preview_artist_name_unify(identity_ids=["k:тихийлис"])
    finally:
        service.close()

    assert moved == [
        "Latin Band/Another Album/Song Three.mp3",
        "Tikhiy Lis/Synthetic Album/Song One.mp3",
        "Tikhiy Lis/Synthetic Album/Song Two.mp3",
    ]
    assert names is not None and names.pairs.refused == {}
    assert names.same_artist("Tikhiy Lis", "Тихий Лис") and approved == "Tikhiy Lis"
    changes = {item["identity_id"]: item["files_to_change"] for item in audit["items"]}
    assert changes["k:tikhiylis"] == 1
    restore = {item["identity_id"]: item for item in off["items"]}["k:тихийлис"]
    assert restore["files_to_change"] == 2
    assert sorted(Path(item["path"]).name for item in preview["files"]) == [
        "Song One.mp3",
        "Song Two.mp3",
    ]


@pytest.mark.parametrize("first", ["rename", "conversion"])
def test_a_conversion_and_a_later_rename_are_undone_in_either_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        before = _songs(library)
        conversion = _convert(service)
        renames = _rename_library(service)
        moved = _songs(library)
        refused = None
        if first == "conversion":
            # The conversion's files moved since: its Undo refuses and changes nothing.
            with pytest.raises(Exception, match="gone") as raised:
                service.undo_artist_name_unify(conversion["operation_id"])
            refused = str(raised.value)
            assert _songs(library) == moved
        for operation_id in renames:
            service.undo_filename_rename(operation_id)
        service.undo_artist_name_unify(conversion["operation_id"])
        after = _songs(library)
        tags = _artist_tags(library / "Тихий Лис" / "Тихий Лис - Song One.mp3")
    finally:
        service.close()

    assert after == before and tags == (["Тихий Лис"], ["Тихий Лис"])
    assert first == "rename" or refused


def test_a_move_keeps_its_playlist_and_names_one_that_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        playlist = library / "Lists" / "Mix.m3u8"
        playlist.parent.mkdir()
        playlist.write_text(
            "#EXTM3U\n" + "".join(f"../{song}\n" for song in _songs(library)), encoding="utf-8"
        )
        # A playlist that cannot be read is never said to name the songs.
        (playlist.parent / "Broken.m3u").write_bytes(b"#EXTM3U\n" + b"x" * (17 * 1024 * 1024))
        before = playlist.read_bytes()
        service.scan(roots=[library])
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        service.audit_artist_names(classes=["alphabet"], refresh=True)
        moving = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
        service.update_settings({"path_update_mode": "keep_current"})
        kept = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
        service.update_settings({"path_update_mode": "standardized"})
        result = service.execute_artist_name_unify(
            confirmation_id=moving["confirmation_id"], identity_ids=["k:tikhiylis"]
        )
        after = playlist.read_bytes().decode()
    finally:
        service.close()

    assert moving["rename_count"] == 2 and moving["playlists_checked"]
    assert [item["path"] for item in moving["playlist_changes"]] == [str(playlist)]
    assert moving["playlist_line_count"] == 2
    assert moving["playlists_not_updated"] == [str(playlist.parent / "Broken.m3u")]
    warning = moving["playlist_warning"]
    assert "1 local playlist can't be updated" in warning and "Broken.m3u" in warning
    assert "Mix.m3u8" not in warning
    # Nothing moves, nothing is said.
    assert kept["rename_count"] == 0
    assert "playlist_warning" not in kept and "playlist_changes" not in kept
    assert result["status"] == "completed" and result["playlists_updated"] == [str(playlist)]
    assert after == before.decode().replace("Тихий Лис - ", "Tikhiy Lis - ")


@pytest.mark.parametrize("state", ["never_checked", "busy", "index_off"])
def test_the_preview_never_walks_the_folders_for_playlists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    _musicbrainz(monkeypatch)

    def no_walk(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the preview listed the library's folders")

    monkeypatch.setattr(playlist_file_updates, "plan_playlist_review", no_walk)
    monkeypatch.setattr(PlaylistIndex, "search", no_walk)
    if state != "index_off":
        known = KnownPlaylists(None, busy=state == "busy")
        monkeypatch.setattr(PlaylistIndex, "known_playlists", lambda self, changes, **_: known)
    service, _library = _service(tmp_path)
    try:
        if state == "index_off":
            service.update_settings({"playlist_index_enabled": False})
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        service.audit_artist_names(classes=["alphabet"], refresh=True)
        preview = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
    finally:
        service.close()

    assert preview["rename_count"] == 2 and not preview["playlists_checked"]
    assert (
        preview["playlist_warning"]
        == {
            "never_checked": PLAYLISTS_NOT_CHECKED,
            "busy": PLAYLISTS_BUSY,
            "index_off": PLAYLISTS_INDEX_OFF,
        }[state]
    )
    assert "Check for new playlists now" in PLAYLISTS_NOT_CHECKED


def test_following_the_advice_keeps_the_playlists_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        playlist = library / "Lists" / "Mix.m3u8"
        playlist.parent.mkdir()
        playlist.write_text(
            "#EXTM3U\n" + "".join(f"../{song}\n" for song in _songs(library)), encoding="utf-8"
        )
        service.scan(roots=[library])
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        # Keep current path and filename for the change, then the pattern again and Rename.
        service.update_settings({"path_update_mode": "keep_current"})
        service.audit_artist_names(classes=["alphabet"], refresh=True)
        preview = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
        service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:tikhiylis"]
        )
        service.update_settings({"path_update_mode": "standardized"})
        plan = service.invoke(RENAME_PREVIEW)["result"]
        service.invoke(RENAME_EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        lines = playlist.read_text(encoding="utf-8").splitlines()
    finally:
        service.close()

    assert plan["playlist_count"] == 1
    assert lines == [
        "#EXTM3U",
        "../Latin Band/Latin Band - Song Three.mp3",
        "../Тихий Лис/Tikhiy Lis - Song One.mp3",
        "../Тихий Лис/Tikhiy Lis - Song Two.mp3",
    ]


def test_another_song_at_a_converted_files_old_place_is_not_that_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    try:
        _convert(service)
        old_place = library / "Тихий Лис" / "Tikhiy Lis - Song One.mp3"
        _rename_library(service)
        assert not old_place.exists()
        # Another act's song, with the written name, lands where a converted file was.
        write_mp3(
            old_place,
            title="Another Song",
            artist="Tikhiy Lis",
            album_artist="Tikhiy Lis",
            album="Strangers",
        )
        service.scan(roots=[library])
        service.update_settings({"artist_names_alphabet": False})
        invalidate_artist_name_model_cache()
        service.audit_artist_names(refresh=True)
        preview = service.preview_artist_name_unify(identity_ids=["k:тихийлис"])
    finally:
        service.close()

    assert sorted(
        Path(item["path"]).relative_to(library).as_posix() for item in preview["files"]
    ) == [
        "Tikhiy Lis/Synthetic Album/Song One.mp3",
        "Tikhiy Lis/Synthetic Album/Song Two.mp3",
    ]


def test_a_record_written_before_record_ids_still_reads_by_path(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        with service.session_factory.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=LIBRARY_PROVIDER,
                key=CONVERTED_KEY,
                payload={
                    "names": {
                        "tikhiylis": {
                            "artist_id": FOX,
                            "original": "Тихий Лис",
                            "paths": ["c:\\music\\tikhiy lis - song one.mp3"],
                        }
                    }
                },
                retrieved_at=datetime(2026, 12, 20, tzinfo=UTC),
                expires_at=None,
            )
        with service.session_factory() as session:
            name = read_converted(session)["tikhiylis"]
    finally:
        service.close()

    assert name.records == frozenset() and name.original == "Тихий Лис"
    assert name.wrote(7, lambda: "c:\\music\\tikhiy lis - song one.mp3")
    assert not name.wrote(7, lambda: "c:\\music\\other.mp3")
    assert ConvertedName(FOX, None, frozenset(), frozenset({7})).wrote(7, lambda: "")


def test_pruning_the_database_keeps_the_saved_artist_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    try:
        _convert(service)
        past = datetime.now(UTC) - timedelta(days=1)
        with service.session_factory.begin() as session:
            session.execute(
                update(ProviderCacheEntryModel)
                .where(ProviderCacheEntryModel.provider == "musicbrainz")
                .values(expires_at=past)
            )
            # Another expired MusicBrainz answer is still pruned.
            ProviderCacheRepository(session).upsert(
                provider="musicbrainz",
                key="synthetic-answer:v1:1",
                payload={"synthetic": True},
                retrieved_at=past - timedelta(days=30),
                expires_at=past,
            )
        preview = service.invoke("maintenance.database.preview_prune", {})
        pruned = service.invoke(
            "maintenance.database.prune", {"confirmation_id": preview["confirmation_id"]}
        )
        # A cache prune (a shorter retention) keeps them too, and the conversion's record.
        with service.session_factory.begin() as session:
            session.execute(
                update(ProviderCacheEntryModel).values(retrieved_at=past - timedelta(days=400))
            )
        cache = service.invoke("maintenance.cache.preview_prune", {"retention_days": 1})
        service.invoke(
            "maintenance.cache.prune",
            {"retention_days": 1, "confirmation_id": cache["preview_id"]},
        )
        invalidate_alphabet_names()
        with service.session_factory() as session:
            saved = read_alias_entries(session)
            converted = read_converted(session)
        songs = _converted_songs(service)
        approved = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
    finally:
        service.close()

    assert ALIASES_PREFIX == "artist-aliases:v1:"
    assert PRUNE_KEPT_KEYS == (("musicbrainz", ALIASES_PREFIX),)
    assert LIBRARY_PROVIDER in PRUNE_EXEMPT_PROVIDERS
    assert pruned["cache"]["entries_removed"] == 1
    assert set(saved) == {FOX} and approved == "Tikhiy Lis"
    assert len(songs) == 2 and converted["tikhiylis"].records == songs


def test_a_converted_artist_whose_answer_is_gone_is_looked_up_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    http = _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    try:
        _convert(service)
        with service.session_factory.begin() as session:
            session.execute(
                delete(ProviderCacheEntryModel).where(
                    ProviderCacheEntryModel.cache_key.startswith(ALIASES_PREFIX)
                )
            )
        invalidate_alphabet_names()
        gone = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        count = service.invoke(LOOKUP, {})
        requests = len(http.requests)
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        looked_up = len(http.requests) - requests
        invalidate_alphabet_names()
        back = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
    finally:
        service.close()

    assert gone == "Тихий Лис"
    assert count["missing"] == 1 and looked_up == 1 and back == "Tikhiy Lis"


def test_an_expired_answer_never_takes_a_conversion_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    http = _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    try:
        _convert(service)
        with service.session_factory.begin() as session:
            session.execute(
                update(ProviderCacheEntryModel)
                .where(ProviderCacheEntryModel.cache_key.startswith(ALIASES_PREFIX))
                .values(expires_at=datetime.now(UTC) - timedelta(days=1))
            )
        invalidate_alphabet_names()
        invalidate_artist_name_model_cache()
        approved = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        with full_auto_alphabet():
            full_auto = service._converged_artist_spelling("Тихий Лис", artist_ids=lambda: {FOX})
        another = service._full_auto_credits_another_act("Tikhiy Lis", "Тихий Лис")
        audit = service.audit_artist_names(refresh=True)
        count = service.invoke(LOOKUP, {})
        requests = len(http.requests)
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        refreshed = len(http.requests) - requests
    finally:
        service.close()

    assert approved == "Tikhiy Lis" and full_auto == "Tikhiy Lis" and not another
    assert {entry["identity_id"]: entry["files_to_change"] for entry in audit["items"]}.get(
        "k:tikhiylis", 0
    ) == 0
    # The count refreshes the artist behind the converted name (its original is gone).
    assert (count["missing"], count["refresh"]) == (0, 1) and refreshed == 1


def test_full_auto_writes_the_album_artist_in_the_artists_alphabet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    monkeypatch.setattr(service, "_candidate_artist_ids", lambda _candidate: frozenset({FOX}))
    researched = CandidateReleaseContext(
        album="Synthetic Album",
        album_artist="Тихий Лис",
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
    )

    def album_artist(artist: str) -> str | None:
        value, _kept = service._decision_album_artist(
            current_artist="Тихий Лис",
            current_album_artist="Тихий Лис",
            decision_album="Synthetic Album",
            researched=researched,
            artist=artist,
            candidate_id="candidate",
        )
        return value

    try:
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        with full_auto_alphabet():
            kept = album_artist("Тихий Лис")
            converted = album_artist("Tikhiy Lis")
            # The album convergence's own order never converts the album artist alone.
            _album, converged = service._converged_album_spelling(
                "Synthetic Album",
                "Тихий Лис",
                release_group_id=None,
                inventory_id=None,
                current=("Synthetic Album", "Тихий Лис"),
            )
        reviewed = album_artist("Тихий Лис")
    finally:
        service.close()

    # Full Auto kept the artist in its own alphabet: so is the album artist, never mixed.
    assert kept == "Тихий Лис"
    # The artist is written in your alphabet: the album artist follows it.
    assert converted == "Tikhiy Lis"
    assert converged == "Тихий Лис"
    # A reviewer's approval converts both.
    assert reviewed == "Tikhiy Lis"


def test_turning_it_off_forgets_that_two_names_are_one_artist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _musicbrainz(monkeypatch)
    service, _library = _service(tmp_path)
    try:
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        alphabet_names(service.session_factory, service._settings())
        before = credits_name_same_act("Tikhiy Lis", "Тихий Лис")
        service.update_settings({"artist_names_alphabet": False})
        assert alphabet_names(service.session_factory, service._settings()) is None
    finally:
        service.close()

    assert before and not artist_alphabet._SAME_ARTIST
    assert not credits_name_same_act("Tikhiy Lis", "Тихий Лис")


def test_a_song_with_a_separate_list_in_another_alphabet_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mutagen.id3 import TXXX

    _musicbrainz(monkeypatch)
    service, library = _service(tmp_path)
    listed = library / "Тихий Лис" / "Тихий Лис - Song One.mp3"
    tags = ID3(listed)
    tags.add(TXXX(encoding=3, desc="ARTISTS", text=["Тихий Лис", "Белая Сова"]))
    tags.save(listed, v2_version=4)
    try:
        service.scan(roots=[library])
        count = service.invoke(LOOKUP, {})
        service.invoke(LOOKUP, {"confirmation_id": count["confirmation_id"]})
        preview = service.preview_artist_name_unify(identity_ids=["k:tikhiylis"])
    finally:
        service.close()

    assert preview["file_count"] == 1
    reasons = {Path(item["path"]).name: item["reason"] for item in preview["refused"]}
    assert reasons == {"Тихий Лис - Song One.mp3": "separate_artists_list"}


@pytest.mark.parametrize("alphabet", [True, False])
def test_plex_under_its_own_name_for_the_artist_is_no_difference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alphabet: bool
) -> None:
    library = _Library(tmp_path, monkeypatch)
    try:
        settings = UserSettings(
            plex_enabled=True,
            plex_credential_ref="keyring:synthetic",
            plex_library_key="1",
            plex_windows_root=str(library.root),
            plex_server_root="/music",
            artist_names_alphabet=alphabet,
        )
        monkeypatch.setattr(library.service, "_settings", lambda: settings)
        with library.service.session_factory.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider="musicbrainz",
                key=ALIASES_PREFIX + FOX,
                payload={
                    "artist_id": FOX,
                    "name": "Тихий Лис",
                    "aliases": [{"name": "Tikhiy Lis", "locale": "en", "primary": True}],
                },
            )
        paths = [
            library.track(
                key, f"Tikhiy Lis - Song {key}.mp3", artist="Tikhiy Lis", album_artist="Tikhiy Lis"
            )
            for key in ("t1", "t2")
        ]
        # Plex's agent matched the artist and shows its own name for it.
        library.artist("a21", title="Тихий Лис", guid=AGENT_GUID, local_title="Tikhiy Lis")
        result = library.sync(paths)
    finally:
        library.service.close()

    if not alphabet:
        # Without the setting it is another artist, and the agent match is removed.
        assert library.plex.unmatched == ["a21"]
        return
    assert library.plex.unmatched == []
    assert result["plex_artist_mismatch_count"] == 0
    assert result["plex_artist_mismatch_items"] == []
    assert result["attention_items"] == []
    # The 0.9.7 Plex follow-up has nothing to offer for these songs.
    assert followup_notes(result, tuple(paths)) == {}


def test_a_candidates_artists_and_research_under_the_old_name_are_read(tmp_path: Path) -> None:
    import json
    from uuid import uuid4

    from sqlalchemy import select, text

    from beatneat.application.artist_names import read_library_spellings, read_research_evidence
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.db.artist_alphabet import candidate_artist_ids
    from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel

    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-alphabet")
    service = AutomationService.open(seeded.app_paths)
    try:
        with service.session_factory.begin() as session:
            inventory = session.scalar(select(InventoryRecordModel))
            candidate = session.scalar(select(IdentificationCandidateModel))
            assert inventory is not None and candidate is not None
            # A file written in your alphabet whose research still calls it "Тихий Лис".
            inventory.artist = "Tikhiy Lis"
            inventory.current_identification_run_id = candidate.identification_run_id
            candidate.provider_recording_id = "recording-1"
            candidate.status = "proposed"
            candidate_id = candidate.id
            payload = {
                "artist_identities": [
                    {"artist_id": FOX, "credited_name": "Тихий Лис", "canonical_name": "Тихий Лис"},
                    {"artist_id": OTHER, "credited_name": "Latin Guest"},
                ]
            }
            session.execute(
                text(
                    "INSERT INTO provider_results (id, identification_run_id, provider, "
                    "result_kind, external_id, payload, from_cache, retrieved_at) VALUES "
                    "(:id, :run, 'musicbrainz', 'recording', 'recording-1', :payload, 0, :at)"
                ),
                {
                    "id": str(uuid4()),
                    "run": candidate.identification_run_id,
                    "payload": json.dumps(payload),
                    "at": "2026-12-01 00:00:00.000000",
                },
            )
        with service.session_factory() as session:
            ids = candidate_artist_ids(session, candidate_id)
            missing = candidate_artist_ids(session, "no-such-candidate")
        library = read_library_spellings(service.session_factory, intake_folders=())
        research = read_research_evidence(service.session_factory, library.rows)
    finally:
        service.close()

    assert ids == {FOX, OTHER} and missing == frozenset()
    assert research.by_value == {}
    assert research.other == {"Tikhiy Lis": {FOX: 1}}

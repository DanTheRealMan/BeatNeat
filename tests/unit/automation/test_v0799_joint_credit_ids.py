"""0.7.99 (unreleased): joint credits whose MusicBrainz ids name one member.

Example: ``Device Copies\\Alex's Music\\Boogie Nights\\Eric Burdon & War - Spill the
Wine.m4a`` has the album artist "Eric Burdon & War" (ruling cj: the joint credit) but its
"MusicBrainz Album Artist Id" and "MusicBrainz Artist Id" are War's alone. Plex matches by that id
and files the album under "War" after every resync, so plex.check kept reporting ``album_artist:
file "Eric Burdon & War", plex "War"`` and offering a resync that cannot hold. Now plex.check says
``id_names_one_member`` and offers the id rewrite instead; the audit finds the pattern library-wide.
Synthetic files, a fake Plex and fake MusicBrainz lookups only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TXXX
from tests.unit.automation.test_v0782_plex_check import _item, _mp3, _World
from tests.unit.automation.test_v0782_plex_check import world as _world_fixture

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.domain.joint_credit_ids import (
    CreditName,
    diagnose,
    full_credit_ids,
    joint_acts,
)
from beatneat.providers.http import ProviderHttpError
from beatneat.providers.musicbrainz_artist_profile import ArtistProfile, CreditedArtist

WAR = "3e6bbdb8-a2b5-4f24-8b9f-6f3a9c0e5a11"
BURDON = "7b0d6a88-2c6b-4a66-9fd3-0d5f1d7c2b22"
SIMON = "5d2f7c11-1111-4b2c-8c2e-3a7d4f5e6a33"
RELEASE = "a1b2c3d4-0000-4e00-8000-000000000044"

world = _world_fixture


class _Lookups:
    """MusicBrainz's names of the stored ids and the release's artist credit."""

    def __init__(self, *, credit: bool = True, down: bool = False) -> None:
        self.credit = credit
        self.down = down
        self.asked: list[str] = []

    def profile(self, artist_id: str, *, fetch: bool = True) -> ArtistProfile | None:
        self.asked.append(f"profile:{artist_id}:{fetch}")
        if self.down:
            raise ProviderHttpError(
                "Provider transport failed.", status=None, retryable=True, failure_kind="network"
            )
        names = {WAR: "War", BURDON: "Eric Burdon", SIMON: "Simon & Garfunkel"}
        return ArtistProfile(artist_id=artist_id, name=names.get(artist_id))

    def artist_credit(
        self, entity: str, entity_id: str, *, fetch: bool = True
    ) -> tuple[CreditedArtist, ...] | None:
        self.asked.append(f"credit:{entity}:{entity_id}:{fetch}")
        if not self.credit or entity != "release" or entity_id != RELEASE:
            return None
        return (
            CreditedArtist(name="Eric Burdon", artist_id=BURDON, join_phrase=" & "),
            CreditedArtist(name="War", artist_id=WAR),
        )


def _ids(path: Path, *, album_artist_ids: list[str], release: str | None = RELEASE) -> Path:
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=album_artist_ids))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=album_artist_ids))
    if release is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[release]))
    tags.save(path, v2_version=3)
    return path


def _spill_the_wine(world: _World) -> Path:
    path = _mp3(
        world.music / "Device Copies" / "Alex's Music" / "Boogie Nights" / "Spill the Wine.mp3",
        title="Spill the Wine",
        artist="Eric Burdon & War",
        album="Eric Burdon Declares War",
        date="1970",
    )
    return _ids(path, album_artist_ids=[WAR])


def _plex_files_it_under_war(world: _World, path: Path) -> None:
    world.plex.artist("10", "War")
    world.plex.album("20", "Eric Burdon Declares War", "10", year=1970)
    world.plex.track(
        "200",
        [world.plex_path(path)],
        title="Spill the Wine",
        album_key="20",
        artist="Eric Burdon & War",
        date="1970-01-01",
    )


@pytest.fixture
def lookups(world: _World) -> Iterator[_Lookups]:
    fake = _Lookups()
    world.service._musicbrainz_artist_profiles = lambda: fake  # type: ignore[method-assign]
    world.service.update_settings(
        {
            "backup_directory": str(world.music.parent / "backups"),
            "backup_strategy": "full_file",
        }
    )
    yield fake


def test_plex_check_diagnoses_the_pattern_and_offers_the_rewrite_not_the_resync(
    world: _World, lookups: _Lookups
) -> None:
    path = _spill_the_wine(world)
    world.scan()
    _plex_files_it_under_war(world, path)

    result = world.check([path])

    item = _item(result, path)
    assert item["status"] == "different"
    diagnosis = item["id_diagnosis"]
    assert diagnosis["code"] == "id_names_one_member"
    assert diagnosis["acts"] == ["Eric Burdon", "War"] and diagnosis["member"] == "War"
    assert diagnosis["stored_ids"] == [WAR]
    assert "A resync cannot hold" in diagnosis["message"]
    assert result["resync_paths"] == []
    assert result["id_diagnosis_count"] == 1
    step = result["joint_credit_ids"]["next_step"]
    assert step == {
        "operation": "library.joint_credit_ids.preview",
        "arguments": {"paths": [str(path)]},
    }


def test_the_rewrite_writes_the_full_credit_ids_and_undo_restores_them(
    world: _World, lookups: _Lookups
) -> None:
    path = _spill_the_wine(world)
    world.scan()

    preview = world.service.invoke("library.joint_credit_ids.preview", {"paths": [str(path)]})
    result = world.service.invoke(
        "library.joint_credit_ids.execute",
        {"paths": [str(path)], "confirmation_id": preview["confirmation_id"]},
    )
    after = read_musicbrainz_identifiers(path)
    again = world.service.invoke("library.joint_credit_ids.audit", {"paths": [str(path)]})
    undone = world.service.invoke(
        "library.joint_credit_ids.undo", {"operation_id": result["undo"]["operation_id"]}
    )
    restored = read_musicbrainz_identifiers(path)

    (planned,) = preview["files"]
    assert planned["credit_source"] == "musicbrainz_release_credit"
    assert {change["field"] for change in planned["changes"]} == {
        "album_artist_ids",
        "artist_ids",
    }
    assert result["status"] == "completed" and result["file_count"] == 1
    assert after is not None
    assert after.album_artist_ids == (BURDON, WAR) and after.artist_ids == (BURDON, WAR)
    assert again["items"][0]["status"] == "ids_cover_credit"
    assert undone["operation"] == "library.joint_credit_ids.undo"
    assert restored is not None and restored.album_artist_ids == (WAR,)


@pytest.mark.parametrize(
    "operation", ["library.joint_credit_ids.undo", "plex.artists.agent_mismatch.file_ids.undo"]
)
def test_identity_repair_undo_visits_each_transaction_once(
    world: _World, lookups: _Lookups, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """Both repair tools use the same release identity receipts."""
    from beatneat.automation import isolated_writes

    original = _spill_the_wine(world)
    before = original.read_bytes()
    paths = [original.with_name(f"clip-{i}.mp3") for i in range(4)]
    for path in paths:
        path.write_bytes(before)
    world.scan()
    chunks = isolated_writes.chunks_of
    monkeypatch.setattr(isolated_writes, "chunks_of", lambda files, size: chunks(files, 2))
    preview = world.service.preview_joint_credit_ids(paths)
    result = world.service.execute_joint_credit_ids(
        paths, confirmation_id=preview["confirmation_id"], is_cancelled=lambda: False
    )
    ids = result["bulk_operation_ids"]
    assert len(ids) == 2
    assert all(path.read_bytes() != before for path in paths)
    undo = world.service.invoke(operation, {"operation_id": ids[0]})
    assert undo["status"] == "completed"
    assert undo["restored_count"] == 4
    assert undo["chunks_undone"] == ids[::-1]
    assert undo["chunks_not_undone"] == []
    assert [item["operation"] for item in undo["chunk_results"]] == [operation, operation]
    assert all(path.read_bytes() == before for path in paths)


def test_member_ids_resolve_a_credit_no_lookup_names(world: _World, lookups: _Lookups) -> None:
    lookups.credit = False
    path = _spill_the_wine(world)
    world.scan()

    refused = world.service.invoke("library.joint_credit_ids.preview", {"paths": [str(path)]})
    named = world.service.invoke(
        "library.joint_credit_ids.preview",
        {"paths": [str(path)], "member_ids": {"Eric Burdon": BURDON}},
    )

    (reason,) = refused["refused"]
    assert reason["reason"] == "member_ids_unresolved"
    assert reason["unresolved_acts"] == ["Eric Burdon"]
    assert refused["confirmation_id"] is None
    # The reviewer names the missing member; War's id is the stored one (its MusicBrainz name).
    assert named["file_count"] == 1 and named["refused"] == []
    assert named["files"][0]["credit_source"] == "member_ids"
    assert named["confirmation_id"] != refused["confirmation_id"]


def test_the_audit_tells_a_one_member_id_from_an_act_named_with_and(
    world: _World, lookups: _Lookups
) -> None:
    joint = _spill_the_wine(world)
    duo = _ids(
        _mp3(
            world.music / "Simon & Garfunkel" / "Bookends" / "America.mp3",
            title="America",
            artist="Simon & Garfunkel",
            album="Bookends",
        ),
        album_artist_ids=[SIMON],
    )
    plain = _mp3(
        world.music / "War" / "Low Rider.mp3", title="Low Rider", artist="War", album="Why"
    )
    bare = _mp3(
        world.music / "Hall & Oates" / "Rich Girl.mp3",
        title="Rich Girl",
        artist="Daryl Hall & John Oates",
        album="Bigger Than Both of Us",
    )
    world.scan()

    audit = world.service.invoke("library.joint_credit_ids.audit", {})
    by_path = {item["path"]: item for item in audit["items"]}

    assert audit["joint_credit_files"] == 3  # the plain "War" is no joint credit
    assert by_path[str(joint)]["status"] == "id_names_one_member"
    assert by_path[str(joint)]["missing_acts"] == ["Eric Burdon"]
    assert by_path[str(duo)]["status"] == "single_act"
    assert by_path[str(bare)]["status"] == "no_ids"
    assert str(plain) not in by_path
    assert audit["next_step"]["arguments"]["paths"] == [str(joint)]

    lookups.down = True
    blind = world.service.invoke("library.joint_credit_ids.audit", {"paths": [str(joint)]})
    assert blind["items"][0]["status"] == "unverified"
    assert blind["identity_check"] == "unavailable"


def test_off_refuses_and_diagnose_only_offers_nothing(world: _World, lookups: _Lookups) -> None:
    path = _spill_the_wine(world)
    world.scan()
    _plex_files_it_under_war(world, path)
    world.service.update_settings({"plex_check_joint_credit_ids": "diagnose_only"})
    diagnosed = world.check([path])
    world.service.update_settings({"plex_check_joint_credit_ids": "off"})
    unchecked = world.check([path])

    assert diagnosed["joint_credit_ids"]["count"] == 1
    assert "next_step" not in diagnosed["joint_credit_ids"]
    assert "id_diagnosis" not in _item(unchecked, path)
    assert unchecked["resync_paths"] == [str(path)]
    with pytest.raises(ValueError, match="The Plex check for joint-credit IDs is off"):
        world.service.invoke("library.joint_credit_ids.preview", {"paths": [str(path)]})


def test_the_domain_rules() -> None:
    assert joint_acts("Eric Burdon & War") == ("Eric Burdon", "War")
    assert joint_acts("Sean Paul feat. Sasha") == ()
    assert joint_acts("Tom Petty and the Heartbreakers with Stevie Nicks")[-1] == "Stevie Nicks"
    assert joint_acts("War") == ()
    found = diagnose("Eric Burdon & War", [WAR], plex_artist="War", require_plex_member=True)
    assert found is not None and found.missing_acts == ("Eric Burdon",)
    assert (
        diagnose("Eric Burdon & War", [WAR], plex_artist="Santana", require_plex_member=True)
        is None
    )
    assert diagnose("Eric Burdon & War", [WAR, BURDON]) is None
    assert diagnose("Simon & Garfunkel", [SIMON], id_names={SIMON: "Simon & Garfunkel"}) is None
    ids, missing = full_credit_ids(
        ("Eric Burdon", "War"),
        [WAR],
        [CreditName("War", WAR), CreditName("Eric Burdon", BURDON)],
    )
    assert ids == (BURDON, WAR) and missing == ()
    stranger = "0" * 8 + "-0000-4000-8000-" + "0" * 12
    other: Any = full_credit_ids(
        ("Eric Burdon", "War"),
        [stranger],
        [CreditName("War", WAR), CreditName("Eric Burdon", BURDON)],
    )
    assert other == (None, ())
    assert full_credit_ids(("Eric Burdon", "War"), [WAR], [CreditName("War", WAR)]) == (
        None,
        ("Eric Burdon",),
    )
